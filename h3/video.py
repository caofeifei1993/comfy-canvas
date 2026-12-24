"""Video sizes shared by the canvas, H3 graph builders and resume checks."""
from .validation import require

DEFAULT = "864x480"
LANDSCAPE = ((640, 360), (864, 480), (1024, 576), (1280, 720), (1344, 768))
PRESETS = {f"{w}x{h}": (w, h) for w, h in (
    *LANDSCAPE, *((h, w) for w, h in LANDSCAPE), (640, 640), (768, 768), (960, 960)
)}


def dimensions(size):
    require(isinstance(size, str) and size in PRESETS, "请选择支持的视频分辨率")
    output = PRESETS[size]
    # Both EmptyMiniMaxH3LatentAV and MiniMaxH3ReferenceToVideo use a 32-pixel grid.
    work = tuple((n + 31) // 32 * 32 for n in output)
    return work, output


def configure(graphs, work, output):
    """Set both AV latents, then remove any alignment margin before video encoding."""
    w, h = work
    width, height = output
    for stage in ("encode", "sample"):
        graphs[stage]["4"]["inputs"].update(width=w, height=h)
    if work != output:
        decode = graphs["decode"]
        decode["7"] = dict(class_type="ImageCrop", inputs=dict(
            image=["4", 0], width=width, height=height, x=(w-width)//2, y=(h-height)//2))
        decode["5"]["inputs"]["images"] = ["7", 0]


def stamp(manifest, output):
    # Default-size packages must still match pre-selector receipts byte for byte.
    if output != PRESETS[DEFAULT]:
        manifest["output_size"] = list(output)
