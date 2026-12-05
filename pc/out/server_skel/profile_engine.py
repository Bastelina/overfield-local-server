# -*- coding: utf-8 -*-
"""玩家档案引擎 —— 把 profile/玩家档案.json 合并进登录链与推送消息。

档案语义（编辑后重新进入游戏即生效，无需重启服务端）：
  player_name      登录名（作用于 1004 PlayerLoginRsp / 1006 主数据 / 1208 出生广播）
  region_name      大区名显示（1004）
  main_data        任意 1006 PlayerMainDataRsp 顶层字段（标量/枚举用值或名字；嵌套用 dict）
  backpack_num     背包物品数量 { "itemId": 数量 }（作用于 1400 PackNotice，优先级高于 resource_boost）
  char_level       角色等级 { "characterId": 等级 }（作用于 1006 characters 与 1208 队伍 charLv）
  team             上阵队伍 [charId, ...]（作用于 1006 team 的 char1..char4，需与已有角色匹配）
  full_roster      true=补齐全部 36 个角色（默认 true；false 关闭）
  roster_level     新补齐角色的等级（默认 1，maxLevel 20）
  unlock_functions 覆盖 1006.unlockFunctions 列表；false=不改（默认=配置表全部 67 个功能 ID）
  resource_boost   true=货币/精力/体力/星符类物品全部放大到 999999999 并补发缺失条目（默认 true）；
                   false 关闭；dict 则按 {itemId:num} 覆盖
  teleport_keys    true=补发 7 个传送钥匙（700/711..716，num=1，默认 true）

配置数据来源：out/config_json/*.json（117 张配置表全量解码产物）。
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
import json, os, traceback

BASE = (_R + r'')
PROFILE_PATH = os.path.join(BASE, 'profile', '玩家档案.json')
FALLBACK_NAME = '本地玩家'
BOOST_NUM = 999999999
TAG_NUM = {'currency': 9, 'energy': 35, 'vitality': 32, 'moonstone': 30, 'teleportkey': 38}


def load_profile():
    try:
        with open(PROFILE_PATH, 'r', encoding='utf-8-sig') as f:
            p = json.load(f)
        return {k: v for k, v in p.items() if not str(k).startswith('_')}
    except Exception as e:
        print('[profile] 读取失败，用默认档案: %r' % e, flush=True)
        return {}


# ---------------- 配置表缓存 ----------------
_CFG = {}


def _cfg_json(name):
    if name not in _CFG:
        cfg_dir = os.path.join(BASE, 'out', 'config_json')
        path = os.path.join(cfg_dir, name + '.json')
        if not os.path.exists(path):
            # Windows 文件名不区分大小写，Android/Linux 区分；按目录实际文件名回退。
            want = (name + '.json').lower()
            for fn in os.listdir(cfg_dir):
                if fn.lower() == want:
                    path = os.path.join(cfg_dir, fn)
                    break
        with open(path, encoding='utf-8') as f:
            _CFG[name] = json.load(f)
    return _CFG[name]


def _cfg_table(name, table_key):
    d = _cfg_json(name)
    if isinstance(d, dict) and isinstance(d.get(table_key), dict):
        return d[table_key].get('datas') or []
    for v in d.values():
        if isinstance(v, dict) and isinstance(v.get('datas'), list) and v['datas']                 and isinstance(v['datas'][0], dict) and 'ID' in v['datas'][0]:
            return v['datas']
    return []


_CHAR_CFG = None


def char_cfg():
    global _CHAR_CFG
    if _CHAR_CFG is None:
        _CHAR_CFG = {int(r['ID']): r for r in _cfg_table('character', 'Character')}
    return _CHAR_CFG


def all_char_ids():
    return sorted(char_cfg().keys())


def unlock_ids():
    return [int(r['ID']) for r in _cfg_table('playerunlock', 'PlayerUnlock')]


def scene_progress_scenes():
    return [int(r['ID']) for r in _cfg_table('scene', 'SceneProgress')]


_FLAGS_BY_SCENE = None


def scene_flags(scene_id):
    global _FLAGS_BY_SCENE
    if _FLAGS_BY_SCENE is None:
        _FLAGS_BY_SCENE = {}
        for r in _cfg_table('flag', 'Flag'):
            _FLAGS_BY_SCENE.setdefault(int(r['SceneID']), []).append(int(r['ID']))
    return _FLAGS_BY_SCENE.get(scene_id, [])


_AREAS_BY_SCENE = None


def scene_areas(scene_id):
    global _AREAS_BY_SCENE
    if _AREAS_BY_SCENE is None:
        scene_rows = {int(r['ID']): r for r in _cfg_table('scene', 'Scene')}
        area_rows = {}
        for r in _cfg_table('area', 'AreaData'):
            area_rows[int(r['ID'])] = [int(g.get('AreaID')) for g in r.get('AreaDataGroup', [])]
        _AREAS_BY_SCENE = {}
        for sid, r in scene_rows.items():
            aid = r.get('AreaID')
            if aid is not None:
                _AREAS_BY_SCENE[sid] = area_rows.get(int(aid), [])
    return _AREAS_BY_SCENE.get(scene_id, [])


_RES = None


def resource_items():
    global _RES
    if _RES is None:
        with open(os.path.join(BASE, 'out', 'profile', 'resource_items.json'), encoding='utf-8') as f:
            _RES = json.load(f)
    return _RES


def _boost_set():
    res = resource_items()
    return {int(x) for k in ('currency', 'energy', 'vitality', 'moonstone') for x in res.get(k, [])}


def _tag_for(item_id):
    res = resource_items()
    for k in ('currency', 'energy', 'vitality', 'moonstone'):
        if item_id in res.get(k, []):
            return TAG_NUM[k]
    return TAG_NUM['currency']


# ---------------- 字段合并 ----------------
def _set_scalar(msg, f, v):
    if f.type == f.TYPE_ENUM:
        ev = None
        if isinstance(v, str):
            ev = f.enum_type.values_by_name.get(v)
        elif isinstance(v, int):
            ev = f.enum_type.values_by_number.get(v)
        if ev is None:
            return False
        setattr(msg, f.name, ev.number)
        return True
    if f.type == f.TYPE_BYTES and isinstance(v, str):
        v = v.encode('utf-8')
    try:
        setattr(msg, f.name, v)
        return True
    except Exception:
        return False


def merge_fields(msg, d):
    """把 dict 的键合并进 protobuf message 顶层字段；返回修改计数。"""
    n = 0
    for k, v in d.items():
        f = msg.DESCRIPTOR.fields_by_name.get(k)
        if f is None:
            continue
        if f.is_repeated:
            if not isinstance(v, list):
                continue
            lst = getattr(msg, k)
            del lst[:]
            for item in v:
                if f.message_type is not None:
                    sub = lst.add()
                    if isinstance(item, dict):
                        merge_fields(sub, item)
                else:
                    try:
                        lst.append(item)
                    except Exception:
                        pass
            n += 1
            continue
        if f.type == f.TYPE_MESSAGE:
            if isinstance(v, dict):
                if merge_fields(getattr(msg, k), v):
                    n += 1
            continue
        if _set_scalar(msg, f, v):
            n += 1
    return n


# ---------------- 全角色 ----------------
# 模板角色 = 真服捕获的 201001（客户端实测无异常的字节结构）。
# 修复历史：此前从头拼装的角色（无 weapon/outfitHideInfo、star=1）会让
# CharacterModel.InitModel 走 UpdateConfigureAndProperty 长链，任意一个生成
# 角色都会触发场景入场 NRE（live 二分 9 轮证实与角色数据无关、与生成结构有关）。
_TEMPLATE_CHAR_ID = 201001
_TEMPLATE_WEAPON = 43
_TEMPLATE_HAIR = 4021012
_TEMPLATE_CLOTHES = 4021013
_TEMPLATE_SKILLS = (2010125, 2010400, 2010420)


def _template_char(msg):
    c = msg.characters.add()
    c.characterId = _TEMPLATE_CHAR_ID
    c.level = 1
    c.maxLevel = 20
    ep = c.equipmentPresets.add()
    ep.weapon = _TEMPLATE_WEAPON
    for i in (1, 2):
        c.equipmentPresets.add().presetIndex = i
    for i in range(3):
        op = c.outfitPresets.add()
        if i > 0:
            op.presetIndex = i
        op.hair = _TEMPLATE_HAIR
        op.clothes = _TEMPLATE_CLOTHES
        # 与捕获角色 201001 对齐：outfitHideInfo 子消息必须存在（hideOrn/hideBraid=false）
        hi = op.outfitHideInfo
        hi.hideOrn = False
        hi.hideBraid = False
    ca = c.characterAppearance
    ca.badge = 5000
    ca.umbrellaId = 4050
    for sid in _TEMPLATE_SKILLS:
        sk = c.characterSkillList.add()
        sk.skillId = sid
        sk.skillLevel = 1
    return c


def _build_roster_char(msg, cid, cfg, level):
    c = _template_char(msg)
    c.characterId = cid
    c.level = level
    # 技能换成目标角色自己的配置（配置里没有就留空，客户端技能循环对空表安全）
    del c.characterSkillList[:]
    for sid in list(cfg.get('SpellIDs') or []) + list(cfg.get('ExSpellIDs') or []):
        try:
            sk = c.characterSkillList.add()
            sk.skillId = int(sid)
            sk.skillLevel = 1
        except Exception:
            pass
    # 外观换成目标角色配置（保留模板 outfitHideInfo/weapon 等结构）
    hat = cfg.get('HatID')
    hair = cfg.get('HairID')
    cloth = cfg.get('ClothID')
    for op in c.outfitPresets:
        if hat:
            op.hat = int(hat)
        if hair:
            op.hair = int(hair)
        if cloth:
            op.clothes = int(cloth)
    return c


def _apply_roster(msg, profile):
    """补齐全部角色（已拥有的跳过）。"""
    n = 0
    cfg = char_cfg()
    have = {int(c.characterId) for c in msg.characters}
    try:
        rlvl = int(profile.get('roster_level', 1))
    except Exception:
        rlvl = 1
    fr = profile.get('full_roster', True)
    if isinstance(fr, list):
        ids = [int(x) for x in fr]
    else:
        ids = all_char_ids()
    for cid in ids:
        if cid in have:
            continue
        try:
            _build_roster_char(msg, cid, cfg[cid], rlvl)
            n += 1
        except Exception:
            print('[profile] 角色 %d 构建失败: %s' % (cid, traceback.format_exc(limit=2)), flush=True)
    return n


# ---------------- 1004 / 1006 / 1400 / 1208 ----------------
def apply_1004(rsp, profile):
    """PlayerLoginRsp：名字与大区名。"""
    n = 0
    if 'player_name' in profile:
        rsp.player_name = str(profile['player_name'])
        n += 1
    if 'region_name' in profile:
        rsp.region_name = str(profile['region_name'])
        n += 1
    return n


def apply_1006(msg, profile):
    """PlayerMainDataRsp：顶层字段合并 + 全角色补齐 + 功能解锁 + 角色等级 + 队伍。"""
    n = 0
    md = profile.get('main_data')
    if isinstance(md, dict):
        n += merge_fields(msg, md)
    if 'player_name' in profile:
        msg.player_name = str(profile['player_name'])
        n += 1
    # 全角色（默认开启）
    if profile.get('full_roster', True):
        try:
            n += _apply_roster(msg, profile)
        except Exception:
            print('[profile] 全角色补齐失败: %s' % traceback.format_exc(limit=3), flush=True)
    # 功能解锁（默认全部 67 个）
    uf = profile.get('unlock_functions', None)
    if uf is None:
        ids = unlock_ids()
        if ids:
            del msg.unlockFunctions[:]
            msg.unlockFunctions.extend(ids)
            n += 1
    elif isinstance(uf, list):
        del msg.unlockFunctions[:]
        msg.unlockFunctions.extend(int(x) for x in uf)
        n += 1
    # 角色等级
    clv = profile.get('char_level')
    if isinstance(clv, dict):
        for c in msg.characters:
            try:
                cid = int(c.characterId)
            except Exception:
                continue
            if str(cid) in clv:
                c.level = int(clv[str(cid)])
                n += 1
    # 队伍
    team = profile.get('team')
    if isinstance(team, list):
        for i, name in enumerate(('char1', 'char2', 'char3', 'char4')):
            f = msg.team.DESCRIPTOR.fields_by_name.get(name)
            if f is None or i >= len(team):
                break
            if f.is_repeated:
                lst = getattr(msg.team, name)
                del lst[:]
                lst.append(int(team[i]))
            else:
                setattr(msg.team, name, int(team[i]))
            n += 1
    return n


def _append_item(msg, item_id, tag, num):
    it = msg.items.add()
    mi = it.mainItem
    mi.itemId = item_id
    mi.itemTag = tag
    bi = mi.baseItem
    bi.itemId = item_id
    bi.num = num


def apply_1400(msg, profile):
    """PackNotice：backpack_num 覆盖 + 资源放大 + 传送钥匙补发。"""
    n = 0
    over = profile.get('backpack_num')
    if not isinstance(over, dict):
        over = {}
    rb = profile.get('resource_boost', True)
    boost = _boost_set()
    present = set()
    # 第一遍：资源放大（currency/energy/vitality/moonstone）
    if rb is not False:
        for it in msg.items:
            try:
                mid = int(it.mainItem.itemId)
            except Exception:
                continue
            present.add(mid)
            if mid in boost:
                if isinstance(rb, dict):
                    if str(mid) in rb:
                        it.mainItem.baseItem.num = int(rb[str(mid)])
                        n += 1
                else:
                    it.mainItem.baseItem.num = BOOST_NUM
                    n += 1
    # 第二遍：backpack_num 覆盖（优先级最高）
    for it in msg.items:
        try:
            mid = int(it.mainItem.itemId)
        except Exception:
            continue
        if str(mid) in over:
            it.mainItem.baseItem.num = int(over[str(mid)])
            n += 1
    # 补发缺失的资源条目
    if rb is not False:
        for mid in sorted(boost - present):
            if str(mid) in over:
                _append_item(msg, mid, _tag_for(mid), int(over[str(mid)]))
                n += 1
            elif isinstance(rb, dict):
                if str(mid) in rb:
                    _append_item(msg, mid, _tag_for(mid), int(rb[str(mid)]))
                    n += 1
            else:
                _append_item(msg, mid, _tag_for(mid), BOOST_NUM)
                n += 1
    # 传送钥匙（地图全解锁）
    if profile.get('teleport_keys', True):
        res = resource_items()
        for mid in res.get('teleportkey', []):
            if int(mid) not in present:
                _append_item(msg, mid, TAG_NUM['teleportkey'], 1)
                n += 1
                present.add(int(mid))
    return n


def apply_1208(msg, profile, self_id):
    """ServerSceneSyncDataNotice：自己 (player_id==self_id) 的条目改名字 + 队伍角色等级。"""
    n = 0
    name = profile.get('player_name')
    clv = profile.get('char_level')
    for d in msg.data:
        for sd in d.serverData:
            p = sd.player
            if p is None or p.player_id != self_id:
                continue
            if name and p.player_name != name:
                p.player_name = str(name)
                n += 1
            if isinstance(clv, dict):
                for chname in ('char1', 'char2', 'char3', 'char4'):
                    f = p.team.DESCRIPTOR.fields_by_name.get(chname)
                    if f is None:
                        continue
                    val = getattr(p.team, chname)
                    entries = list(val) if f.is_repeated else ([val] if val else [])
                    for e in entries:
                        try:
                            cid = int(e.char_id)
                        except Exception:
                            continue
                        if str(cid) in clv:
                            e.charLv = int(clv[str(cid)])
                            n += 1
    return n
