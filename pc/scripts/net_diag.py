# -*- coding: utf-8 -*-
"""联机网络诊断（房主/加入方都能跑，不需要管理员）。

用法：
    python scripts\\net_diag.py host
    python scripts\\net_diag.py join 192.168.x.x
    python scripts\\net_diag.py join 192.168.x.x 服务器密码

host：
  - 本机 IPv4
  - live_gateway.log 里实际监听的地址（0.0.0.0 还是 127.0.0.1）
  - 11001 / 18881 / 19999 / 11002 是否在监听
  - Windows 防火墙规则是否存在
  - 最近网关/调度日志

join：
  - 本机用哪个源 IP 去连房主
  - 房主 11001 / 11002 的 TCP 连通性和失败类型（超时/拒绝）
  - 填了密码时顺便试一次 /register
  - 给出“连不上”的最可能原因
"""
from __future__ import annotations

import http.client
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGS = os.path.join(ROOT, "logs")
CREATE_NO_WINDOW = 0x08000000


def local_ips():
    ips = []
    try:
        out = subprocess.run(["ipconfig"], capture_output=True, timeout=10,
                             creationflags=CREATE_NO_WINDOW).stdout
        text = ""
        for enc in ("mbcs", "utf-8", "gbk"):
            try:
                text = out.decode(enc)
                break
            except Exception:
                text = ""
        if not text:
            text = out.decode("utf-8", "replace")
        for line in text.splitlines():
            if "IPv4" not in line or ":" not in line:
                continue
            ip = line.split(":", 1)[1].strip().split()[0]
            if re.match(r"^\d+\.\d+\.\d+\.\d+$", ip):
                ips.append(ip)
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return list(dict.fromkeys(ips))


def source_ip_for(host, port=11001):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((host, port))
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def tcp_check(host, port, timeout=3.0):
    start = time.time()
    try:
        with socket.create_connection((host, int(port)), timeout):
            return True, int((time.time() - start) * 1000), ""
    except socket.timeout:
        return False, int((time.time() - start) * 1000), "超时"
    except ConnectionRefusedError:
        return False, int((time.time() - start) * 1000), "连接被拒绝"
    except OSError as e:
        return False, int((time.time() - start) * 1000), str(e)


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), 0.4):
            return True
    except OSError:
        return False


def listen_bind(port=11001):
    """netstat 实际 bind 地址；比翻日志可靠。"""
    try:
        out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                             errors="replace", timeout=8,
                             creationflags=CREATE_NO_WINDOW).stdout
    except Exception:
        return ""
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[0].upper() != "TCP":
            continue
        local = parts[1]
        if not local.endswith(":" + str(port)):
            continue
        if "LISTENING" not in line.upper():
            continue
        return local.rsplit(":", 1)[0]
    return ""


def tail(path, lines=80):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()[-lines:]
    except OSError:
        return []


def firewall_rule():
    try:
        r = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule",
             "name=OverField Local Server"],
            capture_output=True, text=True, errors="replace", timeout=10,
            creationflags=CREATE_NO_WINDOW)
        return r.returncode == 0
    except Exception:
        return False


def bind_line():
    path = os.path.join(LOGS, "live_gateway.log")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            data = f.read()
    except OSError:
        return ""
    for line in reversed(data.splitlines()):
        if "tcp gateway listening" in line or "game_server starting" in line:
            return line
    return ""


def host_report():
    print("== 房主侧诊断 ==")
    ips = local_ips()
    print("本机 IPv4:", ", ".join(ips) or "(没读到)")
    line = bind_line()
    bind = listen_bind(11001)
    print("网关监听:", ("%s:11001 (netstat)" % bind) if bind else (line or "(没有启动记录)"))
    if bind:
        lan = bind not in ("127.0.0.1", "[::1]", "[::]")
    else:
        lan = (bool(re.search(r"tcp (0\.0\.0\.0|\d+\.\d+\.\d+\.\d+):11001", line))
               and "127.0.0.1:11001" not in line)
    print("局域网可连:", "是" if lan else ("否" if (bind or line) else "未知"))
    ports = {}
    for port, name in ((11001, "游戏网关"), (18881, "调度 mock"),
                       (19999, "控制面板"), (11002, "公网注册")):
        ports[port] = port_open(port)
        print("  %-8s %-6s %s" % (name, port, "LISTEN" if ports[port] else "未监听"))
    print("防火墙规则:", "存在" if firewall_rule() else "不存在")
    try:
        d = json.loads(urllib.request.urlopen(
            "http://127.0.0.1:19999/api/status", timeout=1.5).read().decode("utf-8"))
        srv = d.get("server") or {}
        print("服务端: role=%s build=%s tcp_host=%s" % (
            srv.get("role", "?"), srv.get("build", "旧版"), srv.get("tcp_host", "?")))
        sessions = d.get("sessions") or []
        if sessions:
            print("在线会话:")
            for x in sessions:
                print("  uid=%s name=%s scene=%s/%s player_id=%s peers=%s ready=%s logged=%s" % (
                    x.get("uid"), x.get("name"), x.get("scene"), x.get("channel"),
                    x.get("player_id"), x.get("peers"), x.get("scene_ready"),
                    x.get("logged_in")))
            if len({(x.get("scene"), x.get("channel")) for x in sessions}) > 1:
                print("  ⚠ 在线玩家不在同一个场景/频道，互相看不到。")
        else:
            print("在线会话: 无（房主游戏还没登录进世界，或连到了别的服务端）")
    except Exception as e:
        print("控制面板: 不可达 (%r) — 可能是旧服务端/没启动" % (e,))
    print()
    gw = tail(os.path.join(LOGS, "live_gateway.log"), 12)
    if gw:
        print("-- 网关最近日志 --")
        print("\n".join(gw))
    dp = tail(os.path.join(LOGS, "live_dispatch.log"), 8)
    if dp:
        print("-- 调度最近日志 --")
        print("\n".join(dp))
    print()
    print("判断:")
    if not ports.get(11001):
        print("  网关没在监听：服务端没启动，或启动失败。")
    elif not lan:
        print("  11001 只监听了 127.0.0.1，朋友一定连不上。")
        print("  请在启动器 WebUI 左侧选「联机开房」，不要用「单机模式」。")
    elif not firewall_rule():
        print("  11001 已监听；没找到启动器加的防火墙规则（不一定是问题，Radmin/局域网有时可直接连）。")
        print("  如果另一台机器 11001 超时，再手动允许 Python 或 TCP 11001。")
    else:
        print("  房主侧看起来正常。把本机与朋友同网段的 IPv4 发给朋友。")


def join_report(host, password=""):
    print("== 加入方诊断 ==")
    print("目标房主:", host)
    print("本机 IPv4:", ", ".join(local_ips()) or "(没读到)")
    src = source_ip_for(host)
    print("实际源 IP:", src or "(路由不可达)")
    if host in ("127.0.0.1", "localhost"):
        print("注意: 你在连本机 127.0.0.1，联机加入应该填房主的局域网 IP。")
    ok11001, ms, err = tcp_check(host, 11001)
    print("11001 游戏网关: %s%s" % ("OK" if ok11001 else "失败", " (%dms)" % ms))
    if not ok11001:
        print("  原因:", err)
    ok11002, ms2, err2 = tcp_check(host, 11002)
    print("11002 公网注册: %s%s" % ("OK" if ok11002 else "失败", " (%dms)" % ms2))
    if not ok11002:
        print("  原因:", err2)
    if password and ok11002:
        try:
            c = http.client.HTTPConnection(host, 11002, timeout=5)
            body = json.dumps({"password": password})
            c.request("POST", "/register", body, {"Content-Type": "application/json"})
            r = c.getresponse()
            print("密码注册:", r.status, r.read().decode("utf-8", "replace")[:200])
            c.close()
        except Exception as e:
            print("密码注册: 异常", repr(e))
    print()
    print("判断:")
    if not ok11001:
        if err == "连接被拒绝":
            print("  房主机器上的 11001 没有对外开放（服务端没开，或只监听了 127.0.0.1）。")
            print("  让房主跑 `python scripts\\net_diag.py host` 确认“局域网可连: 是”。")
        elif err == "超时":
            print("  11001 超时：不在同一网段、房主防火墙拦截、路由器开了 AP 隔离，或房主 IP 填错。")
        else:
            print("  检查房主 IP、双方网段和防火墙。")
    elif not ok11002 and password:
        print("  11001 通但 11002 不通：公网模式需要在路由器/防火墙放行 TCP 11002。")
    else:
        print("  网络层看起来能到房主。若游戏仍提示连不上，检查 logs\\live_dispatch.log 的 gate 地址，")
        print("  以及房主 logs\\live_gateway.log 最近有没有 connection from 你的 IP。")


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "join":
        if len(sys.argv) < 3:
            print("用法: python scripts\\net_diag.py join <房主IP> [服务器密码]")
            return 2
        join_report(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
        return 0
    host_report()
    return 0


if __name__ == "__main__":
    sys.exit(main())
