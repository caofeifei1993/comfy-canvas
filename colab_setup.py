"""Install only on the selected Colab VM, reusing its CUDA build of PyTorch."""
import argparse
import json
import os
import shutil
import subprocess as sp
import sys
import threading
import time
from pathlib import Path

os.environ.update(FRAME_CUDA="1", FRAME_SHARED_DIR="/content/frame-weights",
                  FRAME_COMFY_DIR="/content/frame-model/.runtime/ComfyUI", PYTHONUNBUFFERED="1")
from h3 import cloud_models as models
from h3.install import provision, run
from colab_link import directory


def setup(args, publish):
    assert sys.platform == "linux" and Path("/content").is_dir()
    assert time.time() < float(args.expires)
    gpu = sp.check_output(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], text=True).strip()
    mib = int(sp.check_output(["nvidia-smi", "-i", "0", "--query-gpu=memory.total",
                               "--format=csv,noheader,nounits"], text=True).strip())
    print("GPU", gpu, mib, "MiB", "Python", sys.version)
    py = sys.executable
    models.downloads.hf_access = os.environ.pop("HF_TOKEN", "").strip()
    cache = models.DriveCache(args.drive)
    files = models.files_for(args.groups)
    meter = models.Meter(files, lambda fields: publish(dict(fields, cache=cache.snapshot())))

    def install():
        meter.update(step="安装 ComfyUI 与模型依赖")
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            run("apt-get", "update", "-qq")
            run("apt-get", "install", "-y", "-qq", "ffmpeg")
        comfy = provision()
        run(py, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", "requirements.txt",
            "-r", comfy / "requirements.txt", "gguf==0.19.0", "protobuf")
        if mib >= 37 * 1024:
            run(py, "-m", "pip", "install", "-q", "--disable-pip-version-check", "mediapipe==0.10.35")
        meter.update(step="核对 CUDA 和 ComfyUI 节点")
        run(py, "-c", "import torch, torchvision; assert torch.cuda.is_available(); print(torch.__version__, torch.cuda.get_device_name())")
        run(py, "-B", "tests/check_comfy.py")

    models.prepare(files, meter, cache, threading.Event(), install)
    meter.update(step="检查模型与启动服务")
    from h3 import diagnostics
    issues = diagnostics.problems()
    if issues:
        raise RuntimeError(" / ".join(issues))
    if models.downloads.hf_access:
        os.environ["HF_TOKEN"] = models.downloads.hf_access
    os.execv(py, [py, "-Bu", "colab_worker.py", args.address, args.expires, gpu, "--base", args.base,
                  "--vram", str(mib), "--profile", args.profile,
                  *(["--drive"] if args.drive else []), "--initial", *args.groups, "--hits", *sorted(cache.hits)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("address")
    parser.add_argument("expires")
    parser.add_argument("base")
    parser.add_argument("groups", nargs="*")
    parser.add_argument("--profile", default="legacy")
    parser.add_argument("--drive", action="store_true")
    args = parser.parse_args()
    destination = Path(args.base) / directory(args.address)
    destination.mkdir(exist_ok=True)

    def publish(fields):
        tmp = destination / "install.tmp"
        tmp.write_text(json.dumps(fields, ensure_ascii=False))
        tmp.replace(destination / "install.json")

    try:
        setup(args, publish)
    except Exception:
        publish(dict(step="模型服务未能启动", failed=True))
        raise
