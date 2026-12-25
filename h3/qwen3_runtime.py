"""Colab-only Qwen3-TTS environment. Keep its torch/transformers independent of ComfyUI."""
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

ROOT = Path('/content/frame-qwen3tts')
REV = '022e286b98fbec7e1e916cb940cdf532cd9f488e'
ARCHIVE_SHA = 'c7129dc1399dac840ccd99ef62ebef82849378b9a5486f553b1264e59e1012e1'
CODE = ROOT / REV
PYTHON = CODE / '.venv/bin/python'
WEIGHTS = Path('/content/frame-weights/models/tts')
MANIFEST = Path(__file__).with_name('qwen3tts.json')

MODES = {
    'custom': 'tts/Qwen3-TTS-1.7B-CustomVoice/',
    'base': 'tts/Qwen3-TTS-1.7B-Base/',
    'all': 'tts/Qwen3-TTS-1.7B-',
}
SPEAKERS = ('vivian', 'serena', 'uncle_fu', 'dylan', 'eric', 'ryan', 'aiden', 'ono_anna', 'sohee')
EMOTIONS = ('开心', '生气', '难过', '害怕', '厌恶', '低落', '惊讶', '平静')
EMOTION_HINTS = {
    '开心': '带着明快的笑意，语气轻快活泼',
    '生气': '压不住火气，声音沉重有力、带明显怒意',
    '难过': '声音低落沙哑、带轻微哽咽与失落感',
    '害怕': '声音紧绷发颤、呼吸急促、紧张不安',
    '厌恶': '语气冷淡嫌弃、带轻蔑和不耐烦',
    '低落': '语调疲惫低沉、绵软无力、叹息感重',
    '惊讶': '语气猛然上扬、带着诧异和不敢置信',
    '平静': '语气温和平稳、咬字克制清晰',
}


def build_instruct(emotion, intensity, instruct=''):
    """Translate structured canvas controls into a Qwen3-TTS acting instruction."""
    parts = []
    hint = EMOTION_HINTS.get(emotion, '')
    if hint:
        if intensity >= 0.75:
            parts.append('情绪浓烈地，' + hint)
        elif intensity <= 0.35:
            parts.append('略带一丝地，' + hint)
        else:
            parts.append(hint)
    extra = (instruct or '').strip()
    if extra:
        parts.append(extra)
    return '；'.join(parts)


def detect_language(text):
    return 'Chinese' if any('\u4e00' <= ch <= '\u9fff' for ch in text) else 'Auto'


def install():
    if (CODE / '.ready').is_file() and PYTHON.is_file():
        return
    if not CODE.is_dir():
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            archive = Path(tmp) / 'src.tgz'
            url = 'https://codeload.github.com/QwenLM/Qwen3-TTS/tar.gz/' + REV
            with urllib.request.urlopen(url, timeout=90) as stream, archive.open('wb') as dst:
                shutil.copyfileobj(stream, dst)
            if hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVE_SHA:
                raise ValueError('Qwen3-TTS 源码版本校验失败')
            with tarfile.open(archive) as src:
                src.extractall(tmp, filter='data')
            (Path(tmp) / ('Qwen3-TTS-' + REV)).rename(CODE)
    uv = [shutil.which('uv')] if shutil.which('uv') else []
    if not uv:
        sp.run([sys.executable, '-m', 'pip', 'install', '--target', str(ROOT / 'tools'),
                'uv==0.9.18'], check=True, timeout=180)
        uv = [str(ROOT / 'tools/bin/uv')]
    env = dict(os.environ, UV_HTTP_TIMEOUT='180', UV_CONCURRENT_DOWNLOADS='5',
               UV_CONCURRENT_BUILDS='2')
    env.pop('PYTHONPATH', None)
    env.pop('VIRTUAL_ENV', None)
    if not PYTHON.is_file():
        sp.run([*uv, 'venv', '--python', '3.11', str(CODE / '.venv')],
               cwd=CODE, env=env, check=True, timeout=180)
    sp.run(
        [*uv, 'pip', 'install', '--python', str(PYTHON), '--torch-backend=auto',
         'torch', 'torchaudio', 'transformers==4.57.3', 'accelerate==1.12.0',
         'librosa', 'soundfile', 'sox', 'onnxruntime', 'einops', 'huggingface_hub'],
        cwd=CODE, env=env, check=True, timeout=1150)
    sp.run([str(PYTHON), '-c', "from qwen_tts import Qwen3TTSModel; print('Qwen3-TTS imports OK')"],
           cwd=CODE, env=env, check=True, timeout=180)
    (CODE / '.ready').touch()


def prepare(mode='custom', drive=False):
    if mode not in MODES:
        raise ValueError('未知 Qwen3-TTS 模型模式')
    os.environ.update(FRAME_CUDA='1', FRAME_SHARED_DIR='/content/frame-weights',
                      FRAME_COMFY_DIR='/content/frame-model/.runtime/ComfyUI')
    from h3 import catalog, cloud_models as models
    ROOT.mkdir(exist_ok=True)
    with (ROOT / 'prepare.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        files = json.loads(MANIFEST.read_text())
        catalog.FILES.update(files)
        prefix = MODES[mode]
        names = sorted((k for k in files if k.startswith(prefix)), key=lambda k: -files[k]['size'])
        cache = models.DriveCache(drive)
        meter = models.Meter(names)
        models.prepare(names, meter, cache, threading.Event(), install)
        if cache.root:
            missing = [n for n in names if n not in cache.hits and not cache.path(n).exists()]
            if missing:
                threading.Thread(target=cache.writer, daemon=True).start()
                cache.schedule(missing)
                cache.pending.join()
        print('Qwen3-TTS ready', mode, len(names), cache.snapshot()['state'], flush=True)


def synthesize(job):
    import soundfile as sf
    import torch
    from qwen_tts import Qwen3TTSModel

    request = json.loads(job.with_suffix('.json').read_text())
    speaker = request.get('speaker') or ''
    text = request['text']
    language = detect_language(text)
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    try:
        if speaker:
            if speaker not in SPEAKERS:
                raise ValueError('未知预设音色')
            model = Qwen3TTSModel.from_pretrained(
                str(WEIGHTS / 'Qwen3-TTS-1.7B-CustomVoice'),
                device_map='cuda:0', dtype=dtype, attn_implementation='sdpa')
            style = build_instruct(request.get('emotion', '自然'), request.get('intensity', 0.55),
                                   request.get('instruct', ''))
            wavs, sr = model.generate_custom_voice(
                text=text, language=language, speaker=speaker,
                instruct=style or None, non_streaming_mode=True)
        else:
            ref = job.with_suffix('.wav')
            if not ref.is_file():
                raise ValueError('缺少音色克隆参考音频')
            model = Qwen3TTSModel.from_pretrained(
                str(WEIGHTS / 'Qwen3-TTS-1.7B-Base'),
                device_map='cuda:0', dtype=dtype, attn_implementation='sdpa')
            wavs, sr = model.generate_voice_clone(
                text=text, language=language, ref_audio=str(ref), ref_text=None,
                x_vector_only_mode=True, non_streaming_mode=True)
    except torch.cuda.OutOfMemoryError:
        raise SystemExit(42) from None
    sf.write(str(job.with_suffix('.out.wav')), wavs[0], sr)


def run(job, drive):
    request = json.loads(job.with_suffix('.json').read_text())
    mode = 'custom' if request.get('speaker') else 'base'
    prepare(mode, drive)
    free = sp.check_output(['nvidia-smi', '--query-gpu=memory.free',
                            '--format=csv,noheader,nounits'], text=True)
    if int(free.splitlines()[0]) < 8000:
        raise SystemExit(42)
    env = dict(os.environ, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
               TOKENIZERS_PARALLELISM='false', OMP_NUM_THREADS='3', PYTHONPATH=str(CODE))
    env.pop('HF_TOKEN', None)
    result = sp.run([str(PYTHON), '-B', str(Path(__file__).resolve()), '--infer', str(job)],
                    cwd=CODE, env=env, timeout=300)
    if result.returncode:
        raise SystemExit(result.returncode)


if __name__ == '__main__':
    if '--infer' in sys.argv:
        synthesize(Path(sys.argv[2]))
    elif '--job' in sys.argv:
        run(Path(sys.argv[2]), '--drive' in sys.argv)
    else:
        mode = sys.argv[sys.argv.index('--mode') + 1] if '--mode' in sys.argv else 'custom'
        prepare(mode, '--drive' in sys.argv)
