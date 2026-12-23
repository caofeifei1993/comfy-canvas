"""Persist nested H3 conditioning across separate ComfyUI processes, without pickle."""

import json
from pathlib import Path

import comfy.utils
import folder_paths
import safetensors.torch
import torch


def pack(value, tensors):
    if isinstance(value, torch.Tensor):
        key = f"tensor_{len(tensors)}"
        tensors[key] = value.detach().to(device="cpu", copy=True).contiguous()
        return {"__tensor__": key}
    if isinstance(value, dict):
        return {"__dict__": {str(k): pack(v, tensors) for k, v in value.items()}}
    if isinstance(value, (list, tuple)):
        return {"__list__": [pack(v, tensors) for v in value]}
    if value is None or isinstance(value, (str, float, int, bool)):
        return value
    raise TypeError(f"无法保存条件数据 {type(value).__name__}")


def unpack(value, tensors):
    if not isinstance(value, dict):
        return value
    if "__tensor__" in value:
        return tensors[value["__tensor__"]]
    if "__list__" in value:
        return [unpack(v, tensors) for v in value["__list__"]]
    return {k: unpack(v, tensors) for k, v in value["__dict__"].items()}


class Save:
    RETURN_TYPES = ("CONDITIONING",)
    FUNCTION = "save"
    OUTPUT_NODE = True
    CATEGORY = "Frame/H3"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"conditioning": ("CONDITIONING",), "filename_prefix": ("STRING",)}}

    def save(self, conditioning, filename_prefix):
        payload = {}
        rows = [
            {"cond_key": pack(tensor, payload)["__tensor__"], "options": pack(opts, payload)}
            for tensor, opts in conditioning
        ]
        folder, stem, counter, *_ = folder_paths.get_save_image_path(
            filename_prefix, folder_paths.get_output_directory()
        )
        target = Path(folder) / f"{stem}_{counter:05d}_.safetensors"
        if target.exists():
            raise FileExistsError(target)
        safetensors.torch.save_file(
            payload, str(target), metadata={"h3_conditioning_json": json.dumps(rows)}
        )
        return (conditioning,)


class Load:
    RETURN_TYPES = ("CONDITIONING",)
    FUNCTION = "load"
    CATEGORY = "Frame/H3"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"conditioning_name": ("STRING",)}}

    def load(self, conditioning_name):
        path = folder_paths.get_full_path_or_raise("embeddings", conditioning_name)
        tensors, meta = comfy.utils.load_torch_file(path, safe_load=True, return_metadata=True)
        rows = json.loads(meta["h3_conditioning_json"])
        return ([[tensors[row["cond_key"]], unpack(row["options"], tensors)] for row in rows],)


NODE_CLASS_MAPPINGS = {"H3SaveConditioning": Save, "H3LoadConditioning": Load}
