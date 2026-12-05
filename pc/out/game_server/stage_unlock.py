# -*- coding: utf-8 -*-
"""阶段性解锁 / 新手引导开关（控制面板用）。

默认值 = 本服一直以来的「全内容可玩」配置：
  * 新 UID 默认从教程开始（fresh_new_players=True）：不预领剧情奖励、
    不预解锁探索/手册/时装/世界等级/限定卡池；但保留功能入口、场景门禁
    和新手抽卡任务，避免教程被 UI 锁死。
  * 新 UID 默认空背包（empty_starter_bag=True）：不发放初始货币、
    消耗品、材料和功能钥匙，只保留初始角色、默认装备和默认外观。
  * 1006 下发全部 67 个功能解锁（PlayerUnlock）
  * 1006 预完成场景解锁任务 + 新手抽卡任务 100013
  * 1006 预领章节 10000 剧情奖励
  * 1016 下发全部区域/旗标
  * 1861 手册标记全解锁
  * 时装首次读取时全解锁
  * 1444 卡池默认全部下发
  * 登录活动通知默认下发 Activity.json 里的全部活动
  * 1524 世界等级全解锁，并把等级/副本达成条件标为已完成
  * 新手图文引导开启（引导图片_* 空值=客户端弹一次）
  * 祈愿树 9 页教学静音（BlessingTreeTutotal='1'）

房主可以在 19999 面板「引导 / 解锁」页逐项关闭，恢复“按进度解锁”的观感。
设置保存在 out/game_server/data/stage_unlock.json，重启服务端后仍生效。
需要重新登录（1006/1016）或重新打开对应界面（1444/1861）后生效。
"""
from __future__ import annotations

import json
import os
import threading

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     'data', 'stage_unlock.json')
_LOCK = threading.RLock()

DEFAULTS = {
    # 新账号
    'fresh_new_players': True,         # 新 UID 从教程开始；False=新 UID 也套用下面的全开设置
    'empty_starter_bag': True,         # 新 UID 空背包：不发放初始货币/道具/钥匙（角色和默认装备保留）
    # 新手引导
    'guide_images': True,              # 引导图片_* 一次性图文引导；False=一律回“已显示”
    'blessing_tree_tutorial': False,   # 祈愿树 9 页教学；True=放行（默认静音）
    # 登录数据里的阶段性解锁
    'all_functions': True,             # 1006 unlockFunctions 全量
    'scene_unlock_quests': True,       # 1006 预完成场景解锁任务
    'gacha_quest_100013': True,        # 1006 预完成新手抽卡任务 100013
    'chapter_stories': True,           # 1006 预领章节 10000 剧情奖励
    'all_areas_flags': True,           # 1016 区域/旗标全解锁
    'world_levels_all': True,          # 1524 世界等级全解锁 + 达成条件全完成
    # 其它界面
    'all_manual_flags': True,          # 1861 手册全解锁
    'all_fashions': True,              # 时装首次读取时全解锁
    'gacha_all_pools': True,           # 1444 卡池默认全部下发
    'all_activities': True,            # 登录活动通知默认下发全部活动
}

_KEYS = tuple(DEFAULTS.keys())

# 新 UID 的“从教程开始”只压制会显示成“默认存档进度”的预设。
# 注意保留 all_functions / scene_unlock_quests / gacha_quest_100013：
#   * 功能全锁会让抽卡等入口被 IsUnlockFunction 挡住，新手引导无法继续；
#   * 场景解锁任务里有若干隐藏门禁（9001/200xxx），预完成它们不影响剧情进度，
#     反而保证新号不会困在初始场景；
#   * 100013 是 Gacha_QuestUnlock，客户端状态 <2 时抽卡功能整个不初始化。
# 剧情/主线类任务会在 roster.fill_quest_detail 里单独过滤，不会显示成已完成。
FRESH_SUPPRESSED = frozenset({
    'chapter_stories',
    'all_areas_flags',
    'world_levels_all',
    'all_manual_flags',
    'all_fashions',
    'gacha_all_pools',
})


def _state_dict(state):
    if state is None:
        return {}
    if isinstance(state, dict):
        return state
    return getattr(state, 'd', None) or {}


def _as_bool(v, default=False):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    s = str(v).strip().lower()
    if s in ('1', 'true', 'on', 'yes', '开', '开启', '启用'):
        return True
    if s in ('0', 'false', 'off', 'no', '关', '关闭', '停用'):
        return False
    return bool(default)


def load():
    """读取设置；缺省/损坏的文件回落到 DEFAULTS（不抛异常）。"""
    with _LOCK:
        try:
            with open(_PATH, 'r', encoding='utf-8') as f:
                raw = json.load(f)
        except Exception:
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        out = dict(DEFAULTS)
        for k in _KEYS:
            if k in raw:
                out[k] = _as_bool(raw[k], DEFAULTS[k])
        return out


def get(key):
    return load().get(key, DEFAULTS.get(key, False))


def effective(key, state=None):
    """取某个开关对指定玩家的有效值。

    优先级：存档 per-player 覆盖 > 新 UID 的“从教程开始”预设 > 全局面板设置。
    stage_override 是预留的手动逐玩家覆盖（存档里写了才生效）。
    存档体检的「坚持开 / 按最早进度对齐」不写这里，而是写 story_mode，
    由 roster.fill_quest_detail 单独处理——它要同时改领奖集合和任务列表。
    """
    d = _state_dict(state)
    ov = d.get('stage_override')
    if isinstance(ov, dict) and key in ov:
        return _as_bool(ov[key], DEFAULTS.get(key, False))
    if key in FRESH_SUPPRESSED and d.get('fresh_start'):
        return False
    return get(key)


def update(items):
    """批量写入；只接受 DEFAULTS 里已有的键。返回写入后的完整设置。"""
    with _LOCK:
        cur = load()
        for k, v in (items or {}).items():
            if k in DEFAULTS:
                cur[k] = _as_bool(v, cur[k])
        os.makedirs(os.path.dirname(_PATH), exist_ok=True)
        tmp = _PATH + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(cur, f, ensure_ascii=False, indent=1, sort_keys=True)
        os.replace(tmp, _PATH)
        return cur


def gacha_all_enabled(state=None):
    """卡池全开：显式环境变量 GS_GACHA_ALL 优先，其次面板设置 / 玩家覆盖。"""
    env = os.environ.get('GS_GACHA_ALL')
    if env is not None:
        return str(env).strip().lower() not in ('0', 'false', 'off', 'no')
    return effective('gacha_all_pools', state)


def activity_all_enabled(state=None):
    """活动全开：显式环境变量 GS_ACTIVITY_ALL 优先，其次面板设置 / 玩家覆盖。"""
    env = os.environ.get('GS_ACTIVITY_ALL')
    if env is not None:
        return str(env).strip().lower() not in ('0', 'false', 'off', 'no')
    return effective('all_activities', state)
