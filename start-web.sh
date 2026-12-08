#!/usr/bin/env bash
# 大肥鱼一体化 Web 控制台 Linux / macOS 一键入口
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "${SCRIPT_DIR}/start.sh" web "$@"
