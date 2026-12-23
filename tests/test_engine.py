"""Local tests for the real offline H3 packer. Does not run inference."""
import io
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import (Engine, Image, make_job, normalize_image, prepare, read_json,
                    write_json)


def fixture_asset(assets, fmt="PNG", color="#173460"):
    buffer = io.BytesIO()
    Image.new("RGB", (540, 780), color).save(buffer, format=fmt)
    result = normalize_image(buffer.getvalue(), assets)
    assert result["cropped"]
    return result["id"]


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.assets = self.root / "assets"
        self.assets.mkdir()
        self.refs = [fixture_asset(self.assets, fmt, color) for fmt, color in
                     [("PNG", "red"), ("JPEG", "green"), ("WEBP", "blue")]]
        self.form = dict(prompt="慢慢推进，树叶随风摇摆。\n只有风声。", refs=self.refs, seed=0)

    def test_validate(self):
        for asset in self.refs:
            with Image.open(self.assets / (asset+".png")) as pic:
                self.assertEqual(pic.size, (864,480))
                self.assertEqual(pic.format, "PNG")
        with self.assertRaises(ValueError):
            normalize_image(b"not a photo", self.assets)
        for change in [dict(prompt=" "),dict(refs=[]),dict(refs=["../x"]),dict(duration=4),
                       dict(method="anything"),dict(effects=["paint","cel"]),dict(seed=-5)]:
            with self.assertRaises(ValueError):
                make_job({**self.form, **change}, self.assets)

    def test_pack_verify(self):
        for i, (method, duration, effects, frames) in enumerate([
            ("turbo8",5,[],[0]), ("pika6",7,["paint"],[0,167]),
            ("turbo4",15,["camera","grade"],[0,180,359])
        ]):
            folder = self.root / ("测试 目录 " + method)
            folder.mkdir()
            job = make_job(dict(self.form, method=method, refs=self.refs[:i+1],
                                duration=duration, effects=effects), self.assets)
            base, args = prepare(folder, job, self.assets)
            for op in ("打包","核包"):
                sp.run([*base,op,*args],check=True)
            data = read_json(folder/"H3/交接.json")
            enc = read_json(folder/"H3/encode.json")
            sample = read_json(folder/"H3/sample.json")
            self.assertEqual(data["method"],method)
            self.assertEqual(data["keep"],24*duration)
            self.assertEqual([a["frame"] for a in data["references"]],frames)
            self.assertEqual([a["sha256"] for a in data["references"]],job["refs"])
            self.assertEqual([item["id"] for item in data.get("loras",[])],effects)
            self.assertIn(job["prompt"], enc["2"]["inputs"]["text"])
            self.assertEqual(sample["6"]["inputs"]["noise_seed"],0)

    def test_serial_cancel_restart(self):
        class Slow(Engine):
            def render(self,job):
                self.invoke(job,self.jobs/job["id"],[sys.executable,"-c","import time; time.sleep(60)"])
        with mock.patch("engine.preflight"):
            engine = Slow(self.root)
            first = engine.add(self.form)
            second = engine.add(self.form)
            time.sleep(.4)
            self.assertEqual(engine.records[first["id"]]["state"],"running")
            self.assertEqual(engine.records[second["id"]]["state"],"queued")
            with self.assertRaises(ValueError):
                engine.stop_when_idle()
            engine.cancel(second["id"])
            engine.cancel(first["id"])
            for _ in range(40):
                if engine.records[first["id"]]["state"] == "cancelled":
                    break
                time.sleep(.1)
            self.assertEqual([j["state"] for j in engine.snapshot()["jobs"]],["cancelled","cancelled"])
            engine.stop_when_idle()
            with self.assertRaises(ValueError):
                engine.add(self.form)
            path = engine.jobs/first["id"]/"job.json"
            write_json(path, dict(read_json(path),state="running"))
            self.assertEqual(Slow(self.root).records[first["id"]]["state"],"failed")


if __name__=="__main__":
    unittest.main()
