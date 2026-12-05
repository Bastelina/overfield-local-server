# -*- coding: utf-8 -*-
"""祈愿树（BlessingTree）：节点解锁 + 奖励发放。

协议（msgid 2584-2588，C#-only，字段来自 out/c2cs/DiffableCs/Assembly-CSharp/Pb/）：
  2584 BlessTreeNotice      {1 status, 2 map<uint32,PlayerBlessTreeInfo> tress}
  2585 BlessTreeReq         {1 defId}                     -> 2586 BlessTreeRsp{status, defId, tress}
  2587 BlessTreeUnlockReq   {1 defId, 2 treeId}           -> 2588 BlessTreeUnlockRsp{status, defId, treeId, rep rewards}
  PlayerBlessTreeInfo       {1 rep treeIds}

配置（out/config_json/blessingtree.json）：
  BlessingTree      {ID, OpeningTime, ClosingTime, BlessingTreeInfoID, Icon, ShopID}
  BlessingTreeInfo  {ID, BlessingTreeInfoGroupInfo:[{BoxID, RelateBoxID, ItemID(=125), ItemCount,
                                                     RewardItemID, RewardItemCount}]}
  BoxID = 节点号，RelateBoxID = 前置节点（根节点无），ItemID 恒为 125（祈愿树货币）。

注意：客户端 BlessingTreeMode 由 IBlessingTreeSystem.Init() 创建，而 IFix 补丁版的
PlayerSystem.LoginCallbackNew 漏调了该 Init -> mode 为 null -> UIMainSystem.UpdateRandomQuest
必抛 NullReferenceException（官方遗留 bug，服务器无法修正）。由 scripts/client_fix.py
在登录后补调 Init() 修掉。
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
import gwnet, configs, economy
from . import on

CURRENCY = 125


def _unlocked(st):
    """{str(defId): [boxId, ...]} 已解锁节点（存档 bless_tree 字段）。"""
    return st.d.setdefault('bless_tree', {})


def build_notice(st):
    """2584：把每棵当前开启树 + 已解锁节点发给客户端。"""
    m = gwnet.new_message('BlessTreeNotice')
    m.status = gwnet.STATUS_OK
    unlocked = _unlocked(st)
    for def_id in configs.blessing_trees_at():
        info = m.tress[int(def_id)]
        for bid in unlocked.get(str(def_id), []):
            info.treeIds.append(int(bid))
    return m


@on(2585)
async def h_bless_tree(sess, head, msg):
    """查询某棵树已解锁节点。"""
    st = sess.state
    def_id = int(msg.defId)
    rsp = gwnet.new_message('BlessTreeRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.defId = def_id
    for bid in _unlocked(st).get(str(def_id), []):
        rsp.tress.treeIds.append(int(bid))
    sess.send(2586, rsp, head.packet_id)
    sess.log('bless tree %d -> %d unlocked' % (def_id, len(rsp.tress.treeIds)))


@on(2587)
async def h_bless_unlock(sess, head, msg):
    """解锁一个节点：校验前置节点 + 扣 125 货币 + 发奖励。"""
    st = sess.state
    def_id = int(msg.defId)
    box = int(msg.treeId)
    rsp = gwnet.new_message('BlessTreeUnlockRsp')
    rsp.status = 2
    rsp.defId = def_id
    rsp.treeId = box

    if def_id not in configs.blessing_trees_at():
        sess.send(2588, rsp, head.packet_id)
        sess.log('bless unlock rejected: tree %d not open' % def_id)
        return
    nodes = {int(n['BoxID']): n for n in configs.blessing_tree_info(configs.blessing_tree_info_id(def_id))}
    node = nodes.get(box)
    if node is None:
        sess.send(2588, rsp, head.packet_id)
        sess.log('bless unlock rejected: box %d not exists in %d' % (box, def_id))
        return
    got = _unlocked(st).setdefault(str(def_id), [])
    if box in got:
        sess.send(2588, rsp, head.packet_id)
        sess.log('bless unlock rejected: box %d already unlocked' % box)
        return
    pre = int(node.get('RelateBoxID') or 0)
    if pre and pre not in got:
        sess.send(2588, rsp, head.packet_id)
        sess.log('bless unlock rejected: box %d needs %d' % (box, pre))
        return
    need = int(node.get('ItemID') or CURRENCY)
    cost = int(node.get('ItemCount') or 0)
    if st.item_count(need) < cost:
        sess.send(2588, rsp, head.packet_id)
        sess.log('bless unlock rejected: need %d x%d' % (need, cost))
        return

    st.spend(need, cost)
    got.append(box)
    st.mark()
    rid = int(node.get('RewardItemID') or 0)
    num = int(node.get('RewardItemCount') or 0)
    if rid and num:
        for d in economy.grant(st, [(rid, num)]):
            rsp.rewards.append(d)
    rsp.status = gwnet.STATUS_OK
    sess.send(2588, rsp, head.packet_id)
    sess.log('bless unlock %d/%d cost %d x%d -> reward %d x%d' % (def_id, box, need, cost, rid, num))
    await sess.push(1400, economy.push_pack(st))
