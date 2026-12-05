"""Idempotent, non-destructive configuration generation and auto-connection across all components."""

from __future__ import annotations

import copy
import datetime
import json
import os
import re
import shlex
import shutil
import tempfile
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .constants import (
    ASTRBOT_DOCKER_IMAGE,
    BREEZE_MODELS,
    BREEZE_PROVIDER_ID,
    BUNDLED_CUSTOM_PLUGINS,
    COMFY_MOSS_MODELS,
    DEFAULT_ADAPTER_ID,
    DEFAULT_PERSONA_ID,
    DOCKER_BRIDGE_GATEWAY,
    DOCKER_BRIDGE_SUBNET,
    EMBED_GGUF_MODELS,
    LLBOT_DEFAULT_DOCKER_IMAGE,
    LLBOT_NATIVE_DOCKER_IMAGE,
    LLBOT_PLUGINS,
    NVIDIA_CHAT_MODEL,
    NVIDIA_VISION_MODEL,
    OLLAMA_EMBED_DIMS,
    OLLAMA_EMBED_PROVIDER_ID,
)
from .detect import detect_qq_executable
from .models import UserProfile
from .profile import validate_profile
from .utils import (
    atomic_write_json,
    atomic_write_text,
    ensure_private_dir,
    is_safe_batch_path,
    is_valid_qq,
    is_windows,
    read_json,
    repo_root,
    warn,
)


def _first_existing(*candidates: Path) -> Path:
    for cand in candidates:
        if cand.exists():
            return cand
    return candidates[0]


def _ensure_dict(parent: Dict[str, Any], key: str) -> Dict[str, Any]:
    val = parent.get(key)
    if not isinstance(val, dict):
        val = {}
        parent[key] = val
    return val


def _numeric_version_key(name: str) -> Tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", name)]
    return tuple(nums) if nums else (0,)


def astrbot_data_dir(profile: UserProfile) -> Path:
    """Resolve the active AstrBot data/ directory for native or docker mode."""
    rt = Path(profile.runtime_dir).resolve()
    if profile.deploy_mode == "docker":
        return rt / "docker" / "astrbot-data"
    astr_dir = Path(profile.astrbot_dir or (rt / "astrbot")).resolve()
    if (astr_dir / "core" / "main.py").is_file():
        return astr_dir / "core" / "data"
    return astr_dir / "data"


def resolve_breeze_paths(profile: UserProfile) -> Dict[str, Path]:
    """Resolve Breeze root, bin dir, server/cli binaries, model path, and voices dir."""
    rt = Path(profile.runtime_dir).resolve()
    breeze_root = Path(profile.breeze_dir or (rt / "breeze")).resolve()
    server_name = "breeze-server.exe" if is_windows() else "breeze-server"
    cli_name = "breeze-cli.exe" if is_windows() else "breeze-cli"

    bin_dir = breeze_root / "bin"
    if not (bin_dir / server_name).is_file() and (breeze_root / server_name).is_file():
        bin_dir = breeze_root

    quant_info = BREEZE_MODELS.get(profile.breeze_quant, BREEZE_MODELS["q8_0"])
    model_file = breeze_root / "models" / quant_info["filename"]
    if not model_file.is_file() and (breeze_root / "models").is_dir():
        ggufs = sorted((breeze_root / "models").glob("*.gguf"))
        if ggufs:
            model_file = ggufs[0]

    return {
        "root": breeze_root,
        "bin_dir": bin_dir,
        "server": bin_dir / server_name,
        "cli": bin_dir / cli_name,
        "models_dir": breeze_root / "models",
        "model": model_file,
        "voices_dir": breeze_root / "voices",
    }


def resolve_embedding_paths(profile: UserProfile) -> Dict[str, Path]:
    """Resolve portable llama-server embedding root, bin dir, server binary, and GGUF model path."""
    rt = Path(profile.runtime_dir).resolve()
    embed_root = Path(profile.embedding_dir or (rt / "embedding")).resolve()
    server_name = "llama-server.exe" if is_windows() else "llama-server"

    bin_dir = embed_root / "bin"
    if not (bin_dir / server_name).is_file() and (embed_root / server_name).is_file():
        bin_dir = embed_root

    quant_info = EMBED_GGUF_MODELS.get(profile.embedding_quant, EMBED_GGUF_MODELS["q4_k_m"])
    model_file = embed_root / "models" / quant_info["filename"]
    if not model_file.is_file() and (embed_root / "models").is_dir():
        ggufs = sorted((embed_root / "models").glob("*.gguf"))
        if ggufs:
            model_file = ggufs[0]

    return {
        "root": embed_root,
        "bin_dir": bin_dir,
        "server": bin_dir / server_name,
        "models_dir": embed_root / "models",
        "model": model_file,
    }


def resolve_comfyui_python(profile: UserProfile) -> Path:
    """Resolve ComfyUI Python executable (.venv or ComfyUI Desktop standalone-env)."""
    rt = Path(profile.runtime_dir).resolve()
    comfy_dir = Path(profile.comfyui_dir or (rt / "comfyui")).resolve()
    rel = "Scripts/python.exe" if is_windows() else "bin/python"
    for cand in (comfy_dir / ".venv" / rel, comfy_dir.parent / "standalone-env" / rel):
        if cand.is_file():
            return cand
    return comfy_dir / ".venv" / rel


def resolve_llbot_paths(profile: UserProfile) -> Dict[str, Path]:
    """Resolve LLBot root, executable, llbot.js, and data directory."""
    rt = Path(profile.runtime_dir).resolve()
    llbot_root = Path(profile.llbot_dir or (rt / "llbot")).resolve()
    exe_name = "LuckyLillia.exe" if is_windows() else "LuckyLillia"
    llbot_app_dir = llbot_root / "bin" / "llbot"
    data_dir = (
        rt / "docker" / "llbot-data"
        if profile.deploy_mode == "docker"
        else llbot_app_dir / "data"
    )
    return {
        "root": llbot_root,
        "exe": llbot_root / exe_name,
        "app_dir": llbot_app_dir,
        "entry_js": llbot_app_dir / "llbot.js",
        "data_dir": data_dir,
    }


def resolve_qq_path(profile: UserProfile) -> str:
    """Resolve official QQNT executable path for LLBot native mode."""
    if profile.deploy_mode == "docker":
        return "/opt/QQ/qq"
    raw = profile.qq_path.strip()
    if raw:
        return str(Path(raw).expanduser().resolve())
    detected = detect_qq_executable()
    return str(detected) if detected else ""


def llbot_env_vars(profile: UserProfile) -> Dict[str, str]:
    """Build exact environment variables read by LuckyLilliaBot v9 & plugin-onebot11."""
    ws_url = (
        f"ws://astrbot:{int(profile.ws_reverse_port)}/ws"
        if profile.deploy_mode == "docker"
        else f"ws://127.0.0.1:{int(profile.ws_reverse_port)}/ws"
    )
    mode = profile.llbot_mode or "native"
    env: Dict[str, str] = {
        "LLBOT_WEBUI_HOST": "" if profile.deploy_mode == "docker" else "127.0.0.1",
        "LLBOT_WEBUI_PORT": str(int(profile.llbot_webui_port)),
        "WEBUI_PORT": str(int(profile.llbot_webui_port)),
        "NTQQ_MODE": mode,
        "NTQQ_SIGN_CDN": "china" if profile.use_china_mirror else "cf",
        "ONEBOT_WS_REVERSE_URL": ws_url,
        "ONEBOT_WS_REVERSE_TOKEN": profile.ws_reverse_token,
    }
    bot_qq = profile.bot_qq.strip()
    if bot_qq and is_valid_qq(bot_qq):
        env["NTQQ_ACCOUNT"] = bot_qq
    if mode == "native":
        qq_exe = resolve_qq_path(profile)
        if qq_exe:
            env["NTQQ_QQ_PATH"] = qq_exe
    return env


def resolve_napcat_config_dir(profile: UserProfile) -> Path:
    """Resolve the active NapCat config directory (Docker, OneKey versions/, Linux /opt/QQ, or fallback)."""
    rt = Path(profile.runtime_dir).resolve()
    if profile.deploy_mode == "docker":
        return rt / "docker" / "napcat-config"

    nap_root = Path(profile.napcat_dir or (rt / "napcat")).resolve()

    # Check direct versions/ or nested NapCat.*.Shell/versions/
    version_roots = [nap_root / "versions"]
    if nap_root.is_dir():
        for child in sorted(nap_root.glob("NapCat*")):
            if (child / "versions").is_dir():
                version_roots.append(child / "versions")

    for versions_dir in version_roots:
        if versions_dir.is_dir():
            candidates = sorted(
                [p for p in versions_dir.iterdir() if p.is_dir()],
                key=lambda p: _numeric_version_key(p.name),
                reverse=True,
            )
            for ver_dir in candidates:
                cfg = ver_dir / "resources" / "app" / "napcat" / "config"
                if cfg.is_dir() or (ver_dir / "resources" / "app" / "napcat").is_dir():
                    return cfg

    # Linux native NapCatQQ paths
    for linux_cfg in (
        nap_root / "resources" / "app" / "napcat" / "config",
        nap_root / "opt" / "QQ" / "resources" / "app" / "napcat" / "config",
    ):
        if linux_cfg.is_dir():
            return linux_cfg

    return nap_root / "config"


def _napcat_is_installed_locally(profile: UserProfile) -> bool:
    if profile.deploy_mode == "docker":
        return True
    nap_root = Path(profile.napcat_dir or (Path(profile.runtime_dir) / "napcat")).resolve()
    return any(
        (nap_root / m).is_file()
        for m in ("NapCatWinBootMain.exe", "napcat.bat", "napcat.sh")
    )


def host_for_astrbot_to_local(profile: UserProfile) -> str:
    """Hostname/IP AstrBot uses to reach host-side local services (Breeze/ComfyUI/Ollama)."""
    if profile.deploy_mode == "docker":
        return profile.docker_host_bind.strip() or DOCKER_BRIDGE_GATEWAY
    return "127.0.0.1"


def bind_host_for_local_service(profile: UserProfile) -> str:
    """Bind host for host-side services: loopback in native mode, Docker bridge gateway in Docker mode."""
    if profile.deploy_mode == "docker":
        return profile.docker_host_bind.strip() or DOCKER_BRIDGE_GATEWAY
    return "127.0.0.1"


def _upsert_by_id(items: List[Dict[str, Any]], new_item: Dict[str, Any]) -> List[Dict[str, Any]]:
    target_id = new_item.get("id")
    out = [copy.deepcopy(x) for x in items if isinstance(x, dict) and x.get("id") != target_id]
    out.append(copy.deepcopy(new_item))
    return out


def _remove_by_id(items: List[Dict[str, Any]], target_id: str) -> List[Dict[str, Any]]:
    return [copy.deepcopy(x) for x in items if isinstance(x, dict) and x.get("id") != target_id]


def _resolve_active_llm_ids(profile: UserProfile) -> Tuple[str, List[str], str]:
    """Return (primary_provider_id, fallback_ids, vision_provider_id)."""
    nvidia_chat_id = f"nvidia/{profile.nvidia_chat_model or NVIDIA_CHAT_MODEL}"
    nvidia_vl_id = f"nvidia/{profile.nvidia_vision_model or NVIDIA_VISION_MODEL}"
    deepseek_id = f"dp/{profile.deepseek_model or 'deepseek-chat'}"

    has_nv = profile.components.nvidia_api
    has_ds = profile.components.deepseek_api

    if has_nv and has_ds:
        if profile.primary_llm == "deepseek":
            return deepseek_id, [nvidia_chat_id], nvidia_vl_id
        return nvidia_chat_id, [deepseek_id], nvidia_vl_id
    if has_nv:
        return nvidia_chat_id, [], nvidia_vl_id
    if has_ds:
        return deepseek_id, [], ""
    return "", [], ""


def build_astrbot_cmd_config(
    profile: UserProfile,
    existing_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build or merge AstrBot cmd_config.json cleanly (v5 and v6 compatible, zero redacted stubs)."""
    template_path = _first_existing(
        repo_root() / "config" / "astrbot" / "cmd_config.json",
        repo_root() / "assets" / "config-templates" / "cmd_config.json",
    )
    base_template = read_json(template_path, default={})
    if not isinstance(base_template, dict):
        base_template = {}

    is_fresh = not (isinstance(existing_cfg, dict) and bool(existing_cfg))
    if not is_fresh and isinstance(existing_cfg, dict):
        cfg = copy.deepcopy(existing_cfg)
    else:
        cfg = copy.deepcopy(base_template)
        cfg["provider_sources"] = []
        cfg["provider"] = []
        cfg["platform"] = []
        dash_init = _ensure_dict(cfg, "dashboard")
        for secret_field in ("password", "pbkdf2_password", "jwt_secret"):
            val = dash_init.get(secret_field)
            if isinstance(val, str) and val.startswith("<REDACTED"):
                dash_init.pop(secret_field, None)
        dash_init["password_storage_upgraded"] = False
        # Require changing initial password on first login
        dash_init["password_change_required"] = True

    # 1. Dashboard & network safety
    dash = _ensure_dict(cfg, "dashboard")
    dash["enable"] = True
    dash.setdefault("username", "astrbot")
    dash["host"] = "0.0.0.0" if profile.deploy_mode == "docker" else "127.0.0.1"
    dash["port"] = int(profile.astrbot_port)

    cfg["pypi_index_url"] = profile.pypi_index_url
    cfg["timezone"] = "Asia/Shanghai"
    if not isinstance(cfg.get("http_proxy"), str):
        cfg["http_proxy"] = ""
    raw_np = cfg.get("no_proxy")
    no_proxy: List[str] = list(raw_np) if isinstance(raw_np, list) else []
    for host in (
        "localhost",
        "127.0.0.1",
        "::1",
        "host.docker.internal",
        DOCKER_BRIDGE_GATEWAY,
        "10.*",
        "192.168.*",
    ):
        if host not in no_proxy:
            no_proxy.append(host)
    cfg["no_proxy"] = no_proxy

    # 2. Access control — ALWAYS fail-closed (whitelist enabled even if owner_qq empty)
    ps = _ensure_dict(cfg, "platform_settings")
    owner_qq = profile.owner_qq.strip()
    whitelist: List[str] = []
    if owner_qq:
        whitelist.append(f"{DEFAULT_ADAPTER_ID}:FriendMessage:{owner_qq}")
    for guest in profile.guest_qqs:
        g = guest.strip()
        if g and g != owner_qq:
            entry = f"{DEFAULT_ADAPTER_ID}:FriendMessage:{g}"
            if entry not in whitelist:
                whitelist.append(entry)

    ps["enable_id_white_list"] = True
    ps["id_whitelist"] = whitelist
    ps["id_whitelist_log"] = True
    # Only the configured owner_qq gets admin/computer_use rights (prevents stale old-owner retention)
    cfg["admins_id"] = [owner_qq] if owner_qq else []

    # 3. OneBot v11 platform adapter (shared by LLBot and NapCat)
    raw_plat = cfg.get("platform")
    platforms: List[Dict[str, Any]] = list(raw_plat) if isinstance(raw_plat, list) else []
    if profile.components.qq_enabled:
        onebot_entry = {
            "id": DEFAULT_ADAPTER_ID,
            "type": "aiocqhttp",
            "enable": True,
            "ws_reverse_host": "0.0.0.0" if profile.deploy_mode == "docker" else "127.0.0.1",
            "ws_reverse_port": int(profile.ws_reverse_port),
            "ws_reverse_token": profile.ws_reverse_token,
        }
        platforms = _upsert_by_id(platforms, onebot_entry)
    else:
        platforms = _remove_by_id(platforms, DEFAULT_ADAPTER_ID)
    cfg["platform"] = platforms

    # 4. Model provider sources & models (cleanly removes when toggled off)
    raw_src = cfg.get("provider_sources")
    sources: List[Dict[str, Any]] = list(raw_src) if isinstance(raw_src, list) else []
    raw_prov = cfg.get("provider")
    providers: List[Dict[str, Any]] = list(raw_prov) if isinstance(raw_prov, list) else []

    nv_chat_model = profile.nvidia_chat_model.strip() or NVIDIA_CHAT_MODEL
    nv_vl_model = profile.nvidia_vision_model.strip() or NVIDIA_VISION_MODEL
    nv_chat_id = f"nvidia/{nv_chat_model}"
    nv_vl_id = f"nvidia/{nv_vl_model}"

    if profile.components.nvidia_api:
        nv_enabled = bool(profile.nvidia_api_key.strip())
        nv_source = {
            "id": "nvidia",
            "provider": "nvidia",
            "type": "openai_chat_completion",
            "provider_type": "chat_completion",
            "key": [profile.nvidia_api_key.strip()] if nv_enabled else [],
            "api_base": profile.nvidia_api_base.strip(),
            "timeout": 120,
            "proxy": "",
            "custom_headers": {},
            "enable": nv_enabled,
        }
        sources = _upsert_by_id(sources, nv_source)
        providers = _upsert_by_id(
            providers,
            {
                "id": nv_chat_id,
                "enable": nv_enabled,
                "provider_source_id": "nvidia",
                "model": nv_chat_model,
                "modalities": ["text", "tool_use"],
                "custom_extra_body": {},
                "max_context_tokens": 262144,
            },
        )
        providers = _upsert_by_id(
            providers,
            {
                "id": nv_vl_id,
                "enable": nv_enabled,
                "provider_source_id": "nvidia",
                "model": nv_vl_model,
                "modalities": ["text", "image", "tool_use"],
                "custom_extra_body": {"max_tokens": 1024},
                "max_context_tokens": 1048576,
            },
        )
    else:
        sources = _remove_by_id(sources, "nvidia")
        providers = [
            p for p in providers
            if not (isinstance(p, dict) and p.get("provider_source_id") == "nvidia")
        ]

    ds_model = profile.deepseek_model.strip() or "deepseek-chat"
    ds_id = f"dp/{ds_model}"
    if profile.components.deepseek_api:
        ds_enabled = bool(profile.deepseek_api_key.strip())
        ds_source = {
            "id": "dp",
            "provider": "deepseek",
            "type": "openai_chat_completion",
            "provider_type": "chat_completion",
            "key": [profile.deepseek_api_key.strip()] if ds_enabled else [],
            "api_base": profile.deepseek_api_base.strip(),
            "timeout": 120,
            "proxy": "",
            "custom_headers": {},
            "enable": ds_enabled,
        }
        sources = _upsert_by_id(sources, ds_source)
        providers = _upsert_by_id(
            providers,
            {
                "id": ds_id,
                "enable": ds_enabled,
                "provider_source_id": "dp",
                "model": ds_model,
                "modalities": ["text", "tool_use"],
                "custom_extra_body": {},
                "max_context_tokens": 128000,
            },
        )
    else:
        sources = _remove_by_id(sources, "dp")
        providers = [
            p for p in providers
            if not (isinstance(p, dict) and p.get("provider_source_id") == "dp")
        ]

    local_host = host_for_astrbot_to_local(profile)

    # 5. Local Breeze-TTS-2 provider
    tts_settings = _ensure_dict(cfg, "provider_tts_settings")
    if profile.components.breeze:
        breeze_provider = {
            "id": BREEZE_PROVIDER_ID,
            "type": "openai_tts_api",
            "provider": "openai",
            "provider_type": "text_to_speech",
            "enable": True,
            "api_key": "unused",
            "api_base": f"http://{local_host}:{int(profile.breeze_port)}/v1",
            "model": "tts-1",
            "openai-tts-voice": profile.breeze_voice_id,
            "timeout": 180,
            "proxy": "",
        }
        providers = _upsert_by_id(providers, breeze_provider)
        tts_settings["provider_id"] = BREEZE_PROVIDER_ID
        tts_settings.setdefault("enable", False)
        tts_settings.setdefault("dual_output", False)
        tts_settings.setdefault("use_file_service", False)
        tts_settings.setdefault("trigger_probability", 0.5)
    else:
        providers = _remove_by_id(providers, BREEZE_PROVIDER_ID)
        if tts_settings.get("provider_id") == BREEZE_PROVIDER_ID:
            tts_settings["enable"] = False
            tts_settings["provider_id"] = ""

    # 6. Local Ollama bge-m3 embedding provider
    if profile.components.ollama:
        ollama_provider = {
            "id": OLLAMA_EMBED_PROVIDER_ID,
            "embedding_api_key": "ollama",
            "embedding_api_base": f"http://{local_host}:{int(profile.ollama_port)}/v1",
            "embedding_model": profile.ollama_model or "bge-m3",
            "type": "openai_embedding",
            "provider": "openai",
            "provider_type": "embedding",
            "enable": True,
            "embedding_dimensions": OLLAMA_EMBED_DIMS,
            "embedding_dimensions_mode": "auto",
            "timeout": 20,
            "proxy": "",
        }
        providers = _upsert_by_id(providers, ollama_provider)
    else:
        providers = _remove_by_id(providers, OLLAMA_EMBED_PROVIDER_ID)

    cfg["provider_sources"] = sources
    cfg["provider"] = providers

    # 7. Active model routing & persona selection (v5 vs v6 aware)
    primary_id, fallback_ids, vision_id = _resolve_active_llm_ids(profile)
    prov_settings = _ensure_dict(cfg, "provider_settings")
    prov_settings["enable"] = True
    prov_settings["default_image_caption_provider_id"] = vision_id
    prov_settings["computer_use_require_admin"] = True
    prov_settings["computer_use_local_permissions"] = {
        "member": {
            "allow_execution": False,
            "allow_network": False,
            "filesystem_scope": "none",
        },
        "admin": {
            "allow_execution": True,
            "allow_network": True,
            "filesystem_scope": "host",
        },
    }

    cfg_ver = cfg.get("config_version")
    is_v6 = (isinstance(cfg_ver, int) and cfg_ver >= 6) or isinstance(cfg.get("agent"), dict)
    if is_v6:
        ag = _ensure_dict(cfg, "agent")
        ag.setdefault("runtime", "astrbot")
        ag_cfg = _ensure_dict(ag, "config")
        ag_model = _ensure_dict(ag_cfg, "model")
        ag_model["provider_id"] = primary_id
        ag_model["fallback_provider_ids"] = fallback_ids
        ag_persona = _ensure_dict(ag_cfg, "persona")
        ag_persona["persona_id"] = DEFAULT_PERSONA_ID
    else:
        runner = _ensure_dict(cfg, "agent_runner")
        runner.setdefault("runner_type", "local")
        runner_cfg = _ensure_dict(runner, "config")
        model_cfg = _ensure_dict(runner_cfg, "model")
        model_cfg["provider_id"] = primary_id
        model_cfg["fallback_provider_ids"] = fallback_ids
        model_cfg.setdefault("request_max_retries", 2)
        persona_cfg = _ensure_dict(runner_cfg, "persona")
        persona_cfg["persona_id"] = DEFAULT_PERSONA_ID

    if is_fresh:
        sub_orch = _ensure_dict(cfg, "subagent_orchestrator")
        sub_orch["main_enable"] = False
        sub_orch["agents"] = []

    ltm = _ensure_dict(cfg, "provider_ltm_settings")
    active_reply = _ensure_dict(ltm, "active_reply")
    active_reply["whitelist"] = list(whitelist)

    return cfg


def build_anima_master_config(
    profile: UserProfile,
    existing_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Generate or merge astrbot_plugin_anima_master_config.json without clobbering user presets."""
    if isinstance(existing_cfg, dict) and existing_cfg:
        cfg = copy.deepcopy(existing_cfg)
    else:
        tpl = read_json(
            _first_existing(
                repo_root() / "config" / "plugins" / "astrbot_plugin_anima_master.json",
                repo_root() / "assets" / "config-templates" / "anima_master.json",
            ),
            default={},
        )
        cfg = copy.deepcopy(tpl) if isinstance(tpl, dict) else {}

    conn = _ensure_dict(cfg, "anima_master_comfyui_connection")
    local_host = host_for_astrbot_to_local(profile)
    conn["comfyui_base_url"] = f"http://{local_host}:{int(profile.comfyui_port)}"
    conn["workflow"] = "anima_t2i"
    conn["custom_workflow_enabled"] = True
    conn["custom_workflow_path"] = "variants/moss/workflows/moss_t2i_api.json"
    conn.setdefault("timeout", 300)
    conn.setdefault("poll_interval", 2)

    models = _ensure_dict(cfg, "anima_master_models")
    models["unet_name"] = COMFY_MOSS_MODELS[0]["filename"]
    models["clip_name"] = COMFY_MOSS_MODELS[1]["filename"]
    models["vae_name"] = COMFY_MOSS_MODELS[2]["filename"]
    return cfg


def build_livingmemory_config(
    profile: UserProfile,
    existing_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Generate or merge astrbot_plugin_livingmemory_config.json wired to active LLM + Ollama."""
    if isinstance(existing_cfg, dict) and existing_cfg:
        cfg = copy.deepcopy(existing_cfg)
    else:
        tpl = read_json(
            _first_existing(
                repo_root() / "config" / "plugins" / "astrbot_plugin_livingmemory.json",
                repo_root() / "assets" / "config-templates" / "livingmemory.json",
            ),
            default={},
        )
        cfg = copy.deepcopy(tpl) if isinstance(tpl, dict) else {}

    primary_id, _, _ = _resolve_active_llm_ids(profile)
    p_settings = _ensure_dict(cfg, "provider_settings")
    p_settings["embedding_provider_id"] = (
        OLLAMA_EMBED_PROVIDER_ID if profile.components.ollama else ""
    )
    p_settings["llm_provider_id"] = primary_id
    return cfg


def _merge_onebot_config(
    existing: Optional[Dict[str, Any]],
    ws_url: str,
    ws_token: str,
) -> Dict[str, Any]:
    """Merge the AstrBot WebSocket client entry into an existing onebot11 JSON without losing extra endpoints."""
    cfg = copy.deepcopy(existing) if isinstance(existing, dict) else {}
    net = _ensure_dict(cfg, "network")
    for k in ("httpServers", "httpSseServers", "httpClients", "websocketServers", "plugins"):
        if not isinstance(net.get(k), list):
            net[k] = []

    raw_clients = net.get("websocketClients")
    clients: List[Dict[str, Any]] = [
        copy.deepcopy(c)
        for c in (raw_clients if isinstance(raw_clients, list) else [])
        if isinstance(c, dict) and str(c.get("name", "")).lower() != "astrbot"
    ]
    clients.insert(
        0,
        {
            "enable": True,
            "name": "AstrBot",
            "url": ws_url,
            "reportSelfMessage": False,
            "messagePostFormat": "array",
            "token": ws_token,
            "debug": False,
            "heartInterval": 30000,
            "reconnectInterval": 5000,
            "verifyCertificate": True,
        },
    )
    net["websocketClients"] = clients
    cfg.setdefault("musicSignUrl", "")
    cfg.setdefault("enableLocalFile2Url", False)
    cfg.setdefault("parseMultMsg", False)
    cfg.setdefault("imageDownloadProxy", "")
    cfg.setdefault(
        "timeout",
        {
            "baseTimeout": 10000,
            "uploadSpeedKBps": 256,
            "downloadSpeedKBps": 256,
            "maxTimeout": 1800000,
        },
    )
    return cfg


def write_llbot_configs(profile: UserProfile) -> List[Path]:
    """Write aligned LLBot (LuckyLilliaBot) token files, connection manifest, and start scripts."""
    if not profile.components.llbot:
        return []

    paths = resolve_llbot_paths(profile)
    data_dir = paths["data_dir"]
    ensure_private_dir(data_dir)
    written: List[Path] = []

    # 1. WebUI token & optional Auth Token (same contract as official LuckyLillia-Docker.sh)
    webui_tok_file = data_dir / "webui_token.txt"
    if profile.llbot_webui_token.strip():
        atomic_write_text(
            webui_tok_file, profile.llbot_webui_token.strip() + "\n", newline="\n", private=True
        )
        written.append(webui_tok_file)

    auth_tok_file = data_dir / "auth_token.txt"
    if profile.llbot_auth_token.strip():
        atomic_write_text(
            auth_tok_file, profile.llbot_auth_token.strip() + "\n", newline="\n", private=True
        )
        written.append(auth_tok_file)

    # 2. NativeQQ config file (matches upstream docker/startup.sh & NativeQQ schema)
    env_map = llbot_env_vars(profile)
    if env_map["NTQQ_MODE"] == "native":
        native_cfg: Dict[str, Any] = {}
        if env_map.get("NTQQ_QQ_PATH"):
            native_cfg["qq_path"] = env_map["NTQQ_QQ_PATH"]
        if env_map.get("NTQQ_ACCOUNT"):
            native_cfg["quick_login_qq"] = env_map["NTQQ_ACCOUNT"]
        native_cfg_file = data_dir / "nativeqq_config.json"
        atomic_write_json(native_cfg_file, native_cfg, private=True)
        written.append(native_cfg_file)

    # 3. Managed connection manifest for doctor alignment verification
    conn_file = data_dir / "dafeiyu_llbot_connection.json"
    atomic_write_json(
        conn_file,
        {
            "ws_reverse_url": env_map["ONEBOT_WS_REVERSE_URL"],
            "ws_reverse_token": env_map["ONEBOT_WS_REVERSE_TOKEN"],
            "webui_port": int(profile.llbot_webui_port),
            "ntqq_mode": env_map["NTQQ_MODE"],
            "ntqq_qq_path": env_map.get("NTQQ_QQ_PATH", ""),
            "ntqq_account": env_map.get("NTQQ_ACCOUNT", ""),
            "plugins": list(LLBOT_PLUGINS),
        },
        private=True,
    )
    written.append(conn_file)

    # 4. Native start scripts (keep private because env contains ws_reverse_token)
    if profile.deploy_mode == "native":
        paths["root"].mkdir(parents=True, exist_ok=True)
        extra_cli_win = f"--ntqq-mode {env_map['NTQQ_MODE']}"
        extra_cli_sh = f"--ntqq-mode {shlex.quote(env_map['NTQQ_MODE'])}"
        if env_map["NTQQ_MODE"] == "native" and env_map.get("NTQQ_QQ_PATH"):
            qq_p = env_map["NTQQ_QQ_PATH"]
            extra_cli_win += f' --ntqq-qq-path "{qq_p}"'
            extra_cli_sh += f" --ntqq-qq-path {shlex.quote(qq_p)}"

        plugin_args_win = " ".join(f"--plugin {p}" for p in LLBOT_PLUGINS) + f" {extra_cli_win}"
        plugin_args_sh = (
            " ".join(f"--plugin {shlex.quote(p)}" for p in LLBOT_PLUGINS) + f" {extra_cli_sh}"
        )

        if is_safe_batch_path(str(paths["root"])) and all(
            (not v) or is_safe_batch_path(v) for v in env_map.values()
        ):
            cmd_lines = [
                "@echo off",
                "chcp 65001 >nul",
                "setlocal",
            ]
            for k, v in env_map.items():
                cmd_lines.append(f'set "{k}={v}"')
            cmd_lines.extend(
                [
                    f'if exist "{paths["entry_js"]}" (',
                    f'  cd /d "{paths["app_dir"]}"',
                    f"  node --enable-source-maps llbot.js {plugin_args_win}",
                    f') else if exist "{paths["exe"]}" (',
                    f'  cd /d "{paths["root"]}"',
                    f'  "{paths["exe"]}" {plugin_args_win}',
                    ") else (",
                    "  echo [ERROR] LLBot binary not found. Please run: python dafeiyu.py setup --llbot",
                    ")",
                    "pause",
                ]
            )
            cmd_path = paths["root"] / "start-llbot.cmd"
            atomic_write_text(cmd_path, "\r\n".join(cmd_lines) + "\r\n", newline="", private=True)
            written.append(cmd_path)

        sh_lines = ["#!/usr/bin/env bash", "set -euo pipefail"]
        for k, v in env_map.items():
            sh_lines.append(f"export {k}={shlex.quote(v)}")
        q_app = shlex.quote(paths["app_dir"].as_posix())
        q_js = shlex.quote(paths["entry_js"].as_posix())
        q_root = shlex.quote(paths["root"].as_posix())
        q_exe = shlex.quote(paths["exe"].as_posix())
        sh_lines.extend(
            [
                f"if [ -f {q_js} ] && command -v node >/dev/null 2>&1; then",
                f"  cd {q_app}",
                f"  exec node --enable-source-maps llbot.js {plugin_args_sh}",
                f"elif [ -x {q_exe} ]; then",
                f"  cd {q_root}",
                f"  exec {q_exe} {plugin_args_sh}",
                "else",
                '  echo "[ERROR] 未找到 LLBot 主程序，请先运行 ./start.sh setup --llbot" >&2',
                "  exit 1",
                "fi",
            ]
        )
        sh_path = paths["root"] / "start-llbot.sh"
        atomic_write_text(
            sh_path, "\n".join(sh_lines) + "\n", newline="\n", private=True, executable=True
        )
        written.append(sh_path)

    return written


def write_napcat_configs(profile: UserProfile) -> List[Path]:
    """Write or merge aligned NapCat configs (preserving existing theme/2FA/extra endpoints)."""
    written: List[Path] = []
    if not profile.components.napcat:
        return written

    rt = Path(profile.runtime_dir).resolve()
    active_dir = resolve_napcat_config_dir(profile)
    target_dirs = [active_dir]
    # Only duplicate into generated/napcat-config if NapCat isn't installed yet
    if not _napcat_is_installed_locally(profile):
        staged_dir = rt / "generated" / "napcat-config"
        if staged_dir not in target_dirs:
            target_dirs.append(staged_dir)

    ws_url = (
        f"ws://astrbot:{int(profile.ws_reverse_port)}/ws"
        if profile.deploy_mode == "docker"
        else f"ws://127.0.0.1:{int(profile.ws_reverse_port)}/ws"
    )

    bot_qq = profile.bot_qq.strip()
    if bot_qq and not is_valid_qq(bot_qq):
        raise ValueError(f"非法的小号 QQ: {bot_qq!r}")

    napcat_global_default: Dict[str, Any] = {
        "fileLog": False,
        "consoleLog": True,
        "fileLogLevel": "debug",
        "consoleLogLevel": "info",
        "packetBackend": "auto",
        "packetServer": "",
        "o3HookMode": 1,
        "bypass": {
            "hook": False,
            "window": False,
            "module": False,
            "process": False,
            "container": False,
            "js": False,
        },
        "autoTimeSync": True,
    }
    protocol_disabled: Dict[str, Any] = {
        "enable": False,
        "network": {
            "httpServers": [],
            "websocketServers": [],
            "websocketClients": [],
        },
    }

    for cfg_dir in target_dirs:
        ensure_private_dir(cfg_dir)

        # Merge napcat.json
        nc_path = cfg_dir / "napcat.json"
        nc_merged = copy.deepcopy(read_json(nc_path, default=napcat_global_default))
        if not isinstance(nc_merged, dict):
            nc_merged = copy.deepcopy(napcat_global_default)
        nc_merged["autoTimeSync"] = True
        atomic_write_json(nc_path, nc_merged, private=True)
        written.append(nc_path)

        # Merge onebot11.json
        ob_path = cfg_dir / "onebot11.json"
        ob_merged = _merge_onebot_config(
            read_json(ob_path, default=None), ws_url, profile.ws_reverse_token
        )
        atomic_write_json(ob_path, ob_merged, private=True)
        written.append(ob_path)

        # Merge webui.json (preserves existing theme/2FA/ipWhitelist)
        wu_path = cfg_dir / "webui.json"
        existing_wu = read_json(wu_path, default=None)
        wu_cfg: Dict[str, Any] = (
            copy.deepcopy(existing_wu) if isinstance(existing_wu, dict) else {}
        )
        wu_cfg["host"] = "0.0.0.0" if profile.deploy_mode == "docker" else "127.0.0.1"
        wu_cfg["port"] = int(profile.napcat_webui_port)
        wu_cfg.setdefault("token", profile.napcat_webui_token)
        wu_cfg.setdefault("loginRate", 10)
        if bot_qq:
            wu_cfg["autoLoginAccount"] = bot_qq
        wu_cfg.setdefault("disableWebUI", False)
        wu_cfg.setdefault("accessControlMode", "none")
        wu_cfg.setdefault("ipWhitelist", [])
        wu_cfg.setdefault("ipBlacklist", [])
        wu_cfg.setdefault("enableXForwardedFor", False)
        wu_cfg.setdefault("enable2FA", False)
        wu_cfg.setdefault("totpSecret", "")
        atomic_write_json(wu_path, wu_cfg, private=True)
        written.append(wu_path)

        if bot_qq:
            nc_qq_path = cfg_dir / f"napcat_{bot_qq}.json"
            nc_qq = copy.deepcopy(read_json(nc_qq_path, default=napcat_global_default))
            if not isinstance(nc_qq, dict):
                nc_qq = copy.deepcopy(napcat_global_default)
            nc_qq["autoTimeSync"] = True
            atomic_write_json(nc_qq_path, nc_qq, private=True)
            written.append(nc_qq_path)

            ob_qq_path = cfg_dir / f"onebot11_{bot_qq}.json"
            ob_qq = _merge_onebot_config(
                read_json(ob_qq_path, default=None), ws_url, profile.ws_reverse_token
            )
            atomic_write_json(ob_qq_path, ob_qq, private=True)
            written.append(ob_qq_path)

            proto_path = cfg_dir / f"napcat_protocol_{bot_qq}.json"
            atomic_write_json(proto_path, protocol_disabled, private=True)
            written.append(proto_path)

    # Safe Windows quick-login helper (validated path & digits-only QQ)
    if profile.deploy_mode == "native" and is_windows():
        nap_root = Path(profile.napcat_dir or (rt / "napcat")).resolve()
        if nap_root.is_dir() and is_safe_batch_path(str(nap_root)):
            quick_bat = nap_root / "start-napcat-dafeiyu.bat"
            qq_arg = f" {bot_qq}" if (bot_qq and is_valid_qq(bot_qq)) else ""
            content = (
                "@echo off\r\n"
                "chcp 65001 >nul\r\n"
                f'cd /d "{nap_root}"\r\n'
                "if exist NapCatWinBootMain.exe (\r\n"
                f"  .\\NapCatWinBootMain.exe{qq_arg}\r\n"
                ") else if exist napcat.bat (\r\n"
                "  call napcat.bat\r\n"
                ") else (\r\n"
                "  echo [ERROR] NapCatWinBootMain.exe or napcat.bat not found. Please finish NapCat setup first.\r\n"
                ")\r\n"
                "pause\r\n"
            )
            atomic_write_text(quick_bat, content, newline="")
            written.append(quick_bat)

    return written


def write_breeze_scripts(profile: UserProfile) -> List[Path]:
    """Generate shell-safe Windows (.cmd) and Linux (.sh) Breeze-TTS-2 start scripts."""
    if not profile.components.breeze:
        return []
    paths = resolve_breeze_paths(profile)
    paths["root"].mkdir(parents=True, exist_ok=True)
    paths["models_dir"].mkdir(parents=True, exist_ok=True)
    paths["voices_dir"].mkdir(parents=True, exist_ok=True)

    bind_host = bind_host_for_local_service(profile)
    port = int(profile.breeze_port)
    written: List[Path] = []

    if all(
        is_safe_batch_path(str(paths[k]))
        for k in ("bin_dir", "server", "model", "voices_dir")
    ):
        cmd_path = paths["root"] / "start-breeze.cmd"
        cmd_text = (
            "@echo off\r\n"
            "chcp 65001 >nul\r\n"
            f'cd /d "{paths["bin_dir"]}"\r\n'
            f'"{paths["server"]}" "{paths["model"]}" '
            f'--host {bind_host} --port {port} '
            f'--voices-dir "{paths["voices_dir"]}" --ws-port -1 --webui\r\n'
            "pause\r\n"
        )
        atomic_write_text(cmd_path, cmd_text, newline="")
        written.append(cmd_path)

    sh_path = paths["root"] / "start-breeze.sh"
    q_bin = shlex.quote(paths["bin_dir"].as_posix())
    q_srv = shlex.quote(paths["server"].as_posix())
    q_mod = shlex.quote(paths["model"].as_posix())
    q_vdir = shlex.quote(paths["voices_dir"].as_posix())
    q_host = shlex.quote(bind_host)
    sh_text = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f"cd {q_bin}\n"
        f'export LD_LIBRARY_PATH={q_bin}:"${{LD_LIBRARY_PATH:-}}"\n'
        f"exec {q_srv} {q_mod} --host {q_host} --port {port} "
        f"--voices-dir {q_vdir} --ws-port -1 --webui\n"
    )
    atomic_write_text(sh_path, sh_text, newline="\n", executable=True)
    written.append(sh_path)
    return written


def write_embedding_scripts(profile: UserProfile) -> List[Path]:
    """Generate shell-safe Windows (.cmd) and Linux (.sh) scripts for portable llama-server embedding."""
    if not (profile.components.ollama and profile.embedding_backend == "llama-server"):
        return []
    paths = resolve_embedding_paths(profile)
    paths["root"].mkdir(parents=True, exist_ok=True)
    paths["models_dir"].mkdir(parents=True, exist_ok=True)

    bind_host = bind_host_for_local_service(profile)
    port = int(profile.ollama_port)
    alias = (profile.ollama_model or "bge-m3").strip()
    written: List[Path] = []

    if all(
        is_safe_batch_path(str(paths[k]))
        for k in ("bin_dir", "server", "model")
    ):
        cmd_path = paths["root"] / "start-embedding.cmd"
        cmd_text = (
            "@echo off\r\n"
            "chcp 65001 >nul\r\n"
            f'cd /d "{paths["bin_dir"]}"\r\n'
            f'"{paths["server"]}" -m "{paths["model"]}" --alias {alias} '
            f"--embedding --pooling cls --host {bind_host} --port {port} "
            "-c 2048 -b 2048 -ub 2048\r\n"
            "pause\r\n"
        )
        atomic_write_text(cmd_path, cmd_text, newline="")
        written.append(cmd_path)

    sh_path = paths["root"] / "start-embedding.sh"
    q_bin = shlex.quote(paths["bin_dir"].as_posix())
    q_srv = shlex.quote(paths["server"].as_posix())
    q_mod = shlex.quote(paths["model"].as_posix())
    q_host = shlex.quote(bind_host)
    q_alias = shlex.quote(alias)
    sh_text = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f"cd {q_bin}\n"
        f'export LD_LIBRARY_PATH={q_bin}:"${{LD_LIBRARY_PATH:-}}"\n'
        f"exec {q_srv} -m {q_mod} --alias {q_alias} "
        f"--embedding --pooling cls --host {q_host} --port {port} "
        "-c 2048 -b 2048 -ub 2048\n"
    )
    atomic_write_text(sh_path, sh_text, newline="\n", executable=True)
    written.append(sh_path)
    return written


def comfyui_model_paths_yaml(profile: UserProfile) -> Path:
    """Return path to our managed ComfyUI model paths YAML (never overwrites user's extra_model_paths.yaml)."""
    rt = Path(profile.runtime_dir).resolve()
    return rt / "generated" / "dafeiyu_model_paths.yaml"


def write_comfyui_configs(profile: UserProfile) -> List[Path]:
    """Generate managed ComfyUI model paths YAML, shared model dirs, and shell-safe start scripts."""
    if not profile.components.comfyui:
        return []

    rt = Path(profile.runtime_dir).resolve()
    comfy_dir = Path(profile.comfyui_dir or (rt / "comfyui")).resolve()
    shared_dir = Path(profile.comfyui_shared_models_dir or (rt / "shared-models")).resolve()

    comfy_dir.mkdir(parents=True, exist_ok=True)
    for model in COMFY_MOSS_MODELS:
        (shared_dir / "models" / model["subdir"]).mkdir(parents=True, exist_ok=True)
    (shared_dir / "input").mkdir(parents=True, exist_ok=True)
    (shared_dir / "output").mkdir(parents=True, exist_ok=True)

    written: List[Path] = []
    yaml_text = (
        "# Managed by Dafeiyu Starter Kit — shared ComfyUI model directories\n"
        "dafeiyu_shared:\n"
        f"    base_path: {json.dumps(shared_dir.as_posix() + '/')}\n"
        '    diffusion_models: "models/diffusion_models"\n'
        '    text_encoders: "models/text_encoders"\n'
        '    vae: "models/vae"\n'
        '    checkpoints: "models/checkpoints"\n'
        '    loras: "models/loras"\n'
    )

    # Always write managed file used via --extra-model-paths-config
    managed_yaml = comfyui_model_paths_yaml(profile)
    atomic_write_text(managed_yaml, yaml_text, newline="\n")
    written.append(managed_yaml)

    # Only write extra_model_paths.yaml inside comfy_dir if absent or previously managed by us
    default_yaml = comfy_dir / "extra_model_paths.yaml"
    if not default_yaml.exists():
        atomic_write_text(default_yaml, yaml_text, newline="\n")
        written.append(default_yaml)
    else:
        try:
            head = default_yaml.read_text(encoding="utf-8", errors="replace")[:120]
            if head.startswith("# Managed by Dafeiyu Starter Kit"):
                atomic_write_text(default_yaml, yaml_text, newline="\n")
                written.append(default_yaml)
        except OSError:
            pass

    bind_host = bind_host_for_local_service(profile)
    port = int(profile.comfyui_port)
    py_exe = resolve_comfyui_python(profile)
    in_dir = shared_dir / "input"
    out_dir = shared_dir / "output"

    if all(
        is_safe_batch_path(str(p))
        for p in (comfy_dir, py_exe, in_dir, out_dir, managed_yaml)
    ):
        cmd_path = comfy_dir / "start-comfyui.cmd"
        cmd_text = (
            "@echo off\r\n"
            "chcp 65001 >nul\r\n"
            f'cd /d "{comfy_dir}"\r\n'
            f'"{py_exe}" main.py --listen {bind_host} --port {port} '
            f'--extra-model-paths-config "{managed_yaml}" '
            f'--input-directory "{in_dir}" '
            f'--output-directory "{out_dir}"\r\n'
            "pause\r\n"
        )
        atomic_write_text(cmd_path, cmd_text, newline="")
        written.append(cmd_path)

    sh_path = comfy_dir / "start-comfyui.sh"
    sh_text = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f"cd {shlex.quote(comfy_dir.as_posix())}\n"
        f"exec {shlex.quote(py_exe.as_posix())} main.py "
        f"--listen {shlex.quote(bind_host)} --port {port} "
        f"--extra-model-paths-config {shlex.quote(managed_yaml.as_posix())} "
        f"--input-directory {shlex.quote(in_dir.as_posix())} "
        f"--output-directory {shlex.quote(out_dir.as_posix())}\n"
    )
    atomic_write_text(sh_path, sh_text, newline="\n", executable=True)
    written.append(sh_path)
    return written


def write_docker_compose(profile: UserProfile) -> Optional[Path]:
    """Generate hardened Linux Docker Compose file with separate 0600 .env secrets."""
    if profile.deploy_mode != "docker":
        return None

    rt = Path(profile.runtime_dir).resolve()
    docker_dir = rt / "docker"
    ensure_private_dir(docker_dir)
    for sub in ("astrbot-data", "llbot-data", "llbot-qq", "napcat-config", "napcat-qq", "shared-media"):
        (docker_dir / sub).mkdir(parents=True, exist_ok=True)

    # Check if AstrBot dashboard password is already hashed in cmd_config.json
    existing_cmd = read_json(astrbot_data_dir(profile) / "cmd_config.json", default={})
    dash_existing = existing_cmd.get("dashboard") if isinstance(existing_cmd, dict) else None
    has_existing_hash = isinstance(dash_existing, dict) and bool(
        dash_existing.get("pbkdf2_password") or dash_existing.get("password")
    )

    # Store secrets in a separate 0600 .env file (never inline in docker-compose.yml)
    env_entries: List[str] = ["TZ=Asia/Shanghai"]
    bot_qq = profile.bot_qq.strip()
    if bot_qq and is_valid_qq(bot_qq):
        env_entries.append(f"NAPCAT_ACCOUNT={bot_qq}")
        env_entries.append(f"LLBOT_ACCOUNT={bot_qq}")
    if profile.components.llbot and profile.ws_reverse_token:
        env_entries.append(f"ONEBOT_WS_REVERSE_TOKEN={profile.ws_reverse_token}")
    if (not has_existing_hash) and profile.astrbot_initial_password:
        env_entries.append(
            f"ASTRBOT_DASHBOARD_INITIAL_PASSWORD={profile.astrbot_initial_password}"
        )
    env_file = docker_dir / ".env"
    atomic_write_text(env_file, "\n".join(env_entries) + "\n", newline="\n", private=True)

    llbot_port = int(profile.llbot_webui_port)
    nap_port = int(profile.napcat_webui_port)
    astr_port = int(profile.astrbot_port)
    ws_port = int(profile.ws_reverse_port)

    services_blocks: List[str] = []
    if profile.components.llbot:
        sign_cdn = "china" if profile.use_china_mirror else "cf"
        ll_mode = profile.llbot_mode or "native"
        ll_env = [
            "      - TZ=Asia/Shanghai",
            f"      - WEBUI_PORT={llbot_port}",
            f"      - LLBOT_WEBUI_PORT={llbot_port}",
            f"      - NTQQ_MODE={ll_mode}",
            f"      - NTQQ_SIGN_CDN={sign_cdn}",
            f'      - ONEBOT_WS_REVERSE_URL="ws://astrbot:{ws_port}/ws"',
            "      - ONEBOT_WS_REVERSE_TOKEN=${ONEBOT_WS_REVERSE_TOKEN}",
        ]
        if ll_mode == "native":
            ll_env.append("      - NTQQ_QQ_PATH=/opt/QQ/qq")
        if bot_qq and is_valid_qq(bot_qq):
            ll_env.append("      - NTQQ_ACCOUNT=${LLBOT_ACCOUNT}")

        cmd_parts = [f'"--plugin", {json.dumps(p)}' for p in LLBOT_PLUGINS]
        cmd_parts.append(f'"--ntqq-mode", {json.dumps(ll_mode)}')
        cmd_items = ", ".join(cmd_parts)

        raw_img = profile.llbot_docker_image.strip()
        use_native_build = (ll_mode == "native") and (
            raw_img in ("", LLBOT_DEFAULT_DOCKER_IMAGE, LLBOT_NATIVE_DOCKER_IMAGE)
        )
        if use_native_build:
            dockerfile_path = docker_dir / "Dockerfile.llbot-nativeqq"
            dockerfile_text = (
                "# Auto-generated by Dafeiyu Starter Kit — LLBot NativeQQ (official Linux QQ + LLBot)\n"
                "FROM node:24-bookworm-slim AS node-runtime\n"
                f"FROM {LLBOT_DEFAULT_DOCKER_IMAGE} AS llbot-src\n"
                "FROM debian:bookworm-slim\n"
                "ARG DEBIAN_FRONTEND=noninteractive\n"
                "RUN apt-get update && apt-get install -y --no-install-recommends \\\n"
                "    ca-certificates tzdata libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 \\\n"
                "    libcups2 libdrm2 libdbus-1-3 libxkbcommon0 libxcomposite1 \\\n"
                "    libxdamage1 libxfixes3 libxrandr2 libgbm1 libasound2 libgtk-3-0 \\\n"
                "    libxss1 libxtst6 libnotify4 libsecret-1-0 libxshmfence1 \\\n"
                "    xvfb dbus fonts-noto-cjk \\\n"
                "    && rm -rf /var/lib/apt/lists/*\n"
                "COPY linuxqq.deb /tmp/linuxqq.deb\n"
                "RUN apt-get update && apt-get install -y --no-install-recommends /tmp/linuxqq.deb \\\n"
                "    && rm -f /tmp/linuxqq.deb \\\n"
                "    && rm -rf /var/lib/apt/lists/*\n"
                "COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node\n"
                "COPY --from=llbot-src /app/llbot /app/llbot\n"
                "COPY --from=llbot-src /startup.sh /startup.sh\n"
                "RUN chmod +x /startup.sh\n"
                "WORKDIR /app/llbot\n"
                "ENV TZ=Asia/Shanghai\n"
                "ENV NTQQ_MODE=native\n"
                "ENV LLBOT_CONTAINER=1\n"
                'VOLUME ["/app/llbot/data", "/root/.config/QQ"]\n'
                'ENTRYPOINT ["/startup.sh"]\n'
                "CMD []\n"
            )
            atomic_write_text(dockerfile_path, dockerfile_text, newline="\n")
            image_block = (
                f"    image: {json.dumps(LLBOT_NATIVE_DOCKER_IMAGE)}\n"
                "    build:\n"
                '      context: "."\n'
                '      dockerfile: "Dockerfile.llbot-nativeqq"\n'
            )
        else:
            image_block = f"    image: {json.dumps(raw_img or LLBOT_DEFAULT_DOCKER_IMAGE)}\n"

        native_extras = (
            "    init: true\n"
            '    stop_grace_period: "30s"\n'
            if ll_mode == "native"
            else ""
        )
        ll_volumes = [
            '      - "./llbot-data:/app/llbot/data:rw"',
            '      - "./shared-media:/AstrBot/data/temp"',
        ]
        if ll_mode == "native":
            ll_volumes.insert(1, '      - "./llbot-qq:/root/.config/QQ:rw"')

        services_blocks.append(
            "  llbot:\n"
            + image_block
            + '    container_name: "dafeiyu-llbot"\n'
            + '    restart: "unless-stopped"\n'
            + native_extras
            + "    security_opt:\n"
            + '      - "no-new-privileges:true"\n'
            + f"    command: [{cmd_items}]\n"
            + "    environment:\n"
            + "\n".join(ll_env)
            + "\n"
            + "    ports:\n"
            + f'      - "127.0.0.1:{llbot_port}:{llbot_port}"\n'
            + "    volumes:\n"
            + "\n".join(ll_volumes)
            + "\n"
            + "    networks:\n"
            + "      - astrbot_network\n"
        )

    if profile.components.napcat:
        nap_env = ["      - TZ=Asia/Shanghai"]
        if bot_qq and is_valid_qq(bot_qq):
            nap_env.append("      - ACCOUNT=${NAPCAT_ACCOUNT}")
        services_blocks.append(
            "  napcat:\n"
            f"    image: {json.dumps(profile.napcat_docker_image.strip())}\n"
            '    container_name: "dafeiyu-napcat"\n'
            '    restart: "unless-stopped"\n'
            "    security_opt:\n"
            '      - "no-new-privileges:true"\n'
            "    environment:\n"
            + "\n".join(nap_env)
            + "\n"
            "    ports:\n"
            f'      - "127.0.0.1:{nap_port}:{nap_port}"\n'
            "    volumes:\n"
            '      - "./napcat-config:/app/napcat/config"\n'
            '      - "./napcat-qq:/app/.config/QQ"\n'
            '      - "./shared-media:/AstrBot/data/temp"\n'
            "    networks:\n"
            "      - astrbot_network\n"
        )

    if profile.components.astrbot:
        deps = [
            svc
            for svc, en in (("llbot", profile.components.llbot), ("napcat", profile.components.napcat))
            if en
        ]
        dep_block = (
            "    depends_on:\n" + "".join(f"      - {d}\n" for d in deps) if deps else ""
        )
        astr_env = ["      - TZ=Asia/Shanghai"]
        if not has_existing_hash and profile.astrbot_initial_password:
            astr_env.append(
                "      - ASTRBOT_DASHBOARD_INITIAL_PASSWORD=${ASTRBOT_DASHBOARD_INITIAL_PASSWORD}"
            )
        services_blocks.append(
            "  astrbot:\n"
            f"    image: {json.dumps(ASTRBOT_DOCKER_IMAGE)}\n"
            '    container_name: "dafeiyu-astrbot"\n'
            '    restart: "unless-stopped"\n'
            + dep_block
            + "    security_opt:\n"
            '      - "no-new-privileges:true"\n'
            "    environment:\n"
            + "\n".join(astr_env)
            + "\n"
            "    ports:\n"
            f'      - "127.0.0.1:{astr_port}:{astr_port}"\n'
            f'      - "127.0.0.1:{ws_port}:{ws_port}"\n'
            "    extra_hosts:\n"
            '      - "host.docker.internal:host-gateway"\n'
            "    volumes:\n"
            '      - "./astrbot-data:/AstrBot/data"\n'
            '      - "./shared-media:/AstrBot/data/temp"\n'
            "    networks:\n"
            "      - astrbot_network\n"
        )

    compose_text = (
        "# Generated by Dafeiyu Starter Kit — secrets stored separately in 0600 .env\n"
        "services:\n"
        + "\n".join(services_blocks)
        + "\nnetworks:\n"
        "  astrbot_network:\n"
        "    driver: bridge\n"
        "    ipam:\n"
        "      config:\n"
        f'        - subnet: "{DOCKER_BRIDGE_SUBNET}"\n'
        f'          gateway: "{DOCKER_BRIDGE_GATEWAY}"\n'
    )
    compose_path = docker_dir / "docker-compose.yml"
    atomic_write_text(compose_path, compose_text, newline="\n")
    return compose_path


def install_bundled_plugins(
    profile: UserProfile, *, overwrite: bool = False
) -> Tuple[List[str], List[str]]:
    """Install bundled plugins without replacing existing directories unless explicitly requested."""
    src_root = _first_existing(
        repo_root() / "config" / "custom-plugins",
        repo_root() / "assets" / "custom-plugins",
    )
    dst_root = astrbot_data_dir(profile) / "plugins"
    dst_root.mkdir(parents=True, exist_ok=True)
    copied: List[str] = []
    preserved: List[str] = []
    for name in BUNDLED_CUSTOM_PLUGINS:
        src = src_root / name
        if not src.is_dir():
            continue
        dst = dst_root / name
        if (dst.exists() or dst.is_symlink()) and not overwrite:
            preserved.append(name)
            continue

        stage_parent = Path(tempfile.mkdtemp(prefix=f".{name}.dafeiyu-stage-", dir=dst_root))
        stage = stage_parent / name
        backup: Optional[Path] = None
        try:
            shutil.copytree(
                src,
                stage,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.bak"),
            )
            if dst.exists() or dst.is_symlink():
                if not overwrite:
                    preserved.append(name)
                    continue
                backup = dst.with_name(f"{dst.name}.dafeiyu-backup")
                suffix = 1
                while backup.exists() or backup.is_symlink():
                    backup = dst.with_name(f"{dst.name}.dafeiyu-backup-{suffix}")
                    suffix += 1
                try:
                    os.replace(dst, backup)
                except OSError as exc:
                    warn(f"Could not back up existing plugin {dst}; leaving it unchanged: {exc}")
                    preserved.append(name)
                    continue

            try:
                os.replace(stage, dst)
            except OSError as install_exc:
                if backup is not None and (backup.exists() or backup.is_symlink()):
                    try:
                        os.replace(backup, dst)
                    except OSError as restore_exc:
                        raise RuntimeError(
                            f"Plugin install failed and the original directory could not be restored from {backup}: {restore_exc}"
                        ) from install_exc
                raise
            copied.append(name)
        finally:
            shutil.rmtree(stage_parent, ignore_errors=True)
    return copied, preserved


def ensure_moss_workflow_in_anima_plugin(profile: UserProfile) -> Optional[Path]:
    """Ensure moss_t2i_api.json exists inside astrbot_plugin_anima_master."""
    plugin_dir = astrbot_data_dir(profile) / "plugins" / "astrbot_plugin_anima_master"
    if not plugin_dir.is_dir():
        return None
    wf_dst = plugin_dir / "variants" / "moss" / "workflows" / "moss_t2i_api.json"
    if wf_dst.is_file():
        return wf_dst
    wf_src = _first_existing(
        repo_root() / "skill" / "dafeiyu-life" / "references" / "workflows" / "moss_t2i_api.json",
        repo_root() / "references" / "workflows" / "moss_t2i_api.json",
    )
    if wf_src.is_file():
        wf_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(wf_src, wf_dst)
        return wf_dst
    return None


def render_dafeiyu_persona(owner_qq: str) -> Tuple[str, List[str]]:
    """Load the 3,431-char 大肥鱼 persona and replace the owner QQ placeholder/marker safely."""
    personas_dir = _first_existing(
        repo_root() / "config" / "personas",
        repo_root() / "assets" / "personas",
    )
    sp_path = personas_dir / "大肥鱼.system_prompt.md"
    bd_path = personas_dir / "大肥鱼.begin_dialogs.json"

    system_prompt = sp_path.read_text(encoding="utf-8") if sp_path.is_file() else ""
    replacement = owner_qq.strip() if owner_qq.strip() else "<OWNER_QQ>"
    system_prompt = system_prompt.replace("<OWNER_QQ>", replacement)
    system_prompt = re.sub(
        r"(主人的\s*QQ\s*号是\s*)\d{5,12}",
        rf"\g<1>{replacement}",
        system_prompt,
    )

    begin_dialogs = read_json(bd_path, default=[])
    if not isinstance(begin_dialogs, list):
        begin_dialogs = []
    return system_prompt, begin_dialogs


def sync_persona_to_db(
    profile: UserProfile,
    *,
    force_update: bool = False,
) -> Tuple[bool, str]:
    """Export personalized 大肥鱼 prompt and insert (or force-update) into data_v4.db."""
    data_dir = astrbot_data_dir(profile)
    data_dir.mkdir(parents=True, exist_ok=True)

    system_prompt, begin_dialogs = render_dafeiyu_persona(profile.owner_qq)
    if not system_prompt:
        return False, "未找到仓库人设模板 config/personas/大肥鱼.system_prompt.md"

    ready_md = data_dir / "dafeiyu_persona_ready.md"
    atomic_write_text(ready_md, system_prompt, newline="\n")

    db_path = data_dir / "data_v4.db"
    if not db_path.is_file():
        return (
            False,
            f"已导出个性化人设到 {ready_md}；data_v4.db 尚未初始化（首次启动 AstrBot 后会自动写入，或运行 `python dafeiyu.py sync-persona`）。",
        )

    now_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    bd_json = json.dumps(begin_dialogs, ensure_ascii=False)

    con: Optional[sqlite3.Connection] = None
    try:
        con = sqlite3.connect(str(db_path), timeout=10.0)
        cur = con.cursor()
        tables = {
            row[0]
            for row in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "personas" not in tables:
            return (
                False,
                f"data_v4.db 尚未建表 personas（已导出到 {ready_md}，待 AstrBot 启动完成后重跑 sync-persona）。",
            )

        cols = [row[1] for row in cur.execute("PRAGMA table_info(personas)").fetchall()]
        existing = cur.execute(
            "SELECT 1 FROM personas WHERE persona_id = ?", (DEFAULT_PERSONA_ID,)
        ).fetchone()

        if existing:
            if not force_update:
                return True, f"人设「{DEFAULT_PERSONA_ID}」已存在，保留你的自定义内容（如需覆盖请运行 sync-persona）"
            set_parts = ["system_prompt = ?", "begin_dialogs = ?"]
            params: List[Any] = [system_prompt, bd_json]
            if "updated_at" in cols:
                set_parts.append("updated_at = ?")
                params.append(now_str)
            params.append(DEFAULT_PERSONA_ID)
            cur.execute(
                f"UPDATE personas SET {', '.join(set_parts)} WHERE persona_id = ?",
                params,
            )
            action = "更新"
        else:
            insert_cols = ["persona_id", "system_prompt", "begin_dialogs"]
            insert_vals: List[Any] = [DEFAULT_PERSONA_ID, system_prompt, bd_json]
            for optional_col, val in (
                ("tools", None),
                ("skills", None),
                ("custom_error_message", None),
                ("folder_id", None),
                ("sort_order", 0),
                ("created_at", now_str),
                ("updated_at", now_str),
            ):
                if optional_col in cols:
                    insert_cols.append(optional_col)
                    insert_vals.append(val)
            placeholders = ", ".join("?" for _ in insert_cols)
            cur.execute(
                f"INSERT INTO personas ({', '.join(insert_cols)}) VALUES ({placeholders})",
                insert_vals,
            )
            action = "写入"
        con.commit()
        return True, f"已{action}人设「{DEFAULT_PERSONA_ID}」到 {db_path} ({len(system_prompt)} 字)"
    except sqlite3.Error as exc:
        return False, f"写入 data_v4.db 失败（可能是权限或被容器锁定）: {exc}"
    finally:
        if con is not None:
            con.close()


def wire_all(
    profile: UserProfile,
    *,
    overwrite_plugins: bool = False,
    force_persona: bool = False,
) -> Dict[str, Any]:
    """Validate profile and run all auto-wiring steps idempotently."""
    errs = validate_profile(profile)
    if errs:
        raise ValueError("配置校验失败，拒绝写入:\n  - " + "\n  - ".join(errs))

    summary: Dict[str, Any] = {
        "written_files": [],
        "bundled_plugins": [],
        "preserved_plugins": [],
        "persona_synced": False,
        "persona_message": "",
    }
    data_dir = astrbot_data_dir(profile)
    data_dir.mkdir(parents=True, exist_ok=True)
    plugin_cfg_dir = data_dir / "config"
    plugin_cfg_dir.mkdir(parents=True, exist_ok=True)

    # 1. AstrBot cmd_config.json
    if profile.components.astrbot:
        cmd_cfg_path = data_dir / "cmd_config.json"
        if cmd_cfg_path.is_file():
            bak_path = data_dir / "cmd_config.json.dafeiyu.bak"
            if not bak_path.exists():
                try:
                    shutil.copy2(cmd_cfg_path, bak_path)
                except OSError:
                    pass
        existing = read_json(cmd_cfg_path, default=None)
        merged = build_astrbot_cmd_config(profile, existing_cfg=existing)
        atomic_write_json(cmd_cfg_path, merged, private=True)
        summary["written_files"].append(str(cmd_cfg_path))

        (
            summary["bundled_plugins"],
            summary["preserved_plugins"],
        ) = install_bundled_plugins(profile, overwrite=overwrite_plugins)

        if profile.components.comfyui:
            am_cfg_path = plugin_cfg_dir / "astrbot_plugin_anima_master_config.json"
            existing_am = read_json(am_cfg_path, default=None)
            atomic_write_json(
                am_cfg_path, build_anima_master_config(profile, existing_cfg=existing_am)
            )
            summary["written_files"].append(str(am_cfg_path))
            wf = ensure_moss_workflow_in_anima_plugin(profile)
            if wf:
                summary["written_files"].append(str(wf))

        if profile.components.ollama and profile.install_livingmemory:
            lm_cfg_path = plugin_cfg_dir / "astrbot_plugin_livingmemory_config.json"
            existing_lm = read_json(lm_cfg_path, default=None)
            atomic_write_json(
                lm_cfg_path, build_livingmemory_config(profile, existing_cfg=existing_lm)
            )
            summary["written_files"].append(str(lm_cfg_path))

        ok_persona, msg_persona = sync_persona_to_db(profile, force_update=force_persona)
        summary["persona_synced"] = ok_persona
        summary["persona_message"] = msg_persona

    # 2. QQ backend configs (LLBot and/or NapCat)
    for p in write_llbot_configs(profile):
        summary["written_files"].append(str(p))
    for p in write_napcat_configs(profile):
        summary["written_files"].append(str(p))

    # 3. Breeze & portable embedding scripts
    for p in write_breeze_scripts(profile):
        summary["written_files"].append(str(p))
    for p in write_embedding_scripts(profile):
        summary["written_files"].append(str(p))

    # 4. ComfyUI shared models & scripts
    for p in write_comfyui_configs(profile):
        summary["written_files"].append(str(p))

    # 5. Linux Docker Compose
    compose_path = write_docker_compose(profile)
    if compose_path:
        summary["written_files"].append(str(compose_path))

    return summary
