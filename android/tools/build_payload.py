# -*- coding: utf-8 -*-
"""把 PC 本地服的可移植部分打成一个 zip，作为 APK 的 asset。

用法: python build_payload.py
输出: app/src/main/assets/server_payload.zip
"""
import os
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
SRC = os.path.join(os.path.dirname(PROJECT), 'pc')
DST = os.path.join(PROJECT, 'app', 'src', 'main', 'assets', 'server_payload.zip')

# (源相对路径, 是否必需)
INCLUDES = [
    ('out/game_server', True),
    ('out/config_json', False),      # 由使用者自备，不随仓库发布
    ('out/analysis', False),
    ('out/msgid_table_full.csv', False),
    ('out/server_skel', True),
    ('profile', False),
]
EXCLUDE_DIRS = {'__pycache__', 'data', 'logs', '.git', 'webui'}
EXCLUDE_EXT = {'.pyc', '.pyo', '.pyd', '.so'}
EXCLUDE_NAMES = {
    'desktop.ini', 'Thumbs.db',
    'pcsdk_mock.py', 'pcsdk_stub.cs', 'pcsdk_stub.exe',
    'auto_click.py', 'launcher.py', 'launcher_helper.py',
    'open_webui.py', 'webui.py',
}


def iter_files(path, rel):
    if os.path.isfile(path):
        yield path, rel
        return
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        for name in files:
            if name in EXCLUDE_NAMES:
                continue
            if os.path.splitext(name)[1].lower() in EXCLUDE_EXT:
                continue
            full = os.path.join(root, name)
            arc = os.path.join(rel, os.path.relpath(full, path)).replace(os.sep, '/')
            yield full, arc


def main():
    version = time.strftime('%Y%m%d-%H%M%S')
    os.makedirs(os.path.dirname(DST), exist_ok=True)
    tmp = DST + '.tmp'
    count = 0
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr('.payload_version', version)
        for rel, required in INCLUDES:
            p = os.path.join(SRC, rel)
            if not os.path.exists(p):
                if required:
                    raise SystemExit('missing: ' + p)
                continue
            for full, arc in iter_files(p, rel):
                z.write(full, arc)
                count += 1
        z.writestr('scripts/.keep', '')
        z.writestr('out/game_server/data/players/.keep', '')
        z.writestr('logs/.keep', '')
    os.replace(tmp, DST)
    print('payload: %s  files=%d  zip=%.1fMB  version=%s' % (
        DST, count, os.path.getsize(DST) / 1048576.0, version))


if __name__ == '__main__':
    main()
