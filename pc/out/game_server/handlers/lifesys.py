# -*- coding: utf-8 -*-
"""lifesys.py —— 生活技能（烹饪/钓鱼/制造/手工艺/采集）原生实现

配置：cooking.CookLevel/CookSpell、fishing.FishingLevel/FishingSpell、
      make.MakeLevel/MakeSpell、handicraft.HandicraftLevel/HandicraftSpell，
      LifeType 见 pb.LifeType（1 Cooking / 2 Fishing / 3 Making / 4 Handicraft /
      5 Sewing / 6 Gathering）。
协议：GetLifeInfo(1391/1392)、GetLifeSkill(1393/1394)、GetLifeAchieve(1395/1396)、
      GetLifeAchievementReward(1387/1388)、LifeLeveUp(1389/1390)、
      GetOneTypeLifePictorialBookCount(1397/1398)。
存档：state.d['life'] = { '<lifeType>': {prof, level, skills:{'<spellId>':{lv,start}}, rewarded:[achieveId]} }
"""
import time

import configs
import economy
import gwnet
from . import on

R_OK = 1
R_FAIL = 2

LIFE_TYPES = (1, 2, 3, 4, 5, 6)
LEVEL_REWARD = [(101, 2000)]          # 生活成就奖励（配置无奖励列，用金币兜底）
PICTORIAL_ITEM = 125                  # 图鉴计数用祈愿石碎片（示例统计口径）


def _life(st):
    return st.d.setdefault('life', {})


def _one(st, life_type):
    d = _life(st)
    key = str(int(life_type))
    e = d.setdefault(key, {})
    e.setdefault('prof', 0)
    e.setdefault('level', 1)
    e.setdefault('skills', {})
    e.setdefault('rewarded', [])
    return e


def _max_level(life_type):
    m = configs.life_level_max(int(life_type))
    return max(1, int(m or 1))


def _base_info(e, life_type):
    m = gwnet.new_message('LifeBaseInfo')
    m.lifeType = int(life_type)
    m.proficiencyValue = int(e.get('prof', 0))
    m.level = int(e.get('level', 1))
    return m


def _skill_msg(st, life_type):
    """LifeSkill{lifeType, SingleLifeSkillInfo{skillId, lv, startStudyTime}[]}。"""
    e = _one(st, life_type)
    m = gwnet.new_message('LifeSkill')
    m.lifeType = int(life_type)
    for sid in configs.life_spell_ids(life_type):
        info = m.lifeSkillInfo.add()
        info.skillId = int(sid)
        saved = e['skills'].get(str(sid)) or {}
        info.lv = int(saved.get('lv', 1))
        info.startStudyTime = int(saved.get('start', 0))
    return m


def _achieve_msg(st, life_type):
    """LifeAchieve{lifeType, Achieve[]{achieveId,count}, rewardedLifeAchieveIdLst}。"""
    e = _one(st, life_type)
    m = gwnet.new_message('LifeAchieve')
    m.lifeType = int(life_type)
    for aid in configs.life_level_achieve_ids(life_type):
        a = m.lifeAchieve.add()
        a.achieveId = int(aid)
        # 生活成就的进度按等级推算（每级算达成一批）
        a.count = min(1, max(0, int(e.get('level', 1)) - 1))
        if int(aid) in e['rewarded']:
            m.rewardedLifeAchieveIdLst.append(int(aid))
    return m


@on(1369)
async def h_life_info(sess, head, msg):
    st = sess.state
    lt = int(msg.life_type) or 1
    if not configs.LIFE_CFG.get(lt):
        rsp = gwnet.new_message('GetLifeInfoRsp')
        rsp.status = R_FAIL
        return sess.send(1370, rsp, head.packet_id)
    e = _one(st, lt)
    rsp = gwnet.new_message('GetLifeInfoRsp')
    rsp.status = R_OK
    rsp.lifeBaseInfo.CopyFrom(_base_info(e, lt))
    rsp.lifeSkill.CopyFrom(_skill_msg(st, lt))
    rsp.lifeAchieve.CopyFrom(_achieve_msg(st, lt))
    sess.log('life info type=%d level=%d' % (lt, e['level']))
    sess.send(1370, rsp, head.packet_id)


@on(1395)
async def h_life_skill(sess, head, msg):
    st = sess.state
    lt = int(msg.life_type) or 1
    rsp = gwnet.new_message('GetLifeSkillRsp')
    rsp.status = R_OK if configs.LIFE_CFG.get(lt) else R_FAIL
    rsp.life_type = lt
    if rsp.status == R_OK:
        for info in _skill_msg(st, lt).lifeSkillInfo:
            rsp.skillInfo.add().CopyFrom(info)
    sess.send(1396, rsp, head.packet_id)


@on(1391)
async def h_life_achieve(sess, head, msg):
    st = sess.state
    lt = int(msg.life_type) or 1
    rsp = gwnet.new_message('GetLifeAchieveRsp')
    rsp.status = R_OK if configs.LIFE_CFG.get(lt) else R_FAIL
    if rsp.status == R_OK:
        rsp.lifeAchieve.CopyFrom(_achieve_msg(st, lt))
    sess.send(1392, rsp, head.packet_id)


@on(1387)
async def h_life_achieve_reward(sess, head, msg):
    st = sess.state
    lt = int(msg.life_type) or 1
    aid = int(msg.achieve_id)
    rsp = gwnet.new_message('GetLifeAchievementRewardRsp')
    if not configs.LIFE_CFG.get(lt) or aid not in configs.life_level_achieve_ids(lt):
        rsp.status = R_FAIL
        return sess.send(1388, rsp, head.packet_id)
    e = _one(st, lt)
    if aid in e['rewarded']:
        rsp.status = R_FAIL
        rsp.rewarded_achieve_ids.extend([int(x) for x in e['rewarded']])
        return sess.send(1388, rsp, head.packet_id)
    e['rewarded'].append(aid)
    grants = list(LEVEL_REWARD)
    economy.grant(st, grants)
    rsp.status = R_OK
    for d in economy.make_details(grants) if hasattr(economy, 'make_details') else [economy.make_detail(i, n) for i, n in grants]:
        rsp.items.add().CopyFrom(d)
    rsp.rewarded_achieve_ids.extend([int(x) for x in e['rewarded']])
    st.save()
    sess.send(1388, rsp, head.packet_id)
    await sess.push(1400, economy.pack_abs(st, [i for i, _ in grants]))
    sess.log('life achieve reward type=%d id=%d' % (lt, aid))


@on(1389)
async def h_life_level_up(sess, head, msg):
    st = sess.state
    lt = int(msg.life_type) or 1
    rsp = gwnet.new_message('LifeLeveUpRsp')
    if not configs.LIFE_CFG.get(lt):
        rsp.status = R_FAIL
        return sess.send(1390, rsp, head.packet_id)
    e = _one(st, lt)
    lv = int(e.get('level', 1))
    cap = _max_level(lt)
    if lv >= cap:
        rsp.status = R_FAIL
        rsp.lifeBaseInfo.CopyFrom(_base_info(e, lt))
        return sess.send(1390, rsp, head.packet_id)
    row = configs.life_level_row(lt, lv) or {}
    need_item = int(row.get('NeedItemID') or 0)
    need_num = int(row.get('NeedItemCount') or 0)
    if need_item and need_num and st.item_count(need_item) < need_num:
        rsp.status = R_FAIL
        rsp.lifeBaseInfo.CopyFrom(_base_info(e, lt))
        return sess.send(1390, rsp, head.packet_id)
    if need_item and need_num:
        st.spend(need_item, need_num)
    e['level'] = lv + 1
    e['prof'] = int(e.get('prof', 0))
    rsp.status = R_OK
    rsp.lifeBaseInfo.CopyFrom(_base_info(e, lt))
    st.save()
    sess.send(1390, rsp, head.packet_id)
    if need_item:
        await sess.push(1400, economy.pack_abs(st, [need_item]))
    sess.log('life level up type=%d -> %d' % (lt, e['level']))


@on(1365)
async def h_life_pictorial(sess, head, msg):
    st = sess.state
    lt = int(msg.life_type) or 1
    rsp = gwnet.new_message('GetOneTypeLifePictorialBookCountRsp')
    rsp.status = R_OK if configs.LIFE_CFG.get(lt) else R_FAIL
    if rsp.status == R_OK:
        e = _one(st, lt)
        for aid in configs.life_level_achieve_ids(lt):
            c = rsp.lifeAchieveCountLst.add()
            c.id = int(aid)
            c.count = min(1, max(0, int(e.get('level', 1)) - 1))
    sess.send(1366, rsp, head.packet_id)