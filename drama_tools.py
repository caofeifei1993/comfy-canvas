"""Local-only preparation. All input file names are project asset IDs."""
import functools
import io
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

import media
from engine import normalize_image, require


def asset(assets, key, ext):
    require(isinstance(key, str) and re.fullmatch('[0-9a-f]{64}', key), '无效的素材编号')
    path = assets / (key + '.' + ext)
    require(path.is_file() and not path.is_symlink(), '素材文件不可用')
    return path


def pack_references(assets, data):
    """Only the ordinary two-slot Klein payload crosses the Colab boundary."""
    if not isinstance(data, dict) or 'lineup' not in data:
        return data
    require(data.get('model') in ('klein4', 'klein9'), '多人定妆排位板需要 Klein')
    people, bg = data['lineup'], data.get('refs')
    require(isinstance(people, list) and 2 <= len(people) <= 8 and
            isinstance(bg, list) and len(bg) <= 1, '参考图数量有误')
    paths = [asset(assets, k, 'png') for k in people]
    require(len(set(paths)) == len(paths), '多人镜头请为不同角色指定不同定妆图')
    w = min(700, 1728 // len(paths))
    h = min(1100, int(w * 1.55))
    board = Image.new('RGB', (w * len(paths), h), '#b6b6ba')
    for i, path in enumerate(paths):
        with Image.open(path) as img:
            part = ImageOps.contain(img.convert('RGB'), (w-4, h), Image.Resampling.LANCZOS)
            board.paste(part, (i*w+(w-part.width)//2, (h-part.height)//2))
    output = io.BytesIO()
    board.save(output, 'PNG')
    ref = normalize_image(output.getvalue(), assets, preserve=True)['id']
    plan = {k: v for k, v in data.items() if k != 'lineup'}
    plan['refs'] = [ref, *bg]
    return plan


@functools.lru_cache(maxsize=1)
def mac_voices():
    if not Path('/usr/bin/say').is_file():
        return {}
    try:
        listing = subprocess.check_output(['/usr/bin/say', '-v', '?'], timeout=8, text=True)
    except (OSError, subprocess.SubprocessError):
        return {}
    voices = {}
    for line in listing.splitlines():
        m = re.match(r'^(.+?)\s+(zh_CN|zh_TW)\s+#', line)
        if m:
            key = m[1].split(' (')[0]
            if m[2] == 'zh_CN' or key not in voices:
                voices[key] = m[1]
    return voices


def record(assets, data):
    """Only called for an explicit 'Mac 内置配音' action. Imports never synthesize."""
    require(isinstance(data, dict), '无效的配音参数')
    name, rate, text = (data.get(k) for k in ('voice', 'rate', 'text'))
    require(isinstance(name, str) and name in mac_voices(), '请在本机选择可用音色或上传录音')
    require(isinstance(text, str) and 0 < len(text.strip()) <= 160 and '[[' not in text, '请输入 1–160 字纯文本')
    # Leading ellipses are pauses in a script. Some Mac voices read them as “句号”.
    text = text.strip().lstrip('….。 ').strip()
    require(text, '请填写朗读内容')
    require(type(rate) is int and 100 <= rate <= 320, '语速范围为 100–320')
    require(shutil.which('ffmpeg'), '缺少 ffmpeg')
    with tempfile.TemporaryDirectory() as d:
        clip = Path(d)/'voice.aiff'
        try:
            subprocess.run(['/usr/bin/say', '-v', mac_voices()[name], '-r', str(rate), '-o', str(clip)],
                           input=text, text=True, check=True, timeout=40, stderr=subprocess.PIPE)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError('Mac 内置配音失败，请核对语音包') from exc
        require(float(media.probe(clip)['format']['duration']) <= 15, '录音超过 15 秒，请拆句，未截断原音')
        with clip.open('rb') as f:
            return media.receive(f, clip.stat().st_size, 'audio', assets)
