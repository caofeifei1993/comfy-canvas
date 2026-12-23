"""OpenCut tests use disposable projects, generated color bars and a silent job queue."""
import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import oc_storage
from test_projects import VIDEO, ENHANCED, fixture
from engine import ROOT, Scheduler
from projects import ORIGINAL, Conflict, Projects
from server import Handler, ThreadingHTTPServer


class StorageTests(unittest.TestCase):
    def test_scope_revisions_and_project_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture(root)
            projects = Projects(root, scheduler=Scheduler(start=False))
            engine = projects.engines[ORIGINAL]
            audio = oc_storage.upload(engine, io.BytesIO(b"audio"), 5)
            doc = dict(revision=0, project=dict(metadata=dict(id=ORIGINAL), scenes=[]),
                       media=[dict(id="bgm", **audio), dict(id="v", source=f"video/{VIDEO}.mp4")])
            oc_storage.save(engine, json.dumps(doc))
            with self.assertRaises(Conflict):
                oc_storage.save(engine, json.dumps(doc))
            clone = projects.create("副本", ORIGINAL)["id"]
            self.assertEqual(oc_storage.document(projects.engines[clone])["media"], doc["media"])
            self.assertEqual(oc_storage.document(projects.engines[clone])["project"]["metadata"]["id"], clone)
            filename = audio["source"].split("/")[1]
            self.assertEqual(oc_storage.asset(projects.engines[clone], filename).read_bytes(), b"audio")
            second = projects.engines[projects.create("空项目")["id"]]
            self.assertIsNone(oc_storage.document(second)["project"])
            for item in doc["media"]:
                with self.assertRaises(ValueError):
                    oc_storage.validate_source(second, item["source"])
            for path in ("../editor.json", "https://example.com", f"enhanced/{VIDEO}.mp4"):
                with self.assertRaises(ValueError):
                    oc_storage.validate_source(engine, path)
            with self.assertRaises(ValueError):
                oc_storage.static("/opencut/../../server.py")


class Offline(Handler):
    def project_request(self, path, engine):
        if self.command == "POST" and not path.startswith("/api/opencut"):
            raise ValueError("Only editing in this fixture")
        if path == "/api/status":
            return self.reply(dict(jobs=list(engine.records.values()), error="", upscaleModels=["general"]))
        return super().project_request(path, engine)


def browser():
    assert (oc_storage.DIST / "index.html").is_file(), "Build OpenCut before running --browser"
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Offline) as service:
        root = Path(tmp)
        key = fixture(root, video=True)
        music = root / "music.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=6", str(music)], check=True)
        service.projects = Projects(root, scheduler=Scheduler(start=False))
        service.projects.migrate(dict(
            title="Assets", serial=2, materialSerial=1, upscaleSerial=1,
            materials=[dict(id="m1", index=1, mode="fl2va", pos=dict(x=0,y=8), refs=[key], frame=0)],
            shots=[dict(id=f"s{i}", index=i+1, materialId="m1", duration=5, method="pika6",
                        pos=dict(gen=dict(x=470, y=i*530), result=dict(x=1000, y=5+530*i)), mode="fl2va",
                        seed=6, effects=[], job=VIDEO, prompt="镜头测试") for i in range(2)],
            upscalers=[dict(id="u1", index=1, pos=dict(x=1500,y=5), preset="general2", source="s0", job=ENHANCED)],
        ))
        threading.Thread(target=service.serve_forever, daemon=True).start()
        try:
            subprocess.run(["node", str(ROOT / "tests/opencut.cjs"), str(service.server_port), str(root)],
                           check=True, timeout=120)
            assert service.projects.scheduler.pending.empty()
            film = root / "film.mp4"
            output = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(film)]))
            streams = {s["codec_type"]:s for s in output["streams"]}
            assert {"audio", "video"} <= set(streams)
            assert abs(float(streams["video"]["duration"]) - 4) < 0.05
            audio = subprocess.check_output(["ffmpeg","-v","error","-i",str(film),"-vn","-f","s16le","-"])
            assert any(audio), "Missing music"
            print("PASS exported film:", streams["video"]["nb_frames"], "frames with music")
        finally:
            service.shutdown()


if __name__ == "__main__":
    if "--browser" in sys.argv:
        browser()
    else:
        unittest.main()
