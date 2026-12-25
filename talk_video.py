"""Single-speaker Wan 2.1 InfiniteTalk via the built-in ComfyUI nodes.

Generate at the encoder's native 25 fps, extend with nine overlapping frames
and conform video to the canvas clock. Only the supplied dialogue is muxed.
"""
import json
from pathlib import Path
import subprocess as sp

from PIL import Image, ImageOps

from h3 import catalog, runner, video
from h3.validation import digest, require, video_check


def graph(job):
    require(catalog.video_route(job) == "infinitetalk", "无效对白任务")
    w, h = video.PRESETS[job["size"]]
    names = {Path(p).parts[0]: Path(p).name for p in catalog.TALK}
    g = {}

    def node(kind, **inputs):
        key = str(len(g) + 1)
        g[key] = dict(class_type=kind, inputs=inputs)
        return [key, 0]

    model = node("UNETLoader", unet_name=names["diffusion_models"], weight_dtype="default")
    model = node("LoraLoaderModelOnly", model=model, lora_name=names["loras"], strength_model=1.0)
    clip = node("CLIPLoader", clip_name=names["text_encoders"], type="wan", device="default")
    vae = node("VAELoader", vae_name=names["vae"])
    patch = node("ModelPatchLoader", name=names["model_patches"])
    encoder = node("AudioEncoderLoader", audio_encoder_name=names["audio_encoders"])
    voice = node("AudioEncoderEncode", audio_encoder=encoder, audio=node("LoadAudio", audio="line.wav"))
    start = node("LoadImage", image="start.png")
    pos = node("CLIPTextEncode", clip=clip, text=job["prompt"])
    neg = node("ConditioningZeroOut", conditioning=pos)
    count, batch = 0, None
    target = 25 * job["duration"]
    while count < target:
        overlap = 9 if batch else 0
        # Wan latent length must be 4k+1. Carry all earlier frames for the audio offset.
        length = min(81, max(17, ((target - count + overlap + 2) // 4) * 4 + 1))
        talk = node("WanInfiniteTalkToVideo", mode="single_speaker", model=model, model_patch=patch,
                    positive=pos, negative=neg, vae=vae, start_image=start, width=w, height=h,
                    length=length, audio_encoder_output_1=voice, audio_scale=1.0, motion_frame_count=9,
                    **({"previous_frames": batch} if batch else {}))
        samples = node("KSampler", model=talk, seed=job["seed"], steps=6, cfg=1.0,
                       sampler_name="euler", scheduler="normal", denoise=1.0, positive=[talk[0], 1],
                       negative=[talk[0], 2], latent_image=[talk[0], 3])
        frames = node("VAEDecode", samples=samples, vae=vae)
        if batch:
            frames = node("ImageFromBatch", image=frames, batch_index=overlap, length=length-overlap)
            frames = node("ImageBatch", image1=batch, image2=frames)
        batch = frames
        count += length - overlap
    node("SaveVideo", video=node("CreateVideo", images=batch, fps=25.0),
         filename_prefix="dialogue", format="mp4", **{"format.codec": "auto"})
    return g


def run(folder):
    job = json.loads((folder / "job.json").read_text())
    workflow = graph(job)
    catalog.check_files("infinitetalk", verify=True)
    assets = folder.parent.parent / "assets"
    stage = folder / "H3"
    source = stage / ".runtime/handoff/input"
    source.mkdir(parents=True)
    (stage / "记录").mkdir()
    original = stage / "原片"
    original.mkdir()
    portrait = assets / (job["refs"][0] + ".png")
    line = assets / (job["audio"] + ".wav")
    require(digest(portrait) == job["refs"][0] and digest(line) == job["audio"], "对白素材已变化")
    with Image.open(portrait, formats=["PNG"]) as image:
        ImageOps.fit(image.convert("RGB"), video.PRESETS[job["size"]], Image.Resampling.LANCZOS).save(source / "start.png")
    seconds = job["duration"]
    ff = ["ffmpeg", "-nostdin", "-v", "error", "-n"]
    sp.run([*ff, "-i", str(line), "-af", "apad", "-t", str(seconds+1), "-ar", "16000", "-ac", "1",
            str(source / "line.wav")], check=True)
    runner.record(stage / "workflow.json", workflow)
    runner.submit(stage, "sample", workflow)
    files = list((stage / ".runtime/out").glob("dialogue*.mp4"))
    require(len(files) == 1, "InfiniteTalk 未生成唯一视频")
    sp.run([*ff, "-i", str(files[0]), "-vf", "fps=24", "-frames:v", str(24*seconds), "-an",
            "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "16", str(original / "base_v001.mp4")], check=True)
    video_check(original / "base_v001.mp4", list(video.PRESETS[job["size"]]), 24*seconds)
    sp.run([*ff, "-i", str(line), "-af", "apad", "-t", str(seconds), str(original / "sound.flac")], check=True)


if __name__ == "__main__":
    run(Path.cwd())
