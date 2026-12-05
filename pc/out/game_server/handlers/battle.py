# -*- coding: utf-8 -*-
"""战斗：旗标战/遭遇战状态结算（伤害判定+掉落）、BossRush 赛季全流程。"""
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
import os, sys, random, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(1, (_R + r'/out/server_skel'))
import gwnet, configs, economy
from . import on


def _err(name):
    m = gwnet.new_message(name)
    m.status = 2
    return m


def _ts(s):
    """'YYYY-MM-DD HH:MM:SS' -> epoch ms。"""
    try:
        return int(time.mktime(time.strptime(s, '%Y-%m-%d %H:%M:%S')) * 1000)
    except Exception:
        return int(time.time() * 1000)


# 队伍总攻击力（用于服务端伤害判定模拟）
def team_attack(st):
    total = 0
    for cid in st.d.get('team', []):
        lv = st.char_level(cid) or 1
        total += int(configs.char_attack(cid, lv) or 0)
    return max(total, 1)


def record_battle(st, kind, bid, damage, rewards):
    log = st.d.setdefault('battle_log', [])
    log.append({'t': economy.now_ms(), 'kind': kind, 'id': bid,
                'damage': int(damage), 'rewards': [(int(a), int(b)) for a, b in rewards]})
    st.d['battle_log'] = log[-100:]
    st.mark()


# ---------------- 旗标战 ----------------
@on(1325)
async def h_flag_battle_update(sess, head, msg):
    st = sess.state
    bid = int(msg.battle_id)
    state = int(msg.battle_state)
    rsp = gwnet.new_message('FlagBattleStateUpdateRsp')
    rsp.status = gwnet.STATUS_OK
    bd = rsp.battle_data
    bd.battleId = bid
    bd.state = state
    bd.type = int(msg.mission_type)
    bd.voiceId = 0
    # 伤害判定：Finish(1) 时按队伍攻击力结算伤害并掉奖励
    if state == 1:
        atk = team_attack(st)
        # 伤害 = 攻击力 * 波动 * 怪伤修正（取一个代表性怪物修正）
        hurt = random.uniform(0.85, 1.15)
        damage = int(atk * 8 * hurt)
        flags = st.d.setdefault('battles', {})
        done = int(flags.get(str(bid), 0))
        bd.finishTimes = done + 1
        flags[str(bid)] = done + 1
        st.mark()
        loot = []
        for l in configs.reward_pool_loot(1001, count=1):
            num = random.randint(int(l['min']), int(l['max']))
            economy.grant(st, [(int(l['itemId']), num)])
            loot.append((int(l['itemId']), num))
        # 额外经验书
        economy.grant(st, [(190, 2)])
        loot.append((190, 2))
        record_battle(st, 'flag', bid, damage, loot)
        sess.log('battle %d finished: damage=%d loot=%s' % (bid, damage, loot))
        await sess.push(1400, economy.push_pack(st))
    sess.send(1326, rsp, head.packet_id)


# ---------------- 遭遇战 ----------------
@on(1327)
async def h_encounter_update(sess, head, msg):
    st = sess.state
    eid = int(msg.encounter_id)
    state = int(msg.battleState)
    rsp = gwnet.new_message('BattleEncounterStateUpdateRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.encounter.battleId = eid
    rsp.encounter.state = state
    if state == 1:
        atk = team_attack(st)
        damage = int(atk * 6 * random.uniform(0.85, 1.15))
        loot = []
        for l in configs.reward_pool_loot(1001, count=1):
            num = random.randint(int(l['min']), int(l['max']))
            economy.grant(st, [(int(l['itemId']), num)])
            loot.append((int(l['itemId']), num))
        record_battle(st, 'encounter', eid, damage, loot)
        sess.log('encounter %d finished: damage=%d loot=%s' % (eid, damage, loot))
        await sess.push(1400, economy.push_pack(st))
    sess.send(1328, rsp, head.packet_id)


@on(1329)
async def h_encounter_info(sess, head, msg):
    rsp = gwnet.new_message('BattleEncounterInfoRsp')
    rsp.status = gwnet.STATUS_OK
    for eid in msg.encounter_ids:
        e = rsp.encounters.add()
        e.battleId = int(eid)
        e.state = 1
    sess.send(1330, rsp, head.packet_id)


# ---------------- BossRush ----------------
def _br_state(st, season):
    br = st.d.setdefault('bossrush', {}).setdefault(str(season), {
        'stage': 1, 'best_total': 0, 'stages': {}, 'used': []})
    return br


def _stage_info(season, idx, st):
    stages = configs.bossrush_stages(season)
    br = _br_state(st, season)
    si = gwnet.new_message('BossRushStageInfo')
    si.stage_index = idx
    rec = br['stages'].get(str(idx), {})
    si.best_score = int(rec.get('score', 0))
    si.is_passed = int(rec.get('passed', 0))
    si.total_score = int(rec.get('score', 0))
    si.total_damage_hp = int(rec.get('damage', 0))
    si.total_consume_time = int(rec.get('time', 0))
    return si


def _br_info_msg(st, season):
    info = gwnet.new_message('BossRushInfo')
    sc = configs.bossrush_seasons().get(season) or {}
    info.season_id = season
    br = _br_state(st, season)
    info.best_total_score = int(br['best_total'])
    info.total_rank_ratio = 1
    info.current_stage_index = int(br['stage'])
    for i, _row in enumerate(configs.bossrush_stages(season)):
        info.stage_infos.append(_stage_info(season, i + 1, st))
    info.start_time = _ts(sc.get('StartTime', ''))
    info.end_time = _ts(sc.get('EndTime', ''))
    info.show_rank_time = _ts(sc.get('ShowRankTime', ''))
    info.challenge_end_time = info.end_time
    for cid in br['used']:
        info.used_characters.append(int(cid))
    return info


@on(2701)
async def h_bossrush_info(sess, head, msg):
    st = sess.state
    season = int(msg.season_id) or int(min(configs.bossrush_seasons().keys()))
    rsp = gwnet.new_message('BossRushInfoRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.info.CopyFrom(_br_info_msg(st, season))
    sess.send(2702, rsp, head.packet_id)


@on(2703)
async def h_bossrush_start_challenge(sess, head, msg):
    st = sess.state
    season = int(msg.season_id)
    stage = int(msg.stage_index or 1)
    br = _br_state(st, season)
    br['stage'] = stage
    st.mark()
    rsp = gwnet.new_message('BossRushStartChallengeRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.season_id = season
    rsp.stage_info.CopyFrom(_stage_info(season, stage, st))
    sess.send(2704, rsp, head.packet_id)


@on(2705)
async def h_bossrush_enter_stage(sess, head, msg):
    st = sess.state
    season = int(msg.season_id)
    br = _br_state(st, season)
    for cid in msg.characters:
        if int(cid) not in br['used']:
            br['used'].append(int(cid))
    st.mark()
    rsp = gwnet.new_message('BossRushEnterStageRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.season_id = season
    sess.send(2706, rsp, head.packet_id)
    sess.log('bossrush %d enter stage %d' % (season, br['stage']))


@on(2707)
async def h_bossrush_start_battle(sess, head, msg):
    st = sess.state
    season = int(msg.season_id)
    br = _br_state(st, season)
    st.d['battle_log'] = st.d.setdefault('battle_log', [])
    rsp = gwnet.new_message('BossRushStartBattleRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.season_id = season
    rsp.stage_index = int(br['stage'])
    rsp.battle_start_time = economy.now_ms()
    sess.send(2708, rsp, head.packet_id)
    sess.log('bossrush %d stage %d battle started' % (season, br['stage']))


@on(2709)
async def h_bossrush_leave_stage(sess, head, msg):
    st = sess.state
    season = int(msg.season_id)
    br = _br_state(st, season)
    idx = int(br['stage'])
    damage = int(msg.total_damage_hp or 0)
    win = int(msg.win or 0)
    stages = configs.bossrush_stages(season)
    maxhp = 1
    if 0 < idx <= len(stages):
        maxhp = max(int(stages[idx - 1].get('MaxHP') or 1), 1)
    score = int(min(damage, maxhp) * 100 // maxhp)
    rec = br['stages'].setdefault(str(idx), {})
    if score > int(rec.get('score', 0)):
        rec['score'] = score
        rec['damage'] = damage
        rec['time'] = int(br.get('fight_time', 0))
    rec['passed'] = max(int(rec.get('passed', 0)), win)
    br['best_total'] = sum(int(s.get('score', 0)) for s in br['stages'].values())
    if win:
        br['stage'] = min(idx + 1, len(stages))
        # 胜利奖励
        loot = []
        for l in configs.reward_pool_loot(1001, count=2):
            num = random.randint(int(l['min']), int(l['max']))
            economy.grant(st, [(int(l['itemId']), num)])
            loot.append((int(l['itemId']), num))
        record_battle(st, 'bossrush', idx, damage, loot)
        sess.log('bossrush %d stage %d WIN damage=%d score=%d loot=%s'
                 % (season, idx, damage, score, loot))
        await sess.push(1400, economy.push_pack(st))
    st.mark()
    rsp = gwnet.new_message('BossRushLeaveStageRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.stage_best_score = rec.get('score', 0)
    rsp.best_total_score = br['best_total']
    rsp.total_rank_ratio = 1
    sess.send(2710, rsp, head.packet_id)


@on(2711)
async def h_bossrush_friend_rank(sess, head, msg):
    rsp = gwnet.new_message('BossRushFriendRankRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.season_id = int(msg.season_id)
    sess.send(2712, rsp, head.packet_id)


@on(2713)
async def h_bossrush_friend_detail(sess, head, msg):
    rsp = gwnet.new_message('BossRushFriendDetailRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.player_id = int(msg.player_id)
    sess.send(2714, rsp, head.packet_id)


@on(2715)
async def h_bossrush_terminate(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('BossRushTerminateChallengeRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.season_id = int(msg.season_id)
    sess.send(2716, rsp, head.packet_id)


@on(2717)
async def h_bossrush_quest_reward(sess, head, msg):
    st = sess.state
    rsp = gwnet.new_message('BossRushQuestRewardRsp')
    rsp.status = gwnet.STATUS_OK
    rsp.season_id = int(msg.season_id)
    rsp.achieve_id = int(msg.achieve_id)
    economy.grant(st, [(101, 10000)])
    rsp.rewards.append(economy.make_detail(101, 10000))
    sess.send(2718, rsp, head.packet_id)
    await sess.push(1400, economy.push_pack(st))
