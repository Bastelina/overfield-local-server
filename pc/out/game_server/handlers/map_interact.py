# -*- coding: utf-8 -*-
"""map_interact.py —— 地图交互（采集 / 区域成就 / 月亮收集 / 谜题）

这些请求原来落到 server.py 的 generic OK 分支：只有 status=OK、没有任何载荷，
客户端会判定为“交互失败”。这里补上最小可用的真实语义。
"""
import configs
import economy
import gwnet
from . import on
from .world_extra import _moon_scene

R_OK = 1


def _collection_type(item_id: int) -> int:
    """CollectionItem.NewCollectionType 就是客户端的 eCollectionType。"""
    row = configs.by_id('collectionitem', 'CollectionItem').get(int(item_id)) or {}
    try:
        return int(row.get('NewCollectionType') or 1)
    except Exception:
        return 1


@on(1741)
async def h_collecting(sess, head, msg):
    """地图采集：itemId 即 CollectionItem/材料物品，成功后入包并回 CollectionData。"""
    st = sess.state
    iid = int(msg.itemId)
    rsp = gwnet.new_message('CollectingRsp')
    rsp.status = R_OK
    if configs.item_exists(iid):
        economy.grant(st, [(iid, 1)])
        rsp.items.append(economy.make_detail(iid, 1))
        cd = rsp.collections.add()
        cd.type = _collection_type(iid)
        entry = cd.itemMap[iid]          # map<uint32, PBCollectionRewardData>
        entry.itemId = iid
        entry.status = 1
        cd.level = 1
        cd.exp = 0
        # 按场景持久化，切走再回来时写回 1016.collections（否则探索进度重置）
        scene_key = str(int(st.d.get('scene_id') or 9999))
        st.d.setdefault('scene_collections', {}).setdefault(scene_key, {})[str(iid)] = {
            'type': int(cd.type), 'status': 1}
        st.mark()
        sess.log('collect %d -> granted x1' % iid)
        sess.send(1742, rsp, head.packet_id)
        await sess.push(1400, economy.push_pack(st, changed=[(iid, st.item_count(iid))]))
    else:
        # 场景对象 ID 不在物品表：仍回 OK，避免客户端弹“采集失败”。
        sess.send(1742, rsp, head.packet_id)
        sess.log('collect %d -> unknown item, empty OK' % iid)


@on(1907)
async def h_area_achieve_list(sess, head, msg):
    rsp = gwnet.new_message('AreaAchieveListRsp')
    rsp.status = R_OK
    rsp.areaId = int(msg.areaId or 0)
    sess.send(1908, rsp, head.packet_id)


@on(2575)
async def h_collect_moon(sess, head, msg):
    """小月亮收集：客户端 <OnCollectedCallback>b__7_0 只认 status==OK。

    CollectMoonReq 不带 sceneId，按玩家当前场景记录，供 2577 图鉴查询。
    同一场景同一 moonId 不重复发奖（避免反复交互刷月石）。
    """
    st = sess.state
    moon_id = int(msg.moonId or 0)
    scene = int(st.d.get('scene_id') or 0)
    s = _moon_scene(st, scene)
    rsp = gwnet.new_message('CollectMoonRsp')
    rsp.status = R_OK
    rsp.moonId = moon_id
    if not moon_id:
        sess.send(2576, rsp, head.packet_id)
        sess.log('collect moon id=0 -> empty OK')
        return
    if moon_id in s['small']:
        sess.send(2576, rsp, head.packet_id)
        sess.log('collect moon %d scene=%d -> already collected' % (moon_id, scene))
        return
    s['small'].append(moon_id)
    # 月亮收集奖励：月石 301 x1（与 world_extra 的 2577 图鉴口径一致）
    economy.grant(st, [(301, 1)])
    rsp.rewards.append(economy.make_detail(301, 1))
    st.mark()
    st.save()
    sess.send(2576, rsp, head.packet_id)
    await sess.push(1400, economy.push_pack(st, changed=[(301, st.item_count(301))]))
    sess.log('collect moon %d scene=%d -> 301 x1' % (moon_id, scene))


@on(2581)
async def h_emotion_moon_interact(sess, head, msg):
    """大月亮（情感月亮）交互：客户端回调要求 status==OK 且 rsp.info 非空，
    然后用 info.emotionMoonId 调 SetBigMoonData → 收集成功表现。"""
    st = sess.state
    moon_id = int(msg.emotionMoonId or 0)
    scene = int(st.d.get('scene_id') or 0)
    s = _moon_scene(st, scene)
    rsp = gwnet.new_message('EmotionMoonInteractRsp')
    rsp.status = R_OK
    rsp.info.moonId = moon_id
    rsp.info.interacted = True
    if moon_id and moon_id not in s['big']:
        s['big'].append(moon_id)
        st.mark()
        st.save()
    sess.send(2582, rsp, head.packet_id)
    sess.log('emotion moon interact %d scene=%d' % (moon_id, scene))


@on(1321)
async def h_challenge_state(sess, head, msg):
    """地图挑战（限时赛跑等）：Start/Finish/Reset/Fail 都回 ChallengeData。"""
    st = sess.state
    cid = int(msg.challenge_id or 0)
    state = int(msg.battle_state or 0)
    use_time = int(msg.use_time or 0)
    rsp = gwnet.new_message('ChallengeStateUpdateRsp')
    rsp.status = R_OK
    cd = rsp.challenge_data
    cd.challengeId = cid
    cd.useTime = use_time
    cd.state = state
    if state == 1:  # BattleState_Finish
        cfg = configs.by_id('challenge', 'Challenge').get(cid) or {}
        t3 = int(cfg.get('StarTimer3') or 0)
        t2 = int(cfg.get('StarTimer2') or 0)
        t1 = int(cfg.get('StarTimer1') or 0)
        star = 3 if (t3 and use_time <= t3) else 2 if (t2 and use_time <= t2) else 1 if (t1 and use_time <= t1) else 0
        cd.star = star
        st.d.setdefault('challenges', {})[str(cid)] = {
            'star': star, 'useTime': use_time, 'state': state}
        st.mark()
        st.save()
        sess.log('challenge %d finish use=%ds -> %d star' % (cid, use_time, star))
    else:
        rec = (st.d.get('challenges') or {}).get(str(cid))
        if rec:
            cd.star = int(rec.get('star') or 0)
        sess.log('challenge %d state=%d use=%ds' % (cid, state, use_time))
    sess.send(1322, rsp, head.packet_id)


def _qstatus_num(s):
    try:
        return int(s)
    except (TypeError, ValueError):
        return {'QuestStatus_Locked': 0, 'QuestStatus_InProgress': 1,
                'QuestStatus_Completed': 2, 'QuestStatus_Finish': 3}.get(str(s), 1)


@on(1803)
async def h_npc_talk(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('NpcTalkRsp')
    rsp.status = R_OK
    sess.send(1804, rsp, head.packet_id)
    talk_id = int(msg.id or 0)
    qd = st.d.setdefault('quest_detail', {})
    quests = qd.get('quests') or []

    # NpcTalkReq.id 有两种口径：
    #   1) 直接是 AchieveConditionID（旧数据/部分交互）；
    #   2) 是场景交互物 ID（QuestResourceID / Dialog.ID / NPC ID），
    #      需要用 Achieve.Param 反查条件（实测 1000211 -> 11000211）。
    # 只推进当前存档里确实存在的条件，并按“进行中任务 > 未完成 > 映射优先级”消歧。
    candidates = [(talk_id, 0)]
    candidates += [(cid, p) for cid, p in configs.talk_condition_candidates(talk_id)
                   if cid != talk_id]
    best = None  # (score, quest, condition, condition_id)
    for cid, prio in candidates:
        for q in quests:
            qs_num = _qstatus_num(q.get('status'))
            for c in q.get('conditions') or []:
                if int(c.get('conditionId') or 0) != int(cid):
                    continue
                done = str(c.get('status')) == 'QuestStatus_Finish'
                score = (0 if qs_num == 1 else 1, 0 if not done else 1, prio)
                if best is None or score < best[0]:
                    best = (score, q, c, int(cid))
    if best is None:
        sess.log('npc talk id=%d type=%s -> no quest mapping (candidates=%s)' % (
            talk_id, msg.talkType, configs.talk_condition_candidates(talk_id)))
        return
    _, target, cond, cond_id = best
    target_qid = int(target.get('questId') or 0)
    need = configs.condition_count(cond_id)
    # 客户端状态机（ConditionSetGroup.get_QuestState / ClaimQuestReward）：
    #   Completed(2) = 条件已完成、等待领奖 —— 只有 2 才会发 1725；
    #   Finish(3)    = 已领奖/已结束。
    # 所以对话把条件推进完时只能停在 Completed，不能直接写 Finish，
    # 否则客户端会立刻 SetFinishQuest，任务永远没有“可领取”状态。
    if cond.get('status') not in ('QuestStatus_Finish', 'QuestStatus_Completed'):
        cond['progress'] = min(int(cond.get('progress') or 0) + 1, need)
        if int(cond.get('progress') or 0) >= need:
            cond['status'] = 'QuestStatus_Completed'
    conds = target.get('conditions') or []
    all_done = all(c.get('status') in ('QuestStatus_Finish', 'QuestStatus_Completed')
                   for c in conds)
    if target.get('status') != 'QuestStatus_Finish':
        target['status'] = 'QuestStatus_Completed' if all_done else 'QuestStatus_InProgress'
    if all_done:
        target['completeCount'] = max(1, int(target.get('completeCount') or 0))
    # 同步接取时的简化记录 quests[qid]：_quest_msg / 1724 会读它，
    # 不同步的话重登后重接会把已结束任务又回成 InProgress。
    qrec = st.d.setdefault('quests', {}).setdefault(str(target_qid), {})
    qrec['status'] = _qstatus_num(target.get('status'))
    st.mark()
    st.save()
    n = gwnet.new_message('QuestNotice')
    n.status = R_OK
    qm = n.quests.add()
    qm.questId = target_qid
    for c in conds:
        cc = qm.conditions.add()
        cc.conditionId = int(c.get('conditionId') or 0)
        cc.progress = int(c.get('progress') or 0)
        cc.status = _qstatus_num(c.get('status'))
    qm.status = _qstatus_num(target.get('status'))
    qm.completeCount = int(target.get('completeCount') or 0)
    qm.bonusTimes = int(target.get('bonusTimes') or 0)
    qm.activityId = int(target.get('activityId') or 0)
    sess.send(1718, n, pkt=0)
    sess.log('npc talk id=%d type=%s -> quest %d cond %d progress=%d/%d %s (all_done=%s)' % (
        talk_id, msg.talkType, target_qid, cond_id,
        int(cond.get('progress') or 0), need, target.get('status'), all_done))


@on(1323)
async def h_riddle_state(sess, head, msg):
    rsp = gwnet.new_message('RiddleStateUpdateRsp')
    rsp.status = R_OK
    sess.send(1324, rsp, head.packet_id)
    sess.log('riddle %d win=%s -> OK' % (int(msg.riddle_id or 0), bool(msg.is_win)))
