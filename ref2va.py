"""Build and verify Pika Ref2VA API graphs. Only the explicit 执行 --run route starts ComfyUI."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import sys
from tempfile import TemporaryDirectory

HOME = Path.home()
SHARED = HOME / "ComfyUI-Shared"
RUNNER = HOME / ".codex/skills/h3-comfy/scripts"
MODEL = "minimax_h3_ref2va_pruned_int8_convrot.safetensors"
LORA = "pika_h3_flex_ref2va_v1_bf16.safetensors"
# Comfy-Org/MiniMax-H3, revision 4b53a35191437de05370da548e59aeabe2a5a09a.
WEIGHTS = {
    "diffusion_models/"+MODEL: (20970379616, "9255f52b6677845ad238f20dfaafa94727053694127ab7f255c048f0f9365779"),
    "loras/"+LORA: (1956172304, "de3745ceb7d8d5c20898dd8fa3a05f1c0b00089ccd55297b2a8bab95c766b0e0"),
}
PROJECTOR = "text_encoders/Qwen3-VL-32B-Instruct-MiniMax-H3-L0-49-mmproj-F32.gguf"


def need(ok, message):
    if not ok:
        raise ValueError(message)


def missing_weights():
    models = SHARED / "models"
    return [name for name, (size, _) in WEIGHTS.items()
            if not (models / name).is_file() or (models / name).stat().st_size != size]


def sources(plan):
    for i, key in enumerate(plan["refs"]):
        yield ("image", i, key, "png")
    if plan.get("clip"):
        yield ("video", 0, plan["clip"], "mp4")
    if plan.get("audio"):
        yield ("audio", 0, plan["audio"], "wav")


def reference_prompt(plan):
    """Fill in media labels when given ordinary text. Keep explicit bindings intact."""
    tags = [f"<Picture {i+1}>" for i in range(len(plan["refs"]))]
    if plan.get("clip"):
        tags.append("<Video 1>")
    if plan.get("audio") or plan.get("soundtrack"):
        tags.append("<Audio 1>")
    text = plan["prompt"].strip()
    for label in re.findall(r"<(?:Picture|Video|Audio)\s+\d+>", text):
        need(label in tags, f"提示词引用了未添加的素材 {label}")
    missing = [t for t in tags if t not in text]
    if not missing:
        return text
    bindings = []
    images = [t for t in missing if "Picture" in t]
    if images:
        bindings.append("参考" + "、".join(images) + "中的主体和外观")
    if "<Video 1>" in missing:
        bindings.append("参考<Video 1>的动作节奏和运镜")
    if "<Audio 1>" in missing:
        bindings.append("参考<Audio 1>的声音")
    return "，".join(bindings) + "。\n" + text


def build(plan, h):
    need(plan["mode"] == "ref2va" and plan["method"] == "pika6", "Ref2VA 只使用专用 Pika 6 步")
    need(re.fullmatch("[a-f0-9]{32}", plan["id"]), "无效任务号")
    need(5 <= plan["duration"] <= 15 and type(plan["duration"]) is int, "时长无效")
    need(plan["prompt"].strip() and 0 <= plan["seed"] < 2**32, "提示词或种子无效")
    need(not plan["soundtrack"] or (plan["clip"] and not plan["audio"]), "请选一条参考音轨")
    project = "Canvas_" + plan["id"]
    keep = plan["duration"]*24
    length = 5+17*((keep+11)//17)
    graphs = copy.deepcopy(h.BASE)
    enc, sm, au, dec = [graphs[stage] for stage in h.STAGES]
    extras = h.options.resolve(plan["effects"])
    h.configure(sm, "pika6")
    sm["1"]["inputs"]["unet_name"] = MODEL
    sm["2"]["inputs"]["lora_name"] = LORA
    h.options.extra_nodes(sm, extras)
    sm["6"]["inputs"]["noise_seed"] = plan["seed"]
    sm["4"]["inputs"]["length"] = length
    dec["4"]["inputs"]["length"] = keep
    # Only conditioning is staged. Sampling creates the same empty AV latent afresh.
    del enc["2"]
    inputs = dict(clip=["1", 0], vae=["3", 0], prompt=h.options.prompt_for(reference_prompt(plan), extras, []),
                  width=864, height=480, length=length, ref_image_size="match")
    enc["4"] = dict(class_type="MiniMaxH3ReferenceToVideo", inputs=inputs)
    enc["20"]["inputs"]["conditioning"] = ["4", 0]
    if plan["soundtrack"] or plan["audio"]:
        enc["5"] = copy.deepcopy(au["2"])
        inputs["audio_vae"] = ["5", 0]
    refs = []
    for kind, i, key, ext in sources(plan):
        need(re.fullmatch("[a-f0-9]{64}", key), "无效参考文件")
        filename = f"{project}_{kind}_{i}_{key[:12]}.{ext}"
        if kind == "image":
            node = str(10+i)
            enc[node] = dict(class_type="LoadImage", inputs=dict(image=filename))
            inputs[f"ref_images.ref_image_{i}"] = [node, 0]
        elif kind == "video":
            enc["30"] = dict(class_type="LoadVideo", inputs=dict(file=filename))
            enc["31"] = dict(class_type="GetVideoComponents", inputs=dict(video=["30", 0]))
            inputs["ref_videos.ref_video_0"] = ["31", 0]
            if plan["soundtrack"]:
                inputs["ref_video_audios.ref_video_audio_0"] = ["31", 1]
                kind = "video_audio"
        else:
            enc["32"] = dict(class_type="LoadAudio", inputs=dict(audio=filename))
            inputs["ref_audios.ref_audio_0"] = ["32", 0]
        refs.append(dict(kind=kind, input=filename, sha256=key, source=f"{key}.{ext}"))
    need(refs and len(plan["refs"]) <= 3, "请添加参考素材")
    cond = f"{project}/Ref2VA_{h.fingerprint(enc)}"
    enc["20"]["inputs"]["filename_prefix"] = cond
    sm["3"]["inputs"]["conditioning_name"] = cond+".safetensors"
    transfers = [dict(stage="encode", node="20", prefix=cond, to="models/embeddings/"+cond+".safetensors")]
    root = f"{project}/Pika6_{h.fingerprint(sm)}"
    for node, kind, decode in [("11","video",dec), ("12","audio",au)]:
        stem = f"{project}_{kind}.latent"
        prefix = root+"_"+kind
        sm[node]["inputs"]["filename_prefix"] = prefix
        decode["1"]["inputs"]["latent"] = stem
        transfers.append(dict(stage="sample", node=node, prefix=prefix, to="input/"+stem))
    au["4"]["inputs"]["filename_prefix"] = root+"_sound"
    dec["6"]["inputs"]["filename_prefix"] = root+"_keep"+str(keep)
    for stage, graph in graphs.items():
        for node in graph.values():
            for value in node["inputs"].values():
                if isinstance(value, list):
                    need(value[0] in graph, stage+" 工作流引用缺失")
    receipt = dict(method="pika6", mode="ref2va", steps=6, project=project, keep=keep, requested=length,
                   seed=plan["seed"], references=refs, transfer=transfers, loras=extras,
                   graphs={k:h.fingerprint(v) for k,v in graphs.items()})
    return graphs, receipt


def verify_condition(path, refs):
    # This mode stores unordered-in-time reference blocks, not keyframe indices.
    with path.open("rb") as handle:
        n = struct.unpack("<Q",handle.read(8))[0]
        need(0 < n <= 8*1024**2, "Ref2VA 条件头长度异常")
        header = json.loads(handle.read(n))
    meta = json.loads(header["__metadata__"]["h3_conditioning_json"])[0]
    blocks = meta["options"]["__dict__"]["minimax_refs"]["__list__"]
    kinds = [b["__dict__"]["kind"] for b in blocks]
    need(kinds == [r["kind"] for r in refs], "Ref2VA 编码结果与输入素材不一致")
    for block in blocks:
        item = block["__dict__"]
        fields = (["latent"] if item["kind"] != "audio" else [])
        if "audio" in item["kind"]:
            fields.append("audio_latent")
        for field in fields:
            need(item[field]["__tensor__"] in header, "参考素材缺少编码张量")


def check_models(h, extras):
    # Reuse installed encoder/VAEs, never require FL2VA acceleration weights for Ref2VA.
    models = {name: pair for name, pair in WEIGHTS.items()}
    for group in ("text_encoders","vae"):
        for name,size in h.types[group]:
            models[group+"/"+name] = (size, None)
    models[PROJECTOR] = (2381088416, None)
    for effect in extras:
        row = h.DB[effect["id"]]
        models["loras/"+row["file"]] = (row["size"],row["sha256"])
    for rel, (size, sha) in models.items():
        path = SHARED/"models"/rel
        need(path.is_file() and path.stat().st_size==size, "缺失或大小不符 "+rel)
        if sha:
            need(h.digest(path)==sha, "权重摘要不符 "+rel)
    return models


def execute(folder, graphs, receipt, runner):
    # A new job always has a unique directory. A second attempt must never re-submit a stage.
    h = runner.h
    logs = folder/"记录"
    need(not logs.exists(), "任务已开始过，请查看记录，避免重复投递")
    models = check_models(h,receipt["loras"])
    logs.mkdir()
    runner.record(logs/"版本.json", dict(job=receipt,weights=models))
    for ref in receipt["references"]:
        runner.install_file(folder/"input"/ref["input"], SHARED/"input"/ref["input"], ref["sha256"])
    out = folder/".runtime/out"
    for stage in h.STAGES:
        need(min(shutil.disk_usage(p).free for p in (folder,SHARED)) > 9*1024**3, "可用空间不足 9 GiB")
        pairs = runner.outputs(stage,graphs,receipt,folder)
        masks = [prefix+"_*"+path.suffix for prefix,path in pairs]
        need(not any(p.exists() for _,p in pairs), "存在同名中间结果，已停止")
        before = [set(out.glob(mask)) for mask in masks]
        result = runner.submit(folder,stage,graphs[stage])
        paths = []
        for (_,dest),old,mask in zip(pairs,before,masks):
            fresh = list(set(out.glob(mask))-old)
            need(len(fresh)==1 and fresh[0].is_file() and fresh[0].stat().st_size>100, "阶段输出异常 "+stage)
            runner.install_file(fresh[0],dest,h.digest(fresh[0]))
            paths.append(dest)
        if stage=="encode":
            verify_condition(paths[0],receipt["references"])
        else:
            runner.check_result(stage,paths,receipt)
        runner.record(logs/(stage+".成功.json"), dict(**result,sha256=[h.digest(p) for p in paths]))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["打包","核包","执行"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    need((args.action=="执行")==args.run, "执行需要明确传入 --run")
    sys.dont_write_bytecode=True
    sys.path.insert(0,str(RUNNER))
    import 单镜 as runner
    h = runner.h
    folder = args.folder.resolve()
    plan = h.load(folder/"镜头表.json")
    graphs, receipt = build(plan, h)
    package = folder/"H3"
    if args.action=="打包":
        with TemporaryDirectory(dir=folder) as temp:
            stage = Path(temp)/"H3"
            (stage/"input").mkdir(parents=True)
            for ref in receipt["references"]:
                src = folder/ref["source"]
                shutil.copyfile(src,stage/"input"/ref["input"])
            for key,graph in graphs.items():
                h.save(stage/(key+".json"),graph)
            h.save(stage/"交接.json",receipt)
            need(not package.exists(), "任务目录已存在")
            stage.rename(package)
    need(receipt==h.load(package/"交接.json"), "交接表不符")
    for key,graph in graphs.items():
        need(graph==h.load(package/(key+".json")), "工作流不符 "+key)
    for ref in receipt["references"]:
        need(h.digest(package/"input"/ref["input"])==ref["sha256"], "参考文件已变化")
    print("Ref2VA · Pika 6 步 · 四阶段核对通过", flush=True)
    if args.run:
        execute(package,graphs,receipt,runner)


if __name__=="__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, TypeError, IndexError, struct.error) as exc:
        sys.exit(f"Ref2VA 未完成 · {exc}")
