# -*- coding: utf-8 -*-
"""登录链路：1001/1003/1005/1007/1009/2201（登录白名单消息）。"""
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
import time, os, sys, hashlib, base64
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(1, (_R + r'/out/server_skel'))
import gwnet, roster, equips, state as state_mod, time_travel
from . import on

LOGIN_WHITELIST = {1001, 1003, 1007, 2201}


@on(1001)
async def h_verify_login(sess, head, msg):
    uid = str(msg.sdkUid) if msg.sdkUid else 'default'
    sess.uid = uid
    sess.state = state_mod.PlayerState(uid)
    if getattr(sess.state, 'load_error', ''):
        sess.log('save load failed; original file quarantined: %s'
                 % sess.state.load_error)
    # 登录时顺手体检一次；有问题只记日志，处理入口在控制面板「存档体检」。
    try:
        import consistency
        _issues = consistency.audit_state(sess.state)
        if _issues:
            sess.log('save audit: %d issue(s) — 打开控制面板处理（坚持开 / 按最早进度对齐）'
                     % len(_issues))
    except Exception:
        pass
    rsp = gwnet.new_message('VerifyLoginTokenRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.user_id = int(sess.state.d.get('player_id') or state_mod.LOCAL_PLAYER_ID)
    rsp.account_type = msg.account_type
    rsp.sdkUid = msg.sdkUid
    rsp.is_server_open = True
    rsp.time_left = 4294967295
    rsp.device_uuid = msg.device_uuid
    sess.send(1002, rsp, head.packet_id, seq=0)
    sess.log('verify login OK sdkUid=%s -> %s' % (sess.uid, sess.state.d['name']))


@on(1003)
async def h_player_login(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('PlayerLoginRsp')
    rsp.status = gwnet.STATUS_OK
    # 主城节日主题（GM）：只偏移登录时下发的“现在”。
    # 心跳 1008 必须继续回真实时间：客户端 GetServerDateTime 会同时加
    # 登录 bias 和心跳 bias，两边都偏移会叠加成两倍。
    rsp.server_time_ms = time_travel.server_time_ms(st)
    rsp.region_name = 'local_main'
    rsp.register_time = int(st.d['create_time'])
    rsp.analysis_account_id = str(st.d['player_id'])
    # 日志通道令牌：客户端拿不到非空 token 就不会连 21002，NetLogSession 队列
    # 堆积超 1000 后 Close(ConnectFailed=700002) 把主会话也带崩（历史断线根因）。
    tok = base64.b64encode(hashlib.sha256(('log-token-%s' % st.d['player_id']).encode('utf-8')).digest()).decode('ascii')
    rsp.client_log_server_token = tok
    rsp.is_reconnect = msg.is_reconnect
    rsp.server_time_zone = 28800
    rsp.player_name = st.d['name']
    rsp.reconnect_success = True
    rsp.client_seq_id = msg.client_seq_id
    rsp.scene_id = int(st.d['scene_id'])
    rsp.channel_id = int(st.d['channel_label'])
    sess.send(1004, rsp, head.packet_id, seq=0)
    # 客户端重连（is_reconnect=True）时不再重发 1005，内存续用主数据；
    # 这里直接视为已登录，使后续业务响应 seq 正常递增。
    sess.logged_in = True
    sess.log('player login OK -> %s (scene %s)' % (st.d['name'], st.d['scene_id']))


def _merge_1006(m, st):
    """把本地存档里新增/升级的角色合并进真服抓包的 1006。

    抓包只代表登录那一刻；之后抽卡/升级得到的角色必须能出现在角色列表里，
    否则客户端看起来就是“抽卡没落库”。
    """
    d = st.d
    by = {int(c.characterId): c for c in m.characters}
    for key, ch in (d.get('characters') or {}).items():
        try:
            cid = int(key)
        except Exception:
            continue
        c = by.get(cid)
        if c is None:
            c = m.characters.add()
            c.characterId = cid
            c.maxLevel = int(ch.get('maxLevel') or 20)
            c.star = int(ch.get('star') or 1)
            # ★不能克隆模板角色的 outfitPresets：所有本地新角色会变成同一个外观。
            # 按 character.json 的 HatID/HairID/ClothID 给每个角色生成自己的 3 套外观。
            import fashions
            import profile_engine as PE
            fashions.apply_char_pb(c, st, cid)
            c.characterAppearance.badge = 5000
            c.characterAppearance.umbrellaId = 4050
            cfg = PE.char_cfg().get(cid) or {}
            for sid in list(cfg.get('SpellIDs') or []) + list(cfg.get('ExSpellIDs') or []):
                sk = c.characterSkillList.add()
                sk.skillId = int(sid)
                sk.skillLevel = int((ch.get('skills') or {}).get(str(sid)) or 1)
        c.level = int(ch.get('level') or 1)
        c.maxLevel = int(ch.get('maxLevel') or 20)
        try:
            equips.apply_char(c, st, cid)
        except Exception:
            pass
    team = d.get('team') or []
    if len(team) >= 3:
        try:
            m.team.char1, m.team.char2, m.team.char3 = int(team[0]), int(team[1]), int(team[2])
        except Exception:
            pass

    # 任务/剧情进度合并：NPC 对话、剧情领奖后的状态下次登录要能看到
    sd = d.get('quest_detail') or {}
    if sd:
        def sn(s):
            try:
                return int(s)
            except (TypeError, ValueError):
                return {'QuestStatus_Locked': 0, 'QuestStatus_InProgress': 1,
                        'QuestStatus_Completed': 2, 'QuestStatus_Finish': 3}.get(str(s), 1)
        try:
            qd = m.quest_detail
            by_ch = {int(c.chapterId): c for c in qd.chapters}
            for ch in sd.get('chapters') or []:
                cid = int(ch.get('chapterId') or 0)
                cm = by_ch.get(cid)
                if cm is None:
                    if not cid:
                        continue
                    cm = qd.chapters.add()
                    cm.chapterId = cid
                    by_ch[cid] = cm
                have = {int(x) for x in cm.rewardedStoryIds}
                for sid in ch.get('rewardedStoryIds') or []:
                    if int(sid) not in have:
                        cm.rewardedStoryIds.append(int(sid))
                        have.add(int(sid))
            by_cond = {}
            for mq in qd.quests:
                for c in mq.conditions:
                    by_cond[int(c.conditionId)] = mq
            for q in sd.get('quests') or []:
                cond_ids = [int(c.get('conditionId') or 0) for c in q.get('conditions') or []]
                qid = int(q.get('questId') or 0)
                target = None
                if qid:
                    target = next((mq for mq in qd.quests if int(mq.questId) == qid), None)
                if target is None:
                    for cid in cond_ids:
                        if cid in by_cond:
                            target = by_cond[cid]
                            break
                if target is None:
                    if not cond_ids:
                        continue
                    target = qd.quests.add()
                    target.questId = qid
                    for cid in cond_ids:
                        target.conditions.add().conditionId = cid
                # 状态只升不降：1006 里由服务端预完成的任务（场景解锁 / 抽卡
                # 解锁 / 章节预领）不能被存档里的旧状态盖回去。旧代码无条件
                # 覆盖，曾把预完成的任务 100021 从 Finish(3) 降回 Completed(2)，
                # 客户端据此判定剧情“已完成待领奖”→ 红点 → 反复创建固定坐标的
                # 「引导界面-点击章节按钮」，该引导切到故事页后不会关闭，全屏
                # 阻挡把玩家卡死。其余任务（存档里真实推进的）取较大值不影响。
                target.status = max(int(target.status), sn(q.get('status')))
                target.completeCount = max(int(target.completeCount),
                                           int(q.get('completeCount') or 0))
                for mc in target.conditions:
                    src = next((c for c in q.get('conditions') or []
                                if int(c.get('conditionId') or 0) == int(mc.conditionId)), None)
                    if src:
                        mc.status = max(int(mc.status), sn(src.get('status')))
                        mc.progress = max(int(mc.progress), int(src.get('progress') or 0))
        except Exception:
            pass


@on(1005)
async def h_main_data(sess, head, msg):
    # 新 UID 必须从教程开始：抓包 1006 里带着录制账号的任务/领奖进度，
    # 原样回放会让新号一登录就“什么都有”。新档一律走服务端构造。
    cap = None if sess.state.d.get('fresh_start') else sess.capture(1006)
    if cap:
        # 抓包里的 scene_id/channel 是录制时的；客户端可能在切场景后再次请求
        # 主数据，原样回放会把它拉回旧场景。这里只改这两个字段，其余原样保留。
        try:
            m = gwnet.decode_message(1006, cap)
            m.scene_id = int(sess.state.d.get('scene_id') or 9999)
            m.channel_id = int(sess.state.d.get('channel_label') or 514)
            m.player_name = sess.state.d.get('name') or m.player_name
            _merge_1006(m, sess.state)
            # 抓包里的 unlockFunctions 是录制时账号的快照；仍按面板
            # 「功能全解锁」开关重新填充，避免绕过阶段性解锁设置。
            roster.apply_unlock_functions(m, sess.state)
            cap = m.SerializeToString()
        except Exception as e:
            sess.log('capture 1006 patch failed: %r' % e)
        sess.send_raw(1006, cap, head.packet_id, seq=0)
        sess.log('main data replay from capture (%dB)' % len(cap))
    else:
        m = roster.build_1006(sess.state)
        # build_1006 只按配置生成「场景解锁」任务；本地接取/推进的任务也要合并，
        # 否则没有真服抓包的账号一重登任务就全丢（剧情页显示未接取）。
        try:
            _merge_1006(m, sess.state)
        except Exception as e:
            sess.log('merge 1006 failed: %r' % e)
        sess.send(1006, m, head.packet_id, seq=0)
        sess.log('main data delivered (%dB)' % len(m.SerializeToString()))
    sess.logged_in = True
    sess.flush_pending()


@on(1007)
async def h_ping(sess, head, msg):
    sess.log('PING client_ms=%s' % (msg.client_time_ms,))
    rsp = gwnet.new_message('PlayerPingRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.client_time_ms = msg.client_time_ms
    rsp.server_time_ms = int(time.time() * 1000)
    sess.send(1008, rsp, head.packet_id, seq=0)


@on(1009)
async def h_offline(sess, head, msg):
    rsp = gwnet.new_message('PlayerOfflineRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.reason = 0
    sess.send(1010, rsp, head.packet_id)
    sess.log('player offline -> save')


@on(2201)
async def h_client_log_auth(sess, head, msg):
    rid, rsp = gwnet.msg_class(2202) if 2202 in gwnet._msg_meta else (2202, None)
    if rsp is None:
        return
    rsp = rsp()
    try:
        rsp.status = gwnet.STATUS_OK
    except Exception:
        pass
    sess.send(2202, rsp, head.packet_id)
