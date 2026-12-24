"""Synthetic caches and color bars only. No inference worker or models."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_engine import fixture_asset
from background import LaunchAgent
from engine import ROOT, Scheduler, make_job, prepare, read_json, write_json
from h3 import catalog, launcher, runner
from h3.graphs import STAGES, fingerprint
from h3.validation import digest
from projects import ORIGINAL, Projects
import resume
from server import Handler, ThreadingHTTPServer


def hashes(root):
    return {p.relative_to(root): digest(p) for p in root.rglob("*") if p.is_file()}


def output(step, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if step == "encode":
        ref = {"kind": "image", "latent": {"__tensor__": "image"}}
        options = {"__dict__": {"minimax_refs": {"__list__": [{"__dict__": ref}]}}}
        meta = {"h3_conditioning_json": json.dumps([{"options": options}])}
        header = json.dumps({"__metadata__": meta, "image": {}}).encode()
        path.write_bytes(struct.pack("<Q", len(header)) + header)
    elif step == "sample":
        path.write_bytes(b"mock latent" * 20)
    else:
        source = "sine=duration=5.1" if step == "audio" else "smptebars=s=864x480:r=24:d=5"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", source, str(path)], check=True)


def submission(pkg, step, graph, complete=True):
    logs = pkg / "记录"
    pid = "fake-" + step
    runner.record(logs / (step + ".提交.json"), dict(pid=2147483647, graph=fingerprint(graph)))
    runner.record(logs / (step + ".任务.json"), dict(prompt_id=pid))
    if complete:
        runner.record(logs / (step + ".历史.json"), dict(
            prompt=[0, pid, graph], status=dict(status_str="success", completed=True)))
    return dict(prompt_id=pid)


def fixture(engine, count=3, **params):
    ref = fixture_asset(engine.assets)
    job = make_job(dict(mode="ref2va", refs=[ref], seed=42, shotId="shot-a", prompt="保持角色外观。", **params),
                   engine.assets)
    folder = engine.jobs / job["id"]
    folder.mkdir()
    engine.records[job["id"]] = job
    engine.change(job, state="failed", stage="execute", error="服务中断")
    cmd, args = prepare(folder, job, engine.assets)
    subprocess.run([*cmd, "打包", *args], check=True, stdout=subprocess.DEVNULL)
    pkg = folder / "H3"
    m = read_json(pkg / "交接.json")
    graphs = {s: read_json(pkg / (s + ".json")) for s in STAGES}
    logs = pkg / "记录"
    logs.mkdir()
    weights = {k: [catalog.FILES[k]["size"], catalog.FILES[k]["sha256"]] for k in catalog.required("ref2va")}
    runner.record(logs / "版本.json", dict(job=m, weights=weights))
    for i, step in enumerate(STAGES):
        done = submission(pkg, step, graphs[step], i < count)
        if i >= count:
            break
        files = []
        for prefix, dest in runner.outputs(step, graphs, m, pkg):
            path = pkg / ".runtime/out" / (prefix + "_001_" + dest.suffix)
            output(step, path)
            files.append(digest(path))
        runner.record(logs / (step + ".成功.json"), dict(**done, sha256=files))
    return job["id"]


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.projects = Projects(self.root, scheduler=Scheduler(start=False))
        self.engine = self.projects.engines[ORIGINAL]
        for module in (runner, resume, launcher):
            self.enterContext(patch.object(module, "SHARED", self.root / "shared"))
        self.preflight = self.enterContext(patch("engine.preflight"))
        self.submit = self.enterContext(patch("resume.runner.submit", side_effect=AssertionError("inference")))
        self.enterContext(patch("resume.catalog.check_files"))
        self.enterContext(patch("resume.shutil.disk_usage")).return_value.free = 20 * 1024**3

    def test_decode_then_mux(self):
        engine = self.engine
        key = fixture(engine)
        original = engine.jobs / key
        before = hashes(original)
        plan = engine.resume_plan(key).summary()
        self.assertEqual(plan, dict(completed=["encode", "sample", "audio"], next="decode", interrupted=True))
        self.assertTrue(engine.scheduler.pending.empty())
        with self.assertRaisesRegex(ValueError, "重新检查"):
            engine.resume_job(key, dict(plan, next="encode"))
        new = engine.resume_job(key, plan)
        with self.assertRaisesRegex(ValueError, "已有续跑"):
            engine.resume_job(key, plan)
        self.assertEqual(engine.scheduler.pending.qsize(), 1)
        _, task = engine.scheduler.pending.get()
        self.assertEqual(new, task)
        self.assertEqual(task["seed"], 42)
        pkg = engine.jobs / new["id"] / "H3"
        self.assertFalse((pkg / "记录/decode.提交.json").exists())
        cmd = launcher.command(pkg)
        io = resume.private_io(pkg)
        self.assertEqual(Path(cmd[cmd.index("--input-directory") + 1]), io / "input")
        self.assertEqual(read_json(Path(cmd[-1]))["frame"]["embeddings"], str(io / "models/embeddings"))
        self.assertEqual(len(list((io / "input").glob("*.latent"))), 2)

        def fake_decode(folder, step, graph):
            self.assertEqual((folder, step), (pkg, "decode"))
            prefix = graph["6"]["inputs"]["filename_prefix"]
            output(step, pkg / ".runtime/out" / (prefix + "_001_.mp4"))
            return submission(pkg, step, graph)

        self.submit.side_effect = fake_decode
        resume.inspect(pkg.parent, task).execute()
        self.submit.assert_called_once()
        # Simulate a second interruption before mux, now with all four receipts.
        engine.change(task, state="failed", stage="mux")
        self.preflight.reset_mock()
        next_plan = engine.resume_plan(task["id"]).summary()
        self.assertEqual(next_plan["next"], "mux")
        final = engine.resume_job(task["id"], next_plan)
        self.assertEqual(final["packageId"], key)
        _, mux_job = engine.scheduler.take()
        invoke = engine.invoke

        def mux_only(job, folder, args):
            self.assertEqual(args[0], "ffmpeg")
            invoke(job, folder, args)

        with patch.object(engine, "invoke", side_effect=mux_only):
            engine.process_job(mux_job)
        self.assertEqual(mux_job["state"], "done", mux_job.get("error"))
        self.assertTrue((engine.jobs / final["id"] / "video.mp4").is_file())
        self.preflight.assert_not_called()
        self.submit.assert_called_once()
        self.assertEqual(hashes(original), before)
        self.assertFalse((self.root / "shared").exists())

    def test_fl2va_copy_preserves_guides_and_version(self):
        engine = self.engine
        models = self.root / "shared/models"
        self.enterContext(patch.object(catalog, "MODELS", models))
        self.enterContext(patch.object(resume, "COMFY", self.root))
        (self.root / "comfyui_version.py").write_text("# fixture")
        job = make_job(dict(refs=[fixture_asset(engine.assets)], seed=32, prompt="推进。"), engine.assets)
        key = job["id"]
        folder = engine.jobs / key
        folder.mkdir()
        engine.records[key] = job
        engine.change(job, state="failed")
        cmd, args = prepare(folder, job, engine.assets)
        subprocess.run([*cmd, "打包", *args], check=True, stdout=subprocess.DEVNULL)
        pkg = folder / "H3"
        logs = pkg / "记录"
        logs.mkdir()
        m = read_json(pkg / "交接.json")
        weights = {}
        for rel in catalog.required(job["method"]):
            file = models / rel
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"fixture")
            weights[file.name] = [file.stat().st_size, file.stat().st_mtime_ns]
        sources = [Path(runner.__file__), resume.NODES / "shot_memory.py", resume.NODES / "conditioning.py",
                   self.root / "comfyui_version.py"]
        version = dict(job=m, weights=weights, source={p.name: digest(p) for p in sources})
        version["source"]["runner.py"] = "7c11d222fdec84fe31d170ebf1ecbdc98194514806d06fa101aadf8469911d0c"
        resume.validate_version(version, m)
        changed = dict(m, output_size=[720, 1280])
        with self.assertRaisesRegex(ValueError, "执行环境"):
            resume.validate_version(dict(version, job=changed), changed)
        runner.record(logs / "版本.json", version)
        dest = self.root / "shared" / m["transfer"][0]["to"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        frames = {"__list__": [{"__dict__": {"resolved_frame_index": 0}}]}
        opts = {"__dict__": {"minimax_keyframes": frames}}
        meta = {"h3_conditioning_json": json.dumps([{"options": opts}])}
        header = json.dumps({"__metadata__": meta}).encode()
        dest.write_bytes(struct.pack("<Q", len(header)) + header)
        done = submission(pkg, "encode", read_json(pkg / "encode.json"))
        runner.record(logs / "encode.成功.json", dict(**done, sha256=[digest(dest)]))
        plan = engine.resume_plan(key).summary()
        self.assertEqual(plan["next"], "sample")
        new = engine.resume_job(key, plan)
        copy = engine.jobs / new["id"]
        self.assertEqual(digest(copy / "guide_0.png"), digest(folder / "guide_0.png"))
        self.assertEqual(resume.inspect(copy, new).summary(), plan)
        file.write_bytes(b"changed version")
        with self.assertRaisesRegex(ValueError, "模型版本"):
            resume.inspect(copy, new)
        self.submit.assert_not_called()

    def test_portrait_and_legacy_size(self):
        engine = self.engine
        key = fixture(engine, 1, size="720x1280")
        plan = engine.resume_plan(key).summary()
        self.assertEqual(plan["next"], "sample")
        engine.records[key]["size"] = "1280x720"
        with self.assertRaisesRegex(ValueError, "镜头表"):
            engine.resume_plan(key)
        engine.records[key]["size"] = "720x1280"
        new = engine.resume_job(key, plan)
        self.assertEqual(new["size"], "720x1280")
        self.assertEqual(resume.inspect(engine.jobs / new["id"], new).summary(), dict(plan, interrupted=False))
        legacy = fixture(engine, 1)
        del engine.records[legacy]["size"]
        self.assertEqual(engine.resume_plan(legacy).summary()["next"], "sample")
        self.submit.assert_not_called()

    def test_no_completed_stages(self):
        key = fixture(self.engine, 0)
        plan = self.engine.resume_plan(key).summary()
        self.assertEqual(plan["next"], "encode")
        self.assertTrue(plan["interrupted"])
        new = self.engine.resume_job(key, plan)
        self.assertEqual(new["resumeStages"], [])
        self.assertNotIn("packageId", new)
        self.assertFalse((self.engine.jobs / new["id"] / "H3").exists())
        self.submit.assert_not_called()

    def test_invalid_and_busy(self):
        engine = self.engine
        key = fixture(engine, 1)
        plan = engine.resume_plan(key).summary()
        self.assertEqual(plan["next"], "sample")
        pkg = engine.jobs / key / "H3"
        marker = pkg / "记录/sample.提交.json"
        original = read_json(marker)
        write_json(marker, dict(original, pid=os.getpid()))
        with self.assertRaisesRegex(ValueError, "仍在运行"):
            engine.resume_job(key, plan)
        write_json(marker, original)
        with patch.object(resume.Recovery, "copy_to", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                engine.resume_job(key, plan)
        self.assertFalse(engine.busy())
        self.assertEqual(len(list(engine.jobs.iterdir())), 1)
        raw = next((pkg / ".runtime/out").rglob("*.safetensors"))
        raw.write_bytes(b"broken" * 100)
        with self.assertRaisesRegex(ValueError, "校验失败"):
            engine.resume_job(key, plan)
        self.assertTrue(engine.scheduler.pending.empty())
        self.submit.assert_not_called()

    def test_unverified_older_weights_and_mismatched_records(self):
        engine = self.engine
        key = fixture(engine, 1)
        logs = engine.jobs / key / "H3/记录"
        version = logs / "版本.json"
        record = read_json(version)
        old = read_json(version)
        next(iter(old["weights"].values()))[1] = None
        write_json(version, old)
        with self.assertRaisesRegex(ValueError, "模型版本"):
            engine.resume_plan(key)
        write_json(version, record)
        history = logs / "encode.历史.json"
        data = read_json(history)
        data["prompt"][1] = "other"
        write_json(history, data)
        with self.assertRaisesRegex(ValueError, "阶段凭据"):
            engine.resume_plan(key)
        self.assertTrue(engine.scheduler.pending.empty())

    def test_agent_settings(self):
        with patch.dict(os.environ, TEST_SECRET="not persisted"):
            agent = LaunchAgent(self.root, 48790)
            config = agent.configuration()
        self.assertNotIn("TEST_SECRET", config["EnvironmentVariables"])
        self.assertNotIn("--background", config["ProgramArguments"])
        self.assertTrue(config["RunAtLoad"])
        self.assertFalse(config["KeepAlive"])
        self.assertNotEqual(LaunchAgent(self.root / "two", 48790).label, agent.label)

    def browser(self):
        key = fixture(self.engine)
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.projects = self.projects
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                subprocess.run(["node", str(ROOT / "tests/resume.cjs"), str(server.server_port), key],
                               check=True, timeout=50)
                self.assertEqual(self.engine.scheduler.pending.qsize(), 1)
                self.submit.assert_not_called()
            finally:
                server.shutdown()


if __name__ == "__main__":
    if "--browser" in sys.argv:
        case = ResumeTests("browser")
        try:
            case.setUp()
            case.browser()
        finally:
            case.doCleanups()
    else:
        unittest.main()
