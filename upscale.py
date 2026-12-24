"""Optional post-process for the canvas. Importing this module never imports torch."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys

import media

from h3.paths import MODELS as MODEL_DIR
from h3.catalog import SUPER as MODELS
from h3.diagnostics import upscale_missing

WEIGHTS = MODEL_DIR / "upscale_models"
PRESETS = {f"{kind}{scale}": (kind, scale) for kind in MODELS for scale in (2, 4)}


def available():
    names = []
    for key, (name, size, _) in MODELS.items():
        p = WEIGHTS / name
        if p.is_file() and p.stat().st_size == size:
            names.append(key)
    return names


def validate(preset):
    if not isinstance(preset, str) or preset not in PRESETS:
        raise ValueError("未知超分配置")
    kind, scale = PRESETS[preset]
    if upscale_missing():
        raise ValueError("请双击「安装环境.command」补齐超分依赖并重启画布")
    if kind not in available():
        raise ValueError("未找到完整超分权重 " + MODELS[kind][0])
    return kind, scale


def make_enhancer(kind, scale):
    # Called exclusively by the post-processing child after the user has requested SR.
    import numpy as np
    import torch
    from spandrel import ModelLoader
    from PIL import Image
    file, _, expected = MODELS[kind]
    with (WEIGHTS / file).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError("超分权重校验失败")
        stream.seek(0)
        state = torch.load(stream, map_location="cpu", weights_only=True)
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    model = ModelLoader().load_from_state_dict(state["params"]).eval().to(device=device)
    if model.scale != 4:
        raise ValueError("超分倍率与模型不符")
    print(f"Real-ESRGAN {file}, {device}, {scale}x", flush=True)

    @torch.inference_mode()
    def enhance(frame, width, height):
        source = np.frombuffer(frame, dtype=np.uint8).reshape(height, width, 3)
        # 36 pixels cover every convolution of both Compact networks. Discard the
        # overlapping borders before stitching so interior tiles have full context.
        result = Image.new("RGB", (width * 4, height * 4))
        for y in range(0, height, 256):
            for x in range(0, width, 448):
                x0, y0 = max(0, x-36), max(0, y-36)
                x1, y1 = min(x+448, width), min(y+256, height)
                tile = torch.from_numpy(source[y0:y1+36, x0:x1+36].copy())
                tensor = tile.permute(2, 0, 1).unsqueeze(0).float().div_(255).to(device)
                output = model(tensor)[0, :, (y-y0)*4:(y1-y0)*4, (x-x0)*4:(x1-x0)*4]
                pixels = output.clamp(0, 1).mul(255).round().byte().permute(1, 2, 0).contiguous().cpu().numpy()
                result.paste(Image.fromarray(pixels), (4*x, 4*y))
        if scale == 2:
            result = result.resize((width*2, height*2), Image.Resampling.LANCZOS)
        return result.tobytes()
    return enhance


def upscale_image(source, target, scale, enhance):
    from PIL import Image
    with Image.open(source, formats=["PNG"]) as image:
        w, h = image.size
        pixels = enhance(image.convert("RGB").tobytes(), w, h)
    Image.frombytes("RGB", (w * scale, h * scale), pixels).save(target, format="PNG")


def stream_video(source, target, scale, enhance):
    """Stream one frame at a time, mux the original AAC track, publish only after verification."""
    streams = media.probe(source)["streams"]
    video = next(v for v in streams if v["codec_type"] == "video")
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    width, height = video["width"], video["height"]
    out_size = (width * scale, height * scale)
    channels = width * height * 3
    common = ["ffmpeg", "-nostdin", "-v", "error", "-threads", "2"]
    read = [*common, "-i", str(source), "-map", "0:v:0", "-an", "-fps_mode", "passthrough",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    write = [*common, "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
             "-video_size", f"{out_size[0]}x{out_size[1]}", "-framerate", "24", "-i", "pipe:0",
             "-i", str(source), "-map", "0:v:0", "-map", "1:a:0?", "-c:a", "copy",
             "-c:v", "libx264", "-preset", "veryfast", "-threads", "4", "-crf", "17",
             "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(target)]
    progress = target.parent / "upscale.progress"
    count = 0
    with sp.Popen(read, stdout=sp.PIPE) as decoder, sp.Popen(write, stdin=sp.PIPE) as encoder:
        try:
            while frame := decoder.stdout.read(channels):
                if len(frame) != channels:
                    raise ValueError("原片解码不完整")
                pixels = enhance(frame, width, height)
                if len(pixels) != channels * scale**2:
                    raise ValueError("超分返回了错误的画面尺寸")
                encoder.stdin.write(pixels)
                count += 1
                if count == 1 or count % 4 == 0:
                    progress.write_text(str(count))
            encoder.stdin.close()
            if decoder.wait(timeout=60) or encoder.wait(timeout=120):
                raise ValueError("超分视频编码失败")
        finally:
            for process in (decoder, encoder):
                if process.poll() is None:
                    process.kill()
    output = media.probe(target)["streams"]
    picture = next(t for t in output if t["codec_type"] == "video")
    tracks = [t for t in output if t["codec_type"] == "audio"]
    duration = float(video["duration"])
    if (count != media.frame_count(source) or count != media.frame_count(target)
            or (picture["width"], picture["height"]) != out_size or len(tracks) != int(audio is not None)
            or abs(float(picture["duration"])-duration) >= 1/24
            or (audio and abs(float(tracks[0]["duration"])-float(audio["duration"])) >= 1/24)):
        raise ValueError("超分版帧数、尺寸或音画时长不一致，已保留原片")


def main(folder, preset):
    kind, scale = validate(preset)
    if shutil.disk_usage(folder).free < 2*1024**3:
        raise ValueError("可用空间不足 2 GiB")
    image = (folder / "original.png").is_file()
    suffix = "png" if image else "mp4"
    temp = folder / f"upscale.partial.{suffix}"
    try:
        enhance = make_enhancer(kind, scale)
        if image:
            upscale_image(folder/"original.png", temp, scale, enhance)
        else:
            stream_video(folder/"video.mp4", temp, scale, enhance)
        temp.replace(folder/f"upscaled.{suffix}")
    finally:
        temp.unlink(missing_ok=True)


if __name__ == "__main__":
    os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
    main(Path.cwd(), sys.argv[1])
