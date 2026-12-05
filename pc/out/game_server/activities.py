# -*- coding: utf-8 -*-
"""活动 / 小游戏 —— 活动表解析 + 登录通知构造。

客户端活动面板不是靠点开时发请求拉数据，而是登录后由服务端主动下发：

  1982 ActivityChangeNotice        活动图标开关
  1984 ActivitySignInDataNotice    七日签到
  1990 ActivityQuestDataNotice     七日任务
  1994 ActivityRegularDataNotice   常规活动
  2124 ActivityGiftDataNotice      活动礼包
  2138 ActivityBattlePassInfoNotice 通行证
  2251 ActivityInviteNotice        邀请
  2634 ActivityTurntableDataNotice 转盘
  1720 AchieveNotice               活动任务进度（客户端 ConditionSystem 的数据源）

本模块只负责「读配置 -> 构造自然数据」；领取类请求在 handlers/activity.py。
所有 activityId 都是 Activity.json 的 ID 列；各类型配置表用 Activity.json 的
ActivityID 列反查（例如 260610020 -> ActivitySign 2006）。

默认行为（面板「活动全开」）：
  * 忽略 Activity.json 的日期，下发全部 193 个活动；
  * 签到按最大天数、七日任务按最后一天、通行证按满级构造，进来即可领；
  * 单个活动的强制开/关/自定义时间仍然优先。
关闭「活动全开」后按配置日期筛选，并按实际经过天数计算进度。
"""
from __future__ import annotations

import datetime as _dt
import os
import threading
import time

import configs
import gwnet
import stage_unlock
import activity_override

OK = 1

TYPE_NAMES = {
    0: '七日任务',
    1: '七日签到',
    2: '活动礼包',
    3: '通行证',
    4: '常规活动',
    5: '运营活动',
    6: '转盘',
    7: '拼图',
    8: '邀请',
    9: '时装展',
    10: '邀请函',
    11: '回归',
    12: '堆叠',
    13: '锦鲤',
}

# 目前客户端有独立数据通知 / 领取协议的类型；9 只有本地时装展配置。
DATA_TYPES = {0, 1, 2, 3, 4, 6, 8}

_LOCK = threading.RLock()
_ROWS = None
_BY_ID = {}
_CFG = {}


def _int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _cfg_table(name, table):
    with _LOCK:
        key = (name.lower(), table.lower())
        if key not in _CFG:
            try:
                _CFG[key] = configs.by_id(name, table)
            except Exception:
                _CFG[key] = {}
        return _CFG[key]


def activity_rows():
    """Activity.json 全部行；按 Index/ID 排序（面板展示更接近官方顺序）。"""
    global _ROWS, _BY_ID
    with _LOCK:
        if _ROWS is None:
            try:
                rows = list(configs.rows('activity', 'Activity'))
            except Exception:
                rows = []
            rows.sort(key=lambda r: (_int(r.get('Index'), 999999), _int(r.get('ID'))))
            _ROWS = rows
            _BY_ID = {_int(r.get('ID')): r for r in rows if _int(r.get('ID')) > 0}
        return _ROWS


def row_by_id(aid):
    activity_rows()
    return _BY_ID.get(_int(aid))


def cfg_id(row):
    """活动行 -> 对应类型配置行 ID；没有 ActivityID 时回落到自身 ID。"""
    v = _int((row or {}).get('ActivityID'))
    return v if v > 0 else _int((row or {}).get('ID'))


def activity_type(row):
    return _int((row or {}).get('NewActivityType'))


def type_name(t):
    return TYPE_NAMES.get(_int(t), '活动')


def _text(table, sid):
    try:
        for r in configs.load('String_Simplified').get(table, {}).get('datas', []):
            if _int(r.get('ID')) == _int(sid):
                t = r.get('Text') or []
                return str(t[0]) if t else ''
    except Exception:
        pass
    return ''


def display_name(row):
    sid = _int((row or {}).get('TextID')) or _int((row or {}).get('ID'))
    return _text('StringActivity', sid) or ('活动 %s' % _int((row or {}).get('ID')))


# ---------------- 时间 ----------------
def _parse_dt(v):
    s = str(v or '').strip().replace('T', ' ')
    if not s:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M'):
        try:
            return _dt.datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def now_local():
    """GS_ACTIVITY_NOW 可固定面板/测试用的“当前时间”。"""
    s = os.environ.get('GS_ACTIVITY_NOW')
    if s:
        d = _parse_dt(s)
        if d is not None:
            return d
    return _dt.datetime.now()


def now_text(now=None):
    return (now or now_local()).strftime('%Y-%m-%d %H:%M:%S')


def _ms(d):
    return int(d.timestamp() * 1000) if d is not None else 0


def _native_live(opening, closing, now):
    if opening is not None and now < opening:
        return False
    if closing is not None and now > closing:
        return False
    return True


def _elapsed_days(opening, now):
    if opening is None:
        return 1
    delta = now - opening
    return max(1, int(delta.total_seconds() // 86400) + 1)


def resolve(row, now=None):
    """计算单个活动的有效状态。返回供通知 / 面板共用的 dict。"""
    now = now or now_local()
    aid = _int((row or {}).get('ID'))
    cfg = cfg_id(row)
    t = activity_type(row)
    cfg_op_s = str((row or {}).get('OpeningTime') or '')
    cfg_cl_s = str((row or {}).get('ClosingTime') or '')
    cfg_op = _parse_dt(cfg_op_s)
    cfg_cl = _parse_dt(cfg_cl_s)
    custom = activity_override.get_time(aid) if aid else None
    op_s = str((custom or {}).get('opening') or '') if custom is not None else cfg_op_s
    cl_s = str((custom or {}).get('closing') or '') if custom is not None else cfg_cl_s
    op = _parse_dt(op_s)
    cl = _parse_dt(cl_s)
    native = _native_live(op, cl, now)
    all_on = stage_unlock.activity_all_enabled()
    # 单活动自定义时间是一层限制：设置了就只看这组时间，不再被“活动全开”兜底。
    allow = native if custom is not None else (native or all_on)
    live, forced = activity_override.effective(aid, allow)
    return {
        'aid': aid,
        'cfg_id': cfg,
        'type': t,
        'type_name': type_name(t),
        'name': display_name(row),
        'text_id': _int((row or {}).get('TextID')),
        'icon': _int((row or {}).get('IconID')),
        'index': _int((row or {}).get('Index')),
        'live': bool(live),
        'native_live': bool(native),
        'forced': forced,
        'custom_time': custom is not None,
        'opening': op_s,
        'closing': cl_s,
        'cfg_opening': cfg_op_s,
        'cfg_closing': cfg_cl_s,
        'open_dt': op,
        'close_dt': cl,
        'all': bool(all_on),
        'has_data': t in DATA_TYPES,
        'row': row,
    }


def all_infos(now=None):
    now = now or now_local()
    return [resolve(r, now) for r in activity_rows()]


def visible_infos(now=None):
    return [i for i in all_infos(now) if i['live']]


def notice_times(info, now):
    """数据通知里的 openTime/closeTime（毫秒）。

    只要活动有效下发，就必须让 now 落在区间内：客户端部分面板
    （例如礼包 2124）会直接用这两个时间判断是否开放，配置表早已过期
    或没有时间时不能原样发送。
    """
    op = info.get('open_dt')
    cl = info.get('close_dt')
    if op is None or op > now:
        op = now - _dt.timedelta(days=1)
    if cl is None or cl < now:
        # 过期活动被「活动全开/强制开」拉起时，配置里的结束时间是过去，
        # 客户端会直接判定不开放。这里补一个合理的展示期，而不是 3650 天
        # （否则面板上会显示「剩余时间: 3649天」）。
        cl = now + _dt.timedelta(days=30)
    return _ms(op), _ms(cl)


def _notice_open_day(info, now, max_day=1):
    """签到 / 七日任务的开放天数；全开或强制开时直接给最后一天。"""
    if stage_unlock.activity_all_enabled() or info.get('forced') == 'open':
        return max(1, int(max_day))
    return max(1, min(int(max_day), _elapsed_days(info.get('open_dt'), now)))


# ---------------- 存档子结构 ----------------
def bucket(st, name):
    d = st.d.setdefault('activity', {})
    if not isinstance(d, dict):
        d = {}
        st.d['activity'] = d
    b = d.setdefault(name, {})
    if not isinstance(b, dict):
        b = {}
        d[name] = b
    return b


def record(st, name, aid):
    b = bucket(st, name)
    key = str(_int(aid))
    r = b.get(key)
    if not isinstance(r, dict):
        r = {}
        b[key] = r
    return r


# ---------------- 各类型通知 ----------------
def build_1982(ids, is_open):
    m = gwnet.new_message('ActivityChangeNotice')
    m.status = OK
    m.isOpen = bool(is_open)
    for aid in ids:
        if _int(aid) > 0:
            m.activityId.append(_int(aid))
    return m


def build_1984(st, infos, now):
    signs = _cfg_table('activitysign', 'ActivitySign')
    m = gwnet.new_message('ActivitySignInDataNotice')
    m.status = OK
    for info in infos:
        if info['type'] != 1:
            continue
        cfg = signs.get(info['cfg_id']) or {}
        days = []
        for it in (cfg.get('ActivitySignItem') or []):
            d = _int(it.get('Days'))
            if d > 0:
                days.append(d)
        if not days:
            continue
        rec = record(st, 'sign', info['aid'])
        mask = _int(rec.get('mask'))
        op_ms, cl_ms = notice_times(info, now)
        i = m.info.add()
        i.activityId = info['aid']
        i.openTime = op_ms
        i.closeTime = cl_ms
        i.loginDay = _notice_open_day(info, now, max(days))
        i.rewardId = mask
        i.initTime = int(time.time())
    return m


def _quest_cfg_for(info):
    if info['type'] != 0:
        return {}
    return _cfg_table('activityquest', 'ActivityQuest').get(info['cfg_id']) or {}


def build_1990(st, infos, now):
    m = gwnet.new_message('ActivityQuestDataNotice')
    m.status = OK
    for info in infos:
        cfg = _quest_cfg_for(info)
        items = cfg.get('ActivityQuestAchieveItems') or []
        if not items:
            continue
        rec = record(st, 'quest', info['aid'])
        daily = set(_int(x) for x in (rec.get('daily') or []))
        days = [_int(it.get('Days')) for it in items if _int(it.get('Days')) > 0]
        op_ms, cl_ms = notice_times(info, now)
        i = m.info.add()
        i.activityId = info['aid']
        i.openTime = op_ms
        i.closeTime = cl_ms
        i.progressReward = _int(rec.get('progress'))
        i.openDay = _notice_open_day(info, now, max(days) if days else 1)
        for it in items:
            aid = _int(it.get('AchieveID'))
            # rewardAchieve 是「已领取」列表：客户端 OnSevenDayQuestInfo
            # 会把这里每个 ID 对应的 ConditionData.state 置为 3。
            # 以前把未领取的塞进来，导致所有日常任务按钮都显示已领取/点不动。
            if aid > 0 and aid in daily:
                i.rewardAchieve.append(aid)
    return m


def _regular_pool_rows(pid):
    return _cfg_table('activityregular', 'ActivityRegularPool').get(_int(pid)) or {}


def regular_entries(cfg):
    """{poolType: [entry,...]}；poolType 1=每日 2=大奖池 3=随机池。"""
    out = {}
    for ptype, field in ((1, 'DailyPoolID'), (2, 'PoolID'), (3, 'RandomPoolID')):
        pid = _int(cfg.get(field))
        if pid > 0:
            out[ptype] = (_regular_pool_rows(pid).get('ActivityRegularPoolItem') or [])
    return out


def build_1994(st, infos, now):
    regulations = _cfg_table('activityregular', 'ActivityRegular')
    m = gwnet.new_message('ActivityRegularDataNotice')
    m.status = OK
    for info in infos:
        if info['type'] != 4:
            continue
        cfg = regulations.get(info['cfg_id']) or {}
        if not cfg:
            continue
        rec = record(st, 'regular', info['aid'])
        claimed = {
            1: set(_int(x) for x in (rec.get('daily') or [])),
            2: set(_int(x) for x in (rec.get('pool') or [])),
            3: set(_int(x) for x in (rec.get('random') or [])),
        }
        entries = regular_entries(cfg)
        op_ms, cl_ms = notice_times(info, now)
        i = m.info.add()
        i.activityId = info['aid']
        i.openTime = op_ms
        i.closeTime = cl_ms
        i.param1 = False
        for ptype, dst in ((1, i.dailyAchieve), (2, i.poolAchieve)):
            for it in entries.get(ptype) or []:
                aid = _int(it.get('AchieveID'))
                if aid <= 0:
                    continue
                a = dst.add()
                a.achieveId = aid
                a.isReward = aid in claimed[ptype]
        for it in entries.get(3) or []:
            aid = _int(it.get('AchieveID'))
            if aid > 0 and aid not in claimed[3]:
                a = i.dailyRefreshAchieve.add()
                a.achieveId = aid
                a.isReward = False
    return m


def build_2124(st, infos, now):
    gifts = _cfg_table('activitygift', 'ActivityGift')
    m = gwnet.new_message('ActivityGiftDataNotice')
    m.status = OK
    for info in infos:
        if info['type'] != 2:
            continue
        cfg = gifts.get(info['cfg_id']) or {}
        if not cfg:
            continue
        rec = record(st, 'gift', info['aid'])
        rewarded = set(_int(x) for x in (rec.get('rewarded') or []))
        op_ms, cl_ms = notice_times(info, now)
        i = m.info.add()
        i.activityId = info['aid']
        i.openTime = op_ms
        i.closeTime = cl_ms
        i.hasBuy = True
        for it in (cfg.get('ActivityGiftItem') or []):
            aid = _int(it.get('AchieveID'))
            if aid <= 0:
                continue
            if aid in rewarded:
                i.rewardedIdLst.append(aid)
            q = m.questInfoLst.add()
            q.achieveId = aid
            q.count = 1
    return m


def bp_level_rows(cfg):
    rows = list(cfg.get('BattlePassLevelUps') or [])
    rows.sort(key=lambda r: _int(r.get('Level')))
    return rows


def bp_max_level(cfg):
    rows = bp_level_rows(cfg)
    return max([_int(r.get('Level')) for r in rows] or [1])


def bp_step(cfg):
    rows = bp_level_rows(cfg)
    for r in rows:
        v = _int(r.get('Exp'))
        if v > 0:
            return v
    return 1000


def bp_progress(cfg, total_exp):
    """按 1000 exp/级计算当前等级（配置每级 Exp 相同）。"""
    total_exp = max(0, _int(total_exp))
    step = max(1, bp_step(cfg))
    mx = max(1, bp_max_level(cfg))
    level = min(mx, 1 + total_exp // step)
    cur = total_exp - (level - 1) * step
    if level >= mx:
        cur = min(step, total_exp - (mx - 1) * step)
    return level, max(0, cur), mx


def bp_default_total(cfg):
    """活动全开时，把通行证补到满级（只差最后一格）。"""
    return max(1, bp_max_level(cfg) - 1) * max(1, bp_step(cfg))


def bp_quest_rows(cfg):
    """通行证三类任务：返回 [(kind, quest_id, [ {AchieveID, Exp}, ... ])]。"""
    table = _cfg_table('battlepass', 'BattlePassQueset')
    out = []
    for kind, field in (('daily', 'DayQuestID'),
                        ('weekly', 'WeekQuestID'),
                        ('season', 'SeasonQuestID')):
        qid = _int(cfg.get(field))
        if qid <= 0:
            continue
        row = table.get(qid) or {}
        items = row.get('BattlePassQuesetItem') or []
        if items:
            out.append((kind, qid, items))
    return out


def build_2138(st, infos, now):
    passes = _cfg_table('battlepass', 'BattlePass')
    m = gwnet.new_message('ActivityBattlePassInfoNotice')
    m.status = OK
    seen_quests = set()
    for info in infos:
        if info['type'] != 3:
            continue
        cfg = passes.get(info['cfg_id']) or {}
        if not cfg:
            continue
        rec = record(st, 'battlepass', info['aid'])
        total = rec.get('total_exp')
        if total is None and stage_unlock.activity_all_enabled():
            total = bp_default_total(cfg)
        total = max(0, _int(total))
        level, cur, _mx = bp_progress(cfg, total)
        op_ms, cl_ms = notice_times(info, now)
        i = m.info.add()
        i.activityId = info['aid']
        i.openTime = op_ms
        i.closeTime = cl_ms
        i.level = level
        i.totalExp = total
        i.currentExp = cur
        i.weekExp = _int(rec.get('week_exp'))
        i.hasBuy = True
        for lv in (rec.get('free') or []):
            i.freeLvRewardLst.append(_int(lv))
        for lv in (rec.get('paid') or []):
            i.paymentLvRewardLst.append(_int(lv))
        for kind, dst in (('daily', i.dailyAchieveRewardLst),
                          ('weekly', i.weeklyAchieveRewardLst),
                          ('season', i.seasonAchieveRewardLst)):
            for aid in (rec.get(kind) or []):
                dst.append(_int(aid))
        for kind, _qid, items in bp_quest_rows(cfg):
            for it in items:
                aid = _int(it.get('AchieveID'))
                if aid <= 0 or aid in seen_quests:
                    continue
                seen_quests.add(aid)
                q = m.questInfoLst.add()
                q.achieveId = aid
                q.count = 1
    return m


def build_2251(st, infos, now):
    invites = _cfg_table('activityinvite', 'ActivityInvite')
    m = gwnet.new_message('ActivityInviteNotice')
    m.status = OK
    for info in infos:
        if info['type'] != 8:
            continue
        cfg = invites.get(info['cfg_id']) or {}
        if not cfg:
            continue
        rec = record(st, 'invite', info['aid'])
        op_ms, cl_ms = notice_times(info, now)
        i = m.info.add()
        try:
            i.base.activity_id = info['aid']
            i.base.open_time = op_ms
            i.base.close_time = cl_ms
            i.base.activity_type = 8
        except Exception:
            pass
        try:
            i.invited = 100
            i.invited_total = 100
            i.invite_code = str(getattr(st, 'uid', '') or info['aid'])
            i.been_invited = True
        except Exception:
            pass
        for cid in (rec.get('claimed') or []):
            i.rewarded_tasks.append(_int(cid))
    return m


def turntable_pool(cfg):
    pid = _int(cfg.get('TurntablePoolID'))
    return _cfg_table('activityturntable', 'TurntablePool').get(pid) or {}


def build_2634(st, infos, now):
    tables = _cfg_table('activityturntable', 'ActivityTurntable')
    m = gwnet.new_message('ActivityTurntableDataNotice')
    m.status = OK
    for info in infos:
        if info['type'] != 6:
            continue
        cfg = tables.get(info['cfg_id']) or {}
        pool = turntable_pool(cfg)
        if not cfg or not pool:
            continue
        rec = record(st, 'turntable', info['aid'])
        used = rec.get('used') if isinstance(rec.get('used'), dict) else {}
        op_ms, cl_ms = notice_times(info, now)
        i = m.activities.add()
        i.activityId = info['aid']
        i.openTime = op_ms
        i.closeTime = cl_ms
        i.singleDiscount = _int(rec.get('draws')) <= 0
        for it in (pool.get('TurntablePoolItem') or []):
            idx = _int(it.get('Index'))
            if idx <= 0:
                continue
            limit = _int(it.get('LimitNum'))
            u = _int(used.get(str(idx)))
            t = i.items[idx]
            t.index = idx
            t.itemId = _int(it.get('ItemID'))
            t.itemNum = _int(it.get('ItemNum')) or 1
            t.remainCount = max(0, limit - u) if limit > 0 else 0
            t.isSpecial = bool(it.get('IsSpecial'))
    return m


# ---------------- 活动任务进度 ----------------
# Achieve.NewFunctionOfAchievement：活动任务挂载点。客户端 ConditionSystem
# 收到 1720 后，按这个值分派到对应的活动 UI（18 七日任务、19 通行证、
# 25 常规活动、28 活动礼包）。
FUNC_QUEST = 18
FUNC_BATTLE_PASS = 19
FUNC_REGULAR = 25
FUNC_GIFT = 28

# Achieve.NewAchieveCondition：登录天数 / 每日任务数。服务端没有逐日登录
# 与每日任务记录，用活动已开放天数作为近似进度；「活动全开」时按满进度。
COND_LOGIN_DAYS = 82
COND_DAILY_QUEST = 84
COND_TARGET_ONE = 113


def _achieve_target(cfg):
    """与客户端 GetConditionTarget 一致：条件 113 固定 1，其余取 CountParam。"""
    cfg = cfg or {}
    if _int(cfg.get('NewAchieveCondition')) == COND_TARGET_ONE:
        return 1
    return max(1, _int(cfg.get('CountParam'), 1))


def _task_count(info, cfg, function, now, all_on):
    target = _achieve_target(cfg)
    if all_on:
        return target
    cond = _int((cfg or {}).get('NewAchieveCondition'))
    if cond in (COND_LOGIN_DAYS, COND_DAILY_QUEST):
        return min(target, _elapsed_days(info.get('open_dt'), now))
    return None


def build_1720(st, infos, now):
    """活动任务进度。

    客户端活动任务（每日登录、击杀、采集等）的「未完成/可领奖」状态来自
    ConditionSystem 的 ConditionData，而 ConditionData 只由 1720 AchieveNotice
    创建/更新。只发 1994 时 task 进度字段缺失，UI 会把任务画成 0/需求数并
    禁用领取按钮（登录后「每日登录(0/1) 未完成」就是这么来的）。

    这里为所有已下发的活动任务补一条进度：
      * 「活动全开」按满进度，和签到/通行证「进来即可领」的既有行为一致；
      * 关闭全开时只上报能自然推断的条件（登录天数/每日任务数），其余
        需要真实玩法统计的条件不伪造；
      * 已领取的任务不重复上报，避免把客户端刚置为「已领奖」的状态改回
        「可领奖」。
    """
    m = gwnet.new_message('AchieveNotice')
    m.status = OK
    all_on = stage_unlock.activity_all_enabled()
    seen = set()

    def add(info, achieve_id, function, claimed=False):
        achieve_id = _int(achieve_id)
        if achieve_id <= 0 or claimed or achieve_id in seen:
            return
        cfg = _cfg_table('achieve', 'Achieve').get(achieve_id) or {}
        if _int(cfg.get('NewFunctionOfAchievement')) != function:
            return
        count = _task_count(info, cfg, function, now, all_on)
        if count is None:
            return
        seen.add(achieve_id)
        a = m.achieves.add()
        a.achieveId = achieve_id
        a.count = max(0, min(_achieve_target(cfg), _int(count)))

    for info in infos:
        t = info['type']
        aid = info['aid']
        if t == 0:
            # 七日任务
            cfg = _quest_cfg_for(info)
            rec = record(st, 'quest', aid)
            claimed = set(_int(x) for x in (rec.get('daily') or []))
            for it in (cfg.get('ActivityQuestAchieveItems') or []):
                a = _int(it.get('AchieveID'))
                add(info, a, FUNC_QUEST, a in claimed)
        elif t == 2:
            # 活动礼包
            cfg = _cfg_table('activitygift', 'ActivityGift').get(info['cfg_id']) or {}
            rec = record(st, 'gift', aid)
            claimed = set(_int(x) for x in (rec.get('rewarded') or []))
            for it in (cfg.get('ActivityGiftItem') or []):
                a = _int(it.get('AchieveID'))
                add(info, a, FUNC_GIFT, a in claimed)
        elif t == 3:
            # 通行证三类任务
            cfg = _cfg_table('battlepass', 'BattlePass').get(info['cfg_id']) or {}
            rec = record(st, 'battlepass', aid)
            for kind, _qid, items in bp_quest_rows(cfg):
                claimed = set(_int(x) for x in (rec.get(kind) or []))
                for it in items:
                    a = _int(it.get('AchieveID'))
                    add(info, a, FUNC_BATTLE_PASS, a in claimed)
        elif t == 4:
            # 常规活动：1=每日 2=大奖池 3=随机池
            cfg = _cfg_table('activityregular', 'ActivityRegular').get(info['cfg_id']) or {}
            rec = record(st, 'regular', aid)
            claimed = {
                1: set(_int(x) for x in (rec.get('daily') or [])),
                2: set(_int(x) for x in (rec.get('pool') or [])),
                3: set(_int(x) for x in (rec.get('random') or [])),
            }
            entries = regular_entries(cfg)
            for ptype in (1, 2, 3):
                for it in entries.get(ptype) or []:
                    a = _int(it.get('AchieveID'))
                    add(info, a, FUNC_REGULAR, a in claimed[ptype])
        # 邀请活动不在这里补进度：2251 的 invited=100 已经驱动邀请人数展示，
        # 而邀请里程碑（AchieveID/CompleteID 链）每完成一档客户端都会弹一条
        # 「已完成邀请」提示，一次性补齐 300 档会刷屏，等有按档位领取的
        # 需求时再单独处理。
    return m


# ---------------- 发送 ----------------
def _pick_representative(rows, now):
    """同一活动的多期配置里选一张卡：当前在期 > 最近已开 > 下一期。"""
    native = [x for x in rows if x.get('native_live')]
    if native:
        return max(native, key=lambda x: (x.get('open_dt') or _dt.datetime.min,
                                          -x['aid']))
    past = [x for x in rows
            if x.get('open_dt') is not None and x['open_dt'] <= now]
    if past:
        return max(past, key=lambda x: (x['open_dt'], -x['aid']))
    future = [x for x in rows if x.get('open_dt') is not None]
    if future:
        return min(future, key=lambda x: (x['open_dt'], x['aid']))
    return rows[0]


def dedup_infos(infos, now=None):
    """同一 (类型, 名称) 的多个期次只保留一张卡。

    客户端 InitActivity/GetActivityDatas 是按 Activity.json 行逐条建卡的，
    不会自己合并；「活动全开」时同一转盘/签到活动的历史期次会显示成多张
    同名卡片（转盘 49 行只有 8 个名字，七日签到 10 行同名）。这里按
    (类型, 显示名) 合并，返回 (保留, 被合并掉)。
    被合并掉的行仍由 send_all 以 isOpen=false 下发，客户端不会为它们建卡。

    组内优先级：
      * 手动强制开放 / 自定义过时间的行（显式选择，全部保留）；
      * 当前配置时间真正在期的行（同一名字可能确实有两个同时在期）；
      * 都没有时取最近一期作为代表，保证该活动仍能从列表进入。
    """
    now = now or now_local()
    groups = {}
    order = []
    for i in infos:
        key = (i['type'], i['name'])
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(i)
    keep = set()
    for key in order:
        rows = groups[key]
        explicit = [x for x in rows
                    if x.get('forced') == 'open' or x.get('custom_time')]
        if explicit:
            keep.update(id(x) for x in explicit)
            continue
        native = [x for x in rows if x.get('native_live')]
        if native:
            keep.update(id(x) for x in native)
            continue
        keep.add(id(_pick_representative(rows, now)))
    kept, dropped = [], []
    for i in infos:
        (kept if id(i) in keep else dropped).append(i)
    return kept, dropped


BUILDERS = (
    (1984, build_1984),
    (1990, build_1990),
    (1994, build_1994),
    (2124, build_2124),
    (2138, build_2138),
    (2251, build_2251),
    (2634, build_2634),
    # 必须放在各活动数据通知之后：让客户端先建好活动/任务列表，
    # 再用 1720 补 ConditionData 进度并刷新任务状态。
    (1720, build_1720),
)


def send_all(sess, log=True):
    """登录后 / 面板改活动设置后，给一个会话重发整套活动通知。"""
    st = getattr(sess, 'state', None)
    if st is None:
        return
    now = now_local()
    infos = all_infos(now)
    live_infos = [i for i in infos if i['live']]
    # 卡片按 (类型, 名称) 合并后，「强制关闭」也按组生效：否则关掉代表行，
    # 组里其他期次还会被选成新代表，看起来像按钮没反应。显式强制开的组除外。
    forced_open = set((i['type'], i['name']) for i in infos
                      if i.get('forced') == 'open')
    forced_close = set((i['type'], i['name']) for i in infos
                       if i.get('forced') == 'close') - forced_open
    dropped_by_close = []
    if forced_close:
        keep_live = []
        for i in live_infos:
            if (i['type'], i['name']) in forced_close:
                dropped_by_close.append(i)
            else:
                keep_live.append(i)
        live_infos = keep_live
    opened, hidden = dedup_infos(live_infos, now)
    hidden.extend(dropped_by_close)
    closed = [i['aid'] for i in infos if not i['live']]
    closed.extend(i['aid'] for i in hidden)
    sent = []
    try:
        if closed:
            sess.send(1982, build_1982(closed, False), pkt=0)
        sess.send(1982, build_1982([i['aid'] for i in opened], True), pkt=0)
        sent.append(1982)
    except Exception as e:
        if log:
            sess.log('activity 1982 failed: %r' % (e,))
    for mid, fn in BUILDERS:
        try:
            msg = fn(st, opened, now)
            sess.send(mid, msg, pkt=0)
            sent.append(mid)
        except Exception as e:
            if log:
                sess.log('activity %d failed: %r' % (mid, e))
    if log:
        sess.log('activity notices pushed: open=%d closed=%d merged=%d mids=%s'
                 % (len(opened), len(closed), len(hidden), sent))


# ---------------- 控制面板 ----------------
def panel_info():
    now = now_local()
    infos = all_infos(now)
    return {
        'ok': True,
        'now': now_text(now),
        'all': stage_unlock.activity_all_enabled(),
        'types': [{'value': t, 'label': TYPE_NAMES[t]} for t in sorted(TYPE_NAMES)],
        'activities': [{
            'id': i['aid'],
            'cfg_id': i['cfg_id'],
            'type': i['type'],
            'type_name': i['type_name'],
            'name': i['name'],
            'text_id': i['text_id'],
            'icon': i['icon'],
            'index': i['index'],
            'live': i['live'],
            'native_live': i['native_live'],
            'forced': i['forced'],
            'custom_time': i['custom_time'],
            'opening': i['opening'],
            'closing': i['closing'],
            'cfg_opening': i['cfg_opening'],
            'cfg_closing': i['cfg_closing'],
            'has_data': i['has_data'],
        } for i in infos],
        'override': activity_override.load(),
    }
