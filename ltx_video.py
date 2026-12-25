"""LTX-2.5 ComfyUI graph for Colab. The canvas size is always the final exported size."""
import json
from pathlib import Path

from PIL import Image, ImageOps

from h3 import catalog, runner, suites, video
from h3.validation import digest, require, video_check

SCHEDULE = "1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0"
REFINE = "0.909375, 0.725, 0.421875, 0.0"


def sizes(job):
    _, output = video.dimensions(job.get("size", video.DEFAULT))
    factor = 2 if job["method"] == "ltxhd" else 1
    # Union-Control uses 1/2-size guide latents, so each base axis needs an even latent count.
    grid = 64 if job["videoModel"] in suites.CONTROL else 32
    base = tuple((n + grid * factor - 1) // (grid * factor) * grid for n in output)
    return base, tuple(n * factor for n in base), output


def graph(job):
    route = catalog.video_route(job)
    unet, text, vae, audio = [Path(p).name for p in catalog.GROUPS[route][:4]]
    control = job["videoModel"] in suites.CONTROL
    hd = job["method"] == "ltxhd"
    base, work, output = sizes(job)
    frames = job["duration"] * 24 + 1
    g = {}

    def node(kind, **inputs):
        key = str(len(g) + 1)
        g[key] = dict(class_type=kind, inputs=inputs)
        return [key, 0]

    model = node("UNETLoader", unet_name=unet, weight_dtype="default")
    encoder = node("CLIPLoader", clip_name=text, type="ltxv", device="default")
    v = node("VAELoader", vae_name=vae)
    a = node("VAELoader", vae_name=audio)
    prompt = node("CLIPTextEncode", clip=encoder, text=job["prompt"])
    cond = node("LTXVConditioning", positive=prompt, negative=node("ConditioningZeroOut", conditioning=prompt),
                frame_rate=24.0)
    pos, neg = cond, [cond[0], 1]
    latent = node("EmptyLTXVLatentVideo", width=base[0], height=base[1], length=frames, batch_size=1)
    audio_latent = node("LTXVEmptyLatentAudio", audio_vae=a, frames_number=frames, frame_rate=24, batch_size=1)
    images = [node("LTXVPreprocess", image=node("LoadImage", image=f"guide{i}.png"), img_compression=18)
              for i in range(len(job["refs"]))]
    def add_keyframe_guides(p_cond, n_cond, lat):
        for i, image in enumerate(images[1:], 1):
            last = i == len(images) - 1
            idx = -1 if last else (frames // 16) * 8
            guide = node("LTXVAddGuide", positive=p_cond, negative=n_cond, latent=lat, vae=v,
                         image=image, frame_idx=idx, strength=0.95 if last else 0.85)
            p_cond, n_cond, lat = guide, [guide[0], 1], [guide[0], 2]
        return p_cond, n_cond, lat

    if images:
        latent = node("LTXVImgToVideoInplace", image=images[0], latent=latent, vae=v, strength=1.0, bypass=False)
    guide_model = model
    if control:
        guide_model = node("LoraLoaderModelOnly", model=model, lora_name=Path(suites.UNION).name, strength_model=1.0)
        params = node("GetICLoRAParameters", iclora_model=guide_model)
        motion = node("GetVideoComponents", video=node("LoadVideo", file="pose.mp4"))
        guide = node("LTXVAddGuide", positive=pos, negative=neg, latent=latent, vae=v, image=motion,
                     frame_idx=0, strength=1.0, iclora_parameters=params)
        pos, neg, latent = guide, [guide[0], 1], [guide[0], 2]
    else:
        pos, neg, latent = add_keyframe_guides(pos, neg, latent)

    sampler = node("SamplerEulerAncestral", eta=0.0, s_noise=1.0)
    noise = node("RandomNoise", noise_seed=job["seed"])

    def sample(net, schedule, vid, snd, p_cond, n_cond):
        guider = node("LTXVDualCFGGuider", model=net, positive=p_cond, negative=n_cond, video_cfg=1.0, audio_cfg=1.0)
        joint = node("LTXVConcatAVLatent", video_latent=vid, audio_latent=snd)
        result = node("SamplerCustomAdvanced", noise=noise, guider=guider, sampler=sampler,
                      sigmas=node("ManualSigmas", sigmas=schedule), latent_image=joint)
        separate = node("LTXVSeparateAVLatent", av_latent=result)
        return separate, [separate[0], 1]

    latent, audio_latent = sample(guide_model, SCHEDULE, latent, audio_latent, pos, neg)
    if control or len(images) > 1:
        crop = node("LTXVCropGuides", positive=pos, negative=neg, latent=latent)
        pos, neg, latent = crop, [crop[0], 1], [crop[0], 2]
    if hd:
        up = node("LatentUpscaleModelLoader", model_name=Path(suites.UPSCALE).name)
        latent = node("LTXVLatentUpsampler", samples=latent, upscale_model=up, vae=v)
        if images:
            latent = node("LTXVImgToVideoInplace", image=images[0], latent=latent, vae=v, strength=1.0, bypass=False)
        if not control and len(images) > 1:
            pos, neg, latent = add_keyframe_guides(pos, neg, latent)
        latent, audio_latent = sample(model, REFINE, latent, audio_latent, pos, neg)
        if not control and len(images) > 1:
            crop = node("LTXVCropGuides", positive=pos, negative=neg, latent=latent)
            pos, neg, latent = crop, [crop[0], 1], [crop[0], 2]
    sound = node("LTXVAudioVAEDecode", samples=audio_latent, audio_vae=a)
    node("SaveAudio", audio=sound, filename_prefix="ltx_audio")
    pixels = node("VAEDecodeTiled", samples=latent, vae=v, tile_size=512, overlap=64,
                  temporal_size=64, temporal_overlap=16)
    pixels = node("ImageFromBatch", image=pixels, batch_index=0, length=frames - 1)
    if output != work:
        pixels = node("ImageCrop", image=pixels, width=output[0], height=output[1],
                      x=(work[0]-output[0])//2, y=(work[1]-output[1])//2)
    node("SaveVideo", video=node("CreateVideo", images=pixels, fps=24.0),
         filename_prefix="ltx_video", format="mp4", **{"format.codec": "auto"})
    return g


def run(folder):
    job = json.loads((folder / "job.json").read_text())
    require(job["videoModel"] in suites.LTX, "无效的 LTX 模型")
    catalog.check_files(catalog.video_route(job), verify=True)
    assets = folder.parent.parent / "assets"
    stage = folder / "H3"
    inputs = stage / ".runtime/handoff/input"
    inputs.mkdir(parents=True)
    (stage / "记录").mkdir()
    original = stage / "原片"
    original.mkdir()
    base, work, output = sizes(job)
    for i, ref in enumerate(job["refs"]):
        path = assets / (ref + ".png")
        require(digest(path) == ref, "首尾帧文件已变化")
        with Image.open(path, formats=["PNG"]) as pic:
            ImageOps.fit(pic.convert("RGB"), work, Image.Resampling.LANCZOS).save(inputs / f"guide{i}.png")
    if job["videoModel"] in suites.CONTROL:
        from h3.motion import skeleton
        clip = assets / (job["clip"] + ".mp4")
        require(digest(clip) == job["clip"], "动作视频已变化")
        skeleton(clip, inputs / "pose.mp4", base, job["duration"] * 24 + 1)
    workflow = graph(job)
    runner.record(stage / "workflow.json", workflow)
    runner.submit(stage, "sample", workflow)
    for mask, name in [("ltx_video_*.mp4", "base_v001.mp4"), ("ltx_audio_*.flac", "sound.flac")]:
        outputs = list((stage / ".runtime/out").glob(mask))
        require(len(outputs) == 1 and outputs[0].stat().st_size > 100, "LTX 输出缺失或重复")
        outputs[0].replace(original / name)
    video_check(original / "base_v001.mp4", list(output), 24 * job["duration"])


if __name__ == "__main__":
    run(Path.cwd())
