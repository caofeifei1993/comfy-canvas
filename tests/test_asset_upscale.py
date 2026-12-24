"""Temporary project, synthetic inputs, and plain pixel resizing. No model worker."""
from contextlib import ExitStack
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image
from engine import Engine, ROOT, Scheduler
from projects import ORIGINAL, Projects
from server import Handler, ThreadingHTTPServer
from test_engine import fixture_asset
import media
import upscale


class OfflineEngine(Engine):
    def render(self, job):
        raise AssertionError("Material upscaling must never call H3")

    def invoke(self, job, folder, args):
        assert args[2] == str(ROOT / "upscale.py")

        def resize(frame, w, h):
            return Image.frombytes("RGB", (w, h), frame).resize((w * 2, h * 2)).tobytes()

        with patch("upscale.make_enhancer", return_value=resize):
            upscale.main(folder, args[-1])


def setup(stack):
    root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
    stack.enter_context(patch("upscale.available", return_value=["general", "anime"]))
    stack.enter_context(patch("upscale.upscale_missing", return_value=[]))
    stack.enter_context(patch("engine.preflight"))
    stack.enter_context(patch("ref2va.missing_weights", return_value=[]))
    return Projects(root, OfflineEngine, scheduler=Scheduler(start=False))


def silent_clip(engine):
    path = engine.data / "silent.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=80x96:rate=24:duration=2", "-c:v", "libx264", str(path)], check=True)
    with path.open("rb") as f:
        return media.receive(f, path.stat().st_size, "video", engine.assets)["id"]


class AssetUpscaleTests(unittest.TestCase):
    def setUp(self):
        self.projects = setup(self.enterContext(ExitStack()))
        self.engine = self.projects.engines[ORIGINAL]
        self.asset = fixture_asset(self.engine.assets)
        self.params = dict(asset=self.asset, kind="image", upscale="general2")

    def run_one(self, params):
        job = self.engine.enhance_asset(params)
        self.assertEqual(self.projects.queue_view()["waiting"][0]["sourceAsset"], params["asset"])
        with self.assertRaisesRegex(ValueError, "正在超分"):
            self.engine.enhance_asset(params)
        engine, queued = self.projects.scheduler.take()
        self.assertEqual(queued["id"], job["id"])
        with patch.object(engine, "render", side_effect=AssertionError("unexpected H3")) as render:
            engine.process_job(queued)
            render.assert_not_called()
        self.assertTrue(queued.get("upscaleReady"), queued)
        return self.engine.jobs / job["id"]

    def test_image_and_copy(self):
        folder = self.run_one(self.params)
        with Image.open(folder / "upscaled.png") as image:
            self.assertEqual(image.size, (1728, 960))
        self.assertEqual((folder / "original.png").read_bytes(),
                         (self.engine.assets / (self.asset + ".png")).read_bytes())
        board = dict(shots=[dict(id="s", materialId="m", pos=dict(gen=dict(x=0,y=0), result=dict(x=400,y=0)))],
                     materials=[dict(id="m", refs=[self.asset], pos=dict(x=0,y=0))],
                     upscalers=[dict(id="u", source="m", slot="image:0", job=folder.name, pos=dict(x=0,y=500))])
        self.projects.action(ORIGINAL, "save", dict(revision=0, board=board, write="test"))
        self.projects.copy_shot(self.projects.get(ORIGINAL), dict(shot="s", name="图片超分"))
        copied = next(k for k in self.projects.engines if k != ORIGINAL)
        target = self.projects.get(copied)["board"]
        node = target["upscalers"][0]
        self.assertEqual(node["source"], target["materials"][0]["id"])
        self.assertTrue((self.projects.engines[copied].jobs / node["job"] / "upscaled.png").is_file())

    def test_silent_portrait_video(self):
        key = silent_clip(self.engine)
        folder = self.run_one(dict(self.params, kind="video", asset=key))
        video = folder / "upscaled.mp4"
        self.assertFalse(media.has_audio(video))
        self.assertEqual(media.frame_count(video), 48)
        stream = media.probe(video)["streams"][0]
        self.assertEqual((stream["width"], stream["height"]), (160, 192))

    def test_validation_and_cancel(self):
        other = self.projects.engines[self.projects.create("另一个项目")["id"]]
        with self.assertRaises(ValueError):
            other.enhance_asset(self.params)
        for change in [dict(asset="../invalid"), dict(kind="audio"), dict(kind="video"), dict(upscale="general8")]:
            with self.assertRaises(ValueError):
                self.engine.enhance_asset(dict(self.params, **change))
        with patch("engine.shutil.copyfile", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.engine.enhance_asset(self.params)
        self.assertEqual(list(self.engine.jobs.iterdir()), [])
        job = self.engine.enhance_asset(self.params)
        self.assertEqual(self.engine.cancel(job["id"])["state"], "cancelled")
        self.assertTrue((self.engine.assets / (self.asset + ".png")).is_file())


def browser():
    with ExitStack() as stack:
        projects = setup(stack)
        engine = projects.engines[ORIGINAL]
        a, b = fixture_asset(engine.assets), fixture_asset(engine.assets, color="#567352")
        clip = silent_clip(engine)
        material = dict(id="m", index=1, frame=0, pos=dict(x=0, y=0), refs=[a, b], mode="ref2va",
                        viewMedia="image", clip=clip, clipDuration=2, clipHasAudio=False)
        shot = dict(id="s", index=1, materialId="m", duration=5, method="pika6", mode="ref2va",
                    effects=[], prompt="", pos=dict(gen=dict(x=470, y=0), result=dict(x=990, y=0)))
        projects.action(ORIGINAL, "save", dict(revision=0, write="fixture",
            board=dict(shots=[shot], materials=[material], serial=1, materialSerial=1, title="测试")))
        http = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        http.projects = projects
        threading.Thread(target=http.serve_forever, daemon=True).start()
        stack.callback(http.shutdown)
        threading.Thread(target=projects.scheduler.worker, daemon=True).start()
        subprocess.run(["node", str(ROOT / "tests/asset-upscale.cjs"), str(http.server_port), a, b, clip],
                       check=True, timeout=75)
        assert "torch" not in sys.modules and "spandrel" not in sys.modules


if __name__ == "__main__":
    browser() if "--browser" in sys.argv else unittest.main()
