# 架构总览

> 数据来源：`config/environment/runtime.json` 与仓库 README，均为本机实测值。

## 一句话

```
QQ 小号 <BOT_QQ>（NapCat 9.9.33-52230，OneBot v11）
        │  反向 WebSocket
        ▼  ws://127.0.0.1:6199
AstrBot 4.29.4（Python 3.12.16）
        │
        ├─ 大脑    deepseek-v4.1-flash（主用）
        │          nvidia nemotron-3-ultra-550b（Agent 主循环，免费 API）
        │          gpt-6.1-sol / claude-opus-5.5（备用）
        ├─ 记性    LivingMemory 2.8.2 + Ollama bge-m3（本机 11434，1024 维）
        ├─ 嗓子    Breeze-TTS-2（本机 8137，音色 dafeiyu）
        ├─ 手      ComfyUI（本机 8188，MOSS-Image-SFT 工作流）
        ├─ 眼睛    irmia_vision + VL 模型
        ├─ 第二大脑 Obsidian 库（Local REST API 27124 → mcp-remote）
        └─ 日程    7:30 叫醒+天气、20:00 画一张图
```

## 版本与端口

| 组件 | 版本 | 端口 |
|---|---|---|
| AstrBot Launcher + 实例 | 4.29.4 | 6185（后台） |
| NapCat | 9.9.33-52230 | 6199（反向 WS，AstrBot 做服务端） |
| Python（launcher 内置） | 3.10.22 + 3.12.16 | — |
| Node / uv（launcher 内置） | v26.13.0 / 0.13.6 | — |
| Breeze-TTS-2 | v0.1.3 | 8137 |
| ComfyUI Desktop | — | 8188 |
| Ollama + bge-m3 | 0.40.14 | 11434 |
| Obsidian Local REST API | 5.5.2 | 27124 |
| self_learning webui | — | 7833 |
| private_companion webui | — | 6190 |
| proactive_chat webui | — | 4100 |
| NapCat webui | — | 6099 |

## 磁盘占用

| 组件 | 大小 |
|---|---|
| AstrBot Launcher + 组件 | ~1.5 GB |
| NapCat + QQ | ~2 GB |
| Breeze TTS 模型 | 3.32 GB |
| ComfyUI 模型 | 12.1 GB |
| Ollama 程序 + bge-m3 | ~1.9 GB |
| 表情包素材 | 700 MB |
| 运行数据（数据库、图） | 逐步增长 |

## 实测数据

| 项 | 数 |
|---|---|
| 主人消息 | 960 句 |
| 机器人回复 | 963 句 |
| 语音 | 329 条 |
| 自画像 | 54 张 |
| 长期记忆 | 79 篇 |
| 记忆原子 | 326 条（active 230 + expired 68） |
| 图谱节点 / 边 | 629 / 2261 |

## 核心链路

- **聊天**：QQ → NapCat 反向 WS → AstrBot → DeepSeek → 回复 → NapCat → QQ
- **记忆**：20 轮攒够 → 大模型写情景记忆 → documents 表 → bge-m3 算向量 → FAISS 索引 → 抽原子 + 建图；读时文档路（0.65）+ 图谱路（0.35）RRF 融合 → 原子过滤 → top 10 注入上下文
- **语音**：AstrBot → Breeze-TTS-2（`http://127.0.0.1:8137/v1`，OpenAI 兼容）→ WAV → 本地路径发送（不走 base64）
- **生图**：AstrBot → anima_master（提示词优化成 Danbooru tag）→ ComfyUI `http://127.0.0.1:8188` 执行 `anima_t2i` → `outputs/images/*.png`

## 注意事项

- 电脑必须一直开着机，关机她就下线。
- 先做通文字聊天（①②③），再加语音、生图、记忆，否则故障无法定位。
- 记忆的 `memory_scope_mode` 是 `global`：所有联系人共用一个召回池，靠注入提示词区分身份，不是靠分库（详见 `memory-system.md` §3.7）。
