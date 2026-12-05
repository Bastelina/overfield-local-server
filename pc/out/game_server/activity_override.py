# -*- coding: utf-8 -*-
"""单个活动的强制开关 / 自定义时间（控制面板用）。

活动默认由 Activity.json 的 OpeningTime/ClosingTime 决定；面板「活动全开」
打开时（默认）不再按配置日期筛选。房主仍可以针对单个活动设置：

  open   -> 无视时间，强制下发（1982 + 对应类型数据通知）
  close  -> 即使开了「活动全开」也不下发
  times  -> 单独的开始/结束时间（覆盖配置表；留空表示不限制）

活动 ID 统一使用 Activity.json 的 ID 列（不是 ActivityID 配置引用列）。
数据保存在 out/game_server/data/activity_override.json，重启服务端后仍生效。
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import threading

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     'data', 'activity_override.json')
_LOCK = threading.RLock()


def _clean_ids(ids):
    out = []
    for x in ids or []:
        try:
            v = int(x)
        except Exception:
            continue
        if v > 0 and v not in out:
            out.append(v)
    return out


def _clean_time(v):
    """统一成 YYYY-MM-DD HH:MM:SS；空串表示不限制。"""
    s = str(v or '').strip().replace('T', ' ')
    if not s:
        return ''
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M'):
        try:
            return _dt.datetime.strptime(s, fmt).strftime('%Y-%m-%d %H:%M:%S')
        except ValueError:
            pass
    raise ValueError('时间格式应为 YYYY-MM-DD HH:MM:SS')


def load():
    with _LOCK:
        try:
            with open(_PATH, 'r', encoding='utf-8') as f:
                d = json.load(f)
        except Exception:
            d = {}
        if not isinstance(d, dict):
            d = {}
        times = {}
        for k, v in (d.get('times') or {}).items():
            try:
                aid = int(k)
            except Exception:
                continue
            if not isinstance(v, dict):
                continue
            try:
                opening = _clean_time(v.get('opening'))
                closing = _clean_time(v.get('closing'))
            except ValueError:
                continue
            if opening or closing:
                times[str(aid)] = {'opening': opening, 'closing': closing}
        return {'open': _clean_ids(d.get('open')),
                'close': _clean_ids(d.get('close')),
                'times': times}


def save(d):
    d = d or {}
    out = {'open': _clean_ids(d.get('open')),
           'close': _clean_ids(d.get('close')),
           'times': {}}
    # 同一个活动不能同时强制开 / 强制关，关闭优先
    out['open'] = [x for x in out['open'] if x not in out['close']]
    for k, v in (d.get('times') or {}).items():
        try:
            aid = int(k)
            opening = _clean_time((v or {}).get('opening'))
            closing = _clean_time((v or {}).get('closing'))
        except Exception:
            continue
        if opening or closing:
            out['times'][str(aid)] = {'opening': opening, 'closing': closing}
    with _LOCK:
        os.makedirs(os.path.dirname(_PATH), exist_ok=True)
        tmp = _PATH + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _PATH)
    return out


def update(open_ids=None, close_ids=None, reset_ids=None, reset_all=False):
    with _LOCK:
        d = load()
        if reset_all:
            d = {'open': [], 'close': [], 'times': {}}
        reset_ids = set(_clean_ids(reset_ids))
        if reset_ids:
            d['open'] = [x for x in d['open'] if x not in reset_ids]
            d['close'] = [x for x in d['close'] if x not in reset_ids]
            for aid in reset_ids:
                d['times'].pop(str(aid), None)
        for x in _clean_ids(open_ids):
            d['close'] = [y for y in d['close'] if y != x]
            if x not in d['open']:
                d['open'].append(x)
        for x in _clean_ids(close_ids):
            d['open'] = [y for y in d['open'] if y != x]
            if x not in d['close']:
                d['close'].append(x)
        return save(d)


def set_time(aid, opening, closing):
    """设置单活动时间；opening/closing 都为空时删除自定义时间。"""
    aid = int(aid)
    opening = _clean_time(opening)
    closing = _clean_time(closing)
    with _LOCK:
        d = load()
        if opening or closing:
            d['times'][str(aid)] = {'opening': opening, 'closing': closing}
        else:
            d['times'].pop(str(aid), None)
        return save(d)


def get_time(aid):
    """返回 {'opening','closing'} 或 None。"""
    return load()['times'].get(str(int(aid)))


def state(aid):
    aid = int(aid)
    d = load()
    if aid in d['close']:
        return 'close'
    if aid in d['open']:
        return 'open'
    return ''


def effective(aid, natural_live):
    """返回 (是否下发, 强制状态)。natural_live 已包含「活动全开」的影响。"""
    forced = state(aid)
    if forced == 'close':
        return False, 'close'
    if forced == 'open':
        return True, 'open'
    return bool(natural_live), ''
