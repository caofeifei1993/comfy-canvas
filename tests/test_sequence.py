"""Temporary files, synthetic media and a fixture server with NO inference entry points."""
import io
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import threading
from types import SimpleNamespace
from urllib.request import Request, urlopen
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image
import server
import media
import upscale
from engine import ROOT, normalize_image, make_job, Engine
from unittest.mock import patch


def run(tmp):
    jobs, assets = tmp/"jobs", tmp/"assets"
    assets.mkdir()
    entries = {}
    for key, n in [("a"*32, 48), ("b"*32, 24)]:
        folder = jobs/key
        folder.mkdir(parents=True)
        video = folder/"video.mp4"
        sp.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=144x80:rate=24",
                "-f", "lavfi", "-i", "sine=duration=2", "-t", str(n/24), "-pix_fmt","yuv420p",
                "-c:a","aac", "-c:v","libx264", str(video)],check=True)
        assert media.frame_count(video)==n
        entries[key] = dict(state="done", id=key, duration=n//24, created=n,
            prompt="风吹树叶", method="pika6", effects=[], refs=[], seed=123, mode="fl2va")
    key = "a"*32
    folder = jobs/key
    video = folder/"video.mp4"
    dest = folder/"upscaled.mp4"
    def fake(frame,w,h):
        return Image.frombytes("RGB",(w,h),frame).resize((w*2,h*2)).tobytes()
    before = video.read_bytes()
    upscale.stream_video(video,dest,2,fake)
    assert video.read_bytes()==before
    def audio(path):
        return sp.check_output(["ffmpeg","-v","error","-i",str(path),"-map","0:a","-c:a","copy","-f","adts","-"])
    assert audio(video)==audio(dest)
    entries[key].update(upscale="general2",upscaleReady=True)
    data = media.decode_frame(video,0)
    asset = normalize_image(data,assets,preserve=True)["id"]
    model_names = upscale.available()
    if "general" in model_names:
        obj = make_job(dict(refs=[asset],upscale="general2",prompt="测试"),assets)
        assert obj["upscale"]=="general2"
    try:
        make_job(dict(refs=[asset],upscale="unknown",prompt="测试"),assets)
        raise AssertionError("unknown preset accepted")
    except ValueError:
        pass
    # Exercise both routes with a detached in-memory queue and a fake child command only.
    import queue
    from h3.downloads import Transfers
    engine = Engine.__new__(Engine)
    engine.transfers = Transfers()
    engine.records, engine.jobs, engine.lock = dict(entries), jobs, threading.RLock()
    engine.pending, engine.closing = queue.Queue(), False
    with patch("upscale.available", return_value=["general"]):
        action = engine.enhance_existing(key, dict(upscale="general4"))
    queued = engine.pending.get_nowait()
    assert queued["sourceJob"]==key and action["state"]=="queued"
    assert engine.records[action["id"]] is queued
    with patch("upscale.available", return_value=["general"]):
        try:
            engine.enhance_existing(key, dict(upscale="general2"))
            raise AssertionError("duplicate upscale accepted")
        except ValueError as error:
            assert "正在超分" in str(error)
    assert not queued.get("upscaleReady")
    engine.change(queued, state="running", stage="upscale")
    def fake_child(job, directory, args):
        assert args[-1]=="general4" and args[-2].endswith("upscale.py")
        assert (directory/"video.mp4").read_bytes()==before
        raise ValueError("fake failure")
    engine.invoke = fake_child
    engine.postprocess(queued)
    assert "fake failure" in queued["upscaleError"] and video.read_bytes()==before
    assert engine.records[key]["state"]=="done"
    engine.change(queued, state="done")
    with patch("upscale.available", return_value=["general"]):
        retry = engine.enhance_existing(key, dict(upscale="general2"))
    assert engine.cancel(retry["id"])["state"] == "cancelled"
    assert engine.pending.get_nowait()["state"] == "cancelled"
    assert video.read_bytes()==before
    print("PASS offline standalone job tracking, duplicate protection, retry and cancel", flush=True)
    print("PASS offline mux, frame count, dimensions, identical AAC, no model imports", flush=True)
    with server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as http:
        http.engine = SimpleNamespace(jobs=jobs,assets=assets,records=entries,
            snapshot=lambda: dict(jobs=list(entries.values()),refReady=True,error="",upscaleModels=model_names))
        threading.Thread(target=http.serve_forever,daemon=True).start()
        try:
            url = f"http://127.0.0.1:{http.server_port}"
            def take(frame):
                req=Request(url+"/api/frames/"+key, data=json.dumps(dict(frame=frame)).encode(),
                            headers={"X-Canvas":"1"})
                return json.load(urlopen(req))
            last = take(None)
            assert last["index"]==47 and last["count"]==48
            assert take(70)==last
            assert take(0)["id"]==asset
            assert take(16)["id"]!=last["id"]
            preview=urlopen(url+f"/api/frames/{key}/47.png").read()
            actual=Image.open(assets/(last["id"]+".png"))
            assert actual.tobytes()==Image.open(io.BytesIO(preview)).convert("RGB").tobytes()
            for invalid in (-1,1.5,True,"42"):
                try:
                    take(invalid)
                    raise AssertionError(invalid)
                except HTTPError as e:
                    assert e.code==400
            print("PASS exact frame, tail, lower and upper bounds, read-only PNG preview", flush=True)
            env=os.environ.copy()
            sp.run(["node",str(ROOT/"tests/sequence.cjs"),url,asset,last["id"]],check=True,env=env,timeout=90)
            sp.run(["node",str(ROOT/"tests/upscale-node.cjs"),url,asset],check=True,env=env,timeout=90)
        finally:
            http.shutdown()
    assert "torch" not in sys.modules and "spandrel" not in sys.modules


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        with patch("upscale.upscale_missing",return_value=[]):
            run(Path(tmp))
