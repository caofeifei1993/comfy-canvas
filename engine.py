"""Bridge between a canvas shot and the existing four-stage MiniMax H3 runner."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import threading
import time
import uuid

from h3 import catalog, diagnostics, video as video_sizes
from h3.downloads import Transfers
import colab_link
import image_api
import image_generation
import video_api
import video_models
import media
import ref2va
from h3 import suites
import resume as recovery
import upscale
from PIL import Image, ImageOps, UnidentifiedImageError

ROOT = Path(__file__).resolve().parent
FL2VA = ROOT / "fl2va.py"
METHODS = ("turbo8", "pika6", "turbo4")
EFFECTS = ("paint", "cel", "anime", "camera", "grade")
STAGES = ("encode", "sample", "audio", "decode")
ACTIVE = ("queued", "running", "stopping")
ASSET_PATTERN = r"[0-9a-f]{64}"
JOB_PATTERN = r"[0-9a-f]{32}"


def write_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def require(ok, error):
    if not ok:
        raise ValueError(error)


def normalize_image(data, assets, preserve=False):
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as source:
            require(source.width * source.height <= 45_000_000, "图片超过 4500 万像素，请先缩小")
            image = ImageOps.exif_transpose(source)
            cropped = image.width * 480 != image.height * 864
            if preserve:
                image.thumbnail((1728,1728), Image.Resampling.LANCZOS)
                frame = image.convert("RGBA")
            else:
                frame = ImageOps.fit(image.convert("RGBA"), (864, 480), Image.Resampling.LANCZOS)
            background = Image.new("RGB", frame.size, (20, 20, 20))
            background.paste(frame, mask=frame.getchannel("A"))
            output = io.BytesIO()
            background.save(output, format="PNG")
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError, SyntaxError) as exc:
        raise ValueError("图片无法读取，请用 PNG、JPG 或 WebP") from exc
    png = output.getvalue()
    key = hashlib.sha256(png).hexdigest()
    target = assets / (key + ".png")
    if not target.exists():
        temp = assets / (uuid.uuid4().hex + ".tmp")
        temp.write_bytes(png)
        temp.replace(target)
    return {"id": key, "cropped": cropped}


def make_job(params, assets, *, pending_frame=False):
    require(isinstance(params, dict), "请求格式错误")
    prompt = params.get("prompt")
    require(isinstance(prompt, str) and 0 < len(prompt.strip()) <= 6000, "请填写 1 到 6000 字提示词")
    mode = params.get("mode", "fl2va")
    require(mode in ("t2va", "fl2va", "ref2va"), "生成模式无效")
    size = params.get("size", video_sizes.DEFAULT)
    require(params.get("provider", "local") in ("local", "api"), "未知的视频服务")
    api = params.get("provider") == "api"
    require(api == (params.get("videoApi") is not None), "视频模型信息不完整，请重新选择")
    if not api:
        video_sizes.dimensions(size)
    ref_mode = mode == "ref2va"
    refs = params.get("refs", [])
    clip, audio = params.get("clip"), params.get("audio")
    soundtrack = params.get("soundtrack", False)
    require(isinstance(refs, list) and len(refs) <= 3, "最多 3 张参考图")
    require(ref_mode or not (clip or audio or soundtrack), "请先切换到 Ref2VA")
    if pending_frame:
        tail = params.get("tail")
        require(isinstance(tail, dict) and mode != "t2va" and len(refs) < 3
                and (not refs or tail.get("canvas") is True or (mode == "fl2va" and len(refs) == 1)),
                "续拍需要预留一张首帧图，多图工作台镜头仅可额外指定一张尾帧图")
    start = params.get("startFrame")
    if start is not None:
        require(not pending_frame and mode != "t2va" and refs and start == refs[-1 if ref_mode else 0],
                "续拍首帧必须来自当前镜头的图片输入")
    if mode == "t2va":
        require(not refs, "文生视频只接受提示词，请移除参考图")
    else:
        require(refs or clip or audio or pending_frame, "请至少添加一种参考素材")
    require(type(soundtrack) is bool and (not soundtrack or (clip and not audio)), "只能选用一条音轨")
    for key, suffix in [(clip, ".mp4"), (audio, ".wav")]:
        if key is not None:
            require(isinstance(key, str) and re.fullmatch(ASSET_PATTERN, key)
                    and (assets / (key+suffix)).is_file(), "参考视频或音频不存在，请重新上传")
    if clip:
        info = media.probe(assets / (clip+".mp4"))
        has_audio = any(s["codec_type"]=="audio" for s in info["streams"])
        require(not soundtrack or has_audio, "参考视频没有音轨")
        video_track = next((s for s in info["streams"] if s["codec_type"]=="video"), {})
        require(int(video_track.get("nb_frames",0))>=48,"参考视频少于两秒")
    for key in refs:
        require(isinstance(key, str) and re.fullmatch(ASSET_PATTERN, key)
                and (assets / f"{key}.png").is_file(), "参考图不存在，请重新上传")
    model = params.get("videoModel", "h3")
    if model == "infinitetalk":
        require(not api, "InfiniteTalk 仅支持 Colab")
        method = "talk6"
    elif model in suites.VIDEO:
        require(not api, "Colab 专用模型不可用于外部 API")
        if model in suites.OMNI:
            require(refs or clip or pending_frame, "FastH3 Omni 需要至少一张图或一段视频")
        method = params.get("method", "omni8" if model in suites.OMNI else "ltx8")
    else:
        method = params.get("method", "pika6" if ref_mode else "turbo8")
        require(not ref_mode or method == "pika6", "Ref2VA 使用专用 Pika 6 步加速")
        require(method in METHODS, "不支持的采样配置")
    duration = params.get("duration", 5)
    seed = params.get("seed")
    if seed is None and not api:
        seed = secrets.randbits(32)
    effects = params.get("effects", [])
    # Native LTX uses 24*n+1 frames, including for short reaction shots.
    minimum = 2 if model in ("ltx25-40", "ltx25-80") else 5
    require(type(duration) is int and (api or minimum <= duration <= 15), "请选择有效的视频时长")
    if api:
        require(seed is None and not effects, "视频 API 不使用本机种子和效果")
    else:
        require(type(seed) is int and 0 <= seed < 2**32, "种子需为 0 到 4294967295 的整数")
    # Reserve one image for validation only. No placeholder gets saved or sent to the worker.
    inputs = [*refs, None] if pending_frame else refs
    catalog.video_route(dict(params, refs=inputs))
    if (start or (pending_frame and tail.get("canvas"))) and ref_mode and model not in (*suites.CONTROL, "infinitetalk"):
        guide = f"从 <Picture {len(inputs)}> 的画面开始，延续构图、位置和动作。"
        if not prompt.startswith(guide) and len(guide + prompt) <= 6000:
            prompt = guide + prompt
    require(isinstance(effects, list) and all(v in EFFECTS for v in effects)
            and len(set(effects)) == len(effects)
            and not {"paint", "cel"}.issubset(effects), "效果组合无效")
    job = dict(id=uuid.uuid4().hex, created=time.time(), state="queued", prompt=prompt.strip(),
                mode=mode, size=size, clip=clip, audio=audio, soundtrack=soundtrack,
                method=method, refs=refs, duration=duration, effects=effects, seed=seed)
    if start is not None:
        job["startFrame"] = start
    if params.get("videoModel", "h3") != "h3":
        job["videoModel"] = params["videoModel"]
    if "shotId" in params:
        shot_id = params["shotId"]
        require(isinstance(shot_id, str) and 0 < len(shot_id) <= 128, "镜头编号无效")
        job["shotId"] = shot_id
    preset = params.get("upscale", "off")
    if preset != "off":
        upscale.validate(preset)
        job["upscale"] = preset
    if clip:
        job.update(clipDuration=round(int(video_track["nb_frames"])/24,2),clipHasAudio=has_audio)
    if api:
        selected = params["videoApi"]
        require(isinstance(selected, dict) and selected.get("provider") in video_models.SERVICES
                and isinstance(selected.get("model"), str), "请选择有效的视频 API 模型")
        job.update(provider="api", model=selected["model"], videoApi=selected)
        job.pop("method")
        video_api.validate(dict(job, refs=inputs), assets)
    elif model == "infinitetalk":
        info = media.probe(assets / (audio + ".wav"))
        require(0.5 <= float(info["format"]["duration"]) <= duration + 0.01, "对白录音超过镜头长度，请延长镜头或剪短录音")
    elif ref_mode and model not in suites.CONTROL:
        ref2va.reference_prompt(dict(job, refs=inputs))
    return job


def fit_guide(pic, work, output):
    # Fit before adding H3 alignment margins. Mirroring the edges preserves
    # the entire intended framing once the decoder trims the extra pixels.
    frame = ImageOps.fit(pic, output, Image.Resampling.LANCZOS)
    if work == output:
        return frame
    vertical = work[0] != output[0]
    if vertical:
        frame = frame.transpose(Image.Transpose.TRANSPOSE)
    w, h = frame.size
    pad = (max(work[0] - output[0], work[1] - output[1])) // 2
    padded = ImageOps.expand(frame, (0, pad))
    padded.paste(ImageOps.flip(frame.crop((0, 0, w, pad))), (0, 0))
    padded.paste(ImageOps.flip(frame.crop((0, h-pad, w, h))), (0, h+pad))
    return padded.transpose(Image.Transpose.TRANSPOSE) if vertical else padded


def prepare(folder, job, assets):
    size = job.get("size", video_sizes.DEFAULT)
    work, output = video_sizes.dimensions(size)
    if job.get("mode") == "ref2va":
        plan = {key: job[key] for key in ("id","mode","method","refs","clip","audio","soundtrack",
                                          "prompt","seed","effects","duration")}
        if size != video_sizes.DEFAULT:
            plan["size"] = size
        if "videoModel" in job:
            plan["videoModel"] = job["videoModel"]
        for _, _, key, ext in ref2va.sources(plan):
            filename = key+"."+ext
            shutil.copyfile(assets / filename, folder / filename)
        write_json(folder / "镜头表.json", plan)
        return [sys.executable,"-B",str(ROOT/"ref2va.py")], [str(folder)]
    n = job["duration"] * 24
    frames = {0: [], 1: [0], 2: [0, n-1], 3: [0, n//2, n-1]}[len(job["refs"])]
    guides = []
    for i, (key, frame) in enumerate(zip(job["refs"], frames)):
        name = f"guide_{i}.png"
        src = assets / f"{key}.png"
        require(hashlib.sha256(src.read_bytes()).hexdigest()==key, "参考图已变化")
        with Image.open(src) as pic:
            if pic.size == work == output:
                shutil.copyfile(src,folder/name)
            else:
                fit_guide(pic, work, output).save(folder/name)
        guides.append(dict(frame=frame, show=frame, png=name,
                           sha256=hashlib.sha256((folder/name).read_bytes()).hexdigest()))
    shot = dict(id="S01", version="v01", frames=n, crop=[0, 0, *work], guides=guides,
                prompt=job["prompt"], seed=job["seed"])
    if job.get("mode") == "t2va":
        shot["mode"] = "t2va"
    plan = dict(project_id="Canvas_" + job["id"], method=job["method"], loras=job["effects"],
                fps=24, target_frames=n, work_size=list(work), preview_size=list(output),
                audio="", shots=[shot])
    if "videoModel" in job:
        plan["videoModel"] = job["videoModel"]
    path = folder / "镜头表.json"
    write_json(path, plan)
    return [sys.executable, "-B", str(FL2VA)], [str(path), "S01", str(folder / "H3"),
                                                "--method", job["method"]]


def mux(folder, seconds, run):
    original = folder / "H3/原片"
    video = original / "base_v001.mp4"
    probe = ["ffprobe", "-v", "error", "-show_streams", "-of", "json"]
    streams = json.loads(sp.check_output([*probe, str(video)]))["streams"]
    stream = next(s for s in streams if s["codec_type"] == "video")
    codec = ["-c:v", "copy"] if stream["codec_name"] == "h264" and stream["pix_fmt"] == "yuv420p" else [
        "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p"]
    dest = folder / "video.mp4"
    run(["ffmpeg", "-nostdin", "-v", "error", "-n", "-i", str(video), "-i",
         str(original / "sound.flac"), "-map", "0:v:0", "-map", "1:a:0", *codec,
         "-af", "apad", "-c:a", "aac", "-b:a", "192k", "-t", str(seconds),
         "-movflags", "+faststart", str(dest)])
    result = json.loads(sp.check_output([*probe, str(dest)]))["streams"]
    require({s["codec_type"] for s in result} == {"video", "audio"} and
            all(abs(float(s["duration"]) - seconds) < 1/24 for s in result),
            "合成结果的音画时长不符，原片已保留")


def preflight(data, job=None, *, queued=False):
    issues = diagnostics.problems()
    require(not issues, "请打开「环境与模型」 " + "，".join(issues[:2]))
    require(diagnostics.free_gib(data) > 9, "可用空间不足 9 GiB，请释放磁盘空间")
    if not queued:
        require(not diagnostics.occupied(), "本机 8197 端口已有服务在运行，请等它结束再生成")
    if job:
        catalog.check_files(catalog.video_route(job), job["effects"])
    else:
        require(any(all(map(catalog.installed, catalog.GROUPS[key]))
                    for key in catalog.VIDEO_ROUTES), "请在「环境与模型」下载所需模型")


class Cancelled(Exception):
    pass


class PendingJobs(queue.Queue):
    """Keep order and dispatch in the same FIFO. Cancelled entries never get a position."""

    def waiting(self):
        with self.mutex:
            return [(engine, job) for engine, job in self.queue if job["state"] == "queued"]

    def move(self, engine, job, action):
        require(action in ("first", "up", "down"), "无效的排序操作")
        with self.mutex:
            slots = [i for i, (_, j) in enumerate(self.queue) if j["state"] == "queued"]
            index = next((i for i, slot in enumerate(slots)
                          if self.queue[slot][0] is engine and self.queue[slot][1] is job), None)
            require(index is not None, "该任务已离开等待队列")
            target = {"first": 0, "up": index - 1, "down": index + 1}[action]
            require(0 <= target < len(slots), "任务位置已变化，请刷新后重试")
            item = self.queue[slots[index]]
            ordered = [self.queue[i][1] for i in slots]
            ordered.insert(target, ordered.pop(index))
            positions = {j["id"]: k for k, j in enumerate(ordered)}
            require(all(positions.get(j.get("tailJob"), -1) < k for k, j in enumerate(ordered)),
                    "连续镜头必须排在来源镜头之后")
            del self.queue[slots[index]]
            self.queue.insert(slots[target], item)


class Scheduler:
    """All projects share one worker, one download manager and one device."""

    def __init__(self, *, start=True):
        self.lock = threading.RLock()
        self.engines = set()
        self.pending = PendingJobs()
        self.transmitting = {}
        self.ready = threading.Condition(self.lock)
        self.paused = False
        self.transfers = Transfers()
        self.remote = None
        self.last_address = ""
        self.gpu_operation = None
        self.drive_prompt = None
        self.image_credentials = image_api.Credentials()
        self.video_profiles = video_models.Profiles()
        self.closing = False
        if start:
            threading.Thread(target=self.worker, daemon=True, name="H3").start()

    def busy(self):
        with self.lock:
            return any(engine.busy() for engine in self.engines)

    def check_gpu_idle(self):
        require(not (self.gpu_operation or {}).get("running"), "请等待 GPU 操作完成")

    def enqueue(self, engine, job):
        with self.ready:
            self.pending.put((engine, job))
            self.ready.notify()

    def pause(self, paused):
        with self.ready:
            self.paused = paused
            self.ready.notify()

    def can_claim(self):
        if self.paused or self.pending.empty():
            return False
        if not self.transmitting:
            return True
        # The Colab VM serializes inference. Overlap only independent transfers
        # from the same studio batch, never dispatch a dependent shot early.
        with self.pending.mutex:
            engine, job = self.pending.queue[0]
        first = next(iter(self.transmitting.values()))
        return (len(self.transmitting) < 3 and job.get("studioBatch") == first
                and job.get("tailJob") not in self.transmitting)

    def take(self):
        # Pause, reorder, cancel and claiming the next job share one lock.
        with self.ready:
            while True:
                self.ready.wait_for(self.can_claim)
                engine, job = self.pending.get_nowait()
                if job["state"] == "queued":
                    engine.change(job, state="running", stage="prepare", started=time.time())
                    return engine, job
                self.pending.task_done()

    def dispatch(self, engine, job):
        try:
            engine.process_job(job)
        finally:
            with self.ready:
                self.transmitting.pop(job["id"], None)
                self.pending.task_done()
                self.ready.notify_all()

    def worker(self):
        while True:
            engine, job = self.take()
            if job.get("studioBatch"):
                with self.ready:
                    self.transmitting[job["id"]] = job["studioBatch"]
                threading.Thread(target=self.dispatch, args=(engine, job), daemon=True).start()
            else:
                self.dispatch(engine, job)
            del engine, job


class Engine:
    """A project's media, jobs and execution context never follow the active browser tab."""

    def __init__(self, data, scheduler=None):
        self.data = data
        self.assets = data / "assets"
        self.jobs = data / "jobs"
        for path in [self.assets, self.jobs]:
            path.mkdir(parents=True, exist_ok=True)
        self.scheduler = scheduler or Scheduler()
        self.lock = self.scheduler.lock
        self.transfers = self.scheduler.transfers
        self.records = {}
        self.image_requests = {}
        self.video_requests = {}
        self.resuming = set()
        for path in self.jobs.glob("*/job.json"):
            job = read_json(path)
            require(job["id"] == path.parent.name and re.fullmatch(JOB_PATTERN, job["id"]),
                    "无效任务记录")
            self.records[job["id"]] = job
            if job["state"] in ACTIVE:
                original = "original.png" if job.get("assetKind") == "image" else "video.mp4"
                if job.get("mode") == "txt2img":
                    if (path.parent / "image.png").is_file():
                        self.change(job, state="done", ended=time.time())
                    else:
                        self.change(job, state="failed", error="生图中断，未自动重投。使用 API 时请先核对服务商记录。")
                elif job.get("stage") == "upscale" and (path.parent / original).is_file():
                    self.change(job, state="done", upscaleError="上次超分中断，已保留原片")
                elif job.get("provider") == "api":
                    if (path.parent / original).is_file():
                        self.change(job, state="done", ended=time.time())
                    else:
                        self.change(job, state="failed", error="视频 API 任务中断，未自动重投。请先核对服务商记录。")
                    video_api.cleanup(path.parent)
                else:
                    self.change(job, state="failed", error="上次服务中断，未自动重投。可点「继续生成」检查缓存。")
        with self.lock:
            self.scheduler.engines.add(self)

    def busy(self):
        with self.lock:
            return bool(self.resuming) or any(j["state"] in ACTIVE for j in self.records.values())

    def change(self, job, **changes):
        with self.lock:
            job.update(changes)
            write_json(self.jobs / job["id"] / "job.json", job)

    def start_download(self, group):
        with self.lock:
            self.scheduler.check_gpu_idle()
            require(not self.scheduler.closing, "服务正在关闭")
            require(not self.scheduler.busy(), "请等待当前任务结束再下载")
            return self.transfers.start(group)

    def connect(self, address):
        require(isinstance(address, str), "模型地址无效")
        with self.lock:
            self.scheduler.check_gpu_idle()
            previous = self.scheduler.remote
        config = colab_link.Transport(address).check() if address else None
        with self.lock:
            self.scheduler.check_gpu_idle()
            require(self.scheduler.remote is previous, "连接已变化，请刷新后重试")
            require(not self.scheduler.closing and not self.scheduler.busy()
                    and self.transfers.status["state"] != "running", "请等队列和下载完成后再切换生成环境")
            self.scheduler.remote = config
            self.scheduler.gpu_operation = None
            if config:
                self.scheduler.last_address = address
        return {"remote": config}

    def stop_when_idle(self):
        with self.lock:
            self.scheduler.check_gpu_idle()
            require(self.transfers.status["state"] != "running", "请先在「环境与模型」停止下载")
            require(not self.scheduler.busy(),
                    "还有任务运行或排队，请等生成完成或在画布中停止任务后再关闭。")
            self.scheduler.closing = True

    def add(self, params):
        return self.add_many([params])[0]

    def add_many(self, items):
        require(isinstance(items, list) and items, "请选择需要生成的镜头")
        jobs, configs = [], {}
        for item in items:
            require(isinstance(item, dict), "请求格式错误")
            config = self.scheduler.video_profiles.snapshot(item.get("videoApi")) if item.get("provider") == "api" else None
            tail = item.get("tail")
            job = make_job(item, self.assets, pending_frame=tail is not None)
            if tail is not None:
                manual = tail.get("canvas") is True
                pick, entry = tail.get("pick"), tail.get("entry", 0)
                require("pick" in tail and ((manual and pick is None) or
                        (type(pick) is int and 0 <= pick < (1000 if manual else 360)))
                        and type(entry) is int and 0 <= entry < job["duration"] * 24,
                        "续拍需要有效的上镜剪辑点和本镜入点")
                parent = next((j for j in jobs if j.get("shotId") == tail.get("source")), None)
                if parent is None and isinstance(tail.get("job"), str):
                    with self.lock:
                        parent = self.records.get(tail["job"])
                require(parent and job.get("shotId") and parent.get("shotId") != job["shotId"]
                        and parent.get("shotId") and parent["shotId"] == tail.get("source")
                        and parent["state"] in ("queued","running","done")
                        and parent.get("mode") in ("fl2va", "ref2va", "t2va")
                        and not (parent.get("sourceJob") or parent.get("sourceAsset"))
                        and (manual or pick < parent["duration"]*24), "请先选中或完成续拍的上一镜")
                job.update(tailJob=parent["id"], tailFrame=pick)
                if manual:
                    job["canvasTail"] = True
                if entry:
                    job["startAt"] = entry
            jobs.append(job)
            if config:
                configs[job["id"]] = config
        ids = {job.get("shotId") for job in jobs}
        require(len(jobs) == 1 or (None not in ids and len(ids) == len(jobs)), "镜头编号缺失或重复")
        with self.lock:
            self.scheduler.check_gpu_idle()
            require(not self.scheduler.closing, "服务正在关闭")
            require(self.transfers.status["state"] != "running", "请等待模型下载完成")
            require(not any(j.get("shotId") in ids and j.get("shotId") and not j.get("sourceJob")
                            and j["state"] in ACTIVE for j in self.records.values()), "镜头已有任务，请查看生成队列")
            busy = self.scheduler.busy()
            checked = set()
            for job in jobs:
                if job["id"] in configs:
                    continue
                if self.scheduler.remote:
                    check = dict(job, refs=[*job["refs"], None]) if job.get("tailJob") else job
                    colab_link.check_ready(self.scheduler.remote, check)
                    job["backend"] = "colab"
                    continue
                require(job.get("videoModel") != "infinitetalk" or os.environ.get("FRAME_CUDA") == "1", "请先连接新版 Colab")
                route = (catalog.video_route(job), tuple(job["effects"]))
                if route not in checked:
                    preflight(self.data, job, queued=busy)
                    checked.add(route)
            return self._publish(jobs, configs)

    def add_boards(self, items):
        """Prepare every Colab image first, then publish the entire batch under one lock."""
        require(isinstance(items, list) and 0 < len(items) <= 300, "每批请选择 1 到 300 张图片")
        jobs = []
        for item in items:
            require(isinstance(item, dict) and item.get("provider") == "colab", "短剧生图需要 Colab")
            shot = item.get("shotId")
            require(isinstance(shot, str) and re.fullmatch(r"drama-[a-z0-9-]{1,100}", shot), "分镜编号无效")
            job = image_generation.cloud_plan(item, self.assets)
            job.update(id=uuid.uuid4().hex, shotId=shot, state="queued", stage="prepare",
                       backend="colab", created=time.time())
            jobs.append(job)
        ids = {j["shotId"] for j in jobs}
        require(len(ids) == len(jobs), "分镜编号重复")
        with self.lock:
            self.scheduler.check_gpu_idle()
            require(self.scheduler.remote, "请先在环境与模型中连接 Colab")
            require(not self.scheduler.closing and self.transfers.status["state"] != "running", "当前无法排队")
            require(diagnostics.free_gib(self.data) > 0.5 + 0.01*len(jobs), "分镜图片磁盘空间不足")
            require(not any(j.get("shotId") in ids and j["state"] in ACTIVE for j in self.records.values()),
                    "分镜已有任务，请查看生成队列")
            for job in jobs:
                colab_link.check_ready(self.scheduler.remote, job)
            return self._publish(jobs, {})

    def _publish(self, jobs, configs):
        # Publish only when all inputs are valid and every record has been written.
        if len(jobs) > 1 and all(j.get("backend") == "colab" and
                                 j.get("shotId", "").startswith(("drama-i-", "drama-v-")) for j in jobs):
            batch = uuid.uuid4().hex
            for job in jobs:
                job["studioBatch"] = batch
        created = []
        try:
            for job in jobs:
                folder = self.jobs / job["id"]
                folder.mkdir()
                created.append(folder)
                self.change(job)
        except Exception:
            for folder in created:
                shutil.rmtree(folder, ignore_errors=True)
            raise
        self.video_requests.update(configs)
        for job in jobs:
            self.records[job["id"]] = job
            self.scheduler.enqueue(self, job)
        return [job.copy() for job in jobs]


    def resume_plan(self, key):
        with self.lock:
            src = self.records.get(key)
            require(src and src["state"] == "failed", "只能继续失败的生成任务")
            require(src.get("backend") != "colab", "远程任务请用「复用」重新生成")
            require(not self.scheduler.remote, "本机缓存请先切回本机生成")
            require(src.get("mode") != "txt2img", "图片任务请从生成记录重新提交")
            require(src.get("provider") != "api", "视频 API 不能从本地缓存续跑，请先核对服务商任务")
            require(not any(j.get("resumeFrom") == key and j["state"] != "cancelled"
                            for j in self.records.values()), "已有续跑记录，请查看最新一次续跑任务")
            job = src.copy()
        plan = recovery.inspect(self.jobs / key, job)
        if not plan.completed:
            # Starting over needs the original assets, even if packaging failed.
            make_job(job, self.assets)
        return plan

    def resume_job(self, key, params):
        with self.lock:
            self.scheduler.check_gpu_idle()
            require(not self.scheduler.closing, "服务正在关闭")
            require(self.transfers.status["state"] != "running", "请等待模型下载完成")
            require(key not in self.resuming, "正在准备续跑，请勿重复操作")
            queued = self.scheduler.busy()
            self.resuming.add(key)
        try:
            plan = self.resume_plan(key)
            require(params == plan.summary(), "缓存状态变化，请重新检查后再确认")
            if plan.next_stage != "mux":
                preflight(self.data, plan.job, queued=queued)
            job = {k: v for k, v in plan.job.items() if k in (
                *recovery.REF_FIELDS, "size", "shotId", "clipHasAudio", "clipDuration", "upscale", "startFrame", "startAt")}
            job.update(id=uuid.uuid4().hex, state="queued", created=time.time(),
                       resumeFrom=key, resumeStages=plan.completed)
            if plan.completed:
                job["packageId"] = plan.job.get("packageId", key)
            # Build outside jobs/ so an interrupted copy cannot become a visible job.
            with tempfile.TemporaryDirectory(dir=self.data) as tmp:
                target = Path(tmp) / job["id"]
                target.mkdir()
                plan.copy_to(target)
                write_json(target / "job.json", job)
                with self.lock:
                    target.rename(self.jobs / job["id"])
                    self.records[job["id"]] = job
                    self.scheduler.enqueue(self, job)
                    return job.copy()
        finally:
            with self.lock:
                self.resuming.discard(key)

    def add_image(self, params):
        job, config = image_generation.plan(params, self.scheduler.image_credentials, self.assets)
        with self.lock:
            self.scheduler.check_gpu_idle()
            if job["provider"] == "colab":
                require(self.scheduler.remote, "请先连接 Colab")
                colab_link.check_ready(self.scheduler.remote, job)
                job["backend"] = "colab"
            require(not self.scheduler.closing, "服务正在关闭")
            require(self.transfers.status["state"] != "running", "请等待模型下载完成")
            require(diagnostics.free_gib(self.data) > (0.5 if config or job["provider"] == "colab" else 4), "图片任务可用磁盘空间不足")
            job.update(id=uuid.uuid4().hex, state="queued", stage="prepare", created=time.time())
            folder = self.jobs / job["id"]
            folder.mkdir()
            try:
                self.change(job)
            except Exception:
                shutil.rmtree(folder, ignore_errors=True)
                raise
            if config:
                self.image_requests[job["id"]] = config
            self.records[job["id"]] = job
            self.scheduler.enqueue(self, job)
            return job.copy()

    def image_path(self, key):
        job = self.records.get(key, {})
        require(job.get("mode") == "txt2img" and job.get("state") == "done", "请先完成图片生成")
        return self.jobs / key / "image.png"

    def generate_image(self, job):
        if job.get("backend") == "colab":
            return self.render(job)
        folder = self.jobs / job["id"]
        with self.lock:
            config = self.image_requests.pop(job["id"], None)
            require(job["provider"] == "local" or config, "图片 API 配置已失效，请重新提交")
            if job["state"] == "stopping":
                raise Cancelled
            self.change(job, stage="image")
        try:
            self.invoke(job, folder, [sys.executable, "-B", str(ROOT / "image_generation.py")],
                        private_input=json.dumps(config).encode() if config else None)
            require((folder / "image.png").is_file(), "没有生成图片，请查看任务日志")
        finally:
            (folder / "image.partial.png").unlink(missing_ok=True)

    def generate_video_api(self, job):
        folder = self.jobs / job["id"]
        with self.lock:
            config = self.video_requests.pop(job["id"], None)
            require(config, "视频 API 配置已失效")
            if job["state"] == "stopping":
                raise Cancelled
            self.change(job, stage="api_submit")
        try:
            self.invoke(job, folder, [sys.executable, "-B", str(ROOT / "video_api.py")],
                        private_input=json.dumps(config).encode())
            self.change(job, frames=media.frame_count(folder / "video.mp4"))
        finally:
            video_api.cleanup(folder)

    def enhance_existing(self, key, params):
        require(isinstance(params, dict), "参数无效")
        preset = params.get("upscale")
        upscale.validate(preset)
        with self.lock:
            self.scheduler.check_gpu_idle()
            require(not self.scheduler.closing, "服务正在关闭")
            require(self.transfers.status["state"] != "running", "请等待模型下载完成")
            src = self.records.get(key)
            require(src and src["state"] == "done", "请先完成视频生成")
            require(not any(j.get("sourceJob") == key and j["state"] in ACTIVE
                            for j in self.records.values()), "原片正在超分，请查看生成记录")
            folder = self.jobs/key
            require((folder/"video.mp4").is_file(), "找不到原片")
            job = {k: v for k, v in src.items() if k in (
                "mode", "refs", "audio", "clip", "clipHasAudio", "clipDuration", "soundtrack",
                "duration", "size", "videoModel", "method", "effects", "prompt", "seed", "model", "provider", "videoApi", "frames")}
            require(not src.get("sourceAsset"), "请从原素材发起超分")
            return self._enqueue_upscale(folder/"video.mp4", dict(job, sourceJob=key, upscale=preset))

    def enhance_asset(self, params):
        """Only accept a content ID from this project's normalized asset store."""
        require(isinstance(params, dict), "参数无效")
        key, kind, preset = (params.get(k) for k in ("asset", "kind", "upscale"))
        require(isinstance(key, str) and re.fullmatch(ASSET_PATTERN, key), "素材编号无效")
        require(kind in ("image", "video"), "请选择图片或视频素材")
        image = kind == "image"
        path = self.assets / (key + (".png" if image else ".mp4"))
        require(path.is_file() and not path.is_symlink(), "找不到本项目的素材，请重新上传")
        upscale.validate(preset)
        job = dict(sourceAsset=key, assetKind=kind, upscale=preset,
                   prompt=("图片" if image else "视频") + "素材 · " + key[:8])
        if image:
            with Image.open(path, formats=["PNG"]) as pic:
                job.update(width=pic.width, height=pic.height)
        else:
            streams = media.probe(path)["streams"]
            track = next((s for s in streams if s["codec_type"] == "video"), None)
            require(track and int(track.get("nb_frames", 0)) > 0, "找不到有效视频画面")
            job.update(width=track["width"], height=track["height"], frames=int(track["nb_frames"]),
                       duration=round(float(track["duration"]), 2))
        with self.lock:
            self.scheduler.check_gpu_idle()
            require(not self.scheduler.closing, "服务正在关闭")
            require(self.transfers.status["state"] != "running", "请等待模型下载完成")
            require(not any(j.get("sourceAsset") == key and j["state"] in ACTIVE
                            for j in self.records.values()), "这份素材正在超分，请查看生成队列")
            return self._enqueue_upscale(path, job)

    def _enqueue_upscale(self, path, job):
        # Take a private snapshot before publishing the queue entry. Replacing a
        # material or clearing a node must never change an in-flight task.
        require(shutil.disk_usage(self.jobs).free > 2*1024**3 + path.stat().st_size, "磁盘可用空间不足")
        job.update(id=uuid.uuid4().hex, state="queued", created=time.time())
        target = self.jobs / job["id"]
        target.mkdir()
        try:
            shutil.copyfile(path, target / ("original.png" if job.get("assetKind") == "image" else "video.mp4"))
            self.change(job)
        except Exception:
            shutil.rmtree(target, ignore_errors=True)
            raise
        self.records[job["id"]] = job
        self.scheduler.enqueue(self, job)
        return job.copy()

    def cancel(self, key):
        with self.lock:
            job = self.records.get(key)
            require(job and job["state"] in ACTIVE, "任务已结束")
            if job["state"] == "queued":
                self.image_requests.pop(key, None)
                self.video_requests.pop(key, None)
                self.change(job, state="cancelled", ended=time.time())
            else:
                self.change(job, state="stopping")
            return job.copy()

    def progress(self, job):
        if job["state"] == "running" and job.get("stage") == "api_submit":
            try:
                phase = (self.jobs / job["id"] / "video-api.stage").read_text()
                if phase in video_api.PROGRESS:
                    job["stage"] = "api_" + phase
            except OSError:
                pass
        if job["state"] == "running" and job["stage"] == "execute":
            logs = self.jobs / job["id"] / "H3/记录"
            job["stage"] = next((s for s in STAGES if not (logs / f"{s}.成功.json").exists()), "mux")
        if job["state"] == "running" and job.get("stage") == "upscale":
            try:
                job["upscaleFrames"] = int((self.jobs/job["id"]/"upscale.progress").read_text())
            except (OSError, ValueError):
                pass

    def snapshot(self):
        with self.lock:
            jobs = sorted((j.copy() for j in self.records.values()), key=lambda j: -j["created"])
            waiting = self.scheduler.pending.waiting()
            positions = {j["id"]: i for i, (engine, j) in enumerate(waiting, 1) if engine is self}
            for job in jobs:
                if job["id"] in positions:
                    job["queuePosition"] = positions[job["id"]]
                    job["queuePaused"] = self.scheduler.paused
            running = sum(j["state"] in ("running", "stopping")
                          for engine in self.scheduler.engines for j in engine.records.values())
            queue_info = dict(paused=self.scheduler.paused, waiting=len(waiting), running=running)
        error = ""
        busy = self.scheduler.busy()
        remote = self.scheduler.remote
        if remote:
            try:
                colab_link.check_ready(remote)
            except ValueError as exc:
                error = str(exc)
        elif not busy:
            try:
                preflight(self.data)
            except (OSError, ValueError) as exc:
                error = str(exc)
        for job in jobs:
            self.progress(job)
        ready = (("ref2va" in remote["groups"] or bool(remote.get("lazy"))) and not error) if remote else not ref2va.missing_weights()
        transfer = self.transfers.status.copy()
        downloading = transfer["state"] == "running"
        progress = None
        if downloading and transfer.get("group") in ("ref2va", "all") and transfer.get("total"):
            progress = round(transfer["received"] * 100 / transfer["total"], 1)
        return dict(app="framecanvas-h3", remote=remote, gpuOperation=self.scheduler.gpu_operation,
                    upscaleModels=upscale.available(), jobs=jobs, error=error, refReady=ready,
                    videoSizes=list(video_sizes.PRESETS), videoModels=list(catalog.VIDEO_MODELS),
                    videoCatalog=dict(local=video_models.local_models(), api=self.scheduler.video_profiles.choices()),
                    refProgress=progress, downloading=downloading, queue=queue_info,
                    busyElsewhere=busy and not any(j["state"] in ACTIVE for j in jobs),
                    free=round(shutil.disk_usage(self.data).free / 2**30, 1))

    def invoke(self, job, folder, args, *, private_input=None):
        if job["state"] == "stopping":
            raise Cancelled
        log = folder / "canvas.log"
        with log.open("ab") as out:
            proc = sp.Popen(args, cwd=folder, stdin=sp.PIPE if private_input else sp.DEVNULL, stdout=out, stderr=sp.STDOUT,
                            start_new_session=True, env={**os.environ, "PYTHONUNBUFFERED": "1"})
            if private_input:
                try:
                    with proc.stdin:
                        proc.stdin.write(private_input)
                except BrokenPipeError:
                    pass
            while proc.poll() is None:
                if job["state"] == "stopping":
                    # Only signal the group we created for this specific command.
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                        proc.wait(timeout=15)
                    except sp.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()
                    except ProcessLookupError:
                        pass
                    raise Cancelled
                time.sleep(0.4)
        if proc.returncode:
            raise RuntimeError(log.read_text(errors="replace").strip().split("\n")[-1][-500:] or "本机命令未完成")

    def resolve_tail(self, job):
        """Bind only the rendered upstream take selected at submission, never a stale take."""
        with self.lock:
            source = self.records.get(job["tailJob"])
            require(source and source["state"] == "done", "上镜未完成或已取消，请重新生成来源镜头再续拍")
            path = self.jobs / source["id"] / "video.mp4"
            require(path.is_file() and not path.is_symlink(), "上镜成片已移除")
        index = job["tailFrame"]
        if job.get("canvasTail"):
            last = media.frame_count(path) - 1
            index = last if index is None else min(index, last)
        data = media.decode_frame(path, index)
        key = normalize_image(data, self.assets, preserve=True)["id"]
        # Keep existing <Picture N> bindings stable for reference models.
        refs = [*job["refs"], key] if job["mode"] == "ref2va" else [key, *job["refs"]]
        resolved = dict(job, refs=refs)
        if job.get("provider") == "api":
            video_api.validate(resolved, self.assets)
        self.change(job, refs=refs, tailFrame=index, startFrame=key)

    def render(self, job):
        folder = self.jobs / job["id"]
        if job.get("backend") == "colab":
            def change(stage, progress=None):
                if stage != job.get("stage") or job.get("modelProgress") != progress:
                    self.change(job, stage=stage, modelProgress=progress)
            try:
                colab_link.generate(self.scheduler.remote, folder, self.assets, job, change,
                                    lambda: job["state"] == "stopping")
            except InterruptedError as exc:
                raise Cancelled from exc
            return

        def run(cmd):
            self.invoke(job, folder, cmd)

        if job.get("videoModel") == "infinitetalk":
            preflight(folder, job)
            self.change(job, stage="sample")
            run([sys.executable, "-B", str(ROOT / "talk_video.py")])
        elif job.get("videoModel") in suites.LTX:
            preflight(folder, job)
            self.change(job, stage="sample")
            run([sys.executable, "-B", str(ROOT / "ltx_video.py")])
        elif job.get("resumeStages") == list(STAGES):
            self.change(job, stage="verify")
            require(recovery.inspect(folder, job).next_stage == "mux", "原片缓存不完整，已停止")
        elif job.get("resumeStages"):
            preflight(folder, job)
            self.change(job, stage="execute")
            run([sys.executable, "-B", str(ROOT / "resume.py"), "--run"])
        else:
            preflight(folder, job)
            base, args = prepare(folder, job, self.assets)
            run([*base, "打包", *args])
            self.change(job, stage="verify")
            run([*base, "核包", *args])
            self.change(job, stage="execute")
            run([*base, "执行", *args, "--run"])
        self.change(job, stage="mux")
        mux(folder, job["duration"], run)

    def postprocess(self, job):
        folder = self.jobs/job["id"]
        suffix = "png" if job.get("assetKind") == "image" else "mp4"
        with self.lock:
            if job["state"] == "stopping":
                raise Cancelled
            self.change(job, stage="upscale")
        try:
            self.invoke(job, folder, [sys.executable, "-B", str(ROOT/"upscale.py"), job["upscale"]])
            require((folder/f"upscaled.{suffix}").is_file(), "没有生成超分文件")
            self.change(job, upscaleReady=True)
        except Cancelled:
            self.change(job, upscaleError="超分已停止，已保留原片")
        except Exception as exc:
            self.change(job, upscaleError="超分未完成，已保留原片。"+str(exc)[-240:])
        finally:
            (folder/f"upscale.partial.{suffix}").unlink(missing_ok=True)

    def process_job(self, job):
        # Only Scheduler.take() may transition a waiting task to running.
        if job["state"] not in ("running", "stopping"):
            return
        try:
            if job["state"] == "stopping":
                raise Cancelled
            if job.get("mode") == "txt2img":
                self.generate_image(job)
            elif not (job.get("sourceJob") or job.get("sourceAsset")):
                if job.get("tailJob"):
                    self.resolve_tail(job)
                    if job["state"] == "stopping":
                        raise Cancelled
                if job.get("provider") == "api":
                    self.generate_video_api(job)
                else:
                    self.render(job)
                # Apply once on the canvas host, after the model or API and before upscale.
                if job.get("startFrame"):
                    folder = self.jobs / job["id"]
                    self.change(job, stage="align")
                    media.align_start(folder / "video.mp4", self.assets / (job["startFrame"] + ".png"),
                                      job.get("startAt", 0), lambda args: self.invoke(job, folder, args))
            if job.get("upscale"):
                self.postprocess(job)
        except Cancelled:
            self.change(job, state="cancelled", ended=time.time())
        except Exception as exc:
            self.change(job, state="failed", error=str(exc)[-600:], ended=time.time())
        else:
            self.change(job, state="done", ended=time.time())
        finally:
            self.image_requests.pop(job["id"], None)
            self.video_requests.pop(job["id"], None)
