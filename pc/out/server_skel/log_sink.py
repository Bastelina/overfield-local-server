# -*- coding: utf-8 -*-
"""client_log TCP 21002 服务 —— 接受游戏日志上报连接并回 2202 认证。

真服会把 client_log_tcp_ip/port 随 region_info 下发；本地指向 127.0.0.1:21002。
客户端日志通道（NetLogSession）连接后发 2201 ClientLogAuthReq，等待 2202
ClientLogAuthRsp 完成 NetLogSessionLoginYield；若 yield 永不成功，客户端
LogTickEnumerator 异常路径会触发 LogDisconnected -> 700002 断线。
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
import asyncio, io, sys, os, time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, (_R + r'/out/game_server'))
import gwnet

AUTH_REQ = 2201
AUTH_RSP = 2202

def ts():
    return time.strftime('%Y-%m-%d %H:%M:%S')

def log(msg):
    print('%s %s' % (ts(), msg), flush=True)
    try:
        with open((_R + r'/logs/一键_logsink.log'), 'a', encoding='utf-8') as f:
            f.write('%s %s\n' % (ts(), msg))
    except Exception:
        pass

async def handle(reader, writer):
    peer = writer.get_extra_info('peername')
    log('[logsink] connect %s' % (peer,))
    total = 0
    fr = gwnet.FrameReader()
    authed = False
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            total += len(data)
            if total <= 200:
                log('[logsink] %s first bytes: %s' % (peer, data[:80].hex()))
            fr.feed(data)
            while True:
                item = fr.extract()
                if item is None:
                    break
                head, body = item
                log('[logsink] %s frame mid=%d body=%dB flag=%d' % (peer, head.msg_id, len(body), head.flag))
                if head.msg_id == AUTH_REQ:
                    try:
                        req = gwnet.decode_message(AUTH_REQ, body)
                        log('[logsink] %s ClientLogAuthReq player_id=%s token=%s -> 2202 OK' % (
                            peer, req.player_id, (req.log_server_token or '')[:32]))
                    except Exception as e:
                        log('[logsink] %s ClientLogAuthReq decode fail %r' % (peer, e))
                    rsp = gwnet.new_message('ClientLogAuthRsp')
                    rsp.status = 1
                    writer.write(gwnet.encode_frame(AUTH_RSP, head.packet_id, 0, rsp, compress=False))
                    await writer.drain()
                    authed = True
    except Exception as e:
        log('[logsink] %s error %r' % (peer, e))
    log('[logsink] %s closed, total=%dB authed=%s' % (peer, total, authed))

async def main(port=21002):
    server = await asyncio.start_server(handle, '127.0.0.1', port)
    log('log sink on :%d (auth-aware)' % port)
    async with server:
        await server.serve_forever()

if __name__ == '__main__':
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 21002))
