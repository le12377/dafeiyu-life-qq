"""Runtime profile persistence and strict validation (stored only in gitignored runtime_dir)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional

from .constants import (
    BREEZE_MODELS,
    DEEPSEEK_DEFAULT_API_BASE,
    DEEPSEEK_DEFAULT_MODEL,
    DEFAULT_PORTS,
    EMBED_GGUF_MODELS,
    EMBEDDING_BACKENDS,
    HF_CHINA_MIRROR_HOST,
    HF_OFFICIAL_HOST,
    LLBOT_DEFAULT_DOCKER_IMAGE,
    NAPCAT_DEFAULT_DOCKER_IMAGE,
    NVIDIA_API_BASE,
    NVIDIA_CHAT_MODEL,
    NVIDIA_VISION_MODEL,
    PYPI_CHINA_MIRROR_INDEX,
    PYPI_OFFICIAL_INDEX,
)
from .models import ComponentFlags, EnvReport, UserProfile
from .utils import (
    atomic_write_json,
    atomic_write_text,
    default_runtime_dir,
    ensure_private_dir,
    generate_strong_password,
    generate_token,
    has_control_chars,
    is_standalone_skill_layout,
    is_valid_docker_image,
    is_valid_ollama_model,
    is_valid_port,
    is_valid_qq,
    is_valid_voice_id,
    mask_secret,
    read_json,
    repo_root,
    validate_http_url,
    warn,
)

PROFILE_FILENAME = "dafeiyu.profile.json"
LAST_RUNTIME_FILENAME = "last_runtime.txt"


def profile_path(runtime_dir: Optional[Path] = None) -> Path:
    base = (runtime_dir or default_runtime_dir()).resolve()
    return base / PROFILE_FILENAME


def _last_runtime_pointer_path() -> Path:
    if is_standalone_skill_layout():
        return Path.home().resolve() / ".dafeiyu" / LAST_RUNTIME_FILENAME
    return repo_root().resolve() / ".dafeiyu" / LAST_RUNTIME_FILENAME


def save_last_runtime_dir(runtime_dir: Path) -> None:
    """Remember the most recently configured runtime_dir inside gitignored .dafeiyu/."""
    if os.environ.get("DAFEIYU_NO_REMEMBER_RUNTIME") == "1":
        return
    try:
        ptr = _last_runtime_pointer_path()
        ensure_private_dir(ptr.parent)
        atomic_write_text(ptr, str(runtime_dir.resolve()) + "\n", newline="\n")
    except OSError:
        # Repo root may be read-only; non-fatal
        pass


def load_last_runtime_dir() -> Optional[Path]:
    """Return the remembered runtime_dir only if it still contains a valid profile."""
    ptr = _last_runtime_pointer_path()
    if not ptr.is_file():
        return None
    try:
        raw = ptr.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if not raw:
        return None
    cand = Path(raw).expanduser()
    try:
        resolved = cand.resolve()
    except OSError:
        return None
    if (resolved / PROFILE_FILENAME).is_file():
        return resolved
    return None


def resolve_effective_runtime_dir(explicit_runtime_dir: Optional[str] = None) -> Path:
    """Resolve runtime_dir: explicit --runtime-dir > remembered last_runtime > default."""
    if explicit_runtime_dir:
        return Path(explicit_runtime_dir).expanduser().resolve()
    remembered = load_last_runtime_dir()
    if remembered is not None:
        return remembered
    return default_runtime_dir()


def _existing_or_default(env: EnvReport, comp: str, fallback: Path) -> str:
    ex = env.existing.get(comp)
    if ex and ex.found and ex.path:
        return ex.path
    return str(fallback)


def build_default_profile(
    env: EnvReport,
    *,
    runtime_dir: Optional[Path] = None,
) -> UserProfile:
    """Create a fresh UserProfile populated with smart defaults from EnvReport."""
    base_dir = runtime_dir if runtime_dir is not None else (
        Path(env.target_dir) if env.target_dir else default_runtime_dir()
    )
    rt = base_dir.resolve()
    rec = set(env.recommended_components)
    use_china = env.network.china_network_likely

    qq_backend = env.recommended_qq_backend if env.recommended_qq_backend in ("llbot", "napcat") else "llbot"

    # Prefer portable llama-server + bge-m3 GGUF unless user already has a live Ollama server
    ollama_port_status = env.ports.get("ollama")
    ollama_tool = env.tools.get("ollama")
    prefer_ollama = bool(
        ollama_tool
        and ollama_tool.found
        and ollama_port_status
        and ollama_port_status.detected_service == "ollama"
    )
    embedding_backend = "ollama" if prefer_ollama else "llama-server"
    embedding_quant = "q8_0" if env.ram_gb >= 8.0 else "q4_k_m"

    return UserProfile(
        runtime_dir=str(rt),
        deploy_mode=env.recommended_deploy_mode,
        use_china_mirror=use_china,
        hf_host=HF_CHINA_MIRROR_HOST if use_china else HF_OFFICIAL_HOST,
        pypi_index_url=PYPI_CHINA_MIRROR_INDEX if use_china else PYPI_OFFICIAL_INDEX,
        qq_backend=qq_backend,
        ws_reverse_token=generate_token(20),
        llbot_webui_token=generate_token(16),
        napcat_webui_token=generate_token(16),
        astrbot_initial_password=generate_strong_password(16),
        components=ComponentFlags(
            astrbot=True,
            llbot=(qq_backend == "llbot"),
            napcat=(qq_backend == "napcat"),
            nvidia_api="nvidia_api" in rec,
            deepseek_api=False,
            breeze="breeze" in rec,
            comfyui="comfyui" in rec,
            ollama="ollama" in rec,
        ),
        primary_llm="nvidia",
        nvidia_api_base=NVIDIA_API_BASE,
        nvidia_chat_model=NVIDIA_CHAT_MODEL,
        nvidia_vision_model=NVIDIA_VISION_MODEL,
        deepseek_api_base=DEEPSEEK_DEFAULT_API_BASE,
        deepseek_model=DEEPSEEK_DEFAULT_MODEL,
        astrbot_port=DEFAULT_PORTS["astrbot_dashboard"],
        ws_reverse_port=DEFAULT_PORTS["astrbot_ws_reverse"],
        llbot_webui_port=DEFAULT_PORTS["llbot_webui"],
        napcat_webui_port=DEFAULT_PORTS["napcat_webui"],
        breeze_port=DEFAULT_PORTS["breeze_tts"],
        comfyui_port=DEFAULT_PORTS["comfyui"],
        ollama_port=DEFAULT_PORTS["ollama"],
        astrbot_dir=_existing_or_default(env, "astrbot", rt / "astrbot"),
        llbot_dir=_existing_or_default(env, "llbot", rt / "llbot"),
        llbot_mode="native",
        llbot_docker_image=LLBOT_DEFAULT_DOCKER_IMAGE,
        qq_path=(
            env.existing["qq"].path
            if (env.existing.get("qq") and env.existing["qq"].found and env.existing["qq"].path)
            else ""
        ),
        auto_download_qq=True,
        napcat_dir=_existing_or_default(env, "napcat", rt / "napcat"),
        napcat_docker_image=NAPCAT_DEFAULT_DOCKER_IMAGE,
        breeze_dir=_existing_or_default(env, "breeze", rt / "breeze"),
        breeze_quant=env.recommended_breeze_quant,
        comfyui_dir=_existing_or_default(env, "comfyui", rt / "comfyui"),
        comfyui_shared_models_dir=str(rt / "shared-models"),
        comfyui_pytorch_flavor=env.recommended_pytorch_flavor,
        embedding_backend=embedding_backend,
        embedding_dir=_existing_or_default(env, "embedding", rt / "embedding"),
        embedding_quant=embedding_quant,
    )


def validate_profile(profile: UserProfile) -> List[str]:
    """Validate profile fields strictly against injection, traversal, and malformed values."""
    errors: List[str] = []

    if profile.deploy_mode not in ("native", "docker"):
        errors.append(f"不支持的 deploy_mode: {profile.deploy_mode}")
    if profile.qq_backend not in ("llbot", "napcat"):
        errors.append(f"不支持的 qq_backend: {profile.qq_backend}")
    if profile.llbot_mode not in ("direct", "native"):
        errors.append(f"不支持的 llbot_mode: {profile.llbot_mode} (可选: direct / native)")
    if profile.primary_llm not in ("nvidia", "deepseek"):
        errors.append(f"不支持的 primary_llm: {profile.primary_llm}")
    if profile.embedding_backend not in EMBEDDING_BACKENDS:
        errors.append(
            f"不支持的 embedding_backend: {profile.embedding_backend!r} (可选: {', '.join(EMBEDDING_BACKENDS)})"
        )
    if profile.embedding_quant not in EMBED_GGUF_MODELS:
        errors.append(
            f"不支持的 embedding_quant: {profile.embedding_quant!r} (可选: {', '.join(EMBED_GGUF_MODELS)})"
        )

    if profile.owner_qq.strip() and not is_valid_qq(profile.owner_qq.strip()):
        errors.append(f"主人 QQ 号格式非法（须为 5-12 位数字）: {profile.owner_qq!r}")
    if profile.bot_qq.strip() and not is_valid_qq(profile.bot_qq.strip()):
        errors.append(f"小号 QQ 格式非法（须为 5-12 位数字）: {profile.bot_qq!r}")
    for g in profile.guest_qqs:
        if g.strip() and not is_valid_qq(g.strip()):
            errors.append(f"访客 QQ 格式非法: {g!r}")

    if not is_valid_voice_id(profile.breeze_voice_id.strip()):
        errors.append(
            f"Breeze 音色 ID 非法（仅允许英文字母/数字/-/_，最长 64 字符）: {profile.breeze_voice_id!r}"
        )
    if profile.breeze_quant not in BREEZE_MODELS:
        errors.append(
            f"不支持的 Breeze 量化档位: {profile.breeze_quant!r} (可选: {', '.join(BREEZE_MODELS)})"
        )
    if profile.components.llbot and profile.deploy_mode == "docker":
        if not is_valid_docker_image(profile.llbot_docker_image.strip()):
            errors.append(f"LLBot Docker 镜像名非法: {profile.llbot_docker_image!r}")
    if profile.components.napcat and profile.deploy_mode == "docker":
        if not is_valid_docker_image(profile.napcat_docker_image.strip()):
            errors.append(f"NapCat Docker 镜像名非法: {profile.napcat_docker_image!r}")
    if profile.components.ollama and not is_valid_ollama_model(profile.ollama_model.strip()):
        errors.append(f"Ollama 模型名非法: {profile.ollama_model!r}")

    for port_field in (
        "astrbot_port",
        "ws_reverse_port",
        "llbot_webui_port",
        "napcat_webui_port",
        "breeze_port",
        "comfyui_port",
        "ollama_port",
    ):
        val = getattr(profile, port_field)
        if not is_valid_port(val):
            errors.append(f"端口 {port_field} 非法: {val!r} (须在 1-65535)")

    for url_field in ("nvidia_api_base", "deepseek_api_base", "hf_host", "pypi_index_url"):
        u = getattr(profile, url_field, "").strip()
        if u:
            try:
                validate_http_url(u)
            except ValueError as exc:
                errors.append(f"{url_field}: {exc}")

    for text_field in (
        "runtime_dir",
        "astrbot_dir",
        "llbot_dir",
        "qq_path",
        "napcat_dir",
        "breeze_dir",
        "comfyui_dir",
        "comfyui_shared_models_dir",
        "embedding_dir",
        "astrbot_initial_password",
        "ws_reverse_token",
        "llbot_auth_token",
        "llbot_webui_token",
        "napcat_webui_token",
    ):
        val = getattr(profile, text_field, "")
        if isinstance(val, str) and has_control_chars(val):
            errors.append(f"字段 {text_field} 包含非法控制字符或换行符")

    return errors


def load_profile(runtime_dir: Optional[Path] = None) -> Optional[UserProfile]:
    """Load an existing UserProfile from runtime_dir, or return None."""
    path = profile_path(runtime_dir)
    raw = read_json(path)
    if not isinstance(raw, dict):
        return None
    prof = UserProfile.from_dict(raw)
    if not prof.runtime_dir:
        prof.runtime_dir = str(path.parent)
    if not prof.ws_reverse_token:
        prof.ws_reverse_token = generate_token(20)
    if not prof.llbot_webui_token:
        prof.llbot_webui_token = generate_token(16)
    if not prof.napcat_webui_token:
        prof.napcat_webui_token = generate_token(16)
    if not prof.astrbot_initial_password:
        prof.astrbot_initial_password = generate_strong_password(16)
    return prof


def _is_inside_tracked_repo(rt: Path) -> bool:
    root = repo_root().resolve()
    try:
        rel = rt.resolve().relative_to(root)
    except ValueError:
        return False
    if not rel.parts:
        return True
    return rel.parts[0] not in ("dafeiyu-runtime", ".dafeiyu")


def save_profile(profile: UserProfile) -> Path:
    """Validate and save UserProfile with private permissions into runtime_dir."""
    errs = validate_profile(profile)
    if errs:
        raise ValueError("配置校验失败:\n  - " + "\n  - ".join(errs))

    rt = Path(profile.runtime_dir or default_runtime_dir()).resolve()
    profile.runtime_dir = str(rt)
    ensure_private_dir(rt)

    # Drop a protective .gitignore inside runtime_dir so live secrets can never be git-added
    rt_gitignore = rt / ".gitignore"
    if not rt_gitignore.exists():
        atomic_write_text(rt_gitignore, "*\n", newline="\n")

    if _is_inside_tracked_repo(rt):
        warn(
            f"运行目录 {rt} 位于 Git 仓库内且不在默认忽略目录 dafeiyu-runtime/ 下；"
            "已自动在其中写入 .gitignore，但仍建议改为 dafeiyu-runtime/ 或仓库外部路径。"
        )

    path = profile_path(rt)
    atomic_write_json(path, profile.to_dict(), private=True)
    return path


def format_profile_summary(profile: UserProfile) -> str:
    """Return a secret-masked summary suitable for terminal display."""
    c = profile.components
    embed_label = (
        f"本地向量记忆 (llama-server + bge-m3-{profile.embedding_quant.upper()})"
        if profile.embedding_backend == "llama-server"
        else f"Ollama + {profile.ollama_model or 'bge-m3'}"
    )
    enabled = [
        name
        for name, flag in (
            ("AstrBot", c.astrbot),
            ("LLBot (LuckyLilliaBot)", c.llbot),
            ("NapCat", c.napcat),
            ("NVIDIA Free API", c.nvidia_api),
            ("DeepSeek API", c.deepseek_api),
            ("Breeze-TTS-2", c.breeze),
            ("ComfyUI+MOSS", c.comfyui),
            (embed_label, c.ollama),
        )
        if flag
    ]
    lines = [
        f"运行目录      : {profile.runtime_dir}",
        f"部署模式      : {profile.deploy_mode} | QQ 协议端: {profile.qq_backend}",
        f"国内镜像加速  : {'开启' if profile.use_china_mirror else '关闭'} (HF={profile.hf_host})",
        f"已启用组件    : {', '.join(enabled) if enabled else '(无)'}",
        f"主人 QQ       : {profile.owner_qq or '<未填写>'}",
        f"小号 QQ       : {profile.bot_qq or '<未填写>'}",
        f"主模型路线    : {profile.primary_llm}",
        f"NVIDIA Key    : {mask_secret(profile.nvidia_api_key)}",
        f"DeepSeek Key  : {mask_secret(profile.deepseek_api_key)}",
        f"OneBot Token  : {mask_secret(profile.ws_reverse_token)} (AstrBot <-> QQ 协议端自动同步)",
        f"AstrBot 后台  : http://127.0.0.1:{profile.astrbot_port} (用户: astrbot)",
    ]
    if c.llbot:
        lines.append(
            f"LLBot WebUI   : http://127.0.0.1:{profile.llbot_webui_port} (模式={profile.llbot_mode}, Auth Token={mask_secret(profile.llbot_auth_token)})"
        )
        if profile.llbot_mode == "native":
            qq_desc = profile.qq_path or (
                "自动检测/官方自动下载安装" if profile.auto_download_qq else "<未指定>"
            )
            lines.append(f"官方 QQ 客户端: {qq_desc}")
    if c.breeze:
        lines.append(
            f"Breeze-TTS-2  : http://127.0.0.1:{profile.breeze_port} (量化={profile.breeze_quant}, 音色={profile.breeze_voice_id})"
        )
    if c.ollama:
        if profile.embedding_backend == "llama-server":
            lines.append(
                f"本地向量记忆  : http://127.0.0.1:{profile.ollama_port}/v1 "
                f"(引擎=llama-server 绿色版, 模型={profile.ollama_model}, 量化={profile.embedding_quant})"
            )
        else:
            lines.append(
                f"本地向量记忆  : http://127.0.0.1:{profile.ollama_port}/v1 "
                f"(引擎=Ollama, 模型={profile.ollama_model})"
            )
    if c.comfyui:
        lines.append(
            f"ComfyUI       : http://127.0.0.1:{profile.comfyui_port} (PyTorch={profile.comfyui_pytorch_flavor}, 共享模型={profile.comfyui_shared_models_dir})"
        )
    return "\n".join(lines)
