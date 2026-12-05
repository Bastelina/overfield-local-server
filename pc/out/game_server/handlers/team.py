# -*- coding: utf-8 -*-
"""联机组队：MPTeam 生命周期 + 信标（beacon）。

组队数据是本服内存态（官方也是场景服内存态）：服务端重启后队伍解散。
消息号：
  2406/2407 创建   2422/2423 查询   2445/2446 加入   2447/2448 退出
  2441/2442 改名   2443/2444 邀请   2449/2450 踢人   2451/2452 解散
  2419/2420 换模式 2412/2413 换角色 2414/2415 信标操作 2431/2432 开始游戏
  2469/2470 信标准备
通知：2418 信标  2421 模式  2424 场景信标  2430 可开始  2453 解散
      2454 邀请  2455 被踢  2458 成员  2460 改名  2462 进入游戏
"""
import time

import configs
import gwnet
import profile_engine as PE
import social_store
from . import on

OK = 1
FAIL = 2

# MPTeam 错误码（pb.StatusCode）
MP_TEAM_NAME_EMPTY = 1602
MP_TEAM_NAME_TOO_LONG = 1603
MP_TEAM_NAME_PURE_DIGIT = 1604
MP_TEAM_NAME_INVALID = 1605
MP_CHARACTER_INVALID = 1607
MP_NOT_IN_TEAM = 1608
MP_TEAM_NOT_LEADER = 1609
MP_TEAM_FULL = 1610
MP_INVALID_TEAM_TYPE = 1611
MP_ALREADY_IN_TEAM = 1613
MP_TEAM_NAME_UNCHANGED = 1614
MP_TEAM_NOT_EXIST = 1615
MP_INVITEE_IN_TEAM = 1619
MP_INVITEE_NOT_SAME_CHANNEL = 1620
MP_BEACON_NOT_PLACED = 1623
MP_BEACON_DUPLICATED = 1624
MP_MEMBERS_NOT_ENOUGH = 1626
MP_LEADER_CANNOT_QUIT = 1631
MP_TEAM_CANNOT_JOIN = 1637
MP_BEACON_CANNOT_MOVE = 1638
MP_BEACON_NOT_EXIST = 1639
MP_BEACON_CANNOT_PLACE = 1640
MP_BEACON_CANNOT_RETRIEVE = 1641
MP_BEACON_CANNOT_CALL_IN = 1642
MP_BEACON_CANNOT_START = 1643
MP_TEAM_NOT_READY = 1645
MP_CANNOT_CHANGE_MODE = 1646
MP_TEAM_GAME_STARTED = 1647

BEACON_UNPLACED, BEACON_PLACED, BEACON_MOVING, BEACON_CALLING, BEACON_STARTED = 0, 1, 2, 3, 4
ACTION_PLACE, ACTION_MOVE, ACTION_RETRIEVE, ACTION_CALL_IN = 1, 2, 3, 4

TEAMS = {}          # team_id -> team dict
PID_TEAM = {}       # player_id -> team_id
_NEXT_ID = [100000]


def _pid(src):
    """src 可以是 Session，也可以直接是 PlayerState。"""
    try:
        st = getattr(src, 'state', src)
        return int(getattr(st, 'd', {}).get('player_id') or 0)
    except Exception:
        return 0


def _new_id():
    _NEXT_ID[0] += 1
    if _NEXT_ID[0] > 4000000000:
        _NEXT_ID[0] = 100001
    while _NEXT_ID[0] in TEAMS:
        _NEXT_ID[0] += 1
    return _NEXT_ID[0]


def _team_of(pid):
    tid = PID_TEAM.get(int(pid or 0))
    return TEAMS.get(tid) if tid else None


def _mode_cfg(mode_id, sub_mode_id):
    try:
        for m in configs.rows('teamgameplay', 'Mode'):
            if int(m.get('ID') or 0) != int(mode_id):
                continue
            items = m.get('ModeItems') or []
            for it in items:
                if int(it.get('SubModeId') or 0) == int(sub_mode_id):
                    return it
            if not sub_mode_id and items:
                return items[0]
    except Exception:
        pass
    return None


def _resolve_mode(mode_id, sub_mode_id):
    """返回 (mode_id, sub_mode_id, cfg_item)；无效返回 (0, 0, None)。"""
    if not mode_id:
        mode_id = 1001
    cfg = _mode_cfg(mode_id, sub_mode_id)
    if cfg is None and not sub_mode_id:
        cfg = _mode_cfg(mode_id, 0)
    if cfg is None:
        return 0, 0, None
    return int(mode_id), int(cfg.get('SubModeId') or sub_mode_id or 0), cfg


def _min_members(team):
    try:
        return max(1, int(team.get('min') or 1))
    except Exception:
        return 1


def _max_members(team):
    try:
        return max(1, int(team.get('max') or 16))
    except Exception:
        return 16


def _fill_mode(mi, team):
    mi.mode_id = int(team.get('mode_id') or 0)
    mi.sub_mode_id = int(team.get('sub_mode_id') or 0)
    mi.game_mode = int(team.get('game_mode') or 0)
    mi.gameplay_id = 0


def _fill_character(ch, cid, st):
    """MPPlayerInfo.character：尽量复用 1006 的角色构造（外观/技能/装备）。"""
    cid = int(cid or 0)
    if cid <= 0:
        return
    lv = 1
    star = 1
    max_lv = 20
    try:
        lv = int(st.char_level(cid) or 1)
        c = st.char(cid) or {}
        star = int(c.get('star') or 1)
        max_lv = int(c.get('maxLevel') or 20)
    except Exception:
        pass
    try:
        cfg = PE.char_cfg().get(cid) or {}
        tmp = gwnet.new_message('PlayerMainDataRsp')
        ch.CopyFrom(PE._build_roster_char(tmp, cid, cfg, lv))
        ch.star = star
        ch.maxLevel = max_lv
    except Exception:
        ch.characterId = cid
        ch.level = lv
        ch.star = star
        ch.maxLevel = max_lv


def _member_brief(mem):
    pid = int(mem.get('pid') or 0)
    sess = social_store.online_by_pid(pid)
    if sess is not None and sess.state is not None:
        mem['brief'] = social_store.snapshot(sess.state, online=True)
        return social_store.brief_from_snapshot(mem['brief'], online=True)
    return social_store.brief_from_snapshot(mem.get('brief') or {}, online=False)


def _build_members(team):
    mm = gwnet.new_message('MPTeamMembers')
    mm.leader = int(team.get('leader') or 0)
    for pid, mem in team['members'].items():
        mp = mm.members[int(pid)]
        mp.player_id = int(pid)
        mp.player_brief.CopyFrom(_member_brief(mem))
        _fill_character(mp.player_info.character, mem.get('cid'), mem.get('state'))
    return mm


def _build_detail(team):
    d = gwnet.new_message('MPTeamDetail')
    b = d.base
    _fill_mode(b.mode_info, team)
    b.team_id = int(team['id'])
    b.team_name = str(team['name'])
    b.current_members = len(team['members'])
    b.max_members = _max_members(team)
    d.members.CopyFrom(_build_members(team))
    return d


def _send_pid(pid, mid, msg):
    s = social_store.online_by_pid(pid)
    if s is not None:
        try:
            s.send(mid, msg, pkt=0)
        except Exception:
            pass


def _member_notice(team, exclude=None):
    m = gwnet.new_message('MPTeamMemberNotice')
    m.status = OK
    m.team_id = int(team['id'])
    m.members.CopyFrom(_build_members(team))
    for pid in list(team['members']):
        if exclude is not None and int(pid) == int(exclude):
            continue
        _send_pid(pid, 2458, m)


def _can_start(team):
    b = team.get('beacon')
    if not b:
        return False
    need = _min_members(team)
    if len(team['members']) < need:
        return False
    ready = sum(1 for v in (b.get('members') or {}).values() if v)
    return ready >= need


def _refresh_can_start(team):
    b = team.get('beacon')
    if not b:
        return False
    b['can_start'] = _can_start(team)
    return b['can_start']


def _beacon_msg(team):
    b = team.get('beacon')
    if not b:
        return None
    m = gwnet.new_message('MPBeacon')
    m.owner_id = int(b.get('owner') or 0)
    m.name = str(team.get('name') or '')
    m.status = int(b.get('status') or BEACON_PLACED)
    for key, obj in (('pos', m.position), ('rot', m.rotation)):
        v = b.get(key) or (0, 0, 0)
        try:
            obj.x, obj.y, obj.z = int(round(float(v[0]))), int(round(float(v[1]))), int(round(float(v[2])))
        except Exception:
            obj.x = obj.y = obj.z = 0
    m.channel_label = int(b.get('channel') or 514)
    m.scene_id = int(b.get('scene') or 9999)
    _fill_mode(m.mode_info, team)
    for pid, ready in (b.get('members') or {}).items():
        m.members[int(pid)] = bool(ready)
    m.can_start = bool(b.get('can_start'))
    return m


def _beacon_notice(team):
    m = gwnet.new_message('MPTeamBeaconNotice')
    m.status = OK
    m.team_id = int(team['id'])
    b = _beacon_msg(team)
    if b is not None:
        m.beacon.CopyFrom(b)
    for pid in list(team['members']):
        _send_pid(pid, 2418, m)


def _can_start_notice(team):
    m = gwnet.new_message('MPBeaconCanStartNotice')
    m.status = OK
    m.team_id = int(team['id'])
    m.can_start = bool((team.get('beacon') or {}).get('can_start'))
    for pid in list(team['members']):
        _send_pid(pid, 2430, m)


def _scene_beacon_notice(sess, team):
    """给同场景同频道的人同步信标列表（含自己）。"""
    try:
        import scene_hub
        me = _pid(sess)
        d = sess.state.d
        scene = int(d.get('scene_id') or 9999)
        channel = int(d.get('channel_label') or 514)
        m = gwnet.new_message('SceneMPBeaconNotice')
        m.status = OK
        for t in TEAMS.values():
            b = t.get('beacon')
            if not b:
                continue
            if int(b.get('scene') or 0) != scene or int(b.get('channel') or 0) != channel:
                continue
            bm = _beacon_msg(t)
            if bm is not None:
                m.beacons[int(t['id'])].CopyFrom(bm)
        scene_hub.broadcast(sess, 2424, m, exclude_self=False)
    except Exception:
        pass


def _name_error(name, old=None):
    name = str(name or '').strip()
    if not name:
        return MP_TEAM_NAME_EMPTY
    if len(name) > 16:
        return MP_TEAM_NAME_TOO_LONG
    if name.isdigit():
        return MP_TEAM_NAME_PURE_DIGIT
    if any(ord(c) < 32 for c in name):
        return MP_TEAM_NAME_INVALID
    if old is not None and name == old:
        return MP_TEAM_NAME_UNCHANGED
    return 0


def _valid_char(st, cid):
    try:
        cid = int(cid or 0)
        return cid > 0 and st.char(cid) is not None
    except Exception:
        return False


def _err_rsp(name, status):
    m = gwnet.new_message(name)
    m.status = status
    return m


# ---------------- 创建 / 查询 ----------------
@on(2406)
async def h_team_create(sess, head, msg):
    st = sess.state
    me = _pid(st)
    rsp = gwnet.new_message('MPTeamCreateRsp')
    name = str(getattr(msg, 'team_name', '') or '').strip()
    err = _name_error(name)
    mode_id, sub_mode_id, cfg = _resolve_mode(
        int(getattr(msg, 'mode_id', 0) or 0),
        int(getattr(msg, 'sub_mode_id', 0) or 0))
    cid = int(getattr(msg, 'character_id', 0) or 0)
    if err:
        rsp.status = err
    elif _team_of(me) is not None:
        rsp.status = MP_ALREADY_IN_TEAM
    elif cfg is None:
        rsp.status = MP_INVALID_TEAM_TYPE
    elif not _valid_char(st, cid or (st.d.get('team') or [0])[0]):
        rsp.status = MP_CHARACTER_INVALID
    else:
        if not cid:
            cid = int((st.d.get('team') or [0])[0] or 0)
        tid = _new_id()
        team = {
            'id': tid, 'name': name, 'leader': me,
            'mode_id': mode_id, 'sub_mode_id': sub_mode_id,
            'game_mode': int(cfg.get('NewPlayMode') or 0),
            'min': int(cfg.get('PlayerMin') or 1),
            'max': int(cfg.get('PlayerMax') or 16),
            'members': {
                me: {'pid': me, 'cid': cid,
                     'brief': social_store.snapshot(st, online=True),
                     'state': st},
            },
            'beacon': None, 'started': False, 'create_time': int(time.time()),
        }
        TEAMS[tid] = team
        PID_TEAM[me] = tid
        rsp.status = OK
        rsp.team_detail.CopyFrom(_build_detail(team))
        sess.log('team create id=%d name=%r mode=%d/%d max=%d' % (
            tid, name, mode_id, sub_mode_id, _max_members(team)))
    sess.send(2407, rsp, head.packet_id)


@on(2422)
async def h_team_info(sess, head, msg):
    me = _pid(sess)
    tid = int(getattr(msg, 'team_id', 0) or 0)
    if not tid:
        t = _team_of(me)
    else:
        t = TEAMS.get(tid)
    rsp = gwnet.new_message('MPTeamInfoRsp')
    if t is None:
        rsp.status = MP_TEAM_NOT_EXIST
    else:
        rsp.status = OK
        rsp.team_detail.CopyFrom(_build_detail(t))
    sess.send(2423, rsp, head.packet_id)


# ---------------- 加入 / 邀请 ----------------
def _join_team(sess, team, cid):
    st = sess.state
    me = _pid(st)
    if not cid:
        cid = int((st.d.get('team') or [0])[0] or 0)
    team['members'][me] = {'pid': me, 'cid': cid,
                           'brief': social_store.snapshot(st, online=True),
                           'state': st}
    PID_TEAM[me] = int(team['id'])
    b = team.get('beacon')
    if b:
        b.setdefault('members', {})[me] = False
        _refresh_can_start(team)


@on(2445)
async def h_team_join(sess, head, msg):
    st = sess.state
    me = _pid(st)
    tid = int(getattr(msg, 'team_id', 0) or 0)
    cid = int(getattr(msg, 'character_id', 0) or 0)
    t = TEAMS.get(tid)
    rsp = gwnet.new_message('MPTeamJoinRsp')
    if t is None:
        rsp.status = MP_TEAM_NOT_EXIST
    elif _team_of(me) is not None:
        rsp.status = MP_ALREADY_IN_TEAM
    elif t.get('started'):
        rsp.status = MP_TEAM_GAME_STARTED
    elif len(t['members']) >= _max_members(t):
        rsp.status = MP_TEAM_FULL
    elif not _valid_char(st, cid or (st.d.get('team') or [0])[0]):
        rsp.status = MP_CHARACTER_INVALID
    else:
        _join_team(sess, t, cid)
        rsp.status = OK
        rsp.team_detail.CopyFrom(_build_detail(t))
        _member_notice(t, exclude=me)
        if t.get('beacon'):
            _beacon_notice(t)
            _can_start_notice(t)
        sess.log('team %d join %d -> %d members' % (tid, me, len(t['members'])))
    sess.send(2446, rsp, head.packet_id)


@on(2443)
async def h_team_invite(sess, head, msg):
    st = sess.state
    me = _pid(st)
    target = int(getattr(msg, 'target_id', 0) or 0)
    t = _team_of(me)
    rsp = gwnet.new_message('MPTeamInviteRsp')
    if t is None:
        rsp.status = MP_NOT_IN_TEAM
    elif int(t.get('leader') or 0) != me:
        rsp.status = MP_TEAM_NOT_LEADER
    elif target <= 0 or target == me:
        rsp.status = FAIL
    elif _team_of(target) is not None:
        rsp.status = MP_INVITEE_IN_TEAM
    else:
        tsess = social_store.online_by_pid(target)
        if tsess is None or tsess.state is None:
            rsp.status = MP_INVITEE_NOT_SAME_CHANNEL
        else:
            try:
                import scene_hub
                same = scene_hub.room_key(tsess) == scene_hub.room_key(sess)
            except Exception:
                same = True
            if not same:
                rsp.status = MP_INVITEE_NOT_SAME_CHANNEL
            else:
                n = gwnet.new_message('MPTeamInviteNotice')
                n.status = OK
                n.inviter = me
                _fill_mode(n.team_base.mode_info, t)
                n.team_base.team_id = int(t['id'])
                n.team_base.team_name = str(t['name'])
                n.team_base.current_members = len(t['members'])
                n.team_base.max_members = _max_members(t)
                tsess.send(2454, n, pkt=0)
                rsp.status = OK
                sess.log('team %d invite %d -> %d' % (t['id'], me, target))
    sess.send(2444, rsp, head.packet_id)


# ---------------- 退出 / 踢人 / 解散 ----------------
def _leave_team(pid, team):
    PID_TEAM.pop(int(pid), None)
    team['members'].pop(int(pid), None)
    b = team.get('beacon')
    if b:
        (b.get('members') or {}).pop(int(pid), None)
        _refresh_can_start(team)
    if not team['members']:
        TEAMS.pop(int(team['id']), None)
        return True
    if int(team.get('leader') or 0) == int(pid):
        team['leader'] = int(next(iter(team['members'])))
    return False


@on(2447)
async def h_team_quit(sess, head, msg):
    me = _pid(sess)
    t = _team_of(me)
    rsp = gwnet.new_message('MPTeamQuitRsp')
    if t is None:
        rsp.status = MP_NOT_IN_TEAM
        rsp.team_id = 0
    elif int(t.get('leader') or 0) == me:
        rsp.status = MP_LEADER_CANNOT_QUIT
        rsp.team_id = int(t['id'])
    else:
        tid = int(t['id'])
        gone = _leave_team(me, t)
        rsp.status = OK
        rsp.team_id = tid
        if not gone:
            _member_notice(t)
            if t.get('beacon'):
                _beacon_notice(t)
                _can_start_notice(t)
            _scene_beacon_notice(sess, t)
        sess.log('team %d quit %d' % (tid, me))
    sess.send(2448, rsp, head.packet_id)


@on(2449)
async def h_team_kick(sess, head, msg):
    me = _pid(sess)
    target = int(getattr(msg, 'target_id', 0) or 0)
    t = _team_of(me)
    rsp = gwnet.new_message('MPTeamKickMemberRsp')
    rsp.target_id = target
    if t is None:
        rsp.status = MP_NOT_IN_TEAM
    elif int(t.get('leader') or 0) != me:
        rsp.status = MP_TEAM_NOT_LEADER
    elif target not in t['members'] or target == me:
        rsp.status = FAIL
    else:
        tid = int(t['id'])
        _leave_team(target, t)
        rsp.status = OK
        n = gwnet.new_message('MPTeamPlayerKickedNotice')
        n.status = OK
        n.team_id = tid
        _send_pid(target, 2455, n)
        _member_notice(t)
        if t.get('beacon'):
            _beacon_notice(t)
            _can_start_notice(t)
            _scene_beacon_notice(sess, t)
        sess.log('team %d kick %d by %d' % (tid, target, me))
    sess.send(2450, rsp, head.packet_id)


@on(2451)
async def h_team_dismiss(sess, head, msg):
    me = _pid(sess)
    t = _team_of(me)
    rsp = gwnet.new_message('MPTeamDismissRsp')
    if t is None:
        rsp.status = MP_NOT_IN_TEAM
    elif int(t.get('leader') or 0) != me:
        rsp.status = MP_TEAM_NOT_LEADER
    else:
        tid = int(t['id'])
        rsp.status = OK
        n = gwnet.new_message('MPTeamDismissNotice')
        n.status = OK
        n.team_id = tid
        for pid in list(t['members']):
            PID_TEAM.pop(int(pid), None)
            _send_pid(pid, 2453, n)
        TEAMS.pop(tid, None)
        _scene_beacon_notice(sess, t)
        sess.log('team %d dismissed by %d' % (tid, me))
    sess.send(2452, rsp, head.packet_id)


# ---------------- 改名 / 模式 / 换角色 ----------------
@on(2441)
async def h_team_rename(sess, head, msg):
    me = _pid(sess)
    t = _team_of(me)
    name = str(getattr(msg, 'new_name', '') or '').strip()
    rsp = gwnet.new_message('MPTeamRenameRsp')
    if t is None:
        rsp.status = MP_NOT_IN_TEAM
    elif int(t.get('leader') or 0) != me:
        rsp.status = MP_TEAM_NOT_LEADER
    else:
        err = _name_error(name, t.get('name'))
        if err:
            rsp.status = err
        else:
            t['name'] = name
            rsp.status = OK
            rsp.new_name = name
            rsp.team_id = int(t['id'])
            n = gwnet.new_message('MPTeamRenameNotice')
            n.status = OK
            n.team_id = int(t['id'])
            n.team_name = name
            for pid in list(t['members']):
                _send_pid(pid, 2460, n)
            if t.get('beacon'):
                _beacon_notice(t)
            sess.log('team %d rename %r' % (t['id'], name))
    sess.send(2442, rsp, head.packet_id)


@on(2419)
async def h_team_mode_change(sess, head, msg):
    me = _pid(sess)
    t = _team_of(me)
    mode_id, sub_mode_id, cfg = _resolve_mode(
        int(getattr(msg, 'mode_id', 0) or 0),
        int(getattr(msg, 'sub_mode_id', 0) or 0))
    rsp = gwnet.new_message('MPTeamGameModeChangeRsp')
    if t is None:
        rsp.status = MP_NOT_IN_TEAM
    elif int(t.get('leader') or 0) != me:
        rsp.status = MP_TEAM_NOT_LEADER
    elif t.get('started'):
        rsp.status = MP_TEAM_GAME_STARTED
    elif t.get('beacon'):
        rsp.status = MP_CANNOT_CHANGE_MODE
    elif cfg is None:
        rsp.status = MP_INVALID_TEAM_TYPE
    elif len(t['members']) > int(cfg.get('PlayerMax') or 16):
        rsp.status = MP_TEAM_FULL
    else:
        t['mode_id'] = mode_id
        t['sub_mode_id'] = sub_mode_id
        t['game_mode'] = int(cfg.get('NewPlayMode') or 0)
        t['min'] = int(cfg.get('PlayerMin') or 1)
        t['max'] = int(cfg.get('PlayerMax') or 16)
        rsp.status = OK
        rsp.team_id = int(t['id'])
        _fill_mode(rsp.game_mode, t)
        n = gwnet.new_message('MPTeamGameModeChangeNotice')
        n.status = OK
        n.team_id = int(t['id'])
        _fill_mode(n.game_mode, t)
        for pid in list(t['members']):
            _send_pid(pid, 2421, n)
        sess.log('team %d mode -> %d/%d' % (t['id'], mode_id, sub_mode_id))
    sess.send(2420, rsp, head.packet_id)


@on(2412)
async def h_team_swap_character(sess, head, msg):
    st = sess.state
    me = _pid(st)
    cid = int(getattr(msg, 'character_id', 0) or 0)
    t = _team_of(me)
    rsp = gwnet.new_message('MPSwapCharacterRsp')
    if t is None:
        rsp.status = MP_NOT_IN_TEAM
    elif not _valid_char(st, cid):
        rsp.status = MP_CHARACTER_INVALID
    else:
        t['members'][me]['cid'] = cid
        t['members'][me]['state'] = st
        rsp.status = OK
        _fill_character(rsp.new_info.character, cid, st)
        _member_notice(t)
        sess.log('team %d swap char %d -> %d' % (t['id'], me, cid))
    sess.send(2413, rsp, head.packet_id)


# ---------------- 信标 ----------------
@on(2414)
async def h_beacon_action(sess, head, msg):
    st = sess.state
    me = _pid(st)
    action = int(getattr(msg, 'action', 0) or 0)
    t = _team_of(me)
    rsp = gwnet.new_message('MPBeaconActionRsp')
    if t is None:
        rsp.status = MP_NOT_IN_TEAM
        sess.send(2415, rsp, head.packet_id)
        return
    rsp.team_id = int(t['id'])
    b = t.get('beacon')
    if action == ACTION_PLACE:
        if b:
            rsp.status = MP_BEACON_DUPLICATED
        else:
            pos = getattr(msg, 'position', None)
            rot = getattr(msg, 'rotation', None)
            b = {
                'owner': me, 'status': BEACON_PLACED,
                'pos': (getattr(pos, 'x', 0), getattr(pos, 'y', 0), getattr(pos, 'z', 0)) if pos is not None else (0, 0, 0),
                'rot': (getattr(rot, 'x', 0), getattr(rot, 'y', 0), getattr(rot, 'z', 0)) if rot is not None else (0, 0, 0),
                'scene': int(st.d.get('scene_id') or 9999),
                'channel': int(st.d.get('channel_label') or 514),
                'members': {int(pid): False for pid in t['members']},
                'can_start': False,
            }
            b['members'][me] = True
            t['beacon'] = b
            _refresh_can_start(t)
            rsp.status = OK
            sess.log('team %d beacon place by %d scene=%d' % (t['id'], me, b['scene']))
    elif action == ACTION_MOVE:
        if not b:
            rsp.status = MP_BEACON_NOT_EXIST
        elif int(b.get('owner') or 0) != me and int(t.get('leader') or 0) != me:
            rsp.status = MP_BEACON_CANNOT_MOVE
        else:
            pos = getattr(msg, 'position', None)
            rot = getattr(msg, 'rotation', None)
            if pos is not None:
                b['pos'] = (getattr(pos, 'x', 0), getattr(pos, 'y', 0), getattr(pos, 'z', 0))
            if rot is not None:
                b['rot'] = (getattr(rot, 'x', 0), getattr(rot, 'y', 0), getattr(rot, 'z', 0))
            b['status'] = BEACON_MOVING
            rsp.status = OK
    elif action == ACTION_RETRIEVE:
        if not b:
            rsp.status = MP_BEACON_NOT_EXIST
        elif int(b.get('owner') or 0) != me and int(t.get('leader') or 0) != me:
            rsp.status = MP_BEACON_CANNOT_RETRIEVE
        else:
            t['beacon'] = None
            rsp.status = OK
            sess.log('team %d beacon retrieve by %d' % (t['id'], me))
    elif action == ACTION_CALL_IN:
        if not b:
            rsp.status = MP_BEACON_NOT_EXIST
        else:
            b['status'] = BEACON_CALLING
            rsp.status = OK
    else:
        rsp.status = FAIL
    if rsp.status == OK:
        bm = _beacon_msg(t)
        if bm is not None:
            rsp.beacon.CopyFrom(bm)
        _beacon_notice(t)
        _can_start_notice(t)
        _scene_beacon_notice(sess, t)
    sess.send(2415, rsp, head.packet_id)


@on(2469)
async def h_beacon_ready(sess, head, msg):
    st = sess.state
    me = _pid(st)
    tid = int(getattr(msg, 'team_id', 0) or 0)
    ready = bool(getattr(msg, 'is_ready', False))
    rsp = gwnet.new_message('MPBeaconPlayerReadyRsp')
    t = _team_of(me)
    if t is None or (tid and int(t.get('id') or 0) != tid):
        rsp.status = MP_NOT_IN_TEAM
    elif not t.get('beacon'):
        rsp.status = MP_BEACON_NOT_PLACED
    else:
        t['beacon'].setdefault('members', {})[me] = ready
        _refresh_can_start(t)
        rsp.status = OK
        _beacon_notice(t)
        _can_start_notice(t)
        sess.log('team %d beacon ready %d=%s can_start=%s' % (
            t['id'], me, ready, t['beacon']['can_start']))
    sess.send(2470, rsp, head.packet_id)


# ---------------- 开始游戏 ----------------
@on(2431)
async def h_team_game_start(sess, head, msg):
    me = _pid(sess)
    t = _team_of(me)
    rsp = gwnet.new_message('MPGameStartRsp')
    if t is None:
        rsp.status = MP_NOT_IN_TEAM
    elif int(t.get('leader') or 0) != me:
        rsp.status = MP_TEAM_NOT_LEADER
    elif t.get('started'):
        rsp.status = MP_TEAM_GAME_STARTED
    elif not t.get('beacon'):
        rsp.status = MP_BEACON_NOT_PLACED
    elif len(t['members']) < _min_members(t):
        rsp.status = MP_MEMBERS_NOT_ENOUGH
    elif not _can_start(t):
        rsp.status = MP_BEACON_CANNOT_START
    else:
        t['started'] = True
        t['beacon']['status'] = BEACON_STARTED
        rsp.status = OK
        rsp.team_id = int(t['id'])
        n = gwnet.new_message('PlayerMPGameNotice')
        n.status = OK
        n.m_p_team.CopyFrom(_build_detail(t))
        bm = _beacon_msg(t)
        if bm is not None:
            n.beacon.CopyFrom(bm)
        for pid in list(t['members']):
            _send_pid(pid, 2462, n)
        _beacon_notice(t)
        sess.log('team %d game start (%d/%d members)' % (
            t['id'], len(t['members']), _max_members(t)))
    sess.send(2432, rsp, head.packet_id)


def on_disconnect(sess):
    """会话断开：从队伍移除并在内存里解散空队（由 server.py 调用）。"""
    if getattr(sess, 'state', None) is None:
        return
    me = _pid(sess)
    t = _team_of(me)
    if t is None:
        return
    tid = int(t['id'])
    gone = _leave_team(me, t)
    if not gone:
        _member_notice(t)
        if t.get('beacon'):
            _beacon_notice(t)
            _can_start_notice(t)
    try:
        sess.log('team %d member %d disconnected%s' % (tid, me, ' (empty, removed)' if gone else ''))
    except Exception:
        pass
