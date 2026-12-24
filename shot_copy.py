"""Copy a group of shots and their dependencies without scheduling any work."""

import hashlib
import re
import shutil
import tempfile
import uuid
from collections import defaultdict
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from pathlib import Path

from engine import ASSET_PATTERN, JOB_PATTERN, require, write_json

COUNTERS = {"shots": "serial", "materials": "materialSerial", "upscalers": "upscaleSerial"}


def with_materials(board):
    # A legacy draft may have been imported but never opened to run upgradeBoard().
    if "materials" in board:
        return board
    board = deepcopy(board)
    board["materials"] = []
    keys = ("refs", "clip", "clipDuration", "clipHasAudio", "audio", "soundtrack", "frame", "viewMedia")
    for shot in board.get("shots", []):
        pos = shot.get("pos", {}).pop("ref", None)
        if pos is None:
            continue
        material = {key: shot.pop(key) for key in keys if key in shot}
        material.setdefault("refs", [])
        material.setdefault("frame", 0)
        shot["materialId"] = str(uuid.uuid4())
        material.update(
            id=shot["materialId"],
            index=len(board["materials"]) + 1,
            pos=pos,
            mode=shot.get("mode", "fl2va"),
        )
        board["materials"].append(material)
    return board


def select_nodes(board, shot_ids):
    # Share the completed paths across roots. A path can join an earlier one,
    # but looping back into itself means the frame graph is malformed.
    require(isinstance(shot_ids, list) and shot_ids, "请至少选择一个镜头")
    shots = {s["id"]: s for s in board["shots"]}
    selected = set()
    for key in shot_ids:
        path = set()
        while True:
            require(isinstance(key, str) and key in shots, "找不到镜头或取帧来源，请检查连线")
            if key in selected:
                break
            require(key not in path, "取帧连线存在循环")
            path.add(key)
            link = shots[key].get("frameLink")
            if not link:
                break
            require(isinstance(link, dict), "取帧连线无效")
            key = link.get("source")
        selected.update(path)

    # Keep source order. A shared material must not pull in unselected consumers.
    picked = [s for s in board["shots"] if s["id"] in selected]
    material_ids = {s["materialId"] for s in picked if s.get("materialId")}
    materials = [m for m in board.get("materials", []) if m["id"] in material_ids]
    require(material_ids == {m["id"] for m in materials}, "找不到关联素材节点，请检查连线")
    sources = selected | material_ids
    upscalers = [u for u in board.get("upscalers", []) if u.get("source") in sources]
    return deepcopy({"shots": picked, "materials": materials, "upscalers": upscalers})


def select_jobs(nodes, records):
    # A frame and an existing upscaler may still point at a previous render.
    seeds = set()
    for shot in nodes["shots"]:
        seeds.add(shot.get("job"))
        seeds.add((shot.get("frameLink") or {}).get("job"))
    seeds.update(u.get("job") for u in nodes["upscalers"])
    seeds.discard(None)
    owners = {s["id"] for s in nodes["shots"]}
    children = defaultdict(list)
    for job in records.values():
        if job["state"] != "done":
            continue
        if job.get("shotId") in owners:
            seeds.add(job["id"])
        if job.get("sourceJob"):
            children[job["sourceJob"]].append(job["id"])

    found = {}
    while seeds:
        key = seeds.pop()
        if key in found:
            continue
        require(
            isinstance(key, str) and re.fullmatch(JOB_PATTERN, key) and key in records,
            "找不到关联的生成记录",
        )
        job = records[key]
        if job["state"] != "done":
            continue
        found[key] = deepcopy(job)
        if job.get("sourceJob") in records:
            seeds.add(job["sourceJob"])
        elif job.get("sourceJob"):
            # Standalone upscales carry their own video.mp4 even after the parent was deleted.
            found[key].pop("sourceJob")
        seeds.update(children[key])
    # Label legacy outputs on the copy only, so later re-renders retain their history.
    for shot in nodes["shots"]:
        if shot.get("job") in found:
            found[shot["job"]]["shotId"] = shot["id"]
        link = shot.get("frameLink") or {}
        if link.get("job") in found:
            found[link["job"]]["shotId"] = link["source"]
    return found


def positions(board):
    for s in board.get("shots", []):
        yield from s.get("pos", {}).values()
    for kind in ("materials", "upscalers"):
        for node in board.get(kind, []):
            if "pos" in node:
                yield node["pos"]


def media_files(nodes, jobs):
    def filename(key, suffix):
        require(isinstance(key, str) and re.fullmatch(ASSET_PATTERN, key), "关联素材编号无效")
        return key + suffix

    for item in [*nodes["materials"], *nodes["shots"], *jobs]:
        if item.get("sourceAsset"):
            yield filename(item["sourceAsset"], ".png" if item["assetKind"] == "image" else ".mp4")
        for key in item.get("refs", []):
            yield filename(key, ".png")
        for field, suffix in (("clip", ".mp4"), ("audio", ".wav")):
            if item.get(field):
                yield filename(item[field], suffix)
        frame = (item.get("frameLink") or {}).get("asset")
        if frame:
            yield filename(frame, ".png")


def check_file(path):
    require(
        not path.is_symlink() and path.is_file() and path.stat().st_size,
        "缺少关联文件或文件无效：" + path.name,
    )


def check_asset(path):
    check_file(path)
    with path.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == path.stem, "素材文件内容与编号不符")


class ShotCopy:
    def __init__(self, source, board, shot_ids):
        self.source = source
        self.nodes = select_nodes(with_materials(board), shot_ids)
        jobs = select_jobs(self.nodes, source.records)
        self.assets = set(media_files(self.nodes, jobs.values()))
        self.job_ids = {key: uuid.uuid4().hex for key in jobs}
        ids = {n["id"]: str(uuid.uuid4()) for group in self.nodes.values() for n in group}
        require(len(ids) == sum(map(len, self.nodes.values())), "画布节点编号重复")
        # Imported shots are contiguous. Batch navigation fits the whole group,
        # while single-shot navigation centers on the requested shot.
        self.focus = ids[shot_ids[0] if len(set(shot_ids)) == 1 else self.nodes["shots"][0]["id"]]
        for group in self.nodes.values():
            for node in group:
                node["id"] = ids[node["id"]]
                if "job" in node:
                    node["job"] = self.job_ids.get(node["job"])
        for shot in self.nodes["shots"]:
            if shot.get("materialId"):
                shot["materialId"] = ids[shot["materialId"]]
            if link := shot.get("frameLink"):
                link["source"] = ids[link["source"]]
                if link.get("job"):
                    require(link["job"] in self.job_ids, "取帧记录缺少对应原片")
                    link["job"] = self.job_ids[link["job"]]
        for node in self.nodes["upscalers"]:
            node["source"] = ids[node["source"]]

        self.records = {}
        for old_id, job in jobs.items():
            job["id"] = self.job_ids[old_id]
            if job.get("sourceJob"):
                require(job["sourceJob"] in self.job_ids, "超分记录缺少对应原片")
                job["sourceJob"] = self.job_ids[job["sourceJob"]]
            if job.get("shotId"):
                job["shotId"] = ids.get(job["shotId"])
            self.records[job["id"]] = job

    def counts(self):
        return {
            "shots": len(self.nodes["shots"]),
            "assets": len(self.assets),
            "videos": sum(not (j.get("sourceJob") or j.get("sourceAsset")) for j in self.records.values()),
            "enhanced": sum(bool(j.get("upscaleReady")) for j in self.records.values()),
        }

    def merge(self, target):
        board = with_materials(deepcopy(target or {}))
        # Keep every existing coordinate and the relative layout of the incoming group.
        old = list(positions(board))
        new = list(positions(self.nodes))
        if new:
            dx = min((p["x"] for p in old), default=0) - min(p["x"] for p in new)
            dy = max((p["y"] for p in old), default=-800) + 800 - min(p["y"] for p in new)
            for p in new:
                p["x"] += dx
                p["y"] += dy
        for kind, counter in COUNTERS.items():
            existing = board.setdefault(kind, [])
            board[counter] = max([board.get(counter, 0)] + [n.get("index", 0) for n in existing])
            for node in self.nodes[kind]:
                board[counter] += 1
                node["index"] = board[counter]
                existing.append(node)
        board.pop("camera", None)  # Refit if the project is opened later from the list.
        return board

    def stage(self, folder, existing=None):
        assets, jobs = folder / "assets", folder / "jobs"
        assets.mkdir(exist_ok=True)
        jobs.mkdir(exist_ok=True)
        for root in (self.source.data, existing):
            if root:
                for path in (root, root / "assets", root / "jobs"):
                    require(not path.is_symlink(), "项目目录不能是符号链接")
        for name in sorted(self.assets):
            src = self.source.assets / name
            check_file(src)
            if existing and (existing / "assets" / name).exists():
                check_asset(existing / "assets" / name)
                continue
            shutil.copyfile(src, assets / name)
            check_asset(assets / name)
        for key, new_id in self.job_ids.items():
            src = self.source.jobs / key
            require(not src.is_symlink(), "任务目录不能是符号链接")
            dest = jobs / new_id
            dest.mkdir()
            record = self.records[new_id]
            image = record.get("assetKind") == "image"
            outputs = ["original.png" if image else "video.mp4"]
            if record.get("upscaleReady"):
                outputs.append("upscaled.png" if image else "upscaled.mp4")
            for name in outputs:
                check_file(src / name)
                shutil.copyfile(src / name, dest / name)
            write_json(dest / "job.json", record)

    @contextmanager
    def append_files(self, target):
        # Publish complete files only. Undo just these additions if the board write fails.
        with tempfile.TemporaryDirectory(dir=target) as tmp, ExitStack() as undo:
            stage = Path(tmp)
            self.stage(stage, target)
            for part in ("assets", "jobs"):
                for path in (stage / part).iterdir():
                    dest = target / part / path.name
                    require(not dest.exists() and not dest.is_symlink(), "目标项目中已有同名文件")
                    path.rename(dest)
                    undo.callback(shutil.rmtree if part == "jobs" else Path.unlink, dest)
            yield
            undo.pop_all()
