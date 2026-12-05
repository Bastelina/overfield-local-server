# -*- coding: utf-8 -*-
"""Chaquopy 侧启动器：解压服务端负载并运行 PC 版 game_server。

由 ServerService 调用 start(files_dir, payload_zip)。
服务端本体（out/game_server/server.py）按原样运行，不做任何逻辑改动；
仅通过环境变量：
  GS_BIND_HOST=0.0.0.0   客户端连的是 127.0.0.2，必须监听所有本机地址
  GS_TCP_HOST=127.0.0.1  角色仍判定为 solo（单机）
"""
import os
import runpy
import sys
import threading
import time
import traceback
import zipfile

_running = False
_lock = threading.Lock()


class _FileTee(object):
    """把 Python 的标准输出同时写进 App 私有目录的 server.log。"""

    def __init__(self, path):
        self._path = path
        self._f = open(path, 'a', encoding='utf-8', errors='replace', buffering=1)
        self.encoding = 'utf-8'

    def write(self, s):
        if not s:
            return 0
        with _lock:
            try:
                self._f.write(s)
                self._f.flush()
            except Exception:
                pass
        return len(s)

    def flush(self):
        try:
            with _lock:
                self._f.flush()
        except Exception:
            pass

    def isatty(self):
        return False

    @property
    def buffer(self):
        return self


def _write_status(path, text):
    tmp = path + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        pass


def _ensure_payload(zip_path, base, status_path):
    with zipfile.ZipFile(zip_path) as z:
        version = z.read('.payload_version').decode('utf-8').strip()
    marker = os.path.join(base, '.payload_version')
    old = ''
    try:
        with open(marker, 'r', encoding='utf-8') as f:
            old = f.read().strip()
    except Exception:
        pass
    server_py = os.path.join(base, 'out', 'game_server', 'server.py')
    if old == version and os.path.isfile(server_py):
        return version

    _write_status(status_path, '解压服务端数据（首次约需数秒）…')
    print('[mobile] extracting payload %s -> %s' % (version, base), flush=True)
    os.makedirs(base, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(base)
    os.makedirs(os.path.join(base, 'out', 'game_server', 'data', 'players'), exist_ok=True)
    os.makedirs(os.path.join(base, 'logs'), exist_ok=True)
    with open(marker, 'w', encoding='utf-8') as f:
        f.write(version)
    print('[mobile] payload ready', flush=True)
    return version


def _watch_gateway(log_path, status_path):
    """等 server.py 打印网关监听成功，再把状态改成 running。"""
    deadline = time.time() + 180
    while time.time() < deadline:
        tail = ''
        try:
            size = os.path.getsize(log_path)
            with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
                f.seek(max(0, size - 16384))
                tail = f.read()
        except Exception:
            pass
        if 'tcp gateway listening' in tail:
            _write_status(status_path, 'running')
            return
        time.sleep(0.5)
    _write_status(status_path, 'error: 网关启动超时，查看日志')


def _run(base, status_path):
    global _running
    _running = True
    try:
        os.chdir(base)
        gs_dir = os.path.join(base, 'out', 'game_server')
        skel_dir = os.path.join(base, 'out', 'server_skel')
        sys.path.insert(0, gs_dir)
        sys.path.insert(1, skel_dir)

        os.environ['PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION'] = 'python'
        os.environ['PYTHONUNBUFFERED'] = '1'
        os.environ['GS_TCP_HOST'] = '127.0.0.1'
        os.environ['GS_BIND_HOST'] = '0.0.0.0'
        os.environ['GS_TCP_PORT'] = '11001'
        os.environ['GS_CTRL_PORT'] = '19999'
        os.environ['GS_CONFIG_DIR'] = os.path.join(base, 'out', 'config_json')

        log_dir = os.path.join(base, 'logs')
        os.makedirs(log_dir, exist_ok=True)
        gw_log = os.path.join(log_dir, 'game_server.log')
        try:
            os.remove(gw_log)
        except OSError:
            pass

        _write_status(status_path, '启动网关…')
        threading.Thread(target=_watch_gateway, args=(gw_log, status_path),
                         daemon=True, name='gateway-watch').start()

        print('[mobile] running server.py (cwd=%s)' % base, flush=True)
        runpy.run_path(os.path.join(gs_dir, 'server.py'), run_name='__main__')
    except SystemExit:
        print('[mobile] server exited', flush=True)
    except BaseException:
        traceback.print_exc()
        _write_status(status_path, 'error: Python 异常，详情见日志')
    finally:
        _running = False
        try:
            _write_status(status_path, 'stopped')
        except Exception:
            pass


def start(files_dir, payload_zip):
    """Java 侧入口。立即返回，服务端在后台线程中运行。"""
    if _running:
        print('[mobile] start ignored: server thread already running', flush=True)
        return False
    files_dir = str(files_dir)
    payload_zip = str(payload_zip)
    base = os.path.join(files_dir, 'server')
    status_path = os.path.join(files_dir, 'server_status.txt')
    log_path = os.path.join(files_dir, 'server.log')

    sys.stdout = _FileTee(log_path)
    sys.stderr = sys.stdout

    _write_status(status_path, '准备中…')
    print('===== OverField mobile server start %s =====' %
          time.strftime('%Y-%m-%d %H:%M:%S'), flush=True)

    _ensure_payload(payload_zip, base, status_path)

    t = threading.Thread(target=_run, args=(base, status_path),
                         daemon=True, name='overfield-server')
    t.start()
    return True


def is_running():
    return _running
