# -*- coding: utf-8 -*-
"""个人资料 / 等级奖励 / 世界等级 / 头像 / 教程 / 体力 / 互动动作

全部配置驱动（configs.level / configs.head / globalconfig），状态存 PlayerState.d。
对应协议（out/msgid_table.csv）：
  1511 ChangeNickName    1513 ChangeSign      1515 ChangeHead
  1517 ChangePhoneBack   1521 ChangePlayerSex 1523 WorldLevelAchieveList
  1525 UnlockWorldLevel  1527 ChangeWorldLevel 1529 UnlockHeadList
  1531 PlayerLevelReward 1539 ChangePhoneCase  1589 Tutorial
  1621 PlayerVitality    1623 PlayerVitalityBuy
  1911 PopEmoji          1999 Clap            2003 ThrowDice
  2313 ChangeIsHideBirthday 2317 ChangeHideType
"""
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
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(1, (_R + r'/out/server_skel'))
import gwnet, configs, economy, stage_unlock
from . import on

VITALITY_ITEM = 180          # 活力道具（state.default_state 已发 500）
LEVEL_REWARD_POOL = 999999999
LEVEL_REWARD_FALLBACK = [(101, 2000), (103, 100)]


def _d(st):
    return st.d


def _int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


# ---------------- 昵称 / 签名 / 头像 / 手机壳 ----------------
@on(1511)
async def h_change_nickname(sess, head, msg):
    st = sess.state
    name = (msg.nickName or '').strip()
    rsp = gwnet.new_message('ChangeNickNameRsp')
    if len(name) < 2 or len(name) > 12:
        rsp.status = gwnet.STATUS_FAIL
        sess.send(1512, rsp, head.packet_id)
        return
    st.d['name'] = name
    if msg.birthday:
        st.d['birthday'] = msg.birthday
    rsp.status = gwnet.STATUS_OK
    rsp.nickName = name
    rsp.renameAllowTime = 0
    st.mark()
    sess.send(1512, rsp, head.packet_id)
    sess.log('nickname -> %s' % name)


@on(1513)
async def h_change_sign(sess, head, msg):
    st = sess.state
    st.d['sign'] = msg.sign or ''
    st.mark()
    rsp = gwnet.new_message('ChangeSignRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.sign = st.d['sign']
    sess.send(1514, rsp, head.packet_id)


@on(1515)
async def h_change_head(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('ChangeHeadRsp')
    hid = _int(msg.head)
    if hid not in configs.head_ids():
        rsp.status = gwnet.STATUS_FAIL
        sess.send(1516, rsp, head.packet_id)
        return
    st.d['head'] = hid
    st.mark()
    rsp.status = gwnet.STATUS_OK
    rsp.head = hid
    sess.send(1516, rsp, head.packet_id)


@on(1517)
async def h_change_phone_background(sess, head, msg):
    st = sess.state
    val = _int(msg.phoneBackground)
    if val <= 0:
        rsp = gwnet.new_message('ChangePhoneBackgroundRsp')
        rsp.status = gwnet.STATUS_FAIL
        sess.send(1518, rsp, head.packet_id)
        return
    st.d['phone_background'] = val
    st.mark()
    rsp = gwnet.new_message('ChangePhoneBackgroundRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.phoneBackground = val
    sess.send(1518, rsp, head.packet_id)


@on(1539)
async def h_change_phone_case(sess, head, msg):
    st = sess.state
    st.d['phone_case'] = _int(msg.phoneCase)
    st.mark()
    rsp = gwnet.new_message('ChangePhoneCaseRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.phoneCase = st.d['phone_case']
    sess.send(1540, rsp, head.packet_id)


@on(1521)
async def h_change_sex(sess, head, msg):
    st = sess.state
    sex = _int(msg.sex, 1)
    if sex not in (1, 2):
        sex = 1
    st.d['sex'] = sex
    st.mark()
    rsp = gwnet.new_message('ChangePlayerSexRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.sex = sex
    sess.send(1522, rsp, head.packet_id)


@on(2313)
async def h_change_hide_birthday(sess, head, msg):
    st = sess.state
    st.d['is_hide_birthday'] = not bool(st.d.get('is_hide_birthday', False))
    st.mark()
    rsp = gwnet.new_message('ChangeIsHideBirthdayRsp')
    rsp.status = gwnet.STATUS_OK
    sess.send(2314, rsp, head.packet_id)


@on(2317)
async def h_change_hide_type(sess, head, msg):
    st = sess.state
    st.d['hide_value'] = _int(msg.hide_type)
    st.mark()
    rsp = gwnet.new_message('ChangeHideTypeRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.hide_value = st.d['hide_value']
    sess.send(2318, rsp, head.packet_id)


# ---------------- 头像列表 ----------------
@on(1529)
async def h_unlock_head_list(sess, head, msg):
    rsp = gwnet.new_message('UnlockHeadListRsp')
    rsp.status = gwnet.STATUS_OK
    for hid in configs.head_ids(only_show=True):
        rsp.heads.append(hid)
    sess.send(1530, rsp, head.packet_id)


# ---------------- 玩家等级奖励 ----------------
def _level_reward_items():
    try:
        if economy.roll_reward_pool(LEVEL_REWARD_POOL):
            return economy.roll_reward_pool(LEVEL_REWARD_POOL)
    except Exception:
        pass
    return list(LEVEL_REWARD_FALLBACK)


@on(1531)
async def h_player_level_reward(sess, head, msg):
    st = sess.state
    lv = _int(msg.level)
    rsp = gwnet.new_message('PlayerLevelRewardRsp')
    rsp.level = lv
    claimed = st.d.setdefault('level_rewards', [])
    row = configs.player_level_row(lv)
    if not row or lv in claimed or lv > _int(st.d.get('player_level', 1)):
        rsp.status = gwnet.STATUS_FAIL
        sess.send(1532, rsp, head.packet_id)
        return
    claimed.append(lv)
    items = _level_reward_items()
    economy.grant(st, items)
    for iid, num in items:
        rsp.items.append(economy.make_detail(iid, num))
    rsp.status = gwnet.STATUS_OK
    st.mark()
    sess.send(1532, rsp, head.packet_id)
    sess.log('player level reward %d -> %s' % (lv, items))
    await sess.push(1400, economy.pack_abs(st, [i for i, _ in items]))


# ---------------- 世界等级 ----------------
# 客户端把 Achieve.count 当作「当前进度」，跟 Achieve.CountParam（目标值）比较，
# count >= CountParam 才画勾。旧实现统一发 1：
#   * 副本条件目标 1 → 假勾；
#   * 玩家等级条件目标 35 → 不勾；
# 于是「条件看起来只差等级」，按钮永远是灰色的「未激活」。
# 世界等级的等级值一律是 Level 字段（1..5），不是配置行 ID（ID1 是占位行）。
_ACHIEVE_COND_DUNGEON_PASS = 6
_ACHIEVE_COND_PLAYER_LV = 36


def _world_achieves():
    """世界等级达成条件（level.WorldLevel[*].WorldLevelInfo[].AchieveID）。"""
    out = []
    for r in configs.world_level_rows():
        for info in r.get('WorldLevelInfo') or []:
            aid = _int(info.get('AchieveID'))
            if aid:
                out.append(aid)
    return out


def _world_achieve_cfg(aid):
    return configs.by_id('achieve', 'Achieve').get(_int(aid)) or {}


def _world_achieve_target(aid):
    return max(1, _int(_world_achieve_cfg(aid).get('CountParam'), 1))


def _world_achieve_count(st, aid, all_done):
    """单条达成条件的当前进度（0..目标值）。"""
    target = _world_achieve_target(aid)
    if all_done:
        return target
    cfg = _world_achieve_cfg(aid)
    typ = _int(cfg.get('NewAchieveCondition'))
    if typ == _ACHIEVE_COND_PLAYER_LV:
        return max(0, min(target, _int(st.d.get('player_level'), 1)))
    if typ == _ACHIEVE_COND_DUNGEON_PASS:
        # 本地端没有副本结算协议（1335/1339），只认存档里显式记录的通关。
        # 以后若接入副本，把记录写成 dungeon_clears{str(副本ID): ...} 即可。
        params = cfg.get('Param') or []
        did = _int(params[0]) if isinstance(params, (list, tuple)) and params else 0
        clears = st.d.get('dungeon_clears') or {}
        if did and isinstance(clears, dict):
            rec = clears.get(str(did), clears.get(did))
            if rec:
                return min(target, int(rec) if isinstance(rec, int) else 1)
        return 0
    return 0


def _world_level_done(st, row, all_done):
    """该世界等级的所有达成条件是否完成。"""
    if all_done:
        return True
    for info in row.get('WorldLevelInfo') or []:
        aid = _int(info.get('AchieveID'))
        if aid and _world_achieve_count(st, aid, False) < _world_achieve_target(aid):
            return False
    return True


def _normal_world_levels(st):
    """存档里的已解锁等级：只保留配置内等级，且 1 永远可用。"""
    max_lv = configs.world_level_max()
    try:
        vals = st.d.get('unlocked_world_levels')
    except Exception:
        vals = None
    if not isinstance(vals, (list, tuple, set)):
        vals = [1]
    out = {1}
    for x in vals:
        lv = _int(x)
        if 1 <= lv <= max_lv:
            out.add(lv)
    return sorted(out)


@on(1523)
async def h_world_level_achieve_list(sess, head, msg):
    st = sess.state
    all_done = stage_unlock.effective('world_levels_all', st)
    rsp = gwnet.new_message('WorldLevelAchieveListRsp')
    rsp.status = gwnet.STATUS_OK
    for aid in _world_achieves():
        a = rsp.achieves.add()
        a.achieveId = aid
        a.count = _world_achieve_count(st, aid, all_done)
    # 存档里只保存真实解锁过的等级；「世界等级全解锁」只是本次下发的视图，
    # 关闭开关后重新登录会回到已有进度（不会把 2..5 写死进存档）。
    unlocked = _normal_world_levels(st)
    if all_done:
        unlocked = list(range(1, configs.world_level_max() + 1))
    for wl in unlocked:
        rsp.unlockWorldLevels.append(wl)
    # 旧版本可能按行 ID 存过 world_level（最大 6）；超出 1..5 的收敛回 1。
    cur = _int(st.d.get('world_level'), 1)
    if not (1 <= cur <= configs.world_level_max()):
        st.d['world_level'] = 1
        st.mark()
    sess.send(1524, rsp, head.packet_id)


@on(1525)
async def h_unlock_world_level(sess, head, msg):
    st = sess.state
    wl = _int(msg.world_level)
    rsp = gwnet.new_message('UnlockWorldLevelRsp')
    rsp.world_level = wl
    row = configs.world_level_row(wl)
    all_done = stage_unlock.effective('world_levels_all', st)
    if not row or not _world_level_done(st, row, all_done):
        rsp.status = gwnet.STATUS_FAIL
        sess.send(1526, rsp, head.packet_id)
        return
    unlocked = _normal_world_levels(st)
    if wl not in unlocked:
        unlocked.append(wl)
        unlocked.sort()
        st.d['unlocked_world_levels'] = unlocked
        st.mark()
    rsp.status = gwnet.STATUS_OK
    sess.send(1526, rsp, head.packet_id)
    sess.log('world level %d unlocked' % wl)


@on(1527)
async def h_change_world_level(sess, head, msg):
    st = sess.state
    wl = _int(msg.world_level)
    rsp = gwnet.new_message('ChangeWorldLevelRsp')
    rsp.world_level = wl
    row = configs.world_level_row(wl)
    all_done = stage_unlock.effective('world_levels_all', st)
    unlocked = _normal_world_levels(st)
    if not row or (wl not in unlocked and not all_done):
        rsp.status = gwnet.STATUS_FAIL
        sess.send(1528, rsp, head.packet_id)
        return
    # 显式激活过的等级属于玩家选择，落盘保存（与其它解锁项「不回收」一致）。
    if wl not in unlocked:
        unlocked.append(wl)
        unlocked.sort()
        st.d['unlocked_world_levels'] = unlocked
    st.d['world_level'] = wl
    st.mark()
    rsp.status = gwnet.STATUS_OK
    sess.send(1528, rsp, head.packet_id)
    sess.log('world level -> %d' % wl)


# ---------------- 教程 ----------------
@on(1589)
async def h_tutorial(sess, head, msg):
    st = sess.state
    tid = _int(msg.tutorial_id)
    done = st.d.setdefault('tutorials', {})
    if tid:
        done[str(tid)] = msg.tutorial_name or ''
        st.mark()
    rsp = gwnet.new_message('TutorialRsp')
    rsp.status = gwnet.STATUS_OK
    sess.send(1590, rsp, head.packet_id)


# ---------------- 体力 ----------------
@on(1621)
async def h_player_vitality(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('PlayerVitalityRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.vitalityBuyNum = _int(st.d.get('vitality_buy_num', 0))
    cnt = st.item_count(VITALITY_ITEM)
    if cnt:
        rsp.items.append(economy.make_detail(VITALITY_ITEM, cnt, False))
    sess.send(1622, rsp, head.packet_id)


@on(1623)
async def h_player_vitality_buy(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('PlayerVitalityBuyRsp')
    n = _int(st.d.get('vitality_buy_num', 0))
    cost = (101, 500 * (n + 1))
    if st.item_count(cost[0]) < cost[1]:
        rsp.status = gwnet.STATUS_FAIL
        rsp.vitalityBuyNum = n
        sess.send(1624, rsp, head.packet_id)
        return
    st.spend(cost[0], cost[1])
    st.d['vitality_buy_num'] = n + 1
    gain = [(VITALITY_ITEM, 100)]
    economy.grant(st, gain)
    st.mark()
    rsp.status = gwnet.STATUS_OK
    rsp.vitalityBuyNum = n + 1
    for iid, num in gain:
        rsp.items.append(economy.make_detail(iid, num))
    sess.send(1624, rsp, head.packet_id)
    await sess.push(1400, economy.pack_abs(st, [cost[0]] + [i for i, _ in gain]))


# ---------------- 互动动作 ----------------
@on(1911)
async def h_pop_emoji(sess, head, msg):
    rsp = gwnet.new_message('PopEmojiRsp')
    rsp.status = gwnet.STATUS_OK
    sess.send(1912, rsp, head.packet_id)


@on(1999)
async def h_clap(sess, head, msg):
    rsp = gwnet.new_message('ClapRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.movementId = _int(msg.movementId)
    rsp.isCancel = bool(msg.isCancel)
    sess.send(2000, rsp, head.packet_id)


@on(2003)
async def h_throw_dice(sess, head, msg):
    rsp = gwnet.new_message('ThrowDiceRsp')
    rsp.status = gwnet.STATUS_OK
    sess.send(2004, rsp, head.packet_id)
