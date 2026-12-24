"""Lightweight, offline environment inventory. Never starts a server or loads weights."""

import importlib.util
import platform
import shutil
import socket
import subprocess
import sys
from functools import lru_cache
from importlib import metadata

from .catalog import GROUPS, suites
from .downloads import summary
from .paths import COMFY, CUDA, MODELS, NODES, PORT, ROOT, SHARED


def free_gib(path):
    while not path.exists() and path.parent != path:
        path = path.parent
    return round(shutil.disk_usage(path).free / 2**30, 1)


def occupied(port=PORT):
    with socket.socket() as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


@lru_cache
def modules():
    missing = [
        mod
        for mod in (
            "PIL",
            "torch",
            "torchvision",
            "numpy",
            "gguf",
            "safetensors",
            "av",
            "transformers",
            "comfy_aimdo",
            "comfy_kitchen",
            "yaml",
            "aiohttp",
            "sentencepiece",
            "scipy",
            "sqlalchemy",
            "alembic",
            "comfyui_frontend_package",
            "tokenizers",
            "torchsde",
            "psutil",
            "requests",
            "pydantic",
            "einops",
        )
        if not importlib.util.find_spec(mod)
    ]

    try:
        metadata.version("protobuf")
    except metadata.PackageNotFoundError:
        missing.append("protobuf")
    return missing


@lru_cache
def upscale_missing():
    return [
        m
        for m in ("PIL", "torch", "torchvision", "numpy", "spandrel")
        if not importlib.util.find_spec(m)
    ]


def problems():
    bad = []
    if CUDA:
        if platform.system() != "Linux" or not shutil.which("nvidia-smi"):
            bad.append("Colab 生成需要 Linux 和 NVIDIA GPU")
    elif platform.system() != "Darwin" or platform.machine() != "arm64":
        bad.append("完整生成环境需要原生 Apple Silicon macOS")
    elif int(platform.mac_ver()[0].split(".")[0]) < 14:
        bad.append("推荐环境需要 macOS 14 或更新版本")
    if not (3, 11) <= sys.version_info[:2] <= (3, 13):
        bad.append("需要 Python 3.11–3.13")
    for exe in ("ffmpeg", "ffprobe"):
        if not shutil.which(exe):
            bad.append("缺少 " + exe)
    if modules():
        bad.append("缺少依赖 " + "、".join(modules()))
    if not (COMFY / "main.py").is_file():
        bad.append("未找到 ComfyUI 的 main.py")
    else:
        bad.extend(check_nodes())
    if not all((NODES / f).is_file() for f in ("conditioning.py", "shot_memory.py")):
        bad.append("缺少项目内的 H3 节点")
    if min(free_gib(ROOT), free_gib(SHARED)) <= 9:
        bad.append("请为画布和模型目录各预留超过 9 GiB")
    return bad


def check_nodes():
    bad = []
    for rel in (
        "comfyui_version.py",
        "comfy_extras/nodes_minimax_h3.py",
        "custom_nodes/ComfyUI-GGUF/nodes.py",
        *(() if CUDA else (
            "custom_nodes/ComfyUI-SolAttn-MPS/__init__.py",
            "custom_nodes/ComfyUI-AppleSilicon-FP8/__init__.py",
        )),
    ):
        if not (COMFY / rel).is_file():
            bad.append("缺少 " + rel)
    gguf = COMFY / "custom_nodes/ComfyUI-GGUF/loader.py"
    source = gguf.read_text(errors="replace") if gguf.is_file() else ""
    if "qwen3vl_merger" not in source or 'if arch == "qwen2vl":' in source:
        bad.append("缺少 Qwen3-VL 投影适配")
    return bad


@lru_cache
def memory_gib():
    if platform.system() == "Darwin":
        try:
            return round(
                int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"], timeout=2)) / 2**30
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return None


def inspect(*, busy=False):
    issues = problems()
    if not busy and occupied():
        issues.append(f"端口 {PORT} 已占用")
    return dict(
        memory=memory_gib(),
        python=platform.python_version(),
        platform=f"macOS {platform.mac_ver()[0]} · Apple Silicon"
        if platform.system() == "Darwin" and platform.machine() == "arm64"
        else f"{platform.system()} · {platform.machine()}",
        comfy=str(COMFY),
        models=str(MODELS),
        free=free_gib(MODELS),
        issues=issues,
        upscaleMissing=upscale_missing(),
        groups=[summary(group) for group in GROUPS if group not in suites.GROUPS],
    )
