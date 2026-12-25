"""Private Frame model addresses. The browser supplies no URL, code or credentials to Colab."""
import hashlib
import json
import re
import shutil
import tempfile
import time
import threading
from pathlib import Path
from PIL import Image

from h3 import catalog, suites, video as video_sizes
from h3.validation import require, digest, video_check

BLOCK = 4 * 1024**2
LIMIT = 256 * 1024**2
PARAMS = ("mode", "method", "duration", "effects", "seed", "prompt", "refs", "clip", "audio", "soundtrack")
ADDRESS = r"colab://([a-f0-9]{24})/h3"
ROUTES = catalog.CLOUD_ROUTES
IMAGE_PARAMS = ("mode", "model", "size", "prompt", "seed", "refs")
IMAGE_MODELS = ("qwen21", "qwenpose", *suites.FLUX)
STATUS = {"prepare", "verify", "encode", "sample", "audio", "decode", "mux", "upload", "receive", "image"}


def address_for(endpoint):
    return "colab://" + hashlib.sha256(endpoint.encode()).hexdigest()[:24] + "/h3"


def directory(address):
    match = isinstance(address, str) and re.fullmatch(ADDRESS, address)
    require(match, "请粘贴部署工具给出的完整 colab://…/h3 地址")
    return "frame_" + match[1]


def media_names(params):
    refs = params["refs"]
    require(isinstance(refs, list) and len(refs) <= 3, "参考图数量无效")
    items = [(k, ".png") for k in refs]
    items += [(params[k], ext) for k, ext in (("clip", ".mp4"), ("audio", ".wav")) if params.get(k)]
    if params.get("style"):
        items.append((params["style"]["id"], ".safetensors"))
    result = []
    for key, ext in items:
        require(isinstance(key, str) and re.fullmatch("[a-f0-9]{64}", key), "素材编号无效")
        result.append(key + ext)
    return list(dict.fromkeys(result))


def send_file(path, prefix, put, cancelled=lambda: False):
    size = path.stat().st_size
    require(0 < size <= LIMIT, "远程单文件大小需在 256 MiB 以内")
    with path.open("rb") as stream:
        for i in range((size + BLOCK - 1) // BLOCK):
            if cancelled():
                raise InterruptedError("传输已停止")
            # Force binary mode when the Jupyter Contents API guesses a text encoding.
            put(f"{prefix}-{i}.bin", b"\xff" + stream.read(BLOCK))
    return size


def receive_file(path, prefix, size, sha, get):
    require(type(size) is int and 0 < size <= LIMIT, "远程文件长度无效")
    with path.open("xb") as stream:
        for i in range((size + BLOCK - 1) // BLOCK):
            data = get(f"{prefix}-{i}.bin")
            require(data[:1] == b"\xff" and len(data) == min(BLOCK, size - i * BLOCK) + 1,
                    "远程文件分块异常")
            stream.write(data[1:])
    require(digest(path) == sha, "远程文件校验失败")


class Transport:
    """Resolve only the caller's assigned VM. Never use a browser-provided network target."""
    def __init__(self, address):
        self.root = directory(address)
        self.address = address
        self.refresh_at = 0

    def client(self):
        if time.monotonic() < self.refresh_at:
            return self.api
        try:
            from colab_cli.common import state
            from colab_cli.contents import ContentsClient
            assignments = state.client.list_assignments()
        except (Exception, SystemExit):
            raise ValueError("请先在画布服务器安装 Colab 客户端，用同一账号运行 colab usage 登录") from None
        assignment = next((a for a in assignments if address_for(a.endpoint) == self.address), None)
        require(assignment, "找不到该账号下的 Colab 实例，请检查地址或重新部署")
        info = assignment.runtime_proxy_info
        self.api = ContentsClient(info)
        self.refresh_at = time.monotonic() + max(0, info.token_expires_in_seconds - 180)
        return self.api

    def transfer(self, name, data=None):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "file"
            remote = self.root + "/" + name
            for attempt in range(3):
                client = self.client()
                try:
                    if data is None:
                        client.download(remote, str(target))
                        return target.read_bytes()
                    target.write_bytes(data)
                    client.upload(str(target), remote)
                    return
                except FileNotFoundError:
                    raise
                except Exception:
                    # Client exceptions can include the Google authorization URL.
                    self.refresh_at = 0
                    if attempt == 2:
                        raise ValueError("与 Colab 连接中断，请检查实例与网络。不会自动重投。") from None
                    time.sleep(1 + attempt)

    def read(self, name):
        try:
            return json.loads(self.transfer(name))
        except FileNotFoundError:
            return None

    def write(self, name, value):
        self.transfer(name, json.dumps(value, ensure_ascii=False).encode())

    def check(self):
        info = self.read("health.json")
        require(isinstance(info, dict) and info.get("address") == self.address and info.get("protocol") == 1,
                "该实例尚未启动 Frame 模型服务")
        require(abs(time.time() - info["updated"]) < 90, "Colab 暂无响应，请检查模型服务")
        # A running protocol-1 service can coexist with an upgraded worker in
        # its own inbox. Always publish a request to exactly one of the two.
        extension = False
        if "videoModels" not in info:
            other = self.read("video/health.json")
            if (isinstance(other, dict) and other.get("address") == self.address
                    and other.get("protocol") == 1 and other.get("gpu") == info["gpu"]
                    and other.get("expires") == info["expires"] and other.get("videoModels")
                    and abs(time.time() - other.get("updated", 0)) < 90):
                info = other
                extension = True
        result = {k: info[k] for k in ("address", "gpu", "groups", "expires")}
        if extension:
            result["videoExtension"] = True
        if isinstance(info.get("videoModels"), list):
            result["videoModels"] = [m for m in catalog.CLOUD_VIDEO if m in info["videoModels"]]
        if type(info.get("vramMiB")) is int and info["vramMiB"] > 0:
            result["vramMiB"] = info["vramMiB"]
            if type(info.get("hfConfigured")) is bool:
                result["hfConfigured"] = info["hfConfigured"]
            profile = info.get("profile")
            if profile in suites.PROFILES:
                result.update(profile=profile, tier=suites.tier_for(profile, info["vramMiB"]))
        if info.get("dramaLora") is True:
            result["dramaLora"] = True
        if isinstance(info.get("imageModels"), list):
            result["imageModels"] = [m for m in IMAGE_MODELS if m in info["imageModels"]]
        if isinstance(info.get("videoSizes"), list):
            result["videoSizes"] = [size for size in video_sizes.PRESETS if size in info["videoSizes"]]
        if info.get("lazy") is True:
            result.update(lazy=True, extra=info.get("extra", {}), cache=info.get("cache", {}))
            if info.get("progress"):
                result["progress"] = info["progress"]
        check_ready(result)
        return result


def check_ready(config, job=None):
    require(time.time() < config["expires"], "Colab 运行时间已到，请连接新的模型地址")
    if job and job.get("mode") == "txt2img":
        require(not job.get("style") or config.get("dramaLora"), "当前服务不支持风格 LoRA，请重新部署 Colab")
        require(job.get("model") in IMAGE_MODELS and job["model"] in config.get("imageModels", []),
                "当前 Colab 未提供该图片模型，请检查显存或部署新版服务")
        return
    require(any(k in config["groups"] for k in ROUTES) or (config.get("lazy") and config.get("imageModels")),
            "Colab 没有可用的模型")
    if job:
        size = job.get("size", video_sizes.DEFAULT)
        video_sizes.dimensions(size)
        require(size in config.get("videoSizes", [video_sizes.DEFAULT]),
                "当前 Colab 服务不支持这个尺寸，请选 864 × 480 或重新部署新版 H3 服务并连接")
        route = catalog.video_route(job)
        require(job.get("videoModel", "h3") in config.get("videoModels", ["h3"]),
                "当前 Colab 未提供该视频模型，请检查显存或部署新版服务" if job.get("videoModel") in suites.VIDEO else "当前 Colab 服务不支持 Sulphur-3，请部署新版服务")
        require(route in config["groups"] or (config.get("lazy") and route in ROUTES),
                "Colab 未安装这组模型，请在「环境与模型」查看可用方案")
        require(not job["effects"] or "effects" in config["groups"], "当前 Colab 没有安装效果 LoRA，请关闭效果")
        require(not job.get("upscale"), "远程生成请关闭自动超分，出片后可在本机单独超分")


# Per-batch uploads are content-addressed. Only reuse files acknowledged by this VM.
_batch_lock = threading.Lock()
_batch_uploads = {}


def generate(config, folder, assets, job, change, cancelled):
    link = Transport(config["address"])
    info = link.check()
    check_ready(info, job)
    if info.get("videoExtension"):
        link.root += "/video"
    require(shutil.disk_usage(folder).free > 512 * 1024**2, "请为成片留出至少 512 MiB")
    key = job["id"]
    image = job.get("mode") == "txt2img"
    params = {k: job[k] for k in (IMAGE_PARAMS if image else PARAMS)}
    if image and job.get("style"):
        params["style"] = job["style"]
    if not image:
        if job.get("videoModel", "h3") != "h3":
            params["videoModel"] = job["videoModel"]
        size = job.get("size", video_sizes.DEFAULT)
        _, output = video_sizes.dimensions(size)
        # Legacy protocol-1 workers check an exact key set and assume 864×480.
        if "videoSizes" in info:
            params["size"] = size
    sizes = {}
    batch = (link.address, job.get("studioBatch")) if job.get("studioBatch") else None
    with _batch_lock:
        known = _batch_uploads.get(batch, {}).copy() if batch else {}
    change("upload")
    for i, name in enumerate(media_names(params)):
        if name in known and (assets / name).stat().st_size == known[name]:
            sizes[name] = known[name]
        else:
            sizes[name] = send_file(assets / name, f"{key}-in{i}", link.transfer, cancelled)
    if cancelled():
        raise InterruptedError("已取消")
    # Publish last. The worker never starts an incomplete transfer or replays an ID.
    link.write(key + ".request", dict(params=params, sizes=sizes))
    sent_stop = False
    last_seen = time.monotonic()
    while time.time() < info["expires"]:
        if cancelled() and not sent_stop:
            link.write(key + ".stop", {})
            sent_stop = True
        data = link.read(key + ".status")
        if data and data.get("id") == key:
            if config.get("lazy") and isinstance(data.get("groups"), list):
                config.update(groups=data["groups"], extra=data.get("extra", {}))
            state = data["state"]
            if state == "cancelled":
                raise InterruptedError("Colab 已取消")
            if state == "failed":
                raise ValueError("Colab · " + str(data.get("error", "生成失败"))[:350])
            if state == "done":
                if cancelled():
                    raise InterruptedError("已取消")
                change("receive")
                with tempfile.TemporaryDirectory(dir=folder) as tmp:
                    result = Path(tmp) / ("image.png" if image else "video.mp4")
                    receive_file(result, key + "-out", data["size"], data["sha256"], link.transfer)
                    if image:
                        with Image.open(result, formats=["PNG"]) as pic:
                            require(pic.size == tuple(map(int, job["size"].split("x"))), "Colab 返回图片尺寸不符")
                            pic.load()
                    else:
                        video_check(result, list(output), 24 * job["duration"], sound=True)
                    if cancelled():
                        raise InterruptedError("已取消")
                    result.replace(folder / result.name)
                if batch:
                    with _batch_lock:
                        _batch_uploads.setdefault(batch, {}).update(sizes)
                        while len(_batch_uploads) > 4:
                            del _batch_uploads[next(iter(_batch_uploads))]
                return
            if data.get("stage") == "weights" and config.get("lazy"):
                change("weights", data.get("progress"))
            elif data.get("stage") in STATUS:
                change(data["stage"])
            if abs(time.time() - data["updated"]) < 90:
                last_seen = time.monotonic()
        if time.monotonic() - last_seen > 100:
            raise ValueError("Colab 任务失去响应，未自动重投，请检查实例")
        time.sleep(2)
    raise ValueError("Colab 运行时间已到，任务未完成")
