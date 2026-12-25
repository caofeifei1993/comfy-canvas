"""Still image jobs. A local submission is isolated from both H3 and the API client."""
import io
import json
from pathlib import Path
import secrets
import re
import sys

from PIL import Image, ImageOps

import image_api
from h3 import catalog, diagnostics, downloads, suites, style_lora
from h3.paths import MODELS, COMFY
from h3.validation import require, digest

SIZES = {
    "qwen21": ("1024x1024", "1280x768", "768x1280", "768x768"),
    "api": ("1024x1024", "1536x1024", "1024x1536"),
    "zimage": ("1024x1024", "1280x720", "720x1280", "768x768"),
    "checkpoint": ("512x512", "768x512", "512x768", "1024x1024", "1280x720", "720x1280"),
}


def checkpoints():
    names = set()
    for root in (MODELS / "checkpoints", COMFY / "models/checkpoints"):
        for file in root.rglob("*.safetensors"):
            if file.is_file() and not file.name.startswith("."):
                names.add(file.relative_to(root).as_posix())
    return sorted(names)


def inventory():
    group = downloads.summary("zimage")
    local = [dict(id="zimage", label="Z-Image Turbo · 中文", ready=not group["missing"], sizes=SIZES["zimage"])]
    local.extend(dict(id="ckpt:" + name, label=name, ready=True, sizes=SIZES["checkpoint"]) for name in checkpoints())
    return dict(local=local, apiSizes=SIZES["api"], download=group,
                directory=str(MODELS / "checkpoints"), installed=(COMFY / "main.py").is_file())


def cloud_plan(data, assets=None):
    model = data.get("model")
    require(model in ("qwen21", "qwenpose", *suites.FLUX), "不支持的 Colab 图片模型")
    require(data.get("size") in SIZES["qwen21"], "无效的图片尺寸")
    refs = data.get("refs", [])
    if model in suites.FLUX:
        require(type(refs) is list and len(refs) <= 2, "Klein 最多接收两张参考图")
    else:
        require(type(refs) is list and len(refs) == (2 if model == "qwenpose" else 0),
                "人物换姿势需要姿势图和人物图各一张，文生图不使用参考图")
    for k in refs:
        require(isinstance(k, str) and re.fullmatch("[a-f0-9]{64}", k), "图片编号无效")
        if assets is not None:
            p = assets / (k + ".png")
            require(p.is_file() and not p.is_symlink() and digest(p) == k, "参考图片已变化，请重新选择")
    require(len(set(refs)) == len(refs), "两张参考图不能相同")
    prompt, seed = data.get("prompt"), data.get("seed")
    require(isinstance(prompt, str) and 0 < len(prompt.strip()) <= 6000, "请填写图片提示词")
    require(seed is None or type(seed) is int and 0 <= seed < 2**32, "种子范围为 0 到 4294967295")
    style = style_lora.validate(data["style"], model, assets) if "style" in data else None
    return dict(mode="txt2img", **({"style": style} if style else {}), provider=data["provider"], model=model, prompt=prompt.strip(), refs=refs,
                size=data["size"], seed=secrets.randbits(32) if seed is None else seed)


# Compatibility with older worker extensions.
qwen_plan = cloud_plan


def plan(data, credentials, assets=None):
    require(isinstance(data, dict), "生图参数无效")
    provider, model = data.get("provider"), data.get("model")
    if provider == "colab" or (provider == "local" and model in ("qwen21", "qwenpose", *suites.FLUX)):
        job = cloud_plan(data, assets)
        if provider == "local":
            require((COMFY / "main.py").is_file(), "请先安装 ComfyUI")
            catalog.check_files(model)
        return job, None
    prompt, size = data.get("prompt"), data.get("size")
    require(isinstance(prompt, str) and 0 < len(prompt.strip()) <= 6000, "请填写 1 到 6000 字图片提示词")
    require(provider in ("api", "local"), "请选择本地模型或 API")
    job = dict(mode="txt2img", provider=provider, model=model, prompt=prompt.strip(), size=size)
    config = None
    if provider == "api":
        config = credentials.snapshot(data.get("url"), model)
        family = "api"
    else:
        require((COMFY / "main.py").is_file(), "请先运行「安装环境.command」安装 ComfyUI")
        require(diagnostics.free_gib(MODELS) > 4, "本地生图需要预留 4 GiB 空间")
        if model == "zimage":
            catalog.check_files("zimage")
            family = "zimage"
        else:
            require(isinstance(model, str) and model.startswith("ckpt:") and model[5:] in checkpoints(),
                    "请从本机 checkpoints 中选择 SD 1.5 或 SDXL 完整模型")
            family = "checkpoint"
        seed = data.get("seed")
        require(seed is None or type(seed) is int and 0 <= seed <= 4294967295, "种子范围为 0 到 4294967295")
        job["seed"] = secrets.randbits(32) if seed is None else seed
    require(size in SIZES[family], "请选择当前模型支持的尺寸")
    return job, config


def qwen_graph(job):
    """Qwen-Image 2.1 and VNCCS use pose first, identity second."""
    width, height = map(int, job["size"].split("x"))
    pose = job["model"] == "qwenpose"
    def node(kind, **fields):
        return dict(class_type=kind, inputs=fields)
    prompt = job["prompt"]
    if pose:
        prompt = ("Replace the pose of <image 2> with the pose of <image 1>. Preserve the identity, face, "
                  "hair and full outfit of the person in <image 2>. Do not include the mannequin. " + prompt)
    g = {
        "1": node("UNETLoader", unet_name="qwen_image_2.1_int8_convrot.safetensors", weight_dtype="default"),
        "2": node("CLIPLoader", clip_name="qwen3vl_8b_int8_convrot.safetensors", type="qwen_image"),
        "3": node("VAELoader", vae_name="qwen_image_2.1_vae_bf16.safetensors"),
        "4": node("TextEncodeQwenImage21", clip=["2",0], prompt=prompt, negative_prompt="",
                  resolution=0 if pose else width, vae=["3",0]),
        "6": node("KSampler", model=["9" if pose else "1",0], seed=job["seed"], steps=25 if pose else 40,
                  cfg=1.0, sampler_name="euler", scheduler="simple", denoise=1.0,
                  positive=["4",0], negative=["4",1], latent_image=["4",2] if pose or width == height else ["5",0]),
        "7": node("VAEDecode", samples=["6",0], vae=["3",0]),
        "8": node("SaveImage", images=["7",0], filename_prefix="frame_image"),
    }
    if pose:
        g["9"] = node("LoraLoaderModelOnly", model=["1",0], lora_name=catalog.POSE_LORA, strength_model=1.0)
        for i, name in enumerate(("pose.png", "person.png"), 1):
            g[str(i+9)] = node("LoadImage", image=name)
            g["4"]["inputs"]["images.image_"+str(i)] = [str(i+9),0]
    elif width != height:
        g["5"] = node("EmptyLatentImage", width=width, height=height, batch_size=1)
    return g


def klein_graph(job):
    width, height = map(int, job["size"].split("x"))
    unet, text, vae_name = [Path(p).name for p in catalog.GROUPS[job["model"]]]
    graph = {}

    def add(kind, **inputs):
        key = str(len(graph) + 1)
        graph[key] = dict(class_type=kind, inputs=inputs)
        return [key, 0]

    model = add("UNETLoader", unet_name=unet, weight_dtype="default")
    if style := job.get("style"):
        model = add("LoraLoaderModelOnly", model=model, lora_name=style["id"]+".safetensors",
                    strength_model=style["strength"])
    clip = add("CLIPLoader", clip_name=text, type="flux2", device="default")
    vae = add("VAELoader", vae_name=vae_name)
    pos = add("CLIPTextEncode", clip=clip, text=job["prompt"])
    neg = add("ConditioningZeroOut", conditioning=pos)
    for i in range(len(job["refs"])):
        img = add("LoadImage", image=f"ref{i}.png")
        latent = add("VAEEncode", pixels=img, vae=vae)
        pos = add("ReferenceLatent", conditioning=pos, latent=latent)
        neg = add("ReferenceLatent", conditioning=neg, latent=latent)
    target = add("EmptyFlux2LatentImage", width=width, height=height, batch_size=1)
    guider = add("CFGGuider", model=model, positive=pos, negative=neg, cfg=1.0)
    sigmas = add("Flux2Scheduler", steps=4, width=width, height=height)
    result = add("SamplerCustomAdvanced", noise=add("RandomNoise", noise_seed=job["seed"]),
                 guider=guider, sampler=add("KSamplerSelect", sampler_name="euler"),
                 sigmas=sigmas, latent_image=target)
    add("SaveImage", images=add("VAEDecode", samples=result, vae=vae), filename_prefix="frame_image")
    return graph


def graph(job):
    if job["model"] in suites.FLUX:
        return klein_graph(job)
    if job["model"] in ("qwen21", "qwenpose"):
        return qwen_graph(job)
    width, height = map(int, job["size"].split("x"))
    turbo = job["model"] == "zimage"

    def node(kind, **inputs):
        return dict(class_type=kind, inputs=inputs)

    g = {}
    if turbo:
        g.update({
            "1": node("UNETLoader", unet_name="z_image_turbo_bf16.safetensors", weight_dtype="default"),
            "2": node("CLIPLoader", clip_name="qwen_3_4b.safetensors", type="lumina2", device="default"),
            "3": node("VAELoader", vae_name="ae.safetensors"),
            "4": node("ModelSamplingAuraFlow", model=["1", 0], shift=3.0),
        })
        model, clip, vae = ["4", 0], ["2", 0], ["3", 0]
    else:
        g["1"] = node("CheckpointLoaderSimple", ckpt_name=job["model"][5:])
        model, clip, vae = ["1", 0], ["1", 1], ["1", 2]
    g["5"] = node("CLIPTextEncode", text=job["prompt"], clip=clip)
    g["6"] = node("ConditioningZeroOut", conditioning=["5", 0]) if turbo else node("CLIPTextEncode", text="", clip=clip)
    g["7"] = node("EmptySD3LatentImage" if turbo else "EmptyLatentImage", width=width, height=height, batch_size=1)
    g["8"] = node("KSampler", model=model, seed=job["seed"], steps=8 if turbo else 24, cfg=1.0 if turbo else 7.0,
                  sampler_name="res_multistep" if turbo else "euler", scheduler="simple" if turbo else "normal",
                  positive=["5", 0], negative=["6", 0], latent_image=["7", 0], denoise=1.0)
    g["9"] = node("VAEDecode", samples=["8", 0], vae=vae)
    g["10"] = node("SaveImage", images=["9", 0], filename_prefix="frame_image")
    return g


def run_local(folder, job):
    from h3 import runner
    if job["model"] in ("qwen21", "qwenpose", *suites.FLUX):
        catalog.check_files(job["model"], verify=True)
        assets = folder.parent.parent / "assets"
        cloud_plan(job, assets)
        inputs = folder / ".runtime/handoff/input"
        inputs.mkdir(parents=True, exist_ok=True)
        if style := job.get("style"):
            import shutil
            folder_loras = inputs.parent / "models/loras"
            folder_loras.mkdir(parents=True, exist_ok=True)
            name = style["id"]+".safetensors"
            shutil.copyfile(assets / name, folder_loras / name)
        for n, ref in enumerate(job["refs"]):
            with Image.open(assets / (ref+".png"), formats=["PNG"]) as im:
                rgb = im.convert("RGB")
                if job["model"] in suites.FLUX:
                    rgb.thumbnail((1152,1152), Image.Resampling.LANCZOS)
                    size = tuple(max(16, dim // 16 * 16) for dim in rgb.size)
                    rgb.resize(size, Image.Resampling.LANCZOS).save(inputs / f"ref{n}.png")
                    continue
                if n == 0:
                    size = tuple(map(int, job["size"].split("x")))
                    rgb = ImageOps.pad(rgb, size, Image.Resampling.LANCZOS, color=rgb.getpixel((0,0)))
                else:
                    rgb.thumbnail((1152,1152), Image.Resampling.LANCZOS)
                rgb.save(inputs / ("person.png" if n else "pose.png"))
    elif job["model"] == "zimage":
        catalog.check_files("zimage", verify=True)
    else:
        require(job["model"][5:] in checkpoints(), "本地模型已移走，请重新选择")
    (folder / "记录").mkdir(exist_ok=True)
    workflow = graph(job)
    runner.record(folder / "workflow.json", workflow)
    runner.submit(folder, "image", workflow)
    files = list((folder / ".runtime/out").glob("frame_image_*.png"))
    require(len(files) == 1, "没有找到本次生成的图片")
    return files[0].read_bytes()


def save_image(folder, raw):
    with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as pic:
        require(pic.width * pic.height <= 25_000_000, "图片尺寸超过限制")
        rgb = ImageOps.exif_transpose(pic).convert("RGBA" if "A" in pic.getbands() else "RGB")
        rgb.info.clear()
        rgb.save(folder / "image.partial.png", format="PNG")
    (folder / "image.partial.png").replace(folder / "image.png")


def run(folder):
    job = json.loads((folder / "job.json").read_text())
    if job["provider"] == "api":
        try:
            config = json.load(sys.stdin)
            raw = image_api.generate(config, job)
        except ValueError as exc:
            # Never echo provider response bodies, URLs, or credentials to logs.
            if str(exc).startswith(("图片 API ", "图片服务", "生成图片超过", "下载生成图片", "仅支持公开")):
                raise SystemExit(str(exc)) from None
            raise SystemExit("无法解析图片服务响应，请检查 API 格式") from None
        except Exception:
            raise SystemExit("图片 API 连接失败或超时，请核对网络及服务商任务状态") from None
    else:
        raw = run_local(folder, job)
    try:
        save_image(folder, raw)
    except Exception:
        raise SystemExit("生成结果不是有效图片，支持 PNG、JPEG、WebP") from None


if __name__ == "__main__":
    run(Path.cwd())
