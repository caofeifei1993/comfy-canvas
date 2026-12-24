"""A100 profiles are lazy defaults. Only the specific route of a queued job is fetched."""
import json
from pathlib import Path

FILES = json.loads(Path(__file__).with_suffix(".json").read_text())
PROFILES = ("a100-auto", "a100-40", "a100-80")
OMNI = ("fastomni-40", "fastomni-80")
CONTROL = ("union-40", "union-80")
LTX = ("ltx25-40", "ltx25-80", *CONTROL)
VIDEO = (*LTX, *OMNI)
FLUX = ("klein4", "klein9")
UPSCALE = "latent_upscale_models/ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors"
POSE = "pose/pose_landmarker_lite.task"
UNION = "loras/ltx-2.3-22b-ic-lora-union-control-ref0.5.safetensors"
GROUPS, LABELS = {}, {}


def register(key, title, files):
    GROUPS[key] = files
    LABELS[key] = title


for tier, precision, vae, flux in (("40", "comfy-int8-convrot", "conv-", "4"),
                                   ("80", "bf16", "", "9")):
    label = "INT8" if tier == "40" else "BF16"
    core = [f"diffusion_models/ltx-2.5-22b-distilled-transformer-{precision}.safetensors",
            f"text_encoders/gemma4-12b-with-proj-ltx-2.5-{precision}.safetensors",
            f"vae/ltx-2.5-video-vae-{vae}bf16.safetensors", "vae/ltx-2.5-audio-vae-bf16.safetensors"]
    for prefix, title, extra in (("ltx25-", "文生 / 图生", []), ("union-", "动作控制", [UNION, POSE])):
        route = prefix + tier
        register(route, f"LTX-2.5 {label} · {title}", core + extra)
        register(route + "-hd", LABELS[route] + " · 两阶段", core + extra + [UPSCALE])
    fmt = "int8_convrot" if tier == "40" else "bf16"
    video_vae = "int8_convrot" if tier == "40" else "fp16"
    register("fastomni-" + tier, f"FastH3 Omni · {label}", [
        f"diffusion_models/fasth3_omniref_8step_pruned_{fmt}.safetensors",
        "text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
        f"vae/minimax_h3_video_vae_{video_vae}.safetensors", "vae/minimax_h3_audio_vae_fp32.safetensors"])
    encoder = "4" if flux == "4" else "8"
    register("klein" + flux, f"FLUX.2 Klein {flux}B · 生图 / 编辑", [
        f"diffusion_models/flux-2-klein-{flux}b.safetensors", f"text_encoders/qwen_3_{encoder}b.safetensors",
        "vae/flux2-vae.safetensors"])


def capacity(mib):
    # nvidia-smi reports usable MiB (e.g. 40536 or 81198), independent of host RAM.
    return 80 if mib >= 75 * 1024 else 40 if mib >= 37 * 1024 else 0


def supported(mib):
    limit = capacity(mib)
    return ([m for m in VIDEO if int(m.split("-")[-1]) <= limit],
            [m for m, minimum in zip(FLUX, (40, 80)) if minimum <= limit])


def tier_for(profile, mib):
    if profile not in PROFILES:
        return 0
    return min(capacity(mib), 40 if profile == "a100-40" else 80)


def video_route(job):
    model = job["videoModel"]
    ref = job.get("mode") == "ref2va"
    if ref != (model in OMNI or model in CONTROL):
        raise ValueError("请为当前生成模式选择匹配的视频模型")
    if job.get("effects") or job.get("upscale", "off") != "off":
        raise ValueError("新模型不支持 H3 效果或本地自动超分")
    if model in OMNI:
        if job.get("method", "omni8") != "omni8":
            raise ValueError("FastH3 Omni 使用专用 8 步采样")
        return model
    if model in CONTROL:
        if not job.get("clip") or len(job.get("refs", [])) > 1 or job.get("audio") or job.get("soundtrack"):
            raise ValueError("动作控制需要一段人物视频，可附一张首帧图，请关闭音轨参考")
    method = job.get("method", "ltx8")
    if method not in ("ltx8", "ltxhd"):
        raise ValueError("请选择 LTX-2.5 专用采样")
    return model + ("-hd" if method == "ltxhd" else "")
