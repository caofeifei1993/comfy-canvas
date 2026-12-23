"""Local OpenCut projects and immutable uploads. A client never supplies a filesystem path."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile

from engine import ASSET_PATTERN, JOB_PATTERN, ROOT, read_json, require, write_json
from projects import Conflict

DIST = ROOT / ".runtime" / "opencut"
MAX_DOCUMENT = 32 * 1024**2
MAX_MEDIA = 1024**3


def static(path):
    relative = path.removeprefix("/opencut/") or "index.html"
    require(re.fullmatch(r"[a-zA-Z0-9._/-]+", relative) and not relative.startswith("/"), "编辑器路径无效")
    file = (DIST / relative).resolve()
    require(file.is_relative_to(DIST.resolve()) and file.is_file(), "请先安装 OpenCut Classic")
    return file


def folder(engine):
    dest = engine.data / "opencut"
    require(not dest.is_symlink(), "剪辑目录无效")
    return dest


def document(engine):
    file = folder(engine) / "editor.json"
    require(not file.is_symlink(), "剪辑文件路径无效")
    return read_json(file) if file.is_file() else dict(revision=0, project=None, media=[])


def asset(engine, key):
    require(re.fullmatch(ASSET_PATTERN, key), "素材编号无效")
    file = folder(engine) / (key + ".bin")
    require(not file.is_symlink() and file.is_file(), "找不到剪辑素材")
    return file


def upload(engine, stream, size):
    require(0 < size <= MAX_MEDIA, "单个剪辑文件最大 1 GiB")
    require(shutil.disk_usage(engine.data).free > size + 128*1024**2, "磁盘空间不足")
    dest = folder(engine)
    dest.mkdir(exist_ok=True)
    digest = hashlib.sha256()
    with tempfile.TemporaryDirectory(dir=dest) as stage:
        file = Path(stage) / "upload"
        with file.open("wb") as out:
            while size:
                chunk = stream.read(min(size, 1024**2))
                require(chunk, "剪辑素材上传中断")
                size -= len(chunk)
                digest.update(chunk)
                out.write(chunk)
        key = digest.hexdigest()
        file.replace(dest / (key + ".bin"))
        return dict(source="opencut-media/" + key)


def validate_source(engine, value):
    require(isinstance(value, str), "剪辑素材来源无效")
    if m := re.fullmatch(f"opencut-media/({ASSET_PATTERN})", value):
        asset(engine, m[1])
        return
    m = re.fullmatch(f"(video|enhanced)/({JOB_PATTERN})[.]mp4", value)
    require(m, "剪辑只能引用同一项目的成片")
    record = engine.records.get(m[2], {})
    require(record.get("state") == "done" and (m[1] == "video" or record.get("upscaleReady")),
            "请检查本项目的成片和超分结果")


def save(engine, raw):
    data = json.loads(raw)
    require(isinstance(data, dict) and type(data.get("revision")) is int, "剪辑工程版本无效")
    project, media = data.get("project"), data.get("media")
    require(isinstance(project, dict) and isinstance(project.get("metadata"), dict)
            and isinstance(project.get("scenes"), list) and isinstance(media, list), "无效的 OpenCut 工程")
    require(project["metadata"].get("id") == engine.data.name, "剪辑工程与画布项目不匹配")
    for item in media:
        require(isinstance(item, dict) and isinstance(item.get("id"), str), "剪辑素材格式错误")
        validate_source(engine, item.get("source"))
    with engine.lock:
        if document(engine)["revision"] != data["revision"]:
            raise Conflict("剪辑已在其他窗口保存，请先保留当前修改再重新打开项目")
        dest = folder(engine)
        dest.mkdir(exist_ok=True)
        revision = data["revision"] + 1
        write_json(dest / "editor.json", dict(revision=revision, project=project, media=media))
    return dict(revision=revision)
