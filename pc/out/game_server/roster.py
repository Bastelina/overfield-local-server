# -*- coding: utf-8 -*-
"""《开放空间》本地服务端 —— 原生数据构造（1006/1208/1016，零抓包复用）

全部字段由配置表 + 玩家存档生成，不依赖任何捕获包：
- build_1006  PlayerMainDataRsp：36 角色 + 67 功能解锁 + 队伍 + 场景
- build_1208  ServerSceneSyncDataNotice：自己一条 ENTER/UPDATE_TEAM，队伍原生 SceneCharacter
- build_1016  SceneDataNotice：场景/区域/旗标/采集上限/收集数据全由配置生成，无他人数据
"""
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
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(1, (_R + r'/out/server_skel'))
import gwnet
import configs
import equips
import profile_engine as PE
import stage_unlock

LOCAL_PLAYER_ID = 4332045
SPAWN_POS = (2415, -1, 959)    # 官方 9999 出生点（y=-1=贴地哨兵）
SPAWN_ROT = (0, 4435, 0)
CHANNEL_DEFAULT = 514
TOD_TIME = 27792               # 服务器启动时刻的 TOD（07:43），仅作基准
# 共享 TOD 时钟：客户端 TimeOfDaySystem 以 1016.tod_time 为起点、按
# Tod_Diurnal_Cycle(1800s=一个游戏日) 本地推进。如果每条 1016 都发同一个
# 常量，不同时间进场景的客户端就会各自起盘——30 分钟一个游戏日，联机时
# 两边会一个白天一个黄昏。这里按服务器启动以来的真实流逝时间推进基准，
# 让任何时刻登录的客户端都落在同一条全局时间轴上。
_TOD_EPOCH = time.monotonic()


def tod_now_seconds():
    """当前全局 TOD（秒，0..86399），供 1016 SceneData.tod_time 使用。"""
    try:
        cycle = float(configs.global_config_int('Tod_Diurnal_Cycle', 1800) or 1800)
    except Exception:
        cycle = 1800.0
    if cycle <= 0:
        cycle = 1800.0
    hours = ((TOD_TIME / 3600.0) +
             (time.monotonic() - _TOD_EPOCH) * 24.0 / cycle) % 24.0
    return int(hours * 3600.0)
GATHER_LIMIT_TYPE = 5
GATHER_LIMIT_NUM = 10
COLLECT_LEVEL = 5
ACTION_ENTER = 1
ACTION_LEAVE = 2
ACTION_UPDATE_FASHION = 4
ACTION_UPDATE_TEAM = 5
POS_LIMIT = 100000.0   # |坐标| 超过即视为脏数据（客户端 Pb.Vector3 编码异常时的兜底）


def _norm3(v, default):
    """把任意来源的三元组规整成安全整型坐标。

    客户端 1201 的 pos/rot 是 Pb.Vector3（float 编码），历史脏存档里出现过
    int32 边界值（-2147483648），直接 int() 会抛
    ValueError('Value out of range: -2147483913') 把 1016 构造整条打断。
    """
    try:
        out = []
        for i in range(3):
            f = float(v[i])
            if f != f or f in (float('inf'), float('-inf')) or abs(f) > POS_LIMIT:
                return list(default)
            out.append(int(round(f)))
        return out
    except Exception:
        return list(default)


def _scene_char(ch, st, cid, pos=None, rot=None):
    """原生填充 SceneCharacter（队伍槽位）。"""
    cfg = PE.char_cfg().get(cid) or {}
    stc = st.char(cid) or {}
    ch.char_id = cid
    ch.charLv = st.char_level(cid) or 1
    ch.charStar = int(stc.get('star', 1))
    ch.charBreakLv = int(stc.get('maxLevel', 20))
    ch.isDead = cid in st.d.get('dead_chars', [])
    # 外观（含染色、隐藏发辫/饰品）统一走 fashions：以存档里当前生效的那套方案为准，
    # 缺省回落到 character.json 的 HairID/ClothID/HatID。
    import fashions
    fashions.apply_sc_char(ch, st, cid)
    ca = ch.characterAppearance
    ca.badge = 5000
    ca.umbrellaId = 4050
    p = _norm3(pos or st.d.get('pos') or list(SPAWN_POS), SPAWN_POS)
    r = _norm3(rot or st.d.get('rot') or list(SPAWN_ROT), SPAWN_ROT)
    # Vector3 的 x/y/z 是整型（decimalPlaces 字段承载缩放），直接传 int
    ch.Pos.x, ch.Pos.y, ch.Pos.z = p
    ch.Rot.x, ch.Rot.y, ch.Rot.z = r
    dw = cfg.get('DefaultWeaponID')
    if dw:
        ch.weaponId = int(dw)
    ch.weaponStar = 1
    a0, a1 = configs.armor_top_ids(int(cfg.get('NewWeaponSystemType') or 1))
    for aid in (a0, a1):
        if aid:
            a = ch.armors.add()
            a.armorId = aid
            a.armorStar = 1
    for pid in configs.char_poster_ids(cid):
        po = ch.posters.add()
        po.posterId = pid
        po.posterStar = 1


QUEST_FINISH = 3       # QuestStatus_Finish（官方已完成场景解锁任务的终态）
CHAPTER_ID = 10000
# 兜底列表；实际以 StoryChapter.StoryList 为准（10000 共 9 条，缺一条 ChapterFinish 就为 false）。
CHAPTER_STORIES = (1000001, 1000002, 1000003, 1000004, 1000005, 1000006,
                   1000007, 1000008, 1000009)


def _state_dict(state):
    if state is None:
        return {}
    if isinstance(state, dict):
        return state
    return getattr(state, 'd', None) or {}


def _add_finish_quest(qd, qid, seen=None):
    """追加一个 Finish 任务；seen 用于避免同一 questId 重复下发。"""
    qid = int(qid or 0)
    if not qid:
        return
    if seen is not None:
        if qid in seen:
            return
        seen.add(qid)
    q = qd.quests.add()
    q.questId = qid
    cond = q.conditions.add()
    cond.conditionId = configs.quest_first_condition(qid) or qid
    cond.progress = 1
    cond.status = QUEST_FINISH
    q.status = QUEST_FINISH
    q.completeCount = 1
    q.bonusTimes = 1


def fill_quest_detail(qd, state=None):
    """原生 QuestDetail：章节 10000 + 场景解锁任务。

    任务面板（【主线】列表）只应展示玩家真实推进过的主线；此前把 654 条主线
    全部标成 Finish 会让任务面板被「1/1 领取奖励」刷屏（界面崩坏观感之一）。
    场景解锁任务必须保留：客户端 SceneConfigure.IsUnLock 依赖对应任务 Finish。

    story_mode（存档体检写入）：
      * 'full'    = 坚持开：补齐章节 10000 全部剧情任务 Finish，并保留领奖集合；
      * 'aligned' = 按最早进度对齐：不预领，只保留真实完成的任务/领奖记录。

    这些「预完成」都可以在控制面板「引导 / 解锁」里逐项关闭；关闭后
    重新登录才会重新生成 1006。已有存档里的真实任务进度仍会由
    handlers/login._merge_1006 合并回来。
    """
    d = _state_dict(state)
    mode = str(d.get('story_mode') or '')
    if mode == 'full':
        story_claims = True
        story_full = True
    elif mode == 'aligned':
        story_claims = False
        story_full = False
    else:
        story_claims = stage_unlock.effective('chapter_stories', state)
        story_full = False

    ch = qd.chapters.add()
    ch.chapterId = CHAPTER_ID
    story_ids = []
    if story_claims:
        # 以配置的 StoryList 为准；写死列表曾漏掉 1000008/1000009，导致
        # ChapterFinish() 永远 false → 章节 10001 一直锁着 → 客户端的
        # 「引导界面-点击章节按钮」被反复创建（固定坐标的洞对不上章节卡）。
        try:
            story_ids = configs.story_chapter_story_ids(CHAPTER_ID)
        except Exception:
            story_ids = []
        for sid in (story_ids or CHAPTER_STORIES):
            ch.rewardedStoryIds.append(int(sid))

    seen = set()
    if story_full:
        # 关键：不能只填 rewardedStoryIds 而不下发对应剧情任务。客户端
        # StoryModel.UpdateQuestState 需要任务 Finish + 已领奖才会把 Story.state
        # 设为 3；只填领奖集合会让章节显示“已领完”但 ChapterFinish 永远 false，
        # 下一章的 PreChapterUnlock 就无法满足。
        smap = configs.by_id('story', 'Story')
        for sid in (story_ids or CHAPTER_STORIES):
            story = smap.get(int(sid)) or {}
            qid = int(story.get('QuestID') or 0)
            if qid:
                _add_finish_quest(qd, qid, seen)

    # 新档（fresh_start）不预领剧情，但存档里已经“完成待领奖”(Completed=2) 的
    # 剧情任务会让客户端 Story.state=2 → 剧情页红点 → 创建固定坐标的全屏
    # 「引导界面-点击章节按钮」。该引导切页后不会关闭（autoClose=false、
    # binder 常驻），全屏阻挡会把玩家卡死。
    # 对“玩家已经打通、只差领奖”的本章剧情任务，直接按已领取下发
    # （Finish + 记入 rewardedStoryIds）；未玩到的剧情保持原样。
    try:
        sd = d.get('quest_detail') or {}
        pending = set()
        for q in sd.get('quests') or []:
            st = q.get('status')
            if isinstance(st, str):
                st = {'QuestStatus_Locked': 0, 'QuestStatus_InProgress': 1,
                      'QuestStatus_Completed': 2, 'QuestStatus_Finish': 3}.get(st, 1)
            try:
                st = int(st)
            except (TypeError, ValueError):
                continue
            if st == 2:
                qid = int(q.get('questId') or 0)
                if qid:
                    pending.add(qid)
        if pending:
            q2s = {}
            for sid, row in configs.by_id('story', 'Story').items():
                qid = int(row.get('QuestID') or 0)
                if qid:
                    q2s.setdefault(qid, []).append(int(sid))
            have = {int(x) for x in ch.rewardedStoryIds}
            chapter_story_set = {int(x) for x in (story_ids or CHAPTER_STORIES)}
            for qid in sorted(pending):
                sids = q2s.get(qid) or []
                if not sids:
                    continue        # 非剧情任务不动
                in_chapter = [sid for sid in sids if sid in chapter_story_set]
                if not in_chapter:
                    continue        # 只处理本章剧情
                for sid in in_chapter:
                    if sid not in have:
                        ch.rewardedStoryIds.append(int(sid))
                        have.add(int(sid))
                _add_finish_quest(qd, qid, seen)
    except Exception:
        pass

    # 100013 是 GlobalConfig.Gacha_QuestUnlock 指定的新手引导任务：
    # 完成后客户端才解锁 2000 新手池（以及部分十连入口）。本地账号没有
    # 真服任务进度，直接补成 Finish，否则抽卡页只剩常驻 1000。
    unlock_quests = []
    if stage_unlock.effective('scene_unlock_quests', state):
        unlock_quests = list(configs.scene_unlock_quest_ids())
        if not story_claims:
            # 没预领剧情奖励时，不能再把剧情任务/可见主线预完成：
            #   * 任务 Finish + 未领奖会让 Story.state=2（待领奖红点），
            #     可能重新触发「点击章节」引导；
            #   * 主线任务预完成会直接显示成玩家已有进度。
            # 只保留非剧情、非可见主线的隐藏场景门禁（9001/200xxx），
            # 剧情任务等玩家按教程真实完成。
            story_qids = set()
            for row in configs.by_id('story', 'Story').values():
                qid = int(row.get('QuestID') or 0)
                if qid:
                    story_qids.add(qid)
            try:
                story_qids.update(int(x) for x in configs.main_quest_ids())
            except Exception:
                pass
            unlock_quests = [q for q in unlock_quests if int(q) not in story_qids]
    if stage_unlock.effective('gacha_quest_100013', state) and 100013 not in unlock_quests:
        unlock_quests.append(100013)
    for qid in unlock_quests:
        _add_finish_quest(qd, qid, seen)
    return qd


def build_quest_detail(state=None):
    return fill_quest_detail(gwnet.new_message('QuestDetail'), state)


def apply_unlock_functions(m, state):
    """按面板设置填充 1006.unlockFunctions（原生与抓包回放共用）。"""
    del m.unlockFunctions[:]
    if stage_unlock.effective('all_functions', state):
        m.unlockFunctions.extend(PE.unlock_ids())
        return
    # 「按进度解锁」：只下发存档里记录的已解锁功能 ID。
    # 本地任务/物品链目前不会自动写这个列表，面板关闭后
    # 大多数功能会保持锁定，属于刻意还原阶段感。
    saved = state.d.get('unlock_functions')
    if isinstance(saved, list):
        for x in saved:
            try:
                m.unlockFunctions.append(int(x))
            except (TypeError, ValueError):
                pass


def build_1006(state):
    m = gwnet.new_message('PlayerMainDataRsp')
    m.status = gwnet.STATUS_OK
    m.player_id = int(state.d['player_id'])
    m.player_name = state.d['name']
    m.level = int(state.d['player_level'])
    m.exp = int(state.d['player_exp'])
    m.head = int(state.d.get('head', 9004))
    m.phone_background = int(state.d.get('phone_background', 8000))
    m.sign = state.d.get('sign', '')
    apply_unlock_functions(m, state)
    equips.ensure_spares(state)      # 旧存档补未穿戴备件（只做一次）
    cfg_all = PE.char_cfg()
    owned = []
    for k in (state.d.get('characters') or {}):
        try:
            owned.append(int(k))
        except Exception:
            pass
    if not owned:
        owned = [101001, 102001, 201001]
    for cid in sorted(owned):
        cfg = cfg_all.get(cid) or {}
        lv = state.char_level(cid) or 1
        c = PE._build_roster_char(m, cid, cfg, lv)
        stc = state.char(cid) or {}
        c.exp = int(stc.get('exp', 0))
        c.star = int(stc.get('star', 1))
        c.maxLevel = int(stc.get('maxLevel', 20))
        for sk in c.characterSkillList:
            sk.skillLevel = state.skill_lv(cid, sk.skillId)
        equips.apply_char(c, state, cid)
        import fashions
        fashions.apply_char_pb(c, state, cid)   # 3 套外观方案 + 当前使用索引
    t = state.d['team']
    for i, name in enumerate(('char1', 'char2', 'char3')):
        f = m.team.DESCRIPTOR.fields_by_name.get(name)
        if f is not None and i < len(t):
            setattr(m.team, name, int(t[i]))
    fill_quest_detail(m.quest_detail, state)
    m.scene_id = int(state.d['scene_id'])
    m.channel_id = int(state.d['channel_label'])
    m.channel_label = int(state.d['channel_label'])
    _fill_extra_fields(m, state)
    return m


def _fill_extra_fields(m, state):
    """补齐官方 1006 里存在、早期版本漏发的顶层字段（对齐
    out/analysis/capture_decoded/s2c_1006_PlayerMainDataRsp.txt）。

    全部字段都可缺省；缺省时部分 UI（玩家名片、掉率展示、生日）会读 0 或空串，
    这里按官方形态给安全值。
    """
    pid = int(state.d['player_id'])
    # 旧版本曾把配置行 ID（1..6）写进 world_level；客户端按 Level 字段（1..5）
    # 匹配，越界值会让 UpdateWorldLevel 找不到行。登录时统一收敛。
    try:
        wl = int(state.d.get('world_level', 1))
    except (TypeError, ValueError):
        wl = 1
    if not (1 <= wl <= configs.world_level_max()):
        wl = 1
    extra = {
        'player_label': pid,
        'monthCardOverDueTime': int(state.d.get('month_card_due', 0)),
        'gardenLikesNum': int(state.d.get('garden_likes', 0)),
        'birthday': str(state.d.get('birthday') or ''),
        'hideValue': int(state.d.get('hide_value', 0)),
        'accountType': 9999,          # AccountType：QuickSDK PC 渠道
        'recall_end_time': 0,
        'world_level': wl,
        'sex': int(state.d.get('sex', 1)),
        'isHideBirthday': bool(state.d.get('is_hide_birthday', False)),
        'phone_case': int(state.d.get('phone_case', 0)),
    }
    for name, val in extra.items():
        if m.DESCRIPTOR.fields_by_name.get(name) is None:
            continue
        try:
            setattr(m, name, val)
        except Exception:
            pass
    try:
        m.appearance.SetInParent()
    except Exception:
        pass
    try:
        dri = m.playerDropRateInfo
        dri.killDropRate = 100
        dri.treasureDropRate = 100
    except Exception:
        pass

    # ★questionnaire_info 必须 present（哪怕空）：AccountSystem.LoginCallbackNew 把
    # rsp.questionnaire_info 原样传给 MailSystem.Init(info)，C# 子消息字段 wire 缺席即 null，
    # MailSystem.Init 的 IL_0130-0143 对 info==null 直接 throw NRE（异常被网络回调分派器吞掉，
    # 无日志），导致 ActivitySystem.Init/ExploreSystem.Init 永不执行 → 探索面板/照片墙崩。
    # 官方捕获 s2c_1006 有 questionnaire_info{}。字段名为 snake_case。
    try:
        m.questionnaire_info.SetInParent()
    except Exception:
        pass
    # player_buffs 官方 = {systemType: BuffSystemType_GLOBAL}；BuffSystemType_GLOBAL=1（嵌套枚举 pb.PlayerBuff.BuffSystemType）
    try:
        m.player_buffs.add().systemType = 1   # repeated PlayerBuff，官方=一条 {systemType: BuffSystemType_GLOBAL}
    except Exception:
        pass


# 队长身后跟随位的相对偏移（官方 1016 自己那条：char1 (2415,-1,959)、char2 (2150,-1,939)、char3 (2400,-1,694)）
TEAM_SLOT_OFFSETS = ((0, 0, 0), (-265, 0, -20), (-15, 0, -265))   # 官方抓包同位（队友跟随时三者错开站立）


def _scene_player(p, state, pos=None, rot=None):
    """原生填充 ScenePlayer（自己那条）：id/名字 + 队伍 3 个原生 SceneCharacter。

    1016 SceneData.players 必须包含“自己”，客户端
    out/tmp_list/Assembly-CSharp/Inutan/PlayerSystem.cs:5040 OnSceneDataUpdate 才会
    对每条 players 调 AddPlayerEntity()，进而创建 MainCharacterEntity /
    MainPlayerController / 角色 GameObject。官方抓包
    out/analysis/capture_decoded/s2c_1016_SceneDataNotice.txt 里本账号自己的
    player_id 就在 players 中（char1 的 Pos 正是出生点 2415/-1/959）。
    """
    p.player_id = int(state.d['player_id'])
    p.player_name = state.d['name']
    t = state.d['team']
    base = _norm3(pos or state.d.get('pos') or list(SPAWN_POS), SPAWN_POS)
    # 三个槽位都要下发：1016 的 SceneTeam 同时被客户端当作「队伍成员数据源」，
    # 只发 char1 会让队伍面板变成 1/3（实测槽位 2/3 显示 NONE）。
    # 但探索场景里客户端会按每个槽位各建一个跟随模型、且都用**本地玩家形象**渲染
    # （实测同屏 3 个一模一样的自己；主城 9999 只显示领队，无此现象）。
    # 试过的两种规避都失败：①只发 char1 → 队伍面板变 1/3；②char2/3 坐标压到 y=-4000
    # → 客户端仍在地表生成可见模型。故保持与官方抓包一致的三槽位下发。
    for i, name in enumerate(('char1', 'char2', 'char3')):
        if i >= len(t):
            break
        dx, dy, dz = TEAM_SLOT_OFFSETS[i]
        slot = (base[0] + dx, base[1] + dy, base[2] + dz)
        _scene_char(getattr(p.team, name), state, int(t[i]), pos=slot, rot=rot)
    return p


def build_1208(state, pos=None, rot=None, action=ACTION_ENTER):
    m = gwnet.new_message('ServerSceneSyncDataNotice')
    m.status = gwnet.STATUS_OK
    d = m.data.add()
    d.player_id = int(state.d['player_id'])
    sd = d.serverData.add()
    sd.action_type = action
    _scene_player(sd.player, state, pos=pos, rot=rot)
    return m


def build_1208_leave(state):
    """切图前先让客户端销毁旧场景的自己（SceneActionType_LEAVE=2）。

    否则每次 SwitchSceneCommon 都会新建一个角色模型而旧的不回收，
    实测切两次后同屏出现 3 个「自己」。
    """
    m = gwnet.new_message('ServerSceneSyncDataNotice')
    m.status = gwnet.STATUS_OK
    d = m.data.add()
    d.player_id = int(state.d['player_id'])
    sd = d.serverData.add()
    sd.action_type = ACTION_LEAVE
    sd.player.player_id = int(state.d['player_id'])
    return m


def build_1016_minimal(state):
    """最小可进场景的 1016：只保证 scene/channel + 自己一个 ScenePlayer。

    正常 build_1016 因存档脏数据/同伴异常失败时用，避免客户端永远等
    SceneDataNotice 卡在场景过渡黑屏。
    """
    m = gwnet.new_message('SceneDataNotice')
    m.status = gwnet.STATUS_OK
    d = m.data
    sid = int(state.d.get('scene_id') or 9999)
    if not configs.scene_exists(sid):
        sid = configs.HOME_SCENE
    ch = int(state.d.get('channel_label') or 514)
    d.sceneId = sid
    d.channelId = ch
    d.channel_label = ch
    d.tod_time = tod_now_seconds()
    d.weatherType = 0
    p = d.players.add()
    try:
        _scene_player(p, state)
    except Exception:
        p.player_id = int(state.d.get('player_id') or 0)
        p.player_name = str(state.d.get('name') or '玩家')
    return m


def build_1016(state, peers=None):
    m = gwnet.new_message('SceneDataNotice')
    m.status = gwnet.STATUS_OK
    d = m.data
    sid = int(state.d['scene_id'])
    d.sceneId = sid
    d.channelId = int(state.d['channel_label'])
    d.channel_label = int(state.d['channel_label'])
    d.tod_time = tod_now_seconds()
    d.weatherType = 0
    gl = d.gatherLimits.add()
    gl.gatherType = GATHER_LIMIT_TYPE
    gl.gatherNum = GATHER_LIMIT_NUM
    first = configs.collection_first_ids()
    for ct in sorted(first):
        rel = first[ct]
        cd = d.collections.add()
        cd.type = ct
        cd.level = COLLECT_LEVEL
        e = cd.itemMap[rel]   # map<key, PBCollectionRewardData>，upb 直接按 key 取/建
        e.itemId = rel
    # 已收集的收藏品（按场景存档）合并进 1016，避免切场景后探索进度重置
    for vid in state.d.get('voice_regions') or []:
        try:
            d.regionVoices.append(int(vid))
        except (TypeError, ValueError):
            continue
    scene_coll = (state.d.get('scene_collections') or {}).get(str(sid)) or {}
    by_type = {}
    for iid_s, rec in scene_coll.items():
        try:
            by_type.setdefault(int(rec.get('type') or 1), {})[int(iid_s)] = rec
        except Exception:
            continue
    for ct, items in by_type.items():
        cd = next((c for c in d.collections if int(c.type) == ct), None)
        if cd is None:
            cd = d.collections.add()
            cd.type = ct
            cd.level = COLLECT_LEVEL
        for iid_s, rec in items.items():
            e = cd.itemMap[int(iid_s)]
            e.itemId = int(iid_s)
            e.status = int(rec.get('status') or 1)
    # 注：不要把配置里所有挑战塞进 1016.challenges。实测客户端会据此把挑战点
    # 当成“已有记录”，开始按钮不再发 1321；挑战进度只在 1322 响应里回。
    if stage_unlock.effective('all_areas_flags', state):
        for aid in PE.scene_areas(sid):
            a = d.areas.add()
            a.areaId = int(aid)
            a.areaState = 1
        d.flagIds.extend(int(f) for f in PE.scene_flags(sid))
    # 关闭「区域/旗标全解锁」后不再下发 areas/flagIds；客户端会按自己的
    # 任务/探索进度判断哪些区域可见。注意：部分场景可能因此需要先完成
    # 对应解锁任务才能进入，属于刻意还原的阶段感。
    # 自己那条必须下发：客户端靠它创建 MainCharacterEntity/角色模型（见 _scene_player 注释）
    _scene_player(d.players.add(), state)
    # 联机：同场景同频道的其他玩家也放进 players，客户端进场景时直接创建他们的实体。
    # 进场后的位置由 1206 持续同步；这里给最后一次已知坐标。
    own_pid = int(state.d.get('player_id') or 0)
    for p in peers or []:
        pst = getattr(p, 'state', None)
        if pst is None:
            continue
        try:
            if int(pst.d.get('player_id') or 0) == own_pid:
                continue
            _scene_player(d.players.add(), pst,
                          pos=getattr(p, 'last_pos', None),
                          rot=getattr(p, 'last_rot', None))
        except Exception:
            continue
    # 当前坐椅状态：让重登/后来进场景的人看到谁坐在哪
    for pst in [state] + [getattr(p, 'state', None) for p in (peers or [])]:
        if not pst:
            continue
        try:
            if pst.d.get('sitting') and pst.d.get('chair_id'):
                ci = d.chairInfoList.add()
                ci.chairId = int(pst.d['chair_id'])
                ci.seatId = int(pst.d.get('seat_id') or 0)
                ci.playerId = int(pst.d.get('player_id') or 0)
        except Exception:
            pass
    # 篝火：进程内共享，进场景时按当前 (scene, channel) 回放
    try:
        import scene_world
        for cf in scene_world.list_state(state):
            scene_world.fill_campfire(d.campFires.add(), cf)
    except Exception:
        pass
    # 月亮摆件：同上，重登/切图后由 1016.moonSpots 恢复
    try:
        import scene_world
        for spot in scene_world.list_moonspots(state):
            scene_world.fill_moonspot(d.moonSpots.add(), spot)
    except Exception:
        pass
    # 房间摆件：2747 按 pos_id 合并后的完整列表，重登/切图由 roomDecorList 恢复
    try:
        decors = state.d.get('room_decor') or {}
        for pos_s in sorted(decors, key=lambda x: int(x)):
            rec = decors[pos_s]
            rd = d.roomDecorList.add()
            rd.decor_id = int(rec.get('decor_id') or 0)
            rd.pos_id = int(rec.get('pos_id') or 0)
            rd.item_id = int(rec.get('item_id') or 0)
    except Exception:
        pass
    # 仍不发：sceneGardenData / vehicleInfoList / placedCharacters
    return m
