#!/usr/bin/env bash
# 大肥鱼一键启动包 Linux / macOS 入口
# 用法:
#   ./start.sh                 # 打开交互式一键菜单
#   ./start.sh detect          # 自动检测系统 / GPU / CUDA / Vulkan / Docker / 端口 / 镜像
#   ./start.sh setup           # 一键部署与自动连接向导
#   ./start.sh start           # 按依赖顺序启动全部已启用服务
#   ./start.sh doctor          # 全链路连通性体检

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENTRY_PY="${SCRIPT_DIR}/dafeiyu.py"

export PYTHONUTF8=1
export PYTHONDONTWRITEBYTECODE=1
unset PYTHONPATH || true

check_py() {
    local py="$1"
    command -v "$py" >/dev/null 2>&1 || return 1
    "$py" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null
}

if check_py python3; then
    exec python3 "$ENTRY_PY" "$@"
elif check_py python; then
    exec python "$ENTRY_PY" "$@"
fi

# Fallback: use or bootstrap uv -> Python 3.12 automatically
UV_BIN=""
if command -v uv >/dev/null 2>&1; then
    UV_BIN="$(command -v uv)"
elif [ -x "${HOME}/.local/bin/uv" ]; then
    UV_BIN="${HOME}/.local/bin/uv"
elif [ -x "${HOME}/.cargo/bin/uv" ]; then
    UV_BIN="${HOME}/.cargo/bin/uv"
fi

IS_JSON=0
for arg in "$@"; do
    if [ "$arg" = "--json" ]; then
        IS_JSON=1
        break
    fi
done

if [ -z "$UV_BIN" ]; then
    echo "[INFO] 未检测到 Python 3.9+，正在通过 TLS 1.2 自动引导安装 uv 以拉取独立 Python 3.12 ..." >&2
    TMP_UV_SCRIPT="$(mktemp)"
    trap 'rm -f "$TMP_UV_SCRIPT"' EXIT
    if command -v curl >/dev/null 2>&1; then
        curl --proto '=https' --tlsv1.2 -LsSf https://astral.sh/uv/install.sh -o "$TMP_UV_SCRIPT"
    elif command -v wget >/dev/null 2>&1; then
        wget --https-only --secure-protocol=TLSv1_2 -qO "$TMP_UV_SCRIPT" https://astral.sh/uv/install.sh
    else
        echo "[FAIL] 缺少 python3 与 curl/wget，请先安装 Python 3.12 或 curl。" >&2
        exit 1
    fi
    if [ "$IS_JSON" -eq 1 ]; then
        sh "$TMP_UV_SCRIPT" >&2
    else
        sh "$TMP_UV_SCRIPT"
    fi
    rm -f "$TMP_UV_SCRIPT"
    if [ -x "${HOME}/.local/bin/uv" ]; then
        UV_BIN="${HOME}/.local/bin/uv"
    elif [ -x "${HOME}/.cargo/bin/uv" ]; then
        UV_BIN="${HOME}/.cargo/bin/uv"
    elif command -v uv >/dev/null 2>&1; then
        UV_BIN="$(command -v uv)"
    fi
fi

if [ -n "$UV_BIN" ]; then
    UV_DIR="$(dirname "$UV_BIN")"
    case ":${PATH}:" in
        *":${UV_DIR}:"*) ;;
        *) export PATH="${UV_DIR}:${PATH}" ;;
    esac
    if [ "$IS_JSON" -eq 1 ]; then
        exec "$UV_BIN" run --quiet --python 3.12 "$ENTRY_PY" "$@"
    fi
    exec "$UV_BIN" run --python 3.12 "$ENTRY_PY" "$@"
fi

echo "[FAIL] 未找到可用的 Python 3.9+ 或 uv，请先安装 Python 3.12。" >&2
exit 1
