"""Resolve all paths relative to this checkout or explicit, inherited settings."""

import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RUNTIME = ROOT / ".runtime"
NODES = HERE / "nodes"
PORT = 8197
CUDA = os.environ.get("FRAME_CUDA") == "1"
DESKTOP = Path.home() / "ComfyUI-Installs/ComfyUI"


def configured(key, fallback):
    # Resolve once before spawning workers with a different cwd.
    value = Path(os.environ.get(key) or fallback).expanduser().resolve()
    os.environ[key] = str(value)
    return value


def default_comfy():
    local = RUNTIME / "ComfyUI"
    if not (local / "main.py").is_file() and (DESKTOP / "ComfyUI/main.py").is_file():
        return DESKTOP / "ComfyUI"
    return local


COMFY = configured("FRAME_COMFY_DIR", default_comfy())
SHARED = configured("FRAME_SHARED_DIR", Path.home() / "ComfyUI-Shared")
MODELS = SHARED / "models"
