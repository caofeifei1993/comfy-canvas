"""Offline graph, framing and validation tests. No model server or inference."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageChops

from engine import make_job, normalize_image, prepare, read_json
from h3 import graphs, runner, video
import ref2va


class VideoSizeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.assets = self.root / "assets"
        self.assets.mkdir()
        self.source = self.root / "guide.png"
        self.pic = Image.new("RGB", (720, 1280), "navy")
        self.pic.paste("red", (0, 0, 2, 1280))
        self.pic.paste("green", (718, 0, 720, 1280))
        self.pic.save(self.source)
        self.ref = normalize_image(self.source.read_bytes(), self.assets, preserve=True)["id"]
        self.form = dict(prompt="日光洒在湖面", seed=3, refs=[self.ref])

    def test_default_and_reject_unsupported(self):
        self.assertEqual(make_job(self.form, self.assets)["size"], "864x480")
        for value in ("", None, "480X864", "9999x9999", "0x0", [720, 1280], {}):
            with self.subTest(size=value), self.assertRaisesRegex(ValueError, "分辨率"):
                make_job(dict(self.form, size=value), self.assets)

    def test_all_presets_and_modes(self):
        for mode in ("fl2va", "ref2va", "t2va"):
            for size, output in video.PRESETS.items():
                with self.subTest(mode=mode, size=size):
                    job = make_job(dict(self.form, mode=mode, size=size,
                                        refs=[] if mode == "t2va" else [self.ref]), self.assets)
                    folder = self.root / job["id"]
                    folder.mkdir()
                    prepare(folder, job, self.assets)
                    path = folder / "镜头表.json"
                    plan = read_json(path)
                    if mode == "ref2va":
                        stages, receipt = ref2va.build(plan, graphs)
                    else:
                        stages, receipt = graphs.compile_one(plan, path, plan["shots"][0])
                    work = tuple((n+31)//32*32 for n in output)
                    for stage in ("sample", "encode"):
                        if stage == "encode" and mode == "t2va":
                            self.assertNotIn("4", stages[stage])
                            continue
                        latent = stages[stage]["4"]["inputs"]
                        self.assertEqual((latent["width"], latent["height"]), work)
                    self.assertEqual(receipt.get("output_size", [864, 480]), list(output))
                    self.assertEqual("output_size" in receipt, size != video.DEFAULT)
                    decode = stages["decode"]
                    if output == work:
                        self.assertEqual(decode["5"]["inputs"]["images"], ["4", 0])
                    else:
                        self.assertEqual(decode["5"]["inputs"]["images"], ["7", 0])
                        self.assertEqual(decode["7"]["inputs"], dict(image=["4", 0],
                            width=output[0], height=output[1], x=(work[0]-output[0])//2, y=(work[1]-output[1])//2))
                    if mode == "fl2va":
                        with Image.open(folder / "guide_0.png") as image:
                            self.assertEqual(image.size, work)
                            if output == self.pic.size:
                                actual = image.crop((8, 0, 728, 1280))
                                self.assertIsNone(ImageChops.difference(actual, self.pic).getbbox())
        self.assertEqual((self.assets / (self.ref + ".png")).read_bytes(), self.source.read_bytes())

    def test_pack_verify_and_decoded_dimensions(self):
        for mode, size in (("ref2va", "720x1280"), ("t2va", "768x768"), ("fl2va", "1280x720")):
            job = make_job(dict(self.form, mode=mode, size=size, method="pika6",
                                refs=[] if mode == "t2va" else [self.ref]), self.assets)
            folder = self.root / job["id"]
            folder.mkdir()
            cmd, args = prepare(folder, job, self.assets)
            for action in ("打包", "核包"):
                subprocess.run([*cmd, action, *args], check=True, stdout=subprocess.DEVNULL)
            receipt = read_json(folder / "H3/交接.json")
            w, h = video.PRESETS[size]
            track = dict(codec_type="video", avg_frame_rate="24/1", nb_read_frames="120", width=w, height=h)
            with patch("h3.validation.probe", return_value=[track]):
                runner.check_result("decode", [folder / "base.mp4"], receipt)
                track.update(width=864, height=480)
                with self.assertRaisesRegex(ValueError, "尺寸"):
                    runner.check_result("decode", [folder / "base.mp4"], receipt)


if __name__ == "__main__":
    unittest.main()
