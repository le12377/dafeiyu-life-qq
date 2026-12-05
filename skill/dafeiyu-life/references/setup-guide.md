# 安装指南（浓缩版）

> 对应教程：泽轩604《想给大肥鱼完整的一生？DeepSeek 接入 QQ 零基础教程，让她记住你》（B站 BV1ZSnU6REuC）。本文件只写关键步骤与本机实测值，完整版见仓库 `docs/setup.md` 与 `docs/install/`。

## 装配顺序（必须按顺序）

```
① AstrBot          ← 大脑，先有它
      ↓
② NapCat           ← 让消息能进出 QQ
      ↓
③ 接上模型          ← 填 API key，能聊天了
      ↓
④ Breeze TTS       ← 让它有声音
      ↓
⑤ ComfyUI + anima  ← 让它能画图
      ↓
⑥ Ollama + bge-m3  ← 让记忆能按语义检索（可选）
```

**关键顺序**：先做完 ①②③，确认 QQ 里能正常收发文字，再搞 ④⑤⑥。本地语音、生图、向量记忆都是独立的大件，先上它们会让排查变得很混乱。

## 第 1 章 · 装 AstrBot

1. 浏览器进 AstrBot 发布页，双击安装包；Windows 弹 SmartScreen → 「更多信息」→「仍要运行」。
2. 安装位置默认即可。
3. 打开启动器 → 左侧「高级」→ 打开「中国大陆一键加速」。
4. 「组件管理」→ 三个组件都点「下载」（Python 3.10.22 + 3.12.16、Node v26.13.0、uv 0.13.6）。
5. 「创建实例」→ 名字任意 → 版本选最新 → **端口留空** →「部署」。
6. 部署成功会弹出一组后台默认账号密码 → 抄到记事本。**只出现一次**：`dashboard.password` 存的是 PBKDF2-HMAC-SHA256 哈希，丢了用环境变量重设：`$env:ASTRBOT_DASHBOARD_INITIAL_PASSWORD=<redacted>`。
7. 本机版本：**AstrBot 4.29.4**。别下 `dashboard.zip`（那是 Docker / Linux 用的源码包）。

## 第 2 章 · 装 QQ 协议端（新装推荐 LLBot，已有 NapCat 可继续复用）

> **重要更新（2026-11）**：`NapNeko/NapCatQQ` 官方 GitHub Releases 已归档。**新用户推荐直接使用一键启动包内置的 LLBot（`LuckyLilliaDev/LuckyLilliaBot`）**（`.\start.ps1 setup --qq-backend llbot`，支持 `--llbot-mode native` 桥接官方 QQNT 或 `--llbot-mode direct` 无头直连）。若你本机已有 NapCat 或自备 `NapCat.Shell.Windows.OneKey.zip`，按以下步骤复用即可：

1. 搜 `napcat` 进发布页（或使用自备包），找带 **OneKey** 的 **Windows 一键包**，资产名 `NapCat.Shell.Windows.OneKey.zip`。
2. 解压到文件夹，**路径不能带中文或空格**，否则注入 hook 容易失败。
3. 双击 `NapCatInstaller.exe`，安装器自动去腾讯官网下 QQ，再配好 NapCat 环境。
4. 它装的是给小号专用的 QQ，不影响平时电脑挂的大号。
5. 本机版本：**NapCat 9.9.33-52230**，内置 QQ 9.9.33-52230。别下 `NapCat.Shell.zip`（那个要你自己先装 QQ）。

## 第 3 章 · 申请 API Key

- **DeepSeek**：开放平台账号 → 控制台 → 充值一点 → 左侧「API keys」→ 创建。key 只完整出现一次，复制好保存。API key 就像门禁卡，别人拿到就能花你的余额，**千万不要发给任何人**。
- **豆包语音**（视频原流程）：火山引擎豆包语音控制台拿 app id 和 access token。注意：**火山方舟的 API key 用不了**，别拿错。
- **本机实际**：没用豆包，换成本机 Breeze-TTS-2（见 `voice-tts.md`）。另配了 nvidia / openai / anthropic 三个供应商做备用。
- **NVIDIA 免费 key（可选）**：build.nvidia.com 注册账号 → settings/api-keys 生成 key（`nvapi-` 开头，有效期选 Never 永不过期，只出现一次，存好别发人）→ AstrBot 后台「模型供应商」新增 OpenAI 兼容供应商，接入地址 `https://integrate.api.nvidia.com/v1`，模型填 `nvidia/nemotron-3-ultra-550b-a55b`（对话）和 `nvidia/nemotron-3.5-super-vl-120b-a12b`（对话+视觉）。免费额度：每分钟 40 次、每天 10,000 次。实测 2026-12-02：两个模型都通；视觉模型先推理再回答，`max_tokens` 给 1024。

## 第 4 章 · 建机器人

1. 浏览器进 AstrBot 后台（地址见启动器），用第 1 章的默认账号密码登录，系统强制换成自己的账号密码。
2. 后台 → 左侧「机器人」→「创建机器人」→ 消息平台选 **OneBot v11**。
3. NapCat 侧建反向 WebSocket 客户端指向 `ws://127.0.0.1:6199`，AstrBot 做服务端。
4. 在 QQ 里发一句话，收到回复 = 文字链路通了。**先确认这一步，再往下走。**

## 第 5 章 · 导人格、装记忆

1. 把 `persona.md` 全文贴进 AstrBot 人格（system prompt），`<OWNER_QQ>` 换成主人真实 QQ 号。
2. 装 `astrbot_plugin_livingmemory` 2.8.2，套用 `assets/config-templates/livingmemory.json`。
3. 配置 1024 维 `bge-m3` 向量接口（**无需强依赖 Ollama**）：
   - **推荐（免装 Ollama 绿色版）**：用一键包默认方案自动下载 `llama-server`（`ggml-org/llama.cpp`）+ `bge-m3-Q4_K_M.gguf`（约 418 MB，国内优先 ModelScope CDN 并校验 SHA-256），监听 `http://127.0.0.1:11434/v1/embeddings`（内存约 500 MB；注意 Windows 需 `msvcp140.dll >= 14.40`，旧版 VC++ 运行库会导致 `0xC0000005` 闪退，一键包 `setup` 会自动更新）。
   - **已有 Ollama**：运行 `ollama pull bge-m3`（1.2 GB），同样监听 `http://127.0.0.1:11434/v1/embeddings`。
   - **纯云端方案**：也可在 AstrBot 直接配置硅基流动 `BAAI/bge-m3`、百炼/火山/OpenAI 等 HTTP Embedding 供应商，实现零本机内存占用。

## 第 6 章 · 装语音与生图

- 语音见 `voice-tts.md`；生图见 `image-generation.md`。
- 两个都是独立大件，任何一个出问题都先确认文字聊天还正常。

## 下载文件对照

| 组件 | 下载什么 | 大小 |
|---|---|---|
| AstrBot | `AstrBot Launcher ... .exe` | ~12 MB |
| NapCat | `NapCat.Shell.Windows.OneKey.zip` | 内置 QQ |
| Breeze TTS 程序 | `breeze-tts-2-v0.1.3-windows-x64-vulkan.zip` | ~74 MB |
| **Breeze TTS 模型** | `breeze-tts-2-q8_0.gguf`（**去 HuggingFace 下**，不在 GitHub） | 3.32 GB |
| ComfyUI | 官网 `comfy.org/download` 的 Windows 安装包 | — |
| Ollama | `OllamaSetup.exe` | ~700 MB |
| bge-m3 | `ollama pull bge-m3`（拉模型，不是下文件） | 1.2 GB |
| Obsidian | 官网安装包 | — |
| Local REST API | **在 Obsidian 里搜插件名装，不下文件** | — |

## 国内网络加速

| 卡在哪 | 办法 |
|---|---|
| Launcher 装组件 | 开「中国大陆一键加速」 |
| 部署实例装 Python 依赖 | 同上；或设 `pypi_index_url` 走国内镜像（本机走阿里云 `https://mirrors.aliyun.com/pypi/simple/`） |
| 模型下载 | 用国内 HF 镜像（`hf-mirror.com`） |

## 常见坑

1. **解压路径带中文/空格** → NapCat hook 注入失败。换纯英文路径重装。
2. **只下了 Breeze 程序，没下模型** → 启动找不到模型。模型在 HuggingFace，不在 GitHub Releases。
3. **端口冲突** → 装前检查：`Get-NetTCPConnection -LocalPort 6185,6199,8137,8188,11434 -State Listen`。
4. **ComfyUI 模型名对不上** → 配置里的文件名必须和 `models/` 下完全一致，差一个字符就加载失败。
5. **语音发一半断开** → 3MB 以上的压缩音频（如歌曲）会被 AstrBot 先转成未压缩 WAV 再做 base64 编码，膨胀到 60MB+ 触发 NapCat 反向 WS 的 50MB 上限。用随包附带的 `assets/custom-plugins/astrbot_plugin_local_media_uri` 改走本地路径（见 `voice-tts.md`）。
6. **记忆两天没写** → 不一定是坏了。`summary_trigger_rounds: 20`，要聊满 20 轮才总结一次；聊得散就攒不够。
7. **NapCat 频繁 `[KickedOffLine]`（登录已失效）** → 三个常见原因：① `astrbot_plugin_qzone` 默认 `cookie_ttl: 600`（10 分钟）频繁拉取 `user.qzone.qq.com` Cookie 触发风控，不用时建议禁用，或把 `cookie_ttl` 调到 `21600`（6 小时）并将 `trigger.read_prob` 设为 `0`；② 若开了代理软件（如 Clash），务必把 `127.0.0.1`、`QQ.exe` 和 `qq.com` 设为直连（`DIRECT`），避免小号走跳变节点 IP；③ NapCat OneBot 反向 WS 建议设 `heartInterval: 30000`、`reconnectInterval: 5000`，同时把 Windows 电源休眠设为「从不」。
8. **干净 Win11 跑 `llama-server.exe` 或 `breeze-server.exe` 闪退（退出码 `0xC0000005`）** → 系统自带 `System32\msvcp140.dll` 版本低于 `14.40`（如 `14.36`）会触发 MSVC 17.10+ `std::mutex` ABI 崩溃。安装微软最新 VC++ 2015–2022 运行库（`https://aka.ms/vs/17/release/vc_redist.x64.exe`）或直接运行一键包 `setup` 自动补齐即可。
