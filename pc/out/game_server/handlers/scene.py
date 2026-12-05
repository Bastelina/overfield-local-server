# -*- coding: utf-8 -*-
"""场景：1201 切场景 / 1871 场景进度 / 2511 传送 / 2315 好友传送。"""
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
import asyncio, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(1, (_R + r'/out/server_skel'))
import gwnet, roster, configs, profile_engine as PE
import scene_hub, social_store
from . import on


@on(1201)
async def h_change_scene(sess, head, msg):
    st = sess.state
    # 切图期间不 push 任何 1208：1016 里的 players 已含自己，客户端缓存到
    # EnterCurrentSceneOver 再应用；额外 1208（ENTER/LEAVE）会让模型多建一份。
    old_peers = scene_hub.peers(sess)
    req_scene = int(msg.scene_id)
    # 白名单：必须是配置里存在的场景，否则回落到 Home(9999)。
    # 客户端 Pb.Vector3/scene 字段在异常编码时会送进垃圾 id（实测 1495093728），
    # 直接拿它去构 1016 会让客户端载入不存在的场景而白屏。
    if not configs.scene_exists(req_scene):
        sess.log('change scene rejected -> %d, fallback %d' % (req_scene, configs.HOME_SCENE))
        scene_id = configs.HOME_SCENE
    else:
        scene_id = req_scene
    channel_label = msg.channel_label or 514
    rsp = gwnet.new_message('ChangeSceneChannelRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.scene_id = scene_id
    rsp.channel_id = int(st.d['channel_label'])
    rsp.channel_label = channel_label
    sess.send(1202, rsp, head.packet_id)
    # 先让旧场景的其他玩家销毁自己的模型（LEAVE 只带 player_id）
    if old_peers:
        leave = roster.build_1208_leave(st)
        for p in old_peers:
            try:
                p.send(1208, leave, pkt=0)
            except Exception:
                pass
    sess.scene_ready = False
    st.d['scene_id'] = scene_id
    st.d['channel_label'] = int(channel_label) if str(channel_label).isdigit() else st.d['channel_label']
    if msg.HasField('pos'):
        st.d['pos'] = roster._norm3([msg.pos.x, msg.pos.y, msg.pos.z], roster.SPAWN_POS)
    if msg.HasField('rot'):
        st.d['rot'] = roster._norm3([msg.rot.x, msg.rot.y, msg.rot.z], roster.SPAWN_ROT)
    sess.last_pos = tuple(st.d.get('pos') or roster.SPAWN_POS)
    sess.last_rot = tuple(st.d.get('rot') or roster.SPAWN_ROT)
    st.mark()
    sess.log('change scene -> %d (label=%s)' % (scene_id, channel_label))
    await asyncio.sleep(0.15)
    # 1016 是客户端 EnterCurrentScene 的放行条件：无论构造是否出错都必须发一条，
    # 否则客户端会停在“数据同步/加载”界面不动。
    new_peers = scene_hub.peers(sess)
    try:
        scene_msg = roster.build_1016(st, peers=new_peers)
    except Exception as e:
        # 同伴存档脏数据 / 构造异常：退回只含自己的 1016，别让切图卡死
        sess.log('build_1016(%d, peers) failed: %r (fallback self only)' % (scene_id, e))
        new_peers = []
        try:
            scene_msg = roster.build_1016(st)
        except Exception as e2:
            sess.log('build_1016(%d) failed: %r -> fallback 9999' % (scene_id, e2))
            st.d['scene_id'] = configs.HOME_SCENE
            st.mark()
            scene_msg = roster.build_1016(st)
    try:
        await sess.push(1016, scene_msg)
        # 1016 里的 tod_time 会重置客户端 TimeOfDaySystem；天气预报的
        # 起始小时必须跟着这条 1016 重新对齐（见 Session.tod_hours）。
        try:
            sess.set_tod_anchor(scene_msg.data.tod_time)
        except Exception:
            sess.set_tod_anchor()
    finally:
        sess.scene_ready = True
    # 不再给自己 push 1208：1016 的 players 已含自己（客户端 AddPlayerEntity 建实体+模型），
    # 再补一条 1208 ENTER 会让客户端经 GetPlayerEntity(id, create=true) 再建一份模型，
    # 切图后出现「两个自己」（实测 1003 场景）。只把 ENTER 广播给新场景的其他玩家。
    if new_peers:
        enter = roster.build_1208(st, pos=sess.last_pos, rot=sess.last_rot)
        for p in new_peers:
            try:
                p.send(1208, enter, pkt=0)
            except Exception:
                pass
        sess.log('scene change enter broadcast to %d peers' % len(new_peers))


@on(1871)
async def h_scene_process_list(sess, head, msg):
    # SceneProcess.process 是「已完成条目数」而不是百分比：客户端拿它除以
    # SceneProgress 里各类型的 Total 之和得到完成率。以前统一发 100，场景 1
    # 总条目 456 → 100/456 = 21%，正好卡在章节 10002 的 25% 解锁线下方。
    # 这里优先回放真服抓到的 1872，恢复玩家真实探索度（场景 1 = 370/456）。
    cap = sess.capture(1872)
    if cap:
        sess.send_raw(1872, cap, head.packet_id)
        try:
            m = gwnet.decode_message(1872, cap)
            sess.log('scene process replay from capture: %s' % [(sp.sceneId, sp.process) for sp in m.sceneProcessList])
        except Exception:
            sess.log('scene process replay from capture (%dB)' % len(cap))
        return
    m = gwnet.new_message('SceneProcessListRsp')
    m.status = gwnet.STATUS_OK
    cfg = configs.by_id('scene', 'SceneProgress')
    for sid in PE.scene_progress_scenes():
        row = cfg.get(int(sid)) or {}
        total = sum(int(x.get('Total') or 0) for x in (row.get('SceneProgressInfo') or []))
        sp = m.sceneProcessList.add()
        sp.sceneId = int(sid)
        sp.process = total
    sess.send(1872, m, head.packet_id)
    sess.log('scene process list -> %d scenes full' % len(m.sceneProcessList))


@on(2511)
async def h_scene_transmit(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('SceneTransmitRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.scene_id = int(st.d['scene_id'])
    rsp.channel_id = int(st.d['channel_label'])
    rsp.channel_label = str(st.d['channel_label'])
    sess.send(2512, rsp, head.packet_id)


@on(2315)
async def h_transmit_friend(sess, head, msg):
    """好友传送：好友必须在线，返回其所在场景/频道，客户端随后自己发 1201。"""
    st = sess.state
    me = int(st.d.get('player_id') or 0)
    friend_id = int(getattr(msg, 'friend_id', 0) or 0)
    rsp = gwnet.new_message('TransmitSceneRsp')
    rsp.status = gwnet.STATUS_OK
    if friend_id <= 0 or social_store.friend_status(st, friend_id) != 2:
        rsp.status = 780          # FRIEND_NOT_EXIST
    else:
        where = social_store.friend_scene(me, friend_id)
        if where is None:
            rsp.status = 2        # 好友不在线
        else:
            rsp.scene_id, rsp.channel_id = where
    sess.send(2316, rsp, head.packet_id)
    sess.log('friend transmit %d -> status=%d scene=%s channel=%s' % (
        friend_id, rsp.status, getattr(rsp, 'scene_id', 0), getattr(rsp, 'channel_id', 0)))


@on(1801)
async def h_sit_chair(sess, head, msg):
    """坐/离开椅子：回完整字段，并记录到存档。"""
    st = sess.state
    pid = int(st.d.get('player_id') or 0)
    cid = int(msg.chairId or 0)
    sid = int(msg.seatId or 0)
    sit = bool(msg.isSit)
    if sit:
        st.d['chair_id'] = cid
        st.d['seat_id'] = sid
        st.d['sitting'] = True
    else:
        st.d.pop('chair_id', None)
        st.d.pop('seat_id', None)
        st.d['sitting'] = False
    st.mark()
    st.save()
    rsp = gwnet.new_message('SceneSitChairRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.playerId = pid
    rsp.chairId = cid
    rsp.seatId = sid
    rsp.isSit = sit
    sess.send(1802, rsp, head.packet_id)
    sess.log('sit chair=%s seat=%s sit=%s' % (cid, sid, sit))


@on(1919)
async def h_interaction_status(sess, head, msg):
    """场景交互装置/动作状态：回 1920，并广播 1922 给同场景其他人。"""
    st = sess.state
    pid = int(st.d.get('player_id') or 0)
    rsp = gwnet.new_message('SceneInterActionPlayStatusRsp')
    rsp.status = gwnet.STATUS_OK
    sess.send(1920, rsp, head.packet_id)
    n = gwnet.new_message('SceneInterActionPlayStatusNotice')
    n.status = gwnet.STATUS_OK
    n.actionStatus.CopyFrom(msg.actionStatus)
    n.pushType = int(msg.pushType)
    n.playerId = pid
    sess.send(1922, n, pkt=0)
    scene_hub.broadcast(sess, 1922, n)
    sess.log('interaction status id=%s push=%s' % (n.actionStatus.id, n.pushType))


@on(1967)
async def h_send_action(sess, head, msg):
    """社交动作：1968 回自己，1970 广播给同场景玩家。"""
    st = sess.state
    pid = int(st.d.get('player_id') or 0)
    rsp = gwnet.new_message('SendActionRsp')
    rsp.status = gwnet.STATUS_OK
    sess.send(1968, rsp, head.packet_id)
    n = gwnet.new_message('SendActionNotice')
    n.status = gwnet.STATUS_OK
    n.actionId = int(msg.actionId)
    n.fromPlayerId = pid
    n.fromPlayerName = str(st.d.get('name') or '')
    n.isStudy = False
    n.endTime = int(time.time() * 1000) + 5000
    sess.send(1970, n, pkt=0)
    scene_hub.broadcast(sess, 1970, n)
    sess.log('social action %s' % n.actionId)


@on(2209)
async def h_action_study(sess, head, msg):
    st = sess.state
    pid = int(st.d.get('player_id') or 0)
    rsp = gwnet.new_message('ActionStudyRsp')
    rsp.status = gwnet.STATUS_OK
    sess.send(2210, rsp, head.packet_id)
    n = gwnet.new_message('ActionStudyNotice')
    n.status = gwnet.STATUS_OK
    n.playerId = pid
    n.name = str(st.d.get('name') or '')
    n.actionId = int(msg.actionId)
    sess.send(2212, n, pkt=0)
    scene_hub.broadcast(sess, 2212, n)
    sess.log('action study %s' % n.actionId)
