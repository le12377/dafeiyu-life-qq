#!/usr/bin/env python3
"""Cross-platform top-level entrypoint for the Dafeiyu One-Click Starter Kit.

Examples:
    python dafeiyu.py                  # Interactive one-click menu
    python dafeiyu.py detect           # Auto-detect OS, GPU/CUDA/Vulkan, tools, ports, mirrors
    python dafeiyu.py setup            # Interactive setup & auto-connection wizard
    python dafeiyu.py start            # Launch all enabled services in dependency order
    python dafeiyu.py doctor           # End-to-end health & API verification
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STARTER_DIR = ROOT / "starter"
# Support both repository layout (<repo>/dafeiyu.py + starter/dafeiyu_kit)
# and standalone Agent Skill layout (<skill>/scripts/dafeiyu.py + scripts/dafeiyu_kit)
for _cand in (STARTER_DIR, ROOT):
    if (_cand / "dafeiyu_kit").is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

# Prevent stale PYTHONPATH from leaking into child processes
os.environ.pop("PYTHONPATH", None)
os.environ.setdefault("PYTHONUTF8", "1")

from dafeiyu_kit.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
