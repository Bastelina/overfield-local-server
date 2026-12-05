# -*- coding: utf-8 -*-
"""《开放空间》本地服务端 v1
- TCP 网关 127.0.0.1:11001（与客户端真实网关协议一致）
- 控制面板 HTTP 127.0.0.1:19999（状态/发物品/重置存档）
由 OverField启动器.exe / WebUI 启动（或直接运行 python server.py）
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
import asyncio, hmac, json, os, random, socket, subprocess, sys, threading, time, traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(1, (_R + r'/out/server_skel'))

import gwnet, state as state_mod, economy, roster, fashions, scene_hub, configs, gacha_override, stage_unlock
import activities, activity_override
import consistency
import time_travel
import handlers as H

BASE = (_R + r'')
LOG_PATH = os.path.join(BASE, 'logs', 'game_server.log')
os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)

# 端口可用环境变量覆盖（离线测试用 GS_TCP_PORT/GS_CTRL_PORT 起临时实例，不占线上 11001）
TCP_HOST = os.environ.get('GS_TCP_HOST') or '127.0.0.1'
# 实际监听地址。手机服务端需要监听 0.0.0.0（客户端连的是 127.0.0.2），
# 但 ROLE 仍按 TCP_HOST 判断为 solo；桌面端不设置此变量时行为不变。
BIND_HOST = os.environ.get('GS_BIND_HOST') or TCP_HOST
TCP_PORT = int(os.environ.get('GS_TCP_PORT') or 11001)
HOST_ENV = os.environ.get('OVERFIELD_HOST_IP', '').strip()
ROLE = ('join' if (HOST_ENV and TCP_HOST in ('127.0.0.1', 'localhost'))
        else 'host' if TCP_HOST not in ('127.0.0.1', 'localhost')
        else 'solo')
BUILD = '2026-12-01'
CTRL_HOST, CTRL_PORT = '127.0.0.1', int(os.environ.get('GS_CTRL_PORT') or 19999)
# 公网轻量模式：只有凭密码注册过的来源 IP 才能连网关；GM 指令默认关闭。
PUBLIC_MODE = os.environ.get('GS_PUBLIC') == '1'
SERVER_PASSWORD = os.environ.get('GS_SERVER_PASSWORD') or ''
REG_PORT = int(os.environ.get('GS_REG_PORT') or 11002)
ALLOW_TTL = int(os.environ.get('GS_ALLOW_TTL') or 604800)
def _norm_ip(ip):
    ip = str(ip or '').strip()
    return ip[7:] if ip.lower().startswith('::ffff:') else ip

def _local_ips():
    ips = {'127.0.0.1', '::1'}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(('8.8.8.8', 80))
            ips.add(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    return ips

ALLOW_IPS = set(_norm_ip(x) for x in (os.environ.get('GS_ALLOW_IPS') or '').split(',') if x.strip())
LOCAL_IPS = _local_ips()   # 房主自己也走局域网 IP 连进来，必须放行本机地址
_PUBLIC_ALLOW = {}
_PUBLIC_LOCK = threading.Lock()
REG_MAX_FAILS = int(os.environ.get('GS_REG_MAX_FAILS') or 8)
REG_FAIL_WINDOW = int(os.environ.get('GS_REG_FAIL_WINDOW') or 60)
_REG_FAIL = {}
_REG_LOCK = threading.Lock()
HOST_MODE = TCP_HOST not in ('127.0.0.1', 'localhost')


def _active_uids():
    return sorted({str(s.uid) for s in list(SESSIONS.values())
                   if getattr(s, 'uid', None) and getattr(s, 'state', None)
                   and getattr(s, 'alive', True)})


def _used_uids():
    """房主上已经在线或已有存档的 UID，自动分配时全部避开。"""
    used = set(_active_uids())
    try:
        pdir = os.path.join(os.path.dirname(state_mod.__file__), 'data', 'players')
        for fn in os.listdir(pdir):
            if fn.endswith('.json') and not fn.startswith(('test', 'probe', 'diagprobe')):
                used.add(fn[:-5])
    except OSError:
        pass
    return used


_ALLOC = {}
_ALLOC_LOCK = threading.Lock()


def _alloc_uid():
    now = time.time()
    with _ALLOC_LOCK:
        used = _used_uids() | {u for u, exp in _ALLOC.items() if exp > now}
        for _ in range(200):
            u = str(random.randint(20000000, 99999999))
            if u not in used:
                _ALLOC[u] = now + 180
                return u
        u = str(random.randint(20000000, 99999999))
        _ALLOC[u] = now + 180
        return u

SESSIONS = {}
scene_hub.set_sessions(SESSIONS)

_AUDIT = {'ts': 0, 'players': {}, 'total': 0}
_AUDIT_LOCK = threading.Lock()


def _run_audit(refresh=False):
    """启动时体检一次；面板也可以按需 refresh。"""
    global _AUDIT
    with _AUDIT_LOCK:
        if not refresh and _AUDIT.get('ts'):
            return dict(_AUDIT)
        try:
            _AUDIT = consistency.audit_all(refresh=refresh)
        except Exception as e:
            _AUDIT = {'ts': int(time.time()), 'players': {}, 'total': 0,
                      'error': repr(e)}
        return dict(_AUDIT)


def _startup_audit():
    try:
        r = _run_audit(refresh=True)
        n = int(r.get('total') or 0)
        if n:
            log('save audit: %d issue(s) in %d player(s); open the control panel to review'
                % (n, len(r.get('players') or {})))
        else:
            log('save audit: no consistency issues')
    except Exception as e:
        log('save audit failed: %r' % (e,))
LOGIN_SEQ0 = {1002, 1004, 1006, 1008, 1010, 2202}
DROP_MIDS = set()   # 1203 现在由 multiplayer handler 处理
AMBIENT_HZ = 10    # 环境帧节奏（复刻回放时代 0.1s 的 1206/1922 喂养，喂饱客户端收包看门狗）
NO_BODY_OK = True    # 未实现 Req 回空 Rsp(status OK)
FRAME_DEBUG = os.environ.get('GS_FRAME_DEBUG') == '1'


def client_ip_allowed(ip):
    if not PUBLIC_MODE:
        return True
    ip = _norm_ip(ip)
    if ip in LOCAL_IPS or ip in ALLOW_IPS:
        return True
    if not SERVER_PASSWORD:
        return False
    now = time.time()
    with _PUBLIC_LOCK:
        exp = _PUBLIC_ALLOW.get(ip, 0)
        if exp > now:
            return True
        if exp:
            _PUBLIC_ALLOW.pop(ip, None)
    return False


def log(msg):
    line = time.strftime('%Y-%m-%d %H:%M:%S ') + msg
    try:
        with open(LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass
    print(line, flush=True)


class Session:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.fr = gwnet.FrameReader()
        self.uid = None
        self.state = None
        self.logged_in = False
        self.peer = None
        self.rx_frames = 0
        self.connected_at = time.time()
        self.sc_seq = 0
        self.alive = True
        self._pending = []
        self._ambient_msgs = None
        self._ambient_task = None
        self.last_pos = None      # 1203 上报的最新坐标（联机广播/1016 用）
        self.last_rot = None
        self.last_rec = None
        self.scene_ready = False  # 1016 已发出后才加入同场景广播，避免登录中途收到 1206
        self.tod_anchor = None    # (monotonic, 游戏小时) —— 最近一次 1016 的 TOD 基准

    def log(self, msg):
        log('[%s] %s' % (self.uid or '?', msg))

    def next_seq(self):
        self.sc_seq += 1
        return self.sc_seq

    def send(self, mid, msg, pkt=0, seq=None):
        if seq is None:
            seq = self.next_seq() if self.logged_in and mid not in LOGIN_SEQ0 else 0
        try:
            data = gwnet.encode_frame(mid, pkt, seq, msg, compress=True)
            self.writer.write(data)
            if FRAME_DEBUG:
                self.log('TX mid=%d len=%d seq=%d' % (mid, len(data), seq))
        except Exception as e:
            self.log('send %d failed: %r' % (mid, e))

    async def push(self, mid, msg):
        self.send(mid, msg, pkt=0)
        await asyncio.sleep(0)

    def capture(self, mid):
        """真服抓包覆盖（data/players/<uid>.capture/<mid>.bin），没有则返回 None。"""
        if self.state is None:
            return None
        p = os.path.join(os.path.dirname(self.state.path), self.uid + '.capture', '%d.bin' % mid)
        try:
            with open(p, 'rb') as f:
                return f.read()
        except OSError:
            return None

    def set_tod_anchor(self, tod_seconds=None):
        """记录最近一次 1016 的 TOD 基准。

        客户端 TimeOfDaySystem.OnInit 把 SceneData.tod_time/3600 当作
        「游戏小时」起始值（0..24），之后按 24/Tod_Diurnal_Cycle 小时/秒推进
        （默认 1800s = 一个游戏日）。服务端算天气预报时必须用同一条时间轴，
        否则面板里的列表会和左侧「当前」时间对不上。
        """
        if tod_seconds is None:
            tod_seconds = roster.TOD_TIME
        try:
            hours = (float(tod_seconds) / 3600.0) % 24.0
        except (TypeError, ValueError):
            hours = (roster.TOD_TIME / 3600.0) % 24.0
        self.tod_anchor = (time.monotonic(), hours)

    def tod_hours(self):
        """当前游戏 TOD（小时，0..24），与客户端 TimeOfDaySystem.TimeLine 对齐。"""
        if self.tod_anchor is None:
            return (roster.TOD_TIME / 3600.0) % 24.0
        t0, h0 = self.tod_anchor
        cycle = configs.global_config_int('Tod_Diurnal_Cycle', 1800)
        if cycle <= 0:
            cycle = 1800
        return (h0 + (time.monotonic() - t0) * 24.0 / cycle) % 24.0

    def send_raw(self, mid, body, pkt=0, seq=None):
        """发送已序列化的 body（用于原样回放真服抓包）。"""
        if seq is None:
            seq = self.next_seq() if self.logged_in and mid not in LOGIN_SEQ0 else 0
        try:
            self.writer.write(gwnet.encode_frame(mid, pkt, seq, body, compress=True))
        except Exception as e:
            self.log('send_raw %d failed: %r' % (mid, e))

    def start_ambient(self):
        """登录后开始周期性下发 1206(空)/1922(空) 环境帧。

        客户端 NetSession.SessionConnectTimeoutCheckerTick 是 IFix 补丁实现、
        无法静态读阈值；回放网关时代靠 0.1s 的 1206/1922 环境帧可稳定在线数小时，
        原生版一度什么都不发，客户端在 13~126s 随机 700002 断线（收包看门狗饿死）。
        """
        if self._ambient_msgs is None or self._ambient_task is not None:
            return
        self._ambient_task = asyncio.ensure_future(self._ambient_loop())

    async def _ambient_loop(self):
        while self.alive:
            await asyncio.sleep(1.0 / AMBIENT_HZ)
            if not self.logged_in:
                continue
            try:
                self.send(1206, self._ambient_msgs[0], pkt=0)
                self.send(1922, self._ambient_msgs[1], pkt=0)
            except Exception as e:
                self.log('ambient fail: %r' % e)

    def flush_pending(self):
        """1006 之后补发登录 burst（官方顺序：1016 场景数据 → 1208 出生点 → 1400 背包）。

        官方抓包顺序为 1006 → 1016 → … → 1208 → … → 1400；客户端
        EnterCurrentSceneOver 协程等待 _SceneDataNotice(1016) 才 FadeOut 并
        OnSceneDataUpdate 渲染场景，漏发 1016 = 永远卡在场景过渡（屏幕空白）。"""
        st = self.state
        for mid, msg in self._pending:
            self.send(mid, msg, pkt=0)
        self._pending = []
        if st:
            # ★1400（背包+装备+时装）必须在 1016/1208 之前：世界角色模型在
            # OnSceneDataUpdate/生成时按 outfitPreset 通过 IFashionSystem 的
            # 拥有列表（来自 1400 的 itemTag=21 + outfit 子消息）解析时装资源，
            # 拥有数据晚到 ⇒ 模型回落基础外观（橙发+白T+红短裤）。
            # 空背包新档不能回放官方 1400 快照：否则原账号的货币/道具会以
            # num=0 的形式出现在背包里，还可能带入原账号的装备/时装。
            # 直接走原生 push_pack（只含存档物品 + 默认装备/外观）。
            cap1400 = None if st.d.get('empty_bag') else self.capture(1400)
            if cap1400:
                # 抓包 1400 是「登录那一刻」的背包快照；直接原样回放会把之后
                # 本地抽卡/任务/采集获得的东西洗掉，也会把已经消耗掉的资源复原。
                # 逐个把 baseItem.num 改成存档里的最新绝对数量（0 = 已用完），
                # 再把抓包里没有的本地新物品补进去。
                try:
                    m1400 = gwnet.decode_message(1400, cap1400)
                    seen = set()
                    for it in m1400.items:
                        mi = it.mainItem
                        if mi.HasField('baseItem'):
                            iid = int(mi.baseItem.itemId or mi.itemId)
                            if iid:
                                mi.baseItem.num = st.item_count(iid)
                                seen.add(iid)
                    added = 0
                    for iid, num in sorted(st.items_snapshot().items()):
                        if iid not in seen:
                            m1400.items.append(economy.make_detail(iid, num))
                            added += 1
                    # 角色默认外观对应的时装必须出现在 1400 的「已拥有」列表里。
                    # 真服抓包只包含原账号 11 个角色的时装；本地新抽角色的默认
                    # hair/clothes 没有对应物品，客户端模型会回落到错误外观。
                    present = {int(it.mainItem.itemId) for it in m1400.items}
                    added_f = 0
                    for cid_s in (st.d.get('characters') or {}):
                        try:
                            cid = int(cid_s)
                        except Exception:
                            continue
                        for fid in fashions.default_ids(cid):
                            if fid not in present:
                                m1400.items.append(fashions.item_detail(fid, st=st))
                                present.add(fid)
                                added_f += 1
                    cap1400 = m1400.SerializeToString()
                    self.log('pack replay from capture, counts synced (%dB, +%d items, +%d fashions)'
                             % (len(cap1400), added, added_f))
                except Exception as e:
                    self.log('capture 1400 sync failed: %r (raw replay)' % e)
                self.send_raw(1400, cap1400, pkt=0)
            else:
                self.send(1400, economy.push_pack(st, with_equips=True, with_fashions=True), pkt=0)
            # 先标记 ready 再算 peers：本函数是同步的，不会和别的会话交错，
            # 这样并发登录时至少有一方能在自己的 1016.players 里看到对方。
            self.scene_ready = True
            peers = scene_hub.peers(self)
            try:
                m1016 = roster.build_1016(st, peers=peers)
            except Exception as e:
                # 某个同伴存档脏数据不能连累自己登录；退回只含自己的 1016
                self.log('build_1016 with peers failed: %r (fallback self only)' % (e,))
                try:
                    m1016 = roster.build_1016(st)
                except Exception as e2:
                    # 自己存档也会让 1016 构造失败：发最小包，至少别黑屏
                    self.log('build_1016(self) failed: %r (fallback minimal)' % (e2,))
                    m1016 = roster.build_1016_minimal(st)
            try:
                self.log('1016 -> scene=%s channel=%s players=%d tod=%s' % (
                    m1016.data.sceneId, m1016.data.channel_label,
                    len(m1016.data.players), m1016.data.tod_time))
            except Exception:
                pass
            self.send(1016, m1016, pkt=0)
            try:
                self.set_tod_anchor(m1016.data.tod_time)
            except Exception:
                self.set_tod_anchor()
            # 1016 只发给自己；其他同场景玩家通过下面的 1208 ENTER 创建自己的实体
            self.send(1208, roster.build_1208(st), pkt=0)
            # 同场景其他人收到“新玩家 ENTER”；自己看别人靠 1016.players
            for p in peers:
                try:
                    p.send(1208, roster.build_1208(st), pkt=0)
                except Exception:
                    pass
            if peers:
                self.log('scene enter broadcast to %d peers' % len(peers))
            # 换装推送 1650 延迟 2.5s（等世界模型建好再刷一次外观）
            asyncio.ensure_future(self._push_fashion_notice())
            asyncio.ensure_future(self._push_captured_notices())
            # 1982/1984 延迟 6s 推送（照片墙 OnClickPage NRE 修复钥匙）：官方行为=
            # 登录后推签到活动数据，客户端 OnSevenDaySignInfo 处理后
            # _DefaultOpenActivityId>0 且解锁活动功能时自动弹开活动面板
            # → UIActivitySystem 首次打开 → ActivityModel 创建 → 照片墙不再 NRE。
            # 延迟是为了避开登录链中途（ActivityModel 未创建时 1984 会被客户端
            # ActivityModel==0 的守卫静默丢弃）。
            asyncio.ensure_future(self._push_activity_notice())
            # ★不要在这里推 2584 BlessTreeNotice：实测（会话 4_40_12 / 4_42_9 /
            # 4_47_55）登录 burst 里推 2584 会让 BlessingTreeSystem.OnBlessTreeNotice
            # → CheckReddot → IPlayerSystem.IsUnlockFunction 提前触发 PlayerSystem.OnInit()
            # 重入，AddEventHandler 抛 NRE → PlayerSystem 半初始化（玩家卡「等级 000 /
            # UID:00000000」+ 随后 OnSceneDataUpdate NRE + 场景不渲染）。
            # 祈愿树数据由客户端 BlessingTreeSystem.Init() → CheckDate()/InitInfo() 从配置
            # 自行算出（实测 CurrentBlessingTreeIDs = [10012, 20004, 50015]），
            # 服务端只需在客户端发 2585 BlessTreeReq 时回 2586 即可。
            m1206 = gwnet.new_message('PlayerSceneSyncDataNotice')
            m1206.status = gwnet.STATUS_OK
            m1922 = gwnet.new_message('SceneInterActionPlayStatusNotice')
            m1922.status = gwnet.STATUS_OK
            self._ambient_msgs = (m1206, m1922)
            self.start_ambient()


    def _notice_path(self, mid):
        if self.state is None:
            return None
        return os.path.join(os.path.dirname(self.state.path), self.uid + '.capture',
                            'notices', '%d.bin' % mid)

    # 活动类通知由 activities.send_all() 按本存档统一构造；抓包里同 ID 的
    # 旧通知（含旧账号的签到/任务位图）一旦回放会覆盖新状态、造成重复卡片。
    CAPTURED_NOTICE_SKIP = frozenset((1982, 1984, 1990, 1994, 2124, 2138,
                                      2251, 2634))

    async def _push_captured_notices(self):
        """登录后 1s 回放真服抓到的商店/任务通知（活动类由 send_all 负责）。"""
        await asyncio.sleep(1.0)
        if not self.logged_in or self.state is None:
            return
        capdir = os.path.dirname(self._notice_path(0))
        if not os.path.isdir(capdir):
            return
        mids = sorted(int(f[:-4]) for f in os.listdir(capdir) if f.endswith('.bin'))
        skipped = [m for m in mids if m in self.CAPTURED_NOTICE_SKIP]
        mids = [m for m in mids if m not in self.CAPTURED_NOTICE_SKIP]
        if skipped:
            self.log('captured activity notices ignored: %s' % skipped)
        for mid in mids:
            try:
                body = open(os.path.join(capdir, '%d.bin' % mid), 'rb').read()
                self.send_raw(mid, body, pkt=0)
            except Exception as e:
                self.log('notice %d replay failed: %r' % (mid, e))
        self.log('captured notices replayed: %d' % len(mids))

    async def _push_fashion_notice(self):
        """登录后 ~2.5s 推 1650 OutfitPresetUpdateNotice：刷新在场角色外观。

        官方在换装/染色后正是用 1650 驱动 PlayerSystem.OnOutfitPresetUpdateNotice
        → UpdateFashion() → MainPlayerEntity.UpdateTeamCharacterFashionProperties。
        登录 burst 里直接推会让 PlayerSystem 重入（同 2584 的坑），故延迟。
        """
        await asyncio.sleep(2.5)
        st = self.state
        if not self.logged_in or not st:
            return
        try:
            m = gwnet.new_message('OutfitPresetUpdateNotice')
            m.status = gwnet.STATUS_OK
            for cid in (st.d.get('team') or [])[:6]:
                m.chars.add().CopyFrom(fashions.character_msg(st, int(cid)))
            self.send(1650, m, pkt=0)
            self.log('fashion notice pushed chars=%d' % len(m.chars))
        except Exception as e:
            self.log('fashion notice failed: %r' % e)

    async def _push_activity_notice(self):
        """登录后延迟下发整套活动数据（1982 + 各类型数据通知）。

        ActivityModel 在登录链中途还没创建，过早推 1984 会被客户端静默丢弃；
        6s 是实测能稳定接到的时点。数据由 activities.py 从配置构造：
        默认「活动全开」，也可关掉按真实日期筛选。
        """
        await asyncio.sleep(6.0)
        if not self.logged_in or self.state is None:
            return
        activities.send_all(self)
    async def dispatch(self, head, body):
        mid = head.msg_id
        if mid in DROP_MIDS:
            return
        if os.environ.get('GS_TRACE') == '1' and mid not in (1007,):
            name = gwnet._msg_meta.get(mid, ('?', None))[0]
            self.log('RX %d %s len=%d' % (mid, name, len(body or b'')))
        handler = H.HANDLERS.get(mid)
        if handler is not None:
            try:
                if body:
                    msg = gwnet.decode_message(mid, body)
                else:
                    name, cls = gwnet._msg_meta.get(mid, (None, None))
                    msg = cls() if cls is not None else None
                await handler(self, head, msg)
            except Exception as e:
                self.log('handler %d ERROR: %r' % (mid, e))
                traceback.print_exc()
                # 兜底：任何 handler 异常都必须回 Rsp，否则客户端会一直等，
                # 表现为“同步数据中/切场景卡住”。能配对就回 status=2。
                try:
                    name = gwnet._msg_meta.get(mid, (None, None))[0]
                    rid, err_rsp = H.ok_rsp(name) if name else (None, None)
                    if rid is not None and err_rsp is not None:
                        err_rsp.status = 2
                        self.send(rid, err_rsp, head.packet_id)
                        self.log('fallback error rsp %d -> %d' % (mid, rid))
                except Exception as e2:
                    self.log('fallback rsp failed: %r' % e2)
            return
        name, cls = gwnet._msg_meta.get(mid, (None, None))
        if name and name.endswith('Req'):
            rid, rsp = H.ok_rsp(name)
            if rid is not None and rsp is not None:
                self.send(rid, rsp, head.packet_id)
                self.log('generic %s -> OK' % name)
        elif name:
            self.log('ignore %s(%d)' % (name, mid))

    async def recv_loop(self):
        try:
            while self.alive:
                data = await self.reader.read(65536)
                if not data:
                    break
                self.fr.feed(data)
                while True:
                    item = self.fr.extract()
                    if item is None:
                        break
                    head, body = item
                    if self.rx_frames == 0:
                        log('connection from %s (first mid=%d)' % (self.peer, head.msg_id))
                    self.rx_frames += 1
                    if FRAME_DEBUG:
                        self.log('RX mid=%d body=%dB' % (head.msg_id, len(body or b'')))
                    await self.dispatch(head, body)
        except (ConnectionResetError, asyncio.IncompleteReadError, OSError):
            pass
        except Exception as e:
            self.log('recv error: %r' % e)
        finally:
            self.alive = False
            if self._ambient_task is not None:
                self._ambient_task.cancel()
            if self.state is not None and self.state.dirty:
                try:
                    self.state.save()
                except Exception:
                    pass
            try:
                if self.state is not None and self.logged_in:
                    leave = roster.build_1208_leave(self.state)
                    for p in scene_hub.peers(self):
                        p.send(1208, leave, pkt=0)
            except Exception:
                pass
            try:
                from handlers import team as _team
                _team.on_disconnect(self)
            except Exception:
                pass
            SESSIONS.pop(id(self), None)
            if self.uid:
                self.log('disconnected (saved) rx=%d logged_in=%s' % (self.rx_frames, self.logged_in))
            elif self.rx_frames == 0:
                age = time.time() - self.connected_at
                # WebUI 每 2 秒用 TCP connect 探活 11001，这种本机空连接不写日志。
                if not (self.peer and self.peer[0] in ('127.0.0.1', '::1') and age < 2.0):
                    log('[%s] disconnected without frames after %.1fs '
                        '(wrong IP/port, firewall, or health probe)' % (self.peer, age))
            else:
                log('[%s] disconnected before login (rx=%d)' % (self.peer, self.rx_frames))

    async def run(self):
        peer = self.writer.get_extra_info('peername')
        self.peer = peer
        self.connected_at = time.time()
        await self.recv_loop()
        try:
            self.writer.close()
        except Exception:
            pass


async def on_conn(reader, writer):
    peer = writer.get_extra_info('peername') or ('?', 0)
    ip = peer[0] if isinstance(peer, (tuple, list)) and peer else '?'
    if PUBLIC_MODE and not client_ip_allowed(ip):
        log('public deny %s (not registered; password required)' % ip)
        try:
            writer.close()
        except Exception:
            pass
        return
    s = Session(reader, writer)
    SESSIONS[id(s)] = s
    await s.run()


# ---------------- 控制面板 ----------------
MAIN_LOOP = None


def _session_by_uid(uid):
    return next((s for s in SESSIONS.values() if s.uid == uid and s.state is not None), None)


def _text(table, sid):
    """从 String_Simplified 取显示名；失败返回空串，不能影响业务。"""
    try:
        for r in configs.load('String_Simplified').get(table, {}).get('datas', []):
            if int(r.get('ID') or 0) == int(sid):
                t = r.get('Text') or []
                return str(t[0]) if t else ''
    except Exception:
        pass
    return ''


def _gacha_kind(gid):
    gid = int(gid)
    if gid == 1000:
        return '常驻'
    if gid == 2000:
        return '新手'
    if gid == 4000:
        return '时装'
    return '限定'


# 面板“发物品”页的常用条目；ID 不对时客户端会忽略，但面板仍允许自定义 ID。
_PANEL_ITEMS = [
    (101, '货币', '金'), (102, '货币', '星'), (103, '货币', '晶'),
    (111, '货币', '尘'), (112, '货币', '砂'), (301, '货币', '月'),
    (104, '抽卡', '招'), (110, '抽卡', '限'), (107, '抽卡', '装'),
    (120, '抽卡', '选'),
    (190, '养成', '经'), (191, '养成', '经'), (192, '养成', '经'),
    (170, '恢复', '体'), (171, '恢复', '体'), (172, '恢复', '体'),
    (180, '恢复', '活'), (181, '恢复', '活'), (182, '恢复', '活'),
    (700, '功能', '钥'), (711, '功能', '钥'), (712, '功能', '钥'),
    (713, '功能', '钥'), (714, '功能', '钥'), (715, '功能', '钥'),
    (716, '功能', '钥'),
]


def api_meta():
    items = []
    for iid, group, icon in _PANEL_ITEMS:
        items.append({'id': iid, 'name': _text('StringItemText', iid) or ('物品 %d' % iid),
                      'group': group, 'icon': icon})
    chars = {}
    try:
        for cid in configs.character_ids():
            chars[int(cid)] = _text('StringCharacterName', cid) or str(cid)
    except Exception:
        pass
    return {'ok': True, 'items': items, 'chars': chars, 'build': BUILD}


def _guide_status(st):
    """面板「引导 / 解锁」页用的当前玩家引导摘要。"""
    d = st.d or {}
    arc = d.get('archive')
    if not isinstance(arc, dict):
        arc = {}
    images = [k for k in arc if str(k).startswith('引导图片_')]
    return {
        'images': len(images),
        'beginner_key': str(arc.get('BeginnerGuideKey') or ''),
        'blessing_tree': str(arc.get('BlessingTreeTutotal') or ''),
        'tutorials': len(d.get('tutorials') or {}),
        'guide_restore': bool(d.get('guide_restore_v1')),
    }


def api_status():
    out = {'sessions': [],
           'server': {'tcp': TCP_PORT, 'tcp_host': TCP_HOST,
                      'panel': CTRL_PORT, 'panel_host': CTRL_HOST,
                      'local_ips': sorted(LOCAL_IPS),
                      'role': ROLE, 'build': BUILD, 'host_env': HOST_ENV,
                      'lan_reachable': TCP_HOST not in ('127.0.0.1', 'localhost')},
           'trace': os.environ.get('GS_TRACE') == '1',
           'public': PUBLIC_MODE, 'reg_port': REG_PORT if PUBLIC_MODE else 0,
           'password_set': bool(SERVER_PASSWORD),
           'allowed_ips': len(_PUBLIC_ALLOW)}
    for s in list(SESSIONS.values()):
        uid = s.uid or '?'
        if s.state is None:
            continue
        st = s.state
        entry = {'uid': uid, 'name': st.d['name'], 'scene': st.d.get('scene_id'),
                 'channel': st.d.get('channel_label'),
                 'player_id': st.d.get('player_id'),
                 'scene_ready': bool(s.scene_ready), 'rx': int(s.rx_frames),
                 'peers': len(scene_hub.peers(s)),
                 'level': st.d.get('player_level'), 'logged_in': s.logged_in}
        cur = {k: st.d['items'][k] for k in ('101', '102', '103', '104') if k in st.d['items']}
        entry['currency'] = cur
        entry['chars'] = {k: v.get('level') for k, v in st.d['characters'].items()}
        entry['guide'] = _guide_status(st)
        entry['theme_travel'] = time_travel.status(st)
        out['sessions'].append(entry)
    return out


def gacha_pool_info():
    now = os.environ.get('GS_GACHA_NOW') or time.strftime('%Y-%m-%d %H:%M:%S')
    # 关服后没有新的活动时间表，默认不再按 Gacha.Info 的日期筛池。
    # 只有显式 GS_GACHA_ALL=0 才回到旧的按时间模式（调试用）。
    all_pools = stage_unlock.gacha_all_enabled()
    out = []
    try:
        for gid, cfg in configs.unique_gacha_infos().items():
            cfg_op = str(cfg.get('OpeningTime') or '')
            cfg_cl = str(cfg.get('ClosingTime') or '')
            custom = gacha_override.get_time(gid)
            op = str((custom or {}).get('opening') or '')
            cl = str((custom or {}).get('closing') or '')
            if custom is None:
                op, cl = cfg_op, cfg_cl
            # 单池自定义时间：即使默认全下发，也按这个时间限制。
            # 没有自定义时间：默认全下发；只有 GS_GACHA_ALL=0 才看配置日期。
            native_live = ((not op or now >= op) and (not cl or now <= cl))
            allow = native_live if custom is not None else (native_live or all_pools)
            live, forced = gacha_override.effective(gid, allow)
            featured = int(cfg.get('CharacterID1') or 0)
            text_id = int(cfg.get('TextID') or 0)
            out.append({'id': int(gid), 'live': bool(live), 'native_live': bool(native_live),
                        'forced': forced, 'opening': op, 'closing': cl,
                        'custom_time': custom is not None,
                        'cfg_opening': cfg_op, 'cfg_closing': cfg_cl,
                        'rates': gacha_override.get_rates(gid),
                        'custom_rates': gacha_override.has_custom_rates(gid),
                        'featured': featured,
                        'featured_name': _text('StringCharacterName', featured) if featured else '',
                        'name': _text('StringGacha', text_id) or _text('StringGacha', gid) or str(gid),
                        'kind': _gacha_kind(gid), 'text': text_id})
    except Exception as e:
        out = [{'error': repr(e)}]
    return {'ok': True, 'now': now, 'all': all_pools, 'pools': out,
            'default_rates': gacha_override.get_rates(None),
            'override': gacha_override.load()}


def activity_info():
    """面板活动页数据（Activity.json 全表 + 有效开关/时间）。"""
    try:
        return activities.panel_info()
    except Exception as e:
        return {'ok': False, 'error': repr(e), 'activities': []}


def _schedule_activity_refresh():
    """面板改活动开关后，让在线会话立即重收 1982/数据通知。"""
    if MAIN_LOOP is None:
        return

    async def _go():
        for s in list(SESSIONS.values()):
            if not getattr(s, 'logged_in', False) or s.state is None:
                continue
            try:
                activities.send_all(s, log=False)
            except Exception as e:
                log('activity refresh uid=%s failed: %r' % (s.uid, e))
        log('activity refresh pushed to %d session(s)' % len(SESSIONS))

    try:
        asyncio.run_coroutine_threadsafe(_go(), MAIN_LOOP)
    except Exception as e:
        log('activity refresh schedule failed: %r' % (e,))


def _spawn_restart_script(name, args, logname, extra_env=None):
    """从面板进程 detach 一个重启辅助脚本，避免重启时把 HTTP 响应卡死。"""
    script = os.path.join(BASE, 'scripts', name)
    logdir = os.path.join(BASE, 'logs')
    os.makedirs(logdir, exist_ok=True)
    logf = open(os.path.join(logdir, logname), 'ab', buffering=0)
    env = os.environ.copy()
    env['PYTHONIOENCODING'] = 'utf-8'
    if extra_env:
        env.update(extra_env)
    subprocess.Popen([sys.executable, script] + list(args), cwd=BASE, env=env,
                     stdin=subprocess.DEVNULL, stdout=logf,
                     stderr=subprocess.STDOUT, creationflags=0x00000008 | 0x00000200,
                     close_fds=True)
    logf.close()


class Ctrl(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self):
        name = 'panel_join.html' if ROLE == 'join' else 'panel.html'
        path = os.path.join(BASE, 'out', 'game_server', name)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                body = f.read()
        except Exception:
            body = ('<!doctype html><meta charset="utf-8"><body style="background:#0b1020;'
                    'color:#e8eefb;font:16px Microsoft YaHei;padding:30px">'
                    '<h1>开放空间 本地服务端</h1><p>面板文件缺失：out/game_server/%s</p>'
                    '<p>网关 127.0.0.1:%d · 面板 127.0.0.1:%d</p></body>'
                    % (name, TCP_PORT, CTRL_PORT))
        role_label = {'host': '房主', 'solo': '单机', 'join': '加入方'}.get(ROLE, ROLE)
        body = (body.replace('{{TCP_PORT}}', str(TCP_PORT))
                    .replace('{{PANEL_PORT}}', str(CTRL_PORT))
                    .replace('{{REG_PORT}}', str(REG_PORT))
                    .replace('{{BUILD}}', BUILD)
                    .replace('{{ROLE}}', ROLE)
                    .replace('{{ROLE_LABEL}}', role_label)
                    .encode('utf-8'))
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith('/api/status'):
            self._json(api_status())
        elif self.path.startswith('/api/trace'):
            import urllib.parse as _up
            _q = _up.parse_qs(_up.urlparse(self.path).query)
            on = (_q.get('on') or ['0'])[0] in ('1', 'true', 'on', 'yes')
            os.environ['GS_TRACE'] = '1' if on else '0'
            log('trace -> %s' % ('ON' if on else 'OFF'))
            self._json({'ok': True, 'trace': on})
        elif self.path.startswith('/api/allow'):
            import urllib.parse as _up
            _q = _up.parse_qs(_up.urlparse(self.path).query)
            ip = _norm_ip((_q.get('ip') or [''])[0])
            if not ip:
                self._json({'ok': False, 'error': 'ip required'}, 400)
                return
            with _PUBLIC_LOCK:
                _PUBLIC_ALLOW[ip] = time.time() + ALLOW_TTL
            log('public manual allow %s' % ip)
            self._json({'ok': True, 'ip': ip, 'allowed_ips': len(_PUBLIC_ALLOW)})
        elif self.path.startswith('/api/stage'):
            self._json({'ok': True, 'stage': stage_unlock.load(),
                        'defaults': dict(stage_unlock.DEFAULTS)})
        elif self.path.startswith('/api/themes'):
            try:
                self._json({'ok': True, 'presets': time_travel.presets()})
            except Exception as e:
                self._json({'ok': False, 'error': repr(e), 'presets': []}, 500)
        elif self.path.startswith('/api/audit'):
            import urllib.parse as _up
            _q = _up.parse_qs(_up.urlparse(self.path).query)
            refresh = (_q.get('refresh') or ['0'])[0] in ('1', 'true', 'on', 'yes')
            r = _run_audit(refresh=refresh)
            self._json(dict({'ok': True}, **r))
        elif self.path.startswith('/api/meta'):
            self._json(api_meta())
        elif self.path.startswith('/api/battle'):
            import urllib.parse as _up
            _q = _up.parse_qs(_up.urlparse(self.path).query)
            _uid = (_q.get('uid') or [''])[0]
            _s = _session_by_uid(_uid) if _uid else next((x for x in SESSIONS.values() if x.state), None)
            self._json({'log': _s.state.d.get('battle_log', []) if _s else []})
        elif self.path.startswith('/api/gacha'):
            self._json(gacha_pool_info())
        elif self.path.startswith('/api/activity'):
            self._json(activity_info())
        elif self.path.split('?', 1)[0] in ('/icon.png', '/favicon.ico'):
            icon = os.path.join(BASE, 'out', 'server_skel', 'webui', 'icon.png')
            try:
                with open(icon, 'rb') as f:
                    data = f.read()
            except OSError:
                self._json({'error': 'icon missing'}, 404)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'image/png')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)
        elif self.path.split('?', 1)[0] in ('/', '/index.html'):
            self._html()
        else:
            self._json({'error': 'unknown path'}, 404)

    def do_POST(self):
        import urllib.parse as up
        if ROLE == 'join' and not self.path.startswith('/api/restart_client'):
            self._json({'ok': False, 'error': 'join client has no admin permission'}, 403)
            return
        q = up.parse_qs(up.urlparse(self.path).query)
        if self.path.startswith('/api/restart_client'):
            _spawn_restart_script('restart_client.py', [], 'restart_client.log')
            log('panel restart client requested')
            self._json({'ok': True, 'message': '客户端重启中'})
            return
        if self.path.startswith('/api/restart_server'):
            if ROLE == 'join':
                self._json({'ok': False, 'error': 'join client cannot restart host server'}, 403)
                return
            env = os.environ.copy()
            env['GS_TCP_HOST'] = TCP_HOST
            env['GS_TCP_PORT'] = str(TCP_PORT)
            env['GS_CTRL_PORT'] = str(CTRL_PORT)
            env['GS_REG_PORT'] = str(REG_PORT)
            env['GS_PUBLIC'] = '1' if PUBLIC_MODE else '0'
            if HOST_ENV:
                env['OVERFIELD_HOST_IP'] = HOST_ENV
            if SERVER_PASSWORD:
                env['GS_SERVER_PASSWORD'] = SERVER_PASSWORD
            _spawn_restart_script('restart_server.py',
                                  [str(os.getpid()), os.path.join(BASE, 'out', 'game_server', 'server.py')],
                                  'restart_server_helper.log', extra_env=env)
            log('panel restart server requested pid=%d' % os.getpid())
            self._json({'ok': True, 'message': '服务端重启中'})
            threading.Timer(1.2, lambda: os._exit(0)).start()
            return
        if self.path.startswith('/api/audit/repair'):
            uid = (q.get('uid') or [''])[0].strip()
            mode = (q.get('mode') or [''])[0].strip()
            if not uid or mode not in ('force_open', 'align_earliest'):
                self._json({'ok': False, 'error': 'uid and mode(force_open/align_earliest) required'}, 400)
                return
            sess = _session_by_uid(uid)
            if sess is not None and getattr(sess.state, 'load_error', ''):
                self._json({'ok': False, 'error': '该玩家存档读取失败，原文件已隔离；'
                                                  '请先恢复原文件再修复'}, 400)
                return
            try:
                if sess is not None and MAIN_LOOP is not None:
                    # 在线会话的 state 归主事件循环所有，不能从面板线程直接改。
                    async def _do_repair():
                        return consistency.repair_state(sess.state, mode)
                    result = asyncio.run_coroutine_threadsafe(
                        _do_repair(), MAIN_LOOP).result(timeout=15)
                else:
                    if sess is not None:
                        st = sess.state
                    else:
                        st = state_mod.PlayerState(uid, load=True)
                        if getattr(st, 'load_error', ''):
                            self._json({'ok': False,
                                        'error': '存档读取失败，原文件已隔离为 .corrupt-…；'
                                                 '请先恢复原文件再修复'}, 400)
                            return
                    result = consistency.repair_state(st, mode)
                _run_audit(refresh=True)
                self._json({'ok': True, 'result': result, 'audit': _run_audit()})
            except Exception as e:
                self._json({'ok': False, 'error': repr(e)}, 500)
            return
        if self.path.startswith('/api/stage'):
            items = {k: (q.get(k) or [''])[0] for k in stage_unlock.DEFAULTS if k in q}
            if not items:
                self._json({'ok': False, 'error': 'no setting supplied'}, 400)
                return
            try:
                cur = stage_unlock.update(items)
            except Exception as e:
                self._json({'ok': False, 'error': 'save failed: %r' % (e,)}, 500)
                return
            # 卡池全开同时写环境变量，立即影响 1443/面板卡池列表，不用重启。
            if 'gacha_all_pools' in items:
                os.environ['GS_GACHA_ALL'] = '1' if cur['gacha_all_pools'] else '0'
            # 活动全开同理：立即重推在线会话的 1982/活动数据。
            if 'all_activities' in items:
                os.environ['GS_ACTIVITY_ALL'] = '1' if cur['all_activities'] else '0'
                _schedule_activity_refresh()
            log('stage unlock -> %s' % json.dumps(cur, ensure_ascii=False, sort_keys=True))
            self._json({'ok': True, 'stage': cur})
            return
        if self.path.startswith('/api/theme'):
            uid = (q.get('uid') or [''])[0].strip()
            sess = _session_by_uid(uid)
            if sess is None:
                self._json({'ok': False, 'error': 'session not found'}, 404)
                return
            try:
                if (q.get('clear') or ['0'])[0] in ('1', 'true', 'on', 'yes'):
                    r = time_travel.clear(sess.state)
                else:
                    at = int((q.get('at_ms') or ['0'])[0])
                    label = (q.get('label') or [''])[0]
                    tid = int((q.get('theme_id') or ['0'])[0])
                    r = time_travel.set_target(sess.state, at, label, tid)
                sess.state.mark()
                sess.state.save()
            except Exception as e:
                self._json({'ok': False, 'error': repr(e)}, 400)
                return
            log('theme travel uid=%s -> %s' % (uid, r))
            self._json({'ok': True, 'theme_travel': r, 'relogin_required': True})
            return
        if self.path.startswith('/api/guide'):
            uid = (q.get('uid') or [''])[0]
            action = (q.get('action') or [''])[0]
            sess = _session_by_uid(uid)
            if sess is None:
                self._json({'ok': False, 'error': 'session not found'}, 404)
                return
            state_obj = sess.state
            arc = state_obj.d.setdefault('archive', {})
            if not isinstance(arc, dict):
                arc = {}
                state_obj.d['archive'] = arc
            if action in ('reset_images', 'reset_all'):
                for k in [k for k in arc if str(k).startswith('引导图片_')]:
                    del arc[k]
            if action in ('reset_beginner', 'reset_all'):
                arc.pop('BeginnerGuideKey', None)
            if action == 'reset_blessing' or action == 'reset_all':
                arc.pop('BlessingTreeTutotal', None)
                state_obj.d.pop('blessing_tree_muted', None)
            if action == 'mute_blessing':
                arc['BlessingTreeTutotal'] = '1'
            if action in ('reset_tutorials', 'reset_all'):
                state_obj.d['tutorials'] = {}
            if action not in ('reset_images', 'reset_beginner', 'reset_blessing',
                              'mute_blessing', 'reset_tutorials', 'reset_all'):
                self._json({'ok': False, 'error': 'unknown action'}, 400)
                return
            state_obj.mark()
            state_obj.save()
            log('guide %s uid=%s -> %s' % (action, uid, _guide_status(state_obj)))
            self._json({'ok': True, 'guide': _guide_status(state_obj)})
            return
        if self.path.startswith('/api/gacha'):
            if 'all' in q:
                os.environ['GS_GACHA_ALL'] = '1' if (q.get('all') or ['0'])[0] in ('1', 'true', 'on') else '0'
                log('gacha all -> %s' % os.environ['GS_GACHA_ALL'])
            if 'now' in q:
                v = (q.get('now') or [''])[0].strip()
                if v:
                    os.environ['GS_GACHA_NOW'] = v
                else:
                    os.environ.pop('GS_GACHA_NOW', None)
                log('gacha now -> %r' % v)
            if 'pity' in q:
                uid = (q.get('uid') or [''])[0]
                gid = int((q.get('gid') or ['0'])[0])
                val = int((q.get('value') or ['0'])[0])
                st = _session_by_uid(uid)
                if st is None:
                    self._json({'ok': False, 'error': 'session not found'}, 404)
                    return
                g = st.state.d.setdefault('gacha', {}).setdefault(str(gid), {})
                g['pity'] = max(0, val)
                st.state.mark(); st.state.save()
                log('gacha pity uid=%s gid=%d -> %d' % (uid, gid, val))
            if 'sgid' in q:
                try:
                    gid = int((q.get('sgid') or ['0'])[0])
                    if gid <= 0:
                        raise ValueError('bad gid')
                    ov = gacha_override.set_time(
                        gid,
                        (q.get('opening') or [''])[0],
                        (q.get('closing') or [''])[0])
                except ValueError as e:
                    self._json({'ok': False, 'error': str(e)}, 400)
                    return
                log('gacha schedule gid=%d -> %s' % (
                    gid, ov.get('times', {}).get(str(gid), 'default')))
            if 'rgid' in q or 'rates_reset' in q:
                rgid = (q.get('rgid') or ['default'])[0].strip() or 'default'
                try:
                    if (q.get('rates_reset') or ['0'])[0] in ('1', 'true', 'on'):
                        gacha_override.reset_rates(rgid)
                    else:
                        vals = {k: (q.get(k) or [''])[0] for k in
                                ('sr_foot', 'ssr_foot', 'sr_char', 'ssr_char', 'featured_share')}
                        gacha_override.set_rates(rgid, vals)
                except Exception as e:
                    self._json({'ok': False, 'error': 'bad rates: %r' % (e,)}, 400)
                    return
                try:
                    rid = None if rgid == 'default' else int(rgid)
                except Exception:
                    rid = None
                log('gacha rates %s -> %s' % (rgid, gacha_override.get_rates(rid)))
            if any(k in q for k in ('open', 'close', 'reset', 'reset_all')):
                def ids_of(key):
                    return [x for x in (q.get(key) or [''])[0].split(',') if x.strip()]
                ov = gacha_override.update(
                    open_ids=ids_of('open'), close_ids=ids_of('close'),
                    reset_ids=ids_of('reset'),
                    reset_all=(q.get('reset_all') or ['0'])[0] in ('1', 'true', 'on'))
                log('gacha override -> open=%s close=%s' % (ov.get('open'), ov.get('close')))
            self._json(gacha_pool_info())
            return
        if self.path.startswith('/api/activity'):
            changed = False
            if 'all' in q:
                val = (q.get('all') or ['0'])[0] in ('1', 'true', 'on')
                os.environ['GS_ACTIVITY_ALL'] = '1' if val else '0'
                try:
                    stage_unlock.update({'all_activities': val})
                except Exception:
                    pass
                log('activity all -> %s' % os.environ['GS_ACTIVITY_ALL'])
                changed = True
            if 'now' in q:
                v = (q.get('now') or [''])[0].strip()
                if v:
                    os.environ['GS_ACTIVITY_NOW'] = v
                else:
                    os.environ.pop('GS_ACTIVITY_NOW', None)
                log('activity now -> %r' % v)
                changed = True
            if 'said' in q:
                try:
                    said = int((q.get('said') or ['0'])[0])
                    if said <= 0:
                        raise ValueError('bad activity id')
                    activity_override.set_time(
                        said,
                        (q.get('opening') or [''])[0],
                        (q.get('closing') or [''])[0])
                except ValueError as e:
                    self._json({'ok': False, 'error': str(e)}, 400)
                    return
                log('activity schedule aid=%d -> %s' % (
                    said, activity_override.load().get('times', {}).get(str(said), 'default')))
                changed = True
            if any(k in q for k in ('open', 'close', 'reset', 'reset_all')):
                def ids_of(key):
                    return [x for x in (q.get(key) or [''])[0].split(',') if x.strip()]
                ov = activity_override.update(
                    open_ids=ids_of('open'), close_ids=ids_of('close'),
                    reset_ids=ids_of('reset'),
                    reset_all=(q.get('reset_all') or ['0'])[0] in ('1', 'true', 'on'))
                log('activity override -> open=%s close=%s' % (
                    ov.get('open'), ov.get('close')))
                changed = True
            if changed or 'refresh' in q:
                _schedule_activity_refresh()
            self._json(activity_info())
            return
        if self.path.startswith('/api/grant'):
            uid = (q.get('uid') or [''])[0]
            item = int((q.get('item') or ['0'])[0])
            num = int((q.get('num') or ['1'])[0])
            st = _session_by_uid(uid)
            if st is None:
                self._json({'error': 'session not found'}, 404)
                return
            economy.grant(st.state, [(item, num)])
            st.state.save()
            if MAIN_LOOP is not None:
                # 只推变更条目，避免全量 1400 冲掉真服抓包里的装备/时装实例
                asyncio.run_coroutine_threadsafe(
                    st.push(1400, economy.push_pack(st.state, changed=[(item, num)])), MAIN_LOOP)
            log('GM grant uid=%s %d x%d' % (uid, item, num))
            self._json({'ok': True, 'item': item, 'num': num})
        elif self.path.startswith('/api/reset'):
            uid = (q.get('uid') or [''])[0]
            st = _session_by_uid(uid)
            if st is None:
                self._json({'error': 'session not found'}, 404)
                return
            st.state.d = state_mod.default_state(st.uid)
            st.state.mark()
            st.state.save()
            self._json({'ok': True})
        elif self.path.startswith('/api/save'):
            for s in SESSIONS.values():
                if s.state is not None:
                    s.state.save()
            self._json({'ok': True})
        else:
            self._json({'error': 'unknown path'}, 404)



class RegHandler(BaseHTTPRequestHandler):
    """公网轻量认证：客户端启动器先 POST/GET 密码，服务端把来源公网 IP 加入白名单。"""
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def _handle(self):
        import urllib.parse as _up
        parsed = _up.urlparse(self.path)
        q = _up.parse_qs(parsed.query)
        password = (q.get('password') or [''])[0]
        if parsed.path == '/ping':
            self._json({'app': 'overfield-host-info', 'public': PUBLIC_MODE,
                        'host_mode': HOST_MODE, 'role': ROLE, 'build': BUILD})
            return

        # 只读/分配接口：房主模式（0.0.0.0）或公网模式可用
        if parsed.path in ('/active_uids', '/alloc_uid', '/status'):
            if not (PUBLIC_MODE or HOST_MODE):
                self._json({'ok': False, 'error': 'host mode off'}, 404)
                return
            password = (q.get('password') or [''])[0]
            if not password:
                try:
                    n = int(self.headers.get('Content-Length') or 0)
                    if n > 0:
                        password = str(json.loads(self.rfile.read(n).decode('utf-8')).get('password') or '')
                except Exception:
                    password = ''
            if PUBLIC_MODE and not hmac.compare_digest(str(password), SERVER_PASSWORD):
                self._json({'ok': False, 'error': 'bad password'}, 403)
                return
            if parsed.path == '/active_uids':
                self._json({'ok': True, 'uids': _active_uids()})
                return
            if parsed.path == '/alloc_uid':
                u = _alloc_uid()
                log('alloc uid %s (active=%s)' % (u, ','.join(_active_uids()) or '-'))
                self._json({'ok': True, 'uid': u})
                return
            sessions = []
            for s in list(SESSIONS.values()):
                if not getattr(s, 'state', None):
                    continue
                st = s.state
                sessions.append({
                    'uid': s.uid, 'name': st.d.get('name'),
                    'scene': st.d.get('scene_id'), 'channel': st.d.get('channel_label'),
                    'player_id': st.d.get('player_id'),
                    'peers': len(scene_hub.peers(s)),
                    'logged_in': bool(s.logged_in), 'scene_ready': bool(s.scene_ready),
                })
            self._json({'ok': True, 'role': ROLE, 'build': BUILD,
                        'scene': sessions[0].get('scene') if sessions else None,
                        'channel': sessions[0].get('channel') if sessions else None,
                        'sessions': sessions})
            return

        if parsed.path != '/register':
            self._json({'ok': False, 'error': 'not found'}, 404)
            return
        if not PUBLIC_MODE:
            self._json({'ok': False, 'error': 'public mode off'}, 404)
            return
        if not SERVER_PASSWORD:
            self._json({'ok': False, 'error': 'server password not configured'}, 503)
            return
        ip = _norm_ip(self.client_address[0])
        now = time.time()
        with _REG_LOCK:
            cnt, ts = _REG_FAIL.get(ip, (0, now))
            if now - ts > REG_FAIL_WINDOW:
                cnt, ts = 0, now
            if cnt >= REG_MAX_FAILS:
                log('public register THROTTLE %s' % ip)
                self._json({'ok': False, 'error': 'too many attempts'}, 429)
                return
            _REG_FAIL[ip] = (cnt, ts)
        if not password:
            password = (q.get('password') or [''])[0]
            if not password:
                try:
                    n = int(self.headers.get('Content-Length') or 0)
                    if n > 0:
                        password = str(json.loads(self.rfile.read(n).decode('utf-8')).get('password') or '')
                except Exception:
                    password = ''
        if not hmac.compare_digest(str(password), SERVER_PASSWORD):
            with _REG_LOCK:
                cnt, ts = _REG_FAIL.get(ip, (0, time.time()))
                _REG_FAIL[ip] = (cnt + 1, ts)
            log('public register DENY %s (bad password)' % (ip,))
            self._json({'ok': False, 'error': 'bad password'}, 403)
            return
        with _REG_LOCK:
            _REG_FAIL.pop(ip, None)
        with _PUBLIC_LOCK:
            _PUBLIC_ALLOW[ip] = time.time() + ALLOW_TTL
        log('public allow %s (ttl %ds)' % (ip, ALLOW_TTL))
        self._json({'ok': True, 'ip': ip, 'ttl': ALLOW_TTL})

    def do_GET(self):
        self._handle()

    def do_POST(self):
        self._handle()


def run_registration():
    srv = ThreadingHTTPServer(('0.0.0.0', REG_PORT), RegHandler)
    if PUBLIC_MODE:
        log('host info/register: http://0.0.0.0:%d/ (register/alloc/status, password required)' % REG_PORT)
    else:
        log('host info: http://0.0.0.0:%d/ (LAN alloc_uid/status, no password)' % REG_PORT)
    srv.serve_forever()


def run_panel():
    srv = ThreadingHTTPServer((CTRL_HOST, CTRL_PORT), Ctrl)
    log('control panel: http://%s:%d' % (CTRL_HOST, CTRL_PORT))
    srv.serve_forever()


async def main():
    global MAIN_LOOP
    MAIN_LOOP = asyncio.get_running_loop()
    log('game_server starting: tcp %s:%d bind=%s role=%s host_env=%r public=%s cfg=%s' % (
        TCP_HOST, TCP_PORT, BIND_HOST, ROLE, HOST_ENV, PUBLIC_MODE,
        os.environ.get('GS_CONFIG_DIR') or 'out/config_json'))
    log('local ips: %s' % ', '.join(sorted(LOCAL_IPS)))
    if BIND_HOST in ('127.0.0.1', 'localhost'):
        log('note: gateway bound to loopback only; LAN clients cannot connect '
            '(联机开房应使用 GS_TCP_HOST=0.0.0.0)')
    import threading
    threading.Thread(target=run_panel, daemon=True).start()
    threading.Thread(target=_startup_audit, daemon=True).start()
    if PUBLIC_MODE:
        if not SERVER_PASSWORD:
            log('WARNING: GS_PUBLIC=1 but GS_SERVER_PASSWORD is empty; only local IPs can connect')
    if PUBLIC_MODE or HOST_MODE:
        threading.Thread(target=run_registration, daemon=True).start()
    async def periodic_save():
        while True:
            await asyncio.sleep(30)
            for s in list(SESSIONS.values()):
                if s.state is not None and s.state.dirty:
                    try:
                        s.state.save()
                    except Exception:
                        pass
    server = await asyncio.start_server(on_conn, BIND_HOST, TCP_PORT)
    asyncio.ensure_future(periodic_save())
    async with server:
        log('tcp gateway listening on %s:%d (client targets %s:%d)' % (BIND_HOST, TCP_PORT, TCP_HOST, TCP_PORT))
        await server.serve_forever()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log('stopped')
