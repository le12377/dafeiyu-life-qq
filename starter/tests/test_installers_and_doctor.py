"""Tests for safe archive extraction, resumable/truncated download, and live HTTP doctor."""

from __future__ import annotations

import hashlib
import http.server
import io
import json
import socketserver
import stat
import sys
import tarfile
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

STARTER_ROOT = Path(__file__).resolve().parents[1]
if str(STARTER_ROOT) not in sys.path:
    sys.path.insert(0, str(STARTER_ROOT))

from dafeiyu_kit.constants import COMFY_MOSS_MODELS, OLLAMA_EMBED_DIMS
from dafeiyu_kit.detect import detect_environment
from dafeiyu_kit.doctor import format_doctor_report, run_doctor
from dafeiyu_kit.installers import (
    _git_clone,
    _github_download_urls,
    _github_repo_zip_urls,
    _install_optional_astrbot_plugins,
    _normalize_breeze_layout,
    _normalize_llama_server_layout,
    _safe_extract_tar,
    _safe_extract_zip,
    clone_breeze_voice,
    install_napcat,
    install_qq_for_llbot,
    parse_aur_linuxqq_pkgbuild,
    parse_winget_qq_manifest,
    resolve_llama_cpp_release_asset,
)
from dafeiyu_kit.models import ComponentFlags, UserProfile
from dafeiyu_kit.utils import download_file, is_windows
from dafeiyu_kit.wiring import wire_all


def _mk_key(prefix: str, ch: str, length: int = 24) -> str:
    return "-".join([prefix, ch * length])


class _MockServiceHandler(http.server.BaseHTTPRequestHandler):
    payload_bytes = b"0123456789abcdefghijklmnopqrstuvwxyz" * 100

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:
        if self.path == "/v1/models":
            body = json.dumps(
                {
                    "data": [
                        {"id": "nvidia/nemotron-3-ultra-550b-a55b"},
                        {"id": "nvidia/nemotron-3.5-super-vl-120b-a12b"},
                    ]
                }
            ).encode("utf-8")
            self._send_json(200, body)
        elif self.path == "/health":
            self._send_json(
                200,
                json.dumps({"status": "ok", "sample_rate": 24000, "ws_port": 0}).encode("utf-8"),
            )
        elif self.path == "/v1/voices":
            self._send_json(200, json.dumps([{"id": "dafeiyu", "saved": True}]).encode("utf-8"))
        elif self.path == "/system_stats":
            self._send_json(200, json.dumps({"system": {"os": "mock"}}).encode("utf-8"))
        elif self.path == "/dl/good":
            rng = self.headers.get("Range")
            data = self.payload_bytes
            if rng and rng.startswith("bytes="):
                start = int(rng.split("=")[1].split("-")[0])
                if start >= len(data):
                    self.send_response(416)
                    self.end_headers()
                    return
                chunk = data[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
            else:
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        elif self.path == "/dl/truncated":
            # Advertises full length but disconnects early
            self.send_response(200)
            self.send_header("Content-Length", str(len(self.payload_bytes)))
            self.end_headers()
            self.wfile.write(self.payload_bytes[:200])
        elif self.path == "/dl/bad":
            self.send_response(404)
            self.end_headers()
        else:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 0:
            self.rfile.read(length)
        if self.path == "/v1/embeddings":
            vec = [0.01] * OLLAMA_EMBED_DIMS
            self._send_json(200, json.dumps({"data": [{"embedding": vec}]}).encode("utf-8"))
        else:
            self._send_json(404, b"{}")

    def _send_json(self, code: int, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TestInstallersAndDoctor(unittest.TestCase):
    def test_safe_extract_blocks_sibling_prefix_and_symlinks(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_zip_") as tmp:
            t = Path(tmp)
            # 1. Sibling prefix bypass: ../out-evil/pwn.txt
            z1 = t / "sibling.zip"
            with zipfile.ZipFile(z1, "w") as zf:
                zf.writestr("../out-evil/pwn.txt", "boom")
            with self.assertRaises(ValueError):
                _safe_extract_zip(z1, t / "out")

            # 2. ZIP symlink entry
            z2 = t / "symlink.zip"
            with zipfile.ZipFile(z2, "w") as zf:
                zi = zipfile.ZipInfo("evil_link")
                zi.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(zi, "/etc/passwd")
            with self.assertRaises(ValueError):
                _safe_extract_zip(z2, t / "out2")

            # 3. TAR symlink escape
            t1 = t / "symlink.tar"
            with tarfile.open(t1, "w") as tf:
                ti = tarfile.TarInfo("link_out")
                ti.type = tarfile.SYMTYPE
                ti.linkname = "/etc/passwd"
                tf.addfile(ti)
            with self.assertRaises(ValueError):
                _safe_extract_tar(t1, t / "out3")

            # 4. Valid TAR extracts cleanly
            t2 = t / "good.tar"
            with tarfile.open(t2, "w") as tf:
                data = b"hello"
                ti = tarfile.TarInfo("bin/breeze-server")
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
            _safe_extract_tar(t2, t / "out4")
            self.assertEqual((t / "out4" / "bin" / "breeze-server").read_bytes(), b"hello")

    def test_normalize_breeze_layout_and_clone_validation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_brz_") as tmp:
            t = Path(tmp)
            srv_name = "breeze-server.exe" if is_windows() else "breeze-server"
            nested = t / "extracted" / "breeze-v0.1.7" / "bin"
            nested.mkdir(parents=True)
            (nested / srv_name).write_bytes(b"binary")
            (nested.parent / "docs").mkdir()
            (nested.parent / "docs" / "readme.txt").write_text("doc", encoding="utf-8")

            breeze_root = t / "breeze"
            _normalize_breeze_layout(
                t / "extracted", breeze_root, "windows" if is_windows() else "linux"
            )
            self.assertTrue((breeze_root / "bin" / srv_name).is_file())
            self.assertTrue((breeze_root / "docs" / "readme.txt").is_file())

            prof = UserProfile(runtime_dir=str(t), breeze_dir=str(breeze_root))
            ok_v, msg_v = clone_breeze_voice(prof, t / "missing.wav", "你好", voice_id="中文非法")
            self.assertFalse(ok_v)
            self.assertIn("无效的音色名", msg_v)

    def test_install_napcat_from_archive(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_nap_") as tmp:
            t = Path(tmp)
            zpath = t / "NapCat.Shell.Windows.OneKey.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("napcat.bat", "@echo off\r\n")
            env = detect_environment(t, skip_network=True)
            prof = UserProfile(runtime_dir=str(t), napcat_dir=str(t / "napcat"))
            ok_i, msg = install_napcat(prof, env, napcat_archive=zpath)
            self.assertTrue(ok_i, msg)
            self.assertTrue((t / "napcat" / "napcat.bat").is_file())

    def test_qq_manifest_parsers_and_trusted_url_enforcement(self) -> None:
        fake_sha256 = "A" * 64
        yaml_ok = (
            "PackageVersion: 9.9.38.55173\n"
            "Installers:\n"
            "- Architecture: x64\n"
            "  InstallerUrl: https://qqdl.gtimg.cn/qqfile/QQNT/9.9.38/beta/abcd/QQ_x64.exe\n"
            f"  InstallerSha256: {fake_sha256}\n"
            "- Architecture: arm64\n"
            "  InstallerUrl: https://evil.example.com/QQ_arm64.exe\n"
            f"  InstallerSha256: {fake_sha256}\n"
        )
        res_x64 = parse_winget_qq_manifest(yaml_ok, "amd64")
        self.assertIsNotNone(res_x64)
        assert res_x64 is not None
        self.assertEqual(res_x64[0], "9.9.38.55173")
        self.assertEqual(res_x64[1], "QQ_x64.exe")
        self.assertEqual(res_x64[3], fake_sha256)
        # Untrusted domain must be rejected!
        self.assertIsNone(parse_winget_qq_manifest(yaml_ok, "arm64"))

        fake_sha512 = "B" * 128
        pkgbuild_ok = (
            "pkgver=3.2.36_55123\n"
            "_md5_prefix=deadbeef\n"
            '_src_prefix="linuxqq_${pkgver/_/-}"\n'
            'source_x86_64=("https://qqdl.gtimg.cn/qqfile/QQNT/9.9.38/beta/${_md5_prefix}/${_src_prefix}_amd64.deb")\n'
            f"sha512sums_x86_64=('{fake_sha512}')\n"
            'source_aarch64=("https://evil.example.com/linuxqq_arm64.deb")\n'
            f"sha512sums_aarch64=('{fake_sha512}')\n"
        )
        lin_x64 = parse_aur_linuxqq_pkgbuild(pkgbuild_ok, "x86_64")
        self.assertIsNotNone(lin_x64)
        assert lin_x64 is not None
        self.assertEqual(lin_x64[0], "3.2.36-55123")
        self.assertEqual(lin_x64[1], "linuxqq_3.2.36-55123_amd64.deb")
        self.assertEqual(lin_x64[3], fake_sha512)
        self.assertIsNone(parse_aur_linuxqq_pkgbuild(pkgbuild_ok, "arm64"))

        # install_qq_for_llbot reuses an existing qq_path offline without downloading
        with tempfile.TemporaryDirectory(prefix="dafeiyu_qq_") as tmp:
            t = Path(tmp)
            fake_qq = t / "QQ.exe"
            fake_qq.write_bytes(b"MZ")
            env = detect_environment(t, skip_network=True)
            prof = UserProfile(
                runtime_dir=str(t),
                qq_backend="llbot",
                llbot_mode="native",
                qq_path=str(fake_qq),
                components=ComponentFlags(astrbot=True, llbot=True, napcat=False),
            )
            ok_q, msg_q = install_qq_for_llbot(prof, env)
            self.assertTrue(ok_q, msg_q)
            self.assertEqual(prof.qq_path, str(fake_qq.resolve()))

    def test_download_truncation_416_fallback_and_live_doctor(self) -> None:
        server = socketserver.TCPServer(("127.0.0.1", 0), _MockServiceHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix="dafeiyu_doc_") as tmp:
                t = Path(tmp)
                # 1. Truncated primary must NOT leave corrupted partial data when falling back!
                dest = t / "file.bin"
                good_sha512 = hashlib.sha512(_MockServiceHandler.payload_bytes).hexdigest()
                download_file(
                    f"http://127.0.0.1:{port}/dl/truncated",
                    dest,
                    fallback_urls=[f"http://127.0.0.1:{port}/dl/good"],
                    expected_sha512=good_sha512,
                    progress=False,
                )
                self.assertEqual(dest.read_bytes(), _MockServiceHandler.payload_bytes)

                # 1b. Mismatched SHA-512 must raise and clean up .part
                dest_bad = t / "bad512.bin"
                with self.assertRaises(RuntimeError):
                    download_file(
                        f"http://127.0.0.1:{port}/dl/good",
                        dest_bad,
                        expected_sha512="0" * 128,
                        progress=False,
                    )
                self.assertFalse(dest_bad.exists())
                self.assertFalse(dest_bad.with_name(dest_bad.name + ".part").exists())

                # 2. HTTP 416 oversized .part resets and downloads cleanly from byte 0
                dest2 = t / "file416.bin"
                part2 = dest2.with_name(dest2.name + ".part")
                part2.write_bytes(b"X" * (len(_MockServiceHandler.payload_bytes) + 50))
                download_file(
                    f"http://127.0.0.1:{port}/dl/good",
                    dest2,
                    progress=False,
                )
                self.assertEqual(dest2.read_bytes(), _MockServiceHandler.payload_bytes)

                # 3. Live doctor checks against mock HTTP server
                srv_name = "breeze-server.exe" if is_windows() else "breeze-server"
                (t / "breeze" / "bin").mkdir(parents=True)
                (t / "breeze" / "bin" / srv_name).write_bytes(b"bin")
                (t / "breeze" / "models").mkdir(parents=True)
                (t / "breeze" / "models" / "breeze-tts-2-q8_0.gguf").write_bytes(b"gguf")
                (t / "breeze" / "voices").mkdir(parents=True)
                (t / "breeze" / "voices" / "dafeiyu.breeze").write_bytes(b"BRZV")

                emb_srv = "llama-server.exe" if is_windows() else "llama-server"
                (t / "embedding" / "bin").mkdir(parents=True)
                (t / "embedding" / "bin" / emb_srv).write_bytes(b"bin")
                (t / "embedding" / "models").mkdir(parents=True)
                (t / "embedding" / "models" / "bge-m3-Q4_K_M.gguf").write_bytes(b"gguf")

                for m in COMFY_MOSS_MODELS:
                    mp = t / "shared-models" / "models" / m["subdir"] / m["filename"]
                    mp.parent.mkdir(parents=True, exist_ok=True)
                    mp.write_bytes(b"weights")

                profile = UserProfile(
                    runtime_dir=str(t),
                    owner_qq="888001",
                    bot_qq="888002",
                    ws_reverse_token=_mk_key("tok", "w", 12),
                    napcat_webui_token=_mk_key("tok", "u", 12),
                    nvidia_api_key=_mk_key("nvapi", "k", 24),
                    nvidia_api_base=f"http://127.0.0.1:{port}/v1",
                    astrbot_port=port,
                    ws_reverse_port=port,
                    breeze_port=port,
                    comfyui_port=port,
                    ollama_port=port,
                    astrbot_dir=str(t / "astrbot"),
                    napcat_dir=str(t / "napcat"),
                    breeze_dir=str(t / "breeze"),
                    comfyui_dir=str(t / "comfyui"),
                    comfyui_shared_models_dir=str(t / "shared-models"),
                    embedding_backend="llama-server",
                    embedding_dir=str(t / "embedding"),
                    components=ComponentFlags(
                        astrbot=True,
                        napcat=True,
                        nvidia_api=True,
                        deepseek_api=False,
                        breeze=True,
                        comfyui=True,
                        ollama=True,
                    ),
                )
                wire_all(profile)
                results = run_doctor(profile, live_api=True)
                report_str = format_doctor_report(results)

                by_name = {r.name: r for r in results}
                self.assertEqual(by_name["NapCat <-> AstrBot 连接对齐"].status, "PASS", report_str)
                self.assertEqual(by_name["NVIDIA Free API 测活"].status, "PASS", report_str)
                self.assertEqual(by_name["Breeze 服务探活"].status, "PASS", report_str)
                self.assertEqual(by_name["ComfyUI 服务探活"].status, "PASS", report_str)
                self.assertEqual(by_name["本地向量引擎与模型 (llama-server)"].status, "PASS", report_str)
                self.assertEqual(by_name["本地向量接口实测 (llama-server)"].status, "PASS", report_str)
                self.assertEqual(by_name["5 个内置修复插件"].status, "PASS", report_str)
                self.assertFalse(any(r.status == "FAIL" for r in results), report_str)

                # Legacy Ollama backend check also passes against the same OpenAI /v1/embeddings mock
                profile.embedding_backend = "ollama"
                ollama_results = run_doctor(profile, live_api=True)
                ollama_by_name = {r.name: r for r in ollama_results}
                self.assertEqual(ollama_by_name["Ollama 向量接口实测"].status, "PASS")
        finally:
            server.shutdown()
            server.server_close()

    def test_resolve_llama_cpp_asset_and_noninteractive_qq_uac_skip(self) -> None:
        from unittest import mock

        fake_releases = [
            {
                "tag_name": "v1.1.1",
                "draft": False,
                "assets": [{"name": "source.tar.gz", "browser_download_url": "https://example.com/a"}],
            },
            {
                "tag_name": "b13004",
                "draft": False,
                "assets": [
                    {
                        "name": "llama-b13004-bin-win-cpu-x64.zip",
                        "browser_download_url": "https://github.com/ggml-org/llama.cpp/releases/download/b13004/llama-b13004-bin-win-cpu-x64.zip",
                        "digest": "sha256:" + ("a" * 64),
                    }
                ],
            },
        ]
        with mock.patch("dafeiyu_kit.installers.http_get_json", return_value=(200, fake_releases)):
            tag, fname, url, sha = resolve_llama_cpp_release_asset("windows", "amd64")
            self.assertEqual(tag, "b13004")
            self.assertEqual(fname, "llama-b13004-bin-win-cpu-x64.zip")
            self.assertTrue(url.endswith(fname))
            self.assertEqual(sha, "a" * 64)

        with tempfile.TemporaryDirectory(prefix="dafeiyu_uac_") as tmp:
            t = Path(tmp)
            env = detect_environment(t, skip_network=True)
            env.os_name = "windows"
            env.arch = "amd64"
            prof = UserProfile(
                runtime_dir=str(t),
                deploy_mode="native",
                qq_backend="llbot",
                llbot_mode="native",
                components=ComponentFlags(astrbot=True, llbot=True, napcat=False, ollama=False),
            )
            fake_exe = t / "downloads" / "QQ_test.exe"
            fake_exe.parent.mkdir(parents=True, exist_ok=True)
            fake_exe.write_bytes(b"MZ")
            with (
                mock.patch("dafeiyu_kit.installers.detect_qq_executable", return_value=None),
                mock.patch("dafeiyu_kit.installers._is_windows_admin", return_value=False),
                mock.patch(
                    "dafeiyu_kit.installers.resolve_official_qq_download",
                    return_value=("9.9.38", "QQ_test.exe", "https://qqdl.gtimg.cn/qqfile/x.exe", "0" * 64, "sha256"),
                ),
                mock.patch("dafeiyu_kit.installers.download_file", return_value=fake_exe),
                mock.patch("dafeiyu_kit.installers.run_cmd") as mock_run,
            ):
                ok_qq, msg_qq = install_qq_for_llbot(prof, env, non_interactive=True)
                self.assertFalse(ok_qq)
                self.assertIn("--runtime-dir", msg_qq)
                self.assertIn("--llbot-mode direct", msg_qq)
                mock_run.assert_not_called()

            # Optional livingmemory plugin must NOT be cloned when local embedding is disabled
            with mock.patch("dafeiyu_kit.installers._git_clone") as mock_clone:
                _install_optional_astrbot_plugins(prof)
                mock_clone.assert_not_called()

    def test_tar_intra_dir_so_symlinks_allowed_but_escaping_blocked(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_tar_sym_") as tmp:
            t = Path(tmp)
            # 1. Legitimate Linux llama.cpp tarball with chained intra-dir .so symlinks
            good_tar = t / "llama-linux.tar.gz"
            with tarfile.open(good_tar, "w:gz") as tf:
                for fname, payload in (
                    ("llama-b13004/llama-server", b"ELF-BIN"),
                    ("llama-b13004/libllama.so.1.1.1", b"ELF-SO"),
                    ("llama-b13004/llama-bench", b"SKIP-ME"),
                ):
                    ti = tarfile.TarInfo(fname)
                    ti.size = len(payload)
                    tf.addfile(ti, io.BytesIO(payload))
                for sname, target in (
                    ("llama-b13004/libllama.so.1", "libllama.so.1.1.1"),
                    ("llama-b13004/libllama.so", "libllama.so.1"),
                ):
                    si = tarfile.TarInfo(sname)
                    si.type = tarfile.SYMTYPE
                    si.linkname = target
                    tf.addfile(si)

            # Default mode MUST still reject symlinks
            with self.assertRaises(ValueError):
                _safe_extract_tar(good_tar, t / "strict_out")

            # Intra-dir symlink mode succeeds and normalizes cleanly
            ext_dir = t / "ext"
            _safe_extract_tar(good_tar, ext_dir, allow_intra_dir_symlinks=True)
            embed_root = t / "embedding"
            _normalize_llama_server_layout(ext_dir, embed_root, "linux")
            self.assertTrue((embed_root / "bin" / "llama-server").exists())
            self.assertTrue((embed_root / "bin" / "libllama.so.1.1.1").exists())
            self.assertTrue((embed_root / "bin" / "libllama.so.1").exists())
            self.assertTrue((embed_root / "bin" / "libllama.so").exists())
            self.assertFalse((embed_root / "bin" / "llama-bench").exists())

            # 2. Escaping / cross-directory symlink MUST STILL BE REJECTED even when allow_intra_dir_symlinks=True
            for evil_target in ("../etc/passwd", "/etc/passwd", "sub/lib.so"):
                bad_tar = t / f"evil_{abs(hash(evil_target))}.tar.gz"
                with tarfile.open(bad_tar, "w:gz") as tf:
                    si = tarfile.TarInfo("llama-b13004/libevil.so")
                    si.type = tarfile.SYMTYPE
                    si.linkname = evil_target
                    tf.addfile(si)
                with self.assertRaises(ValueError):
                    _safe_extract_tar(bad_tar, t / "evil_out", allow_intra_dir_symlinks=True)

    def test_git_clone_no_git_and_git_failure_zip_fallback(self) -> None:
        from unittest import mock

        # 1. URL builder parses GitHub URLs, puts default_branch first, rejects non-GitHub hosts
        with mock.patch(
            "dafeiyu_kit.installers.http_get_json",
            return_value=(200, {"default_branch": "master"}),
        ):
            urls = _github_repo_zip_urls("https://github.com/AstrBotDevs/AstrBot.git")
        self.assertEqual(
            urls,
            [
                "https://github.com/AstrBotDevs/AstrBot/archive/refs/heads/master.zip",
                "https://github.com/AstrBotDevs/AstrBot/archive/refs/heads/main.zip",
            ],
        )
        self.assertEqual(_github_repo_zip_urls("https://evil.example.com/a/b.git"), [])

        # Build a synthetic GitHub-style repo zip with a single top-level <repo>-master/ wrapper dir
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("AstrBot-master/main.py", "print('hello astrbot')\n" * 20)
            zf.writestr("AstrBot-master/requirements.txt", "aiohttp>=3.9\n")
            zf.writestr("AstrBot-master/astrbot/__init__.py", "__version__ = '4.30'\n")
        repo_zip_bytes = zip_buf.getvalue()

        class _ZipHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:
                if self.path == "/repo-master.zip":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Length", str(len(repo_zip_bytes)))
                    self.end_headers()
                    self.wfile.write(repo_zip_bytes)
                else:
                    self.send_response(404)
                    self.end_headers()

        server = socketserver.TCPServer(("127.0.0.1", 0), _ZipHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix="dafeiyu_nogit_") as tmp:
                t = Path(tmp)
                # 2. Missing git -> directly downloads .zip and strips AstrBot-master/
                dest1 = t / "astrbot_nogit"
                with (
                    mock.patch("dafeiyu_kit.installers.find_executable", return_value=None),
                    mock.patch(
                        "dafeiyu_kit.installers._github_repo_zip_urls",
                        return_value=[
                            f"http://127.0.0.1:{port}/missing.zip",
                            f"http://127.0.0.1:{port}/repo-master.zip",
                        ],
                    ),
                ):
                    _git_clone("https://github.com/AstrBotDevs/AstrBot.git", dest1)
                self.assertTrue((dest1 / "main.py").is_file())
                self.assertTrue((dest1 / "requirements.txt").is_file())
                self.assertTrue((dest1 / "astrbot" / "__init__.py").is_file())
                self.assertFalse((dest1 / "AstrBot-master").exists())

                # 3. Existing git failing repeatedly -> falls back cleanly to .zip archive
                dest2 = t / "astrbot_gitfail"
                fake_fail = mock.Mock(returncode=128, stdout="", stderr="fatal: Recv failure")
                with (
                    mock.patch("dafeiyu_kit.installers.find_executable", return_value="/usr/bin/git"),
                    mock.patch("dafeiyu_kit.installers.run_cmd", return_value=fake_fail),
                    mock.patch("dafeiyu_kit.installers.time.sleep"),
                    mock.patch(
                        "dafeiyu_kit.installers._github_repo_zip_urls",
                        return_value=[f"http://127.0.0.1:{port}/repo-master.zip"],
                    ),
                ):
                    _git_clone("https://github.com/AstrBotDevs/AstrBot.git", dest2)
                self.assertTrue((dest2 / "main.py").is_file())
        finally:
            server.shutdown()
            server.server_close()

    def test_china_github_mirror_requires_sha256_for_binaries(self) -> None:
        from unittest import mock

        bin_url = "https://github.com/ggml-org/llama.cpp/releases/download/b13065/llama.zip"
        # Disabled -> official only
        self.assertEqual(
            _github_download_urls(bin_url, use_china_mirror=False, require_sha256=True, sha256_hex="a" * 64),
            [bin_url],
        )
        # Enabled WITHOUT sha256 -> MUST stay official only (never untrusted MITM binary!)
        self.assertEqual(
            _github_download_urls(bin_url, use_china_mirror=True, require_sha256=True, sha256_hex=None),
            [bin_url],
        )
        # Enabled WITH sha256 -> verified China mirrors first, official fallback last
        mirrored = _github_download_urls(
            bin_url, use_china_mirror=True, require_sha256=True, sha256_hex="a" * 64
        )
        self.assertGreater(len(mirrored), 1)
        self.assertTrue(mirrored[0].startswith("https://gh-proxy.org/https://github.com/"))
        self.assertEqual(mirrored[-1], bin_url)

        with mock.patch(
            "dafeiyu_kit.installers.http_get_json",
            return_value=(200, {"default_branch": "master"}),
        ):
            zip_urls = _github_repo_zip_urls(
                "https://github.com/AstrBotDevs/AstrBot.git", use_china_mirror=True
            )
        self.assertTrue(zip_urls[0].startswith("https://gh-proxy.org/https://github.com/"))
        self.assertIn("https://github.com/AstrBotDevs/AstrBot/archive/refs/heads/master.zip", zip_urls)


if __name__ == "__main__":
    unittest.main()
