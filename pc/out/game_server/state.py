# -*- coding: utf-8 -*-
"""《开放空间》本地服务端 —— 玩家存档（每 uid 一个 JSON）

存档字段：name/player_id/level/exp/head/phone_background/scene_id/channel_label/pos/rot
items{itemId:num} / characters{cid:{level,exp,star,maxLevel,skills{id:lv},equips,appearance}}
team[3] / unlock_functions[] / scene_progress{sceneId:process} / gacha{gid:{times,guarantee}}
gacha_records[] / shop_buys{shopId:{gridId:times}} / life_skills{kind:level} / abilities{id:level}
battles{bid:{...}} / bossrush{season:{stage,...}} / dead_chars[] / mails[] / energy_buy_num /
player_level/player_exp / supply_next / fishing_times / daily_flags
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
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(1, (_R + r'/out/server_skel'))

import stage_unlock

BASE = (_R + r'')
PLAYER_DIR = os.path.join(BASE, 'out', 'game_server', 'data', 'players')
PROFILE_PATH = os.path.join(BASE, 'profile', '玩家档案.json')

LOCAL_PLAYER_ID = 4332045
FALLBACK_NAME = '本地玩家'


def player_id_for_uid(uid):
    """联机要求每个账号有唯一 player_id（ScenePlayer.player_id）。

    真服抓包里的 4332045 只属于原账号；其他账号如果也用它，同场景会被
    客户端当成同一个人（互相覆盖/看不到）。数字 QuickSDK uid 直接当 id，
    非数字测试 uid 用 CRC32 映射到 8 位。
    """
    s = str(uid or '').strip()
    try:
        n = int(s)
        if 0 < n < (1 << 63):
            return n
    except Exception:
        pass
    import zlib
    return 20000000 + (zlib.crc32(s.encode('utf-8')) % 80000000)


def _profile():
    """玩家档案（自定义初始数据）。"""
    try:
        with open(PROFILE_PATH, 'r', encoding='utf-8-sig') as f:
            return json.load(f)
    except Exception:
        return {}


def default_state(uid=None):
    """新玩家初始状态（资源给得比较大方，方便单机游玩）。

    面板「新 UID 空背包」开启时 items 为空；初始角色、默认装备和默认外观
    仍然保留，否则教程/场景无法正常渲染和战斗。
    """
    p = _profile()
    empty_bag = bool(stage_unlock.get('empty_starter_bag'))
    if empty_bag:
        items = {}
    else:
        bn = p.get('backpack_num', {}) or {}
        items = {int(k): int(v) for k, v in bn.items() if v}
        for k, v in {101: 1000000, 102: 500000, 103: 50000, 104: 200, 170: 500, 171: 500, 172: 500,
                     180: 500, 181: 500, 182: 500, 301: 500, 190: 200, 191: 100, 192: 50,
                     124: 1000000, 125: 100000,
                     110: 500, 107: 5000,
                     # 商店货币：108 菱石 / 111 星尘 / 112 星砂 / 114 玩偶服兑换券 / 119 ROTA 点数
                     108: 1000000, 111: 500000, 112: 500000, 114: 50000, 119: 50000}.items():
            if k not in items:
                items[k] = v
        for k in (700, 711, 712, 713, 714, 715, 716):
            items.setdefault(k, 1)
        items = {str(k): v for k, v in items.items()}
    team = p.get('team', {}) or {}
    if isinstance(team, list):
        t = [int(x) for x in team[:3]]
        while len(t) < 3:
            t.append(101001)
    else:
        t = [int(team.get('char1', 101001)), int(team.get('char2', 102001)), int(team.get('char3', 201001))]
    cl = p.get('char_level', {}) or {}
    starter = p.get('starter_chars') if isinstance(p.get('starter_chars'), list) else None
    return {
        'name': p.get('player_name') or FALLBACK_NAME,
        'player_id': player_id_for_uid(uid) if uid else LOCAL_PLAYER_ID,
        # 新档标记：登录时跳过“阶段性解锁”的场景/剧情/功能预完成，
        # 从新手教程开始。只在建号时按面板「新 UID 从教程开始」取值；
        # 之后即使全局开关变化，也不会追溯改变这个账号的玩法。
        'fresh_start': bool(stage_unlock.get('fresh_new_players')),
        # 空背包标记：建号时按面板「新 UID 空背包」取值。写进存档后
        # _migrate 不再补发货币/道具，避免下次登录又被“救济”填满。
        'empty_bag': empty_bag,
        'player_level': 1, 'player_exp': 0,
        'head': 9004, 'phone_background': 8000, 'sign': '本地服务端玩家',
        'scene_id': 9999, 'channel_label': 514,
        'pos': None, 'rot': None,
        'items': items,
        'characters': _seed_characters(cl, starter, t),
        'team': t,
        'unlock_functions': None,
        'scene_progress': {},
        'gacha': {},
        'gacha_records': [],
        'shop_buys': {},
        'life_skills': {'make': 1, 'cooking': 1, 'handicraft': 1, 'sewing': 1},
        'abilities': {},
        'battles': {},
        'bossrush': {},
        'dead_chars': [],
        'mails': [],
        'energy_buy_num': 0,
        'supply_next': 0,
        # 新手图文引导（引导图片_*）由客户端首次触发时通过 1213 查询，空值=还没看过。
        # BeginnerGuideKey 不再预填“1001,1002,1003;”（那会把三套新手引导当成已完成）。
        'archive': {'BlessingTreeTutotal': '1'},
        'create_time': int(time.time()),
    }


def _seed_characters(cl, starter=None, team=None):
    """初始角色入档。

    档案给了 starter_chars 就只发这几名（抽卡才有意义）；没给则保持历史行为
    全 36 角色入档（本地测试/老存档兼容）。队伍成员永远包含在内。
    """
    import profile_engine as _PE
    if starter:
        ids = []
        for x in list(starter) + list(team or []):
            try:
                x = int(x)
            except Exception:
                continue
            if x and x not in ids:
                ids.append(x)
    else:
        ids = [int(x) for x in _PE.all_char_ids()]
    characters = {}
    for cid in ids:
        characters[str(cid)] = {
            'level': int(cl.get(str(cid), cl.get(cid, 1)) or 1),
            'exp': 0, 'star': 1, 'maxLevel': 20,
            'skills': {}, 'equips': {}, 'appearance': None,
        }
    return characters

class PlayerState:
    """线程安全：单事件循环内使用，无需锁。"""

    def __init__(self, uid, load=True):
        self.uid = str(uid)
        self.path = os.path.join(PLAYER_DIR, self.uid + '.json')
        self.d = None
        self.dirty = False
        self.created_new = False
        self.load_error = ''
        if load:
            self.load()

    def load(self):
        existed = os.path.exists(self.path)
        if existed:
            try:
                with open(self.path, 'r', encoding='utf-8') as f:
                    d = json.load(f)
                if not isinstance(d, dict):
                    raise ValueError('save root is not a JSON object')
                self.d = d
                self._sanitize()
                self._migrate()
                return
            except Exception as e:
                # 读档/迁移失败时先把原文件隔离，再以全新初始档继续登录。
                # 绝不能像旧版那样直接用默认档覆盖——那会把玩家的真实进度
                # （或一次可修复的损坏档）永久丢掉。
                self.load_error = repr(e)
                self.d = None
                bad = self.path + '.corrupt-%d' % int(time.time())
                try:
                    os.replace(self.path, bad)
                except Exception as e2:
                    self.load_error += '; quarantine failed: %r' % (e2,)
                    raise
        # 文件不存在 → 全新初始档。fresh_start 会写进存档，后续登录不会
        # 突然套用老账号的全开预设。
        self.created_new = not existed
        self.d = default_state(self.uid)
        self.dirty = True
        self.save()

    def _sanitize(self):
        """读档纠正：主场景不允许停在战斗场景（1..6），否则登录必崩（紫色平面 +
        56 条 PlayMaker 脚本缺失）。回到 Home 9999 并清掉出生点。"""
        d = self.d or {}
        try:
            sid = int(d.get('scene_id') or 9999)
        except Exception:
            sid = 9999
        if sid in (1, 2, 3, 4, 5, 6):
            d['scene_id'] = 9999
            d['pos'] = None
            d['rot'] = None
            self.dirty = True
            self.save()

    def _migrate(self):
        """老存档补新货币：124 = 任务兑换货币（IQuestSystem.Currency）、
        125 = 祈愿树货币（IExcelSystem.BlessingTreeCurrency）。缺了会让祈愿树面板
        取不到 TheDailyTaskCount/货币图标而 NRE。"""
        # 联机：旧版本所有新账号都写死 4332045（真服抓包里的 player_id），
        # 多开时会互相覆盖。除档案里登记的本人 uid 外，一律迁移成账号唯一 id。
        try:
            pid = int(self.d.get('player_id') or 0)
        except Exception:
            pid = 0
        prof_uid = str(_profile().get('sdk_uid') or '')
        if pid == LOCAL_PLAYER_ID and (not prof_uid or str(self.uid) != prof_uid):
            new_pid = player_id_for_uid(self.uid)
            if new_pid != pid:
                self.d['player_id'] = new_pid
                self.dirty = True
        items = self.d.setdefault('items', {})
        if not self.d.get('empty_bag'):
            # 老存档补新货币；空背包新档保持 0，不能被迁移逻辑重新填满。
            for k, v in (('124', 1000000), ('125', 100000),
                         ('108', 1000000), ('111', 500000), ('112', 500000),
                         ('114', 50000), ('119', 50000),
                         ('110', 500), ('107', 5000)):
                if str(k) not in items:
                    items[str(k)] = v
                    self.dirty = True
        # 个人资料 / 等级 相关默认值（profile handler 会读写）
        for k, v in (('sex', 1), ('phone_case', 0), ('hide_value', 0),
                     ('world_level', 1), ('is_hide_birthday', False),
                     ('level_rewards', []), ('unlocked_world_levels', [1]),
                     ('tutorials', {}), ('vitality_buy_num', 0)):
            if k not in self.d:
                self.d[k] = v
                self.dirty = True
        arc = self.d.setdefault('archive', {})
        if 'BlessingTreeTutotal' not in arc:
            arc['BlessingTreeTutotal'] = '1'
            self.dirty = True
        # 一次性迁移：旧存档曾被默认写成 “新手引导全完成”，且所有 引导图片_* 都被
        # 服务端回成 “已显示” 落档。清掉这些标记，让新手引导重新触发一次；
        # 之后客户端继续用 SetArchiveInfo 正常记录已看过的引导，不再重复清理。
        if not self.d.get('guide_restore_v1'):
            for k in [k for k in arc if str(k).startswith('引导图片_')]:
                del arc[k]
                self.dirty = True
            if str(arc.get('BeginnerGuideKey') or '') == '1001,1002,1003;':
                del arc['BeginnerGuideKey']
                self.dirty = True
            self.d['guide_restore_v1'] = True
            self.dirty = True
        # 任务状态对齐：quest_detail 是真实进度（1803 对话 / 1725 领奖更新它），
        # quests[qid] 只是 1723 接取记录。旧版本只更新前者，会出现
        # quest_detail=Finish 而 quests[qid]=InProgress；_quest_msg 读取后者，
        # 重登/重接时会把已结束任务又发成 InProgress。
        try:
            def _sn(s):
                try:
                    return int(s)
                except (TypeError, ValueError):
                    return {'QuestStatus_Locked': 0, 'QuestStatus_InProgress': 1,
                            'QuestStatus_Completed': 2, 'QuestStatus_Finish': 3}.get(str(s), 1)
            qs = self.d.setdefault('quests', {})
            for q in (self.d.get('quest_detail') or {}).get('quests') or []:
                qid = int(q.get('questId') or 0)
                if not qid:
                    continue
                qstatus = _sn(q.get('status'))
                if q.get('rewarded') and qstatus == 2:
                    # 旧版本领奖后写的是 Completed(2)；领过奖应回到 Finish(3)
                    q['status'] = 'QuestStatus_Finish'
                    qstatus = 3
                    for c in q.get('conditions') or []:
                        c['status'] = 'QuestStatus_Finish'
                    self.dirty = True
                rec = qs.get(str(qid))
                if rec is None:
                    continue
                try:
                    old = int(rec.get('status'))
                except (TypeError, ValueError):
                    old = _sn(rec.get('status'))
                if qstatus in (2, 3) and old != qstatus:
                    rec['status'] = qstatus
                    self.dirty = True
        except Exception:
            pass
        if self.dirty:
            self.save()

    def archive_get(self, key):
        """服务端档案（BeginnerGuideKey / BlessingTreeTutotal 等）。未知键回空串。"""
        return str(self.d.setdefault('archive', {}).get(key, ''))

    def archive_set(self, key, value):
        arc = self.d.setdefault('archive', {})
        arc[str(key)] = str(value)
        self.dirty = True
        self.save()

    def save(self):
        os.makedirs(PLAYER_DIR, exist_ok=True)
        tmp = self.path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(self.d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)
        self.dirty = False

    def mark(self):
        self.dirty = True

    # ---------- 物品 ----------
    def item_count(self, item_id):
        return int(self.d['items'].get(str(item_id), 0))

    def grant(self, item_id, num):
        if num <= 0:
            return False
        k = str(item_id)
        self.d['items'][k] = self.item_count(item_id) + int(num)
        self.mark()
        return True

    def spend(self, item_id, num):
        if self.item_count(item_id) < num:
            return False
        k = str(item_id)
        self.d['items'][k] -= int(num)
        if self.d['items'][k] <= 0:
            del self.d['items'][k]
        self.mark()
        return True

    def items_snapshot(self):
        return {int(k): v for k, v in self.d['items'].items() if v > 0}

    # ---------- 角色 ----------
    def char(self, cid):
        return self.d['characters'].get(str(cid))

    def add_char(self, cid, level=1):
        k = str(cid)
        if k in self.d['characters']:
            return None
        self.d['characters'][k] = {'level': level, 'exp': 0, 'star': 1, 'maxLevel': 20,
                                     'skills': {}, 'equips': {}, 'appearance': None}
        self.mark()
        return self.d['characters'][k]

    def char_level(self, cid):
        c = self.char(cid)
        return c['level'] if c else 0

    def set_char_attr(self, cid, key, val):
        c = self.char(cid)
        if c is not None:
            c[key] = val
            self.mark()

    def set_skill(self, cid, skill_id, lv):
        c = self.char(cid)
        if c is not None:
            c['skills'][str(skill_id)] = int(lv)
            self.mark()

    def skill_lv(self, cid, skill_id):
        c = self.char(cid)
        return int(c['skills'].get(str(skill_id), 1)) if c else 1

    # ---------- 玩家等级 ----------
    def add_player_exp(self, exp):
        """玩家经验：升 1 级 = 1000*level。返回升了几级。"""
        self.d['player_exp'] += int(exp)
        ups = 0
        while self.d['player_exp'] >= 1000 * self.d['player_level']:
            self.d['player_exp'] -= 1000 * self.d['player_level']
            self.d['player_level'] += 1
            ups += 1
        self.mark()
        return ups
