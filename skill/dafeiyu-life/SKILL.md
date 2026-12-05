---
name: dafeiyu-life
description: >-
  Use when the user asks to deploy or replicate the dafeiyu-life AI companion QQ bot
  (AstrBot + LLBot/NapCat + NVIDIA Free API / DeepSeek + LivingMemory + 3,431-character
  persona + 5 fix plugins) on Windows or Linux, set up local 1024-dim bge-m3 memory
  embeddings without Ollama via portable llama-server, or add Cloud (Agensi MCP) or
  Local GPU (Breeze-TTS-2 + ComfyUI MOSS-Image) voice and image generation.
---

# dafeiyu-life — One-Click AI Companion QQ Bot (Windows & Linux)

This skill deploys the **"大肥鱼" (dafeiyu-life)** AI companion QQ bot with **zero pre-installed dev tools required** (auto-bootstraps `uv` + Python 3.12 via starter scripts, falls back to GitHub `.zip` source archives when `git` is missing, and runs local 1024-dim `bge-m3` memory embeddings via portable `llama-server` without Ollama).

Source repository & standalone Win/Linux archives: `https://github.com/le12377/dafeiyu-life-qq`

## Primary Workflow (GitHub Clone First -> Bundled Auto-Config Fallback)

### Step 1 — Try Cloning the Latest GitHub Repo First; Fall Back to Bundled Kit on Failure

**Always attempt to fetch the latest upstream repository from GitHub first** so the user gets the newest fixes, plugins, and one-click installer scripts. Only fall back to this skill's bundled kit if GitHub is unreachable, blocked, or times out.

1. **Attempt 1 — Clone latest GitHub repo into a clean ASCII path without spaces** (e.g. `~/dafeiyu-life-qq` or `D:\dafeiyu-life-qq`):
   ```bash
   git clone --depth 1 https://github.com/le12377/dafeiyu-life-qq.git dafeiyu-life-qq
   ```
   - If `git` is missing on the host (or `git clone` fails due to Git protocol/proxy issues), try downloading the official GitHub source archive `.zip` (`https://github.com/le12377/dafeiyu-life-qq/archive/refs/heads/main.zip`, or `master.zip`) and extracting it into `dafeiyu-life-qq/`.
   - **If GitHub fetch succeeds**: Run subsequent commands from the cloned repo using `<DAFEIYU_CMD>`:
     - Windows (auto-bootstraps `uv` + Python 3.12 if Python is absent): `.\dafeiyu-life-qq\start.ps1` (or `python -B dafeiyu-life-qq/dafeiyu.py`)
     - Linux / macOS (auto-bootstraps `uv` + Python 3.12 if Python is absent): `./dafeiyu-life-qq/start.sh` (or `python3 -B dafeiyu-life-qq/dafeiyu.py`)
2. **Attempt 2 — Automatic Fallback to Bundled Self-Contained Kit** (when GitHub clone & archive download both fail, time out, or are blocked):
   - Do **not** block the user. Immediately switch to the self-contained One-Click Starter Kit bundled inside this skill directory (`scripts/dafeiyu.py` + `scripts/dafeiyu_kit/` + `assets/`):
     - Set `<DAFEIYU_CMD>` to `python3 -B scripts/dafeiyu.py` (Linux/macOS) or `python -B scripts/dafeiyu.py` (Windows), run from this skill's root directory (`-B` prevents writing `__pycache__` into read-only skill dirs).
   - Tell the user briefly that GitHub fetch failed and that automatic configuration is continuing with the bundled starter kit.

### Step 2 — Auto-Detect Host Environment

Run the built-in hardware, runtime, port, and network detector:

```bash
<DAFEIYU_CMD> detect --json
```

Inspect the JSON output for:
- `os_name`, `arch`, `ram_gb`, `disk_free_gb`, `gpus`, `vulkan_available` (virtual GPUs such as `VMware SVGA 3D` are excluded automatically).
- `vc_redist_ok` (Windows: checks `System32\msvcp140.dll >= 14.40` required by `llama-server` / `breeze-server`) and Linux `libgomp.so.1` warnings.
- `tools` (`python`, `uv`, `git` [optional — auto-falls back to `.zip` archives], `node`, `docker`, `ollama` [optional]), `ports` (`6185`, `6199`, `3080`, `6099`, `8137`, `8188`, `11434`), `existing` installs, `network` (China mirror detection), and `recommended_components`.

### Step 3 — Confirm Tier, Components, and 3-Minute Prep Inputs

Before installing anything, display the tier comparison below and confirm the user's choices:

| Tier | Image & Voice Backend | Hardware & Disk | Speed | Cost | Best For |
|---|---|---|---|---|---|
| **Option A — Cloud / Beginner Express (Recommended)** | Core chat + 1024-dim local memory (`bge-m3`), plus optional Agensi MCP (`FLUX`, `GPT Image`, `Nano Banana`, `ElevenLabs`, `MiniMax`) or cloud TTS | No GPU needed, ~1.5–3 GB disk | Seconds | Free LLM + optional pay-per-use media | Beginners, laptops, no-GPU desktops, headless Linux VPS |
| **Option B — Local GPU** | Local `ComfyUI` (`MOSS-Image`, ~12.1 GB) + `Breeze-TTS-2` (~3.3 GB) | 8 GB+ NVIDIA VRAM, ~35 GB disk | ~70–80 s per image | Zero marginal cost, offline | Desktop GPUs, heavy 24/7 use |

Confirm these items with the user (for beginners, only the 3 prep items below are needed; everything else has safe automatic defaults):
1. **Runtime directory (`--runtime-dir`)**: Must be **ASCII-only with no spaces** (e.g., `D:\dafeiyu-runtime` on Windows or `~/dafeiyu-runtime` on Linux) so QQ hooks and native DLLs load cleanly.
2. **QQ OneBot v11 backend (`--qq-backend`)**:
   - **Fresh installs (Default: `llbot` — LuckyLilliaBot)**: `NapNeko/NapCatQQ` archived its GitHub Releases in Nov 2026. Choose `--llbot-mode direct` (headless pure protocol — zero QQ client install / zero UAC, recommended for beginners, non-admin Windows terminals, and headless Linux servers) or `--llbot-mode native` (bridges official Tencent QQNT).
   - **Existing NapCat**: Pass `--qq-backend napcat` (and optional `--napcat-dir` / `--napcat-archive`) to auto-reuse and align tokens.
3. **Local long-term memory embedding (`--embedding` / `--ollama`)** — **Ollama is NOT required**:
   - **Default (`--embedding-backend llama-server`)**: Downloads portable `llama-server` (`ggml-org/llama.cpp`, Win/Linux x64 & ARM64) + SHA-256 verified `bge-m3-Q4_K_M.gguf` (~418 MB; options: `q4_k_m` / `q8_0` / `fp16`), preferring ModelScope China CDN when in China with HuggingFace fallback. Serves `http://127.0.0.1:11434/v1/embeddings` (1024 dims, ~500–590 MB RAM on CPU, works on 4 GB hosts).
   - **Existing Ollama (`--embedding-backend ollama`)**: Reuses a local Ollama daemon with `bge-m3`.
   - **Cloud Embedding API (`--no-embedding`)**: Skip local embedding and configure any AstrBot HTTP embedding provider (`openai_embedding` e.g. SiliconFlow `BAAI/bge-m3`, `dashscope_embedding`, `volcengine_embedding`, `nvidia_embedding`, or `gemini_embedding`) in the dashboard.
4. **Accounts & API keys** (pass keys via environment variables rather than CLI flags; never write real keys into tracked files):
   - `OWNER_QQ` (owner's main QQ — configured fail-closed as sole admin and whitelist entry) and `BOT_QQ` (spare QQ for the bot).
   - `NVIDIA_API_KEY` (free tier at `https://build.nvidia.com/settings/api-keys`, no card, set expiry to Never; wires `nemotron-3-ultra-550b` + `nemotron-3.5-super-vl-120b`) and/or `DEEPSEEK_API_KEY` (`--deepseek-api`).
   - `LLBOT_AUTH_TOKEN` (free token from `https://auth.luckylillia.com`, or enter later in LLBot WebUI `:3080`).

### Step 4 — One-Click Modular Deploy & Auto-Wire

Set API keys in the current shell environment, then run `setup --non-interactive`:

```bash
# Linux / macOS (PowerShell: $env:NVIDIA_API_KEY = "...")
export NVIDIA_API_KEY="<user-nvapi-key>"
export LLBOT_AUTH_TOKEN="<optional-llbot-token>"

<DAFEIYU_CMD> setup --non-interactive \
  --beginner \
  --runtime-dir /path/to/dafeiyu-runtime \
  --llbot-mode direct \
  --owner-qq <OWNER_QQ> --bot-qq <BOT_QQ>
```

Common modular flags:
- Presets: `--beginner` (fast core companion stack: AstrBot + LLBot/NapCat + NVIDIA Free API + `llama-server` `bge-m3`, no 15 GB GPU downloads), or `--profile auto|minimal|standard|full-local`
- Component toggles: `--astrbot`, `--llbot` / `--napcat`, `--nvidia-api`, `--deepseek-api`, `--breeze`, `--comfyui`, `--embedding` / `--no-embedding`
- Backend options: `--deploy-mode auto|native|docker`, `--llbot-mode native|direct`, `--embedding-backend llama-server|ollama`, `--embedding-quant q4_k_m|q8_0|fp16`, `--download-models` / `--skip-models`, `--mirror` / `--no-mirror`

Bundled plugin directories are preserved by default. Add `--overwrite-bundled-plugins` to `setup` or `connect` only when you want the packaged copy restored; the old directory is backed up as `<plugin-name>.dafeiyu-backup` (with a numeric suffix on collisions).


What `setup` automates end-to-end:
- **Zero-Git resilient**: Clones AstrBot and optional plugins via `git`, or **automatically falls back to downloading official GitHub source `.zip` archives** when `git` is absent or `git clone` fails.
- Installs AstrBot with an isolated Python 3.12 `.venv` via `uv`, copies all **5 bundled fix plugins** from `assets/custom-plugins/` (or repo `config/custom-plugins/`), installs `astrbot_plugin_livingmemory` (only when local embedding is enabled) and **pre-installs its `requirements.txt` (`networkx`) via `uv`**, and installs `astrbot_plugin_anima_master` + `moss_t2i_api.json` when `--comfyui` is enabled.
- Auto-verifies and installs missing OS C++/OpenMP runtimes for `llama-server` / `Breeze`: Windows `VC_redist` (`msvcp140.dll >= 14.40`, prevents `0xC0000005`) and Linux `libgomp1` (`libgomp.so.1`, via `apt/dnf/yum/pacman/apk`).
- Generates aligned `cmd_config.json` (backing up any existing file to `cmd_config.json.dafeiyu.bak`), OneBot v11 reverse WebSocket shared tokens (`ws://127.0.0.1:6199/ws` or Docker `ws://astrbot:6199/ws`), fail-closed whitelist, `start-embedding` / `start-llbot` / `start-breeze` / `start-comfyui` scripts, and remembers `--runtime-dir` automatically.

### Step 5 — Start Services & Complete Login / Optional Add-Ons

Start all enabled services in dependency order (`ollama/llama-server -> breeze -> comfyui -> astrbot -> llbot/napcat`):

```bash
# Agent / headless runs: pass --no-browser (interactive desktop runs auto-open WebUIs in browser)
<DAFEIYU_CMD> start --no-browser
```

(`--runtime-dir` is remembered automatically; AstrBot's first cold boot has a `180s` readiness floor and auto-syncs the 3,431-character `大肥鱼` persona into `data_v4.db`.)

Then guide the user through the interactive handoff:
1. **QQ login**: Open LLBot WebUI (`http://127.0.0.1:3080`, token in `llbot/bin/llbot/data/webui_token.txt`) or NapCat WebUI (`http://127.0.0.1:6099`) and scan the QR code with the **spare bot QQ**. (When the user runs `start` interactively on desktop, both pages open automatically.)
2. **AstrBot dashboard**: `http://127.0.0.1:6185` (username `astrbot`; one-time initial password saved in `<runtime-dir>/dafeiyu.profile.json` under `astrbot_initial_password`).
3. **Option A (Cloud Image & Voice via Agensi MCP)**: Merge `assets/config-templates/mcp_server.agensi.example.json` (`https://mcp.agensi.io/mcp/auth`, OAuth 2.1) into AstrBot's `mcp_server.json`, complete the one-time OAuth login, and update the `· 画图：` line in the persona to call the cloud image tool.
4. **Option B (Local Breeze Voice Cloning)**: Once the user provides a clean 4–15 s WAV + verbatim transcript, run:
   ```bash
   <DAFEIYU_CMD> clone-voice --ref-audio <wav> --ref-text "<transcript>" --voice-id dafeiyu
   ```
5. **Lifecycle helpers**: `status --json`, `connect` (idempotent re-wire after flag changes), `sync-persona`, `stop`.

### Step 6 — End-to-End Health Check & Secret Hygiene

Run full live diagnostics (checks config alignment, 5/5 bundled plugins, 3,430-char persona DB, AstrBot `:6185`/`:6199`, LLBot/NapCat, OS runtime libraries, live 1024-dim `/v1/embeddings`, and LLM APIs):

```bash
<DAFEIYU_CMD> doctor --json
```

Before sharing or committing any exported config folder, run the strict secret scanner:

```bash
python3 -B scripts/check_no_secrets.py <config-folder> --strict
```

Confirm this final checklist with the user:
- [ ] `doctor --json` reports `0 FAIL` (AstrBot `:6185`/`:6199`, 5/5 fix plugins, `大肥鱼` persona in `data_v4.db`, and 1024-dim embedding `PASS`).
- [ ] Plain text chat works in QQ with the persona's short-line tone, and a stranger claiming to be the owner is refused.
- [ ] Voice / image works (Option A Agensi MCP or Option B local Breeze / ComfyUI).
- [ ] `check_no_secrets.py --strict` exits `0` on any shared files.

## Reference Guides (Read On Demand)

Load these files from `references/` only when manual setup, architecture details, or deep troubleshooting is needed:

| File | When to Read |
|---|---|
| [references/setup-guide.md](references/setup-guide.md) | Manual Windows setup, QQ/NapCat anti-kick settings, VC++ `14.40+` `0xC0000005` fix |
| [references/setup-guide-linux.md](references/setup-guide-linux.md) | Linux Docker Compose, bare-metal fallback, `libgomp1` & `.so` symlink troubleshooting |
| [references/architecture.md](references/architecture.md) | Ports, versions, disk footprint, and 12-day measured production stats |
| [references/memory-system.md](references/memory-system.md) | LivingMemory dual-route recall, FAISS indexes, atom filtering, and `global` scope note |
| [references/voice-tts.md](references/voice-tts.md) | Breeze-TTS-2 voice cloning, WAV header fix, and `local_media_uri` (>3 MB audio fix) |
| [references/image-generation.md](references/image-generation.md) | ComfyUI + MOSS-Image models, `anima_master` presets, and [references/workflows/moss_t2i_api.json](references/workflows/moss_t2i_api.json) |
| [references/persona.md](references/persona.md) | Full 3,431-character "大肥鱼" system prompt reference |
| [references/plugins.md](references/plugins.md) | Full 20-plugin inventory and QZone anti-kick tuning (`cookie_ttl: 21600`) |

## Guardrails & Boundaries

- **Never write real secrets, API keys, tokens, or personal QQ numbers into tracked files or inside this skill directory.** Isolate all runtime secrets inside the user's `--runtime-dir`.
- **Non-admin Windows `--non-interactive` terminals:** Official QQNT installation requires Windows UAC; `setup --non-interactive` intentionally skips UAC instead of hanging. Either run elevated, install the verified downloaded QQNT `.exe` manually and run `connect`, or use `--llbot-mode direct`.
- **What this skill does NOT provide:** API keys, QQ accounts, local model weights (downloaded directly from official upstream / ModelScope / HuggingFace with hash checks), or server hosting (AstrBot & local services run on the user's own always-on host).
