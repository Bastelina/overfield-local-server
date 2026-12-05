# -*- coding: utf-8 -*-
"""经济与生活：商店/制作/能量/补给箱/邮件/宝箱/采集/钓鱼/宠物/区域升级。"""
import os as _os
def _find_root(_p=__file__):
    _d = _os.path.dirname(_os.path.abspath(_p))
    while True:
        if _os.path.isdir(_os.path.join(_d, 'out')) and _os.path.isdir(_os.path.join(_d, 'scripts')):
            return _d
        _n = _os.path.dirname(_d)
        if _n == _d:
            raise RuntimeError('portable root not found')
        _d = _n
_R = _find_root()
_G = _os.path.join(_os.path.dirname(_R), 'Game')
_LAU = _os.path.dirname(_os.environ.get('LOCALAPPDATA') or _os.path.join(_os.path.expanduser('~'), 'AppData', 'Local'))
_PY = _os.path.join(_R, 'python')
_PYEXE = _os.path.join(_PY, 'python.exe')
import os, sys, random, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(1, (_R + r'/out/server_skel'))
import gwnet, configs, economy
from . import on

LIFE_KIND = {'cooking': 1, 'fishing': 2, 'making': 3, 'handicraft': 4, 'sewing': 5}
ENERGY_ITEM = 171
ENERGY_BUY_COST = (103, 50)
ENERGY_BUY_GIVE = (171, 60)
SUPPLY_INTERVAL_MS = 60000
SUPPLY_REWARD = [(101, 100000), (102, 5000)]
TREASURE_POOL = 1001
FISH_ITEM = 5023001


def _err(name):
    m = gwnet.new_message(name)
    m.status = 2
    return m


# ---------------- 商店 ----------------
@on(1675)
async def h_shop_info(sess, head, msg):
    st = sess.state
    sid = int(msg.shopId)
    rsp = gwnet.new_message('ShopInfoRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.shopId = sid
    shop = st.d.setdefault('shop', {}).setdefault(str(sid), {})
    for g in configs.shop_grids(sid):
        sg = rsp.grids.add()
        sg.id = sid
        sg.gridId = int(g['gridId'])
        sg.poolId = int(g['poolId'])
        sg.poolIndex = 1
        sg.buyTimes = int(shop.get(str(g['gridId']), 0))
        sg.updateTime = 0
    sess.send(1676, rsp, head.packet_id)


@on(1677)
async def h_shop_buy(sess, head, msg):
    st = sess.state
    sid = int(msg.shopId)
    grid_id = int(msg.gridId)
    times = int(msg.buyTimes or 1)
    want_item = int(msg.itemId or 0)
    rsp = gwnet.new_message('ShopBuyRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.shopId = sid
    grids = {int(g['gridId']): g for g in configs.shop_grids(sid)}
    g = grids.get(grid_id)
    if g is None:
        sess.send(1678, _err('ShopBuyRsp'), head.packet_id)
        return
    pool = configs.shop_pool_items(int(g['poolId']))
    if not pool:
        sess.send(1678, _err('ShopBuyRsp'), head.packet_id)
        return
    entry = None
    if want_item:
        for e in pool:
            if int(e['itemId']) == want_item:
                entry = e
                break
    if entry is None:
        entry = pool[0]
    shop = st.d.setdefault('shop', {}).setdefault(str(sid), {})
    key = str(grid_id)
    bought = int(shop.get(key, 0))
    bmax = g.get('buyMaxCount')
    if bmax is not None and int(bmax) > 0 and bought + times > int(bmax):
        sess.send(1678, _err('ShopBuyRsp'), head.packet_id)
        sess.log('shop buy denied: max count')
        return
    price_item = int(entry['priceItemId'] or 0)
    price = int(float(entry['price']) * times)
    if price_item and price > 0 and not st.spend(price_item, price):
        sess.send(1678, _err('ShopBuyRsp'), head.packet_id)
        sess.log('shop buy denied: need %d x%d' % (price_item, price))
        return
    shop[key] = bought + times
    st.mark()
    sg = rsp.grids
    sg.id = sid
    sg.gridId = grid_id
    sg.poolId = int(g['poolId'])
    sg.poolIndex = 1
    sg.buyTimes = bought + times
    sg.updateTime = economy.now_ms()
    economy.grant(st, [(int(entry['itemId']), int(entry['itemNum']) * times)])
    if int(entry.get('addItemId') or 0):
        economy.grant(st, [(int(entry['addItemId']), int(entry['addItemNum'] or 1) * times)])
    rsp.items.append(economy.make_detail(int(entry['itemId']), int(entry['itemNum']) * times))
    sess.send(1678, rsp, head.packet_id)
    sess.log('shop %d grid %d x%d bought' % (sid, grid_id, times))
    await sess.push(1400, economy.push_pack(st))


# ---------------- 生活技能制作 ----------------
def _life_lv(st, kind):
    return int(st.d.setdefault('life', {}).get(kind, 1))


async def _do_life(sess, head, mid, kind, recipe_id):
    st = sess.state
    rsp_mid = mid + 1
    rsp_name = 'MakePropRsp' if kind == 'making' else \
               'CookingFoodRsp' if kind == 'cooking' else \
               'HandicraftRsp' if kind == 'handicraft' else 'SewingRsp'
    rsp = gwnet.new_message(rsp_name)
    rsp.status = gwnet.STATUS_OK
    r = configs.life_recipe(kind, recipe_id)
    lr = rsp.lifeCommonResult
    lr.lifeType = LIFE_KIND[kind]
    if r is None:
        lr.isSuccess = False
        sess.send(rsp_mid, rsp, head.packet_id)
        return
    if _life_lv(st, kind) < int(r.get('level', 1)):
        lr.isSuccess = False
        sess.send(rsp_mid, rsp, head.packet_id)
        sess.log('life %s %d denied: level' % (kind, recipe_id))
        return
    need_id = int(r.get('needItemId') or 0)
    need_cnt = int(r.get('needItemCount') or 0)
    if need_id and not st.spend(need_id, need_cnt):
        lr.isSuccess = False
        sess.send(rsp_mid, rsp, head.packet_id)
        sess.log('life %s %d denied: need %d x%d' % (kind, recipe_id, need_id, need_cnt))
        return
    prob = float(r.get('prob') or 0)
    ok = prob >= 1.0 or random.random() < prob
    lr.isSuccess = ok
    if ok:
        for rid, rnum in r.get('results', []):
            economy.grant(st, [(rid, rnum)])
            lr.resultItems.append(economy.make_detail(rid, rnum))
        lr.isLuckyReturn = random.random() < 0.2
        if lr.isLuckyReturn and need_id:
            economy.grant(st, [(need_id, need_cnt)])
    else:
        gid = int(r.get('getItemId') or 0)
        if gid:
            economy.grant(st, [(gid, 1)])
            lr.resultItems.append(economy.make_detail(gid, 1))
    sess.send(rsp_mid, rsp, head.packet_id)
    sess.log('life %s %d success=%s' % (kind, recipe_id, ok))
    await sess.push(1400, economy.push_pack(st))


@on(1381)
async def h_make_prop(sess, head, msg):
    await _do_life(sess, head, 1381, 'making', int(msg.make_id))


@on(1379)
async def h_cooking(sess, head, msg):
    await _do_life(sess, head, 1379, 'cooking', int(msg.food_id))


@on(1383)
async def h_handicraft(sess, head, msg):
    await _do_life(sess, head, 1383, 'handicraft', int(msg.handicraft_id))


@on(1385)
async def h_sewing(sess, head, msg):
    await _do_life(sess, head, 1385, 'sewing', int(msg.Sewing_id))


@on(1393)
async def h_life_skill_up(sess, head, msg):
    st = sess.state
    lt = int(msg.life_type)
    sid = int(msg.skill_id)
    kind = {1: 'cooking', 2: 'fishing', 3: 'making', 4: 'handicraft', 5: 'sewing'}.get(lt)
    rsp = gwnet.new_message('LifeSkillLevelUpRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.is_force_study = bool(msg.is_force_study)
    if not kind:
        sess.send(1394, _err('LifeSkillLevelUpRsp'), head.packet_id)
        return
    cur = _life_lv(st, kind)
    cost = configs.life_level_up_cost(kind, cur)
    if cost is None:
        sess.send(1394, _err('LifeSkillLevelUpRsp'), head.packet_id)
        return
    if cost['itemId'] and not st.spend(cost['itemId'], cost['count']):
        sess.send(1394, _err('LifeSkillLevelUpRsp'), head.packet_id)
        sess.log('life %s lv up denied: need %d x%d' % (kind, cost['itemId'], cost['count']))
        return
    st.d.setdefault('life', {})[kind] = cur + 1
    st.mark()
    ls = rsp.lifeSkills
    ls.lifeType = lt
    info = ls.lifeSkillInfo.add()
    info.skillId = sid
    info.lv = cur + 1
    info.startStudyTime = economy.now_ms()
    sess.send(1394, rsp, head.packet_id)
    sess.log('life %s -> lv %d' % (kind, cur + 1))
    await sess.push(1400, economy.push_pack(st))


# ---------------- 能量 ----------------
@on(1051)
async def h_energy_info(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('PlayerEnergyInfoRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.energyBuyNum = int(st.d.get('energy_buy_num', 0))
    rsp.energyItem.CopyFrom(economy.make_detail(ENERGY_ITEM, int(st.item_count(ENERGY_ITEM))))
    sess.send(1052, rsp, head.packet_id)


@on(1053)
async def h_energy_buy(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('PlayerEnergyBuyRsp')
    rsp.status = gwnet.STATUS_OK
    ci, cc = ENERGY_BUY_COST
    if not st.spend(ci, cc):
        sess.send(1054, _err('PlayerEnergyBuyRsp'), head.packet_id)
        return
    st.d['energy_buy_num'] = int(st.d.get('energy_buy_num', 0)) + 1
    st.mark()
    rsp.energyBuyNum = st.d['energy_buy_num']
    economy.grant(st, [ENERGY_BUY_GIVE])
    rsp.items.append(economy.make_detail(*ENERGY_BUY_GIVE))
    sess.send(1054, rsp, head.packet_id)
    sess.log('energy bought #%d' % st.d['energy_buy_num'])
    await sess.push(1400, economy.push_pack(st))


# ---------------- 补给箱 ----------------
@on(1891)
async def h_supply_info(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('SupplyBoxInfoRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.nextRewardTime = int(st.d.get('supply_next', 0))
    sess.send(1892, rsp, head.packet_id)


@on(1893)
async def h_supply_reward(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('SupplyBoxRewardRsp')
    rsp.status = gwnet.STATUS_OK
    now = economy.now_ms()
    if now < int(st.d.get('supply_next', 0)):
        sess.send(1894, _err('SupplyBoxRewardRsp'), head.packet_id)
        return
    st.d['supply_next'] = now + SUPPLY_INTERVAL_MS
    st.mark()
    rsp.nextRewardTime = st.d['supply_next']
    economy.grant(st, SUPPLY_REWARD)
    for iid, num in SUPPLY_REWARD:
        rsp.items.append(economy.make_detail(iid, num))
    sess.send(1894, rsp, head.packet_id)
    sess.log('supply box claimed')
    await sess.push(1400, economy.push_pack(st))


# ---------------- 邮件 ----------------
def _seed_mail(st):
    mails = st.d.setdefault('mails', [])
    if mails:
        return
    mails.append({
        'id': 1, 'model': 1, 'state': 0, 'sender': '开放空间',
        'time': economy.now_ms(), 'ctype': 1,
        'title': '欢迎来到开放空间', 'content': '这是本地服务器，祝你玩得开心！',
        'reward': [['101', '100000']],
    })
    st.mark()


def _mail_msg(m):
    mb = gwnet.new_message('MailBriefData')
    mb.mail_id = int(m['id'])
    mb.model_id = int(m['model'])
    mb.mail_state = int(m['state'])
    mb.sender = m['sender']
    mb.send_time = int(m['time'])
    mb.content_type = int(m['ctype'])
    mb.title = m['title']
    mb.content = m['content']
    mb.overdueDay = 30
    for iid, num in m.get('reward', []):
        mb.reward.append(economy.make_detail(int(iid), int(num)))
    mb.is_questionnaire = False
    mb.collect_status = 1
    mb.is_gem_duel = False
    return mb


@on(1121)
async def h_get_mails(sess, head, msg):
    st = sess.state
    _seed_mail(st)
    rsp = gwnet.new_message('GetMailsRsp')
    rsp.status = gwnet.STATUS_OK
    for m in st.d['mails']:
        rsp.mails.append(_mail_msg(m))
    sess.send(1122, rsp, head.packet_id)


@on(1125)
async def h_operate_mails(sess, head, msg):
    st = sess.state
    _seed_mail(st)
    op = int(msg.operate_type)
    mid = int(msg.mail_id or 0)
    rsp = gwnet.new_message('OperateMailsRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.operate_type = op
    rsp.collect_status = 1
    mails = st.d['mails']
    if op == 1:  # READ
        for m in mails:
            if m['id'] == mid and m['state'] == 0:
                m['state'] = 1
        st.mark()
    elif op == 3:  # DELETE_ALL_READED
        keep, deleted = [], []
        for m in mails:
            if m['state'] == 1:
                deleted.append(m['id'])
            else:
                keep.append(m)
        st.d['mails'] = keep
        st.mark()
        for d in deleted:
            rsp.deleted_mail_ids.append(d)
    elif op == 4 or op == 5:  # CLAIM_ALL / CLAIM
        target = mails if op == 4 else [m for m in mails if m['id'] == mid]
        for m in target:
            if m['state'] == 3:
                continue
            for iid, num in m.get('reward', []):
                economy.grant(st, [(int(iid), int(num))])
                rsp.claim_result.append(economy.make_detail(int(iid), int(num)))
            m['state'] = 3
        st.mark()
        sess.log('mail claim op=%d' % op)
    for m in st.d['mails']:
        rsp.mails.append(_mail_msg(m))
    sess.send(1126, rsp, head.packet_id)
    await sess.push(1400, economy.push_pack(st))


# ---------------- 宝箱 ----------------
TREASURE_LOOT = [
    (101, 300, 1200),   # 金币
    (102, 20, 80),      # 星石
    (103, 5, 20),       # 水晶
    (190, 1, 2),        # 经验书
    (191, 1, 2),
    (104, 1, 1),        # 招募券
    (10, 20, 60),       # 基础材料
    (11, 10, 30),
]


def _treasure_roll(st, count):
    """宝箱奖励：混合货币/材料/经验书/招募券，不再只出经验。"""
    granted = []
    for _ in range(count):
        iid, lo, hi = random.choice(TREASURE_LOOT)
        num = random.randint(lo, hi)
        economy.grant(st, [(iid, num)])
        granted.append((iid, num))
    return granted


@on(1745)
async def h_treasure_open(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('TreasureBoxOpenRsp')
    rsp.status = gwnet.STATUS_OK
    granted = _treasure_roll(st, 2)
    for iid, num in granted:
        rsp.items.append(economy.make_detail(iid, num))
    rsp.nextRefreshTime = economy.now_ms() + 60000
    sess.send(1746, rsp, head.packet_id)
    sess.log('treasure box opened (type=%s idx=%s) -> %s' % (msg.boxType, msg.treasureBoxIndex, granted))
    await sess.push(1400, economy.pack_abs(st, [i for i, _ in granted]))


@on(1747)
async def h_treasure_pickup(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('TreasureBoxPickupRsp')
    rsp.status = gwnet.STATUS_OK
    granted = _treasure_roll(st, 1)
    for iid, num in granted:
        rsp.items.append(economy.make_detail(iid, num))
    sess.send(1748, rsp, head.packet_id)
    await sess.push(1400, economy.pack_abs(st, [i for i, _ in granted]))


# ---------------- 采集 ----------------
@on(1751)
async def h_gather(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('GatherRsp')
    rsp.status = gwnet.STATUS_OK
    g = msg.gatherItem
    reward_id = int(g.Reward)          # 客户端直接给 GatherReward.ID（不是 Gather 组 ID）
    obj_index = int(g.Index)           # 场景采集物唯一索引，必须在 Rsp.index 原样回显
    entries = configs.gather_reward_by_reward_id(reward_id)
    if not entries:
        # 兼容旧格式：Reward 是 Gather 组 ID
        entries = configs.gather_reward(reward_id)
    if not entries:
        sess.log('gather FAILED reward=%s index=%s lucky=%s' % (reward_id, obj_index, g.isLucky))
        sess.send(1752, _err('GatherRsp'), head.packet_id)
        return
    lucky = bool(g.isLucky)
    pick_from = [e for e in entries if bool(e.get('Lucky')) == lucky] or entries
    picked = random.choice(pick_from)
    iid = int(picked['ItemID'] if 'ItemID' in picked else picked['itemId'])
    num = int(picked.get('Count') or picked.get('count') or 1)
    economy.grant(st, [(iid, num)])
    rsp.items.append(economy.make_detail(iid, num))
    rsp.index = obj_index             # 关键：客户端按这个 index 移除采集物
    rsp.itemLevel = 1
    gg = rsp.groupGatherLimit
    gg.gatherGroupId = reward_id
    gg.gatherLimit.gatherType = 5
    gg.gatherLimit.gatherNum = 1
    gg.gatherLimit.gatherLimitNum = 9999
    gg.gatherLimit.luckyGatherLimitNum = 9999
    sl = rsp.sceneGatherLimit
    sl.sceneId = int(st.d.get('scene_id', 9999))
    l2 = sl.gatherLimits.add()
    l2.gatherType = 5
    l2.gatherNum = 1
    l2.gatherLimitNum = 9999
    l2.luckyGatherLimitNum = 9999
    sess.send(1752, rsp, head.packet_id)
    sess.log('gather reward=%d index=%d lucky=%s -> item %d x%d' % (reward_id, obj_index, lucky, iid, num))
    await sess.push(1400, economy.push_pack(st, changed=[(iid, st.item_count(iid))]))


# ---------------- 钓鱼 ----------------
@on(1397)
async def h_fishing(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('FishingRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.isCancel = bool(msg.is_cancel)
    if not msg.is_cancel:
        economy.grant(st, [(FISH_ITEM, 1)])
        fr = rsp.fishingEventResult
        fr.costEndurance = 1
        ev = fr.fishingEventList.add()
        ev.ID = 1
        ev.index = 1
        fr.costTime = 5
        fi = fr.fishInfos.add()
        fi.ID = FISH_ITEM
        fi.length = random.randint(15, 45)
        sess.log('fishing -> fish %d' % FISH_ITEM)
    sess.send(1398, rsp, head.packet_id)
    await sess.push(1400, economy.push_pack(st))


# ---------------- 宠物 ----------------
# 宠物 = 背包里的宠物道具（NewBagItemTag=56）+ 一条稳定的实例记录。
# 老存档只有 st.d['pets']（去重后的道具 ID 列表），启动时迁移成实例。
PET_INST = 'pet_instances'
PET_NEXT = 'pet_next_instance'
PET_SEED = 12
PET_MAX_NAME = 12


def _pet_cfg(item_id):
    try:
        return configs.by_id('pet', 'Pet').get(int(item_id)) or {}
    except Exception:
        return {}


def _pet_star(item_id):
    try:
        return max(1, min(4, int(_pet_cfg(item_id).get('Rarity') or 1)))
    except Exception:
        return 1


def _pet_sync_ids(st):
    """同步老的 pets（道具 ID 去重列表），兼容旧代码/老存档。"""
    seen = []
    for inst in st.d.get(PET_INST) or []:
        iid = int(inst.get('item_id') or 0)
        if iid > 0 and iid not in seen:
            seen.append(iid)
    st.d['pets'] = seen


def _pet_make(st, item_id, **kw):
    item_id = int(item_id)
    inst = {
        'instance_id': 0, 'item_id': item_id, 'name': '', 'level': 1,
        'star': _pet_star(item_id), 'nature_id': 110, 'integrity_id': 100000,
        'catch_scene_id': int(st.d.get('scene_id') or 9999), 'catch_area_id': 0,
        'catch_time': int(time.time()), 'size': random.randint(20, 100),
        'weight': random.randint(20, 100), 'badge_ids': [],
    }
    inst.update(kw)
    return inst


def _pet_list(st, seed=False):
    """取实例列表；老存档迁移；seed=True 时空存档送 12 只基础宠物。"""
    d = st.d
    xs = d.get(PET_INST)
    if isinstance(xs, list):
        for inst in xs:
            inst.setdefault('name', '')
            inst.setdefault('level', 1)
            inst.setdefault('star', _pet_star(inst.get('item_id')))
            inst.setdefault('nature_id', 110)
            inst.setdefault('integrity_id', 100000)
            inst.setdefault('catch_scene_id', 9999)
            inst.setdefault('catch_area_id', 0)
            inst.setdefault('catch_time', int(time.time()))
            inst.setdefault('size', random.randint(20, 100))
            inst.setdefault('weight', random.randint(20, 100))
            inst.setdefault('badge_ids', [])
        _pet_sync_ids(st)
        return xs
    xs = []
    d[PET_INST] = xs
    old = d.get('pets')
    src = [int(x) for x in old if str(x).lstrip('-').isdigit()] if isinstance(old, list) else []
    if not src and seed:
        src = [int(r['ID']) for r in configs.rows('pet', 'Pet')[:PET_SEED]]
    for iid in src:
        inst = _pet_make(st, iid)
        inst['instance_id'] = len(xs) + 1
        xs.append(inst)
    d[PET_NEXT] = len(xs) + 1
    _pet_sync_ids(st)
    st.mark()
    return xs


def _pet_next_id(st, xs):
    used = {int(x.get('instance_id') or 0) for x in xs}
    iid = int(st.d.get(PET_NEXT) or 0)
    if iid <= 0:
        iid = (max(used) if used else 0) + 1
    while iid in used:
        iid += 1
    st.d[PET_NEXT] = iid + 1
    return iid


def _pet_add(st, item_id, **kw):
    xs = _pet_list(st)
    inst = _pet_make(st, item_id, **kw)
    inst['instance_id'] = _pet_next_id(st, xs)
    xs.append(inst)
    _pet_sync_ids(st)
    st.mark()
    return inst


def _pet_find(st, iid):
    iid = int(iid or 0)
    for inst in _pet_list(st):
        if int(inst.get('instance_id') or 0) == iid:
            return inst
    return None


def _pet_fill(pm, inst):
    pm.itemId = int(inst.get('item_id') or 0)
    pm.instance_id = int(inst.get('instance_id') or 0)
    pm.name = str(inst.get('name') or '')
    pm.level = int(inst.get('level') or 1)
    pm.star = int(inst.get('star') or 1)
    pm.natureId = int(inst.get('nature_id') or 110)
    pm.special_color = bool(inst.get('special_color'))
    pm.integrity_id = int(inst.get('integrity_id') or 100000)
    pm.catch_scene_id = int(inst.get('catch_scene_id') or 9999)
    pm.catch_area_id = int(inst.get('catch_area_id') or 0)
    pm.catch_time = int(inst.get('catch_time') or 0)
    pm.size = int(inst.get('size') or 0)
    pm.weight = int(inst.get('weight') or 0)
    for bid in (inst.get('badge_ids') or []):
        try:
            pm.badge_ids.append(int(bid))
        except Exception:
            pass


def _pet_release_reward(inst):
    """放生奖励：Pet.ReleaseReward 里随机一档，按星级取该档 count=1..4 的条目。"""
    cfg = _pet_cfg(inst.get('item_id'))
    sheets = []
    for x in (cfg.get('ReleaseReward') or []):
        try:
            if int(x) > 0:
                sheets.append(int(x))
        except Exception:
            continue
    if sheets:
        try:
            sheet = configs.by_id('pet', 'ReleaseReward').get(random.choice(sheets)) or {}
            entries = sheet.get('ReleaseRewardItem') or []
            if entries:
                star = max(1, min(len(entries), int(inst.get('star') or 1)))
                e = entries[star - 1]
                iid = int(e.get('ReleaseRewardID') or 0)
                num = int(e.get('ReleaseRewardCount') or 1)
                if iid > 0 and num > 0:
                    return iid, num
        except Exception:
            pass
    return 200101003, 1


@on(4539)
async def h_get_pet(sess, head, msg):
    st = sess.state
    pets = _pet_list(st, seed=True)
    rsp = gwnet.new_message('GetPetRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.totalNum = len(pets)
    lo = max(0, int(msg.startIndex or 0))
    hi = int(msg.endIndex or 0)
    if hi <= 0:
        hi = lo + 20
    hi = min(hi, len(pets))
    rsp.endIndex = max(lo, hi)
    for inst in pets[lo:hi]:
        _pet_fill(rsp.pets.add(), inst)
    sess.send(4540, rsp, head.packet_id)
    sess.log('pet list -> %d/%d (start=%d end=%d)' % (
        len(rsp.pets), len(pets), lo, rsp.endIndex))


@on(4531)
async def h_pet_capture(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('PetCaptureRsp')
    rsp.status = gwnet.STATUS_OK
    mid = int(msg.monster_id)
    hp, mx = float(msg.hp), float(msg.max_hp or 1)
    p = 1.0 if hp <= 0 else 0.35 + 0.45 * max(0.0, min(1.0, 1 - hp / mx))
    ok = random.random() < p
    mon = configs.by_id('monster', 'MonsterCharacterData').get(mid)
    pet_item = int(mon['PetID']) if mon and mon.get('PetID') else 0
    rsp.success = bool(ok and pet_item)
    if rsp.success:
        inst = _pet_add(st, pet_item,
                        catch_scene_id=int(st.d.get('scene_id') or 9999),
                        catch_area_id=int(getattr(msg, 'catch_area_id', 0) or 0),
                        star=_pet_star(pet_item))
        economy.grant(st, [(pet_item, 1)])
        it = rsp.items.add()
        it.CopyFrom(economy.make_detail(pet_item, 1))
        _pet_fill(it.mainItem.pet, inst)
        sess.log('pet captured: monster %d -> item %d instance %d' % (
            mid, pet_item, inst['instance_id']))
    sess.send(4532, rsp, head.packet_id)
    await sess.push(1400, economy.push_pack(st))


@on(4541)
async def h_change_pet(sess, head, msg):
    """切换出战宠物。客户端 PlayerSystem.OnChangePetRsp 不检查 status，
    直接读 rsp.petInstanceId 写进玩家模型。"""
    st = sess.state
    pid = int(msg.pet_instance_id or 0)
    rsp = gwnet.new_message('ChangePetRsp')
    if pid != 0 and _pet_find(st, pid) is None:
        rsp.status = 1811        # PET_NOT_FOUND
        rsp.pet_instance_id = 0
    else:
        rsp.status = gwnet.STATUS_OK
        rsp.pet_instance_id = pid
        st.d['active_pet_instance'] = pid
        st.mark()
    sess.send(4542, rsp, head.packet_id)
    sess.log('change pet -> instance %d status=%d' % (pid, rsp.status))


@on(4533)
async def h_pet_rename(sess, head, msg):
    st = sess.state
    pid = int(msg.pet_instance_id or 0)
    name = str(msg.name or '').strip()
    rsp = gwnet.new_message('PetRenameRsp')
    rsp.pet_instance_id = pid
    inst = _pet_find(st, pid)
    if inst is None:
        rsp.status = 1811
    elif len(name) > PET_MAX_NAME or any(ord(c) < 32 for c in name):
        rsp.status = 2
    else:
        inst['name'] = name
        rsp.status = gwnet.STATUS_OK
        rsp.name = name
        st.mark()
        sess.log('pet rename %d -> %r' % (pid, name))
    sess.send(4534, rsp, head.packet_id)


@on(4535)
async def h_pet_decompose(sess, head, msg):
    """放生：删除实例 + 消耗背包里的宠物道具 + 按配置发放分解材料。"""
    st = sess.state
    ids = []
    for x in msg.pet_instance_ids:
        try:
            ids.append(int(x))
        except Exception:
            continue
    rsp = gwnet.new_message('PetDecomposeRsp')
    if not ids or len(set(ids)) != len(ids):
        rsp.status = 2
        sess.send(4536, rsp, head.packet_id)
        return
    found = []
    for iid in ids:
        inst = _pet_find(st, iid)
        if inst is None:
            rsp.status = 1811
            sess.send(4536, rsp, head.packet_id)
            return
        found.append(inst)
    active = int(st.d.get('active_pet_instance') or 0)
    if active in ids:
        rsp.status = 2
        sess.send(4536, rsp, head.packet_id)
        return
    xs = _pet_list(st)
    rewards = {}
    used_items = []
    for inst in found:
        iid, num = _pet_release_reward(inst)
        rewards[iid] = rewards.get(iid, 0) + num
        used_items.append(int(inst.get('item_id') or 0))
        xs.remove(inst)
        rsp.pet_instance_ids.append(int(inst['instance_id']))
    for item_id in used_items:
        if item_id > 0 and st.item_count(item_id) > 0:
            economy.spend(st, item_id, 1)
    _pet_sync_ids(st)
    rsp.status = gwnet.STATUS_OK
    details = economy.grant(st, sorted(rewards.items()))
    for d in details:
        rsp.items.append(d)
    st.mark()
    changed = list(used_items) + list(rewards.keys())
    sess.send(4536, rsp, head.packet_id)
    await sess.push(1400, economy.pack_abs(st, changed))
    sess.log('pet decompose %s -> %s' % (ids, rewards))


# ---------------- 区域升级 ----------------
@on(1905)
async def h_area_level_up(sess, head, msg):
    st = sess.state
    aid = int(msg.areaId)
    rsp = gwnet.new_message('AreaLevelUpRsp')
    rsp.status = gwnet.STATUS_OK
    lv = int(st.d.setdefault('areas', {}).get(str(aid), 1))
    cost = 1000 * lv
    if not st.spend(101, cost):
        sess.send(1906, _err('AreaLevelUpRsp'), head.packet_id)
        return
    st.d['areas'][str(aid)] = lv + 1
    st.mark()
    ar = rsp.area
    ar.areaId = aid
    ar.areaState = 1
    ar.level = lv + 1
    sess.send(1906, rsp, head.packet_id)
    sess.log('area %d -> lv %d' % (aid, lv + 1))
    await sess.push(1400, economy.push_pack(st))
