"""Export ordered project assets, never a client-provided file or ffmpeg expression."""
import json
import drama_finish
import re
import subprocess
import zipfile

from h3.validation import require


def collect(engine, payload):
    require(isinstance(payload, dict), "导出数据无效")
    rows = payload.get("shots")
    require(isinstance(rows, list) and 0 < len(rows) <= 300, "请选择 1 至 300 个镜头")
    files = []
    with engine.lock:
        for index, row in enumerate(rows, 1):
            require(isinstance(row, dict), "分镜数据无效")
            media = {}
            for field, ext in [("picture", "png"), ("audio", "wav")]:
                key = row.get(field)
                if key:
                    require(isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key), "素材编号无效")
                    media[ext] = engine.assets / (key+"."+ext)
            for field, ext in [("imageJob", "png"), ("videoJob", "mp4")]:
                key = row.get(field)
                if key:
                    require(isinstance(key, str) and re.fullmatch("[0-9a-f]{32}", key), "任务编号无效")
                    job = engine.records.get(key, {})
                    require(job.get("state") == "done" and (job.get("mode") == "txt2img") == (ext == "png"),
                            f"镜头 {index} 的生成结果不可用")
                    if ext == "mp4" and job.get('duration') is not None:
                        start = row.get('trim', 0)
                        length = row.get('keep') or row.get('seconds', job['duration'])
                        require(type(start) in (int, float) and type(length) is int and
                                0 <= start and 1 <= length <= job['duration']-start,
                                f"镜头 {index} 的剪辑范围超过素材时长")
                    media[ext] = engine.jobs / key / ("image.png" if ext == "png" else "video.mp4")
            require(all(p.is_file() and not p.is_symlink() for p in media.values()), "缺少导出素材")
            files.append(media)
    return files


def export(engine, payload, root):
    files = collect(engine, payload)
    duration,cues = drama_finish.track(engine.assets, payload["shots"])
    atlas = drama_finish.asset(engine.assets, payload['innerAtlas'], 'png') if payload.get('innerAtlas') else None
    sub = drama_finish.srt(drama_finish.caption_track(payload["shots"], cues),root/"episode.srt")
    if payload.get("format") == "srt":
        return sub
    if payload.get("format") == "zip":
        target = root / "storyboard.zip"
        with zipfile.ZipFile(target, "w", allowZip64=True) as archive:
            archive.write(sub, "episode.srt")
            if atlas:
                archive.write(atlas, f"reactions/{atlas.name}")
            for n, (*_, clip) in enumerate(cues,1):
                if clip:
                    archive.write(clip, f"dialogue/{n:03d}.wav")
            archive.writestr("storyboard.json", json.dumps(payload, ensure_ascii=False, indent=2))
            for i, media in enumerate(files, 1):
                for ext, path in media.items():
                    archive.write(path, f"shots/{i:03d}.{ext}")
        return target
    require(payload.get("format") == "mp4" and all("mp4" in row for row in files), "请先生成所有选中镜头的视频")
    if payload.get('hd') or any(row.get('keep') for row in payload['shots']):
        try:
            return drama_finish.render(root,payload,files,duration,cues,atlas=atlas)
        except subprocess.SubprocessError as exc:
            raise ValueError('1080p 合成失败，请检查磁盘空间与源视频音轨') from exc
    w, h = (720, 1280) if payload.get("portrait") else (1280, 720)
    vf = f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24"
    ff = ["ffmpeg", "-nostdin", "-v", "error", "-n"]
    # Normalize heterogeneous sources one at a time to bound memory on long episodes.
    names = []
    try:
        for i, media in enumerate(files):
            name = f"{i:03d}.mp4"
            subprocess.run([*ff, "-protocol_whitelist", "file", "-i", str(media["mp4"].resolve()),
                            "-map", "0:v:0", "-map", "0:a:0", "-vf", vf, "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-preset", "veryfast", "-crf", "17", "-c:a", "aac", "-ar", "48000", "-ac", "2", name],
                           cwd=root, timeout=300, check=True)
            names.append("file " + name)
        (root / "clips.txt").write_text("\n".join(names)+"\n")
        subprocess.run([*ff, "-f", "concat", "-safe", "1", "-i", "clips.txt", "-c", "copy",
                        "-movflags", "+faststart", "episode.mp4"], cwd=root, timeout=300, check=True)
    except subprocess.SubprocessError as exc:
        raise ValueError("视频合并失败，请确认输入镜头含有音轨并检查临时磁盘空间") from exc
    return root / "episode.mp4"

def dub_shot(engine, payload, root):
    """Preview a cut with its adopted dialogue. Negative offsets carry in a previous line."""
    import wave
    from drama_tools import asset
    require(isinstance(payload, dict), '配音数据无效')
    keep, trim = payload.get('keep'), payload.get('trim', 0)
    clips = payload.get('clips')
    require(type(keep) is int and 1 <= keep <= 15 and type(trim) in (int, float)
            and 0 <= trim <= 15-keep, '请检查镜头剪辑范围')
    require(isinstance(clips, list) and 1 <= len(clips) <= 64, '请先采用本镜录音')
    rate = drama_finish.RATE
    total = keep * rate
    frames = bytearray(total * 4)
    slices = []
    for clip in clips:
        require(isinstance(clip, dict), '录音数据无效')
        at, length = clip.get('at'), clip.get('length')
        require(type(at) in (int, float) and type(length) in (int, float)
                and -120 < at < keep and .1 <= length <= 120 and at+length > 0,
                '对白不在本镜范围内')
        source = asset(engine.assets, clip.get('audio'), 'wav')
        slices.append((round(at*rate), round(length*rate), source))
    cursor = 0
    for start, span, source in sorted(slices):
        with wave.open(str(source), 'rb') as src:
            count = src.getnframes()
            require(src.getparams()[:3] == (2, 2, rate) and 0 < count <= 15*rate, '录音格式有误')
            require(count <= span+1, '录音超过台词时长，请调整时间轴')
            left, right = max(0, start), min(total, start+count)
            if right <= left:
                continue
            require(left >= cursor, '录音重叠，请调整入点')
            src.setpos(left-start)
            data = src.readframes(right-left)
            require(len(data) == (right-left)*4, '录音文件不完整')
            frames[left*4:right*4] = data
            cursor = right
    mix = root / 'dialogue.wav'
    with wave.open(str(mix), 'wb') as dst:
        dst.setparams((2, 2, rate, 0, 'NONE', 'not compressed'))
        dst.writeframes(frames)
    if not payload.get('videoJob'):
        return mix
    row = dict(videoJob=payload['videoJob'], keep=keep, trim=trim)
    video = collect(engine, dict(shots=[row]))[0]['mp4']
    target = root / 'dubbed.mp4'
    try:
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-n', '-protocol_whitelist', 'file',
                        '-ss', str(trim), '-i', str(video), '-i', str(mix), '-map', '0:v:0', '-map', '1:a:0',
                        '-t', str(keep), '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '16',
                        '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k', '-ar', '48000',
                        '-movflags', '+faststart', str(target)], check=True, timeout=180)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('配音合成失败，请检查视频和本机 FFmpeg') from exc
    return target
