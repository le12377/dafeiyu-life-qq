# 本地生图

> **新用户 / 无显卡推荐先看 `SKILL.md` 第 3/5 步 Option A**：把 `assets/config-templates/mcp_server.agensi.example.json`（`https://mcp.agensi.io/mcp/auth`）直接接进 AstrBot，即可让 QQ 机器人秒级调用 FLUX / GPT Image / Nano Banana 云端出图，省去 12.1 GB 模型下载。下方记录的是需要零边际成本长期挂机时的**本机 ComfyUI 方案**（单张 70–80 秒，全本地无水印）。

## 调用链路

```
AstrBot（大肥鱼）
   │  调用工具
   ▼
anima_master 0.9.3  ──提示词优化──▶ 大模型写成 Danbooru 风格英文 tag
   │  HTTP
   ▼
ComfyUI（127.0.0.1:8188）
   │  执行 anima_t2i 工作流
   ▼
MOSS-Image-SFT 模型出图 → outputs/images/*.png
```

## 模型清单（~12.1 GB）

三个文件都在 `<COMFY_ROOT>\ComfyUI-Shared\models\`：

| 文件 | 类型 | 大小 | 作用 |
|---|---|---|---|
| `moss_image_sft_int8_convrot.safetensors` | diffusion_models | 5.04 GB | 主模型（MOSS-Image SFT，int8 量化） |
| `qwen3.5_9b_w4a8_gptq.safetensors` | text_encoders | 6.84 GB | 文本编码器（Qwen3.5-9B，4bit 量化） |
| `flux2-vae_small.safetensors` | vae | 0.23 GB | VAE 解码器 |

MOSS-Image 架构（ComfyUI 内置支持，不是第三方自定义节点），配合 Qwen3.5 做文本编码、FLUX2 的小 VAE 解码。ComfyUI 用 Desktop 版，监听 8188；模型目录通过 `extra_model_paths` 指向 `ComfyUI-Shared`，多套安装共用一份权重。

## anima_master 配置（完整版见 `assets/config-templates/anima_master.json`）

```json
{
  "comfyui_base_url": "http://127.0.0.1:8188",
  "workflow": "anima_t2i",
  "custom_workflow_enabled": true,
  "custom_workflow_path": "variants/moss/workflows/moss_t2i_api.json",
  "timeout": 300,
  "poll_interval": 2
}
```

`timeout` 给到 300 秒，因为单张实际要 70–80 秒，加上排队和模型加载，给少了会误判超时。

### 出图参数

```json
{
  "width": 1024, "height": 1536,
  "steps": 30, "cfg": 5.0,
  "sampler_name": "er_sde", "scheduler": "normal"
}
```

默认竖图 1024×1536。可选尺寸：832x1216、896x1152、1024x1024、1152x896、1216x832、768x1344、1344x768、1024x1536。`cfg 5.0` 偏低是刻意的：这个模型在低 cfg 下画面更松弛、更像随手拍；cfg 拉到 8 以上会变得僵硬、颜色过饱和。

### 质量词与负面词

```json
{
  "quality_prefix": "masterpiece, best quality, score_7, safe,",
  "negative_prompt": "worst quality, low quality, score_1, score_2, score_3, artist name"
}
```

负面词里特意排除了 `artist name`——这样模型不会模仿某个画师的风格，画出来是她自己的样子。

### 提示词怎么来的

她不会直接把中文话丢给 ComfyUI。流程：用户的话 → 大模型联网查角色外观资料（如果画的是某个具体角色）→ 写成一行英文 Danbooru tag → ComfyUI 出图。提示词模板在配置文件的 `prompt_builder_template` 字段；只输出一行英文 tags，不输出解释、标题、Markdown 或中文，不输出质量前缀和画师 tags。

## 实际执行的工作流

`references/workflows/moss_t2i_api.json` 是从一张真实出图（`media/大肥鱼-床上自拍-2026-11-02.png`）的 PNG 内嵌元数据里恢复的**实际执行参数**，共 9 个节点：UNETLoader（moss int8）、CLIPLoader（qwen3.5，类型 moss_image）、VAELoader（flux2-vae_small）、正向 CLIPTextEncode、负向 CLIPTextEncode、EmptyFlux2LatentImage、KSampler、VAEDecode、SaveImage。

那张图的实际参数（以图片内嵌为准，与配置默认值有四项不一致）：

| 项 | 图片内嵌参数（实际） | 配置默认值 |
|---|---|---|
| 尺寸 | **1024 × 1024** | 1024 × 1536 |
| steps | **25** | 30 |
| cfg | **2.5** | 5.0 |
| sampler / scheduler | `er_sde` / **`simple`** | `er_sde` / `normal` |
| 耗时 | 73.71 秒 | — |

## 生图入口有三个

| 工具 | 走哪 | 什么时候用 |
|---|---|---|
| `comfyui_generate` | 本机 ComfyUI | 默认，慢但无水印 |
| `pc_generate_photo` | private_companion / image_companion | 自拍、改图、把自己画进去 |
| `generate_image_with_theme` | 云端 API | 只在 ComfyUI 连不上、或用户说"快点随便画一张"时 |

优先级是刻意的：**能用本机就不用云端**，因为云端有水印、要花钱、而且图会离开这台机器。

## 输出与清理

出图落在 `<ASTRBOT_ROOT>/core/workspace/outputs/images/`，文件名格式 `YYYYMMDD-HHMMSS-微秒-随机_comfyui_1.png`。保留 30 天，任务清单最多留 5000 条。十二天里她一共画了 **54** 张。

## 用 Agensi 平台工具代替本机 ComfyUI（AstrBot 云端路径）

如果本机没有 8 GB+ 显存跑 ComfyUI，或嫌下载 12.1 GB 模型太慢，可以直接把 Agensi MCP 接进 AstrBot（`assets/config-templates/mcp_server.agensi.example.json`，使用与 Obsidian 相同的 `npx -y mcp-remote@latest` 桥接 `https://mcp.agensi.io/mcp/auth`）：

- 生图工具：Nano Banana、GPT Image、FLUX（对应本 skill 的角色自拍/出图需求）；提示词联网查角色外观可使用 Search the web（Exa 或 Tavily）。
- 计费与体验：完成一次 OAuth 2.1 授权后，AstrBot 即可按次从用户 Agensi 余额调用云端工具（失败不收费），无需单独注册各家 API Key，出图只需几秒钟。

有独立显卡且希望零边际成本，就走本机 ComfyUI；无显卡或追求快速上线，就走 Agensi MCP 云端路径，其余 QQ / 记忆 / 人设配置完全一致。

## 常见坑

1. **ComfyUI 没启动** —— AstrBot 报连接失败。检查 `Get-NetTCPConnection -LocalPort 8188`，没起来就手动开 ComfyUI。
2. **模型名对不上** —— 配置里写的文件名必须和 `models/` 下的完全一致，差一个字符就加载失败。
3. **显存不够** —— 这套模型峰值占用不小。同机跑 ComfyUI 时别同时开别的吃显存的东西。
4. **单张超时** —— 把 `timeout` 从 300 再往上加，或者把 steps 降到 25。
5. **工作流出图正常但发不出 QQ** —— 那是语音/图片发送的问题，看 `voice-tts.md` 里 base64 那节。
