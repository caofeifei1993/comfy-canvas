"""Single-line IndexTTS2 and Qwen3-TTS previews over the canvas's existing, private Colab connection."""
import base64
import contextlib
import io
import math
import subprocess
import tempfile
import uuid
import wave
from pathlib import Path

import colab_control
import colab_link
import drama_tools
import media
from h3.index_runtime import EMOTIONS
from h3.qwen3_runtime import SPEAKERS as QWEN_SPEAKERS
from h3.validation import require

MODULES = {
    'indextts2': ('h3/index_runtime.py', 'h3.index_runtime'),
    'qwen3tts': ('h3/qwen3_runtime.py', 'h3.qwen3_runtime'),
}


def request(data, assets):
    engine = data.get('engine', 'indextts2')
    require(isinstance(engine, str) and engine in MODULES, '未知配音引擎')
    text = data.get('text')
    emotion = data.get('emotion', '自然')
    intensity = data.get('intensity', .55)
    length = data.get('length')
    require(isinstance(text, str) and 0 < len(text.strip()) <= 150, '请输入 1–150 字台词，长句请拆分')
    require(emotion in ('自然', '自动', *EMOTIONS), '请选择有效的情绪')
    require(type(intensity) in (float, int) and 0 <= intensity <= 1, '情绪强度应在 0–100% 之间')
    require(type(length) in (float, int) and .1 <= length <= 120, '请检查对白时长')
    if engine == 'qwen3tts':
        speaker = data.get('speaker') or ''
        require(isinstance(speaker, str) and (not speaker or speaker in QWEN_SPEAKERS), '请选择有效的预设音色')
        instruct = data.get('instruct') or ''
        require(isinstance(instruct, str) and len(instruct) <= 300, '表演指令过长')
        reference = None
        if not speaker:
            ref = drama_tools.asset(assets, data.get('reference'), 'wav')
            require(2 <= float(media.probe(ref)['format']['duration']) <= 15, '请提供 2–15 秒的单人参考音')
            reference = ref.read_bytes()
        return reference, dict(engine='qwen3tts', speaker=speaker, text=text.strip(),
                               emotion=emotion, intensity=intensity, instruct=instruct.strip())
    ref = drama_tools.asset(assets, data.get('reference'), 'wav')
    require(2 <= float(media.probe(ref)['format']['duration']) <= 15, '请提供 2–15 秒的单人参考音')
    return ref.read_bytes(), dict(text=text.strip(), emotion=emotion, intensity=intensity)


def kernel_code(root, key, drive, engine='indextts2'):
    require(isinstance(engine, str) and engine in MODULES, '未知配音引擎')
    mod_file, mod_name = MODULES[engine]
    # Only internal, validated transport names enter the code. Dialogue travels as JSON.
    return f"""def _frame_voice():
    from pathlib import Path
    import base64, json, subprocess, sys, os, tempfile, shutil
    source = next(p for d in ('/content', '/') if (p:=Path(d)/{root!r}/{key+'.json'!r}).is_file())
    target = source.with_suffix('.bin')
    src = Path('/content/frame-model')
    with tempfile.TemporaryDirectory(dir='/content') as temp:
        job = Path(temp)/'line'
        request = json.loads(source.read_bytes())
        source.unlink()
        audio = request.pop('speakerAudio', None)
        if audio:
            job.with_suffix('.wav').write_bytes(base64.b64decode(audio,validate=True))
        job.with_suffix('.json').write_text(json.dumps(request))
        if not (src/{mod_file!r}).is_file():
            target.write_bytes(b'41')
            return
        result = subprocess.run([sys.executable,'-B','-m',{mod_name!r},'--job',str(job),*{['--drive'] if drive else []!r}],
                    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                    cwd=src, env=dict(os.environ, PYTHONPATH=str(src)), umask=0o077, timeout=2100)
        if result.returncode:
            target.write_text(str(result.returncode))
        else:
            shutil.copyfile(job.with_suffix('.out.wav'),target)
_frame_voice()
del _frame_voice"""


def transfer(session, link, reference, payload):
    from colab_cli.runtime import ColabRuntime
    info = link.check()
    drive = info.get('cache', {}).get('state', 'off') in ('ready', 'saving', 'partial')
    key = 'voice_' + uuid.uuid4().hex
    runtime = ColabRuntime(url=session.url, token=session.token, kernel_id=session.kernel_id,
                           session_id=session.session_id, history=None)
    complete = False
    try:
        body = dict(payload)
        if reference is not None:
            body['speakerAudio'] = base64.b64encode(reference).decode('ascii')
        link.write(key+'.json', body)
        result = runtime.kernel_client.execute(
                    kernel_code(link.root, key, drive, payload.get('engine', 'indextts2')),
                    allow_stdin=False, store_history=False, silent=True, timeout=2160)
        if result.get('status') != 'ok':
            return None, None
        complete = True
        raw = link.transfer(key+'.bin')
        return (0, raw) if raw.startswith(b'RIFF') else (int(raw), None)
    finally:
        with contextlib.suppress(Exception):
            runtime.stop(shutdown_kernel=False)
        for ext in (('.bin',) if complete else ('.json', '.bin')):
            with contextlib.suppress(Exception):
                link.client().rm(link.root+'/'+key+ext)


def preview(assets, raw, length):
    # Fit small overruns without clipping words. Never silently trim a generated line.
    with tempfile.TemporaryDirectory(dir=assets) as tmp:
        path = Path(tmp)/'take.wav'
        path.write_bytes(raw)
        duration = float(media.probe(path)['format']['duration'])
        if duration > length:
            # Limit long quiet gaps before speeding up the spoken portion.
            for step in ('pauses', 'tempo'):
                ratio = duration / max(.1, length - .035)
                if duration <= length or (step == 'tempo' and ratio > 1.15):
                    break
                effect = ('silenceremove=stop_periods=-1:stop_duration=0.17:stop_threshold=-48dB:'
                          'stop_silence=0.02:detection=peak' if step == 'pauses' else f'atempo={ratio:.6f}')
                fitted = Path(tmp)/(step+'.wav')
                subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', *media.INPUT_OPTIONS, '-i', str(path),
                                '-af', effect, str(fitted)], timeout=25, check=True)
                duration = float(media.probe(fitted)['format']['duration'])
                path = fitted
            raw = path.read_bytes()
        require(duration <= media.MAX_SECONDS, '配音超过 15 秒，请先拆句。原录音已保留')
        result = media.receive(io.BytesIO(raw), len(raw), 'audio', assets)
    with wave.open(str(assets/(result['id']+'.wav')), 'rb') as wav:
        result['duration'] = math.ceil(wav.getnframes()*100/wav.getframerate())/100
    return result


def record(engine, data):
    reference, payload = request(data, engine.assets)
    voice_engine = payload.get('engine', 'indextts2')
    label = 'Qwen3-TTS' if voice_engine == 'qwen3tts' else 'IndexTTS2'
    scheduler = engine.scheduler
    with scheduler.lock:
        scheduler.check_gpu_idle()
        require(not scheduler.closing and not scheduler.busy() and scheduler.transfers.status['state'] != 'running',
                '请等生成队列和下载完成后再配音')
        remote = scheduler.remote
        saved = colab_control.lease()
        require(remote and saved and saved['address'] == remote['address'],
                '请先在画布连接由本机管理的 Colab 实例')
        old = scheduler.gpu_operation
        scheduler.gpu_operation = dict(action=voice_engine, running=True, message=f'{label} 正在生成试听…')
    try:
        try:
            from colab_cli.common import state
            session = state.get_session(saved['name'])
            if not session or session.endpoint != saved['endpoint']:
                raise RuntimeError
            status, raw = transfer(session, colab_link.Transport(remote['address']), reference, payload)
        except (Exception, SystemExit):
            raise ValueError('未收到配音，请检查 Colab 连接和运行时。原录音已保留') from None
        require(status != 41, f'当前 Colab 服务版本过旧，请重新部署支持 {label} 的版本')
        require(status != 42, 'Colab 显存暂时不足，请在视频推理结束后重试')
        require(status == 0 and raw, f'{label} 运行失败，请检查模型安装、磁盘空间和音色设置')
        return preview(engine.assets, raw, data['length'])
    finally:
        with scheduler.lock:
            scheduler.gpu_operation = old
