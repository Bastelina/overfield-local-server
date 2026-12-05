# -*- coding: utf-8 -*-
"""活动 / 小游戏领取协议。

活动数据由 activities.py 在登录后主动推送；本文件处理玩家在活动面板里
产生的请求：

  1985 签到          1986 rsp
  1991 七日任务领奖   1992 rsp
  1995 常规活动领奖   1996 rsp
  2121 活动礼包领奖   2122 rsp
  2252 邀请任务领奖   2253 rsp
  2635 转盘抽奖       2636 rsp
  2637 转盘记录       2638 rsp
  2131 通行证买经验   2132 rsp
  2133 通行证等级奖励 2134 rsp
  2135 通行证任务奖励 2136 rsp
  2731/2733/2735/2739 餐厅小游戏
  4501/4503 打沙袋小游戏

进度全部写进 st.d['activity']，由 PlayerState 的正常存档流程落盘。
"""
from __future__ import annotations

import math
import random
import time

import activities
import configs
import economy
import gwnet
from . import on

OK = 1
BAD = 2


def _persist(st):
    st.mark()
    try:
        st.save()
    except Exception:
        pass


def _row(aid):
    return activities.row_by_id(aid)


def _cfg(name, table, cid):
    return activities._cfg_table(name, table).get(activities._int(cid)) or {}


def _set(msg, name, value):
    """字段不存在时静默跳过（不同客户端版本字段略有差异）。"""
    try:
        if msg.DESCRIPTOR.fields_by_name.get(name) is not None:
            setattr(msg, name, value)
            return True
    except Exception:
        pass
    return False


def _grant(st, items):
    """发奖并返回 ItemDetail 列表。items=[(itemId,num),...]"""
    clean = [(int(i), int(n)) for i, n in items if int(i) > 0 and int(n) > 0]
    return economy.grant(st, clean) if clean else []


async def _push_items(sess, details):
    ids = []
    for d in details:
        try:
            ids.append(int(d.mainItem.itemId))
        except Exception:
            pass
    if ids:
        await sess.push(1400, economy.pack_abs(sess.state, ids))


def _fill_rewards(rsp, details):
    for d in details:
        try:
            rsp.rewards.add().CopyFrom(d)
        except Exception:
            pass


def _send(sess, head, mid, msg):
    sess.send(mid, msg, head.packet_id)


# ---------------- 七日签到 ----------------
@on(1985)
async def h_sign_in(sess, head, msg):
    st = sess.state
    aid = activities._int(msg.activityId)
    day = activities._int(msg.day)
    rsp = gwnet.new_message('ActivitySignInRsp')
    row = _row(aid)
    cfg = _cfg('activitysign', 'ActivitySign', activities.cfg_id(row)) if row else {}
    day_row = None
    for it in (cfg.get('ActivitySignItem') or []):
        if activities._int(it.get('Days')) == day:
            day_row = it
            break
    if not row or not cfg or day_row is None or day <= 0:
        rsp.status = BAD
        return _send(sess, head, 1986, rsp)
    rec = activities.record(st, 'sign', aid)
    mask = activities._int(rec.get('mask'))
    if mask & (1 << day):
        rsp.status = BAD
        rsp.day = day
        # 客户端 OnSevenDaySignReward 用 rewardId 当完整已领位图回写 UI，
        # 失败时也必须带上当前位图，否则会把已领取的天数全部清掉。
        rsp.rewardId = mask
        return _send(sess, head, 1986, rsp)
    details = _grant(st, [(activities._int(x.get('ItemID')),
                           activities._int(x.get('ItemNum')))
                          for x in (day_row.get('ActivitySignRewardItem') or [])])
    mask |= (1 << day)
    rec['mask'] = mask
    rec['last_day'] = day
    rec['last_time'] = int(time.time())
    _persist(st)
    rsp.status = OK
    # ActivitySignInRsp.day 是本次领取的天数，rewardId 是累计位图：
    # 客户端 OnUpdateActivitySignData 读的是 rewardId（bit day）。
    rsp.day = day
    rsp.rewardId = mask
    _fill_rewards(rsp, details)
    _send(sess, head, 1986, rsp)
    await _push_items(sess, details)
    sess.log('activity sign aid=%d day=%d mask=%d rewards=%d'
             % (aid, day, mask, len(details)))


# ---------------- 七日任务 ----------------
def _quest_items(cfg):
    out = {}
    for it in (cfg.get('ActivityQuestAchieveItems') or []):
        aid = activities._int(it.get('AchieveID'))
        if aid > 0:
            out[aid] = it
    return out


@on(1991)
async def h_quest_reward(sess, head, msg):
    st = sess.state
    aid = activities._int(msg.activityId)
    param = activities._int(msg.param)
    is_progress = bool(msg.isProgress)
    rsp = gwnet.new_message('ActivityQuestRewardRsp')
    row = _row(aid)
    cfg = _cfg('activityquest', 'ActivityQuest', activities.cfg_id(row)) if row else {}
    if not row or not cfg:
        rsp.status = BAD
        return _send(sess, head, 1992, rsp)
    rec = activities.record(st, 'quest', aid)
    if is_progress:
        reward_cfg = _cfg('activityquest', 'ActivityQuestReward',
                          activities._int(cfg.get('ActivityQuestRewardID')))
        pick = None
        for it in (reward_cfg.get('ActivityQuestRewardItem') or []):
            if activities._int(it.get('Index')) == param:
                pick = it
                break
        mask = activities._int(rec.get('progress'))
        if pick is None or (mask & (1 << param)):
            rsp.status = BAD
            rsp.isProgress = True
            rsp.param = param
            # 客户端 isProgress 分支用 rewardId 当进度位图回写 UI。
            rsp.rewardId = mask
            return _send(sess, head, 1992, rsp)
        need_item = activities._int(pick.get('ConditionItemID'))
        need_num = activities._int(pick.get('ConditionItemNum'))
        if need_item and need_num and st.item_count(need_item) < need_num:
            rsp.status = BAD
            rsp.isProgress = True
            rsp.param = param
            rsp.rewardId = mask
            return _send(sess, head, 1992, rsp)
        details = _grant(st, [(activities._int(pick.get('RewardItemID')),
                               activities._int(pick.get('RewardItemNum')))])
        mask |= (1 << param)
        rec['progress'] = mask
        done = rec.setdefault('milestones', [])
        if param not in done:
            done.append(param)
        rsp.status = OK
        rsp.param = param
        rsp.rewardId = mask
        rsp.isProgress = True
        _fill_rewards(rsp, details)
        _send(sess, head, 1992, rsp)
        await _push_items(sess, details)
        sess.log('activity quest milestone aid=%d index=%d mask=%d'
                 % (aid, param, mask))
        return
    it = _quest_items(cfg).get(param)
    daily = rec.get('daily') if isinstance(rec.get('daily'), list) else []
    if it is None or param in daily:
        rsp.status = BAD
        rsp.isProgress = False
        return _send(sess, head, 1992, rsp)
    details = _grant(st, [(activities._int(x.get('ItemID')),
                           activities._int(x.get('ItemNum')))
                          for x in (it.get('ActivityQuestItem') or [])])
    daily.append(param)
    rec['daily'] = daily
    rsp.status = OK
    rsp.param = param
    rsp.rewardId = param
    rsp.isProgress = False
    _fill_rewards(rsp, details)
    _send(sess, head, 1992, rsp)
    await _push_items(sess, details)
    sess.log('activity quest daily aid=%d achieve=%d rewards=%d'
             % (aid, param, len(details)))


# ---------------- 常规活动 ----------------
_POOL_KEY = {1: 'daily', 2: 'pool', 3: 'random'}


@on(1995)
async def h_regular_reward(sess, head, msg):
    st = sess.state
    aid = activities._int(msg.activityId)
    param = activities._int(msg.param)
    ptype = activities._int(msg.poolType)
    rsp = gwnet.new_message('ActivityRegularRewardRsp')
    row = _row(aid)
    cfg = _cfg('activityregular', 'ActivityRegular', activities.cfg_id(row)) if row else {}
    key = _POOL_KEY.get(ptype)
    if not row or not cfg or not key:
        rsp.status = BAD
        rsp.param = param
        rsp.poolType = ptype
        return _send(sess, head, 1996, rsp)
    entries = activities.regular_entries(cfg).get(ptype) or []
    pick = next((it for it in entries
                 if activities._int(it.get('AchieveID')) == param), None)
    rec = activities.record(st, 'regular', aid)
    claimed = rec.get(key) if isinstance(rec.get(key), list) else []
    if pick is None or param in claimed:
        rsp.status = BAD
        rsp.param = param
        rsp.poolType = ptype
        return _send(sess, head, 1996, rsp)
    details = _grant(st, [(activities._int(x.get('ItemID')),
                           activities._int(x.get('ItemNum')))
                          for x in (pick.get('ActivityRegularPoolRewardItem') or [])])
    claimed.append(param)
    rec[key] = claimed
    rsp.status = OK
    rsp.param = param
    rsp.poolType = ptype
    _fill_rewards(rsp, details)
    _send(sess, head, 1996, rsp)
    await _push_items(sess, details)
    sess.log('activity regular aid=%d type=%d achieve=%d rewards=%d'
             % (aid, ptype, param, len(details)))


# ---------------- 活动礼包 ----------------
@on(2121)
async def h_gift_reward(sess, head, msg):
    st = sess.state
    aid = activities._int(msg.activityId)
    achieve = activities._int(msg.achieveId)
    rsp = gwnet.new_message('ActivityGiftRewardRsp')
    row = _row(aid)
    cfg = _cfg('activitygift', 'ActivityGift', activities.cfg_id(row)) if row else {}
    pick = next((it for it in (cfg.get('ActivityGiftItem') or [])
                 if activities._int(it.get('AchieveID')) == achieve), None)
    rec = activities.record(st, 'gift', aid)
    rewarded = rec.get('rewarded') if isinstance(rec.get('rewarded'), list) else []
    if not row or not cfg or pick is None or achieve in rewarded:
        rsp.status = BAD
        return _send(sess, head, 2122, rsp)
    details = _grant(st, [(activities._int(x.get('ItemID')),
                           activities._int(x.get('ItemNum')))
                          for x in (pick.get('AActivityGiftRewardItem') or [])])
    rewarded.append(achieve)
    rec['rewarded'] = rewarded
    rec['buy'] = True
    rsp.status = OK
    _fill_rewards(rsp, details)
    _send(sess, head, 2122, rsp)
    await _push_items(sess, details)
    sess.log('activity gift aid=%d achieve=%d rewards=%d'
             % (aid, achieve, len(details)))


# ---------------- 邀请 ----------------
@on(2252)
async def h_invite_reward(sess, head, msg):
    st = sess.state
    aid = activities._int(msg.activity_id)
    condition = activities._int(msg.condition_id)
    rsp = gwnet.new_message('ActivityInviteRewardClaimRsp')
    row = _row(aid)
    cfg = _cfg('activityinvite', 'ActivityInvite', activities.cfg_id(row)) if row else {}
    group = _cfg('activityinvite', 'ActivityInviteQuest',
                 activities._int(cfg.get('InvitorQuestGroup'))) if cfg else {}
    pick = None
    for it in (group.get('ActivityInviteQuestPoolItem') or []):
        if condition in (activities._int(it.get('AchieveID')),
                         activities._int(it.get('CompleteID'))):
            pick = it
            break
    rec = activities.record(st, 'invite', aid)
    claimed = rec.get('claimed') if isinstance(rec.get('claimed'), list) else []
    if not row or not pick or condition in claimed:
        rsp.status = BAD
        rsp.activity_id = aid
        rsp.condition_id = condition
        return _send(sess, head, 2253, rsp)
    details = _grant(st, [(activities._int(x.get('ItemID')),
                           activities._int(x.get('ItemNum')))
                          for x in (pick.get('ActivityInvitePoolRewardItem') or [])])
    claimed.append(condition)
    rec['claimed'] = claimed
    rsp.status = OK
    rsp.activity_id = aid
    rsp.condition_id = condition
    _fill_rewards(rsp, details)
    _send(sess, head, 2253, rsp)
    await _push_items(sess, details)
    sess.log('activity invite aid=%d condition=%d rewards=%d'
             % (aid, condition, len(details)))


# ---------------- 转盘 ----------------
def _tt_pick(items, used):
    choices = []
    for it in items:
        idx = activities._int(it.get('Index'))
        if idx <= 0:
            continue
        limit = activities._int(it.get('LimitNum'))
        u = activities._int(used.get(str(idx)))
        if limit > 0 and u >= limit:
            continue
        w = max(1, activities._int(it.get('Weight'), 1))
        choices.append((it, w))
    if not choices:
        return None
    total = sum(w for _, w in choices)
    roll = random.uniform(0, total)
    acc = 0
    for it, w in choices:
        acc += w
        if roll <= acc:
            return it
    return choices[-1][0]


@on(2635)
async def h_turntable_draw(sess, head, msg):
    st = sess.state
    aid = activities._int(msg.activity_id)
    times = max(1, min(10, activities._int(msg.draw_times, 1) or 1))
    rsp = gwnet.new_message('ActivityTurntableDrawRsp')
    row = _row(aid)
    cfg = _cfg('activityturntable', 'ActivityTurntable', activities.cfg_id(row)) if row else {}
    pool = activities.turntable_pool(cfg) if cfg else {}
    items = (pool.get('TurntablePoolItem') or []) if pool else []
    if not row or not cfg or not items:
        rsp.status = BAD
        rsp.activity_id = aid
        return _send(sess, head, 2636, rsp)
    rec = activities.record(st, 'turntable', aid)
    used = rec.get('used') if isinstance(rec.get('used'), dict) else {}
    draws = activities._int(rec.get('draws'))
    # 池子有数量上限；抽到上限后不能继续扣钱。
    avail = sum(1 for it in items
                if activities._int(it.get('LimitNum')) <= 0
                or activities._int(used.get(str(activities._int(it.get('Index')))))
                < activities._int(it.get('LimitNum')))
    times = min(times, avail)
    if times <= 0:
        rsp.status = BAD
        rsp.activity_id = aid
        return _send(sess, head, 2636, rsp)
    cost_item = activities._int(cfg.get('CostItemID'))
    unit = max(0, activities._int(cfg.get('OneNeedItemNum')))
    cost = unit * times
    # 首次单抽使用 FirstOneNeedItemNum；十连仍按普通单价，避免首抽十连被收 60。
    if draws <= 0 and times == 1:
        first = activities._int(cfg.get('FirstOneNeedItemNum'))
        if first > 0:
            cost = first
    if cost > 0 and cost_item > 0 and not st.spend(cost_item, cost):
        rsp.status = BAD
        rsp.activity_id = aid
        return _send(sess, head, 2636, rsp)
    details = []
    picked = []
    for _ in range(times):
        it = _tt_pick(items, used)
        if it is None:
            break
        idx = activities._int(it.get('Index'))
        iid = activities._int(it.get('ItemID'))
        num = max(1, activities._int(it.get('ItemNum'), 1))
        used[str(idx)] = activities._int(used.get(str(idx))) + 1
        picked.append((idx, iid, num))
        details.extend(_grant(st, [(iid, num)]))
        rsp.rewardIndexes.append(idx)
        records = rec.get('records') if isinstance(rec.get('records'), list) else []
        records.append({
            'index': idx, 'itemId': iid, 'itemNum': num,
            'drawTime': int(time.time() * 1000),
        })
        rec['records'] = records
    if not picked:
        rsp.status = BAD
        rsp.activity_id = aid
        return _send(sess, head, 2636, rsp)
    draws += len(picked)
    rec['draws'] = draws
    rec['used'] = used
    # 转盘累计次数奖励（TurntableReward，目前只有 7001 有配置）
    reward_cfg = _cfg('activityturntable', 'TurntableReward', activities._int(cfg.get('ID')))
    milestones = rec.get('milestones') if isinstance(rec.get('milestones'), list) else []
    for it in (reward_cfg.get('TurntableRewardPoolItem') or []):
        idx = activities._int(it.get('Index'))
        need = activities._int(it.get('Num'))
        if need > 0 and draws >= need and idx not in milestones:
            milestones.append(idx)
            details.extend(_grant(st, [(activities._int(it.get('RewardItemID')),
                                        activities._int(it.get('RewardItemNum')))]))
    rec['milestones'] = milestones
    # 记录只保留最近 500 条
    if len(rec.get('records') or []) > 500:
        rec['records'] = rec['records'][-500:]
    _fill_rewards(rsp, details)
    rsp.status = OK
    rsp.activity_id = aid
    _persist(st)
    _send(sess, head, 2636, rsp)
    await _push_items(sess, details)
    # 成本物品数量变化也要同步（pack_abs 只接受 itemId 列表）
    if cost > 0 and cost_item > 0:
        await sess.push(1400, economy.pack_abs(st, [cost_item]))
    sess.log('activity turntable aid=%d x%d cost=%d/%d draws=%d rewards=%d'
             % (aid, len(picked), cost, cost_item, draws, len(details)))


@on(2637)
async def h_turntable_records(sess, head, msg):
    st = sess.state
    aid = activities._int(msg.activity_id)
    page = max(1, activities._int(msg.page, 1) or 1)
    rsp = gwnet.new_message('ActivityTurntableRecordRsp')
    rec = activities.record(st, 'turntable', aid)
    records = list(rec.get('records') or [])
    records.reverse()                 # 最新在前
    size = 10
    total_page = max(1, int(math.ceil(len(records) / float(size))))
    page = min(page, total_page)
    chunk = records[(page - 1) * size: page * size]
    rsp.status = OK
    rsp.activity_id = aid
    rsp.page = page
    rsp.totalPage = total_page
    for r in chunk:
        x = rsp.records.add()
        x.index = activities._int(r.get('index'))
        x.itemId = activities._int(r.get('itemId'))
        x.itemNum = activities._int(r.get('itemNum'))
        x.drawTime = activities._int(r.get('drawTime'))
    _send(sess, head, 2638, rsp)
    sess.log('activity turntable records aid=%d page=%d/%d n=%d'
             % (aid, page, total_page, len(records)))


# ---------------- 通行证 ----------------
def _bp_ctx(aid):
    row = _row(aid)
    if not row or activities.activity_type(row) != 3:
        row = next((r for r in activities.activity_rows()
                    if activities.activity_type(r) == 3
                    and activities.cfg_id(r) == aid), None)
    if not row:
        return None, {}, 0
    cfg = _cfg('battlepass', 'BattlePass', activities.cfg_id(row))
    return row, cfg, activities._int(row.get('ID'))


def _bp_total(rec, cfg):
    total = rec.get('total_exp')
    if total is None:
        total = activities.bp_default_total(cfg) if activities.stage_unlock.activity_all_enabled() else 0
    return max(0, activities._int(total))


def _bp_currency():
    vals = configs.global_config('BattlePass_BuyExp_Currency') or []
    for s in vals:
        parts = str(s).split(':')
        if len(parts) >= 3:
            try:
                return int(parts[0]), int(parts[1]), int(parts[2])
            except ValueError:
                continue
    return 102, 50, 1000


@on(2131)
async def h_bp_buy_exp(sess, head, msg):
    st = sess.state
    req_id = activities._int(msg.activityBattlePassId)
    rsp = gwnet.new_message('ActivityBattlePassBuyExpRsp')
    row, cfg, aid = _bp_ctx(req_id)
    if not row or not cfg:
        rsp.status = BAD
        rsp.activityBattlePassId = req_id
        return _send(sess, head, 2132, rsp)
    rec = activities.record(st, 'battlepass', aid)
    item, price, add_exp = _bp_currency()
    if price > 0 and not st.spend(item, price):
        rsp.status = BAD
        rsp.activityBattlePassId = req_id
        return _send(sess, head, 2132, rsp)
    total = min(activities.bp_default_total(cfg), _bp_total(rec, cfg) + max(0, add_exp))
    level, cur, _mx = activities.bp_progress(cfg, total)
    rec['total_exp'] = total
    rec['week_exp'] = activities._int(rec.get('week_exp')) + max(0, add_exp)
    _persist(st)
    rsp.status = OK
    rsp.activityBattlePassId = req_id
    rsp.battlePassLv = level
    rsp.totalExp = total
    rsp.currentExp = cur
    _send(sess, head, 2132, rsp)
    n = gwnet.new_message('ActivityBattlePassBuyNotice')
    n.status = OK
    n.activityBattlePassId = req_id
    n.battlePassLv = level
    n.totalExp = total
    n.currentExp = cur
    await sess.push(2130, n)
    if price > 0:
        await sess.push(1400, economy.pack_abs(st, [item]))
    sess.log('battle pass buy exp aid=%d total=%d level=%d cost=%d/%d'
             % (aid, total, level, price, item))


@on(2133)
async def h_bp_level_reward(sess, head, msg):
    st = sess.state
    req_id = activities._int(msg.activityBattlePassId)
    level = activities._int(msg.level)
    free = bool(msg.isGetFreeReward)
    rsp = gwnet.new_message('GetActivityBattlePassLevelRewardRsp')
    row, cfg, aid = _bp_ctx(req_id)
    if not row or not cfg:
        rsp.status = BAD
        return _send(sess, head, 2134, rsp)
    rec = activities.record(st, 'battlepass', aid)
    total = _bp_total(rec, cfg)
    cur_level, _cur, _mx = activities.bp_progress(cfg, total)
    if level <= 0:
        level = cur_level
    if level > cur_level:
        rsp.status = BAD
        return _send(sess, head, 2134, rsp)
    lv_row = next((x for x in activities.bp_level_rows(cfg)
                   if activities._int(x.get('Level')) == level), None)
    if not lv_row:
        rsp.status = BAD
        return _send(sess, head, 2134, rsp)
    # 配置只有一份 BattlePassReward（没有免费/付费两套奖励）。为避免同一级
    # 被免费轨和付费轨各领一次，按等级记一次；领取后两轨同时标已领。
    levels = rec.get('levels') if isinstance(rec.get('levels'), list) else []
    if level in levels:
        rsp.status = BAD
        return _send(sess, head, 2134, rsp)
    details = _grant(st, [(activities._int(x.get('ItemID')),
                           activities._int(x.get('ItemNum')))
                          for x in (lv_row.get('BattlePassReward') or [])])
    levels.append(level)
    rec['levels'] = levels
    for key in ('free', 'paid'):
        lst = rec.get(key) if isinstance(rec.get(key), list) else []
        if level not in lst:
            lst.append(level)
        rec[key] = lst
    rsp.status = OK
    _fill_rewards(rsp, details)
    _persist(st)
    _send(sess, head, 2134, rsp)
    await _push_items(sess, details)
    sess.log('battle pass level reward aid=%d level=%d requested_free=%s rewards=%d'
             % (aid, level, free, len(details)))


@on(2135)
async def h_bp_quest_reward(sess, head, msg):
    st = sess.state
    req_id = activities._int(msg.activityBattlePassId)
    achieve = activities._int(msg.achieveId)
    rsp = gwnet.new_message('GetActivityBattlePassQuestRewardRsp')
    row, cfg, aid = _bp_ctx(req_id)
    if not row or not cfg:
        rsp.status = BAD
        return _send(sess, head, 2136, rsp)
    kind = None
    pick = None
    for k, _qid, items in activities.bp_quest_rows(cfg):
        for it in items:
            if activities._int(it.get('AchieveID')) == achieve:
                kind, pick = k, it
                break
        if pick:
            break
    rec = activities.record(st, 'battlepass', aid)
    claimed = rec.get(kind) if kind and isinstance(rec.get(kind), list) else []
    if kind is None or pick is None or achieve in claimed:
        rsp.status = BAD
        return _send(sess, head, 2136, rsp)
    add_exp = max(0, activities._int(pick.get('Exp')))
    total = min(activities.bp_default_total(cfg), _bp_total(rec, cfg) + add_exp)
    week = activities._int(rec.get('week_exp')) + add_exp
    level, cur, _mx = activities.bp_progress(cfg, total)
    claimed.append(achieve)
    rec[kind] = claimed
    rec['total_exp'] = total
    rec['week_exp'] = week
    _persist(st)
    rsp.status = OK
    rsp.addExp = add_exp
    rsp.currentLv = level
    rsp.currentWeekExp = week
    rsp.currentTotalExp = total
    rsp.currentExp = cur
    _send(sess, head, 2136, rsp)
    sess.log('battle pass quest reward aid=%d achieve=%d kind=%s exp=%d total=%d'
             % (aid, achieve, kind, add_exp, total))


# ---------------- 餐厅小游戏 ----------------
def _rest(name, table):
    return activities._cfg_table('restaurantgame', table)


def _rest_group(row, field):
    return (row or {}).get(field) or []


def _food_for(foods, ftype, flevel):
    for f in foods:
        if activities._int(f.get('FoodType')) == ftype \
                and activities._int(f.get('FoodLevel')) == flevel:
            return activities._int(f.get('FoodID'))
    for f in foods:
        if activities._int(f.get('FoodType')) == ftype:
            return activities._int(f.get('FoodID'))
    return 0


def _rest_dungeons(aid):
    return sorted([r for r in _rest('x', 'RestaurantDungeon').values()
                   if activities._int(r.get('ActivityID')) == aid],
                  key=lambda r: activities._int(r.get('ID')))


def _rest_quests(aid):
    return _rest('x', 'RestaurantGameQuest').get(aid) or {}


def _rest_foods(aid):
    return (_rest('x', 'RestaurantGameFood').get(aid) or {}).get(
        'RestaurantGameFoodGroupInfo') or []


def _rest_coin(aid):
    group = (_rest_quests(aid).get('RestaurantGameQuestGroupInfo') or [])
    if group:
        return activities._int(group[0].get('GameCoinID'))
    return 0


def _rest_roll_food(pool, foods):
    """按随机池抽一个食物。

    RateMin/RateMax 是该池产出的食物等级范围；沿着 SyntheticTarget 链把
    基础食材升到目标等级，否则只给 1 级食材时客人要的 5 级菜根本做不出来。
    """
    ids = [activities._int(f.get('FoodId'))
           for f in _rest_group(pool, 'RestaurantRandomPoolGroupInfo')]
    ids = [i for i in ids if i > 0]
    if not ids:
        return 0
    cur = random.choice(ids)
    lo = activities._int(pool.get('RateMin'), 1) or 1
    hi = activities._int(pool.get('RateMax'), lo) or lo
    level = random.randint(min(lo, hi), max(lo, hi))
    by_id = {activities._int(f.get('FoodID')): f for f in foods}
    for _ in range(max(0, level - 1)):
        f = by_id.get(cur)
        nxt = activities._int(f.get('SyntheticTarget')) if f else 0
        if nxt <= 0:
            break
        cur = nxt
    return cur


def _rest_init(st, aid):
    rec = activities.record(st, 'restaurant', aid)
    dungeons = _rest_dungeons(aid)
    if not rec.get('dungeon_id') and dungeons:
        rec['dungeon_id'] = activities._int(dungeons[0].get('ID'))
    if not isinstance(rec.get('grids'), dict):
        grids = {}
        desk = _rest('x', 'RestaurantDeskBag').get(aid) or {}
        for it in _rest_group(desk, 'RestaurantDeskBagGroupInfo'):
            bag = activities._int(it.get('BagID'))
            if bag > 0:
                grids[str(bag)] = 0
        pools = [r for r in _rest('x', 'RestaurantRandomPool').values()
                 if activities._int(r.get('ActivityID')) == aid]
        foods = _rest_foods(aid)
        # 预填 8 格，避免刚进小游戏完全无处下手
        for bag in list(grids.keys())[:8]:
            grids[bag] = _rest_roll_food(random.choice(pools), foods) if pools else 0
        rec['grids'] = grids
    if not isinstance(rec.get('customers'), list):
        rec['customers'] = _rest_new_customers(aid, rec.get('dungeon_id'))
    if not isinstance(rec.get('quests'), list):
        quests = []
        for q in _rest_group(_rest_quests(aid), 'RestaurantGameQuestGroupInfo'):
            qid = activities._int(q.get('GameQuestID'))
            if qid > 0:
                quests.append({'quest_id': qid, 'status': 1})
        rec['quests'] = quests
    if not isinstance(rec.get('claimed'), list):
        rec['claimed'] = []
    if not isinstance(rec.get('served'), int):
        rec['served'] = 0
    return rec


def _rest_new_customers(aid, dungeon_id):
    dungeons = _rest_dungeons(aid)
    dungeon = next((d for d in dungeons
                    if activities._int(d.get('ID')) == activities._int(dungeon_id)), None)
    if dungeon is None and dungeons:
        dungeon = dungeons[0]
    foods = _rest_foods(aid)
    out = []
    for i, it in enumerate(_rest_group(dungeon, 'RestaurantDungeonGroupInfo')):
        out.append({
            'customer_index': i,
            'food': _food_for(foods, activities._int(it.get('FoodType')),
                              activities._int(it.get('FoodLevel'))),
            'status': 0,
        })
    return out


def _rest_fill_grids(msg, rec):
    for k in sorted((rec.get('grids') or {}), key=lambda x: activities._int(x)):
        g = msg.add()
        g.index = activities._int(k)
        g.food = activities._int((rec.get('grids') or {}).get(k))
        g.isUnLock = True


def _rest_fill_dungeon(msg, rec):
    msg.dungeon_id = activities._int(rec.get('dungeon_id'))
    for c in (rec.get('customers') or []):
        x = msg.customer_list.add()
        x.customer_index = activities._int(c.get('customer_index'))
        x.food = activities._int(c.get('food'))
        x.status = activities._int(c.get('status'))
    claimed = set(activities._int(x) for x in (rec.get('claimed') or []))
    for q in (rec.get('quests') or []):
        x = msg.question_info.add()
        qid = activities._int(q.get('quest_id'))
        x.quest_id = qid
        x.status = 3 if qid in claimed else activities._int(q.get('status'), 1)


@on(2731)
async def h_restaurant_info(sess, head, msg):
    st = sess.state
    aid = activities._int(msg.activity_id)
    rsp = gwnet.new_message('RestaurantGameInfoRsp')
    if not _rest_dungeons(aid):
        rsp.status = BAD
        rsp.activity_id = aid
        return _send(sess, head, 2732, rsp)
    rec = _rest_init(st, aid)
    rsp.status = OK
    rsp.activity_id = aid
    _rest_fill_grids(rsp.grid_list, rec)
    _rest_fill_dungeon(rsp.dungeon_info, rec)
    _persist(st)
    _send(sess, head, 2732, rsp)
    sess.log('restaurant info aid=%d grids=%d customers=%d quests=%d'
             % (aid, len(rsp.grid_list), len(rsp.dungeon_info.customer_list),
                len(rsp.dungeon_info.question_info)))


def _rest_grid_entry(container, index, food):
    g = container.add()
    g.index = activities._int(index)
    g.food = activities._int(food)
    g.isUnLock = True


def _rest_changed(rsp, board, indices):
    """2734/2736 的 grid 是 RestaurantGameGridInfo（不是 int）。"""
    for i in indices:
        _rest_grid_entry(rsp.grid, i, (board or {}).get(str(activities._int(i))))


@on(2733)
async def h_restaurant_operate(sess, head, msg):
    st = sess.state
    aid = activities._int(msg.activity_id)
    op = activities._int(msg.type)
    grids = [activities._int(x) for x in msg.grid]
    rsp = gwnet.new_message('RestaurantGameOperateRsp')
    rsp.activity_id = aid
    rec = _rest_init(st, aid)
    board = rec.get('grids') or {}
    ok = False
    changed = []
    gains = []
    details = []
    if op == 1:      # Buy：按随机池补一格
        pool = _rest('x', 'RestaurantRandomPool').get(activities._int(msg.buy_pool_id))
        if not pool or activities._int(pool.get('ActivityID')) != aid:
            pool = next((p for p in _rest('x', 'RestaurantRandomPool').values()
                         if activities._int(p.get('ActivityID')) == aid), None)
        foods = _rest_foods(aid)
        new_food = _rest_roll_food(pool, foods) if pool else 0
        # 客户端买食材时会把可放置的格子列表发上来；优先用第一个空位。
        empty = next((str(i) for i in grids
                      if activities._int(board.get(str(i))) == 0), None)
        if empty is None:
            empty = next((k for k, v in board.items()
                          if activities._int(v) == 0), None)
        if empty is not None and new_food:
            board[empty] = new_food
            changed.append(activities._int(empty))
            ok = True
    elif op == 2 and len(grids) >= 2:      # Mix：两个相同食物合成下一级
        a, b = str(grids[0]), str(grids[1])
        fa, fb = activities._int(board.get(a)), activities._int(board.get(b))
        if a != b and fa > 0 and fa == fb:
            food = next((f for f in _rest_foods(aid)
                         if activities._int(f.get('FoodID')) == fa), None)
            target = activities._int(food.get('SyntheticTarget')) if food else 0
            if target > 0:
                board[a] = target
                board[b] = 0
                changed.extend([grids[0], grids[1]])
                ok = True
    elif op == 3 and grids:               # Recycle：回收成餐厅金币
        a = str(grids[0])
        fa = activities._int(board.get(a))
        food = next((f for f in _rest_foods(aid)
                     if activities._int(f.get('FoodID')) == fa), None)
        if fa > 0 and food:
            coin = _rest_coin(aid)
            n = random.randint(activities._int(food.get('RecyclingPriceMin'), 1),
                               activities._int(food.get('RecyclingPriceMax'), 1))
            if coin > 0 and n > 0:
                gains.append((coin, n))
            board[a] = 0
            changed.append(grids[0])
            ok = True
    rec['grids'] = board
    if ok and gains:
        details = _grant(st, gains)
        for d in details:
            rsp.itemDetails.add().CopyFrom(d)
    rsp.status = OK if ok else BAD
    _rest_changed(rsp, board, changed)
    _persist(st)
    _send(sess, head, 2734, rsp)
    if details:
        await _push_items(sess, details)
    sess.log('restaurant operate aid=%d type=%d -> %s changed=%s'
             % (aid, op, ok, changed))


@on(2735)
async def h_restaurant_eat(sess, head, msg):
    st = sess.state
    aid = activities._int(msg.activity_id)
    ci = activities._int(msg.customer_index)
    grid = activities._int(msg.grid)
    rsp = gwnet.new_message('RestaurantGameEatRsp')
    rsp.activity_id = aid
    rsp.customer_index = ci
    rec = _rest_init(st, aid)
    board = rec.get('grids') or {}
    customer = next((c for c in (rec.get('customers') or [])
                     if activities._int(c.get('customer_index')) == ci), None)
    food_id = activities._int(board.get(str(grid)))
    coin = 0
    ok = bool(customer) and food_id > 0 \
        and food_id == activities._int(customer.get('food')) \
        and activities._int(customer.get('status')) != 2
    if ok:
        customer['status'] = 2
        board[str(grid)] = 0
        rec['grids'] = board
        rec['served'] = activities._int(rec.get('served')) + 1
        _rest_changed(rsp, board, [grid])
        # 上菜奖励餐厅金币（按食物回收价的最低值）
        food = next((f for f in _rest_foods(aid)
                     if activities._int(f.get('FoodID')) == food_id), None)
        coin = _rest_coin(aid)
        n = max(1, activities._int(food.get('RecyclingPriceMin'), 1)) if food else 1
        if coin > 0:
            economy.grant(st, [(coin, n)])
        # 本地简化：上过菜后所有任务视为完成，可逐个领取
        for q in (rec.get('quests') or []):
            q['status'] = 2
        # 全部客人上完 -> 进入下一个餐厅关卡
        if all(activities._int(c.get('status')) == 2
               for c in (rec.get('customers') or [])):
            dungeons = _rest_dungeons(aid)
            ids = [activities._int(d.get('ID')) for d in dungeons]
            cur_id = activities._int(rec.get('dungeon_id'))
            try:
                pos = ids.index(cur_id)
            except ValueError:
                pos = 0
            if pos + 1 < len(ids):
                rec['dungeon_id'] = ids[pos + 1]
            rec['customers'] = _rest_new_customers(aid, rec.get('dungeon_id'))
            rec['completed'] = rec.get('completed') or []
            if cur_id and cur_id not in rec['completed']:
                rec['completed'].append(cur_id)
            n = gwnet.new_message('RestaurantGameDayNotice')
            n.status = OK
            n.activity_id = aid
            _rest_fill_dungeon(n.dungeon_info, rec)
            _persist(st)
            _send(sess, head, 2736, rsp)
            await sess.push(2738, n)
            if coin > 0:
                await sess.push(1400, economy.pack_abs(st, [coin]))
            sess.log('restaurant day clear aid=%d dungeon=%d' % (aid, cur_id))
            return
    rsp.status = OK if ok else BAD
    _rest_fill_dungeon(rsp.dungeon_info, rec)
    _persist(st)
    _send(sess, head, 2736, rsp)
    if ok and coin > 0:
        await sess.push(1400, economy.pack_abs(st, [coin]))
    sess.log('restaurant eat aid=%d customer=%d grid=%d -> %s'
             % (aid, ci, grid, ok))


@on(2739)
async def h_restaurant_quest_reward(sess, head, msg):
    st = sess.state
    aid = activities._int(msg.activity_id)
    qid = activities._int(msg.quest_id)
    rsp = gwnet.new_message('RestaurantGameQuestRewardRsp')
    rsp.activity_id = aid
    rec = _rest_init(st, aid)
    quest = next((q for q in (rec.get('quests') or [])
                  if activities._int(q.get('quest_id')) == qid), None)
    claimed = rec.get('claimed') if isinstance(rec.get('claimed'), list) else []
    cfg_q = next((q for q in _rest_group(_rest_quests(aid),
                                         'RestaurantGameQuestGroupInfo')
                  if activities._int(q.get('GameQuestID')) == qid), None)
    if quest is None or cfg_q is None or qid in claimed \
            or activities._int(quest.get('status'), 1) < 2:
        rsp.status = BAD
        return _send(sess, head, 2740, rsp)
    gains = []
    coin = activities._int(cfg_q.get('GameCoinID'))
    coin_n = activities._int(cfg_q.get('GameCoin'))
    if coin > 0 and coin_n > 0:
        gains.append((coin, coin_n))
    integ = activities._int(cfg_q.get('GameIntegralItem'))
    integ_n = activities._int(cfg_q.get('GameIntegral'))
    if integ > 0 and integ_n > 0:
        gains.append((integ, integ_n))
    details = _grant(st, gains)
    claimed.append(qid)
    rec['claimed'] = claimed
    quest['status'] = 3
    _persist(st)
    rsp.status = OK
    # 2740 没有 dungeon_info，只有单个 RestaurantGameQuestInfo + 奖励
    x = rsp.quest
    x.quest_id = qid
    x.status = 3
    for d in details:
        rsp.itemDetails.add().CopyFrom(d)
    _send(sess, head, 2740, rsp)
    await _push_items(sess, details)
    sess.log('restaurant quest reward aid=%d quest=%d -> %s'
             % (aid, qid, gains))


# ---------------- 打沙袋 ----------------
@on(4503)
async def h_sandbag_hit(sess, head, msg):
    st = sess.state
    aid = activities._int(msg.activity_id)
    npc = activities._int(msg.npc_id)
    count = max(1, activities._int(msg.hit_count, 1) or 1)
    rsp = gwnet.new_message('ActivitySandbagHitRsp')
    rec = activities.record(st, 'sandbag', aid)
    hits = activities._int(rec.get('hits')) + count
    rec['hits'] = hits
    boxes = rec.get('boxes') if isinstance(rec.get('boxes'), list) else []
    # 每 10 次命中给一个可用奖励箱（没有专门配置表，用金币占位）
    while hits >= activities._int(rec.get('next_box', 10)):
        seq = activities._int(rec.get('next_seq')) + 1
        rec['next_seq'] = seq
        rec['next_box'] = activities._int(rec.get('next_box', 10)) + 10
        boxes.append({'seq': seq, 'item_id': 101, 'num': 100,
                      'use_status': 0, 'create_time': int(time.time()),
                      'pool_id': 0})
    rec['boxes'] = boxes
    _persist(st)
    rsp.status = OK
    rsp.activity_id = aid
    rsp.npc_id = npc
    rsp.hit_count = hits
    _send(sess, head, 4504, rsp)
    notice = gwnet.new_message('ActivitySandbagNotice')
    notice.status = OK
    i = notice.info.add()
    i.activity_id = aid
    i.server_progress = hits
    for b in boxes:
        x = i.box_list.add()
        x.seq = activities._int(b.get('seq'))
        x.item_id = activities._int(b.get('item_id'))
        x.num = activities._int(b.get('num'))
        x.use_status = activities._int(b.get('use_status'))
        x.create_time = activities._int(b.get('create_time'))
        x.pool_id = activities._int(b.get('pool_id'))
    await sess.push(4500, notice)
    sess.log('sandbag hit aid=%d npc=%d hits=%d boxes=%d'
             % (aid, npc, hits, len(boxes)))


@on(4501)
async def h_sandbag_reward(sess, head, msg):
    st = sess.state
    aid = activities._int(msg.activity_id)
    seqs = [activities._int(x) for x in msg.seq_list]
    rsp = gwnet.new_message('ActivitySandbagRewardRsp')
    rec = activities.record(st, 'sandbag', aid)
    boxes = rec.get('boxes') if isinstance(rec.get('boxes'), list) else []
    chosen = []
    rest = []
    for b in boxes:
        if activities._int(b.get('seq')) in seqs:
            chosen.append(b)
        else:
            rest.append(b)
    details = []
    for b in chosen:
        details.extend(_grant(st, [(activities._int(b.get('item_id')),
                                    activities._int(b.get('num')))]))
        rsp.seq_list.append(activities._int(b.get('seq')))
    rec['boxes'] = rest
    _persist(st)
    rsp.status = OK if chosen else BAD
    rsp.activity_id = aid
    _fill_rewards(rsp, details)
    _send(sess, head, 4502, rsp)
    await _push_items(sess, details)
    sess.log('sandbag reward aid=%d seq=%s -> %d boxes'
             % (aid, seqs, len(chosen)))
