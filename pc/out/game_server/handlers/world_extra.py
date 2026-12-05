# -*- coding: utf-8 -*-
"""world_extra.py —— 世界侧补齐 handler：能力 / 能力徽章 / 收集图鉴 / 考古图鉴 / 玩法奖励 / 时段 / GenericB

依据 = 官方抓包（out/analysis/capture_decoded/s2c_*.txt）+ 配置表，不猜字段语义：
  1611 PlayerAbilityListReq      → 官方 1612 只有 status（无 ability）
  1631 AbilityBadgeListReq       → 1632 pages + achieves(achieve.json 501xxxxx) + rewardedIds
  1633/1635/1637 徽章交互        → 只更新本地状态，无配置奖励表故不臆造奖励
  1997 GetCollectItemIdsReq      → 1998 itemIds = 本地已拥有物品ID
  2577 GetCollectMoonInfoReq     → 2578 status + sceneId + 该场景已收集小月亮/大月亮
  4523 TreasureIllustrationInfoReq → 4524 archaeologyachieve.json 按 EArchaeologyType 分组
  4525 TreasureIllustrationRewardReq → 4526 按 archaeologyachieve.RewardID 发奖
  1451 GamePlayRewardReq         → 1452 按 reward.json RewardPool 发放 + 1400 推送
  1843 SelfIntervalInitReq       → 1844 空时段（这是联机时段功能，本地无）
  2301 GenericGameA              → 设置面板频道开关（gid=8 查询 / gid=9 保存）
  2303 GenericGameB              → gid=6 世界地图大月亮场景列表；其余只回状态
  2307 GenericSceneB             → gid=4 HUD「天气预报」：按 WeatherForecastHour
                                  回 12 个 24 小时制条目；其余只回状态
"""
import random
import time

import configs
import economy
import gwnet
from . import ok_rsp, on

R_STATUS_OK = 1
R_STATUS_BAD = 2


# ---------------- 存档子结构 ----------------
def _badge(st):
    d = st.d.setdefault('ability_badge', {})
    d.setdefault('active_pages', [1])
    d.setdefault('active_boxes', [31])
    d.setdefault('rewarded_pages', [])
    d.setdefault('rewarded_achieves', [])
    return d


def _arch(st):
    d = st.d.setdefault('archaeology', {})
    d.setdefault('rewarded', [])
    d.setdefault('achieve_rewarded', [])
    d.setdefault('illustration_claims', {})
    return d


# 考古图鉴分类：EArchaeologyType 数值与配置表一一对应
_ARCH_TABLES = {
    0: ('book', 'Book'),
    1: ('treasure', 'Treasure'),
    2: ('utensil', 'Utensil'),
    3: ('furniture', 'Furniture'),
    4: ('shovel', 'Shovel'),
}
# 4524 里四个“已领奖”列表分别对应的类型（家具没有独立列表）
_ARCH_TYPE_MSGS = {0: 'book_reward', 1: 'treasure_reward',
                   2: 'utensil_reward', 4: 'shovel_reward'}

_ACHIEVE_MAP = None


def _achieve_map():
    global _ACHIEVE_MAP
    if _ACHIEVE_MAP is None:
        _ACHIEVE_MAP = configs.archaeology_achieve_map()
    return _ACHIEVE_MAP


def _illustration_row(atype, rid):
    spec = _ARCH_TABLES.get(int(atype or 0))
    if not spec:
        return {}
    try:
        return configs.by_id(spec[0], spec[1]).get(int(rid or 0)) or {}
    except Exception:
        return {}


def _claimed_achieves(ar):
    """已领成就 ID：新字段 + 旧 4525 实现写进 rewarded 的成就 ID 兼容。"""
    amap = _achieve_map()
    claimed = set()
    for x in ar.get('achieve_rewarded') or []:
        try:
            claimed.add(int(x))
        except (TypeError, ValueError):
            pass
    for x in ar.get('rewarded') or []:
        try:
            v = int(x)
        except (TypeError, ValueError):
            continue
        if v in amap:
            claimed.add(v)
    return claimed


def _resolve_achieve(rid):
    """把 AchieveID 或 RewardID 归一到 (AchieveID, RewardID)。

    4527 按协议明确传 AchieveID；旧版 4525 也按 AchieveID 处理过，
    这里同时接受 RewardID，避免两个 UI 入口语义不一致。
    """
    rid = int(rid or 0)
    amap = _achieve_map()
    rec = amap.get(rid)
    if rec:
        return rid, int(rec)
    for aid, reward_id in amap.items():
        if int(reward_id) == rid:
            return int(aid), int(reward_id)
    return 0, 0


def _roll_grants(reward_pool):
    return [(int(x['itemId']), random.randint(int(x['min']), int(x['max'])))
            for x in configs.reward_pool_loot(int(reward_pool or 0))]


def _moon_scene(st, scene_id=None):
    """月亮收集进度按场景分开：{scene_id: {'small': [moonId], 'big': [moonId]}}。

    2575 CollectMoonReq 只带 moonId，2581 EmotionMoonInteractReq 只带 emotionMoonId，
    都不带 sceneId，所以收集时按玩家当前所在场景归档；2577 请求会带 sceneId 查询。
    """
    if scene_id is None:
        scene_id = int(st.d.get('scene_id') or 0)
    d = st.d.setdefault('collect_moon', {})
    s = d.setdefault('scenes', {}).setdefault(str(int(scene_id)), {})
    s.setdefault('small', [])
    s.setdefault('big', [])
    return s


# ---------------- 能力 ----------------
@on(1611)
async def h_player_ability_list(sess, head, msg):
    rsp = gwnet.new_message('PlayerAbilityListRsp')
    rsp.status = R_STATUS_OK
    sess.log('player ability list -> 0 (official 1612 carries status only)')
    sess.send(1612, rsp, head.packet_id)


# ---------------- 能力徽章 ----------------
@on(1631)
async def h_ability_badge_list(sess, head, msg):
    st = sess.state
    b = _badge(st)
    rsp = gwnet.new_message('AbilityBadgeListRsp')
    rsp.status = R_STATUS_OK
    for pid in b['active_pages']:
        p = rsp.abilityBadgePages.add()
        p.page = int(pid)
        for bid in b['active_boxes']:
            p.activeBoxIds.append(int(bid))
        p.isReward = pid in b['rewarded_pages']
    for aid, cnt in configs.ability_badge_achieves().items():
        a = rsp.abilityBadgeAchieves.add()
        a.achieveId = int(aid)
        a.count = int(cnt)
    for aid in b['rewarded_achieves']:
        rsp.abilityBadgeRewardAchieveIds.append(int(aid))
    st.save()
    sess.log('ability badge list -> pages=%d achieves=%d' % (len(rsp.abilityBadgePages), len(rsp.abilityBadgeAchieves)))
    sess.send(1632, rsp, head.packet_id)


@on(1633)
async def h_ability_badge_box(sess, head, msg):
    st = sess.state
    b = _badge(st)
    page = int(msg.page)
    box = int(msg.boxId)
    rsp = gwnet.new_message('AbilityBadgePageBoxActiveRsp')
    rsp.page = page
    rsp.boxId = box
    if box not in b['active_boxes']:
        b['active_boxes'].append(box)
    rsp.status = R_STATUS_OK
    st.save()
    sess.send(1634, rsp, head.packet_id)
    sess.log('ability badge box page=%d box=%d' % (page, box))


@on(1635)
async def h_ability_badge_page_reward(sess, head, msg):
    st = sess.state
    b = _badge(st)
    page = int(msg.page)
    rsp = gwnet.new_message('AbilityBadgePageRewardRsp')
    rsp.page = page
    if page in b['rewarded_pages']:
        rsp.status = R_STATUS_BAD
        return sess.send(1636, rsp, head.packet_id)
    b['rewarded_pages'].append(page)
    rsp.status = R_STATUS_OK
    st.save()
    sess.send(1636, rsp, head.packet_id)
    sess.log('ability badge page reward %d' % page)


@on(1637)
async def h_ability_badge_achieve_reward(sess, head, msg):
    st = sess.state
    b = _badge(st)
    known = configs.ability_badge_achieves()
    ids = [int(x) for x in msg.achieveIds]
    rsp = gwnet.new_message('AbilityBadgeAchieveRewardRsp')
    for i in ids:
        rsp.achieveIds.append(i)
    todo = [i for i in ids if i in known and i not in b['rewarded_achieves']]
    if not todo:
        rsp.status = R_STATUS_BAD
        return sess.send(1638, rsp, head.packet_id)
    b['rewarded_achieves'].extend(todo)
    rsp.status = R_STATUS_OK
    st.save()
    sess.send(1638, rsp, head.packet_id)
    sess.log('ability badge achieve reward %s' % todo)


# ---------------- 收集图鉴（物品 / 月亮） ----------------
@on(1997)
async def h_collect_item_ids(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('GetCollectItemIdsRsp')
    rsp.status = R_STATUS_OK
    for iid in sorted(st.items_snapshot().keys()):
        rsp.itemIds.append(int(iid))
    sess.log('collect item ids -> %d' % len(rsp.itemIds))
    sess.send(1998, rsp, head.packet_id)


@on(2577)
async def h_collect_moon_info(sess, head, msg):
    st = sess.state
    # 客户端 GetSceneMoonData(sceneId) 会填 req.sceneId；旧回包忽略它，
    # 导致切换场景后仍回当前场景的数据。这里按请求的场景查询。
    scene = int(msg.sceneId or st.d.get('scene_id') or 0)
    s = _moon_scene(st, scene)
    rsp = gwnet.new_message('GetCollectMoonInfoRsp')
    rsp.status = R_STATUS_OK
    rsp.sceneId = scene
    for mid in s['small']:
        rsp.collectedMoonIds.append(int(mid))
    for mid in s['big']:
        em = rsp.emotionMoons.add()
        em.moonId = int(mid)
        em.interacted = True
    sess.log('collect moon info scene=%d small=%d big=%d'
             % (scene, len(s['small']), len(s['big'])))
    sess.send(2578, rsp, head.packet_id)


# ---------------- 考古图鉴 ----------------
@on(4523)
async def h_treasure_illustration(sess, head, msg):
    st = sess.state
    ar = _arch(st)
    rsp = gwnet.new_message('TreasureIllustrationInfoRsp')
    rsp.status = R_STATUS_OK
    claimed = _claimed_achieves(ar)
    for g in configs.archaeology_achieve_groups():
        t = rsp.achieves.add()
        t.achieve_type = int(g['type'])
        for it in g['items']:
            ta = t.treasure_achieve.add()
            ta.achieveId = int(it['id'])
            if int(it['id']) in claimed:
                t.rewarded_treasure_achieve_id_lst.append(int(it['id']))
    # 4525 的图鉴单项奖励按类型回放，客户端据此把按钮置为已领取
    claims = ar.get('illustration_claims') or {}
    for atype, field in _ARCH_TYPE_MSGS.items():
        dst = getattr(rsp, field)
        for rid in claims.get(str(atype)) or []:
            try:
                dst.append(int(rid))
            except (TypeError, ValueError):
                continue
    st.save()
    sess.log('treasure illustration -> %d groups, claimed=%d'
             % (len(rsp.achieves), len(claimed)))
    sess.send(4524, rsp, head.packet_id)


@on(4525)
async def h_treasure_illustration_reward(sess, head, msg):
    st = sess.state
    ar = _arch(st)
    atype = int(msg.archaeology_type)
    rid = int(msg.id)
    rsp = gwnet.new_message('TreasureIllustrationRewardRsp')
    rsp.archaeology_type = atype
    rsp.id = rid
    row = _illustration_row(atype, rid)
    pool = int(row.get('CollectionID') or 0) if row else 0
    canonical = 0
    if not row:
        # 旧版实现把 4525 的 id 当 AchieveID；兼容这种调用
        canonical, pool = _resolve_achieve(rid)
    claims = ar.setdefault('illustration_claims', {}).setdefault(str(atype), [])
    if (not row and not canonical) or rid in claims \
            or (canonical and canonical in _claimed_achieves(ar)):
        rsp.status = R_STATUS_BAD
        return sess.send(4526, rsp, head.packet_id)
    grants = _roll_grants(pool)
    claims.append(rid)
    if canonical:
        ar.setdefault('achieve_rewarded', []).append(canonical)
    economy.grant(st, grants)
    rsp.status = R_STATUS_OK
    for iid, num in grants:
        rsp.rewards.add().CopyFrom(economy.make_detail(iid, num))
    st.save()
    sess.send(4526, rsp, head.packet_id)
    if grants:
        await sess.push(1400, economy.pack_abs(st, [iid for iid, _ in grants]))
    sess.log('treasure illustration reward type=%d id=%d pool=%d -> %s'
             % (atype, rid, pool, grants))


@on(4527)
async def h_treasure_achieve_reward(sess, head, msg):
    """考古成就奖励：ArchaeologyAchieve.AchieveID -> RewardID 奖池。"""
    st = sess.state
    ar = _arch(st)
    aid = int(msg.achieve_id or 0)
    rsp = gwnet.new_message('GetTreasureAchieveRewardRsp')
    amap = _achieve_map()
    claimed = _claimed_achieves(ar)
    if aid not in amap or aid in claimed:
        rsp.status = R_STATUS_BAD
        return sess.send(4528, rsp, head.packet_id)
    grants = _roll_grants(amap[aid])
    ar.setdefault('achieve_rewarded', []).append(aid)
    economy.grant(st, grants)
    rsp.status = R_STATUS_OK
    rsp.rewarded_achieve_ids.append(aid)
    for iid, num in grants:
        rsp.items.add().CopyFrom(economy.make_detail(iid, num))
    st.save()
    sess.send(4528, rsp, head.packet_id)
    if grants:
        await sess.push(1400, economy.pack_abs(st, [iid for iid, _ in grants]))
    sess.log('treasure achieve reward %d -> %s' % (aid, grants))


# ---------------- 玩法奖励 ----------------
@on(1451)
async def h_gameplay_reward(sess, head, msg):
    st = sess.state
    reward_id = int(msg.rewardId)
    num = max(1, int(msg.num or 1))
    rsp = gwnet.new_message('GamePlayRewardRsp')
    loot = configs.reward_pool_loot(reward_id)
    if not loot:
        # rewardId 不是 reward.json 的 RewardPool id（例：1003 = 新手首个任务奖励，
        # 由 QuestSystem.AcceptFirstQuest 在"没有关键道具 100000021"时请求）。
        # 客户端 GamePlayRewardManager.OnGamePlayRewardMsg 的语义（IL 9066100+）：
        #   dynamicTreasureBoxInfo == null -> 直接 return null（不发奖励提示、不报错）
        #   dynamicTreasureBoxInfo != null -> ITreasuresSystem.CreateDynamicTreasure(boxId,index,maxQuality)
        # 官方 payload 里的 boxId/物品无法从配置反推（treasurebox.json 无 1003 行），
        # 因此这里回 StatusCode_OK 空包（等价于历史 generic ok_rsp，长期运行无 NRE）。
        rsp.status = R_STATUS_OK
        sess.log('gameplay reward %d no reward pool -> ok empty '
                 '(official payload uses dynamicTreasureBoxInfo)' % reward_id)
        return sess.send(1452, rsp, head.packet_id)
    gains = {}
    for _ in range(num):
        for x in loot:
            iid = int(x['itemId'])
            gains[iid] = gains.get(iid, 0) + random.randint(int(x['min']), int(x['max']))
    grants = sorted(gains.items())
    economy.grant(st, grants)
    rsp.status = R_STATUS_OK
    for iid, n in grants:
        rsp.items.add().CopyFrom(economy.make_detail(iid, n))
    st.save()
    sess.send(1452, rsp, head.packet_id)
    await sess.push(1400, economy.pack_abs(st, [i for i, _ in grants]))
    sess.log('gameplay reward %d x%d -> %s' % (reward_id, num, grants))


# ---------------- 时段（联机区间，本地无） ----------------
@on(1843)
async def h_self_interval_init(sess, head, msg):
    rsp = gwnet.new_message('SelfIntervalInitRsp')
    rsp.status = R_STATUS_OK
    rsp.intervalId = 0
    rsp.endTime = 0
    rsp.isStart = False
    sess.log('self interval init -> empty')
    sess.send(1844, rsp, head.packet_id)


# ---------------- Generic（记录 sub-id，并按客户端语义回填 payload） ----------------
SETTING_CHANNEL_GET_GENERIC_ID = 8     # UISettingSystem.Open()
SETTING_CHANNEL_SET_GENERIC_ID = 9     # UISettingSystem.OnSetChannel()
BIG_MOON_SCENE_GENERIC_ID = 6          # SceneCollectionsSystem.Init()


def _generic_desc(msg):
    parts = []
    for p in msg.params:
        parts.append('t=%d i=%d f=%.3f s=%s' % (int(p.param_type), int(p.int_value), float(p.float_value), p.string_value))
    for k, v in msg.param_map.items():
        parts.append('map[%s]=%s' % (k, v))
    return 'genericMsgId=%d params=[%s]' % (int(msg.generic_msg_id), ', '.join(parts))


def _big_moon_scene_ids():
    """MoonStone.StoneAreaData.SceneID：有「大月亮」的场景列表。"""
    ids = []
    try:
        for r in configs.rows('moonstone', 'StoneAreaData'):
            sid = int(r.get('SceneID') or 0)
            if sid:
                ids.append(sid)
    except Exception:
        return []
    return sorted(set(ids))


# 2301 GenericGameAReq：
#   gid=8 UISettingSystem.Open() 首次打开设置面板。客户端 SettingChannel 静态初值 -1，
#         回调 <Open>b__4_0 要求 rsp.params.Count>0，取 params[0].intValue 作为
#         「默认频道」开关状态（0=默认/热门频道，1=固定频道）。
#   gid=9 OnSetChannel()：请求 params[0].intValue = 新的 SettingChannel 值，落存档即可。
@on(2301)
async def h_generic_game_a(sess, head, msg):
    sess.log('GenericGameAReq ' + _generic_desc(msg))
    rid, rsp = ok_rsp('GenericGameAReq')
    if rsp is None:
        return
    gid = int(msg.generic_msg_id)
    try:
        rsp.generic_msg_id = gid
    except Exception:
        pass
    st = sess.state
    if gid == SETTING_CHANNEL_GET_GENERIC_ID:
        val = int(st.d.get('setting_channel', 0) or 0)
        p = rsp.params.add()
        p.param_type = 1            # CommonParamType.INT
        p.int_value = val
        sess.log('setting channel -> %d' % val)
    elif gid == SETTING_CHANNEL_SET_GENERIC_ID:
        vals = [int(p.int_value) for p in msg.params]
        if vals:
            st.d['setting_channel'] = vals[0]
            st.mark()
            sess.log('setting channel set -> %d' % vals[0])
    sess.send(rid, rsp, head.packet_id)


@on(2303)
async def h_generic_game_b(sess, head, msg):
    sess.log('GenericGameBReq ' + _generic_desc(msg))
    rid, rsp = ok_rsp('GenericGameBReq')
    if rsp is None:
        return
    gid = int(msg.generic_msg_id)
    try:
        rsp.generic_msg_id = gid
    except Exception:
        pass
    if gid == BIG_MOON_SCENE_GENERIC_ID:
        # SceneCollectionsSystem.Init 的 <Init>b__36_0 把 params[].intValue
        # 直接塞进 _BigMoonScenes，UIWorldPageSystem.IsShowBig(sceneID) 据此
        # 在世界地图上画大月亮图标。之前回空参数 → 大地图永远没有大月亮。
        ids = _big_moon_scene_ids()
        for sid in ids:
            p = rsp.params.add()
            p.param_type = 1
            p.int_value = int(sid)
        sess.log('big moon scenes -> %s' % ids)
    sess.send(rid, rsp, head.packet_id)


# HUD 天气条：2307 GenericSceneBReq generic_msg_id=4
# 客户端 <OnPlayerHeadClick>b__245_0 的语义（ISIL 已核对）：
#   params.Count            → Set_WeatherList_Count（生成同样数量的 天气Item）
#   params[0]               → 填左侧固定「当前」块（并隐藏列表第 0 个 item）
#   params[i].int_value     → 时间文本 HH:00（客户端原样 Format，不做换算）
#   params[i].string_value  → Int32.TryParse 后 !=0 即下雨
#   季节不取服务端字段，客户端按 index i 调 GetSeasonTypeByServerTimeExtHoru(i)
#   （i 个游戏小时 = 75 真实秒），所以服务端只要保证「每小时一条」即可。
# WeatherForecastHour=12 → 总共 12 个时段：当前 + 之后 11 小时。
# 注意：这里必须发 24 小时制。UI_Main_ViewCtrl.Set_WeatherList_Info 把
# int_value 直接 String.Format 成 "{0}:00"，只有主 HUD 的
# TimeTool.GetTimeStrByTOD 才会做 12 小时制换算；天气条若发 0..11，
# 跨过中午/午夜就会在列表中间跳回 00:00，看起来不像日历。
WEATHER_GENERIC_ID = 4


@on(2307)
async def h_generic_scene_b(sess, head, msg):
    sess.log('GenericSceneBReq ' + _generic_desc(msg))
    rid, rsp = ok_rsp('GenericSceneBReq')
    if rsp is None:
        return
    gid = int(msg.generic_msg_id)
    try:
        rsp.generic_msg_id = gid
    except Exception:
        pass
    if gid == WEATHER_GENERIC_ID:
        count = configs.global_config_int('WeatherForecastHour', 12)
        count = max(1, min(24, count))
        # 第 0 条是客户端左侧「当前」块，第 1..count-1 条是后面依次排开的时段。
        # 用 0..23 的绝对小时，跨午夜时列表仍连续（23:00 → 00:00 → 01:00）。
        now = int(sess.tod_hours()) % 24
        for i in range(count):
            p = rsp.params.add()
            p.param_type = 1            # CommonParamType.INT
            p.int_value = (now + i) % 24
            p.string_value = '0'        # weatherType=0 晴；本服没有天气变化
        sess.log('weather forecast -> %d entries from %02d:00'
                 % (count, now))
    sess.send(rid, rsp, head.packet_id)

