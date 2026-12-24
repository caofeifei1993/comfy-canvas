"""No cloud/account needed. Real engine, mock Google storage and GPU."""
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

from test_engine import fixture_asset
from test_browser import FixtureEngine
import colab_link as link
from colab_deploy import bundle, deadline, MANUAL_EXPIRY, watch
from colab_worker import Worker
from engine import Engine, Scheduler, make_job, prepare
from h3 import catalog


class TestColab(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.address = link.address_for("test")
        self.box = self.root / link.directory(self.address)
        self.box.mkdir()
        self.local = Engine(self.root / "local", Scheduler(start=False))
        self.cloud = FixtureEngine(self.root / "gpu", Scheduler(start=False))
        self.worker = Worker(self.box, self.cloud, self.address, time.time() + 120, "A100")
        self.worker.info["groups"] = ["turbo8", "ref2va"]
        self.worker.tick()
        self.key = fixture_asset(self.local.assets)
        self.shot = dict(refs=[self.key], prompt="静止", seed=7, duration=6)
        self.api = self.enterContext(patch.object(link.Transport, "transfer", side_effect=self.transfer))
        self.enterContext(patch("engine.preflight"))
        self.local.connect(self.address)

    def transfer(self, name, data=None):
        path = self.box / name
        if data is not None:
            path.write_bytes(data)
            self.worker.tick()
        else:
            return path.read_bytes()

    def test_reject_address_queue_and_expiry(self):
        for address in ("http://localhost:8796/", "colab://foo", self.address + "?t=1", 123):
            with self.assertRaises(ValueError):
                self.local.connect(address)
        self.assertTrue(self.local.snapshot()["refReady"])
        with self.assertRaises(ValueError):
            self.local.add(dict(self.shot, method="pika6"))
        self.local.scheduler.remote["expires"] = 0
        with self.assertRaisesRegex(ValueError, "时间已到"):
            self.local.add(self.shot)
        self.local.connect(self.address)
        self.local.add(self.shot)
        with self.assertRaisesRegex(ValueError, "队列"):
            self.local.connect("")

    def test_roundtrip(self):
        def step(_):
            _, job = self.cloud.scheduler.take()
            self.cloud.process_job(job)
            self.worker.tick()
        self.local.add(self.shot)
        _, job = self.local.scheduler.take()
        with patch.object(link, "time", wraps=time) as clock:
            clock.sleep.side_effect = step
            self.local.process_job(job)
        self.assertEqual(job["state"], "done", job)
        self.assertTrue((self.local.jobs / job["id"] / "video.mp4").is_file())
        self.worker.tick()
        self.assertEqual(len(self.cloud.records), 1)
        self.assertEqual(next(iter(self.cloud.records.values()))["seed"], 7)
        self.local.connect("")
        self.assertIsNone(self.local.scheduler.remote)

    def test_sulphur_roundtrip_and_legacy_guards(self):
        shot = dict(mode="t2va", prompt="云影掠过湖面", videoModel="sulphur3", duration=6)
        legacy = dict(self.worker.info, lazy=True, updated=time.time())
        legacy.pop("videoModels")
        with self.assertRaisesRegex(ValueError, "Sulphur"):
            link.check_ready(legacy, shot)
        self.worker.info["groups"].append("sulphur3-turbo8")
        self.worker.tick()
        self.local.connect(self.address)
        self.local.add(shot)
        _, job = self.local.scheduler.take()
        def step(_):
            _, cloud_job = self.cloud.scheduler.take()
            self.assertEqual(cloud_job["videoModel"], "sulphur3")
            self.cloud.process_job(cloud_job)
            self.worker.tick()
        with patch.object(link, "time", wraps=time) as clock:
            clock.sleep.side_effect = step
            self.local.process_job(job)
        self.assertEqual(job["state"], "done", job.get("error"))
        folder = self.cloud.jobs / next(iter(self.cloud.records)) / "H3"
        sample = json.loads((folder/"sample.json").read_text())
        self.assertEqual(sample["1"]["inputs"]["unet_name"], "s3_w4a8.safetensors")

    def test_live_extension_has_separate_inbox(self):
        legacy = dict(self.worker.info, updated=time.time())
        legacy.pop("videoModels")
        modern = dict(self.worker.info, updated=time.time(), lazy=True)
        with patch.object(link.Transport, "read", side_effect=[legacy, modern]):
            info = link.Transport(self.address).check()
        self.assertTrue(info["videoExtension"])
        with patch.object(link.Transport, "read", side_effect=[legacy, dict(modern, updated=0)]):
            self.assertNotIn("videoExtension", link.Transport(self.address).check())
        with patch.object(link.Transport, "read", side_effect=[legacy, dict(modern, address="invalid")]):
            self.assertNotIn("videoExtension", link.Transport(self.address).check())

    def test_size_compatibility(self):
        self.worker.info.pop("videoSizes")
        self.worker.tick()
        self.local.connect(self.address)
        with self.assertRaisesRegex(ValueError, "864 × 480"):
            self.local.add(dict(self.shot, size="720x1280"))
        self.assertFalse(list(self.box.glob("*.request")))
        self.local.add(self.shot)
        _, job = self.local.scheduler.take()
        with patch.object(link.Transport, "read", side_effect=[
                dict(self.worker.info, updated=time.time()), dict(id=job["id"], state="cancelled")]):
            self.local.process_job(job)
        request = json.loads((self.box / (job["id"] + ".request")).read_text())
        self.assertEqual(set(request["params"]), set(link.PARAMS))
        self.assertEqual(next(iter(self.cloud.records.values()))["size"], "864x480")

    def test_remote_size_and_receipt(self):
        self.assertIn("720x1280", self.local.scheduler.remote["videoSizes"])
        def complete(_):
            _, job = self.cloud.scheduler.take()
            self.assertEqual(job["size"], "720x1280")
            (self.cloud.jobs / job["id"] / "video.mp4").write_bytes(b"temporary fixture")
            self.cloud.change(job, state="done")
            self.worker.tick()
        self.local.add(dict(self.shot, size="720x1280"))
        _, job = self.local.scheduler.take()
        with patch.object(link, "time", wraps=time) as clock, patch.object(link, "video_check") as verify:
            clock.sleep.side_effect = complete
            self.local.process_job(job)
        self.assertEqual(job["state"], "done", job)
        self.assertEqual(verify.call_args.args[1:], ([720, 1280], 144))
        self.assertTrue(verify.call_args.kwargs["sound"])
        request = json.loads((self.box / (job["id"] + ".request")).read_text())
        self.assertEqual(set(request["params"]), set(link.PARAMS) | {"size"})

    def test_stop(self):
        self.local.add(self.shot)
        _, job = self.local.scheduler.take()
        def step(_):
            self.local.cancel(job["id"])
            self.worker.tick()
        with patch.object(link, "time", wraps=time) as clock:
            clock.sleep.side_effect = step
            self.local.process_job(job)
        self.assertEqual(job["state"], "cancelled")
        self.assertEqual(next(iter(self.cloud.records.values()))["state"], "cancelled")

    def test_corruption(self):
        f = self.root / "data.bin"
        f.write_bytes(b"123456789")
        with patch.object(link, "BLOCK", 4):
            size = link.send_file(f, "file", self.transfer)
            self.assertEqual((self.box / "file-2.bin").read_bytes(), b"\xff9")
            with self.assertRaisesRegex(ValueError, "校验失败"):
                link.receive_file(self.root / "out", "file", size, "0" * 64, self.transfer)
        with self.assertRaises(ValueError):
            link.media_names({"refs": ["../path"]})

    def test_cuda_models(self):
        for method, mode in (("turbo4","fl2va"), ("pika6","fl2va"), ("turbo8","fl2va"), ("pika6","ref2va")):
            job = make_job(dict(self.shot, mode=mode, method=method, effects=["camera"]), self.local.assets)
            folder = self.root / job["id"]
            folder.mkdir()
            cmd,args = prepare(folder, job, self.local.assets)
            for op in ("打包", "核包"):
                sp.run([*cmd,op,*args], check=True, env=dict(os.environ, FRAME_CUDA="1"),
                       stdout=sp.DEVNULL)
            sample = json.loads((folder / "H3/sample.json").read_text())
            self.assertNotIn("16",sample)
            self.assertEqual(sample["5"]["inputs"]["model"], ["17" if method == "turbo4" else "100",0])
            if method == "turbo8":
                self.assertEqual(sample["8"]["inputs"]["model"], ["100",0])

    def test_prompt_only(self):
        params = dict(mode="t2va", prompt="水面微波", duration=5)
        for bad in (dict(refs=[self.key]), dict(audio="bad"), dict(clip="bad"), dict(prompt=" "),
                    dict(mode="fl2va"), dict(mode="ref2va")):
            with self.assertRaises(ValueError):
                make_job(dict(params, **bad), self.local.assets)
        for method in ("turbo8", "pika6", "turbo4"):
            job = make_job(dict(params,method=method), self.local.assets)
            self.assertEqual(link.media_names(job),[])
            folder = self.root / job["id"]
            folder.mkdir()
            cmd,args = prepare(folder,job,self.local.assets)
            for op in ("打包","核包"):
                sp.run([*cmd,op,*args], check=True, env=dict(os.environ,FRAME_CUDA="1"),stdout=sp.DEVNULL)
            enc = json.loads((folder/"H3/encode.json").read_text())
            self.assertEqual(set(enc),{"1","2","20"})
            self.assertEqual(enc["20"]["inputs"]["conditioning"],["2",0])
            self.assertFalse(any((folder/"H3/input").iterdir()))
            self.assertFalse(list(folder.glob("*.png")))
            sample = json.loads((folder/"H3/sample.json").read_text())
            self.assertEqual(sample["4"]["class_type"],"EmptyMiniMaxH3LatentAV")
            self.assertEqual(sample["4"]["inputs"]["length"],124)

    def test_text_request_sends_no_media(self):
        self.local.add(dict(mode="t2va",prompt="夜色"))
        _,job = self.local.scheduler.take()
        with patch.object(link,"send_file",side_effect=AssertionError), patch.object(
                link.Transport,"read",side_effect=[dict(self.worker.info,updated=time.time()),
                                                   dict(id=job["id"],state="cancelled")]):
            self.local.process_job(job)
        self.assertEqual(job["state"],"cancelled")
        cloud_job = next(iter(self.cloud.records.values()))
        self.assertEqual((cloud_job["mode"],cloud_job["refs"]),("t2va",[]))
        self.assertFalse(list(self.box.glob("*.bin")))

    def test_only_reuse_verified_weights_on_unchanged_vm_files(self):
        weight = self.root / "model"
        weight.write_bytes(b"test")
        sha = catalog.checksum(weight)
        with patch.object(catalog, "RUNTIME", self.root), patch.object(catalog, "CUDA", True):
            catalog.remember_verified(weight, sha)
            with patch.object(catalog, "checksum", side_effect=AssertionError):
                self.assertTrue(catalog.verified(weight, sha))
            st = weight.stat()
            new = self.root / "changed"
            new.write_bytes(b"abcd")
            os.utime(new, ns=(st.st_atime_ns, st.st_mtime_ns))
            new.replace(weight)
            self.assertFalse(catalog.verified(weight, sha))

    def test_budget_and_sources(self):
        with patch("colab_deploy.release") as release:
            watch({"expires": MANUAL_EXPIRY})
            release.assert_not_called()
        self.assertLess(deadline(0, 10, 12), 3000)
        with self.assertRaises(ValueError):
            deadline(0, 10, 0)
        bundle(self.root / "upload.zip")
        with zipfile.ZipFile(self.root / "upload.zip") as z:
            self.assertIn("colab_worker.py", z.namelist())
            self.assertIn("h3/video.py", z.namelist())
            self.assertIn("h3/cloud_models.py", z.namelist())
            self.assertIn("manage.py", z.namelist())
            self.assertFalse(any(n.startswith(("data/",".","web/")) for n in z.namelist()))
            extracted = self.root / "unpacked"
            z.extractall(extracted)
        for script in ("colab_setup.py", "colab_worker.py"):
            sp.run([sys.executable, "-B", script, "--help"], cwd=extracted, check=True, stdout=sp.DEVNULL)
