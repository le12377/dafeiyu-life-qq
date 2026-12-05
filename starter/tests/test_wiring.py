"""Tests for idempotent auto-wiring, fail-closed security, Docker isolation, and persona sync."""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

STARTER_ROOT = Path(__file__).resolve().parents[1]
if str(STARTER_ROOT) not in sys.path:
    sys.path.insert(0, str(STARTER_ROOT))

from dafeiyu_kit.constants import (
    BREEZE_PROVIDER_ID,
    BUNDLED_CUSTOM_PLUGINS,
    COMFY_MOSS_MODELS,
    DEFAULT_ADAPTER_ID,
    DEFAULT_PERSONA_ID,
    DOCKER_BRIDGE_GATEWAY,
    OLLAMA_EMBED_PROVIDER_ID,
)
from dafeiyu_kit.models import ComponentFlags, UserProfile
from dafeiyu_kit.profile import validate_profile
from dafeiyu_kit.utils import read_json
from dafeiyu_kit.wiring import (
    astrbot_data_dir,
    build_astrbot_cmd_config,
    comfyui_model_paths_yaml,
    render_dafeiyu_persona,
    resolve_llbot_paths,
    resolve_napcat_config_dir,
    sync_persona_to_db,
    wire_all,
)


def _mk_key(prefix: str, ch: str, length: int = 24) -> str:
    """Build synthetic test key at runtime so CPython .pyc never folds literal secrets."""
    return "-".join([prefix, ch * length])


def _sample_profile(rt: Path, *, deploy_mode: str = "native") -> UserProfile:
    return UserProfile(
        runtime_dir=str(rt),
        deploy_mode=deploy_mode,
        owner_qq="888001",
        bot_qq="888002",
        ws_reverse_token=_mk_key("wstok", "a", 12),
        napcat_webui_token=_mk_key("uitok", "b", 10),
        astrbot_initial_password=_mk_key("InitP9", "C", 10),
        components=ComponentFlags(
            astrbot=True,
            napcat=True,
            nvidia_api=True,
            deepseek_api=True,
            breeze=True,
            comfyui=True,
            ollama=True,
        ),
        primary_llm="nvidia",
        nvidia_api_key=_mk_key("nvapi", "n", 24),
        deepseek_api_key=_mk_key("sk", "d", 24),
        astrbot_dir=str(rt / "astrbot"),
        napcat_dir=str(rt / "napcat"),
        breeze_dir=str(rt / "breeze"),
        comfyui_dir=str(rt / "comfyui"),
        comfyui_shared_models_dir=str(rt / "shared-models"),
    )


class TestWiring(unittest.TestCase):
    def test_native_wire_all_alignment_and_no_placeholders(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_wire_") as tmp:
            rt = Path(tmp)
            profile = _sample_profile(rt, deploy_mode="native")
            summary = wire_all(profile)

            self.assertEqual(set(summary["bundled_plugins"]), set(BUNDLED_CUSTOM_PLUGINS))

            data_dir = astrbot_data_dir(profile)
            cmd_cfg_path = data_dir / "cmd_config.json"
            self.assertTrue(cmd_cfg_path.is_file())
            raw_text = cmd_cfg_path.read_text(encoding="utf-8")
            self.assertNotIn("<REDACTED", raw_text)
            self.assertNotIn("<YOUR_API_BASE>", raw_text)

            cmd_cfg = read_json(cmd_cfg_path)
            self.assertTrue(cmd_cfg["dashboard"]["password_change_required"])
            self.assertEqual(cmd_cfg["admins_id"], ["888001"])
            self.assertTrue(cmd_cfg["platform_settings"]["enable_id_white_list"])
            self.assertIn(
                f"{DEFAULT_ADAPTER_ID}:FriendMessage:888001",
                cmd_cfg["platform_settings"]["id_whitelist"],
            )

            prov_ids = {p["id"] for p in cmd_cfg["provider"]}
            self.assertIn("nvidia/nvidia/nemotron-3-ultra-550b-a55b", prov_ids)
            self.assertIn("nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b", prov_ids)
            self.assertIn("dp/deepseek-chat", prov_ids)
            self.assertIn(BREEZE_PROVIDER_ID, prov_ids)
            self.assertIn(OLLAMA_EMBED_PROVIDER_ID, prov_ids)

            model_cfg = cmd_cfg["agent_runner"]["config"]["model"]
            self.assertEqual(model_cfg["provider_id"], "nvidia/nvidia/nemotron-3-ultra-550b-a55b")
            self.assertEqual(model_cfg["fallback_provider_ids"], ["dp/deepseek-chat"])

            astr_plat = cmd_cfg["platform"][0]
            self.assertEqual(astr_plat["ws_reverse_host"], "127.0.0.1")
            self.assertEqual(astr_plat["ws_reverse_port"], 6199)
            self.assertEqual(astr_plat["ws_reverse_token"], profile.ws_reverse_token)

            nap_cfg_dir = resolve_napcat_config_dir(profile)
            ob = read_json(nap_cfg_dir / "onebot11_888002.json")
            cli = ob["network"]["websocketClients"][0]
            self.assertEqual(cli["url"], "ws://127.0.0.1:6199/ws")
            self.assertEqual(cli["token"], profile.ws_reverse_token)
            self.assertEqual(cli["heartInterval"], 30000)
            self.assertEqual(cli["reconnectInterval"], 5000)

            proto = read_json(nap_cfg_dir / "napcat_protocol_888002.json")
            self.assertFalse(proto["enable"])

            yaml_text = comfyui_model_paths_yaml(profile).read_text(encoding="utf-8")
            self.assertIn('diffusion_models: "models/diffusion_models"', yaml_text)
            self.assertNotIn("\\", yaml_text)

            am = read_json(data_dir / "config" / "astrbot_plugin_anima_master_config.json")
            self.assertEqual(
                am["anima_master_comfyui_connection"]["comfyui_base_url"],
                "http://127.0.0.1:8188",
            )
            self.assertEqual(am["anima_master_models"]["unet_name"], COMFY_MOSS_MODELS[0]["filename"])

            self.assertTrue((rt / "breeze" / "start-breeze.cmd").is_file())
            breeze_sh = (rt / "breeze" / "start-breeze.sh").read_text(encoding="utf-8")
            self.assertIn("LD_LIBRARY_PATH", breeze_sh)

    def test_wire_all_preserves_existing_bundled_plugin_by_default(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_plugin_keep_") as tmp:
            profile = _sample_profile(Path(tmp))
            plugin_name = BUNDLED_CUSTOM_PLUGINS[0]
            plugin_dir = astrbot_data_dir(profile) / "plugins" / plugin_name
            plugin_dir.mkdir(parents=True)
            marker = plugin_dir / "user-customized.txt"
            marker.write_text("keep this file", encoding="utf-8")

            summary = wire_all(profile)

            self.assertEqual(marker.read_text(encoding="utf-8"), "keep this file")
            self.assertIn(plugin_name, summary["preserved_plugins"])
            self.assertNotIn(plugin_name, summary["bundled_plugins"])

    def test_wire_all_backs_up_existing_plugin_before_explicit_overwrite(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_plugin_backup_") as tmp:
            profile = _sample_profile(Path(tmp))
            plugin_name = BUNDLED_CUSTOM_PLUGINS[0]
            plugin_dir = astrbot_data_dir(profile) / "plugins" / plugin_name
            plugin_dir.mkdir(parents=True)
            marker = plugin_dir / "user-customized.txt"
            marker.write_text("preserve in backup", encoding="utf-8")
            prior_backup = plugin_dir.with_name(f"{plugin_name}.dafeiyu-backup")
            prior_backup.mkdir()
            (prior_backup / "older-backup.txt").write_text("keep", encoding="utf-8")

            summary = wire_all(profile, overwrite_plugins=True)

            backup = plugin_dir.with_name(f"{plugin_name}.dafeiyu-backup-1")
            self.assertTrue((prior_backup / "older-backup.txt").is_file())
            self.assertEqual(
                (backup / marker.name).read_text(encoding="utf-8"),
                "preserve in backup",
            )
            self.assertTrue((plugin_dir / "main.py").is_file())
            self.assertIn(plugin_name, summary["bundled_plugins"])
            self.assertNotIn(plugin_name, summary["preserved_plugins"])

    def test_fail_closed_whitelist_and_persona_placeholder_when_owner_empty(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_fc_") as tmp:
            rt = Path(tmp)
            profile = _sample_profile(rt)
            profile.owner_qq = ""
            cfg = build_astrbot_cmd_config(profile)
            # Must stay enabled (fail-closed) even when owner_qq is empty
            self.assertTrue(cfg["platform_settings"]["enable_id_white_list"])
            self.assertEqual(cfg["platform_settings"]["id_whitelist"], [])
            self.assertEqual(cfg["admins_id"], [])

            sp, _ = render_dafeiyu_persona("")
            self.assertIn("<OWNER_QQ>", sp)
            self.assertIsNone(re.search(r"主人的\s*QQ\s*号是\s*\d{5,12}", sp))

    def test_toggle_off_removes_providers_and_preserves_user_edits(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_tog_") as tmp:
            rt = Path(tmp)
            profile = _sample_profile(rt)
            wire_all(profile)

            # Simulate user custom extra_model_paths.yaml and anima_master preset
            user_yaml = rt / "comfyui" / "extra_model_paths.yaml"
            user_yaml.write_text("my_custom:\n  base_path: /data/my/\n", encoding="utf-8")
            am_path = astrbot_data_dir(profile) / "config" / "astrbot_plugin_anima_master_config.json"
            am_data = read_json(am_path)
            am_data["anima_master_style"]["fixed_characters"] = ["my_char"]
            am_path.write_text(json.dumps(am_data), encoding="utf-8")

            # Toggle off nvidia_api and napcat, re-wire
            profile.components.nvidia_api = False
            profile.components.napcat = False
            profile.primary_llm = "deepseek"
            wire_all(profile)

            cmd_cfg = read_json(astrbot_data_dir(profile) / "cmd_config.json")
            self.assertEqual(cmd_cfg["platform"], [])
            src_ids = {s["id"] for s in cmd_cfg["provider_sources"]}
            self.assertNotIn("nvidia", src_ids)
            self.assertIn("dp", src_ids)

            # User's custom extra_model_paths.yaml and anima_master preset are preserved!
            self.assertIn("my_custom:", user_yaml.read_text(encoding="utf-8"))
            am_after = read_json(am_path)
            self.assertEqual(am_after["anima_master_style"]["fixed_characters"], ["my_char"])

    def test_docker_mode_uses_private_bridge_gateway_and_separate_env(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_docker_") as tmp:
            rt = Path(tmp)
            profile = _sample_profile(rt, deploy_mode="docker")
            profile.astrbot_port = 6285
            profile.napcat_webui_port = 6299
            wire_all(profile)

            compose = (rt / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
            self.assertIn("no-new-privileges:true", compose)
            self.assertIn("127.0.0.1:6285:6285", compose)
            self.assertIn("127.0.0.1:6299:6299", compose)
            self.assertIn(DOCKER_BRIDGE_GATEWAY, compose)
            # Plaintext password must NOT appear inline in docker-compose.yml
            self.assertNotIn(profile.astrbot_initial_password, compose)

            env_txt = (rt / "docker" / ".env").read_text(encoding="utf-8")
            self.assertIn("ASTRBOT_DASHBOARD_INITIAL_PASSWORD=", env_txt)

            cmd_cfg = read_json(astrbot_data_dir(profile) / "cmd_config.json")
            breeze_p = next(p for p in cmd_cfg["provider"] if p["id"] == BREEZE_PROVIDER_ID)
            self.assertEqual(breeze_p["api_base"], f"http://{DOCKER_BRIDGE_GATEWAY}:8137/v1")

            breeze_sh = (rt / "breeze" / "start-breeze.sh").read_text(encoding="utf-8")
            self.assertIn(f"--host {DOCKER_BRIDGE_GATEWAY}", breeze_sh)
            self.assertNotIn("--host 0.0.0.0", breeze_sh)

    def test_v6_merge_does_not_reinsert_deprecated_agent_runner(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_v6_") as tmp:
            rt = Path(tmp)
            profile = _sample_profile(rt)
            existing = {
                "config_version": 6,
                "dashboard": {"username": "myadmin", "pbkdf2_password": "keep-existing-hash"},
                "provider_sources": [{"id": "custom_src", "provider": "openai", "enable": True}],
                "provider": [{"id": "custom_src/my-model", "enable": True}],
                "agent": {"runtime": "astrbot", "config": {"model": None, "persona": None}},
            }
            merged = build_astrbot_cmd_config(profile, existing_cfg=existing)
            self.assertNotIn("agent_runner", merged)
            self.assertEqual(merged["dashboard"]["username"], "myadmin")
            self.assertEqual(merged["dashboard"]["pbkdf2_password"], "keep-existing-hash")
            self.assertEqual(merged["agent"]["config"]["persona"]["persona_id"], DEFAULT_PERSONA_ID)

    def test_sync_persona_respects_force_update(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_db_") as tmp:
            rt = Path(tmp)
            profile = _sample_profile(rt)
            data_dir = astrbot_data_dir(profile)
            data_dir.mkdir(parents=True, exist_ok=True)
            db_path = data_dir / "data_v4.db"

            con = sqlite3.connect(str(db_path))
            con.execute(
                """
                CREATE TABLE personas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    persona_id TEXT NOT NULL UNIQUE,
                    system_prompt TEXT NOT NULL,
                    begin_dialogs TEXT,
                    tools TEXT,
                    skills TEXT,
                    folder_id TEXT,
                    sort_order INTEGER DEFAULT 0,
                    created_at TEXT,
                    updated_at TEXT
                )
                """
            )
            con.commit()
            con.close()

            ok1, msg1 = sync_persona_to_db(profile, force_update=False)
            self.assertTrue(ok1, msg1)

            # User edits persona manually
            con = sqlite3.connect(str(db_path))
            con.execute(
                "UPDATE personas SET system_prompt = 'USER CUSTOM' WHERE persona_id = ?",
                (DEFAULT_PERSONA_ID,),
            )
            con.commit()
            con.close()

            # Non-forced sync preserves user's manual edits
            ok2, _ = sync_persona_to_db(profile, force_update=False)
            self.assertTrue(ok2)
            con = sqlite3.connect(str(db_path))
            sp_mid = con.execute(
                "SELECT system_prompt FROM personas WHERE persona_id = ?", (DEFAULT_PERSONA_ID,)
            ).fetchone()[0]
            con.close()
            self.assertEqual(sp_mid, "USER CUSTOM")

            # Forced sync updates it cleanly
            ok3, _ = sync_persona_to_db(profile, force_update=True)
            self.assertTrue(ok3)
            con = sqlite3.connect(str(db_path))
            sp_after = con.execute(
                "SELECT system_prompt FROM personas WHERE persona_id = ?", (DEFAULT_PERSONA_ID,)
            ).fetchone()[0]
            con.close()
            self.assertIn("888001", sp_after)

    def test_validate_profile_blocks_injections(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_val_") as tmp:
            p = _sample_profile(Path(tmp), deploy_mode="docker")
            self.assertEqual(validate_profile(p), [])

            p.napcat_docker_image = "good/img:1\n    privileged: true"
            self.assertTrue(len(validate_profile(p)) > 0)

            p2 = _sample_profile(Path(tmp))
            p2.bot_qq = "12345&calc"
            self.assertTrue(len(validate_profile(p2)) > 0)

            p3 = _sample_profile(Path(tmp))
            p3.breeze_voice_id = "../escape"
            self.assertTrue(len(validate_profile(p3)) > 0)

    def test_llbot_native_and_docker_wiring_and_token_isolation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_llbot_") as tmp:
            rt = Path(tmp)
            fake_qq = rt / "fake_qq" / "QQ.exe"
            fake_qq.parent.mkdir(parents=True, exist_ok=True)
            fake_qq.write_bytes(b"MZ")

            p = _sample_profile(rt, deploy_mode="native")
            self.assertEqual(p.llbot_mode, "native")
            p.qq_backend = "llbot"
            p.components.llbot = True
            p.components.napcat = False
            p.llbot_dir = str(rt / "llbot")
            p.qq_path = str(fake_qq)
            p.llbot_auth_token = _mk_key("llauth", "x", 16)
            p.llbot_webui_token = _mk_key("llui", "y", 12)
            wire_all(p)

            # AstrBot enables OneBot v11 adapter for LLBot too
            cmd_cfg = read_json(astrbot_data_dir(p) / "cmd_config.json")
            self.assertEqual(len(cmd_cfg["platform"]), 1)
            self.assertEqual(cmd_cfg["platform"][0]["ws_reverse_token"], p.ws_reverse_token)

            ll_paths = resolve_llbot_paths(p)
            self.assertEqual(
                (ll_paths["data_dir"] / "auth_token.txt").read_text(encoding="utf-8").strip(),
                p.llbot_auth_token,
            )
            self.assertEqual(
                (ll_paths["data_dir"] / "webui_token.txt").read_text(encoding="utf-8").strip(),
                p.llbot_webui_token,
            )
            nq_cfg = read_json(ll_paths["data_dir"] / "nativeqq_config.json")
            self.assertEqual(nq_cfg["qq_path"], str(fake_qq.resolve()))
            self.assertEqual(nq_cfg["quick_login_qq"], "888002")

            conn = read_json(ll_paths["data_dir"] / "dafeiyu_llbot_connection.json")
            self.assertEqual(conn["ntqq_mode"], "native")
            self.assertEqual(conn["ntqq_qq_path"], str(fake_qq.resolve()))
            self.assertEqual(conn["ws_reverse_url"], "ws://127.0.0.1:6199/ws")
            self.assertEqual(conn["ws_reverse_token"], p.ws_reverse_token)

            sh_txt = (rt / "llbot" / "start-llbot.sh").read_text(encoding="utf-8")
            cmd_txt = (rt / "llbot" / "start-llbot.cmd").read_text(encoding="utf-8")
            self.assertIn("NTQQ_MODE=native", sh_txt)
            self.assertIn("--ntqq-mode native", sh_txt)
            self.assertIn("NTQQ_QQ_PATH=", cmd_txt)
            self.assertIn("--ntqq-qq-path", cmd_txt)

            # Docker native mode generates Dockerfile.llbot-nativeqq + mounts /root/.config/QQ
            p_doc = _sample_profile(rt / "dk", deploy_mode="docker")
            p_doc.qq_backend = "llbot"
            p_doc.components.llbot = True
            p_doc.components.napcat = False
            wire_all(p_doc)
            compose = (rt / "dk" / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
            dockerfile = (rt / "dk" / "docker" / "Dockerfile.llbot-nativeqq").read_text(
                encoding="utf-8"
            )
            self.assertIn("dafeiyu-llbot-nativeqq:latest", compose)
            self.assertIn("Dockerfile.llbot-nativeqq", compose)
            self.assertIn("NTQQ_MODE=native", compose)
            self.assertIn("NTQQ_QQ_PATH=/opt/QQ/qq", compose)
            self.assertIn("./llbot-qq:/root/.config/QQ:rw", compose)
            self.assertIn("init: true", compose)
            self.assertIn("ws://astrbot:6199/ws", compose)
            self.assertNotIn(p_doc.ws_reverse_token, compose)
            self.assertIn("FROM node:24-bookworm-slim AS node-runtime", dockerfile)
            self.assertIn("FROM linyuchen/llbot:latest AS llbot-src", dockerfile)
            self.assertIn("COPY linuxqq.deb /tmp/linuxqq.deb", dockerfile)
            env_txt = (rt / "dk" / "docker" / ".env").read_text(encoding="utf-8")
            self.assertIn(f"ONEBOT_WS_REVERSE_TOKEN={p_doc.ws_reverse_token}", env_txt)

            # Docker direct mode uses linyuchen/llbot:latest directly without Dockerfile.llbot-nativeqq
            p_direct = _sample_profile(rt / "dk_direct", deploy_mode="docker")
            p_direct.qq_backend = "llbot"
            p_direct.llbot_mode = "direct"
            p_direct.components.llbot = True
            p_direct.components.napcat = False
            wire_all(p_direct)
            compose_dir = (rt / "dk_direct" / "docker" / "docker-compose.yml").read_text(
                encoding="utf-8"
            )
            self.assertIn("linyuchen/llbot:latest", compose_dir)
            self.assertIn("NTQQ_MODE=direct", compose_dir)
            self.assertFalse((rt / "dk_direct" / "docker" / "Dockerfile.llbot-nativeqq").exists())

            # start-llbot.cmd must keep ASCII-safe error fallback (no GBK mojibake)
            self.assertIn("LLBot binary not found", cmd_txt)

    def test_portable_llama_server_embedding_wiring_and_conditional_livingmemory(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_emb_") as tmp:
            rt = Path(tmp)
            p = _sample_profile(rt)
            p.embedding_backend = "llama-server"
            p.embedding_quant = "q4_k_m"
            p.embedding_dir = str(rt / "embedding")
            wire_all(p)

            sh_path = rt / "embedding" / "start-embedding.sh"
            cmd_path = rt / "embedding" / "start-embedding.cmd"
            self.assertTrue(sh_path.is_file())
            self.assertTrue(cmd_path.is_file())
            sh_txt = sh_path.read_text(encoding="utf-8")
            self.assertIn("--alias bge-m3", sh_txt)
            self.assertIn("--embedding --pooling cls", sh_txt)
            self.assertIn("-c 2048 -b 2048 -ub 2048", sh_txt)
            self.assertIn("LD_LIBRARY_PATH", sh_txt)

            lm_cfg = astrbot_data_dir(p) / "config" / "astrbot_plugin_livingmemory_config.json"
            self.assertTrue(lm_cfg.is_file())

            # When local embedding is disabled, livingmemory config & scripts must not be created
            rt2 = Path(tmp) / "no_emb"
            p2 = _sample_profile(rt2)
            p2.components.ollama = False
            p2.install_livingmemory = True
            wire_all(p2)
            self.assertFalse(
                (astrbot_data_dir(p2) / "config" / "astrbot_plugin_livingmemory_config.json").exists()
            )
            self.assertFalse((rt2 / "embedding" / "start-embedding.sh").exists())


if __name__ == "__main__":
    unittest.main()
