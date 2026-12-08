"""Local Web Control Center (HTTP + SSE backend) for Dafeiyu Starter Kit.

Zero external dependencies (Python 3.9+ stdlib only). Binds strictly to
127.0.0.1 by default, protects mutating routes with a per-session CSRF token
and loopback Origin/Host checks, and orchestrates the real dafeiyu_kit modules.
"""

from __future__ import annotations

import contextlib
import io
import json
import mimetypes
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import __version__
from .constants import (
    BREEZE_MODELS,
    DEEPSEEK_DEFAULT_API_BASE,
    DEEPSEEK_DEFAULT_MODEL,
    DEFAULT_PORTS,
    EMBED_GGUF_MODELS,
    EMBEDDING_BACKENDS,
    HF_CHINA_MIRROR_HOST,
    HF_OFFICIAL_HOST,
    LLBOT_AUTH_URL,
    NVIDIA_API_BASE,
    NVIDIA_CHAT_MODEL,
    NVIDIA_VISION_MODEL,
    PYPI_CHINA_MIRROR_INDEX,
    PYPI_OFFICIAL_INDEX,
)
from .detect import detect_environment
from .doctor import run_doctor
from .installers import (
    clone_breeze_voice,
    install_astrbot,
    install_breeze,
    install_comfyui,
    install_llbot,
    install_napcat,
    install_ollama,
)
from .models import EnvReport, UserProfile
from .profile import (
    PROFILE_FILENAME,
    build_default_profile,
    load_profile,
    resolve_effective_runtime_dir,
    save_last_runtime_dir,
    save_profile,
    validate_profile,
)
from .supervisor import (
    START_ORDER,
    check_service_health,
    get_status,
    start_services,
    stop_services,
)
from .utils import (
    atomic_write_json,
    atomic_write_text,
    ensure_private_dir,
    is_ascii_no_spaces,
    mask_secret,
    read_json,
    repo_root,
)
from .wiring import astrbot_data_dir, sync_persona_to_db, wire_all

DEFAULT_WEB_HOST = "127.0.0.1"
DEFAULT_WEB_PORT = 18520

SECRET_PROFILE_FIELDS: Tuple[str, ...] = (
    "nvidia_api_key",
    "deepseek_api_key",
    "llbot_auth_token",
    "ws_reverse_token",
    "llbot_webui_token",
    "napcat_webui_token",
    "astrbot_initial_password",
)

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
SAFE_NAME_RE = re.compile(r"^[^/\\:\*\?\"<>\|]+$")


def webui_static_dir() -> Path:
    """Locate the bundled static web frontend assets."""
    pkg_dir = Path(__file__).resolve().parent
    candidates = [
        pkg_dir.parent / "webui",
        repo_root() / "starter" / "webui",
    ]
    for cand in candidates:
        if (cand / "index.html").is_file():
            return cand
    return candidates[0]


def _strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text)


def _classify_log_level(line: str) -> str:
    low = line.strip()
    if low.startswith("[FAIL]") or "失败" in low or "异常" in low or "Error" in low:
        return "error"
    if low.startswith("[WARN]") or "警告" in low:
        return "warn"
    if low.startswith("[ OK ]") or "完成" in low or "成功" in low:
        return "ok"
    if low.startswith("==="):
        return "section"
    return "info"


class _LineStreamWriter(io.TextIOBase):
    """Capture stdout/stderr from dafeiyu_kit functions and push line events live."""

    def __init__(self, emit_cb: Callable[[str], None]) -> None:
        super().__init__()
        self._emit_cb = emit_cb
        self._buf = ""
        self._last_prog_ts = 0.0

    def write(self, s: str) -> int:
        if not s:
            return 0
        cleaned = s.replace("\r\n", "\n").replace("\r", "\n")
        self._buf += cleaned
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            line = _strip_ansi(line).rstrip()
            if not line:
                continue
            # Throttle noisy carriage-return download progress ticks while always keeping 100%
            if "下载 " in line and "%" in line and "100%" not in line:
                now = time.monotonic()
                if now - self._last_prog_ts < 0.6:
                    continue
                self._last_prog_ts = now
            self._emit_cb(line)
        return len(s)

    def flush(self) -> None:
        if self._buf.strip():
            self._emit_cb(_strip_ansi(self._buf).strip())
        self._buf = ""


@dataclass
class JobRecord:
    job_id: str
    kind: str
    title: str
    status: str = "running"  # running | succeeded | failed
    created_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    progress: int = 0
    step_label: str = "准备中..."
    lines: List[Dict[str, Any]] = field(default_factory=list)
    result: Dict[str, Any] = field(default_factory=dict)
    error: str = ""
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    _subscribers: List[queue.Queue] = field(default_factory=list, repr=False)

    def emit(self, text: str, level: Optional[str] = None) -> None:
        entry = {
            "ts": time.strftime("%H:%M:%S"),
            "level": level or _classify_log_level(text),
            "text": text,
        }
        with self._lock:
            self.lines.append(entry)
            if len(self.lines) > 1500:
                self.lines = self.lines[-1200:]
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(("log", entry))
            except queue.Full:
                pass

    def set_step(self, label: str, progress: int) -> None:
        payload = {"step_label": label, "progress": max(0, min(100, int(progress)))}
        with self._lock:
            self.step_label = payload["step_label"]
            self.progress = payload["progress"]
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(("step", payload))
            except queue.Full:
                pass

    def finish(self, *, ok: bool, result: Optional[Dict[str, Any]] = None, error: str = "") -> None:
        with self._lock:
            self.status = "succeeded" if ok else "failed"
            self.finished_at = time.time()
            self.progress = 100 if ok else max(self.progress, 95)
            self.step_label = "已完成" if ok else "执行失败"
            self.result = result or {}
            self.error = error
            payload = self.to_dict(include_lines=False)
            subs = list(self._subscribers)
        for q in subs:
            while True:
                try:
                    q.put_nowait(("done", payload))
                    break
                except queue.Full:
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        break

    def subscribe(self) -> Tuple[List[Dict[str, Any]], str, queue.Queue]:
        q: queue.Queue = queue.Queue(maxsize=2000)
        with self._lock:
            snapshot = list(self.lines)
            status = self.status
            if status == "running":
                self._subscribers.append(q)
        return snapshot, status, q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def to_dict(self, *, include_lines: bool = True) -> Dict[str, Any]:
        with self._lock:
            data: Dict[str, Any] = {
                "job_id": self.job_id,
                "kind": self.kind,
                "title": self.title,
                "status": self.status,
                "created_at": self.created_at,
                "finished_at": self.finished_at,
                "progress": self.progress,
                "step_label": self.step_label,
                "result": self.result,
                "error": self.error,
                "line_count": len(self.lines),
            }
            if include_lines:
                data["lines"] = list(self.lines)
            return data


class JobManager:
    """In-memory background task coordinator with live SSE log streaming."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: Dict[str, JobRecord] = {}
        self._order: List[str] = []
        self._active_lock = threading.Lock()
        self._active_job_id: Optional[str] = None

    def get(self, job_id: str) -> Optional[JobRecord]:
        with self._lock:
            return self._jobs.get(job_id)

    def list_recent(self, limit: int = 12) -> List[Dict[str, Any]]:
        with self._lock:
            ids = list(reversed(self._order[-limit:]))
            return [self._jobs[jid].to_dict(include_lines=False) for jid in ids if jid in self._jobs]

    def has_running(self) -> Optional[str]:
        with self._active_lock:
            if self._active_job_id:
                j = self.get(self._active_job_id)
                if j and j.status == "running":
                    return j.job_id
                self._active_job_id = None
            return None

    def start_job(
        self,
        kind: str,
        title: str,
        worker: Callable[[JobRecord], Tuple[bool, Dict[str, Any], str]],
        *,
        exclusive: bool = True,
    ) -> Tuple[Optional[JobRecord], Optional[str]]:
        if exclusive:
            running = self.has_running()
            if running:
                return None, f"当前已有后台任务正在运行 ({running})，请等待其完成后再操作。"

        jid = f"{kind}_{int(time.time())}_{secrets.token_urlsafe(5)}"
        job = JobRecord(job_id=jid, kind=kind, title=title)
        with self._lock:
            self._jobs[jid] = job
            self._order.append(jid)
            if len(self._order) > 40:
                old = self._order.pop(0)
                self._jobs.pop(old, None)
        if exclusive:
            with self._active_lock:
                self._active_job_id = jid

        def _runner() -> None:
            writer = _LineStreamWriter(job.emit)
            ok_flag = False
            res: Dict[str, Any] = {}
            err_msg = ""
            try:
                with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                    ok_flag, res, err_msg = worker(job)
                writer.flush()
            except Exception as exc:
                writer.flush()
                err_msg = str(exc)
                job.emit(f"[FAIL] 任务运行异常: {exc}", level="error")
                ok_flag = False
            finally:
                job.finish(ok=ok_flag, result=res, error=err_msg)
                if exclusive:
                    with self._active_lock:
                        if self._active_job_id == jid:
                            self._active_job_id = None

        t = threading.Thread(target=_runner, name=f"dafeiyu-job-{jid}", daemon=True)
        t.start()
        return job, None


def serialize_profile_masked(profile: UserProfile) -> Dict[str, Any]:
    """Return profile dict with every secret field replaced by masked preview + boolean flag."""
    raw = profile.to_dict()
    secrets_meta: Dict[str, Dict[str, Any]] = {}
    for field_name in SECRET_PROFILE_FIELDS:
        val = str(raw.get(field_name) or "")
        raw[field_name] = ""
        secrets_meta[field_name] = {
            "is_set": bool(val.strip()),
            "masked": mask_secret(val) if val.strip() else "",
            "length": len(val.strip()),
        }
    raw["_secrets"] = secrets_meta
    raw["_validation_errors"] = validate_profile(profile)
    return raw


def apply_profile_patch(base: UserProfile, patch: Dict[str, Any]) -> UserProfile:
    """Merge user-submitted JSON fields into a UserProfile, preserving untouched secrets."""
    merged = base.to_dict()

    comp_patch = patch.get("components")
    if isinstance(comp_patch, dict):
        comp = dict(merged.get("components") or {})
        for k in ("astrbot", "llbot", "napcat", "nvidia_api", "deepseek_api", "breeze", "comfyui", "ollama"):
            if k in comp_patch:
                comp[k] = bool(comp_patch[k])
        merged["components"] = comp

    for key, val in patch.items():
        if key in ("components", "_secrets", "_validation_errors", "schema_version"):
            continue
        if key in SECRET_PROFILE_FIELDS:
            # Empty string means "keep existing secret"; explicit clear uses clear_secrets list
            if isinstance(val, str) and val.strip():
                merged[key] = val.strip()
            continue
        if key in merged:
            merged[key] = val

    clear_list = patch.get("clear_secrets")
    if isinstance(clear_list, list):
        for sf in clear_list:
            if sf in SECRET_PROFILE_FIELDS:
                merged[sf] = ""

    updated = UserProfile.from_dict(merged)

    # Keep QQ backend flags synchronized
    if updated.qq_backend == "llbot":
        updated.components.llbot = True
        updated.components.napcat = False
    elif updated.qq_backend == "napcat":
        updated.components.napcat = True
        updated.components.llbot = False

    # Keep mirrors synced with toggle
    if "use_china_mirror" in patch:
        if updated.use_china_mirror:
            if not patch.get("hf_host"):
                updated.hf_host = HF_CHINA_MIRROR_HOST
            if not patch.get("pypi_index_url"):
                updated.pypi_index_url = PYPI_CHINA_MIRROR_INDEX
        else:
            if not patch.get("hf_host"):
                updated.hf_host = HF_OFFICIAL_HOST
            if not patch.get("pypi_index_url"):
                updated.pypi_index_url = PYPI_OFFICIAL_INDEX

    # Auto-rebind default subpaths when runtime_dir changed and subpaths still point to old dir
    old_rt = Path(base.runtime_dir).resolve() if base.runtime_dir else None
    new_rt = Path(updated.runtime_dir).expanduser().resolve() if updated.runtime_dir else None
    if new_rt:
        updated.runtime_dir = str(new_rt)
        if old_rt and new_rt != old_rt:
            for attr, sub in (
                ("astrbot_dir", "astrbot"),
                ("llbot_dir", "llbot"),
                ("napcat_dir", "napcat"),
                ("breeze_dir", "breeze"),
                ("comfyui_dir", "comfyui"),
                ("comfyui_shared_models_dir", "shared-models"),
                ("embedding_dir", "embedding"),
            ):
                cur = str(getattr(updated, attr) or "")
                if not cur or cur.startswith(str(old_rt)):
                    setattr(updated, attr, str(new_rt / sub))

    # Sync primary_llm if only one LLM provider is enabled
    if updated.components.deepseek_api and not updated.components.nvidia_api:
        updated.primary_llm = "deepseek"
    elif updated.components.nvidia_api and not updated.components.deepseek_api:
        updated.primary_llm = "nvidia"

    return updated


class WebAppState:
    """Shared state for the local Web Control Center."""

    def __init__(self, runtime_dir: Optional[str] = None) -> None:
        self.repo_dir = repo_root().resolve()
        self.runtime_dir: Path = resolve_effective_runtime_dir(runtime_dir)
        self.csrf_token: str = secrets.token_urlsafe(24)
        self.jobs = JobManager()
        self._env_lock = threading.Lock()
        self._cached_env: Optional[EnvReport] = None
        self._cached_env_ts: float = 0.0

    def get_env(self, *, force: bool = False, skip_network: bool = True) -> EnvReport:
        with self._env_lock:
            if (
                not force
                and self._cached_env is not None
                and (time.time() - self._cached_env_ts) < 300
                and str(Path(self._cached_env.target_dir).resolve()) == str(self.runtime_dir.resolve())
            ):
                return self._cached_env
            env = detect_environment(self.runtime_dir, skip_network=skip_network)
            self._cached_env = env
            self._cached_env_ts = time.time()
            return env

    def get_or_build_profile(self, *, runtime_dir_override: Optional[str] = None) -> Tuple[UserProfile, bool]:
        rt = Path(runtime_dir_override).expanduser().resolve() if runtime_dir_override else self.runtime_dir
        loaded = load_profile(rt)
        if loaded is not None:
            return loaded, True
        env = self.get_env(skip_network=True)
        return build_default_profile(env, runtime_dir=rt), False

    def list_personas(self) -> List[Dict[str, Any]]:
        personas_dir = self.repo_dir / "config" / "personas"
        if not personas_dir.is_dir():
            return []
        out: List[Dict[str, Any]] = []
        for sp in sorted(personas_dir.glob("*.system_prompt.md")):
            name = sp.name[: -len(".system_prompt.md")]
            prompt_text = sp.read_text(encoding="utf-8", errors="replace")
            meta_file = personas_dir / f"{name}.meta.json"
            dialogs_file = personas_dir / f"{name}.begin_dialogs.json"
            meta = read_json(meta_file, default={}) if meta_file.is_file() else {}
            dialogs = read_json(dialogs_file, default=[]) if dialogs_file.is_file() else []
            paragraphs = [p for p in re.split(r"\n\s*\n", prompt_text.strip()) if p.strip()]
            out.append(
                {
                    "id": name,
                    "system_prompt": prompt_text,
                    "char_count": len(prompt_text),
                    "paragraph_count": len(paragraphs),
                    "meta": meta if isinstance(meta, dict) else {},
                    "begin_dialogs": dialogs if isinstance(dialogs, list) else [],
                    "files": {
                        "prompt": str(sp.relative_to(self.repo_dir)).replace("\\", "/"),
                        "meta": str(meta_file.relative_to(self.repo_dir)).replace("\\", "/") if meta_file.is_file() else "",
                        "dialogs": str(dialogs_file.relative_to(self.repo_dir)).replace("\\", "/") if dialogs_file.is_file() else "",
                    },
                }
            )
        return out

    def save_persona(
        self,
        name: str,
        *,
        system_prompt: str,
        begin_dialogs: Optional[List[Any]] = None,
    ) -> Tuple[bool, str]:
        if not name or not SAFE_NAME_RE.match(name) or ".." in name:
            return False, "人设名称非法"
        personas_dir = (self.repo_dir / "config" / "personas").resolve()
        sp = (personas_dir / f"{name}.system_prompt.md").resolve()
        if sp.parent != personas_dir:
            return False, "路径越界"
        if not sp.is_file():
            return False, f"人设 '{name}' 不存在"
        atomic_write_text(sp, system_prompt.rstrip() + "\n", newline="\n")
        if begin_dialogs is not None:
            df = (personas_dir / f"{name}.begin_dialogs.json").resolve()
            if df.parent == personas_dir:
                atomic_write_json(df, begin_dialogs)
        return True, f"已保存人设 '{name}'（{len(system_prompt)} 字）"

    def read_live_stats(self, profile: UserProfile, *, initialized: bool = True) -> Dict[str, Any]:
        """Compute live counts strictly from the configured runtime_dir (all zeros before init or on fresh install)."""
        import datetime
        import sqlite3

        data_dir = astrbot_data_dir(profile)
        owner_qq = (profile.owner_qq or "").strip()

        owner_msgs = 0
        guest_msgs = 0
        bot_replies = 0
        expr_patterns = 0
        jargon_entries = 0
        episodic_docs = 0
        memory_atoms = 0
        graph_nodes = 0
        graph_edges = 0
        node_types: Dict[str, int] = {}
        total_llm_calls = 0
        tok_input = 0
        tok_cached = 0
        tok_output = 0
        by_model: List[Dict[str, Any]] = []
        tts_total = 0
        img_total = 0
        day_buckets: Dict[str, Dict[str, Any]] = {}

        if not initialized:
            return {
                "source": "live",
                "initialized": False,
                "runtime_dir": str(profile.runtime_dir),
                "summary": {
                    "note": "尚未初始化运行目录，全部指标为初始值 0。",
                    "messages": {"owner_to_bot": 0, "guests_to_bot": 0, "bot_replies": 0},
                    "memory": {"episodic_documents": 0, "memory_atoms": 0, "graph_nodes": 0, "graph_edges": 0, "node_types": {}},
                    "learning": {"expression_patterns": 0, "jargon_entries": 0},
                    "tokens": {"total_llm_calls": 0, "input": 0, "cached_input": 0, "output": 0, "cache_hit_rate": 0.0},
                    "by_model": [],
                    "media": {"images_generated_total": 0, "tts_wav_total": 0},
                    "qzone_posts_recent": [],
                },
                "timeline": [],
                "gallery": [],
            }

        def _day(ts: Any) -> str:
            try:
                return datetime.datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d")
            except Exception:
                return str(ts)[:10] if ts else ""

        def _bucket(d: str) -> Dict[str, Any]:
            return day_buckets.setdefault(
                d,
                {
                    "date": d,
                    "owner_msgs": 0,
                    "guest_msgs": 0,
                    "bot_msgs": 0,
                    "memories_written": 0,
                    "llm_calls": 0,
                    "tokens_input": 0,
                    "tokens_cached": 0,
                    "tokens_output": 0,
                    "images_generated": 0,
                    "tts_voices": 0,
                    "moods": {},
                },
            )

        def _open_ro(db_path: Path):
            return sqlite3.connect(f"file:{str(db_path).replace(os.sep, '/')}?mode=ro", uri=True, timeout=2.0)

        # 1. Self-learning messages DB (optional plugin)
        sl_db = data_dir / "plugin_data" / "astrbot_plugin_self_learning" / "messages.db"
        if sl_db.is_file():
            try:
                con = _open_ro(sl_db)
                cur = con.cursor()
                for ts, sid in cur.execute("SELECT timestamp, sender_id FROM raw_messages"):
                    d = _day(ts)
                    if owner_qq and str(sid) == owner_qq:
                        owner_msgs += 1
                        if d:
                            _bucket(d)["owner_msgs"] += 1
                    else:
                        guest_msgs += 1
                        if d:
                            _bucket(d)["guest_msgs"] += 1
                for (ts,) in cur.execute("SELECT timestamp FROM bot_messages"):
                    bot_replies += 1
                    d = _day(ts)
                    if d:
                        _bucket(d)["bot_msgs"] += 1
                try:
                    for ts, mt in cur.execute("SELECT timestamp, mood_type FROM bot_mood"):
                        d = _day(ts)
                        if d and mt:
                            m = _bucket(d)["moods"]
                            m[str(mt)] = m.get(str(mt), 0) + 1
                except sqlite3.Error:
                    pass
                try:
                    expr_patterns = int(cur.execute("SELECT COUNT(*) FROM expression_patterns").fetchone()[0] or 0)
                    jargon_entries = int(cur.execute("SELECT COUNT(*) FROM jargon").fetchone()[0] or 0)
                except sqlite3.Error:
                    pass
                con.close()
            except Exception:
                pass

        # 2. LivingMemory DB
        lm_db = data_dir / "plugin_data" / "astrbot_plugin_livingmemory" / "livingmemory.db"
        if lm_db.is_file():
            try:
                con = _open_ro(lm_db)
                cur = con.cursor()
                for (ca,) in cur.execute("SELECT created_at FROM documents"):
                    episodic_docs += 1
                    d = str(ca or "")[:10]
                    if len(d) == 10:
                        _bucket(d)["memories_written"] += 1
                try:
                    memory_atoms = int(cur.execute("SELECT COUNT(*) FROM memory_atoms").fetchone()[0] or 0)
                    graph_nodes = int(cur.execute("SELECT COUNT(*) FROM graph_nodes").fetchone()[0] or 0)
                    graph_edges = int(cur.execute("SELECT COUNT(*) FROM graph_edges").fetchone()[0] or 0)
                    node_types = {
                        str(k): int(v)
                        for k, v in cur.execute("SELECT node_type, COUNT(*) FROM graph_nodes GROUP BY 1")
                        if k is not None
                    }
                except sqlite3.Error:
                    pass
                con.close()
            except Exception:
                pass

        # 3. AstrBot data_v4.db token & model stats
        ab_db = data_dir / "data_v4.db"
        if ab_db.is_file():
            try:
                con = _open_ro(ab_db)
                cur = con.cursor()
                try:
                    for ts, ti, tc, to in cur.execute(
                        "SELECT start_time, token_input_other, token_input_cached, token_output FROM provider_stats"
                    ):
                        total_llm_calls += 1
                        ti_v, tc_v, to_v = int(ti or 0), int(tc or 0), int(to or 0)
                        tok_input += ti_v
                        tok_cached += tc_v
                        tok_output += to_v
                        d = _day(ts) if ts is not None else ""
                        if d:
                            b = _bucket(d)
                            b["llm_calls"] += 1
                            b["tokens_input"] += ti_v
                            b["tokens_cached"] += tc_v
                            b["tokens_output"] += to_v
                    for r in cur.execute(
                        "SELECT provider_model, COUNT(*), SUM(token_input_other), SUM(token_input_cached), SUM(token_output) "
                        "FROM provider_stats GROUP BY 1 ORDER BY 2 DESC"
                    ):
                        by_model.append(
                            {
                                "provider_model": str(r[0] or "unknown"),
                                "calls": int(r[1] or 0),
                                "input": int(r[2] or 0),
                                "cached": int(r[3] or 0),
                                "output": int(r[4] or 0),
                            }
                        )
                except sqlite3.Error:
                    pass
                con.close()
            except Exception:
                pass

        # 4. Local generated images & TTS files inside runtime_dir
        img_dirs = [
            Path(profile.comfyui_dir) / "output" if profile.comfyui_dir else None,
            Path(profile.astrbot_dir) / "workspace" / "outputs" / "images" if profile.astrbot_dir else None,
        ]
        for idir in img_dirs:
            if idir and idir.is_dir():
                try:
                    for p in idir.iterdir():
                        if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                            img_total += 1
                except OSError:
                    pass

        tts_dirs = [
            data_dir / "temp",
            Path(profile.breeze_dir) / "outputs" if profile.breeze_dir else None,
        ]
        for tdir in tts_dirs:
            if tdir and tdir.is_dir():
                try:
                    for p in tdir.iterdir():
                        if p.is_file() and p.suffix.lower() in (".wav", ".mp3", ".ogg"):
                            tts_total += 1
                except OSError:
                    pass

        cache_denom = tok_input + tok_cached
        cache_rate = round(tok_cached / cache_denom, 4) if cache_denom > 0 else 0.0
        timeline = [day_buckets[k] for k in sorted(day_buckets.keys())]

        return {
            "source": "live",
            "runtime_dir": str(profile.runtime_dir),
            "summary": {
                "note": "实时读取当前本机运行目录数据（全新配置初始值均为 0）。",
                "messages": {
                    "owner_to_bot": owner_msgs,
                    "guests_to_bot": guest_msgs,
                    "bot_replies": bot_replies,
                },
                "memory": {
                    "episodic_documents": episodic_docs,
                    "memory_atoms": memory_atoms,
                    "graph_nodes": graph_nodes,
                    "graph_edges": graph_edges,
                    "node_types": node_types,
                },
                "learning": {
                    "expression_patterns": expr_patterns,
                    "jargon_entries": jargon_entries,
                },
                "tokens": {
                    "total_llm_calls": total_llm_calls,
                    "input": tok_input,
                    "cached_input": tok_cached,
                    "output": tok_output,
                    "cache_hit_rate": cache_rate,
                },
                "by_model": by_model,
                "media": {
                    "images_generated_total": img_total,
                    "tts_wav_total": tts_total,
                },
                "qzone_posts_recent": [],
            },
            "timeline": timeline,
            "gallery": [],
        }

    def read_demo_stats(self) -> Dict[str, Any]:
        """Read the repository's public author reference archive (demo-only, opt-in)."""
        summary_file = self.repo_dir / "stats" / "summary.json"
        timeline_file = self.repo_dir / "stats" / "daily_timeline.json"
        media_dir = self.repo_dir / "media"
        gallery: List[Dict[str, str]] = []
        if media_dir.is_dir():
            for img in sorted(media_dir.iterdir()):
                if img.is_file() and img.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                    gallery.append(
                        {
                            "name": img.name,
                            "url": "/media/" + urllib.parse.quote(img.name),
                            "size_kb": f"{img.stat().st_size / 1024:.0f} KB",
                        }
                    )
        return {
            "source": "demo",
            "summary": read_json(summary_file, default={}) if summary_file.is_file() else {},
            "timeline": read_json(timeline_file, default=[]) if timeline_file.is_file() else [],
            "gallery": gallery,
        }

    def list_log_files(self, profile: UserProfile) -> List[Dict[str, Any]]:
        logs_dir = Path(profile.runtime_dir).resolve() / "logs"
        if not logs_dir.is_dir():
            return []
        files: List[Dict[str, Any]] = []
        for p in sorted(logs_dir.glob("*.log"), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                st = p.stat()
                files.append(
                    {
                        "name": p.name,
                        "size_bytes": st.st_size,
                        "modified": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
                    }
                )
            except OSError:
                continue
        return files

    def read_log_tail(self, profile: UserProfile, filename: str, tail: int = 200) -> Tuple[bool, str, str]:
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            return False, "", "日志文件名非法"
        logs_dir = (Path(profile.runtime_dir).resolve() / "logs").resolve()
        target = (logs_dir / filename).resolve()
        if target.parent != logs_dir or not target.is_file():
            return False, "", f"日志文件不存在: {filename}"
        try:
            text = target.read_text(encoding="utf-8", errors="replace")
            lines = text.splitlines()
            return True, "\n".join(lines[-max(10, min(1000, tail)):]), ""
        except OSError as exc:
            return False, "", str(exc)

    def run_secret_scan(self, *, strict: bool = False, scope: str = "config") -> Dict[str, Any]:
        script = self.repo_dir / "skill" / "dafeiyu-life" / "scripts" / "check_no_secrets.py"
        target_dir = (self.repo_dir / "config") if scope == "config" else self.repo_dir
        if not script.is_file():
            return {"ok": False, "clean": False, "output": "未找到 check_no_secrets.py 脚本", "exit_code": 2}
        cmd = [sys.executable, str(script), str(target_dir)]
        if strict:
            cmd.append("--strict")
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                cwd=str(self.repo_dir),
            )
            out = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
            return {
                "ok": True,
                "clean": proc.returncode == 0,
                "exit_code": proc.returncode,
                "scope": scope,
                "strict": strict,
                "output": out.strip(),
            }
        except Exception as exc:
            return {"ok": False, "clean": False, "output": str(exc), "exit_code": 1}

    def service_links(self, profile: UserProfile) -> Dict[str, str]:
        links: Dict[str, str] = {
            "astrbot": f"http://127.0.0.1:{profile.astrbot_port}",
            "llbot": f"http://127.0.0.1:{profile.llbot_webui_port}",
            "napcat": f"http://127.0.0.1:{profile.napcat_webui_port}",
            "breeze": f"http://127.0.0.1:{profile.breeze_port}",
            "comfyui": f"http://127.0.0.1:{profile.comfyui_port}",
            "ollama": f"http://127.0.0.1:{profile.ollama_port}",
        }
        return links


def _is_loopback_host(value: str) -> bool:
    if not value:
        return True
    v = value.strip().lower()
    if v.startswith(("http://", "https://")):
        parsed = urllib.parse.urlparse(v)
        host = (parsed.hostname or "").lower()
    else:
        host = v.split(":", 1)[0].strip("[]").lower()
    return host in ("127.0.0.1", "localhost", "::1")


def _make_handler(state: WebAppState):
    static_root = webui_static_dir().resolve()
    media_root = (state.repo_dir / "media").resolve()

    class DafeiyuWebHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def handle(self) -> None:
            try:
                super().handle()
            except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError):
                pass

        def log_message(self, format: str, *args: Any) -> None:
            # Keep terminal clean unless debugging
            if os.environ.get("DAFEIYU_WEB_VERBOSE") == "1":
                super().log_message(format, *args)

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass

        def _send_bytes(self, data: bytes, content_type: str, status: int = 200, *, cache: str = "no-cache") -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", cache)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass

        def _check_security(self, *, require_csrf: bool) -> bool:
            host_hdr = self.headers.get("Host", "")
            origin_hdr = self.headers.get("Origin", "")
            if host_hdr and not _is_loopback_host(host_hdr):
                self._send_json({"ok": False, "error": "仅允许本机回环地址访问"}, status=403)
                return False
            if origin_hdr and not _is_loopback_host(origin_hdr):
                self._send_json({"ok": False, "error": "拒绝跨站请求 (Origin 非本机)"}, status=403)
                return False
            if require_csrf:
                tok = self.headers.get("X-Dafeiyu-Token", "")
                if not secrets.compare_digest(tok, state.csrf_token):
                    self._send_json({"ok": False, "error": "无效或缺少安全令牌 (X-Dafeiyu-Token)"}, status=403)
                    return False
            return True

        def _read_json_body(self) -> Optional[Dict[str, Any]]:
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                self._send_json({"ok": False, "error": "Content-Length 非法"}, status=400)
                return None
            if length > 2 * 1024 * 1024:
                self._send_json({"ok": False, "error": "请求体超过 2MB 限制"}, status=413)
                return None
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                self._send_json({"ok": False, "error": f"JSON 解析失败: {exc}"}, status=400)
                return None
            if not isinstance(parsed, dict):
                self._send_json({"ok": False, "error": "请求体必须为 JSON 对象"}, status=400)
                return None
            return parsed

        def _serve_static(self, rel_path: str) -> None:
            clean = rel_path.lstrip("/") or "index.html"
            if ".." in Path(clean).parts:
                self._send_json({"ok": False, "error": "禁止访问"}, status=403)
                return
            target = (static_root / clean).resolve()
            if not str(target).startswith(str(static_root)) or not target.is_file():
                self._send_json({"ok": False, "error": "资源不存在"}, status=404)
                return
            if clean == "index.html":
                html = target.read_text(encoding="utf-8")
                html = html.replace("__DAFEIYU_CSRF_TOKEN__", state.csrf_token)
                html = html.replace("__DAFEIYU_VERSION__", __version__)
                self._send_bytes(html.encode("utf-8"), "text/html; charset=utf-8", cache="no-store")
                return
            ctype, _ = mimetypes.guess_type(str(target))
            if not ctype:
                ctype = "application/octet-stream"
            elif ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
                ctype = f"{ctype}; charset=utf-8"
            self._send_bytes(target.read_bytes(), ctype)

        def _serve_media(self, rel_path: str) -> None:
            name = urllib.parse.unquote(rel_path.lstrip("/"))
            if not name or "/" in name or "\\" in name or ".." in name:
                self._send_json({"ok": False, "error": "禁止访问"}, status=403)
                return
            target = (media_root / name).resolve()
            if target.parent != media_root or not target.is_file():
                self._send_json({"ok": False, "error": "图片不存在"}, status=404)
                return
            ctype, _ = mimetypes.guess_type(str(target))
            self._send_bytes(target.read_bytes(), ctype or "application/octet-stream", cache="public, max-age=3600")

        def _stream_job_sse(self, job_id: str) -> None:
            job = state.jobs.get(job_id)
            if not job:
                self._send_json({"ok": False, "error": f"任务不存在: {job_id}"}, status=404)
                return
            self.close_connection = True
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()

            snapshot, status, q = job.subscribe()

            def _write_event(ev_type: str, data: Any) -> bool:
                try:
                    chunk = f"event: {ev_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    return True
                except OSError:
                    return False

            try:
                if not _write_event("step", {"step_label": job.step_label, "progress": job.progress}):
                    return
                for entry in snapshot:
                    if not _write_event("log", entry):
                        return
                if status != "running":
                    _write_event("done", job.to_dict(include_lines=False))
                    return
                while True:
                    try:
                        ev_type, payload = q.get(timeout=15.0)
                        if not _write_event(ev_type, payload):
                            break
                        if ev_type == "done":
                            break
                    except queue.Empty:
                        try:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                        except OSError:
                            break
                        if job.status != "running":
                            _write_event("done", job.to_dict(include_lines=False))
                            break
            finally:
                job.unsubscribe(q)

        # ---- GET routes ----
        def do_GET(self) -> None:
            if not self._check_security(require_csrf=False):
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/api/health":
                self._send_json({"ok": True, "version": __version__, "runtime_dir": str(state.runtime_dir)})
                return

            if path == "/api/overview":
                profile, initialized = state.get_or_build_profile()
                env = state.get_env(skip_network=True)
                services = [s.to_dict() for s in get_status(profile)]
                self._send_json(
                    {
                        "ok": True,
                        "version": __version__,
                        "repo_dir": str(state.repo_dir),
                        "runtime_dir": str(state.runtime_dir),
                        "initialized": initialized,
                        "profile": serialize_profile_masked(profile),
                        "env": env.to_dict(),
                        "services": services,
                        "service_links": state.service_links(profile),
                        "stats": state.read_live_stats(profile, initialized=initialized),
                        "demo_stats": state.read_demo_stats(),
                        "personas": [
                            {
                                "id": p["id"],
                                "char_count": p["char_count"],
                                "paragraph_count": p["paragraph_count"],
                                "meta": p["meta"],
                            }
                            for p in state.list_personas()
                        ],
                        "jobs": state.jobs.list_recent(8),
                        "constants": {
                            "default_ports": DEFAULT_PORTS,
                            "breeze_models": BREEZE_MODELS,
                            "embed_models": EMBED_GGUF_MODELS,
                            "embedding_backends": list(EMBEDDING_BACKENDS),
                            "llbot_auth_url": LLBOT_AUTH_URL,
                            "nvidia_api_base": NVIDIA_API_BASE,
                            "nvidia_chat_model": NVIDIA_CHAT_MODEL,
                            "nvidia_vision_model": NVIDIA_VISION_MODEL,
                            "deepseek_api_base": DEEPSEEK_DEFAULT_API_BASE,
                            "deepseek_model": DEEPSEEK_DEFAULT_MODEL,
                        },
                    }
                )
                return

            if path == "/api/profile":
                rt_override = (qs.get("runtime_dir") or [""])[0] or None
                profile, initialized = state.get_or_build_profile(runtime_dir_override=rt_override)
                self._send_json(
                    {
                        "ok": True,
                        "initialized": initialized,
                        "runtime_dir": profile.runtime_dir,
                        "profile": serialize_profile_masked(profile),
                    }
                )
                return

            if path == "/api/services":
                profile, initialized = state.get_or_build_profile()
                self._send_json(
                    {
                        "ok": True,
                        "initialized": initialized,
                        "order": list(START_ORDER),
                        "services": [s.to_dict() for s in get_status(profile)],
                        "links": state.service_links(profile),
                    }
                )
                return

            if path == "/api/logs":
                profile, _ = state.get_or_build_profile()
                fname = (qs.get("file") or [""])[0]
                if fname:
                    try:
                        tail = int((qs.get("tail") or ["200"])[0])
                    except ValueError:
                        tail = 200
                    ok_f, content, err_msg = state.read_log_tail(profile, fname, tail=tail)
                    self._send_json(
                        {"ok": ok_f, "file": fname, "content": content, "error": err_msg},
                        status=200 if ok_f else 404,
                    )
                else:
                    self._send_json(
                        {
                            "ok": True,
                            "logs_dir": str(Path(profile.runtime_dir).resolve() / "logs"),
                            "files": state.list_log_files(profile),
                            "jobs": state.jobs.list_recent(10),
                        }
                    )
                return

            if path.startswith("/api/jobs/"):
                rest = path[len("/api/jobs/"):]
                if rest.endswith("/stream"):
                    jid = rest[: -len("/stream")].strip("/")
                    self._stream_job_sse(jid)
                    return
                jid = rest.strip("/")
                job = state.jobs.get(jid)
                if not job:
                    self._send_json({"ok": False, "error": f"任务不存在: {jid}"}, status=404)
                    return
                self._send_json({"ok": True, "job": job.to_dict(include_lines=True)})
                return

            if path == "/api/personas":
                self._send_json({"ok": True, "personas": state.list_personas()})
                return

            if path == "/api/stats":
                profile, initialized = state.get_or_build_profile()
                mode = (qs.get("source") or ["live"])[0]
                if mode == "demo":
                    self._send_json({"ok": True, **state.read_demo_stats()})
                else:
                    self._send_json({"ok": True, **state.read_live_stats(profile, initialized=initialized)})
                return

            if path.startswith("/media/"):
                self._serve_media(path[len("/media/"):])
                return

            if path == "/" or path == "/index.html":
                self._serve_static("index.html")
                return

            if not path.startswith("/api/"):
                self._serve_static(path)
                return

            self._send_json({"ok": False, "error": f"未知接口: {path}"}, status=404)

        # ---- POST routes ----
        def do_POST(self) -> None:
            if not self._check_security(require_csrf=True):
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            body = self._read_json_body()
            if body is None:
                return

            if path == "/api/detect":
                skip_net = bool(body.get("skip_network", False))
                rt_str = str(body.get("runtime_dir") or "").strip()
                if rt_str:
                    state.runtime_dir = Path(rt_str).expanduser().resolve()
                env = state.get_env(force=True, skip_network=skip_net)
                self._send_json({"ok": True, "env": env.to_dict()})
                return

            if path == "/api/profile":
                base, _ = state.get_or_build_profile()
                updated = apply_profile_patch(base, body)
                errs = validate_profile(updated)
                if errs:
                    self._send_json(
                        {
                            "ok": False,
                            "errors": errs,
                            "profile": serialize_profile_masked(updated),
                        },
                        status=400,
                    )
                    return
                saved_path = save_profile(updated)
                state.runtime_dir = Path(updated.runtime_dir).resolve()
                save_last_runtime_dir(state.runtime_dir)
                self._send_json(
                    {
                        "ok": True,
                        "saved_path": str(saved_path),
                        "runtime_dir": str(state.runtime_dir),
                        "profile": serialize_profile_masked(updated),
                    }
                )
                return

            if path == "/api/setup":
                mode = str(body.get("mode") or "config-only").strip().lower()
                if mode not in ("config-only", "full"):
                    self._send_json({"ok": False, "error": f"不支持的部署模式: {mode}"}, status=400)
                    return
                download_models = bool(body.get("download_models", False))
                overwrite_plugins = bool(body.get("overwrite_bundled_plugins", False))
                profile_patch = body.get("profile")

                base, _ = state.get_or_build_profile()
                target = apply_profile_patch(base, profile_patch) if isinstance(profile_patch, dict) else base
                errs = validate_profile(target)
                if errs:
                    self._send_json({"ok": False, "errors": errs}, status=400)
                    return
                save_profile(target)
                state.runtime_dir = Path(target.runtime_dir).resolve()
                save_last_runtime_dir(state.runtime_dir)

                def _setup_worker(job: JobRecord) -> Tuple[bool, Dict[str, Any], str]:
                    job.set_step("环境探测与目录检查", 10)
                    job.emit(f"[INFO] 目标运行目录: {target.runtime_dir}")
                    if not is_ascii_no_spaces(target.runtime_dir):
                        job.emit("[WARN] 运行目录包含中文或空格，部分组件在 Windows 下可能受影响，建议改用纯英文路径。", level="warn")

                    if mode == "full":
                        env = state.get_env(force=True, skip_network=False)
                        steps = [
                            ("AstrBot 核心", 25, lambda: install_astrbot(target, env)),
                            ("LLBot QQ 协议端", 45, lambda: install_llbot(target, env, non_interactive=True)),
                            ("NapCat QQ 协议端", 55, lambda: install_napcat(target, env)),
                            ("Breeze-TTS-2 语音", 68, lambda: install_breeze(target, env, download_models=download_models)),
                            ("ComfyUI 本地生图", 78, lambda: install_comfyui(target, env, download_models=download_models)),
                            (
                                "本地向量记忆",
                                88,
                                lambda: install_ollama(target, env, pull_model=download_models, non_interactive=True),
                            ),
                        ]
                        all_ok = True
                        step_results: Dict[str, Any] = {}
                        for label, pct, fn in steps:
                            job.set_step(f"部署 {label}", pct)
                            try:
                                s_ok, s_msg = fn()
                                step_results[label] = {"ok": s_ok, "message": s_msg}
                                job.emit(f"[{' OK ' if s_ok else 'FAIL'}] [{label}] {s_msg}")
                                if not s_ok:
                                    all_ok = False
                            except Exception as exc:
                                step_results[label] = {"ok": False, "message": str(exc)}
                                job.emit(f"[FAIL] [{label}] 部署异常: {exc}", level="error")
                                all_ok = False
                        save_profile(target)
                    else:
                        all_ok = True
                        step_results = {}
                        job.set_step("跳过软件下载，准备对齐全套配置", 45)
                        job.emit("[INFO] 当前为「仅生成与对齐配置」模式，不下载大模型与二进制软件。")

                    job.set_step("自动写入与对齐全套配置文件", 92)
                    wire_summary = wire_all(target, overwrite_plugins=overwrite_plugins)
                    job.emit(f"[ OK ] 已生成/对齐 {len(wire_summary['written_files'])} 个配置文件")
                    for fpath in wire_summary["written_files"]:
                        job.emit(f"  - {fpath}", level="info")
                    if wire_summary.get("bundled_plugins"):
                        job.emit(f"[ OK ] 已同步内置插件: {', '.join(wire_summary['bundled_plugins'])}")
                    if wire_summary.get("persona_message"):
                        job.emit(f"[INFO] {wire_summary['persona_message']}")
                    save_profile(target)
                    save_last_runtime_dir(Path(target.runtime_dir))
                    return (
                        all_ok,
                        {
                            "mode": mode,
                            "runtime_dir": target.runtime_dir,
                            "step_results": step_results,
                            "wire_summary": wire_summary,
                        },
                        "" if all_ok else "部分组件部署未完成，请查看上方日志定位原因。",
                    )

                title = "完整一键部署与配置对齐" if mode == "full" else "保存并一键对齐全部配置"
                job, busy = state.jobs.start_job("setup", title, _setup_worker, exclusive=True)
                if busy or not job:
                    self._send_json({"ok": False, "error": busy or "无法创建任务"}, status=409)
                    return
                self._send_json({"ok": True, "job_id": job.job_id, "job": job.to_dict(include_lines=False)})
                return

            if path == "/api/connect":
                profile, initialized = state.get_or_build_profile()
                if not initialized:
                    save_profile(profile)
                    save_last_runtime_dir(Path(profile.runtime_dir))
                overwrite = bool(body.get("overwrite_bundled_plugins", False))
                summary = wire_all(profile, overwrite_plugins=overwrite)
                self._send_json({"ok": True, "summary": summary})
                return

            if path in ("/api/services/start", "/api/services/stop", "/api/services/restart"):
                profile, initialized = state.get_or_build_profile()
                if not initialized:
                    self._send_json({"ok": False, "error": "运行目录尚未初始化，请先在「部署向导」保存配置。"}, status=400)
                    return
                only_raw = body.get("only")
                only: Optional[List[str]] = None
                if isinstance(only_raw, list):
                    only = [str(x).strip() for x in only_raw if str(x).strip()]
                elif isinstance(only_raw, str) and only_raw.strip():
                    only = [x.strip() for x in only_raw.split(",") if x.strip()]
                timeout = float(body.get("timeout", 90.0))
                action = path.rsplit("/", 1)[-1]

                def _svc_worker(job: JobRecord) -> Tuple[bool, Dict[str, Any], str]:
                    results: Dict[str, Any] = {}
                    if action in ("stop", "restart"):
                        job.set_step("正在停止服务...", 35 if action == "restart" else 50)
                        stop_res = stop_services(profile, only=only)
                        results["stop"] = {k: {"ok": v[0], "detail": v[1]} for k, v in stop_res.items()}
                    if action in ("start", "restart"):
                        job.set_step("正在按依赖顺序启动服务...", 70)
                        start_res = start_services(profile, only=only, wait_timeout=timeout)
                        results["start"] = {k: {"ok": v[0], "detail": v[1]} for k, v in start_res.items()}
                        all_ok = all(v[0] for v in start_res.values()) if start_res else True
                    else:
                        all_ok = all(v["ok"] for v in results.get("stop", {}).values())
                    results["services"] = [s.to_dict() for s in get_status(profile)]
                    return all_ok, results, "" if all_ok else "部分服务操作未就绪，请检查日志。"

                label_map = {"start": "启动服务", "stop": "停止服务", "restart": "重启服务"}
                target_label = f" ({', '.join(only)})" if only else " (全部)"
                job, busy = state.jobs.start_job("service", label_map[action] + target_label, _svc_worker, exclusive=True)
                if busy or not job:
                    self._send_json({"ok": False, "error": busy or "无法创建任务"}, status=409)
                    return
                self._send_json({"ok": True, "job_id": job.job_id, "job": job.to_dict(include_lines=False)})
                return

            if path == "/api/doctor":
                profile, initialized = state.get_or_build_profile()
                live_api = bool(body.get("live_api", False))
                checks = run_doctor(profile, live_api=live_api)
                counts = {"PASS": 0, "WARN": 0, "FAIL": 0, "SKIP": 0}
                for c in checks:
                    counts[c.status] = counts.get(c.status, 0) + 1
                self._send_json(
                    {
                        "ok": True,
                        "initialized": initialized,
                        "live_api": live_api,
                        "counts": counts,
                        "checks": [c.to_dict() for c in checks],
                    }
                )
                return

            if path == "/api/personas/sync":
                profile, initialized = state.get_or_build_profile()
                if not initialized:
                    self._send_json({"ok": False, "error": "尚未初始化运行目录，请先完成部署配置。"}, status=400)
                    return
                synced, msg = sync_persona_to_db(profile, force_update=True)
                self._send_json({"ok": synced, "synced": synced, "message": msg}, status=200 if synced else 400)
                return

            if path == "/api/voice/clone":
                profile, initialized = state.get_or_build_profile()
                if not initialized:
                    self._send_json({"ok": False, "error": "请先在部署向导中初始化配置。"}, status=400)
                    return
                ref_audio_str = str(body.get("ref_audio") or "").strip().strip('"\'')
                ref_text = str(body.get("ref_text") or "").strip()
                voice_id = str(body.get("voice_id") or "dafeiyu").strip()
                desc = str(body.get("description") or "大肥鱼克隆音色").strip()
                if not ref_audio_str or not ref_text:
                    self._send_json({"ok": False, "error": "请填写参考 WAV 录音路径和完整逐字稿。"}, status=400)
                    return
                ref_audio = Path(ref_audio_str).expanduser().resolve()
                ok_clone, msg = clone_breeze_voice(
                    profile,
                    ref_audio=ref_audio,
                    ref_text=ref_text,
                    voice_id=voice_id,
                    description=desc,
                )
                if ok_clone:
                    save_profile(profile)
                    wire_all(profile, overwrite_plugins=False)
                    breeze_up, _ = check_service_health(profile, "breeze")
                    self._send_json({"ok": True, "message": msg, "need_breeze_restart": breeze_up})
                else:
                    self._send_json({"ok": False, "error": msg}, status=400)
                return

            if path == "/api/security/scan":
                strict = bool(body.get("strict", False))
                scope = str(body.get("scope") or "config").strip()
                if scope not in ("config", "repo"):
                    scope = "config"
                res = state.run_secret_scan(strict=strict, scope=scope)
                self._send_json(res)
                return

            if path == "/api/secrets/reveal":
                target_field = str(body.get("field") or "").strip()
                profile, initialized = state.get_or_build_profile()
                if not initialized:
                    self._send_json({"ok": False, "error": "运行目录未初始化"}, status=404)
                    return
                if target_field == "astrbot_initial_password":
                    self._send_json({"ok": True, "field": target_field, "value": profile.astrbot_initial_password})
                    return
                if target_field == "llbot_webui_token":
                    ll_base = Path(profile.llbot_dir or (Path(profile.runtime_dir) / "llbot"))
                    token_file = ll_base / "bin" / "llbot" / "data" / "webui_token.txt"
                    val = profile.llbot_webui_token
                    if token_file.is_file():
                        file_tok = token_file.read_text(encoding="utf-8", errors="replace").strip()
                        if file_tok:
                            val = file_tok
                    self._send_json({"ok": True, "field": target_field, "value": val})
                    return
                if target_field == "ws_reverse_token":
                    self._send_json({"ok": True, "field": target_field, "value": profile.ws_reverse_token})
                    return
                self._send_json({"ok": False, "error": "不支持查看该字段"}, status=400)
                return

            self._send_json({"ok": False, "error": f"未知接口: {path}"}, status=404)

        # ---- PUT routes ----
        def do_PUT(self) -> None:
            if not self._check_security(require_csrf=True):
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            body = self._read_json_body()
            if body is None:
                return

            if path.startswith("/api/personas/"):
                name = urllib.parse.unquote(path[len("/api/personas/"):]).strip("/")
                prompt_text = body.get("system_prompt")
                if not isinstance(prompt_text, str) or not prompt_text.strip():
                    self._send_json({"ok": False, "error": "system_prompt 不能为空"}, status=400)
                    return
                dialogs = body.get("begin_dialogs")
                if dialogs is not None and not isinstance(dialogs, list):
                    self._send_json({"ok": False, "error": "begin_dialogs 必须为数组"}, status=400)
                    return
                ok_s, msg = state.save_persona(name, system_prompt=prompt_text, begin_dialogs=dialogs)
                self._send_json({"ok": ok_s, "message": msg}, status=200 if ok_s else 400)
                return

            self._send_json({"ok": False, "error": f"未知接口: {path}"}, status=404)

    return DafeiyuWebHandler


def create_server(
    *,
    host: str = DEFAULT_WEB_HOST,
    port: int = DEFAULT_WEB_PORT,
    runtime_dir: Optional[str] = None,
) -> Tuple[ThreadingHTTPServer, WebAppState]:
    """Instantiate the local ThreadingHTTPServer (useful for tests and CLI)."""
    state = WebAppState(runtime_dir=runtime_dir)
    handler_cls = _make_handler(state)
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer((host, int(port)), handler_cls)
    return server, state


def serve_webui(
    *,
    host: str = DEFAULT_WEB_HOST,
    port: int = DEFAULT_WEB_PORT,
    runtime_dir: Optional[str] = None,
    open_browser: bool = True,
) -> int:
    """Start the Web Control Center and block until Ctrl+C."""
    server, state = create_server(host=host, port=port, runtime_dir=runtime_dir)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}"

    print("=" * 62)
    print(f"  大肥鱼 Web 控制台 v{__version__} 已启动")
    print("=" * 62)
    print(f"  访问地址  : {url}")
    print(f"  运行目录  : {state.runtime_dir}")
    print(f"  安全保护  : 仅限本机回环 + 会话 CSRF 令牌")
    print("  停止服务  : 按 Ctrl+C 退出（已托管的后台机器人服务不受影响）")
    print("=" * 62)
    sys.stdout.flush()

    # Pre-warm hardware environment detection in background so first page load is instant
    threading.Thread(target=lambda: state.get_env(skip_network=True), daemon=True).start()

    if open_browser:
        def _open() -> None:
            time.sleep(0.4)
            try:
                webbrowser.open_new_tab(url)
            except Exception:
                pass

        threading.Thread(target=_open, daemon=True).start()

    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\n[INFO] 正在关闭大肥鱼 Web 控制台...")
    finally:
        server.server_close()
    return 0
