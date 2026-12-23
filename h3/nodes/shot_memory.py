"""Limit the in-memory H3 weight cache only on this project's local sampling server."""

import os

import comfy.model_management as mm

NODE_CLASS_MAPPINGS = {}
if os.getenv("FRAME_LOCAL_SAMPLE") == "1":
    original = mm.LoadedModel.model_load

    def load(self, lowvram_model_memory=0, force_patch_weights=False):
        if mm.is_device_mps(self.device) and type(self.model.model).__name__ == "MiniMaxH3":
            lowvram_model_memory = int(os.getenv("FRAME_CACHE_MB", "640")) * 1024**2
            print("H3 local MPS weight budget in MiB", lowvram_model_memory // 1024**2, flush=True)
        return original(self, lowvram_model_memory, force_patch_weights)

    mm.LoadedModel.model_load = load
    import time

    import torch
    from comfy.ldm.minimax.model import DiTBlock

    _old = DiTBlock.forward
    _n = 0

    def memory_bounded_block(*args, **kwargs):
        global _n
        result = _old(*args, **kwargs)
        _n += 1
        if _n % 2 == 0 or _n == 1:
            torch.mps.synchronize()
            torch.mps.empty_cache()
            print(
                time.strftime("%T"),
                "H3 block",
                _n,
                "tensors",
                round(torch.mps.current_allocated_memory() / 1024**3, 2),
                "driver",
                round(torch.mps.driver_allocated_memory() / 1024**3, 2),
                flush=True,
            )
        return result

    DiTBlock.forward = memory_bounded_block
    # Copy a single CPU layer into staging memory before Metal sees it. This keeps
    # the mapped file itself out of Metal's buffer allocation path.
    cast_original = mm.cast_to

    def cast_to(weight, dtype=None, device=None, non_blocking=False, copy=False, stream=None, r=None):
        if (
            device is not None
            and mm.is_device_mps(device)
            and weight.device.type == "cpu"
            and weight.numel() >= 524288
            and os.getenv("FRAME_STAGING", "1") == "1"
        ):
            weight = weight.clone()
        return cast_original(
            weight, dtype=dtype, device=device, non_blocking=non_blocking, copy=copy, stream=stream, r=r
        )

    mm.cast_to = cast_to
