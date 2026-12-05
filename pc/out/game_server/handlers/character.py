# -*- coding: utf-8 -*-
"""角色养成：等级/突破/升星/技能/能力/外观/装备/武器强化/道具使用/死亡复活。"""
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
import gwnet, configs, economy, roster, equips, profile_engine as PE
from . import on

EXP_BOOKS = {190: 1000, 191: 5000, 192: 20000}
SKILL_COST_ITEM = 101   # 金币
SKILL_COST_PER_LV = 500


def _char_of(state, cid):
    """构造单个 Character message（与 1006 同构）。"""
    st = state.char(cid)
    lv = state.char_level(cid) or 1
    tmp = gwnet.new_message('PlayerMainDataRsp')
    cfg = PE.char_cfg().get(cid) or {}
    c = PE._build_roster_char(tmp, cid, cfg, lv)
    c.exp = int((st or {}).get('exp', 0))
    c.star = int((st or {}).get('star', 1))
    c.maxLevel = int((st or {}).get('maxLevel', 20))
    for sk in c.characterSkillList:
        sk.skillLevel = state.skill_lv(cid, sk.skillId)
    return c


def _push_char_changed(state, cid):
    """场景内广播角色变化（1208 UPDATE_CHARACTER_LV 风格）：本地单人，用 PackNotice+1006 重发兜底。"""
    pass


@on(1039)
async def h_char_level_up(sess, head, msg):
    st = sess.state
    cid = int(msg.charId)
    if not st.char(cid):
        sess.send(1040, _err('CharacterLevelUpRsp'), head.packet_id)
        return
    # nums = 客户端选择的经验书数量 [190,191,192]
    gained = 0
    used_books = []
    for i, bid in enumerate(EXP_BOOKS):
        cnt = int(msg.nums[i]) if i < len(msg.nums) else 0
        if cnt <= 0:
            continue
        if not st.spend(bid, cnt):
            continue
        used_books.append(bid)
        gained += EXP_BOOKS[bid] * cnt
    if gained <= 0:
        sess.send(1040, _err('CharacterLevelUpRsp'), head.packet_id)
        return
    st.set_char_attr(cid, 'exp', (st.char(cid).get('exp', 0) or 0) + gained)
    ups = 0
    lv = st.char_level(cid)
    while True:
        need = configs.char_level_need_exp(lv)
        if need <= 0:
            break
        if st.char(cid)['exp'] < need:
            break
        st.char(cid)['exp'] -= need
        st.set_char_attr(cid, 'level', lv + 1)
        lv += 1
        ups += 1
        st.mark()
        if lv >= st.char(cid).get('maxLevel', 20):
            break
    rsp = gwnet.new_message('CharacterLevelUpRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.charId = cid
    rsp.level = lv
    rsp.exp = int(st.char(cid)['exp'])
    sess.send(1040, rsp, head.packet_id)
    if used_books:
        # 经验书消耗同步（num=剩余总数），否则客户端背包里数量不变
        await sess.push(1400, economy.pack_abs(st, used_books))
    sess.log('char %d level up -> %d (+%d)' % (cid, lv, ups))
    await sess.push(1400, economy.push_pack(st))


@on(1041)
async def h_char_break(sess, head, msg):
    st = sess.state
    cid = int(msg.charId)
    c = st.char(cid)
    if not c:
        sess.send(1042, _err('CharacterLevelBreakRsp'), head.packet_id)
        return
    cur_max = int(c.get('maxLevel', 20))
    rule = None
    for r in configs.char_level_rule(cid):
        if r['topLevel'] == cur_max:
            rule = r
            break
    if rule is None:
        sess.send(1042, _err('CharacterLevelBreakRsp'), head.packet_id)
        return
    if int(c.get('level', 1)) < cur_max:
        sess.send(1042, _err('CharacterLevelBreakRsp'), head.packet_id)
        return
    for need in rule['needItems']:
        if not st.spend(need['id'], need['count']):
            sess.send(1042, _err('CharacterLevelBreakRsp'), head.packet_id)
            sess.log('char %d break denied (need %s)' % (cid, need))
            return
    st.set_char_attr(cid, 'maxLevel', rule['topMaxLevel'])
    rsp = gwnet.new_message('CharacterLevelBreakRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.charId = cid
    rsp.level = int(c['level'])
    rsp.exp = int(c.get('exp', 0))
    rsp.maxLevel = rule['topMaxLevel']
    sess.send(1042, rsp, head.packet_id)
    sess.log('char %d break -> maxLevel %d' % (cid, rule['topMaxLevel']))
    await sess.push(1400, economy.push_pack(st))


@on(1037)
async def h_char_star_up(sess, head, msg):
    st = sess.state
    cid = int(msg.charId)
    c = st.char(cid)
    if not c:
        sess.send(1038, _err('CharacterStarUpRsp'), head.packet_id)
        return
    cur_star = int(c.get('star', 1))
    frag = configs.char_fragment_item(cid)
    need = None
    for r in configs.char_star_table(cid):
        if r['star'] == cur_star:
            need = r['itemNum']
            break
    if need is None:
        sess.send(1038, _err('CharacterStarUpRsp'), head.packet_id)
        return
    if frag and not st.spend(frag, need):
        sess.send(1038, _err('CharacterStarUpRsp'), head.packet_id)
        sess.log('char %d star up denied (need %d x%d)' % (cid, frag, need))
        return
    st.set_char_attr(cid, 'star', cur_star + 1)
    rsp = gwnet.new_message('CharacterStarUpRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.charId = cid
    rsp.star = cur_star + 1
    sess.send(1038, rsp, head.packet_id)
    sess.log('char %d star up -> %d' % (cid, cur_star + 1))
    await sess.push(1400, economy.push_pack(st))


@on(1035)
async def h_char_skill_up(sess, head, msg):
    st = sess.state
    cid = int(msg.char_id)
    sid = int(msg.skill_id)
    if not st.char(cid):
        sess.send(1036, _err('CharacterSkillLevelUpRsp'), head.packet_id)
        return
    lv = st.skill_lv(cid, sid)
    cost = SKILL_COST_PER_LV * lv
    if not st.spend(SKILL_COST_ITEM, cost):
        sess.send(1036, _err('CharacterSkillLevelUpRsp'), head.packet_id)
        sess.log('skill up denied (need %d gold)' % cost)
        return
    st.set_skill(cid, sid, lv + 1)
    rsp = gwnet.new_message('CharacterSkillLevelUpRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.char_id = cid
    sk = rsp.skill
    sk.skillId = sid
    sk.skillLevel = lv + 1
    sess.send(1036, rsp, head.packet_id)
    sess.log('char %d skill %d -> lv %d' % (cid, sid, lv + 1))
    await sess.push(1400, economy.push_pack(st))


@on(1613)
async def h_ability_level_up(sess, head, msg):
    st = sess.state
    aid = int(msg.abilityId)
    cur = int(st.d['abilities'].get(str(aid), 0))
    cost = configs.ability_level_cost(aid, cur)
    if cost is None:
        sess.send(1614, _err('PlayerAbilityLevelUpRsp'), head.packet_id)
        return
    if cost['costItemId'] and not st.spend(cost['costItemId'], cost['costCount']):
        sess.send(1614, _err('PlayerAbilityLevelUpRsp'), head.packet_id)
        sess.log('ability %d up denied (need %d x%d)' % (aid, cost['costItemId'], cost['costCount']))
        return
    st.d['abilities'][str(aid)] = cur + 1
    st.mark()
    rsp = gwnet.new_message('PlayerAbilityLevelUpRsp')
    rsp.status = gwnet.STATUS_OK
    ab = rsp.ability
    ab.abilityId = aid
    ab.level = cur + 1
    if cost.get('rewardItemId'):
        economy.grant(st, [(cost['rewardItemId'], 1)])
        rsp.items.append(economy.make_detail(cost['rewardItemId'], 1))
    sess.send(1614, rsp, head.packet_id)
    sess.log('ability %d -> lv %d' % (aid, cur + 1))
    await sess.push(1400, economy.push_pack(st))


@on(1671)
async def h_appearance_update(sess, head, msg):
    st = sess.state
    cid = int(msg.charId)
    st.set_char_attr(cid, 'appearance', str(msg.appearance.SerializeToString().hex()))
    rsp = gwnet.new_message('UpdateCharacterAppearanceRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.charId = cid
    if msg.HasField('appearance'):
        rsp.appearance.CopyFrom(msg.appearance)
    sess.send(1672, rsp, head.packet_id)


@on(1417)
async def h_equip_update(sess, head, msg):
    st = sess.state
    cid = int(msg.charId)
    if not st.char(cid):
        sess.send(1418, _err('CharacterEquipUpdateRsp'), head.packet_id)
        return
    st.set_char_attr(cid, 'equips', {'presetIndex': int(msg.presetIndex) if msg.presetIndex else 0})
    rsp = gwnet.new_message('CharacterEquipUpdateRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.characters.append(_char_of(st, cid))
    sess.send(1418, rsp, head.packet_id)


@on(1415)
async def h_get_all_equip(sess, head, msg):
    rsp = gwnet.new_message('GetAllCharacterEquipRsp')
    rsp.status = gwnet.STATUS_OK
    sess.send(1416, rsp, head.packet_id)


@on(1961)
async def h_weapon_strength(sess, head, msg):
    st = sess.state
    wid = int(msg.weaponInstanceId)
    lv = int(st.d['items'].get('weapon_str_%d' % wid, 0))
    cost = 2000 * (lv + 1)
    if not st.spend(101, cost):
        sess.send(1962, _err('WeaponStrengthRsp'), head.packet_id)
        return
    st.d['items']['weapon_str_%d' % wid] = lv + 1
    st.mark()
    rsp = gwnet.new_message('WeaponStrengthRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.weaponInstanceId = wid
    rsp.strengthLevel = lv + 1
    sess.send(1962, rsp, head.packet_id)
    sess.log('weapon %d strength -> %d' % (wid, lv + 1))
    await sess.push(1400, economy.push_pack(st, changed=[(101, st.item_count(101))]))


@on(1959)
async def h_item_use(sess, head, msg):
    st = sess.state
    iid = int(msg.itemId)
    num = int(msg.num) or 1
    if not st.spend(iid, num):
        sess.send(1960, _err('ItemUseRsp'), head.packet_id)
        return
    target = int(msg.chooseItemId or 0)
    rsp = gwnet.new_message('ItemUseRsp')
    rsp.status = gwnet.STATUS_OK
    if iid in EXP_BOOKS:
        exp = EXP_BOOKS[iid] * num
        if target and st.char(target):
            c = st.char(target)
            c['exp'] = int(c.get('exp', 0)) + exp
            st.mark()
            sess.log('exp book x%d -> char %d' % (num, target))
        else:
            ups = st.add_player_exp(exp)
            sess.log('exp book x%d -> player (+%d lv)' % (num, ups))
    else:
        sess.log('item %d x%d used' % (iid, num))
    sess.send(1960, rsp, head.packet_id)
    # 只推变更条目：登录时的 1400 是抓包原样（含装备/时装实例），全量重建会
    # 把实例细节冲掉，客户端背包/角色界面会重新解析失败。
    await sess.push(1400, economy.push_pack(st, changed=[(iid, st.item_count(iid))]))


@on(1953)
async def h_char_dead(sess, head, msg):
    st = sess.state
    cid = int(msg.character_id)
    if cid not in st.d['dead_chars']:
        st.d['dead_chars'].append(cid)
        st.mark()
    rsp = gwnet.new_message('CharacterDeadRsp')
    rsp.status = gwnet.STATUS_OK
    sess.send(1954, rsp, head.packet_id)


@on(2213)
async def h_char_revive(sess, head, msg):
    st = sess.state
    cid = int(msg.character_id)
    if cid in st.d['dead_chars']:
        st.d['dead_chars'].remove(cid)
        st.mark()
    rsp = gwnet.new_message('CharacterReviveRsp')
    rsp.status = gwnet.STATUS_OK
    sess.send(2214, rsp, head.packet_id)


def _err(rsp_name):
    m = gwnet.new_message(rsp_name)
    m.status = 2
    return m


# ---------- 队伍切换 / 装备列表（原生实例数据） ----------
@on(1641)
async def h_update_team(sess, head, msg):
    st = sess.state
    ids = []
    for name in ('char1', 'char2', 'char3'):
        f = msg.DESCRIPTOR.fields_by_name.get(name)
        ids.append(int(getattr(msg, name)) if f is not None and getattr(msg, name) else 0)
    for i, cid in enumerate(ids):
        if cid and not st.char(cid):
            rsp = gwnet.new_message('UpdateTeamRsp')
            rsp.status = 2
            sess.send(1642, rsp, head.packet_id)
            sess.log('update team denied: char %d not owned' % cid)
            return
        if cid:
            ids[i] = cid
        else:
            ids[i] = st.d['team'][i]
    st.d['team'] = ids
    st.mark()
    rsp = gwnet.new_message('UpdateTeamRsp')
    rsp.status = gwnet.STATUS_OK
    sess.send(1642, rsp, head.packet_id)
    sess.log('team updated -> %s' % ids)
    import scene_hub
    scene_hub.sync_model(sess, roster.ACTION_UPDATE_TEAM)


# ---------- 装备域（原生实例语义：instanceId / wearerId 全局唯一） ----------
def _page(items, start, end):
    """按客户端 [start, end] 闭区间分页；end<=0 视为「到末尾」。"""
    n = len(items)
    start = max(0, int(start or 0))
    if not end or int(end) <= 0:
        end = start + 10000
    end = int(end)
    page = items[start:min(end + 1, n)] if start < n else []
    last = start + len(page) - 1 if page else start
    return page, last


def _equip_refs(eq):
    """equip 指针 → [(kind, instanceId)]（跳过空槽）。"""
    out = []
    if not eq:
        return out
    if int(eq.get('weapon') or 0):
        out.append(('weapon', int(eq['weapon'])))
    for a in (eq.get('armors') or []):
        if int(a or 0):
            out.append(('armor', int(a)))
    for p in (eq.get('posters') or []):
        if int(p or 0):
            out.append(('poster', int(p)))
    return out


@on(1401)
async def h_get_weapon(sess, head, msg):
    st = sess.state
    sys_type = int(msg.weaponSystemType)
    start = int(msg.startIndex or 0)
    end = int(msg.endIndex or 0)
    rows = {int(r['ID']): r for r in configs.weapon_rows()}
    ids = []
    for iid in equips.iter_ids(st, 'weapon'):
        inst = equips.get_inst(st, 'weapon', iid) or {}
        row = rows.get(int(inst.get('weaponId') or 0)) or {}
        if sys_type and int(row.get('NewWeaponSystemType') or 0) != sys_type:
            continue
        ids.append(iid)
    page, last = _page(ids, start, end)
    rsp = gwnet.new_message('GetWeaponRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.totalNum = len(ids)
    rsp.endIndex = last
    for iid in page:
        equips.fill_weapon(st, iid, rsp.weapons.add())
    sess.send(1402, rsp, head.packet_id)
    sess.log('GetWeapon sys=%d [%d..%d] -> owned=%d sent=%d last=%d'
             % (sys_type, start, end, len(ids), len(rsp.weapons), last))


@on(1403)
async def h_get_armor(sess, head, msg):
    st = sess.state
    try:
        sys_type = int(msg.weaponSystemType)
    except Exception:
        sys_type = 0
    start = int(msg.startIndex or 0)
    end = int(msg.endIndex or 0)
    rows = {int(r['ID']): r for r in configs.armor_rows()}
    ids = []
    for iid in equips.iter_ids(st, 'armor'):
        inst = equips.get_inst(st, 'armor', iid) or {}
        row = rows.get(int(inst.get('armorId') or 0)) or {}
        if sys_type and int(row.get('NewWeaponSystemType') or 0) != sys_type:
            continue
        ids.append(iid)
    page, last = _page(ids, start, end)
    rsp = gwnet.new_message('GetArmorRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.totalNum = len(ids)
    rsp.endIndex = last
    for iid in page:
        equips.fill_armor(st, iid, rsp.armors.add())
    sess.send(1404, rsp, head.packet_id)
    sess.log('GetArmor sys=%d [%d..%d] -> owned=%d sent=%d last=%d'
             % (sys_type, start, end, len(ids), len(rsp.armors), last))


@on(1405)
async def h_get_poster(sess, head, msg):
    st = sess.state
    start = int(msg.startIndex or 0)
    end = int(msg.endIndex or 0)
    ids = equips.iter_ids(st, 'poster')
    page, last = _page(ids, start, end)
    rsp = gwnet.new_message('GetPosterRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.totalNum = len(ids)
    rsp.endIndex = last
    for iid in page:
        equips.fill_poster(st, iid, rsp.posters.add())
    sess.send(1406, rsp, head.packet_id)
    sess.log('GetPoster [%d..%d] -> owned=%d sent=%d last=%d'
             % (start, end, len(ids), len(rsp.posters), last))


@on(1415)
async def h_get_all_equip(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('GetAllCharacterEquipRsp')
    rsp.status = gwnet.STATUS_OK
    n = 0
    for d in equips.all_item_details(st):
        rsp.items.append(d)
        n += 1
    sess.send(1416, rsp, head.packet_id)
    sess.log('GetAllCharacterEquip -> %d items' % n)


@on(1417)
async def h_equip_update(sess, head, msg):
    st = sess.state
    cid = int(msg.charId)
    rsp = gwnet.new_message('CharacterEquipUpdateRsp')
    if not st.char(cid):
        rsp.status = 2
        sess.send(1418, rsp, head.packet_id)
        sess.log('equip update denied: char %d not owned' % cid)
        return
    eq, ok = equips.apply_preset(st, cid, msg.equipmentPreset)
    if not ok:
        rsp.status = 2
        sess.send(1418, rsp, head.packet_id)
        sess.log('equip update denied: illegal instance for char %d' % cid)
        return
    rsp.status = gwnet.STATUS_OK
    c = rsp.character.add()
    c.CopyFrom(_char_of(st, cid))
    equips.apply_char(c, st, cid)
    for kind, iid in _equip_refs(eq):
        d = equips._inst_detail(st, kind, iid, is_new=False)
        if d is not None:
            rsp.items.append(d)
    sess.send(1418, rsp, head.packet_id)
    sess.log('equip update char=%d weapon=%d armors=%s posters=%s'
             % (cid, int(eq['weapon']), eq['armors'], eq['posters']))
    import scene_hub
    scene_hub.sync_model(sess, roster.ACTION_UPDATE_TEAM)


@on(1419)
async def h_equip_preset_switch(sess, head, msg):
    st = sess.state
    cid = int(msg.charId)
    idx = int(msg.presetIndex)
    rsp = gwnet.new_message('CharacterEquipPresetSwitchRsp')
    if not st.char(cid) or idx < 0 or idx > 2:
        rsp.status = 2
        sess.send(1420, rsp, head.packet_id)
        sess.log('equip preset switch denied char=%d idx=%d' % (cid, idx))
        return
    ch = st.char(cid)
    ch['preset'] = idx
    st.mark()
    rsp.status = gwnet.STATUS_OK
    rsp.presetIndex = idx
    c = rsp.character.add()
    c.CopyFrom(_char_of(st, cid))
    equips.apply_char(c, st, cid)
    sess.send(1420, rsp, head.packet_id)
    sess.log('equip preset switch char=%d -> %d' % (cid, idx))


@on(1421)
async def h_poster_star_up(sess, head, msg):
    st = sess.state
    iid = int(msg.posterInstanceId)
    costs = [int(x) for x in msg.costPosterInstanceId]   # repeated（实测 descriptor）
    rsp = gwnet.new_message('PosterStarUpRsp')
    ok, star, used = equips.star_up_poster(st, iid, costs)
    if not ok:
        rsp.status = 2
        sess.send(1422, rsp, head.packet_id)
        sess.log('poster star up failed iid=%d costs=%s' % (iid, costs))
        return
    rsp.status = gwnet.STATUS_OK
    rsp.posterInstanceId = iid
    for c in used:
        rsp.costPosterInstanceId.append(c)
    rsp.star = star
    inst = equips.get_inst(st, 'poster', iid) or {}
    wearer = int(inst.get('wearerId') or 0)
    if wearer and st.char(wearer):
        c = rsp.character.add()
        c.CopyFrom(_char_of(st, wearer))
        equips.apply_char(c, st, wearer)
    sess.send(1422, rsp, head.packet_id)
    sess.log('poster star up iid=%d -> star %d (cost %s)' % (iid, star, used))


@on(1427)
async def h_lock_equip(sess, head, msg):
    st = sess.state
    iid = int(msg.instanceId)
    rsp = gwnet.new_message('LockEquipRsp')
    locked = equips.toggle_lock(st, iid)
    if locked is None:
        rsp.status = 2
        sess.log('lock equip failed iid=%d (unknown/poster)' % iid)
    else:
        rsp.status = gwnet.STATUS_OK
        sess.log('lock equip iid=%d -> %s' % (iid, locked))
    sess.send(1428, rsp, head.packet_id)


@on(1957)
async def h_equip_disassemble(sess, head, msg):
    st = sess.state
    wids = [int(x) for x in msg.weaponIds]
    aids = [int(x) for x in msg.armorIds]
    gained, removed = equips.disassemble(st, wids, aids)
    rsp = gwnet.new_message('EquipDisassembleRsp')
    if not removed:
        rsp.status = 2
        sess.send(1958, rsp, head.packet_id)
        sess.log('disassemble: nothing removed (w=%s a=%s)' % (wids, aids))
        return
    rsp.status = gwnet.STATUS_OK
    merged = {}
    for item_id, cnt in gained:
        if item_id:
            merged[item_id] = merged.get(item_id, 0) + int(cnt)
    if merged:
        for d in economy.grant(st, list(merged.items())):
            rsp.items.append(d)
    for iid in removed:
        if iid in wids:
            rsp.weaponIds.append(iid)
        else:
            rsp.armorIds.append(iid)
    sess.send(1958, rsp, head.packet_id)
    if merged:
        # 分解产出的材料用绝对数量同步；Rsp.items 只用于展示
        await sess.push(1400, economy.pack_abs(st, list(merged.keys())))
    sess.log('disassemble w=%s a=%s -> %s'
             % (list(rsp.weaponIds), list(rsp.armorIds), merged))


@on(1961)
async def h_weapon_strength(sess, head, msg):
    st = sess.state
    iid = int(msg.weaponInstanceId)
    rsp = gwnet.new_message('WeaponStrengthRsp')
    ok, lv, why = equips.strengthen_weapon(st, iid)
    rsp.weaponInstanceId = iid
    rsp.strengthLevel = lv
    if not ok:
        rsp.status = 2
        sess.log('weapon strength failed iid=%d why=%s' % (iid, why))
    else:
        rsp.status = gwnet.STATUS_OK
        sess.log('weapon strength iid=%d -> +%d (need %s)' % (iid, lv, why))
    sess.send(1962, rsp, head.packet_id)
    if ok and why:
        # 强化消耗的 NeedItem（返回的是 [(itemId,count)]）要按绝对数量同步
        used = [int(i) for i, _ in why if int(i or 0)]
        if used:
            await sess.push(1400, economy.pack_abs(st, used))


@on(1963)
async def h_armor_strength(sess, head, msg):
    st = sess.state
    iid = int(msg.armorInstanceId)
    rsp = gwnet.new_message('ArmorStrengthRsp')
    ok, lv, why = equips.strengthen_armor(st, iid)
    rsp.armorInstanceId = iid
    rsp.strengthLevel = lv
    if not ok:
        rsp.status = 2
        sess.log('armor strength failed iid=%d why=%s' % (iid, why))
    else:
        rsp.status = gwnet.STATUS_OK
        sess.log('armor strength iid=%d -> +%d (need %s)' % (iid, lv, why))
    sess.send(1964, rsp, head.packet_id)
    if ok and why:
        used = [int(i) for i, _ in why if int(i or 0)]
        if used:
            await sess.push(1400, economy.pack_abs(st, used))
