# -*- coding: utf-8 -*-
"""主城节日主题：按玩家偏移客户端登录时间。

客户端的所有“现在”都来自 PlayerLoginRsp.server_time_ms + 心跳校准
（见 DateTimeUtils/TimeTool）。因此只改登录响应下发的 server_time_ms，
就能让该账号的客户端整体落到某个 SceneTheme 时间窗口里，从而加载对应
主城舞台；服务器真实时间、其他账号都不受影响。

注意：客户端所有日期判断会一起偏移（每日重置、活动倒计时等），所以这是
GM 调试开关，默认关闭。
"""
from __future__ import annotations

import datetime as _dt
import os
import time

import configs

FIELD_OFFSET = 'login_time_offset_ms'
FIELD_TARGET = 'login_time_target_ms'
FIELD_LABEL = 'login_time_label'
FIELD_THEME_ID = 'login_time_theme_id'

_CST = _dt.timezone(_dt.timedelta(hours=8))

# SceneTheme 的目录名 -> 面板可读分组名
_GROUP_LABELS = {
    '默认舞台': '默认',
    '圣诞节': '圣诞',
    '樱花季': '樱花季',
    '火锅': '火锅',
    '摩天轮': '摩天轮',
    '蛋糕': '蛋糕',
    '乐队招募': '乐队招募',
    '半周年庆': '半周年庆',
    '新年': '春节',
    '万圣节': '万圣节',
}

# 目标时间允许范围：2000-01-01 ～ 2100-01-01（UTC+8）
_MIN_MS = int(_dt.datetime(2000, 1, 1, tzinfo=_CST).timestamp() * 1000)
_MAX_MS = int(_dt.datetime(2100, 1, 1, tzinfo=_CST).timestamp() * 1000)


def _d(state):
    """兼容 PlayerState 与测试用 dict。"""
    if state is None:
        return {}
    if isinstance(state, dict):
        return state
    return getattr(state, 'd', None) or {}


def _now_ms():
    return int(time.time() * 1000)


def offset_ms(state):
    try:
        return int(_d(state).get(FIELD_OFFSET) or 0)
    except (TypeError, ValueError):
        return 0


def server_time_ms(state):
    """该玩家登录响应应下发的 server_time_ms（真实时间 + 偏移）。"""
    return _now_ms() + offset_ms(state)


def status(state):
    d = _d(state)
    off = offset_ms(state)
    now = _now_ms()
    try:
        target = int(d.get(FIELD_TARGET) or 0)
    except (TypeError, ValueError):
        target = 0
    try:
        theme_id = int(d.get(FIELD_THEME_ID) or 0)
    except (TypeError, ValueError):
        theme_id = 0
    return {
        'active': bool(off),
        'offset_ms': off,
        'virtual_now_ms': now + off,
        'target_ms': target,
        'label': str(d.get(FIELD_LABEL) or ''),
        'theme_id': theme_id,
    }


def set_target(state, target_ms, label='', theme_id=0):
    """把该玩家客户端时钟定到 target_ms 附近的同一时区壁钟时间。"""
    d = _d(state)
    target_ms = int(target_ms)
    if not (_MIN_MS <= target_ms <= _MAX_MS):
        raise ValueError('target time out of range')
    d[FIELD_OFFSET] = target_ms - _now_ms()
    d[FIELD_TARGET] = target_ms
    d[FIELD_LABEL] = str(label or '')[:160]
    d[FIELD_THEME_ID] = int(theme_id or 0)
    return status(state)


def clear(state):
    d = _d(state)
    for k in (FIELD_OFFSET, FIELD_TARGET, FIELD_LABEL, FIELD_THEME_ID):
        d.pop(k, None)
    return status(state)


def _clean_variant(raw_group, filename):
    base = os.path.splitext(filename)[0].strip()
    base = base.strip('-').strip()
    if base.startswith(raw_group):
        base = base[len(raw_group):]
    base = base.strip('-_ ')
    if base.startswith('舞台'):
        base = base[2:].strip('-_ ')
    return base


def presets():
    """SceneTheme 里所有带起止时间的窗口，取中点作为目标时间。

    中点保证客户端判断时命中该窗口；配置里的窗口互不重叠。
    """
    out = []
    for r in configs.rows('scene', 'SceneTheme'):
        op = str(r.get('OpeningTime') or '').strip()
        cl = str(r.get('ClosingTime') or '').strip()
        if not op or not cl:
            continue
        try:
            o = _dt.datetime.strptime(op, '%Y-%m-%d %H:%M:%S')
            c = _dt.datetime.strptime(cl, '%Y-%m-%d %H:%M:%S')
        except ValueError:
            continue
        if c <= o:
            continue
        mid = o + (c - o) / 2
        target = mid.replace(tzinfo=_CST)

        path = str(r.get('AssetPath') or '').replace('\\', '/')
        parts = [p for p in path.split('/') if p]
        raw_group = parts[-2] if len(parts) >= 2 else '节日'
        group = _GROUP_LABELS.get(raw_group, raw_group)
        variant = _clean_variant(raw_group, parts[-1] if parts else '')

        out.append({
            'id': int(r.get('ID') or 0),
            'group': group,
            'variant': variant,
            'opening': op,
            'closing': cl,
            'target_ms': int(target.timestamp() * 1000),
        })
    out.sort(key=lambda x: (x['opening'], x['id']))
    return out
