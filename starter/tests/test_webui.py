"""Integration tests for the Dafeiyu Local Web Control Center (HTTP + SSE)."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
STARTER_ROOT = REPO_ROOT / "starter"
if str(STARTER_ROOT) not in sys.path:
    sys.path.insert(0, str(STARTER_ROOT))

from dafeiyu_kit.webui import create_server  # noqa: E402


class TestWebUI(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_no_remember = os.environ.get("DAFEIYU_NO_REMEMBER_RUNTIME")
        os.environ["DAFEIYU_NO_REMEMBER_RUNTIME"] = "1"
        self._tmp = tempfile.TemporaryDirectory(prefix="dafeiyu_web_test_")
        self.runtime_dir = str(Path(self._tmp.name) / "rt")
        self.server, self.state = create_server(host="127.0.0.1", port=0, runtime_dir=self.runtime_dir)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=3.0)
        self._tmp.cleanup()
        if self._orig_no_remember is None:
            os.environ.pop("DAFEIYU_NO_REMEMBER_RUNTIME", None)
        else:
            os.environ["DAFEIYU_NO_REMEMBER_RUNTIME"] = self._orig_no_remember

    def _req(self, path: str, method: str = "GET", body=None, csrf: bool = True):
        headers = {}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if csrf and method != "GET":
            headers["X-Dafeiyu-Token"] = self.state.csrf_token
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read()
                return resp.status, dict(resp.headers), raw
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_index_injects_csrf_and_static_assets_load(self) -> None:
        status, _, raw = self._req("/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        self.assertIn(self.state.csrf_token, html)
        self.assertNotIn("__DAFEIYU_CSRF_TOKEN__", html)
        for asset in ("/styles.css", "/api.js", "/charts.js", "/app.js"):
            st, _, content = self._req(asset)
            self.assertEqual(st, 200, f"failed loading {asset}")
            self.assertGreater(len(content), 100)

    def test_csrf_protection_blocks_missing_token_on_post(self) -> None:
        status, _, raw = self._req("/api/detect", method="POST", body={"skip_network": True}, csrf=False)
        self.assertEqual(status, 403)
        self.assertIn("安全令牌", raw.decode("utf-8"))

    def test_overview_profile_setup_sse_doctor_and_security_flow(self) -> None:
        # 1. Overview
        st, _, raw = self._req("/api/overview")
        self.assertEqual(st, 200)
        ov = json.loads(raw.decode("utf-8"))
        self.assertTrue(ov["ok"])
        self.assertFalse(ov["initialized"])
        self.assertIn("summary", ov["stats"])

        # 2. Save profile with secret, ensure response masks it and preserves on partial update
        fake_key = "-".join(["nvapi", "T" * 24])
        st, _, raw = self._req(
            "/api/profile",
            method="POST",
            body={
                "runtime_dir": self.runtime_dir,
                "owner_qq": "777001",
                "bot_qq": "777002",
                "nvidia_api_key": fake_key,
            },
        )
        self.assertEqual(st, 200, raw.decode("utf-8"))
        saved = json.loads(raw.decode("utf-8"))
        self.assertEqual(saved["profile"]["nvidia_api_key"], "")
        self.assertTrue(saved["profile"]["_secrets"]["nvidia_api_key"]["is_set"])
        self.assertNotIn(fake_key, raw.decode("utf-8"))

        # Update without resending key -> secret must remain preserved
        st2, _, raw2 = self._req("/api/profile", method="POST", body={"owner_qq": "777009"})
        self.assertEqual(st2, 200)
        saved2 = json.loads(raw2.decode("utf-8"))
        self.assertTrue(saved2["profile"]["_secrets"]["nvidia_api_key"]["is_set"])

        # 3. Trigger setup (config-only) & read SSE stream to completion
        st3, _, raw3 = self._req(
            "/api/setup",
            method="POST",
            body={"mode": "config-only", "profile": {"runtime_dir": self.runtime_dir, "owner_qq": "777009"}},
        )
        self.assertEqual(st3, 200, raw3.decode("utf-8"))
        job_id = json.loads(raw3.decode("utf-8"))["job_id"]

        with urllib.request.urlopen(f"{self.base_url}/api/jobs/{job_id}/stream", timeout=20) as sse:
            body_text = sse.read().decode("utf-8")
        self.assertIn("event: done", body_text)
        self.assertIn('"status": "succeeded"', body_text)

        # Verify cmd_config.json generated inside runtime_dir
        self.assertTrue((Path(self.runtime_dir) / "dafeiyu.profile.json").is_file())

        # 4. Run offline doctor
        st4, _, raw4 = self._req("/api/doctor", method="POST", body={"live_api": False})
        self.assertEqual(st4, 200)
        doc = json.loads(raw4.decode("utf-8"))
        self.assertTrue(doc["ok"])
        self.assertGreater(len(doc["checks"]), 3)

        # 5. Reveal AstrBot initial password explicitly
        st5, _, raw5 = self._req("/api/secrets/reveal", method="POST", body={"field": "astrbot_initial_password"})
        self.assertEqual(st5, 200)
        rev = json.loads(raw5.decode("utf-8"))
        self.assertGreaterEqual(len(rev["value"]), 8)

        # 6. Security scan on config/
        st6, _, raw6 = self._req("/api/security/scan", method="POST", body={"scope": "config", "strict": False})
        self.assertEqual(st6, 200)
        scan = json.loads(raw6.decode("utf-8"))
        self.assertTrue(scan["ok"])
        self.assertTrue(scan["clean"], scan["output"])

        # 7. Path traversal blocked
        st7, _, _ = self._req("/../README.md")
        self.assertIn(st7, (403, 404))

    def test_personas_list_and_stats(self) -> None:
        st, _, raw = self._req("/api/personas")
        self.assertEqual(st, 200)
        personas = json.loads(raw.decode("utf-8"))["personas"]
        ids = {p["id"] for p in personas}
        self.assertIn("大肥鱼", ids)

        # Fresh runtime_dir MUST start at clean zero initial stats
        st2, _, raw2 = self._req("/api/stats")
        self.assertEqual(st2, 200)
        live = json.loads(raw2.decode("utf-8"))
        self.assertEqual(live["source"], "live")
        self.assertEqual(live["summary"]["messages"]["owner_to_bot"], 0)
        self.assertEqual(live["summary"]["memory"]["episodic_documents"], 0)
        self.assertEqual(live["summary"]["media"]["images_generated_total"], 0)
        self.assertEqual(live["summary"]["media"]["tts_wav_total"], 0)
        self.assertEqual(live["summary"]["tokens"]["total_llm_calls"], 0)
        self.assertEqual(live["timeline"], [])

        # Opt-in author demo archive remains separately accessible via ?source=demo
        st3, _, raw3 = self._req("/api/stats?source=demo")
        self.assertEqual(st3, 200)
        demo = json.loads(raw3.decode("utf-8"))
        self.assertEqual(demo["source"], "demo")
        self.assertGreater(len(demo["timeline"]), 5)
        self.assertGreaterEqual(len(demo["gallery"]), 1)


if __name__ == "__main__":
    unittest.main()
