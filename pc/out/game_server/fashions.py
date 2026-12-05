# -*- coding: utf-8 -*-
"""开放空间 本地服务端 —— 时装系统 (Fashion / Outfit)

客户端机制（经 IL / 调用点核实）：
1. 拥有关系来自背包物品 ItemInfo.outfit（common.proto:748-762，outfit=字段10）：
   out/tmp_list/Assembly-CSharp/Inutan/BagModel.cs:2289-2336 遍历 1400 的 ItemInfo，
   if (itemInfo.Outfit != null) IFashionSystem.AddFashions(outfit, out data) ->
   FashionModel.AddFashionData(Outfit, out FashionData)（FashionModel.cs:99）->
   new FashionData(FashionInfoConfigure, dyeSchemes) -> UIEvent OnFashionUpdatePush。
   所以服务端只要在 1400 PackNotice 里下发 itemTag=Fashion(21)+outfit{outfitId} 的条目，
   UIFashionSystem 分类列表就有内容（这是 NOTHING / 该分类无时装 的根因）。
2. 世界内模型用 1016 SceneCharacter.outfitPreset（SceneCharacterOutfitPreset，内嵌染色颜色）；
   面板/角色数据用 1006 Character.outfitPresets（pb.OutfitPreset，只带染色索引）+ inUseOutfitPresetIndex。
   CharacterModel.InitFashionData 在 out/cs/Inutan_CharacterModel_full.cs:5370；
   UpdateFashionData(OutfitPreset) 在 :5467 写 FashionSuitList[presetIndex].FashionTypeDic。
3. 协议（out/proto_net_cs/player.proto:1111-1200）1645/1646、1647/1648、1650、1651/1652、
   1653/1654、1655/1656、1657/1658、1659/1660、1661/1662、1671/1672。
   客户端处理：out/cs/PlayerSystem_full.cs OnChangeFashionSuitCallback(:2613)、
   OnOutfitHideSwitchRsp(:2220)、OnOutfitPresetUpdateNotice(:2720)、UpdateFashion(:3097)。
4. 配置：out/config_json/fashion.json -> FashionInfo.datas 557 行，NewFashionType 即 pb.EFashionType；
   角色默认外观取 character.json 的 HairID / ClothID / HatID。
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
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(1, (_R + r'/out/server_skel'))
import gwnet
import configs
import stage_unlock

TAG_FASHION = 21          # EBagItemTag_Fashion（item.json NewBagItemTag）
PRESET_COUNT = 3          # pb.Character.outfitPresets 官方 3 套（I/II/III）

# EFashionType -> (OutfitPreset 字段名, SceneCharacterOutfitPreset 染色字段名)
PARTS = (
    (0, 'hat', 'hatDyeScheme'),
    (1, 'hair', 'hairDyeScheme'),
    (2, 'clothes', 'clothDyeScheme'),
    (3, 'ornament', 'ornDyeScheme'),
    (4, 'pendTop', 'pendTopDyeScheme'),
    (5, 'pendChest', 'pendChestDyeScheme'),
    (6, 'pendPelvis', 'pendPelvisDyeScheme'),
    (7, 'pendUpFace', 'pendUpFaceDyeScheme'),
    (8, 'pendDownFace', 'pendDownFaceDyeScheme'),
    (9, 'pendLeftHand', 'pendLeftHandDyeScheme'),
    (10, 'pendRightHand', 'pendRightHandDyeScheme'),
    (11, 'pendLeftFoot', 'pendLeftFootDyeScheme'),
    (12, 'pendRightFoot', 'pendRightFootDyeScheme'),
)
PART_NAMES = tuple(p[1] for p in PARTS)

_ROWS = None


def rows():
    """{fashionId: config row}（缓存）。"""
    global _ROWS
    if _ROWS is None:
        _ROWS = {}
        for r in configs.rows('fashion', 'FashionInfo'):
            try:
                fid = int(r.get('ItemID') or r.get('ID') or 0)
            except Exception:
                continue
            if fid:
                _ROWS[fid] = r
    return _ROWS


def all_ids():
    return sorted(rows().keys())


def row(fid):
    return rows().get(int(fid or 0))


def exists(fid):
    return int(fid or 0) in rows()


def ftype(fid):
    """fashionId -> EFashionType 数值（0=hat ... 12=pendRightFoot）。"""
    r = row(fid) or {}
    try:
        return int(r.get('NewFashionType') or 0)
    except Exception:
        return 0


def part_of(fid):
    """fashionId -> 字段名 hair/clothes/hat/ornament/pend*；未知返回 None。"""
    t = ftype(fid)
    for idx, part, _dye in PARTS:
        if idx == t:
            return part
    return None


def ids_of_part(part):
    return [fid for fid in all_ids() if part_of(fid) == part]


def only_character(fid):
    """配置里的 OnlyCharacterID（0=通用）。"""
    r = row(fid) or {}
    try:
        return int(r.get('OnlyCharacterID') or 0)
    except Exception:
        return 0


# ---------------- 拥有关系（存档 fashions） ----------------
def owned(st):
    """已拥有时装 id 列表；首次调用落盘（默认全解锁，便于单机试穿）。

    面板关闭「时装全解锁」后，新存档从空列表开始，只保留真正获得的时装；
    已经落盘的 all_ids 不会回收，避免把玩家现有衣柜清空。
    """
    val = st.d.get('fashions')
    if not isinstance(val, list):
        val = [int(x) for x in all_ids()] if stage_unlock.effective('all_fashions', st) else []
        st.d['fashions'] = val
        st.mark()
        st.save()
    elif not val and stage_unlock.effective('all_fashions', st):
        val = [int(x) for x in all_ids()]
        st.d['fashions'] = val
        st.mark()
        st.save()
    return [int(x) for x in val]


def owns(st, fid):
    return int(fid or 0) in set(owned(st))


def grant(st, fid):
    """新增一件时装（写存档；调用方负责推 1400/1650）。"""
    fid = int(fid or 0)
    if not exists(fid):
        return False
    cur = owned(st)
    if fid in cur:
        return False
    cur.append(fid)
    st.d['fashions'] = cur
    st.mark()
    st.save()
    return True


def item_detail(fid, is_new=False, st=None):
    """单件时装 -> ItemDetail（mainItem{itemId, itemTag=Fashion, outfit{outfitId, dyeSchemes}}）。

    官方背包里时装条目没有 baseItem（不是可堆叠材料），只带 outfit 子消息；
    BagModel 只读 outfit，若多填 baseItem 会被当成材料堆叠体。
    染色方案走 outfit.dyeSchemes：BagModel -> FashionModel.AddFashionData 会把它变成
    FashionData.ColoringPlans（染色重连保持就靠这里），所以给 3 套方案槽并带存档颜色。
    """
    d = gwnet.new_message('ItemDetail')
    mi = d.mainItem
    mi.itemId = int(fid)
    mi.itemTag = TAG_FASHION
    mi.isNew = bool(is_new)
    of = mi.outfit
    of.outfitId = int(fid)
    if st is not None:
        del of.dyeSchemes[:]
        for scheme in range(PRESET_COUNT):
            ds = of.dyeSchemes.add()
            ds.schemeIndex = scheme
            _fill_dye_scheme(ds, dye_scheme(st, fid, scheme), unlocked=True)
    return d


def all_item_details(st, is_new=False):
    """登录 burst 用：全部已拥有时装 -> [ItemDetail]。"""
    out = []
    for fid in owned(st):
        if exists(fid):
            out.append(item_detail(fid, is_new, st))
    return out


# ---------------- 角色外观（存档 outfits） ----------------
def _char_rec(st, cid):
    outs = st.d.setdefault('outfits', {})
    rec = outs.get(str(int(cid)))
    if not isinstance(rec, dict):
        rec = {}
        outs[str(int(cid))] = rec
    pre = rec.get('presets')
    if not isinstance(pre, list) or not pre:
        rec['presets'] = default_presets(cid)
    while len(rec['presets']) < PRESET_COUNT:
        rec['presets'].append(dict(rec['presets'][0]))
    if 'use' not in rec:
        rec['use'] = 0
    if not isinstance(rec.get('hide'), dict):
        rec['hide'] = {'hideOrn': False, 'hideBraid': False}
    dy = rec.get('dye')
    if not isinstance(dy, list):
        dy = []
        rec['dye'] = dy
    while len(dy) < PRESET_COUNT:
        dy.append({})
    return rec


def default_parts(cid):
    """角色配置默认外观 {hat,hair,clothes}（只填角色表里有的字段）。"""
    import profile_engine as PE
    cfg = PE.char_cfg().get(int(cid)) or {}
    parts = {}
    for key, part in (('HatID', 'hat'), ('HairID', 'hair'), ('ClothID', 'clothes')):
        try:
            v = int(cfg.get(key) or 0)
        except Exception:
            v = 0
        if v:
            parts[part] = v
    return parts


def default_ids(cid):
    """角色默认外观对应的时装 id（HatID/HairID/ClothID，存在的才返回）。

    客户端渲染角色时按 outfitPreset 的 hair/clothes/hat 去已拥有时装里找；
    新抽到的角色如果没有把这几件默认时装发进 1400，模型会回落到错误外观。
    """
    parts = default_parts(cid)
    out = []
    for key in ('hat', 'hair', 'clothes'):
        fid = int(parts.get(key) or 0)
        if fid and exists(fid) and fid not in out:
            out.append(fid)
    return out


def default_presets(cid):
    base = default_parts(cid)
    return [dict(base) for _ in range(PRESET_COUNT)]


def presets(st, cid):
    """[3 套外观 dict]（保证存在，不主动落盘）。"""
    return _char_rec(st, cid)['presets']


def preset_dye(st, cid, idx=None):
    """每套外观各部位选中的染色方案号 {part: schemeIndex}。"""
    rec = _char_rec(st, cid)
    if idx is None:
        idx = use_index(st, cid)
    try:
        d = rec['dye'][int(idx)]
    except Exception:
        return {}
    return d if isinstance(d, dict) else {}


def use_index(st, cid):
    rec = _char_rec(st, cid)
    try:
        idx = int(rec.get('use') or 0)
    except Exception:
        idx = 0
    return idx if 0 <= idx < PRESET_COUNT else 0


def hide_info(st, cid):
    return _char_rec(st, cid)['hide']


def set_use(st, cid, idx):
    rec = _char_rec(st, cid)
    rec['use'] = int(idx or 0) % PRESET_COUNT
    st.mark()
    st.save()
    return rec['use']


def set_hide(st, cid, hide_orn=None, hide_braid=None):
    rec = _char_rec(st, cid)
    h = rec['hide']
    if hide_orn is not None:
        h['hideOrn'] = bool(hide_orn)
    if hide_braid is not None:
        h['hideBraid'] = bool(hide_braid)
    st.mark()
    st.save()
    return h


def set_preset(st, cid, preset_msg):
    """把客户端 1657 的 OutfitPreset 按 presetIndex 覆盖存档。"""
    rec = _char_rec(st, cid)
    idx = int(getattr(preset_msg, 'presetIndex', 0) or 0) % PRESET_COUNT
    parts = {}
    for _i, part, _dye in PARTS:
        try:
            v = int(getattr(preset_msg, part))
        except Exception:
            v = 0
        if v:
            parts[part] = v
    rec['presets'][idx] = parts
    dyemap = {}
    for _i, part, _dye in PARTS:
        try:
            v = int(getattr(preset_msg, part + 'DyeSchemeIndex'))
        except Exception:
            v = 0
        if v:
            dyemap[part] = v
    try:
        rec['dye'][idx] = dyemap
    except Exception:
        pass
    try:
        hi = preset_msg.outfitHideInfo
        rec['hide'] = {'hideOrn': bool(hi.hideOrn), 'hideBraid': bool(hi.hideBraid)}
    except Exception:
        pass
    st.mark()
    st.save()
    return idx, parts


def active_parts(st, cid):
    """当前生效外观 dict（use 指向的那套）。"""
    idx = use_index(st, cid)
    return dict(presets(st, cid)[idx])


# ---------------- 染色（存档 fashion_dye） ----------------
def dye_scheme(st, fid, scheme=0):
    """{pos(int): [r,g,b]}；未染色返回 {}。"""
    bank = st.d.setdefault('fashion_dye', {})
    rec = bank.get(str(int(fid or 0))) or {}
    return rec.get(str(int(scheme)), {})


def set_dye(st, fid, scheme, pos, rgb):
    bank = st.d.setdefault('fashion_dye', {})
    rec = bank.setdefault(str(int(fid or 0)), {})
    sch = rec.setdefault(str(int(scheme)), {})
    sch[str(int(pos))] = [int(c) & 0xFF for c in rgb]
    st.mark()
    st.save()


# ---------------- 消息填充 ----------------
def _fill_dye_scheme(msg, colors, unlocked=True):
    """OutfitDyeScheme 子消息填充（colors={pos: [r,g,b]}）。"""
    try:
        msg.isUnLock = bool(unlocked)
    except Exception:
        pass
    if not colors:
        return msg
    del msg.colors[:]
    for pos in sorted(int(p) for p in colors.keys()):
        r, g, b = colors[str(pos)]
        c = msg.colors.add()
        c.pos = int(pos)
        c.red = int(r)
        c.green = int(g)
        c.blue = int(b)
    return msg


def fill_outfit_preset(op, parts, hide=None, dye=None):
    """pb.OutfitPreset（1006 Character.outfitPresets）：只带染色索引。"""
    dye = dye or {}
    for _i, part, _dye in PARTS:
        try:
            setattr(op, part, int(parts.get(part) or 0))
        except Exception:
            pass
        try:
            setattr(op, part + 'DyeSchemeIndex', int(dye.get(part) or 0))
        except Exception:
            pass
    hi = op.outfitHideInfo
    hi.hideOrn = bool((hide or {}).get('hideOrn', False))
    hi.hideBraid = bool((hide or {}).get('hideBraid', False))
    return op


def fill_sc_outfit(op, parts, st=None, hide=None, dye=None):
    """SceneCharacterOutfitPreset（1016 世界模型）：内嵌染色颜色 + hideInfo。"""
    dye = dye or {}
    for _i, part, dye_field in PARTS:
        fids = int(parts.get(part) or 0)
        if fids:
            try:
                setattr(op, part, fids)
            except Exception:
                pass
        try:
            scheme = getattr(op, dye_field)
            scheme.isUnLock = True
            if st is not None and fids:
                colors = dye_scheme(st, fids, int(dye.get(part) or 0))
                if colors:
                    _fill_dye_scheme(scheme, colors)
        except Exception:
            pass
    hi = op.hideInfo
    hi.hideOrn = bool((hide or {}).get('hideOrn', False))
    hi.hideBraid = bool((hide or {}).get('hideBraid', False))
    return op


def apply_char_pb(c, st, cid):
    """1006 Character：写 3 套 outfitPresets + inUseOutfitPresetIndex。"""
    try:
        del c.outfitPresets[:]
    except Exception:
        return c
    ps = presets(st, cid)
    hide = hide_info(st, cid)
    for i in range(PRESET_COUNT):
        op = c.outfitPresets.add()
        op.presetIndex = i
        fill_outfit_preset(op, ps[i], hide, preset_dye(st, cid, i))
    c.inUseOutfitPresetIndex = use_index(st, cid)
    return c


def character_msg(st, cid):
    """构造 1650 Notice 用的精简 Character（客户端只读 outfitPresets / use index）。"""
    m = gwnet.new_message('Character')
    m.characterId = int(cid)
    apply_char_pb(m, st, cid)
    return m


def apply_sc_char(ch, st, cid):
    """1016/1208 SceneCharacter：按当前生效外观填 outfitPreset。"""
    fill_sc_outfit(ch.outfitPreset, active_parts(st, cid), st=st,
                   hide=hide_info(st, cid), dye=preset_dye(st, cid))
    return ch
