"""Read-only API smoke test of a fresh, offline ComfyUI process. Never queues a prompt."""
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from urllib.request import build_opener, ProxyHandler

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from h3.graphs import BASE, finalize_model
from copy import deepcopy
graphs = deepcopy(BASE)
finalize_model(graphs["sample"])
from h3.launcher import command, environment, COMFY

expected = {n["class_type"] for g in graphs.values() for n in g.values()}
expected.update(["MiniMaxH3ReferenceToVideo","MiniMaxH3AddGuide","ImageCrop","LoadImage","ManualSigmas","LoraLoaderModelOnly","MiniMaxH3SigmaShift"])
from h3.paths import CUDA
if CUDA:
    expected.update(("LTXVPreprocess", "LTXVEmptyLatentAudio", "LTXVImgToVideoInplace", "LTXVDualCFGGuider",
                     "LTXVConditioning", "LTXVAddGuide", "LTXVCropGuides", "LTXVLatentUpsampler", "LTXVAudioVAEDecode",
                     "GetICLoRAParameters", "LatentUpscaleModelLoader", "SamplerEulerAncestral", "VAEDecodeTiled",
                     "EmptyFlux2LatentImage", "Flux2Scheduler", "ReferenceLatent", "CLIPLoader", "CFGGuider"))
api = build_opener(ProxyHandler({}))
def get(route):
    with api.open("http://127.0.0.1:8197/" + route, timeout=15) as res:
        return json.load(res)
with socket.socket() as sock:
    if sock.connect_ex(("127.0.0.1",8197)) == 0:
        raise SystemExit("8197 已有服务，跳过")
with tempfile.TemporaryDirectory() as tmp:
    log = Path(tmp) / "server.log"
    with log.open("wb") as out:
        p = subprocess.Popen(command(tmp), cwd=COMFY, env=environment(), stdout=out, stderr=out)
        try:
            for i in range(150):
                if p.poll() is not None:
                    raise RuntimeError(log.read_text(errors="replace")[-1600:])
                try:
                    stats = get("system_stats")
                    break
                except OSError:
                    time.sleep(1)
            else:
                raise RuntimeError("服务启动超时")
            info = get("object_info")
            missing = expected - info.keys()
            print(stats["system"]["comfyui_version"],"已注册",len(info),"核对",len(expected),"缺少",sorted(missing))
            if missing:
                print(log.read_text(errors="replace")[-2200:])
            assert not missing
            q = get("queue")
            assert not q["queue_running"] and not q["queue_pending"]
            print("队列为空。未提交生成任务。")
        finally:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
