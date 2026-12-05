"""Tests for environment detection, GPU/CUDA parsing, proxy redaction, and validators."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

STARTER_ROOT = Path(__file__).resolve().parents[1]
if str(STARTER_ROOT) not in sys.path:
    sys.path.insert(0, str(STARTER_ROOT))

from dafeiyu_kit.detect import (
    _detect_vulkan,
    detect_environment,
    format_env_report,
    is_virtual_gpu,
    parse_nvidia_smi_output,
    parse_version_tuple,
    select_pytorch_flavor,
)
from dafeiyu_kit.models import GpuInfo
from dafeiyu_kit.utils import (
    generate_strong_password,
    is_ascii_no_spaces,
    is_safe_batch_path,
    is_valid_docker_image,
    is_valid_ollama_model,
    is_valid_qq,
    is_valid_voice_id,
    mask_secret,
    redact_url,
    validate_http_url,
)


class TestDetectAndUtils(unittest.TestCase):
    def test_parse_version_tuple(self) -> None:
        self.assertEqual(parse_version_tuple("Python 3.12.16"), (3, 12, 16))
        self.assertEqual(parse_version_tuple("ldd (Ubuntu GLIBC 2.39-0ubuntu8) 2.39"), (2, 39))
        self.assertIsNone(parse_version_tuple("no version here"))

    def test_parse_nvidia_smi_output(self) -> None:
        query = "NVIDIA GeForce RTX 4070 Laptop GPU, 8188, 566.14\nNVIDIA RTX 3060, 12288, 566.14\n"
        header = "| NVIDIA-SMI 566.14   Driver Version: 566.14   CUDA Version: 12.7 |"
        gpus = parse_nvidia_smi_output(query, header)
        self.assertEqual(len(gpus), 2)
        self.assertEqual(gpus[0].vendor, "nvidia")
        self.assertEqual(gpus[0].vram_mb, 8188)
        self.assertEqual(gpus[0].cuda_version, "12.7")
        self.assertAlmostEqual(gpus[1].vram_gb, 12.0)

    def test_select_pytorch_flavor(self) -> None:
        self.assertEqual(
            select_pytorch_flavor([GpuInfo("RTX 5090", "nvidia", 32768, cuda_version="12.8")], "windows"),
            "cu128",
        )
        self.assertEqual(
            select_pytorch_flavor([GpuInfo("RTX 4070", "nvidia", 8192, cuda_version="12.6")], "linux"),
            "cu126",
        )
        self.assertEqual(
            select_pytorch_flavor([GpuInfo("RTX 3060", "nvidia", 12288, cuda_version="12.4")], "windows"),
            "cu124",
        )
        # Old CUDA < 11.8 must fall back to CPU instead of incompatible cu124
        self.assertEqual(
            select_pytorch_flavor([GpuInfo("GTX 970", "nvidia", 4096, cuda_version="11.4")], "linux"),
            "cpu",
        )
        self.assertEqual(
            select_pytorch_flavor([GpuInfo("RX 7900 XTX", "amd", 24576)], "linux"),
            "rocm",
        )
        self.assertEqual(
            select_pytorch_flavor([GpuInfo("RX 7900 XTX", "amd", 24576)], "windows"),
            "cpu",
        )
        self.assertEqual(select_pytorch_flavor([], "linux"), "cpu")

    def test_validators_and_redaction(self) -> None:
        self.assertTrue(is_ascii_no_spaces("/opt/dafeiyu-runtime"))
        self.assertFalse(is_ascii_no_spaces("/opt/大肥鱼/runtime"))
        self.assertFalse(is_ascii_no_spaces("/opt/my runtime"))

        self.assertTrue(is_safe_batch_path("/opt/dafeiyu"))
        self.assertFalse(is_safe_batch_path("/opt/bad&calc"))
        self.assertFalse(is_safe_batch_path("/opt/%TEMP%/x"))

        self.assertTrue(is_valid_voice_id("dafeiyu"))
        self.assertTrue(is_valid_voice_id("voice_01-test"))
        self.assertFalse(is_valid_voice_id("大肥鱼"))
        self.assertFalse(is_valid_voice_id("bad voice"))
        self.assertFalse(is_valid_voice_id("a/b"))

        self.assertTrue(is_valid_qq("123456"))
        self.assertFalse(is_valid_qq("012345"))
        self.assertFalse(is_valid_qq("12345&calc"))

        self.assertTrue(is_valid_docker_image("soulter/astrbot:v4.30.3"))
        self.assertFalse(is_valid_docker_image("img\n    privileged: true"))

        self.assertTrue(is_valid_ollama_model("bge-m3:latest"))
        self.assertFalse(is_valid_ollama_model("--insecure"))

        pwd = generate_strong_password(16)
        self.assertEqual(len(pwd), 16)
        self.assertTrue(any(c.isupper() for c in pwd))
        self.assertTrue(any(c.islower() for c in pwd))
        self.assertTrue(any(c.isdigit() for c in pwd))

        self.assertEqual(mask_secret(""), "<未配置>")
        self.assertEqual(mask_secret("short9999"), "****")
        self.assertNotIn("len=", mask_secret("a" * 20))

        self.assertEqual(
            redact_url("http://alice:superpass@127.0.0.1:7890/path?token=abc"),
            "http://***@127.0.0.1:7890/path",
        )

        # URL scheme checks
        self.assertEqual(validate_http_url("https://api.github.com/zen")[0], "https")
        self.assertEqual(validate_http_url("http://127.0.0.1:8137/health")[0], "http")
        with self.assertRaises(ValueError):
            validate_http_url("file:///etc/passwd")
        with self.assertRaises(ValueError):
            validate_http_url("http://example.com/v1")

    def test_live_detect_environment_offline(self) -> None:
        with tempfile.TemporaryDirectory(prefix="dafeiyu_det_") as tmp:
            rep = detect_environment(Path(tmp), skip_network=True)
            self.assertIn(rep.os_name, ("windows", "linux", "darwin"))
            self.assertGreaterEqual(rep.cpu_cores, 1)
            self.assertIn("python", rep.tools)
            self.assertTrue(rep.tools["python"].found)
            text = format_env_report(rep)
            self.assertIn("系统平台", text)
            self.assertIn("智能推荐方案", text)

    def test_virtual_gpu_excluded_from_hardware_vulkan(self) -> None:
        self.assertTrue(is_virtual_gpu("VMware SVGA 3D"))
        self.assertTrue(is_virtual_gpu("Microsoft Basic Display Adapter"))
        self.assertTrue(is_virtual_gpu("llvmpipe (LLVM 15.0.7, 256 bits)"))
        self.assertFalse(is_virtual_gpu("NVIDIA GeForce RTX 4070 Laptop GPU"))

        from unittest import mock

        with mock.patch("dafeiyu_kit.detect.find_executable", return_value=None):
            ok_v, detail = _detect_vulkan("windows", [GpuInfo("VMware SVGA 3D", "unknown")])
            self.assertFalse(ok_v)
            self.assertIn("VMware SVGA 3D", detail)


if __name__ == "__main__":
    unittest.main()
