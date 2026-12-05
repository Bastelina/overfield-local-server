# -*- coding: utf-8 -*-
"""《开放空间》调度服务 mock —— 本地 18881，替身 dsp-global-of.inutan.com（Steam 全球服）
配合 hosts 劫持（127.0.0.1 dsp-prod-of.inutan.com）把真实客户端的网关指向本地。
各端点回包按真服抓到的 JSON 原文构造；region_info 的 gate 改指 127.0.0.1:11001，
client_log 改指 127.0.0.1:21002。open_netConnecting_log 必须 false：true 会让客户端对每个包写日志，
# NetLogSession 发送队列 50s 堆满 1000 条触发 Close(700002) 断线（官方值为 false）。
启动: python dispatch_mock.py [port]
"""
import io, os, sys, json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

CHANNEL = (os.environ.get('OVERFIELD_CHANNEL') or 'steam').strip().lower()
if CHANNEL == 'tap':
    CLIENT_VERSION = '2026-10-21-14-05-50'
    PATCH_VERSION = '2026-10-21-14-05-50_2026-11-25-19-54-41'
    SERVER_NAME, SERVER_ID = 'cn_prod_main', '10001'
    PHOTO_CDN = 'https://cdn-of.inutan.com/photo'
    HOT_OSS = 'https://cdn-of.inutan.com/Resources'
else:
    CLIENT_VERSION = '2026-10-24-12-00-58'
    PATCH_VERSION = '2026-10-24-12-00-58_2026-11-25-17-28-12'  # 全球服真服当前版本（触发强更会失败）
    SERVER_NAME, SERVER_ID = 'jp_global_prod', '31000'
    PHOTO_CDN = 'https://jp-global-photo-prod.inutan.com/jp_global_prod'
    HOT_OSS = 'https://d2b0sg4npngm2p.cloudfront.net/Resources;http://cdn-of-global.inutan.com/Resources'
# 联机：朋友机的调度 mock 仍在本机 18881 监听（hosts 指向 127.0.0.1），
# 但 region_info 里下发的网关地址要指向房主，否则会连到朋友自己的本机服。
HOST_ENV = os.environ.get('OVERFIELD_HOST_IP', '').strip()
HOST_IP = HOST_ENV or '127.0.0.1'
GATE_IP, GATE_PORT = HOST_IP, int(os.environ.get('OVERFIELD_GATE_PORT') or ('11002' if CHANNEL == 'tap' else '11001'))
LOG_IP, LOG_PORT = '127.0.0.1', 21002   # 日志留本机，公网只暴露网关/注册端口

REGION_INFO = {
    "status": True, "message": "success",
    "gate_tcp_ip": GATE_IP, "gate_tcp_port": GATE_PORT,
    "is_server_open": True, "text": "",
    "client_log_tcp_ip": LOG_IP, "client_log_tcp_port": LOG_PORT,
    "currentVersion": PATCH_VERSION,
    "photo_share_cdn_url": PHOTO_CDN,
}

CLIENT_HOT_UPDATE = {
    "status": True, "message": "success",
    "hotOssUrl": HOT_OSS,
    "currentVersion": PATCH_VERSION,
    "server": SERVER_NAME,
    "ssAppId": "3e9b196609224f889fbc769234200511",
    "ssServerUrl": "https://te-receiver-aws.thinkingdata.jp",
    "open_gm": False, "open_error_log": False, "open_netConnecting_log": False,
    "ipAddress": GATE_IP,
    "payUrl": "http://150.5.131.114:19701",
    "isTestServer": False, "error_log_level": 2, "server_id": SERVER_ID, "open_cs": False,
}

EMPTY = {"status": True, "message": "success", "data": []}

class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def _send(self, code, obj, raw=None):
        if raw is None:
            raw = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        ln = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(ln).decode('utf-8', 'replace') if ln else ''
        print('[DISPATCH] POST %s body=%s' % (self.path, body[:200]), flush=True)
        p = self.path
        if p.endswith('/region_info'):
            print('[DISPATCH] region_info -> gate %s:%d (client %s)' % (
                GATE_IP, GATE_PORT, self.client_address[0]), flush=True)
            self._send(200, REGION_INFO)
        elif p.endswith('/client_hot_update'):
            self._send(200, CLIENT_HOT_UPDATE)
        elif p.endswith('/get_login_url_list'):
            self._send(200, {}, raw=b'')
        elif p.endswith('/get_notice_list'):
            self._send(200, EMPTY)
        elif p.endswith('/get_notice_url_list'):
            self._send(200, EMPTY)
        else:
            self._send(200, {"status": True, "message": "success"})

    def do_GET(self):
        if self.path.startswith('/gate_info'):
            # WebUI 状态轮询用；不写日志，避免每 2 秒刷屏
            self._send(200, {"gate_tcp_ip": GATE_IP, "gate_tcp_port": GATE_PORT})
            return
        print('[DISPATCH] GET %s' % self.path, flush=True)
        self._send(200, {"status": True, "message": "success"})

    def log_message(self, fmt, *args):
        pass

def main(port=18881):
    # 只服务本机客户端（hosts 把调度域名指到 127.0.0.1），不需要监听局域网
    srv = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    print('dispatch mock on 127.0.0.1:%d channel=%s gate -> %s:%d host_env=%r log -> %s:%d' % (
        port, CHANNEL, GATE_IP, GATE_PORT, HOST_ENV, LOG_IP, LOG_PORT), flush=True)
    if not HOST_ENV:
        print('[DISPATCH] OVERFIELD_HOST_IP 未设置：region_info 会回 127.0.0.1；'
              '单机/房主本机正常，联机加入必须设成房主局域网 IP', flush=True)
    srv.serve_forever()

if __name__ == '__main__':
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 18881)
