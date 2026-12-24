"""Install only into the project's own checkout and virtual environment."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .paths import CUDA, HERE, ROOT, RUNTIME

REPOS = {
    "Comfy-Org/ComfyUI": "d17e3b67206f516a278a7b4b22bd312cdb0ec2ca",
    "city96/ComfyUI-GGUF": "6ea2651e7df66d7585f6ffee804b20e92fb38b8a",
    "yshenaw/ComfyUI-SolAttn-MPS": "45071126b0c1ee30b0e6b7103fa9d70924828ba5",
    "pawel-mazurkiewicz/ComfyUI-AppleSilicon-FP8": "cfb04c305ee52225a75014df79b2c2c5e2ee4a8d",
}


def run(*args, **kwargs):
    print("›", *args, flush=True)
    subprocess.run(args, check=True, **kwargs)


def patch_gguf(path):
    """Adapt the pinned GGUF loader's vision projection mapping for the H3 Qwen3-VL pair."""
    raw = path.read_text(encoding="utf-8")
    branch = 'if arch == "qwen2vl":'
    both = 'if arch in ("qwen2vl", "qwen3vl"):'
    if both not in raw and raw.count(branch) != 1:
        raise ValueError("GGUF 视觉投影入口与适配补丁不同")
    # H3 is detected via the visual DeepStack weights. The stock loader only
    # calls the projector for Qwen2-VL, even if the Qwen3-VL map is installed.
    source = raw.replace(branch, both)
    if "QWEN3VL_VISION_SD_MAP" in source:
        if source != raw:
            compile(source, str(path), "exec")
            path.write_text(source, encoding="utf-8")
        return
    old = "vsd = sd_map_replace(vsd, CLIP_VISION_SD_MAP)"
    if raw.count(old) != 1:
        raise ValueError("GGUF 版本与适配补丁不同，请检查安装目录")
    mapping = {
        "v.position_embd.": "visual.pos_embed.",
        "v.patch_embd": "visual.patch_embed.proj",
        "v.post_ln.": "visual.merger.norm.",
        "mm.0.": "visual.merger.linear_fc1.",
        "mm.2.": "visual.merger.linear_fc2.",
    }
    for index, layer in enumerate((8, 16, 24)):
        prefix = f"v.deepstack.{layer}."
        dest = f"visual.deepstack_merger_list.{index}."
        for suffix in ("fc1.", "fc2."):
            mapping[prefix + suffix] = dest + "linear_" + suffix
        mapping[prefix] = dest
    mapping.update(
        {
            "v.blk.": "visual.blocks.",
            "attn_qkv.": "attn.qkv.",
            "attn_out.": "attn.proj.",
            "ffn_up": "mlp.linear_fc1",
            "ffn_down": "mlp.linear_fc2",
            "ln1.": "norm1.",
            "ln2.": "norm2.",
        }
    )
    patch = f"""# Frame: Qwen3-VL vision mapping for the bundled MiniMax H3 profile.
    QWEN3VL_VISION_SD_MAP = {mapping!r}
    projector = get_field(gguf.GGUFReader(target), 'clip.projector_type', str)
    vsd = sd_map_replace(vsd, QWEN3VL_VISION_SD_MAP if projector == 'qwen3vl_merger' else CLIP_VISION_SD_MAP)"""
    result = source.replace(old, patch)
    compile(result, str(path), "exec")
    path.write_text(result, encoding="utf-8")


def checkout(repo, revision, dest):
    if dest.exists():
        if (
            dest.is_symlink()
            or not (dest / ".git").is_dir()
            or subprocess.check_output(["git", "-C", dest, "rev-parse", "HEAD"], text=True).strip()
            != revision
        ):
            raise ValueError(f"{dest} 已存在且版本不同。请先备份后移走该目录，再重试。")
        if repo.endswith("GGUF") and "QWEN3VL_VISION_SD_MAP" not in (dest / "loader.py").read_text():
            raise ValueError("已有 GGUF 缺少适配，请移走项目内的 GGUF 目录并重试")
        if repo.endswith("GGUF"):
            patch_gguf(dest / "loader.py")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        temp = Path(tmp) / "source"
        run("git", "init", "-q", temp)
        run("git", "-C", temp, "remote", "add", "origin", "https://github.com/" + repo + ".git")
        run(
            "git",
            "-C",
            temp,
            "fetch",
            "--depth=1",
            "origin",
            revision,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        run("git", "-C", temp, "checkout", "-q", "--detach", revision)
        if repo.endswith("GGUF"):
            patch_gguf(temp / "loader.py")
        temp.rename(dest)


def provision():
    comfy = RUNTIME / "ComfyUI"
    for repo, rev in REPOS.items():
        if CUDA and repo not in ("Comfy-Org/ComfyUI", "city96/ComfyUI-GGUF"):
            continue
        leaf = repo.split("/")[1]
        target = comfy if leaf == "ComfyUI" else comfy / "custom_nodes" / leaf
        checkout(repo, rev, target)
    return comfy


def install(ui_only=False):
    if not (3, 11) <= sys.version_info[:2] <= (3, 13):
        raise ValueError("请使用 Python 3.11 至 3.13，推荐 3.13")
    env = ROOT / ".venv"
    py = env / "bin/python"
    if env.is_symlink() or (env.exists() and not (env / "pyvenv.cfg").is_file()):
        raise ValueError("请检查项目的 .venv，安装器不会覆盖其他目录")
    if not py.is_file():
        run(sys.executable, "-m", "venv", env)
    run(py, "-c", "import sys; assert sys.prefix != sys.base_prefix, '需要虚拟环境'")
    args = [py, "-m", "pip", "install", "--disable-pip-version-check", "-r", ROOT / "requirements.txt"]
    if not ui_only:
        if sys.platform != "darwin" or os.uname().machine != "arm64":
            raise ValueError("完整的 H3 环境支持 Apple Silicon Mac，其他环境可用 install --ui-only")
        if int(os.uname().release.split(".")[0]) < 23:
            raise ValueError("完整的 H3 环境需要 macOS 14 或更高版本")
        if not shutil.which("git") and shutil.which("brew"):
            run("brew", "install", "git")
        if (
            not shutil.which("git")
            or subprocess.run(
                ["git", "--version"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            ).returncode
        ):
            raise ValueError("请先安装 Git 或执行 xcode-select --install")

        if not all(shutil.which(name) for name in ("ffmpeg", "ffprobe")):
            if not shutil.which("brew"):
                raise ValueError("请安装 FFmpeg 和 FFprobe，或安装 Homebrew 后重试")
            run("brew", "install", "ffmpeg")
        if shutil.disk_usage(ROOT).free < 5 * 2**30:
            raise ValueError("请为安装环境留出至少 5 GiB 磁盘空间")
        comfy = provision()
        args += ["-r", comfy / "requirements.txt", "-r", HERE / "generation.txt"]
    run(*args)
    run(py, "-m", "pip", "check")
    print("安装完成。运行「启动画布.command」即可打开画布，模型需单独选择下载。")
