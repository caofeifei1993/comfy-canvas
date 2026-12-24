"""Disk-backed projects. Directory names are generated IDs, never display names."""

import hashlib
import json
import re
import shutil
import tempfile
import threading
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from engine import Engine, Scheduler, read_json, require, write_json
from shot_copy import ShotCopy
import job_trash

ORIGINAL = "0" * 32
ID = r"[0-9a-f]{32}"
MAX_BOARD = 12 * 1024**2


class Conflict(ValueError):
    """Keep out-of-date tabs from overwriting another editor or a restored project."""


def check_board(board):
    require(isinstance(board, dict), "画布格式错误")
    for key in ("shots", "materials", "upscalers"):
        items = board.get(key, [])
        require(
            isinstance(items, list)
            and all(isinstance(x, dict) and isinstance(x.get("id"), str) for x in items),
            "画布节点格式错误",
        )
    require(board.get("shots"), "画布需要至少一个镜头")
    return board


def project_name(value):
    require(
        isinstance(value, str)
        and 0 < len(value.strip()) <= 48
        and all(c.isprintable() or c == "\u200d" for c in value.strip()),
        "请输入 1 到 48 个字符的项目名称",
    )
    return value.strip()


def metadata(key, name, board=None):
    return dict(id=key, name=name, revision=0, board=board, updated=time.time())


def check_links(source, names):
    if any((Path(source) / name).is_symlink() for name in names):
        raise ValueError("项目包含符号链接，请检查项目目录后重试")
    return []


def copy_content(source, target):
    for part in ("assets", "jobs", "opencut"):
        path = source / part
        require(not path.is_symlink(), "项目数据目录不能是符号链接")
        if path.exists():
            shutil.copytree(path, target / part, ignore=check_links)
        elif part != "opencut":
            (target / part).mkdir()


class Projects:
    def __init__(self, data, engine_type=Engine, scheduler=None):
        self.root = data / "projects"
        self.trash = data / "project-trash"
        self.engine_type = engine_type
        self.scheduler = scheduler or Scheduler()
        self.lock = threading.RLock()
        self.writers = Counter()
        self.engines = {}
        self.entries = {}
        self.deleted = {}
        data.mkdir(parents=True, exist_ok=True)
        self.trash.mkdir(exist_ok=True)
        # The directory rename is the migration marker. Leave old files untouched.
        require(not self.root.is_symlink() and not self.trash.is_symlink(), "项目根目录不能是符号链接")
        if not self.root.exists():
            with tempfile.TemporaryDirectory(dir=data) as tmp:
                stage = Path(tmp) / "projects"
                first = stage / ORIGINAL
                first.mkdir(parents=True)
                copy_content(data, first)
                write_json(first / "project.json", metadata(ORIGINAL, "我的项目"))
                stage.rename(self.root)
        for folder, table in ((self.root, self.entries), (self.trash, self.deleted)):
            for path in folder.iterdir():
                if not re.fullmatch(ID, path.name):
                    continue
                require(path.is_dir() and not path.is_symlink(), "无效项目目录")
                entry = read_json(path / "project.json")
                require(entry["id"] == path.name, "项目编号不一致")
                table[path.name] = entry
        for key in self.entries:
            self.engines[key] = engine_type(self.root / key, self.scheduler)
        if not self.entries:
            self.create("我的项目")

    @property
    def default(self):
        with self.lock:
            return ORIGINAL if ORIGINAL in self.entries else next(iter(self.entries))

    def summary(self, item):
        engine = self.engines.get(item["id"])
        return dict(
            id=item["id"],
            name=item["name"],
            revision=item["revision"],
            updated=item["updated"],
            shots=len((item["board"] or {}).get("shots", [])),
            jobs=len(engine.records) if engine else None,
            busy=bool(engine and engine.busy()),
        )

    def listing(self):
        with self.lock, self.scheduler.lock:
            live = sorted(self.entries.values(), key=lambda item: -item["updated"])
            projects = []
            for item in live:
                files = self.engines[item["id"]].assets.iterdir()
                count = sum(1 for path in files if path.suffix in (".png", ".mp4", ".wav"))
                projects.append(dict(self.summary(item), assets=count))
            return dict(
                projects=projects,
                trash=[self.summary(item) for item in self.deleted.values()],
                default=self.default,
                original=ORIGINAL if ORIGINAL in self.entries else None,
            )

    def queue_view(self, command=None):
        """Only this explicit queue view combines active work from multiple projects."""
        with self.lock, self.scheduler.lock:
            if command is not None:
                action = command.get("action")
                if action in ("pause", "resume"):
                    self.scheduler.pause(action == "pause")
                else:
                    key, job_id = command.get("project"), command.get("job")
                    require(isinstance(key, str) and isinstance(job_id, str), "任务编号无效")
                    self.entry(key)
                    engine = self.engines[key]
                    job = engine.records.get(job_id)
                    require(job, "未找到本项目的任务")
                    if action == "stop":
                        require(job["state"] == "running", "任务已不在运行")
                        engine.cancel(job_id)
                    elif action == "cancel":
                        require(job["state"] == "queued", "任务已离开等待队列，未取消")
                        engine.cancel(job_id)
                    else:
                        self.scheduler.pending.move(engine, job, action)
            projects = {engine: self.entries[key] for key, engine in self.engines.items()}

            def row(engine, job):
                meta = projects[engine]
                item = {k: job[k] for k in ("id", "state", "stage", "started", "created", "duration",
                        "shotId", "sourceJob", "sourceAsset", "assetKind", "frames", "width", "height",
                        "upscale", "resumeFrom", "mode", "method", "videoModel", "seed", "provider", "size", "model") if k in job}
                shots = (meta["board"] or {}).get("shots", [])
                target = job.get("sourceJob", job["id"])
                shot = next((s for s in shots if s.get("job") == target), None)
                if not shot and job.get("shotId"):
                    shot = next((s for s in shots if s.get("id") == job["shotId"]), None)
                item.update(project=meta["id"], name=meta["name"], index=shot.get("index") if shot else None,
                            prompt=job.get("prompt", "")[:160])
                engine.progress(item)
                return item

            running = [row(engine, j) for engine in projects for j in engine.records.values()
                       if j["state"] in ("running", "stopping")]
            waiting = [row(engine, job) for engine, job in self.scheduler.pending.waiting()]
            return dict(paused=self.scheduler.paused, running=running, waiting=waiting)

    def recycled(self, key):
        with self.lock:
            self.entry(key)
            return job_trash.list_recycled(self.engines[key])

    def change_record(self, key, job_id, action, data):
        with self.lock, self.scheduler.lock:
            item = self.entry(key)
            if data.get("revision") != item["revision"]:
                raise Conflict("项目已在其他窗口更新，请刷新后再操作")
            require(not self.writers[key], "项目正在保存或提交任务，请稍后再试")
            require(not self.scheduler.closing, "服务正在关闭")

            def publish(board):
                return self.update(item, board=board, lastWrite=None)["revision"]

            return job_trash.change(self.engines[key], item["board"], job_id, action, publish)

    def entry(self, key):
        require(key in self.entries, "项目已移入回收站或不存在，请刷新项目列表")
        return self.entries[key]

    def get(self, key):
        with self.lock:
            return self.entry(key).copy()

    @contextmanager
    def access(self, key, writing=False):
        # Uploading, extracting frames and submitting jobs may take time. Pin their
        # destination while allowing other projects to proceed independently.
        with self.lock:
            self.entry(key)
            engine = self.engines[key]
            if writing:
                self.writers[key] += 1
        try:
            yield engine
        finally:
            if writing:
                with self.lock:
                    self.writers[key] -= 1

    def idle(self, key):
        require(not self.writers[key], "项目正在写入素材或提交任务，请稍候再试")
        require(not self.engines[key].busy(), "请先等待该项目的任务完成或停止排队中的任务")

    def unique(self, name, exclude=None, auto=False):
        name = project_name(name)
        existing = {row["name"].casefold() for k, row in self.entries.items() if k != exclude}
        proposal = name
        index = 2
        while proposal.casefold() in existing:
            require(auto, "已有同名项目，请换一个名称")
            suffix = f" ({index})"
            proposal = name[: 48 - len(suffix)] + suffix
            index += 1
        return proposal

    def create(self, name, source=None, *, imported=None, digest=None, transfer=None):
        with self.lock:
            key = uuid.uuid4().hex
            name = self.unique(name, auto=digest is not None)
            board = imported
            if source:
                old = self.entry(source)
                self.idle(source)
                if board is None:
                    board = old["board"]
            entry = metadata(key, name, dict(board, title=name) if board else None)
            if digest:
                entry["legacyDigest"] = digest
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                stage = Path(tmp) / "new"
                stage.mkdir()
                if transfer:
                    transfer.stage(stage)
                elif source:
                    copy_content(self.root / source, stage)
                    editor_file = stage / "opencut" / "editor.json"
                    if editor_file.is_file():
                        edit = read_json(editor_file)
                        edit["project"]["metadata"].update(id=key, name=name)
                        edit["revision"] = 1
                        write_json(editor_file, edit)
                else:
                    for folder in ("assets", "jobs"):
                        (stage / folder).mkdir()
                write_json(stage / "project.json", entry)
                stage.rename(self.root / key)
            self.engines[key] = self.engine_type(self.root / key, self.scheduler)
            self.entries[key] = entry
            return self.summary(entry)

    def update(self, item, **fields):
        changed = dict(item, revision=item["revision"] + 1, updated=time.time(), **fields)
        write_json(self.root / item["id"] / "project.json", changed)
        self.entries[item["id"]] = changed
        return self.summary(changed)

    def migrate(self, board):
        # Import only on the browser that holds the legacy draft. Deduplicate a
        # retried request and never replace work created from another browser.
        board = check_board(board)
        digest = hashlib.sha256(json.dumps(board, sort_keys=True).encode()).hexdigest()
        with self.lock:
            for item in self.entries.values():
                if item.get("legacyDigest") == digest:
                    return self.summary(item)
            original = self.entry(ORIGINAL)
            title = board.get("title")
            name = title.strip() if isinstance(title, str) else ""
            name = name if name and len(name) <= 48 and name.isprintable() else original["name"]
            if original["board"] is not None:
                return self.create(name[:40] + " · 旧画布", ORIGINAL, imported=board, digest=digest)
            name = self.unique(name, ORIGINAL, auto=True)
            return self.update(original, name=name, board=dict(board, title=name), legacyDigest=digest)

    def copy_shot(self, source, data):
        # Called under the project lock after verifying the source revision.
        key = source["id"]
        self.idle(key)
        # Accept the single-shot payload from tabs opened before the batch upgrade.
        shot_ids = data.get("shots", [data.get("shot")])
        plan = ShotCopy(self.engines[key], check_board(source["board"]), shot_ids)
        counts = plan.counts()
        if data.get("preview") is True:
            return counts
        target = data.get("target")
        dest = None
        if target is not None:
            require(isinstance(target, str) and target != key, "请选择其他项目")
            dest = self.entry(target)
            if data.get("targetRevision") != dest["revision"]:
                raise Conflict("目标项目已更新，请重新打开复制窗口")
            self.idle(target)

        board = plan.merge(dest and dest["board"])
        size = len(json.dumps(board, ensure_ascii=False, separators=(",", ":")).encode())
        require(size < MAX_BOARD - 1024, "复制后画布过大，请改用新项目")
        if dest is None:
            result = self.create(data.get("name"), imported=board, transfer=plan)
        else:
            engine = self.engines[target]
            with plan.append_files(engine.data), self.scheduler.lock:
                result = self.update(dest, board=dict(board, title=dest["name"]), lastWrite=None)
                engine.records.update(plan.records)
                result["jobs"] = len(engine.records)
        return dict(result, focus=plan.focus, copied=counts)

    def action(self, key, action, data):
        require(isinstance(data, dict), "参数格式错误")
        with self.lock:
            if action == "restore":
                require(key in self.deleted and key not in self.entries, "回收站中未找到该项目")
                item = self.deleted[key]
                name = self.unique(item["name"], auto=True)
                restored = dict(item, name=name, revision=item["revision"] + 1, updated=time.time())
                if item["board"]:
                    restored["board"] = dict(item["board"], title=name)
                write_json(self.trash / key / "project.json", restored)
                (self.trash / key).rename(self.root / key)
                self.engines[key] = self.engine_type(self.root / key, self.scheduler)
                self.entries[key] = restored
                del self.deleted[key]
                return self.summary(restored)
            item = self.entry(key)
            if (
                action == "save"
                and item.get("lastWrite")
                and item["lastWrite"] == data.get("write")
                and data.get("revision") == item["revision"] - 1
            ):
                return self.summary(item)
            if data.get("revision") != item["revision"]:
                raise Conflict("其他窗口已更新该项目，请先刷新。当前编辑已保留在本浏览器。")
            if action == "save":
                board = check_board(data.get("board"))
                token = data.get("write")
                require(isinstance(token, str) and 0 < len(token) <= 64, "缺少保存编号")
                return self.update(item, board=dict(board, title=item["name"]), lastWrite=token)
            if action == "rename":
                name = self.unique(data.get("name"), key)
                board = dict(item["board"], title=name) if item["board"] else None
                return self.update(item, name=name, board=board)
            if action == "copy":
                return self.create(data.get("name"), key)
            if action == "copy-shot":
                return self.copy_shot(item, data)
            require(action == "delete", "未知项目操作")
            self.idle(key)
            if len(self.entries) == 1:
                self.create(self.unique("新项目", auto=True))
            (self.root / key).rename(self.trash / key)
            self.deleted[key] = self.entries.pop(key)
            with self.scheduler.lock:
                self.scheduler.engines.discard(self.engines.pop(key))
            return dict(default=self.default)
