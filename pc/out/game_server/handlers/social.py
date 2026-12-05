# -*- coding: utf-8 -*-
"""联机社交：好友搜索 / 申请 / 通过 / 删除 / 拉黑 / 备注 / 好友传送。

协议（见 out/analysis/fdp_player_SerializedData.bin）：
  1727/1728 FriendSearch   1729/1730 FriendAdd    1731/1732 FriendDel
  1733/1734 FriendBlack    1735/1736 FriendHandle 1739/1740 FriendReq
  1781/1782 SetFriendExtInfo                        1841/1842 FriendIntervalInit
  1965/1966 OtherPlayerInfo 2315/2316 TransmitScene
通知 1738 FriendHandleNotice：type 1=ADD（好友列表脏）2=APPLY（刷新申请）
3=DEL（从好友列表删除 targetPlayerId）。
"""
import time

import gwnet
import social_store
from . import on

OK = 1
FAIL = 2
PLAYER_NOT_FOUND = 11

FRIEND_NOT_EXIST = 780
FRIEND_EXIST = 782
FRIEND_LIMIT = 783
FRIEND_APPLY_LIMIT = 784
FRIEND_NOT_APPLY = 789
FRIEND_BLACK = 790
FRIEND_APPLY_EXIST = 791

FS_NONE, FS_APPLY, FS_FRIEND, FS_BLACK = 0, 1, 2, 3
TYPE_ADD, TYPE_APPLY, TYPE_DEL = 1, 2, 3
L_APPLY, L_FRIEND, L_BLACK = 1, 2, 3


def _pid(st):
    try:
        return int(st.d.get('player_id') or 0)
    except Exception:
        return 0


def _key(pid):
    return str(int(pid or 0))


def _persist(st):
    if st is None:
        return
    try:
        st.mark()
        st.save()
    except Exception:
        pass


def _notice(target_pid, typ, who_pid):
    """给在线玩家推 1738。"""
    sess = social_store.online_by_pid(target_pid)
    if sess is None:
        return
    try:
        m = gwnet.new_message('FriendHandleNotice')
        m.status = OK
        m.type = int(typ)
        m.targetPlayerId = int(who_pid or 0)
        sess.send(1738, m, pkt=0)
    except Exception:
        pass


def _fb_info(entry, pid):
    """好友/申请/黑名单条目 -> PlayerBriefInfo（在线优先实时数据）。"""
    sess = social_store.online_by_pid(pid)
    if sess is not None and sess.state is not None:
        return social_store.brief(sess.state, online=True)
    return social_store.brief_from_snapshot(entry.get('brief') or {}, online=False)


def _add_friend_pair(a_st, b_st):
    """双方好友表互相写入，并清掉两边的申请记录。"""
    now = int(time.time())
    a_pid, b_pid = _pid(a_st), _pid(b_st)
    sa, sb = social_store.social(a_st), social_store.social(b_st)
    for src, dst, pid in ((a_st, b_st, b_pid), (b_st, a_st, a_pid)):
        s = social_store.social(src)
        k = _key(pid)
        ent = s[social_store._FS].setdefault(k, {})
        ent.setdefault('since', now)
        ent['brief'] = social_store.snapshot(dst, online=social_store.online_by_pid(pid) is not None)
        s[social_store._APIN].pop(k, None)
        s[social_store._APOUT].pop(k, None)
    # 互相拉黑过的不允许直接成为好友
    sa[social_store._BLACK].pop(_key(b_pid), None)
    sb[social_store._BLACK].pop(_key(a_pid), None)


def _remove_friend_pair(a_st, b_st):
    a_pid, b_pid = _pid(a_st), _pid(b_st)
    sa, sb = social_store.social(a_st), social_store.social(b_st)
    sa[social_store._FS].pop(_key(b_pid), None)
    sb[social_store._FS].pop(_key(a_pid), None)
    sa[social_store._APIN].pop(_key(b_pid), None)
    sa[social_store._APOUT].pop(_key(b_pid), None)
    sb[social_store._APIN].pop(_key(a_pid), None)
    sb[social_store._APOUT].pop(_key(a_pid), None)


# ---------------- 搜索 ----------------
@on(1727)
async def h_friend_search(sess, head, msg):
    st = sess.state
    me = _pid(st)
    q = str(getattr(msg, 'searchArgs', '') or '').strip()
    rsp = gwnet.new_message('FriendSearchRsp')
    rsp.status = OK
    found_pid = found_src = None
    if q:
        try:
            want = int(q)
        except Exception:
            want = 0
        if want > 0 and want != me:
            uid, d, _ = social_store.find_dict(want)
            if d is not None:
                found_pid, found_src = want, d
        elif not want:
            needle = q.lower()
            # 在线优先
            for s in social_store.sessions():
                pst = getattr(s, 'state', None)
                if pst is None or _pid(pst) == me:
                    continue
                if needle in str(pst.d.get('name') or '').lower():
                    found_pid, found_src = _pid(pst), pst.d
                    break
            if found_pid is None:
                online = set()
                for s in social_store.sessions():
                    pst = getattr(s, 'state', None)
                    if pst is not None:
                        online.add(_pid(pst))
                for _uid, d in social_store.iter_offline_dicts(skip_pids=online):
                    if int(d.get('player_id') or 0) == me:
                        continue
                    if needle in str(d.get('name') or '').lower():
                        found_pid, found_src = int(d.get('player_id') or 0), d
                        break
    if found_pid is None:
        rsp.status = PLAYER_NOT_FOUND
    else:
        rsp.data.CopyFrom(social_store.brief(found_src,
                                             online=social_store.online_by_pid(found_pid) is not None))
        rsp.friendStatus = social_store.friend_status(st, found_pid)
    sess.send(1728, rsp, head.packet_id)
    sess.log('friend search %r -> %s' % (q, found_pid or 'none'))


# ---------------- 申请 / 通过 ----------------
@on(1729)
async def h_friend_add(sess, head, msg):
    st = sess.state
    me = _pid(st)
    target = int(getattr(msg, 'player_id', 0) or 0)
    rsp = gwnet.new_message('FriendAddRsp')
    rsp.status = OK
    if target <= 0 or target == me:
        rsp.status = FAIL
        sess.send(1730, rsp, head.packet_id)
        return
    my = social_store.social(st)
    if _key(target) in my[social_store._FS]:
        rsp.status = FRIEND_EXIST
    elif _key(target) in my[social_store._BLACK]:
        rsp.status = FRIEND_BLACK
    else:
        tst, _tsess = social_store.find_state(target)
        if tst is None:
            rsp.status = FRIEND_NOT_EXIST
        else:
            theirs = social_store.social(tst)
            if _key(me) in theirs[social_store._BLACK]:
                rsp.status = FRIEND_BLACK
            elif _key(me) in theirs[social_store._APOUT]:
                # 对方已经申请过我 -> 直接互相通过
                if len(my[social_store._FS]) >= social_store.FRIEND_LIMIT or \
                        len(theirs[social_store._FS]) >= social_store.FRIEND_LIMIT:
                    rsp.status = FRIEND_LIMIT
                else:
                    _add_friend_pair(st, tst)
                    _persist(st)
                    _persist(tst)
                    _notice(target, TYPE_ADD, me)
                    sess.log('friend add %d -> auto accept (mutual apply)' % target)
            elif _key(target) in my[social_store._APOUT]:
                rsp.status = FRIEND_APPLY_EXIST
            else:
                if len(theirs[social_store._APIN]) >= social_store.APPLY_LIMIT:
                    rsp.status = FRIEND_APPLY_LIMIT
                elif len(my[social_store._FS]) >= social_store.FRIEND_LIMIT:
                    rsp.status = FRIEND_LIMIT
                else:
                    now = int(time.time())
                    my[social_store._APOUT][_key(target)] = {
                        'time': now,
                        'brief': social_store.snapshot(tst,
                                                       online=social_store.online_by_pid(target) is not None),
                    }
                    theirs[social_store._APIN][_key(me)] = {
                        'time': now,
                        'brief': social_store.snapshot(st, online=True),
                    }
                    _persist(st)
                    _persist(tst)
                    _notice(target, TYPE_APPLY, me)
                    sess.log('friend apply %d -> %d' % (me, target))
    sess.send(1730, rsp, head.packet_id)


@on(1735)
async def h_friend_handle(sess, head, msg):
    st = sess.state
    me = _pid(st)
    who = int(getattr(msg, 'player_id', 0) or 0)
    agree = bool(getattr(msg, 'isAgree', False))
    rsp = gwnet.new_message('FriendHandleRsp')
    rsp.status = OK
    my = social_store.social(st)
    ent = my[social_store._APIN].get(_key(who))
    if who <= 0 or ent is None:
        rsp.status = FRIEND_NOT_APPLY
        sess.send(1736, rsp, head.packet_id)
        return
    if not agree:
        my[social_store._APIN].pop(_key(who), None)
        tst, _tsess = social_store.find_state(who)
        if tst is not None:
            social_store.social(tst)[social_store._APOUT].pop(_key(me), None)
            _persist(tst)
        _persist(st)
        _notice(who, TYPE_APPLY, me)
        sess.send(1736, rsp, head.packet_id)
        sess.log('friend apply %d from %d rejected' % (me, who))
        return
    tst, _tsess = social_store.find_state(who)
    if tst is None:
        rsp.status = FRIEND_NOT_EXIST
    elif len(my[social_store._FS]) >= social_store.FRIEND_LIMIT or \
            len(social_store.social(tst)[social_store._FS]) >= social_store.FRIEND_LIMIT:
        rsp.status = FRIEND_LIMIT
    else:
        _add_friend_pair(st, tst)
        _persist(st)
        _persist(tst)
        _notice(who, TYPE_ADD, me)
        sess.log('friend apply %d from %d accepted' % (me, who))
    sess.send(1736, rsp, head.packet_id)


# ---------------- 删除 / 拉黑 ----------------
@on(1731)
async def h_friend_del(sess, head, msg):
    st = sess.state
    me = _pid(st)
    target = int(getattr(msg, 'player_id', 0) or 0)
    rsp = gwnet.new_message('FriendDelRsp')
    rsp.status = OK
    my = social_store.social(st)
    if _key(target) not in my[social_store._FS]:
        rsp.status = FRIEND_NOT_EXIST
    else:
        tst, _tsess = social_store.find_state(target)
        if tst is not None:
            _remove_friend_pair(st, tst)
            _persist(tst)
            _notice(target, TYPE_DEL, me)
        else:
            my[social_store._FS].pop(_key(target), None)
        _persist(st)
        sess.log('friend del %d -> %d' % (me, target))
    sess.send(1732, rsp, head.packet_id)


@on(1733)
async def h_friend_black(sess, head, msg):
    st = sess.state
    me = _pid(st)
    target = int(getattr(msg, 'player_id', 0) or 0)
    remove = bool(getattr(msg, 'isRemove', False))
    rsp = gwnet.new_message('FriendBlackRsp')
    rsp.status = OK
    my = social_store.social(st)
    if target <= 0 or target == me:
        rsp.status = FAIL
    elif remove:
        my[social_store._BLACK].pop(_key(target), None)
        _persist(st)
        sess.log('friend unblock %d' % target)
    else:
        tst, _tsess = social_store.find_state(target)
        if tst is None:
            rsp.status = PLAYER_NOT_FOUND
        else:
            if _key(target) in my[social_store._FS]:
                _remove_friend_pair(st, tst)
                _persist(tst)
                _notice(target, TYPE_DEL, me)
            else:
                my[social_store._APIN].pop(_key(target), None)
                my[social_store._APOUT].pop(_key(target), None)
                social_store.social(tst)[social_store._APIN].pop(_key(me), None)
                social_store.social(tst)[social_store._APOUT].pop(_key(me), None)
                _persist(tst)
            my[social_store._BLACK][_key(target)] = {
                'time': int(time.time()),
                'brief': social_store.snapshot(tst,
                                               online=social_store.online_by_pid(target) is not None),
            }
            _persist(st)
            sess.log('friend block %d' % target)
    sess.send(1734, rsp, head.packet_id)


# ---------------- 列表 ----------------
@on(1739)
async def h_friend_list(sess, head, msg):
    st = sess.state
    typ = int(getattr(msg, 'type', 0) or 0)
    rsp = gwnet.new_message('FriendRsp')
    rsp.status = OK
    my = social_store.social(st)
    if typ == L_APPLY:
        entries = my[social_store._APIN]
    elif typ == L_FRIEND:
        entries = my[social_store._FS]
        social_store.refresh_friend_briefs(st, commit=True)
    elif typ == L_BLACK:
        entries = my[social_store._BLACK]
    else:
        entries = {}
    for k, ent in entries.items():
        try:
            pid = int(k)
        except Exception:
            continue
        fb = rsp.info.add()
        fb.info.CopyFrom(_fb_info(ent, pid))
        if typ == L_FRIEND:
            fb.alias = str(ent.get('alias') or '')
            fb.friend_tag = int(ent.get('tag') or 0)
            fb.friend_intimacy = int(ent.get('intimacy') or 0)
            fb.friend_background = int(ent.get('background') or 0)
    sess.send(1740, rsp, head.packet_id)
    sess.log('friend list type=%d -> %d' % (typ, len(rsp.info)))


# ---------------- 备注 / 标签 / 背景 ----------------
@on(1781)
async def h_set_friend_ext(sess, head, msg):
    st = sess.state
    target = int(getattr(msg, 'playerId', 0) or 0)
    rsp = gwnet.new_message('SetFriendExtInfoRsp')
    rsp.status = OK
    rsp.playerId = target
    my = social_store.social(st)
    ent = my[social_store._FS].get(_key(target))
    if ent is None:
        rsp.status = FRIEND_NOT_EXIST
        sess.send(1782, rsp, head.packet_id)
        return
    for item in msg.data:
        try:
            t = int(item.type)
        except Exception:
            continue
        if t == 1:
            ent['alias'] = str(item.value or '')[:24]
        elif t == 2:
            ent['tag'] = int(item.intValue or 0)
        elif t == 3:
            ent['background'] = int(item.intValue or 0)
        echo = rsp.data.add()
        echo.type = t
        echo.value = str(item.value or '')
        echo.intValue = int(item.intValue or 0)
    _persist(st)
    sess.send(1782, rsp, head.packet_id)
    sess.log('friend ext info %d -> %d' % (target, len(rsp.data)))


# ---------------- 其他玩家名片 ----------------
@on(1965)
async def h_other_player_info(sess, head, msg):
    st = sess.state
    pid = int(getattr(msg, 'playerId', 0) or 0)
    rsp = gwnet.new_message('OtherPlayerInfoRsp')
    rsp.status = OK
    uid, d, osess = social_store.find_dict(pid)
    if d is None:
        rsp.status = PLAYER_NOT_FOUND
        sess.send(1966, rsp, head.packet_id)
        return
    rsp.otherInfo.CopyFrom(social_store.brief(d, online=osess is not None))
    rsp.friendStatus = social_store.friend_status(st, pid)
    ent = social_store.social(st)[social_store._FS].get(_key(pid))
    if ent:
        rsp.alias = str(ent.get('alias') or '')
        rsp.friend_tag = int(ent.get('tag') or 0)
        rsp.friend_intimacy = int(ent.get('intimacy') or 0)
        rsp.friend_background = int(ent.get('background') or 0)
    sess.send(1966, rsp, head.packet_id)
    sess.log('other player info %d -> %s' % (pid, rsp.otherInfo.nickName))


# ---------------- 好友时段任务（本服不做，回空列表） ----------------
@on(1841)
async def h_friend_interval_init(sess, head, msg):
    rsp = gwnet.new_message('FriendIntervalInitRsp')
    rsp.status = OK
    sess.send(1842, rsp, head.packet_id)
    sess.log('friend interval init -> empty OK')
