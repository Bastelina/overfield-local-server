# -*- coding: utf-8 -*-
"""玩家查找 / 名片快照（社交、组队、好友传送共用）。

在线玩家直接复用 Session.state；离线玩家按 data/players/<uid>.json 里的
player_id 反查。好友/申请/黑名单都存 player_id 字符串键，离线时用快照，
上线后优先取实时存档。
"""
import json
import os

import configs
import gwnet
import state as state_mod

# 好友上限（官方状态码 FRIEND_LIMIT=783）
FRIEND_LIMIT = 50
APPLY_LIMIT = 30

_FS = 'friends'
_APIN = 'apply_in'
_APOUT = 'apply_out'
_BLACK = 'black'


def sessions():
    """延迟导入 server，避免 handlers 导入期的循环依赖。"""
    try:
        import server
        return list(server.SESSIONS.values())
    except Exception:
        return []


def online_by_pid(pid):
    pid = int(pid or 0)
    if pid <= 0:
        return None
    for s in sessions():
        st = getattr(s, 'state', None)
        if st is None:
            continue
        try:
            if int(st.d.get('player_id') or 0) == pid:
                return s
        except Exception:
            continue
    return None


def online_by_uid(uid):
    uid = str(uid or '')
    for s in sessions():
        if str(getattr(s, 'uid', '')) == uid and getattr(s, 'state', None) is not None:
            return s
    return None


def player_dir():
    return getattr(state_mod, 'PLAYER_DIR',
                   os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                'data', 'players'))


def iter_offline_dicts(skip_pids=None):
    """遍历离线存档 dict（不构造 PlayerState，避免无谓的迁移写盘）。"""
    skip = set(int(x) for x in (skip_pids or ()) if int(x or 0) > 0)
    try:
        names = os.listdir(player_dir())
    except OSError:
        return
    for fn in names:
        if not fn.endswith('.json'):
            continue
        p = os.path.join(player_dir(), fn)
        try:
            with open(p, 'r', encoding='utf-8-sig') as f:
                d = json.load(f)
        except Exception:
            continue
        try:
            pid = int(d.get('player_id') or 0)
        except Exception:
            continue
        if pid <= 0 or pid in skip:
            continue
        yield fn[:-5], d


def find_dict(pid, include_online=True):
    """按 player_id 找存档 dict；返回 (uid, dict, session) 或 (None, None, None)。"""
    pid = int(pid or 0)
    if pid <= 0:
        return None, None, None
    if include_online:
        s = online_by_pid(pid)
        if s is not None and s.state is not None:
            return str(s.uid), s.state.d, s
    online_pids = set()
    if include_online:
        for s in sessions():
            st = getattr(s, 'state', None)
            if st is not None:
                try:
                    online_pids.add(int(st.d.get('player_id') or 0))
                except Exception:
                    pass
    for uid, d in iter_offline_dicts(skip_pids=online_pids):
        try:
            if int(d.get('player_id') or 0) == pid:
                return uid, d, None
        except Exception:
            continue
    return None, None, None


def find_state(pid):
    """按 player_id 找可写 PlayerState；返回 (state, session)，找不到 (None, None)。

    在线玩家返回会话里的 state；离线玩家新建 PlayerState（调用方改完需 save）。
    """
    pid = int(pid or 0)
    s = online_by_pid(pid)
    if s is not None and s.state is not None:
        return s.state, s
    uid, d, _ = find_dict(pid, include_online=False)
    if uid is None:
        return None, None
    try:
        return state_mod.PlayerState(uid, load=True), None
    except Exception:
        return None, None


def _d(src):
    return src.d if hasattr(src, 'd') else (src or {})


def _lead_char(d):
    try:
        team = d.get('team') or []
        return int(team[0]) if team else 0
    except Exception:
        return 0


def snapshot(src, online=None):
    """名片字段快照（JSON 可存），用于离线好友/申请/黑白名单。"""
    d = _d(src)
    pid = int(d.get('player_id') or 0)
    if online is None:
        online = online_by_pid(pid) is not None
    return {
        'playerId': pid,
        'nickName': str(d.get('name') or ''),
        'level': int(d.get('player_level') or 1),
        'head': int(d.get('head') or 9004),
        'lastLoginTime': int(d.get('last_login') or 0),
        'teamLeaderBadge': int(d.get('team_leader_badge') or 0),
        'sex': int(d.get('sex') or 1),
        'phoneBackground': int(d.get('phone_background') or 8000),
        'isOnline': bool(online),
        'sign': str(d.get('sign') or ''),
        'guildName': str(d.get('guild_name') or ''),
        'characterId': _lead_char(d),
        'createTime': int(d.get('create_time') or 0),
        'playerLabel': int(d.get('player_label') or pid),
        'gardenLikeNum': int(d.get('garden_likes') or 0),
        'account_type': 9999,
        'birthday': str(d.get('birthday') or ''),
        'hide_value': int(d.get('hide_value') or 0),
        'avatar_frame': int(d.get('avatar_frame') or 0),
        'phone_case': int(d.get('phone_case') or 0),
    }


def brief(src, online=None):
    """构造 pb.PlayerBriefInfo。src 可以是 PlayerState 或存档 dict。"""
    d = _d(src)
    snap = snapshot(d, online=online)
    return brief_from_snapshot(snap, online=snap['isOnline'])


def brief_from_snapshot(snap, online=None):
    m = gwnet.new_message('PlayerBriefInfo')
    snap = snap or {}
    m.playerId = int(snap.get('playerId') or 0)
    m.nickName = str(snap.get('nickName') or '')
    m.level = int(snap.get('level') or 1)
    m.head = int(snap.get('head') or 9004)
    m.lastLoginTime = int(snap.get('lastLoginTime') or 0)
    m.teamLeaderBadge = int(snap.get('teamLeaderBadge') or 0)
    m.sex = int(snap.get('sex') or 1)
    m.phoneBackground = int(snap.get('phoneBackground') or 8000)
    m.isOnline = bool(snap.get('isOnline')) if online is None else bool(online)
    m.sign = str(snap.get('sign') or '')
    m.guildName = str(snap.get('guildName') or '')
    m.characterId = int(snap.get('characterId') or 0)
    m.createTime = int(snap.get('createTime') or 0)
    m.playerLabel = int(snap.get('playerLabel') or 0)
    m.gardenLikeNum = int(snap.get('gardenLikeNum') or 0)
    m.account_type = int(snap.get('account_type') or 9999)
    m.birthday = str(snap.get('birthday') or '')
    m.hide_value = int(snap.get('hide_value') or 0)
    m.avatar_frame = int(snap.get('avatar_frame') or 0)
    m.phone_case = int(snap.get('phone_case') or 0)
    return m


def social(src):
    """取（并初始化）存档里的社交容器。"""
    d = _d(src)
    s = d.setdefault('social', {})
    for k in (_FS, _APIN, _APOUT, _BLACK):
        s.setdefault(k, {})
    return s


def friend_status(src, pid):
    """返回 pb.FriendStatus：0 NONE / 1 APPLY / 2 FRIEND / 3 BLACK。"""
    s = social(src)
    k = str(int(pid or 0))
    if k in s[_FS]:
        return 2
    if k in s[_BLACK]:
        return 3
    if k in s[_APIN] or k in s[_APOUT]:
        return 1
    return 0


def refresh_friend_briefs(src, commit=False):
    """在线好友的名片快照刷新（登出后仍能显示最新昵称/等级）。"""
    d = _d(src)
    s = social(d)
    changed = False
    for k, ent in s[_FS].items():
        sess = online_by_pid(k)
        if sess is not None and sess.state is not None:
            ent['brief'] = snapshot(sess.state, online=True)
            changed = True
    if changed and commit and hasattr(src, 'mark'):
        src.mark()
    return changed


def friend_scene(me_pid, friend_pid):
    """好友传送：返回好友所在 (scene_id, channel_label)，离线返回 None。"""
    s = online_by_pid(friend_pid)
    if s is None or s.state is None:
        return None
    d = s.state.d
    try:
        return int(d.get('scene_id') or 9999), int(d.get('channel_label') or 514)
    except Exception:
        return None


def scene_exists(scene_id):
    try:
        return configs.scene_exists(int(scene_id))
    except Exception:
        return False
