"""Colab GPU worker. Accept only Frame shot parameters and normalized assets."""
import argparse
import concurrent.futures
import fcntl
import os
import re
import time
import threading
from pathlib import Path

from colab_link import PARAMS, ROUTES, IMAGE_MODELS, IMAGE_PARAMS, directory, media_names, receive_file, send_file
from image_generation import cloud_plan
from engine import Engine, make_job, read_json, write_json, require
from h3 import catalog, cloud_models as models, video, suites, hf_access
from h3.validation import digest


class Worker:
    def __init__(self, root, engine, address, expires, gpu, cache=None, vram=0, profile="legacy"):
        self.root, self.engine = root, engine
        self.info = dict(protocol=1, address=address, expires=expires, gpu=gpu, videoSizes=list(video.PRESETS),
                         videoModels=list(catalog.VIDEO_MODELS),
                         groups=[g for g in (*ROUTES, "effects") if all(map(catalog.installed, catalog.GROUPS[g]))])
        video_models, image_models = suites.supported(vram)
        if vram:
            self.info.update(vramMiB=vram, profile=profile)
            self.info["videoModels"].extend(video_models)
            if cache is not None and suites.capacity(vram):
                self.info["videoModels"].append("infinitetalk")
                self.info["dramaLora"] = True
        self.active = {}
        self.cache = cache
        self.loading = None
        self.hf_socket = None
        if cache is not None:
            self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            self.info["lazy"] = True
            self.info["imageModels"] = [m for m in IMAGE_MODELS if m not in suites.FLUX or m in image_models]
            self.inventory()

    def inventory(self):
        self.info["extra"] = {g: models.missing_bytes(g) for g in (*ROUTES, *IMAGE_MODELS)}
        self.info["groups"] = [g for g in (*ROUTES, "effects") if not models.missing_bytes(g)]

    def status(self, key, state, **props):
        if self.cache is not None:
            props.update(groups=self.info["groups"], extra=self.info["extra"])
        write_json(self.root / (key + ".status"), dict(id=key, updated=time.time(), state=state, **props))

    def start(self, key, path):
        if (self.root / (key + ".stop")).exists():
            self.status(key, "cancelled")
            return
        request = read_json(path)
        params = request["params"]
        require(isinstance(params, dict), "无效任务参数")
        image = params.get("mode") == "txt2img"
        if image:
            require(self.cache is not None and set(params) - {"style"} == set(IMAGE_PARAMS), "无效的图片任务")
            require(params.get("model") in self.info["imageModels"], "显存不支持该图片模型")
            params = cloud_plan(dict(params, provider="local"))
            route = params["model"]
        else:
            require(set(params) - {"size", "videoModel"} == set(PARAMS), "无效镜头参数")
            require(params.get("videoModel", "h3") in self.info["videoModels"], "显存不支持该视频模型")
            route = catalog.video_route(params)
            video.dimensions(params.get("size", video.DEFAULT))
        for i, name in enumerate(media_names(params)):
            target = self.engine.assets / name
            if target.is_file() and digest(target) == name.split(".")[0]:
                continue
            tmp = self.engine.assets / (key + ".part")
            receive_file(tmp, f"{key}-in{i}", request["sizes"][name], name.split(".")[0],
                         lambda part: (self.root / part).read_bytes())
            tmp.replace(target)
        if self.cache is not None:
            if image:
                cloud_plan(params, self.engine.assets)
            else:
                make_job(params, self.engine.assets)
                require(route in ROUTES, "无效模型组")
            names = [p for p in models.files_for([route]) if not catalog.installed(p)]
            if names:
                cancel = threading.Event()
                meter = models.Meter(names)
                future = self.pool.submit(models.prepare, names, meter, self.cache, cancel)
                self.loading = (key, params, names, meter, cancel, future)
                return
            # Drive restore or preloading may have completed outside this worker.
            if self.info["extra"].get(route):
                self.inventory()
        self.enqueue(key, params)

    def enqueue(self, key, params):
        job = self.engine.add_image(params) if params.get("mode") == "txt2img" else self.engine.add(params)
        self.active[key] = job["id"]

    def poll_loading(self):
        key, params, names, meter, cancel, future = self.loading
        stopped = (self.root / (key + ".stop")).exists()
        if stopped:
            cancel.set()
        if not future.done():
            self.status(key, "running", stage="weights", progress=meter.latest)
            return
        self.loading = None
        self.inventory()
        self.cache.schedule([p for p in names if p in meter.checked])
        if stopped:
            self.status(key, "cancelled")
            return
        if future.exception():
            exc = future.exception()
            msg = str(exc) if isinstance(exc, (models.ModelAccessError, models.ModelSpaceError)) else "按需补齐模型失败，请检查云端空间和下载网络后重试"
            self.status(key, "failed", error=msg)
            return
        try:
            self.enqueue(key, params)
        except Exception as exc:
            self.status(key, "failed", error=str(exc)[:350])

    def update(self, key, job_id):
        job = self.engine.records[job_id].copy()
        if job["state"] in ("queued", "running", "stopping"):
            if job["state"] != "stopping" and (self.root / (key + ".stop")).exists():
                self.engine.cancel(job_id)
            self.engine.progress(job)
            self.status(key, job["state"], stage=job.get("stage", "prepare"))
            return
        if job["state"] == "done":
            output = self.engine.jobs / job_id / ("image.png" if job.get("mode") == "txt2img" else "video.mp4")
            size = send_file(output, key + "-out", lambda n, b: (self.root / n).write_bytes(b))
            self.status(key, "done", size=size, sha256=digest(output))
        else:
            self.status(key, job["state"], error=job.get("error", ""))
        del self.active[key]

    def tick(self):
        if self.hf_socket:
            hf_access.receive(self.hf_socket)
            self.info["hfConfigured"] = bool(models.downloads.hf_access)
        if self.loading:
            self.poll_loading()
        live = dict(self.info, updated=time.time())
        if self.cache is not None:
            live["cache"] = self.cache.snapshot()
            if self.loading:
                live["progress"] = self.loading[3].latest
        write_json(self.root / "health.json", live)
        for path in self.root.glob("*.request"):
            if self.loading:
                break
            key = path.stem
            if not re.fullmatch("[0-9a-f]{32}", key) or (self.root / (key + ".status")).exists():
                continue
            # A durable claim prevents a retried HTTP upload from spending GPU twice.
            self.status(key, "queued", stage="prepare")
            try:
                self.start(key, path)
            except Exception as exc:
                self.status(key, "failed", error=str(exc)[:350])
        for key, job_id in list(self.active.items()):
            try:
                self.update(key, job_id)
            except Exception as exc:
                self.status(key, "failed", error=str(exc)[:350])
                del self.active[key]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("address")
    p.add_argument("deadline", type=float)
    p.add_argument("gpu")
    p.add_argument("--base", type=Path, default=Path("/content"))
    p.add_argument("--vram", type=int, default=0)
    p.add_argument("--profile", default="legacy")
    p.add_argument("--drive", action="store_true")
    p.add_argument("--extension", action="store_true", help="用独立目录为运行中的旧服务提供新版视频功能")
    p.add_argument("--initial", nargs="*", default=[])
    p.add_argument("--hits", nargs="*", default=[])
    args = p.parse_args()
    root = args.base / directory(args.address)
    if args.extension:
        root = root / "video"
    os.umask(0o077)
    root.mkdir(exist_ok=True)
    with (root / "service.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        models.downloads.hf_access = os.environ.pop("HF_TOKEN", "").strip()
        cache = models.DriveCache(args.drive)
        cache.hits.update(args.hits)
        if cache.root:
            cache.schedule(models.files_for(args.initial))
            threading.Thread(target=cache.writer, daemon=True, name="Drive").start()
        worker = Worker(root, Engine(Path(__file__).resolve().parent / "data"),
                        args.address, args.deadline, args.gpu, cache, args.vram, args.profile)
        if suites.capacity(args.vram) and not args.extension:
            worker.hf_socket = hf_access.listen(root)
        print("Frame worker", worker.info, flush=True)
        while time.time() < args.deadline:
            worker.tick()
            time.sleep(1)
