# -*- coding: utf-8 -*-
"""《开放空间》本地服务端 —— 配置加载器（只读缓存）

从 <项目>/out/config_json/*.json 加载配置表，提供业务查询接口。
所有方法幂等、无副作用。运行前提：config_json 已由 profile_engine 解码生成。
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
import json, os, time

BASE = (_R + r'')
# 资源/配置兼容：可指向另一套客户端解码出的 config_json，默认用本包的 Steam 124 表。
CFG_DIR = os.environ.get('GS_CONFIG_DIR') or os.path.join(BASE, 'out/config_json')
_cache = {}

def load(name):
    """加载 <name>.json 配置，缓存（文件名大小写不敏感：Steam 版导出为 Item.json）。"""
    key = name.lower()
    if key not in _cache:
        p = os.path.join(CFG_DIR, name + '.json')
        if not os.path.exists(p):
            for fn in os.listdir(CFG_DIR):
                if fn.lower() == key + '.json':
                    p = os.path.join(CFG_DIR, fn)
                    break
        with open(p, 'r', encoding='utf-8') as f:
            _cache[key] = json.load(f)
    return _cache[key]

def rows(name, table):
    """取表内 datas 列表。"""
    d = load(name)
    for k, v in d.items():
        if k.lower() == table.lower():
            return v.get('datas', v)
    raise KeyError(name + "." + table)

def by_id(name, table):
    """{ID: row} 索引。"""
    out = {}
    for r in rows(name, table):
        if 'ID' in r:
            out[r['ID']] = r
    return out


def story_chapter_story_ids(chapter_id):
    """StoryChapter.StoryList（按配置顺序）。

    客户端 Chapter.ChapterFinish() = 该章节 Stories 里**全部** StoryState 都到
    Finish。1006 预领章节奖励时必须把 StoryList 里的每一条都塞进
    Pb.Chapter.rewardedStoryIds，少一条该章节就永远完成不了，后续章节的
    PreChapterUnlock 会一直锁着（新手「点击章节」引导就会错误弹出）。
    """
    row = by_id('story', 'StoryChapter').get(int(chapter_id)) or {}
    out = []
    for x in row.get('StoryList') or []:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            pass
    return out

# ---------- 物品 ----------
def item_tag(item_id):
    """物品 -> EBagItemTag 数值（缺省 8 Material）。"""
    r = by_id('item', 'Item').get(item_id)
    return int(r['NewBagItemTag']) if r and r.get('NewBagItemTag') is not None else 8

def item_exists(item_id):
    return item_id in by_id('item', 'Item')

def exp_books():
    """经验书 [{id, exp}]（tag==19，exp=RelateID）。"""
    out = []
    for r in rows('item', 'Item'):
        if r.get('NewBagItemTag') == 19 and r.get('RelateID'):
            out.append({'id': int(r['ID']), 'exp': int(r['RelateID'])})
    return sorted(out, key=lambda x: x['exp'])

# ---------- 角色 ----------
def characters():
    return by_id('character', 'Character')

def character_ids():
    return sorted(characters().keys())

def char_config(cid):
    return characters().get(cid)

def char_level_table():
    """角色等级表：[{level, needExp}]。"""
    out = []
    for r in rows('character', 'Level'):
        for li in r.get('LevelInfo', []):
            out.append({'level': int(li['Level']), 'needExp': int(li.get('NeedExp', 0))})
    out.sort(key=lambda x: x['level'])
    return out

def char_level_need_exp(level):
    """从 level 升到 level+1 所需经验。"""
    tbl = char_level_table()
    for r in tbl:
        if r['level'] == level:
            return r['needExp']
    return tbl[-1]['needExp'] if tbl else 0

def char_level_rule(cid):
    """突破规则：[{topLevel, topMaxLevel, needItems:[{id,count}]}]。"""
    c = characters().get(cid)
    if not c:
        return []
    r = by_id('character', 'LevelRule').get(c.get('RuleID'))
    if not r:
        return []
    out = []
    for li in r.get('LevelRuleInfo', []):
        out.append({'topLevel': int(li['TopLevel']), 'topMaxLevel': int(li['TopMaxLevel']),
                    'needItems': [{'id': int(x['NeedItemID']), 'count': int(x['NeedItemCount'])} for x in li.get('RuleNeedItem', [])]})
    return sorted(out, key=lambda x: x['topLevel'])

def char_star_table(cid):
    """升星表：[{star, itemNum}]（碎片消耗=ItemNum）。"""
    c = characters().get(cid)
    if not c:
        return []
    s = by_id('character', 'CharacterStar').get(c.get('StarEffectID'))
    if not s:
        return []
    return sorted([{'star': int(x['Star']), 'itemNum': int(x.get('ItemNum', 0))} for x in s.get('StarInfo', [])], key=lambda x: x['star'])

def char_fragment_item(cid):
    """角色碎片物品 ID（RepeatItemID）。"""
    c = characters().get(cid)
    return int(c['RepeatItemID']) if c and c.get('RepeatItemID') else None

def char_growth(cid, level, key):
    """角色成长属性（GrowthModel.LevelGroupInfo[level-1][key]）。"""
    c = characters().get(cid)
    if not c:
        return 0
    gm = by_id('character', 'GrowthModel').get(c.get('GrowthModelID'))
    if not gm:
        return 0
    li = gm.get('LevelGroupInfo', [])
    idx = min(max(int(level) - 1, 0), len(li) - 1)
    return int(li[idx].get(key, 0)) if idx >= 0 else 0

def char_attack(cid, level):
    return char_growth(cid, level, 'Attack')

def char_maxhp(cid, level):
    return char_growth(cid, level, 'MaxHP')

# ---------- 抽卡 ----------
def gacha_infos():
    return by_id('gacha', 'Info')


def unique_gacha_infos():
    """按 Gacha.Info.TextID 合并复刻池，只保留开放时间最新的一条。

    3000~3016 和 1030xx 是同一组复刻，客户端会显示成重复卡池；
    31 条配置实际只有 19 个不同 TextID。强制开关/时间/爆率仍按保留的
    池 ID 保存，隐藏的旧复刻 ID 不再单独下发。
    """
    chosen = {}
    for gid, cfg in gacha_infos().items():
        key = int(cfg.get('TextID') or gid)
        # 同一 TextID 的复刻里优先保留静态 300x，而不是动态 103xxx：
        # 客户端本地配置对静态 ID 的识别最稳，日期反正已经不参与筛选。
        rank = (1 if int(gid) >= 100000 else 0, int(gid))
        cur = chosen.get(key)
        if cur is None or rank < cur[0]:
            chosen[key] = (rank, int(gid), cfg)
    return {gid: cfg for _rank, gid, cfg in chosen.values()}

def gacha_pool_tiers(gacha_id):
    """抽卡池奖池层：[poolId...]。"""
    p = by_id('gacha', 'Pool').get(gacha_id)
    if not p:
        return []
    return [int(x['FreeGachaPoolID']) for x in p.get('Items', [])]

def reward_pool_items(pool_id):
    """奖池内容：[itemId...]。"""
    p = by_id('gacha', 'RewardPool').get(pool_id)
    if not p:
        return []
    return [int(x['ItemID']) for x in p.get('Items', [])]

# ---------- 商店 ----------
def shop_ids():
    return sorted(by_id('shop', 'Shop').keys())

def shop_grids(shop_id):
    """货架：[{gridId, index, poolId, buyMaxCount, goodsId}]。"""
    g = by_id('shop', 'Grid').get(shop_id)
    if not g:
        return []
    out = []
    for it in g.get('Items', []):
        out.append({'gridId': int(it['GridID']), 'index': int(it.get('Index', 1)),
                    'poolId': int(it.get('ShopPoolID', 0)),
                    'buyMaxCount': int(it.get('BuyMaxCount', -1)),
                    'goodsId': it.get('GoodsID', '')})
    return out

def shop_pool_items(pool_id):
    """货池：[{itemId, itemNum, price, priceItemId, discount, addItemId, addItemNum}]。"""
    p = by_id('shop', 'Pool').get(pool_id)
    if not p:
        return []
    out = []
    for it in p.get('Items', []):
        price = 0; price_item = 0
        cur = it.get('ShopCurrencyItem', [])
        if cur:
            price = int(cur[0].get('Price', 0)); price_item = int(cur[0].get('CurrencyID', cur[0].get('ItemID', 0)))
        out.append({'itemId': int(it['ItemID']), 'itemNum': int(it.get('ItemNum', 1)),
                    'price': price, 'priceItemId': price_item,
                    'discount': int(it.get('Discount', 100)),
                    'addItemId': int(it.get('AddItemID', 0)), 'addItemNum': int(it.get('AddItemNum', 0))})
    return out

# ---------- 生活技能 ----------
def life_recipe(kind, recipe_id):
    """配方。kind: make/cooking/handicraft。{needItemId, needItemCount, results:[(id,num)], prob, getItemId, level}"""
    if kind == 'make':
        r = by_id('make', 'MakeItem').get(recipe_id)
        if not r: return None
        return {'needItemId': int(r.get('NeedItemID', 0)), 'needItemCount': int(r.get('NeedItemCount', 0)),
                'results': [(int(x['ItemID']), int(x['ItemCount'])) for x in r.get('MakeItems', [])],
                'prob': float(r.get('SuccessfulProbability', 1.0)), 'getItemId': int(r.get('GetItemID', 0)),
                'level': int(r.get('MakeLevel', 1))}
    if kind == 'cooking':
        r = by_id('cooking', 'CookFood').get(recipe_id)
        if not r: return None
        return {'needItemId': int(r.get('NeedItemID', 0)), 'needItemCount': int(r.get('NeedItemCount', 0)),
                'results': [(int(x['FoodItemID']), int(x['FoodItemCount'])) for x in r.get('CookFoodItems', [])],
                'prob': float(r.get('SuccessfulProbability', 1.0)), 'getItemId': int(r.get('GetItemID', 0)),
                'level': int(r.get('CookLevel', 1))}
    if kind == 'handicraft':
        r = by_id('handicraft', 'HandicraftItem').get(recipe_id)
        if not r: return None
        return {'needItemId': int(r.get('NeedItemID', 0)), 'needItemCount': int(r.get('NeedItemCount', 0)),
                'results': [(int(x['ItemID']), int(x['ItemCount'])) for x in r.get('HandicraftItems', [])],
                'prob': float(r.get('SuccessfulProbability', 1.0)), 'getItemId': int(r.get('GetItemID', 0)),
                'level': int(r.get('HandicraftLevel', 1))}
    return None

def life_level_up_cost(kind, cur_level):
    """生活技能升级消耗 {itemId, count}。"""
    tname = {'make': 'MakeLevel', 'cooking': 'CookLevel', 'handicraft': 'HandicraftLevel'}[kind]
    tbl = by_id(kind, tname)
    r = tbl.get(cur_level + 1) or tbl.get(cur_level)
    if not r:
        return {'itemId': 101, 'count': 1000}
    return {'itemId': int(r.get('NeedItemID', 101)), 'count': int(r.get('NeedItemCount', 1000))}

# ---------- 能力 ----------
def ability_level_cost(ability_id, cur_level):
    """能力升级 {costItemId, costCount, rewardItemId}。"""
    r = by_id('ability', 'Ability').get(ability_id)
    if not r:
        return None
    for li in r.get('LevelInfo', []):
        if int(li['Level']) == cur_level + 1:
            return {'costItemId': int(li.get('CostItemID', 0)), 'costCount': int(li.get('CostCount', 0)),
                    'rewardItemId': int(li.get('RewardItemID', 0))}
    return None

# ---------- 采集 ----------
_COND2QUESTS = None
_TALK2CONDS = None


def _condition_quests():
    """AchieveConditionID -> [Quest.ID]（Quest.ConditionSetGroupID -> ConditionSetGroup）。"""
    global _COND2QUESTS
    if _COND2QUESTS is None:
        m = {}
        groups = by_id('quest', 'ConditionSetGroup')
        for q in rows('quest', 'Quest'):
            g = groups.get(int(q.get('ConditionSetGroupID') or 0))
            if not g:
                continue
            for s in g.get('QuestConditionSet') or []:
                for cid in s.get('AchieveConditionID') or []:
                    lst = m.setdefault(int(cid), [])
                    if int(q['ID']) not in lst:
                        lst.append(int(q['ID']))
        _COND2QUESTS = m
    return _COND2QUESTS


def quest_of_condition(condition_id):
    qs = _condition_quests().get(int(condition_id))
    return qs[0] if qs else None


def quests_of_condition(condition_id):
    return list(_condition_quests().get(int(condition_id), []))


def condition_count(condition_id):
    """任务条件需要的次数（Achieve.CountParam，缺省 1）。"""
    a = by_id('achieve', 'Achieve').get(int(condition_id)) or {}
    return max(1, int(a.get('CountParam') or 1))


def talk_condition_candidates(talk_id):
    """NpcTalkReq.id -> [(AchieveConditionID, priority)]，priority 越小越可信。

    客户端 1803 的 id 不固定等于 AchieveConditionID：
      * 条件类型 40（QuestAsset / 场景机制对话）：Param[0] 是交互资源 ID，
        实测客户端发 1000211，而条件 ID 是 11000211；
      * 条件类型 37（NPC 对话）：Param[1] 是 Dialog.ID，客户端通常上报 Dialog.ID；
      * 部分旧数据/直接交互会上报条件 ID 本身。
    Param 只在 quest 条件范围内索引，避免命中成就/无关配置。
    调用方仍需结合当前存档的进行中任务消歧（NPC ID 可能被多个任务共用）。
    """
    global _TALK2CONDS
    if _TALK2CONDS is None:
        m = {}
        achieve = by_id('achieve', 'Achieve')
        for cid in _condition_quests():
            m.setdefault(cid, []).append((cid, 0))
            a = achieve.get(cid) or {}
            typ = int(a.get('NewAchieveCondition') or 0)
            params = [int(x) for x in (a.get('Param') or [])]
            if typ == 40 and params:
                m.setdefault(params[0], []).append((cid, 1))
            elif typ == 37:
                if len(params) > 1:
                    m.setdefault(params[1], []).append((cid, 1))
                if params:
                    # NPC ID 常被多个任务共用，作为最低优先级兜底
                    m.setdefault(params[0], []).append((cid, 2))
        _TALK2CONDS = m
    out, seen = [], set()
    for cid, prio in _TALK2CONDS.get(int(talk_id), []):
        if cid not in seen:
            out.append((cid, prio))
            seen.add(cid)
    return out


def gather_reward_by_reward_id(reward_id):
    """GatherItem.Reward 本身就是 GatherReward.ID，直接取奖励条目。"""
    r = by_id('gather', 'GatherReward').get(int(reward_id))
    return list(r.get('GatherRewardGroupInfo') or []) if r else []


def gather_reward(gather_id, index=None):
    """采集奖励 [{itemId, count, index}]。"""
    r = by_id('gather', 'Gather').get(gather_id)
    if not r:
        return []
    rewards = []
    for gitem in r.get('GatherGroupInfo', []):
        gr = by_id('gather', 'GatherReward').get(int(gitem['Reward']))
        if gr:
            for x in gr.get('GatherRewardGroupInfo', []):
                if index is None or int(x['Index']) == index:
                    rewards.append({'itemId': int(x['ItemID']), 'count': int(x['Count']), 'index': int(x['Index'])})
    return rewards

# ---------- 怪物 / 战斗 ----------
def monster_growth(monster_id, level):
    """怪物 {maxhp, attack, hurtCorrection}。"""
    m = by_id('monster', 'MonsterCharacterData').get(monster_id)
    if not m:
        return {'maxhp': 1000, 'attack': 10, 'hurtCorrection': 0.1}
    gmid = m.get('GrowthModelID') or m.get('DungeonGrowthModelID')
    gm = by_id('monster', 'MonsterGrowthModel').get(gmid)
    if not gm:
        return {'maxhp': 1000, 'attack': 10, 'hurtCorrection': 0.1}
    li = gm.get('LevelGroupInfo', [])
    idx = min(max(int(level) - 1, 0), len(li) - 1)
    row = li[idx]
    return {'maxhp': int(row.get('MaxHP', 1000)), 'attack': int(row.get('Attack', 10)),
            'hurtCorrection': float(row.get('HurtCorrection', 93.0))}

def bossrush_seasons():
    return by_id('bossrush', 'BossRushSeason')

def bossrush_stages(season_id):
    s = by_id('bossrush', 'BossRushStage').get(season_id)
    return s.get('BossRushStageGroupInfo', []) if s else []

# ---------- 宝箱 / 奖励池 ----------
def treasure_box_reward_pool(box_id):
    """宝箱 -> RelateID（奖励池）。"""
    r = by_id('treasurebox', 'TreasureBox').get(box_id)
    return int(r['RelateID']) if r and r.get('RelateID') else None

def reward_pool_loot(pool_id, count=1):
    """通用奖励池抽取：[{itemId, min, max}]。"""
    p = by_id('reward', 'RewardPool').get(pool_id)
    if not p:
        return []
    out = []
    for g in p.get('RewardPoolGroup', [])[:count]:
        rip = by_id('reward', 'RewardItemPool').get(int(g['RewardPoolGroupID']))
        if rip:
            for x in rip.get('RewardItemPoolGroup', []):
                out.append({'itemId': int(x['ItemID']), 'min': int(x.get('ItemMinCount', 1)), 'max': int(x.get('ItemMaxCount', 1))})
    return out

# ---------- 场景 ----------
def scene_ids():
    return sorted(by_id('scene', 'Scene').keys())

BATTLE_SCENES = frozenset({1, 2, 3, 4, 5, 6})   # SceneBattle001/002/003 各变体
HOME_SCENE = 9999


def scene_exists(scene_id):
    return scene_id in by_id('scene', 'Scene')


def scene_is_battle(scene_id):
    """战斗场景（Assets/Scenes/SceneBattle00x/...）。

    这些场景必须由玩法流程 additive 加载环境包才完整，单独当主场景载入会
    出现 56 条 `The referenced script (Unknown) on this Behaviour is missing!`
    与紫色平面（PlayMaker 脚本 PPtr 解析不到），所以不能作为登录持久场景。
    """
    return int(scene_id) in BATTLE_SCENES


def safe_main_scene(scene_id):
    """登录持久场景白名单校验：战斗场景回落到 Home(9999)。"""
    sid = int(scene_id)
    return HOME_SCENE if scene_is_battle(sid) else sid

def scene_flags(scene_id):
    """场景旗标列表（flag.json Flag 行按 SceneID 分组）。"""
    out = []
    for r in rows('flag', 'Flag'):
        if int(r.get('SceneID', -1)) == scene_id:
            out.append(int(r['ID']))
    return sorted(out)

def scene_areas(scene_id):
    """场景区域列表（scene.AreaID -> area.AreaData.ID -> AreaDataGroup[].AreaID）。"""
    sc = by_id('scene', 'Scene').get(scene_id)
    if not sc:
        return []
    aid = sc.get('AreaID')
    if aid is None:
        return []
    ad = by_id('area', 'AreaData').get(int(aid))
    if not ad:
        return []
    return sorted(int(g.get('AreaID')) for g in ad.get('AreaDataGroup', []))


# ---------- 任务（场景解锁门禁 = 任务完成状态） ----------
def quest_rows():
    return rows('quest', 'Quest')

def quest_by_id():
    return by_id('quest', 'Quest')

def quest_condition_group():
    return by_id('quest', 'ConditionSetGroup')

def quest_first_condition(qid):
    """任务第一条件ID（ConditionSetGroupID -> 第一条 QuestConditionSet.AchieveConditionID[0]）。"""
    q = quest_by_id().get(int(qid))
    if not q:
        return None
    grp = quest_condition_group().get(int(q.get('ConditionSetGroupID', 0)) or 0)
    if not grp:
        return None
    for cs in grp.get('QuestConditionSet', []):
        ids = cs.get('AchieveConditionID') or []
        if ids:
            return int(ids[0])
    return None


def quest_condition_ids(qid):
    """任务全部条件ID（按 ConditionSetGroup 顺序去重）。"""
    q = quest_by_id().get(int(qid))
    if not q:
        return []
    grp = quest_condition_group().get(int(q.get('ConditionSetGroupID', 0)) or 0)
    if not grp:
        return []
    out = []
    for cs in grp.get('QuestConditionSet', []):
        for cid in cs.get('AchieveConditionID') or []:
            try:
                cid = int(cid)
            except (TypeError, ValueError):
                continue
            if cid not in out:
                out.append(cid)
    return out

def scene_unlock_quest_ids():
    """全部场景 Para1 引用的任务ID（NewSceneUnlockType 4/5）。"""
    out = set()
    qmap = quest_by_id()
    for r in rows('scene', 'Scene'):
        p1 = r.get('Para1')
        if p1 and int(p1) in qmap and int(r.get('NewSceneUnlockType', 0)) in (4, 5):
            out.add(int(p1))
    return sorted(out)

def main_quest_ids():
    """主线任务ID（NewType==1）。"""
    return sorted(int(r['ID']) for r in quest_rows() if int(r.get('NewType', 0)) == 1)

def quest_detail_ids():
    """要下发为 Finished 的任务集合：场景解锁任务 + 全部主线。"""
    return sorted(set(scene_unlock_quest_ids()) | set(main_quest_ids()))

# ---------- 武器 / 防具 / 挂画 / 收集（原生装备数据） ----------
def weapon_rows():
    return rows('weapon', 'Weapon')

def weapon_by_property():
    """{WeaponPropertyID: Weapon.ID}。"""
    return {int(r['WeaponPropertyID']): int(r['ID']) for r in weapon_rows() if r.get('WeaponPropertyID')}

def _weapon_prop_group(property_id, level=20):
    r = by_id('weapon', 'WeaponProperty').get(property_id)
    if not r:
        return None
    groups = r.get('WeaponPropertyGroupInfo') or []
    for g in groups:
        if int(g.get('MinLevel', 0)) <= level <= int(g.get('MaxLevel', 10 ** 9)):
            return g
    return groups[0] if groups else None

def weapon_attack(property_id, level=20):
    g = _weapon_prop_group(property_id, level)
    if g is None:
        return 100
    return int(round((float(g.get('MinAttack', 0)) + float(g.get('MaxAttack', 0))) / 2))

def weapon_damage_balance(property_id, level=20):
    g = _weapon_prop_group(property_id, level)
    return int(float(g.get('MinDamageBalance', 1))) if g else 1

def weapon_critical_ratio(property_id, level=20):
    g = _weapon_prop_group(property_id, level)
    return int(round(float(g.get('MinCriticalRatio', 0)) * 10000)) if g else 0

def armor_rows():
    return rows('armor', 'Armor')

def armor_top_ids(system):
    """系统内两件最高档防具（主槽 2s1xxxx, 副槽 2s2xxxx），按 SuitIndex 取最高。"""
    def top(prefix):
        rs = [r for r in armor_rows()
              if int(r.get('NewWeaponSystemType') or 0) == system and str(r['ID']).startswith(prefix)]
        return int(max(rs, key=lambda r: (int(r.get('SuitIndex') or 0), int(r['ID'])))['ID']) if rs else None
    return top('2%d1' % system), top('2%d2' % system)

def poster_rows():
    return rows('poster', 'Poster')

def char_poster_ids(cid):
    c = characters().get(cid)
    if not c:
        return []
    return [int(x) for x in (c.get('PosterIDs') or [])][:3]

def collection_first_ids():
    """{NewCollectionType: RelateID}（每种类型取第一件，原生 1016 收集数据）。"""
    out = {}
    for r in rows('collectionitem', 'CollectionItem'):
        ct = int(r.get('NewCollectionType') or 0)
        if ct and ct not in out:
            out[ct] = int(r.get('RelateID') or r.get('ID'))
    return out


# ---------------- 装备强化 / 分解 配置查询 ----------------
def armor_prop_group(property_id, level=1):
    """ArmorProperty 的等级段（含 StrengthenID / DisassembleID）。"""
    r = by_id('armor', 'ArmorProperty').get(int(property_id or 0))
    if not r:
        return None
    groups = r.get('ArmorPropertyGroupInfo') or []
    for g in groups:
        if int(g.get('MinLevel', 0)) <= level <= int(g.get('MaxLevel', 10 ** 9)):
            return g
    return groups[0] if groups else None


def weapon_strengthen_group(weapon_id):
    """武器强化组：WeaponStrengthen.ID = Weapon.RollSpellGroupID * 100（实测 101001 → 10100100）。"""
    r = by_id('weapon', 'Weapon').get(int(weapon_id or 0)) or {}
    gid = int(r.get('RollSpellGroupID') or 0) * 100
    return by_id('weapon', 'WeaponStrengthen').get(gid) or {}


def armor_strengthen_group(armor_id, level=1):
    row = by_id('armor', 'Armor').get(int(armor_id or 0)) or {}
    g = armor_prop_group(row.get('ArmorPropertyID'), level)
    sid = int((g or {}).get('StrengthenID') or 0)
    return by_id('armor', 'ArmorStrengthen').get(sid) or {}


def weapon_disassemble_items(weapon_id, level=20):
    row = by_id('weapon', 'Weapon').get(int(weapon_id or 0)) or {}
    g = _weapon_prop_group(int(row.get('WeaponPropertyID') or 0), level)
    did = int((g or {}).get('DisassembleID') or 0)
    r = by_id('weapon', 'WeaponDisassemble').get(did) or {}
    return r.get('WeaponDisassembleItem') or []


def armor_disassemble_items(armor_id, level=1):
    row = by_id('armor', 'Armor').get(int(armor_id or 0)) or {}
    g = armor_prop_group(row.get('ArmorPropertyID'), level)
    did = int((g or {}).get('DisassembleID') or 0)
    r = by_id('armor', 'ArmorDisassemble').get(did) or {}
    return r.get('ArmorDisassembleItem') or []

# ---------------- 祈愿树（BlessingTree） ----------------
def _dt(s):
    """'2026-11-01 00:00:00' -> epoch 秒（本地时区）。"""
    import datetime
    return datetime.datetime.strptime(str(s), '%Y-%m-%d %H:%M:%S').timestamp()


def blessing_tree_rows():
    return rows('blessingtree', 'BlessingTree')


def blessing_trees_at(now=None):
    """当前时间窗内开启的祈愿树 defId 列表。

    实测与客户端 BlessingTreeSystem.CheckDate() 结果一致（2026-11-27 为
    [10012, 20004, 50015]），服务端据此决定下发哪几棵树。
    """
    now = time.time() if now is None else now
    out = []
    for r in blessing_tree_rows():
        try:
            if _dt(r['OpeningTime']) <= now <= _dt(r['ClosingTime']):
                out.append(int(r['ID']))
        except Exception:
            continue
    return sorted(out)


def blessing_tree_info_id(def_id):
    """BlessingTree.ID -> BlessingTreeInfoID。"""
    r = by_id('blessingtree', 'BlessingTree').get(int(def_id or 0)) or {}
    return int(r.get('BlessingTreeInfoID') or def_id or 0)


def blessing_tree_info(info_id):
    """节点表 [{BoxID, RelateBoxID, ItemID(=125), ItemCount, RewardItemID, RewardItemCount}]。"""
    r = by_id('blessingtree', 'BlessingTreeInfo').get(int(info_id or 0)) or {}
    return r.get('BlessingTreeInfoGroupInfo') or []

# ---------- 商店（shop.json: Info/Grid/Pool/Increasing/Shop/Recommendation） ----------
def shop_info_by_id(shop_id):
    """商店页配置 Info.ID -> {UIIndex, TextID, IconID, GridID, ItemIDs, NewShopType}。"""
    return by_id('shop', 'Info').get(int(shop_id or 0)) or {}


def shop_tabs():
    """按 UIIndex 排序的商店页列表（只有带 UIIndex 的才是可见 tab）。"""
    out = [r for r in rows('shop', 'Info') if r.get('UIIndex')]
    return sorted(out, key=lambda r: r.get('UIIndex') or 0)


def shop_grid_items(shop_id):
    """商店页 -> 格子列表 [{GridID, Index, ShopPoolID, BuyMaxCount, NewShopRefreshType, RefreshTime, GoodsID}]。

    实测官方抓包（c2s_1675_ShopInfoReq shopId=400 -> s2c_1676）：
    grids[].gridId 就是这里的 GridID，grids[].poolId 是 ShopPoolID，poolIndex=1。
    """
    cfg = shop_info_by_id(shop_id)
    gid = int(cfg.get('GridID') or shop_id or 0)
    g = by_id('shop', 'Grid').get(gid) or {}
    return g.get('Items') or []


def shop_pool(pool_id):
    """奖池 -> [{ItemID, ItemNum, Index, Discount, ShowDiscount, ShopCurrencyItem:[{CurrencyID,Price}]}]。"""
    p = by_id('shop', 'Pool').get(int(pool_id or 0)) or {}
    return p.get('Items') or []


def shop_pool_item(pool_id, pool_index=1):
    """按 Index 取奖池内的一个商品（缺省取第一个）。"""
    items = shop_pool(pool_id)
    for it in items:
        if int(it.get('Index') or 1) == int(pool_index or 1):
            return it
    return items[0] if items else {}


def shop_currency_price(pool_item):
    """返回 (是否可用免费货币, [(CurrencyID, Price)])。"""
    out = []
    for c in (pool_item.get('ShopCurrencyItem') or []):
        try:
            out.append((int(c.get('CurrencyID') or 0), int(c.get('Price') or 0)))
        except Exception:
            continue
    return out



# ---------- 玩家等级 / 世界等级 / 头像 / 全球配置 ----------
def player_level_rows():
    return rows('level', 'PlayerLevel')


def player_level_row(level):
    """玩家等级行：{ID, NeedExp, MonsterLevel, RewardID, PlayerVitality, PlayerEnergy}。"""
    return by_id('level', 'PlayerLevel').get(int(level))


def player_level_max():
    g = global_config('Player_Level_Max')
    if g:
        try:
            return int(g[0])
        except (TypeError, ValueError):
            pass
    rs = player_level_rows()
    return max([r.get('ID', 1) for r in rs]) if rs else 50


def world_level_rows():
    """WorldLevel 配置行（只保留带 Level 的可选等级）。

    ID1 是占位行（只有 TextID/MonsterLevel，没有 Level），客户端不会把它
    显示成可选世界等级；ID2..ID6 的 Level 才是 1..5。
    """
    return [r for r in rows('level', 'WorldLevel') if r.get('Level') is not None]


def world_level_row(level):
    """按显示等级（客户端 1525/1527 里发的 world_level，1..5）取配置行。"""
    try:
        level = int(level)
    except (TypeError, ValueError):
        return None
    for r in rows('level', 'WorldLevel'):
        try:
            if int(r.get('Level')) == level:
                return r
        except (TypeError, ValueError):
            continue
    return None


def world_level_max():
    rs = world_level_rows()
    return max([int(r.get('Level') or 0) for r in rs]) if rs else 1


def head_rows():
    return rows('head', 'Head')


def head_ids(only_show=False):
    out = []
    for r in head_rows():
        if only_show and not r.get('IsShow', True):
            continue
        hid = r.get('HeadID') or r.get('ID')
        if hid:
            out.append(int(hid))
    return out


def global_config(key, default=None):
    """globalconfig.json → Config 表按 Key 取 Values（字符串列表）。"""
    for r in rows('globalconfig', 'Config'):
        if r.get('Key') == key:
            return r.get('Values') or []
    return default


def global_config_int(key, default=0):
    v = global_config(key)
    if not v:
        return default
    try:
        return int(float(v[0]))
    except (TypeError, ValueError):
        return default

# ---------------- 手册 Manual（manual.json: Manual / ManualDungeon / ManualShowReward） ----------------
def manual_rows():
    return rows('manual', 'Manual')


def manual_dungeon_rows():
    return rows('manual', 'ManualDungeon')


def manual_flag_map():
    """flagId -> {'reward_id': RewardID, 'unlock_reward_id': UnLockRewardID, 'scene_id': TransferSceneID, 'dungeon': bool}

    手册里的每个展示点都对应一个 flagId（Manual.ManualItems[].FlagID 是野外手册点，
    ManualDungeon.ManualDungeonItems[].FlagID 是副本手册点）。
    """
    out = {}
    for r in manual_rows():
        for it in (r.get('ManualItems') or []):
            fid = int(it.get('FlagID') or 0)
            if fid:
                out[fid] = {'reward_id': int(it.get('RewardID') or 0),
                            'unlock_reward_id': int(it.get('UnLockRewardID') or 0),
                            'scene_id': int(it.get('TransferSceneID') or 0),
                            'dungeon': False}
    for r in manual_dungeon_rows():
        for it in (r.get('ManualDungeonItems') or []):
            fid = int(it.get('FlagID') or 0)
            if fid and fid not in out:
                out[fid] = {'reward_id': 0,
                            'unlock_reward_id': int(it.get('UnLockRewardID') or 0),
                            'scene_id': int(it.get('TransferSceneID') or 0),
                            'dungeon': True}
    return out


def manual_flags():
    """全部手册 flagId（升序）。"""
    return sorted(manual_flag_map().keys())


# ---------------- 映像图鉴 PosterIllustration（poster.json） ----------------
def poster_illustration_rows():
    return rows('poster', 'PosterIllustration')


def poster_illustration_ids():
    return sorted(int(r['ID']) for r in poster_illustration_rows() if r.get('ID'))


def poster_illustration_exists(pid):
    return int(pid or 0) in set(poster_illustration_ids())


# ---------------- 成就组 AchieveQuest（achievequest.json） ----------------
def achieve_quest_rows():
    return rows('achievequest', 'AchieveQuest')


def achieve_quest_group_rows():
    return rows('achievequest', 'AchieveQuestGroup')


def achieve_group_of(group_id):
    """groupId 兼容两种语义：AchieveQuest.ID（10000）或 AchieveQuestGroup.ID（60010000）。

    返回 {'group_id': AchieveQuestGroup.ID, 'quest_id': AchieveQuest.ID,
          'achieve_ids': [AchieveConditionID...], 'reward_id': RewardID} 或 None。
    """
    gid = int(group_id or 0)
    quest = None
    for r in achieve_quest_rows():
        if int(r.get('ID') or 0) == gid:
            quest = r
            break
    group_row = None
    if quest is not None:
        want = int(quest.get('AchieveGroupID') or 0)
        for r in achieve_quest_group_rows():
            if int(r.get('ID') or 0) == want:
                group_row = r
                break
    else:
        for r in achieve_quest_group_rows():
            if int(r.get('ID') or 0) == gid:
                group_row = r
                quest = next((q for q in achieve_quest_rows()
                              if int(q.get('AchieveGroupID') or 0) == gid), None)
                break
    if group_row is None:
        return None
    infos = group_row.get('AchieveQuestGroupInfo') or []
    return {'group_id': int(group_row.get('ID') or 0),
            'quest_id': int((quest or {}).get('ID') or 0),
            'achieve_ids': [int(i.get('AchieveConditionID') or 0) for i in infos],
            'reward_id': int((quest or {}).get('RewardID') or 0),
            'infos': infos}


def achieve_groups():
    """全部成就组（11 个），元素同 achieve_group_of 的返回。"""
    out = []
    for r in achieve_quest_rows():
        g = achieve_group_of(int(r.get('ID') or 0))
        if g:
            out.append(g)
    return out




# ---------------- 生活技能 Life（cooking / fishing / make / handicraft） ----------------
LIFE_CFG = {
    1: ('cooking', 'CookLevel', 'CookSpell'),
    2: ('fishing', 'FishingLevel', 'FishingSpell'),
    3: ('make', 'MakeLevel', 'MakeSpell'),
    4: ('handicraft', 'HandicraftLevel', 'HandicraftSpell'),
}
LIFE_TYPE_NAMES = {0: 'NONE', 1: 'Cooking', 2: 'Fishing', 3: 'Making', 4: 'Handicraft', 5: 'Sewing', 6: 'Gathering'}


def life_level_rows(life_type):
    """生活技能等级表（CookLevel / FishingLevel / MakeLevel / HandicraftLevel）。"""
    cfg = LIFE_CFG.get(int(life_type or 0))
    if not cfg:
        return []
    return rows(cfg[0], cfg[1])


def life_level_row(life_type, level):
    for r in life_level_rows(life_type):
        if int(r.get('ID') or 0) == int(level):
            return r
    return None


def life_level_max(life_type):
    rs = life_level_rows(life_type)
    return max([int(r.get('ID') or 0) for r in rs]) if rs else 1


def life_level_achieve_ids(life_type):
    """等级表里的 LifeLevelQuest（键名形如 CookLevelQuest）收集 AchieveConditionID。"""
    out = []
    for r in life_level_rows(life_type):
        for k, v in r.items():
            if k.endswith('LevelQuest') and isinstance(v, list):
                for it in v:
                    aid = int(it.get('AchieveConditionID') or 0)
                    if aid and aid not in out:
                        out.append(aid)
    return out


def life_spell_ids(life_type):
    """生活技能（CookSpell / FishingSpell / MakeSpell / HandicraftSpell）的 ID 列表。"""
    cfg = LIFE_CFG.get(int(life_type or 0))
    if not cfg:
        return []
    return sorted(int(r['ID']) for r in rows(cfg[0], cfg[2]) if r.get('ID'))


def life_spell_row(life_type, spell_id):
    cfg = LIFE_CFG.get(int(life_type or 0))
    if not cfg:
        return None
    return by_id(cfg[0], cfg[2]).get(int(spell_id or 0))


def life_spell_level_items(life_type, spell_id):
    """技能等级段 [{Level, IconID, NeedCookLevel, NeedTime, NeedCurrencyID, NeedCurrencyCount}]。"""
    r = life_spell_row(life_type, spell_id) or {}
    for k, v in r.items():
        if k.endswith('SpellItems') and isinstance(v, list):
            return v
    return []


def achieve_id_to_group(achieve_id):
    """AchieveConditionID -> group 描述（用于单条成就领奖）。"""
    aid = int(achieve_id or 0)
    for g in achieve_groups():
        if aid in g['achieve_ids']:
            return g
    return None

# ---------- 探索（挂机探索，explore.json） ----------
def explore_area_rows():
    """ExploreArea 全部 5 行（10101/10102/10201/10202/10301）。"""
    return list(rows('explore', 'ExploreArea'))

def explore_area_by_id():
    return by_id('explore', 'ExploreArea')

def explore_reward_items(area_id):
    """区域奖励 [(itemId, count)]，count 缺省 1。"""
    r = explore_area_by_id().get(int(area_id))
    if not r:
        return []
    out = []
    for it in r.get('ExploreAreaItem') or []:
        out.append((int(it['RewarItemID']), int(it.get('RewarItemCount', 1))))
    return out

def explore_quick_cost(area_id):
    """快速完成消耗 [(itemId, count)]。"""
    r = explore_area_by_id().get(int(area_id))
    if not r:
        return []
    qi = r.get('QuickNeedItem')
    if qi is None:
        return []
    return [(int(qi), int(r.get('QuickNeedItemCount', 1)))]

# ---------------- 能力徽章 AbilityBadge（achieve.json: NewFunctionOfAchievement=9 / 501xxxxx） ----------------
def ability_badge_achieves():
    """{achieveId: countParam}：能力徽章成就（50100000..50199999 且 NewFunctionOfAchievement=9）。"""
    out = {}
    for r in rows('achieve', 'Achieve'):
        aid = int(r.get('ID') or 0)
        if 50100000 <= aid < 50200000 and r.get('NewFunctionOfAchievement') == 9:
            out[aid] = int(r.get('CountParam') or 1)
    return out


# ---------------- 考古图鉴 ArchaeologyAchieve（archaeologyachieve.json） ----------------
def archaeology_achieve_groups():
    """[{type: EArchaeologyType, items: [{id, reward_id}]}]

    配置 NewArchaeologyType 与 EArchaeologyType 数值一致（官方 s2c_4524 已核对：
    150000101=TreasureMap(1)、150000401=Utensil(2)、150000301=Furniture(3)、
    150000201=Shovel(4)、1500005xx 无类型=Book(0)）。
    """
    groups = []
    for r in rows('archaeologyachieve', 'ArchaeologyAchieve'):
        items = [{'id': int(i['AchieveID']), 'reward_id': int(i.get('RewardID') or 0)}
                 for i in (r.get('Items') or []) if i.get('AchieveID')]
        if not items:
            continue
        groups.append({'type': int(r.get('NewArchaeologyType') or 0), 'items': items})
    return groups


def archaeology_achieve_map():
    """{achieveId: rewardId}。"""
    out = {}
    for g in archaeology_achieve_groups():
        for it in g['items']:
            out[it['id']] = it['reward_id']
    return out
