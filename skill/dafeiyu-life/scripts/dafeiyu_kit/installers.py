"""Modular cross-platform local installers for AstrBot, NapCat, Breeze, ComfyUI, and Ollama."""

from __future__ import annotations

import os
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import time
import urllib.parse
import zipfile
from pathlib import Path
from typing import List, Optional, Tuple

from .constants import (
    ANIMA_MASTER_REPO_URL,
    ASTRBOT_REPO_URL,
    BREEZE_FALLBACK_TAG,
    BREEZE_GITHUB_REPO,
    BREEZE_HF_REPO,
    BREEZE_MODELS,
    COMFY_MOSS_HF_REPO,
    COMFY_MOSS_MODELS,
    COMFYUI_REPO_URL,
    EMBED_GGUF_HF_REPO,
    EMBED_GGUF_MODELS,
    EMBED_GGUF_MODELSCOPE_REPO,
    GITHUB_CHINA_MIRROR_PREFIXES,
    HF_CHINA_MIRROR_HOST,
    HF_OFFICIAL_HOST,
    LIVINGMEMORY_REPO_URL,
    LLAMA_CPP_FALLBACK_TAG,
    LLAMA_CPP_GITHUB_REPO,
    LLBOT_AUTH_URL,
    LLBOT_DEFAULT_DOCKER_IMAGE,
    LLBOT_FALLBACK_TAG,
    LLBOT_GITHUB_REPO,
    LLBOT_NATIVE_DOCKER_IMAGE,
    MIN_WIN_MSVCP140,
    MODELSCOPE_API_BASE,
    PYTORCH_WHEEL_INDEXES,
    QQ_FALLBACK_LINUX_URLS,
    QQ_FALLBACK_LINUX_VERSION,
    QQ_FALLBACK_WIN_URLS,
    QQ_FALLBACK_WIN_VERSION,
    QQ_LINUX_AUR_PKGBUILD_URL,
    QQ_TRUSTED_URL_PREFIXES,
    QQ_WIN_WINGET_ID,
    QQ_WIN_WINGET_PKGS_API,
    VC_REDIST_WIN_URLS,
)
from .detect import detect_qq_executable, get_windows_dll_version, has_linux_libgomp, select_pytorch_flavor
from .models import EnvReport, UserProfile
from .utils import (
    download_file,
    ensure_local_env,
    find_executable,
    http_get_json,
    http_request,
    info,
    is_port_open,
    is_valid_ollama_model,
    is_valid_voice_id,
    is_windows,
    ok,
    run_cmd,
    safe_filename,
    warn,
)
from .wiring import (
    astrbot_data_dir,
    bind_host_for_local_service,
    ensure_moss_workflow_in_anima_plugin,
    resolve_breeze_paths,
    resolve_embedding_paths,
)

_MAX_ARCHIVE_MEMBERS = 20000
_MAX_ARCHIVE_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
_TORCH_PKG_RE = re.compile(r"^\s*(torch|torchvision|torchaudio)(?:[\s\[<>=!~;]|$)", re.I)


def _hf_urls_with_fallback(repo: str, file_path: str, hf_host: str) -> List[str]:
    primary = f"{hf_host.rstrip('/')}/{repo}/resolve/main/{file_path}"
    alt_host = (
        HF_OFFICIAL_HOST
        if hf_host.rstrip("/") == HF_CHINA_MIRROR_HOST
        else HF_CHINA_MIRROR_HOST
    )
    alt = f"{alt_host}/{repo}/resolve/main/{file_path}"
    return [primary, alt]


def _github_download_urls(
    url: str,
    *,
    use_china_mirror: bool = False,
    require_sha256: bool = True,
    sha256_hex: Optional[str] = None,
) -> List[str]:
    """Expand a GitHub download URL with China mirror prefixes when enabled and SHA-256 verified."""
    cleaned = (url or "").strip()
    if not cleaned:
        return []
    if (
        use_china_mirror
        and cleaned.startswith("https://github.com/")
        and (not require_sha256 or bool(sha256_hex))
    ):
        return [f"{prefix}{cleaned}" for prefix in GITHUB_CHINA_MIRROR_PREFIXES] + [cleaned]
    return [cleaned]


def _assert_inside_dir(target_resolved: Path, member_name: str) -> Path:
    """Strictly verify archive member path cannot escape target_resolved (no sibling prefix bypass)."""
    norm = member_name.replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
        raise ValueError(f"拒绝包含绝对路径的压缩包条目: {member_name!r}")
    parts = [p for p in norm.split("/") if p]
    if any(p == ".." for p in parts):
        raise ValueError(f"拒绝包含路径穿越的压缩包条目: {member_name!r}")
    dest = (target_resolved / Path(*parts)).resolve() if parts else target_resolved
    try:
        dest.relative_to(target_resolved)
    except ValueError as exc:
        raise ValueError(f"压缩包条目逃逸目标目录: {member_name!r}") from exc
    return dest


def _safe_extract_zip(zip_path: Path, target_dir: Path) -> None:
    target_resolved = target_dir.resolve()
    target_resolved.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > _MAX_ARCHIVE_MEMBERS:
            raise ValueError(f"压缩包条目过多 ({len(infos)} > {_MAX_ARCHIVE_MEMBERS})")
        total_bytes = 0
        for member in infos:
            # Reject ZIP symlinks
            mode = (member.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                raise ValueError(f"拒绝 ZIP 符号链接条目: {member.filename!r}")
            total_bytes += max(0, member.file_size)
            if total_bytes > _MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise ValueError("压缩包解压总大小超过安全限制 (2 GB)")
            _assert_inside_dir(target_resolved, member.filename)

        for member in infos:
            dest = _assert_inside_dir(target_resolved, member.filename)
            if member.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member, "r") as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)


def _safe_extract_tar(
    tar_path: Path,
    target_dir: Path,
    *,
    allow_intra_dir_symlinks: bool = False,
) -> None:
    target_resolved = target_dir.resolve()
    target_resolved.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "r:*") as tf:
        members = tf.getmembers()
        if len(members) > _MAX_ARCHIVE_MEMBERS:
            raise ValueError(f"TAR 包条目过多 ({len(members)} > {_MAX_ARCHIVE_MEMBERS})")
        total_bytes = 0
        safe_members: List[tarfile.TarInfo] = []
        safe_symlinks: List[Tuple[Path, str]] = []
        for member in members:
            if member.islnk() or member.isdev() or member.isfifo():
                raise ValueError(f"拒绝不安全的 TAR 条目(符号链接/硬链接/设备文件): {member.name!r}")
            if member.issym():
                if not allow_intra_dir_symlinks:
                    raise ValueError(
                        f"拒绝不安全的 TAR 条目(符号链接/硬链接/设备文件): {member.name!r}"
                    )
                dest = _assert_inside_dir(target_resolved, member.name)
                link_target = (member.linkname or "").strip()
                if (
                    not link_target
                    or "/" in link_target
                    or "\\" in link_target
                    or ".." in link_target
                    or safe_filename(link_target) is None
                ):
                    raise ValueError(
                        f"拒绝跨目录或不安全的 TAR 符号链接: {member.name!r} -> {link_target!r}"
                    )
                safe_symlinks.append((dest, link_target))
                continue
            if not (member.isfile() or member.isdir()):
                continue
            _assert_inside_dir(target_resolved, member.name)
            total_bytes += max(0, member.size)
            if total_bytes > _MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise ValueError("TAR 包解压总大小超过安全限制 (2 GB)")
            # Strip setuid / setgid / sticky bits
            member.mode = member.mode & 0o777
            safe_members.append(member)

        for member in safe_members:
            dest = _assert_inside_dir(target_resolved, member.name)
            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                dest.parent.mkdir(parents=True, exist_ok=True)
                extracted = tf.extractfile(member)
                if extracted is None:
                    continue
                with extracted, open(dest, "wb") as out:
                    shutil.copyfileobj(extracted, out)
                if not is_windows():
                    try:
                        os.chmod(dest, member.mode or 0o644)
                    except OSError:
                        pass

        # Recreate validated same-directory symlinks (e.g. libllama.so -> libllama.so.1 -> libllama.so.1.1.1)
        pending = list(safe_symlinks)
        for dest, link_target in pending:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists() or dest.is_symlink():
                dest.unlink()
            try:
                os.symlink(link_target, dest)
            except OSError:
                # Windows without developer-mode symlink privileges: defer copy resolution below
                pass
        if is_windows() and pending:
            # Resolve chained intra-dir targets into plain copies when os.symlink is unavailable
            link_map = {(d.parent, d.name): t for d, t in pending}
            for dest, link_target in pending:
                if dest.exists() or dest.is_symlink():
                    continue
                cur = link_target
                seen = {dest.name}
                while (dest.parent, cur) in link_map and cur not in seen:
                    seen.add(cur)
                    cur = link_map[(dest.parent, cur)]
                resolved_src = dest.parent / cur
                if resolved_src.is_file():
                    shutil.copy2(resolved_src, dest)


def ensure_uv(env: EnvReport) -> str:
    """Return path to `uv`, installing via pip --user or official TLS 1.2 installer if missing."""
    existing = find_executable(["uv", "uv.exe"])
    if existing:
        return existing

    home = Path.home()
    bin_name = "uv.exe" if is_windows() else "uv"
    local_cands = [
        home / ".local" / "bin" / bin_name,
        home / ".cargo" / "bin" / bin_name,
    ]
    for path_cand in local_cands:
        if path_cand.is_file():
            return str(path_cand)

    # First try installing uv via current Python's pip (verified PyPI wheels, no pipe-to-shell)
    info("未检测到 uv，优先尝试通过 pip 安装 uv ...")
    pip_proc = run_cmd(
        [sys.executable, "-m", "pip", "install", "--user", "-U", "uv"],
        timeout=180,
        capture=True,
    )
    if pip_proc.returncode == 0:
        found = find_executable(["uv", "uv.exe"])
        if found:
            ok(f"uv 已就绪: {found}")
            return found
        # Check user-scripts dir
        user_bin = Path(sys.executable).parent / ("Scripts" if is_windows() else "bin") / bin_name
        if user_bin.is_file():
            ok(f"uv 已就绪: {user_bin}")
            return str(user_bin)

    info("pip 安装未命中 PATH，尝试官方 TLS 1.2 安装脚本引导 uv ...")
    if is_windows():
        ps = find_executable(["powershell", "pwsh"])
        if not ps:
            raise RuntimeError("未找到 PowerShell，请手动安装 uv: https://docs.astral.sh/uv/")
        proc = run_cmd(
            [
                ps,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; "
                "irm https://astral.sh/uv/install.ps1 | iex",
            ],
            timeout=180,
            capture=False,
        )
    else:
        sh = find_executable(["sh", "bash"])
        if not sh:
            raise RuntimeError("缺少 sh，请手动执行 `pip install -U uv` 后重试。")
        with tempfile.TemporaryDirectory(prefix="uv_install_") as tmp:
            uv_sh = Path(tmp) / "uv_install.sh"
            download_file(
                "https://astral.sh/uv/install.sh",
                uv_sh,
                min_bytes=512,
                progress=False,
            )
            proc = run_cmd([sh, str(uv_sh)], timeout=180, capture=False)

    if proc.returncode != 0:
        raise RuntimeError("自动安装 uv 失败，请手动执行 `pip install -U uv` 后重试。")

    found_after = find_executable(["uv", "uv.exe"])
    if found_after:
        ok(f"uv 已就绪: {found_after}")
        return found_after
    for path_cand in local_cands:
        if path_cand.is_file():
            ok(f"uv 已就绪: {path_cand}")
            return str(path_cand)
    raise RuntimeError("uv 安装完成但未找到可执行文件，请重开终端后重试。")


def _github_repo_zip_urls(repo_url: str, *, use_china_mirror: bool = False) -> List[str]:
    """Build GitHub source archive .zip URLs (with China mirror prefixes when enabled)."""
    sp = urllib.parse.urlsplit((repo_url or "").strip())
    if (sp.scheme or "").lower() != "https" or (sp.hostname or "").lower() not in (
        "github.com",
        "www.github.com",
    ):
        return []
    parts = [p for p in (sp.path or "").split("/") if p]
    if len(parts) < 2:
        return []
    owner = parts[0]
    repo = parts[1][:-4] if parts[1].endswith(".git") else parts[1]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", owner) or not re.fullmatch(r"[A-Za-z0-9_.-]+", repo):
        return []

    branches: List[str] = []
    try:
        st, data = http_get_json(f"https://api.github.com/repos/{owner}/{repo}", timeout=8.0)
        if st == 200 and isinstance(data, dict):
            default_branch = str(data.get("default_branch") or "").strip()
            if default_branch and re.fullmatch(r"[A-Za-z0-9_./-]+", default_branch):
                branches.append(default_branch)
    except Exception:
        pass

    for br in ("main", "master"):
        if br not in branches:
            branches.append(br)
    official = [f"https://github.com/{owner}/{repo}/archive/refs/heads/{br}.zip" for br in branches]
    if not use_china_mirror:
        return official
    expanded: List[str] = []
    for u in official:
        for prefix in GITHUB_CHINA_MIRROR_PREFIXES:
            expanded.append(f"{prefix}{u}")
        expanded.append(u)
    return expanded


def _download_github_repo_zip(url: str, dest: Path, *, use_china_mirror: bool = False) -> None:
    """Download a GitHub repository as a .zip archive and extract it without requiring git."""
    zip_urls = _github_repo_zip_urls(url, use_china_mirror=use_china_mirror)
    if not zip_urls:
        raise RuntimeError(
            f"未检测到 git，且仅支持对 github.com 仓库自动免 Git 下载源码压缩包: {url}"
        )

    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".tmp_repo_zip_", dir=str(dest.parent)) as tmp:
        tmp_path = Path(tmp)
        archive_path = tmp_path / f"{dest.name or 'repo'}.zip"
        info(f"免 Git 下载 GitHub 源码压缩包: {zip_urls[0]} ...")
        download_file(
            zip_urls[0],
            archive_path,
            fallback_urls=zip_urls[1:],
            resume=False,
            timeout=120.0,
            min_bytes=256,
        )
        extract_dir = tmp_path / "extracted"
        _safe_extract_zip(archive_path, extract_dir)
        entries = list(extract_dir.iterdir())
        if len(entries) == 1 and entries[0].is_dir():
            src_root = entries[0]
        else:
            src_root = extract_dir
        if not any(src_root.iterdir()):
            raise RuntimeError(f"下载的源码压缩包内容为空: {url}")

        if dest.is_dir():
            try:
                dest.rmdir()
            except OSError:
                pass
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        shutil.move(str(src_root), str(dest))
    ok(f"免 Git 源码下载并解压完成: {dest.name}")


def _git_clone(
    url: str,
    dest: Path,
    *,
    depth: int = 1,
    use_china_mirror: bool = False,
) -> None:
    if dest.is_dir() and any(dest.iterdir()):
        info(f"目录已存在，跳过克隆: {dest}")
        return

    git = find_executable(["git", "git.exe"])
    if not git:
        info(f"未检测到 git，自动改用 GitHub 源码压缩包免 Git 下载 ({dest.name})...")
        _download_github_repo_zip(url, dest, use_china_mirror=use_china_mirror)
        return

    dest.parent.mkdir(parents=True, exist_ok=True)
    last_err = ""

    if use_china_mirror and url.startswith("https://github.com/"):
        clone_candidates = [f"{prefix}{url}" for prefix in GITHUB_CHINA_MIRROR_PREFIXES] + [url]
        for idx, cand_url in enumerate(clone_candidates):
            cmd = [git, "-c", "http.version=HTTP/1.1", "clone"]
            if depth > 0:
                cmd.extend(["--depth", str(depth)])
            cmd.extend([cand_url, str(dest)])
            info(
                f"克隆仓库 ({idx + 1}/{len(clone_candidates)}): {cand_url} -> {dest}"
            )
            proc = run_cmd(cmd, timeout=120, capture=True)
            if proc.returncode == 0:
                ok(f"克隆完成: {dest.name}")
                return
            last_err = (proc.stderr or proc.stdout or "").strip()
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            warn(f"克隆源失败 ({last_err[:120]})，自动切换下一个源...")
    else:
        cmd = [git, "-c", "http.version=HTTP/1.1", "clone"]
        if depth > 0:
            cmd.extend(["--depth", str(depth)])
        cmd.extend([url, str(dest)])

        max_attempts = 3
        for attempt in range(max_attempts):
            info(
                f"克隆仓库: {url} -> {dest}"
                if attempt == 0
                else f"重试克隆仓库 ({attempt + 1}/{max_attempts}): {url}"
            )
            proc = run_cmd(cmd, timeout=300, capture=True)
            if proc.returncode == 0:
                ok(f"克隆完成: {dest.name}")
                return
            last_err = (proc.stderr or proc.stdout or "").strip()
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            if attempt < max_attempts - 1:
                delay = 2.0 * (attempt + 1)
                warn(f"克隆中断 ({last_err[:120]})，{delay:.0f} 秒后重试...")
                time.sleep(delay)

    warn(f"git clone 连续失败，自动回退为 GitHub 源码压缩包下载 ({dest.name})...")
    try:
        _download_github_repo_zip(url, dest, use_china_mirror=use_china_mirror)
        return
    except Exception as zip_exc:
        raise RuntimeError(
            f"无法克隆 {url} (git 失败: {last_err[:180]}; 源码压缩包回退失败: {zip_exc})"
        ) from zip_exc


def _venv_python(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts/python.exe" if is_windows() else "bin/python")


def install_astrbot(profile: UserProfile, env: EnvReport) -> Tuple[bool, str]:
    """Install AstrBot (Docker or native uv + Python 3.12) and optional plugins; bundled plugins are managed by wire_all."""
    if not profile.components.astrbot:
        return True, "AstrBot 未启用，跳过"

    if profile.deploy_mode == "docker":
        docker = find_executable(["docker", "docker.exe"])
        if not docker:
            return False, "当前为 Docker 模式，但未找到 docker 命令。"
        _install_optional_astrbot_plugins(profile)
        info("Docker 模式：镜像将在 `start` 时由 docker compose 拉取并启动。")
        return True, "AstrBot Docker runtime directory is ready"

    astr_dir = Path(profile.astrbot_dir or (Path(profile.runtime_dir) / "astrbot")).resolve()
    profile.astrbot_dir = str(astr_dir)

    if (astr_dir / "core" / "main.py").is_file() or (
        (astr_dir / "main.py").is_file() and (astr_dir.parent / "venv").is_dir()
    ):
        ok(f"复用已有 AstrBot 安装: {astr_dir}")
        existing_py = next(
            (
                p
                for p in (
                    astr_dir / ".venv" / ("Scripts/python.exe" if is_windows() else "bin/python"),
                    astr_dir / "venv" / ("Scripts/python.exe" if is_windows() else "bin/python"),
                    astr_dir.parent / "venv" / ("Scripts/python.exe" if is_windows() else "bin/python"),
                )
                if p.is_file()
            ),
            None,
        )
        uv_opt = find_executable(["uv", "uv.exe"])
        _install_optional_astrbot_plugins(profile, uv_exe=uv_opt, py_exe=existing_py)
        return True, f"已复用现有 AstrBot ({astr_dir})"

    _git_clone(ASTRBOT_REPO_URL, astr_dir, use_china_mirror=profile.use_china_mirror)

    uv = ensure_uv(env)
    venv_dir = astr_dir / ".venv"
    py_exe = _venv_python(venv_dir)
    if not py_exe.is_file():
        info("正在使用 uv 创建 AstrBot 独立 Python 3.12 虚拟环境...")
        proc = run_cmd(
            [uv, "venv", "--python", "3.12", str(venv_dir)],
            cwd=astr_dir,
            timeout=300,
            capture=False,
        )
        if proc.returncode != 0:
            return False, "uv 创建 Python 3.12 虚拟环境失败（请检查网络连接）。"

    req_file = astr_dir / "requirements.txt"
    deps_marker = venv_dir / ".dafeiyu_deps_ok"
    if req_file.is_file() and not deps_marker.is_file():
        info(f"正在安装 AstrBot 依赖 (PyPI: {profile.pypi_index_url})...")
        uv_env = ensure_local_env({"UV_INDEX_URL": profile.pypi_index_url})
        proc = run_cmd(
            [
                uv,
                "pip",
                "install",
                "--python",
                str(py_exe),
                "--index-url",
                profile.pypi_index_url,
                "-r",
                str(req_file),
            ],
            cwd=astr_dir,
            env=uv_env,
            timeout=900,
            capture=False,
        )
        if proc.returncode != 0:
            return False, "AstrBot Python 依赖安装失败。"
        deps_marker.write_text("ok\n", encoding="utf-8")

    _install_optional_astrbot_plugins(profile, uv_exe=uv, py_exe=py_exe)
    return True, f"AstrBot 原生环境已就绪: {astr_dir}"


def _install_plugin_requirements(
    profile: UserProfile,
    plugin_dir: Path,
    *,
    uv_exe: Optional[str],
    py_exe: Optional[Path],
) -> None:
    """Pre-install an AstrBot plugin's requirements.txt into AstrBot's venv via uv."""
    req_file = plugin_dir / "requirements.txt"
    if not req_file.is_file() or not uv_exe or not py_exe or not py_exe.is_file():
        return
    marker = plugin_dir / ".dafeiyu_req_ok"
    if marker.is_file():
        return
    info(f"正在预安装插件 {plugin_dir.name} 依赖 ({req_file.name})...")
    uv_env = ensure_local_env({"UV_INDEX_URL": profile.pypi_index_url})
    proc = run_cmd(
        [
            uv_exe,
            "pip",
            "install",
            "--python",
            str(py_exe),
            "--index-url",
            profile.pypi_index_url,
            "-r",
            str(req_file),
        ],
        cwd=plugin_dir,
        env=uv_env,
        timeout=300,
        capture=False,
    )
    if proc.returncode == 0:
        marker.write_text("ok\n", encoding="utf-8")
        ok(f"插件 {plugin_dir.name} 依赖已预装完成")
    else:
        warn(f"预安装插件 {plugin_dir.name} 依赖失败（AstrBot 首次启动时将自动补装）")


def _install_optional_astrbot_plugins(
    profile: UserProfile,
    *,
    uv_exe: Optional[str] = None,
    py_exe: Optional[Path] = None,
) -> None:
    plugins_dir = astrbot_data_dir(profile) / "plugins"
    plugins_dir.mkdir(parents=True, exist_ok=True)

    if profile.components.comfyui and profile.install_anima_master:
        dst = plugins_dir / "astrbot_plugin_anima_master"
        try:
            _git_clone(ANIMA_MASTER_REPO_URL, dst, use_china_mirror=profile.use_china_mirror)
            ensure_moss_workflow_in_anima_plugin(profile)
            _install_plugin_requirements(profile, dst, uv_exe=uv_exe, py_exe=py_exe)
        except Exception as exc:
            warn(f"克隆 astrbot_plugin_anima_master 失败（可稍后在 AstrBot 插件市场安装）: {exc}")

    if profile.components.ollama and profile.install_livingmemory:
        dst = plugins_dir / "astrbot_plugin_livingmemory"
        try:
            _git_clone(LIVINGMEMORY_REPO_URL, dst, use_china_mirror=profile.use_china_mirror)
            _install_plugin_requirements(profile, dst, uv_exe=uv_exe, py_exe=py_exe)
        except Exception as exc:
            warn(f"克隆 astrbot_plugin_livingmemory 失败（可稍后在 AstrBot 插件市场安装）: {exc}")


def resolve_llbot_release_asset(
    os_name: str,
    arch: str = "amd64",
) -> Tuple[str, str, str, Optional[str]]:
    """Query LuckyLilliaDev/LuckyLilliaBot latest release; return (tag, safe_name, url, sha256)."""
    arch_l = arch.lower()
    is_arm = arch_l in ("arm64", "aarch64")
    if os_name == "windows" and not is_arm:
        asset_name = "LuckyLillia-CLI-win-x64.zip"
    elif os_name == "linux" and is_arm:
        asset_name = "LuckyLillia-CLI-linux-arm64.zip"
    elif os_name == "linux":
        asset_name = "LuckyLillia-CLI-linux-x64.zip"
    elif os_name == "darwin" and is_arm:
        asset_name = "LuckyLillia-CLI-macos-arm64.tar.xz"
    else:
        raise RuntimeError(
            f"LLBot (LuckyLilliaBot) 预编译包暂不支持当前架构: {os_name}/{arch}（可改用 Docker 或自备包）。"
        )

    fallback_url = (
        f"https://github.com/{LLBOT_GITHUB_REPO}/releases/download/"
        f"{LLBOT_FALLBACK_TAG}/{asset_name}"
    )

    try:
        st, data = http_get_json(
            f"https://api.github.com/repos/{LLBOT_GITHUB_REPO}/releases/latest",
            timeout=10.0,
        )
        if st == 200 and isinstance(data, dict):
            tag = str(data.get("tag_name") or LLBOT_FALLBACK_TAG)
            for asset in data.get("assets") or []:
                raw_name = str(asset.get("name") or "")
                dl = str(asset.get("browser_download_url") or "")
                cleaned = safe_filename(raw_name)
                if (
                    cleaned == asset_name
                    and (
                        dl.startswith(f"https://github.com/{LLBOT_GITHUB_REPO}/")
                        or dl.startswith("https://objects.githubusercontent.com/")
                    )
                ):
                    digest = str(asset.get("digest") or "")
                    sha256_hex: Optional[str] = None
                    if digest.lower().startswith("sha256:"):
                        cand_hex = digest.split(":", 1)[1].strip()
                        if len(cand_hex) == 64:
                            sha256_hex = cand_hex
                    return tag, cleaned, dl, sha256_hex
    except Exception:
        pass
    return LLBOT_FALLBACK_TAG, asset_name, fallback_url, None


def _numeric_ver_tuple(text: str) -> Tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", text)]
    return tuple(nums) if nums else (0,)


def _validate_trusted_qq_url(url: str) -> str:
    cleaned = url.strip()
    if not any(cleaned.startswith(prefix) for prefix in QQ_TRUSTED_URL_PREFIXES):
        raise ValueError(f"拒绝不受信任的 QQ 下载地址: {cleaned!r}")
    return cleaned


def parse_winget_qq_manifest(
    yaml_text: str,
    arch: str = "amd64",
) -> Optional[Tuple[str, str, str, Optional[str]]]:
    """Parse official microsoft/winget-pkgs Tencent.QQ.NT installer YAML."""
    arch_l = arch.lower()
    want_arch = (
        "arm64"
        if arch_l in ("arm64", "aarch64")
        else ("x86" if arch_l in ("x86", "i386", "i686") else "x64")
    )
    m_ver = re.search(r"^\s*PackageVersion:\s*([^\s#]+)", yaml_text, re.M)
    version = m_ver.group(1).strip().strip("\"'") if m_ver else QQ_FALLBACK_WIN_VERSION

    # Split installer entries under Installers:
    in_installers = False
    blocks: List[dict[str, str]] = []
    current: dict[str, str] = {}
    for raw_line in yaml_text.splitlines():
        line = raw_line.rstrip()
        if re.match(r"^\s*Installers:\s*$", line):
            in_installers = True
            continue
        if not in_installers:
            continue
        if line and not line[0].isspace() and not line.startswith("-"):
            break
        m_item = re.match(r"^\s*-\s+([A-Za-z0-9_]+):\s*(.+?)\s*$", line)
        if m_item:
            if current:
                blocks.append(current)
            current = {m_item.group(1): m_item.group(2).strip().strip("\"'")}
            continue
        m_kv = re.match(r"^\s+([A-Za-z0-9_]+):\s*(.+?)\s*$", line)
        if m_kv and current:
            current[m_kv.group(1)] = m_kv.group(2).strip().strip("\"'")
    if current:
        blocks.append(current)

    for entry in blocks:
        if entry.get("Architecture", "").lower() != want_arch:
            continue
        raw_url = entry.get("InstallerUrl", "")
        try:
            url = _validate_trusted_qq_url(raw_url)
        except ValueError:
            continue
        fname = safe_filename(url.rsplit("/", 1)[-1]) or f"QQ_{version}_{want_arch}.exe"
        raw_sha = entry.get("InstallerSha256", "").strip()
        sha256_hex = raw_sha if re.fullmatch(r"[0-9A-Fa-f]{64}", raw_sha) else None
        return version, fname, url, sha256_hex
    return None


def parse_aur_linuxqq_pkgbuild(
    text: str,
    arch: str = "amd64",
) -> Optional[Tuple[str, str, str, Optional[str]]]:
    """Parse Arch AUR linuxqq PKGBUILD to extract official Tencent Linux QQ .deb URL and SHA-512."""
    arch_l = arch.lower()
    aur_arch = "aarch64" if arch_l in ("arm64", "aarch64") else "x86_64"

    m_ver = re.search(r"^\s*pkgver=([^\s#\"']+)", text, re.M)
    if not m_ver:
        return None
    pkgver = m_ver.group(1).strip()
    pkgver_dash = pkgver.replace("_", "-")
    m_md5 = re.search(r"^\s*_md5_prefix=([^\s#\"']+)", text, re.M)
    md5_prefix = m_md5.group(1).strip() if m_md5 else ""
    src_prefix = f"linuxqq_{pkgver_dash}"

    m_src = re.search(rf"^\s*source_{aur_arch}=\(\s*[\"']([^\"']+)[\"']", text, re.M)
    if not m_src:
        return None
    url = m_src.group(1)
    url = url.replace("${_md5_prefix}", md5_prefix).replace("${_src_prefix}", src_prefix)
    url = url.replace("${pkgver/_/-}", pkgver_dash).replace("${pkgver}", pkgver)
    try:
        url = _validate_trusted_qq_url(url)
    except ValueError:
        return None
    if not url.lower().endswith(".deb"):
        return None

    m_sha = re.search(
        rf"^\s*sha512sums_{aur_arch}=\(\s*[\"']([0-9A-Fa-f]{{128}})[\"']",
        text,
        re.M,
    )
    sha512_hex = m_sha.group(1) if m_sha else None
    fname = safe_filename(url.rsplit("/", 1)[-1]) or f"linuxqq_{pkgver_dash}_{aur_arch}.deb"
    return pkgver_dash, fname, url, sha512_hex


def resolve_official_qq_download(
    os_name: str,
    arch: str = "amd64",
) -> Tuple[str, str, str, Optional[str], str]:
    """Resolve official Tencent QQNT package: return (version, filename, url, hash_hex, hash_alg)."""
    os_l = os_name.lower()
    arch_l = arch.lower()

    if os_l == "windows":
        win_arch = (
            "arm64"
            if arch_l in ("arm64", "aarch64")
            else ("x86" if arch_l in ("x86", "i386", "i686") else "x64")
        )
        try:
            st, entries = http_get_json(QQ_WIN_WINGET_PKGS_API, timeout=10.0)
            if st == 200 and isinstance(entries, list):
                ver_dirs = [
                    str(item.get("name") or "")
                    for item in entries
                    if isinstance(item, dict) and item.get("type") == "dir" and item.get("name")
                ]
                if ver_dirs:
                    latest_ver = max(ver_dirs, key=_numeric_ver_tuple)
                    st2, files = http_get_json(
                        f"{QQ_WIN_WINGET_PKGS_API}/{latest_ver}", timeout=10.0
                    )
                    if st2 == 200 and isinstance(files, list):
                        for f in files:
                            name = str(f.get("name") or "")
                            dl = str(f.get("download_url") or "")
                            if (
                                name.lower().endswith(".installer.yaml")
                                and dl.startswith("https://raw.githubusercontent.com/microsoft/winget-pkgs/")
                            ):
                                st3, raw_bytes, _ = http_request(dl, timeout=10.0)
                                if st3 == 200 and raw_bytes:
                                    parsed = parse_winget_qq_manifest(
                                        raw_bytes.decode("utf-8", errors="replace"), arch
                                    )
                                    if parsed:
                                        ver, fname, url, sha = parsed
                                        return ver, fname, url, sha, "sha256"
        except Exception:
            pass

        fb_url, fb_sha = QQ_FALLBACK_WIN_URLS[win_arch]
        fb_name = safe_filename(fb_url.rsplit("/", 1)[-1]) or f"QQ_{QQ_FALLBACK_WIN_VERSION}_{win_arch}.exe"
        return QQ_FALLBACK_WIN_VERSION, fb_name, fb_url, fb_sha, "sha256"

    if os_l == "linux":
        lin_arch = "arm64" if arch_l in ("arm64", "aarch64") else "amd64"
        try:
            st, raw_bytes, _ = http_request(QQ_LINUX_AUR_PKGBUILD_URL, timeout=10.0)
            if st == 200 and raw_bytes:
                parsed = parse_aur_linuxqq_pkgbuild(
                    raw_bytes.decode("utf-8", errors="replace"), arch
                )
                if parsed:
                    ver, fname, url, sha = parsed
                    return ver, fname, url, sha, "sha512"
        except Exception:
            pass

        fb_url, fb_sha = QQ_FALLBACK_LINUX_URLS[lin_arch]
        fb_name = safe_filename(fb_url.rsplit("/", 1)[-1]) or f"linuxqq_{QQ_FALLBACK_LINUX_VERSION}_{lin_arch}.deb"
        return QQ_FALLBACK_LINUX_VERSION, fb_name, fb_url, fb_sha, "sha512"

    raise RuntimeError(
        f"自动下载官方 QQNT 目前仅支持 Windows 与 Linux（当前: {os_name}/{arch}），请前往 https://im.qq.com/ 手动安装。"
    )


def _is_windows_admin() -> bool:
    """Return True if the current Windows process holds administrator privileges."""
    if not is_windows():
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    except Exception:
        return False


def install_qq_for_llbot(
    profile: UserProfile,
    env: EnvReport,
    *,
    non_interactive: bool = False,
) -> Tuple[bool, str]:
    """Ensure official QQNT is installed for LLBot native mode (reuse existing or auto-download)."""
    if not (profile.components.llbot and profile.llbot_mode == "native"):
        return True, "非 LLBot native 模式，跳过官方 QQ 安装"

    rt = Path(profile.runtime_dir).resolve()
    dl_dir = rt / "downloads"

    # Docker native mode: stage SHA-512 verified Linux QQNT .deb for Dockerfile.llbot-nativeqq
    if profile.deploy_mode == "docker":
        img = profile.llbot_docker_image.strip()
        custom_native_img = bool(
            img and img not in (LLBOT_DEFAULT_DOCKER_IMAGE, LLBOT_NATIVE_DOCKER_IMAGE)
        )
        if custom_native_img:
            return True, f"Docker native 模式使用自定义镜像: {img}"
        if not profile.auto_download_qq:
            return True, "已跳过 Docker Linux QQ .deb 下载（请确保已提供含 QQ 的镜像或 linuxqq.deb）"

        ver, fname, dl_url, sha_hex, _ = resolve_official_qq_download("linux", env.arch)
        deb_cache = dl_dir / fname
        if deb_cache.is_file():
            info(f"检测到已缓存的官方 Linux QQNT {ver} ({fname})，正在校验 SHA-512...")
        else:
            info(f"正在下载官方 Linux QQNT {ver} ({fname}) 用于构建 LLBot NativeQQ 容器镜像...")
        download_file(
            dl_url,
            deb_cache,
            min_bytes=50 * 1024 * 1024,
            expected_sha512=sha_hex,
            timeout=120.0,
        )
        docker_dir = rt / "docker"
        docker_dir.mkdir(parents=True, exist_ok=True)
        staged_deb = docker_dir / "linuxqq.deb"
        shutil.copy2(deb_cache, staged_deb)
        ok(f"官方 Linux QQNT {ver} 已通过 SHA-512 校验并就位: {staged_deb}")
        return True, f"官方 Linux QQNT {ver} 已就位（Docker NativeQQ 镜像将自动构建）"

    # Native deploy mode: reuse user-specified or already-installed official QQNT
    if profile.qq_path.strip():
        cand = Path(profile.qq_path.strip()).expanduser().resolve()
        if cand.is_file():
            profile.qq_path = str(cand)
            ok(f"复用已有官方 QQ 客户端: {cand}")
            return True, f"已复用官方 QQ ({cand})"

    existing_qq = detect_qq_executable(env.os_name)
    if existing_qq and existing_qq.is_file():
        profile.qq_path = str(existing_qq)
        ok(f"检测到本机已安装官方 QQNT: {existing_qq}")
        return True, f"已复用本机官方 QQNT ({existing_qq})"

    if not profile.auto_download_qq:
        warn(
            f'未检测到官方 QQNT 且已跳过自动下载；请安装官方 QQ 后运行 `python dafeiyu.py connect --runtime-dir "{profile.runtime_dir}" --qq-path <QQ路径>`。'
        )
        return True, "未检测到官方 QQ（已按设置跳过自动下载）"

    ver, fname, dl_url, hash_hex, hash_alg = resolve_official_qq_download(env.os_name, env.arch)
    pkg_path = dl_dir / fname
    if pkg_path.is_file():
        info(f"检测到已缓存的官方 QQNT {ver} ({fname})，正在校验 {hash_alg.upper()}...")
    else:
        info(f"未检测到本机官方 QQNT，正在从腾讯官方下载 QQNT {ver} ({fname})...")
    download_file(
        dl_url,
        pkg_path,
        min_bytes=50 * 1024 * 1024,
        expected_sha256=hash_hex if hash_alg == "sha256" else None,
        expected_sha512=hash_hex if hash_alg == "sha512" else None,
        timeout=120.0,
    )
    ok(f"官方 QQNT {ver} 已通过 {hash_alg.upper()} 校验: {pkg_path}")

    if env.os_name == "windows":
        is_admin = _is_windows_admin()
        if non_interactive and not is_admin:
            return (
                False,
                f"官方 QQNT 安装包已下载并通过校验 ({pkg_path})，但当前为非管理员非交互终端，无法执行 Windows UAC 提权安装；"
                f'请手动双击该安装包完成后运行 `python dafeiyu.py connect --runtime-dir "{profile.runtime_dir}"`，'
                "或以管理员身份重试，或改用无头直连模式 `--llbot-mode direct`。",
            )

        info("正在静默安装官方 QQNT（如弹出 Windows UAC 权限提示，请点击「是」）...")
        need_elevate = False
        try:
            proc = run_cmd([str(pkg_path), "/s"], timeout=300, capture=True)
            if proc.returncode != 0:
                need_elevate = True
        except OSError as exc:
            if getattr(exc, "winerror", None) == 740:
                need_elevate = True
            else:
                raise

        if need_elevate and not non_interactive:
            ps = find_executable(["powershell", "pwsh"])
            if ps:
                ps_path = str(pkg_path).replace("'", "''")
                run_cmd(
                    [
                        ps,
                        "-NoProfile",
                        "-Command",
                        f"Start-Process -FilePath '{ps_path}' -ArgumentList '/s' -Verb RunAs -Wait",
                    ],
                    timeout=300,
                    capture=False,
                )

        # Wait briefly for QQNT installer to finish writing QQ.exe
        found_after: Optional[Path] = None
        for _ in range(15):
            found_after = detect_qq_executable("windows")
            if found_after and found_after.is_file():
                break
            time.sleep(1.0)

        if not found_after and (is_admin or not non_interactive):
            winget = find_executable(["winget", "winget.exe"])
            if winget:
                info("尝试通过 winget 安装官方 QQNT (Tencent.QQ.NT)...")
                run_cmd(
                    [
                        winget,
                        "install",
                        "--id",
                        QQ_WIN_WINGET_ID,
                        "--source",
                        "winget",
                        "--exact",
                        "--silent",
                        "--disable-interactivity",
                        "--accept-package-agreements",
                        "--accept-source-agreements",
                    ],
                    timeout=300,
                    capture=False,
                )
                found_after = detect_qq_executable("windows")

        if found_after and found_after.is_file():
            profile.qq_path = str(found_after)
            ok(f"官方 QQNT 安装完成并已自动绑定: {found_after}")
            return True, f"官方 QQNT {ver} 已自动安装并绑定 ({found_after})"

        return (
            False,
            f"官方 QQNT 安装包已下载并通过校验 ({pkg_path})，但未探测到 QQ.exe（可能取消了 UAC 授权）；"
            f'请手动双击该安装包完成后，再运行 `python dafeiyu.py connect --runtime-dir "{profile.runtime_dir}"` 自动绑定，'
            "或改用 `--llbot-mode direct`。",
        )

    if env.os_name == "linux":
        apt_get = find_executable(["apt-get"])
        dpkg = find_executable(["dpkg"])
        sudo = find_executable(["sudo"])
        is_root = getattr(os, "geteuid", lambda: 1)() == 0
        can_sudo = False
        if not is_root and sudo:
            can_sudo = run_cmd([sudo, "-n", "true"], timeout=5).returncode == 0 or sys.stdin.isatty()

        if apt_get and (is_root or can_sudo):
            prefix = [] if is_root else [sudo] if sudo else []
            apt_opts = [
                "-o", "Acquire::http::Timeout=30",
                "-o", "Acquire::https::Timeout=30",
                "-o", "Acquire::Retries=2",
            ]
            info("正在通过 apt-get 安装官方 Linux QQNT（自动补齐 Electron 运行依赖）...")
            upd = run_cmd(
                prefix + [apt_get] + apt_opts + ["update"],
                timeout=600,
                capture=not sys.stdin.isatty(),
            )
            if upd.returncode != 0:
                warn("apt-get update 未完全成功（慢网或部分第三方源超时），继续尝试使用现有索引安装 QQNT...")
            ins = run_cmd(
                prefix + [apt_get] + apt_opts + ["install", "-y", str(pkg_path)],
                timeout=600,
                capture=not sys.stdin.isatty(),
            )
            if ins.returncode != 0 and dpkg:
                warn("apt-get install 未成功，回退尝试 dpkg -i 直接安装已校验的 .deb 包...")
                run_cmd(
                    prefix + [dpkg, "-i", str(pkg_path)],
                    timeout=300,
                    capture=not sys.stdin.isatty(),
                )
        elif dpkg and (is_root or can_sudo):
            prefix = [] if is_root else [sudo] if sudo else []
            run_cmd(
                prefix + [dpkg, "-i", str(pkg_path)],
                timeout=180,
                capture=not sys.stdin.isatty(),
            )

        found_linux = detect_qq_executable("linux")
        if found_linux and found_linux.is_file():
            profile.qq_path = str(found_linux)
            ok(f"官方 Linux QQNT 已安装并绑定: {found_linux}")
            return True, f"官方 Linux QQNT {ver} 已自动安装并绑定 ({found_linux})"

        return (
            False,
            f"官方 Linux QQNT 安装包已下载并通过 SHA-512 校验 ({pkg_path})，需管理员权限安装："
            f"请执行 `sudo apt-get update && sudo apt-get install -y {pkg_path}` 后再运行 `./start.sh connect`。",
        )

    return False, f"暂不支持自动安装官方 QQNT 的平台: {env.os_name}"


def install_llbot(
    profile: UserProfile,
    env: EnvReport,
    *,
    non_interactive: bool = False,
) -> Tuple[bool, str]:
    """Install LLBot (LuckyLilliaBot) from official GitHub Releases and official QQNT for native mode."""
    if not profile.components.llbot:
        return True, "LLBot 未启用，跳过"

    if profile.deploy_mode == "docker":
        docker = find_executable(["docker", "docker.exe"])
        if not docker:
            return False, "当前为 Docker 模式，但未找到 docker 命令。"
        qq_note = ""
        if profile.llbot_mode == "native":
            qq_ok, qq_msg = install_qq_for_llbot(profile, env, non_interactive=non_interactive)
            if not qq_ok:
                return False, qq_msg
            qq_note = f"；{qq_msg}"
        if not profile.llbot_auth_token.strip():
            warn(
                f"LLBot 尚未填写 Auth Token：请前往 {LLBOT_AUTH_URL} 获取免费 Token，"
                "再设置环境变量 LLBOT_AUTH_TOKEN 运行 `python dafeiyu.py connect`，或在 WebUI 中填入。"
            )
        return True, f"LLBot Docker 模式已配置（模式: {profile.llbot_mode}，镜像: {profile.llbot_docker_image}{qq_note}）"

    llbot_dir = Path(profile.llbot_dir or (Path(profile.runtime_dir) / "llbot")).resolve()
    profile.llbot_dir = str(llbot_dir)

    bin_name = "LuckyLillia.exe" if is_windows() else "LuckyLillia"
    if (llbot_dir / bin_name).is_file() or (llbot_dir / "bin" / "llbot" / "llbot.js").is_file():
        ok(f"复用已有 LLBot 安装: {llbot_dir}")
    else:
        tag, asset_name, dl_url, sha256_hex = resolve_llbot_release_asset(
            env.os_name, env.arch
        )
        dl_dir = Path(profile.runtime_dir).resolve() / "downloads"
        archive_path = dl_dir / asset_name
        if archive_path.is_file():
            info(f"检测到已缓存的 LLBot {tag} ({asset_name})，正在校验...")
        else:
            info(f"正在下载 LLBot (LuckyLilliaBot) {tag} ({asset_name})...")
        dl_urls = _github_download_urls(
            dl_url,
            use_china_mirror=profile.use_china_mirror,
            require_sha256=True,
            sha256_hex=sha256_hex,
        )
        download_file(
            dl_urls[0],
            archive_path,
            fallback_urls=dl_urls[1:],
            min_bytes=512 * 1024,
            expected_sha256=sha256_hex,
        )
        llbot_dir.mkdir(parents=True, exist_ok=True)
        if archive_path.suffix.lower() == ".zip":
            _safe_extract_zip(archive_path, llbot_dir)
        else:
            _safe_extract_tar(archive_path, llbot_dir)

        exe_path = llbot_dir / bin_name
        if not is_windows() and exe_path.is_file():
            os.chmod(exe_path, 0o755)
        ok(f"LLBot (LuckyLilliaBot) {tag} 已安装到 {llbot_dir}")

    qq_status = ""
    if profile.llbot_mode == "native":
        qq_ok, qq_msg = install_qq_for_llbot(profile, env, non_interactive=non_interactive)
        if not qq_ok:
            return False, f"LLBot 已就绪 ({llbot_dir})，但官方 QQ 安装未完成: {qq_msg}"
        qq_status = f"；{qq_msg}"

    if not profile.llbot_auth_token.strip():
        warn(
            f"LLBot 登录需要免费 Auth Token：访问 {LLBOT_AUTH_URL} 获取后，"
            "运行 `LLBOT_AUTH_TOKEN=... python dafeiyu.py connect` 或启动后在 WebUI 中填入。"
        )
    return True, f"LLBot (LuckyLilliaBot, 模式={profile.llbot_mode}) 已就绪: {llbot_dir}{qq_status}"


def install_napcat(
    profile: UserProfile,
    env: EnvReport,
    *,
    napcat_archive: Optional[Path] = None,
) -> Tuple[bool, str]:
    """Prepare NapCat (reuse existing install, extract user archive, or configure Docker)."""
    if not profile.components.napcat:
        return True, "NapCat 未启用，跳过"

    if profile.deploy_mode == "docker":
        return (
            True,
            f"NapCat Docker 模式已配置（镜像: {profile.napcat_docker_image}；若拉取失败可用 `--napcat-image` 切换镜像）。",
        )

    nap_dir = Path(profile.napcat_dir or (Path(profile.runtime_dir) / "napcat")).resolve()
    profile.napcat_dir = str(nap_dir)

    if (
        (nap_dir / "NapCatWinBootMain.exe").is_file()
        or (nap_dir / "napcat.bat").is_file()
        or (nap_dir / "napcat.sh").is_file()
    ):
        ok(f"检测到已安装的 NapCat: {nap_dir}")
        return True, f"已复用现有 NapCat ({nap_dir})"

    if napcat_archive and napcat_archive.is_file():
        info(f"正在安全解压 NapCat 压缩包: {napcat_archive} -> {nap_dir}")
        nap_dir.mkdir(parents=True, exist_ok=True)
        if napcat_archive.suffix.lower() == ".zip":
            _safe_extract_zip(napcat_archive, nap_dir)
        else:
            _safe_extract_tar(napcat_archive, nap_dir)
        installer_exe = nap_dir / "NapCatInstaller.exe"
        if installer_exe.is_file() and is_windows():
            ok(
                f"已解压 NapCat 到 {nap_dir}，请运行 {installer_exe} 完成 QQ 本体初始化，"
                "随后运行 `python dafeiyu.py connect` 同步连接配置。"
            )
            return True, f"NapCat 已解压到 {nap_dir}（待运行 NapCatInstaller.exe）"
        ok(f"NapCat 已解压到 {nap_dir}")
        return True, f"NapCat 已就绪: {nap_dir}"

    dl_dir = Path(profile.runtime_dir).resolve() / "downloads"
    if dl_dir.is_dir():
        zips = sorted(dl_dir.glob("*NapCat*.zip"))
        if zips:
            return install_napcat(profile, env, napcat_archive=zips[0])

    nap_dir.mkdir(parents=True, exist_ok=True)
    warn(
        "未在本机探测到 NapCat 本体（注意：NapNeko/NapCatQQ 官方 GitHub Releases 已于 2026-11 归档）。"
    )
    info(
        "支持三种接入方式：\n"
        f"  1) 已有本机 NapCat：运行 `python dafeiyu.py setup --napcat-dir <你的NapCat目录>` 自动接管并对齐 Token；\n"
        f"  2) 已有压缩包：放入 `{dl_dir}` 或传入 `--napcat-archive <NapCat.Shell.Windows.OneKey.zip>` 自动解压；\n"
        "  3) Linux Docker：使用 `--deploy-mode docker --napcat-image <你的镜像地址>`。\n"
        "  （所有 OneBot v11 对齐配置已预先生成，到位后运行 `python dafeiyu.py connect` 即可自动打通。）"
    )
    return True, f"NapCat 配置已预生成（待就位本体目录: {nap_dir}）"


def resolve_breeze_release_asset(
    os_name: str,
    arch: str = "amd64",
) -> Tuple[str, str, str, Optional[str]]:
    """Query HoppouAI/Breeze-TTS-2.cpp latest release; return (tag, safe_name, url, sha256_or_none)."""
    if os_name not in ("windows", "linux") or arch.lower() not in ("amd64", "x86_64"):
        raise RuntimeError(
            f"Breeze-TTS-2 官方预编译包仅支持 Windows/Linux x86_64（当前: {os_name}/{arch}）。"
        )

    pattern = "windows-x64-vulkan.zip" if os_name == "windows" else "linux-x64-vulkan.tar.gz"
    fallback_name = f"breeze-tts-2-{BREEZE_FALLBACK_TAG}-{pattern}"
    fallback_url = (
        f"https://github.com/{BREEZE_GITHUB_REPO}/releases/download/"
        f"{BREEZE_FALLBACK_TAG}/{fallback_name}"
    )

    try:
        st, data = http_get_json(
            f"https://api.github.com/repos/{BREEZE_GITHUB_REPO}/releases/latest",
            timeout=10.0,
        )
        if st == 200 and isinstance(data, dict):
            tag = str(data.get("tag_name") or BREEZE_FALLBACK_TAG)
            for asset in data.get("assets") or []:
                raw_name = str(asset.get("name") or "")
                dl = str(asset.get("browser_download_url") or "")
                cleaned = safe_filename(raw_name)
                if (
                    cleaned
                    and cleaned.endswith(pattern)
                    and (
                        dl.startswith(f"https://github.com/{BREEZE_GITHUB_REPO}/")
                        or dl.startswith("https://objects.githubusercontent.com/")
                    )
                ):
                    digest = str(asset.get("digest") or "")
                    sha256_hex: Optional[str] = None
                    if digest.lower().startswith("sha256:"):
                        cand_hex = digest.split(":", 1)[1].strip()
                        if len(cand_hex) == 64:
                            sha256_hex = cand_hex
                    return tag, cleaned, dl, sha256_hex
    except Exception:
        pass
    return BREEZE_FALLBACK_TAG, fallback_name, fallback_url, None


def _normalize_breeze_layout(extracted_dir: Path, breeze_root: Path, os_name: str) -> None:
    """Move extracted Breeze binaries and sibling assets cleanly into breeze_root/."""
    server_name = "breeze-server.exe" if os_name == "windows" else "breeze-server"
    matches = list(extracted_dir.rglob(server_name))
    if not matches:
        raise RuntimeError(f"解压包中未找到 {server_name}")
    src_bin_dir = matches[0].parent
    dst_bin_dir = breeze_root / "bin"
    dst_bin_dir.mkdir(parents=True, exist_ok=True)

    for item in src_bin_dir.iterdir():
        dst = dst_bin_dir / item.name
        if dst.exists():
            if dst.is_dir():
                shutil.rmtree(dst)
            else:
                dst.unlink()
        shutil.move(str(item), str(dst))
        if not is_windows() and dst.is_file() and dst.name.startswith("breeze-"):
            os.chmod(dst, 0o755)

    # Preserve any sibling directories (e.g. docs/, lib/, webui/) alongside bin/
    pkg_parent = src_bin_dir.parent
    if pkg_parent != extracted_dir or src_bin_dir != extracted_dir:
        for sib in pkg_parent.iterdir():
            if sib == src_bin_dir or sib.name in ("models", "voices"):
                continue
            dst_sib = breeze_root / sib.name
            if dst_sib.exists():
                continue
            shutil.move(str(sib), str(dst_sib))


def install_breeze(
    profile: UserProfile,
    env: EnvReport,
    *,
    download_models: bool = True,
) -> Tuple[bool, str]:
    """Install Breeze-TTS-2 binary (official GitHub release) and GGUF model."""
    if not profile.components.breeze:
        return True, "Breeze-TTS-2 未启用，跳过"

    paths = resolve_breeze_paths(profile)
    paths["root"].mkdir(parents=True, exist_ok=True)
    paths["models_dir"].mkdir(parents=True, exist_ok=True)
    paths["voices_dir"].mkdir(parents=True, exist_ok=True)

    # 1. Binary (strictly from official GitHub Releases — never untrusted MITM proxies)
    if not paths["server"].is_file():
        tag, asset_name, dl_url, sha256_hex = resolve_breeze_release_asset(
            env.os_name, env.arch
        )
        dl_dir = Path(profile.runtime_dir).resolve() / "downloads"
        archive_path = dl_dir / asset_name
        info(f"正在下载 Breeze-TTS-2 {tag} ({asset_name})...")
        dl_urls = _github_download_urls(
            dl_url,
            use_china_mirror=profile.use_china_mirror,
            require_sha256=True,
            sha256_hex=sha256_hex,
        )
        download_file(
            dl_urls[0],
            archive_path,
            fallback_urls=dl_urls[1:],
            min_bytes=1024 * 1024,
            expected_sha256=sha256_hex,
        )

        with tempfile.TemporaryDirectory(prefix="breeze_extract_") as tmp:
            tmp_path = Path(tmp)
            if archive_path.suffix.lower() == ".zip":
                _safe_extract_zip(archive_path, tmp_path)
            else:
                _safe_extract_tar(archive_path, tmp_path, allow_intra_dir_symlinks=True)
            _normalize_breeze_layout(tmp_path, paths["root"], env.os_name)
        ok(f"Breeze-TTS-2 程序已安装到 {paths['root'] / 'bin'}")
    else:
        ok(f"Breeze-TTS-2 程序已存在: {paths['server']}")

    # 2. GGUF model
    quant_info = BREEZE_MODELS.get(profile.breeze_quant, BREEZE_MODELS["q8_0"])
    model_name = quant_info["filename"]
    model_dest = paths["models_dir"] / model_name
    if download_models and not model_dest.is_file():
        urls = _hf_urls_with_fallback(BREEZE_HF_REPO, model_name, profile.hf_host)
        info(f"正在下载 Breeze-TTS-2 模型 {model_name} (约 {quant_info['approx_gb']} GB)...")
        download_file(urls[0], model_dest, fallback_urls=urls[1:], min_bytes=50 * 1024 * 1024)
        ok(f"Breeze 模型已就绪: {model_dest}")
    elif model_dest.is_file():
        ok(f"Breeze 模型已存在: {model_dest}")
    else:
        warn(f"已跳过下载 Breeze 模型，请将 {model_name} 放入 {paths['models_dir']}")

    # 3. Check voice file
    voice_file = paths["voices_dir"] / f"{profile.breeze_voice_id}.breeze"
    if not voice_file.is_file():
        warn(
            f"尚未生成音色文件 {voice_file.name}；服务可正常启动并在 http://127.0.0.1:{profile.breeze_port} 试听，"
            "准备好 4-15 秒干净参考录音后运行:\n"
            f'  python dafeiyu.py clone-voice --ref-audio <wav路径> --ref-text "<录音逐字稿>" --voice-id {profile.breeze_voice_id}'
        )

    return True, f"Breeze-TTS-2 已就绪 ({paths['root']})"


def clone_breeze_voice(
    profile: UserProfile,
    ref_audio: Path,
    ref_text: str,
    voice_id: Optional[str] = None,
    description: str = "大肥鱼克隆音色",
) -> Tuple[bool, str]:
    """Run breeze-cli --save-voice with absolute paths from bin/ working directory."""
    vid = (voice_id or profile.breeze_voice_id or "dafeiyu").strip()
    if not is_valid_voice_id(vid):
        return False, f"无效的音色名 '{vid}'：仅允许英文字母、数字、'-'、'_'（最长 64 字符）。"
    if not ref_audio.is_file():
        return False, f"参考音频不存在: {ref_audio}"
    if not ref_text.strip():
        return False, "参考音频逐字稿 (--ref-text) 不能为空，且必须与录音内容一字不差。"

    paths = resolve_breeze_paths(profile)
    if not paths["cli"].is_file():
        return False, f"未找到 breeze-cli: {paths['cli']}"
    if not paths["model"].is_file():
        return False, f"未找到 Breeze GGUF 模型: {paths['model']}"

    paths["voices_dir"].mkdir(parents=True, exist_ok=True)
    cmd = [
        str(paths["cli"]),
        str(paths["model"]),
        "--ref-audio",
        str(ref_audio.resolve()),
        "--ref-text",
        ref_text.strip(),
        "--voices-dir",
        str(paths["voices_dir"]),
        "--save-voice",
        vid,
        "--description",
        description,
    ]
    extra_env = None
    if not is_windows():
        prev_ld = os.environ.get("LD_LIBRARY_PATH", "")
        bin_s = str(paths["bin_dir"])
        extra_env = {"LD_LIBRARY_PATH": f"{bin_s}:{prev_ld}" if prev_ld else bin_s}

    info(f"正在克隆 Breeze 音色 '{vid}' ...")
    proc = run_cmd(
        cmd,
        cwd=paths["bin_dir"],
        env=ensure_local_env(extra_env),
        timeout=300,
        capture=True,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        return False, f"音色克隆失败: {detail[:400]}"

    out_voice = paths["voices_dir"] / f"{vid}.breeze"
    alt_voice = paths["bin_dir"] / "voices" / f"{vid}.breeze"
    if not out_voice.is_file() and alt_voice.is_file():
        shutil.move(str(alt_voice), str(out_voice))

    if out_voice.is_file():
        profile.breeze_voice_id = vid
        return True, f"音色已生成: {out_voice}"
    return False, f"breeze-cli 执行成功但未找到输出文件 {out_voice}"


def _write_filtered_comfy_requirements(req_file: Path, dest: Path) -> None:
    """Filter out torch/torchvision/torchaudio so PyPI never overwrites CUDA PyTorch wheels."""
    kept: List[str] = []
    for line in req_file.read_text(encoding="utf-8", errors="replace").splitlines():
        if _TORCH_PKG_RE.match(line):
            continue
        kept.append(line)
    dest.write_text("\n".join(kept) + "\n", encoding="utf-8")


def install_comfyui(
    profile: UserProfile,
    env: EnvReport,
    *,
    download_models: bool = True,
) -> Tuple[bool, str]:
    """Install local ComfyUI + matched CUDA/CPU PyTorch venv + optional MOSS-Image models."""
    if not profile.components.comfyui:
        return True, "ComfyUI 未启用，跳过"

    rt = Path(profile.runtime_dir).resolve()
    comfy_dir = Path(profile.comfyui_dir or (rt / "comfyui")).resolve()
    profile.comfyui_dir = str(comfy_dir)
    shared_dir = Path(profile.comfyui_shared_models_dir or (rt / "shared-models")).resolve()
    profile.comfyui_shared_models_dir = str(shared_dir)

    if not (comfy_dir / "main.py").is_file():
        _git_clone(COMFYUI_REPO_URL, comfy_dir, use_china_mirror=profile.use_china_mirror)
    else:
        ok(f"复用已有 ComfyUI 目录: {comfy_dir}")

    desktop_py = (
        comfy_dir.parent
        / "standalone-env"
        / ("Scripts/python.exe" if is_windows() else "bin/python")
    )
    venv_dir = comfy_dir / ".venv"
    py_exe = _venv_python(venv_dir)
    torch_marker = venv_dir / ".dafeiyu_torch_ok"
    reqs_marker = venv_dir / ".dafeiyu_reqs_ok"

    if not desktop_py.is_file():
        uv: Optional[str] = None
        if not py_exe.is_file():
            uv = ensure_uv(env)
            info("正在为 ComfyUI 创建 Python 3.12 虚拟环境...")
            proc = run_cmd(
                [uv, "venv", "--python", "3.12", str(venv_dir)],
                cwd=comfy_dir,
                timeout=300,
                capture=False,
            )
            if proc.returncode != 0:
                return False, "ComfyUI 虚拟环境创建失败。"

        flavor = profile.comfyui_pytorch_flavor
        if not flavor or flavor == "auto":
            flavor = select_pytorch_flavor(env.gpus, env.os_name)
            profile.comfyui_pytorch_flavor = flavor
        torch_index = PYTORCH_WHEEL_INDEXES.get(flavor, PYTORCH_WHEEL_INDEXES["cpu"])

        if not torch_marker.is_file():
            uv = uv or ensure_uv(env)
            info(f"正在安装 PyTorch ({flavor}: {torch_index})...")
            proc = run_cmd(
                [
                    uv,
                    "pip",
                    "install",
                    "--python",
                    str(py_exe),
                    "--index-url",
                    torch_index,
                    "torch",
                    "torchvision",
                    "torchaudio",
                ],
                cwd=comfy_dir,
                timeout=1200,
                capture=False,
            )
            if proc.returncode != 0:
                return False, f"PyTorch ({flavor}) 安装失败。"
            torch_marker.write_text(f"{flavor}\n", encoding="utf-8")

        req_file = comfy_dir / "requirements.txt"
        if req_file.is_file() and not reqs_marker.is_file():
            uv = uv or ensure_uv(env)
            info("正在安装 ComfyUI 其余依赖（保留已安装的 CUDA/CPU PyTorch）...")
            with tempfile.TemporaryDirectory(prefix="comfy_req_") as tmp_dir:
                filtered_req = Path(tmp_dir) / "requirements.notorch.txt"
                _write_filtered_comfy_requirements(req_file, filtered_req)
                proc = run_cmd(
                    [
                        uv,
                        "pip",
                        "install",
                        "--python",
                        str(py_exe),
                        "--index-url",
                        profile.pypi_index_url,
                        "--extra-index-url",
                        torch_index,
                        "-r",
                        str(filtered_req),
                    ],
                    cwd=comfy_dir,
                    timeout=900,
                    capture=False,
                )
                if proc.returncode != 0:
                    return False, "ComfyUI 依赖安装失败。"
            reqs_marker.write_text("ok\n", encoding="utf-8")

    # Download MOSS-Image 3 models into shared-models/models/{subdir}
    missing_models: List[str] = []
    for m in COMFY_MOSS_MODELS:
        dest = shared_dir / "models" / m["subdir"] / m["filename"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_file() and dest.stat().st_size > 10 * 1024 * 1024:
            ok(f"ComfyUI 模型已存在: {m['filename']}")
            continue
        if download_models:
            urls = _hf_urls_with_fallback(COMFY_MOSS_HF_REPO, m["hf_path"], profile.hf_host)
            info(f"正在下载 {m['role']}: {m['filename']} (约 {m['approx_gb']} GB)...")
            download_file(urls[0], dest, fallback_urls=urls[1:], min_bytes=10 * 1024 * 1024)
            ok(f"模型下载完成: {m['filename']}")
        else:
            missing_models.append(m["filename"])

    if missing_models:
        warn(
            f"已跳过下载 {len(missing_models)} 个 ComfyUI 模型（稍后运行 `python dafeiyu.py setup --comfyui --download-models` 补下）"
        )

    return True, f"ComfyUI 已就绪 ({comfy_dir})"


def resolve_llama_cpp_release_asset(
    os_name: str,
    arch: str = "amd64",
) -> Tuple[str, str, str, Optional[str]]:
    """Query ggml-org/llama.cpp recent releases for a portable CPU llama-server archive."""
    os_l = os_name.lower()
    arch_l = arch.lower()
    is_arm = arch_l in ("arm64", "aarch64")

    if os_l == "windows" and not is_arm:
        suffix = "bin-win-cpu-x64.zip"
    elif os_l == "windows" and is_arm:
        suffix = "bin-win-cpu-arm64.zip"
    elif os_l == "linux" and is_arm:
        suffix = "bin-ubuntu-arm64.tar.gz"
    elif os_l == "linux":
        suffix = "bin-ubuntu-x64.tar.gz"
    elif os_l == "darwin" and is_arm:
        suffix = "bin-macos-arm64.tar.gz"
    elif os_l == "darwin":
        suffix = "bin-macos-x64.tar.gz"
    else:
        raise RuntimeError(
            f"绿色版 llama-server 暂不支持当前架构 ({os_name}/{arch})，可改用 `--embedding-backend ollama`。"
        )

    asset_re = re.compile(rf"^llama-b\d+-{re.escape(suffix)}$", re.I)
    allowed_prefix = f"https://github.com/{LLAMA_CPP_GITHUB_REPO}/releases/download/"

    api_url = f"https://api.github.com/repos/{LLAMA_CPP_GITHUB_REPO}/releases?per_page=10"
    try:
        st, data = http_get_json(api_url, timeout=10.0)
        if st == 200 and isinstance(data, list):
            for rel in data:
                if not isinstance(rel, dict) or rel.get("draft"):
                    continue
                tag = str(rel.get("tag_name") or "").strip()
                if not re.match(r"^b\d+$", tag):
                    continue
                for asset in rel.get("assets") or []:
                    if not isinstance(asset, dict):
                        continue
                    name = str(asset.get("name") or "")
                    dl = str(asset.get("browser_download_url") or "")
                    if not asset_re.match(name) or not dl.startswith(allowed_prefix):
                        continue
                    safe_name = safe_filename(name)
                    if not safe_name:
                        continue
                    digest = str(asset.get("digest") or "")
                    sha256_hex: Optional[str] = None
                    if digest.lower().startswith("sha256:"):
                        cand_hash = digest.split(":", 1)[1].strip()
                        if re.fullmatch(r"[0-9a-fA-F]{64}", cand_hash):
                            sha256_hex = cand_hash
                    return tag, safe_name, dl, sha256_hex
    except Exception:
        pass

    fb_name = f"llama-{LLAMA_CPP_FALLBACK_TAG}-{suffix}"
    fb_url = f"{allowed_prefix}{LLAMA_CPP_FALLBACK_TAG}/{fb_name}"
    return LLAMA_CPP_FALLBACK_TAG, fb_name, fb_url, None


def _normalize_llama_server_layout(
    extracted_dir: Path,
    embed_root: Path,
    os_name: str,
) -> None:
    """Keep llama-server binary and its required shared libraries inside embed_root/bin/."""
    server_name = "llama-server.exe" if os_name == "windows" else "llama-server"
    matches = list(extracted_dir.rglob(server_name))
    if not matches:
        raise RuntimeError(f"llama.cpp 解压包中未找到 {server_name}")
    src_bin_dir = matches[0].parent
    dst_bin_dir = embed_root / "bin"
    dst_bin_dir.mkdir(parents=True, exist_ok=True)

    regular_items: List[Path] = []
    symlink_items: List[Path] = []
    for item in src_bin_dir.iterdir():
        low = item.name.lower()
        keep = (
            low == server_name.lower()
            or low.endswith(".dll")
            or ".so" in low
            or low.endswith(".dylib")
            or low.startswith("license")
        )
        if not keep:
            continue
        if item.is_symlink():
            symlink_items.append(item)
        elif item.is_file():
            regular_items.append(item)

    for item in regular_items:
        low = item.name.lower()
        dst = dst_bin_dir / item.name
        if dst.exists() or dst.is_symlink():
            dst.unlink()
        shutil.move(str(item), str(dst))
        if not is_windows() and (low == server_name.lower() or ".so" in low or low.endswith(".dylib")):
            os.chmod(dst, 0o755)

    for item in symlink_items:
        dst = dst_bin_dir / item.name
        if dst.exists() or dst.is_symlink():
            dst.unlink()
        os.symlink(os.readlink(item), dst)


def ensure_windows_vc_redist(
    profile: UserProfile,
    env: EnvReport,
    *,
    non_interactive: bool = False,
) -> Tuple[bool, str]:
    """Ensure Windows has MSVC 14.40+ (VC++ 2015-2022) runtime required by llama.cpp/Breeze."""
    if env.os_name != "windows":
        return True, "非 Windows 平台，无需 VC++ 运行库"

    sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    msvcp = sys32 / "msvcp140.dll"
    vcr = sys32 / "vcruntime140_1.dll"
    ver = get_windows_dll_version(msvcp)
    if vcr.is_file() and msvcp.is_file() and (ver is None or (ver[0], ver[1]) >= MIN_WIN_MSVCP140):
        return True, "VC++ 2015-2022 运行库已满足 >= 14.40"

    ver_desc = f"{ver[0]}.{ver[1]}.{ver[2]}" if ver else "缺失"
    arch_key = "arm64" if env.arch.lower() in ("arm64", "aarch64") else "x64"
    dl_url = VC_REDIST_WIN_URLS[arch_key]
    dl_dir = Path(profile.runtime_dir).resolve() / "downloads"
    vc_exe = dl_dir / f"VC_redist.{arch_key}.exe"

    info(
        f"检测到 Windows VC++ 运行库过旧或缺失 (msvcp140.dll={ver_desc} < 14.40)，"
        "正在从微软官方下载最新 VC_redist 以避免 llama-server/Breeze 闪退..."
    )
    download_file(dl_url, vc_exe, min_bytes=10 * 1024 * 1024, timeout=120.0)

    is_admin = _is_windows_admin()
    if non_interactive and not is_admin:
        return (
            False,
            f"已下载微软官方 VC++ 运行库 ({vc_exe})，但当前为非管理员非交互终端无法提权安装；"
            f"请手动双击安装 {vc_exe} 后再运行 `python dafeiyu.py start`。",
        )

    info("正在静默安装微软官方 VC++ 2015-2022 运行库（如弹出 UAC 请点击「是」）...")
    if is_admin:
        proc = run_cmd([str(vc_exe), "/install", "/quiet", "/norestart"], timeout=300, capture=True)
        # 0 = ok, 1638 = newer already installed, 3010 = ok (reboot optional)
        if proc.returncode not in (0, 1638, 3010):
            warn(f"VC_redist 静默安装返回码 {proc.returncode}")
    else:
        ps = find_executable(["powershell", "pwsh"])
        if ps:
            ps_path = str(vc_exe).replace("'", "''")
            run_cmd(
                [
                    ps,
                    "-NoProfile",
                    "-Command",
                    f"Start-Process -FilePath '{ps_path}' -ArgumentList '/install','/quiet','/norestart' -Verb RunAs -Wait",
                ],
                timeout=300,
                capture=False,
            )

    new_ver = get_windows_dll_version(msvcp)
    if vcr.is_file() and msvcp.is_file() and (new_ver is None or (new_ver[0], new_ver[1]) >= MIN_WIN_MSVCP140):
        nv_s = f"{new_ver[0]}.{new_ver[1]}.{new_ver[2]}" if new_ver else "ok"
        ok(f"微软 VC++ 2015-2022 运行库已更新就绪 (msvcp140.dll={nv_s})")
        return True, f"VC++ 运行库已更新 ({nv_s})"

    return (
        False,
        f"微软 VC++ 运行库安装未完成 ({vc_exe})，请手动双击安装后再运行 `python dafeiyu.py start`。",
    )


def ensure_linux_libgomp(
    env: EnvReport,
    *,
    non_interactive: bool = False,
) -> Tuple[bool, str]:
    """Ensure Linux has libgomp.so.1 (GNU OpenMP runtime) required by portable llama-server."""
    if env.os_name != "linux":
        return True, "非 Linux 平台，无需 libgomp1"
    if has_linux_libgomp():
        return True, "libgomp.so.1 已就绪"

    sudo = find_executable(["sudo"])
    is_root = getattr(os, "geteuid", lambda: 1)() == 0
    can_sudo = False
    if not is_root and sudo:
        can_sudo = (
            run_cmd([sudo, "-n", "true"], timeout=5).returncode == 0
            or (not non_interactive and sys.stdin.isatty())
        )
    if not (is_root or can_sudo):
        return (
            False,
            "缺少 OpenMP 运行库 libgomp.so.1，当前无免密 sudo 权限；请手动执行 `sudo apt-get update && sudo apt-get install -y libgomp1`（或 dnf/yum install -y libgomp）。",
        )

    prefix = [] if is_root else ([sudo] if sudo else [])
    apt_get = find_executable(["apt-get"])
    dnf = find_executable(["dnf"])
    yum = find_executable(["yum"])
    pacman = find_executable(["pacman"])
    apk = find_executable(["apk"])

    info("检测到 Linux 缺少 libgomp.so.1，正在自动安装 OpenMP 运行库 (libgomp1)...")
    capture_flag = non_interactive or (not sys.stdin.isatty())
    if apt_get:
        apt_opts = [
            "-o", "Acquire::http::Timeout=30",
            "-o", "Acquire::https::Timeout=30",
            "-o", "Acquire::Retries=2",
        ]
        run_cmd(prefix + [apt_get] + apt_opts + ["update"], timeout=600, capture=capture_flag)
        run_cmd(prefix + [apt_get] + apt_opts + ["install", "-y", "libgomp1"], timeout=600, capture=capture_flag)
    elif dnf:
        run_cmd(prefix + [dnf, "install", "-y", "libgomp"], timeout=180, capture=capture_flag)
    elif yum:
        run_cmd(prefix + [yum, "install", "-y", "libgomp"], timeout=180, capture=capture_flag)
    elif pacman:
        run_cmd(prefix + [pacman, "-Sy", "--noconfirm", "gcc-libs"], timeout=180, capture=capture_flag)
    elif apk:
        run_cmd(prefix + [apk, "add", "--no-cache", "libgomp"], timeout=120, capture=capture_flag)

    if has_linux_libgomp():
        ok("Linux OpenMP 运行库 libgomp.so.1 已自动安装就绪")
        return True, "libgomp.so.1 已自动安装"

    return (
        False,
        "未能自动安装 libgomp.so.1；请手动安装 libgomp1（Ubuntu/Debian: `sudo apt-get install -y libgomp1`；RHEL/CentOS: `sudo dnf install -y libgomp`）。",
    )


def install_embedding_llama_server(
    profile: UserProfile,
    env: EnvReport,
    *,
    download_models: bool = True,
    non_interactive: bool = False,
) -> Tuple[bool, str]:
    """Install portable llama-server + bge-m3 GGUF (zero Ollama install required)."""
    paths = resolve_embedding_paths(profile)
    profile.embedding_dir = str(paths["root"])
    paths["root"].mkdir(parents=True, exist_ok=True)
    paths["models_dir"].mkdir(parents=True, exist_ok=True)

    # 0. Ensure OS C++/OpenMP runtime so portable llama-server starts cleanly out-of-the-box
    runtime_ok = True
    runtime_msg = ""
    if env.os_name == "windows":
        runtime_ok, runtime_msg = ensure_windows_vc_redist(
            profile, env, non_interactive=non_interactive
        )
    elif env.os_name == "linux":
        runtime_ok, runtime_msg = ensure_linux_libgomp(env, non_interactive=non_interactive)
    if not runtime_ok:
        warn(runtime_msg)

    # 1. Portable llama-server binary from official ggml-org/llama.cpp GitHub Releases
    if not paths["server"].is_file():
        tag, asset_name, dl_url, sha256_hex = resolve_llama_cpp_release_asset(
            env.os_name, env.arch
        )
        dl_dir = Path(profile.runtime_dir).resolve() / "downloads"
        archive_path = dl_dir / asset_name
        if archive_path.is_file():
            info(f"检测到已缓存的绿色版 llama-server {tag} ({asset_name})，正在校验...")
        else:
            info(f"正在下载绿色版 llama-server {tag} ({asset_name})（免安装 Ollama）...")
        dl_urls = _github_download_urls(
            dl_url,
            use_china_mirror=profile.use_china_mirror,
            require_sha256=True,
            sha256_hex=sha256_hex,
        )
        download_file(
            dl_urls[0],
            archive_path,
            fallback_urls=dl_urls[1:],
            min_bytes=1024 * 1024,
            expected_sha256=sha256_hex,
            timeout=120.0,
        )
        with tempfile.TemporaryDirectory(prefix="llama_extract_") as tmp:
            tmp_path = Path(tmp)
            if archive_path.suffix.lower() == ".zip":
                _safe_extract_zip(archive_path, tmp_path)
            else:
                _safe_extract_tar(archive_path, tmp_path, allow_intra_dir_symlinks=True)
            _normalize_llama_server_layout(tmp_path, paths["root"], env.os_name)
        ok(f"绿色版 llama-server {tag} 已安装到 {paths['bin_dir']}")
    else:
        ok(f"绿色版 llama-server 已存在: {paths['server']}")

    # 2. bge-m3 GGUF model with SHA-256 verification and hf-mirror fallback
    quant = profile.embedding_quant if profile.embedding_quant in EMBED_GGUF_MODELS else "q4_k_m"
    spec = EMBED_GGUF_MODELS[quant]
    model_name = spec["filename"]
    model_dest = paths["models_dir"] / model_name
    if download_models:
        ms_url = f"{MODELSCOPE_API_BASE}/{EMBED_GGUF_MODELSCOPE_REPO}/repo?Revision=master&FilePath={model_name}"
        hf_urls = _hf_urls_with_fallback(EMBED_GGUF_HF_REPO, model_name, profile.hf_host)
        if profile.use_china_mirror:
            urls = [ms_url] + hf_urls
            mirror_label = "ModelScope 国内源 (失败自动回退 HF)"
        else:
            urls = [hf_urls[0], ms_url] + hf_urls[1:]
            mirror_label = profile.hf_host
        if model_dest.is_file():
            info(f"检测到已缓存的 {model_name}，正在校验 SHA-256...")
        else:
            info(
                f"正在下载本地向量模型 {model_name} (约 {spec['approx_mb']} MB, 源={mirror_label})..."
            )
        download_file(
            urls[0],
            model_dest,
            fallback_urls=urls[1:],
            min_bytes=100 * 1024 * 1024,
            expected_sha256=spec["sha256"],
            timeout=120.0,
        )
        ok(f"向量模型 {model_name} 已通过 SHA-256 校验并就位: {model_dest}")
    elif model_dest.is_file():
        ok(f"向量模型已存在: {model_dest}")
    else:
        warn(
            f"已跳过下载 {model_name}，稍后可运行 `python dafeiyu.py setup --embedding --download-models` 补下。"
        )

    if not runtime_ok:
        return False, f"绿色版 llama-server 与 {model_name} 已下载就位，但缺少系统运行库: {runtime_msg}"
    return True, f"绿色版 llama-server + {model_name} 已就绪 ({paths['root']})"


def install_ollama(
    profile: UserProfile,
    env: EnvReport,
    *,
    pull_model: bool = True,
    non_interactive: bool = False,
) -> Tuple[bool, str]:
    """Install local embedding backend (default: portable llama-server + bge-m3 GGUF; optional: Ollama)."""
    if not profile.components.ollama:
        return True, "本地向量记忆未启用，跳过"

    if (profile.embedding_backend or "llama-server") == "llama-server":
        return install_embedding_llama_server(
            profile, env, download_models=pull_model, non_interactive=non_interactive
        )

    model_name = profile.ollama_model.strip() or "bge-m3"
    if not is_valid_ollama_model(model_name):
        return False, f"非法 Ollama 模型名: {model_name!r}"

    ollama_exe = find_executable(["ollama", "ollama.exe"])
    if not ollama_exe and is_windows():
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            cand = Path(local_app) / "Programs" / "Ollama" / "ollama.exe"
            if cand.is_file():
                ollama_exe = str(cand)

    if not ollama_exe:
        if is_windows():
            dl_dir = Path(profile.runtime_dir).resolve() / "downloads"
            setup_exe = dl_dir / "OllamaSetup.exe"
            info("未检测到 Ollama，正在下载 OllamaSetup.exe ...")
            try:
                download_file(
                    "https://ollama.com/download/OllamaSetup.exe",
                    setup_exe,
                    min_bytes=10 * 1024 * 1024,
                )
                warn(
                    f"已下载 {setup_exe}，请双击安装完成后再运行 `ollama pull {model_name}`。"
                )
                return True, f"已下载 Ollama 安装器 ({setup_exe})"
            except Exception as exc:
                return False, f"下载 Ollama 失败: {exc}"
        else:
            info("未检测到 Ollama，正在下载官方 Linux 安装脚本并执行...")
            sh = find_executable(["sh", "bash"])
            if not sh:
                return False, "缺少 sh，无法安装 Ollama。"
            with tempfile.TemporaryDirectory(prefix="ollama_install_") as tmp:
                installer_sh = Path(tmp) / "ollama_install.sh"
                download_file(
                    "https://ollama.com/install.sh",
                    installer_sh,
                    min_bytes=1024,
                    progress=False,
                )
                proc = run_cmd([sh, str(installer_sh)], timeout=300, capture=False)
            if proc.returncode != 0:
                return False, "Ollama Linux 安装失败。"
            ollama_exe = find_executable(["ollama"])

    if pull_model and ollama_exe:
        ollama_host = f"{bind_host_for_local_service(profile)}:{int(profile.ollama_port)}"
        if not is_port_open("127.0.0.1", int(profile.ollama_port), timeout=0.6):
            warn(
                f"Ollama 服务 (:{profile.ollama_port}) 尚未运行；请先启动 Ollama（或运行 `python dafeiyu.py start --only ollama`）后再执行 `ollama pull {model_name}`。"
            )
            return True, f"Ollama 已就绪，待服务启动后拉取 {model_name}"
        info(f"正在拉取 Ollama 嵌入模型 {model_name} ...")
        proc = run_cmd(
            [ollama_exe, "pull", model_name],
            env=ensure_local_env({"OLLAMA_HOST": f"127.0.0.1:{int(profile.ollama_port)}"}),
            timeout=900,
            capture=False,
        )
        if proc.returncode != 0:
            warn(f"`ollama pull {model_name}` 失败（OLLAMA_HOST={ollama_host}），可稍后手动拉取。")
            return True, f"Ollama 已就绪，待拉取模型 {model_name}"
        ok(f"Ollama 模型 {model_name} 已就绪")

    return True, f"Ollama + {model_name} 已就绪"
