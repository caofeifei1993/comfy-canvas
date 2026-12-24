"""Read-only index and on-demand image import for the H3 reference gallery."""
import hashlib
import io
import json
import os
import re
import tempfile
import threading
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from PIL import Image
from engine import normalize_image, require

REVISION = "e87100219bd3d56831cdbf7880511a8f440d7d07"
SOURCE = "https://raw.githubusercontent.com/anhao/ai-pose-gallery-zh/" + REVISION + "/"
CACHE = Path(__file__).resolve().parent / ".runtime" / "gallery" / REVISION
INDEXES = {
    "character": "ffc2bad3f64313fca3f3fe61a63ad2ec3720b0f2d760f36e4929a9063e68e3a6",
    "portrait": "ec4b25fe0beb0bf43ac49eed3b7522193adb505533791d5a9953a54a685d1afc",
    "costume": "ce77f25feacdefbd6eecb9dc0562296249f501d84543e0f5f09e72a3bcfec86c",
    "pose": "0cd5a81cec6b438b53d7d5b369f2cc2a8f6a0f050a8e5ea0d7dec1ea3420133c",
}
KEY = r"[A-Za-z0-9_-]{1,80}"
_slots = threading.BoundedSemaphore(6)
_local = threading.local()
_locks = [threading.Lock() for _ in range(64)]
KIT = json.loads(Path(__file__).with_name("posekit.json").read_text(encoding="utf-8"))
KIT_CACHE = Path(__file__).resolve().parent / ".runtime" / "posekit"
KIT_SOURCE = "https://raw.githubusercontent.com/Arekejoker/qwen21-nsfw-pose-skill/" + KIT["commit"] + "/"
LIBRARIES = {"scene", "light", "prop", "furniture", "expression", "hair", "dynasties", "anime"}
IMAGE_HOST = "https://pwimg.0vo.pro/"
HAIR_HOST = "https://charadb-2fi.pages.dev/"


def fetch(relative, limit, *, source=SOURCE):
    # The caller constructs all paths from validated identifiers, never supplied URLs.
    try:
        import requests
    except ImportError:
        raise ValueError("请通过启动测试画布.command 安装图库依赖") from None
    try:
        if not hasattr(_local, "client"):
            _local.client = requests.Session()
        with _slots, _local.client.get(source + relative, stream=True, timeout=(6, 40),
                                       allow_redirects=False) as r:
            require(r.status_code == 200, "图库资源暂时无法读取，请稍后重试")
            data = bytearray()
            for chunk in r.iter_content(65536):
                data.extend(chunk)
                require(len(data) <= limit, "图库文件超出大小限制")
            return bytes(data)
    except requests.RequestException:
        raise ValueError("连接图库失败，请检查画布服务器的网络后重试") from None


def save(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as td:
        tmp = Path(td) / "file"
        tmp.write_bytes(data)
        os.replace(tmp, path)


def pinned(relative):
    """Only serve reviewed paths after authenticating bytes, including cached JS modules."""
    sha = KIT["files"].get(relative)
    require(sha and re.fullmatch("[a-f0-9]{64}", sha), "未收录的姿势资源")
    path = KIT_CACHE / sha
    with _locks[hash(sha) % len(_locks)]:
        if path.is_file() and not path.is_symlink() and hashlib.sha256(path.read_bytes()).hexdigest() == sha:
            return path
        data = fetch(quote(relative), 64 * 1024**2, source=KIT_SOURCE)
        require(hashlib.sha256(data).hexdigest() == sha, "姿势资源校验失败")
        save(path, data)
    return path


def studio(relative):
    if m := re.fullmatch(r"poses/(\d{1,3})\.json", relative):
        poses = json.loads(pinned("studio/pose3d/catalog.json").read_bytes())
        index = int(m[1])
        require(index < len(poses), "未找到姿势预设")
        return pinned("pose_library/local_user_poses/" + poses[index]["id"] + ".json")
    return pinned("studio/pose3d/" + relative)


@lru_cache(maxsize=8)
def references(kind):
    require(kind in LIBRARIES, "无效参考图库")
    rows = json.loads(pinned("reference_library/catalog/" + kind + ".json").read_bytes())
    result, paths = {}, {}
    for i, row in enumerate(rows):
        if row["cat"] in {"性感", "泳装", "内衣", "居家与睡衣", "撩人", "制服与校园风"}:
            continue
        if re.search(r"裸露|裸体|色情|内衣|情趣|性感|透视装|nsfw|nude|lingerie", str(row), re.I):
            continue
        for j, view in enumerate(row.get("angles") or [row]):
            thumb, full = view.get("t"), view.get("o") or view.get("i")
            if not thumb or not full:
                continue
            angle = view.get("zh", "") if view is not row else ""
            key = f"ref{i}-{j}"
            title, category = row["ti"], row["cat"]
            detail = " · ".join(filter(None, [row.get("line") or category, angle]))
            search = " ".join(str(s) for s in (title, category, detail, row.get("zh"), row.get("kw"), row.get("en")))
            result[key] = dict(id=key, title=title, category=category, detail=detail, search=search, angle=angle)
            paths[key] = (thumb, full)
    return result, paths


def reference_path(kind, key, thumb):
    target = references(kind)[1][key][0 if thumb else 1]
    host = HAIR_HOST if target.startswith(HAIR_HOST) else IMAGE_HOST
    relative = target.removeprefix(host)
    require(re.fullmatch(r"(?:[A-Za-z0-9_-]+/)+[A-Za-z0-9_-]+\.(?:webp|png|jpg)", relative), "参考图路径无效")
    return host, relative


def visible(kind, row):
    # Keep the upstream safe-mode exclusions. Do not import external costume catalogs.
    if row.get("敏感"):
        return False
    if kind == "pose":
        return row["体系"] == "全身单人・标准系" or (
            row["体系"] == "上半身单人" and row["分类"] == "可爱系")
    if kind == "costume":
        return row["分类"] not in ("性感穿搭", "内衣・睡衣")
    return True


@lru_cache(maxsize=12)
def catalog(kind):
    if isinstance(kind, str) and kind in LIBRARIES:
        return references(kind)[0]
    require(isinstance(kind, str) and kind in INDEXES, "无效图库")
    path = CACHE / (kind + ".json")
    with _locks[hash(kind) % len(_locks)]:
        data = path.read_bytes() if path.is_file() else b""
        if hashlib.sha256(data).hexdigest() != INDEXES[kind]:
            data = fetch("data/" + kind + "-zh.json", 4 * 1024**2)
            require(hashlib.sha256(data).hexdigest() == INDEXES[kind], "图库索引校验失败")
            save(path, data)
    result = {}
    for row in json.loads(data):
        if not visible(kind, row):
            continue
        key = row["id"]
        require(re.fullmatch(KEY, key) and key not in result, "图库编号无效")
        if kind == "character":
            title, category, subtitle = row["姓名"], row["分类"], row["标题"]
        elif kind == "pose":
            title, category, subtitle = row["姿势名称"], row["分类"], row["角度"]
        elif kind == "costume":
            title, category, subtitle = row["服装名称"], row["分类"], row["分类"]
        else:
            title, category, subtitle = row["标题"], row["发长"], row["分区"]
        result[key] = dict(id=key, title=title, category=category, detail=subtitle,
                           search=row["检索"], angle=row.get("角度", ""))
    # Show different poses before presenting a second angle of the same pose.
    if kind == "pose":
        result = dict(sorted(result.items(), key=lambda pair: pair[1]["angle"] != "正面"))
    return result


def asset(kind, key, view, *, thumb):
    require(isinstance(kind, str) and (kind in INDEXES or kind in LIBRARIES) and isinstance(key, str) and
            re.fullmatch(KEY, key) and key in catalog(kind), "找不到这张参考图")
    require(view == "normal" or (kind == "pose" and view == "depth"), "无效的参考图类型")
    root = "thumbs" if thumb else "img"
    source = SOURCE
    if kind in LIBRARIES:
        source, relative = reference_path(kind, key, thumb)
    elif kind != "pose":
        relative = f"{root}/{kind}/{key}.webp"
    elif view == "depth":
        relative = f"{root}/depth/{key}.webp"
    else:
        relative = f"{root}/{key}." + ("jpg" if thumb else "png")
    path = (KIT_CACHE / "references" / kind if kind in LIBRARIES else CACHE) / relative
    with _locks[hash(relative) % len(_locks)]:
        if not path.is_file():
            data = fetch(relative, (2 if thumb else 25) * 1024**2, **({"source": source} if source != SOURCE else {}))
            try:
                with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as image:
                    require(image.width * image.height <= 45_000_000, "参考图尺寸过大")
                    image.verify()
            except (OSError, SyntaxError, Image.DecompressionBombError):
                raise ValueError("图库图片无法读取，请重试") from None
            save(path, data)
    return path


def import_images(payload, assets):
    require(isinstance(payload, dict) and set(payload) == {"items"} and
            isinstance(payload["items"], list) and 1 <= len(payload["items"]) <= 3,
            "请选 1 至 3 张参考图")
    items = []
    for item in payload["items"]:
        require(isinstance(item, dict) and set(item) == {"kind", "id", "view"} and
                all(isinstance(s, str) for s in item.values()), "无效的图库选项")
        fields = (item["kind"], item["id"], item["view"])
        require(fields not in items, "请勿重复选择同一张参考图")
        items.append(fields)
    paths = [asset(*item, thumb=False) for item in items]
    return {"refs": [normalize_image(path.read_bytes(), assets, preserve=True)["id"] for path in paths]}
