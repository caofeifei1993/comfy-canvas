"""Only temporary media, no live canvas and no inference worker."""

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_engine import fixture_asset

from engine import ROOT, Scheduler, write_json
from projects import ORIGINAL, Conflict, Projects
from server import Handler, ThreadingHTTPServer

VIDEO = "a" * 32
ENHANCED = "b" * 32


def fixture(root, video=False):
    assets = root / "assets"
    assets.mkdir()
    key = fixture_asset(assets)
    for index, job_id in enumerate([VIDEO, ENHANCED]):
        job = dict(
            id=job_id,
            state="done",
            duration=5,
            created=500 + index,
            refs=[key],
            prompt="旧记录",
            mode="fl2va",
            method="pika6",
            seed=42,
            effects=[],
        )
        folder = root / "jobs" / job_id
        folder.mkdir(parents=True)
        if video:
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=144x80:rate=24",
                    "-t",
                    "1",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    str(folder / "video.mp4"),
                ],
                check=True,
            )
        else:
            (folder / "video.mp4").write_bytes(b"movie")
        if index:
            job.update(sourceJob=VIDEO, upscale="general2", upscaleReady=True)
            shutil.copyfile(folder / "video.mp4", folder / "upscaled.mp4")
        write_json(folder / "job.json", job)
    return key


class ProjectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.asset = fixture(self.root)
        self.draft = dict(title="旧项目", shots=[dict(id="s1", job=VIDEO, prompt="原稿")])
        self.store = Projects(self.root, scheduler=Scheduler(start=False))
        self.original = self.store.engines[ORIGINAL]

    def test_migration_once_and_no_overwrite(self):
        self.store.migrate(self.draft)
        self.store.migrate(self.draft)
        self.assertEqual(len(self.store.entries), 1)
        other = self.store.migrate(dict(self.draft, title="另一份"))
        self.assertNotEqual(other["id"], ORIGINAL)
        self.assertEqual(self.store.get(ORIGINAL)["name"], "旧项目")
        self.assertEqual(len(self.store.engines[other["id"]].records), 2)
        self.store.action(ORIGINAL, "delete", dict(revision=1))
        reopened = Projects(self.root, scheduler=Scheduler(start=False))
        self.assertNotIn(ORIGINAL, reopened.entries)
        self.assertTrue((self.root / "jobs" / VIDEO / "video.mp4").exists())
        reopened.action(ORIGINAL, "restore", {})
        self.assertEqual(reopened.get(ORIGINAL)["board"], self.draft)

    def test_duplicate_is_independent(self):
        source = self.store.migrate(self.draft)
        clone = self.store.action(ORIGINAL, "copy", dict(name="副本", revision=source["revision"]))
        copy = self.store.engines[clone["id"]]
        self.assertEqual(copy.records[ENHANCED]["sourceJob"], VIDEO)
        self.assertEqual(self.store.get(clone["id"])["board"]["shots"][0]["job"], VIDEO)
        self.assertEqual(self.store.get(clone["id"])["board"]["title"], "副本")
        (copy.assets / (self.asset + ".png")).unlink()
        self.assertTrue((self.original.assets / (self.asset + ".png")).is_file())
        (copy.jobs / ENHANCED / "upscaled.mp4").write_bytes(b"new")
        self.assertEqual((self.original.jobs / ENHANCED / "upscaled.mp4").read_bytes(), b"movie")
        self.store.action(ORIGINAL, "delete", dict(revision=1))
        self.assertTrue((copy.jobs / VIDEO / "video.mp4").exists())

    def test_new_empty_and_global_queue(self):
        dest = self.store.create("新建")
        engine = self.store.engines[dest["id"]]
        self.assertFalse(engine.records)
        self.assertFalse(list(engine.assets.iterdir()))
        form = dict(prompt="A", refs=[self.asset])
        with patch("engine.preflight"):
            with self.assertRaises(ValueError):
                engine.add(form)
            with self.assertRaises(ValueError):
                engine.cancel(VIDEO)
            first = self.original.add(form)
            fixture_asset(engine.assets)
            second = engine.add(form)
        with self.assertRaises(ValueError):
            self.store.action(ORIGINAL, "copy", dict(revision=0, name="busy"))
        with self.assertRaises(ValueError):
            self.store.action(dest["id"], "delete", dict(revision=0))
        with self.assertRaises(ValueError):
            engine.stop_when_idle()
        with self.assertRaises(ValueError):
            engine.start_download("upscale")
        self.assertIs(self.store.scheduler.pending.get_nowait()[0], self.original)
        self.assertIs(self.store.scheduler.pending.get_nowait()[0], engine)
        self.assertNotIn(first["id"], engine.records)
        self.assertNotIn(second["id"], self.original.records)
        self.original.cancel(first["id"])
        engine.cancel(second["id"])
        self.assertFalse(self.store.scheduler.busy())

    def test_stale_writes_and_restore(self):
        data = dict(board=self.draft, write="first", revision=0)
        save = self.store.action(ORIGINAL, "save", data)
        self.assertEqual(self.store.action(ORIGINAL, "save", data), save)
        with self.assertRaises(Conflict):
            self.store.action(ORIGINAL, "save", dict(data, write="second"))
        self.store.action(ORIGINAL, "delete", dict(revision=1))
        self.assertEqual(len(self.store.entries), 1)
        with self.assertRaises(ValueError):
            self.store.action(ORIGINAL, "save", data)
        recovered = self.store.action(ORIGINAL, "restore", {})
        self.assertGreater(recovered["revision"], 1)
        with self.assertRaises(Conflict):
            self.store.action(ORIGINAL, "delete", dict(revision=1))

    def test_failed_copy_and_input_guards(self):
        for invalid in ("  ", "\n\t", "a" * 49, "我的项目", None):
            with self.assertRaises(ValueError):
                self.store.create(invalid)
        with self.store.access(ORIGINAL, writing=True):
            with self.assertRaises(ValueError):
                self.store.action(ORIGINAL, "delete", dict(revision=0))
        with patch("projects.shutil.copytree", side_effect=OSError("full")), self.assertRaises(OSError):
            self.store.create("副本", ORIGINAL)
        self.assertEqual(list(self.store.root.iterdir()), [self.original.data])
        self.assertEqual(len(self.store.entries), 1)

    def test_http_scope_and_paths(self):
        dest = self.store.create("测试")["id"]
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.projects = self.store
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:

                def fetch(project, path, body=None):
                    url = f"http://127.0.0.1:{server.server_port}/p/{project}" + path
                    req = Request(url, data=body, headers={"X-Canvas": "1"})
                    with urlopen(req) as response:
                        return response.read()

                self.assertEqual(json.loads(fetch(dest, "/api/status"))["jobs"], [])
                self.assertEqual(len(json.loads(fetch(ORIGINAL, "/api/status"))["jobs"]), 2)
                for path, body in [
                    (f"/assets/{self.asset}.png", None),
                    (f"/video/{VIDEO}.mp4", None),
                    (f"/enhanced/{ENHANCED}.mp4", None),
                    (f"/api/frames/{VIDEO}", b'{"frame":null}'),
                    (f"/api/jobs/{VIDEO}/reveal", b"{}"),
                    (f"/api/jobs/{VIDEO}/cancel", b"{}"),
                ]:
                    with self.assertRaises(HTTPError):
                        fetch(dest, path, body)
                self.assertEqual(fetch(ORIGINAL, f"/enhanced/{ENHANCED}.mp4"), b"movie")
                with self.assertRaises(HTTPError):
                    fetch("f" * 32, "/api/status")
                with self.assertRaises(HTTPError):
                    fetch("..", "/api/status")
            finally:
                server.shutdown()


if __name__ == "__main__":
    if "--browser" in sys.argv:
        with (
            tempfile.TemporaryDirectory() as tmp,
            ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server,
        ):
            root = Path(tmp)
            key = fixture(root, video=True)
            server.projects = Projects(root, scheduler=Scheduler(start=False))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                subprocess.run(
                    ["node", str(ROOT / "tests/projects.cjs"), str(server.server_port), key],
                    check=True,
                    timeout=100,
                )
                assert server.projects.scheduler.pending.empty()
            finally:
                server.shutdown()
    else:
        unittest.main()
