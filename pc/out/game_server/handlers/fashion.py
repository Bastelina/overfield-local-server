# -*- coding: utf-8 -*-
"""时装系统 handler：拥有 / 换装 / 预设切换 / 隐藏 / 染色。

协议（out/proto_net_cs/player.proto:1111-1200，类字段已用 gwnet 实测）：
  1645 OutfitDyeUnlockIndexReq{outfitId,index}   -> 1646 OutfitDyeUnlockIndexRsp{status}
  1647 OutfitDyeReq{outfitId,uvy,pos,schemeIndex,addRateColorIndex,specifyColor}
       -> 1648 OutfitDyeRsp{status,outfitId,posColor,totalGuaranteeDyeNum}
  1651 OutfitColorantSelectReq{outfitId,colorantItemId}
       -> 1652 OutfitColorantSelectRsp{status,param:OutfitDyeParam{pictureId,params,uvy,isDye}}
  1653 OutfitRandomColorReq{outfitId,uvy} -> 1654 OutfitRandomColorRsp{status,outfitId,posColor}
  1655 OutFitDyeSaveReq{outfitId,schemeIndex,pos,isSaveDyeResult}
       -> 1656 OutFitDyeSaveRsp{status,schemeIndex,posColor,items,isSaveDyeResult}
  1657 OutfitPresetUpdateReq{charId,preset} -> 1658 Rsp{status,charId,preset}
  1659 OutfitPresetSwitchReq{charId,usePresetIndex} -> 1660 Rsp{status,charId,usePresetIndex}
  1661 OutfitHideSwitchReq{charId,hideInfo} -> 1662 Rsp{status,charId,hideInfo}

客户端行为（out/tmp_list/Assembly-CSharp/Inutan/FashionSystem.cs）：
  OnGetColorCallback(:529) 用 rsp.posColor 作为 RandomColor、totalGuaranteeDyeNum 计保湿次数，
  再发 UIEvent OnGetColor；OnFashionDyeCallback(:589) 在 isSaveDyeResult=true 时用 rsp.schemeIndex/
  posColor 走 UpdateFashions 写 FashionData.ColoringPlans（染色结果就靠这条回显落地）。
  SetSwirlParam(IList<double>, int) 要求 params 严格 64 个（SwirlNoiseGenHelperFixed.cs:14 里
  LogError("参数不为64个")），所以 1652 必须给 64 个 double。
换装后的模型刷新：1658/1660/1662 客户端自己会 UpdateFashion，但世界里的模型要重发
1208 ServerSceneSyncDataNotice（ACTION_UPDATE_TEAM=5）才会换装，见 roster.build_1208。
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
import gwnet, configs, roster
import fashions as F
from . import on

# 官方染色盘里的常见颜色（服务端自算随机色时从这里取，避免出现灰/黑脏色）
PALETTE = (
    (236, 74, 86), (247, 143, 61), (250, 203, 74), (168, 214, 92), (86, 196, 138),
    (76, 198, 209), (78, 152, 232), (122, 118, 224), (176, 112, 216), (226, 112, 172),
    (255, 255, 255), (232, 228, 214), (176, 160, 144), (120, 132, 148), (58, 66, 82),
    (255, 214, 176), (214, 160, 120), (140, 92, 64), (255, 246, 214), (196, 226, 255),
)


def _unlock_map(st):
    return st.d.setdefault('fashion_dye_unlock', {})


def _pending(st):
    return st.d.setdefault('fashion_dye_pending', {})


def _pick_color(fid, pos, scheme=0):
    """确定性伪随机色（同一件同一色点每次都一样，重登不闪）。"""
    seed = (int(fid or 0) * 2654435761 + int(pos or 0) * 40503 + int(scheme or 0) * 97) & 0xFFFFFFFF
    return PALETTE[seed % len(PALETTE)]


def _fill_pos(msg, pos, rgb):
    msg.pos = int(pos or 0)
    msg.red = int(rgb[0]) & 0xFF
    msg.green = int(rgb[1]) & 0xFF
    msg.blue = int(rgb[2]) & 0xFF
    return msg


def _store_pending(st, fid, scheme, pos, rgb):
    pend = _pending(st)
    rec = pend.setdefault(str(int(fid or 0)), {})
    sch = rec.setdefault(str(int(scheme or 0)), {})
    sch[str(int(pos or 0))] = [int(c) & 0xFF for c in rgb]


def _pending_color(st, fid, scheme, pos):
    rec = _pending(st).get(str(int(fid or 0))) or {}
    sch = rec.get(str(int(scheme or 0))) or {}
    val = sch.get(str(int(pos or 0)))
    if val:
        return val
    saved = F.dye_scheme(st, fid, scheme).get(str(int(pos or 0)))
    if saved:
        return saved
    return _pick_color(fid, pos, scheme)


def _dye_count(st, fid):
    """已保存色点数（客户端当保湿度/进度显示）。"""
    n = 0
    for scheme in range(F.PRESET_COUNT):
        n += len(F.dye_scheme(st, fid, scheme))
    return n


def _swirl_params(fid):
    import math
    out = []
    base = (int(fid or 0) % 977) / 977.0
    for i in range(64):
        out.append(round(math.sin((i + 1) * 0.618 + base * 6.283) * 0.5 + 0.5, 6))
    return out


async def _push_model(sess, st):
    """世界内模型按存档外观重发（自己 + 同场景其他玩家）。"""
    try:
        import scene_hub
        scene_hub.sync_model(sess, roster.ACTION_UPDATE_FASHION)
    except Exception as e:
        sess.log('fashion model push failed: %r' % (e,))


@on(1645)
async def h_dye_unlock(sess, head, msg):
    st = sess.state
    fid, idx = int(msg.outfitId), int(msg.index)
    lst = _unlock_map(st).setdefault(str(fid), [])
    if idx not in lst:
        lst.append(idx)
        st.mark()
        st.save()
    rsp = gwnet.new_message('OutfitDyeUnlockIndexRsp')
    rsp.status = gwnet.STATUS_OK
    sess.send(1646, rsp, head.packet_id)
    sess.log('dye unlock %d scheme %d -> %s' % (fid, idx, lst))


@on(1647)
async def h_dye(sess, head, msg):
    st = sess.state
    fid, pos, scheme = int(msg.outfitId), int(msg.pos), int(msg.schemeIndex)
    rgb = None
    try:
        sc = msg.specifyColor
        if sc.red or sc.green or sc.blue:
            rgb = (sc.red, sc.green, sc.blue)
    except Exception:
        rgb = None
    if rgb is None:
        rgb = _pick_color(fid, pos, scheme)
    _store_pending(st, fid, scheme, pos, rgb)
    st.mark()
    rsp = gwnet.new_message('OutfitDyeRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.outfitId = fid
    _fill_pos(rsp.posColor, pos, rgb)
    rsp.totalGuaranteeDyeNum = _dye_count(st, fid)
    sess.send(1648, rsp, head.packet_id)
    sess.log('dye %d scheme %d pos %d -> %s' % (fid, scheme, pos, rgb))


@on(1651)
async def h_colorant_select(sess, head, msg):
    st = sess.state
    fid = int(msg.outfitId)
    rsp = gwnet.new_message('OutfitColorantSelectRsp')
    rsp.status = gwnet.STATUS_OK
    param = rsp.param
    param.pictureId = 1
    del param.params[:]
    param.params.extend(_swirl_params(fid))
    param.uvy = 0.0
    param.isDye = False
    sess.send(1652, rsp, head.packet_id)
    sess.log('colorant select %d item %d' % (fid, int(msg.colorantItemId)))


@on(1653)
async def h_random_color(sess, head, msg):
    st = sess.state
    fid = int(msg.outfitId)
    rgb = _pick_color(fid, int(msg.uvy * 100) & 0xFF, 7)
    rsp = gwnet.new_message('OutfitRandomColorRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.outfitId = fid
    _fill_pos(rsp.posColor, 0, rgb)
    sess.send(1654, rsp, head.packet_id)
    sess.log('random color %d -> %s' % (fid, rgb))


@on(1655)
async def h_dye_save(sess, head, msg):
    st = sess.state
    fid, scheme, pos = int(msg.outfitId), int(msg.schemeIndex), int(msg.pos)
    is_save = bool(msg.isSaveDyeResult)
    rgb = _pending_color(st, fid, scheme, pos)
    if is_save:
        F.set_dye(st, fid, scheme, pos, rgb)
    rsp = gwnet.new_message('OutFitDyeSaveRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.schemeIndex = scheme
    _fill_pos(rsp.posColor, pos, rgb)
    rsp.isSaveDyeResult = is_save
    sess.send(1656, rsp, head.packet_id)
    sess.log('dye save %d scheme %d pos %d %s save=%s' % (fid, scheme, pos, rgb, is_save))
    if is_save:
        await _push_model(sess, st)


@on(1657)
async def h_preset_update(sess, head, msg):
    st = sess.state
    cid = int(msg.charId)
    idx, parts = F.set_preset(st, cid, msg.preset)
    rsp = gwnet.new_message('OutfitPresetUpdateRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.charId = cid
    rsp.preset.CopyFrom(msg.preset)
    sess.send(1658, rsp, head.packet_id)
    sess.log('preset update char %d scheme %d -> %s' % (cid, idx, parts))
    await _push_model(sess, st)


@on(1659)
async def h_preset_switch(sess, head, msg):
    st = sess.state
    cid = int(msg.charId)
    idx = F.set_use(st, cid, int(msg.usePresetIndex))
    rsp = gwnet.new_message('OutfitPresetSwitchRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.charId = cid
    rsp.usePresetIndex = idx
    sess.send(1660, rsp, head.packet_id)
    sess.log('preset switch char %d -> %d %s' % (cid, idx, F.active_parts(st, cid)))
    await _push_model(sess, st)


@on(1661)
async def h_hide_switch(sess, head, msg):
    st = sess.state
    cid = int(msg.charId)
    hi = msg.hideInfo
    F.set_hide(st, cid, hi.hideOrn, hi.hideBraid)
    rsp = gwnet.new_message('OutfitHideSwitchRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.charId = cid
    rsp.hideInfo.hideOrn = bool(hi.hideOrn)
    rsp.hideInfo.hideBraid = bool(hi.hideBraid)
    sess.send(1662, rsp, head.packet_id)
    sess.log('hide switch char %d orn=%s braid=%s' % (cid, hi.hideOrn, hi.hideBraid))
    await _push_model(sess, st)
