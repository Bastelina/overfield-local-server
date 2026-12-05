# -*- coding: utf-8 -*-
"""重启本机 game_server（控制面板房主按钮调用）。

父进程先返回 HTTP 响应，再在 1 秒后退出；本脚本等父 PID 消失后，
用同一套环境变量重新启动 out/game_server/server.py，所以端口、host/join
角色和公网配置都会保留。

不要直接手动运行；由 server.py 的 /api/restart_server 启动。
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(ROOT, "logs", "restart_server.log")
DETACHED = 0x00000008
NEW_GROUP = 0x00000200


def log(msg):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")


def pid_alive(pid):
    try:
        r = subprocess.run(["tasklist", "/FI", "PID eq %d" % int(pid), "/NH"],
                           capture_output=True, text=True, errors="replace", timeout=5)
        out = (r.stdout or "").strip()
        return str(int(pid)) in out
    except Exception:
        return False


def main():
    if len(sys.argv) < 3:
        log("usage: restart_server.py <parent_pid> <server.py>")
        return 2
    parent = int(sys.argv[1])
    server = sys.argv[2]
    python = sys.executable
    deadline = time.time() + 15
    while time.time() < deadline and pid_alive(parent):
        time.sleep(0.25)
    # 给 Windows 一点时间释放监听端口
    time.sleep(0.6)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        logf = open(LOG, "ab", buffering=0)
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        subprocess.Popen([python, server], cwd=ROOT, env=env,
                         stdin=subprocess.DEVNULL, stdout=logf,
                         stderr=subprocess.STDOUT,
                         creationflags=DETACHED | NEW_GROUP, close_fds=True)
        log("restarted server pid parent=%d" % parent)
        return 0
    except Exception as e:
        log("restart failed: %r" % (e,))
        return 1


if __name__ == "__main__":
    sys.exit(main())
