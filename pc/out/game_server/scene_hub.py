# -*- coding: utf-8 -*-
"""场景会话注册表（联机用）。

按 (scene_id, channel) 分组；只有同组玩家互相可见。所有操作都在 asyncio
单线程里执行，不需要锁。
"""
from __future__ import annotations

_SESSIONS = None


def set_sessions(sessions):
    """由 server.py 在启动时注入全局会话表（避免 import server 循环）。"""
    global _SESSIONS
    _SESSIONS = sessions


def room_key(sess):
    st = getattr(sess, 'state', None)
    if st is None:
        return None
    try:
        return (int(st.d.get('scene_id') or 9999), int(st.d.get('channel_label') or 514))
    except Exception:
        return (9999, 514)


def _eligible(sess):
    # scene_ready=False 的会话还在登录 burst / 切图过渡中，先不参与广播
    return bool(sess and getattr(sess, 'logged_in', False) and getattr(sess, 'state', None)
                and getattr(sess, 'alive', True) and getattr(sess, 'scene_ready', True))


def peers(sess):
    """同场景同频道的其他已登录会话（不含自己）。"""
    key = room_key(sess)
    if key is None or _SESSIONS is None:
        return []
    out = []
    for other in list(_SESSIONS.values()):
        if other is sess or not _eligible(other):
            continue
        if room_key(other) == key:
            out.append(other)
    return out


def broadcast(sess, mid, msg, exclude_self=True):
    sent = 0
    targets = peers(sess)
    if not exclude_self:
        targets = targets + [sess]
    for other in targets:
        try:
            other.send(mid, msg, pkt=0)
            sent += 1
        except Exception:
            pass
    return sent


def sync_model(sess, action):
    """队伍/换装/装备变化后：刷新自己世界模型，并广播给同场景其他玩家。

    1208 ServerSceneSyncDataNotice 的 serverData.action_type 决定接收端
    刷新方式：4=UpdateFashion（只换外观）、5=UpdateTeam（重建队伍模型）。
    """
    if sess.state is None:
        return 0
    import roster
    m = roster.build_1208(sess.state, pos=sess.last_pos, rot=sess.last_rot,
                          action=action)
    sess.send(1208, m, pkt=0)
    return broadcast(sess, 1208, m)
