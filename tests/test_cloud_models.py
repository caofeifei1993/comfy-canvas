"""No real GPUs or accounts. Exercise small, pinned fixtures on two temporary volumes."""
import hashlib
import io
import json
import os
import shutil
import subprocess as sp
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import colab_control as control
import colab_deploy as deploy
import colab_link as link
from colab_worker import Worker
from colab_cache import cache_weights
from engine import Engine, Scheduler, write_json
from h3 import catalog, downloads, cloud_models as models
from test_setup import Response
import server


class TestModels(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.disk = self.root / "vm"
        self.disk.mkdir()
        self.mount = self.root / "drive"
        (self.mount / "MyDrive").mkdir(parents=True)
        self.enterContext(patch("os.path.ismount", side_effect=lambda p: p == self.mount))
        self.enterContext(patch.object(catalog, "MODELS", self.disk))
        self.enterContext(patch.object(catalog, "RUNTIME", self.root / "receipts"))
        self.enterContext(patch.object(catalog, "CUDA", True))
        self.name = "weight.bin"
        self.data = b"sample"
        row = {"size": len(self.data), "sha256": hashlib.sha256(self.data).hexdigest(),
               "url": "https://example.invalid/file.bin"}
        self.enterContext(patch.dict(catalog.FILES, {self.name:row}))
        self.enterContext(patch.object(shutil, "disk_usage", return_value=Mock(free=100*2**30)))
        self.net = self.enterContext(patch.object(downloads, "urlopen", side_effect=lambda *a, **kw: Response(self.data)))
        self.cache = models.DriveCache(True, self.mount)
        self.file = self.disk / self.name
        self.cancel = threading.Event()
        self.meter = models.Meter([self.name])

    def get(self):
        models.fetch(self.name, self.meter, self.cache, self.cancel)
        self.assertEqual(self.file.read_bytes(), self.data)
        self.assertEqual(self.meter.latest["received"], 6)
        self.assertEqual(self.meter.latest["verified"], 1)

    def test_second_runtime_restores_without_network_or_duplicate_cache(self):
        self.get()
        self.cache.write_one(self.name)
        path = self.cache.path(self.name)
        self.assertEqual(path.read_bytes(), self.data)
        self.file.unlink()
        self.net.reset_mock()
        self.cache = models.DriveCache(True, self.mount)
        self.get()
        self.net.assert_not_called()
        self.cache.schedule([self.name])
        self.assertTrue(self.cache.pending.empty())
        self.assertEqual(self.cache.snapshot()["hits"], 1)
        self.assertTrue(catalog.verified(self.file, catalog.FILES[self.name]["sha256"]))

    def test_clean_runtime_restores_all_video_routes_from_drive(self):
        names = cache_weights()
        self.assertEqual(len(names), 18)
        self.assertEqual(sum(catalog.FILES[n]["size"] for n in names), 163009400320)
        self.assertEqual(len({self.cache.path(n) for n in names}), 18)
        self.assertTrue(set(names).isdisjoint(catalog.GROUPS["zimage"] + catalog.GROUPS["upscale"]))
        # A new disk and a new DriveCache instance with no receipts from the first VM.
        self.enterContext(patch.dict(catalog.FILES, {}))
        for name in names:
            data = name.encode()
            catalog.FILES[name] = dict(catalog.FILES[name], size=len(data), sha256=hashlib.sha256(data).hexdigest())
            self.cache.path(name).write_bytes(data)
        cache = models.DriveCache(True, self.mount)
        meter = models.Meter(names)
        models.prepare(names, meter, cache, self.cancel)
        self.net.assert_not_called()
        self.assertEqual(cache.hits, set(names))
        self.assertEqual(meter.checked, set(names))
        self.assertTrue(all(models.missing_bytes(r) == 0 for r in catalog.VIDEO_ROUTES))
        cache.schedule(names)
        self.assertTrue(cache.pending.empty())

    def test_invalid_cache_falls_back_and_replaces_only_verified_data(self):
        target = self.cache.path(self.name)
        target.write_bytes(b"broken")
        self.get()
        self.net.assert_called_once()
        self.assertFalse(self.cache.hits)
        self.assertTrue(self.cache.warning)
        self.cache.write_one(self.name)
        self.assertEqual(target.read_bytes(), self.data)
        self.assertEqual(list(target.parent.glob("*.part")), [])

    def test_write_error_never_publishes_partial_file(self):
        self.get()
        with patch("os.fsync", side_effect=OSError):
            self.cache.write_one(self.name)
        self.assertEqual(list(self.cache.root.iterdir()), [])
        self.assertTrue(self.cache.warning)
        self.assertEqual(self.file.read_bytes(), self.data)

    def test_no_drive_mount_no_write(self):
        with patch("os.path.ismount", return_value=False):
            self.cache = models.DriveCache(True, self.mount)
        self.assertIsNone(self.cache.root)
        self.get()
        self.cache.schedule([self.name])
        self.assertTrue(self.cache.pending.empty())

    def test_cache_quota_does_not_break_vm_file(self):
        self.get()
        with patch.object(shutil, "disk_usage", return_value=Mock(free=1)):
            self.cache.write_one(self.name)
        self.assertEqual(self.file.read_bytes(),self.data)
        self.assertFalse(self.cache.path(self.name).exists())
        self.assertTrue(self.cache.warning)

    def test_drive_alias_and_symlink_refusal(self):
        (self.mount / "MyDrive").rename(self.mount / "My Drive")
        self.cache = models.DriveCache(True, self.mount)
        dest = self.root / "personal"
        dest.write_bytes(b"abcdef")
        self.cache.path(self.name).symlink_to(dest)
        self.get()
        self.cache.write_one(self.name)
        self.assertEqual(dest.read_bytes(), b"abcdef")
        self.assertTrue(self.cache.warning)

    def test_resume_verifies_whole_file(self):
        downloads.partial(self.file).write_bytes(b"sam")
        self.net.side_effect = lambda *a, **kw: Response(b"ple", 206, "bytes 3-5/6")
        self.get()
        self.assertEqual(self.net.call_args.args[0].get_header("Range"), "bytes=3-")

    def test_bad_source_no_publish(self):
        self.net.side_effect = lambda *a, **kw: Response(b"broken")
        with patch.object(self.cancel, "wait"), self.assertRaises(RuntimeError):
            models.fetch(self.name, self.meter, self.cache, self.cancel)
        self.assertFalse(self.file.exists())
        self.assertFalse(self.cache.path(self.name).exists())

    def test_speed_eta_and_deduplicated_count(self):
        with patch("h3.cloud_models.time.monotonic") as clock:
            clock.return_value = 0
            meter = models.Meter([self.name])
            clock.return_value = 2
            meter.update(self.name, 4, "下载")
            self.assertEqual((meter.latest["speed"], meter.latest["eta"]), (2, 1))
            clock.return_value = 4
            meter.update(self.name, 0, "重试")
            self.assertEqual(meter.latest["received"], 0)
            meter.update(self.name, 6, done=True, hit=True)
            self.assertEqual(meter.latest["hits"], 1)
            self.assertIsNone(meter.latest["eta"])
        self.assertAlmostEqual(control.PLAN_BYTES["all"]/2**30, 65.65, places=2)
        self.assertAlmostEqual(control.PLAN_BYTES["turbo8"]/2**30, 40.66, places=2)

    def test_lazy_worker_installs_only_missing_route_and_stays_healthy(self):
        shared = self.disk / "shared"
        shared.write_bytes(b"x")
        self.enterContext(patch.dict(catalog.FILES, {"shared":dict(size=1)}))
        self.enterContext(patch.dict(catalog.GROUPS, {"turbo8":["shared"],"pika6":["shared",self.name]}))
        self.enterContext(patch("engine.preflight"))
        root = self.root / "requests"
        root.mkdir()
        engine = Engine(self.root / "jobs", Scheduler(start=False))
        worker = Worker(root, engine, link.address_for("test"), time.time()+60, "L4", self.cache)
        self.addCleanup(worker.pool.shutdown)
        self.assertEqual(worker.info["groups"], ["turbo8"])
        self.assertEqual(worker.info["extra"]["pika6"], 6)
        params = dict(mode="t2va", method="pika6", duration=5, effects=[], seed=2, prompt="灯光", refs=[],
                      clip=None, audio=None, soundtrack=False)
        link.check_ready(worker.info, params)
        key = "a"*32
        write_json(root / (key+".request"), dict(params=params, sizes={}))
        entered, release = threading.Event(), threading.Event()
        def wait(*args, **kwargs):
            entered.set()
            release.wait(4)
            return Response(self.data)
        self.net.side_effect = wait
        try:
            worker.tick()
            self.assertTrue(entered.wait(2))
            worker.tick()
            status = json.loads((root / (key + ".status")).read_text())
            self.assertEqual(status["stage"], "weights")
            self.assertEqual(status["progress"]["total"], 6)
            self.assertFalse(engine.records)
            self.assertIn("progress", json.loads((root / "health.json").read_text()))
        finally:
            release.set()
        worker.loading[-1].result(timeout=3)
        worker.tick()
        self.assertIn("pika6", worker.info["groups"])
        self.assertEqual(len(engine.records), 1)
        self.net.assert_called_once()
        self.assertFalse(self.cache.pending.empty())


class TestDriveAuth(unittest.TestCase):
    def test_progress_updates_even_when_step_does_not_change(self):
        received = []
        status = dict(total=6, step="准备模型", verified=0, files=1, speed=4)
        samples = [dict(status,received=2), dict(status,received=4),dict(status,received=6,verified=1)]
        healthy = dict(groups=["turbo8"],gpu="L4",address=link.address_for("fixture"))
        with patch.object(deploy,"Transport") as transport, patch.object(deploy.time,"sleep"),patch("builtins.print"):
            transport.return_value.check.side_effect = [ValueError(),healthy]
            transport.return_value.read.side_effect = samples
            config = deploy.wait_ready(dict(healthy,expires=time.time()+30),
                                       lambda step, fields:received.append(fields["received"]), timeout=2)
        self.assertEqual(config,healthy)
        self.assertEqual(received,[2,4,6])

    def test_launcher_preserves_connections_and_busy_servers(self):
        info = dict(models=str(server.ROOT / ".runtime/test-shared/models"),
                    colab=dict(busy=False,operation=None),remote=None,transfer=dict(state="idle"))
        url = "http://127.0.0.1:9876/"
        for fields in [dict(remote={"gpu":"L4"}),dict(models="/elsewhere"),
                       dict(transfer={"state":"running"}),dict(colab=dict(busy=True,operation=None)),
                       dict(colab=dict(busy=False,operation=dict(running=True))),
                       dict(colab=dict(info["colab"],plans={}),groups=[{"id":"zimage"}])]:
            opener = Mock()
            opener.open.return_value = io.BytesIO(json.dumps(dict(info, **fields)).encode())
            self.assertFalse(server.upgrade_idle_canvas(opener,url))
            opener.open.assert_called_once_with(url+"api/environment",timeout=3)
        opener = Mock()
        previous = dict(info, colab=dict(info["colab"], plans={}))
        opener.open.side_effect = [io.BytesIO(json.dumps(previous).encode()), io.BytesIO(b'{"stopped":true}')]
        self.assertTrue(server.upgrade_idle_canvas(opener,url))
        self.assertEqual(opener.open.call_args.args[0].full_url,url+"api/stop")

    def test_real_cli_prompt_shape_and_host_filter(self):
        for url, expected in [("https://accounts.google.com/test","https://accounts.google.com/test"),
                              ("https://accounts.google.com.example.org/", "")]:
            code = ("import sys; print(" + repr(url) + "); "
                    "sys.stdout.write('Press Enter after you have granted access... '); "
                    "sys.stdout.flush(); assert sys.stdin.readline() == '\\n'")
            consent = Mock(return_value=True)
            with sp.Popen([sys.executable,"-u","-c",code], stdout=sp.PIPE, stdin=sp.PIPE) as proc:
                self.assertTrue(deploy.drive_dialog(proc, consent, time.time()+10))
            self.assertEqual(consent.call_args.args[0], expected)

    def test_consent_scoped_to_single_request(self):
        scheduler = Scheduler(start=False)
        scheduler.drive_prompt = dict(public={"id":"one"}, approved=False, event=threading.Event())
        for payload in [dict(id="old",approved=True), dict(id="one",approved=1), {}]:
            with self.assertRaises(ValueError):
                control.drive_answer(scheduler,payload)
        control.drive_answer(scheduler,dict(id="one",approved=False))
        self.assertFalse(scheduler.drive_prompt["approved"])
        with self.assertRaises(ValueError):
            control.drive_answer(scheduler,dict(id="one",approved=True))

    def test_plan_validation(self):
        data = dict(action="create",gpu="L4",address="",units=5,confirm=True,drive=True,plan="turbo8")
        self.assertEqual(control.validate(data), "create")
        for change in (dict(drive="yes"),dict(plan="unknown"),dict(plan=[]),dict(path="/tmp")):
            with self.assertRaises(ValueError):
                control.validate(dict(data, **change))
