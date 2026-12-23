"""Pinned upstream artifacts and per-route requirements. No network or inference on import."""

import hashlib
import json

from .options import DB, EFFECTS, METHODS
from .paths import HERE, MODELS

H3 = json.loads((HERE / "models.json").read_text(encoding="utf-8"))
FILES = {**H3, **{"loras/" + row["file"]: row for row in DB.values()}}
SUPER = {
    "general": (
        "realesr-general-x4v3.pth",
        4885111,
        "8dc7edb9ac80ccdc30c3a5dca6616509367f05fbc184ad95b731f05bece96292",
    ),
    "anime": (
        "realesr-animevideov3.pth",
        2504012,
        "b8a8376811077954d82ca3fcf476f1ac3da3e8a68a4f4d71363008000a18b75d",
    ),
}
for name, size, sha in SUPER.values():
    release = "v0.2.5.0"
    FILES["upscale_models/" + name] = dict(
        size=size,
        sha256=sha,
        url=f"https://github.com/xinntao/Real-ESRGAN/releases/download/{release}/{name}",
    )

COMMON = [rel for rel in H3 if rel.startswith(("vae/", "text_encoders/"))]
REF = [rel for rel in H3 if "ref2va" in rel]
FL = [rel for rel in H3 if "fl2va" in rel]
GROUPS = {
    "ref2va": COMMON + REF,
    **{key: COMMON + FL + ["loras/" + DB[key]["file"]] for key in METHODS},
    "effects": ["loras/" + DB[key]["file"] for key in EFFECTS],
    "upscale": ["upscale_models/" + m[0] for m in SUPER.values()],
}
GROUPS["all"] = list(FILES)
LABELS = {
    "ref2va": "Ref2VA · Pika 6 步",
    "turbo8": "图生视频 · Turbo 8 步",
    "pika6": "图生视频 · Pika 6 步",
    "turbo4": "图生视频 · Turbo 4 步",
    "effects": "全部效果 LoRA",
    "upscale": "视频超分 · 通用和动漫",
    "all": "全部模型",
}


def checksum(path, cancel=None):
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(8 * 1024**2), b""):
            if cancel and cancel.is_set():
                raise InterruptedError("校验已停止")
            sha.update(block)
    return sha.hexdigest()


def installed(rel):
    path = MODELS / rel
    try:
        return path.is_file() and path.stat().st_size == FILES[rel]["size"]
    except OSError:
        return False


def required(route, effects=()):
    return GROUPS[route] + ["loras/" + DB[key]["file"] for key in effects]


def check_files(route, effects=(), *, verify=False):
    paths = []
    for rel in required(route, effects):
        path = MODELS / rel
        if not installed(rel):
            raise ValueError(f"缺少模型或大小不符 {rel}，请在「环境与模型」下载")
        if verify and checksum(path) != FILES[rel]["sha256"]:
            raise ValueError(f"模型摘要不符 {rel}，请移走错误文件后重新下载")
        paths.append(path)
    return paths
