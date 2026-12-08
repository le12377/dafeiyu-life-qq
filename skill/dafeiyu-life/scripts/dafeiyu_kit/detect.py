"""Cross-platform environment, GPU/CUDA/Vulkan, tool, port, and mirror detector."""

from __future__ import annotations

import concurrent.futures
import ctypes
import os
import platform
import re
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .constants import (
    DEFAULT_PORTS,
    HF_CHINA_MIRROR_HOST,
    HF_OFFICIAL_HOST,
    MIN_DISK_CORE_GB,
    MIN_DISK_FULL_GB,
    MIN_GLIBC_BREEZE,
    MIN_PYTHON_ASTRBOT,
    MIN_VRAM_BREEZE_Q4_GB,
    MIN_VRAM_BREEZE_Q6_GB,
    MIN_VRAM_BREEZE_Q8_GB,
    MIN_VRAM_COMFYUI_GB,
    MIN_WIN_MSVCP140,
    PYPI_CHINA_MIRROR_INDEX,
    PYPI_OFFICIAL_INDEX,
)
from .models import (
    EnvReport,
    ExistingInstall,
    GpuInfo,
    NetworkProbe,
    PortStatus,
    ToolInfo,
)
from .utils import (
    default_runtime_dir,
    find_executable,
    http_get_json,
    http_probe,
    is_ascii_no_spaces,
    is_port_open,
    redact_url,
    run_cmd,
)


def parse_version_tuple(text: str) -> Optional[Tuple[int, ...]]:
    """Extract the first numeric version tuple (e.g. '3.12.16' -> (3, 12, 16))."""
    if not text:
        return None
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    if not m:
        return None
    parts = [int(m.group(1)), int(m.group(2))]
    if m.group(3) is not None:
        parts.append(int(m.group(3)))
    return tuple(parts)


def select_pytorch_flavor(gpus: List[GpuInfo], os_name: str) -> str:
    """Pick the best PyTorch wheel flavor from detected GPUs."""
    nvidia = [g for g in gpus if g.vendor == "nvidia"]
    if nvidia:
        best = max(nvidia, key=lambda g: g.vram_mb or 0)
        cuda_ver = parse_version_tuple(best.cuda_version or "")
        if cuda_ver is not None:
            if cuda_ver >= (12, 8):
                return "cu128"
            if cuda_ver >= (12, 6):
                return "cu126"
            if cuda_ver >= (12, 4):
                return "cu124"
            if cuda_ver >= (12, 1):
                return "cu121"
            if cuda_ver >= (11, 8):
                return "cu118"
            return "cpu"
        return "cu124"
    if os_name == "linux" and any(g.vendor == "amd" for g in gpus):
        return "rocm"
    return "cpu"


def _detect_os_info() -> Tuple[str, str, str, str, Optional[str]]:
    sys_name = platform.system().lower()
    if sys_name.startswith("win"):
        os_name = "windows"
    elif sys_name.startswith("linux"):
        os_name = "linux"
    elif sys_name.startswith("darwin"):
        os_name = "darwin"
    else:
        os_name = sys_name or "unknown"

    os_release = platform.version() if os_name == "windows" else platform.release()
    arch = platform.machine().lower() or "unknown"
    distro = ""
    glibc_ver: Optional[str] = None

    if os_name == "windows":
        distro = f"Windows {platform.release()} ({platform.version()})"
    elif os_name == "linux":
        os_rel = Path("/etc/os-release")
        if os_rel.is_file():
            try:
                text = os_rel.read_text(encoding="utf-8", errors="replace")
                m = re.search(r'^PRETTY_NAME="?([^"\n]+)"?', text, re.M)
                if m:
                    distro = m.group(1).strip()
            except OSError:
                pass
        try:
            libc_name, libc_ver = platform.libc_ver()
            if libc_name and libc_name.lower() == "glibc" and libc_ver:
                glibc_ver = libc_ver
        except Exception:
            pass
        if not glibc_ver and shutil.which("ldd"):
            try:
                proc = run_cmd(["ldd", "--version"], timeout=5)
                first_lines = (proc.stdout or proc.stderr or "").splitlines()[:1]
                if first_lines and ("glibc" in first_lines[0].lower() or "gnu libc" in first_lines[0].lower()):
                    vt = parse_version_tuple(first_lines[0])
                    if vt:
                        glibc_ver = ".".join(str(x) for x in vt)
            except Exception:
                pass
    else:
        distro = platform.platform()

    return os_name, os_release, arch, distro, glibc_ver


def _detect_ram_gb(os_name: str) -> float:
    if os_name == "windows":
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat_mem = MEMORYSTATUSEX()
            stat_mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if sys.platform == "win32":
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat_mem)):  # type: ignore[attr-defined]
                    return round(stat_mem.ullTotalPhys / (1024**3), 1)
        except Exception:
            pass
    elif os_name == "linux":
        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            try:
                for line in meminfo.read_text(encoding="utf-8", errors="replace").splitlines():
                    if line.startswith("MemTotal:"):
                        kb = int(line.split()[1])
                        return round(kb / (1024 * 1024), 1)
            except Exception:
                pass
    return 0.0


def _detect_disk_free_gb(target_dir: Path) -> float:
    probe = target_dir
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(str(probe))
        return round(usage.free / (1024**3), 1)
    except OSError:
        return 0.0


def parse_nvidia_smi_output(query_stdout: str, header_stdout: str = "") -> List[GpuInfo]:
    """Parse `nvidia-smi --query-gpu=...` CSV output and optional header for CUDA version."""
    cuda_version: Optional[str] = None
    if header_stdout:
        m = re.search(r"CUDA Version:\s*([0-9]+\.[0-9]+)", header_stdout)
        if m:
            cuda_version = m.group(1)

    gpus: List[GpuInfo] = []
    for raw_line in query_stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        name = parts[0]
        vram_mb: Optional[int] = None
        m_mem = re.search(r"(\d+)", parts[1])
        if m_mem:
            vram_mb = int(m_mem.group(1))
        driver = parts[2] if len(parts) >= 3 else None
        gpus.append(
            GpuInfo(
                name=name,
                vendor="nvidia",
                vram_mb=vram_mb,
                driver_version=driver,
                cuda_version=cuda_version,
                source="nvidia-smi",
            )
        )
    return gpus


def _detect_gpus(os_name: str) -> List[GpuInfo]:
    gpus: List[GpuInfo] = []
    nvidia_smi = find_executable(["nvidia-smi", "nvidia-smi.exe"])
    if not nvidia_smi and os_name == "windows":
        candidate = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
        if candidate.is_file():
            nvidia_smi = str(candidate)

    if nvidia_smi:
        query_out = ""
        header_out = ""
        try:
            q_proc = run_cmd(
                [
                    nvidia_smi,
                    "--query-gpu=name,memory.total,driver_version",
                    "--format=csv,noheader,nounits",
                ],
                timeout=8,
            )
            if q_proc.returncode == 0:
                query_out = q_proc.stdout or ""
        except Exception:
            pass
        if query_out.strip():
            try:
                h_proc = run_cmd([nvidia_smi], timeout=8)
                if h_proc.returncode == 0:
                    header_out = h_proc.stdout or ""
            except Exception:
                pass
            gpus.extend(parse_nvidia_smi_output(query_out, header_out))

    if not gpus and os_name == "windows":
        ps = find_executable(["powershell", "pwsh"])
        if ps:
            try:
                proc = run_cmd(
                    [
                        ps,
                        "-NoProfile",
                        "-Command",
                        "Get-CimInstance Win32_VideoController | ForEach-Object { \"$($_.Name)|$($_.AdapterRAM)|$($_.DriverVersion)\" }",
                    ],
                    timeout=10,
                )
                if proc.returncode == 0:
                    for line in proc.stdout.splitlines():
                        parts = [p.strip() for p in line.split("|")]
                        if not parts or not parts[0]:
                            continue
                        name = parts[0]
                        low = name.lower()
                        if "microsoft basic" in low or "virtual" in low:
                            continue
                        vendor = (
                            "nvidia"
                            if "nvidia" in low or "geforce" in low or "rtx" in low
                            else "amd"
                            if "amd" in low or "radeon" in low
                            else "intel"
                            if "intel" in low
                            else "unknown"
                        )
                        vram_mb = None
                        if len(parts) > 1 and parts[1].isdigit() and int(parts[1]) > 0:
                            vram_mb = int(int(parts[1]) / (1024 * 1024))
                        driver = parts[2] if len(parts) > 2 else None
                        gpus.append(
                            GpuInfo(
                                name=name,
                                vendor=vendor,
                                vram_mb=vram_mb,
                                driver_version=driver,
                                source="wmi",
                            )
                        )
            except Exception:
                pass
    elif not gpus and os_name == "linux":
        lspci = find_executable(["lspci"])
        if lspci:
            try:
                proc = run_cmd([lspci], timeout=6)
                if proc.returncode == 0:
                    for line in proc.stdout.splitlines():
                        if not re.search(r"VGA compatible controller|3D controller|Display controller", line, re.I):
                            continue
                        desc = line.split(":", 2)[-1].strip()
                        low = desc.lower()
                        vendor = (
                            "nvidia"
                            if "nvidia" in low
                            else "amd"
                            if "amd" in low or "ati" in low or "radeon" in low
                            else "intel"
                            if "intel" in low
                            else "unknown"
                        )
                        gpus.append(GpuInfo(name=desc, vendor=vendor, source="lspci"))
            except Exception:
                pass

    return gpus


_VIRTUAL_GPU_KEYWORDS = (
    "vmware",
    "virtualbox",
    "vbox",
    "microsoft basic",
    "basic render",
    "qxl",
    "parallels",
    "hyper-v",
    "llvmpipe",
    "swiftshader",
    "rdpdd",
    "virtio",
)


def is_virtual_gpu(name: str) -> bool:
    """Return True if GPU adapter name belongs to a virtual/software display driver."""
    low = (name or "").lower()
    return any(tok in low for tok in _VIRTUAL_GPU_KEYWORDS)


def _detect_vulkan(os_name: str, gpus: List[GpuInfo]) -> Tuple[bool, str]:
    vinfo = find_executable(["vulkaninfo", "vulkaninfo.exe"])
    if vinfo:
        try:
            proc = run_cmd([vinfo, "--summary"], timeout=8)
            out = (proc.stdout or "") + "\n" + (proc.stderr or "")
            if proc.returncode == 0 and ("deviceName" in out or "GPU" in out):
                names = [m.strip() for m in re.findall(r"deviceName\s*=\s*(.+)", out)]
                real_names = [n for n in names if not is_virtual_gpu(n)]
                if names and not real_names:
                    return False, f"仅检测到虚拟/软件显卡 ({names[0]})，不启用硬件 Vulkan"
                dev = real_names[0] if real_names else (names[0] if names else "vulkaninfo ok")
                return True, dev
        except Exception:
            pass

    if os_name == "windows":
        dll = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "vulkan-1.dll"
        real_gpus = [g for g in gpus if not is_virtual_gpu(g.name)]
        if gpus and not real_gpus:
            return False, f"检测到虚拟显卡 ({gpus[0].name})，跳过硬件 Vulkan"
        if dll.is_file() and real_gpus:
            return True, f"vulkan-1.dll 已就绪 ({real_gpus[0].name})"
        if dll.is_file():
            return False, "仅检测到 vulkan-1.dll 但未发现物理显卡"
        return False, "未检测到 vulkan-1.dll（请更新显卡驱动）"

    if os_name == "linux":
        icd_dirs = [Path("/usr/share/vulkan/icd.d"), Path("/etc/vulkan/icd.d")]
        icds = [p.name for d in icd_dirs if d.is_dir() for p in d.glob("*.json")]
        libs = [
            Path("/usr/lib/x86_64-linux-gnu/libvulkan.so.1"),
            Path("/usr/lib64/libvulkan.so.1"),
            Path("/usr/lib/libvulkan.so.1"),
        ]
        if any(p.is_file() for p in libs) and icds:
            return True, f"libvulkan.so.1 + ICD ({', '.join(icds[:3])})"
        if any(p.is_file() for p in libs):
            return True, "libvulkan.so.1 已安装"
        return False, "未检测到 libvulkan.so.1（可安装 libvulkan1 / vulkan-tools，或自动回退 CPU）"

    return False, "未检测到 Vulkan"


def get_windows_dll_version(dll_path: Path) -> Optional[Tuple[int, int, int, int]]:
    """Read Windows PE file version (major, minor, build, revision) via Win32 version.dll."""
    if sys.platform != "win32" or not _safe_is_file(dll_path):
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _VSFixedFileInfo(ctypes.Structure):
            _fields_ = [
                ("dwSignature", wintypes.DWORD),
                ("dwStrucVersion", wintypes.DWORD),
                ("dwFileVersionMS", wintypes.DWORD),
                ("dwFileVersionLS", wintypes.DWORD),
                ("dwProductVersionMS", wintypes.DWORD),
                ("dwProductVersionLS", wintypes.DWORD),
                ("dwFileFlagsMask", wintypes.DWORD),
                ("dwFileFlags", wintypes.DWORD),
                ("dwFileOS", wintypes.DWORD),
                ("dwFileType", wintypes.DWORD),
                ("dwFileSubtype", wintypes.DWORD),
                ("dwFileDateMS", wintypes.DWORD),
                ("dwFileDateLS", wintypes.DWORD),
            ]

        ver_dll = ctypes.WinDLL("version", use_last_error=True)  # type: ignore[attr-defined]
        ver_dll.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        ver_dll.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        ver_dll.GetFileVersionInfoW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
        ]
        ver_dll.GetFileVersionInfoW.restype = wintypes.BOOL
        ver_dll.VerQueryValueW.argtypes = [
            wintypes.LPCVOID,
            wintypes.LPCWSTR,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.UINT),
        ]
        ver_dll.VerQueryValueW.restype = wintypes.BOOL

        dummy = wintypes.DWORD(0)
        size = int(ver_dll.GetFileVersionInfoSizeW(str(dll_path), ctypes.byref(dummy)))
        if size <= 0:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver_dll.GetFileVersionInfoW(str(dll_path), 0, size, buf):
            return None
        ptr = ctypes.c_void_p()
        length = wintypes.UINT(0)
        if not ver_dll.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return None
        if not ptr.value or int(length.value) < ctypes.sizeof(_VSFixedFileInfo):
            return None
        fi = ctypes.cast(ptr, ctypes.POINTER(_VSFixedFileInfo)).contents
        ms = int(fi.dwFileVersionMS)
        ls = int(fi.dwFileVersionLS)
        return ((ms >> 16) & 0xFFFF, ms & 0xFFFF, (ls >> 16) & 0xFFFF, ls & 0xFFFF)
    except Exception:
        return None


def _detect_vc_redist(os_name: str) -> Optional[bool]:
    if os_name != "windows":
        return None
    sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    vcr = sys32 / "vcruntime140_1.dll"
    msvcp = sys32 / "msvcp140.dll"
    if not (vcr.is_file() and msvcp.is_file()):
        return False
    ver = get_windows_dll_version(msvcp)
    if ver is not None and (ver[0], ver[1]) < MIN_WIN_MSVCP140:
        return False
    return True


def has_linux_libgomp() -> bool:
    """Return True if libgomp.so.1 (GNU OpenMP runtime required by Linux llama-server) is installed."""
    if sys.platform != "linux":
        return True
    try:
        import ctypes.util

        if ctypes.util.find_library("gomp"):
            return True
    except Exception:
        pass
    candidates = (
        Path("/usr/lib/x86_64-linux-gnu/libgomp.so.1"),
        Path("/usr/lib/aarch64-linux-gnu/libgomp.so.1"),
        Path("/usr/lib64/libgomp.so.1"),
        Path("/usr/lib/libgomp.so.1"),
        Path("/lib/x86_64-linux-gnu/libgomp.so.1"),
        Path("/lib/aarch64-linux-gnu/libgomp.so.1"),
    )
    return any(_safe_is_file(p) for p in candidates)


def _probe_tool(
    name: str,
    candidates: List[str],
    version_args: List[str],
    *,
    min_version: Optional[Tuple[int, ...]] = None,
    note_if_missing: str = "",
    extra_paths: Optional[List[Path]] = None,
) -> ToolInfo:
    exe = find_executable(candidates)
    if not exe and extra_paths:
        for p in extra_paths:
            if _safe_is_file(p):
                exe = str(p)
                break
    if not exe:
        return ToolInfo(
            name=name,
            found=False,
            meets_requirement=False,
            note=note_if_missing,
        )
    version_str = None
    try:
        proc = run_cmd([exe] + version_args, timeout=8)
        text = (proc.stdout or proc.stderr or "").strip()
        first = text.splitlines()[0].strip() if text else ""
        vt = parse_version_tuple(first)
        if vt:
            version_str = ".".join(str(x) for x in vt)
        else:
            # Handle date-tagged git builds like "ffmpeg version 2025-06-16-git-..."
            m_date = re.search(r"(\d{4}-\d{2}-\d{2})", first)
            version_str = m_date.group(1) if m_date else first[:16]
        meets = True
        note = ""
        if min_version and vt and vt < min_version:
            meets = False
            req = ".".join(str(x) for x in min_version)
            note = f"当前 {version_str} < 要求 {req}（将通过 uv 自动使用 Python 3.12）"
        return ToolInfo(
            name=name,
            found=True,
            path=exe,
            version=version_str,
            meets_requirement=meets,
            note=note,
        )
    except Exception as exc:
        return ToolInfo(
            name=name,
            found=True,
            path=exe,
            version=None,
            meets_requirement=True,
            note=f"版本读取失败: {exc}",
        )


def _detect_tools() -> Tuple[Dict[str, ToolInfo], bool]:
    tools: Dict[str, ToolInfo] = {}

    cur_py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    cur_meets = (sys.version_info.major, sys.version_info.minor) >= MIN_PYTHON_ASTRBOT
    tools["python"] = ToolInfo(
        name="python",
        found=True,
        path=sys.executable,
        version=cur_py_ver,
        meets_requirement=cur_meets,
        note="" if cur_meets else "AstrBot v4.30+ 需 Python 3.12+，启动包会用 uv 自动拉取独立 Python 3.12",
    )
    home = Path.home()
    uv_bin = "uv.exe" if sys.platform == "win32" else "uv"
    tools["uv"] = _probe_tool(
        "uv",
        ["uv", "uv.exe"],
        ["--version"],
        note_if_missing="部署时可自动引导安装 uv（高速管理 Python 3.12 虚拟环境）",
        extra_paths=[
            home / ".local" / "bin" / uv_bin,
            home / ".cargo" / "bin" / uv_bin,
        ],
    )
    tools["git"] = _probe_tool(
        "git",
        ["git", "git.exe"],
        ["--version"],
        note_if_missing="可选（未装 Git 时会自动回退为下载 GitHub 源码压缩包，零前置软件）",
    )
    tools["node"] = _probe_tool(
        "node",
        ["node", "node.exe"],
        ["--version"],
        note_if_missing="可选（仅 MCP / Obsidian 桥接需要 Node.js）",
    )
    tools["docker"] = _probe_tool(
        "docker",
        ["docker", "docker.exe"],
        ["--version"],
        note_if_missing="可选（Linux 推荐 Docker Compose，Windows 默认原生部署）",
    )
    nvidia_container_runtime = False
    if tools["docker"].found and tools["docker"].path:
        try:
            cp = run_cmd([tools["docker"].path, "compose", "version"], timeout=6)
            if cp.returncode == 0:
                vt = parse_version_tuple(cp.stdout or "")
                tools["docker_compose"] = ToolInfo(
                    name="docker_compose",
                    found=True,
                    path=tools["docker"].path,
                    version=".".join(str(x) for x in vt) if vt else "v2",
                    meets_requirement=True,
                )
            else:
                tools["docker_compose"] = ToolInfo(
                    name="docker_compose", found=False, meets_requirement=False
                )
        except Exception:
            tools["docker_compose"] = ToolInfo(
                name="docker_compose", found=False, meets_requirement=False
            )
        try:
            di = run_cmd([tools["docker"].path, "info"], timeout=8)
            if di.returncode == 0:
                if "nvidia" in (di.stdout or "").lower():
                    nvidia_container_runtime = True
            else:
                tools["docker"].meets_requirement = False
                tools["docker"].note = "Docker 已安装但 daemon 未运行或无权限"
        except Exception:
            tools["docker"].meets_requirement = False
            tools["docker"].note = "Docker daemon 探活超时或不可用"
    else:
        tools["docker_compose"] = ToolInfo(
            name="docker_compose", found=False, meets_requirement=False
        )

    ollama_extra: List[Path] = []
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            ollama_extra.append(Path(local_app) / "Programs" / "Ollama" / "ollama.exe")
    tools["ollama"] = _probe_tool(
        "ollama",
        ["ollama", "ollama.exe"],
        ["--version"],
        note_if_missing="可选（默认已内置绿色版 llama-server 跑 bge-m3，无需安装 Ollama）",
        extra_paths=ollama_extra,
    )
    tools["ffmpeg"] = _probe_tool(
        "ffmpeg",
        ["ffmpeg", "ffmpeg.exe"],
        ["-version"],
        note_if_missing="可选（音频转码/裁剪参考录音时有用）",
    )
    return tools, nvidia_container_runtime


def _probe_port_service(service: str, port: int) -> PortStatus:
    in_use = is_port_open("127.0.0.1", port, timeout=0.5)
    if not in_use:
        return PortStatus(service=service, port=port, in_use=False)

    detected: Optional[str] = None
    detail = "端口已被占用"
    try:
        if port == DEFAULT_PORTS["breeze_tts"]:
            st, data = http_get_json(f"http://127.0.0.1:{port}/health", timeout=1.5)
            if st == 200 and isinstance(data, dict) and data.get("status") == "ok":
                detected = "breeze_tts"
                detail = f"Breeze-TTS-2 运行中 (sample_rate={data.get('sample_rate')})"
        elif port == DEFAULT_PORTS["comfyui"]:
            st, data = http_get_json(f"http://127.0.0.1:{port}/system_stats", timeout=1.5)
            if st == 200 and isinstance(data, dict) and "system" in data:
                detected = "comfyui"
                detail = "ComfyUI 运行中"
        elif port == DEFAULT_PORTS["ollama"]:
            st, data = http_get_json(f"http://127.0.0.1:{port}/api/tags", timeout=1.5)
            if st == 200 and isinstance(data, dict) and "models" in data:
                names = [m.get("name", "") for m in data.get("models", [])]
                detected = "ollama"
                detail = f"Ollama 运行中 ({len(names)} 个模型)"
            else:
                hst, hdata = http_get_json(f"http://127.0.0.1:{port}/health", timeout=1.5)
                if hst == 200 and isinstance(hdata, dict) and hdata.get("status") == "ok":
                    detected = "llama-server"
                    detail = "llama-server 本地向量服务运行中"
        elif port == DEFAULT_PORTS["astrbot_dashboard"]:
            ok_http, st = http_probe(f"http://127.0.0.1:{port}/", timeout=1.5)
            if ok_http:
                detected = "astrbot_dashboard"
                detail = f"HTTP 服务运行中 (status={st})"
        elif port == DEFAULT_PORTS["llbot_webui"]:
            ok_http, st = http_probe(f"http://127.0.0.1:{port}/", timeout=1.5)
            if ok_http:
                detected = "llbot_webui"
                detail = f"LLBot WebUI 运行中 (status={st})"
        elif port == DEFAULT_PORTS["napcat_webui"]:
            ok_http, st = http_probe(f"http://127.0.0.1:{port}/", timeout=1.5)
            if ok_http:
                detected = "napcat_webui"
                detail = f"HTTP 服务运行中 (status={st})"
    except Exception:
        pass

    return PortStatus(
        service=service,
        port=port,
        in_use=True,
        detected_service=detected,
        detail=detail,
    )


def _probe_all_ports() -> Dict[str, PortStatus]:
    ports: Dict[str, PortStatus] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(DEFAULT_PORTS)) as pool:
        futs = {
            pool.submit(_probe_port_service, name, port): name
            for name, port in DEFAULT_PORTS.items()
        }
        for fut, name in futs.items():
            try:
                ports[name] = fut.result()
            except Exception:
                ports[name] = PortStatus(service=name, port=DEFAULT_PORTS[name], in_use=False)
    # Preserve deterministic order
    return {k: ports[k] for k in DEFAULT_PORTS}


def _safe_is_dir(p: Path) -> bool:
    try:
        return p.is_dir()
    except OSError:
        return False


def _safe_is_file(p: Path) -> bool:
    try:
        return p.is_file()
    except OSError:
        return False


def _safe_glob(base: Path, pattern: str) -> List[Path]:
    try:
        return sorted(base.glob(pattern))
    except OSError:
        return []


def _safe_iterdir(base: Path) -> List[Path]:
    try:
        return list(base.iterdir())
    except OSError:
        return []


def _find_astrbot_core(cand: Path) -> Optional[Path]:
    if _safe_is_file(cand / "main.py"):
        return cand
    for inst_root in (cand / "instances", cand / "AstrBot Launcher" / "instances"):
        if _safe_is_dir(inst_root):
            for child in _safe_iterdir(inst_root):
                if _safe_is_file(child / "core" / "main.py"):
                    return child / "core"
    return None


def _windows_qq_from_registry() -> List[Path]:
    """Query Windows Uninstall registry keys for official QQNT (matches LLBot src/qqPath.ts)."""
    if sys.platform != "win32":
        return []
    import winreg

    out: List[Path] = []
    subkeys = (
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\QQ",
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\QQ",
    )
    for root_hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for sub in subkeys:
            try:
                with winreg.OpenKey(root_hive, sub) as key:
                    for value_name in ("UninstallString", "InstallLocation", "DisplayIcon"):
                        try:
                            raw_val, _ = winreg.QueryValueEx(key, value_name)
                        except OSError:
                            continue
                        if not isinstance(raw_val, str) or not raw_val.strip():
                            continue
                        cleaned = raw_val.strip().strip('"').split(",")[0].strip().strip('"')
                        p = Path(cleaned)
                        cand = p if p.name.lower() == "qq.exe" else (p / "QQ.exe" if value_name == "InstallLocation" else p.parent / "QQ.exe")
                        if cand not in out:
                            out.append(cand)
            except OSError:
                continue
    return out


def detect_qq_executable(os_name: Optional[str] = None) -> Optional[Path]:
    """Locate official QQNT executable (matching LuckyLilliaBot NativeQQ detectQQPath)."""
    target_os = (os_name or ("windows" if sys.platform == "win32" else ("darwin" if sys.platform == "darwin" else "linux"))).lower()
    if target_os == "windows":
        candidates: List[Path] = list(_windows_qq_from_registry())
        for env_key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base_s = os.environ.get(env_key, "").strip()
            if base_s:
                candidates.append(Path(base_s) / "Tencent" / "QQNT" / "QQ.exe")
        for drive in ("C:", "D:", "E:", "F:"):
            root = Path(f"{drive}/")
            candidates.append(root / "Program Files" / "Tencent" / "QQNT" / "QQ.exe")
            candidates.append(root / "Program Files (x86)" / "Tencent" / "QQNT" / "QQ.exe")
            candidates.append(root / "Tencent" / "QQNT" / "QQ.exe")
        seen = set()
        for cand in candidates:
            key = str(cand).lower()
            if key in seen:
                continue
            seen.add(key)
            # Guard against legacy QQ9 (`.../Bin/QQ.exe`) which NativeQQ cannot bridge
            if cand.parent.name.lower() == "bin" and not _safe_is_dir(cand.parent.parent / "versions"):
                continue
            if _safe_is_file(cand):
                return cand
        return None
    if target_os == "linux":
        fixed = Path("/opt/QQ/qq")
        return fixed if _safe_is_file(fixed) else None
    if target_os == "darwin":
        fixed_mac = Path("/Applications/QQ.app/Contents/MacOS/QQ")
        return fixed_mac if _safe_is_file(fixed_mac) else None
    return None


def _detect_existing_installs(runtime_dir: Path, os_name: str) -> Dict[str, ExistingInstall]:
    found: Dict[str, ExistingInstall] = {}
    home = Path.home()
    skip_host_scan = os.environ.get("DAFEIYU_SKIP_HOST_SCAN") == "1"

    # 1. AstrBot
    astr_candidates = [runtime_dir / "astrbot"]
    if not skip_host_scan:
        if os_name == "windows":
            for drive in ("C:", "D:", "E:", "F:"):
                astr_candidates.append(Path(f"{drive}/AstrBot"))
                astr_candidates.append(Path(f"{drive}/AstrBot Launcher"))
        else:
            astr_candidates.extend([home / "AstrBot", Path("/opt/AstrBot")])

    astr_match: Optional[Path] = None
    for cand in astr_candidates:
        astr_match = _find_astrbot_core(cand)
        if astr_match:
            break
    found["astrbot"] = ExistingInstall(
        component="astrbot",
        found=astr_match is not None,
        path=str(astr_match) if astr_match else None,
        detail="已检测到现有 AstrBot" if astr_match else "未安装",
    )

    # 2. NapCat
    nap_candidates: List[Path] = [runtime_dir / "napcat"]
    if not skip_host_scan:
        if os_name == "windows":
            desktop = home / "Desktop"
            if _safe_is_dir(desktop):
                nap_candidates.extend(_safe_glob(desktop, "NapCat*"))
            for drive in ("D:", "E:", "C:"):
                base = Path(f"{drive}/")
                if _safe_is_dir(base):
                    nap_candidates.extend(_safe_glob(base, "NapCat*"))
        else:
            nap_candidates.extend([home / "napcat", Path("/opt/QQ"), Path("/opt/napcat")])

    nap_match: Optional[Path] = None
    for cand in nap_candidates:
        if not _safe_is_dir(cand):
            continue
        markers = [
            cand / "NapCatWinBootMain.exe",
            cand / "NapCatInstaller.exe",
            cand / "napcat.bat",
            cand / "napcat.sh",
            cand / "config" / "webui.json",
        ]
        if any(_safe_is_file(m) for m in markers):
            nap_match = cand
            break
    found["napcat"] = ExistingInstall(
        component="napcat",
        found=nap_match is not None,
        path=str(nap_match) if nap_match else None,
        detail="已检测到现有 NapCat" if nap_match else "未安装",
    )

    # 2b. LLBot (LuckyLilliaBot)
    llbot_candidates: List[Path] = [runtime_dir / "llbot"]
    if not skip_host_scan:
        if os_name == "windows":
            desktop = home / "Desktop"
            if _safe_is_dir(desktop):
                llbot_candidates.extend(_safe_glob(desktop, "LuckyLillia*"))
                llbot_candidates.extend(_safe_glob(desktop, "LLBot*"))
            for drive in ("D:", "E:", "C:"):
                base = Path(f"{drive}/")
                if _safe_is_dir(base):
                    llbot_candidates.extend(_safe_glob(base, "LuckyLillia*"))
                    llbot_candidates.extend(_safe_glob(base, "LLBot*"))
        else:
            llbot_candidates.extend([home / "llbot", Path("/opt/llbot")])

    llbot_match: Optional[Path] = None
    for cand in llbot_candidates:
        if not _safe_is_dir(cand):
            continue
        if (
            _safe_is_file(cand / "LuckyLillia.exe")
            or _safe_is_file(cand / "LuckyLillia")
            or _safe_is_file(cand / "bin" / "llbot" / "llbot.js")
        ):
            llbot_match = cand
            break
    found["llbot"] = ExistingInstall(
        component="llbot",
        found=llbot_match is not None,
        path=str(llbot_match) if llbot_match else None,
        detail="已检测到现有 LLBot (LuckyLilliaBot)" if llbot_match else "未安装",
    )

    # 2c. Official QQNT client (required for LLBot native mode)
    qq_exe = None if skip_host_scan else detect_qq_executable(os_name)
    found["qq"] = ExistingInstall(
        component="qq",
        found=qq_exe is not None,
        path=str(qq_exe) if qq_exe else None,
        detail="已检测到官方 QQNT 客户端" if qq_exe else "未安装（LLBot native 模式可自动下载）",
    )

    # 3. Breeze-TTS-2
    breeze_bin = "breeze-server.exe" if os_name == "windows" else "breeze-server"
    breeze_candidates = [runtime_dir / "breeze"]
    if not skip_host_scan:
        if os_name == "windows":
            for drive in ("D:", "E:", "C:"):
                breeze_candidates.extend(
                    [Path(f"{drive}/Breeze-TTS-2"), Path(f"{drive}/breeze-tts-2"), Path(f"{drive}/breeze")]
                )
        else:
            breeze_candidates.extend([home / "breeze", home / "breeze-tts-2", Path("/opt/breeze")])
    breeze_match: Optional[Path] = None
    for cand in breeze_candidates:
        if _safe_is_file(cand / "bin" / breeze_bin) or _safe_is_file(cand / breeze_bin):
            breeze_match = cand
            break
    found["breeze"] = ExistingInstall(
        component="breeze",
        found=breeze_match is not None,
        path=str(breeze_match) if breeze_match else None,
        detail="已检测到现有 Breeze-TTS-2" if breeze_match else "未安装",
    )

    # 4. ComfyUI
    comfy_candidates = [runtime_dir / "comfyui"]
    if not skip_host_scan:
        if os_name == "windows":
            for drive in ("D:", "E:", "C:"):
                comfy_candidates.extend([Path(f"{drive}/ComfyUI"), Path(f"{drive}/ComfyUI-Desktop")])
        else:
            comfy_candidates.extend([home / "ComfyUI", Path("/opt/ComfyUI")])
    comfy_match: Optional[Path] = None
    for cand in comfy_candidates:
        if _safe_is_file(cand / "main.py") and _safe_is_dir(cand / "comfy"):
            comfy_match = cand
            break
        installs_dir = cand / "ComfyUI-Installs"
        if _safe_is_dir(installs_dir):
            for child in _safe_iterdir(installs_dir):
                if _safe_is_file(child / "ComfyUI" / "main.py"):
                    comfy_match = child / "ComfyUI"
                    break
        if comfy_match:
            break
    found["comfyui"] = ExistingInstall(
        component="comfyui",
        found=comfy_match is not None,
        path=str(comfy_match) if comfy_match else None,
        detail="已检测到现有 ComfyUI" if comfy_match else "未安装",
    )

    # 5. Portable llama-server local embedding directory
    embed_bin = "llama-server.exe" if os_name == "windows" else "llama-server"
    embed_cand = runtime_dir / "embedding"
    embed_found = _safe_is_file(embed_cand / "bin" / embed_bin) or _safe_is_file(embed_cand / embed_bin)
    found["embedding"] = ExistingInstall(
        component="embedding",
        found=embed_found,
        path=str(embed_cand) if embed_found else None,
        detail="已检测到本地绿色版 llama-server 向量引擎" if embed_found else "未安装",
    )

    return found


def _detect_network(skip_network: bool = False) -> NetworkProbe:
    probe = NetworkProbe()
    for key in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "NO_PROXY",
        "no_proxy",
    ):
        val = os.environ.get(key)
        if val:
            if key.lower() in ("no_proxy",):
                probe.proxy_env_detected[key] = val
            else:
                probe.proxy_env_detected[key] = redact_url(val)

    has_proxy = any(
        k.lower() in ("http_proxy", "https_proxy", "all_proxy")
        for k in probe.proxy_env_detected
    )
    no_proxy_val = (
        probe.proxy_env_detected.get("NO_PROXY")
        or probe.proxy_env_detected.get("no_proxy")
        or ""
    )
    if has_proxy:
        if "127.0.0.1" not in no_proxy_val or "localhost" not in no_proxy_val:
            probe.proxy_warnings.append(
                "检测到系统代理环境变量，但 NO_PROXY 未包含 127.0.0.1/localhost；启动包会在子进程中自动补齐，代理软件也请将 127.0.0.1、QQ.exe、qq.com 设为直连(DIRECT)。"
            )
        else:
            probe.proxy_warnings.append(
                "检测到代理环境：请确保代理软件将 QQ.exe / qq.com / 127.0.0.1 设为直连(DIRECT)，避免 NapCat [KickedOffLine]。"
            )

    if skip_network:
        return probe

    urls = {
        "github": "https://github.com/robots.txt",
        "hf": "https://huggingface.co/api/models/HoppouAI/Breeze-TTS-2.cpp",
        "hf_mirror": "https://hf-mirror.com/api/models/HoppouAI/Breeze-TTS-2.cpp",
    }
    res: Dict[str, bool] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futs = {pool.submit(http_probe, u, 5.0): name for name, u in urls.items()}
        for fut, name in futs.items():
            try:
                ok_u, _ = fut.result()
                res[name] = ok_u
            except Exception:
                res[name] = False

    probe.github_reachable = res.get("github", False)
    probe.hf_official_reachable = res.get("hf", False)
    probe.hf_mirror_reachable = res.get("hf_mirror", False)

    if probe.hf_mirror_reachable and (
        (not probe.hf_official_reachable) or (not probe.github_reachable)
    ):
        probe.china_network_likely = True
        probe.recommended_hf_host = HF_CHINA_MIRROR_HOST
        probe.recommended_pypi_index = PYPI_CHINA_MIRROR_INDEX
    else:
        probe.china_network_likely = False
        probe.recommended_hf_host = HF_OFFICIAL_HOST
        probe.recommended_pypi_index = PYPI_OFFICIAL_INDEX

    return probe


def detect_environment(
    target_dir: Optional[Path] = None,
    *,
    skip_network: bool = False,
) -> EnvReport:
    """Inspect OS, hardware, GPU/CUDA/Vulkan, software, ports, installs, and network."""
    rt_dir = (target_dir or default_runtime_dir()).resolve()
    os_name, os_release, arch, distro, glibc_ver = _detect_os_info()
    cpu_cores = os.cpu_count() or 1
    ram_gb = _detect_ram_gb(os_name)
    disk_free_gb = _detect_disk_free_gb(rt_dir)
    ascii_ok = is_ascii_no_spaces(str(rt_dir))

    gpus = _detect_gpus(os_name)
    vulkan_ok, vulkan_detail = _detect_vulkan(os_name, gpus)
    vc_redist_ok = _detect_vc_redist(os_name)
    tools, nvidia_container_runtime = _detect_tools()
    ports = _probe_all_ports()
    existing = _detect_existing_installs(rt_dir, os_name)
    network = _detect_network(skip_network=skip_network)

    warnings: List[str] = []
    if not ascii_ok:
        warnings.append(
            f"运行目录包含中文或空格 ({rt_dir})：NapCat 注入和 Breeze-TTS DLL 加载可能失败，建议改为纯英文无空格路径。"
        )
    if disk_free_gb > 0 and disk_free_gb < MIN_DISK_CORE_GB:
        warnings.append(
            f"目标磁盘剩余空间仅 {disk_free_gb} GB，建议至少保留 {MIN_DISK_CORE_GB:.0f} GB（全本地模型需 {MIN_DISK_FULL_GB:.0f} GB）。"
        )
    if os_name == "windows" and vc_redist_ok is False:
        sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        cur_ver = get_windows_dll_version(sys32 / "msvcp140.dll")
        ver_note = (
            f"当前 msvcp140.dll 版本 {cur_ver[0]}.{cur_ver[1]}.{cur_ver[2]} < 14.40（旧版会导致 llama-server/Breeze 崩溃 0xC0000005）"
            if cur_ver
            else "未检测到 VC++ 2015-2022 运行库 (vcruntime140_1.dll / msvcp140.dll)"
        )
        warnings.append(
            f"{ver_note}，setup 时会自动尝试更新，或手动安装 https://aka.ms/vs/17/release/vc_redist.x64.exe 。"
        )
    if os_name == "linux" and not has_linux_libgomp():
        warnings.append(
            "未检测到 libgomp.so.1 (OpenMP 运行库)，运行绿色版 llama-server 需要 libgomp1（setup 时会自动尝试安装，或手动执行 sudo apt-get install -y libgomp1）。"
        )
    glibc_tuple = parse_version_tuple(glibc_ver or "")
    breeze_platform_ok = os_name in ("windows", "linux") and arch in ("x86_64", "amd64")
    breeze_glibc_ok = True
    if os_name == "linux" and glibc_tuple and glibc_tuple < MIN_GLIBC_BREEZE:
        breeze_glibc_ok = False
        warnings.append(
            f"当前 Linux glibc 为 {glibc_ver} < 2.35，Breeze-TTS-2 预编译二进制要求 Ubuntu 22.04 / Debian 12 及以上。"
        )
    warnings.extend(network.proxy_warnings)

    docker_ready = (
        tools["docker"].found
        and tools["docker"].meets_requirement
        and tools["docker_compose"].found
    )
    recommended_deploy_mode = "docker" if (os_name == "linux" and docker_ready) else "native"
    pytorch_flavor = select_pytorch_flavor(gpus, os_name)

    max_vram = max((g.vram_gb for g in gpus), default=0.0)
    nvidia_gpu = max(
        (g for g in gpus if g.vendor == "nvidia"),
        key=lambda g: g.vram_mb or 0,
        default=None,
    )
    nvidia_vram = nvidia_gpu.vram_gb if nvidia_gpu else 0.0

    if not gpus:
        breeze_quant = "q4_k"
    elif max_vram >= MIN_VRAM_BREEZE_Q8_GB:
        breeze_quant = "q8_0"
    elif max_vram >= MIN_VRAM_BREEZE_Q6_GB:
        breeze_quant = "q6_k"
    else:
        breeze_quant = "q4_k"

    # Always recommend active LLBot (native mode) since NapCat archived in Nov 2026;
    # existing local NapCat is still auto-detected and reused if user picks --qq-backend napcat.
    recommended_qq_backend = "llbot"

    recommended_components: List[str] = ["astrbot", recommended_qq_backend, "nvidia_api"]
    if (
        breeze_platform_ok
        and breeze_glibc_ok
        and vulkan_ok
        and (max_vram >= MIN_VRAM_BREEZE_Q4_GB or ram_gb >= 12.0)
        and disk_free_gb >= 18.0
    ):
        recommended_components.append("breeze")
    if nvidia_vram >= MIN_VRAM_COMFYUI_GB and disk_free_gb >= MIN_DISK_FULL_GB:
        recommended_components.append("comfyui")
    # Portable llama-server + bge-m3-Q4_K_M.gguf only needs ~420 MB disk and ~500 MB RAM on CPU
    embed_portable_ok = os_name in ("windows", "linux") and arch in (
        "x86_64",
        "amd64",
        "arm64",
        "aarch64",
    )
    if (embed_portable_ok and ram_gb >= 3.5 and disk_free_gb >= MIN_DISK_CORE_GB) or (
        ram_gb >= 8.0 and disk_free_gb >= 16.0
    ):
        recommended_components.append("ollama")

    return EnvReport(
        os_name=os_name,
        os_release=os_release,
        arch=arch,
        distro=distro,
        glibc_version=glibc_ver,
        cpu_cores=cpu_cores,
        ram_gb=ram_gb,
        target_dir=str(rt_dir),
        target_dir_ascii_ok=ascii_ok,
        disk_free_gb=disk_free_gb,
        gpus=gpus,
        vulkan_available=vulkan_ok,
        vulkan_detail=vulkan_detail,
        nvidia_container_runtime=nvidia_container_runtime,
        vc_redist_ok=vc_redist_ok,
        tools=tools,
        ports=ports,
        existing=existing,
        network=network,
        recommended_deploy_mode=recommended_deploy_mode,
        recommended_qq_backend=recommended_qq_backend,
        recommended_components=recommended_components,
        recommended_pytorch_flavor=pytorch_flavor,
        recommended_breeze_quant=breeze_quant,
        warnings=warnings,
    )


def format_env_report(report: EnvReport) -> str:
    """Render a concise human-readable report of the detected environment."""
    lines: List[str] = []
    lines.append(f"系统平台   : {report.distro or report.os_name} ({report.arch})")
    if report.glibc_version:
        lines.append(f"glibc 版本 : {report.glibc_version}")
    lines.append(
        f"硬件资源   : {report.cpu_cores} 核 CPU | {report.ram_gb:.1f} GB 内存 | 目标盘剩余 {report.disk_free_gb:.1f} GB"
    )
    ascii_tag = "通过" if report.target_dir_ascii_ok else "警告(含中文或空格)"
    lines.append(f"运行目录   : {report.target_dir} [{ascii_tag}]")

    if report.gpus:
        for idx, gpu in enumerate(report.gpus):
            vram = f"{gpu.vram_gb:.1f} GB" if gpu.vram_mb else "未知显存"
            cuda = f" | CUDA {gpu.cuda_version}" if gpu.cuda_version else ""
            drv = f" | Driver {gpu.driver_version}" if gpu.driver_version else ""
            lines.append(f"GPU #{idx}     : {gpu.name} ({gpu.vendor.upper()}, {vram}{cuda}{drv})")
    else:
        lines.append("GPU        : 未检测到独立显卡（可选纯云端/NVIDIA 免费 API 轻量模式）")

    lines.append(
        f"Vulkan     : {'可用' if report.vulkan_available else '不可用'} ({report.vulkan_detail})"
    )
    if report.vc_redist_ok is not None:
        lines.append(f"VC++ 运行库: {'已安装' if report.vc_redist_ok else '缺失 (Breeze-TTS-2 需要)'}")

    lines.append("\n[软件环境]")
    for key in ("python", "uv", "git", "node", "docker", "docker_compose", "ollama", "ffmpeg"):
        t = report.tools.get(key)
        if not t:
            continue
        status = "OK" if (t.found and t.meets_requirement) else ("WARN" if t.found else "MISS")
        ver = t.version or "-"
        note = f"  -- {t.note}" if t.note else ""
        lines.append(f"  {key:<15} [{status:<4}] {ver:<12}{note}")

    lines.append("\n[端口与已有服务]")
    for name, ps in report.ports.items():
        if ps.in_use:
            lines.append(f"  :{ps.port:<5} ({name:<18}) 占用 -> {ps.detail}")
        else:
            lines.append(f"  :{ps.port:<5} ({name:<18}) 空闲")

    found_existing = [e for e in report.existing.values() if e.found]
    if found_existing:
        lines.append("\n[本机已探测到的现有安装]")
        for e in found_existing:
            lines.append(f"  {e.component:<10} -> {e.path}")

    lines.append("\n[网络与镜像]")
    lines.append(
        f"  GitHub={'通' if report.network.github_reachable else '慢/不通'} | "
        f"HF官方={'通' if report.network.hf_official_reachable else '慢/不通'} | "
        f"hf-mirror={'通' if report.network.hf_mirror_reachable else '不通'}"
    )
    lines.append(
        f"  推荐镜像   : HF={report.network.recommended_hf_host} | PyPI={report.network.recommended_pypi_index}"
    )

    lines.append("\n[智能推荐方案]")
    qq_rec_label = (
        "llbot (native 官方QQ桥接)"
        if report.recommended_qq_backend == "llbot"
        else report.recommended_qq_backend
    )
    lines.append(f"  部署模式   : {report.recommended_deploy_mode} | QQ 协议端: {qq_rec_label}")
    lines.append(f"  推荐组件   : {', '.join(report.recommended_components)}")
    lines.append(
        f"  PyTorch    : {report.recommended_pytorch_flavor} | Breeze 量化: {report.recommended_breeze_quant}"
    )

    if report.warnings:
        lines.append("\n[注意事项]")
        for w in report.warnings:
            lines.append(f"  ! {w}")

    return "\n".join(lines)
