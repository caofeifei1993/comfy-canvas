"""No model imports, services, or live downloads. File fixtures are a few bytes."""

import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import Engine
from h3 import catalog, diagnostics, downloads, install, launcher


class Response(io.BytesIO):
    def __init__(self, data, status=200, content_range=None):
        super().__init__(data)
        self.status = status
        self.headers = {"Content-Length": str(len(data)), "Content-Range": content_range}

    def geturl(self):
        return "https://example.invalid/file"


class Setup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.models = self.root / "models"
        for module in (catalog, downloads, launcher, diagnostics):
            self.enterContext(patch.object(module, "MODELS", self.models))
        for module in (launcher, diagnostics):
            self.enterContext(patch.object(module, "SHARED", self.root))

    def test_routes(self):
        ref = catalog.GROUPS["ref2va"]
        self.assertEqual(len(ref), 6)
        self.assertFalse(any("fl2va" in name for name in ref))
        self.assertEqual(len(set(ref) & set(catalog.GROUPS["pika6"])), 4)
        self.assertEqual(len(catalog.GROUPS["all"]), 17)
        for route in catalog.GROUPS.values():
            self.assertEqual(len(set(route)), len(route))
        for row in catalog.FILES.values():
            self.assertRegex(row["sha256"], "^[a-f0-9]{64}$")
            self.assertTrue(downloads.source_url(row).startswith("https://"))
        with patch.dict(os.environ, HF_ENDPOINT="http://example.invalid"):
            with self.assertRaises(ValueError):
                downloads.source_url(catalog.FILES[ref[0]])
        for invalid in ([], "../upscale", "https://example.invalid"):
            with self.assertRaises(ValueError):
                downloads.Transfers().start(invalid)

    def test_isolated_stage(self):
        cmd = launcher.command(self.root / "镜头 示例")
        config = json.loads(Path(cmd[-1]).read_text())["frame"]
        self.assertEqual(config["custom_nodes"], str(launcher.NODES))
        self.assertEqual(config["vae"], str(self.models / "vae"))
        self.assertEqual(cmd[cmd.index("--input-directory") + 1], str(self.root / "input"))
        self.assertIn("--offline", cmd)
        self.assertIn("conditioning.py", cmd)
        self.assertTrue((launcher.NODES / "conditioning.py").is_file())
        self.assertEqual(cmd[0], sys.executable)
        self.assertEqual(launcher.environment(True)["FRAME_LOCAL_SAMPLE"], "1")

    def test_graph_models_match_catalog(self):
        from h3 import graphs
        import ref2va

        enc, sample, audio = (graphs.BASE[key] for key in ("encode", "sample", "audio"))
        shared = {
            "text_encoders/" + enc["1"]["inputs"]["clip_name"],
            "vae/" + enc["3"]["inputs"]["vae_name"],
            "vae/" + audio["2"]["inputs"]["vae_name"],
        }
        self.assertTrue(shared.issubset(catalog.COMMON))
        self.assertIn("diffusion_models/" + sample["1"]["inputs"]["unet_name"], catalog.FL)
        self.assertIn("diffusion_models/" + ref2va.MODEL, catalog.REF)
        self.assertIn("loras/" + ref2va.LORA, catalog.REF)

    def test_gguf_patch(self):
        path = self.root / "loader.py"
        path.write_text('def example(arch):\n    if arch == "qwen2vl":\n        vsd = gguf_mmproj_loader(path)\n'
                        '    vsd = sd_map_replace(vsd, CLIP_VISION_SD_MAP)\n')
        install.patch_gguf(path)
        result = path.read_text()
        install.patch_gguf(path)
        self.assertEqual(result, path.read_text())
        self.assertIn("qwen3vl_merger", result)
        self.assertIn('if arch in ("qwen2vl", "qwen3vl"):', result)
        path.write_text(result.replace('arch in ("qwen2vl", "qwen3vl")', 'arch == "qwen2vl"'))
        install.patch_gguf(path)
        self.assertEqual(result, path.read_text())
        path.write_text("unknown = True")
        with self.assertRaises(ValueError):
            install.patch_gguf(path)
        self.assertEqual(path.read_text(), "unknown = True")

    def test_offline_doctor(self):
        with (
            patch.object(diagnostics, "COMFY", self.root / "empty"),
            patch.object(diagnostics, "occupied", return_value=True),
        ):
            info = diagnostics.inspect()
        self.assertTrue(any("8197" in issue for issue in info["issues"]))
        self.assertTrue(any("main.py" in issue for issue in info["issues"]))
        self.assertEqual(info["groups"][0]["count"], 6)
        self.assertFalse(self.models.exists())

    def test_download_blocks_jobs_and_shutdown(self):
        engine = Engine(self.root)
        engine.transfers.status = {"state": "running"}
        with self.assertRaisesRegex(ValueError, "下载"):
            engine.stop_when_idle()
        with self.assertRaisesRegex(ValueError, "下载"):
            engine.start_download("upscale")
        engine.transfers.status = {"state": "idle"}
        engine.records["mock"] = {"state": "running"}
        with self.assertRaisesRegex(ValueError, "任务"):
            engine.start_download("upscale")


class DownloadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.path = root / "file.bin"
        self.part = downloads.partial(self.path)
        self.cancel = threading.Event()
        data = b"sample"
        row = {
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "url": "https://example.invalid/file.bin",
        }
        for module in (catalog, downloads):
            self.enterContext(patch.object(module, "MODELS", root))
        self.enterContext(patch.dict(catalog.FILES, {"file.bin": row}))
        self.enterContext(patch.dict(catalog.GROUPS, {"upscale": ["file.bin"]}))
        self.enterContext(patch.object(downloads, "RESERVE", 0))
        self.net = self.enterContext(patch.object(downloads, "urlopen"))

    def transfer(self):
        downloads.download("upscale", lambda *args: None, self.cancel)

    def test_resume_and_reuse(self):
        self.part.write_bytes(b"sam")
        self.net.return_value = Response(b"ple", 206, "bytes 3-5/6")
        self.transfer()
        self.assertEqual(self.net.call_args.args[0].get_header("Range"), "bytes=3-")
        self.assertEqual(self.path.read_bytes(), b"sample")
        self.assertFalse(self.part.exists())
        self.transfer()
        self.net.assert_called_once()

    def test_server_ignores_range(self):
        self.part.write_bytes(b"sam")
        self.net.return_value = Response(b"sample")
        self.transfer()
        self.assertEqual(self.path.read_bytes(), b"sample")

    def test_corrupt_or_existing(self):
        self.net.return_value = Response(b"invald")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.transfer()
        self.assertFalse(self.path.exists())
        self.assertFalse(self.part.exists())
        for data in (b"old", b"broken"):
            self.path.write_bytes(data)
            with self.assertRaises(ValueError):
                self.transfer()
            self.assertEqual(self.path.read_bytes(), data)
        self.net.assert_called_once()

    def test_stop_and_invalid_range(self):
        self.part.write_bytes(b"sam")
        self.cancel.set()
        with self.assertRaises(InterruptedError):
            self.transfer()
        self.net.assert_not_called()
        self.cancel.clear()
        self.net.return_value = Response(b"ple", 206, "bytes 2-4/6")
        with self.assertRaisesRegex(ValueError, "续传范围"):
            self.transfer()
        self.assertEqual(self.part.read_bytes(), b"sam")

    def test_no_space(self):
        with patch.object(downloads, "RESERVE", 2**62):
            with self.assertRaisesRegex(ValueError, "空间不足"):
                self.transfer()
        self.net.assert_not_called()


if __name__ == "__main__":
    unittest.main()
