"""Loopback fixtures only. No provider keys, ComfyUI or model execution."""
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import Engine, ROOT, Scheduler
from projects import Projects
from server import Handler
from test_engine import fixture_asset
from h3 import catalog
import video_models
import video_api

SECRET = "placeholder-test-credential"


class VideoTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.scheduler = Scheduler(start=False)
        self.engine = Engine(self.root, self.scheduler)
        self.profiles = self.scheduler.video_profiles
        self.photo = fixture_asset(self.engine.assets)
        self.preflight = self.enterContext(patch("engine.preflight"))

    def params(self, provider="videos", url="https://example.invalid/v1"):
        result = self.profiles.configure(dict(action="save", provider=provider, key=SECRET, url=url, models=["demo"]))
        choice = next(m for m in result["choices"] if m["provider"] == provider)
        self.assertNotIn(SECRET, json.dumps(result))
        return dict(mode="t2va", prompt="远处山峦，薄雾渐散", provider="api", videoApi=choice,
                    duration=choice["durations"][0], size=choice["sizes"][0])

    def test_local_inventory(self):
        rel = catalog.GROUPS["turbo4"][-1]
        with (patch.object(catalog, "MODELS", self.root / "shared"),
              patch.object(catalog, "COMFY", self.root),
              patch.dict(catalog.FILES, {rel: dict(size=3)})):
            second = self.root / "models" / rel
            second.parent.mkdir(parents=True)
            second.write_bytes(b"abc")
            self.assertTrue(catalog.installed(rel))
            self.assertEqual(catalog.model_path(rel), second)
            extra = self.root / "models/checkpoints/new.safetensors"
            extra.parent.mkdir()
            extra.touch()
            self.assertIn("checkpoints/" + extra.name, video_models.inventory()["unsupported"])
            override = catalog.MODELS / rel
            override.parent.mkdir(parents=True)
            override.touch()
            self.assertFalse(catalog.installed(rel))

    def test_profiles_and_validation(self):
        params = self.params()
        second = self.params("ark")
        self.assertEqual(len(self.profiles.choices()), 2)
        with self.assertRaises(ValueError):
            self.profiles.configure(dict(action="save", provider="videos", key="", models=["demo"],
                                         url="https://other.invalid/v1"))
        for wrong in (dict(params, videoApi=dict(params["videoApi"], key=SECRET)),
                      dict(params, provider="local"), dict(params, duration=5), dict(params, size="640x640"),
                      dict(params, mode="ref2va", refs=[self.photo]), dict(params, seed=42),
                      dict(second, mode="fl2va", refs=[self.photo] * 3)):
            with self.assertRaises(ValueError):
                self.engine.add(wrong)
        self.assertFalse(self.engine.records)
        with patch("image_api.keychain") as store:
            self.profiles.configure(dict(provider="videos", action="clear"))
            self.assertIn(b"video-api.videos", store.call_args.kwargs["service"])
        with self.assertRaises(ValueError):
            self.engine.add(params)
        self.assertEqual(len(self.profiles.choices()), 1)

    def test_api_bypasses_colab(self):
        self.scheduler.remote = {"videoModels": ["h3"]}
        with patch("engine.colab_link.check_ready", side_effect=AssertionError("No Colab calls")):
            job = self.engine.add(self.params())
        self.assertNotIn("backend", job)
        self.assertIn(job["id"], self.engine.video_requests)
        self.engine.cancel(job["id"])

    def test_queue_cancel_and_restart(self):
        params = self.params()
        first, second = self.engine.add_many([dict(params, shotId="a"), dict(params, shotId="b")])
        self.preflight.assert_not_called()
        self.engine.cancel(first["id"])
        self.assertEqual(list(self.engine.video_requests), [second["id"]])
        self.assertNotIn(SECRET, json.dumps(self.engine.snapshot()))
        reopened = Engine(self.root, Scheduler(start=False))
        self.assertEqual(reopened.records[second["id"]]["state"], "failed")
        with self.assertRaisesRegex(ValueError, "API"):
            reopened.resume_plan(second["id"])
        self.assertFalse(reopened.video_requests)

    def test_mixed_batch_and_rollback(self):
        api_job = dict(self.params(), shotId="api")
        local = dict(prompt="晴空", mode="t2va", shotId="mac")
        with patch("engine.preflight", side_effect=ValueError("missing")):
            with self.assertRaisesRegex(ValueError, "missing"):
                self.engine.add_many([api_job, local])
        self.assertFalse(self.engine.video_requests)
        self.assertFalse(self.engine.records)
        external, native = self.engine.add_many([api_job, local])
        self.preflight.assert_called_once()
        self.assertEqual(self.preflight.call_args.args[1]["id"], native["id"])
        self.assertEqual(list(self.engine.video_requests), [external["id"]])
        self.engine.cancel(external["id"])
        self.engine.cancel(native["id"])

    def test_errors_hide_provider_response(self):
        class Denied(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(401)
                self.end_headers()
                self.wfile.write(SECRET.encode())

        with ThreadingHTTPServer(("127.0.0.1", 0), Denied) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                self.engine.add(self.params(url=f"http://127.0.0.1:{server.server_port}/v1"))
                _, job = self.scheduler.take()
                with patch.object(self.engine, "render", side_effect=AssertionError("No inference")):
                    self.engine.process_job(job)
            finally:
                server.shutdown()
        self.assertEqual(job["state"], "failed")
        self.assertIn("401", job["error"])
        self.assertNotIn(SECRET, json.dumps(job))
        self.assertNotIn(SECRET, (self.engine.jobs / job["id"] / "canvas.log").read_text())

    def test_providers(self):
        for provider in ("ark", "minimax"):
            params = self.params(provider)
            job = self.engine.add(dict(params, mode="ref2va", refs=[self.photo], prompt="参考 <Picture 1>"))
            config = self.profiles.snapshot(job["videoApi"])
            folder = self.engine.jobs / job["id"]
            result = dict(status="succeeded", content=dict(url="https://example.invalid/result",
                                                          video_url="https://example.invalid/result"))
            if provider == "minimax":
                result = {"task": result}
            with (patch("video_api.rpc", side_effect=[dict(task_id="abc", id="abc"), result]) as rpc,
                  patch("image_api.public_media", return_value=nullcontext(io.BytesIO())) as media,
                  patch("video_api.download"), patch("video_api.convert")):
                video_api.generate(config, folder, job)
                body = json.loads(rpc.call_args_list[0].args[2])
                self.assertEqual(body["content"][1]["role"], "reference_image")
                self.assertNotIn(SECRET, json.dumps(body))
                self.assertTrue(body["content"][1]["image_url"]["url"].startswith("data:image/png;base64,"))
                query = "/query/video_generation/abc" if provider == "minimax" else "/contents/generations/tasks/abc"
                self.assertEqual(rpc.call_args.args[1], query)
                media.assert_called_once_with("https://example.invalid/result")

    def test_loopback_worker(self):
        clip = self.root / "source.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=64x64:r=24:d=0.5",
                        "-an", "-c:v", "libx264", str(clip)], check=True)
        paths = []

        class MockProvider(BaseHTTPRequestHandler):
            def do_POST(self):
                paths.append((self.path, self.headers["Authorization"], self.rfile.read(int(self.headers.get("Content-Length", "0")))))
                data = {"/v1/videos": b'{"id":"task-1"}', "/v1/videos/task-1": b'{"status":"completed"}',
                        "/v1/videos/task-1/content": clip.read_bytes()}[self.path]
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST

        with ThreadingHTTPServer(("127.0.0.1", 0), MockProvider) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                params = self.params(url=f"http://127.0.0.1:{server.server_port}/v1")
                self.engine.add(dict(params, mode="fl2va", refs=[self.photo]))
                self.profiles.configure(dict(provider="videos", action="save", key="changed",
                                             models=["other"], url="https://example.invalid/v1"))
                _, job = self.scheduler.take()
                with patch.object(self.engine, "render", side_effect=AssertionError("H3 must never run")):
                    self.engine.process_job(job)
            finally:
                server.shutdown()
        self.assertEqual(job["state"], "done", job.get("error"))
        self.assertEqual(job["frames"], 12)
        self.assertTrue(all(auth == "Bearer " + SECRET for _, auth, _ in paths))
        self.assertEqual([p for p, _, _ in paths], ["/v1/videos", "/v1/videos/task-1", "/v1/videos/task-1/content"])
        self.assertIn(b'input_reference', paths[0][2])
        self.assertNotIn(SECRET.encode(), paths[0][2])
        folder = self.engine.jobs / job["id"]
        self.assertTrue((folder / "video.mp4").is_file())
        self.assertFalse((folder / "video-api.source.mp4").exists())
        for f in folder.iterdir():
            if f.is_file():
                self.assertNotIn(SECRET.encode(), f.read_bytes())
        self.assertFalse(self.engine.video_requests)
        with patch("engine.upscale.validate"):
            derived = self.engine.enhance_existing(job["id"], {"upscale": "general2"})
        self.assertEqual(derived["model"], "demo")


def browser():
    with (tempfile.TemporaryDirectory() as tmp, patch("engine.preflight"),
          patch("video_models.catalog.installed", return_value=True),
          ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server):
        server.projects = Projects(Path(tmp), scheduler=Scheduler(start=False))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            subprocess.run(["node", str(ROOT / "tests/video-models.cjs"), str(server.server_port)],
                           check=True, timeout=65)
            assert not any(SECRET.encode() in f.read_bytes() for f in Path(tmp).rglob("*") if f.is_file())
        finally:
            server.shutdown()


if __name__ == "__main__":
    if "--browser" in sys.argv:
        browser()
    else:
        unittest.main()
