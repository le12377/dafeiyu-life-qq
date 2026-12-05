# -*- coding: utf-8 -*-
"""
Standalone secret scanner for a dafeiyu-life style config folder.

Checks a directory tree for leaked real credentials before the configs are
shared or published. Exit code 0 = clean, 1 = hits found (fix them first).

This is a generic pattern scanner. It does NOT need the author's local
secrets file (tools/secrets.local.json in the source repo) — it flags
anything that *looks* like a real secret, so placeholders are safe and
real values are caught.

Usage:
    python check_no_secrets.py <config-folder> [--strict]

--strict also flags absolute Windows paths and bare
QQ numbers, which the default mode leaves alone because the owner's QQ
number is intentionally public in the source repo.
"""
import os
import re
import sys

PATTERNS = [
    ("sk-api-key", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("nvapi-key", re.compile(r"\bnvapi-[A-Za-z0-9_\-]{20,}")),
    ("bearer-token", re.compile(r"Bearer\s+(?!<REDACTED)[A-Za-z0-9_\-]{20,}")),
    ("pbkdf2-hash", re.compile(r"pbkdf2_sha256\$(?!<)[\w$]{10,}")),
    ("hex-secret", re.compile(r"\b[0-9a-f]{32,}\b")),
    ("sessdata-cookie", re.compile(
        r"sessdata[\"']?\s*[:=]\s*[\"']?(?!<REDACTED)[A-Za-z0-9%*_\-]{12,}", re.I)),
    ("quoted-secret-field", re.compile(
        r'"(?:api_key|apikey|token|password|secret|refresh_token|access_key|'
        r'secret_access_key|jwt_secret|ws_reverse_token|napcat_webui_token|'
        r'llbot_auth_token|llbot_webui_token|astrbot_initial_password|'
        r'nvidia_api_key|deepseek_api_key)"'
        r'\s*:\s*"(?!<REDACTED|%|unused|ollama|auto|local)[A-Za-z0-9$+/=_\-]{16,}"',
        re.I)),
    ("env-dashboard-password", re.compile(
        r'ASTRBOT_DASHBOARD_INITIAL_PASSWORD\s*=\s*(?!\$\{|"新密码"|<)[A-Za-z0-9$+/=_\-]{8,}')),
]

STRICT_PATTERNS = [
    ("abs-windows-path", re.compile(
        r"\b[A-Za-z]:[\\/]{1,2}(Users|AstrBot|Comfy|breeze|Program)", re.I)),
    ("bare-qq-number", re.compile(r'(?<!"seed": )(?<![\d<>])\b[1-9]\d{8,9}\b(?![\d>])')),
]

SKIP_DIRS = {".git", "__pycache__", "node_modules", ".omx", "dafeiyu-runtime", ".dafeiyu", ".pytest_cache", ".mypy_cache"}
SKIP_EXTS = {".jpg", ".png", ".wav", ".m4a", ".gif", ".exe", ".dll", ".zip", ".pyc"}
MAX_BYTES = 20 * 1024 * 1024


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python check_no_secrets.py <config-folder> [--strict]")
        return 2
    root = sys.argv[1]
    strict = "--strict" in sys.argv
    patterns = PATTERNS + (STRICT_PATTERNS if strict else [])
    if not os.path.isdir(root):
        print("not a directory: %s" % root)
        return 2

    hits = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            path = os.path.join(dirpath, name)
            if os.path.splitext(name)[1].lower() in SKIP_EXTS:
                continue
            if os.path.getsize(path) > MAX_BYTES:
                continue
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            for label, pattern in patterns:
                for m in pattern.finditer(text):
                    line = text[:m.start()].count("\n") + 1
                    hits.setdefault((rel, label), []).append(
                        (line, m.group(0)[:70]))

    if not hits:
        print("CLEAN — no secrets found. (%s mode)"
              % ("strict" if strict else "default"))
        return 0
    print("=== %d hit groups, fix before sharing ===" % len(hits))
    for (rel, label), occ in sorted(hits.items()):
        print("%-60s %-20s x%d" % (rel, label, len(occ)))
        for line, frag in occ[:2]:
            print("        L%-6d %s" % (line, frag))
    return 1


if __name__ == "__main__":
    sys.exit(main())
