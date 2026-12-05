# -*- coding: utf-8 -*-
"""《开放空间》本地服务端 —— 装备实例系统（weapon / armor / poster）

对齐官方语义（证据：out/analysis/capture_decoded/s2c_1400_PackNotice.txt）：

1. Character.equipmentPresets[0] 里的 weapon / armors[].armorId / posters[].posterId
   存放的是 **背包物品实例号（instanceId）**，不是配置表 ID；
2. 1400 PackNotice 的 ItemDetail 里：
   - weapon:  mainItem.itemId = 武器配置 ID（Weapon.ID），weapon.weaponId 同值；
   - armor :  mainItem.itemId == armor.instanceId；
   - poster:  mainItem.itemId == poster.instanceId；
3. 每个实例都带 wearerId = 穿戴者 characterId，客户端据此把实例挂到角色身上。

实例号取 1,500,000,000 起的连续区间：物品表 item.json 的最大 ID 是 200,101,003，
不会撞号，且仍落在 int32 正区间内（客户端 C# 侧按 int 处理也安全）。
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

INSTANCE_BASE = 1500000000

TAG_WEAPON = 2
TAG_ARMOR = 3
TAG_POSTER = 5

SLOT_HEAD, SLOT_CHEST, SLOT_HAND, SLOT_SHOES = 0, 1, 2, 3
ARMOR_SLOTS = (SLOT_HEAD, SLOT_CHEST, SLOT_HAND, SLOT_SHOES)
P_INDEX_FIRST, P_INDEX_SECOND, P_INDEX_THIRD = 0, 1, 2


# ---------------- 存档容器 ----------------
def _ensure(state):
    d = state.d
    eq = d.get('equip_inst')
    if not isinstance(eq, dict):
        eq = {'next': INSTANCE_BASE, 'weapon': {}, 'armor': {}, 'poster': {}}
        d['equip_inst'] = eq
    for k in ('weapon', 'armor', 'poster'):
        eq.setdefault(k, {})
    if int(eq.get('next') or 0) < INSTANCE_BASE:
        eq['next'] = INSTANCE_BASE
    return eq


def _alloc(state):
    eq = _ensure(state)
    iid = int(eq['next'])
    eq['next'] = iid + 1
    state.mark()
    return iid


# ---------------- 新增实例 ----------------
def add_weapon(state, weapon_id, wearer=0, level=20, star=1):
    iid = _alloc(state)
    _ensure(state)['weapon'][str(iid)] = {
        'weaponId': int(weapon_id), 'wearerId': int(wearer), 'level': int(level),
        'star': int(star), 'durability': 100, 'propertyIndex': 1,
        'attack': configs.weapon_attack(int(weapon_id), int(level)),
        'damageBalance': configs.weapon_damage_balance(int(weapon_id), int(level)),
        'criticalRatio': configs.weapon_critical_ratio(int(weapon_id), int(level)),
    }
    return iid


def add_armor(state, armor_id, wearer=0, slot=SLOT_HEAD, level=1):
    iid = _alloc(state)
    _ensure(state)['armor'][str(iid)] = {
        'armorId': int(armor_id), 'wearerId': int(wearer), 'level': int(level),
        'slot': int(slot), 'mainPropertyType': 0, 'mainPropertyVal': 1000,
        'propertyIndex': 1,
    }
    return iid


def add_poster(state, poster_id, wearer=0, index=P_INDEX_FIRST, star=1):
    iid = _alloc(state)
    _ensure(state)['poster'][str(iid)] = {
        'posterId': int(poster_id), 'wearerId': int(wearer),
        'index': int(index), 'star': int(star),
    }
    return iid


# ---------------- 角色装备（懒创建，写入存档） ----------------
def _seed_char_equips(state, cid):
    """按角色配置生成一套装备实例（武器 = DefaultWeaponID，防具 2 件，挂画 3 张）。"""
    cfg = (configs.characters() or {}).get(int(cid)) or {}
    lv = max(1, int(state.char_level(cid) or 1))
    out = {'weapon': 0, 'armors': [0, 0, 0, 0], 'posters': [0, 0, 0]}
    dw = cfg.get('DefaultWeaponID')
    if dw and configs.by_id('weapon', 'Weapon').get(int(dw)):
        out['weapon'] = add_weapon(state, int(dw), wearer=cid, level=lv)
    try:
        a0, a1 = configs.armor_top_ids(int(cfg.get('NewWeaponSystemType') or 1))
    except Exception:
        a0, a1 = None, None
    for slot, aid in ((SLOT_HEAD, a0), (SLOT_CHEST, a1)):
        if aid:
            out['armors'][slot] = add_armor(state, int(aid), wearer=cid, slot=slot, level=lv)
    pids = configs.char_poster_ids(cid)
    for idx, pid in enumerate(pids[:3]):
        out['posters'][idx] = add_poster(state, int(pid), wearer=cid, index=idx)
    # 备件：同款未穿戴武器 / 挂画各 1（背包里可分解、可强化、可升星）
    if out['weapon']:
        add_weapon(state, int(cfg.get('DefaultWeaponID')), wearer=0, level=lv)
    if pids:
        add_poster(state, int(pids[0]), wearer=0, index=P_INDEX_FIRST)
    return out


def ensure_spares(state):
    """旧存档补一批未穿戴备件（只做一次）。"""
    if state.d.get('equip_spares_v1'):
        return 0
    n = 0
    chars = state.d.get('characters') or {}
    for key in list(chars.keys()):
        try:
            cid = int(key)
        except Exception:
            continue
        ch = chars.get(key)
        if not isinstance(ch, dict) or not isinstance(ch.get('equip'), dict):
            continue
        cfg = (configs.characters() or {}).get(cid) or {}
        dw = cfg.get('DefaultWeaponID')
        if dw and configs.by_id('weapon', 'Weapon').get(int(dw)):
            add_weapon(state, int(dw), wearer=0, level=max(1, int(state.char_level(cid) or 1)))
            n += 1
        pids = configs.char_poster_ids(cid)
        if pids:
            add_poster(state, int(pids[0]), wearer=0, index=P_INDEX_FIRST)
            n += 1
    state.d['equip_spares_v1'] = 1
    state.mark()
    return n


def char_equips(state, cid):
    """取角色当前装备实例号；缺失则生成并写回存档。"""
    cid = int(cid)
    ch = state.char(cid)
    if ch is None:
        ch = state.add_char(cid, 1) or state.char(cid)
    if ch is None:
        return {'weapon': 0, 'armors': [0, 0, 0, 0], 'posters': [0, 0, 0]}
    eq = ch.get('equip')
    if isinstance(eq, dict) and 'armors' in eq and 'posters' in eq:
        arms = [int(x or 0) for x in (eq.get('armors') or [])][:4]
        while len(arms) < 4:
            arms.append(0)
        pos = [int(x or 0) for x in (eq.get('posters') or [])][:3]
        while len(pos) < 3:
            pos.append(0)
        return {'weapon': int(eq.get('weapon') or 0), 'armors': arms, 'posters': pos}
    eq = _seed_char_equips(state, cid)
    ch['equip'] = eq
    state.mark()
    return eq


# ---------------- 写入 Character message ----------------
def apply_char(c, state, cid):
    """把实例号写进 Character.equipmentPresets[0]（官方顺序：武器 + 4 防具槽 + 3 挂画槽）。"""
    eq = char_equips(state, cid)
    if len(c.equipmentPresets) == 0:
        c.equipmentPresets.add()
    ep = c.equipmentPresets[0]
    ep.weapon = int(eq['weapon'] or 0)
    del ep.armors[:]
    for slot in ARMOR_SLOTS:
        a = ep.armors.add()
        if slot:
            a.equipType = slot
        if eq['armors'][slot]:
            a.armorId = int(eq['armors'][slot])
    del ep.posters[:]
    for idx in (P_INDEX_FIRST, P_INDEX_SECOND, P_INDEX_THIRD):
        po = ep.posters.add()
        if idx:
            po.posterIndex = idx
        if eq['posters'][idx]:
            po.posterId = int(eq['posters'][idx])
    return ep


# ---------------- 生成 1400 PackNotice 条目 ----------------
def _inst_detail(state, kind, iid, is_new=True):
    inst = _ensure(state)[kind].get(str(iid))
    if not inst:
        return None
    d = gwnet.new_message('ItemDetail')
    mi = d.mainItem
    if kind == 'weapon':
        mi.itemId = int(inst['weaponId'])
        mi.itemTag = TAG_WEAPON
        mi.isNew = bool(is_new)
        w = mi.weapon
        w.weaponId = int(inst['weaponId'])
        w.instanceId = int(iid)
        w.attack = int(inst.get('attack') or 0)
        w.damageBalance = int(inst.get('damageBalance') or 0)
        w.criticalRatio = int(inst.get('criticalRatio') or 0)
        w.wearerId = int(inst.get('wearerId') or 0)
        w.level = int(inst.get('level') or 1)
        w.star = int(inst.get('star') or 1)
        w.durability = int(inst.get('durability') or 100)
        w.propertyIndex = int(inst.get('propertyIndex') or 1)
    elif kind == 'armor':
        mi.itemId = int(iid)          # 官方：armor 的背包 itemId == instanceId
        mi.itemTag = TAG_ARMOR
        mi.isNew = bool(is_new)
        a = mi.armor
        a.armorId = int(inst['armorId'])
        a.instanceId = int(iid)
        a.mainPropertyType = int(inst.get('mainPropertyType') or 0)
        a.mainPropertyVal = int(inst.get('mainPropertyVal') or 0)
        a.wearerId = int(inst.get('wearerId') or 0)
        a.level = int(inst.get('level') or 1)
        a.propertyIndex = int(inst.get('propertyIndex') or 1)
    else:
        mi.itemId = int(iid)          # 官方：poster 的背包 itemId == instanceId
        mi.itemTag = TAG_POSTER
        mi.isNew = bool(is_new)
        p = mi.poster
        p.posterId = int(inst['posterId'])
        p.instanceId = int(iid)
        p.wearerId = int(inst.get('wearerId') or 0)
        p.star = int(inst.get('star') or 1)
    return d


def all_item_details(state):
    """全部装备实例 → [ItemDetail]（登录时随 1400 一次性下发）。"""
    eq = _ensure(state)
    out = []
    for kind in ('weapon', 'armor', 'poster'):
        for iid in sorted(int(k) for k in eq[kind].keys()):
            d = _inst_detail(state, kind, iid)
            if d is not None:
                out.append(d)
    return out


def count(state):
    eq = _ensure(state)
    return {k: len(eq[k]) for k in ('weapon', 'armor', 'poster')}


# ---------------- 消息填充 / 穿脱 / 强化 / 分解 / 锁定 ----------------
def iter_ids(state, kind):
    return sorted(int(k) for k in _ensure(state)[kind].keys())


def get_inst(state, kind, iid):
    try:
        return _ensure(state)[kind].get(str(int(iid)))
    except Exception:
        return None


def kind_of(state, iid):
    """全局唯一实例号 → 'weapon'/'armor'/'poster'/None。"""
    iid = int(iid or 0)
    if not iid:
        return None
    eq = _ensure(state)
    for kind in ('weapon', 'armor', 'poster'):
        if str(iid) in eq[kind]:
            return kind
    return None


def remove_inst(state, kind, iid):
    """从背包移除实例，并清掉角色身上的引用。"""
    iid = int(iid)
    inst = get_inst(state, kind, iid)
    if inst is None:
        return None
    del _ensure(state)[kind][str(iid)]
    w = int(inst.get('wearerId') or 0)
    if w:
        ch = state.char(w)
        if ch:
            eqd = dict(ch.get('equip') or {})
            if kind == 'weapon' and int(eqd.get('weapon') or 0) == iid:
                eqd['weapon'] = 0
            if kind == 'armor':
                arms = [int(x or 0) for x in (eqd.get('armors') or [])]
                eqd['armors'] = [0 if a == iid else a for a in arms]
            if kind == 'poster':
                pos = [int(x or 0) for x in (eqd.get('posters') or [])]
                eqd['posters'] = [0 if p == iid else p for p in pos]
            ch['equip'] = eqd
    state.mark()
    return inst


def fill_weapon(state, iid, w):
    inst = get_inst(state, 'weapon', iid)
    if inst is None:
        return None
    w.weaponId = int(inst['weaponId'])
    w.instanceId = int(iid)
    w.attack = int(inst.get('attack') or 0)
    w.damageBalance = int(inst.get('damageBalance') or 0)
    w.criticalRatio = int(inst.get('criticalRatio') or 0)
    w.wearerId = int(inst.get('wearerId') or 0)
    w.level = int(inst.get('level') or 1)
    w.strengthLevel = int(inst.get('strengthLevel') or 0)
    w.strengthExp = int(inst.get('strengthExp') or 0)
    w.star = int(inst.get('star') or 1)
    w.durability = int(inst.get('durability') or 100)
    w.propertyIndex = int(inst.get('propertyIndex') or 1)
    w.isLock = bool(inst.get('isLock'))
    return w


def fill_armor(state, iid, a):
    inst = get_inst(state, 'armor', iid)
    if inst is None:
        return None
    a.armorId = int(inst['armorId'])
    a.instanceId = int(iid)
    a.mainPropertyType = int(inst.get('mainPropertyType') or 0)
    a.mainPropertyVal = int(inst.get('mainPropertyVal') or 0)
    a.wearerId = int(inst.get('wearerId') or 0)
    a.level = int(inst.get('level') or 1)
    a.strengthLevel = int(inst.get('strengthLevel') or 0)
    a.strengthExp = int(inst.get('strengthExp') or 0)
    a.propertyIndex = int(inst.get('propertyIndex') or 1)
    a.isLock = bool(inst.get('isLock'))
    return a


def fill_poster(state, iid, p):
    inst = get_inst(state, 'poster', iid)
    if inst is None:
        return None
    p.posterId = int(inst['posterId'])
    p.instanceId = int(iid)
    p.wearerId = int(inst.get('wearerId') or 0)
    p.star = int(inst.get('star') or 1)
    return p


def _clear_wearer(state, cid):
    cid = int(cid)
    hit = 0
    for kind in ('weapon', 'armor', 'poster'):
        for inst in _ensure(state)[kind].values():
            if int(inst.get('wearerId') or 0) == cid:
                inst['wearerId'] = 0
                hit += 1
    if hit:
        state.mark()
    return hit


def apply_preset(state, cid, preset):
    """1417 CharacterEquipUpdateReq 的 equipmentPreset（值为 instanceId）落库。

    校验：只能穿自己拥有的实例、不能被别人的角色占用。
    返回 (equip 指针 dict, True) 或 (None, False)。
    """
    cid = int(cid)
    ch = state.char(cid)
    if ch is None:
        return (None, False)
    eq = {'weapon': 0, 'armors': [0, 0, 0, 0], 'posters': [0, 0, 0]}
    wid = int(getattr(preset, 'weapon', 0) or 0)
    if wid and get_inst(state, 'weapon', wid):
        eq['weapon'] = wid
    for a in getattr(preset, 'armors', []):
        slot = int(getattr(a, 'equipType', 0) or 0)
        aid = int(getattr(a, 'armorId', 0) or 0)
        if 0 <= slot < 4 and aid and get_inst(state, 'armor', aid):
            eq['armors'][slot] = aid
    for p in getattr(preset, 'posters', []):
        idx = int(getattr(p, 'posterIndex', 0) or 0)
        pid = int(getattr(p, 'posterId', 0) or 0)
        if 0 <= idx < 3 and pid and get_inst(state, 'poster', pid):
            eq['posters'][idx] = pid
    refs = [('weapon', eq['weapon'])] + \
           [('armor', a) for a in eq['armors']] + \
           [('poster', p) for p in eq['posters']]
    for kind, iid in refs:
        if not iid:
            continue
        wearer = int((get_inst(state, kind, iid) or {}).get('wearerId') or 0)
        if wearer and wearer != cid:
            return (None, False)
    _clear_wearer(state, cid)
    for kind, iid in refs:
        if not iid:
            continue
        inst = get_inst(state, kind, iid)
        if inst is not None:
            inst['wearerId'] = cid
    ch['equip'] = eq
    state.mark()
    return (eq, True)


def toggle_lock(state, iid):
    kind = kind_of(state, iid)
    if kind is None or kind == 'poster':
        return None
    inst = get_inst(state, kind, iid)
    inst['isLock'] = not bool(inst.get('isLock'))
    state.mark()
    return bool(inst['isLock'])


def strengthen_weapon(state, iid):
    """武器强化：按 WeaponStrengthen 组升 strengthLevel，消耗 270 强化石。"""
    inst = get_inst(state, 'weapon', iid)
    if inst is None:
        return (False, 0, 'no-inst')
    cur = int(inst.get('strengthLevel') or 0)
    groups = (configs.weapon_strengthen_group(inst['weaponId']) or {}).get('WeaponStrengthenGroupInfo') or []
    nxt = next((g for g in groups if int(g.get('Level') or 0) == cur + 1), None)
    if nxt is None:
        return (False, cur, 'max')
    need = [(int(x.get('NeedItemID') or 0), int(x.get('NeedItemCount') or 0))
            for x in (nxt.get('WeaponStrengthNeedItem') or [])]
    for item_id, cnt in need:
        if item_id and state.item_count(item_id) < cnt:
            return (False, cur, 'no-item-%d' % item_id)
    for item_id, cnt in need:
        if item_id:
            state.spend(item_id, cnt)
    inst['strengthLevel'] = cur + 1
    inst['attack'] = int(inst.get('attack') or 0) + int(round(float(nxt.get('AddAttack') or 0)))
    state.mark()
    return (True, cur + 1, need)


def strengthen_armor(state, iid):
    inst = get_inst(state, 'armor', iid)
    if inst is None:
        return (False, 0, 'no-inst')
    cur = int(inst.get('strengthLevel') or 0)
    groups = (configs.armor_strengthen_group(inst['armorId'], int(inst.get('level') or 1)) or {}) \
        .get('ArmorStrengthenGroupInfo') or []
    nxt = next((g for g in groups if int(g.get('Level') or 0) == cur + 1), None)
    if nxt is None:
        return (False, cur, 'max')
    need = [(int(x.get('NeedItemID') or 0), int(x.get('NeedItemCount') or 0))
            for x in (nxt.get('ArmorStrengthNeedItem') or [])]
    for item_id, cnt in need:
        if item_id and state.item_count(item_id) < cnt:
            return (False, cur, 'no-item-%d' % item_id)
    for item_id, cnt in need:
        if item_id:
            state.spend(item_id, cnt)
    inst['strengthLevel'] = cur + 1
    inst['mainPropertyVal'] = int(inst.get('mainPropertyVal') or 0) + int(round(float(nxt.get('AddExtHp') or 0)))
    state.mark()
    return (True, cur + 1, need)


def star_up_poster(state, iid, cost_iids=()):
    """挂画升星：吃掉同名（同 posterId）实例，星级按吃掉的张数增长（上限 5）。

    客户端 PosterStarUpReq.costPosterInstanceId 是 **repeated**（实测 descriptor），
    返回 (ok, new_star, consumed_list)。
    """
    inst = get_inst(state, 'poster', iid)
    if inst is None:
        return (False, 1, [])
    star = int(inst.get('star') or 1)
    if star >= 5:
        return (False, star, [])
    target = int(inst.get('posterId') or 0)
    used = []
    for c in cost_iids:
        c = int(c)
        if c == int(iid) or c in used:
            continue
        ci = get_inst(state, 'poster', c)
        if ci is None or int(ci.get('posterId') or 0) != target:
            continue
        used.append(c)
    if not used:
        return (False, star, [])
    for c in used:
        remove_inst(state, 'poster', c)
    new_star = min(5, star + len(used))
    inst['star'] = new_star
    state.mark()
    return (True, new_star, used)


def disassemble(state, weapon_ids=(), armor_ids=()):
    """分解装备 → [(itemId, count)]（配置 DisassembleItem，按 MinCount 保底给）。"""
    gained = []
    removed = []
    for iid in list(weapon_ids):
        inst = get_inst(state, 'weapon', iid)
        if inst is None or inst.get('wearerId'):
            continue
        for it in configs.weapon_disassemble_items(inst['weaponId'], int(inst.get('level') or 20)):
            gained.append((int(it.get('ItemID') or 0), int(it.get('ItemMinCount') or 1)))
        remove_inst(state, 'weapon', iid)
        removed.append(int(iid))
    for iid in list(armor_ids):
        inst = get_inst(state, 'armor', iid)
        if inst is None or inst.get('wearerId'):
            continue
        for it in configs.armor_disassemble_items(inst['armorId'], int(inst.get('level') or 1)):
            gained.append((int(it.get('ItemID') or 0), int(it.get('ItemMinCount') or 1)))
        remove_inst(state, 'armor', iid)
        removed.append(int(iid))
    return gained, removed
