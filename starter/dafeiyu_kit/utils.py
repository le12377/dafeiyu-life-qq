"""Cross-platform utilities for Dafeiyu Starter Kit (stdlib only)."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import stat
import string
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .constants import DOCKER_BRIDGE_GATEWAY

_BATCH_UNSAFE_RE = re.compile(r'[&|<>^%!"\r\n]')
_DOCKER_IMAGE_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._/:@-]{0,255}$")
_OLLAMA_MODEL_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_MAX_HTTP_RESPONSE_BYTES = 10 * 1024 * 1024


def repo_root() -> Path:
    """Return the root directory of the dafeiyu-life-qq repo or standalone skill."""
    return Path(__file__).resolve().parents[2]


def is_standalone_skill_layout() -> bool:
    """Return True when running from an extracted standalone Agent Skill (`<skill>/scripts/dafeiyu_kit`)."""
    root = repo_root()
    return (root / "SKILL.md").is_file() and not (root / "starter").is_dir()


def default_runtime_dir() -> Path:
    """Return the default gitignored runtime directory (or cwd/home runtime dir for standalone skills)."""
    if is_standalone_skill_layout():
        skill_root = repo_root().resolve()
        cwd = Path.cwd().resolve()
        try:
            cwd.relative_to(skill_root)
            in_skill = True
        except ValueError:
            in_skill = False
        if not in_skill and is_ascii_no_spaces(str(cwd / "dafeiyu-runtime")):
            return cwd / "dafeiyu-runtime"
        return Path.home().resolve() / "dafeiyu-runtime"
    return repo_root() / "dafeiyu-runtime"


def is_windows() -> bool:
    return os.name == "nt" or sys.platform.startswith("win")


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def is_ascii_no_spaces(path_str: str) -> bool:
    """Return True if path contains only printable ASCII and no spaces."""
    if not path_str:
        return False
    for ch in path_str:
        code = ord(ch)
        if code < 32 or code > 126 or ch.isspace():
            return False
    return True


def is_safe_batch_path(path_str: str) -> bool:
    """Return True if path contains no Windows batch metacharacters or control chars."""
    if not path_str:
        return False
    if _BATCH_UNSAFE_RE.search(path_str):
        return False
    return all(ord(ch) >= 32 for ch in path_str)


def has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def is_valid_voice_id(voice_id: str) -> bool:
    """Validate Breeze voice_id (letters, digits, '-', '_', max 64 chars)."""
    if not voice_id or len(voice_id) > 64:
        return False
    allowed = set(string.ascii_letters + string.digits + "-_")
    return all(ch in allowed for ch in voice_id)


def is_valid_qq(qq: str) -> bool:
    """Validate a QQ account number (5 to 12 ASCII digits, not starting with 0)."""
    return bool(qq) and qq.isdigit() and not qq.startswith("0") and 5 <= len(qq) <= 12


def is_valid_docker_image(image: str) -> bool:
    return bool(image) and bool(_DOCKER_IMAGE_RE.match(image)) and ".." not in image


def is_valid_ollama_model(model: str) -> bool:
    return bool(model) and bool(_OLLAMA_MODEL_RE.match(model)) and not model.startswith("-")


def is_valid_port(port: int) -> bool:
    return isinstance(port, int) and 1 <= port <= 65535


def safe_filename(name: str) -> Optional[str]:
    """Return sanitized basename if strictly alphanumeric/._-, else None."""
    base = Path(name).name
    if base != name or base in ("", ".", ".."):
        return None
    if not _SAFE_FILENAME_RE.match(base):
        return None
    return base


def generate_token(length: int = 20) -> str:
    """Generate a URL-safe alphanumeric secret token."""
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def generate_strong_password(length: int = 16) -> str:
    """Generate a password meeting AstrBot policy (>=8 chars, upper+lower+digit)."""
    length = max(12, length)
    chars = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
    ]
    alphabet = string.ascii_letters + string.digits
    chars.extend(secrets.choice(alphabet) for _ in range(length - len(chars)))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def mask_secret(value: str) -> str:
    """Mask a secret for safe terminal output without leaking length or short prefixes."""
    if not value:
        return "<未配置>"
    if len(value) <= 12:
        return "****"
    return f"{value[:3]}...{value[-2:]}"


def redact_url(url: str) -> str:
    """Strip embedded credentials and query strings from a URL before logging."""
    try:
        sp = urllib.parse.urlsplit(url)
        host = sp.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = f"{host}:{sp.port}" if sp.port else host
        if sp.username or sp.password:
            netloc = f"***@{netloc}"
        return urllib.parse.urlunsplit((sp.scheme, netloc, sp.path, "", ""))
    except Exception:
        return "<redacted-url>"


def ensure_private_dir(path: Path) -> None:
    """Create directory and restrict POSIX mode to 0700."""
    path.mkdir(parents=True, exist_ok=True)
    if not is_windows():
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


def open_private_append(path: Path) -> Any:
    """Open a log file for binary append with 0600 permissions on POSIX."""
    ensure_private_dir(path.parent)
    if is_windows():
        return open(path, "ab")
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    return os.fdopen(fd, "ab")


def atomic_write_text(
    path: Path,
    content: str,
    *,
    newline: str = "\n",
    private: bool = False,
    executable: bool = False,
) -> None:
    """Atomically write UTF-8 text to disk with explicit POSIX permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline=newline) as fh:
            fh.write(content)
        if not is_windows():
            if private:
                mode = 0o700 if executable else 0o600
            else:
                mode = 0o755 if executable else 0o644
            os.chmod(tmp_name, mode)
        os.replace(tmp_name, str(path))
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, data: Any, *, private: bool = False) -> None:
    """Atomically write formatted UTF-8 JSON to disk."""
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(path, text, newline="\n", private=private)


def read_json(path: Path, default: Any = None) -> Any:
    """Read UTF-8 (with optional BOM) JSON, returning default if missing or malformed."""
    if not path.is_file():
        return default
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError, ValueError):
        return default


def ensure_local_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Build a clean subprocess environment without stale PYTHONPATH and with merged NO_PROXY."""
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    items: List[str] = []
    for key in ("NO_PROXY", "no_proxy"):
        raw = env.get(key) or ""
        for entry in raw.split(","):
            s = entry.strip()
            if s and s not in items:
                items.append(s)
    for host in ("127.0.0.1", "localhost", "::1", DOCKER_BRIDGE_GATEWAY):
        if host not in items:
            items.append(host)
    merged = ",".join(items)
    env["NO_PROXY"] = merged
    env["no_proxy"] = merged
    if extra:
        env.update(extra)
    return env


def run_cmd(
    cmd: Sequence[str],
    *,
    cwd: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
    timeout: Optional[float] = 60.0,
    capture: bool = True,
) -> subprocess.CompletedProcess:
    """Run an external command safely without invoking a shell."""
    kwargs: Dict[str, Any] = {
        "cwd": str(cwd) if cwd else None,
        "env": env if env is not None else ensure_local_env(),
        "timeout": timeout,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if capture:
        kwargs["stdout"] = subprocess.PIPE
        kwargs["stderr"] = subprocess.PIPE
    return subprocess.run(list(cmd), **kwargs)


def is_port_open(host: str, port: int, timeout: float = 0.6) -> bool:
    """Check if a TCP port accepts connections."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _is_loopback_host(host: str) -> bool:
    h = host.strip().lower().strip("[]")
    if h in ("127.0.0.1", "localhost", "::1", DOCKER_BRIDGE_GATEWAY):
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _is_link_local_or_loopback(host: str) -> bool:
    h = host.strip().lower().strip("[]")
    if h in ("localhost",):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_loopback or ip.is_link_local
    except ValueError:
        return False


def validate_http_url(url: str, *, allow_private_http: bool = False) -> Tuple[str, str]:
    """Validate URL scheme (https, or http strictly for loopback/allowed private). Returns (scheme, host)."""
    sp = urllib.parse.urlsplit(url)
    scheme = (sp.scheme or "").lower()
    host = (sp.hostname or "").lower()
    if not host:
        raise ValueError(f"无效 URL (缺少主机名): {redact_url(url)}")
    if scheme == "https":
        return scheme, host
    if scheme == "http" and (_is_loopback_host(host) or allow_private_http):
        return scheme, host
    raise ValueError(f"拒绝不安全的 URL 协议或主机: {redact_url(url)}")


def _build_ssl_context() -> ssl.SSLContext:
    """Build TLS 1.2+ SSLContext resilient to Windows Conda ASN1 cert-store errors."""
    cert_file = os.environ.get("SSL_CERT_FILE")
    if cert_file and Path(cert_file).is_file():
        try:
            ctx = ssl.create_default_context(cafile=cert_file)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            return ctx
        except ssl.SSLError:
            pass

    try:
        ctx = ssl.create_default_context()
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        return ctx
    except ssl.SSLError:
        # Fallback for Windows Conda Python 3.9 ASN1_NOT_ENOUGH_DATA cert-store bug
        try:
            import certifi  # type: ignore

            ctx = ssl.create_default_context(cafile=certifi.where())
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            return ctx
        except Exception as exc:
            raise ssl.SSLError(
                f"无法加载可信 CA 证书库（可设置 SSL_CERT_FILE 或安装 certifi）: {exc}"
            ) from exc


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block HTTPS->HTTP downgrades, external->loopback SSRF, and cross-origin Bearer leaks."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        old_sp = urllib.parse.urlsplit(req.full_url)
        new_sp = urllib.parse.urlsplit(newurl)
        old_scheme = old_sp.scheme.lower()
        new_scheme = new_sp.scheme.lower()
        old_host = (old_sp.hostname or "").lower()
        new_host = (new_sp.hostname or "").lower()

        if new_scheme not in ("https", "http"):
            raise urllib.error.HTTPError(newurl, code, "Blocked unsafe redirect scheme", headers, fp)
        if old_scheme == "https" and new_scheme != "https":
            raise urllib.error.HTTPError(newurl, code, "Blocked HTTPS->HTTP downgrade", headers, fp)
        if not _is_loopback_host(old_host) and _is_link_local_or_loopback(new_host):
            raise urllib.error.HTTPError(newurl, code, "Blocked redirect to loopback/link-local", headers, fp)

        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None and (old_host != new_host or old_scheme != new_scheme):
            for hdr_name in list(new_req.headers.keys()):
                if hdr_name.lower() == "authorization":
                    new_req.remove_header(hdr_name)
            for hdr_name in list(new_req.unredirected_hdrs.keys()):
                if hdr_name.lower() == "authorization":
                    new_req.remove_header(hdr_name)
        return new_req


def _build_opener(url: str) -> urllib.request.OpenerDirector:
    scheme, host = validate_http_url(url)
    handlers: List[Any] = [_SafeRedirectHandler()]
    if _is_loopback_host(host):
        handlers.append(urllib.request.ProxyHandler({}))
    if scheme == "https":
        handlers.append(urllib.request.HTTPSHandler(context=_build_ssl_context()))
    return urllib.request.build_opener(*handlers)


def http_request(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    body: Optional[bytes] = None,
    timeout: float = 8.0,
    max_bytes: int = _MAX_HTTP_RESPONSE_BYTES,
) -> Tuple[int, bytes, Dict[str, str]]:
    """Perform an HTTP request and return (status_code, body_bytes, headers)."""
    req_headers = {"User-Agent": "dafeiyu-starter-kit/1.0"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    opener = _build_opener(url)
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", resp.getcode())
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise IOError(f"HTTP 响应超过大小上限 ({max_bytes} bytes)")
            return int(status), data, resp_headers
    except urllib.error.HTTPError as exc:
        try:
            resp_headers = {
                k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])
            }
            try:
                err_body = exc.read(min(max_bytes, 1024 * 1024))
            except Exception:
                err_body = b""
            return int(exc.code), err_body, resp_headers
        finally:
            try:
                exc.close()
            except Exception:
                pass


def http_get_json(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 8.0,
) -> Tuple[int, Any]:
    """GET a URL and decode JSON if possible."""
    status, data, _ = http_request(url, method="GET", headers=headers, timeout=timeout)
    if not data:
        return status, None
    try:
        return status, json.loads(data.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return status, data.decode("utf-8", errors="replace")


def http_post_json(
    url: str,
    payload: Dict[str, Any],
    *,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 15.0,
) -> Tuple[int, Any]:
    """POST JSON payload and decode JSON response if possible."""
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    raw = json.dumps(payload).encode("utf-8")
    status, data, _ = http_request(
        url, method="POST", headers=req_headers, body=raw, timeout=timeout
    )
    if not data:
        return status, None
    try:
        return status, json.loads(data.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return status, data.decode("utf-8", errors="replace")


def http_probe(url: str, timeout: float = 4.0) -> Tuple[bool, int]:
    """Check if an HTTP endpoint responds (any HTTP status < 500)."""
    try:
        status, _, _ = http_request(url, method="GET", timeout=timeout)
        return (status < 500), status
    except Exception:
        return False, 0


def sha256_file(path: Path) -> str:
    """Compute hex SHA-256 digest of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 512)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def sha512_file(path: Path) -> str:
    """Compute hex SHA-512 digest of a file."""
    h = hashlib.sha512()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 512)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def download_file(
    url: str,
    dest: Path,
    *,
    fallback_urls: Optional[Sequence[str]] = None,
    resume: bool = True,
    timeout: float = 60.0,
    min_bytes: int = 1,
    expected_sha256: Optional[str] = None,
    expected_sha512: Optional[str] = None,
    progress: bool = True,
) -> Path:
    """Download a file with .part resume, Content-Length check, optional SHA-256/512, and safe mirror fallback."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size >= min_bytes:
        sha256_ok = not expected_sha256 or sha256_file(dest).lower() == expected_sha256.lower()
        sha512_ok = not expected_sha512 or sha512_file(dest).lower() == expected_sha512.lower()
        if sha256_ok and sha512_ok:
            return dest

    candidates = [url] + list(fallback_urls or [])
    part_path = dest.with_name(dest.name + ".part")
    last_error: Optional[Exception] = None

    for idx, candidate in enumerate(candidates):
        if idx > 0 and part_path.is_file():
            # Never mix partial bytes from a previous mirror with a different mirror
            try:
                part_path.unlink()
            except OSError:
                pass

        max_attempts = 2 if len(candidates) > 1 else 4
        for attempt in range(max_attempts):
            try:
                validate_http_url(candidate)
                existing_size = (
                    part_path.stat().st_size if (resume and part_path.is_file()) else 0
                )
                headers = {"User-Agent": "dafeiyu-starter-kit/1.0"}
                if existing_size > 0:
                    headers["Range"] = f"bytes={existing_size}-"

                req = urllib.request.Request(candidate, headers=headers, method="GET")
                opener = _build_opener(candidate)
                try:
                    resp = opener.open(req, timeout=timeout)
                except urllib.error.HTTPError as he:
                    code = int(he.code)
                    try:
                        he.close()
                    except Exception:
                        pass
                    if code == 416 and existing_size > 0 and attempt == 0:
                        # Range not satisfiable -> reset partial file and retry from byte 0
                        try:
                            part_path.unlink()
                        except OSError:
                            pass
                        continue
                    raise

                with resp:
                    status = getattr(resp, "status", resp.getcode())
                    if status == 206 and existing_size > 0:
                        mode = "ab"
                        downloaded = existing_size
                        content_range = resp.headers.get("Content-Range", "")
                        expected_total = 0
                        if "/" in content_range:
                            tail = content_range.rsplit("/", 1)[-1].strip()
                            if tail.isdigit():
                                expected_total = int(tail)
                    else:
                        mode = "wb"
                        downloaded = 0
                        cl = (resp.headers.get("Content-Length") or "").strip()
                        expected_total = int(cl) if cl.isdigit() else 0

                    last_pct = -1
                    with open(part_path, mode) as out:
                        while True:
                            chunk = resp.read(1024 * 256)
                            if not chunk:
                                break
                            out.write(chunk)
                            downloaded += len(chunk)
                            if progress and expected_total > 0:
                                pct = int(downloaded * 100 / expected_total)
                                if pct >= last_pct + 5 or pct == 100:
                                    last_pct = pct
                                    mb_done = downloaded / (1024 * 1024)
                                    mb_tot = expected_total / (1024 * 1024)
                                    sys.stdout.write(
                                        f"\r    下载 {dest.name}: {pct:3d}% ({mb_done:.1f}/{mb_tot:.1f} MB)"
                                    )
                                    sys.stdout.flush()
                    if progress and expected_total > 0:
                        sys.stdout.write("\n")
                        sys.stdout.flush()

                final_size = part_path.stat().st_size
                if expected_total > 0 and final_size != expected_total:
                    raise IOError(
                        f"下载不完整 ({final_size} != 预期 {expected_total} bytes)"
                    )
                if final_size < min_bytes:
                    raise IOError(
                        f"下载文件过小 ({final_size} bytes < {min_bytes} bytes)"
                    )
                if expected_sha256:
                    actual_hash = sha256_file(part_path)
                    if actual_hash.lower() != expected_sha256.lower():
                        try:
                            part_path.unlink()
                        except OSError:
                            pass
                        raise IOError(
                            f"SHA-256 校验失败: 实际 {actual_hash[:16]}... != 预期 {expected_sha256[:16]}..."
                        )
                if expected_sha512:
                    actual_hash512 = sha512_file(part_path)
                    if actual_hash512.lower() != expected_sha512.lower():
                        try:
                            part_path.unlink()
                        except OSError:
                            pass
                        raise IOError(
                            f"SHA-512 校验失败: 实际 {actual_hash512[:16]}... != 预期 {expected_sha512[:16]}..."
                        )
                os.replace(str(part_path), str(dest))
                return dest
            except Exception as exc:
                last_error = exc
                if progress:
                    sys.stdout.write("\n")
                    sys.stdout.flush()
                warn(f"下载失败 ({redact_url(candidate)}): {exc}")
                is_perm_http = isinstance(exc, urllib.error.HTTPError) and int(exc.code) in (
                    400,
                    401,
                    403,
                    404,
                    410,
                )
                msg_s = str(exc)
                is_hash_or_trunc = (
                    "SHA-256" in msg_s
                    or "SHA-512" in msg_s
                    or "下载文件过小" in msg_s
                    or ("下载不完整" in msg_s and bool(fallback_urls))
                )
                if attempt < max_attempts - 1 and not is_perm_http and not is_hash_or_trunc:
                    delay = 1.5 * (attempt + 1)
                    info(f"网络波动，{delay:.1f} 秒后自动重试 ({attempt + 2}/{max_attempts})...")
                    time.sleep(delay)
                    continue
                break

    raise RuntimeError(f"所有下载地址均失败: {dest.name} ({last_error})")


def find_executable(names: Iterable[str]) -> Optional[str]:
    """Return the first executable found in PATH."""
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def _supports_color() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if not sys.stdout.isatty():
        return False
    if is_windows():
        return bool(
            os.environ.get("WT_SESSION")
            or os.environ.get("ANSICON")
            or os.environ.get("TERM_PROGRAM")
        )
    return True


def _c(code: str, text: str) -> str:
    if not _supports_color():
        return text
    return f"\033[{code}m{text}\033[0m"


def section(title: str) -> None:
    line = "=" * 62
    print(f"\n{_c('36;1', line)}")
    print(_c("36;1", f"  {title}"))
    print(_c("36;1", line))


def info(msg: str) -> None:
    print(f"{_c('34', '[INFO]')} {msg}")


def ok(msg: str) -> None:
    print(f"{_c('32', '[ OK ]')} {msg}")


def warn(msg: str) -> None:
    print(f"{_c('33', '[WARN]')} {msg}")


def err(msg: str) -> None:
    print(f"{_c('31', '[FAIL]')} {msg}")
