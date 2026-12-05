"""End-to-end CLI subcommand tests via dafeiyu.py entrypoint."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from typing import Dict, Optional

REPO_ROOT = Path(__file__).resolve().parents[2]
ENTRY_PY = REPO_ROOT / "dafeiyu.py"


def _mk_key(prefix: str, ch: str, length: int = 24) -> str:
    return "-".join([prefix, ch * length])


class TestCLI(unittest.TestCase):
    def test_setup_and_connect_forward_explicit_plugin_overwrite(self) -> None:
        starter_root = REPO_ROOT / "starter"
        if str(starter_root) not in sys.path:
            sys.path.insert(0, str(starter_root))
        from dafeiyu_kit import cli

        summary = {
            "written_files": [],
            "bundled_plugins": [],
            "preserved_plugins": [],
            "persona_message": "",
        }
        with tempfile.TemporaryDirectory(prefix="dafeiyu_cli_plugin_overwrite_") as tmp:
            runtime = str(Path(tmp) / "runtime")
            setup_args = cli.build_parser().parse_args(
                [
                    "setup",
                    "--beginner",
                    "--non-interactive",
                    "--config-only",
                    "--skip-network",
                    "--runtime-dir",
                    runtime,
                    "--owner-qq",
                    "777001",
                    "--bot-qq",
                    "777002",
                    "--overwrite-bundled-plugins",
                ]
            )
            with mock.patch.object(cli, "wire_all", return_value=summary) as wire_all:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.cmd_setup(setup_args), 0)
            self.assertIs(wire_all.call_args.kwargs["overwrite_plugins"], True)

            connect_args = cli.build_parser().parse_args(
                [
                    "connect",
                    "--runtime-dir",
                    runtime,
                    "--overwrite-bundled-plugins",
                ]
            )
            with mock.patch.object(cli, "wire_all", return_value=summary) as wire_all:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.cmd_connect(connect_args), 0)
            self.assertIs(wire_all.call_args.kwargs["overwrite_plugins"], True)

    def setUp(self) -> None:
        self._ptr_path = REPO_ROOT / ".dafeiyu" / "last_runtime.txt"
        self._ptr_backup = (
            self._ptr_path.read_text(encoding="utf-8") if self._ptr_path.is_file() else None
        )

    def tearDown(self) -> None:
        if self._ptr_backup is not None:
            self._ptr_path.parent.mkdir(parents=True, exist_ok=True)
            self._ptr_path.write_text(self._ptr_backup, encoding="utf-8")
        elif self._ptr_path.is_file():
            try:
                self._ptr_path.unlink()
            except OSError:
                pass

    def _run(
        self,
        *args: str,
        extra_env: Optional[Dict[str, str]] = None,
        remember_runtime: bool = False,
    ) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["DAFEIYU_SKIP_HOST_SCAN"] = "1"
        if not remember_runtime:
            env["DAFEIYU_NO_REMEMBER_RUNTIME"] = "1"
        else:
            env.pop("DAFEIYU_NO_REMEMBER_RUNTIME", None)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, "-B", str(ENTRY_PY), *args],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )

    def test_detect_json(self) -> None:
        proc = self._run("detect", "--json", "--skip-network")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertIn("os_name", data)
        self.assertIn("recommended_components", data)
        self.assertIn("tools", data)

    def test_setup_via_env_var_connect_status_doctor_flow(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_cli_") as tmp:
            rt = str(Path(tmp) / "rt")
            fake_nv = _mk_key("nvapi", "z", 24)

            p1 = self._run(
                "setup",
                "--non-interactive",
                "--config-only",
                "--skip-network",
                "--runtime-dir",
                rt,
                "--profile",
                "full-local",
                "--owner-qq",
                "777001",
                "--bot-qq",
                "777002",
                extra_env={"NVIDIA_API_KEY": fake_nv},
            )
            self.assertEqual(p1.returncode, 0, p1.stdout + p1.stderr)
            self.assertTrue((Path(rt) / "dafeiyu.profile.json").is_file())
            self.assertTrue((Path(rt) / ".gitignore").is_file())

            # Toggle ComfyUI off with connect and verify JSON response
            p2 = self._run("--runtime-dir", rt, "connect", "--no-comfyui", "--json")
            self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
            c_data = json.loads(p2.stdout)
            self.assertIn("written_files", c_data)
            self.assertGreater(len(c_data["written_files"]), 0)

            p3 = self._run("status", "--runtime-dir", rt, "--json")
            self.assertEqual(p3.returncode, 0, p3.stderr)
            st_data = json.loads(p3.stdout)
            self.assertEqual(len(st_data), 6)
            comfy_row = next(r for r in st_data if r["name"] == "comfyui")
            self.assertFalse(comfy_row["enabled"])

            p4 = self._run("doctor", "--runtime-dir", rt, "--offline", "--json")
            doc_data = json.loads(p4.stdout)
            by_name = {r["name"]: r for r in doc_data}
            self.assertEqual(by_name["NVIDIA API Key"]["status"], "PASS")
            self.assertEqual(by_name["ComfyUI 本地生图"]["status"], "SKIP")

            # Switch QQ backend to LLBot via CLI (defaults to native mode) and verify alignment
            ll_tok = _mk_key("llauth", "m", 16)
            fake_qq = Path(tmp) / "fake_qq" / "QQ.exe"
            fake_qq.parent.mkdir(parents=True, exist_ok=True)
            fake_qq.write_bytes(b"MZ")
            p_ll = self._run(
                "connect",
                "--runtime-dir",
                rt,
                "--qq-backend",
                "llbot",
                "--qq-path",
                str(fake_qq),
                "--json",
                extra_env={"LLBOT_AUTH_TOKEN": ll_tok},
            )
            self.assertEqual(p_ll.returncode, 0, p_ll.stdout + p_ll.stderr)
            p_doc_ll = self._run("doctor", "--runtime-dir", rt, "--offline", "--json")
            ll_by_name = {r["name"]: r for r in json.loads(p_doc_ll.stdout)}
            self.assertEqual(ll_by_name["LLBot Auth Token"]["status"], "PASS")
            self.assertEqual(ll_by_name["官方 QQ 客户端 (NativeQQ)"]["status"], "PASS")
            self.assertEqual(ll_by_name["NativeQQ 桥接配置"]["status"], "PASS")
            self.assertEqual(ll_by_name["LLBot <-> AstrBot 连接对齐"]["status"], "PASS")
            self.assertIn("native", ll_by_name["LLBot <-> AstrBot 连接对齐"]["detail"])

            # Invalid QQ is rejected with non-zero exit code
            p_bad = self._run(
                "setup",
                "--non-interactive",
                "--config-only",
                "--skip-network",
                "--runtime-dir",
                rt,
                "--owner-qq",
                "bad&qq",
            )
            self.assertNotEqual(p_bad.returncode, 0)

    def test_last_runtime_remembered_and_json_error_purity(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_rem_") as tmp:
            missing_rt = str(Path(tmp) / "does_not_exist")
            p_err = self._run("doctor", "--runtime-dir", missing_rt, "--json")
            self.assertEqual(p_err.returncode, 1)
            err_payload = json.loads(p_err.stdout)
            self.assertFalse(err_payload["ok"])
            self.assertIn("error", err_payload)

            custom_rt = str(Path(tmp) / "custom_rt")
            p_setup = self._run(
                "setup",
                "--non-interactive",
                "--config-only",
                "--skip-network",
                "--runtime-dir",
                custom_rt,
                "--embedding",
                "--embedding-backend",
                "llama-server",
                "--embedding-quant",
                "q4_k_m",
                "--owner-qq",
                "777001",
                "--bot-qq",
                "777002",
                remember_runtime=True,
            )
            self.assertEqual(p_setup.returncode, 0, p_setup.stdout + p_setup.stderr)

            # Subsequent status & doctor WITHOUT --runtime-dir auto-discover custom_rt
            p_st = self._run("status", "--json", remember_runtime=True)
            self.assertEqual(p_st.returncode, 0, p_st.stdout + p_st.stderr)
            st_rows = json.loads(p_st.stdout)
            self.assertEqual(len(st_rows), 6)
            emb_row = next(r for r in st_rows if r["name"] == "ollama")
            self.assertTrue(emb_row["enabled"])
            self.assertIn(str(Path(custom_rt).resolve()), emb_row["log_file"])

            p_doc = self._run("doctor", "--offline", "--json", remember_runtime=True)
            doc_rows = json.loads(p_doc.stdout)
            by_name = {r["name"]: r for r in doc_rows}
            self.assertIn("本地向量引擎与模型 (llama-server)", by_name)

    def test_beginner_preset_and_auto_open_browser_guards(self) -> None:
        from unittest import mock

        starter_root = REPO_ROOT / "starter"
        if str(starter_root) not in sys.path:
            sys.path.insert(0, str(starter_root))
        from dafeiyu_kit.cli import _maybe_open_service_webuis, build_parser
        from dafeiyu_kit.models import ComponentFlags, UserProfile

        # 1. --beginner --non-interactive sets lightweight core stack (no Breeze/ComfyUI)
        with tempfile.TemporaryDirectory(prefix="dafeiyu_beg_") as tmp:
            rt = str(Path(tmp) / "beg_rt")
            p_beg = self._run(
                "setup",
                "--beginner",
                "--non-interactive",
                "--config-only",
                "--skip-network",
                "--runtime-dir",
                rt,
                "--owner-qq",
                "777001",
                "--bot-qq",
                "777002",
            )
            self.assertEqual(p_beg.returncode, 0, p_beg.stdout + p_beg.stderr)
            prof_data = json.loads((Path(rt) / "dafeiyu.profile.json").read_text(encoding="utf-8"))
            self.assertTrue(prof_data["components"]["astrbot"])
            self.assertTrue(prof_data["components"]["llbot"])
            self.assertTrue(prof_data["components"]["nvidia_api"])
            self.assertTrue(prof_data["components"]["ollama"])
            self.assertFalse(prof_data["components"]["breeze"])
            self.assertFalse(prof_data["components"]["comfyui"])
            self.assertEqual(prof_data["llbot_mode"], "direct")

        # 2. Parser accepts `start --no-browser` and `setup --beginner`
        parser = build_parser()
        ns_start = parser.parse_args(["start", "--no-browser"])
        self.assertTrue(ns_start.no_browser)
        ns_setup = parser.parse_args(["setup", "--beginner"])
        self.assertTrue(ns_setup.beginner)
        ns_setup_overwrite = parser.parse_args(["setup", "--overwrite-bundled-plugins"])
        self.assertTrue(ns_setup_overwrite.overwrite_bundled_plugins)
        ns_connect_overwrite = parser.parse_args(["connect", "--overwrite-bundled-plugins"])
        self.assertTrue(ns_connect_overwrite.overwrite_bundled_plugins)

        # 3. _maybe_open_service_webuis respects no_browser=True and opens LLBot + AstrBot when interactive desktop
        prof = UserProfile(
            runtime_dir="/tmp/fake",
            llbot_webui_port=3080,
            astrbot_port=6185,
            components=ComponentFlags(astrbot=True, llbot=True, napcat=False),
        )
        res = {"llbot": (True, "ok"), "astrbot": (True, "ok")}
        with (
            mock.patch("dafeiyu_kit.cli._can_open_desktop_browser", return_value=True),
            mock.patch("dafeiyu_kit.cli.webbrowser.open_new_tab", return_value=True) as mock_open,
        ):
            self.assertEqual(_maybe_open_service_webuis(prof, res, no_browser=True), [])
            mock_open.assert_not_called()

            opened = _maybe_open_service_webuis(prof, res, no_browser=False)
            self.assertEqual(
                opened,
                ["http://127.0.0.1:3080", "http://127.0.0.1:6185"],
            )
            self.assertEqual(mock_open.call_count, 2)


if __name__ == "__main__":
    unittest.main()
