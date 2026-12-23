"""可以在无 ComfyUI 环境检查镜头。不要把独立设定图冒充 FL2VA 定时引导帧。"""

import hashlib
import json
import math
import re
from pathlib import Path

DB = json.loads(Path(__file__).with_name("loras.json").read_text(encoding="utf-8"))
METHODS = tuple(k for k, row in DB.items() if row["kind"] == "accelerator")
EFFECTS = tuple(k for k, row in DB.items() if row["kind"] == "effect")


def resolve(items):
    if not isinstance(items, list):
        raise ValueError("loras 必须是列表，空列表表示不加效果")
    chosen = {}
    for item in items:
        if isinstance(item, str):
            item = {"id": item}
        if not isinstance(item, dict) or set(item) - {"id", "strength"} or item.get("id") not in EFFECTS:
            raise ValueError(f"无效效果 {item!r}，可选 {', '.join(EFFECTS)}。加速方案用 method 指定")
        name = item["id"]
        row = DB[name]
        strength = item.get("strength", row["strength"])
        if type(strength) not in (int, float) or not math.isfinite(strength) or not 0 < strength <= 100:
            raise ValueError(f"{name} 强度需在 0 到 100 之间且大于零，停用时删去该项")
        if name in chosen:
            raise ValueError(f"{name} 重复加载")
        chosen[name] = dict(
            id=name,
            strength=float(strength),
            file=row["file"],
            trigger=row["trigger"],
            sha256=row["sha256"],
        )
    if "paint" in chosen and "cel" in chosen:
        raise ValueError("paint 和 cel 是同一画风的两个版本，请选一个")
    return list(chosen.values())


def effects(data, shot, override=None):
    return resolve(override if override is not None else shot.get("loras", data.get("loras", [])))


def lock_assets(data, shot, root=None):
    """同一设定统一维护。编译时记录真实图像摘要，生成条件只加入文字。"""
    assets = data.get("continuity", {})
    ids = shot.get("lock_ids", data.get("lock_ids", []))
    if (
        not isinstance(assets, dict)
        or not isinstance(ids, list)
        or not all(isinstance(k, str) for k in ids)
    ):
        raise ValueError("continuity 须为设定表，lock_ids 须为设定名列表")
    if len(set(ids)) != len(ids):
        raise ValueError("lock_ids 不能重复")
    result = []
    for key in ids:
        item = assets.get(key)
        if not isinstance(item, dict) or item.get("kind") not in ("character", "costume", "scene"):
            raise ValueError(f"{key} 未定义或缺少类型 character / costume / scene")
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"{key} 缺少跨镜固定描述 text")
        lock = dict(id=key, kind=item["kind"], text=text.strip())
        if "png" in item or "sha256" in item:
            if not isinstance(item.get("png"), str) or not item["png"].strip():
                raise ValueError(f"{key} 缺少设定图 png")
            lock["png"] = item["png"]
            if root is not None:
                p = (root / item["png"]).resolve()
                if not p.is_file():
                    raise ValueError(f"{key} 找不到设定图 {p}")
                h = hashlib.sha256()
                with p.open("rb") as handle:
                    header = handle.read(24)
                    if not header.startswith(b"\x89PNG\r\n\x1a\n") or header[12:16] != b"IHDR":
                        raise ValueError(f"{key} 设定图需要 PNG")
                    h.update(header)
                    for b in iter(lambda: handle.read(1024 * 1024), b""):
                        h.update(b)
                lock["sha256"] = h.hexdigest()
                if item.get("sha256") and lock["sha256"] != item["sha256"]:
                    raise ValueError(f"{key} 设定图已改变，请检查后更新摘要或另开版本")
        result.append(lock)
    return result


def prompt_for(prompt, extras, locks):
    # Keep H3's timing instruction above the shot. Trigger words lead the first
    # visual sentence. This preserves the original prompt on the no-effect path.
    parts = []
    for e in extras:
        if not re.search(r"(?<!\w)" + re.escape(e["trigger"]) + r"(?!\w)", prompt, re.I):
            parts.append(e["trigger"])
    prefix = ", ".join(parts) + ", " if parts else ""
    for record in locks:
        phrase = record["text"]
        if phrase not in prompt:
            prefix += phrase + (" " if phrase.endswith((".", "!", "?", "。", "！", "？")) else ". ")
    if not prefix:
        return prompt
    marker = re.search(r"(?i)integrated_multimodal_description:[ \t]*(?:\[Shot 1\][ \t]*)?", prompt)
    pos = marker.end() if marker else 0
    return prompt[:pos] + prefix + prompt[pos:]


def extra_nodes(sm, extras):
    prev = "2"
    for idx, e in enumerate(extras, 100):
        node = str(idx)
        if node in sm:
            raise ValueError("附加 LoRA 节点号冲突")
        # Never use two bypass loaders with the same "bypass_lora" injection key.
        sm[node] = dict(
            class_type="LoraLoaderModelOnly",
            inputs=dict(model=[prev, 0], lora_name=e["file"], strength_model=e["strength"]),
        )
        prev = node
    sm["16"]["inputs"]["model"] = [prev, 0]
