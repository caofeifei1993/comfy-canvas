"""Exercise deletion only on temporary records, with the model worker disabled."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import ROOT, Scheduler, write_json
from projects import Conflict, ORIGINAL, Projects
from server import Handler, ThreadingHTTPServer
from test_projects import fixture, VIDEO, ENHANCED


def example(root, video=False):
    asset = fixture(root, video=video)
    projects = Projects(root, scheduler=Scheduler(start=False))
    shots = [dict(id=f"s{i}", index=i, materialId="m", duration=5, method="pika6", mode="fl2va",
                  seed=i, effects=[], prompt=f"镜头 {i}", job=VIDEO if i == 1 else None,
                  pos=dict(gen=dict(x=480, y=(i-1)*530), result=dict(x=961, y=(i-1)*530))) for i in (1, 2)]
    shots[1]["frameLink"] = dict(source="s1", job=VIDEO, asset=asset, pick=None, count=24, index=23)
    draft = dict(shots=shots, title="我的项目", serial=2, materialSerial=1, upscaleSerial=1,
                 materials=[dict(id="m", index=1, mode="fl2va", refs=[asset], pos=dict(x=0, y=0), frame=0)],
                 upscalers=[dict(id="u", index=1, source="s1", job=ENHANCED, preset="general2",
                                 pos=dict(x=1420, y=0))])
    projects.action(ORIGINAL, "save", dict(revision=0, board=draft, write="initial"))
    return projects


class RecordTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.p = example(self.root)
        self.e = self.p.engines[ORIGINAL]

    def change(self, action, job=VIDEO):
        return self.p.change_record(ORIGINAL, job, action, {"revision": self.p.get(ORIGINAL)["revision"]})

    def test_delete_restore_and_isolation(self):
        clone = self.p.create("副本", ORIGINAL)["id"]
        self.change("trash")
        self.assertIn(VIDEO, self.p.engines[clone].records)
        self.assertEqual(self.p.recycled(clone), [])
        self.assertNotIn(VIDEO, self.e.records)
        self.assertFalse((self.e.jobs / VIDEO).exists())
        self.assertEqual((self.e.jobs / ENHANCED / "upscaled.mp4").read_bytes(), b"movie")
        self.assertEqual((self.root / "jobs" / VIDEO / "video.mp4").read_bytes(), b"movie")
        board = self.p.get(ORIGINAL)["board"]
        self.assertIsNone(board["shots"][0]["job"])
        self.assertEqual(board["upscalers"][0]["job"], ENHANCED)
        link = board["shots"][1]["frameLink"]
        self.assertNotIn("job", link)
        self.assertTrue((self.e.assets / (link["asset"] + ".png")).is_file())
        self.p = Projects(self.root, scheduler=Scheduler(start=False))
        self.assertEqual(self.p.recycled(ORIGINAL)[0]["id"], VIDEO)
        self.assertNotIn(VIDEO, self.p.engines[ORIGINAL].records)
        self.p.copy_shot(self.p.get(ORIGINAL), dict(shot="s2", name="链路复制"))
        self.change("restore")
        self.assertEqual(self.p.get(ORIGINAL)["board"]["shots"][0]["job"], VIDEO)
        self.assertEqual(self.p.recycled(ORIGINAL), [])
        self.assertEqual((self.e.jobs / VIDEO / "video.mp4").read_bytes(), b"movie")

    def test_rollback_conflict_and_active(self):
        with patch.object(self.p, "update", side_effect=OSError("storage")):
            with self.assertRaises(OSError):
                self.change("trash")
        self.assertIn(VIDEO, self.e.records)
        self.assertFalse(self.p.recycled(ORIGINAL))
        with self.assertRaises(Conflict):
            self.p.change_record(ORIGINAL, VIDEO, "trash", {"revision": 0})
        with self.assertRaises(ValueError):
            self.change("purge")
        with self.assertRaises(ValueError):
            self.change("trash", "../jobs")
        self.e.change(self.e.records[ENHANCED], state="queued")
        with self.assertRaises(ValueError):
            self.change("trash")
        with self.assertRaises(ValueError):
            self.change("trash", ENHANCED)
        self.assertTrue((self.e.jobs / VIDEO).is_dir())
        self.assertTrue((self.e.jobs / ENHANCED).is_dir())

    def test_permanent_and_newer_results(self):
        self.change("trash", ENHANCED)
        self.assertIsNone(self.p.get(ORIGINAL)["board"]["upscalers"][0]["job"])
        self.change("restore", ENHANCED)
        self.assertEqual(self.p.get(ORIGINAL)["board"]["upscalers"][0]["job"], ENHANCED)
        self.change("trash")
        item = self.p.get(ORIGINAL)
        board = json.loads(json.dumps(item["board"]))
        board["shots"][0]["job"] = "c" * 32
        self.p.action(ORIGINAL, "save", dict(revision=item["revision"], board=board, write="newer"))
        self.change("restore")
        self.assertEqual(self.p.get(ORIGINAL)["board"]["shots"][0]["job"], "c" * 32)
        self.change("trash")
        self.change("purge")
        self.assertFalse(self.p.recycled(ORIGINAL))
        self.assertFalse((self.e.data / "job-trash" / VIDEO).exists())
        self.assertTrue((self.e.jobs / ENHANCED / "video.mp4").exists())
        with self.assertRaises(ValueError):
            self.change("restore")

    def test_opencut_reference_and_links(self):
        folder = self.e.data / "opencut"
        folder.mkdir()
        for key, route in ((VIDEO, "video"), (ENHANCED, "enhanced")):
            write_json(folder / "editor.json", dict(media=[dict(source=route + "/" + key + ".mp4")]))
            with self.assertRaisesRegex(ValueError, "OpenCut"):
                self.change("trash", key)
        (folder / "editor.json").unlink()
        (self.e.data / "job-trash").symlink_to(self.root / "jobs")
        with self.assertRaisesRegex(ValueError, "符号链接"):
            self.change("trash")


def browser():
    with (tempfile.TemporaryDirectory() as tmp,
          ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server):
        server.projects = example(Path(tmp), video=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            subprocess.run(["node", str(ROOT / "tests/job-trash.cjs"), str(server.server_port)],
                           check=True, timeout=65)
            assert server.projects.scheduler.pending.empty()
        finally:
            server.shutdown()


if __name__ == "__main__":
    if "--browser" in sys.argv:
        browser()
    else:
        unittest.main()
