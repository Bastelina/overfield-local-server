# -*- coding: utf-8 -*-
"""《开放空间》本地服务端 —— handler 注册表与通用工具。

handler 签名：async def h(sess, head, msg) -> None
sess 由 server.py 提供：state(PlayerState)/reply(mid,msg,pkt)/push(mid,msg)/log(msg)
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
import gwnet

HANDLERS = {}


def on(mid):
    def deco(fn):
        HANDLERS[mid] = fn
        return fn
    return deco


def rsp_name(req_name):
    return req_name.replace('Req', 'Rsp')


def find_rsp(req_name):
    """按名字找 Rsp 的 (msg_id, class)。"""
    want = rsp_name(req_name)
    for rid, (nm, cls) in gwnet._msg_meta.items():
        if nm == want:
            return rid, cls
    return None, None


def ok_rsp(req_name):
    """构造空 Rsp（status=OK）。失败返回 None。"""
    rid, cls = find_rsp(req_name)
    if cls is None:
        return None, None
    m = cls()
    try:
        m.status = gwnet.STATUS_OK
    except Exception:
        pass
    return rid, m


def pname(sess):
    return sess.state.d['name']


from . import login, scene, gacha, character, economy, quest, battle, misc, bless, shop, profile, collection, lifesys, explore, world_extra, map_interact, multiplayer, fashion as _fashion, social, team, scene_extra, activity


def build_bless_notice(st):
    """2584 祈愿树通知（server.py 登录 burst 用）。"""
    return bless.build_notice(st)
