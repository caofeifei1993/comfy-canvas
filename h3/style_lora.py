"""Project-local Klein style weights. Do not load pickles or user-supplied paths."""
import hashlib
import json
import math
import os
import re
import tempfile

from .validation import require, digest

LIMIT = 256 * 1024**2
KEY = re.compile("[0-9a-f]{64}")


def inspect(path):
    size = path.stat().st_size
    require(not path.is_symlink() and path.is_file() and 16 < size <= LIMIT, "LoRA 文件无效或超过 256 MiB")
    with path.open("rb") as stream:
        length = int.from_bytes(stream.read(8), "little")
        require(0 < length < min(size-8, 8*1024**2), "无效的 safetensors 文件头")
        try:
            fields = json.loads(stream.read(length))
        except (ValueError, RecursionError):
            raise ValueError("无法解析 LoRA 文件头") from None
    require(isinstance(fields, dict), "LoRA 文件头格式不匹配")
    fields.pop("__metadata__", None)
    ranges = []
    for name, field in fields.items():
        require(isinstance(field, dict), "张量信息无效")
        offsets, shape = field.get("data_offsets"), field.get("shape")
        width = {"F16": 2, "BF16": 2, "F32": 4}.get(str(field.get("dtype")))
        require(width and type(offsets) is list and len(offsets) == 2 and type(shape) is list
                and len(shape) <= 5 and all(type(i) is int and i >= 0 for i in offsets + shape)
                and offsets[1]-offsets[0] == math.prod(shape)*width, "请使用 FP16 / BF16 / FP32 的 LoRA")
        ranges.append(offsets)
    cursor = 0
    for start, end in sorted(ranges):
        require(cursor == start and end <= size-length-8, "LoRA 数据不完整")
        cursor = end
    require(cursor == size-length-8 and any(
        key.endswith(down) and key[:-len(down)]+up in fields
        for key in fields for down, up in (("lora_down.weight", "lora_up.weight"), ("lora_A.weight", "lora_B.weight"))
    ), "没有找到配对的 LoRA 权重")


def upload(assets, stream, length):
    require(0 < length <= LIMIT, "风格 LoRA 上限为 256 MiB")
    sha = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=assets, delete=False) as out:
        path = type(assets)(out.name)
        try:
            while length:
                part = stream.read(min(length, 1024**2))
                require(part, "LoRA 上传中断")
                length -= len(part)
                out.write(part)
                sha.update(part)
            out.close()
            inspect(path)
            key = sha.hexdigest()
            os.replace(path, assets / (key+".safetensors"))
            return {"id": key}
        finally:
            path.unlink(missing_ok=True)


def validate(value, model, assets):
    require(isinstance(value, dict) and value.get("model") == model and model in ("klein4", "klein9"),
            "风格 LoRA 与生图模型不匹配")
    key, strength = value.get("id"), value.get("strength")
    require(isinstance(key, str) and KEY.fullmatch(key) and type(strength) in (float, int)
            and 0 < strength <= 2, "风格 LoRA 编号或强度无效")
    if assets is not None:
        path = assets / (key+".safetensors")
        require(path.is_file() and not path.is_symlink() and digest(path) == key, "LoRA 文件缺失或已变化")
        inspect(path)
    return dict(id=key, strength=strength, model=model)
