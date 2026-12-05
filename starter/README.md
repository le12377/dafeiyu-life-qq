# 大肥鱼一键启动包（Windows & Linux）

无需手抄十章文档、无需手动对 JSON / Token / 端口。本启动包用纯 Python 标准库实现（零第三方依赖），自动检测本机系统、显卡、CUDA/Vulkan、已有安装与网络环境，一键完成 **AstrBot + NapCat + NVIDIA（免费 API & GPU/CUDA 适配）+ ComfyUI（MOSS-Image）+ Breeze-TTS-2 + Ollama（bge-m3）** 的模块化本地部署、自动连接、按序启停与全链路体检。

---

## 快速上手（3 步）

### Windows
- **新手极速菜单（推荐小白，零前置软件）**：直接双击仓库根目录的 `start.bat` → 选 `[1] 新手极速一键部署`（只问 3 个问题，装完自动打开浏览器扫码页与后台）
- **命令行（PowerShell）**：
  ```powershell
  .\start.ps1 detect            # 1. 自动检测环境与硬件，给出推荐组合
  .\start.ps1 setup --beginner  # 2. 新手 3 问极速部署（或 .\start.ps1 setup 自定义勾选全部组件）
  .\start.ps1 start             # 3. 按依赖顺序一键启动全部服务（桌面环境自动打开浏览器）
  .\start.ps1 doctor            # 4. 全链路体检（含 API / 端口 / 音色 / 模型核验）
  ```

### Linux
```bash
chmod +x start.sh dafeiyu.py   # 首次如无执行权限可运行
./start.sh                     # 交互式菜单（选 [1] 新手极速一键部署）
./start.sh detect              # 1. 自动检测系统 / glibc / Docker / GPU / Vulkan
./start.sh setup --beginner    # 2. 新手极速部署（或 ./start.sh setup 自定义组件）
./start.sh start --no-browser  # 3. 一键启动（支持 Docker Compose 或裸机 uv）
./start.sh doctor              # 4. 全链路体检
```

> **真正零前置软件**：未装 Python 时 `start.ps1` / `start.sh` 自动引导 `uv` + 独立 Python 3.12；未装 Git 时自动改为下载 GitHub 官方源码 `.zip` 压缩包；未装 Ollama 时默认使用内置绿色版 `llama-server` + `bge-m3`。

---

## 组件清单（全部可选，自由组合）

| 组件 | 开关参数 | 端口 | 本地部署与自动连接内容 | 硬件建议 |
|---|---|---|---|---|
| **AstrBot** | `--astrbot` / `--no-astrbot` | `6185` / `6199` | Windows/Linux 原生 `uv` + Python 3.12 自动部署（或 Linux Docker），自动装入 **5 个仓库内置修复插件**，自动写入白名单/管理员安全策略与 **3,431 字大肥鱼人设** | 任意 x64 |
| **LLBot (新用户默认)** | `--qq-backend llbot` / `--llbot` | `3080` | 针对 NapCat 归档新增的官方活跃 OneBot v11 协议端（`LuckyLilliaDev/LuckyLilliaBot`，自动下载并校验 SHA-256）；**默认启用 `native` 官方 QQ 桥接模式**，自动检测或从腾讯官方下载安装 QQNT（Windows SHA-256 / Linux `.deb` SHA-512 / Linux Docker 自动构建 `Dockerfile.llbot-nativeqq`）并写入 `NTQQ_MODE=native`、`NTQQ_QQ_PATH`、`nativeqq_config.json` 自动连接 AstrBot；也支持 `--llbot-mode direct` 切换无头纯协议 | 任意 x64 / ARM64 |
| **NapCat (本机复用)** | `--qq-backend napcat` / `--napcat` | `6099` | 自动扫描复用已有 NapCat、解压自备 OneKey 压缩包或生成 Linux Docker Compose；自动同步 `onebot11_<BOT_QQ>.json` 与 AstrBot 反向 WS Token、`heartInterval: 30000`、`reconnectInterval: 5000`、`autoTimeSync: true` | 任意 x64 |
| **NVIDIA** | `--nvidia-api` / `--no-nvidia-api` | — | **双能力**：① 自动配置 NVIDIA 官方免费 API（`build.nvidia.com`，免绑卡，40 次/分、1 万次/天），同时接入 `nemotron-3-ultra-550b`（对话）和 `nemotron-3.5-super-vl-120b`（视觉）；② 自动探测本机 NVIDIA GPU / 显存 / CUDA 版本，为 ComfyUI 自动匹配 `cu128/cu126/cu124/cu121/cu118` PyTorch 轮子 | API 零硬件要求；GPU 自动识别 |
| **DeepSeek** | `--deepseek-api` / `--no-deepseek-api` | — | 可选接入 DeepSeek API，与 NVIDIA 免费 API 自动配置主备故障切换（`fallback_provider_ids`） | 零硬件要求 |
| **Breeze-TTS-2** | `--breeze` / `--no-breeze` | `8137` | 自动拉取 `HoppouAI/Breeze-TTS-2.cpp` 最新 Windows/Linux Vulkan 预编译包 + 从 HuggingFace/`hf-mirror.com` 下载 `q8_0` 或 `q4_k` GGUF；生成带 `cd bin` 绝对路径的启动脚本；自动配置 AstrBot TTS 与 `tts_wav_fix`/`local_media_uri` 补丁；提供一键 `clone-voice` 音色克隆 | Vulkan 显卡 ≥ 3–4.5 GB 显存（无独显自动退回 CPU） |
| **ComfyUI** | `--comfyui` / `--no-comfyui` | `8188` | 自动克隆 ComfyUI + `uv` 建独立 Python 3.12 匹配本机 CUDA 的 PyTorch 环境；创建 `shared-models` 共享目录并写 `extra_model_paths.yaml`；可选一键下载 MOSS-Image 三个 `safetensors`（12.1 GB，支持断点续传与 `hf-mirror.com`）；自动安装并配置 `astrbot_plugin_anima_master` + `moss_t2i_api.json` | 推荐 NVIDIA 显卡 ≥ 8 GB 显存、剩余磁盘 ≥ 35 GB |
| **本地向量记忆** | `--embedding` / `--ollama` (`--embedding-backend llama-server\|ollama`) | `11434` | **默认免装 Ollama**：自动下载绿色版 `llama-server`（`ggml-org/llama.cpp`，支持 Win/Linux x64 & ARM64）+ SHA-256 校验的 `bge-m3-Q4_K_M.gguf`（约 418 MB，国内优先 ModelScope CDN、自动回退 HF，可选 `q8_0`/`fp16`），自动安装并预装 `astrbot_plugin_livingmemory` 依赖；Windows 下自动检查并更新 VC++ 14.40+ 运行库；也支持 `--embedding-backend ollama` 复用本机 Ollama | 内存 ≥ 4 GB（CPU 即可运行） |

---

## 环境自动检测覆盖项（`detect`）

运行 `python dafeiyu.py detect`（AI Agent 可加 `--json`）会自动检测：
- **操作系统与运行库**：Windows 版本 / PowerShell / VC++ 2015–2022 运行库（Breeze 必需）；Linux 发行版 / `glibc` 版本（校验 Breeze 所需的 `>= 2.35`）。
- **硬件与显卡**：CPU 核数、内存、目标盘剩余空间、路径纯英文无空格检查（防 NapCat 注入 / Breeze DLL 加载失败）、NVIDIA GPU 型号/驱动/显存/CUDA 版本、AMD/Intel 显卡、Vulkan 可用性、Docker NVIDIA Runtime。
- **软件环境**：`python`、`uv`、`git`、`node`、`docker` / `docker compose`、`ollama`、`ffmpeg`。
- **端口与已有实例**：扫描 `6185 / 6199 / 6099 / 8137 / 8188 / 11434` 是否空闲或已运行对应服务，并自动发现本机已有 AstrBot / NapCat / ComfyUI / Breeze 安装目录。
- **网络与代理**：自动探测 GitHub、HuggingFace 与 `hf-mirror.com` 连通性并推荐镜像；检测系统代理环境变量并提示将 `127.0.0.1 / QQ.exe / qq.com` 设为直连（防掉线与本地服务超时）。

---

## 常用命令行速查（支持脚本与 AI Agent 全自动执行）

```bash
# 1. 环境探测（人类可读 / JSON）
python dafeiyu.py detect
python dafeiyu.py detect --json

# 2. 按自动推荐档位非交互部署（推荐用环境变量传入 API Key，避免暴露在进程命令行）
# Linux/macOS: export NVIDIA_API_KEY="<你的nvapi-密钥>"
# PowerShell : $env:NVIDIA_API_KEY = "<你的nvapi-密钥>"
python dafeiyu.py setup --non-interactive --profile auto \
  --runtime-dir D:\dafeiyu-runtime \
  --owner-qq <你的主QQ> --bot-qq <小号QQ>

# 3. 全本地完整版（AstrBot + NapCat + NVIDIA免费API + Breeze + ComfyUI + Ollama）
python dafeiyu.py setup --non-interactive --profile full-local --download-models \
  --owner-qq <你的主QQ> --bot-qq <小号QQ>

# 4. 仅轻量聊天版（无显卡 / VPS 推荐）
python dafeiyu.py setup --non-interactive --profile minimal \
  --owner-qq <你的主QQ> --bot-qq <小号QQ>

# 5. 随时新增/开关组件并重新对齐所有连接配置（幂等安全，不覆盖已有密码与额外配置）
python dafeiyu.py connect --breeze --comfyui

# 6. 克隆本地音色（自动切到 bin 目录并用绝对路径，避开 --voices-dir 相对路径坑）
python dafeiyu.py clone-voice --ref-audio voice_sample.wav \
  --ref-text "你好呀，今天天气真好。我们一起出去走走吧？" --voice-id dafeiyu

# 7. 服务生命周期管理（setup/connect 后会自动记住自定义 --runtime-dir，后续命令可省略）
python dafeiyu.py start                         # 按依赖顺序一键启动全部已启用服务
python dafeiyu.py start --only breeze,comfyui   # 仅启动指定服务
python dafeiyu.py status                        # 查看实时状态、PID、端口探活
python dafeiyu.py doctor                        # 全链路体检（含 API 在线测活与向量维度校验）
python dafeiyu.py sync-persona                  # 手动把 3431 字大肥鱼人设写入 data_v4.db
python dafeiyu.py stop                          # 平滑停止所有已托管服务
```

Bundled plugin directories are preserved by default. To intentionally replace one, add `--overwrite-bundled-plugins` to `setup` or `connect`; the old directory is backed up as `<plugin-name>.dafeiyu-backup` (with a numeric suffix if needed).

---

## 关于 QQ 协议端双后端（NapCat 归档后的自动方案）

`NapNeko/NapCatQQ` 官方 GitHub Releases 已于 2026 年 11 月归档。为确保**老用户零迁移成本、新用户依然一键开箱即用**，本启动包内置双协议端自动选择（`--qq-backend auto|llbot|napcat`）：

1. **新用户默认（`llbot` — LuckyLilliaBot，默认 `native` 模式）**：自动从 [LuckyLilliaDev/LuckyLilliaBot](https://github.com/LuckyLilliaDev/LuckyLilliaBot) 官方 Releases 下载对应平台包并校验 SHA-256，同时**自动检测本机官方 QQNT；若未安装则自动从腾讯官方 CDN 下载安装并校验哈希**（Windows 自动静默安装官方 QQNT 并通过 SHA-256 校验；Linux 自动下载官方 `.deb` 并通过 SHA-512 校验；Linux Docker 模式自动生成 `Dockerfile.llbot-nativeqq` 打包官方 QQ + LLBot）。随后自动写入 `NTQQ_MODE=native`、`NTQQ_QQ_PATH`、`nativeqq_config.json` 并加载 `@luckylillia-dev/plugin-nt-protocol` 与 `@luckylillia-dev/plugin-onebot11` 对齐 AstrBot 反向 WebSocket Token（如偏好无头纯协议可加 `--llbot-mode direct`）。首次登录需前往 [auth.luckylillia.com](https://auth.luckylillia.com) 获取免费 Auth Token（通过环境变量 `LLBOT_AUTH_TOKEN` 传入或启动后在 WebUI `:3080` 填入）。
2. **本机已有 NapCat 可选复用（`--qq-backend napcat`）**：若本机已探测到现成 NapCat 目录（如 `NapCat.52230.Shell`），选择 `napcat` 会直接复用并自动对齐 Token；也可通过 `--napcat-dir`、`--napcat-archive`（解压自备 OneKey 压缩包）或 `--deploy-mode docker --napcat-image` 接入。

---

## 安全与脱敏隔离

- 所有真实 API Key、QQ 号、自动生成的 OneBot Token、模型权重、数据库和运行日志**全部隔离在运行目录（默认 `dafeiyu-runtime/`，已加入 `.gitignore`，且启动包会自动在运行目录内写入保护性 `.gitignore` 与 POSIX `0700`/`0600` 权限）**，绝不污染 Git 仓库。
- **Fail-Closed 安全默认**：始终开启 AstrBot 白名单（即使暂未填主人 QQ 也不放行陌生人），锁定普通成员电脑操作权限（`computer_use_require_admin: true`），首次登录强制修改初始密码；Linux Docker 模式下宿主机 Breeze / ComfyUI / Ollama 默认只监听在独立私有网桥网关（`172.30.240.1`），绝不裸露到公网 `0.0.0.0`。
- 仓库内所有源码与模板均已通过 `skill/dafeiyu-life/scripts/check_no_secrets.py --strict` 检查。
