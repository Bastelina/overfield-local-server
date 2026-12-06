# OverField 本地服务端（PC + Android）

《开放空间 / OverField》的本地服务端源码，包含 PC 网关和 Android 独立服务端 App。
仅用于学习、单机与局域网研究，与游戏开发商/发行商无关。

> 本仓库**不包含**游戏客户端、游戏资源、配置表、按需补全包或存档。
> 没有配置表时服务端无法完整运行；请使用你自己合法拥有的游戏数据。

## 组成

- `pc/out/game_server/`：Python 3.12 网关服务端（登录、场景、任务、背包、抽卡、联机等 handlers）。
- `pc/out/server_skel/`：dispatch / 日志 / 协议服务模拟，以及服务端控制面板。
- `android/`：Chaquopy 独立服务端 App（Java 壳 + Python 运行时）。

## 架构

```text
游戏客户端
  ├─ dispatch 127.0.0.2:18881   ← dispatch_mock.py（本仓库）
  ├─ SDK      127.0.0.2:8888    ← 由客户端/本地环境提供（本仓库不含离线登录工具）
  ├─ log      127.0.0.2:21002   ← log_sink.py（本仓库）
  └─ gateway  127.0.0.2:11001   ← out/game_server/server.py（本仓库）
                                    └─ 控制面板 http://127.0.0.1:19999
```

Android 版把 `out/game_server`、`out/server_skel` 和配置表打成 payload，
由 Chaquopy 在 App 内运行，只接管 11001 网关。

## 运行前提

- Windows 10+ / Python 3.12（PC）
- `protobuf` 7.x（Python）
- 自备 `config_json`（游戏配置表）和 `analysis`（协议描述数据）
- 自备合法游戏客户端；本仓库不提供客户端、资源或按需补全包
- 资源配置：理论可以兼容所有服务器的资源

## PC 启动

```bat
cd pc
set PYTHONIOENCODING=utf-8
set GS_CONFIG_DIR=D:\path\to\config_json
python out\game_server\server.py
```

网关默认监听 `11001`，控制面板 `19999`。
需要模拟 dispatch / 日志服务时，另开终端：

```bat
python out\server_skel\dispatch_mock.py
python out\server_skel\log_sink.py
```

端口、联机角色等环境变量见源码。

## Android 构建

依赖：JDK 17、Android SDK 34、Gradle 8.9、Python 3.12、Chaquopy。
构建机需保证 `python` 在 `PATH`（Chaquopy 会使用它）；不要把本机 Python
绝对路径写进 `build.gradle`。

1. 保持 `pc/` 目录结构，准备 `pc/out/config_json`（不随仓库提供）。
2. 生成 payload：

   ```bat
   cd android
   python tools\build_payload.py
   ```

3. 编译 APK：

   ```bat
   gradle assembleDebug
   ```

产物：`android/app/build/outputs/apk/debug/app-debug.apk`。
`android/app/src/main/assets/server_payload.zip` 由脚本生成，已在 `.gitignore` 中忽略。
App 只接管 11001；游戏客户端的 dispatch / SDK / log 仍由客户端进程提供。

## 目录

```text
pc/out/game_server/     网关与业务 handlers
pc/out/server_skel/     dispatch / log 模拟
pc/scripts/             服务端管理脚本
android/                Android 服务端工程
```

## 许可证

MIT，见 [LICENSE](LICENSE)。第三方组件见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
MIT 只覆盖本仓库中作者编写的代码，不覆盖游戏素材、商标或第三方库。

## 免责声明

- 本项目与《开放空间 / OverField》的开发商、发行商无关。
- 不提供、不分发游戏客户端、游戏资源、配置表或按需补全包。
- 使用者必须自行拥有合法的游戏副本；本项目定位为学习/单机研究，不建议用于商业运营或对公众提供服务。
- 代码按“游戏现状”提供，不提供任何担保；使用风险自负。
- 仓库默认不包含任何绕过登录/验证的客户端工具。

## 喵喵喵喵喵
- 这游戏反作弊和加密堪比滚木，资源随便解解就出来了
- 需要PC或者安卓游戏资产的可以进群
- 我没有任何群
- 这个仓库的作用也是堪比滚木，最吃技术的地方我都没开源
