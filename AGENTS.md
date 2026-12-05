# AGENTS.md — Dafeiyu QQ Bot (`dafeiyu-life-qq`)

This repository ships a **cross-platform One-Click Starter Kit** (Windows & Linux) at the repository root — use it first instead of walking users through manual JSON editing.

## Fast Entrypoints

- **Windows (double-click / PowerShell):** `start.bat` or `.\start.ps1`
- **Linux / macOS:** `./start.sh`
- **Direct Python CLI (stdlib-only, Python 3.9+):** `python dafeiyu.py`
- **Full kit docs:** `starter/README.md`
- **Agent skill (manual reference & architecture):** `skill/dafeiyu-life/SKILL.md`

## Standard Agent Workflow

1. **Auto-detect OS, GPU/CUDA/Vulkan, software, ports, existing installs, and China mirrors:**
   ```bash
   python dafeiyu.py detect --json
   ```
2. **Deploy & auto-connect selected components (all components are modular & optional):**
   ```bash
   # Pass API keys via environment variables (safer than CLI argv):
   export NVIDIA_API_KEY="<your-nvapi-key>"     # PowerShell: $env:NVIDIA_API_KEY = "..."
   python dafeiyu.py setup --non-interactive --profile auto \
     --owner-qq <OWNER_QQ> --bot-qq <BOT_QQ>

   # Or pick exact components (QQ backend auto-selects existing NapCat, or LLBot for fresh installs):
   export LLBOT_AUTH_TOKEN="<from-auth.luckylillia.com>"  # only needed for LLBot
   python dafeiyu.py setup --non-interactive \
     --astrbot --qq-backend llbot --nvidia-api --breeze --comfyui --ollama \
     --download-models
   ```
   - Supports `--beginner` (fast 3-question / lightweight core companion stack without heavy GPU downloads), `--deploy-mode auto|native|docker`, `--qq-backend auto|llbot|napcat` (defaults to **LLBot / LuckyLilliaBot**; in non-elevated `--non-interactive` Windows shells where UAC cannot prompt, `native` cleanly skips UAC and recommends `--llbot-mode direct`), and `--embedding-backend auto|llama-server|ollama` + `--embedding-quant q4_k_m|q8_0|fp16` (defaults to **portable `llama-server` + `bge-m3` GGUF**, requiring no Ollama installation).
   - **Zero-Git resilient:** If `git` is missing or `git clone` fails after retries, repository fetches automatically fall back to downloading official GitHub source `.zip` archives.
   - Automatically remembers custom `--runtime-dir` in gitignored `.dafeiyu/last_runtime.txt` so subsequent `start`/`status`/`doctor`/`stop` commands work without repeating `--runtime-dir`.
   - Automatically aligns AstrBot <-> LLBot/NapCat OneBot v11 reverse WebSocket URL & random shared token (`ws://127.0.0.1:6199/ws` or `ws://astrbot:6199/ws`), NVIDIA Free API (`nemotron-3-ultra-550b` + `nemotron-3.5-super-vl-120b`), Breeze-TTS-2 (`8137`), ComfyUI MOSS-Image (`8188` + `anima_master`), local `bge-m3` embedding (`11434` via portable `llama-server` or Ollama + `livingmemory` with pre-installed plugin requirements), the 5 bundled fix plugins, and the 3,431-character `大肥鱼` persona.
3. **Start services in dependency order (`ollama -> breeze -> comfyui -> astrbot -> llbot/napcat`):**
   ```bash
   python dafeiyu.py start --no-browser   # omit --no-browser in interactive desktop shells to auto-open WebUIs
   ```
4. **Verify end-to-end connections & live APIs:**
   ```bash
   python dafeiyu.py doctor --json
   ```
5. **Optional helpers:**
   - Re-align configs idempotently after any change: `python dafeiyu.py connect`
   - Clone a Breeze voice from WAV + exact transcript: `python dafeiyu.py clone-voice --ref-audio <wav> --ref-text "<transcript>" --voice-id dafeiyu`
   - Sync persona into AstrBot SQLite DB: `python dafeiyu.py sync-persona`
   - Stop managed services: `python dafeiyu.py stop`

## Critical Guardrails

- **Never write real secrets, API keys, tokens, or bot QQ numbers into git-tracked files.** The starter kit isolates all live configs, keys, models, logs, and PIDs inside `dafeiyu-runtime/` (which is `.gitignore`d).
- **ASCII-only paths without spaces** are required for NapCat DLL injection and Breeze-TTS-2 DLL loading.
- **QQ backend note (NapCat archived Nov 2026):** `NapNeko/NapCatQQ` archived its GitHub Releases in Nov 2026. The starter kit therefore defaults to **LLBot (`LuckyLilliaDev/LuckyLilliaBot`) in `native` mode** for fresh installs: it downloads SHA-256-verified LLBot binaries, auto-detects or downloads official Tencent QQNT (`9.9.38` Windows `.exe` via `winget-pkgs` SHA-256 / `3.2.36` Linux `.deb` via AUR SHA-512, plus auto-generated `Dockerfile.llbot-nativeqq` for Linux Docker), and wires `NTQQ_MODE=native` + `NTQQ_QQ_PATH` + `nativeqq_config.json` + AstrBot OneBot v11 reverse WS automatically (use `--llbot-mode direct` if headless pure protocol is preferred). Existing local NapCat installs are still auto-detected and seamlessly reused (`--napcat-dir`, `--napcat-archive`, or `--napcat-image`).
- **Before any git commit/push**, verify zero leaked credentials across the repository:
  ```bash
  python -B skill/dafeiyu-life/scripts/check_no_secrets.py .
  python -B skill/dafeiyu-life/scripts/check_no_secrets.py starter --strict
  ```
