# dafeiyu-life skill

**Standard Agent Skill for deploying the "大肥鱼" (dafeiyu-life) AI companion QQ bot (Windows & Linux) — clones the latest GitHub repository first and seamlessly falls back to the bundled self-contained One-Click Starter Kit when offline or blocked, with zero pre-installed Python, Git, or Ollama required.**

Source repository: https://github.com/le12377/dafeiyu-life-qq (built on zexuan604's tutorial [BV1ZSnU6REuC](https://www.bilibili.com/video/BV1ZSnU6REuC)).

## Quick Start

Install or extract `dafeiyu-life/` into your agent's `skills/` directory (e.g. `.agents/skills/dafeiyu-life/` or `~/.claude/skills/dafeiyu-life/`). The agent follows `SKILL.md`:
1. **First tries cloning the latest GitHub repo** (`https://github.com/le12377/dafeiyu-life-qq.git`) to get the newest code and fixes.
2. **If GitHub clone/fetch fails**, seamlessly falls back to running the bundled starter kit inside this skill:

```bash
python3 -B scripts/dafeiyu.py detect --json
python3 -B scripts/dafeiyu.py setup --non-interactive --beginner --llbot-mode direct \
  --owner-qq <OWNER_QQ> --bot-qq <BOT_QQ>
python3 -B scripts/dafeiyu.py start --no-browser
python3 -B scripts/dafeiyu.py doctor --json
```

Bundled plugin directories are preserved by default. Add `--overwrite-bundled-plugins` to `setup` or `connect` only when you want the packaged copy restored; the old directory is backed up first as `<plugin-name>.dafeiyu-backup` (with a numeric suffix on collisions).

## Highlights

- **GitHub-first with offline-safe bundled fallback** — always prefers the latest upstream GitHub repo, and falls back automatically to the self-contained Python 3.9+ starter kit (`scripts/dafeiyu.py` + `scripts/dafeiyu_kit/` + `assets/`) if GitHub is unreachable.
- **Zero pre-installed dev tools** — starter scripts auto-bootstrap `uv` + Python 3.12, missing `git` automatically falls back to official GitHub `.zip` source archive downloads, and local 1024-dim `bge-m3` memory runs on portable `llama-server` without Ollama (~418 MB Q4_K_M, ModelScope China CDN with HuggingFace fallback).
- **Beginner Express mode (`--beginner`) & auto-open WebUI** — 3-question beginner flow with upfront 3-minute prep card, fail-closed whitelist, and automatic browser launch for LLBot/NapCat QR login + AstrBot Dashboard on interactive desktop runs.
- **Active QQ backend default (`--qq-backend llbot`)** — handles NapCat's Nov 2026 release archival via LuckyLilliaBot (`direct` zero-QQ headless or `native` official QQNT bridge), while auto-reusing existing NapCat installs (`--qq-backend napcat`).
- **OS runtime auto-fixes** — checks and installs Windows `msvcp140.dll >= 14.40` (VC++ 2015–2022 Redistributable, preventing `0xC0000005`) and Linux `libgomp1` (`libgomp.so.1`) plus safe intra-directory `.so` symlink extraction.
- **All 5 bundled fix/companion plugins + 3,431-character redacted persona** ready in `assets/`.

## Directory Structure (`agentskills.io` Standard)

```text
dafeiyu-life/
├── SKILL.md                       # Primary workflow (GitHub clone first -> bundled fallback)
├── README.md                      # This overview
├── scripts/
│   ├── dafeiyu.py                 # Cross-platform one-click CLI entrypoint
│   ├── dafeiyu_kit/               # Pure stdlib starter engine (detect/install/wire/supervise/doctor)
│   └── check_no_secrets.py        # Strict secret scanner
├── assets/
│   ├── config-templates/          # Redacted cmd_config, livingmemory, anima_master, docker-compose, Agensi MCP
│   ├── custom-plugins/            # All 5 bundled fix/companion plugins
│   └── personas/                  # Redacted 3,431-character 大肥鱼 persona & begin dialogs
└── references/                    # On-demand manual setup guides, architecture, memory, voice, image, workflows
```

## What is NOT Included

No real API keys, QQ accounts, model weights, chat logs, or memory databases. Verified clean with `python3 -B scripts/check_no_secrets.py . --strict`.
