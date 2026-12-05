# -*- coding: utf-8 -*-
"""任务：接取/完成领奖。"""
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
import random
import gwnet, configs, economy
from . import on

QUEST_REWARD = [(101, 5000), (103, 100), (190, 2)]

QUEST_STATUS_NUM = {
    'QuestStatus_Locked': 0, 'QuestStatus_InProgress': 1,
    'QuestStatus_Completed': 2, 'QuestStatus_Finish': 3,
}


def _status_num(s, default=1):
    """存档里的任务状态既可能是字符串（quest_detail）也可能是数字（quests）。"""
    try:
        return int(s)
    except (TypeError, ValueError):
        return QUEST_STATUS_NUM.get(str(s), default)


def _quest_conditions(qid):
    q = configs.by_id('quest', 'Quest').get(qid)
    if not q:
        return []
    gid = q.get('ConditionSetGroupID')
    g = configs.by_id('quest', 'ConditionSetGroup').get(int(gid)) if gid is not None else None
    ids = []
    if g:
        for s in g.get('QuestConditionSet', []):
            for c in s.get('AchieveConditionID', []):
                ids.append(int(c))
    return ids


def _quest_msg(qid, st):
    """构造下发给客户端的 Quest。

    真实进度在 quest_detail（1803 对话 / 1725 领奖都会更新它）；quests[qid]
    只是 1723 接取时的简化记录。旧代码只读 quests，导致已 Finish 的任务在
    1724/1718 里又被回成 InProgress。这里以 quest_detail 为准。
    """
    q = gwnet.new_message('Quest')
    q.questId = qid
    qrec = st.d.setdefault('quests', {}).get(str(qid), {})
    detail = _find_quest_detail(st, qid)
    src_conds = {int(c.get('conditionId') or 0): c
                 for c in (detail or {}).get('conditions') or []}
    for cid in _quest_conditions(qid):
        c = q.conditions.add()
        c.conditionId = cid
        src = src_conds.get(cid)
        c.progress = int(src.get('progress') or 0) if src else 0
        c.status = _status_num(src.get('status')) if src else 1
    if detail is not None:
        q.status = _status_num(detail.get('status'))
    else:
        q.status = _status_num(qrec.get('status', 1))
    q.completeCount = int((detail or {}).get('completeCount')
                          or qrec.get('count') or 0)
    q.bonusTimes = 0
    q.activityId = int((detail or {}).get('activityId')
                       or qrec.get('activity') or 0)
    return q


@on(1723)
async def h_accept_quest(sess, head, msg):
    st = sess.state
    raw = int(msg.questId)
    # 剧情页“接受任务”发的是 Story.ID（实测 1000206），不是 Quest.ID。
    # Story.QuestID 才是任务主键（1000206 -> 102061）；直接按 raw 记录会让
    # 客户端只弹“已接取”提示，任务列表/后续条件都挂不上。
    story = configs.by_id('story', 'Story').get(raw)
    qid = int(story.get('QuestID') or 0) if story else raw
    if not qid:
        qid = raw
    qrec = st.d.setdefault('quests', {}).setdefault(str(qid), {})
    # 同步进 quest_detail：1006 登录数据从这里生成，否则重登后“接取”状态丢失
    qd = st.d.setdefault('quest_detail', {})
    target = _find_quest_detail(st, qid)
    # 接取记录不能把已完成/已结束的真实进度降级（重复接取 / 重登后旧记录）
    if target is not None:
        dstatus = _status_num(target.get('status'))
        qrec['status'] = dstatus if dstatus in (2, 3) else 1
    elif qrec.get('status') not in (2, 3, 'QuestStatus_Completed', 'QuestStatus_Finish'):
        qrec['status'] = 1
    qrec['type'] = int(msg.questType)
    if target is None:
        target = {'questId': qid, 'conditions': [], 'status': 'QuestStatus_InProgress',
                  'completeCount': 0, 'bonusTimes': 0, 'activityId': 0}
        qd.setdefault('quests', []).append(target)
    if target.get('status') not in ('QuestStatus_Finish', 'QuestStatus_Completed'):
        target['status'] = 'QuestStatus_InProgress'
    have = {int(c.get('conditionId') or 0) for c in target.get('conditions') or []}
    for cid in _quest_conditions(qid):
        if cid not in have:
            target.setdefault('conditions', []).append(
                {'conditionId': cid, 'status': 'QuestStatus_InProgress', 'progress': 0})
    st.mark()
    rsp = gwnet.new_message('AcceptQuestRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.quest.CopyFrom(_quest_msg(qid, st))
    sess.send(1724, rsp, head.packet_id)
    n = gwnet.new_message('QuestNotice')
    n.status = gwnet.STATUS_OK
    n.quests.add().CopyFrom(_quest_msg(qid, st))
    sess.send(1718, n, pkt=0)
    sess.log('accept raw=%d -> quest %d accepted (story=%s)' % (raw, qid, bool(story)))


def _find_quest_detail(st, qid):
    """在真服 1006 的 quest_detail 里按 questId 或条件映射找任务。"""
    qd = st.d.setdefault('quest_detail', {})
    for q in qd.get('quests') or []:
        if int(q.get('questId') or 0) == int(qid):
            return q
    for q in qd.get('quests') or []:
        for c in q.get('conditions') or []:
            try:
                if configs.quest_of_condition(int(c.get('conditionId') or 0)) == int(qid):
                    return q
            except Exception:
                pass
    return None


@on(1725)
async def h_claim_quest(sess, head, msg):
    st = sess.state
    qid = int(msg.questId)
    rsp = gwnet.new_message('ClaimQuestRewardRsp')
    rsp.status = gwnet.STATUS_OK
    # 剧情页“领取奖励”发的是 Story.ID（如 1000205），不是 Quest.ID
    story = configs.by_id('story', 'Story').get(qid)
    if story:
        loot = configs.reward_pool_loot(int(story.get('Reward') or 0), count=8)
        grants = [(int(x['itemId']), random.randint(int(x['min']), int(x['max']))) for x in loot]
        if grants:
            economy.grant(st, grants)
        qd = st.d.setdefault('quest_detail', {})
        # 用 StoryChapter.StoryList 反查所属章节（不能靠 ID 前缀猜；无真服抓包的
        # 账号一开始没有 chapters，需要补建，否则重登后剧情又变回“未领取”）。
        chapter_id = None
        for row in configs.by_id('story', 'StoryChapter').values():
            if qid in {int(x) for x in row.get('StoryList') or []}:
                chapter_id = int(row['ID'])
                break
        if chapter_id:
            chs = qd.setdefault('chapters', [])
            ch = next((x for x in chs if int(x.get('chapterId') or 0) == chapter_id), None)
            if ch is None:
                ch = {'chapterId': chapter_id, 'rewardedStoryIds': []}
                chs.append(ch)
            ids = ch.setdefault('rewardedStoryIds', [])
            if qid not in ids:
                ids.append(qid)
        st.d.setdefault('stories_claimed', [])
        if qid not in st.d['stories_claimed']:
            st.d['stories_claimed'].append(qid)
        # 剧情领奖 = 该 Story 关联任务的终点。quest_detail / quests 都标 Finish，
        # 1726 里也回 status=3；客户端 OnReceiveQuestReward 只有看到 3 才会
        # SetFinishQuest，否则任务会一直留在“已完成待领奖(2)”状态。
        sq = int(story.get('QuestID') or 0)
        if sq:
            dq = _find_quest_detail(st, sq)
            if dq is not None:
                dq['status'] = 'QuestStatus_Finish'
                dq['completeCount'] = max(1, int(dq.get('completeCount') or 0))
                for c in dq.get('conditions') or []:
                    c['status'] = 'QuestStatus_Finish'
                    try:
                        need = configs.condition_count(int(c.get('conditionId') or 0))
                        c['progress'] = max(int(c.get('progress') or 0), need)
                    except Exception:
                        pass
            st.d.setdefault('quests', {}).setdefault(str(sq), {})['status'] = 3
        st.mark()
        st.save()
        qm = rsp.quest
        # 回 Story.QuestID（不是 Story.ID）：客户端会拿它去 Quest.GetQuestConfigure，
        # 找不到配置就不会 SetFinishQuest。
        qm.questId = sq or qid
        qm.status = 3  # Finish
        if sq:
            dq = _find_quest_detail(st, sq)
            if dq is not None:
                qm.completeCount = int(dq.get('completeCount') or 1)
                for c in dq.get('conditions') or []:
                    cc = qm.conditions.add()
                    cc.conditionId = int(c.get('conditionId') or 0)
                    cc.progress = int(c.get('progress') or 0)
                    cc.status = _status_num(c.get('status'))
        for iid, num in grants:
            rsp.items.append(economy.make_detail(iid, num))
        rb = rsp.randomQuestBonus
        rb.bonusLeft = int(st.d.setdefault('random_quest_bonus', 1))
        sess.send(1726, rsp, head.packet_id)
        # 剧情解锁下一条的判据是 Story.PreStoryUnlock 对应 QuestID 的状态：
        # 把 story.QuestID（如 102051）以 Finish 推给客户端，否则 CheckStoryUnlock 恒为 Locked。
        if sq:
            n = gwnet.new_message('QuestNotice')
            n.status = gwnet.STATUS_OK
            qm2 = n.quests.add()
            qm2.questId = sq
            qm2.status = 3
            qm2.completeCount = 1
            sess.send(1718, n, pkt=0)
        sess.log('story reward %d claimed -> %s' % (qid, grants))
        await sess.push(1400, economy.pack_abs(st, [i for i, _ in grants]))
        return
    q = _find_quest_detail(st, qid)
    if q is None or q.get('status') not in ('QuestStatus_Finish', 'QuestStatus_Completed'):
        rsp.status = 2
        sess.send(1726, rsp, head.packet_id)
        sess.log('claim quest %d type=%s -> FAIL (status=%s)' % (
            qid, msg.questType, (q or {}).get('status')))
        return
    if q.get('rewarded'):
        # Completed 在客户端是“待领奖”，旧版本领奖后又把它写回 Completed，
        # 会导致同一任务能反复领。用 rewarded 拦住已领过的任务。
        rsp.status = 2
        sess.send(1726, rsp, head.packet_id)
        sess.log('claim quest %d type=%s -> FAIL (already rewarded)' % (
            qid, msg.questType))
        return
    # 领奖后状态到终点 Finish(3)：客户端据此 SetFinishQuest，从任务列表/历史里终止。
    q['status'] = 'QuestStatus_Finish'
    q['rewarded'] = True
    q['completeCount'] = max(1, int(q.get('completeCount') or 0))
    for c in q.get('conditions') or []:
        c['status'] = 'QuestStatus_Finish'
        try:
            need = configs.condition_count(int(c.get('conditionId') or 0))
            c['progress'] = max(int(c.get('progress') or 0), need)
        except Exception:
            pass
    st.d.setdefault('quests', {}).setdefault(str(qid), {})['status'] = 3
    st.mark()
    st.save()
    qm = rsp.quest
    qm.questId = int(qid or q.get('questId') or 0)
    for c in q.get('conditions') or []:
        cc = qm.conditions.add()
        cc.conditionId = int(c.get('conditionId') or 0)
        cc.progress = int(c.get('progress') or 0)
        cc.status = _status_num(c.get('status'))
    qm.status = 3
    qm.completeCount = int(q.get('completeCount') or 1)
    qm.bonusTimes = int(q.get('bonusTimes') or 0)
    qm.activityId = int(q.get('activityId') or 0)
    economy.grant(st, QUEST_REWARD)
    for iid, num in QUEST_REWARD:
        rsp.items.append(economy.make_detail(iid, num))
    rb = rsp.randomQuestBonus
    rb.bonusLeft = int(st.d.setdefault('random_quest_bonus', 1))
    sess.send(1726, rsp, head.packet_id)
    sess.log('claim quest %d type=%s -> OK, rewards=%s' % (qid, msg.questType, QUEST_REWARD))
    await sess.push(1400, economy.pack_abs(st, [i for i, _ in QUEST_REWARD]))
