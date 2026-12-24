"""Per-project generation trash. A job owns one folder, never the shared inputs."""
from copy import deepcopy
import os
import re
import shutil

from engine import ACTIVE, JOB_PATTERN, read_json, require, write_json


def paths(engine, key):
    require(isinstance(key, str) and re.fullmatch(JOB_PATTERN, key), "无效任务编号")
    trash = engine.data / "job-trash"
    for directory in (engine.jobs, trash):
        require(not directory.is_symlink(), "任务目录不能是符号链接")
    return engine.jobs / key, trash / key


def record(folder):
    path = folder / "job.json"
    require(folder.is_dir() and not folder.is_symlink() and path.is_file() and not path.is_symlink(),
            "任务文件不存在或目录无效")
    job = read_json(path)
    require(job["id"] == folder.name and job["state"] in ("done", "failed", "cancelled"),
            "只能删除已结束的任务")
    return job


def list_recycled(engine):
    trash = engine.data / "job-trash"
    require(not trash.is_symlink(), "回收站目录无效")
    result = []
    for folder in trash.glob("*"):
        if not re.fullmatch(JOB_PATTERN, folder.name):
            continue
        job = record(folder)
        item = {k: job[k] for k in ("id", "state", "created", "duration", "seed", "upscaleReady",
                                     "sourceJob", "sourceAsset", "assetKind", "width", "height",
                                     "upscale", "mode", "method", "provider", "size", "model") if k in job}
        info = folder.with_suffix(".json")
        date = info if info.is_file() and not info.is_symlink() else folder
        item.update(prompt=job.get("prompt", "")[:180], removed=date.stat().st_mtime)
        result.append(item)
    return sorted(result, key=lambda j: -j["removed"])


def detach(board, key):
    # Keep the frame image and its connection to the source shot. A new
    # render will refresh that edge as usual.
    links = {"shots": [], "upscalers": []}
    for shot in board.get("shots", []):
        if shot.get("job") == key:
            links["shots"].append(shot["id"])
            shot["job"] = None
        link = shot.get("frameLink")
        if link and link.get("job") == key:
            del link["job"]
    for node in board.get("upscalers", []):
        if node.get("job") == key:
            links["upscalers"].append([node["id"], node.get("source"), node.get("slot")])
            node["job"] = None
    return links


def reattach(board, links, key):
    for shot in board.get("shots", []):
        if not shot.get("job") and shot["id"] in links["shots"]:
            shot["job"] = key
    # Older links only stored the node ID and source shot.
    upscalers = {(link[0], link[1], link[2] if len(link) > 2 else None) for link in links["upscalers"]}
    for node in board.get("upscalers", []):
        if not node.get("job") and (node["id"], node.get("source"), node.get("slot")) in upscalers:
            node["job"] = key


def check_references(engine, key):
    from oc_storage import document
    require(key not in engine.resuming and not any(
        j["state"] in ACTIVE and key in (j.get("sourceJob"), j.get("resumeFrom"))
        for j in engine.records.values()), "该任务正在续跑或超分，请等处理完成后再删除")
    sources = {f"video/{key}.mp4", f"enhanced/{key}.mp4"}
    require(not any(m.get("source") in sources for m in document(engine)["media"]),
            "OpenCut 仍在使用这个视频。请先从时间线和媒体库移除对应素材，等剪辑保存后再删除。")


def change(engine, current, key, action, publish):
    """Called with project and scheduler locks held, after checking the revision."""
    live, deleted = paths(engine, key)
    require(action in ("trash", "restore", "purge"), "未知的记录操作")
    require((key in engine.records) == (action == "trash"), "记录已发生变化，请刷新后重试")
    source, target = (live, deleted) if action == "trash" else (deleted, live)
    info = deleted.with_suffix(".json")
    require(not info.is_symlink() and not info.with_suffix(".tmp").is_symlink(), "回收站记录无效")
    job = record(source)
    if action == "purge":
        check_references(engine, key)
        require(not os.path.lexists(live), "存在同编号的生成任务，无法永久删除")
        shutil.rmtree(deleted)
        info.unlink(missing_ok=True)
        return dict(id=key)

    board = deepcopy(current)
    require(not os.path.lexists(target), "目标目录已存在，已停止以避免覆盖")
    if action == "trash":
        require(engine.records[key]["state"] not in ACTIVE, "请先等待生成结束或停止任务")
        check_references(engine, key)
        links = detach(board or {}, key)
        deleted.parent.mkdir(exist_ok=True)
    else:
        if info.exists():
            reattach(board or {}, read_json(info), key)

    source.rename(target)
    try:
        if action == "trash":
            write_json(info, links)
        revision = publish(board)
    except Exception:
        target.rename(source)
        if action == "trash":
            info.unlink(missing_ok=True)
        raise
    if action == "trash":
        del engine.records[key]
    else:
        engine.records[key] = job
        info.unlink(missing_ok=True)
    return dict(id=key, revision=revision, board=board, job=job if action == "restore" else None)
