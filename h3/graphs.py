"""Compile and check the canvas FL2VA graphs without importing ComfyUI or Torch."""

import copy
import hashlib
import json
import os
import re
import shutil
import struct
from pathlib import Path
from tempfile import TemporaryDirectory

from . import catalog, options, video
from .paths import CUDA
from .validation import check, digest, require

HERE = Path(__file__).resolve().parent
STAGES = ("encode", "sample", "audio", "decode")


def load(p):
    return json.loads(p.read_text(encoding="utf-8"))


def save(p, d):
    p.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


BASE = load(HERE / "workflow.json")
# Corresponds to Comfy-Org/workflow_templates/templates/video_pika_h3_flex_fl2va.json.
METHODS = options.METHODS
DB = options.DB
PIKA = DB["pika6"]["file"]
PIKA_SIGMAS = "1.0, 0.972973, 0.923077, 0.8, 0.571429, 0.333333, 0.0"


def method_for(data, shot, override=None):
    method = override if override is not None else shot.get("method", data.get("method", "turbo8"))
    require(method in METHODS, f"未知生成方法 {method!r}，可用方法 {METHODS}")
    return method


def configure(sm, method):
    require(
        sm["8"]["inputs"]["steps"] == 8 and sm["2"]["inputs"]["lora_name"] == DB["turbo8"]["file"],
        "八步基础图已变化，请检查四阶段基准",
    )
    if method == "pika6":
        sm["2"] = dict(
            class_type="LoraLoaderModelOnly",
            inputs=dict(model=["1", 0], lora_name=PIKA, strength_model=1.0),
        )
        sm["7"] = dict(class_type="KSamplerSelect", inputs=dict(sampler_name="lcm"))
        sm["8"] = dict(class_type="ManualSigmas", inputs=dict(sigmas=PIKA_SIGMAS))
    if method == "turbo4":
        sm["2"] = dict(
            class_type="LoraLoaderModelOnly",
            inputs=dict(model=["1", 0], lora_name=DB["turbo4"]["file"], strength_model=1.0),
        )
        sm["7"]["inputs"]["sampler_name"] = "euler"
        sm["8"]["inputs"]["steps"] = 4
    loaders = [v for v in sm.values() if "lora_name" in v["inputs"]]
    require(
        loaders == [sm["2"]] and sm["2"]["inputs"]["strength_model"] == 1.0,
        "只能使用当前方案的一份加速 LoRA，强度为 1",
    )
    require(
        sm["9"]["inputs"]["sampler"] == ["7", 0]
        and sm["9"]["inputs"]["sigmas"] == ["8", 0]
        and sm["5"]["class_type"] == "BasicGuider"
        and sm["5"]["inputs"]["model"] == ["16", 0]
        and sm["16"]["inputs"]["model"] == ["2", 0],
        "采样或模型连接变化",
    )


def finalize_model(sm):
    """Use native PyTorch SDPA on CUDA, after composing LoRAs and sigma shift."""
    if CUDA:
        model = sm.pop("16")["inputs"]["model"]
        for node in sm.values():
            if node["inputs"].get("model") == ["16", 0]:
                node["inputs"]["model"] = model


def frames_in_cache(p):
    with p.open("rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        require(n < 8 * 1024 * 1024, "条件头长度异常")
        header = json.loads(f.read(n))
    d = json.loads(header["__metadata__"]["h3_conditioning_json"])[0]
    opts = d["options"]["__dict__"]
    if "minimax_keyframes" not in opts:
        return []
    guides = opts["minimax_keyframes"]["__list__"]
    return [g["__dict__"]["resolved_frame_index"] for g in guides]


def fingerprint(o):
    return hashlib.sha256(json.dumps(o, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def compile_one(data, p, shot, override=None, lora_override=None):
    """返回本地图和文件交接表。show 和临时音轨只影响预演。"""
    project = data["project_id"]
    name, ver = shot["id"], shot["version"]
    for part in (project, name, ver):
        require(
            isinstance(part, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", part),
            f"工程代号、镜号和版本须为 1–48 位英文、数字、下划线或连字符：{part}",
        )
    width, height = data["preview_size"]
    work, output = video.dimensions(f"{width}x{height}")
    require(data["fps"] == 24 and data["work_size"] == list(work), "H3 工作尺寸或帧率与输出预设不符")
    seed = shot["seed"]
    require(type(seed) is int and 0 <= seed < 2**64, "种子须为无符号 64 位整数")
    require(isinstance(shot["prompt"], str) and shot["prompt"].strip(), name + " 缺少动作提示词")
    text_only = shot.get("mode") == "t2va"
    require(shot["guides"] == [] if text_only else 1 <= len(shot["guides"]) <= 3, "引导图与生成模式不匹配")
    raw = 5 + 17 * ((shot["frames"] + 11) // 17)
    require(124 <= raw <= 362, "此打包器限定 124–362 请求帧，超出时先单测")
    g = copy.deepcopy(BASE)
    video.configure(g, work, output)
    enc, sm, au, de = (g[k] for k in STAGES)
    method = method_for(data, shot, override)
    model = data.get("videoModel", "h3")
    sm["1"]["inputs"]["unet_name"] = catalog.checkpoint(dict(videoModel=model, method=method))
    configure(sm, method)
    extras = options.effects(data, shot, lora_override)
    locks = options.lock_assets(data, shot, p.parent)
    options.extra_nodes(sm, extras)
    if method == "turbo4":
        sm["17"] = dict(
            class_type="MiniMaxH3SigmaShift",
            inputs=dict(model=sm["16"]["inputs"]["model"], shift_video=6.0, shift_audio=3.0),
        )
        sm["16"]["inputs"]["model"] = ["17", 0]
    finalize_model(sm)
    enc["2"]["inputs"]["text"] = options.prompt_for(shot["prompt"], extras, locks)
    enc["4"]["inputs"]["length"] = sm["4"]["inputs"]["length"] = raw
    if text_only:
        # CLIPTextEncode without images is the H3 text-only condition. The sampler
        # creates its own EmptyMiniMaxH3LatentAV, so no encoder VAE or guides are used.
        del enc["3"], enc["4"]
    prev = "2"
    refs = []
    label = ver if ver.startswith(name + "_") else f"{name}_{ver}"
    if method != "turbo8":
        label += "_" + method
    if model != "h3":
        label += "_" + model
    if extras or locks:
        label += "_fx" + fingerprint([extras, locks])[:12]
    prefix = f"{project}_{label}"
    x, y, w, h = shot["crop"]
    for i, a in enumerate(shot["guides"]):
        img = (p.parent / a["png"]).resolve()
        sig = digest(img)
        require(not a.get("sha256") or sig == a["sha256"], f"{name} 参考图变化")
        file = f"{prefix}_{i}_{sig[:12]}.png"
        refs.append(dict(source=img.name, input=file, sha256=sig, frame=a["frame"]))
        j, k, z = str(5 + 2 * i), str(6 + 2 * i), str(40 + i)
        enc[j] = dict(class_type="LoadImage", inputs=dict(image=file))
        enc[z] = dict(class_type="ImageCrop", inputs=dict(image=[j, 0], width=w, height=h, x=x, y=y))
        enc[k] = dict(
            class_type="MiniMaxH3AddGuide",
            inputs=dict(
                positive=[prev, 0], latent=["4", 0], vae=["3", 0], image=[z, 0], frame_idx=a["frame"]
            ),
        )
        prev = k
    enc["20"]["inputs"]["conditioning"] = [prev, 0]
    ck = fingerprint([enc, [a["sha256"] for a in refs]])
    cond = f"{project}/{label}_{ck}"
    enc["20"]["inputs"]["filename_prefix"] = cond
    sm["3"]["inputs"]["conditioning_name"] = cond + ".safetensors"
    sm["6"]["inputs"]["noise_seed"] = seed
    sk = fingerprint([ck, sm])
    root = f"{project}/{label}_{sk}"
    transfers = [
        dict(stage="encode", node="20", prefix=cond, to="models/embeddings/" + cond + ".safetensors")
    ]
    for node, kind, graph in [("11", "video", de), ("12", "audio", au)]:
        out = root + "_" + kind
        stem = f"{prefix}_{sk}_{kind}.latent"
        sm[node]["inputs"]["filename_prefix"] = out
        graph["1"]["inputs"]["latent"] = stem
        transfers.append(dict(stage="sample", node=node, prefix=out, to="input/" + stem))
    de["4"]["inputs"]["length"] = shot["frames"]
    au["4"]["inputs"]["filename_prefix"] = root + "_sound"
    de["6"]["inputs"]["filename_prefix"] = root + "_keep" + str(shot["frames"])
    for step in STAGES:
        for item in g[step].values():
            for v in item["inputs"].values():
                if isinstance(v, list):
                    require(v[0] in g[step], step + " 节点引用缺失")
    manifest = dict(
        method=method,
        steps={"pika6": 6, "turbo8": 8, "turbo4": 4}[method],
        project=project,
        id=name,
        version=ver,
        seed=seed,
        requested=raw,
        keep=shot["frames"],
        conditions=ck,
        sampling=sk,
        references=refs,
        transfer=transfers,
        graphs={k: fingerprint(g[k]) for k in STAGES},
    )
    video.stamp(manifest, output)
    if text_only:
        manifest["mode"] = "t2va"
    if model != "h3":
        manifest["videoModel"] = model
    if extras:
        manifest["loras"] = extras
    if locks:
        manifest["continuity"] = locks
    return g, manifest


def pack(p, tag, dst, override=None, lora_override=None):
    data = load(p)
    check(data, p.parent, "结构")
    chosen = [s for s in data["shots"] if s["id"] == tag]
    require(len(chosen) == 1, "镜号不存在")
    one = chosen[0]
    check(
        dict(data, shots=[dict(one, dissolve_after=0)], target_frames=one["frames"], audio=""),
        p.parent,
        "检查",
    )
    require(dst.parent.is_dir() and not os.path.lexists(dst), "输出目录已存在或父目录不存在")
    g, m = compile_one(data, p, one, override, lora_override)
    if m.get("loras"):
        print("效果", [(x["id"], x["strength"]) for x in m["loras"]])
    if m.get("continuity"):
        print("固定描述与设定图摘要", [x["id"] for x in m["continuity"]])
    if m["method"] == "turbo4":
        print("试用 · 768p 权重用于", "×".join(map(str, data["work_size"])))
    with TemporaryDirectory(dir=dst.parent) as t:
        folder = Path(t) / "package"
        (folder / "input").mkdir(parents=True)
        for a, r in zip(one["guides"], m["references"]):
            f = folder / "input" / r["input"]
            shutil.copyfile(p.parent / a["png"], f)
            require(digest(f) == r["sha256"], "复制期间源文件变化")
        for k, v in g.items():
            save(folder / (k + ".json"), v)
        save(folder / "交接.json", m)
        require(not os.path.lexists(dst), "输出目录已经存在")
        folder.rename(dst)
    print(
        m["method"],
        m["steps"],
        "步 · 已在新目录中生成四份 API 图、输入图片和交接表。未写入 ComfyUI，未提交队列。",
    )
