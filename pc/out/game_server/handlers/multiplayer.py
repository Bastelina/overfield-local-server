# -*- coding: utf-8 -*-
"""联机：1203 PlayerSceneRecordReq -> 1206 PlayerSceneSyncDataNotice 同场景广播。

客户端每帧（约 60Hz）把本地角色的历史缓冲 + 最新位置/朝向发给场景服；
官方场景服校验后把同一份 PlayerRecorderData 放进 1206 广播给同场景同频道
的其他玩家（见 docs/场景同步协议分析.md 第 2/3 节）。

本实现是「局域网中继」：不做确定性 tick 重演，只把上报缓冲原样转发，
接收端仍按 framestamp 插值回放。对本地/异地组网（Tailscale、ZeroTier）
的 2~8 人房间足够；玩家位置由各自客户端权威上报。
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
import gwnet, scene_hub
from . import on


def _latest_pos(rd):
    """从 PlayerRecorderData 取最新一条 CharacterRecorderData 的 pos/rot。"""
    pos = rot = None
    try:
        for crd in rd.charRecorderDataLst:
            if crd.HasField('pos'):
                pos = (crd.pos.x, crd.pos.y, crd.pos.z)
            if crd.HasField('rot'):
                rot = (crd.rot.x, crd.rot.y, crd.rot.z)
    except Exception:
        pass
    return pos, rot


@on(1203)
async def h_scene_record(sess, head, msg):
    st = sess.state
    if st is None or not sess.logged_in or not sess.scene_ready:
        return
    try:
        rd = msg.data
    except Exception:
        return
    # 记录最新坐标：新玩家进场景时 1016.players 用它给出同伴的初始位置
    pos, rot = _latest_pos(rd)
    if pos is not None:
        sess.last_pos = pos
    if rot is not None:
        sess.last_rot = rot
    sess.last_rec = rd
    # 1206 顶层是 status + data[]，每条 SceneSyncData = {player_id, data[]}
    notice = gwnet.new_message('PlayerSceneSyncDataNotice')
    notice.status = gwnet.STATUS_OK
    sd = notice.data.add()
    sd.player_id = int(st.d['player_id'])
    sd.data.add().CopyFrom(rd)
    scene_hub.broadcast(sess, 1206, notice)
