"""Unified CLI & interactive one-click wizard for Dafeiyu Starter Kit."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from .constants import (
    BREEZE_MODELS,
    EMBED_GGUF_MODELS,
    EMBEDDING_BACKENDS,
    HF_CHINA_MIRROR_HOST,
    HF_OFFICIAL_HOST,
    LLBOT_AUTH_URL,
    PYPI_CHINA_MIRROR_INDEX,
    PYPI_OFFICIAL_INDEX,
)
from .detect import detect_environment, format_env_report
from .doctor import format_doctor_report, run_doctor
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
    build_default_profile,
    format_profile_summary,
    load_profile,
    resolve_effective_runtime_dir,
    save_last_runtime_dir,
    save_profile,
    validate_profile,
)
from .supervisor import (
    check_service_health,
    format_status_table,
    get_status,
    start_services,
    stop_services,
)
from .utils import (
    default_runtime_dir,
    err,
    info,
    is_ascii_no_spaces,
    is_valid_qq,
    is_valid_voice_id,
    is_windows,
    ok,
    section,
    warn,
)
from .wiring import astrbot_data_dir, sync_persona_to_db, wire_all


def _prompt_text(prompt: str, default: str = "", *, secret: bool = False) -> str:
    suffix = (
        f" [{default}]"
        if default and not secret
        else (" [已设置，回车保留]" if default and secret else "")
    )
    full = f"{prompt}{suffix}: "
    try:
        val = getpass.getpass(full) if secret else input(full)
    except (EOFError, KeyboardInterrupt):
        print("")
        return default
    val = val.strip()
    return val if val else default


def _prompt_yes_no(prompt: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    try:
        raw = input(f"{prompt} ({hint}): ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("")
        return default
    if not raw:
        return default
    return raw in ("y", "yes", "1", "true")


def _set_qq_backend(profile: UserProfile, backend: str) -> None:
    b = backend.lower().strip()
    if b == "llbot":
        profile.qq_backend = "llbot"
        profile.components.llbot = True
        profile.components.napcat = False
    elif b == "napcat":
        profile.qq_backend = "napcat"
        profile.components.napcat = True
        profile.components.llbot = False


def _apply_profile_preset(profile: UserProfile, preset: str, env: EnvReport) -> None:
    p = preset.lower().strip()
    qq_b = profile.qq_backend if profile.qq_backend in ("llbot", "napcat") else env.recommended_qq_backend
    if p == "minimal":
        profile.components.astrbot = True
        _set_qq_backend(profile, qq_b)
        profile.components.nvidia_api = True
        profile.components.deepseek_api = False
        profile.components.breeze = False
        profile.components.comfyui = False
        profile.components.ollama = False
    elif p == "standard":
        profile.components.astrbot = True
        _set_qq_backend(profile, qq_b)
        profile.components.nvidia_api = True
        profile.components.breeze = True
        profile.components.comfyui = False
        profile.components.ollama = True
    elif p == "full-local":
        profile.components.astrbot = True
        _set_qq_backend(profile, qq_b)
        profile.components.nvidia_api = True
        profile.components.breeze = True
        profile.components.comfyui = True
        profile.components.ollama = True
    elif p == "auto":
        rec = set(env.recommended_components)
        profile.components.astrbot = True
        _set_qq_backend(profile, env.recommended_qq_backend)
        profile.components.nvidia_api = True
        profile.components.breeze = "breeze" in rec
        profile.components.comfyui = "comfyui" in rec
        profile.components.ollama = "ollama" in rec


def _sync_primary_llm(profile: UserProfile) -> None:
    if profile.components.deepseek_api and not profile.components.nvidia_api:
        profile.primary_llm = "deepseek"
    elif profile.components.nvidia_api and not profile.components.deepseek_api:
        profile.primary_llm = "nvidia"


def _apply_cli_overrides(profile: UserProfile, args: argparse.Namespace, env: EnvReport) -> None:
    if getattr(args, "profile", None):
        _apply_profile_preset(profile, args.profile, env)

    if getattr(args, "deploy_mode", None) and args.deploy_mode != "auto":
        profile.deploy_mode = args.deploy_mode

    if getattr(args, "qq_backend", None) and args.qq_backend != "auto":
        _set_qq_backend(profile, args.qq_backend)

    for attr, comp_attr in (
        ("astrbot", "astrbot"),
        ("llbot", "llbot"),
        ("napcat", "napcat"),
        ("nvidia_api", "nvidia_api"),
        ("deepseek_api", "deepseek_api"),
        ("breeze", "breeze"),
        ("comfyui", "comfyui"),
        ("ollama", "ollama"),
        ("embedding", "ollama"),
    ):
        val = getattr(args, attr, None)
        if val is not None:
            setattr(profile.components, comp_attr, bool(val))

    # Keep qq_backend aligned when user explicitly toggled --llbot or --napcat
    if getattr(args, "llbot", None) is True and getattr(args, "napcat", None) is None:
        profile.qq_backend = "llbot"
        profile.components.napcat = False
    elif getattr(args, "napcat", None) is True and getattr(args, "llbot", None) is None:
        profile.qq_backend = "napcat"
        profile.components.llbot = False

    if getattr(args, "mirror", None) is not None:
        profile.use_china_mirror = bool(args.mirror)
        profile.hf_host = HF_CHINA_MIRROR_HOST if profile.use_china_mirror else HF_OFFICIAL_HOST
        profile.pypi_index_url = (
            PYPI_CHINA_MIRROR_INDEX if profile.use_china_mirror else PYPI_OFFICIAL_INDEX
        )

    if getattr(args, "owner_qq", None):
        profile.owner_qq = args.owner_qq.strip()
    if getattr(args, "bot_qq", None):
        profile.bot_qq = args.bot_qq.strip()

    # Prefer environment variables for API keys & tokens (safer than argv)
    env_nv = (os.environ.get("NVIDIA_API_KEY") or "").strip()
    env_ds = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
    env_ll = (os.environ.get("LLBOT_AUTH_TOKEN") or "").strip()
    if env_nv and not profile.nvidia_api_key and profile.components.nvidia_api:
        profile.nvidia_api_key = env_nv
    if env_ds and not profile.deepseek_api_key and profile.components.deepseek_api:
        profile.deepseek_api_key = env_ds
    if env_ll and not profile.llbot_auth_token and profile.components.llbot:
        profile.llbot_auth_token = env_ll

    if getattr(args, "nvidia_key", None):
        warn("提示：通过命令行参数传递 Key 会在进程列表中可见，推荐改用环境变量 NVIDIA_API_KEY。")
        profile.nvidia_api_key = args.nvidia_key.strip()
        profile.components.nvidia_api = True
    if getattr(args, "deepseek_key", None):
        warn("提示：通过命令行参数传递 Key 会在进程列表中可见，推荐改用环境变量 DEEPSEEK_API_KEY。")
        profile.deepseek_api_key = args.deepseek_key.strip()
        profile.components.deepseek_api = True
    if getattr(args, "astrbot_dir", None):
        profile.astrbot_dir = str(Path(args.astrbot_dir).expanduser().resolve())
    if getattr(args, "llbot_dir", None):
        profile.llbot_dir = str(Path(args.llbot_dir).expanduser().resolve())
    if getattr(args, "llbot_mode", None):
        profile.llbot_mode = args.llbot_mode
    if getattr(args, "llbot_image", None):
        profile.llbot_docker_image = args.llbot_image.strip()
    if getattr(args, "qq_path", None):
        profile.qq_path = str(Path(args.qq_path).expanduser().resolve())
    if getattr(args, "skip_qq_download", False):
        profile.auto_download_qq = False

    if getattr(args, "primary_llm", None):
        profile.primary_llm = args.primary_llm
    else:
        _sync_primary_llm(profile)

    if getattr(args, "napcat_dir", None):
        profile.napcat_dir = str(Path(args.napcat_dir).expanduser().resolve())
    if getattr(args, "napcat_image", None):
        profile.napcat_docker_image = args.napcat_image.strip()
    if getattr(args, "comfyui_dir", None):
        profile.comfyui_dir = str(Path(args.comfyui_dir).expanduser().resolve())
    if getattr(args, "breeze_dir", None):
        profile.breeze_dir = str(Path(args.breeze_dir).expanduser().resolve())
    if getattr(args, "breeze_quant", None):
        profile.breeze_quant = args.breeze_quant
    if getattr(args, "voice_id", None):
        profile.breeze_voice_id = args.voice_id.strip()
    if getattr(args, "embedding_backend", None) and args.embedding_backend != "auto":
        profile.embedding_backend = args.embedding_backend
    if getattr(args, "embedding_quant", None):
        profile.embedding_quant = args.embedding_quant
    if getattr(args, "embedding_dir", None):
        profile.embedding_dir = str(Path(args.embedding_dir).expanduser().resolve())


def _rebase_default_component_dirs(profile: UserProfile, prev_rt: Path, new_rt: Path) -> None:
    """Rebase component paths that still pointed to prev_rt defaults onto new_rt."""
    profile.runtime_dir = str(new_rt)
    for attr, sub in (
        ("astrbot_dir", "astrbot"),
        ("llbot_dir", "llbot"),
        ("napcat_dir", "napcat"),
        ("breeze_dir", "breeze"),
        ("comfyui_dir", "comfyui"),
        ("comfyui_shared_models_dir", "shared-models"),
        ("embedding_dir", "embedding"),
    ):
        cur = getattr(profile, attr, "")
        if not cur or Path(cur).resolve() == (prev_rt / sub):
            setattr(profile, attr, str(new_rt / sub))


def _print_beginner_prep_card() -> None:
    section("开始前准备这 3 样（约 3 分钟，全程免费，无需装 Python / Git / Ollama）")
    print("  1) 你的主 QQ 号 + 一个机器人小号 QQ")
    print("     - 主 QQ：唯一管理员与白名单（防陌生人套话/越权）")
    print("     - 小号 QQ：启动后用手机 QQ 扫码登录即可")
    print("  2) NVIDIA 免费大模型 API Key（免绑卡，有效期选 Never）")
    print("     - 申请地址：https://build.nvidia.com/settings/api-keys")
    print("     - 暂时没申请也可先回车跳过，装完随时补填")
    print("  3) LLBot 免费 Auth Token（仅首次扫码登录 QQ 需要）")
    print(f"     - 申请地址：{LLBOT_AUTH_URL}")
    print("     - 可先回车跳过，启动后在自动弹出的浏览器页面里填写")
    print("")


def _apply_beginner_defaults(profile: UserProfile, env: EnvReport) -> None:
    """Configure a fast, beginner-friendly companion stack with zero heavy GPU downloads."""
    profile.components.astrbot = True
    qq_backend = (
        "napcat"
        if (env.existing.get("napcat") and env.existing["napcat"].found)
        else "llbot"
    )
    _set_qq_backend(profile, qq_backend)
    if profile.components.llbot:
        qq_found = bool(env.existing.get("qq") and env.existing["qq"].found and env.existing["qq"].path)
        if qq_found:
            profile.llbot_mode = "native"
            profile.qq_path = env.existing["qq"].path or profile.qq_path
        else:
            # Zero-UAC / zero-QQ-installer path for clean beginner PCs
            profile.llbot_mode = "direct"
    profile.components.nvidia_api = True
    profile.components.deepseek_api = False
    profile.primary_llm = "nvidia"
    profile.components.breeze = False
    profile.components.comfyui = False
    profile.components.ollama = True
    if not profile.embedding_backend:
        profile.embedding_backend = "llama-server"
    if env.os_name == "windows":
        profile.deploy_mode = "native"


def _beginner_configure(profile: UserProfile, env: EnvReport) -> Optional[UserProfile]:
    """Simplified 3-question beginner wizard with sensible zero-prereq defaults."""
    section(f"大肥鱼新手极速一键部署 v{__version__}")
    _print_beginner_prep_card()
    _apply_beginner_defaults(profile, env)

    # Ensure ASCII-only runtime_dir without spaces (common pitfall when unzipped on Chinese Desktop)
    prev_rt = Path(profile.runtime_dir or default_runtime_dir()).resolve()
    if not is_ascii_no_spaces(str(prev_rt)):
        suggested_rt = (
            Path("C:/dafeiyu-runtime") if is_windows() else (Path.home() / "dafeiyu-runtime")
        )
        warn(f"当前运行目录 {prev_rt} 含中文或空格，已建议改用纯英文目录：{suggested_rt}")
        rt_in = _prompt_text("安装与数据目录（推荐直接回车确认）", str(suggested_rt))
        new_rt = Path(rt_in.strip('"\'')).expanduser().resolve()
        _rebase_default_component_dirs(profile, prev_rt, new_rt)

    info(
        f"自动适配：{env.os_name}/{env.arch} | "
        f"镜像={'国内加速' if profile.use_china_mirror else '官方直连'} | "
        f"QQ 协议端={profile.qq_backend}"
        + (f" ({profile.llbot_mode})" if profile.components.llbot else "")
        + f" | 本地记忆={profile.embedding_backend} (bge-m3)"
    )
    print("")

    section("只需回答 3 个问题（不想现在填的可以直接回车跳过）")
    while True:
        owner = _prompt_text(
            "问题 1/3 — 你的主 QQ 号（唯一管理员与白名单，5-12 位数字）",
            profile.owner_qq,
        )
        if not owner or is_valid_qq(owner):
            profile.owner_qq = owner
            break
        warn("主 QQ 号须为 5-12 位纯数字（首位不能为 0），请重输或直接回车跳过。")

    while True:
        bot = _prompt_text(
            "问题 2/3 — 机器人小号 QQ（扫码用，可先回车留空）",
            profile.bot_qq,
        )
        if not bot or is_valid_qq(bot):
            profile.bot_qq = bot
            break
        warn("小号 QQ 须为 5-12 位纯数字（首位不能为 0），请重输或直接回车跳过。")

    profile.nvidia_api_key = _prompt_text(
        "问题 3/3 — NVIDIA 免费 API Key (nvapi-...，回车可先跳过)",
        profile.nvidia_api_key,
        secret=True,
    )

    if profile.components.llbot and not profile.llbot_auth_token:
        profile.llbot_auth_token = _prompt_text(
            "可选 — LLBot 免费 Auth Token（回车跳过，启动后在浏览器里填）",
            profile.llbot_auth_token,
            secret=True,
        )

    section("即将全自动安装以下组件（无需 Python / Git / Ollama）")
    print(f"  - 安装目录   : {profile.runtime_dir}")
    print("  - 大脑与人设 : AstrBot + 5 个内置修复插件 + 3431 字「大肥鱼」人设 + NVIDIA 免费大模型")
    if profile.components.llbot:
        mode_desc = (
            "无头直连模式（免装 QQ 客户端，启动后浏览器扫码即用）"
            if profile.llbot_mode == "direct"
            else "官方 QQ 客户端桥接模式"
        )
        print(f"  - QQ 协议端  : LLBot ({mode_desc})")
    else:
        print(f"  - QQ 协议端  : 复用本机已有 NapCat ({profile.napcat_dir})")
    if profile.embedding_backend == "llama-server":
        print("  - 长期记忆   : LivingMemory + 绿色版 llama-server + bge-m3 (~418 MB，免装 Ollama)")
    else:
        print("  - 长期记忆   : LivingMemory + 复用本机 Ollama bge-m3")
    print("  - 进阶提示   : 以后想加本地声音克隆 (Breeze) 或本地生图 (ComfyUI)，随时在主菜单选 [2] 即可")
    print("")
    if not _prompt_yes_no("确认现在开始全自动安装并连接？", default=True):
        return None
    return profile


def _interactive_configure(profile: UserProfile, env: EnvReport) -> UserProfile:
    section("大肥鱼一键启动包 — 交互式配置向导")
    print(format_env_report(env))

    section("第 1 步：确认运行目录与部署模式")
    prev_rt = Path(profile.runtime_dir or default_runtime_dir()).resolve()
    rt_input = _prompt_text("运行与安装根目录（建议纯英文无空格）", str(prev_rt))
    rt_path = Path(rt_input.strip('"\'')).expanduser().resolve()
    if not is_ascii_no_spaces(str(rt_path)):
        warn(f"目录 {rt_path} 包含中文或空格，NapCat/Breeze 可能异常，强烈建议更换纯英文目录。")
    _rebase_default_component_dirs(profile, prev_rt, rt_path)

    if env.os_name == "linux" and env.tools.get("docker") and env.tools["docker"].found:
        use_docker = _prompt_yes_no(
            "检测到 Linux Docker，使用 Docker Compose 部署 AstrBot + NapCat？(选 N 则裸机 uv 部署)",
            default=(profile.deploy_mode == "docker"),
        )
        profile.deploy_mode = "docker" if use_docker else "native"
    else:
        profile.deploy_mode = "native"

    profile.use_china_mirror = _prompt_yes_no(
        "开启中国大陆下载加速镜像 (hf-mirror.com / 阿里云 PyPI)？",
        default=profile.use_china_mirror,
    )
    profile.hf_host = HF_CHINA_MIRROR_HOST if profile.use_china_mirror else HF_OFFICIAL_HOST
    profile.pypi_index_url = (
        PYPI_CHINA_MIRROR_INDEX if profile.use_china_mirror else PYPI_OFFICIAL_INDEX
    )

    section("第 2 步：选择要本地部署并自动连接的组件（均可随时增减）")
    info(
        f"按本机环境自动推荐: {', '.join(env.recommended_components)} "
        f"(QQ 协议端推荐: {env.recommended_qq_backend})"
    )
    profile.components.astrbot = _prompt_yes_no("启用 AstrBot（机器人大脑核心）", default=True)
    enable_qq = _prompt_yes_no("启用 QQ OneBot v11 协议端（LLBot 或 NapCat）", default=profile.components.qq_enabled)
    if enable_qq:
        while True:
            backend_pick = _prompt_text(
                "选择 QQ 协议端 (llbot=官方活跃可自动下载 / napcat=复用本机已有或自备包)",
                profile.qq_backend or env.recommended_qq_backend,
            ).lower()
            if backend_pick in ("llbot", "napcat"):
                _set_qq_backend(profile, backend_pick)
                break
            warn("请输入 llbot 或 napcat。")
        if profile.components.llbot:
            mode_pick = _prompt_text(
                "LLBot 运行模式 (native=官方QQ客户端桥接[默认，可自动下载QQ] / direct=无头纯协议)",
                profile.llbot_mode or "native",
            ).lower()
            profile.llbot_mode = "direct" if mode_pick == "direct" else "native"
            if profile.llbot_mode == "native" and profile.deploy_mode == "native":
                detected_qq = (
                    env.existing["qq"].path
                    if (env.existing.get("qq") and env.existing["qq"].found and env.existing["qq"].path)
                    else ""
                )
                cur_qq = profile.qq_path or detected_qq
                if cur_qq:
                    info(f"已检测到官方 QQ 客户端: {cur_qq}")
                    qq_in = _prompt_text("官方 QQ 可执行文件路径（回车沿用已检测路径）", cur_qq)
                    profile.qq_path = str(Path(qq_in.strip('"\'')).expanduser().resolve()) if qq_in else cur_qq
                else:
                    profile.auto_download_qq = _prompt_yes_no(
                        "未检测到官方 QQNT，是否在部署时自动从腾讯官方下载安装并连接？",
                        default=profile.auto_download_qq,
                    )
    else:
        profile.components.llbot = False
        profile.components.napcat = False
    profile.components.nvidia_api = _prompt_yes_no(
        "启用 NVIDIA 免费 API（build.nvidia.com，nemotron-3-ultra-550b + 视觉模型，免绑卡）",
        default=profile.components.nvidia_api,
    )
    profile.components.deepseek_api = _prompt_yes_no(
        "同时配置 DeepSeek API（可作为主力或与 NVIDIA 互为备用）",
        default=profile.components.deepseek_api,
    )
    profile.components.breeze = _prompt_yes_no(
        f"启用 Breeze-TTS-2 本地声音克隆（约 3.3 GB 模型，端口 {profile.breeze_port}）",
        default=profile.components.breeze,
    )
    vram_hint = f"当前显存 {env.max_vram_gb:.1f} GB" if env.gpus else "未检测到独显"
    profile.components.comfyui = _prompt_yes_no(
        f"启用 ComfyUI + MOSS-Image 本地生图（需 ≥8 GB 显存、~12.1 GB 模型；{vram_hint}）",
        default=profile.components.comfyui,
    )
    profile.components.ollama = _prompt_yes_no(
        "启用本地向量记忆 (LivingMemory + bge-m3，默认绿色版 llama-server 仅约 420 MB，免装 Ollama)",
        default=profile.components.ollama,
    )
    if profile.components.ollama:
        while True:
            eb = _prompt_text(
                "本地向量引擎 (llama-server=免装绿色版[推荐] / ollama=复用本机Ollama)",
                profile.embedding_backend or "llama-server",
            ).lower()
            if eb in EMBEDDING_BACKENDS:
                profile.embedding_backend = eb
                break
            warn(f"请输入 {' 或 '.join(EMBEDDING_BACKENDS)}。")
        if profile.embedding_backend == "llama-server":
            while True:
                eq = _prompt_text(
                    "bge-m3 GGUF 量化档位 (q4_k_m 约418MB省内存 / q8_0 约605MB高精度 / fp16 约1.1GB)",
                    profile.embedding_quant or "q4_k_m",
                ).lower()
                if eq in EMBED_GGUF_MODELS:
                    profile.embedding_quant = eq
                    break
                warn(f"无效量化档位，请输入 {', '.join(EMBED_GGUF_MODELS)}。")

    section("第 3 步：填写 QQ 号与 API 密钥（仅保存在本机 gitignored 运行目录）")
    if profile.components.qq_enabled or profile.components.astrbot:
        while True:
            owner = _prompt_text(
                "你的主 QQ 号（机器人白名单与唯一管理员，可留空稍后填）", profile.owner_qq
            )
            if not owner or is_valid_qq(owner):
                profile.owner_qq = owner
                break
            warn("主人 QQ 号须为 5-12 位纯数字（首位不能为 0），请重新输入或回车留空。")

        while True:
            bot = _prompt_text(
                "机器人小号 QQ（用于自动配置 LLBot/NapCat，可留空）", profile.bot_qq
            )
            if not bot or is_valid_qq(bot):
                profile.bot_qq = bot
                break
            warn("小号 QQ 须为 5-12 位纯数字（首位不能为 0），请重新输入或回车留空。")

    if profile.components.llbot:
        info(f"LLBot 免费 Auth Token 申请：{LLBOT_AUTH_URL}（也可先留空，启动后在 WebUI 里填）")
        profile.llbot_auth_token = _prompt_text(
            "LLBot Auth Token（可留空稍后填）",
            profile.llbot_auth_token,
            secret=True,
        )

    if profile.components.nvidia_api:
        info("NVIDIA 免费 Key 申请：https://build.nvidia.com/settings/api-keys（有效期选 Never）")
        profile.nvidia_api_key = _prompt_text(
            "NVIDIA API Key (nvapi-...，可留空先完成安装)",
            profile.nvidia_api_key,
            secret=True,
        )

    if profile.components.deepseek_api:
        profile.deepseek_api_key = _prompt_text(
            "DeepSeek API Key (sk-...，可留空先完成安装)",
            profile.deepseek_api_key,
            secret=True,
        )
        profile.deepseek_model = _prompt_text("DeepSeek 模型名", profile.deepseek_model)

    if profile.components.nvidia_api and profile.components.deepseek_api:
        choice = _prompt_text("主用对话路线 (nvidia / deepseek)", profile.primary_llm).lower()
        profile.primary_llm = "deepseek" if choice == "deepseek" else "nvidia"
    else:
        _sync_primary_llm(profile)

    if profile.components.breeze:
        while True:
            q = _prompt_text(
                "Breeze 量化版本 (q8_0 推荐3.3GB / q6_k 2.9GB / q4_k 2.4GB)",
                profile.breeze_quant,
            )
            if q in BREEZE_MODELS:
                profile.breeze_quant = q
                break
            warn(f"无效量化档位，请输入 {', '.join(BREEZE_MODELS)}。")

        while True:
            vid = _prompt_text("Breeze 音色 ID（仅英文/数字/-/_）", profile.breeze_voice_id)
            if is_valid_voice_id(vid):
                profile.breeze_voice_id = vid
                break
            warn("音色 ID 仅允许英文字母、数字、'-'、'_'（最长 64 字符）。")

    return profile


def cmd_detect(args: argparse.Namespace) -> int:
    rt = resolve_effective_runtime_dir(args.runtime_dir)
    env = detect_environment(rt, skip_network=bool(args.skip_network))
    if args.json:
        print(json.dumps(env.to_dict(), ensure_ascii=False, indent=2))
    else:
        section("大肥鱼一键启动包 — 环境自动检测报告")
        print(format_env_report(env))
    return 0


def _report_preserved_bundled_plugins(summary: Dict[str, Any]) -> None:
    preserved = summary.get("preserved_plugins", [])
    if preserved:
        info(
            "Preserved existing bundled plugin directories: "
            + ", ".join(preserved)
            + ". Use --overwrite-bundled-plugins to replace; existing directories are backed up first."
        )


def cmd_setup(args: argparse.Namespace) -> int:
    rt = resolve_effective_runtime_dir(args.runtime_dir)
    env = detect_environment(rt, skip_network=bool(args.skip_network))
    profile = load_profile(rt) or build_default_profile(env, runtime_dir=rt)
    _apply_cli_overrides(profile, args, env)

    if getattr(args, "beginner", False) and args.non_interactive:
        _apply_beginner_defaults(profile, env)
        _apply_cli_overrides(profile, args, env)

    if not args.non_interactive:
        if getattr(args, "beginner", False):
            configured = _beginner_configure(profile, env)
            if configured is None:
                info("已取消部署，未做任何更改。")
                return 130
            profile = configured
        else:
            profile = _interactive_configure(profile, env)

    val_errs = validate_profile(profile)
    if val_errs:
        err("配置校验失败:\n  - " + "\n  - ".join(val_errs))
        return 2

    save_path = save_profile(profile)
    save_last_runtime_dir(Path(profile.runtime_dir))
    section("配置方案确认")
    print(format_profile_summary(profile))
    ok(f"配置已保存到本地私有目录: {save_path}")

    if args.config_only:
        section("仅生成并自动对齐配置 (--config-only)")
        wire_summary = wire_all(
            profile,
            overwrite_plugins=bool(getattr(args, "overwrite_bundled_plugins", False)),
        )
        ok(f"已生成/更新 {len(wire_summary['written_files'])} 个配置文件")
        _report_preserved_bundled_plugins(wire_summary)
        return 0

    download_models = not bool(args.skip_models)
    if (
        not args.non_interactive
        and not args.skip_models
        and not args.download_models
        and (profile.components.breeze or profile.components.comfyui)
    ):
        download_models = _prompt_yes_no(
            "是否现在自动下载所选本地大件模型 (Breeze ~3.3GB / ComfyUI MOSS ~12.1GB)？",
            default=True,
        )

    section("开始本地部署所选组件")
    nap_archive = (
        Path(args.napcat_archive).expanduser().resolve()
        if getattr(args, "napcat_archive", None)
        else None
    )
    embed_step_label = (
        "Embedding (llama-server)"
        if (profile.embedding_backend or "llama-server") == "llama-server"
        else "Ollama"
    )
    steps = [
        ("AstrBot", lambda: install_astrbot(profile, env)),
        ("LLBot", lambda: install_llbot(profile, env, non_interactive=bool(args.non_interactive))),
        ("NapCat", lambda: install_napcat(profile, env, napcat_archive=nap_archive)),
        ("Breeze-TTS-2", lambda: install_breeze(profile, env, download_models=download_models)),
        ("ComfyUI", lambda: install_comfyui(profile, env, download_models=download_models)),
        (
            embed_step_label,
            lambda: install_ollama(
                profile,
                env,
                pull_model=download_models,
                non_interactive=bool(args.non_interactive),
            ),
        ),
    ]

    all_ok = True
    for label, fn in steps:
        try:
            success, msg = fn()
            if success:
                ok(f"[{label}] {msg}")
            else:
                err(f"[{label}] {msg}")
                all_ok = False
        except Exception as exc:
            err(f"[{label}] 部署异常: {exc}")
            all_ok = False

    save_profile(profile)
    save_last_runtime_dir(Path(profile.runtime_dir))

    section("自动连接与配置对齐")
    wire_summary = wire_all(
        profile,
        overwrite_plugins=bool(getattr(args, "overwrite_bundled_plugins", False)),
    )
    ok(f"已自动写入/对齐 {len(wire_summary['written_files'])} 个配置文件")
    if wire_summary["bundled_plugins"]:
        ok(f"已同步内置插件: {', '.join(wire_summary['bundled_plugins'])}")
    _report_preserved_bundled_plugins(wire_summary)
    info(wire_summary["persona_message"])

    section("下一步")
    print(f"  1) 启动全部已启用服务 : python dafeiyu.py start  (已自动记住运行目录: {profile.runtime_dir})")
    print("  2) 全链路连通性体检   : python dafeiyu.py doctor")
    print(f"  3) AstrBot 管理后台   : http://127.0.0.1:{profile.astrbot_port} (账号: astrbot)")
    if profile.astrbot_initial_password:
        print("     首次登录初始密码已保存在运行目录 dafeiyu.profile.json 的 astrbot_initial_password 字段。")
    if profile.components.llbot:
        print(
            f"  4) LLBot WebUI ({profile.llbot_mode}): http://127.0.0.1:{profile.llbot_webui_port} "
            "(登录密码在 llbot/bin/llbot/data/webui_token.txt，打开后扫码登录 QQ 即可自动连上 AstrBot)"
        )
    return 0 if all_ok else 1


def _require_profile(args: argparse.Namespace) -> Optional[UserProfile]:
    rt = resolve_effective_runtime_dir(args.runtime_dir)
    profile = load_profile(rt)
    if not profile:
        msg = f"在 {rt} 未找到配置文件，请先运行 `python dafeiyu.py setup`。"
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "error": msg, "runtime_dir": str(rt)}, ensure_ascii=False, indent=2))
        else:
            err(msg)
        return None
    return profile


def cmd_connect(args: argparse.Namespace) -> int:
    profile = _require_profile(args)
    if not profile:
        return 1
    env = detect_environment(Path(profile.runtime_dir), skip_network=True)
    _apply_cli_overrides(profile, args, env)
    val_errs = validate_profile(profile)
    if val_errs:
        if args.json:
            print(json.dumps({"ok": False, "errors": val_errs}, ensure_ascii=False, indent=2))
        else:
            err("配置校验失败:\n  - " + "\n  - ".join(val_errs))
        return 2
    save_profile(profile)
    save_last_runtime_dir(Path(profile.runtime_dir))
    summary = wire_all(
        profile,
        overwrite_plugins=bool(getattr(args, "overwrite_bundled_plugins", False)),
    )
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        section("自动连接与配置对齐完成")
        ok(f"已同步 {len(summary['written_files'])} 个文件")
        for f in summary["written_files"]:
            print(f"  - {f}")
        _report_preserved_bundled_plugins(summary)
        info(summary["persona_message"])
    return 0


def _can_open_desktop_browser() -> bool:
    """Return True only when running interactively in a local desktop session (not SSH/headless/CI)."""
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_CLIENT") or os.environ.get("CI"):
        return False
    try:
        if not sys.stdout.isatty():
            return False
    except Exception:
        return False
    if is_windows() or sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _maybe_open_service_webuis(
    profile: UserProfile,
    results: Dict[str, Tuple[bool, str]],
    *,
    no_browser: bool = False,
) -> List[str]:
    """Print friendly WebUI access hints and auto-open browser tabs in desktop interactive runs."""
    targets: List[Tuple[str, str, str]] = []
    if results.get("llbot", (False, ""))[0]:
        ll_base = Path(profile.llbot_dir or (Path(profile.runtime_dir) / "llbot"))
        token_file = ll_base / "bin" / "llbot" / "data" / "webui_token.txt"
        targets.append(
            (
                "LLBot 扫码登录页",
                f"http://127.0.0.1:{profile.llbot_webui_port}",
                f"WebUI 密码见 {token_file}（用机器人小号 QQ 扫码登录即可自动连上 AstrBot）",
            )
        )
    elif results.get("napcat", (False, ""))[0]:
        targets.append(
            (
                "NapCat 扫码登录页",
                f"http://127.0.0.1:{profile.napcat_webui_port}",
                "打开后用机器人小号 QQ 扫码登录",
            )
        )

    if results.get("astrbot", (False, ""))[0]:
        pw_hint = (
            f"账号 astrbot，首次初始密码见 {Path(profile.runtime_dir) / 'dafeiyu.profile.json'} 的 astrbot_initial_password"
            if profile.astrbot_initial_password
            else "账号 astrbot"
        )
        targets.append(
            (
                "AstrBot 管理后台",
                f"http://127.0.0.1:{profile.astrbot_port}",
                pw_hint,
            )
        )

    if not targets:
        return []

    section("Web 控制台与扫码登录入口")
    for label, url, hint in targets:
        print(f"  - {label}: {url}")
        if hint:
            print(f"    提示: {hint}")

    if no_browser or not _can_open_desktop_browser():
        return []

    opened: List[str] = []
    for label, url, _ in targets:
        try:
            if webbrowser.open_new_tab(url):
                opened.append(url)
        except Exception:
            pass
    if opened:
        ok(f"已自动在默认浏览器中打开 {len(opened)} 个页面（如需禁用请加 --no-browser）")
    return opened


def cmd_start(args: argparse.Namespace) -> int:
    profile = _require_profile(args)
    if not profile:
        return 1
    # Only wire on start if explicitly requested (--rewire) or initial cmd_config.json is missing
    cmd_cfg_missing = profile.components.astrbot and not (
        astrbot_data_dir(profile) / "cmd_config.json"
    ).is_file()
    if getattr(args, "rewire", False) or cmd_cfg_missing:
        wire_all(profile, overwrite_plugins=False, force_persona=False)

    only = [x for x in (args.only or "").split(",") if x.strip()] if args.only else None
    section("一键启动大肥鱼服务栈")
    results = start_services(profile, only=only, wait_timeout=float(args.timeout))
    all_ok = all(ok_flag for ok_flag, _ in results.values()) if results else True
    print("")
    print(format_status_table(get_status(profile)))
    _maybe_open_service_webuis(
        profile,
        results,
        no_browser=bool(getattr(args, "no_browser", False)),
    )
    return 0 if all_ok else 1


def cmd_stop(args: argparse.Namespace) -> int:
    profile = _require_profile(args)
    if not profile:
        return 1
    only = [x for x in (args.only or "").split(",") if x.strip()] if args.only else None
    section("停止大肥鱼服务栈")
    results = stop_services(profile, only=only)
    return 0 if all(flag for flag, _ in results.values()) else 1


def cmd_status(args: argparse.Namespace) -> int:
    profile = _require_profile(args)
    if not profile:
        return 1
    statuses = get_status(profile)
    if args.json:
        print(json.dumps([s.to_dict() for s in statuses], ensure_ascii=False, indent=2))
    else:
        section("大肥鱼服务运行状态")
        print(format_status_table(statuses))
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    profile = _require_profile(args)
    if not profile:
        return 1
    results = run_doctor(profile, live_api=not bool(args.offline))
    if args.json:
        print(json.dumps([r.to_dict() for r in results], ensure_ascii=False, indent=2))
    else:
        section("大肥鱼全链路体检报告")
        print(format_doctor_report(results))
    has_fail = any(r.status == "FAIL" for r in results)
    return 1 if has_fail else 0


def cmd_clone_voice(args: argparse.Namespace) -> int:
    profile = _require_profile(args)
    if not profile:
        return 1
    ref_audio = Path(args.ref_audio.strip('"\'')).expanduser().resolve()
    success, msg = clone_breeze_voice(
        profile,
        ref_audio=ref_audio,
        ref_text=args.ref_text,
        voice_id=args.voice_id,
        description=args.description,
    )
    if not success:
        err(msg)
        return 1
    ok(msg)
    save_profile(profile)
    wire_all(profile, overwrite_plugins=False)
    ok(f"已同步更新 AstrBot TTS 音色配置为 '{profile.breeze_voice_id}'。")
    healthy, _ = check_service_health(profile, "breeze")
    if healthy:
        info("检测到 Breeze 正在运行，请重启以加载新音色：`python dafeiyu.py stop --only breeze && python dafeiyu.py start --only breeze`")
    return 0


def cmd_sync_persona(args: argparse.Namespace) -> int:
    profile = _require_profile(args)
    if not profile:
        return 1
    synced, msg = sync_persona_to_db(profile, force_update=True)
    if synced:
        ok(msg)
        return 0
    warn(msg)
    return 1


def cmd_web(args: argparse.Namespace) -> int:
    from .webui import serve_webui

    return serve_webui(
        host=str(getattr(args, "host", "127.0.0.1")),
        port=int(getattr(args, "port", 18520)),
        runtime_dir=getattr(args, "runtime_dir", None),
        open_browser=not bool(getattr(args, "no_browser", False)),
    )


def run_interactive_menu(runtime_dir: Optional[str] = None) -> int:
    """Friendly interactive menu shown when user double-clicks start.bat or runs ./start.sh."""
    while True:
        rt = resolve_effective_runtime_dir(runtime_dir)
        section(f"大肥鱼一键启动包 v{__version__} (Windows & Linux · 零前置软件)")
        existing = load_profile(rt)
        print(f"  当前运行目录: {rt} ({'已初始化' if existing else '未初始化'})")
        print("")
        print("  [1] 新手极速一键部署（推荐小白：免 Python/Git/Ollama，只问 3 个问题全自动完成）")
        print("  [2] 自定义高级部署向导（自由勾选 Breeze 语音 / ComfyUI 生图 / Docker / NapCat 等）")
        print("  [3] 一键启动全部已启用服务（启动后自动打开浏览器后台与扫码页）")
        print("  [4] 查看各服务运行状态")
        print("  [5] 全链路连通性体检（含 NVIDIA API / 向量记忆 / Breeze / ComfyUI 实测）")
        print("  [6] 重新对齐所有组件连接配置 (connect)")
        print("  [7] 克隆 Breeze 本地音色 (clone-voice)")
        print("  [8] 停止全部已托管服务")
        print("  [9] 自动检测环境（系统 / GPU / VC++ / 端口 / 镜像）")
        print("  [W] 启动大肥鱼 Web 可视化控制台（推荐：浏览器图形界面一站式管理）")
        print("  [0] 退出")
        print("")
        try:
            choice = input("请选择操作 [0-9/W]（推荐输入 W 打开图形界面，或 1 命令行部署）: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("")
            return 0

        if choice == "0":
            return 0
        if choice.lower() == "w":
            main(["web", "--runtime-dir", str(rt)])
            continue
        if choice == "1":
            rc = main(["setup", "--beginner", "--runtime-dir", str(rt)])
            new_rt = resolve_effective_runtime_dir(runtime_dir)
            if rc == 0 and load_profile(new_rt) and _prompt_yes_no(
                "部署已就绪！是否现在直接启动全部服务并自动打开浏览器后台与扫码页？",
                default=True,
            ):
                main(["start", "--runtime-dir", str(new_rt)])
        elif choice == "2":
            main(["setup", "--runtime-dir", str(rt)])
        elif choice == "3":
            main(["start", "--runtime-dir", str(rt)])
        elif choice == "4":
            main(["status", "--runtime-dir", str(rt)])
        elif choice == "5":
            main(["doctor", "--runtime-dir", str(rt)])
        elif choice == "6":
            main(["connect", "--runtime-dir", str(rt)])
        elif choice == "7":
            ref_wav = _prompt_text("参考录音 WAV 路径（4-15秒干净人声，可直接拖入）").strip('"\'')
            ref_txt = _prompt_text("录音逐字稿（必须与录音一字不差含标点）")
            vid = _prompt_text("音色名称（仅英文/数字/-/_）", "dafeiyu")
            if ref_wav and ref_txt:
                main(
                    [
                        "clone-voice",
                        "--runtime-dir",
                        str(rt),
                        "--ref-audio",
                        ref_wav,
                        "--ref-text",
                        ref_txt,
                        "--voice-id",
                        vid,
                    ]
                )
        elif choice == "8":
            main(["stop", "--runtime-dir", str(rt)])
        elif choice == "9":
            main(["detect", "--runtime-dir", str(rt)])
        else:
            warn("无效选项，请输入 0-9。")


def _add_toggle_flags(parser: argparse.ArgumentParser) -> None:
    for flag, dest, label in (
        ("astrbot", "astrbot", "AstrBot 核心"),
        ("llbot", "llbot", "LLBot (LuckyLilliaBot) QQ 协议端"),
        ("napcat", "napcat", "NapCat QQ 协议端（复用本机/自备包）"),
        ("nvidia-api", "nvidia_api", "NVIDIA 免费 API"),
        ("deepseek-api", "deepseek_api", "DeepSeek API"),
        ("breeze", "breeze", "Breeze-TTS-2 本地语音"),
        ("comfyui", "comfyui", "ComfyUI + MOSS-Image 本地生图"),
        ("ollama", "ollama", "本地向量记忆 (默认绿色版 llama-server + bge-m3)"),
        ("embedding", "embedding", "本地向量记忆 (--ollama 的别名)"),
    ):
        parser.add_argument(f"--{flag}", dest=dest, action="store_true", default=None, help=f"启用 {label}")
        parser.add_argument(f"--no-{flag}", dest=dest, action="store_false", default=None, help=f"关闭 {label}")

    parser.add_argument("--astrbot-dir", help="已有 AstrBot 安装目录")
    parser.add_argument("--qq-backend", choices=["auto", "llbot", "napcat"], default="auto", help="QQ 协议端后端选择")
    parser.add_argument("--llbot-dir", help="已有 LLBot 安装目录")
    parser.add_argument(
        "--llbot-mode",
        choices=["native", "direct"],
        help="LLBot 运行模式 (native=官方QQ客户端桥接[默认] / direct=无头纯协议)",
    )
    parser.add_argument("--llbot-image", help="Linux Docker 模式使用的 LLBot 镜像")
    parser.add_argument("--qq-path", help="LLBot native 模式使用的官方 QQ 可执行文件路径（留空自动检测/下载）")
    parser.add_argument(
        "--skip-qq-download",
        action="store_true",
        default=False,
        help="LLBot native 模式下跳过自动下载官方 QQNT",
    )

    parser.add_argument("--mirror", dest="mirror", action="store_true", default=None, help="强制启用国内加速镜像")
    parser.add_argument("--no-mirror", dest="mirror", action="store_false", default=None, help="关闭国内加速镜像")
    parser.add_argument("--profile", choices=["auto", "minimal", "standard", "full-local"], help="预设组件档位")
    parser.add_argument("--deploy-mode", choices=["auto", "native", "docker"], default="auto", help="部署模式")
    parser.add_argument("--owner-qq", help="主人 QQ 号（白名单与管理员）")
    parser.add_argument("--bot-qq", help="机器人小号 QQ")
    parser.add_argument("--nvidia-key", help="NVIDIA Free API Key（更推荐设置环境变量 NVIDIA_API_KEY）")
    parser.add_argument("--deepseek-key", help="DeepSeek API Key（更推荐设置环境变量 DEEPSEEK_API_KEY）")
    parser.add_argument("--primary-llm", choices=["nvidia", "deepseek"], help="主对话模型路线")
    parser.add_argument("--napcat-dir", help="已有 NapCat 安装目录")
    parser.add_argument("--napcat-image", help="Linux Docker 模式使用的 NapCat 镜像")
    parser.add_argument("--comfyui-dir", help="已有 ComfyUI 安装目录")
    parser.add_argument("--breeze-dir", help="已有 Breeze-TTS-2 安装目录")
    parser.add_argument("--breeze-quant", choices=["q8_0", "q6_k", "q4_k"], help="Breeze GGUF 量化档位")
    parser.add_argument("--voice-id", help="Breeze 音色 ID")
    parser.add_argument(
        "--embedding-backend",
        choices=["auto", "llama-server", "ollama"],
        default="auto",
        help="本地向量记忆后端 (llama-server=免装绿色版[默认] / ollama=使用本机Ollama)",
    )
    parser.add_argument(
        "--embedding-quant",
        choices=["q4_k_m", "q8_0", "fp16"],
        help="bge-m3 GGUF 量化档位 (q4_k_m 418MB / q8_0 605MB / fp16 1.1GB)",
    )
    parser.add_argument("--embedding-dir", help="本地绿色版 llama-server 向量目录")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dafeiyu",
        description="大肥鱼一键部署与启动包 (AstrBot + NapCat + NVIDIA + ComfyUI + Breeze + Ollama)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--runtime-dir", default=None, help="运行与安装根目录（默认 ./dafeiyu-runtime，建议纯英文无空格）")

    sub = parser.add_subparsers(dest="command")

    p_det = sub.add_parser("detect", help="自动检测本机系统、GPU/CUDA/Vulkan、软件环境、端口与镜像")
    p_det.add_argument("--runtime-dir", default=argparse.SUPPRESS, help="目标运行目录")
    p_det.add_argument("--json", action="store_true", help="输出 JSON 格式报告")
    p_det.add_argument("--skip-network", action="store_true", help="跳过公网镜像连通性探测")
    p_det.set_defaults(func=cmd_detect)

    p_set = sub.add_parser("setup", help="一键部署所选组件并自动对齐全部连接配置")
    p_set.add_argument("--runtime-dir", default=argparse.SUPPRESS, help="运行与安装根目录")
    p_set.add_argument("--beginner", action="store_true", help="新手 3 问极速模式（免 Python/Git/Ollama，默认轻量核心套件）")
    p_set.add_argument("--non-interactive", action="store_true", help="非交互模式（适合脚本与 AI Agent）")
    p_set.add_argument("--config-only", action="store_true", help="仅生成并对齐配置文件，不下载安装软件")
    p_set.add_argument(
        "--overwrite-bundled-plugins",
        action="store_true",
        help="显式替换已有内置插件目录（替换前自动保留备份）",
    )
    p_set.add_argument("--download-models", action="store_true", help="自动下载本地模型（Breeze / ComfyUI / bge-m3）")
    p_set.add_argument("--skip-models", action="store_true", help="跳过大模型权重下载")
    p_set.add_argument("--skip-network", action="store_true", help="跳过环境检测时的公网探活")
    p_set.add_argument("--napcat-archive", help="本机 NapCat OneKey 压缩包路径")
    _add_toggle_flags(p_set)
    p_set.set_defaults(func=cmd_setup)

    p_con = sub.add_parser("connect", help="幂等重新生成并自动对齐全部组件连接配置")
    p_con.add_argument("--runtime-dir", default=argparse.SUPPRESS, help="运行与安装根目录")
    p_con.add_argument("--json", action="store_true", help="输出 JSON")
    p_con.add_argument(
        "--overwrite-bundled-plugins",
        action="store_true",
        help="显式替换已有内置插件目录（替换前自动保留备份）",
    )
    _add_toggle_flags(p_con)
    p_con.set_defaults(func=cmd_connect)

    p_start = sub.add_parser("start", help="按依赖顺序一键启动全部已启用服务")
    p_start.add_argument("--runtime-dir", default=argparse.SUPPRESS, help="运行与安装根目录")
    p_start.add_argument("--only", help="仅启动指定服务，逗号分隔（如 ollama,breeze,comfyui,astrbot,napcat）")
    p_start.add_argument("--timeout", type=float, default=45.0, help="单个服务启动就绪等待超时(秒)")
    p_start.add_argument("--rewire", action="store_true", help="启动前强制重新对齐配置文件")
    p_start.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器管理后台与扫码页")
    p_start.set_defaults(func=cmd_start)

    p_stop = sub.add_parser("stop", help="停止已托管服务")
    p_stop.add_argument("--runtime-dir", default=argparse.SUPPRESS, help="运行与安装根目录")
    p_stop.add_argument("--only", help="仅停止指定服务，逗号分隔")
    p_stop.set_defaults(func=cmd_stop)

    p_st = sub.add_parser("status", help="查看各服务运行状态与端口探活")
    p_st.add_argument("--runtime-dir", default=argparse.SUPPRESS, help="运行与安装根目录")
    p_st.add_argument("--json", action="store_true", help="输出 JSON")
    p_st.set_defaults(func=cmd_status)

    p_doc = sub.add_parser("doctor", help="全链路连通性体检与配置对齐校验")
    p_doc.add_argument("--runtime-dir", default=argparse.SUPPRESS, help="运行与安装根目录")
    p_doc.add_argument("--offline", action="store_true", help="跳过公网 NVIDIA/DeepSeek 在线测活")
    p_doc.add_argument("--json", action="store_true", help="输出 JSON")
    p_doc.set_defaults(func=cmd_doctor)

    p_cv = sub.add_parser("clone-voice", help="使用 Breeze-TTS-2 从参考 WAV 克隆音色并自动绑定 AstrBot")
    p_cv.add_argument("--runtime-dir", default=argparse.SUPPRESS, help="运行与安装根目录")
    p_cv.add_argument("--ref-audio", required=True, help="参考 WAV 录音路径（4-15秒无噪人声）")
    p_cv.add_argument("--ref-text", required=True, help="与参考录音一字不差的逐字稿")
    p_cv.add_argument("--voice-id", default="dafeiyu", help="生成的音色名（仅英文/数字/-/_）")
    p_cv.add_argument("--description", default="大肥鱼克隆音色", help="音色描述")
    p_cv.set_defaults(func=cmd_clone_voice)

    p_sp = sub.add_parser("sync-persona", help="将 3431 字大肥鱼人设同步写入 AstrBot data_v4.db")
    p_sp.add_argument("--runtime-dir", default=argparse.SUPPRESS, help="运行与安装根目录")
    p_sp.set_defaults(func=cmd_sync_persona)

    p_web = sub.add_parser("web", help="启动本地 Web 可视化控制台（前后端一体化，免额外依赖）")
    p_web.add_argument("--runtime-dir", default=argparse.SUPPRESS, help="运行与安装根目录")
    p_web.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1，仅本机访问）")
    p_web.add_argument("--port", type=int, default=18520, help="监听端口（默认 18520）")
    p_web.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    p_web.set_defaults(func=cmd_web)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        return run_interactive_menu(runtime_dir=getattr(args, "runtime_dir", None))
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
