# QQ 协议端配置（LLBot / 旧版 NapCat 复用）

> NapCat 官方仓库已清空全部可下载的 Release，新装统一使用 **LLBot（LuckyLilliaBot）**。本机已有 NapCat 的仍可直接复用，历史配置归档保留在文末折叠区。

LLBot 负责把机器人小号 QQ 接入 OneBot v11 协议，并通过反向 WebSocket 连向 AstrBot（`ws://127.0.0.1:6199/ws`）。新版一键启动包（`dafeiyu-life-qq-win.zip` / `dafeiyu-life-qq-linux.tar.gz`）会自动下载、对齐 Token 并生成启动脚本。

## 两种运行模式

| 模式 | 原理 | 是否需要 Auth Token | 适用场景 |
|---|---|---|---|
| **`native`（默认）** | 桥接官方腾讯 QQNT 客户端（自动检测或校验下载） | **需要免费 Token**（[auth.luckylillia.com](https://auth.luckylillia.com)，微信注册申请 API） | 已有 QQ 的 Windows / Linux 桌面环境 |
| **`direct`（无头纯协议）** | 免装官方 QQ 客户端，纯协议直连 | 需要免费 Token（[auth.luckylillia.com](https://auth.luckylillia.com)） | 干净裸机、非管理员终端、无桌面 Linux 服务器 |

## 文件位置（一键包生成结构）

```
<RUNTIME_DIR>/llbot/
├── LuckyLillia.exe / LuckyLillia          ← LLBot 主程序
├── start-llbot.cmd / start-llbot.sh       ← 自动生成的启动脚本（含环境变量对齐）
└── bin/llbot/data/
    ├── dafeiyu_llbot_connection.json      ← 反向 WS 与账号连接清单
    ├── webui_token.txt                    ← WebUI 登录密码（127.0.0.1:3080）
    └── auth_token.txt                     ← 两种模式都要（从 auth.luckylillia.com 领取，微信注册申请 API）
```

脱敏示例配置见 [`../../config/llbot/dafeiyu_llbot_connection.example.json`](../../config/llbot/dafeiyu_llbot_connection.example.json)。

## 核心连接配置

LLBot 侧通过环境变量与 `dafeiyu_llbot_connection.json` 与 AstrBot 对齐：

```json
{
  "ws_reverse_url": "ws://127.0.0.1:6199/ws",
  "ws_reverse_token": "<与 AstrBot 一致的随机 Token>",
  "webui_port": 3080,
  "ntqq_mode": "native",
  "ntqq_qq_path": "",
  "ntqq_account": "<BOT_QQ>",
  "plugins": [
    "@luckylillia-dev/plugin-nt-protocol",
    "@luckylillia-dev/plugin-onebot11"
  ]
}
```

AstrBot 侧对应的 `config/astrbot/platform.json`（或 `cmd_config.json` 的 `platform` 节点）：

```json
{
  "id": "大肥鱼",
  "type": "aiocqhttp",
  "enable": true,
  "ws_reverse_host": "127.0.0.1",
  "ws_reverse_port": 6199,
  "ws_reverse_token": "<与 LLBot 完全一致>"
}
```

关键环境变量（已自动写入 `start-llbot.cmd` / `start-llbot.sh`）：
- `LLBOT_WEBUI_HOST=127.0.0.1`、`LLBOT_WEBUI_PORT=3080`
- `NTQQ_MODE=native`（或 `direct`）
- `ONEBOT_WS_REVERSE_URL=ws://127.0.0.1:6199/ws`（Docker 组网为 `ws://astrbot:6199/ws`）
- `ONEBOT_WS_REVERSE_TOKEN=<随机共享 Token>`
- `NTQQ_ACCOUNT=<BOT_QQ>`

## 常见坑与防风控

1. **路径带中文或空格**：`native` 模式拉起官方 QQ 时，路径含中文或空格会直接导致注入失败。运行目录死守纯英文无空格（例如 `D:\dafeiyu-runtime` 或 `~/dafeiyu-runtime`）。
2. **未填 Auth Token**：首次启动后打开自动弹出的 `http://127.0.0.1:3080`（密码见 `webui_token.txt`），填入从 `https://auth.luckylillia.com` 领取的免费 Token 再扫码；也可提前通过环境变量 `LLBOT_AUTH_TOKEN` 写入。
3. **两边 Token 不一致**：改完配置后直接运行 `./start.sh connect`（或 `start.bat` 选重新对齐），不要手动两头改。
4. **端口冲突**：默认占用 `6199`（AstrBot 反向 WS）与 `3080`（LLBot WebUI），启动前确认未被占用。
5. **频繁掉线 / 风控（`KickedOffLine`）**：
   - `astrbot_plugin_qzone` 默认 `cookie_ttl: 600`（10 分钟）会高频拉取 QQ 空间 Cookie，不用时直接禁用，用时把 `cookie_ttl` 调到 `21600`（6 小时）并将 `trigger.read_prob` 设为 `0`；
   - 开了代理软件（如 Clash）时，把 `127.0.0.1`、`QQ.exe` / `LuckyLillia` 和 `qq.com` 全部设为直连（`DIRECT`），避免小号 IP 频繁跳变；
   - Windows 电源休眠设为「从不」。

## 验证连接

运行 `./start.sh doctor --json`（Windows 用 `start.bat` 选体检），看到 **LLBot <-> AstrBot 连接对齐** 与 **AstrBot :6199** 均为 `PASS` 即连通。

---

<details>
<summary>旧版 NapCat 本地复用配置归档（官方 Release 已清空，仅供已有安装参考）</summary>

本机早期使用 `NapCat.52230.Shell`（内置 QQ 9.9.33-52230），脱敏配置保留在 [`../../config/napcat/config.redacted.json`](../../config/napcat/config.redacted.json) 与 [`../../config/napcat/quick-login.bat.redacted`](../../config/napcat/quick-login.bat.redacted)。

已有本机 NapCat 的用户，在一键启动包中传入 `--qq-backend napcat --napcat-dir <你的NapCat目录>` 即可自动复用并对齐反向 WS Token（`ws://127.0.0.1:6199/ws`、`heartInterval: 30000`、`reconnectInterval: 5000`）。注意 `napcat_protocol_<BOT_QQ>.json` 与 `onebot11_<BOT_QQ>.json` 不要同时开启两套重复连接，否则每条消息会被处理两次。

</details>
