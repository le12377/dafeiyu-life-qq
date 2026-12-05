# 本地语音合成

> **新用户 / 想快速上线推荐先看 `SKILL.md` 第 3/5 步 Option A**：把 `assets/config-templates/mcp_server.agensi.example.json` 接进 AstrBot 即可调用 ElevenLabs / MiniMax 云端语音，或直接填任意 OpenAI 兼容 `/v1/audio/speech` 云端地址。下方记录的是需要完全离线、零按字计费时的**本机 Breeze-TTS-2 方案**（首次需下载 3.32 GB 模型）。

## 组件

| 组件 | 版本 / 大小 | 位置 |
|---|---|---|
| `breeze-server.exe` | v0.1.3 | `<BREEZE_ROOT>\bin\` |
| `breeze-tts-2-q8_0.gguf` | 3.32 GB | `<BREEZE_ROOT>\models\` |
| 音色 `dafeiyu.breeze` | 52 帧 / 4.16 秒 | `<BREEZE_ROOT>\voices\` |

服务监听 **127.0.0.1:8137**，对外提供 OpenAI 兼容接口。启动脚本：

```bat
@echo off
cd /d "<BREEZE_ROOT>\bin"
"<BREEZE_ROOT>\bin\breeze-server.exe" "<BREEZE_ROOT>\models\breeze-tts-2-q8_0.gguf" --host 127.0.0.1 --port 8137 --voices-dir "<BREEZE_ROOT>\voices" --ws-port -1 --webui
pause
```

| 参数 | 值 | 作用 |
|---|---|---|
| `--host` | `127.0.0.1` | 只监听本机，不暴露到局域网 |
| `--port` | `8137` | HTTP 端口 |
| `--voices-dir` | `voices` | 启动时加载所有 `.breeze` 音色 |
| `--ws-port` | `-1` | 关掉流式 WebSocket 端口 |
| `--webui` | — | 开一个网页试听界面 |

完整启动脚本见仓库 `config/environment/start-breeze.cmd`。

## 音色是怎么做的

她这个音色是**声音克隆**，不是凭空设计的。做法是给一段参考录音 + 那段录音的准确文字：

参考录音内容：

> 你好呀，今天天气真好。我们一起出去走走吧？

音色描述（写在 `.breeze` 里）：

> 清纯自然的少女声音，像日常聊天那样说话，语气放松，不念稿。

想验证当前加载了哪些音色：

```powershell
curl http://127.0.0.1:8137/v1/voices
```

## 接进 AstrBot

在 AstrBot 的模型供应商里加一个 **OpenAI 兼容的 TTS** 供应商：

```json
{
  "id": "大肥鱼语音-Breeze",
  "type": "openai_tts_api",
  "provider": "openai",
  "provider_type": "text_to_speech",
  "enable": true,
  "api_key": "unused",
  "api_base": "http://127.0.0.1:8137/v1",
  "model": "tts-1",
  "openai-tts-voice": "dafeiyu",
  "timeout": 180,
  "proxy": ""
}
```

- `api_key` 填 `unused` 就行。Breeze 没有鉴权，但 AstrBot 这个表单项必填。
- `model` 必须是 `tts-1`。Breeze 的 `/v1/audio/speech` 兼容 OpenAI 协议，但会忽略 model 字段。
- `openai-tts-voice` 填音色 id，就是 `.breeze` 的文件名（不带后缀）。
- `timeout` 给到 180 秒。模型首次加载慢，给少了会超时。

## 用 Agensi 平台 TTS 代替本机 Breeze（AstrBot 云端路径）

如果不想在本机跑 3.32 GB 的 Breeze-TTS-2，可以直接把 Agensi MCP 接进 AstrBot（`assets/config-templates/mcp_server.agensi.example.json`），让机器人调用 ElevenLabs、MiniMax 等托管语音工具，按次从用户 Agensi 余额扣费（失败不收费），无需自备 API Key。若同时需要 AstrBot 内置的 `openai_tts_api` 自动语音槽位，可按文末「换成云方案」填入任意 OpenAI 兼容的 `/v1/audio/speech` 服务。

有 GPU、想零边际成本就用本机 Breeze；图省事快速上线就用云端 TTS，其余 QQ / 记忆 / 人设配置完全通用。

## 两个必须修的病

Breeze 这类流式 TTS 有两个通病，本机用随包附带的自写插件（`assets/custom-plugins/`）补掉了。

### 1. WAV 头长度字段是 0xFFFFFFFF

流式生成时不知道总长度，就把头里的长度写成 `0xFFFFFFFF`。结果是：QQ 里播放时长显示乱跳、放到一半就停、拖动进度条直接崩。

**修法**：`assets/custom-plugins/astrbot_plugin_tts_wav_fix` 在生成完成后重写 WAV 头，把真实的 `RIFF` chunk size 和 `data` chunk size 填回去。

### 2. 句尾提前 EOS，最后一个字被吞

生成到最后一个字时模型会提前判定结束，导致"你好呀"变成"你好"。

**修法**：同一个插件检测句尾是否完整，不完整就**换 seed 重生成**，而不是简单重试原参数。

### 3. 大语音把连接撑爆

AstrBot 的 `aiocqhttp` 适配器会把 `Record` 语音统一转成未压缩 WAV 再做 base64 编码（`Record.convert_to_base64(target_format="wav")`）。因此 3MB 以上的压缩音频（例如一首 4 分半的歌）会先膨胀成约 48MB WAV、再编码为约 64MB base64，超过 NapCat 反向 WS 硬编码的 50MB `maxPayload` 上限，导致直接断线。

**修法**：`assets/custom-plugins/astrbot_plugin_local_media_uri` 在源文件大于 3MB 时改走本地 `file://` URI 发送，不再走 base64，WS 帧大小从 60MB+ 降到几 KB。

## 频率控制

AstrBot 侧有个发送概率：

```json
"provider_tts_settings": { "enable": false, "trigger_probability": 0.5 }
```

注意 `enable` 是 `false`——本机实际是**关掉自动语音**的，她只在主动想发的时候发（由人格设定里的「你会发语音」那条走工具调用）。如果打开 `enable` 并设 `trigger_probability: 0.5`，那就是每条回复有一半概率带语音。

十二天里她一共发了 **329** 条语音，10-30 那天最多（218 条），那是主人在试语音功能。

## 换成云方案

不想跑本地模型的话，同样支持这些方式：

- **微软 Edge TTS**：免费，但声音机械
- **豆包语音**：像真人，按时长计费
- 任何 OpenAI 兼容的 `/v1/audio/speech` 服务

改法就是换 `api_base` 和 `openai-tts-voice`，插件配置不用动。
