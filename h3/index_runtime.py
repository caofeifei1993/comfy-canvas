"""Colab-only IndexTTS2 environment. Keep its torch/transformers independent of ComfyUI."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile
import threading
import urllib.request

ROOT = Path('/content/frame-indextts2')
REV = 'd9e41aac89fd00b3d71497fddb287b7f24613712'
ARCHIVE_SHA = '38ad78b770c1f09dd2028347713f2137d818aca2658ac4be6fccc000af3ba4f3'
CODE = ROOT / REV
PYTHON = CODE / '.venv/bin/python'
WEIGHTS = Path('/content/frame-weights/models/tts/IndexTTS-2')
MANIFEST = Path(__file__).with_name("indextts2.json")


def install():
    if (CODE / ".ready").is_file() and PYTHON.is_file():
        return
    if not CODE.is_dir():
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            archive = Path(tmp) / "src.tgz"
            url = "https://codeload.github.com/index-tts/index-tts/tar.gz/" + REV
            with urllib.request.urlopen(url, timeout=90) as stream, archive.open("wb") as dst:
                shutil.copyfileobj(stream, dst)
            if hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVE_SHA:
                raise ValueError("IndexTTS2 源码版本校验失败")
            with tarfile.open(archive) as src:
                src.extractall(tmp, filter="data")
            (Path(tmp) / ("index-tts-" + REV)).rename(CODE)
    uv = [shutil.which("uv")] if shutil.which("uv") else []
    if not uv:
        sp.run([sys.executable, "-m", "pip", "install", "--target", str(ROOT/"tools"),
                "uv==0.9.18"], check=True, timeout=180)
        uv = [str(ROOT/"tools/bin/uv")]
    env = dict(os.environ, UV_HTTP_TIMEOUT="180", UV_CONCURRENT_DOWNLOADS="5",
               UV_CONCURRENT_BUILDS="2", UV_PROJECT_ENVIRONMENT=str(CODE/".venv"))
    env.pop("PYTHONPATH", None)
    env.pop("VIRTUAL_ENV", None)
    sp.run([*uv, "sync", "--frozen", "--no-dev", "--no-install-project", "--python", "3.11"],
           cwd=CODE, env=env, check=True, timeout=1150)
    sp.run([str(PYTHON), "-c", "from indextts.infer_v2 import IndexTTS2; print('IndexTTS2 imports OK')"],
           cwd=CODE, env=env, check=True, timeout=180)
    (CODE / ".ready").touch()


def prepare(drive=False):
    os.environ.update(FRAME_CUDA="1", FRAME_SHARED_DIR="/content/frame-weights",
                      FRAME_COMFY_DIR="/content/frame-model/.runtime/ComfyUI")
    from h3 import catalog, cloud_models as models
    ROOT.mkdir(exist_ok=True)
    with (ROOT / "prepare.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        files = json.loads(MANIFEST.read_text())
        catalog.FILES.update(files)
        names = sorted(files, key=lambda k: -files[k]['size'])
        cache = models.DriveCache(drive)
        meter = models.Meter(names)
        models.prepare(names, meter, cache, threading.Event(), install)
        if cache.root:
            missing = [n for n in names if n not in cache.hits and not cache.path(n).exists()]
            if missing:
                threading.Thread(target=cache.writer, daemon=True).start()
                cache.schedule(missing)
                cache.pending.join()
        print("IndexTTS2 ready", len(names), cache.snapshot()['state'], flush=True)


EMOTIONS = ('开心', '生气', '难过', '害怕', '厌恶', '低落', '惊讶', '平静')


def synthesize(job):
    from indextts.infer_v2 import IndexTTS2
    request = json.loads(job.with_suffix(".json").read_text())
    mood = request["emotion"]
    auto = mood == "自动"
    vector = None
    if mood in EMOTIONS:
        vector = [float(mood == key) for key in EMOTIONS]
    aux = WEIGHTS / "hf_cache"
    tts = IndexTTS2(
        cfg_path=str(WEIGHTS / "config.yaml"), model_dir=str(WEIGHTS),
        use_fp16=True, device="cuda:0", use_cuda_kernel=False, use_qwen_emo=auto,
        aux_paths=dict(w2v_bert=str(aux / "w2v-bert-2.0"),
                       semantic_codec=str(aux / "semantic_codec_model.safetensors"),
                       campplus=str(aux / "campplus_cn_common.bin"), bigvgan=str(aux / "bigvgan")))
    tts.infer(spk_audio_prompt=str(job.with_suffix(".wav")), text=request["text"],
              output_path=str(job.with_suffix(".out.wav")), use_emo_text=auto,
              emo_alpha=request["intensity"], emo_vector=vector, use_random=False)


def run(job, drive):
    prepare(drive)
    free = sp.check_output(["nvidia-smi", "--query-gpu=memory.free",
                            "--format=csv,noheader,nounits"], text=True)
    if int(free.splitlines()[0]) < 12000:
        raise SystemExit(42)
    env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
               TOKENIZERS_PARALLELISM="false", OMP_NUM_THREADS="3", PYTHONPATH=str(CODE))
    env.pop("HF_TOKEN", None)
    sp.run([str(PYTHON), "-B", str(Path(__file__).resolve()), "--infer", str(job)],
           check=True, cwd=CODE, env=env, timeout=300)


if __name__ == "__main__":
    if "--infer" in sys.argv:
        synthesize(Path(sys.argv[2]))
    elif "--job" in sys.argv:
        run(Path(sys.argv[2]), "--drive" in sys.argv)
    else:
        prepare("--drive" in sys.argv)
