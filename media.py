"""Normalize local reference clips without sending source files to any service."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess as sp
import threading
from tempfile import TemporaryDirectory

MAX_SECONDS = 15
LIMITS = {"video": 250 * 1024**2, "audio": 50 * 1024**2}
INPUT_OPTIONS = ["-protocol_whitelist", "file", "-format_whitelist",
                 "mov,matroska,webm,mp3,flac,wav,aac,ogg,aiff,opus"]


def probe(path):
    try:
        output = sp.check_output(
            ["ffprobe", "-v", "error", *INPUT_OPTIONS, "-show_entries",
             "stream=codec_type,width,height,nb_frames,duration:format=duration",
             "-of", "json", str(path)], stderr=sp.DEVNULL, timeout=20)
        return json.loads(output)
    except (sp.SubprocessError, ValueError) as err:
        raise ValueError("无法读取媒体，请使用 MP4、MOV、WebM 视频或常用音频文件") from err


def has_audio(path):
    return any(s["codec_type"] == "audio" for s in probe(path)["streams"])


def transcode(source, target, kind):
    info = probe(source)
    track = next((s for s in info.get("streams", []) if s["codec_type"] == kind), None)
    if not track:
        raise ValueError("文件缺少视频画面" if kind == "video" else "没有可读取的音轨")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-n", "-threads", "2", *INPUT_OPTIONS,
           "-i", str(source), "-t", str(MAX_SECONDS), "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1"]
    if kind == "video":
        if track["width"] * track["height"] > 36_000_000:
            raise ValueError("参考视频的分辨率过高，请先缩小")
        # Keep the full frame, including portrait references, at roughly 480p or below.
        long_edge, short_edge = (864, 480) if track["width"] >= track["height"] else (480, 864)
        vf = (f"fps=24,scale=w='min({long_edge},iw)':h='min({short_edge},ih)':"
              "force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1")
        cmd += ["-map", "0:v:0", "-map", "0:a:0?", "-vf", vf, "-c:v", "libx264",
                "-threads", "3", "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                "-c:a", "aac", "-b:a", "160k"]
    else:
        cmd += ["-map", "0:a:0", "-vn", "-c:a", "pcm_s16le"]
    cmd += ["-ar", "32000", "-ac", "2", str(target)]
    try:
        sp.run(cmd, check=True, timeout=160, stderr=sp.DEVNULL)
    except sp.SubprocessError as err:
        raise ValueError("媒体转换失败，请改用 MP4 视频或 WAV 音频") from err
    output = probe(target)
    stream = next((s for s in output["streams"] if s["codec_type"] == kind), {})
    duration = float(stream.get("duration", output.get("format", {}).get("duration", 0)))
    if kind == "video" and int(stream.get("nb_frames", 0)) < 48:
        raise ValueError("参考视频至少需要 2 秒")
    if kind == "audio" and duration < 0.5:
        raise ValueError("参考音频至少需要半秒")
    return dict(duration=round(duration, 2), hasAudio=any(s["codec_type"] == "audio" for s in output["streams"]),
                trimmed=float(info.get("format", {}).get("duration", 0)) > MAX_SECONDS)


def receive(stream, size, kind, assets):
    if not 0 < size <= LIMITS[kind]:
        raise ValueError("视频上限 250 MB，音频上限 50 MB")
    if shutil.disk_usage(assets).free < size + 512*1024**2:
        raise ValueError("磁盘可用空间不足")
    suffix = ".mp4" if kind == "video" else ".wav"
    with TemporaryDirectory(dir=assets) as d:
        src, dest = Path(d)/"upload", Path(d)/("ref" + suffix)
        with src.open("wb") as out:
            while size:
                chunk = stream.read(min(size, 1024**2))
                if not chunk:
                    raise ValueError("媒体上传中断")
                out.write(chunk)
                size -= len(chunk)
        meta = transcode(src, dest, kind)
        with dest.open("rb") as file:
            key = hashlib.file_digest(file, "sha256").hexdigest()
        dest.replace(assets / (key + suffix))
        return dict(id=key, **meta)


# Only the server's completed local exports reach this decoder. Limit simultaneous
# slider previews and count decoded frames, including streams with B-frames.
_DECODERS = threading.BoundedSemaphore(2)


def frame_count(path):
    with _DECODERS:
        try:
            result = sp.check_output([
                "ffprobe", "-v", "error", *INPUT_OPTIONS, "-select_streams", "v:0",
                "-count_frames", "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0",
                str(path)], stderr=sp.DEVNULL, timeout=30)
            count = int(result.strip())
            if count < 1:
                raise ValueError
            return count
        except (ValueError, sp.SubprocessError, OSError) as err:
            raise ValueError("无法读取帧数，请检查上一幕的成片") from err


def decode_frame(path, index):
    """Extract exactly one display-order frame. Index zero is the first picture."""
    if type(index) is not int or not 0 <= index < 1000:
        raise ValueError("帧号无效")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-threads", "2", *INPUT_OPTIONS,
           "-i", str(path), "-map", "0:v:0", "-an", "-sn", "-dn",
           "-vf", f"select=eq(n\\,{index})", "-frames:v", "1", "-fps_mode", "passthrough",
           "-threads", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1"]
    with _DECODERS:
        try:
            data = sp.check_output(cmd, stderr=sp.DEVNULL, timeout=30)
        except (sp.SubprocessError, OSError) as err:
            raise ValueError("提取画面失败，请检查本机 FFmpeg 和视频文件") from err
    if not data:
        raise ValueError("成片中没有这一帧")
    return data

def align_start(video, image, entry, run):
    """Anchor the first visible frame after inference, even on reference-only models."""
    video, image = video.resolve(), image.resolve()
    track = next(s for s in probe(video)["streams"] if s["codec_type"] == "video")
    total = int(track.get("nb_frames") or frame_count(video))
    if not 0 <= entry < total:
        raise ValueError("续拍成片短于本镜剪辑入点")
    w, h = track["width"], track["height"]
    # The canvas normalizes every output to 24 fps. Start at full opacity,
    # then blend back over three frames without inserting time or shifting audio.
    vf = (f"[1:v]scale={w}:{h}:force_original_aspect_ratio=increase:force_divisible_by=2:flags=lanczos,"
          f"crop={w}:{h},setsar=1,format=yuva420p,fade=t=out:s=0:n=4:alpha=1,"
          f"setpts=PTS-STARTPTS+{entry}/24/TB[guide];"
          "[0:v][guide]overlay=eof_action=pass:repeatlast=0[out]")
    dest = video.with_name("aligned.partial.mp4")
    try:
        run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "3", *INPUT_OPTIONS,
             "-i", str(video), "-loop", "1", "-framerate", "24", "-t", "0.208333", "-i", str(image),
             "-filter_complex_threads", "2", "-filter_complex", vf, "-map", "[out]", "-map", "0:a:0?",
             "-c:v", "libx264", "-preset", "veryfast", "-threads", "4", "-crf", "14",
             "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(dest)])
        output = next(s for s in probe(dest)["streams"] if s["codec_type"] == "video")
        if (output["width"], output["height"], int(output.get("nb_frames") or frame_count(dest))) != (w, h, total):
            raise ValueError("续拍首帧对齐后尺寸或帧数异常，已保留原片")
        dest.replace(video)
    finally:
        dest.unlink(missing_ok=True)
