"""Constants, default ports, upstream endpoints, and model manifests."""

from __future__ import annotations

from typing import Dict, List, Tuple, TypedDict


class BreezeModelSpec(TypedDict):
    filename: str
    min_vram_gb: float
    approx_gb: float


class ComfyModelSpec(TypedDict):
    subdir: str
    filename: str
    hf_path: str
    approx_gb: float
    role: str


class EmbedModelSpec(TypedDict):
    filename: str
    approx_mb: int
    sha256: str
    min_ram_gb: float


DEFAULT_PORTS: Dict[str, int] = {
    "astrbot_dashboard": 6185,
    "astrbot_ws_reverse": 6199,
    "llbot_webui": 3080,
    "napcat_webui": 6099,
    "breeze_tts": 8137,
    "comfyui": 8188,
    "ollama": 11434,
}

# Deterministic private bridge network for Linux Docker Compose so host services
# bind to the Docker gateway IP instead of unauthenticated 0.0.0.0.
DOCKER_BRIDGE_SUBNET = "172.30.240.0/24"
DOCKER_BRIDGE_GATEWAY = "172.30.240.1"

# Upstream repositories & endpoints
ASTRBOT_REPO_URL = "https://github.com/AstrBotDevs/AstrBot.git"
ASTRBOT_DOCKER_IMAGE = "soulter/astrbot:v4.30.3"

# LLBot / LuckyLilliaBot (active OneBot v11 QQ adapter — default for fresh installs)
LLBOT_GITHUB_REPO = "LuckyLilliaDev/LuckyLilliaBot"
LLBOT_FALLBACK_TAG = "v9.0.11"
LLBOT_DEFAULT_DOCKER_IMAGE = "linyuchen/llbot:latest"
LLBOT_NATIVE_DOCKER_IMAGE = "dafeiyu-llbot-nativeqq:latest"
LLBOT_AUTH_URL = "https://auth.luckylillia.com"
LLBOT_PLUGINS: Tuple[str, ...] = (
    "@luckylillia-dev/plugin-nt-protocol",
    "@luckylillia-dev/plugin-onebot11",
)

# Official Tencent QQNT download sources for LLBot native mode (official QQ client bridge)
QQ_TRUSTED_URL_PREFIXES: Tuple[str, ...] = (
    "https://qqdl.gtimg.cn/qqfile/",
    "https://dldir1.qq.com/qqfile/",
    "https://dldir1v6.qq.com/qqfile/",
)
QQ_WIN_WINGET_ID = "Tencent.QQ.NT"
QQ_WIN_WINGET_PKGS_API = (
    "https://api.github.com/repos/microsoft/winget-pkgs/contents/manifests/t/Tencent/QQ/NT"
)
QQ_LINUX_AUR_PKGBUILD_URL = (
    "https://aur.archlinux.org/cgit/aur.git/plain/PKGBUILD?h=linuxqq"
)
QQ_FALLBACK_WIN_VERSION = "9.9.38.55173"
QQ_FALLBACK_WIN_URLS: Dict[str, Tuple[str, str]] = {
    "x64": (
        "https://qqdl.gtimg.cn/qqfile/QQNT/9.9.38/beta/8742bdc3/QQ9.9.38.55173_x64.exe",
        "210DA461038EED54D757084D74CC9BEE4A2F04CA4FBECAB91D332B0B3B627E45",
    ),
    "x86": (
        "https://qqdl.gtimg.cn/qqfile/QQNT/9.9.38/beta/8742bdc3/QQ9.9.38.55173_x86.exe",
        "72D7AAAC87BF143E57DF40DD050353C6D94CBA06172E789E88CE3938C63B1E60",
    ),
    "arm64": (
        "https://qqdl.gtimg.cn/qqfile/QQNT/9.9.38/beta/93682e04/QQ9.9.38.55173_arm64.exe",
        "4B51DF0F3DC76A243E41EDA3D333FB29AA26C8AC105EAAA86D7F357290C60CE9",
    ),
}
QQ_FALLBACK_LINUX_VERSION = "3.2.36-55123"
QQ_FALLBACK_LINUX_URLS: Dict[str, Tuple[str, str]] = {
    "amd64": (
        "https://qqdl.gtimg.cn/qqfile/QQNT/9.9.38/beta/c5991759/linuxqq_3.2.36-55123_amd64.deb",
        "19C52C9840FC68F4FAC0A5AC6E88E636C1310FB03CD5EF5F2FA5982C1D37D7C0"
        "D9F82B29D2419400C99E09CEE1B6A6C331353040E19FCD0BA76BD6973D8575BB",
    ),
    "arm64": (
        "https://qqdl.gtimg.cn/qqfile/QQNT/9.9.38/beta/c5991759/linuxqq_3.2.36-55123_arm64.deb",
        "6735C6D6BADCD09A134E4F898A31105975FBA2EB806F1A9450DDEAAE72E9CAB1"
        "01B43295A78980A7DFB6723E6E7C4087C431CEAD497A2835F719A18A09E53816",
    ),
}

# NapCatQQ archived its GitHub releases in Nov 2026; users may provide a local
# install, an archived zip, or a Docker mirror image.
NAPCAT_DEFAULT_DOCKER_IMAGE = "mlikiowa/napcat-docker:latest"
NAPCAT_COMMUNITY_DOCKER_MIRROR = "lmq8267/napcat:latest"

COMFYUI_REPO_URL = "https://github.com/comfyanonymous/ComfyUI.git"
ANIMA_MASTER_REPO_URL = "https://github.com/YayiMiko/anima-master.git"
LIVINGMEMORY_REPO_URL = (
    "https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory.git"
)

BREEZE_GITHUB_REPO = "HoppouAI/Breeze-TTS-2.cpp"
BREEZE_FALLBACK_TAG = "v0.1.7"
BREEZE_HF_REPO = "HoppouAI/Breeze-TTS-2.cpp"
BREEZE_MODELS: Dict[str, BreezeModelSpec] = {
    "q8_0": {
        "filename": "breeze-tts-2-q8_0.gguf",
        "min_vram_gb": 4.5,
        "approx_gb": 3.32,
    },
    "q6_k": {
        "filename": "breeze-tts-2-q6_k.gguf",
        "min_vram_gb": 3.5,
        "approx_gb": 2.9,
    },
    "q4_k": {
        "filename": "breeze-tts-2-q4_k.gguf",
        "min_vram_gb": 3.0,
        "approx_gb": 2.4,
    },
}

# Exact Comfy-Org/MOSS-Image model manifest matching anima_master & moss_t2i_api.json
COMFY_MOSS_HF_REPO = "Comfy-Org/MOSS-Image"
COMFY_MOSS_MODELS: List[ComfyModelSpec] = [
    {
        "subdir": "diffusion_models",
        "filename": "moss_image_sft_int8_convrot.safetensors",
        "hf_path": "diffusion_models/moss_image_sft_int8_convrot.safetensors",
        "approx_gb": 5.04,
        "role": "MOSS-Image SFT 主模型 (INT8 ConvRot)",
    },
    {
        "subdir": "text_encoders",
        "filename": "qwen3.5_9b_w4a8_gptq.safetensors",
        "hf_path": "text_encoders/qwen3.5_9b_w4a8_gptq.safetensors",
        "approx_gb": 6.84,
        "role": "Qwen3.5-9B 文本编码器 (W4A8 GPTQ)",
    },
    {
        "subdir": "vae",
        "filename": "flux2-vae_small.safetensors",
        "hf_path": "vae/flux2-vae_small.safetensors",
        "approx_gb": 0.23,
        "role": "FLUX2 Small VAE 解码器",
    },
]

# LLM provider defaults
NVIDIA_API_BASE = "https://integrate.api.nvidia.com/v1"
NVIDIA_CHAT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
NVIDIA_VISION_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
NVIDIA_CHAT_PROVIDER_ID = f"nvidia/{NVIDIA_CHAT_MODEL}"
NVIDIA_VISION_PROVIDER_ID = f"nvidia/{NVIDIA_VISION_MODEL}"

DEEPSEEK_DEFAULT_API_BASE = "https://api.deepseek.com/v1"
DEEPSEEK_DEFAULT_MODEL = "deepseek-chat"

# Local service provider IDs (matching repo's docs and plugin configs)
BREEZE_PROVIDER_ID = "大肥鱼语音-Breeze"
OLLAMA_EMBED_PROVIDER_ID = "大肥鱼记忆-本机"
OLLAMA_EMBED_MODEL = "bge-m3"
OLLAMA_EMBED_DIMS = 1024
DEFAULT_PERSONA_ID = "大肥鱼"
DEFAULT_ADAPTER_ID = "大肥鱼"
DEFAULT_VOICE_ID = "dafeiyu"

# Portable local embedding server (llama.cpp llama-server + bge-m3 GGUF; no Ollama install needed)
EMBEDDING_BACKENDS: Tuple[str, ...] = ("llama-server", "ollama")
LLAMA_CPP_GITHUB_REPO = "ggml-org/llama.cpp"
LLAMA_CPP_FALLBACK_TAG = "b13004"
EMBED_GGUF_HF_REPO = "gpustack/bge-m3-GGUF"
EMBED_GGUF_MODELSCOPE_REPO = "gpustack/bge-m3-GGUF"
MODELSCOPE_API_BASE = "https://modelscope.cn/api/v1/models"
EMBED_GGUF_MODELS: Dict[str, EmbedModelSpec] = {
    "q4_k_m": {
        "filename": "bge-m3-Q4_K_M.gguf",
        "approx_mb": 418,
        "sha256": "6D39681B26C61279AC1F82DB35A04A05009E94C415B51C858FF571489A82FC06",
        "min_ram_gb": 3.5,
    },
    "q8_0": {
        "filename": "bge-m3-Q8_0.gguf",
        "approx_mb": 605,
        "sha256": "950F4A8E5E19477A6D3C26D2F162233C20002C601F75E4B002E3239997821167",
        "min_ram_gb": 6.0,
    },
    "fp16": {
        "filename": "bge-m3-FP16.gguf",
        "approx_mb": 1104,
        "sha256": "DAEC91FFB5DD0C27411BD71F29932917C49CF529A641D0168496C3A501E3062C",
        "min_ram_gb": 8.0,
    },
}

# Bundled custom plugins in config/custom-plugins/
BUNDLED_CUSTOM_PLUGINS: Tuple[str, ...] = (
    "astrbot_plugin_tts_wav_fix",
    "astrbot_plugin_local_media_uri",
    "astrbot_plugin_meme_marker_fix",
    "astrbot_plugin_dafeiyu_clean",
    "astrbot_plugin_dafeiyu_signature",
)

# Public mirrors (China acceleration)
HF_OFFICIAL_HOST = "https://huggingface.co"
HF_CHINA_MIRROR_HOST = "https://hf-mirror.com"
PYPI_OFFICIAL_INDEX = "https://pypi.org/simple/"
PYPI_CHINA_MIRROR_INDEX = "https://mirrors.aliyun.com/pypi/simple/"
# Verified China GitHub download mirror prefixes (used only when use_china_mirror=True;
# release binaries must additionally pass SHA-256 verification against api.github.com digests)
GITHUB_CHINA_MIRROR_PREFIXES: Tuple[str, ...] = (
    "https://gh-proxy.org/",
    "https://hk.gh-proxy.org/",
    "https://ghproxy.vip/",
)

# PyTorch CUDA wheel index selection
PYTORCH_WHEEL_INDEXES: Dict[str, str] = {
    "cu128": "https://download.pytorch.org/whl/cu128",
    "cu126": "https://download.pytorch.org/whl/cu126",
    "cu124": "https://download.pytorch.org/whl/cu124",
    "cu121": "https://download.pytorch.org/whl/cu121",
    "cu118": "https://download.pytorch.org/whl/cu118",
    "rocm": "https://download.pytorch.org/whl/rocm6.2",
    "cpu": "https://download.pytorch.org/whl/cpu",
}

# Minimum resource thresholds (7.5 GB accounts for 8 GB laptop GPUs with BIOS reservation)
MIN_DISK_CORE_GB = 12.0
MIN_DISK_FULL_GB = 35.0
MIN_VRAM_COMFYUI_GB = 7.5
MIN_VRAM_BREEZE_Q8_GB = 4.5
MIN_VRAM_BREEZE_Q6_GB = 3.5
MIN_VRAM_BREEZE_Q4_GB = 3.0
MIN_GLIBC_BREEZE: Tuple[int, int] = (2, 35)
MIN_PYTHON_ASTRBOT: Tuple[int, int] = (3, 12)
MIN_WIN_MSVCP140: Tuple[int, int] = (14, 40)
VC_REDIST_WIN_URLS: Dict[str, str] = {
    "x64": "https://aka.ms/vs/17/release/vc_redist.x64.exe",
    "arm64": "https://aka.ms/vs/17/release/vc_redist.arm64.exe",
}
