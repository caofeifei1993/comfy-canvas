"""Installed H3 routes and local video API profiles. No network or model imports."""
import hashlib
import re
import sys
import threading
from urllib.parse import urlsplit

from h3 import catalog
from h3.validation import require
import image_api

SERVICES = {
    "ark": ("火山方舟 · Seedance", "https://ark.cn-beijing.volces.com/api/v3",
            ("doubao-seedance-2-0-260128", "doubao-seedance-2-0-fast-260128")),
    "minimax": ("MiniMax · H3", "https://api.minimax.io/v2",
                ("MiniMax-H3", "MiniMax-H3-Highspeed", "MiniMax-H3-Lite")),
    "videos": ("第三方 · /videos 兼容接口", "", ()),
}
ROUTES = {
    "turbo8": "H3 FL2VA · Turbo 8 步",
    "pika6": "H3 FL2VA · Pika 6 步",
    "turbo4": "H3 FL2VA · Turbo 4 步",
    "ref2va": "H3 Ref2VA · Pika 6 步",
}


ROUTES.update({key: catalog.LABELS[key] for key in catalog.VIDEO_ROUTES if key.startswith("sulphur3")})


def local_models():
    result = []
    for route, label in ROUTES.items():
        missing = [n for n in catalog.GROUPS[route] if not catalog.installed(n)]
        result.append(dict(id=route, label=label, missing=missing, ready=not missing))
    return result


def inventory():
    roots = list(dict.fromkeys((catalog.MODELS, catalog.COMFY / "models")))
    other = set()
    known = {n.split("/")[-1] for n in catalog.FILES}
    for root in roots:
        for category in ("diffusion_models", "unet", "checkpoints"):
            for p in (root / category).rglob("*"):
                if p.suffix.lower() in (".gguf", ".safetensors", ".ckpt") and p.name not in known and p.is_file():
                    other.add(str(p.relative_to(root)))
    return dict(roots=list(map(str, roots)), routes=local_models(), unsupported=sorted(other))


def specs(provider, model):
    if provider == "videos":
        return ["1280x720", "720x1280", "1792x1024", "1024x1792"], [4, 8, 12]
    if provider == "minimax":
        sizes = ["1344x768", "768x1344", "768x768", "864x480", "480x864", "480x480"]
    else:
        sizes = ["1280x720", "720x1280", "960x960", "854x480", "480x854", "640x640"]
        if "fast" not in model.lower():
            sizes.extend(("1920x1080", "1080x1920", "1440x1440"))
    return sizes, list(range(5, 16))


def descriptor(provider, url, model):
    sizes, durations = specs(provider, model)
    identity = hashlib.sha256(f"{provider}\n{url}\n{model}".encode()).hexdigest()[:24]
    return dict(id=identity, provider=provider, model=model, host=urlsplit(url).netloc,
                sizes=sizes, durations=durations)


class Profiles:
    def __init__(self):
        self.lock = threading.RLock()
        self.entries = {}

    def choices(self):
        with self.lock:
            return [descriptor(p, d["url"], m) for p, d in self.entries.items() for m in d["models"]]

    def settings(self):
        with self.lock:
            rows = []
            for p, (label, url, presets) in SERVICES.items():
                entry = self.entries.get(p, {})
                rows.append(dict(id=p, name=label, url=entry.get("url", url), models=entry.get("models", presets),
                                 configured=bool(entry), saved=bool(entry.get("remember"))))
            return dict(services=rows, keychain=sys.platform == "darwin", choices=self.choices())

    def configure(self, data):
        require(isinstance(data, dict), "请检查视频 API 配置")
        provider = data.get("provider")
        require(isinstance(provider, str) and provider in SERVICES, "请选择视频服务")
        service = ("local.framecanvas.video-api." + provider).encode()
        action = data.get("action")
        with self.lock:
            current = self.entries.get(provider, {})
            if action == "clear":
                image_api.keychain("clear", service=service)
                self.entries.pop(provider, None)
                return self.settings()
            if action == "load":
                data = image_api.keychain("read", service=service)
                require(isinstance(data, dict), "钥匙串中没有这家服务的视频配置")
            else:
                require(action == "save", "未知视频配置操作")
            url = image_api.base_url(data.get("url"))
            key = data.get("key")
            if key == "" and url == current.get("url"):
                key = current["key"]
            require(isinstance(key, str) and re.fullmatch(r"[!-~]{1,2048}", key), "请填写 API Key，更换服务地址需重新输入")
            models = data.get("models")
            require(isinstance(models, list) and 1 <= len(models) <= 30 and all(
                isinstance(m, str) and re.fullmatch(r"[\w./:@+-]{1,150}", m) for m in models), "请填写有效的模型 ID，最多 30 个")
            require(key not in url and not any(key in m for m in models), "请勿把密钥填入地址或模型 ID")
            remember = action == "load" or data.get("remember") is True
            profile = dict(url=url, key=key, models=list(dict.fromkeys(models)), remember=remember)
            if action == "save":
                if remember:
                    image_api.keychain("save", profile, service=service)
                elif current.get("remember"):
                    image_api.keychain("clear", service=service)
            self.entries[provider] = profile
            return self.settings()

    def snapshot(self, choice):
        with self.lock:
            for item in self.choices():
                if choice == item:
                    profile = self.entries[item["provider"]]
                    return dict(url=profile["url"], key=profile["key"], provider=item["provider"], model=item["model"])
        raise ValueError("视频 API 未配置或模型列表已变化，请在镜头的「管理」中重新载入并选择")
