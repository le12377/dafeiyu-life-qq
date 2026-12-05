"""Cross-platform service supervisor (start, stop, status, readiness wait)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .constants import LLBOT_PLUGINS
from .detect import parse_version_tuple
from .models import UserProfile
from .utils import (
    atomic_write_json,
    ensure_local_env,
    ensure_private_dir,
    err,
    find_executable,
    http_get_json,
    http_probe,
    info,
    is_port_open,
    is_safe_batch_path,
    is_valid_qq,
    is_windows,
    ok,
    open_private_append,
    read_json,
    run_cmd,
    warn,
)
from .wiring import (
    astrbot_data_dir,
    bind_host_for_local_service,
    comfyui_model_paths_yaml,
    llbot_env_vars,
    resolve_breeze_paths,
    resolve_comfyui_python,
    resolve_embedding_paths,
    resolve_llbot_paths,
    resolve_qq_path,
    sync_persona_to_db,
)

START_ORDER = ("ollama", "breeze", "comfyui", "astrbot", "llbot", "napcat")
STOP_ORDER = ("napcat", "llbot", "astrbot", "comfyui", "breeze", "ollama")


@dataclass
class ServiceStatus:
    name: str
    enabled: bool
    mode: str  # native | docker
    port: int
    pid: Optional[int] = None
    process_alive: bool = False
    port_open: bool = False
    healthy: bool = False
    detail: str = ""
    log_file: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _pids_path(profile: UserProfile) -> Path:
    return Path(profile.runtime_dir).resolve() / "pids.json"


def _logs_dir(profile: UserProfile) -> Path:
    d = Path(profile.runtime_dir).resolve() / "logs"
    ensure_private_dir(d)
    return d


def _load_pid_records(profile: UserProfile) -> Dict[str, Dict[str, Any]]:
    raw = read_json(_pids_path(profile), default={})
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for k, v in raw.items():
        if isinstance(v, int) and v > 0:
            out[str(k)] = {"pid": v, "exe": ""}
        elif isinstance(v, dict) and isinstance(v.get("pid"), int) and v["pid"] > 0:
            out[str(k)] = {"pid": int(v["pid"]), "exe": str(v.get("exe") or "")}
    return out


def _save_pid_records(profile: UserProfile, records: Dict[str, Dict[str, Any]]) -> None:
    atomic_write_json(_pids_path(profile), records, private=True)


def _win32_is_pid_alive(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    SYNCHRONIZE = 0x00100000
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    ERROR_ACCESS_DENIED = 5
    STILL_ACTIVE = 259

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetExitCodeProcess.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL

    handle = k32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED
    try:
        exit_code = wintypes.DWORD()
        if k32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return int(exit_code.value) == STILL_ACTIVE
        return True
    finally:
        k32.CloseHandle(handle)


def _win32_process_image_name(pid: int) -> str:
    try:
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ""
        try:
            buf_size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(1024)
            if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_size)):
                return buf.value
        finally:
            k32.CloseHandle(handle)
    except Exception:
        pass
    return ""


def _linux_is_zombie(pid: int) -> bool:
    stat_file = Path(f"/proc/{pid}/stat")
    if not stat_file.is_file():
        return False
    try:
        text = stat_file.read_text(encoding="utf-8", errors="replace")
        rparen = text.rfind(")")
        if rparen >= 0:
            rest = text[rparen + 1 :].strip().split()
            if rest and rest[0] == "Z":
                return True
    except OSError:
        pass
    return False


def _pid_matches_expected(pid: int, expected_exe: str) -> bool:
    """Verify PID still belongs to the expected executable (guards against PID reuse)."""
    if not expected_exe:
        return True
    exp_stem = Path(expected_exe).name.lower()
    if not exp_stem:
        return True
    if sys.platform == "win32":
        actual = _win32_process_image_name(pid)
        if not actual:
            return True
        return Path(actual).name.lower() == exp_stem
    cmdline_file = Path(f"/proc/{pid}/cmdline")
    if cmdline_file.is_file():
        try:
            raw = cmdline_file.read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="replace").lower()
            if raw.strip():
                return exp_stem in raw
        except OSError:
            pass
    return True


def is_pid_alive(pid: Optional[int]) -> bool:
    if not pid or pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            return _win32_is_pid_alive(int(pid))
        except Exception:
            return False

    # Reap zombie children spawned by our own process (if any)
    try:
        wpid, _ = os.waitpid(int(pid), os.WNOHANG)
        if wpid == int(pid):
            return False
    except ChildProcessError:
        pass
    except OSError:
        pass

    if _linux_is_zombie(int(pid)):
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def terminate_pid(pid: int, *, expected_exe: str = "", timeout: float = 8.0) -> bool:
    """Terminate a process safely after verifying PID identity."""
    if not is_pid_alive(pid):
        return True
    if not _pid_matches_expected(pid, expected_exe):
        warn(f"PID={pid} 当前进程与记录的 {expected_exe} 不符（疑似 PID 复用），跳过终止。")
        return True

    if sys.platform == "win32":
        graceful = run_cmd(["taskkill", "/PID", str(pid), "/T"], timeout=10)
        if graceful.returncode == 0:
            deadline = time.time() + min(timeout, 5.0)
            while time.time() < deadline:
                if not is_pid_alive(pid):
                    return True
                time.sleep(0.25)
        # Headless DETACHED_PROCESS apps don't handle WM_CLOSE; force kill immediately
        run_cmd(["taskkill", "/PID", str(pid), "/T", "/F"], timeout=10)
        deadline_f = time.time() + 2.0
        while time.time() < deadline_f:
            if not is_pid_alive(pid):
                return True
            time.sleep(0.2)
        return not is_pid_alive(pid)

    # POSIX path (guarded so mypy on Windows passes cleanly)
    sigterm = signal.SIGTERM
    sigkill = getattr(signal, "SIGKILL", sigterm)
    killpg_fn = getattr(os, "killpg", None)
    getpgid_fn = getattr(os, "getpgid", None)
    getpgrp_fn = getattr(os, "getpgrp", None)

    use_pg = False
    pgid = pid
    if killpg_fn and getpgid_fn and getpgrp_fn:
        try:
            pgid = int(getpgid_fn(pid))
            use_pg = pgid == pid and pgid != int(getpgrp_fn())
        except OSError:
            use_pg = False

    try:
        if use_pg and killpg_fn:
            killpg_fn(pgid, sigterm)
        else:
            os.kill(pid, sigterm)
    except OSError:
        return not is_pid_alive(pid)

    deadline = time.time() + timeout
    while time.time() < deadline:
        if not is_pid_alive(pid):
            return True
        time.sleep(0.25)

    try:
        if use_pg and killpg_fn:
            killpg_fn(pgid, sigkill)
        else:
            os.kill(pid, sigkill)
    except OSError:
        pass
    deadline_k = time.time() + 2.0
    while time.time() < deadline_k:
        if not is_pid_alive(pid):
            return True
        time.sleep(0.2)
    return not is_pid_alive(pid)


def _service_port(profile: UserProfile, name: str) -> int:
    mapping = {
        "astrbot": int(profile.astrbot_port),
        "llbot": int(profile.llbot_webui_port),
        "napcat": int(profile.napcat_webui_port),
        "breeze": int(profile.breeze_port),
        "comfyui": int(profile.comfyui_port),
        "ollama": int(profile.ollama_port),
    }
    return mapping[name]


def _service_enabled(profile: UserProfile, name: str) -> bool:
    c = profile.components
    return {
        "astrbot": c.astrbot,
        "llbot": c.llbot,
        "napcat": c.napcat,
        "breeze": c.breeze,
        "comfyui": c.comfyui,
        "ollama": c.ollama,
    }.get(name, False)


def _probe_host_candidates(profile: UserProfile, name: str) -> List[str]:
    if profile.deploy_mode == "docker" and name in ("breeze", "comfyui", "ollama"):
        bind_h = bind_host_for_local_service(profile)
        return [bind_h, "127.0.0.1"] if bind_h != "127.0.0.1" else ["127.0.0.1"]
    return ["127.0.0.1"]


def check_service_health(profile: UserProfile, name: str) -> Tuple[bool, str]:
    """Perform a live HTTP/TCP health probe for a single service."""
    port = _service_port(profile, name)
    host = next(
        (h for h in _probe_host_candidates(profile, name) if is_port_open(h, port, timeout=0.6)),
        None,
    )
    if not host:
        return False, f"端口 :{port} 未监听"

    try:
        if name == "breeze":
            st, data = http_get_json(f"http://{host}:{port}/health", timeout=2.0)
            if st == 200 and isinstance(data, dict) and data.get("status") == "ok":
                return True, f"ok (sample_rate={data.get('sample_rate')})"
            return False, f"/health 返回 {st}"
        if name == "comfyui":
            st, data = http_get_json(f"http://{host}:{port}/system_stats", timeout=2.5)
            if st == 200 and isinstance(data, dict) and "system" in data:
                return True, "ComfyUI API 就绪"
            return False, f"/system_stats 返回 {st}"
        if name == "ollama":
            backend = profile.embedding_backend or "llama-server"
            if backend == "llama-server":
                st, data = http_get_json(f"http://{host}:{port}/health", timeout=2.0)
                if st == 200 and isinstance(data, dict) and data.get("status") == "ok":
                    return True, f"llama-server 就绪 ({profile.ollama_model or 'bge-m3'})"
                if st == 503:
                    return False, "llama-server 正在加载模型 (503)"
                st2, data2 = http_get_json(f"http://{host}:{port}/api/tags", timeout=1.5)
                if st2 == 200 and isinstance(data2, dict):
                    cnt = len(data2.get("models") or [])
                    return True, f"Ollama 就绪 ({cnt} 个模型)"
                return False, f"/health 返回 {st}"
            st, data = http_get_json(f"http://{host}:{port}/api/tags", timeout=2.0)
            if st == 200 and isinstance(data, dict):
                cnt = len(data.get("models") or [])
                return True, f"Ollama 就绪 ({cnt} 个模型)"
            return False, f"/api/tags 返回 {st}"
        if name == "astrbot":
            ok_http, st = http_probe(f"http://{host}:{port}/", timeout=2.5)
            ws_up = is_port_open("127.0.0.1", int(profile.ws_reverse_port), timeout=0.5)
            ws_note = f", WS:{profile.ws_reverse_port}={'通' if ws_up else '等待'}"
            return ok_http, f"Dashboard HTTP {st}{ws_note}"
        if name == "llbot":
            ok_http, st = http_probe(f"http://{host}:{port}/", timeout=2.0)
            return ok_http, f"LLBot WebUI HTTP {st}"
        if name == "napcat":
            ok_http, st = http_probe(f"http://{host}:{port}/", timeout=2.0)
            return ok_http, f"WebUI HTTP {st}"
    except Exception as exc:
        return False, f"探活异常: {exc}"
    return True, f"端口 :{port} 已监听"


def _wait_ready(
    profile: UserProfile,
    name: str,
    timeout: float,
    pid: Optional[int] = None,
) -> Tuple[bool, str]:
    deadline = time.time() + timeout
    last_msg = "等待启动..."
    while time.time() < deadline:
        healthy, msg = check_service_health(profile, name)
        if healthy:
            return True, msg
        last_msg = msg
        if pid is not None and not is_pid_alive(pid):
            return (
                False,
                f"进程已提前退出 (PID={pid})，请检查日志 {_logs_dir(profile) / (name + '.log')}",
            )
        time.sleep(1.0)
    return False, f"等待超时 ({int(timeout)}s): {last_msg}"


def _spawn_background(
    cmd: Sequence[str],
    *,
    cwd: Path,
    log_path: Path,
    env: Dict[str, str],
    new_console_on_windows: bool = False,
) -> int:
    if is_windows():
        if new_console_on_windows:
            flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            proc = subprocess.Popen(
                list(cmd),
                cwd=str(cwd),
                env=env,
                creationflags=flags,
            )
            return int(proc.pid)
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
            subprocess, "DETACHED_PROCESS", 0
        )
        with open_private_append(log_path) as log_fh:
            proc = subprocess.Popen(
                list(cmd),
                cwd=str(cwd),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                creationflags=flags,
            )
            return int(proc.pid)

    with open_private_append(log_path) as log_fh:
        proc = subprocess.Popen(
            list(cmd),
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        return int(proc.pid)


def _resolve_astrbot_launch(profile: UserProfile) -> Tuple[List[str], Path, Dict[str, str]]:
    astr_dir = Path(profile.astrbot_dir or (Path(profile.runtime_dir) / "astrbot")).resolve()
    core_dir = astr_dir / "core" if (astr_dir / "core" / "main.py").is_file() else astr_dir
    main_py = core_dir / "main.py"
    if not main_py.is_file():
        raise FileNotFoundError(f"未找到 AstrBot 入口: {main_py}")

    py_candidates = [
        astr_dir / ".venv" / ("Scripts/python.exe" if is_windows() else "bin/python"),
        astr_dir / "venv" / ("Scripts/python.exe" if is_windows() else "bin/python"),
        astr_dir.parent / "venv" / ("Scripts/python.exe" if is_windows() else "bin/python"),
    ]
    py_exe = next((p for p in py_candidates if p.is_file()), None)
    if not py_exe:
        raise FileNotFoundError("未找到 AstrBot Python 虚拟环境，请先运行 `python dafeiyu.py setup`。")

    # Only pass initial password when cmd_config.json doesn't yet store a hashed password
    extra_env: Dict[str, str] = {}
    existing_cfg = read_json(astrbot_data_dir(profile) / "cmd_config.json", default={})
    dash = existing_cfg.get("dashboard") if isinstance(existing_cfg, dict) else None
    has_hash = isinstance(dash, dict) and bool(dash.get("pbkdf2_password") or dash.get("password"))
    if (not has_hash) and profile.astrbot_initial_password:
        extra_env["ASTRBOT_DASHBOARD_INITIAL_PASSWORD"] = profile.astrbot_initial_password
    env = ensure_local_env(extra_env)
    return [str(py_exe), str(main_py)], core_dir, env


def _resolve_comfyui_launch(profile: UserProfile) -> Tuple[List[str], Path, Dict[str, str]]:
    comfy_dir = Path(profile.comfyui_dir or (Path(profile.runtime_dir) / "comfyui")).resolve()
    main_py = comfy_dir / "main.py"
    if not main_py.is_file():
        raise FileNotFoundError(f"未找到 ComfyUI 入口: {main_py}")

    py_exe = resolve_comfyui_python(profile)
    if not py_exe.is_file():
        raise FileNotFoundError("未找到 ComfyUI Python 环境，请先运行 `python dafeiyu.py setup --comfyui`。")

    shared_dir = Path(
        profile.comfyui_shared_models_dir or (Path(profile.runtime_dir) / "shared-models")
    ).resolve()
    bind_host = bind_host_for_local_service(profile)
    cmd = [
        str(py_exe),
        str(main_py),
        "--listen",
        bind_host,
        "--port",
        str(int(profile.comfyui_port)),
        "--input-directory",
        str(shared_dir / "input"),
        "--output-directory",
        str(shared_dir / "output"),
    ]
    managed_yaml = comfyui_model_paths_yaml(profile)
    if managed_yaml.is_file():
        cmd.extend(["--extra-model-paths-config", str(managed_yaml)])
    return cmd, comfy_dir, ensure_local_env()


def _resolve_breeze_launch(profile: UserProfile) -> Tuple[List[str], Path, Dict[str, str]]:
    paths = resolve_breeze_paths(profile)
    if not paths["server"].is_file():
        raise FileNotFoundError(f"未找到 Breeze-TTS-2 服务端: {paths['server']}")
    if not paths["model"].is_file():
        raise FileNotFoundError(f"未找到 Breeze GGUF 模型: {paths['model']}")
    bind_host = bind_host_for_local_service(profile)
    cmd = [
        str(paths["server"]),
        str(paths["model"]),
        "--host",
        bind_host,
        "--port",
        str(int(profile.breeze_port)),
        "--voices-dir",
        str(paths["voices_dir"]),
        "--ws-port",
        "-1",
        "--webui",
    ]
    extra_env: Optional[Dict[str, str]] = None
    if not is_windows():
        prev_ld = os.environ.get("LD_LIBRARY_PATH", "")
        bin_s = str(paths["bin_dir"])
        extra_env = {"LD_LIBRARY_PATH": f"{bin_s}:{prev_ld}" if prev_ld else bin_s}
    return cmd, paths["bin_dir"], ensure_local_env(extra_env)


def _resolve_ollama_launch(profile: UserProfile) -> Tuple[List[str], Path, Dict[str, str]]:
    bind_host = bind_host_for_local_service(profile)
    if (profile.embedding_backend or "llama-server") == "llama-server":
        paths = resolve_embedding_paths(profile)
        if not paths["server"].is_file():
            raise FileNotFoundError(
                f"未找到绿色版 llama-server: {paths['server']}，请先运行 `python dafeiyu.py setup --embedding`。"
            )
        if not paths["model"].is_file():
            raise FileNotFoundError(
                f"未找到本地向量模型 GGUF: {paths['model']}，请先运行 `python dafeiyu.py setup --embedding --download-models`。"
            )
        alias = (profile.ollama_model or "bge-m3").strip()
        cmd = [
            str(paths["server"]),
            "-m",
            str(paths["model"]),
            "--alias",
            alias,
            "--embedding",
            "--pooling",
            "cls",
            "--host",
            bind_host,
            "--port",
            str(int(profile.ollama_port)),
            "-c",
            "2048",
            "-b",
            "2048",
            "-ub",
            "2048",
        ]
        extra_env: Optional[Dict[str, str]] = None
        if not is_windows():
            prev_ld = os.environ.get("LD_LIBRARY_PATH", "")
            bin_s = str(paths["bin_dir"])
            extra_env = {"LD_LIBRARY_PATH": f"{bin_s}:{prev_ld}" if prev_ld else bin_s}
        return cmd, paths["bin_dir"], ensure_local_env(extra_env)

    exe = find_executable(["ollama", "ollama.exe"])
    if not exe and is_windows():
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            cand = Path(local_app) / "Programs" / "Ollama" / "ollama.exe"
            if cand.is_file():
                exe = str(cand)
    if not exe:
        raise FileNotFoundError("未找到 ollama 命令，请先安装 Ollama，或切换 `--embedding-backend llama-server`。")
    extra = {"OLLAMA_HOST": f"{bind_host}:{int(profile.ollama_port)}"}
    return [exe, "serve"], Path(profile.runtime_dir).resolve(), ensure_local_env(extra)


def _node_major_version(node_exe: str) -> int:
    try:
        proc = run_cmd([node_exe, "--version"], timeout=5)
        vt = parse_version_tuple(proc.stdout or proc.stderr or "")
        return vt[0] if vt else 0
    except Exception:
        return 0


def _resolve_llbot_launch(profile: UserProfile) -> Tuple[List[str], Path, Dict[str, str]]:
    paths = resolve_llbot_paths(profile)
    env_map = llbot_env_vars(profile)
    mode = env_map.get("NTQQ_MODE", "native")

    launch_args: List[str] = []
    for p in LLBOT_PLUGINS:
        launch_args.extend(["--plugin", p])
    launch_args.extend(["--ntqq-mode", mode])

    if mode == "native":
        qq_exe = resolve_qq_path(profile)
        if not qq_exe or not Path(qq_exe).is_file():
            raise FileNotFoundError(
                "LLBot 当前为 native 模式，但未找到官方 QQ 客户端；"
                "请先运行 `python dafeiyu.py setup --llbot` 自动下载安装官方 QQ，或通过 `--qq-path <QQ路径>` 指定。"
            )
        env_map["NTQQ_QQ_PATH"] = qq_exe
        launch_args.extend(["--ntqq-qq-path", qq_exe])

    env = ensure_local_env(env_map)

    node_exe = find_executable(["node", "node.exe"])
    if node_exe and paths["entry_js"].is_file() and _node_major_version(node_exe) >= 24:
        cmd = [node_exe, "--enable-source-maps", str(paths["entry_js"])] + launch_args
        cwd = paths["app_dir"]
    elif paths["exe"].is_file():
        cmd = [str(paths["exe"])] + launch_args
        cwd = paths["root"]
    else:
        raise FileNotFoundError(
            f"未找到 LLBot 主程序 ({paths['exe']} 或 Node 24+ 与 {paths['entry_js']})，请先运行 `python dafeiyu.py setup --llbot`。"
        )

    # On headless Linux without DISPLAY/WAYLAND_DISPLAY, wrap native Electron QQ with xvfb-run if installed
    if (
        not is_windows()
        and mode == "native"
        and not os.environ.get("DISPLAY")
        and not os.environ.get("WAYLAND_DISPLAY")
    ):
        xvfb_run = find_executable(["xvfb-run"])
        if xvfb_run:
            cmd = [xvfb_run, "-a"] + cmd

    return cmd, cwd, env


def _resolve_napcat_launch(profile: UserProfile) -> Tuple[List[str], Path, Dict[str, str]]:
    nap_dir = Path(profile.napcat_dir or (Path(profile.runtime_dir) / "napcat")).resolve()
    bot_qq = profile.bot_qq.strip()
    if bot_qq and not is_valid_qq(bot_qq):
        raise ValueError(f"非法的小号 QQ: {bot_qq!r}")

    if is_windows():
        boot = nap_dir / "NapCatWinBootMain.exe"
        if boot.is_file():
            cmd = [str(boot)]
            if bot_qq:
                cmd.append(bot_qq)
            return cmd, nap_dir, ensure_local_env()
        bat = nap_dir / "napcat.bat"
        if bat.is_file():
            if not is_safe_batch_path(str(bat)):
                raise ValueError(f"NapCat 启动脚本路径包含不安全批处理字符: {bat}")
            return ["cmd.exe", "/d", "/c", str(bat)], nap_dir, ensure_local_env()
    else:
        for cand in (nap_dir / "napcat.sh", Path("/opt/QQ/napcat.sh")):
            if cand.is_file():
                cmd = ["bash", str(cand)]
                if bot_qq:
                    cmd.extend(["-q", bot_qq])
                return cmd, cand.parent, ensure_local_env()
    raise FileNotFoundError(
        f"未找到可启动的 NapCat 程序 ({nap_dir})；请先就位 NapCat 本体或改用 Docker 模式。"
    )


def start_services(
    profile: UserProfile,
    *,
    only: Optional[Sequence[str]] = None,
    wait_timeout: float = 45.0,
) -> Dict[str, Tuple[bool, str]]:
    """Start enabled services in dependency order and verify readiness."""
    selected = [s for s in START_ORDER if _service_enabled(profile, s)]
    if only:
        want = {
            ("ollama" if x.strip().lower() in ("embedding", "llama-server") else x.strip().lower())
            for x in only
            if x.strip()
        }
        selected = [s for s in START_ORDER if s in want]

    results: Dict[str, Tuple[bool, str]] = {}
    records = _load_pid_records(profile)
    logs_dir = _logs_dir(profile)

    docker_services = {"astrbot", "llbot", "napcat"} if profile.deploy_mode == "docker" else set()

    for name in selected:
        if name in docker_services:
            continue
        healthy, msg = check_service_health(profile, name)
        if healthy:
            ok(f"{name:<8} 已在运行 ({msg})")
            results[name] = (True, f"已在运行 ({msg})")
            continue

        try:
            if name == "ollama":
                cmd, cwd, env = _resolve_ollama_launch(profile)
                new_console = False
                timeout = max(wait_timeout, 45.0)
            elif name == "breeze":
                cmd, cwd, env = _resolve_breeze_launch(profile)
                new_console = False
                timeout = max(wait_timeout, 45.0)
            elif name == "comfyui":
                cmd, cwd, env = _resolve_comfyui_launch(profile)
                new_console = False
                timeout = max(wait_timeout, 60.0)
            elif name == "astrbot":
                cmd, cwd, env = _resolve_astrbot_launch(profile)
                new_console = False
                timeout = max(wait_timeout, 180.0)
            elif name == "llbot":
                cmd, cwd, env = _resolve_llbot_launch(profile)
                new_console = False
                timeout = max(wait_timeout, 180.0)
            elif name == "napcat":
                cmd, cwd, env = _resolve_napcat_launch(profile)
                new_console = True
                timeout = 15.0
            else:
                continue

            log_path = logs_dir / f"{name}.log"
            info(f"正在启动 {name} ...")
            pid = _spawn_background(
                cmd,
                cwd=cwd,
                log_path=log_path,
                env=env,
                new_console_on_windows=new_console,
            )
            records[name] = {"pid": pid, "exe": cmd[0], "started_at": int(time.time())}
            _save_pid_records(profile, records)

            if name == "napcat" and is_windows():
                ok(f"napcat   已在新窗口启动 (PID={pid})，首次登录请在弹窗中用小号 QQ 扫码")
                results[name] = (True, f"已启动 (PID={pid}，请在小号窗口扫码)")
            else:
                ready, rmsg = _wait_ready(profile, name, timeout=timeout, pid=pid)
                if ready:
                    ok(f"{name:<8} 启动成功 (PID={pid}, {rmsg})")
                    results[name] = (True, f"已启动 (PID={pid}, {rmsg})")
                else:
                    warn(f"{name:<8} 仍在初始化或启动失败: {rmsg}")
                    results[name] = (False, rmsg)

            if name == "astrbot" and results[name][0]:
                time.sleep(1.5)
                ok_p, msg_p = sync_persona_to_db(profile, force_update=False)
                if ok_p:
                    ok(f"人设同步: {msg_p}")
                else:
                    info(f"人设提示: {msg_p}")
            if name == "llbot" and results[name][0] and (profile.llbot_mode or "native") == "native":
                webui_url = f"http://127.0.0.1:{int(profile.llbot_webui_port)}"
                if profile.bot_qq.strip():
                    info(
                        f"LLBot (native) 已自动桥接官方 QQ ({profile.bot_qq.strip()})，"
                        f"打开 {webui_url} 查看状态或扫码登录即可自动连接 AstrBot。"
                    )
                else:
                    info(
                        f"LLBot (native) 已启动：打开 {webui_url} 点击启动官方 QQ 并扫码登录即可自动连接 AstrBot。"
                    )
        except Exception as exc:
            err(f"{name:<8} 启动失败: {exc}")
            results[name] = (False, str(exc))

    docker_targets = [s for s in selected if s in docker_services]
    if docker_targets:
        compose_file = Path(profile.runtime_dir).resolve() / "docker" / "docker-compose.yml"
        docker = find_executable(["docker", "docker.exe"])
        if not docker or not compose_file.is_file():
            for name in docker_targets:
                msg = "缺少 docker 命令或 docker-compose.yml，请先运行 `python dafeiyu.py connect`。"
                err(f"{name:<8} {msg}")
                results[name] = (False, msg)
        else:
            info(f"正在通过 Docker Compose 启动: {', '.join(docker_targets)} ...")
            compose_cmd = [docker, "compose", "-f", str(compose_file), "up", "-d"]
            if (
                "llbot" in docker_targets
                and (profile.llbot_mode or "native") == "native"
                and (compose_file.parent / "Dockerfile.llbot-nativeqq").is_file()
            ):
                compose_cmd.append("--build")
            compose_cmd.extend(docker_targets)
            proc = run_cmd(
                compose_cmd,
                cwd=compose_file.parent,
                timeout=600 if "--build" in compose_cmd else 300,
                capture=False,
            )
            if proc.returncode != 0:
                for name in docker_targets:
                    results[name] = (False, "docker compose up 失败")
            else:
                for name in docker_targets:
                    ready, rmsg = _wait_ready(profile, name, timeout=wait_timeout)
                    if ready:
                        ok(f"{name:<8} Docker 容器已就绪 ({rmsg})")
                        results[name] = (True, f"Docker 就绪 ({rmsg})")
                    else:
                        warn(f"{name:<8} 容器已启动但探活未就绪: {rmsg}")
                        results[name] = (False, rmsg)
                if "astrbot" in docker_targets and results.get("astrbot", (False, ""))[0]:
                    ok_p, msg_p = sync_persona_to_db(profile, force_update=False)
                    if ok_p:
                        ok(f"人设同步: {msg_p}")
                    else:
                        info(f"人设提示: {msg_p}")

    return results


def stop_services(
    profile: UserProfile,
    *,
    only: Optional[Sequence[str]] = None,
) -> Dict[str, Tuple[bool, str]]:
    """Stop managed services gracefully."""
    want = (
        {
            ("ollama" if x.strip().lower() in ("embedding", "llama-server") else x.strip().lower())
            for x in only
            if x.strip()
        }
        if only
        else set(STOP_ORDER)
    )
    results: Dict[str, Tuple[bool, str]] = {}
    records = _load_pid_records(profile)

    docker_services = {"astrbot", "llbot", "napcat"} if profile.deploy_mode == "docker" else set()
    docker_targets = [s for s in STOP_ORDER if s in want and s in docker_services]
    if docker_targets:
        compose_file = Path(profile.runtime_dir).resolve() / "docker" / "docker-compose.yml"
        docker = find_executable(["docker", "docker.exe"])
        if not docker or not compose_file.is_file():
            for name in docker_targets:
                msg = "未找到 docker 命令或 docker-compose.yml，无法停止容器"
                err(f"{name:<8} {msg}")
                results[name] = (False, msg)
        else:
            proc = run_cmd(
                [docker, "compose", "-f", str(compose_file), "stop"] + docker_targets,
                cwd=compose_file.parent,
                timeout=60,
                capture=True,
            )
            for name in docker_targets:
                if proc.returncode == 0:
                    ok(f"{name:<8} Docker 容器已停止")
                    results[name] = (True, "Docker 容器已停止")
                else:
                    err(f"{name:<8} Docker 停止失败: {(proc.stderr or '').strip()[:120]}")
                    results[name] = (False, "Docker 停止失败")

    for name in STOP_ORDER:
        if name not in want or name in docker_services:
            continue
        rec = records.get(name)
        if not rec:
            results[name] = (True, "未由启动包托管运行")
            continue
        pid = int(rec["pid"])
        exp_exe = str(rec.get("exe") or "")
        if not is_pid_alive(pid):
            records.pop(name, None)
            results[name] = (True, "进程已不在运行")
            continue
        stopped = terminate_pid(pid, expected_exe=exp_exe)
        if stopped:
            records.pop(name, None)
            ok(f"{name:<8} 已停止 (PID={pid})")
            results[name] = (True, f"已停止 (PID={pid})")
        else:
            err(f"{name:<8} 无法终止进程 PID={pid}")
            results[name] = (False, f"终止失败 (PID={pid})")

    _save_pid_records(profile, records)
    return results


def get_status(profile: UserProfile) -> List[ServiceStatus]:
    """Collect current status for all 5 services."""
    records = _load_pid_records(profile)
    logs_dir = _logs_dir(profile)
    statuses: List[ServiceStatus] = []

    for name in START_ORDER:
        enabled = _service_enabled(profile, name)
        mode = (
            "docker"
            if (profile.deploy_mode == "docker" and name in ("astrbot", "llbot", "napcat"))
            else "native"
        )
        port = _service_port(profile, name)
        rec = records.get(name) if mode == "native" else None
        pid = int(rec["pid"]) if rec else None
        alive = is_pid_alive(pid) if pid else False
        port_up = any(
            is_port_open(h, port, timeout=0.5) for h in _probe_host_candidates(profile, name)
        )
        healthy, detail = check_service_health(profile, name) if port_up else (False, "未运行")
        statuses.append(
            ServiceStatus(
                name=name,
                enabled=enabled,
                mode=mode,
                port=port,
                pid=pid if alive else None,
                process_alive=alive,
                port_open=port_up,
                healthy=healthy,
                detail=detail,
                log_file=str(logs_dir / f"{name}.log"),
            )
        )
    return statuses


def format_status_table(statuses: List[ServiceStatus]) -> str:
    lines = [
        f"{'服务':<10} {'启用':<6} {'模式':<8} {'端口':<7} {'状态':<10} {'详情'}",
        "-" * 72,
    ]
    for st in statuses:
        en = "是" if st.enabled else "否"
        state = (
            "RUNNING"
            if st.healthy
            else ("STARTING" if st.port_open or st.process_alive else "STOPPED")
        )
        pid_note = f" [PID={st.pid}]" if st.pid else ""
        lines.append(
            f"{st.name:<10} {en:<6} {st.mode:<8} :{st.port:<6} {state:<10} {st.detail}{pid_note}"
        )
    return "\n".join(lines)
