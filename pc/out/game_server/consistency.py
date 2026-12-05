# -*- coding: utf-8 -*-
"""存档一致性检查 / 修复。

当前只处理“剧情领奖集合”和“剧情任务状态”之间的冲突，也就是用户看到的
“剧情进度 100%，但下一章解锁条件不满足”：

  客户端 Story.state 的唯一来源是 StoryModel.UpdateQuestState：
    * 任务 Finish + 该故事在 rewardedStoryIds 里 -> 3（完成）
    * 任务 Finish 但没领奖                     -> 2（待领奖）
    * 其它                                     -> 任务状态
  Chapter.ChapterFinish() 要求该章全部故事 state == 3。
  所以只预填 rewardedStoryIds、不把对应剧情任务标 Finish，会让章节显示
  “已领完”但 ChapterFinish 永远 false，下一章 PreChapterUnlock 无法满足。

两种修复模式（面板「存档体检」）：
  * force_open     坚持开：保留领奖集合，补齐该章全部剧情任务 + 条件 Finish，
                   并给尚未真正领过的故事补发一次奖励（stories_claimed 防重）。
  * align_earliest 按最早进度对齐：以最早/最低的真实任务进度为准，回退超前
                   的 rewardedStoryIds / stories_claimed，不伪造任务进度。

检查是只读的；修复只在面板点击后执行，并立即写盘。
"""
from __future__ import annotations

import json
import os
import random
import time

import configs

FINISH = 3
STATUS_NUM = {
    'QuestStatus_Locked': 0,
    'QuestStatus_InProgress': 1,
    'QuestStatus_Completed': 2,
    'QuestStatus_Finish': 3,
}


def _int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _status(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return STATUS_NUM.get(str(v), default)


def _state_dict(st):
    if st is None:
        return {}
    if isinstance(st, dict):
        return st
    return getattr(st, 'd', None) or {}


class StateView:
    """给只读检查用的轻量 state（roster/build 只读 .d）。"""

    def __init__(self, d):
        self.d = d or {}

    def mark(self):
        pass

    def save(self):
        pass


def _story_map():
    return configs.by_id('story', 'Story')


def _chapter_rows():
    return configs.by_id('story', 'StoryChapter')


def _chapter_of_story(sid):
    sid = int(sid)
    for cid, row in _chapter_rows().items():
        try:
            if sid in {int(x) for x in row.get('StoryList') or []}:
                return int(cid)
        except (TypeError, ValueError):
            continue
    return 0


def _next_chapter_note(cid):
    """后一章除 PreChapterUnlock 外的合法条件（地图完成度等），避免误判为数据冲突。"""
    notes = []
    for row in _chapter_rows().values():
        try:
            if int(row.get('PreChapterUnlock') or 0) != int(cid):
                continue
        except (TypeError, ValueError):
            continue
        mc = row.get('MapCompletionUnlock')
        if mc:
            notes.append('后一章 %s 还要求地图完成度 %s（正常解锁条件）'
                         % (row.get('ID'), mc))
    return '；'.join(notes)


def _effective_view(st):
    """服务端本次登录会下发的任务/领奖视图 + 存档合并结果。"""
    import roster

    qd = roster.build_quest_detail(st)
    rewarded = {}
    qstatus = {}
    for ch in qd.chapters:
        cid = _int(ch.chapterId)
        if cid:
            rewarded.setdefault(cid, set()).update(
                _int(x) for x in ch.rewardedStoryIds if _int(x))
    for q in qd.quests:
        qid = _int(q.questId)
        if qid:
            qstatus[qid] = max(qstatus.get(qid, 0), _int(q.status))

    d = _state_dict(st)
    sd = d.get('quest_detail')
    if isinstance(sd, dict):
        for ch in sd.get('chapters') or []:
            cid = _int(ch.get('chapterId'))
            if not cid:
                continue
            rewarded.setdefault(cid, set()).update(
                _int(x) for x in ch.get('rewardedStoryIds') or [] if _int(x))
        for q in sd.get('quests') or []:
            qid = _int(q.get('questId'))
            if qid:
                qstatus[qid] = max(qstatus.get(qid, 0), _status(q.get('status')))
    qtop = d.get('quests')
    if isinstance(qtop, dict):
        for k, v in qtop.items():
            qid = _int(k)
            if qid and isinstance(v, dict):
                qstatus[qid] = max(qstatus.get(qid, 0), _status(v.get('status')))
    return rewarded, qstatus


def audit_state(st):
    """返回该玩家的一致性冲突列表；空列表表示通过。"""
    rewarded, qstatus = _effective_view(st)
    d = _state_dict(st)
    smap = _story_map()
    issues = []
    covered = set()

    for cid in sorted(rewarded):
        story_ids = rewarded.get(cid) or set()
        if not story_ids:
            continue
        try:
            allowed = set(configs.story_chapter_story_ids(cid))
        except Exception:
            allowed = set()
        gaps = []
        stray = []
        for sid in sorted(story_ids):
            sid = int(sid)
            if allowed and sid not in allowed:
                stray.append(sid)
            story = smap.get(sid) or {}
            qid = _int(story.get('QuestID'))
            if qid and qstatus.get(qid, 0) != FINISH:
                gaps.append((sid, qid, qstatus.get(qid, 0)))
                covered.add(sid)
        if gaps:
            issues.append({
                'code': 'chapter_claim_gap',
                'chapter': int(cid),
                'stories': [x[0] for x in gaps],
                'quests': [x[1] for x in gaps],
                'title': '章节 %d：%d 个故事已领奖，但剧情任务未完成' % (cid, len(gaps)),
                'detail': '客户端会显示已领奖，但 ChapterFinish 需要对应剧情任务 Finish；'
                          '这会让下一章的 PreChapterUnlock 无法满足。' +
                          ((' ' + _next_chapter_note(cid)) if _next_chapter_note(cid) else ''),
            })
        if stray:
            issues.append({
                'code': 'chapter_story_not_in_list',
                'chapter': int(cid),
                'stories': stray,
                'quests': [],
                'title': '章节 %d：有 %d 个领奖故事不在 StoryList 里' % (cid, len(stray)),
                'detail': '这些 ID 无法贡献章节完成度，可能是旧版本写死的列表或配置变更残留。',
            })

    for sid in (_int(x) for x in d.get('stories_claimed') or []):
        if not sid or sid in covered:
            continue
        story = smap.get(sid) or {}
        qid = _int(story.get('QuestID'))
        if qid and qstatus.get(qid, 0) != FINISH:
            cid = _chapter_of_story(sid)
            issues.append({
                'code': 'story_claimed_gap',
                'chapter': cid,
                'stories': [sid],
                'quests': [qid],
                'title': '故事 %d 已记录领奖，但任务 %d 未完成' % (sid, qid),
                'detail': 'stories_claimed 是真实领奖记录；对应任务不是 Finish 会让剧情/红点状态矛盾。',
            })
            covered.add(sid)

    return issues


def audit_all(refresh=False):
    """扫描全部存档。返回 {ts, players:{uid:{name, issues}}, total}。"""
    import state as state_mod

    pdir = getattr(state_mod, 'PLAYER_DIR', None)
    players = {}
    if not pdir or not os.path.isdir(pdir):
        return {'ts': int(time.time()), 'players': players, 'total': 0}
    for fn in sorted(os.listdir(pdir)):
        if not fn.endswith('.json') or '.json.' in fn:
            continue
        uid = fn[:-5]
        path = os.path.join(pdir, fn)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                d = json.load(f)
        except Exception as e:
            players[uid] = {
                'name': uid,
                'issues': [{
                    'code': 'save_corrupt',
                    'title': '存档无法解析',
                    'detail': repr(e),
                    'stories': [], 'quests': [],
                }],
            }
            continue
        try:
            issues = audit_state(StateView(d))
        except Exception as e:
            issues = [{
                'code': 'audit_error',
                'title': '体检失败',
                'detail': repr(e),
                'stories': [], 'quests': [],
            }]
        if issues:
            players[uid] = {'name': str(d.get('name') or uid), 'issues': issues}
    total = sum(len(x.get('issues') or []) for x in players.values())
    return {'ts': int(time.time()), 'players': players, 'total': total}


def _grant(st, item_id, num):
    item_id, num = int(item_id), int(num)
    if item_id <= 0 or num <= 0:
        return
    if hasattr(st, 'grant'):
        st.grant(item_id, num)
        return
    d = _state_dict(st)
    items = d.setdefault('items', {})
    items[str(item_id)] = int(items.get(str(item_id), 0)) + num


def _ensure_rewarded(st, cid, sid):
    d = _state_dict(st)
    qd = d.setdefault('quest_detail', {})
    chs = qd.setdefault('chapters', [])
    ch = next((x for x in chs if _int(x.get('chapterId')) == int(cid)), None)
    if ch is None:
        ch = {'chapterId': int(cid), 'rewardedStoryIds': []}
        chs.append(ch)
    ids = ch.setdefault('rewardedStoryIds', [])
    if int(sid) not in {_int(x) for x in ids}:
        ids.append(int(sid))


def _ensure_quest_finish(st, qid):
    qid = int(qid or 0)
    if not qid:
        return
    d = _state_dict(st)
    rec = d.setdefault('quests', {}).setdefault(str(qid), {})
    rec['status'] = FINISH
    rec.setdefault('type', 1)

    qd = d.setdefault('quest_detail', {})
    target = None
    for q in qd.get('quests') or []:
        if _int(q.get('questId')) == qid:
            target = q
            break
    if target is None:
        target = {
            'questId': qid, 'conditions': [], 'status': 'QuestStatus_Finish',
            'completeCount': 1, 'bonusTimes': 0, 'activityId': 0,
        }
        qd.setdefault('quests', []).append(target)
    target['status'] = 'QuestStatus_Finish'
    target['completeCount'] = max(1, _int(target.get('completeCount'), 0))
    conds = configs.quest_condition_ids(qid)
    if not conds:
        one = configs.quest_first_condition(qid) or qid
        conds = [int(one)]
    by = {_int(c.get('conditionId')): c for c in target.get('conditions') or []}
    for cid in conds:
        c = by.get(int(cid))
        if c is None:
            c = {'conditionId': int(cid)}
            target.setdefault('conditions', []).append(c)
        c['status'] = 'QuestStatus_Finish'
        try:
            need = int(configs.condition_count(int(cid)) or 1)
        except Exception:
            need = 1
        c['progress'] = max(_int(c.get('progress'), 0), need)


def _ensure_story_finish(st, sid, cid=None):
    sid = int(sid)
    smap = _story_map()
    story = smap.get(sid) or {}
    qid = _int(story.get('QuestID'))
    if qid:
        _ensure_quest_finish(st, qid)
    if cid is None:
        cid = _chapter_of_story(sid)
    if not cid:
        return {'story': sid, 'quest': qid, 'granted': [], 'already_claimed': True}
    _ensure_rewarded(st, cid, sid)

    d = _state_dict(st)
    claimed = d.setdefault('stories_claimed', [])
    claimed_set = {_int(x) for x in claimed}
    grants = []
    if sid not in claimed_set:
        reward = _int(story.get('Reward'))
        if reward:
            try:
                loot = configs.reward_pool_loot(reward, count=8)
            except Exception:
                loot = []
            for x in loot:
                iid = _int(x.get('itemId'))
                lo = _int(x.get('min'), 1)
                hi = _int(x.get('max'), lo)
                if hi < lo:
                    hi = lo
                num = random.randint(lo, hi)
                if iid and num > 0:
                    _grant(st, iid, num)
                    grants.append([iid, num])
        claimed.append(sid)
    if hasattr(st, 'mark'):
        st.mark()
    return {'story': sid, 'quest': qid, 'granted': grants,
            'already_claimed': sid in claimed_set}


def repair_state(st, mode):
    """执行修复并写盘。mode: force_open / align_earliest。"""
    mode = str(mode or '')
    if mode not in ('force_open', 'align_earliest'):
        raise ValueError('unknown mode: %r' % mode)
    issues = audit_state(st)
    d = _state_dict(st)
    result = {'mode': mode, 'stories': [], 'removed': [], 'granted': []}

    if mode == 'force_open':
        # 保留当前领奖集合，把该章全部故事任务补齐 Finish（含后续故事）。
        d['story_mode'] = 'full'
        chapters = set()
        stories = set()
        for it in issues:
            if it.get('code') == 'chapter_claim_gap':
                chapters.add(int(it.get('chapter') or 0))
            elif it.get('code') == 'story_claimed_gap':
                stories.update(int(x) for x in it.get('stories') or [])
        for cid in sorted(chapters):
            try:
                ids = configs.story_chapter_story_ids(cid)
            except Exception:
                ids = []
            for sid in ids:
                stories.add(int(sid))
        for sid in sorted(stories):
            cid = _chapter_of_story(sid)
            r = _ensure_story_finish(st, sid, cid)
            result['stories'].append(int(sid))
            result['granted'].extend(r.get('granted') or [])
    else:
        # 以最早/最低的真实任务进度为准：只保留任务已 Finish 的故事领奖记录。
        d['story_mode'] = 'aligned'
        remove = set()
        for it in issues:
            if it.get('code') in ('chapter_claim_gap', 'story_claimed_gap'):
                remove.update(int(x) for x in it.get('stories') or [])
        qd = d.get('quest_detail')
        if isinstance(qd, dict):
            for ch in qd.get('chapters') or []:
                ids = ch.get('rewardedStoryIds')
                if not isinstance(ids, list):
                    continue
                keep = []
                for sid in ids:
                    sid = _int(sid)
                    if not sid:
                        continue
                    if sid in remove:
                        result['removed'].append(sid)
                    else:
                        keep.append(sid)
                ch['rewardedStoryIds'] = keep
        claimed = []
        for sid in d.get('stories_claimed') or []:
            sid = _int(sid)
            if sid and sid not in remove:
                claimed.append(sid)
            elif sid:
                result['removed'].append(sid)
        d['stories_claimed'] = claimed

    if hasattr(st, 'mark'):
        st.mark()
    if hasattr(st, 'save'):
        st.save()
    result['remaining'] = audit_state(st)
    return result
