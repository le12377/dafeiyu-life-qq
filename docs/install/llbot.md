# 安装 QQ 协议端（LLBot，替代已清空的 NapCat）

> NapCat 官方发布页（`NapNeko/NapCatQQ`）已清空可下载的 Release，新装一律使用 **LLBot（LuckyLilliaBot）**。本机已有 NapCat 的仍可通过 `--qq-backend napcat` 直接复用，历史安装记录保留在文末折叠区。

LLBot 负责把机器人小号 QQ 接入 OneBot v11 接口，默认通过一键启动包自动装好并连线 AstrBot，无需手动拼配置。

## 0. 官方地址

| 用途 | 地址 |
|---|---|
| **LLBot 仓库主页** | https://github.com/LuckyLilliaDev/LuckyLilliaBot |
| **LLBot 发布页** | https://github.com/LuckyLilliaDev/LuckyLilliaBot/releases |
| **免费 Auth Token（两种模式都要，微信注册申请 API）** | https://auth.luckylillia.com |

## 1. 推荐装法：直接走一键启动包

下载本仓发布的 `dafeiyu-life-qq-win.zip`（Windows）或 `dafeiyu-life-qq-linux.tar.gz`（Linux），解压到**纯英文、无空格**路径后执行：

- **Windows**：双击 `start.bat` → 选 `[1] 新手极速一键部署`
- **Linux**：运行 `./start.sh` → 选 `[1] 新手极速一键部署`（或全自动命令 `./start.sh setup --non-interactive --beginner --llbot-mode direct --owner-qq <主QQ> --bot-qq <小号QQ>`）

一键包会自动完成：
1. 按当前平台从官方 Release 拉取对应预编译包（`LuckyLillia-CLI-win-x64.zip` / `LuckyLillia-CLI-linux-x64.zip` / `LuckyLillia-CLI-linux-arm64.zip`）；
2. `native` 模式下自动检测或校验下载官方腾讯 QQNT 客户端（SHA-256 / SHA-512 校验）；
3. 生成与 AstrBot 共享的反向 WS Token（`ws://127.0.0.1:6199/ws`）、WebUI 密码（`:3080`）与启动脚本。

## 2. 模式选择

- **`native`（默认）**：桥接官方 QQNT 客户端，直接在 QQ 客户端扫码登录小号；首次使用也要先领免费 Auth Token（去 `https://auth.luckylillia.com` 微信注册申请 API），在 `setup` 时填入或启动后在自动弹出的 `http://127.0.0.1:3080` 页面里填入。
- **`direct`（无头纯协议）**：免装官方 QQ 客户端，零 UAC 弹窗，适合干净裸机和无桌面 Linux 服务器。前往 `https://auth.luckylillia.com` 领取免费 Auth Token，在 `setup` 时填入或启动后在自动弹出的 `http://127.0.0.1:3080` 页面里填入并扫码。

## 3. Linux 慢网提示

在较慢网络环境下，`native` 模式安装 Linux 版 QQ 时 `apt-get update` 超出 180 秒超时会中断。遇到这种情况，手动用 `dpkg -i` 装完已下载的 `.deb` 包，再执行 `./start.sh connect` 重新对齐即可，或直接切 `--llbot-mode direct` 跳过 QQ 客户端安装。

## 4. 首次扫码与验证

1. 执行 `./start.sh start`（Windows 双击 `start.bat` 选启动服务）；
2. 在官方 QQ 客户端（`native` 模式）或自动打开的 `http://127.0.0.1:3080`（`direct` 模式）用**机器人小号 QQ** 扫码登录；
3. 运行 `./start.sh doctor --json`，确认 LLBot 与 AstrBot 连接对齐为 `PASS`。

详细连接参数、环境变量与防风控调优见 [../llbot/README.md](../llbot/README.md)。

---

<details>
<summary>旧版 NapCat 历史安装记录（官方 Release 已清空，仅供已有安装复用参考）</summary>

本机早期使用 `NapCat.Shell.Windows.OneKey.zip`（内置 QQ `9.9.33-52230`），解压至纯英文路径后运行 `NapCatInstaller.exe` 并通过 `napcat.bat` / `napcat.quick.bat` 启动。

若本机仍保留着可用的 NapCat 目录，运行一键启动包时传入 `--qq-backend napcat --napcat-dir <你的NapCat目录>` 即可自动接管并对齐反向 WebSocket Token，无需重装。

</details>
