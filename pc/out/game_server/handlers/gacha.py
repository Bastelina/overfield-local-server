# -*- coding: utf-8 -*-
"""抽卡招募：1443 列表 / 1445 单抽十连 / 1449 记录 / 4543 选池 / 2207 定向 / 1447 自选满抽。"""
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
import random, time, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(1, (_R + r'/out/server_skel'))
import gwnet, configs, economy, fashions, equips, gacha_override, stage_unlock
from . import on

# 官方概率（StringGacha 3006 招募说明）：
#   SR 映像 92.2% / SSR 映像 0.8% / SR 角色 6% / SSR 角色 1%（其中限定占 50%）
# 10 连保底至少 1 名 SR 角色；限定池 70 抽必得当期限定。
RATE_SR_FOOT = 92.2
RATE_SSR_FOOT = 0.8
RATE_SR_CHAR = 6.0
RATE_SSR_CHAR = 1.0
FEATURED_SSR_SHARE = 0.5
ITEM_STARDUST = 111          # 星尘
ITEM_SKIN_COUPON = 107       # 时装券
# 这 3 个角色在 Steam 客户端没有立绘资源（抽到会显示白卡），不进随机池。
BAD_CHARS = {102003, 103001, 403003}

_ITEM_ROWS = None
_GACHA_POOL = None
_GACHA_INFO = None


def _items():
    global _ITEM_ROWS
    if _ITEM_ROWS is None:
        _ITEM_ROWS = configs.by_id('item', 'Item')
    return _ITEM_ROWS


def _item_row(iid):
    return _items().get(int(iid)) or {}


def _quality(iid):
    try:
        return int(_item_row(iid).get('Quality') or 0)
    except Exception:
        return 0


def _tag(iid):
    return configs.item_tag(int(iid))


def _pool_table():
    global _GACHA_POOL
    if _GACHA_POOL is None:
        _GACHA_POOL = configs.by_id('gacha', 'Pool')
    return _GACHA_POOL


def _info_table():
    global _GACHA_INFO
    if _GACHA_INFO is None:
        _GACHA_INFO = configs.by_id('gacha', 'Info')
    return _GACHA_INFO


def _gacha_state(st, gid):
    g = st.d['gacha'].setdefault(str(gid), {})
    g.setdefault('times', 0)
    g.setdefault('pity', 0)
    g.setdefault('choose_pool_id', 0)
    return g


def _has_featured(gid):
    return bool(_featured_pools(gid))


def _pity_target(gid):
    """保底抽数：限定池 70；1000 普通池 50；2000 新手池 40；其余 70。"""
    if _has_featured(gid):
        return 70
    return {1000: 50, 2000: 40}.get(int(gid), 70)


def _gacha_info(st, gid):
    cfg = _info_table().get(int(gid)) or {}
    g = _gacha_state(st, gid)
    info = gwnet.new_message('GachaInfo')
    info.gachaId = int(gid)
    info.gachaTimes = int(g['times'])
    info.hasFullPick = bool(cfg.get('BigGuaranteePoolID'))
    # 1000/4000 的单抽没有 ConsumeItem1ID（配置里是免费/单独计费入口）。
    # 客户端在 isFree=False 且没有单抽消耗时会把按钮画出来但不可点；
    # 这里标记为可用的免费入口，实际扣费仍由服务端按 ConsumeItem2 折算。
    info.isFree = not bool(cfg.get('ConsumeItem1ID'))
    info.guarantee = max(0, _pity_target(gid) - int(g['pity']))
    # 官方池子的 UP 角色：限定池用 CharacterID1；新手池的 OptionalUpItem 由
    # 玩家在 4543 选池后写入存档。未选时保持 0，不能把 OptionalPoolID(500)
    # 当成已选池 ID 下发，否则客户端会把 2000 池渲染成错误的“自选”页。
    info.optionalUpItem = int(cfg.get('OptionalUpItem') or cfg.get('CharacterID1') or 0)
    info.optionalValue = int(cfg.get('OptionalValue') or cfg.get('OptionalNum') or 0)
    info.choose_pool_id = int(g.get('choose_pool_id') or 0)
    return info


@on(1443)
async def h_gacha_list(sess, head, msg):
    # 默认不用真服 1444 抓包：抓包只代表录制那一刻的卡池，会只剩常驻池。
    # 需要原样回放时设 GS_GACHA_CAPTURE=1。
    cap = sess.capture(1444) if os.environ.get('GS_GACHA_CAPTURE') == '1' else None
    if cap:
        sess.send_raw(1444, cap, head.packet_id)
        sess.log('gacha list replay from capture (%dB)' % len(cap))
        return
    m = gwnet.new_message('GachaListRsp')
    m.status = gwnet.STATUS_OK
    now = os.environ.get('GS_GACHA_NOW') or time.strftime('%Y-%m-%d %H:%M:%S')
    # 默认全下发；面板「引导 / 解锁」关闭卡池全开后，回到按配置日期过滤。
    all_pools = stage_unlock.gacha_all_enabled(sess.state)
    for gid, cfg in configs.unique_gacha_infos().items():
        custom = gacha_override.get_time(gid)
        op = str((custom or {}).get('opening') or '')
        cl = str((custom or {}).get('closing') or '')
        if custom is None:
            op = str(cfg.get('OpeningTime') or '')
            cl = str(cfg.get('ClosingTime') or '')
        natural = ((not op or now >= op) and (not cl or now <= cl))
        allow = natural if custom is not None else (natural or all_pools)
        included, _forced = gacha_override.effective(gid, allow)
        if not included:
            continue
        m.gachas.append(_gacha_info(sess.state, gid))
    sess.send(1444, m, head.packet_id)
    sess.log('gacha list -> %d pools (generated) ids=%s' % (
        len(m.gachas), [int(x.gachaId) for x in m.gachas]))


def _pool_ids(gid):
    """Gacha.Pool 行；103xxx 这类动态 ID 用 Info.TextID 映射到 300x。"""
    row = _pool_table().get(int(gid))
    if not row:
        info = _info_table().get(int(gid)) or {}
        for key in ('TextID', 'Method1ID'):
            rid = int(info.get(key) or 0)
            if rid and rid != int(gid) and rid in _pool_table():
                row = _pool_table().get(rid)
                break
    ids = [int(x['FreeGachaPoolID']) for x in (row or {}).get('Items') or []
           if x.get('FreeGachaPoolID')]
    return ids or [100, 200, 300, 400]


def _pools_by_kind(gid):
    """把子池按官方四类拆开：foot_sr/foot_ssr/char_sr/char_ssr/featured/generic。"""
    out = {'foot_sr': [], 'foot_ssr': [], 'char_sr': [], 'char_ssr': [],
           'featured': [], 'generic': []}
    for pid in _pool_ids(gid):
        items = configs.reward_pool_items(pid)
        if not items:
            continue
        tag = _tag(items[0])
        q = _quality(items[0])
        if tag == 5 and q == 3:
            out['foot_sr'].append(pid)
        elif tag == 5 and q == 4:
            out['foot_ssr'].append(pid)
        elif tag == 7 and q == 3:
            out['char_sr'].append(pid)
        elif tag == 7 and q == 4:
            if pid in (100, 200, 300, 400):
                out['char_ssr'].append(pid)
            else:
                out['featured'].append(pid)   # 3006 这类当期限定子池
        else:
            out['generic'].append(pid)
    return out


def _featured_pools(gid):
    return _pools_by_kind(gid)['featured']


def _pick_item(pool_ids, chars=False):
    pool = []
    for pid in pool_ids:
        for iid in configs.reward_pool_items(pid):
            iid = int(iid)
            if chars and iid in BAD_CHARS:
                continue
            pool.append(iid)
    return random.choice(pool) if pool else None


def _choose(gid, force=None):
    """返回 (kind, itemId)。kind 用于结算/记录；force='sr_char' 用于十连保底。

    爆率来自 gacha_override：每个池可以单独覆盖，未设置则使用全局默认。
    四项是权重（正常情况下合计 100），限定占比只在有 featured 子池的池生效。
    """
    kinds = _pools_by_kind(gid)
    has_f = bool(kinds['featured'])
    rates = gacha_override.get_rates(gid)
    sr_foot = float(rates.get('sr_foot', RATE_SR_FOOT))
    ssr_foot = float(rates.get('ssr_foot', RATE_SSR_FOOT))
    sr_char = float(rates.get('sr_char', RATE_SR_CHAR))
    ssr_char = float(rates.get('ssr_char', RATE_SSR_CHAR))
    share = max(0.0, min(1.0, float(rates.get('featured_share', 50.0)) / 100.0))
    if force == 'featured' and has_f:
        iid = _pick_item(kinds['featured'], chars=True)
        if iid is not None:
            return 'featured', int(iid)
        force = 'ssr_char'
    choices = []
    if force == 'ssr_char':
        choices = [('char_ssr', ssr_char * (1 - share if has_f else 1))]
        if has_f:
            choices.append(('featured', ssr_char * share))
    elif force == 'any_char':
        choices = [('char_sr', sr_char), ('char_ssr', ssr_char * (1 - share if has_f else 1))]
        if has_f:
            choices.append(('featured', ssr_char * share))
    else:
        if kinds['foot_sr']:
            choices.append(('foot_sr', sr_foot))
        if kinds['foot_ssr']:
            choices.append(('foot_ssr', ssr_foot))
        if kinds['char_sr']:
            choices.append(('char_sr', sr_char))
        if kinds['char_ssr'] or has_f:
            choices.append(('char_ssr', ssr_char * (1 - share if has_f else 1)))
        if has_f:
            choices.append(('featured', ssr_char * share))
    if not choices:
        # 武器/时装等非角色池：保持原来的通用池随机
        if kinds['generic']:
            iid = _pick_item(kinds['generic'])
            return 'generic', iid
        iid = _pick_item(_pool_ids(gid))
        return 'generic', iid

    kind = economy.roll_weighted([(k, w) for k, w in choices if w > 0])
    pools = kinds['featured'] if kind == 'featured' else kinds.get(kind) or []
    iid = _pick_item(pools, chars=(kind in ('char_sr', 'char_ssr', 'featured')))
    if iid is None and kinds['char_sr']:
        kind = 'char_sr'
        iid = _pick_item(kinds['char_sr'], chars=True)
    if iid is None:
        iid = 101
        kind = 'generic'
    return kind, int(iid)


def _character_detail(st, cid, is_new=True):
    """角色卡 ItemDetail，带 mainItem.character：

    客户端 BagModel 对 tag=Character 的条目会读 character 子消息来建角色；
    只发 baseItem 的话新角色要等下次登录 1006 才出现。
    """
    cid = int(cid)
    d = economy.make_detail(cid, 1, is_new=is_new)
    ch = d.mainItem.character
    stc = st.char(cid) or {}
    cfg = configs.characters().get(cid) or {}
    ch.characterId = cid
    ch.level = int(stc.get('level') or 1)
    ch.exp = int(stc.get('exp') or 0)
    ch.star = int(stc.get('star') or 1)
    ch.maxLevel = int(stc.get('maxLevel') or 20)
    fashions.apply_char_pb(ch, st, cid)
    equips.apply_char(ch, st, cid)
    for sid in list(cfg.get('SpellIDs') or []) + list(cfg.get('ExSpellIDs') or []):
        sk = ch.characterSkillList.add()
        sk.skillId = int(sid)
        sk.skillLevel = int((stc.get('skills') or {}).get(str(sid)) or 1)
    return d


def _certificate(cid):
    row = configs.characters().get(int(cid)) or {}
    rid = int(row.get('RepeatItemID') or 0)
    if rid:
        return rid
    return int(configs.char_fragment_item(int(cid)) or 0)


def _grant_result(st, kind, iid):
    """结算一次抽卡，返回 (展示用 ItemDetail 列表, 需要同步的 itemId 集合)。

    概率/重复规则按 StringGacha：SSR 角色重复=3 升星证明+16 星尘（满 5 星后 40 星尘），
    SR 角色重复=3 证明+3 星尘（满 5 星后 12 星尘）；映像重复=20/15 星尘；
    每次招募附赠时装券（SSR 角色 1500 / SR 角色与 SSR 映像 500 / SR 映像 50）。
    """
    iid = int(iid)
    tag, q = _tag(iid), _quality(iid)
    changed = set()
    if tag == 7:
        cid = iid
        owned = bool(st.char(cid))
        if not owned:
            st.add_char(cid, 1)
        # 抽卡结果列表只放“主结果”：新角色/重复角色都显示角色卡，
        # 但重复的 isNew=False（不显示 New 角标）；证明/星尘/时装券只进背包
        main = _character_detail(st, cid, is_new=not owned)
        if not owned:
            coupon = 1500 if q >= 4 else 500
            economy.grant(st, [(ITEM_SKIN_COUPON, coupon)])
            changed.add(ITEM_SKIN_COUPON)
        else:
            star = int((st.char(cid) or {}).get('star') or 1)
            if star < 5:
                cert = _certificate(cid)
                grants = ([(cert, 3)] if cert else []) + [(ITEM_STARDUST, 16 if q >= 4 else 3)]
            else:
                grants = [(ITEM_STARDUST, 40 if q >= 4 else 12)]
            for gid, n in grants:
                economy.grant(st, [(gid, n)])
                changed.add(gid)
        return main, changed
    if tag == 5:
        is_new = st.item_count(iid) == 0
        main = economy.make_detail(iid, 1, is_new=is_new)
        if is_new:
            economy.grant(st, [(iid, 1)])
            changed.add(iid)
            coupon = 500 if q >= 4 else 50
            economy.grant(st, [(ITEM_SKIN_COUPON, coupon)])
            changed.add(ITEM_SKIN_COUPON)
        else:
            n = 20 if q >= 4 else 15
            economy.grant(st, [(ITEM_STARDUST, n)])
            changed.add(ITEM_STARDUST)
        return main, changed
    economy.grant(st, [(iid, 1)])
    changed.add(iid)
    return economy.make_detail(iid, 1), changed


@on(1445)
async def h_gacha_draw(sess, head, msg):
    st = sess.state
    gid = int(msg.gachaId)
    cfg = configs.gacha_infos().get(gid)
    is_single = bool(msg.isSingle)
    times = 1 if is_single else 10

    # 消耗：单抽走 Method1（ConsumeItem1*），十连走 Method2（ConsumeItem2*）。
    # 以前把两组都乘上去，2000 池单抽会被扣 1+10=11 张券（客户端只显示 1 张）。
    # 全球服动态池（3017/903017）按 110 ×抽数。
    if cfg is None:
        cost = [(110, times)]
    elif is_single:
        if int(cfg.get('ConsumeItem1ID') or 0):
            cost = [(int(cfg['ConsumeItem1ID']), int(cfg.get('ConsumeItem1Num') or 1))]
        elif int(cfg.get('ConsumeItem2ID') or 0):
            n = int(cfg.get('ConsumeItem2Num') or 1)
            cnt = max(1, int(cfg.get('Method2Count') or 10))
            cost = [(int(cfg['ConsumeItem2ID']), max(1, int(round(n / float(cnt)))))]
        else:
            cost = []
    else:
        if int(cfg.get('ConsumeItem2ID') or 0):
            cost = [(int(cfg['ConsumeItem2ID']), int(cfg.get('ConsumeItem2Num') or 1))]
        elif int(cfg.get('ConsumeItem1ID') or 0):
            cost = [(int(cfg['ConsumeItem1ID']), int(cfg.get('ConsumeItem1Num') or 1) * times)]
        else:
            cost = []
    for iid, need in cost:
        if not st.spend(iid, need):
            rsp = gwnet.new_message('GachaRsp')
            rsp.status = 2
            sess.send(1446, rsp, head.packet_id)
            sess.log('gacha %d denied (need %d x%d)' % (gid, iid, need))
            return

    g = _gacha_state(st, gid)
    g['times'] = int(g['times']) + times
    rsp = gwnet.new_message('GachaRsp')
    rsp.status = gwnet.STATUS_OK
    changed = set()
    results = []
    chars_before = set(st.d.get('characters') or {})
    pity_target = _pity_target(gid)
    featured_pool = bool(_featured_pools(gid))
    got_char = False
    for i in range(times):
        force = None
        # 保底：限定池第 70 抽必得当期角色；普通池到 pity 必得 SSR 角色
        if int(g['pity']) + 1 >= pity_target:
            force = 'featured' if featured_pool else 'ssr_char'
        # 十连保底：最后一抽仍没出 SR+ 角色时，强制给一个角色
        if times == 10 and i == times - 1 and not got_char:
            force = force or 'any_char'
        kind, iid = _choose(gid, force)
        main, ch = _grant_result(st, kind, iid)
        if main is not None:
            rsp.items.append(main)
        changed |= ch
        results.append((kind, iid))
        st.d['gacha_records'].append({'gachaId': gid, 'itemId': int(iid),
                                      'gachaTime': int(time.time())})
        if kind in ('char_sr', 'char_ssr', 'featured'):
            got_char = True
        if featured_pool:
            # 限定池只在下当期角色时重置，普通 SSR 不重置
            g['pity'] = 0 if kind == 'featured' else int(g['pity']) + 1
        else:
            g['pity'] = 0 if kind == 'char_ssr' else int(g['pity']) + 1
    st.mark()
    st.save()   # 抽卡结果立即落盘，避免“抽了没入库”
    # 消耗的抽卡券也要随 1400 同步（num=扣完后的总数），否则客户端余额不变
    for iid, _need in cost:
        changed.add(int(iid))
    rsp.info.CopyFrom(_gacha_info(st, gid))
    sess.send(1446, rsp, head.packet_id)
    pack = economy.push_pack(st, changed=[(i, st.item_count(i)) for i in sorted(changed)])
    # 新角色：1400 里带 character 子消息 + 默认外观时装，
    # 这样抽到后角色列表/模型立即出现，不必等下次登录 1006。
    extra_f = []
    for cid_s in set(st.d.get('characters') or {}) - chars_before:
        cid = int(cid_s)
        try:
            pack.items.append(_character_detail(st, cid))
            extra_f.extend(fashions.default_ids(cid))
        except Exception:
            pass
    for fid in dict.fromkeys(extra_f):
        pack.items.append(fashions.item_detail(fid, st=st))
    await sess.push(1400, pack)
    sess.log('gacha %d x%d -> %s (pity=%d/%d)' % (gid, times, results, g['pity'], pity_target))


@on(1449)
async def h_gacha_record(sess, head, msg):
    st = sess.state
    gid = int(msg.gachaId)
    recs = [r for r in st.d['gacha_records'] if int(r['gachaId']) == gid]
    m = gwnet.new_message('GachaRecordRsp')
    m.status = gwnet.STATUS_OK
    m.gachaId = gid
    m.page = 1
    m.totalPage = max(1, (len(recs) + 49) // 50)
    for r in recs[-50:]:
        e = m.records.add()
        e.gachaId = int(r['gachaId'])
        e.itemId = int(r['itemId'])
        e.gachaTime = int(r['gachaTime'])
    sess.send(1450, m, head.packet_id)


@on(4543)
async def h_choose_gacha(sess, head, msg):
    st = sess.state
    gid = int(msg.gacha_id) if msg.gacha_id else int(msg.choose_gacha_pool or 0)
    if gid == 0:
        gid = int(next(iter(configs.gacha_infos())))
    g = _gacha_state(st, gid)
    g['choose_pool_id'] = int(msg.choose_gacha_pool or 0)
    st.mark()
    rsp = gwnet.new_message('ChooseGachaRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.choose_gacha_pool = int(msg.choose_gacha_pool or 0)
    rsp.gacha_id = gid
    sess.send(4544, rsp, head.packet_id)


@on(2207)
async def h_optional_up(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('OptionalUpPoolItemRsp')
    rsp.status = gwnet.STATUS_OK
    sess.send(2208, rsp, head.packet_id)


@on(1447)
async def h_gacha_full_pick(sess, head, msg):
    st = sess.state
    gid = int(msg.gachaId)
    iid = int(msg.itemId)
    economy.grant_card(st, iid)
    st.mark()
    rsp = gwnet.new_message('GachaFullPickRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.item.append(economy.make_detail(iid, 1))
    sess.send(1448, rsp, head.packet_id)
    await sess.push(1400, economy.push_pack(st))
