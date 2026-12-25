"""Build the isolated ComfyUI stage command. No Desktop profile is required."""

import json
import sys
from pathlib import Path

from .paths import COMFY, CUDA, MODELS, NODES, PORT, SHARED


def command(folder):
    stage = Path(folder).resolve() / ".runtime"
    # A continuation reuses the original graph names in a private namespace.
    files = stage / "handoff" if (stage / "handoff").is_dir() else SHARED
    for path in (stage / "user", stage / "tmp", stage / "out", files / "input", files / "models/embeddings"):
        path.mkdir(parents=True, exist_ok=True)
    categories = ("diffusion_models", "text_encoders", "vae", "loras", "embeddings", "checkpoints", "latent_upscale_models", "audio_encoders", "model_patches")
    paths = {group: str(MODELS / group) for group in categories}
    paths.update(embeddings=str(files / "models/embeddings"), custom_nodes=str(NODES), is_default=True)
    if (files / "models/loras").is_dir():
        paths["loras"] += "\n" + str(files / "models/loras")
    config = stage / "frame.yaml"
    # JSON is also valid YAML. This quotes spaces, punctuation and Unicode paths.
    config.write_text(json.dumps({"frame": paths}, ensure_ascii=False), encoding="utf8")
    return [
        sys.executable,
        "-B",
        str(COMFY / "main.py"),
        "--listen",
        "127.0.0.1",
        "--port",
        str(PORT),
        "--offline",
        "--disable-auto-launch",
        "--use-pytorch-cross-attention",
        *([] if CUDA else ["--disable-pinned-memory"]),
        "--disable-all-custom-nodes",
        "--whitelist-custom-nodes",
        "conditioning.py",
        "ComfyUI-GGUF",
        *([] if CUDA else ["shot_memory.py", "ComfyUI-AppleSilicon-FP8", "ComfyUI-SolAttn-MPS"]),
        "--input-directory",
        str(files / "input"),
        "--output-directory",
        str(stage / "out"),
        "--temp-directory",
        str(stage / "tmp"),
        "--user-directory",
        str(stage / "user"),
        "--extra-model-paths-config",
        str(config),
    ]


def environment(sample=False):
    import os

    if CUDA:
        return {**os.environ, "FRAME_LOCAL_SAMPLE": "0"}
    return {
        **os.environ,
        "PYTORCH_MPS_HIGH_WATERMARK_RATIO": "1.1",
        "PYTORCH_MPS_LOW_WATERMARK_RATIO": "0.8",
        "FRAME_LOCAL_SAMPLE": str(int(sample)),
    }
