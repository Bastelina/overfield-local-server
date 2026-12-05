# -*- coding: utf-8 -*-
"""collection.py —— 手册 / 映像图鉴 / 成就组（原生配置驱动，无抓包复用）

依据：
  * 手册 manual.json：Manual.ManualItems[].FlagID（野外）、
    ManualDungeon.ManualDungeonItems[].FlagID（副本），各带 RewardID / UnLockRewardID。
    协议：1861 ManualListReq / 1863 ManualFlagUnlockReq / 1865 ManualFlagRewardReq
    （out/msgid_table_full.csv），ManualFlag{flagId, status(RewardStatus), dungeonTaskFinishNum}。
  * 映像图鉴 poster.json PosterIllustration 171 行：
    1423 PosterIllustrationListReq / 1425 PosterIllustrationRewardReq。
  * 成就组 achievequest.json：AchieveQuest.ID(10000) → AchieveGroupID(60010000) →
    AchieveQuestGroup.AchieveQuestGroupInfo[].AchieveConditionID（= 成就 ID）。
    协议：1757 GetAchieveGroupListReq / 1761 GetAchieveOneGroupReq /
          1759 GetOneAchieveAwardReq / 1755 GetAchieveGroupAwardReq。
"""
import time

import configs
import economy
import gwnet
import stage_unlock
from . import on

R_STATUS_OK = 1
NOT_REWARD = 0
REWARDED = 1

# 映像图鉴奖励（配置表未给奖励列，取与图鉴同档的通用奖励：星石 200）
ILLUSTRATION_REWARD = [(102, 200)]


# ---------------- 存档结构 ----------------
def _manual(st):
    d = st.d.setdefault('manual', {})
    d.setdefault('unlocked', [])
    d.setdefault('rewarded', [])
    return d


def _illustration(st):
    d = st.d.setdefault('poster_illustration', {})
    d.setdefault('rewarded', [])
    return d


def _achieve(st):
    d = st.d.setdefault('achieve', {})
    d.setdefault('rewarded_achieves', [])
    d.setdefault('rewarded_groups', [])
    return d


def _roll(state, pool_id, fallback):
    """按 reward.json RewardPool 抽奖；池不存在时用 fallback（[(itemId,num)]）。

    economy.roll_generic_pool 返回 (itemId, num) 单元素；这里统一成列表。
    """
    try:
        got = economy.roll_generic_pool(int(pool_id or 0))
    except Exception:
        got = None
    if not got:
        return list(fallback)
    return [(int(got[0]), int(got[1]))]


def _details(grants):
    """[(itemId,num)] -> [ItemDetail]（economy.grant 已发放，这里只做回包展示）。"""
    return [economy.make_detail(int(i), int(n)) for i, n in grants]


def _manual_flag_msg(flag_id, st):
    m = gwnet.new_message('ManualFlag')
    m.flagId = int(flag_id)
    mm = _manual(st)
    m.status = REWARDED if flag_id in mm['rewarded'] else NOT_REWARD
    m.dungeonTaskFinishNum = 0
    return m


# ---------------- 手册 ----------------
@on(1861)
async def h_manual_list(sess, head, msg):
    st = sess.state
    mm = _manual(st)
    flags = configs.manual_flags()
    # 默认全解锁（本地服务端目标是全内容可玩）；面板可关闭，关闭后只下发
    # 存档里显式解锁过的旗标，客户端按正常进度逐个解锁。
    if stage_unlock.effective('all_manual_flags', st):
        for fid in flags:
            if fid not in mm['unlocked']:
                mm['unlocked'].append(fid)
    rsp = gwnet.new_message('ManualListRsp')
    rsp.status = R_STATUS_OK
    for fid in flags:
        rsp.flags.add().CopyFrom(_manual_flag_msg(fid, st))
    st.save()
    sess.log('manual list -> %d flags' % len(flags))
    sess.send(1862, rsp, head.packet_id)


@on(1863)
async def h_manual_unlock(sess, head, msg):
    st = sess.state
    fid = int(msg.flagId)
    mm = _manual(st)
    fmap = configs.manual_flag_map()
    if fid not in fmap:
        rsp = gwnet.new_message('ManualFlagUnlockRsp')
        rsp.status = 2
        return sess.send(1864, rsp, head.packet_id)
    if fid not in mm['unlocked']:
        mm['unlocked'].append(fid)
    grants = _roll(st, fmap[fid].get('unlock_reward_id'), [])
    rsp = gwnet.new_message('ManualFlagUnlockRsp')
    rsp.status = R_STATUS_OK
    rsp.flag.CopyFrom(_manual_flag_msg(fid, st))
    st.save()
    if grants:
        economy.grant(st, grants)
        sess.send(1864, rsp, head.packet_id)
        await sess.push(1400, economy.pack_abs(st, [i for i, _ in grants]))
    else:
        sess.send(1864, rsp, head.packet_id)
    sess.log('manual unlock %d' % fid)


@on(1865)
async def h_manual_reward(sess, head, msg):
    st = sess.state
    fid = int(msg.flagId)
    mm = _manual(st)
    fmap = configs.manual_flag_map()
    rsp = gwnet.new_message('ManualFlagRewardRsp')
    if fid not in fmap or fid not in mm['unlocked']:
        rsp.status = 2
        return sess.send(1866, rsp, head.packet_id)
    if fid in mm['rewarded']:
        rsp.status = 2
        rsp.flag.CopyFrom(_manual_flag_msg(fid, st))
        return sess.send(1866, rsp, head.packet_id)
    grants = _roll(st, fmap[fid].get('reward_id'), [(101, 500)])
    mm['rewarded'].append(fid)
    economy.grant(st, grants)
    rsp.status = R_STATUS_OK
    rsp.flag.CopyFrom(_manual_flag_msg(fid, st))
    for d in _details(grants):
        rsp.items.add().CopyFrom(d)
    st.save()
    sess.send(1866, rsp, head.packet_id)
    await sess.push(1400, economy.pack_abs(st, [i for i, _ in grants]))
    sess.log('manual reward %d -> %s' % (fid, grants))


# ---------------- 映像图鉴 ----------------
@on(1423)
async def h_poster_illustration_list(sess, head, msg):
    st = sess.state
    il = _illustration(st)
    rsp = gwnet.new_message('PosterIllustrationListRsp')
    rsp.status = R_STATUS_OK
    for pid in configs.poster_illustration_ids():
        m = rsp.posterIllustrations.add()
        m.posterIllustrationId = int(pid)
        m.status = REWARDED if pid in il['rewarded'] else NOT_REWARD
    sess.log('poster illustration list -> %d' % len(rsp.posterIllustrations))
    sess.send(1424, rsp, head.packet_id)


@on(1425)
async def h_poster_illustration_reward(sess, head, msg):
    st = sess.state
    pid = int(msg.posterIllustrationId)
    il = _illustration(st)
    rsp = gwnet.new_message('PosterIllustrationRewardRsp')
    if not configs.poster_illustration_exists(pid) or pid in il['rewarded']:
        rsp.status = 2
        return sess.send(1426, rsp, head.packet_id)
    il['rewarded'].append(pid)
    grants = list(ILLUSTRATION_REWARD)
    economy.grant(st, grants)
    rsp.status = R_STATUS_OK
    rsp.posterIllustration.posterIllustrationId = pid
    rsp.posterIllustration.status = REWARDED
    for d in _details(grants):
        rsp.items.add().CopyFrom(d)
    st.save()
    sess.send(1426, rsp, head.packet_id)
    await sess.push(1400, economy.pack_abs(st, [i for i, _ in grants]))
    sess.log('illustration reward %d -> %s' % (pid, grants))


# ---------------- 成就组 ----------------
@on(1757)
async def h_achieve_group_list(sess, head, msg):
    st = sess.state
    ac = _achieve(st)
    rsp = gwnet.new_message('GetAchieveGroupListRsp')
    rsp.status = R_STATUS_OK
    for gid in ac['rewarded_groups']:
        rsp.rewardedGroupIdLst.append(int(gid))
    sess.log('achieve group list -> rewarded=%d' % len(rsp.rewardedGroupIdLst))
    sess.send(1758, rsp, head.packet_id)


@on(1761)
async def h_achieve_one_group(sess, head, msg):
    st = sess.state
    ac = _achieve(st)
    g = configs.achieve_group_of(int(msg.groupId))
    rsp = gwnet.new_message('GetAchieveOneGroupRsp')
    if not g:
        rsp.status = 2
        return sess.send(1762, rsp, head.packet_id)
    rsp.status = R_STATUS_OK
    info = rsp.currentGroupAchieveInfo
    info.groupId = g['group_id']
    now = int(time.time())
    for aid in g['achieve_ids']:
        if aid in ac['rewarded_achieves']:
            info.rewardedAchieveIdLst.append(aid)
        a = info.achieveLst.add()
        a.achieveId = aid
        a.count = 1
        f = info.finishAchieveLst.add()
        f.achieveId = aid
        f.finishTime = now
    rsp.isReward = g['group_id'] in ac['rewarded_groups']
    sess.log('achieve group %d -> %d achievements' % (g['group_id'], len(g['achieve_ids'])))
    sess.send(1762, rsp, head.packet_id)


@on(1759)
async def h_one_achieve_award(sess, head, msg):
    st = sess.state
    ac = _achieve(st)
    aid = int(msg.achieveId)
    g = configs.achieve_id_to_group(aid)
    rsp = gwnet.new_message('GetOneAchieveAwardRsp')
    if not g or aid in ac['rewarded_achieves']:
        rsp.status = 2
        return sess.send(1760, rsp, head.packet_id)
    grants = _roll(st, g.get('reward_id'), [(101, 1000)])
    ac['rewarded_achieves'].append(aid)
    economy.grant(st, grants)
    rsp.status = R_STATUS_OK
    for d in _details(grants):
        rsp.rewards.add().CopyFrom(d)
    st.save()
    sess.send(1760, rsp, head.packet_id)
    await sess.push(1400, economy.pack_abs(st, [i for i, _ in grants]))
    sess.log('achieve award %d -> %s' % (aid, grants))


@on(1755)
async def h_achieve_group_award(sess, head, msg):
    st = sess.state
    ac = _achieve(st)
    g = configs.achieve_group_of(int(msg.groupId))
    rsp = gwnet.new_message('GetAchieveGroupAwardRsp')
    if not g or g['group_id'] in ac['rewarded_groups']:
        rsp.status = 2
        return sess.send(1756, rsp, head.packet_id)
    grants = _roll(st, g.get('reward_id'), [(101, 5000)])
    ac['rewarded_groups'].append(g['group_id'])
    economy.grant(st, grants)
    rsp.status = R_STATUS_OK
    for d in _details(grants):
        rsp.rewards.add().CopyFrom(d)
    st.save()
    sess.send(1756, rsp, head.packet_id)
    await sess.push(1400, economy.pack_abs(st, [i for i, _ in grants]))
    sess.log('achieve group award %d -> %s' % (g['group_id'], grants))
