"""Cancellable video API worker. Secrets arrive on stdin, never via project files."""
import base64
from contextlib import contextmanager
import http.client
import io
import json
from pathlib import Path
import re
import secrets
import shutil
import subprocess as sp
import sys
import time
from urllib.parse import urlsplit

from PIL import Image, ImageOps

import image_api
import media
from h3.validation import digest, require
import video_models

LIMIT = 300 * 1024**2
INTERVAL = 5
PROGRESS = ("submit", "queued", "running", "download", "convert")


def cleanup(folder):
    for name in ("video.partial.mp4", "reference-muted.mp4", "video-api.source.mp4", "video-api.stage"):
        (folder / name).unlink(missing_ok=True)


def validate(job, assets):
    selected = job["videoApi"]
    provider = selected["provider"]
    sizes, durations = video_models.specs(provider, selected["model"])
    require(job["duration"] in durations and job["size"] in sizes, "请重新选择此模型支持的时长和尺寸")
    if provider == "videos":
        require(job["mode"] != "ref2va", "此接口支持文生视频和单张首帧，请切换镜头模式")
        require(len(job["refs"]) <= 1, "此接口只支持一张首帧图")
    elif job["mode"] == "fl2va":
        require(len(job["refs"]) <= 2, "视频 API 支持首帧或首尾帧，三张参考图请用全能参考")
    if provider == "minimax" and job.get("clip"):
        require(job["clipDuration"] <= 15, "MiniMax 的参考视频最长 15 秒")
    if provider == "ark":
        require(not job["clip"], "火山方舟的参考视频需要公网链接或素材 ID。画布不公开上传文件，请移除视频或选择本机模型")
        require(not job["audio"] or job["refs"], "此接口使用音频时需要同时提供参考图")
    # A queued upstream frame reserves its slot. Recheck total size after extraction.
    paths = [assets / (key + ".png") for key in job["refs"] if key is not None]
    for field, ext in (("clip", "mp4"), ("audio", "wav")):
        if job.get(field):
            paths.append(assets / (job[field] + "." + ext))
    require(sum(p.stat().st_size for p in paths) <= 45 * 1024**2, "参考素材合计超过 45 MiB，请先缩小或改用本机模型")
    require(shutil.which("ffmpeg") and shutil.which("ffprobe"), "视频 API 需要 FFmpeg 和 FFprobe 整理成片")
    require(shutil.disk_usage(assets).free >= 1024**3, "请为视频留出至少 1 GiB 空间")


def checked(path):
    require(path.is_file() and not path.is_symlink() and digest(path) == path.stem, "素材已变化，请重新选择")
    return path


def guide(assets, key, size):
    path = checked(assets / (key + ".png"))
    if not size:
        return path.read_bytes()
    with Image.open(path) as source:
        buf = io.BytesIO()
        ImageOps.fit(source.convert("RGB"), size, Image.Resampling.LANCZOS).save(buf, format="PNG")
        return buf.getvalue()


def multipart(job, image):
    boundary = secrets.token_hex(24)
    parts = []
    for name, value in (("model", job["model"]), ("prompt", job["prompt"]), ("size", job["size"]),
                        ("seconds", job["duration"])):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    if image:
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="input_reference"; '
                      'filename="frame.png"\r\nContent-Type: image/png\r\n\r\n').encode() + image + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), "multipart/form-data; boundary=" + boundary


def payload(job, assets, folder):
    provider = job["videoApi"]["provider"]
    w, h = map(int, job["size"].split("x"))
    reference = job["mode"] == "ref2va"
    images = [guide(assets, key, None if reference else (w, h)) for key in job["refs"]]
    if provider == "videos":
        return multipart(job, images[0] if images else None)
    text = job["prompt"]
    if reference:
        text = re.sub(r"<(Picture|Video|Audio) (\d+)>", lambda m:
                      {"Picture": "图片", "Audio": "音频", "Video": "视频"}[m[1]] + m[2], text)
    content = [dict(type="text", text=text)]

    def add(kind, role, mime, raw):
        field = kind + "_url"
        data = f"data:{mime};base64," + base64.b64encode(raw).decode()
        content.append({"type": field, "role": role, field: {"url": data}})

    for i, raw in enumerate(images):
        add("image", "reference_image" if reference else ("first_frame", "last_frame")[i], "image/png", raw)
    if job.get("clip"):
        source = checked(assets / (job["clip"] + ".mp4"))
        if not job["soundtrack"]:
            muted = folder / "reference-muted.mp4"
            sp.run(["ffmpeg", "-nostdin", "-v", "error", "-n", *media.INPUT_OPTIONS, "-i", str(source),
                    "-map", "0:v:0", "-c:v", "copy", "-an", "-map_metadata", "-1", str(muted)],
                   check=True, stderr=sp.DEVNULL, timeout=60)
            source = muted
        add("video", "reference_video", "video/mp4", source.read_bytes())
    if job.get("audio"):
        source = checked(assets / (job["audio"] + ".wav"))
        add("audio", "reference_audio", "audio/wav", source.read_bytes())
    ratio = "16:9" if w > h else "9:16" if w < h else "1:1"
    if provider == "minimax":
        resolution = "480P" if min(w, h) == 480 else "768P"
    else:
        resolution = {480: "480p", 640: "480p", 720: "720p", 960: "720p", 1080: "1080p", 1440: "1080p"}[min(w, h)]
    request = dict(model=job["model"], content=content, resolution=resolution, duration=job["duration"], ratio=ratio)
    body = json.dumps(request, ensure_ascii=False).encode()
    require(len(body) < 64 * 1024**2, "请求超过服务商大小上限，请缩小参考素材")
    return body, "application/json"


class ApiError(Exception):
    """Only fixed messages are allowed across the subprocess boundary."""


@contextmanager
def request(config, path, body=None, mime=None):
    url = urlsplit(image_api.base_url(config["url"]))
    client = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = client(url.hostname, url.port, timeout=120)
    headers = {"Authorization": "Bearer " + config["key"]}
    if mime:
        headers["Content-Type"] = mime
    try:
        conn.request("POST" if body else "GET", url.path + path, body, headers)
        res = conn.getresponse()
        if not 200 <= res.status < 300:
            reason = {400: "请检查模型、时长、画幅和参考素材", 401: "请检查 API Key", 403: "请检查模型权限",
                      404: "请检查 Base URL 与模型 ID", 429: "请核对额度和速率限制"}.get(res.status, "请核对服务商任务记录")
            raise ApiError(f"视频 API 返回 HTTP {res.status}，{reason}")
        yield res
    finally:
        conn.close()


def rpc(config, path, *args):
    with request(config, path, *args) as res:
        data = json.loads(image_api.read_limited(res, 2 * 1024**2))
        if not isinstance(data, dict):
            raise ApiError("视频 API 响应格式不匹配")
        if data.get("error") or data.get("base_resp", {}).get("status_code", 0):
            raise ApiError("视频 API 拒绝请求，请核对服务商任务记录、权限和参数")
        return data


def download(response, path):
    total = 0
    with path.open("xb") as f:
        while chunk := response.read(512 * 1024):
            total += len(chunk)
            if total > LIMIT:
                raise ApiError("视频文件超过 300 MiB，请到服务商处查看成片")
            f.write(chunk)
    if not total or (response.getheader("Content-Length") and int(response.getheader("Content-Length")) != total):
        raise ApiError("视频下载不完整，请到服务商处查看成片")


def convert(source, folder, job):
    info = media.probe(source)
    track = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    if not track or track["width"] * track["height"] > 16_000_000 or not 0 < float(info["format"]["duration"]) <= 60:
        raise ApiError("服务商未返回可用的短视频")
    w, h = job["size"].split("x")
    tmp = folder / "video.partial.mp4"
    vf = f"fps=24,scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    sp.run(["ffmpeg", "-nostdin", "-v", "error", "-n", "-threads", "2", *media.INPUT_OPTIONS, "-i", str(source),
            "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
            "-vf", vf, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-threads", "3", "-crf", "16",
            "-c:a", "aac", "-movflags", "+faststart", str(tmp)], check=True, stderr=sp.DEVNULL, timeout=360)
    media.frame_count(tmp)
    tmp.replace(folder / "video.mp4")


def generate(config, folder, job):
    provider = config["provider"]
    start, query = {"ark": ("/contents/generations/tasks", "/contents/generations/tasks/"),
                    "minimax": ("/video_generation", "/query/video_generation/"),
                    "videos": ("/videos", "/videos/")}[provider]

    def progress(stage):
        (folder / "video-api.stage").write_text(stage)

    progress("submit")
    assets = folder.parent.parent / "assets"
    validate(job, assets)
    task = rpc(config, start, *payload(job, assets, folder))
    key = task.get("task_id" if provider == "minimax" else "id")
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,180}", key) or config["key"] in key:
        raise ApiError("未收到有效的视频任务编号，请核对服务商记录")
    (folder / "video-api.id").write_text(key)
    deadline = time.monotonic() + 3600
    while time.monotonic() < deadline:
        response = rpc(config, query + key)
        result = response.get("task", response) if provider == "minimax" else response
        status = result.get("status")
        if status in ("succeeded", "completed"):
            break
        if status not in ("pending", "queued", "running", "in_progress", "processing"):
            raise ApiError("视频生成失败、过期或已取消，请在服务商处检查任务")
        progress("queued" if status in ("pending", "queued") else "running")
        time.sleep(INTERVAL)
    else:
        raise ApiError("视频 API 等待超过一小时，请核对服务商任务记录")
    progress("download")
    raw = folder / "video-api.source.mp4"
    if provider == "videos":
        with request(config, query + key + "/content") as res:
            download(res, raw)
    else:
        url = result["content"]["url" if provider == "minimax" else "video_url"]
        with image_api.public_media(url) as res:
            download(res, raw)
    progress("convert")
    convert(raw, folder, job)


if __name__ == "__main__":
    try:
        generate(json.load(sys.stdin), Path.cwd(), json.loads(Path("job.json").read_text()))
    except ApiError as exc:
        raise SystemExit(str(exc)) from None
    except Exception:
        raise SystemExit("视频 API 请求、下载或转码未完成。请先核对服务商任务，避免重复计费。") from None
