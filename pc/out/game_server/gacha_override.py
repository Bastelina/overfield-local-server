# -*- coding: utf-8 -*-
"""卡池手动覆盖（控制面板用）。

普通状态由 Gacha.Info 的 OpeningTime/ClosingTime 决定；
房主可以在面板里给每个池单独设置：
  open   -> 无视时间，强制下发
  close  -> 即使开了「全部卡池」也不下发
  times  -> 单独的开始/结束时间（覆盖配置表；留空表示不限制）
  rates  -> 单独爆率（不设则用全局默认爆率）

保存在 out/game_server/data/gacha_override.json，重启服务端后仍生效。
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import threading

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     'data', 'gacha_override.json')
_LOCK = threading.RLock()

DEFAULT_RATES = {
    'sr_foot': 92.2,       # SR 映像
    'ssr_foot': 0.8,       # SSR 映像
    'sr_char': 6.0,        # SR 角色
    'ssr_char': 1.0,       # SSR 角色合计
    'featured_share': 50.0 # 限定池里，SSR 角色中当期限定占的百分比
}
_RATE_KEYS = tuple(DEFAULT_RATES.keys())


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


def _clean_rate(v, default=0.0):
    try:
        f = float(v)
    except Exception:
        f = float(default)
    if f < 0:
        f = 0.0
    if f > 100:
        f = 100.0
    return round(f, 3)


def _clean_rates(d, base=None):
    out = dict(base or DEFAULT_RATES)
    for k in _RATE_KEYS:
        if isinstance(d, dict) and k in d:
            out[k] = _clean_rate(d[k], out.get(k, 0))
    return out


def load():
    with _LOCK:
        try:
            with open(_PATH, 'r', encoding='utf-8') as f:
                d = json.load(f)
        except Exception:
            d = {}
        times = {}
        for k, v in (d.get('times') or {}).items():
            try:
                gid = int(k)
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
                times[str(gid)] = {'opening': opening, 'closing': closing}
        rates = {}
        raw_rates = d.get('rates') or {}
        if isinstance(raw_rates.get('default'), dict):
            rates['default'] = _clean_rates(raw_rates['default'])
        for k, v in raw_rates.items():
            if str(k) == 'default':
                continue
            try:
                gid = int(k)
            except Exception:
                continue
            if isinstance(v, dict):
                rates[str(gid)] = _clean_rates(v)
        return {'open': _clean_ids(d.get('open')),
                'close': _clean_ids(d.get('close')),
                'times': times, 'rates': rates}


def save(d):
    d = d or {}
    out = {
        'open': _clean_ids(d.get('open')),
        'close': _clean_ids(d.get('close')),
        'times': {},
        'rates': {},
    }
    out['open'] = [x for x in out['open'] if x not in out['close']]
    for k, v in (d.get('times') or {}).items():
        try:
            gid = int(k)
            opening = _clean_time((v or {}).get('opening'))
            closing = _clean_time((v or {}).get('closing'))
        except Exception:
            continue
        if opening or closing:
            out['times'][str(gid)] = {'opening': opening, 'closing': closing}
    raw_rates = d.get('rates') or {}
    if isinstance(raw_rates.get('default'), dict):
        out['rates']['default'] = _clean_rates(raw_rates['default'])
    for k, v in raw_rates.items():
        if str(k) == 'default':
            continue
        try:
            gid = int(k)
        except Exception:
            continue
        if isinstance(v, dict):
            out['rates'][str(gid)] = _clean_rates(v)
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
            d = {'open': [], 'close': [], 'times': {}, 'rates': {}}
        reset_ids = set(_clean_ids(reset_ids))
        if reset_ids:
            d['open'] = [x for x in d['open'] if x not in reset_ids]
            d['close'] = [x for x in d['close'] if x not in reset_ids]
            for gid in reset_ids:
                d['times'].pop(str(gid), None)
        for x in _clean_ids(open_ids):
            d['close'] = [y for y in d['close'] if y != x]
            if x not in d['open']:
                d['open'].append(x)
        for x in _clean_ids(close_ids):
            d['open'] = [y for y in d['open'] if y != x]
            if x not in d['close']:
                d['close'].append(x)
        return save(d)


def set_time(gid, opening, closing):
    """设置单池时间；opening/closing 都为空时删除自定义时间。"""
    gid = int(gid)
    opening = _clean_time(opening)
    closing = _clean_time(closing)
    with _LOCK:
        d = load()
        if opening or closing:
            d['times'][str(gid)] = {'opening': opening, 'closing': closing}
        else:
            d['times'].pop(str(gid), None)
        return save(d)


def get_time(gid):
    """返回 {'opening','closing'} 或 None。"""
    d = load()
    return d['times'].get(str(int(gid)))


def get_rates(gid=None):
    """取某池的有效爆率；gid=None 取全局默认。"""
    d = load()
    base = dict(DEFAULT_RATES)
    base.update(d['rates'].get('default') or {})
    if gid is not None:
        base.update(d['rates'].get(str(int(gid))) or {})
    return base


def has_custom_rates(gid):
    d = load()
    return str(int(gid)) in d['rates']


def set_rates(gid, values):
    """设置全局或单池爆率；gid 为 None/'default' 表示全局。"""
    with _LOCK:
        d = load()
        if gid is None or str(gid) == 'default':
            d['rates']['default'] = _clean_rates(values)
        else:
            d['rates'][str(int(gid))] = _clean_rates(values)
        return save(d)


def reset_rates(gid=None):
    with _LOCK:
        d = load()
        if gid is None or str(gid) == 'default':
            d['rates'].pop('default', None)
        else:
            d['rates'].pop(str(int(gid)), None)
        return save(d)


def state(gid):
    gid = int(gid)
    d = load()
    if gid in d['close']:
        return 'close'
    if gid in d['open']:
        return 'open'
    return ''


def effective(gid, natural_live):
    """返回 (是否会下发, 强制状态)。natural_live 已包含 GS_GACHA_ALL 的影响。"""
    forced = state(gid)
    if forced == 'close':
        return False, 'close'
    if forced == 'open':
        return True, 'open'
    return bool(natural_live), ''
