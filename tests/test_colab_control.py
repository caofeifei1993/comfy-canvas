"""Exercise the paid control plane without contacting Google or allocating a runtime."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import colab_control as control
import colab_deploy as deploy
from colab_link import address_for
from engine import Engine, Scheduler


class TestColabControl(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.scheduler = Scheduler(start=False)
        self.engine = Engine(self.root, self.scheduler)
        self.enterContext(patch.object(deploy, "LEASE", self.root / "vm.json"))
        self.address = address_for("vm")
        self.lease = dict(endpoint="vm", address=self.address, expires=deploy.MANUAL_EXPIRY)
        self.info = dict(address=self.address, gpu="NVIDIA L4", groups=["pika6"], expires=deploy.MANUAL_EXPIRY)
        self.enterContext(patch("colab_link.Transport.check", return_value=self.info))
        self.enterContext(patch("colab_link.Transport.read", return_value=None))
        self.ops = {f:self.enterContext(patch.object(deploy, f)) for f in
                    ("start", "attach", "deploy", "release", "wait_ready")}
        self.ops["start"].return_value = self.ops["attach"].return_value = self.lease
        self.ops["wait_ready"].return_value = self.info
        self.create = dict(action="create", address="", confirm=True, gpu="L4", units=10)
        self.release = dict(action="release", address=self.address, confirm=True)

    def finished(self, failed=False):
        for _ in range(120):
            operation = control.panel(self.scheduler)["operation"]
            if not operation["running"]:
                self.assertEqual(operation.get("failed", False), failed)
                return operation
            time.sleep(0.01)
        self.fail("Operation did not finish")

    def test_live_refreshes_canvas_model_inventory(self):
        remote = dict(self.info, lazy=True, groups=[], extra={"turbo8": 456})
        self.scheduler.remote = remote
        self.info.update(lazy=True, groups=["turbo8"], extra={"turbo8": 0}, cache={"hits": 3})
        self.assertEqual(control.live(self.scheduler)["groups"], ["turbo8"])
        active = self.engine.snapshot()["remote"]
        self.assertIs(active, remote)
        self.assertEqual(active["extra"]["turbo8"], 0)
        self.assertEqual(active["cache"]["hits"], 3)

    def test_reject_requests(self):
        for changes in (dict(gpu="GPU"), dict(units=True), dict(units=-1), dict(units=float("nan")),
                        dict(confirm=False), dict(endpoint="vm"), dict(action="stop"), dict(address=self.address)):
            with self.assertRaises(ValueError):
                control.begin(self.scheduler,dict(self.create, **changes))
        with self.assertRaises(ValueError):
            control.begin(self.scheduler,self.release)
        self.ops["start"].assert_not_called()
        self.ops["release"].assert_not_called()

    def test_connect_disconnect_and_release(self):
        deploy.LEASE.write_text(json.dumps(self.lease))
        self.engine.connect(self.address)
        self.engine.connect("")
        self.ops["release"].assert_not_called()
        self.assertEqual(control.panel(self.scheduler)["last"],self.address)
        self.engine.connect(self.address)
        with self.assertRaises(ValueError):
            control.begin(self.scheduler,dict(self.release,address=address_for("other")))
        with patch.object(self.scheduler,"busy",return_value=True), self.assertRaises(ValueError):
            control.begin(self.scheduler,self.release)
        control.begin(self.scheduler,self.release)
        self.finished()
        self.assertIsNone(self.scheduler.remote)
        self.ops["release"].assert_called_once_with(self.lease)
        self.assertIsNone(control.lease())

    def test_create_and_exclusion(self):
        event = threading.Event()
        self.ops["deploy"].side_effect=lambda *_:event.wait(4)
        control.begin(self.scheduler,self.create)
        try:
            with self.assertRaises(ValueError):
                control.begin(self.scheduler,self.create)
            with self.assertRaises(ValueError):
                self.engine.connect("")
            with self.assertRaises(ValueError):
                self.engine.stop_when_idle()
            with self.assertRaises(ValueError):
                self.engine.start_download("pika6")
        finally:
            event.set()
        self.finished()
        self.assertEqual(self.scheduler.remote,self.info)
        self.ops["start"].assert_called_once_with(10,gpu="L4")
        self.ops["deploy"].assert_called_once_with(self.lease,control.GROUPS)
        self.ops["release"].assert_not_called()

    def test_manual_attach(self):
        data = dict(self.create,action="attach",address=self.address,units=None)
        control.begin(self.scheduler,data)
        self.finished()
        self.ops["attach"].assert_called_once_with(None,"L4",expected=self.address)
        self.ops["start"].assert_not_called()
        self.ops["release"].assert_not_called()

    def test_drive_unavailable_does_not_prevent_deployment(self):
        with patch.object(deploy,"mount_drive",return_value=False):
            control.begin(self.scheduler,dict(self.create,plan="ref2va",drive=True))
            operation = self.finished()
        self.ops["deploy"].assert_called_once_with(self.lease,["ref2va"])
        self.assertIn("未启用 Drive",operation["notice"])
        self.assertEqual(self.scheduler.remote,self.info)

    def test_authorization_and_progress(self):
        seen = []
        def mount(lease, prompt):
            return prompt("https://accounts.google.com/", 3)
        def ready(lease, report, timeout):
            report("模型准备中",dict(total=10,received=5))
            seen.append(control.panel(self.scheduler)["operation"]["progress"])
            return self.info
        self.ops["wait_ready"].side_effect = ready
        with patch.object(deploy,"mount_drive",side_effect=mount):
            control.begin(self.scheduler,dict(self.create,plan="turbo8",drive=True))
            for _ in range(100):
                auth = control.panel(self.scheduler)["authorization"]
                if auth:
                    break
                time.sleep(.01)
            self.assertTrue(auth)
            self.assertNotIn(auth["link"],json.dumps(self.engine.snapshot()))
            control.drive_answer(self.scheduler,dict(id=auth["id"],approved=True))
            self.finished()
        self.assertIsNone(control.panel(self.scheduler)["authorization"])
        self.assertEqual(seen,[dict(total=10,received=5)])
        self.ops["deploy"].assert_called_once_with(self.lease,["turbo8"],drive=True)

    def test_error_safe_and_worker_not_overwritten(self):
        self.ops["start"].side_effect = RuntimeError("private-information")
        control.begin(self.scheduler,self.create)
        self.assertNotIn("private", self.finished(True)["message"])
        with patch("colab_link.Transport.read",return_value={"running":True}):
            control.begin(self.scheduler,dict(self.create,action="attach",address=self.address))
            self.finished(True)
        self.ops["attach"].assert_not_called()
        self.ops["release"].assert_not_called()
