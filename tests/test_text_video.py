"""Check H3 text-only jobs and packages without launching ComfyUI."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from h3 import catalog, graphs, cloud_models
import ref2va

from test_engine import make_job, prepare, read_json, fixture_asset


class TextVideoTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.params = dict(mode="t2va", prompt="云影掠过山间的湖面。", duration=5, seed=17)

    def test_text_job_rejects_media_and_blank_prompts(self):
        for changes in (dict(refs=["a"*64]), dict(clip="a"*64), dict(audio="a"*64),
                        dict(prompt=" "), dict(mode="fl2va"), dict(mode="ref2va")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                make_job(dict(self.params, **changes), self.root)

    def test_text_graphs(self):
        for method in ("turbo8", "pika6", "turbo4"):
            with self.subTest(method=method):
                job = make_job(dict(self.params, method=method), self.root)
                folder = self.root / job["id"]
                folder.mkdir()
                cmd, args = prepare(folder, job, self.root)
                for action in ("打包", "核包"):
                    subprocess.run([*cmd, action, *args], check=True, stdout=subprocess.DEVNULL)
                package = folder / "H3"
                manifest = read_json(package / "交接.json")
                self.assertEqual((manifest["mode"], manifest["references"]), ("t2va", []))
                self.assertFalse(list((package / "input").iterdir()))
                enc = read_json(package / "encode.json")
                self.assertEqual(set(enc), {"1", "2", "20"})
                self.assertEqual(enc["20"]["inputs"]["conditioning"], ["2", 0])
                self.assertEqual(enc["2"]["inputs"]["text"], self.params["prompt"])
                sample = read_json(package / "sample.json")
                self.assertEqual(sample["4"]["class_type"], "EmptyMiniMaxH3LatentAV")
                self.assertEqual(sample["4"]["inputs"]["length"], 124)

    def test_sulphur_all_graphs_and_weight_routes(self):
        reference = fixture_asset(self.root)
        for model, primary in (("sulphur3", "s3_w4a8.safetensors"), ("sulphur3-bf16", "s3.safetensors")):
            for mode in ("t2va", "fl2va", "ref2va"):
                for method in (("pika6",) if mode == "ref2va" else ("turbo8", "pika6", "turbo4")):
                    with self.subTest(model=model, mode=mode, method=method):
                        job = make_job(dict(self.params, mode=mode, method=method, videoModel=model,
                                            refs=[] if mode == "t2va" else [reference]), self.root)
                        folder = self.root / job["id"]
                        folder.mkdir()
                        prepare(folder, job, self.root)
                        p = folder / "镜头表.json"
                        plan = read_json(p)
                        if mode == "ref2va":
                            g, receipt = ref2va.build(plan, graphs)
                            want = "s3_ref2va.safetensors"
                        else:
                            g, receipt = graphs.compile_one(plan, p, plan["shots"][0])
                            want = primary
                        self.assertEqual(receipt["videoModel"], model)
                        self.assertEqual(g["sample"]["1"]["inputs"]["unet_name"], want)
                        route = catalog.video_route(receipt)
                        self.assertEqual(route, catalog.video_route(job))
                        names = cloud_models.files_for([route])
                        self.assertEqual(len(names), 6)
                        self.assertEqual([n for n in names if n.startswith("diffusion_models/")],
                                         ["diffusion_models/" + want])
                        self.assertIn("loras/"+g["sample"]["2"]["inputs"]["lora_name"], names)
                        self.assertEqual(len(set(names) & set(catalog.GROUPS["all"])), 5)

    def test_unknown_models_never_fall_back_to_h3(self):
        for value in [None, "s3.safetensors", "../h3", {}, ["h3"]]:
            with self.assertRaisesRegex(ValueError, "视频模型"):
                make_job(dict(self.params, videoModel=value), self.root)
        job = make_job(self.params, self.root)
        self.assertNotIn("videoModel", job)
        self.assertEqual(catalog.video_route(job), "turbo8")
