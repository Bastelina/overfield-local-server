# -*- coding: utf-8 -*-
"""场景交互补充：拾取 / 收藏品领奖 / 篝火 / 采集武器 / 演奏 / 坐载具 / 藏宝图。

这些请求以前没有 handler，客户端会停在“交互失败”。这里按官方消息语义回
必要载荷，并尽量把状态写进存档（收藏品领奖、载具、采集武器）或场景共享态
（篝火，见 scene_world.py）。
"""
import random
import time

import configs
import economy
import gwnet
import scene_hub
import scene_world
from . import on

R_OK = 1


def _pid(st):
    try:
        return int(st.d.get('player_id') or 0)
    except Exception:
        return 0


# ---------------- 拾取场景掉落 ----------------
@on(1749)
async def h_pickup(sess, head, msg):
    """场景掉落拾取。掉落物由服务端 1016 的 DropItem.index 标识。

    本服目前不主动生成 DropItem；如果以后某个玩法写入
    st.d['scene_drops'][index]=[[itemId,num],...]，这里会按该记录发奖。
    """
    st = sess.state
    idx = int(msg.dropItemIndex or 0)
    rsp = gwnet.new_message('PickupRsp')
    rsp.status = R_OK
    drops = st.d.get('scene_drops') or {}
    rec = drops.pop(str(idx), None) if idx else None
    if rec:
        items = []
        for row in rec:
            try:
                items.append((int(row[0]), int(row[1])))
            except Exception:
                continue
        details = economy.grant(st, items)
        for d in details:
            rsp.items.append(d)
        st.mark()
    sess.send(1750, rsp, head.packet_id)
    if rec:
        await sess.push(1400, economy.pack_abs(st, [iid for iid, _ in items]))
    sess.log('pickup drop=%d -> %d item stacks' % (idx, len(rsp.items)))


# ---------------- 地下城金币 ----------------
@on(1341)
async def h_collect_coin(sess, head, msg):
    """DungeonSystem.OnDungeonCoin 只读 coinIndex/rewards，用 coinIndex 删除金币实体。

    本服不生成地下城金币；客户端本地生成的金币拾取时回显索引即可。
    """
    rsp = gwnet.new_message('CollectCoinRsp')
    rsp.status = R_OK
    rsp.coinIndex = int(msg.coinIndex or 0)
    sess.send(1342, rsp, head.packet_id)
    sess.log('collect coin index=%d' % rsp.coinIndex)


# ---------------- 区域语音收集 ----------------
@on(1951)
async def h_collect_voice_region(sess, head, msg):
    """SceneCollectionsSystem.OnVoiceRegionCallback 用 voiceId 点亮语音区域。"""
    st = sess.state
    vid = int(msg.voiceId or 0)
    rsp = gwnet.new_message('CollectVoiceRegionRsp')
    rsp.status = R_OK
    rsp.voiceId = vid
    if vid:
        xs = st.d.setdefault('voice_regions', [])
        if vid not in xs:
            xs.append(vid)
        st.mark()
    sess.send(1952, rsp, head.packet_id)
    sess.log('collect voice region %d' % vid)


# ---------------- 收藏品领奖 ----------------
_COLL_INDEX = None


def _collection_index():
    """CollectionItem 索引：ID / RelateID / ItemID 都能反查到同一行。

    客户端 ReqCollectionReward 传的 id 在不同 UI 入口下可能是收藏品自身 ID，
    也可能是 ItemID（照片/数据类）。三种键都建索引，避免“找不到配置”。
    """
    global _COLL_INDEX
    if _COLL_INDEX is None:
        idx = {}
        try:
            rows = configs.rows('collectionitem', 'CollectionItem')
        except Exception:
            rows = []
        for field in ('ID', 'RelateID', 'ItemID'):
            for r in rows:
                try:
                    v = int(r.get(field) or 0)
                except Exception:
                    continue
                if v > 0:
                    idx.setdefault(v, r)
        _COLL_INDEX = idx
    return _COLL_INDEX


def _collection_row(item_id):
    try:
        return _collection_index().get(int(item_id)) or {}
    except Exception:
        return {}


def _collection_reward_item(row):
    """收藏品 -> 奖励道具：优先 ItemID（解锁物），其次自身 ID / RelateID。"""
    for field in ('ItemID', 'ID', 'RelateID'):
        try:
            cand = int(row.get(field) or 0)
        except Exception:
            continue
        if cand > 0 and configs.item_exists(cand):
            return cand
    return 0


def _collection_collected(st, row):
    ids = set()
    for field in ('ID', 'RelateID', 'ItemID'):
        try:
            v = int(row.get(field) or 0)
            if v > 0:
                ids.add(v)
        except Exception:
            continue
    if not ids:
        return False
    for scene in (st.d.get('scene_collections') or {}).values():
        if not isinstance(scene, dict):
            continue
        for k in scene:
            try:
                if int(k) in ids:
                    return True
            except Exception:
                continue
    return False


@on(1743)
async def h_collection_reward(sess, head, msg):
    st = sess.state
    iid = int(msg.itemId or 0)
    rsp = gwnet.new_message('CollectionRewardRsp')
    rsp.collectionRewardData.itemId = iid
    row = _collection_row(iid)
    claimed = st.d.setdefault('collection_rewards', {})
    key = str(int(row.get('ID') or iid))
    if not row:
        rsp.status = 2
        rsp.collectionRewardData.status = 0
    elif key in claimed:
        # 幂等：已经领过，不再发奖，但让客户端把按钮置为已领取
        rsp.status = R_OK
        rsp.collectionRewardData.status = 1
    elif not _collection_collected(st, row):
        rsp.status = 1440          # NOT_COLLECTED
        rsp.collectionRewardData.status = 0
    else:
        reward = _collection_reward_item(row)
        rsp.status = R_OK
        rsp.collectionRewardData.status = 1
        claimed[key] = int(time.time())
        if reward:
            economy.grant(st, [(reward, 1)])
            rsp.items.append(economy.make_detail(reward, 1))
        st.mark()
        sess.log('collection reward %d -> item %d' % (iid, reward or 0))
    sess.send(1744, rsp, head.packet_id)
    if rsp.items:
        await sess.push(1400, economy.pack_abs(st, [d.mainItem.itemId for d in rsp.items]))


# ---------------- 篝火 ----------------
@on(1913)
async def h_place_campfire(sess, head, msg):
    st = sess.state
    pid = _pid(st)
    cf = scene_world.place(st, msg.pos, msg.rot, msg.actionId, pid)
    rsp = gwnet.new_message('PlaceCampFireRsp')
    rsp.status = R_OK
    scene_world.fill_campfire(rsp.campFire, cf)
    sess.send(1914, rsp, head.packet_id)
    n = gwnet.new_message('PlaceCampFireNotice')
    n.status = R_OK
    scene_world.fill_campfire(n.campFires.add(), cf)
    scene_hub.broadcast(sess, 1916, n, exclude_self=False)
    sess.log('campfire place id=%d by %d' % (cf['id'], pid))


@on(1923)
async def h_remove_campfire(sess, head, msg):
    st = sess.state
    pid = _pid(st)
    cfid = int(msg.campFireId or 0)
    ok = scene_world.remove(st, cfid, pid)
    rsp = gwnet.new_message('RemoveCampFireRsp')
    rsp.status = R_OK if ok else 2
    sess.send(1924, rsp, head.packet_id)
    if ok:
        n = gwnet.new_message('RemoveCampFireNotice')
        n.status = R_OK
        n.campFireId.append(cfid)
        scene_hub.broadcast(sess, 1926, n, exclude_self=False)
    sess.log('campfire remove id=%d by %d -> %s' % (cfid, pid, ok))


# ---------------- 房间摆件（家园） ----------------
@on(2747)
async def h_set_room_decor(sess, head, msg):
    """SetRoomDecorReq 每次只带一个 {pos_id, decor_id, item_id}。

    服务端按 pos_id 合并成完整列表，回包只校验 status，真正的摆放在
    2750 RoomDecorNotice 里；所以 notice 要广播给包括自己在内的场景玩家。
    """
    st = sess.state
    decors = st.d.setdefault('room_decor', {})
    for d in msg.decor_list:
        pos_id = int(d.pos_id or 0)
        if pos_id <= 0:
            continue
        decor_id = int(d.decor_id or 0)
        item_id = int(d.item_id or 0)
        if decor_id <= 0 and item_id <= 0:
            decors.pop(str(pos_id), None)
        else:
            decors[str(pos_id)] = {'decor_id': decor_id,
                                   'pos_id': pos_id, 'item_id': item_id}
    st.mark()
    rsp = gwnet.new_message('SetRoomDecorRsp')
    rsp.status = R_OK
    sess.send(2748, rsp, head.packet_id)
    n = gwnet.new_message('RoomDecorNotice')
    n.status = R_OK
    for pos_s in sorted(decors, key=lambda x: int(x)):
        rec = decors[pos_s]
        rd = n.decor_list.add()
        rd.decor_id = int(rec.get('decor_id') or 0)
        rd.pos_id = int(rec.get('pos_id') or 0)
        rd.item_id = int(rec.get('item_id') or 0)
    scene_hub.broadcast(sess, 2750, n, exclude_self=False)
    sess.log('room decor -> %d slots' % len(n.decor_list))


# ---------------- 月亮摆件（家园） ----------------
@on(2743)
async def h_place_moon_spot(sess, head, msg):
    """PlaceMoonSpotReq.operate：1=放置（data.id 是家具表 ID），
    2=收回，3=移动（后两者 data.instance_id 是服务端下发的实例 ID）。

    客户端 Req 回包只带 status，真正的实体增删在 2746 PlaceMoonSpotNotice；
    所以成功时必须把 notice 广播给包括自己在内的同场景玩家。
    """
    st = sess.state
    pid = _pid(st)
    op = int(msg.operate or 0)
    data = msg.data
    rsp = gwnet.new_message('PlaceMoonSpotRsp')
    ok = False
    spot = None
    if op == 1:
        table_id = int(data.id or 0)
        if table_id:
            spot = scene_world.place_moonspot(st, table_id, data.pos, data.rot, pid)
            ok = True
    elif op == 2:
        ok = scene_world.remove_moonspot(st, int(data.instance_id or 0), pid)
    elif op == 3:
        spot = scene_world.move_moonspot(
            st, int(data.instance_id or 0), data.pos, data.rot, pid)
        ok = spot is not None
    rsp.status = R_OK if ok else 2
    sess.send(2744, rsp, head.packet_id)
    if ok:
        n = gwnet.new_message('PlaceMoonSpotNotice')
        n.status = R_OK
        n.operate = op
        n.player_id = pid
        if spot is not None:
            scene_world.fill_moonspot(n.data, spot)
        else:
            n.data.instance_id = int(data.instance_id or 0)
        scene_hub.broadcast(sess, 2746, n, exclude_self=False)
    sess.log('moon spot op=%d by %d -> %s' % (op, pid, ok))


# ---------------- 采集武器 ----------------
@on(1955)
async def h_gather_weapon_update(sess, head, msg):
    st = sess.state
    cid = int(msg.character_id or 0)
    wid = int(msg.weapon_id or 0)
    rsp = gwnet.new_message('CharacterGatherWeaponUpdateRsp')
    if cid and st.char(cid) is None:
        rsp.status = 430           # CharNotExist
    else:
        st.d['gather_weapon'] = {'character_id': cid, 'weapon_id': wid}
        st.mark()
        rsp.status = R_OK
        sess.log('gather weapon char=%d weapon=%d' % (cid, wid))
    sess.send(1956, rsp, head.packet_id)


# ---------------- 演奏 ----------------
def _musical_item_id(st, instance_id):
    iid = int(instance_id or 0)
    if iid <= 0:
        return 0
    if configs.item_exists(iid):
        return iid
    try:
        import equips
        kind = equips.kind_of(st, iid)
        if kind:
            inst = equips.get_inst(st, kind, iid) or {}
            if kind == 'weapon':
                return int(inst.get('weaponId') or 0)
            return iid
    except Exception:
        pass
    return 0


@on(2671)
async def h_change_musical_item(sess, head, msg):
    st = sess.state
    source = int(msg.source or 0)
    iid = int(msg.musical_item_instance_id or 0)
    rsp = gwnet.new_message('ChangeMusicalItemRsp')
    rsp.status = R_OK
    rsp.source = source
    rsp.musical_item_instance_id = iid
    rsp.musical_item_id = _musical_item_id(st, iid)
    if iid:
        st.d['musical_item'] = {'source': source, 'instance_id': iid,
                                'item_id': int(rsp.musical_item_id)}
    else:
        st.d.pop('musical_item', None)
    st.mark()
    sess.send(2672, rsp, head.packet_id)
    sess.log('musical item source=%d instance=%d -> item=%d' % (
        source, iid, rsp.musical_item_id))


@on(2673)
async def h_play_music_note(sess, head, msg):
    st = sess.state
    pid = _pid(st)
    note = int(msg.music_note_id or 0)
    now = int(time.time() * 1000)
    rsp = gwnet.new_message('PlayMusicNoteRsp')
    rsp.status = R_OK
    rsp.player_id = pid
    rsp.music_note_id = note
    rsp.start_time = now
    sess.send(2674, rsp, head.packet_id)
    # 同场景其他人也要听到：客户端没有单独的演奏 notice，直接广播 Rsp，
    # OnPlayMusicNoteRsp 是无回调绑定的全局处理（按 player_id 找实体）。
    scene_hub.broadcast(sess, 2674, rsp)
    sess.log('play music note=%d join=%d' % (note, int(msg.join_player_id or 0)))


# ---------------- 坐载具 ----------------
@on(2765)
async def h_sit_vehicle(sess, head, msg):
    st = sess.state
    pid = _pid(st)
    cid = int(msg.chairId or 0)
    sid = int(msg.seatId or 0)
    sit = bool(msg.isSit)
    rsp = gwnet.new_message('SceneSitVehicleRsp')
    rsp.status = R_OK
    rsp.playerId = pid
    rsp.chairId = cid
    rsp.seatId = sid
    rsp.isSit = sit
    if sit:
        st.d['vehicle_sit'] = {'chair_id': cid, 'seat_id': sid}
    else:
        st.d.pop('vehicle_sit', None)
    st.mark()
    sess.send(2766, rsp, head.packet_id)
    sess.log('sit vehicle chair=%d seat=%d sit=%s' % (cid, sid, sit))


# ---------------- 藏宝图 ----------------
@on(4521)
async def h_treasure_dig(sess, head, msg):
    st = sess.state
    tid = int(msg.treasure_id or 0)
    rsp = gwnet.new_message('TreasureDigRsp')
    rsp.treasure_id = tid
    row = {}
    try:
        row = configs.by_id('treasure', 'Treasure').get(tid) or {}
    except Exception:
        pass
    dug = st.d.setdefault('treasure_dug', {})
    if not row:
        rsp.status = 2
        rsp.success = False
    elif str(tid) in dug:
        rsp.status = R_OK
        rsp.success = False
    else:
        cid = int(row.get('CollectionID') or 0)
        grants = [(int(x['itemId']), random.randint(int(x['min']), int(x['max'])))
                  for x in configs.reward_pool_loot(cid)]
        rsp.status = R_OK
        rsp.success = True
        dug[str(tid)] = int(time.time())
        if grants:
            economy.grant(st, grants)
            for iid, num in grants:
                rsp.rewards.add().CopyFrom(economy.make_detail(iid, num))
        st.mark()
        sess.log('treasure dig %d -> reward pool %d -> %s' % (tid, cid, grants))
    sess.send(4522, rsp, head.packet_id)
    if rsp.rewards:
        await sess.push(1400, economy.pack_abs(
            st, [d.mainItem.itemId for d in rsp.rewards]))


# ---------------- 通用场景交互（组队准备状态等） ----------------
@on(2305)
async def h_generic_scene_a(sess, head, msg):
    rsp = gwnet.new_message('GenericSceneARsp')
    rsp.status = R_OK
    rsp.generic_msg_id = int(msg.generic_msg_id or 0)
    for p in msg.params:
        rsp.params.add().CopyFrom(p)
    for k, v in msg.param_map.items():
        rsp.param_map[str(k)] = str(v)
    sess.send(2306, rsp, head.packet_id)
    sess.log('generic scene A id=%s params=%d' % (
        rsp.generic_msg_id, len(rsp.params)))
