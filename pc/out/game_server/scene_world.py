# -*- coding: utf-8 -*-
"""场景内的共享动态物体（目前是篝火）。

和 scene_hub 一样按 (scene_id, channel_label) 分组，进程内存态；重新进场景
时由 roster.build_1016 写进 SceneData.campFires，所以切图/重登不会消失。
"""
import time

CAMPFIRES = {}
MOONSPOTS = {}
_NEXT = [1000]
_MOON_NEXT = [700000]


def room_of_state(st):
    try:
        return (int(st.d.get('scene_id') or 9999),
                int(st.d.get('channel_label') or 514))
    except Exception:
        return (9999, 514)


def _next_id():
    _NEXT[0] += 1
    return _NEXT[0]


def list_state(st):
    return list(CAMPFIRES.get(room_of_state(st), ()))


def place(st, pos, rot, action_id, pid):
    key = room_of_state(st)
    cf = {
        'id': _next_id(),
        'pos': (float(getattr(pos, 'x', 0) or 0),
                float(getattr(pos, 'y', 0) or 0),
                float(getattr(pos, 'z', 0) or 0)),
        'rot': (float(getattr(rot, 'x', 0) or 0),
                float(getattr(rot, 'y', 0) or 0),
                float(getattr(rot, 'z', 0) or 0)),
        'playerId': int(pid or 0),
        'placeTime': int(time.time() * 1000),
        'actionId': int(action_id or 0),
    }
    CAMPFIRES.setdefault(key, []).append(cf)
    return cf


def remove(st, campfire_id, pid=0):
    key = room_of_state(st)
    xs = CAMPFIRES.get(key) or []
    for i, cf in enumerate(xs):
        if int(cf.get('id') or 0) != int(campfire_id or 0):
            continue
        if pid and int(cf.get('playerId') or 0) != int(pid):
            return False
        xs.pop(i)
        if not xs:
            CAMPFIRES.pop(key, None)
        return True
    return False


def fill_campfire(m, cf):
    p = cf.get('pos') or (0.0, 0.0, 0.0)
    r = cf.get('rot') or (0.0, 0.0, 0.0)
    # Vector3 的 x/y/z 是 int32（客户端按定比缩放解码），这里原样回传整型
    m.pos.x, m.pos.y, m.pos.z = int(round(p[0])), int(round(p[1])), int(round(p[2]))
    m.rot.x, m.rot.y, m.rot.z = int(round(r[0])), int(round(r[1])), int(round(r[2]))
    m.id = int(cf.get('id') or 0)
    m.playerId = int(cf.get('playerId') or 0)
    m.placeTime = int(cf.get('placeTime') or 0)
    m.actionId = int(cf.get('actionId') or 0)


# ---------------- 月亮摆件 ----------------
def _next_moon_id():
    _MOON_NEXT[0] += 1
    return _MOON_NEXT[0]


def list_moonspots(st):
    return list(MOONSPOTS.get(room_of_state(st), ()))


def place_moonspot(st, table_id, pos, rot, pid):
    spot = {
        'id': int(table_id or 0),
        'instance_id': _next_moon_id(),
        'pos': (int(round(float(getattr(pos, 'x', 0) or 0))),
                int(round(float(getattr(pos, 'y', 0) or 0))),
                int(round(float(getattr(pos, 'z', 0) or 0)))),
        'rot': (int(round(float(getattr(rot, 'x', 0) or 0))),
                int(round(float(getattr(rot, 'y', 0) or 0))),
                int(round(float(getattr(rot, 'z', 0) or 0)))),
        'create_time': int(time.time() * 1000),
        'playerId': int(pid or 0),
    }
    MOONSPOTS.setdefault(room_of_state(st), []).append(spot)
    return spot


def _find_moonspot(st, instance_id, pid=0):
    xs = MOONSPOTS.get(room_of_state(st)) or []
    for i, spot in enumerate(xs):
        if int(spot.get('instance_id') or 0) != int(instance_id or 0):
            continue
        if pid and int(spot.get('playerId') or 0) != int(pid):
            return xs, i, None
        return xs, i, spot
    return xs, -1, None


def remove_moonspot(st, instance_id, pid=0):
    xs, i, spot = _find_moonspot(st, instance_id, pid)
    if spot is None:
        return False
    xs.pop(i)
    if not xs:
        MOONSPOTS.pop(room_of_state(st), None)
    return True


def move_moonspot(st, instance_id, pos, rot, pid=0):
    xs, i, spot = _find_moonspot(st, instance_id, pid)
    if spot is None:
        return None
    spot['pos'] = (int(round(float(getattr(pos, 'x', 0) or 0))),
                   int(round(float(getattr(pos, 'y', 0) or 0))),
                   int(round(float(getattr(pos, 'z', 0) or 0))))
    spot['rot'] = (int(round(float(getattr(rot, 'x', 0) or 0))),
                   int(round(float(getattr(rot, 'y', 0) or 0))),
                   int(round(float(getattr(rot, 'z', 0) or 0))))
    return spot


def fill_moonspot(m, spot):
    p = spot.get('pos') or (0, 0, 0)
    r = spot.get('rot') or (0, 0, 0)
    m.id = int(spot.get('id') or 0)
    m.instance_id = int(spot.get('instance_id') or 0)
    m.pos.x, m.pos.y, m.pos.z = int(p[0]), int(p[1]), int(p[2])
    m.rot.x, m.rot.y, m.rot.z = int(r[0]), int(r[1]), int(r[2])
    m.create_time = int(spot.get('create_time') or 0)
