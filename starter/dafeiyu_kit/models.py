"""Structured data models for environment detection and runtime profiles."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any, Dict, List, Optional


@dataclass
class GpuInfo:
    name: str
    vendor: str  # nvidia | amd | intel | unknown
    vram_mb: Optional[int] = None
    driver_version: Optional[str] = None
    cuda_version: Optional[str] = None
    source: str = ""

    @property
    def vram_gb(self) -> float:
        return round((self.vram_mb or 0) / 1024.0, 2)


@dataclass
class ToolInfo:
    name: str
    found: bool
    path: Optional[str] = None
    version: Optional[str] = None
    meets_requirement: bool = True
    note: str = ""


@dataclass
class PortStatus:
    service: str
    port: int
    in_use: bool
    detected_service: Optional[str] = None
    detail: str = ""


@dataclass
class ExistingInstall:
    component: str
    found: bool
    path: Optional[str] = None
    detail: str = ""


@dataclass
class NetworkProbe:
    china_network_likely: bool = False
    github_reachable: bool = False
    hf_official_reachable: bool = False
    hf_mirror_reachable: bool = False
    recommended_hf_host: str = "https://huggingface.co"
    recommended_pypi_index: str = "https://pypi.org/simple/"
    proxy_env_detected: Dict[str, str] = field(default_factory=dict)
    proxy_warnings: List[str] = field(default_factory=list)


@dataclass
class EnvReport:
    os_name: str  # windows | linux | darwin
    os_release: str
    arch: str
    distro: str = ""
    glibc_version: Optional[str] = None
    cpu_cores: int = 1
    ram_gb: float = 0.0
    target_dir: str = ""
    target_dir_ascii_ok: bool = True
    disk_free_gb: float = 0.0
    gpus: List[GpuInfo] = field(default_factory=list)
    vulkan_available: bool = False
    vulkan_detail: str = ""
    nvidia_container_runtime: bool = False
    vc_redist_ok: Optional[bool] = None
    tools: Dict[str, ToolInfo] = field(default_factory=dict)
    ports: Dict[str, PortStatus] = field(default_factory=dict)
    existing: Dict[str, ExistingInstall] = field(default_factory=dict)
    network: NetworkProbe = field(default_factory=NetworkProbe)
    recommended_deploy_mode: str = "native"  # native | docker
    recommended_qq_backend: str = "llbot"  # llbot | napcat
    recommended_components: List[str] = field(default_factory=list)
    recommended_pytorch_flavor: str = "cpu"
    recommended_breeze_quant: str = "q8_0"
    warnings: List[str] = field(default_factory=list)

    @property
    def best_nvidia_gpu(self) -> Optional[GpuInfo]:
        nvidia = [g for g in self.gpus if g.vendor == "nvidia"]
        if not nvidia:
            return None
        return max(nvidia, key=lambda g: g.vram_mb or 0)

    @property
    def max_vram_gb(self) -> float:
        if not self.gpus:
            return 0.0
        return max(g.vram_gb for g in self.gpus)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ComponentFlags:
    astrbot: bool = True
    llbot: bool = False
    napcat: bool = True
    nvidia_api: bool = True
    deepseek_api: bool = False
    breeze: bool = False
    comfyui: bool = False
    ollama: bool = False

    @property
    def qq_enabled(self) -> bool:
        return bool(self.llbot or self.napcat)


@dataclass
class UserProfile:
    schema_version: int = 1
    runtime_dir: str = ""
    deploy_mode: str = "native"  # native | docker
    docker_host_bind: str = ""  # empty = DOCKER_BRIDGE_GATEWAY in docker mode
    use_china_mirror: bool = False
    hf_host: str = "https://huggingface.co"
    pypi_index_url: str = "https://pypi.org/simple/"

    # QQ & security
    qq_backend: str = "llbot"  # llbot | napcat
    owner_qq: str = ""
    bot_qq: str = ""
    guest_qqs: List[str] = field(default_factory=list)
    ws_reverse_token: str = ""
    llbot_auth_token: str = ""
    llbot_webui_token: str = ""
    napcat_webui_token: str = ""
    astrbot_initial_password: str = ""

    # Components
    components: ComponentFlags = field(default_factory=ComponentFlags)

    # LLM providers
    primary_llm: str = "nvidia"  # nvidia | deepseek
    nvidia_api_key: str = ""
    nvidia_api_base: str = "https://integrate.api.nvidia.com/v1"
    nvidia_chat_model: str = "nvidia/nemotron-3-ultra-550b-a55b"
    nvidia_vision_model: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    deepseek_api_key: str = ""
    deepseek_api_base: str = "https://api.deepseek.com/v1"
    deepseek_model: str = "deepseek-chat"

    # Ports
    astrbot_port: int = 6185
    ws_reverse_port: int = 6199
    llbot_webui_port: int = 3080
    napcat_webui_port: int = 6099
    breeze_port: int = 8137
    comfyui_port: int = 8188
    ollama_port: int = 11434

    # Component paths & options
    astrbot_dir: str = ""
    llbot_dir: str = ""
    llbot_mode: str = "native"  # native | direct
    llbot_docker_image: str = "linyuchen/llbot:latest"
    qq_path: str = ""
    auto_download_qq: bool = True
    napcat_dir: str = ""
    napcat_docker_image: str = "mlikiowa/napcat-docker:latest"
    breeze_dir: str = ""
    breeze_quant: str = "q8_0"
    breeze_voice_id: str = "dafeiyu"
    comfyui_dir: str = ""
    comfyui_shared_models_dir: str = ""
    comfyui_pytorch_flavor: str = "auto"
    embedding_backend: str = "llama-server"  # llama-server | ollama
    embedding_dir: str = ""
    embedding_quant: str = "q4_k_m"  # q4_k_m | q8_0 | fp16
    ollama_model: str = "bge-m3"
    install_anima_master: bool = True
    install_livingmemory: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "UserProfile":
        defaults = cls()
        comp_raw = raw.get("components")
        if isinstance(comp_raw, dict):
            comp = ComponentFlags(
                astrbot=bool(comp_raw.get("astrbot", True)),
                llbot=bool(comp_raw.get("llbot", False)),
                napcat=bool(comp_raw.get("napcat", not bool(comp_raw.get("llbot", False)))),
                nvidia_api=bool(comp_raw.get("nvidia_api", True)),
                deepseek_api=bool(comp_raw.get("deepseek_api", False)),
                breeze=bool(comp_raw.get("breeze", False)),
                comfyui=bool(comp_raw.get("comfyui", False)),
                ollama=bool(comp_raw.get("ollama", False)),
            )
        else:
            comp = ComponentFlags()

        valid = {f.name for f in fields(cls)}
        kwargs: Dict[str, Any] = {"components": comp}
        for name in valid:
            if name == "components" or name not in raw:
                continue
            val = raw[name]
            default_val = getattr(defaults, name)
            if val is None:
                kwargs[name] = default_val
            elif isinstance(default_val, bool):
                kwargs[name] = bool(val)
            elif isinstance(default_val, int):
                try:
                    kwargs[name] = int(val)
                except (TypeError, ValueError):
                    kwargs[name] = default_val
            elif isinstance(default_val, str):
                kwargs[name] = str(val)
            elif isinstance(default_val, list):
                kwargs[name] = [str(x) for x in val] if isinstance(val, list) else list(default_val)
            else:
                kwargs[name] = val
        return cls(**kwargs)
