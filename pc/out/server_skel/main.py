# -*- coding: utf-8 -*-
"""《开放空间》私有网关骨架 —— 最小可登录实现（真实客户端可连）
实现真实抓包验证过的登录链：
  1001 VerifyLoginTokenReq -> 1002 VerifyLoginTokenRsp（本地任意账号放行）
  1003 PlayerLoginReq        -> 1004 PlayerLoginRsp
  1005 PlayerMainDataReq     -> 1006 PlayerMainDataRsp（最小存档）
  1007 PlayerPingReq         -> 1008 PlayerPingRsp（心跳，60s 一次）
  1009 PlayerOfflineReq      -> 1010 PlayerOfflineRsp
登录成功后推送 1016 SceneDataNotice + 1208 ServerSceneSyncDataNotice(自己入场)。
其余 300+ 消息打印日志（配合 handlers.HANDLERS 逐步填充业务）。
启动: python main.py [port]   （默认 11001，与真实网关一致）
配套客户端改服: hosts 劫持 dsp-prod-of.inutan.com + 本地 18881 调度应答（见 scripts/mitm_gate.py）
"""
import asyncio, sys, io, os, csv, time, struct, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
import gwnet

FIXED_USER_ID = 10001
PLAYER_NAME = '私有服测试员'
SERVER_NAME = 'local_main'
SCENE_ID = 9999
CHANNEL_ID = 1
COMPRESS_MIN = 512  # 与真实服务端一致：大包走 flag=1

# name -> id（Req->Rsp 配对用）
NAME2ID = {}
ID2NAME = {}
with io.open(os.path.join(gwnet.BASE, 'out/msgid_table_full.csv'), 'r', encoding='utf-8-sig') as f:
    for r in csv.DictReader(f):
        if r['msg_id']:
            NAME2ID[r['message_name']] = int(r['msg_id'])
            ID2NAME[int(r['msg_id'])] = r['message_name']

def req_rsp_ids(req_mid):
    """Req id -> (Rsp id, Rsp class)"""
    name = ID2NAME.get(req_mid, '')
    rsp_name = name.replace('Req', 'Rsp')
    rid = NAME2ID.get(rsp_name)
    if rid is None:
        return None, None
    return rid, gwnet.msg_class(rid)[1]

# 场景动作枚举值（运行时取，避免写死）
_scene_act = gwnet._pool.FindEnumTypeByName('pb.SceneActionType')
ACT_ENTER = _scene_act.values_by_name['SceneActionType_ENTER'].number

class ClientSession:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.fr = gwnet.FrameReader()
        self.sc_seq = 0
        self.logged_in = False
        self.peer = writer.get_extra_info('peername')

    def log(self, msg):
        print('[%s] %s' % (self.peer, msg), flush=True)

    async def send(self, msg_id, packet_id, body, compress=False):
        self.sc_seq += 1
        frame = gwnet.encode_frame(msg_id, packet_id, self.sc_seq, body,
                                   compress=compress, compress_min=COMPRESS_MIN)
        self.writer.write(frame)

    async def dispatch(self, head, body):
        mid = head.msg_id
        name = ID2NAME.get(mid, '?')
        self.log('recv %d %s body=%dB flag=%d pkt=%d' % (mid, name, len(body), head.flag, head.packet_id))
        if mid == 1001:
            await self.on_verify_login(head, body)
        elif mid == 1003:
            await self.on_player_login(head, body)
        elif mid == 1005:
            await self.on_main_data(head, body)
        elif mid == 1007:
            await self.on_ping(head, body)
        elif mid == 1009:
            await self.on_offline(head, body)
        else:
            self.log('unhandled (skeleton): %d %s' % (mid, name))

    async def on_verify_login(self, head, body):
        req_cls = gwnet.msg_class(1001)[1]
        req = req_cls(); req.ParseFromString(body)
        rid, rsp_cls = req_rsp_ids(1001)
        rsp = rsp_cls()
        rsp.status = gwnet.STATUS_OK
        rsp.user_id = FIXED_USER_ID
        rsp.account_type = req.account_type
        rsp.sdkUid = req.sdkUid
        rsp.is_server_open = True
        rsp.time_left = 4294967295
        rsp.device_uuid = req.device_uuid
        self.log('verify login OK for sdkUid=%s account_type=%d' % (req.sdkUid, req.account_type))
        await self.send(rid, head.packet_id, rsp)

    async def on_player_login(self, head, body):
        req_cls = gwnet.msg_class(1003)[1]
        req = req_cls(); req.ParseFromString(body)
        rid, rsp_cls = req_rsp_ids(1003)
        rsp = rsp_cls()
        now_ms = int(time.time() * 1000)
        rsp.status = gwnet.STATUS_OK
        rsp.server_time_ms = now_ms
        rsp.region_name = SERVER_NAME
        rsp.register_time = int(time.time())
        rsp.analysis_account_id = str(FIXED_USER_ID)
        rsp.is_reconnect = req.is_reconnect
        rsp.server_time_zone = 28800
        rsp.player_name = PLAYER_NAME
        rsp.reconnect_success = True
        rsp.client_seq_id = req.client_seq_id
        rsp.scene_id = SCENE_ID
        rsp.channel_id = CHANNEL_ID
        self.log('player login OK (%s), scene=%d' % (PLAYER_NAME, SCENE_ID))
        await self.send(rid, head.packet_id, rsp)
        self.logged_in = True

    async def on_main_data(self, head, body):
        rid, rsp_cls = req_rsp_ids(1005)
        rsp = rsp_cls()
        rsp.status = gwnet.STATUS_OK
        rsp.player_id = FIXED_USER_ID
        rsp.level = 1
        rsp.exp = 0
        rsp.player_name = PLAYER_NAME
        rsp.create_time = int(time.time())
        self.log('send PlayerMainDataRsp (minimal)')
        await self.send(rid, head.packet_id, rsp, compress=True)
        # 与真实服务端同序：1006 之后推送 1016 场景数据 + 1208 自己入场
        await self.push_scene_data()
        await self.push_self_enter()

    async def on_ping(self, head, body):
        req_cls = gwnet.msg_class(1007)[1]
        req = req_cls(); req.ParseFromString(body)
        rid, rsp_cls = req_rsp_ids(1007)
        rsp = rsp_cls()
        rsp.status = gwnet.STATUS_OK
        rsp.client_time_ms = req.client_time_ms
        rsp.server_time_ms = int(time.time() * 1000)
        await self.send(rid, head.packet_id, rsp)

    async def on_offline(self, head, body):
        rid, rsp_cls = req_rsp_ids(1009)
        rsp = rsp_cls()
        rsp.status = gwnet.STATUS_OK
        self.log('player offline')
        await self.send(rid, head.packet_id, rsp)

    async def push_scene_data(self):
        cls = gwnet.msg_class(1016)[1]
        m = cls()
        m.status = gwnet.STATUS_OK
        m.data.sceneId = SCENE_ID
        await self.send(1016, 0, m, compress=True)

    async def push_self_enter(self):
        cls = gwnet.msg_class(1208)[1]
        m = cls()
        m.status = gwnet.STATUS_OK
        d = m.data.add()
        d.player_id = FIXED_USER_ID
        sd = d.serverData.add()  # serverData 是 repeated（一条 SceneServerData）
        sd.action_type = ACT_ENTER
        p = sd.player
        p.player_id = FIXED_USER_ID
        p.player_name = PLAYER_NAME
        c = p.team.char1
        c.char_id = 101001
        c.Pos.x = 0; c.Pos.y = 0; c.Pos.z = 0
        c.Rot.y = 0
        await self.send(1208, 0, m)

    async def run(self):
        try:
            while True:
                chunk = await self.reader.read(65536)
                if not chunk:
                    self.log('connection closed')
                    return
                self.fr.feed(chunk)
                while True:
                    f = self.fr.extract()
                    if f is None:
                        break
                    head, body = f
                    try:
                        await self.dispatch(head, body)
                    except Exception:
                        self.log('dispatch error: %s' % traceback.format_exc())
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            try:
                self.writer.close()
            except Exception:
                pass

async def handle_client(reader, writer):
    s = ClientSession(reader, writer)
    await s.run()

async def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 11001
    server = await asyncio.start_server(handle_client, '0.0.0.0', port)
    print('私有网关骨架监听 0.0.0.0:%d（%d 个消息类型已加载）' % (port, len(gwnet._msg_meta)), flush=True)
    async with server:
        await server.serve_forever()

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print('bye')
