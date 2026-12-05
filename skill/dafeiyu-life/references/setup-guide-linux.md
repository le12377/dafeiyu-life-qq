# Linux 部署指南（Docker Compose）

> 说明：原作者的 12 天实测数据是在 Windows 上跑出来的；本指南将完全相同的 **AstrBot + NapCat + DeepSeek + LivingMemory + 3431 字人设 + 3 个随包修复插件** 架构，适配到官方推荐的 Linux Docker Compose 部署方式（`soulter/astrbot:latest` + `mlikiowa/napcat-docker:latest`）。

## 前提条件

- **Linux x64**（Ubuntu / Debian / 云服务器 VPS），已安装 Docker Engine 与 Docker Compose v2。
- **磁盘空间**：选 **Option A（云端生图与语音）** 预留约 **20 GB**；选 **Option B（本机 GPU 模型）** 预留约 **35 GB** + 8 GB+ 显存 NVIDIA 显卡（需装好 `nvidia-container-toolkit` 或在宿主机跑 ComfyUI / Breeze）。
- **端口**：`6185`（AstrBot 后台）、`6199`（OneBot v11 反向 WS）、`6099`（NapCat WebUI）、`11434`（Ollama 向量）；若走 Option B 本机模型，另需 `8137`、`8188`。

## 第 1 步 · 启动 AstrBot 与 NapCat 容器

```bash
mkdir -p ~/dafeiyu-bot && cd ~/dafeiyu-bot
cp /path/to/dafeiyu-life/assets/config-templates/docker-compose.linux.yml docker-compose.yml
docker compose up -d
```

查看初始化信息：

```bash
docker logs astrbot   # 记下初次随机生成的后台密码
docker logs napcat    # 获取 NapCat WebUI 登录地址 / token / 扫码信息
```

> 安全提示：`docker-compose.linux.yml` 默认把 `6185`、`6199`、`6099` 绑定在 `127.0.0.1`。如果是远程 VPS，请通过 SSH 端口转发访问后台，不要直接对公网暴露无鉴权管理端口：
> `ssh -L 6185:127.0.0.1:6185 -L 6099:127.0.0.1:6099 user@your-server-ip`

## 第 2 步 · 绑定 OneBot v11 与防掉线设置

1. 登录 **AstrBot 后台**（`http://127.0.0.1:6185`）→ 左侧「机器人」→ 创建机器人 → 平台选 **OneBot v11**：
   - 反向 WebSocket 主机填 **`0.0.0.0`**（容器内监听所有网卡），端口 **`6199`**。
2. 登录 **NapCat WebUI**（`http://127.0.0.1:6099`），先用小号扫码登录，再进「网络配置 → 新建 → WebSockets 客户端」：
   - 启用：`true`
   - URL：**`ws://astrbot:6199/ws`**（同 Docker 网络直接填服务名 `astrbot`，**不要**填 `127.0.0.1`）
   - 心跳间隔（`heartInterval`）：**`30000`**
   - 重连间隔（`reconnectInterval`）：**`5000`**
3. 在 AstrBot 后台「数据与日志」看到 `aiocqhttp(OneBot v11) 适配器已连接`，并在 QQ 里测试纯文字对话通畅后，再继续下一步。

## 第 3 步 · 配置本地向量服务（`bge-m3`，免装 Ollama 或使用 Ollama）

**方案 1（推荐，免装 Ollama，约 418 MB / 内存 ~590 MB）：** 使用绿色版 `llama-server`（`ggml-org/llama.cpp` Ubuntu x64/ARM64 预编译包，解压需保留同目录 `libllama.so*` 符号链接）+ `gpustack/bge-m3-GGUF`（`bge-m3-Q4_K_M.gguf`，国内优先 ModelScope CDN 并校验 SHA-256）：

```bash
# 最小化 Ubuntu/Debian 云镜像通常未预装 OpenMP 运行库，需先安装 libgomp1（一键包 setup 会自动补齐）：
sudo apt-get update && sudo apt-get install -y libgomp1

LD_LIBRARY_PATH=./embedding/bin ./embedding/bin/llama-server \
  -m ./embedding/models/bge-m3-Q4_K_M.gguf --alias bge-m3 \
  --embedding --pooling cls --host 127.0.0.1 --port 11434 \
  -c 2048 -b 2048 -ub 2048
```

**方案 2（已有或偏好 Ollama）：** 在宿主机安装 Ollama 并拉取 `bge-m3`（1024 维嵌入模型）：

```bash
curl --proto '=https' --tlsv1.2 -fsSL https://ollama.com/install.sh -o /tmp/ollama-install.sh
sh /tmp/ollama-install.sh
rm -f /tmp/ollama-install.sh
ollama pull bge-m3
```

为了让 `astrbot` 容器通过 `http://host.docker.internal:11434/v1` 访问宿主机向量服务，请将其监听地址设为 Docker 私有网桥网关（如 `172.30.240.1:11434`）或受防火墙限制的网桥地址（Ollama 可在 `systemctl edit ollama` 中设置 `Environment="OLLAMA_HOST=172.30.240.1:11434"` 并重启）。也可改用任意云端 OpenAI 兼容 Embedding API（如硅基流动 `BAAI/bge-m3`）实现零本地内存占用。

## 第 4 步 · 接回大肥鱼人设、记忆、云端/本机模型与修复插件

1. **人设**：将 `references/persona.md` 贴入 AstrBot 人格，把 `<OWNER_QQ>` 换为主人真实 QQ 号。
2. **记忆**：在 AstrBot 插件市场安装 `astrbot_plugin_livingmemory` **2.8.2**，套用 `assets/config-templates/livingmemory.json`（把 `<YOUR_DEEPSEEK_PROVIDER_ID>` 换成你的 DeepSeek 供应商 ID，嵌入地址填 `http://host.docker.internal:11434/v1`）。
3. **生图与语音（二选一）**：
   - **Option A（云端，推荐无显卡 VPS）**：将 `assets/config-templates/mcp_server.agensi.example.json` 合并进 AstrBot `mcp_server.json`，按 `SKILL.md` 第 5 步更新 `persona.md` 的 `· 画图：` 规则。注意：若运行在无桌面的纯命令行 VPS，首次 `mcp-remote` 的 OAuth 2.1 授权需配合 SSH 端口转发或桌面端完成一次登录；也可直接在 AstrBot 中填入 OpenAI 兼容的云端 TTS / 生图 API Key。
   - **Option B（本机 GPU）**：在宿主机启动 ComfyUI（`8188`）和 Breeze-TTS-2（`8137`），AstrBot 配置里地址改为 `http://host.docker.internal:8188` 与 `http://host.docker.internal:8137/v1`。
4. **5 个随包内置修复插件**：将 `assets/custom-plugins/` 下的 5 个插件复制到 `./astrbot-data/plugins/` 并重启 `astrbot` 容器。

## Linux 常见坑

1. **容器里连不上宿主机服务** —— Docker 容器内的 `127.0.0.1` 是容器自己，不是宿主机。连宿主机 Ollama / ComfyUI / Breeze 必须用 `host.docker.internal`，且宿主机服务需监听 `0.0.0.0` 或 Docker 网桥地址。
2. **`local_media_uri` 发大语音失败** —— `astrbot` 容器和 `napcat` 容器的临时文件目录路径必须一致（`docker-compose.linux.yml` 已把两者的 `./shared-media` 共同挂载到 `/AstrBot/data/temp`）。
3. **NapCat 频繁 `[KickedOffLine]`** —— 勿高频拉取 QZone Cookie（不用 `astrbot_plugin_qzone` 建议禁用，或设 `cookie_ttl: 21600`、`trigger.read_prob: 0`）；若服务器走代理，确保 `qq.com` 与容器内网走直连（`DIRECT`），心跳保持 `30000` ms。
4. **最小化 Ubuntu/Debian 运行 `llama-server` 报 `libgomp.so.1: cannot open shared object file`** —— 安装 `sudo apt-get install -y libgomp1`（RHEL/CentOS 为 `libgomp`），并确保启动时设置 `LD_LIBRARY_PATH` 指向 `llama-server` 所在 `bin/` 目录且保留 `libllama.so -> libllama.so.1 -> libllama.so.1.1.1` 同目录符号链接。

## 无 Docker 裸机回退方案（Linux Bare-Metal Fallback）

如果目标 Linux 服务器或云端沙箱未安装 Docker（`command -v docker` 无输出），可用 Python 源码裸机启动 **AstrBot 核心服务** 并验证 3 个随包修复插件（注意：**NapCat 登录 QQ 仍需要 Docker 或受支持的 Linux/Windows 宿主机**，裸机方案仅用于单独验证 AstrBot 后台、配置与插件加载）：

1. **Python 版本门槛（必看）**：AstrBot v4.30+ 强依赖 **Python 3.12 或更高版本**。Debian 12 等系统自带的 Python 3.11 会直接报错 `Please run this project with Python 3.12 or later.` 并退出。
2. **用 `uv` 高速安装依赖（不要直接用 `pip` 硬装）**：直接执行 `pip install -r requirements.txt` 容易在依赖回溯上卡死 8 分钟以上；建议用 `uv` 自动拉取 Python 3.12 并安装依赖（实测约 20–30 秒完成）：

```bash
git clone --depth 1 https://github.com/AstrBotDevs/AstrBot.git
cd AstrBot
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
```

> 踩坑提示：
> - 若宿主机预设了指向旧版 Python（如 3.11）的 `PYTHONPATH`，在安装与启动命令前加 `env -u PYTHONPATH`。
> - 若处于企业代理或自定义 TLS 证书沙箱环境，`uv` 需加 `--system-certs`；若 AstrBot 首次启动拉取 WebUI 静态包 `dist.zip` 报 `SSLCertVerificationError`，启动前设置 `SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt` 即可。

3. **加载 3 个随包修复插件并启动**：

```bash
mkdir -p data/plugins
cp -r /path/to/dafeiyu-life/assets/custom-plugins/* data/plugins/
env -u PYTHONPATH .venv/bin/python main.py
```

启动后验证 `http://127.0.0.1:6185` 有响应，且日志中出现 `AstrBot started.` 以及 3 个插件（`astrbot_plugin_local_media_uri`、`astrbot_plugin_meme_marker_fix`、`astrbot_plugin_tts_wav_fix`）正常加载（已在 AstrBot `v4.30.0-beta.2` 实测通过）。
