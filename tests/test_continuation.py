"""Offline media and scheduler coverage for new takes, including external video routes."""
from pathlib import Path
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image
import media
from engine import Engine, Scheduler, normalize_image


def frame(path, n):
    return Image.open(io.BytesIO(media.decode_frame(path, n))).convert("RGB").getpixel((12, 12))


def audio(path):
    return subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a",
                                    "-c:a", "copy", "-f", "adts", "-"])


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.engine = Engine(self.root, Scheduler(start=False))
        self.enterContext(patch("engine.preflight"))

    def clip(self, color):
        dest = self.root / (color + ".mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=144x80:r=24:d=1",
                        "-f", "lavfi", "-i", "sine=duration=1", "-c:v", "libx264", "-c:a", "aac",
                        str(dest)], check=True)
        return dest

    def api_plan(self, provider, mode):
        choices = self.engine.scheduler.video_profiles.configure(dict(action="save", provider=provider,
            key="test-only", url="https://example.invalid/v1", models=["offline"]))["choices"]
        profile = next(c for c in choices if c["provider"] == provider)
        return dict(provider="api", videoApi=profile, duration=profile["durations"][0], size=profile["sizes"][0],
                    shotId=provider, mode=mode, prompt="转身")

    def test_local_api_chain_and_cut_entry(self):
        red, blue = self.clip("red"), self.clip("blue")
        guide = normalize_image(media.decode_frame(red, 0), self.engine.assets, preserve=True)["id"]
        extra = normalize_image(media.decode_frame(blue, 0), self.engine.assets, preserve=True)["id"]
        plans = [dict(shotId="a", prompt="第一镜", mode="t2va"),
                 dict(shotId="b", prompt="延续", mode="ref2va", refs=[extra],
                      tail=dict(canvas=True, source="a", pick=None)),
                 dict(self.api_plan("videos", "fl2va"), tail=dict(source="b", pick=23, entry=9)),
                 dict(self.api_plan("ark", "ref2va"), tail=dict(source="videos", pick=None, canvas=True)),
                 dict(self.api_plan("minimax", "fl2va"), tail=dict(source="ark", pick=100, canvas=True))]
        engine = self.engine
        engine.add_many(plans)
        observed = []
        def render(job):
            observed.append(job.copy())
            shutil.copyfile(red if job["shotId"] == "a" else blue, engine.jobs / job["id"] / "video.mp4")
        engine.render = engine.generate_video_api = render
        for i, plan in enumerate(plans):
            _, job = engine.scheduler.take()
            engine.process_job(job)
            self.assertEqual(job["state"], "done", job.get("error"))
            if not i:
                continue
            prev = observed[i-1]
            self.assertEqual(job["tailJob"], prev["id"])
            self.assertEqual(job["tailFrame"], 23)
            current = engine.jobs / job["id"] / "video.mp4"
            self.assertEqual(media.frame_count(current), 24)
            self.assertEqual(audio(current), audio(blue))
            self.assertEqual(observed[i]["refs"][-1], job["startFrame"])
            if i == 1:
                self.assertEqual(job["refs"], [extra, guide])
                self.assertIn("<Picture 2>", job["prompt"])
                self.assertGreater(frame(current, 0)[0], 248)
                self.assertGreater(frame(current, 4)[2], 248)
            if i == 2:
                self.assertEqual(job["startAt"], 9)
        self.assertEqual(len(observed), 5)

    def test_still_and_trim_preserve_timing_and_audio(self):
        red, blue = self.clip("red"), self.clip("blue")
        key = normalize_image(media.decode_frame(red, 0), self.engine.assets, preserve=True)["id"]
        engine = self.engine
        engine.add(dict(shotId="static", prompt="首帧", refs=[key], startFrame=key))
        _, job = engine.scheduler.take()
        out = engine.jobs / job["id"] / "video.mp4"
        engine.render = lambda _: shutil.copyfile(blue, out)
        engine.process_job(job)
        self.assertEqual(job["state"], "done")
        self.assertGreater(frame(out, 0)[0], 248)
        media.align_start(out, engine.assets / (key + ".png"), 9, lambda args: subprocess.run(args, check=True))
        self.assertGreater(frame(out, 8)[2], 248)
        self.assertGreater(frame(out, 9)[0], 248)
        self.assertGreater(frame(out, 13)[2], 248)
        self.assertEqual(audio(out), audio(blue))
        self.assertEqual(media.frame_count(out), 24)

    def test_rejects_unrelated_images_bad_entry_and_extra_api_guide(self):
        parent = dict(shotId="a", prompt="上镜", mode="t2va")
        plan = self.api_plan("videos", "fl2va")
        key = normalize_image(media.decode_frame(self.clip("red"), 0), self.engine.assets, preserve=True)["id"]
        tail = dict(canvas=True, source="a", pick=None)
        for invalid in (dict(tail=tail, refs=[key]), dict(tail=dict(tail, entry=96)),
                        dict(tail=dict(tail, pick=True)), dict(startFrame="a"*64, refs=[key])):
            with self.assertRaises(ValueError):
                self.engine.add_many([parent, dict(plan, **invalid)])
        self.assertFalse(self.engine.records)

    def test_studio_tail_supports_target_end_frame(self):
        red, blue = self.clip("red"), self.clip("blue")
        end_ref = normalize_image(media.decode_frame(blue, 0), self.engine.assets, preserve=True)["id"]
        plans = [
            dict(shotId="drama-v-a", prompt="第一镜", mode="t2va"),
            dict(shotId="drama-v-b", prompt="首尾帧续拍", mode="fl2va", refs=[end_ref],
                 tail=dict(source="drama-v-a", pick=23)),
        ]
        self.engine.add_many(plans)
        observed = []
        def render(job):
            observed.append(job.copy())
            shutil.copyfile(red if job["shotId"] == "drama-v-a" else blue, self.engine.jobs / job["id"] / "video.mp4")
        self.engine.render = render
        for _ in plans:
            _, job = self.engine.scheduler.take()
            self.engine.process_job(job)
            self.assertEqual(job["state"], "done", job.get("error"))
        self.assertEqual(observed[1]["refs"], [observed[1]["startFrame"], end_ref])
