"""Run the portable copy in a temporary sandbox with a simulated Drive mount."""
import hashlib
import inspect
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from colab_cache import copy_in_vm, inspect_in_vm
from colab_control import PLAN_BYTES


class TestCacheExport(unittest.TestCase):
    def test_studio_and_cache(self):
        self.assertEqual(PLAN_BYTES["studio"], 71124483536)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        primary = root / "content/frame-weights/models"
        extra = root / "content/Frame-H3-4b53a3519143/models"
        inbox = root / "content/frame-test"
        drive = root / "content/drive/MyDrive"
        for p in (primary, extra, inbox, drive):
            p.mkdir(parents=True)
        (inbox / "health.json").write_text("{}")
        (root / "mounts").write_text("")
        files = {}
        for i in range(15):
            data = bytes([i]) * 200
            name = "test" + str(i)
            files[name] = [len(data), hashlib.sha256(data).hexdigest()]
            ((primary if i < 10 else extra) / name).write_bytes(data)

        def execute(fn, *args):
            script = "import os\nos.path.ismount = lambda p: True\n"
            script += inspect.getsource(fn).replace("/content", str(root / "content")).replace(
                "/proc/mounts", str(root / "mounts"))
            script += "\nprint(" + fn.__name__ + "(*" + repr(args) + "))"
            return subprocess.check_output([sys.executable, "-B", "-"], input=script, text=True, cwd=root)

        self.assertIn("'count': 15", execute(inspect_in_vm, files, "frame-test", ""))
        status = inbox / "drive-copy-v1.json"
        for skipped in [0, 15]:
            execute(copy_in_vm, files, str(status))
            outcome = json.loads(status.read_text())
            self.assertEqual(outcome["step"], "complete")
            self.assertEqual(outcome["done"], 15)
            self.assertEqual(outcome["skipped"], skipped)
        for name, (size, sha) in files.items():
            dest = drive / "Frame-H3/models-v1" / (sha + ".bin")
            self.assertEqual(dest.stat().st_size, size)
            self.assertEqual(hashlib.sha256(dest.read_bytes()).hexdigest(), sha)
        dest.write_bytes(b"wrong")
        execute(copy_in_vm, files, str(status))
        self.assertEqual(json.loads(status.read_text())["step"], "failed")
        self.assertEqual(dest.read_bytes(), b"wrong")
