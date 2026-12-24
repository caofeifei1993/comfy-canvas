"""Check H3 text-only jobs and packages without launching ComfyUI."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_engine import make_job, prepare, read_json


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
