"""Cross-project imports using fixture files and a disabled worker."""

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_projects import ENHANCED, VIDEO, fixture

from engine import Scheduler, make_job, write_json
from projects import ORIGINAL, Conflict, Projects


def files(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


class ShotCopyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.key = fixture(self.root)
        self.store = Projects(self.root, scheduler=Scheduler(start=False))
        self.src = self.store.engines[ORIGINAL]
        self.frame = self.asset(b"frame", ".png")
        self.clip = self.asset(b"clip", ".mp4")
        self.audio = self.asset(b"audio", ".wav")
        self.unused = self.asset(b"unrelated", ".png")

        # Original references have since been replaced on the canvas.
        self.src.change(self.src.records[VIDEO], upscaleReady=True, upscale="general2")
        (self.src.jobs / VIDEO / "upscaled.mp4").write_bytes(b"auto")
        (self.src.jobs / VIDEO / "unrelated.log").write_text("local only")
        self.job("c", sourceJob=VIDEO, upscaleReady=True)  # history-only upscale
        self.job("d", shotId="next")  # earlier render of the selected shot
        self.job("e", shotId="sibling", refs=[self.unused])

        self.draft = {
            "title": "原项目",
            "shots": [
                {
                    "id": "first",
                    "index": 2,
                    "materialId": "m",
                    "job": VIDEO,
                    "pos": {"gen": {"x": 350, "y": 5}},
                },
                {
                    "id": "next",
                    "index": 9,
                    "materialId": "m",
                    "job": None,
                    "prompt": "保留这个提示词",
                    "frameLink": {
                        "source": "first",
                        "job": VIDEO,
                        "pick": 4,
                        "index": 4,
                        "count": 24,
                        "asset": self.frame,
                    },
                    "pos": {"gen": {"x": 350, "y": 555}},
                },
                {"id": "sibling", "index": 11, "materialId": "m", "job": "e" * 32},
            ],
            "materials": [
                {
                    "id": "m",
                    "index": 3,
                    "pos": {"x": 0, "y": 0},
                    "refs": [],
                    "clip": self.clip,
                    "audio": self.audio,
                },
                {"id": "other", "refs": [self.unused]},
            ],
            "upscalers": [
                {"id": "up", "index": 1, "source": "first", "job": ENHANCED, "pos": {"x": 900, "y": 0}},
                {"id": "other-up", "source": "sibling"},
            ],
        }
        self.store.migrate(self.draft)
        self.target = self.store.create("已有项目")["id"]
        self.dest = self.store.engines[self.target]
        self.old = {
            "id": "first",
            "index": 8,
            "prompt": "保留目标镜头",
            "pos": {"gen": {"x": -50, "y": 300}},
        }
        board = {"shots": [self.old], "materials": [], "upscalers": [], "serial": 5}
        self.store.action(self.target, "save", {"revision": 0, "write": "old", "board": board})
        self.request = {"shot": "next", "revision": 1, "target": self.target, "targetRevision": 1}

    def asset(self, data, suffix):
        key = hashlib.sha256(data).hexdigest()
        (self.src.assets / (key + suffix)).write_bytes(data)
        return key

    def job(self, digit, **fields):
        key = digit * 32
        folder = self.src.jobs / key
        folder.mkdir()
        (folder / "video.mp4").write_bytes(b"video")
        if fields.get("upscaleReady"):
            (folder / "upscaled.mp4").write_bytes(b"enhanced")
        job = dict(id=key, state="done", created=97, **fields)
        self.src.records[key] = job
        write_json(folder / "job.json", job)

    def copy(self, **params):
        return self.store.action(ORIGINAL, "copy-shot", dict(self.request, **params))

    def batch(self, ids, **params):
        data = dict(self.request, shots=ids, **params)
        del data["shot"]
        return self.store.action(ORIGINAL, "copy-shot", data)

    def test_batch_shared_dependencies_and_independent_render_branches(self):
        # Two branches take different frames from the same shot. A third shot
        # shares the material but is outside both dependency paths.
        self.draft["shots"][1]["job"] = "d" * 32
        self.draft["shots"].append(
            {
                "id": "other-branch",
                "materialId": "m",
                "job": "f" * 32,
                "frameLink": {"source": "first", "pick": None, "asset": self.frame, "job": VIDEO},
            }
        )
        self.job("f", shotId="other-branch")
        roots = ["other-branch", "next", "other-branch"]
        expected = {"shots": 3, "assets": 4, "videos": 3, "enhanced": 3}
        before = files(self.store.root)
        self.assertEqual(self.batch(roots, preview=True), expected)
        self.assertEqual(files(self.store.root), before)
        source = files(self.src.data)
        result = self.batch(roots)
        self.assertEqual(result["copied"], expected)
        self.assertEqual(result["revision"], self.request["targetRevision"] + 1)
        board = self.store.get(self.target)["board"]
        old, parent, left, right = board["shots"]
        self.assertEqual(old, self.old)
        self.assertEqual(result["focus"], parent["id"])
        self.assertEqual([s["index"] for s in board["shots"]], [8, 9, 10, 11])
        self.assertEqual([left["frameLink"]["pick"], right["frameLink"]["pick"]], [4, None])
        (material,) = board["materials"]
        (up,) = board["upscalers"]
        self.assertEqual(up["source"], parent["id"])
        self.assertEqual(self.dest.records[up["job"]]["sourceJob"], parent["job"])
        for child in (left, right):
            self.assertEqual(child["frameLink"]["source"], parent["id"])
            self.assertEqual(child["frameLink"]["job"], parent["job"])
        for shot in (parent, left, right):
            self.assertEqual(shot["materialId"], material["id"])
            self.assertEqual(self.dest.records[shot["job"]]["shotId"], shot["id"])
        self.assertEqual(len(self.dest.records), 5)
        self.assertEqual(len(list(self.dest.assets.iterdir())), 4)
        self.assertEqual(len(list(self.dest.jobs.glob("*/upscaled.mp4"))), 3)
        self.assertEqual(files(self.src.data), source)
        self.assertTrue(self.store.scheduler.pending.empty())

    def test_batch_parent_and_child_plus_separate_shot_in_new_project(self):
        # Even disconnected shots can share a material. Do not run a separate
        # import per root, or the selected parent and its renders would repeat.
        result = self.batch(["sibling", "next", "first"], target=None, name="批量副本")
        board = self.store.get(result["id"])["board"]
        self.assertEqual(len(board["shots"]), 3)
        self.assertEqual(len(board["materials"]), 1)
        self.assertEqual(len(board["upscalers"]), 2)
        self.assertEqual(len({s["materialId"] for s in board["shots"]}), 1)
        self.assertEqual(board["shots"][1]["frameLink"]["source"], board["shots"][0]["id"])
        reopened = Projects(self.root, scheduler=Scheduler(start=False))
        self.assertEqual(reopened.get(result["id"])["board"], board)
        self.assertEqual(len(reopened.engines[result["id"]].records), 5)
        self.assertTrue(reopened.scheduler.pending.empty())

    def test_batch_invalid_member_cycle_or_missing_file_aborts_whole_copy(self):
        before = files(self.store.root)
        for ids in ([], None, "first", ["sibling", "missing"], ["first", None], ["next", []]):
            with self.assertRaises(ValueError):
                self.batch(ids)
        self.draft["shots"][1]["frameLink"]["source"] = "next"
        with self.assertRaises(ValueError):
            self.batch(["first", "next"])
        self.draft["shots"][1]["frameLink"]["source"] = "first"
        self.assertEqual(files(self.store.root), before)
        (self.src.jobs / ("e" * 32) / "video.mp4").unlink()
        before = files(self.store.root)
        for params in ({}, {"target": None, "name": "不会创建"}):
            with self.assertRaises(ValueError):
                self.batch(["first", "sibling"], **params)
        self.assertEqual(files(self.store.root), before)
        self.assertEqual(len(self.store.entries), 2)
        self.assertFalse(self.dest.records)
        self.assertTrue(self.store.scheduler.pending.empty())

    def test_graph_merge_media_reopen_and_independence(self):
        before = files(self.store.root)
        counts = {"shots": 2, "videos": 2, "enhanced": 3, "assets": 4}
        self.assertEqual(self.copy(preview=True), counts)
        self.assertEqual(files(self.store.root), before)
        source_before = files(self.src.data)
        result = self.copy()
        self.assertEqual(result["copied"], counts)
        self.assertEqual(result["jobs"], 4)
        self.assertEqual(files(self.src.data), source_before)
        self.assertEqual(self.store.get(ORIGINAL)["board"], self.draft)
        board = self.store.get(self.target)["board"]
        self.assertEqual(board["title"], "已有项目")
        old, first, second = board["shots"]
        self.assertEqual(old, self.old)
        self.assertEqual([first["index"], second["index"], board["serial"]], [9, 10, 10])
        self.assertGreater(first["pos"]["gen"]["y"], 300)
        self.assertEqual(second["pos"]["gen"]["y"] - first["pos"]["gen"]["y"], 550)
        self.assertEqual(second["id"], result["focus"])
        self.assertEqual(
            second["frameLink"],
            {
                "source": first["id"],
                "job": first["job"],
                "pick": 4,
                "index": 4,
                "count": 24,
                "asset": self.frame,
            },
        )
        (material,) = board["materials"]
        self.assertEqual(material["id"], first["materialId"])
        self.assertEqual(material["id"], second["materialId"])
        (up,) = board["upscalers"]
        self.assertEqual(up["source"], first["id"])
        self.assertTrue(self.src.records.keys().isdisjoint(self.dest.records))
        self.assertEqual(self.dest.records[up["job"]]["sourceJob"], first["job"])
        self.assertEqual(self.dest.records[first["job"]]["shotId"], first["id"])
        self.assertIn(second["id"], [j.get("shotId") for j in self.dest.records.values()])
        self.assertEqual((self.dest.jobs / first["job"] / "upscaled.mp4").read_bytes(), b"auto")
        self.assertFalse(list(self.dest.jobs.rglob("*.log")))
        self.assertEqual(
            {p.stem for p in self.dest.assets.iterdir()}, {self.key, self.frame, self.clip, self.audio}
        )
        self.assertTrue(self.store.scheduler.pending.empty())
        reopened = Projects(self.root, scheduler=Scheduler(start=False))
        self.assertEqual(reopened.engines[self.target].records, self.dest.records)
        self.assertEqual(reopened.get(self.target)["board"], board)
        (self.dest.jobs / first["job"] / "video.mp4").write_bytes(b"target edit")
        (self.dest.assets / (self.audio + ".wav")).write_bytes(b"target edit")
        self.assertEqual(files(self.src.data), source_before)

    def test_new_project_repeat_and_no_sibling_or_downstream(self):
        first = self.copy(shot="first", target=None, name="新建")
        self.assertEqual(first["copied"], {"shots": 1, "videos": 1, "enhanced": 3, "assets": 3})
        self.copy(shot="first", target=first["id"], targetRevision=first["revision"])
        board = self.store.get(first["id"])["board"]
        dest = self.store.engines[first["id"]]
        self.assertEqual(len(list(dest.assets.iterdir())), 3)
        self.assertEqual(len(dest.records), 6)
        for field in ("id", "job", "materialId"):
            self.assertNotEqual(board["shots"][0][field], board["shots"][1][field])
        self.store.action(ORIGINAL, "delete", {"revision": 1})
        for item in board["shots"]:
            self.assertTrue((dest.jobs / item["job"] / "video.mp4").is_file())

    def test_conflict_busy_or_missing_data_has_no_side_effects(self):
        before = files(self.store.root)
        for request in [{"revision": 0}, {"targetRevision": 0}]:
            with self.assertRaises(Conflict):
                self.copy(**request)
        for request in [{"target": ORIGINAL}, {"shot": "missing"}, {"target": None, "name": "已有项目"}]:
            with self.assertRaises(ValueError):
                self.copy(**request)
        for key in (ORIGINAL, self.target):
            with self.store.access(key, writing=True), self.assertRaises(ValueError):
                self.copy()
        self.assertEqual(files(self.store.root), before)
        (self.src.jobs / ENHANCED / "upscaled.mp4").unlink()
        before = files(self.store.root)
        for request in [{}, {"target": None, "name": "不会留下空项目"}]:
            with self.assertRaises(ValueError):
                self.copy(**request)
        self.assertEqual(files(self.store.root), before)
        self.assertFalse(self.dest.records)
        self.assertEqual(len(self.store.entries), 2)

    def test_rollback_after_file_publish(self):
        (self.dest.assets / (self.audio + ".wav")).write_bytes(b"audio")
        before = files(self.store.root)
        for shots in (["next"], ["first", "sibling", "next"]):
            with patch("projects.write_json", side_effect=OSError("disk full")), self.assertRaises(OSError):
                self.batch(shots)
        self.assertEqual(files(self.store.root), before)
        self.assertFalse(self.dest.records)
        self.assertEqual(self.store.get(self.target)["revision"], 1)
        self.assertFalse(list(self.dest.jobs.iterdir()))

    def test_cycle_symlink_and_asset_collision(self):
        self.draft["shots"][0]["frameLink"] = {"source": "next"}
        with self.assertRaises(ValueError):
            self.copy()
        del self.draft["shots"][0]["frameLink"]
        path = self.dest.assets / (self.key + ".png")
        path.symlink_to(self.src.assets / path.name)
        with self.assertRaises(ValueError):
            self.copy()
        path.unlink()
        path.write_bytes(b"bad")
        with self.assertRaises(ValueError):
            self.copy()
        self.assertEqual(path.read_bytes(), b"bad")
        self.assertFalse(self.dest.records)

    def test_unrendered_draft_and_legacy_target_keep_their_media(self):
        dest = self.store.create("未打开的旧项目")["id"]
        legacy = {
            "id": "old",
            "index": 3,
            "pos": {"ref": {"x": 0, "y": 0}, "gen": {"x": 10, "y": 10}},
            "refs": [self.key],
        }
        (self.store.engines[dest].assets / (self.key + ".png")).write_bytes(
            (self.src.assets / (self.key + ".png")).read_bytes()
        )
        self.store.action(
            dest, "save", {"revision": 0, "write": "initial", "board": {"shots": [legacy]}}
        )
        self.draft["shots"].append({"id": "plain", "materialId": "m", "job": None, "prompt": "分镜草稿"})
        result = self.copy(shot="plain", target=dest)
        self.assertEqual(result["copied"], {"shots": 1, "videos": 0, "enhanced": 0, "assets": 2})
        board = self.store.get(dest)["board"]
        self.assertEqual(board["shots"][0]["materialId"], board["materials"][0]["id"])
        self.assertEqual(board["materials"][0]["refs"], [self.key])
        self.assertEqual(board["shots"][1]["prompt"], "分镜草稿")
        self.assertEqual(board["materials"][1]["clip"], self.clip)
        self.assertTrue(self.store.scheduler.pending.empty())

    def test_new_job_records_owner_without_running(self):
        job = make_job({"prompt": "镜头", "shotId": "first", "refs": [self.key]}, self.src.assets)
        self.assertEqual(job["shotId"], "first")
        self.assertTrue(self.store.scheduler.pending.empty())


if __name__ == "__main__":
    unittest.main()
