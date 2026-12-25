"""Pinned upstream artifacts and per-route requirements. No network or inference on import."""

import hashlib
import json

from . import suites
from .options import DB, EFFECTS, METHODS
from .paths import COMFY, CUDA, HERE, MODELS, RUNTIME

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
# Keep the existing "all" download size and scope for video installations.
Z_IMAGE = {
    "diffusion_models/z_image_turbo_bf16.safetensors": (
        12309866400, "2407613050b809ffdff18a4ac99af83ea6b95443ecebdf80e064a79c825574a6"),
    "text_encoders/qwen_3_4b.safetensors": (
        8044982048, "6c671498573ac2f7a5501502ccce8d2b08ea6ca2f661c458e708f36b36edfc5a"),
    "vae/ae.safetensors": (
        335304388, "afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38"),
}
for rel, (size, sha) in Z_IMAGE.items():
    FILES[rel] = dict(repo="Comfy-Org/z_image_turbo", revision="6fc90a3b1b653e935a0d175e260736de25b84df5",
                      source="split_files/" + rel, size=size, sha256=sha)
GROUPS["zimage"] = list(Z_IMAGE)
LABELS = {
    "ref2va": "Ref2VA · Pika 6 步",
    "turbo8": "图生视频 · Turbo 8 步",
    "pika6": "图生视频 · Pika 6 步",
    "turbo4": "图生视频 · Turbo 4 步",
    "effects": "全部效果 LoRA",
    "upscale": "视频超分 · 通用和动漫",
    "all": "MiniMax H3 全套与超分",
    "zimage": "图片生成 · Z-Image Turbo",
}

# Keep alternate checkpoints opt-in. The existing H3 "all" and "studio" sets
# must not acquire another 85 GiB of weights.
VIDEO_MODELS = ("h3", "sulphur3", "sulphur3-bf16")
S3_REVISION = "988224b9913740d60ee54b5a53c7a892467edc76"
S3_FILES = {
    "sulphur3": ("quantized/s3_w4a8.safetensors", 11433462056,
                  "6c496c746d380bc371e5b9ef0c81cbea4f107e8fba1ac3f6b7d821c4e96e9ae0"),
    "sulphur3-bf16": ("s3.safetensors", 40225724328,
                       "410bfffc7dd999a56dbabad5c2801bd67bcdc81557abfff513155b332d8c0a64"),
    "sulphur3-ref": ("s3_ref2va.safetensors", 40225730400,
                      "740f463914410e1daf0239cc6fcbe69834b32d79d2490387c54521e8dc94d5f7"),
}
H3_ROUTES = (*METHODS, "ref2va")
VIDEO_ROUTES = list(H3_ROUTES)
for variant, (source, size, sha) in S3_FILES.items():
    rel = "diffusion_models/" + source.split("/")[-1]
    FILES[rel] = dict(repo="SulphurAI/Sulphur-3", revision=S3_REVISION, source=source,
                      size=size, sha256=sha)
    for base in (("ref2va",) if variant == "sulphur3-ref" else METHODS):
        key = "sulphur3-ref2va" if base == "ref2va" else variant + "-" + base
        GROUPS[key] = [rel if name.startswith("diffusion_models/") else name for name in GROUPS[base]]
        VIDEO_ROUTES.append(key)
        suffix = "Ref2VA · 试验" if base == "ref2va" else (
            ("W4A8" if variant == "sulphur3" else "BF16") + " · " + LABELS[base].split(" · ")[-1])
        LABELS[key] = "Sulphur-3 · " + suffix


# Cloud-only families never enter the historical local or preloaded H3 groups.
FILES.update(suites.FILES)
GROUPS.update(suites.GROUPS)
LABELS.update(suites.LABELS)
TALK = json.loads((HERE / "infinitetalk.json").read_text(encoding="utf-8"))
FILES.update(TALK)
GROUPS["infinitetalk"] = list(TALK)
LABELS["infinitetalk"] = "InfiniteTalk · 单人对白"
CLOUD_VIDEO = (*VIDEO_MODELS, *suites.VIDEO, "infinitetalk")
CLOUD_ROUTES = (*VIDEO_ROUTES, "infinitetalk", *(k for k in suites.GROUPS if k not in suites.FLUX))


def video_route(job):
    model = job.get("videoModel", "h3")
    if model == "infinitetalk":
        if (job.get("mode") != "ref2va" or job.get("method") != "talk6" or len(job.get("refs", [])) != 1
                or not job.get("audio") or job.get("clip") or job.get("soundtrack") or job.get("effects")
                or job.get("upscale", "off") != "off" or job.get("size") not in ("864x480", "480x864")):
            raise ValueError("InfiniteTalk 需要一张人物图和一段对白录音，请使用横屏或竖屏 480p")
        return model
    if model in suites.VIDEO:
        return suites.video_route(job)
    if model not in VIDEO_MODELS:
        raise ValueError("不支持的视频模型")
    ref = job.get("mode") == "ref2va"
    base = "ref2va" if ref else job.get("method", "turbo8")
    if not ref and base not in METHODS:
        raise ValueError("不支持的采样配置")
    if model == "h3":
        return base
    return "sulphur3-ref2va" if ref else model + "-" + base


def checkpoint(job):
    return next(p.split("/", 1)[1] for p in GROUPS[video_route(job)] if p.startswith("diffusion_models/"))


QWEN21 = {
    "diffusion_models/qwen_image_2.1_int8_convrot.safetensors": (
        7256783064, "cb74113cb03faecd79611b01fd7fd642f0aa60d6f0b95086abee214d75eaa57d"),
    "text_encoders/qwen3vl_8b_int8_convrot.safetensors": (
        9350798360, "8bfd0f6e12abf2d2d697ecc888e5e90b0d6741d6708f05799f53afa560452e8f"),
    "vae/qwen_image_2.1_vae_bf16.safetensors": (
        675509688, "bb21f7473051e1ac368515dd3f2e15cd44d7a11748ee8823e1ddca3e4876b7c9"),
}
for rel, (size, sha) in QWEN21.items():
    FILES[rel] = dict(repo="Comfy-Org/Qwen-Image-2.1", revision="aacf31a6d48e707f352ecba714cee0680da3479b",
                      source=rel, size=size, sha256=sha)
POSE_LORA = "VNCCS_QI2_PoseStudioV1.1.safetensors"
FILES["loras/" + POSE_LORA] = dict(repo="MIUProject/VNCCS_PoseStudio_QI2.1",
    revision="7bec8407e327be44d0b5dd75adb43341fe6919a4", source=POSE_LORA, size=159436408,
    sha256="d03c0ca3dd47c0de4c26c9c56562d12e7c968442c9decbb14d4b16bd5db3843d")
GROUPS.update(qwen21=list(QWEN21), qwenpose=[*QWEN21, "loras/" + POSE_LORA])
LABELS.update(qwen21="Qwen-Image 2.1 · 文生图", qwenpose="Qwen-Image 2.1 · 人物换姿势（含文生图）")


def checksum(path, cancel=None, report=None):
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(8 * 1024**2), b""):
            if cancel and cancel.is_set():
                raise InterruptedError("校验已停止")
            sha.update(block)
            if report:
                report(handle.tell())
    return sha.hexdigest()


def model_path(rel):
    """ComfyUI searches our shared directory before its own model tree."""
    path = MODELS / rel
    if rel in FILES and not rel.startswith("upscale_models/") and not path.exists():
        alternate = COMFY / "models" / rel
        if alternate.is_file():
            return alternate
    return path


def installed(rel):
    path = model_path(rel)
    try:
        return path.is_file() and path.stat().st_size == FILES[rel]["size"]
    except OSError:
        return False


def required(route, effects=()):
    return GROUPS[route] + ["loras/" + DB[key]["file"] for key in effects]


def weight_identity(path):
    st = path.stat()
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def remember_verified(path, sha):
    """Only called after the Colab installer verifies the pinned SHA-256."""
    receipts = RUNTIME / "verified"
    receipts.mkdir(parents=True, exist_ok=True)
    (receipts / sha).write_text(json.dumps(weight_identity(path)))


def verified(path, sha):
    if CUDA:
        try:
            previous = json.loads((RUNTIME / "verified" / sha).read_text())
            if previous == weight_identity(path):
                return True
        except (OSError, ValueError):
            pass
    return checksum(path) == sha


def check_files(route, effects=(), *, verify=False):
    paths = []
    for rel in required(route, effects):
        path = model_path(rel)
        if not installed(rel):
            raise ValueError(f"缺少模型或大小不符 {rel}，请在「环境与模型」下载")
        if verify and not verified(path, FILES[rel]["sha256"]):
            raise ValueError(f"模型摘要不符 {rel}，请移走错误文件后重新下载")
        paths.append(path)
    return paths
