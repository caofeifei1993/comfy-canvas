"""A100 model routing tests. No model downloads, network or GPU."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import colab_deploy
import colab_link
import image_generation
import ltx_video
import ref2va
from colab_worker import Worker
from engine import make_job
from h3 import catalog, cloud_models, downloads, graphs, hf_access, suites
from test_engine import fixture_asset
from test_setup import Response


def inputs(graph, kind):
    return [node["inputs"] for node in graph.values() if node["class_type"] == kind]


class SuiteTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ref = fixture_asset(self.root)
        self.enterContext(patch.object(catalog, "MODELS", self.root / "models"))

    def test_vram_and_compatibility(self):
        self.assertEqual(suites.tier_for("a100-auto", 23034), 0)
        self.assertEqual(suites.tier_for("legacy", 81198), 0)
        self.assertEqual(suites.tier_for("a100-40", 81198), 40)
        self.assertEqual(suites.tier_for("a100-80", 40536), 40)
        for mib, tier in ((40536, 40), (81198, 80), (92000, 80)):
            address = colab_link.address_for("example")
            worker = Worker(self.root, None, address, 2**53, "A100", cloud_models.DriveCache(False),
                            vram=mib, profile="a100-auto")
            worker.tick()
            with patch.object(colab_link.Transport, "read", return_value=json.loads((self.root/"health.json").read_text())):
                info = colab_link.Transport(address).check()
            self.assertEqual(info["tier"], tier)
            self.assertIn("klein4", info["imageModels"])
            self.assertEqual("klein9" in info["imageModels"], tier == 80)
            self.assertIn("fastomni-40", info["videoModels"])
            if tier == 40:
                with self.assertRaisesRegex(ValueError, "显存"):
                    colab_link.check_ready(info, dict(videoModel="ltx25-80", mode="t2va", effects=[]))
            self.assertIn("sulphur3", info["videoModels"])
            self.assertIn("qwenpose", info["imageModels"])
            self.assertEqual(info["groups"], [])

    def test_omni_receipt_and_guidance(self):
        for model in suites.OMNI:
            job = make_job(dict(mode="ref2va", videoModel=model, refs=[self.ref], prompt="海风"), self.root)
            g, receipt = ref2va.build(job, graphs)
            self.assertEqual(catalog.video_route(receipt), model)
            self.assertEqual(receipt["steps"], 8)
            self.assertEqual(g["sample"]["2"]["class_type"], "MiniMaxH3SigmaShift")
            self.assertNotIn("lora_name", json.dumps(g))
            self.assertEqual(g["encode"]["1"]["class_type"], "CLIPLoader")
            self.assertEqual(g["decode"]["2"]["inputs"]["vae_name"], g["encode"]["3"]["inputs"]["vae_name"])
            self.assertIn("fasth3", g["sample"]["1"]["inputs"]["unet_name"])
        with self.assertRaises(ValueError):
            make_job(dict(mode="t2va", videoModel="fastomni-40", prompt="sea"), self.root)
        with self.assertRaises(ValueError):
            make_job(dict(mode="ref2va", videoModel="fastomni-80", refs=[self.ref], method="pika6", prompt="sea"), self.root)

    def test_ltx_sizes_steps_and_control(self):
        for model in suites.LTX:
            for method in ("ltx8", "ltxhd"):
                control = model in suites.CONTROL
                job = dict(mode="ref2va" if control else "fl2va", refs=[self.ref] if control else [self.ref]*3,
                           clip="abc" if control else None, size="720x1280", duration=5,
                           videoModel=model, method=method, prompt="sun", seed=1)
                g = ltx_video.graph(job)
                route = catalog.video_route(job)
                self.assertEqual(suites.UPSCALE in catalog.GROUPS[route], method == "ltxhd")
                self.assertEqual(suites.POSE in catalog.GROUPS[route], control)
                self.assertEqual(len(inputs(g, "SamplerCustomAdvanced")), 2 if method == "ltxhd" else 1)
                self.assertEqual(inputs(g, "ImageFromBatch")[0]["length"], 120)
                self.assertEqual(inputs(g, "LTXVEmptyLatentAudio")[0]["frames_number"], 121)
                self.assertEqual(inputs(g, "ImageCrop")[0]["width"], 720)
                self.assertEqual(len(inputs(g, "LTXVAddGuide")), 1 if control else (4 if method == "ltxhd" else 2))
                self.assertEqual(len(inputs(g, "LTXVCropGuides")), 1 if control or method != "ltxhd" else 2)
                self.assertEqual(len(inputs(g, "GetICLoRAParameters")), int(control))
                self.assertEqual(len(inputs(g, "LoadVideo")), int(control))
        for method in ("ltx8", "ltxhd"):
            two = ltx_video.graph(dict(mode="fl2va", refs=[self.ref, "b" * 64], clip=None, size="1280x720",
                                       duration=5, videoModel="ltx25-80", method=method, prompt="transition", seed=2))
            guides = inputs(two, "LTXVAddGuide")
            self.assertEqual(len(guides), 2 if method == "ltxhd" else 1)
            self.assertTrue(all(item["frame_idx"] == -1 and item["strength"] >= 0.9 for item in guides))
        job = make_job(dict(mode="t2va", videoModel="ltx25-40", prompt="海上日出"), self.root)
        self.assertEqual(job["method"], "ltx8")
        self.assertFalse(inputs(ltx_video.graph(job), "LoadImage"))
        for override in (dict(mode="ref2va", videoModel="union-40", refs=[self.ref]),
                         dict(method="turbo8"), dict(effects=["paint"]), dict(refs=[self.ref])):
            with self.assertRaises(ValueError):
                make_job(dict(job, **override), self.root)

    def test_klein(self):
        for model in suites.FLUX:
            for refs in ([], [self.ref]):
                job, _ = image_generation.plan(dict(provider="colab", model=model, size="1280x768",
                                                    prompt="city", refs=refs), None, self.root)
                g = image_generation.graph(job)
                self.assertEqual(len(inputs(g, "ReferenceLatent")), 2 * len(refs))
                self.assertEqual(inputs(g, "Flux2Scheduler")[0]["steps"], 4)
                self.assertEqual(inputs(g, "CLIPLoader")[0]["type"], "flux2")
        with self.assertRaises(ValueError):
            image_generation.cloud_plan(dict(model="klein4", size="768x768", refs=[self.ref]*3))

    def test_bundle_and_hashes(self):
        path = self.root / "code.zip"
        colab_deploy.bundle(path)
        with zipfile.ZipFile(path) as content:
            for name in ("ltx_video.py", "h3/suites.json", "h3/suites.py", "h3/motion.py", "h3/hf_access.py"):
                self.assertIn(name, content.namelist())
        for route, names in suites.GROUPS.items():
            self.assertTrue(set(names).issubset(catalog.FILES))
            self.assertTrue((set(names) & set(catalog.GROUPS["all"])).issubset(catalog.COMMON))
            self.assertEqual(set(cloud_models.files_for([route])), set(names))
        for row in suites.FILES.values():
            self.assertRegex(row["sha256"], "^[a-f0-9]{64}$")
            if "repo" in row:
                self.assertRegex(row["revision"], "^[a-f0-9]{40}$")

    def test_token_stays_on_hub(self):
        value = "hf_" + "x" * 30
        with patch.object(downloads, "hf_access", value):
            for i, (host, gated) in enumerate((("huggingface.co", True), ("example.invalid", True),
                                               ("huggingface.co", False))):
                with patch.object(downloads, "urlopen", return_value=Response(b"x")) as fetch:
                    downloads.receive("https://" + host + "/test", self.root / str(i), 1,
                                      lambda _: None, Mock(is_set=lambda: False), gated=gated)
                    r = fetch.call_args.args[0]
                    self.assertEqual("Authorization" in r.unredirected_hdrs, i == 0)
                    self.assertNotIn("Authorization", r.headers)

    def test_token_is_not_in_notebook_code(self):
        token = "hf_" + "x" * 20
        session = SimpleNamespace(url="unused", token="", kernel_id=None, session_id=None)
        with patch("colab_cli.runtime.ColabRuntime") as runtime:
            def execute(code, **kwargs):
                self.assertNotIn(token, code)
                self.assertFalse(kwargs["store_history"])
                import re
                compile(code, "<authorization>", "exec")
                prompt = re.search("getpass.getpass\\('([^']+)'", code)[1]
                kwargs["stdin_hook"]({"content": dict(password=True, prompt=prompt)})
                return {"status": "ok"}
            client = runtime.return_value.kernel_client
            client.execute.side_effect = execute
            hf_access.update(session, "frame_" + "a"*24, token)
            client._manager.client.input.assert_called_once_with(token)
            runtime.return_value.stop.assert_called_once_with(shutdown_kernel=False)
