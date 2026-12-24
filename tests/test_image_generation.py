"""Offline image jobs with a localhost API stub and simulated ComfyUI outputs."""
import base64
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image
import image_api
import image_generation as pictures
from engine import ROOT, Scheduler
from h3 import catalog
from projects import Projects, ORIGINAL
from server import Handler

TOKEN = "fixture-only-never-serialize"


def sample():
    data = BytesIO()
    Image.new("RGB", (128, 72), "#527ca3").save(data, "PNG")
    return data.getvalue()


class Stub(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.requests.append((self.path, self.headers.get("Authorization"), body))
        if body["model"] == "bad":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(TOKEN.encode())
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(data=[dict(b64_json=base64.b64encode(sample()).decode())])).encode())

    def log_message(self, *args):
        pass


def serve(stack, handler):
    server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), handler))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    stack.callback(server.shutdown)
    server.requests = []
    return server


def setup(stack):
    root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
    (root / "main.py").touch()
    models = root / "models"
    (models / "checkpoints").mkdir(parents=True)
    (models / "checkpoints/sdxl.safetensors").touch()
    for module in (pictures, catalog):
        stack.enter_context(patch.object(module, "MODELS", models))
    stack.enter_context(patch.object(pictures, "COMFY", root))
    stack.enter_context(patch("engine.preflight"))
    stack.enter_context(patch("ref2va.missing_weights", return_value=[]))
    stack.enter_context(patch("image_api.keychain", side_effect=AssertionError("No keychain access")))
    projects = Projects(root, scheduler=Scheduler(start=False))
    stub = serve(stack, Stub)
    return projects, stub, f"http://127.0.0.1:{stub.server_port}/v1"


class ImageTests(unittest.TestCase):
    def setUp(self):
        self.p, self.stub, self.url = setup(self.enterContext(ExitStack()))
        self.engine = self.p.engines[ORIGINAL]
        self.credentials = self.p.scheduler.image_credentials
        self.config = dict(action="save", key=TOKEN, url=self.url, model="stub")
        self.data = dict(provider="api", prompt="海边日落", model="stub", url=self.url, size="1024x1024")

    def process(self):
        engine, job = self.p.scheduler.take()
        with patch.object(engine, "render") as render:
            engine.process_job(job)
            render.assert_not_called()
        return job

    def test_api_snapshot_and_privacy(self):
        public = self.credentials.configure(self.config)
        action = self.engine.add_image(dict(self.data, key="not-a-real-key", other="ignored"))
        self.assertNotIn("key", action)
        self.assertNotIn("url", action)
        self.assertEqual(len(self.stub.requests), 0)
        queue = self.p.queue_view()
        self.assertEqual(queue["waiting"][0]["mode"], "txt2img")
        self.credentials.configure(dict(self.config, model="other", key="another-fake-token"))
        job = self.process()
        self.assertEqual(job["state"], "done", job)
        self.assertEqual(self.stub.requests, [("/v1/images/generations", "Bearer " + TOKEN,
            dict(model="stub", prompt="海边日落", size="1024x1024", n=1))])
        self.assertFalse(self.engine.image_requests)
        self.assertNotIn(TOKEN, json.dumps([public, action, self.engine.snapshot(), queue]))
        for path in self.engine.data.rglob("*"):
            if path.is_file():
                self.assertNotIn(TOKEN.encode(), path.read_bytes())
        self.assertEqual(self.engine.image_path(job["id"]).read_bytes(), sample())
        other = self.p.engines[self.p.create("另一项目")["id"]]
        with self.assertRaises(ValueError):
            other.image_path(job["id"])

    def test_reject_and_cancel(self):
        with self.assertRaises(ValueError):
            self.engine.add_image(self.data)
        self.credentials.configure(self.config)
        for changes in (dict(prompt=" "), dict(url="https://other.invalid/v1"), dict(size="1x1"), dict(model="abc")):
            with self.assertRaises(ValueError):
                self.engine.add_image(dict(self.data, **changes))
        job = self.engine.add_image(self.data)
        self.engine.cancel(job["id"])
        self.assertFalse(self.engine.image_requests)
        self.assertEqual(self.stub.requests, [])
        for url in ("http://remote.invalid", "https://a:b@remote.invalid", "https://example.org/?key=hidden"):
            with self.assertRaises(ValueError):
                image_api.base_url(url)
        with self.assertRaises(ValueError):
            self.credentials.configure(dict(self.config, url="https://other.invalid", key=""))
        with self.assertRaises(ValueError):
            image_api.fetch_image("https://127.0.0.1/deny")

    def test_error_redaction_and_no_automatic_retry(self):
        self.credentials.configure(dict(self.config, model="bad"))
        self.engine.add_image(dict(self.data, model="bad"))
        job = self.process()
        self.assertEqual(job["state"], "failed")
        self.assertIn("401", job["error"])
        self.assertNotIn(TOKEN, (self.engine.jobs / job["id"] / "canvas.log").read_text())
        with self.assertRaises(ValueError):
            self.engine.resume_plan(job["id"])
        self.assertEqual(len(self.stub.requests), 1)

    def test_workflows_without_comfy(self):
        info = pictures.inventory()
        self.assertFalse(info["local"][0]["ready"])
        self.assertEqual(info["download"]["count"], 3)
        self.assertEqual(info["local"][1]["id"], "ckpt:sdxl.safetensors")
        data = dict(provider="local", prompt="一束花", seed=0, size="1024x1024", model="zimage")
        with self.assertRaises(ValueError):
            self.engine.add_image(data)
        with self.assertRaises(ValueError):
            self.engine.add_image(dict(data, model="ckpt:../outside.safetensors"))
        turbo = pictures.graph(data)
        self.assertEqual(turbo["8"]["inputs"]["steps"], 8)
        self.assertEqual(turbo["2"]["inputs"]["type"], "lumina2")
        self.assertEqual(turbo["5"]["inputs"]["text"], data["prompt"])
        job, config = pictures.plan(dict(data, model="ckpt:sdxl.safetensors"), self.credentials)
        self.assertIsNone(config)
        graph = pictures.graph(job)
        self.assertEqual(graph["1"]["inputs"]["ckpt_name"], "sdxl.safetensors")
        self.assertEqual(graph["8"]["inputs"]["seed"], 0)
        self.assertEqual(graph["10"]["class_type"], "SaveImage")
        def fake(folder, stage, workflow):
            self.assertEqual(stage, "image")
            output = folder / ".runtime/out"
            output.mkdir(parents=True)
            (output / "frame_image_00001_.png").write_bytes(sample())
        with patch("h3.runner.submit", side_effect=fake):
            self.assertEqual(pictures.run_local(self.engine.data, job), sample())
        self.assertFalse(self.stub.requests)


def browser():
    with ExitStack() as stack:
        p, stub, address = setup(stack)
        canvas = serve(stack, Handler)
        canvas.projects = p
        def only_stub(job, folder, args, *, private_input=None):
            assert args[2] == str(ROOT / "image_generation.py")
            assert json.loads(private_input)["url"] == address
            return invoke(job, folder, args, private_input=private_input)
        engine = p.engines[ORIGINAL]
        invoke = engine.invoke
        engine.invoke = only_stub
        threading.Thread(target=p.scheduler.worker, daemon=True).start()
        subprocess.run(["node", str(ROOT / "tests/image-generation.cjs"), str(canvas.server_port), address],
                       check=True, timeout=80)
        assert len(stub.requests) == 1
        assert "torch" not in sys.modules


if __name__ == "__main__":
    browser() if "--browser" in sys.argv else unittest.main()
