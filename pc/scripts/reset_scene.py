# -*- coding: utf-8 -*-
"""把某个存档强制改回主城 9999 / 频道 514（黑屏、切图卡住时用）。

用法：
    python scripts\\reset_scene.py            # 最近修改的存档
    python scripts\\reset_scene.py 123456789    # 指定 UID

必须先停止游戏和服务端，再运行；脚本会先备份 .bak_scene_时间。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLAYERS = os.path.join(ROOT, "out", "game_server", "data", "players")


def pick_uid():
    if len(sys.argv) > 1:
        return sys.argv[1].strip()
    try:
        files = [f for f in os.listdir(PLAYERS)
                 if f.endswith(".json") and not f.startswith(("test", "probe", "diagprobe"))
                 and ".bak" not in f]
        if not files:
            return ""
        return max(files, key=lambda f: os.path.getmtime(os.path.join(PLAYERS, f)))[:-5]
    except OSError:
        return ""


def main():
    uid = pick_uid()
    if not uid:
        print("没找到存档；请先启动一次游戏，或手动指定 UID：")
        print("  python scripts\\reset_scene.py 你的UID")
        return 1
    path = os.path.join(PLAYERS, uid + ".json")
    if not os.path.isfile(path):
        print("存档不存在:", path)
        return 1
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
    except Exception as e:
        print("读存档失败:", e)
        return 1
    backup = path + ".bak_scene_" + time.strftime("%Y%m%d_%H%M%S")
    shutil.copy2(path, backup)
    d["scene_id"] = 9999
    d["channel_label"] = 514
    d["pos"] = None
    d["rot"] = None
    with open(path, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    print("已改回主城:", path)
    print("  场景 9999 / 频道 514 / 出生点清空")
    print("  备份:", backup)
    print("现在重新开房/加入，进游戏应该回到主城。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
