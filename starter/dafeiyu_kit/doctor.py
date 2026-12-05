"""End-to-end connection verifier & health diagnostics (`doctor`)."""

from __future__ import annotations

import sqlite3
import urllib.parse
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List

from .constants import (
    BUNDLED_CUSTOM_PLUGINS,
    COMFY_MOSS_MODELS,
    DEFAULT_ADAPTER_ID,
    DEFAULT_PERSONA_ID,
    LLBOT_AUTH_URL,
    LLBOT_DEFAULT_DOCKER_IMAGE,
    LLBOT_NATIVE_DOCKER_IMAGE,
    MIN_WIN_MSVCP140,
    OLLAMA_EMBED_DIMS,
)
from .detect import get_windows_dll_version, has_linux_libgomp
from .models import UserProfile
from .profile import validate_profile
from .utils import (
    http_get_json,
    http_post_json,
    http_probe,
    is_ascii_no_spaces,
    is_port_open,
    is_windows,
    read_json,
    redact_url,
    validate_http_url,
)
from .wiring import (
    astrbot_data_dir,
    bind_host_for_local_service,
    host_for_astrbot_to_local,
    resolve_breeze_paths,
    resolve_embedding_paths,
    resolve_llbot_paths,
    resolve_napcat_config_dir,
    resolve_qq_path,
)


@dataclass
class CheckResult:
    area: str
    name: str
    status: str  # PASS | WARN | FAIL | SKIP
    detail: str
    fix_hint: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _check_nvidia_api(profile: UserProfile, live_api: bool) -> List[CheckResult]:
    if not profile.components.nvidia_api:
        return [CheckResult("nvidia", "NVIDIA Free API", "SKIP", "未启用 NVIDIA API")]

    key = profile.nvidia_api_key.strip()
    if not key:
        return [
            CheckResult(
                "nvidia",
                "NVIDIA API Key",
                "WARN",
                "已启用 NVIDIA 路线但尚未填写 API Key",
                "访问 https://build.nvidia.com/settings/api-keys 免费申请（有效期选 Never），通过环境变量 NVIDIA_API_KEY 或 setup 填入。",
            )
        ]

    if not live_api:
        return [
            CheckResult(
                "nvidia",
                "NVIDIA API Key",
                "PASS",
                "已配置 NVIDIA API Key（跳过在线请求）",
            )
        ]

    url = profile.nvidia_api_base.rstrip("/") + "/models"
    try:
        validate_http_url(url)
        st, data = http_get_json(
            url,
            headers={"Authorization": f"Bearer {key}"},
            timeout=12.0,
        )
    except Exception as exc:
        return [
            CheckResult(
                "nvidia",
                "NVIDIA API 连通性",
                "FAIL",
                f"请求 {redact_url(url)} 异常: {exc}",
                "检查网络连接或代理配置。",
            )
        ]

    if st != 200 or not isinstance(data, dict):
        return [
            CheckResult(
                "nvidia",
                "NVIDIA API 连通性",
                "FAIL",
                f"GET {redact_url(url)} 返回 HTTP {st}",
                "请核对 nvapi- 密钥是否正确、未过期，并确保 build.nvidia.com 账号已完成验证。",
            )
        ]

    model_ids = {
        str(item.get("id", ""))
        for item in (data.get("data") or [])
        if isinstance(item, dict)
    }
    chat_ok = profile.nvidia_chat_model in model_ids
    vl_ok = profile.nvidia_vision_model in model_ids
    if chat_ok and vl_ok:
        return [
            CheckResult(
                "nvidia",
                "NVIDIA Free API 测活",
                "PASS",
                f"连通成功 ({len(model_ids)} 个可用模型，对话模型与视觉模型均在线)",
            )
        ]
    return [
        CheckResult(
            "nvidia",
            "NVIDIA Free API 测活",
            "WARN",
            f"接口连通 ({len(model_ids)} 个模型)，但 chat_ok={chat_ok}, vision_ok={vl_ok}",
            "如模型名有更新，可在 AstrBot 后台「模型供应商 -> 获取模型列表」刷新选择。",
        )
    ]


def _check_deepseek_api(profile: UserProfile, live_api: bool) -> List[CheckResult]:
    if not profile.components.deepseek_api:
        return [CheckResult("deepseek", "DeepSeek API", "SKIP", "未启用 DeepSeek API")]

    key = profile.deepseek_api_key.strip()
    if not key:
        return [
            CheckResult(
                "deepseek",
                "DeepSeek API Key",
                "WARN",
                "已启用 DeepSeek 路线但尚未填写 API Key",
                "前往 https://platform.deepseek.com 申请 Key 并通过 DEEPSEEK_API_KEY 或 setup 填入。",
            )
        ]
    if not live_api:
        return [
            CheckResult(
                "deepseek",
                "DeepSeek API Key",
                "PASS",
                "已配置 DeepSeek API Key（跳过在线请求）",
            )
        ]

    url = profile.deepseek_api_base.rstrip("/") + "/models"
    try:
        validate_http_url(url)
        st, _ = http_get_json(url, headers={"Authorization": f"Bearer {key}"}, timeout=10.0)
        if st == 200:
            return [
                CheckResult(
                    "deepseek",
                    "DeepSeek API 测活",
                    "PASS",
                    f"GET {redact_url(url)} 返回 200 OK",
                )
            ]
        return [
            CheckResult(
                "deepseek",
                "DeepSeek API 测活",
                "FAIL",
                f"GET {redact_url(url)} 返回 HTTP {st}",
                "核对 DeepSeek API Key、余额及 API Base。",
            )
        ]
    except Exception as exc:
        return [CheckResult("deepseek", "DeepSeek API 测活", "FAIL", f"请求异常: {exc}")]


def _check_astrbot_and_napcat(profile: UserProfile) -> List[CheckResult]:
    results: List[CheckResult] = []
    data_dir = astrbot_data_dir(profile)
    cmd_cfg = read_json(data_dir / "cmd_config.json", default=None)

    if not isinstance(cmd_cfg, dict):
        results.append(
            CheckResult(
                "astrbot",
                "AstrBot 配置文件",
                "FAIL",
                f"未找到或无法解析 {data_dir / 'cmd_config.json'}",
                "运行 `python dafeiyu.py connect` 生成并自动对齐配置。",
            )
        )
        return results

    results.append(CheckResult("astrbot", "AstrBot 配置文件", "PASS", str(data_dir / "cmd_config.json")))

    plugins_dir = data_dir / "plugins"
    missing_plugins = [p for p in BUNDLED_CUSTOM_PLUGINS if not (plugins_dir / p).is_dir()]
    if not missing_plugins:
        results.append(
            CheckResult(
                "astrbot",
                "5 个内置修复插件",
                "PASS",
                f"全部就绪 ({len(BUNDLED_CUSTOM_PLUGINS)}/5)",
            )
        )
    else:
        results.append(
            CheckResult(
                "astrbot",
                "5 个内置修复插件",
                "WARN",
                f"缺失: {', '.join(missing_plugins)}",
                "运行 `python dafeiyu.py connect` 自动补齐。",
            )
        )

    db_path = data_dir / "data_v4.db"
    if db_path.is_file():
        con = None
        try:
            con = sqlite3.connect(str(db_path), timeout=5.0)
            row = con.execute(
                "SELECT length(system_prompt) FROM personas WHERE persona_id = ?",
                (DEFAULT_PERSONA_ID,),
            ).fetchone()
            if row and row[0] > 100:
                results.append(
                    CheckResult("astrbot", "大肥鱼人设库", "PASS", f"已写入 data_v4.db ({row[0]} 字)")
                )
            else:
                results.append(
                    CheckResult(
                        "astrbot",
                        "大肥鱼人设库",
                        "WARN",
                        "data_v4.db 中尚未找到「大肥鱼」人设",
                        "运行 `python dafeiyu.py sync-persona` 一键写入。",
                    )
                )
        except Exception as exc:
            results.append(CheckResult("astrbot", "大肥鱼人设库", "WARN", f"读取失败: {exc}"))
        finally:
            if con is not None:
                con.close()
    else:
        results.append(
            CheckResult(
                "astrbot",
                "大肥鱼人设库",
                "WARN",
                "data_v4.db 尚未创建（AstrBot 首次启动后会生成）",
                "先运行 `python dafeiyu.py start`，启动后会自动同步人设。",
            )
        )

    dash_ok, dash_st = http_probe(f"http://127.0.0.1:{int(profile.astrbot_port)}/", timeout=2.0)
    ws_up = is_port_open("127.0.0.1", int(profile.ws_reverse_port), timeout=0.6)
    if dash_ok:
        results.append(
            CheckResult(
                "astrbot",
                "AstrBot 服务运行状态",
                "PASS",
                f"Dashboard :{profile.astrbot_port} (HTTP {dash_st}), OneBot WS :{profile.ws_reverse_port}={'监听中' if ws_up else '未监听'}",
            )
        )
    else:
        results.append(
            CheckResult(
                "astrbot",
                "AstrBot 服务运行状态",
                "WARN",
                f"Dashboard :{profile.astrbot_port} 未响应",
                "运行 `python dafeiyu.py start` 启动服务。",
            )
        )

    if profile.components.llbot:
        astr_plat = next(
            (p for p in (cmd_cfg.get("platform") or []) if isinstance(p, dict) and p.get("id") == DEFAULT_ADAPTER_ID),
            None,
        )
        astr_token = astr_plat.get("ws_reverse_token", "") if isinstance(astr_plat, dict) else ""
        astr_port = astr_plat.get("ws_reverse_port") if isinstance(astr_plat, dict) else None
        astr_enabled = bool(astr_plat.get("enable")) if isinstance(astr_plat, dict) else False

        ll_paths = resolve_llbot_paths(profile)
        ll_mode = profile.llbot_mode or "native"
        if profile.deploy_mode == "native":
            if ll_paths["exe"].is_file() or ll_paths["entry_js"].is_file():
                results.append(
                    CheckResult("llbot", "LLBot 主程序", "PASS", f"{ll_paths['root']} (模式={ll_mode})")
                )
            else:
                results.append(
                    CheckResult(
                        "llbot",
                        "LLBot 主程序",
                        "FAIL",
                        f"未找到 LLBot 安装 ({ll_paths['root']})",
                        "运行 `python dafeiyu.py setup --llbot` 自动下载安装。",
                    )
                )

            if ll_mode == "native":
                qq_exe = resolve_qq_path(profile)
                if qq_exe and Path(qq_exe).is_file():
                    results.append(
                        CheckResult("llbot", "官方 QQ 客户端 (NativeQQ)", "PASS", qq_exe)
                    )
                else:
                    results.append(
                        CheckResult(
                            "llbot",
                            "官方 QQ 客户端 (NativeQQ)",
                            "FAIL",
                            f"未找到官方 QQ 客户端 ({qq_exe or '未检测到'})",
                            "运行 `python dafeiyu.py setup --llbot` 自动下载官方 QQNT，或用 `--qq-path <QQ路径>` 指定。",
                        )
                    )
        elif ll_mode == "native":
            docker_dir = Path(profile.runtime_dir).resolve() / "docker"
            raw_img = profile.llbot_docker_image.strip()
            custom_img = bool(
                raw_img and raw_img not in (LLBOT_DEFAULT_DOCKER_IMAGE, LLBOT_NATIVE_DOCKER_IMAGE)
            )
            if custom_img:
                results.append(
                    CheckResult("llbot", "官方 QQ 容器镜像 (NativeQQ)", "PASS", raw_img)
                )
            elif (docker_dir / "Dockerfile.llbot-nativeqq").is_file() and (
                docker_dir / "linuxqq.deb"
            ).is_file():
                results.append(
                    CheckResult(
                        "llbot",
                        "官方 QQ 容器镜像 (NativeQQ)",
                        "PASS",
                        f"已就位 Dockerfile.llbot-nativeqq + linuxqq.deb ({LLBOT_NATIVE_DOCKER_IMAGE})",
                    )
                )
            else:
                results.append(
                    CheckResult(
                        "llbot",
                        "官方 QQ 容器镜像 (NativeQQ)",
                        "WARN",
                        "Docker native 模式缺少 linuxqq.deb 或 Dockerfile.llbot-nativeqq",
                        "运行 `python dafeiyu.py setup --llbot --deploy-mode docker` 自动下载官方 Linux QQ 并生成构建文件。",
                    )
                )

        if ll_mode == "native":
            nq_file = ll_paths["data_dir"] / "nativeqq_config.json"
            if nq_file.is_file():
                results.append(
                    CheckResult("llbot", "NativeQQ 桥接配置", "PASS", str(nq_file))
                )
            else:
                results.append(
                    CheckResult(
                        "llbot",
                        "NativeQQ 桥接配置",
                        "WARN",
                        f"未找到 {nq_file}",
                        "运行 `python dafeiyu.py connect` 自动生成 nativeqq_config.json。",
                    )
                )

        auth_file = ll_paths["data_dir"] / "auth_token.txt"
        if auth_file.is_file() and auth_file.read_text(encoding="utf-8", errors="replace").strip():
            results.append(CheckResult("llbot", "LLBot Auth Token", "PASS", "auth_token.txt 已就绪"))
        else:
            results.append(
                CheckResult(
                    "llbot",
                    "LLBot Auth Token",
                    "WARN",
                    "未配置 auth_token.txt（LLBot 登录 QQ 需要免费 Auth Token）",
                    f"前往 {LLBOT_AUTH_URL} 获取后，设置环境变量 LLBOT_AUTH_TOKEN 并运行 `python dafeiyu.py connect`，或在 WebUI 填入。",
                )
            )

        conn_file = ll_paths["data_dir"] / "dafeiyu_llbot_connection.json"
        conn = read_json(conn_file, default=None)
        if not isinstance(conn, dict):
            results.append(
                CheckResult(
                    "llbot",
                    "LLBot <-> AstrBot 连接对齐",
                    "FAIL",
                    f"未找到 LLBot 连接清单: {conn_file}",
                    "运行 `python dafeiyu.py connect` 重新生成并对齐。",
                )
            )
        else:
            ll_url = str(conn.get("ws_reverse_url", ""))
            ll_token = str(conn.get("ws_reverse_token", ""))
            parsed = urllib.parse.urlparse(ll_url)
            expected_host = "astrbot" if profile.deploy_mode == "docker" else "127.0.0.1"
            host_match = parsed.hostname in (expected_host, "localhost")
            port_match = parsed.port == astr_port
            token_match = bool(astr_token) and (astr_token == ll_token)
            if astr_enabled and token_match and port_match and host_match:
                results.append(
                    CheckResult(
                        "llbot",
                        "LLBot <-> AstrBot 连接对齐",
                        "PASS",
                        f"Token 完全一致，URL={ll_url}，模式={conn.get('ntqq_mode')}",
                    )
                )
            else:
                results.append(
                    CheckResult(
                        "llbot",
                        "LLBot <-> AstrBot 连接对齐",
                        "FAIL",
                        f"enabled={astr_enabled}, token_match={token_match}, host_match={host_match}, port_match={port_match}, url={ll_url}",
                        "运行 `python dafeiyu.py connect` 重新对齐。",
                    )
                )

        ll_ok, ll_st = http_probe(f"http://127.0.0.1:{int(profile.llbot_webui_port)}/", timeout=2.0)
        if ll_ok:
            results.append(
                CheckResult(
                    "llbot",
                    "LLBot WebUI 探活",
                    "PASS",
                    f"http://127.0.0.1:{profile.llbot_webui_port} (HTTP {ll_st})",
                )
            )
        else:
            results.append(
                CheckResult(
                    "llbot",
                    "LLBot WebUI 探活",
                    "WARN",
                    f"端口 :{profile.llbot_webui_port} 未运行",
                    "运行 `python dafeiyu.py start --only llbot` 启动后打开 WebUI 扫码登录 QQ。",
                )
            )

    if profile.components.napcat:
        astr_plat = next(
            (p for p in (cmd_cfg.get("platform") or []) if isinstance(p, dict) and p.get("id") == DEFAULT_ADAPTER_ID),
            None,
        )
        astr_token = astr_plat.get("ws_reverse_token", "") if isinstance(astr_plat, dict) else ""
        astr_port = astr_plat.get("ws_reverse_port") if isinstance(astr_plat, dict) else None
        astr_enabled = bool(astr_plat.get("enable")) if isinstance(astr_plat, dict) else False

        nap_cfg_dir = resolve_napcat_config_dir(profile)
        onebot_file = (
            nap_cfg_dir / f"onebot11_{profile.bot_qq}.json"
            if profile.bot_qq.strip()
            else nap_cfg_dir / "onebot11.json"
        )
        if not onebot_file.is_file():
            onebot_file = nap_cfg_dir / "onebot11.json"
        ob = read_json(onebot_file, default=None)
        if not isinstance(ob, dict):
            results.append(
                CheckResult(
                    "napcat",
                    "NapCat <-> AstrBot 连接对齐",
                    "FAIL",
                    f"未找到 NapCat OneBot 配置文件: {onebot_file}",
                    "运行 `python dafeiyu.py connect` 自动生成并同步。",
                )
            )
        else:
            clients = (ob.get("network") or {}).get("websocketClients") or []
            cli = next(
                (c for c in clients if isinstance(c, dict) and str(c.get("name", "")).lower() == "astrbot"),
                clients[0] if clients else {},
            )
            nap_token = str(cli.get("token", ""))
            nap_url = str(cli.get("url", ""))
            cli_enabled = bool(cli.get("enable"))
            parsed = urllib.parse.urlparse(nap_url)
            expected_host = "astrbot" if profile.deploy_mode == "docker" else "127.0.0.1"
            host_match = parsed.hostname in (expected_host, "localhost")
            port_match = parsed.port == astr_port
            token_match = bool(astr_token) and (astr_token == nap_token)
            if astr_enabled and cli_enabled and token_match and port_match and host_match:
                results.append(
                    CheckResult(
                        "napcat",
                        "NapCat <-> AstrBot 连接对齐",
                        "PASS",
                        f"Token 完全一致，URL={nap_url}，heartInterval={cli.get('heartInterval')}",
                    )
                )
            else:
                results.append(
                    CheckResult(
                        "napcat",
                        "NapCat <-> AstrBot 连接对齐",
                        "FAIL",
                        f"enabled={astr_enabled}/{cli_enabled}, token_match={token_match}, host_match={host_match}, port_match={port_match}, url={nap_url}",
                        "运行 `python dafeiyu.py connect` 重新对齐两边 Token、主机与端口。",
                    )
                )

    return results


def _probe_host_for_local(profile: UserProfile, port: int) -> tuple[str, bool]:
    """Return (reachable_host, docker_bridge_ok)."""
    if profile.deploy_mode == "docker":
        gw = bind_host_for_local_service(profile)
        if is_port_open(gw, port, timeout=0.6):
            return gw, True
        if is_port_open("127.0.0.1", port, timeout=0.6):
            return "127.0.0.1", False
        return "", False
    if is_port_open("127.0.0.1", port, timeout=0.6):
        return "127.0.0.1", True
    return "", True


def _check_breeze(profile: UserProfile) -> List[CheckResult]:
    if not profile.components.breeze:
        return [CheckResult("breeze", "Breeze-TTS-2", "SKIP", "未启用本地 Breeze-TTS-2")]

    results: List[CheckResult] = []
    paths = resolve_breeze_paths(profile)
    if paths["server"].is_file() and paths["model"].is_file():
        results.append(
            CheckResult(
                "breeze",
                "Breeze 程序与模型",
                "PASS",
                f"server={paths['server'].name}, model={paths['model'].name}",
            )
        )
    else:
        results.append(
            CheckResult(
                "breeze",
                "Breeze 程序与模型",
                "FAIL",
                f"server存在={paths['server'].is_file()}, model存在={paths['model'].is_file()}",
                "运行 `python dafeiyu.py setup --breeze --download-models` 补齐。",
            )
        )

    voice_file = paths["voices_dir"] / f"{profile.breeze_voice_id}.breeze"
    if voice_file.is_file():
        results.append(
            CheckResult("breeze", "克隆音色文件", "PASS", f"{voice_file.name} 已就绪")
        )
    else:
        results.append(
            CheckResult(
                "breeze",
                "克隆音色文件",
                "WARN",
                f"未找到 {voice_file.name}（AstrBot 调用该音色时会返回 404）",
                f'准备 4-15 秒干净 WAV 录音后运行: python dafeiyu.py clone-voice --ref-audio <wav> --ref-text "<逐字稿>" --voice-id {profile.breeze_voice_id}',
            )
        )

    host, docker_ok = _probe_host_for_local(profile, int(profile.breeze_port))
    if host:
        base = f"http://{host}:{int(profile.breeze_port)}"
        try:
            st, hdata = http_get_json(f"{base}/health", timeout=2.5)
            if st == 200 and isinstance(hdata, dict) and hdata.get("status") == "ok":
                vst, vdata = http_get_json(f"{base}/v1/voices", timeout=2.5)
                if vst != 200:
                    results.append(
                        CheckResult("breeze", "Breeze 服务探活", "WARN", f"/health OK 但 /v1/voices 返回 HTTP {vst}")
                    )
                else:
                    if isinstance(vdata, list):
                        voice_list = vdata
                    elif isinstance(vdata, dict):
                        voice_list = vdata.get("voices") or vdata.get("data") or []
                    else:
                        voice_list = []
                    v_ids = [
                        v.get("id") for v in voice_list if isinstance(v, dict) and v.get("id")
                    ]
                    has_voice = profile.breeze_voice_id in v_ids
                    status = "PASS" if (has_voice and docker_ok) else "WARN"
                    hint = ""
                    if not docker_ok:
                        hint = f"Docker 模式需要 Breeze 监听 {bind_host_for_local_service(profile)} 而非 127.0.0.1，请用 `python dafeiyu.py start --only breeze` 重启。"
                    elif not has_voice:
                        hint = f"未在运行服务中加载音色 '{profile.breeze_voice_id}'，克隆后重启 Breeze 即可。"
                    results.append(
                        CheckResult(
                            "breeze",
                            "Breeze 服务探活",
                            status,
                            f"/health OK (sample_rate={hdata.get('sample_rate')}), 已加载音色={v_ids}",
                            hint,
                        )
                    )
            else:
                results.append(CheckResult("breeze", "Breeze 服务探活", "FAIL", f"/health 返回 {st}"))
        except Exception as exc:
            results.append(CheckResult("breeze", "Breeze 服务探活", "FAIL", f"探活异常: {exc}"))
    else:
        results.append(
            CheckResult(
                "breeze",
                "Breeze 服务探活",
                "WARN",
                f"端口 :{profile.breeze_port} 未运行",
                "运行 `python dafeiyu.py start --only breeze` 启动。",
            )
        )
    return results


def _check_comfyui(profile: UserProfile) -> List[CheckResult]:
    if not profile.components.comfyui:
        return [CheckResult("comfyui", "ComfyUI 本地生图", "SKIP", "未启用本地 ComfyUI")]

    results: List[CheckResult] = []
    shared_dir = Path(
        profile.comfyui_shared_models_dir or (Path(profile.runtime_dir) / "shared-models")
    ).resolve()
    missing = [
        m["filename"]
        for m in COMFY_MOSS_MODELS
        if not (shared_dir / "models" / m["subdir"] / m["filename"]).is_file()
    ]
    if not missing:
        results.append(
            CheckResult("comfyui", "MOSS-Image 3 模型文件", "PASS", f"全部就绪 ({shared_dir})")
        )
    else:
        results.append(
            CheckResult(
                "comfyui",
                "MOSS-Image 3 模型文件",
                "WARN",
                f"缺失 {len(missing)}/3 个模型: {', '.join(missing)}",
                "运行 `python dafeiyu.py setup --comfyui --download-models` 自动下载。",
            )
        )

    am_cfg = read_json(
        astrbot_data_dir(profile) / "config" / "astrbot_plugin_anima_master_config.json",
        default=None,
    )
    if isinstance(am_cfg, dict):
        conn = am_cfg.get("anima_master_comfyui_connection") or {}
        url = str(conn.get("comfyui_base_url", ""))
        parsed = urllib.parse.urlparse(url)
        expected_host = host_for_astrbot_to_local(profile)
        if parsed.port == int(profile.comfyui_port) and parsed.hostname in (
            expected_host,
            "127.0.0.1",
            "localhost",
            "host.docker.internal",
        ):
            results.append(
                CheckResult("comfyui", "anima_master 插件对齐", "PASS", f"comfyui_base_url={url}")
            )
        else:
            results.append(
                CheckResult(
                    "comfyui",
                    "anima_master 插件对齐",
                    "FAIL",
                    f"插件配置地址 ({url}) 与 ComfyUI {expected_host}:{profile.comfyui_port} 不一致",
                    "运行 `python dafeiyu.py connect` 重新对齐。",
                )
            )
    else:
        results.append(
            CheckResult(
                "comfyui",
                "anima_master 插件对齐",
                "WARN",
                "未生成 astrbot_plugin_anima_master_config.json",
                "运行 `python dafeiyu.py connect` 自动生成。",
            )
        )

    host, docker_ok = _probe_host_for_local(profile, int(profile.comfyui_port))
    if host:
        base = f"http://{host}:{int(profile.comfyui_port)}"
        try:
            st, data = http_get_json(f"{base}/system_stats", timeout=3.0)
            if st == 200 and isinstance(data, dict) and "system" in data:
                if not docker_ok:
                    results.append(
                        CheckResult(
                            "comfyui",
                            "ComfyUI 服务探活",
                            "WARN",
                            f"{base} 仅监听在 127.0.0.1，Docker 内 AstrBot 无法直连",
                            f"请将 ComfyUI 监听地址设为 {bind_host_for_local_service(profile)}（或用 `python dafeiyu.py start --only comfyui` 重启）。",
                        )
                    )
                else:
                    results.append(CheckResult("comfyui", "ComfyUI 服务探活", "PASS", f"{base} 运行正常"))
            else:
                results.append(CheckResult("comfyui", "ComfyUI 服务探活", "FAIL", f"/system_stats 返回 {st}"))
        except Exception as exc:
            results.append(CheckResult("comfyui", "ComfyUI 服务探活", "FAIL", f"探活异常: {exc}"))
    else:
        results.append(
            CheckResult(
                "comfyui",
                "ComfyUI 服务探活",
                "WARN",
                f"端口 :{profile.comfyui_port} 未运行",
                "运行 `python dafeiyu.py start --only comfyui` 启动。",
            )
        )
    return results


def _check_ollama(profile: UserProfile) -> List[CheckResult]:
    if not profile.components.ollama:
        return [CheckResult("ollama", "本地向量记忆", "SKIP", "未启用本地向量记忆")]

    backend = profile.embedding_backend or "llama-server"
    is_llama = backend == "llama-server"
    host, docker_ok = _probe_host_for_local(profile, int(profile.ollama_port))
    results: List[CheckResult] = []

    if is_llama:
        paths = resolve_embedding_paths(profile)
        if paths["server"].is_file() and paths["model"].is_file():
            results.append(
                CheckResult(
                    "ollama",
                    "本地向量引擎与模型 (llama-server)",
                    "PASS",
                    f"server={paths['server'].name}, model={paths['model'].name}",
                )
            )
        else:
            results.append(
                CheckResult(
                    "ollama",
                    "本地向量引擎与模型 (llama-server)",
                    "WARN" if host else "FAIL",
                    f"server存在={paths['server'].is_file()}, model存在={paths['model'].is_file()}",
                    "运行 `python dafeiyu.py setup --embedding --download-models` 补齐绿色版 llama-server 与 bge-m3 GGUF。",
                )
            )
        if is_windows():
            import os

            sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
            ver = get_windows_dll_version(sys32 / "msvcp140.dll")
            if ver is not None and (ver[0], ver[1]) < MIN_WIN_MSVCP140:
                results.append(
                    CheckResult(
                        "ollama",
                        "Windows VC++ 运行库版本",
                        "FAIL",
                        f"System32\\msvcp140.dll 版本 {ver[0]}.{ver[1]}.{ver[2]} < 14.40（会导致 llama-server.exe 闪退 0xC0000005）",
                        "请安装微软最新 VC++ 2015-2022 运行库: https://aka.ms/vs/17/release/vc_redist.x64.exe",
                    )
                )
        elif not has_linux_libgomp():
            results.append(
                CheckResult(
                    "ollama",
                    "Linux OpenMP 运行库 (libgomp1)",
                    "FAIL",
                    "未检测到 libgomp.so.1（会导致 Linux 版 llama-server 无法启动）",
                    "请安装 libgomp1（Ubuntu/Debian: sudo apt-get install -y libgomp1；RHEL/CentOS: sudo dnf install -y libgomp）。",
                )
            )

    probe_name = "本地向量接口实测 (llama-server)" if is_llama else "Ollama 向量接口实测"
    if not host:
        results.append(
            CheckResult(
                "ollama",
                "本地向量服务探活" if is_llama else "Ollama 服务探活",
                "WARN",
                f"端口 :{profile.ollama_port} 未运行",
                "运行 `python dafeiyu.py start --only ollama` 启动。"
                if is_llama
                else "运行 `python dafeiyu.py start --only ollama` 或启动 Ollama 应用。",
            )
        )
        return results

    base = f"http://{host}:{int(profile.ollama_port)}"
    try:
        st, data = http_post_json(
            f"{base}/v1/embeddings",
            {"model": profile.ollama_model or "bge-m3", "input": "健康检查"},
            timeout=20.0,
        )
        if st == 200 and isinstance(data, dict):
            arr = (data.get("data") or [{}])[0].get("embedding") or []
            dims = len(arr)
            if dims == OLLAMA_EMBED_DIMS:
                if not docker_ok:
                    gw = bind_host_for_local_service(profile)
                    hint = (
                        f"请用 `python dafeiyu.py start --only ollama` 重启以绑定到 {gw}:{profile.ollama_port}。"
                        if is_llama
                        else f'在 systemd 中设置 Environment="OLLAMA_HOST={gw}:{profile.ollama_port}" 并重启 ollama。'
                    )
                    results.append(
                        CheckResult(
                            "ollama",
                            probe_name,
                            "WARN",
                            f"仅在 127.0.0.1 响应 ({dims} 维)，Docker 容器无法直连",
                            hint,
                        )
                    )
                else:
                    results.append(
                        CheckResult(
                            "ollama",
                            probe_name,
                            "PASS",
                            f"{profile.ollama_model} ({backend}) 返回 {dims} 维向量（与 LivingMemory 一致）",
                        )
                    )
            else:
                results.append(
                    CheckResult(
                        "ollama",
                        probe_name,
                        "WARN",
                        f"返回维度 {dims} != 预期 {OLLAMA_EMBED_DIMS}",
                        "确认模型为 bge-m3 或在 AstrBot 中同步修改 embedding_dimensions。",
                    )
                )
        else:
            hint = (
                "请检查 logs/ollama.log 或运行 `python dafeiyu.py start --only ollama` 重启。"
                if is_llama
                else f"运行 `ollama pull {profile.ollama_model}` 后重试。"
            )
            results.append(
                CheckResult(
                    "ollama",
                    probe_name,
                    "FAIL",
                    f"/v1/embeddings 返回 HTTP {st}",
                    hint,
                )
            )
    except Exception as exc:
        results.append(CheckResult("ollama", probe_name, "FAIL", f"请求异常: {exc}"))
    return results


def run_doctor(profile: UserProfile, *, live_api: bool = True) -> List[CheckResult]:
    """Run all diagnostic checks and return structured CheckResult list."""
    results: List[CheckResult] = []

    val_errors = validate_profile(profile)
    if val_errors:
        results.append(
            CheckResult("env", "Profile 合法性校验", "FAIL", "; ".join(val_errors))
        )
    else:
        results.append(CheckResult("env", "Profile 合法性校验", "PASS", "所有字段校验通过"))

    if is_ascii_no_spaces(profile.runtime_dir):
        results.append(CheckResult("env", "运行目录纯英文路径", "PASS", profile.runtime_dir))
    else:
        results.append(
            CheckResult(
                "env",
                "运行目录纯英文路径",
                "WARN",
                f"路径含中文或空格: {profile.runtime_dir}",
                "建议迁移到纯英文无空格目录以避免 NapCat / Breeze 加载失败。",
            )
        )

    results.extend(_check_astrbot_and_napcat(profile))
    results.extend(_check_nvidia_api(profile, live_api=live_api))
    results.extend(_check_deepseek_api(profile, live_api=live_api))
    results.extend(_check_breeze(profile))
    results.extend(_check_comfyui(profile))
    results.extend(_check_ollama(profile))
    return results


def format_doctor_report(results: List[CheckResult]) -> str:
    counts = {"PASS": 0, "WARN": 0, "FAIL": 0, "SKIP": 0}
    lines: List[str] = []
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
        lines.append(f"[{r.status:<4}] ({r.area:<8}) {r.name}: {r.detail}")
        if r.fix_hint and r.status in ("WARN", "FAIL"):
            lines.append(f"       -> 建议: {r.fix_hint}")
    lines.append("-" * 62)
    lines.append(
        f"汇总: PASS={counts['PASS']}  WARN={counts['WARN']}  FAIL={counts['FAIL']}  SKIP={counts['SKIP']}"
    )
    return "\n".join(lines)
