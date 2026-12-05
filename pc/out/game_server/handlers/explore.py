# -*- coding: utf-8 -*-
"""探索（挂机探索）业务：ExploreArea 5 区域原生实现。

客户端侧 null 敏感点（反编译实证）：ExploreSystem.OnExploreStart/OnExploreCancel/
ExploreFinish 对 msg.explore_==null 直接 throw NullReferenceException，所以所有 Rsp
都必须填 explore 字段。UIExploreSystem.SetExploreDifficulty 首开时 ExploreModel.
ExploreDatas 为空也会抛，所以 ExploreInitRsp 必须下发全部 5 个区域。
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
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(1, (_R + r'/out/server_skel'))
import gwnet, configs, economy
from . import on


def _rec(st, area_id):
    return st.d.setdefault("explores", {}).setdefault(str(int(area_id)), {})


def _fill(info, area_id, st, quick=False):
    """按存档状态填 PlayerExploreInfo（保证非 null）。"""
    rec = _rec(st, area_id)
    info.exploreId = int(area_id)
    info.times = int(rec.get("times", 0))
    info.startTime = int(rec.get("start", 0))
    info.isQuickFinish = quick
    if quick and not rec.get("granted"):
        for iid, _ in configs.explore_reward_items(area_id):
            info.collectItemId.append(int(iid))
    return info


@on(1819)
async def h_explore_init(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message("ExploreInitRsp")
    rsp.status = gwnet.STATUS_OK
    for r in configs.explore_area_rows():
        info = rsp.explore.add()
        _fill(info, r["ID"], st)
    sess.send(1820, rsp, head.packet_id)
    sess.log("explore init %d areas" % len(configs.explore_area_rows()))


@on(1821)
async def h_explore_start(sess, head, msg):
    st = sess.state
    aid = int(msg.exploreId)
    area = configs.explore_area_by_id().get(aid)
    rsp = gwnet.new_message("ExploreRsp")
    rsp.status = gwnet.STATUS_OK
    rsp.isActivity = bool(msg.isActivity)
    if not area:
        rsp.status = 2
        sess.send(1822, rsp, head.packet_id)
        return
    rec = _rec(st, aid)
    rec["times"] = int(rec.get("times", 0)) + 1
    rec["start"] = time.time() * 1000
    rec["granted"] = False
    st.mark()
    _fill(rsp.explore, aid, st)
    sess.send(1822, rsp, head.packet_id)
    sess.log("explore %d started (times=%d)" % (aid, rec["times"]))


@on(1823)
async def h_explore_quick_finish(sess, head, msg):
    st = sess.state
    aid = int(msg.exploreId)
    area = configs.explore_area_by_id().get(aid)
    rsp = gwnet.new_message("ExploreQuickFinishRsp")
    rsp.status = gwnet.STATUS_OK
    rsp.isActivity = bool(msg.isActivity)
    if not area:
        rsp.status = 2
        sess.send(1824, rsp, head.packet_id)
        return
    for iid, num in configs.explore_quick_cost(aid):
        economy.spend(st, iid, num)
    rec = _rec(st, aid)
    rec["times"] = int(rec.get("times", 0)) + 1
    rec["start"] = int(time.time() * 1000) - int(area.get("NeedTime", 0)) * 1000
    rec["quick"] = True
    rec["granted"] = False
    st.mark()
    _fill(rsp.explore, aid, st, quick=True)
    sess.send(1824, rsp, head.packet_id)
    await sess.push(1400, economy.push_pack(st))
    sess.log("explore %d quick-finished" % aid)


@on(1825)
async def h_explore_reward(sess, head, msg):
    """挂机到期领奖（正常结束路径）。"""
    st = sess.state
    aid = int(msg.exploreId)
    area = configs.explore_area_by_id().get(aid)
    rsp = gwnet.new_message("ExploreRewardRsp")
    rsp.status = gwnet.STATUS_OK
    rsp.isActivity = bool(msg.isActivity)
    rsp.exploreId = aid
    if not area:
        rsp.status = 2
        sess.send(1826, rsp, head.packet_id)
        return
    rec = _rec(st, aid)
    rec["start"] = 0
    rec["granted"] = True
    st.mark()
    _fill(rsp.explore, aid, st)
    for d in economy.grant(st, configs.explore_reward_items(aid)):
        rsp.rewardItem.append(d)
    sess.send(1826, rsp, head.packet_id)
    await sess.push(1400, economy.push_pack(st))
    sess.log("explore %d reward claimed" % aid)


@on(1827)
async def h_explore_cancel(sess, head, msg):
    st = sess.state
    aid = int(msg.exploreId)
    rsp = gwnet.new_message("ExploreCancelRsp")
    rsp.status = gwnet.STATUS_OK
    rsp.exploreId = aid
    rsp.isActivity = bool(msg.isActivity)
    rec = _rec(st, aid)
    rec["start"] = 0
    rec["quick"] = False
    st.mark()
    _fill(rsp.explore, aid, st)
    sess.send(1828, rsp, head.packet_id)
    sess.log("explore %d cancelled" % aid)


@on(1829)
async def h_explore_collect_reward(sess, head, msg):
    """快速完成后领取 collectItemId 奖励。"""
    st = sess.state
    aid = int(msg.exploreId)
    area = configs.explore_area_by_id().get(aid)
    rsp = gwnet.new_message("ExploreCollectRewardRsp")
    rsp.status = gwnet.STATUS_OK
    rsp.isActivity = bool(msg.isActivity)
    rsp.exploreId = aid
    if not area:
        rsp.status = 2
        sess.send(1830, rsp, head.packet_id)
        return
    rec = _rec(st, aid)
    rec["granted"] = True
    st.mark()
    _fill(rsp.explore, aid, st, quick=True)
    for d in economy.grant(st, configs.explore_reward_items(aid)):
        rsp.rewardItem.append(d)
    sess.send(1830, rsp, head.packet_id)
    await sess.push(1400, economy.push_pack(st))
    sess.log("explore %d collect-reward claimed" % aid)


@on(1833)
async def h_interval_start(sess, head, msg):
    rsp = gwnet.new_message("IntervalStartRsp")
    rsp.status = gwnet.STATUS_OK
    rsp.exploreId = 101
    rsp.finishTime = int(time.time() * 1000) + 14400 * 1000
    sess.send(1834, rsp, head.packet_id)
