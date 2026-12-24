"""Pinned Colab weights, streamed verification, Drive cache and per-transfer progress."""
import concurrent.futures
import hashlib
import os
import queue
import shutil
import stat
import threading
import time
import uuid
from urllib.error import HTTPError
from collections import deque
from pathlib import Path

from . import catalog, downloads


class ModelAccessError(ValueError):
    pass


class ModelSpaceError(ValueError):
    pass


def files_for(groups):
    names = {p for group in groups for p in catalog.GROUPS[group]}
    return sorted(names, key=lambda name: (-catalog.FILES[name]["size"], name))


def size_for(groups):
    return sum(catalog.FILES[p]["size"] for p in files_for(groups))


def missing_bytes(group):
    return sum(catalog.FILES[p]["size"] for p in catalog.GROUPS[group] if not catalog.installed(p))


def safe_regular(p):
    return not p.is_symlink() and p.is_file() and p.stat().st_nlink == 1


class Meter:
    """Each file contributes at most its size, even after a retry or a bad cache hit."""
    def __init__(self, names, publish=None):
        self.lock = threading.Lock()
        self.publish = publish
        self.start = time.monotonic()
        self.samples = deque([(self.start, 0)])
        self.last = -1e9
        self.total = sum(catalog.FILES[p]["size"] for p in names)
        self.offset = dict.fromkeys(names, 0)
        self.sources = {}
        self.checked = set()
        self.hits = set()
        self.step = "准备模型文件"
        self.current = ""
        self.latest = {}
        self.update(step=self.step)

    def update(self, name=None, offset=None, source=None, *, step=None, done=False, hit=False):
        with self.lock:
            now = time.monotonic()
            if step:
                self.step = step
            if name:
                self.current = Path(name).name
                if offset is not None:
                    self.offset[name] = offset
                if source:
                    self.sources[name] = source
                if done:
                    self.checked.add(name)
                    self.sources.pop(name, None)
                if hit:
                    self.hits.add(name)
            if not (step or done) and now - self.last < 1:
                return
            self.last = now
            received = sum(self.offset.values())
            if received < self.samples[-1][1]:
                self.samples.clear()
            self.samples.append((now, received))
            while len(self.samples) > 2 and self.samples[1][0] < now - 12:
                self.samples.popleft()
            tm, start = self.samples[0]
            rate = max(0, int((received - start) / (now - tm))) if now - tm >= 1 else 0
            self.latest = dict(
                step=self.step, received=received, total=self.total, speed=rate,
                eta=round((self.total - received)/rate) if rate and received < self.total else None,
                verified=len(self.checked), files=len(self.offset), hits=len(self.hits),
                file=self.current, sources=sorted(set(self.sources.values())),
                elapsed=int(now-self.start), updated=time.time(),
            )
            if self.publish:
                self.publish(self.latest)


class DriveCache:
    """Only a real Google Drive mount may receive writes. Never infer a mount from a directory."""
    def __init__(self, requested, mount=Path("/content/drive")):
        self.root = None
        self.warning = ""
        self.hits = set()
        self.pending = queue.Queue()
        self.state = dict(state="off", saved=0, total=0, written=0, bytes=0)
        self.lock = threading.Lock()
        if requested:
            try:
                if not os.path.ismount(mount):
                    raise OSError
                home = next((p for p in (mount / "MyDrive", mount / "My Drive")
                             if not p.is_symlink() and p.is_dir()), None)
                if not home:
                    raise OSError
                folder = home / "Frame-H3"
                for p in (folder, folder / "models-v1"):
                    if p.is_symlink():
                        raise OSError
                    p.mkdir(exist_ok=True)
                self.root = folder / "models-v1"
                self.state["state"] = "ready"
            except OSError:
                self.warn("Drive 未挂载或不可写，改用云端临时磁盘")

    def warn(self, message):
        with self.lock:
            self.warning = message

    def snapshot(self):
        with self.lock:
            return dict(self.state, hits=len(self.hits), warning=self.warning)

    def path(self, name):
        return self.root / (catalog.FILES[name]["sha256"] + ".bin")

    def restore(self, name, part, meter, cancel):
        if not self.root:
            return False
        row = catalog.FILES[name]
        source = self.path(name)
        try:
            partial = False
            if not source.exists() and row.get("repo") == "SulphurAI/Sulphur-3":
                source = self.root / ("." + row["sha256"] + ".canvas-s3-cache.part")
                partial = True
            if not safe_regular(source):
                return False
            length = source.stat().st_size
            if not (0 < length <= row["size"]) or (not partial and length != row["size"]):
                return False
            digest = hashlib.sha256()
            with source.open("rb") as src, part.open("xb") as dest:
                for block in iter(lambda: src.read(4*1024**2), b""):
                    downloads.check_cancel(cancel)
                    if dest.tell() + len(block) > row["size"]:
                        raise ValueError
                    dest.write(block)
                    digest.update(block)
                    meter.update(name, dest.tell(), "Drive 断点" if partial else "Drive 恢复")
            if partial:
                # Keep the prefix as a local .part. fetch() will range-resume,
                # hash the whole result and schedule a completed .bin for Drive.
                return False
            if digest.hexdigest() != row["sha256"]:
                raise ValueError
            with self.lock:
                self.hits.add(name)
            return True
        except InterruptedError:
            part.unlink(missing_ok=True)
            raise
        except (OSError, ValueError):
            part.unlink(missing_ok=True)
            meter.update(name, 0, "重新下载")
            self.warn("部分缓存无法读取或校验失败，已改从发布源下载")
            return False

    def schedule(self, names):
        if not self.root:
            return
        for name in names:
            if name in self.hits:
                continue
            with self.lock:
                self.state["total"] += 1
                self.state["bytes"] += catalog.FILES[name]["size"]
                self.state["state"] = "saving"
                self.pending.put(name)

    def write_one(self, name):
        row = catalog.FILES[name]
        target = self.path(name)
        tmp = target.with_name("." + target.name + "." + uuid.uuid4().hex + ".part")
        source = catalog.MODELS / name
        try:
            if not os.path.ismount(self.root.parents[2]) or self.root.is_symlink() or target.is_symlink():
                raise OSError
            if shutil.disk_usage(self.root).free < row["size"]:
                raise OSError("quota")
            digest = hashlib.sha256()
            with source.open("rb") as src, tmp.open("xb") as out:
                for block in iter(lambda: src.read(8*1024**2), b""):
                    out.write(block)
                    digest.update(block)
                    with self.lock:
                        self.state["written"] += len(block)
                out.flush()
                os.fsync(out.fileno())
            if digest.hexdigest() != row["sha256"] or tmp.stat().st_size != row["size"]:
                raise ValueError
            os.replace(tmp, target)
            with self.lock:
                self.state["saved"] += 1
        except (OSError, ValueError):
            self.warn("部分模型未写入 Drive，请检查挂载、可用空间或配额。生成可继续")
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def writer(self):
        while True:
            name = self.pending.get()
            try:
                self.write_one(name)
            finally:
                self.pending.task_done()
                with self.lock:
                    if self.pending.empty():
                        self.state["state"] = ("ready" if self.state["saved"] == self.state["total"]
                                               else "partial")


def fetch(name, meter, cache, cancel):
    downloads.check_cancel(cancel)
    path = catalog.MODELS / name
    row = catalog.FILES[name]
    size, expected = row["size"], row["sha256"]
    if path.is_symlink():
        raise ValueError("模型目录异常")
    hit = False
    if path.exists():
        if not safe_regular(path) or not catalog.installed(name):
            raise ValueError("已有模型大小异常")
        if not catalog.verified(path, expected):
            raise ValueError("已有模型校验失败")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = downloads.partial(path)
        if tmp.is_symlink() or (tmp.exists() and not safe_regular(tmp)):
            raise ValueError("临时文件异常")
        if not tmp.exists():
            hit = cache.restore(name, tmp, meter, cancel)
        if not hit:
            for attempt in range(3):
                downloads.check_cancel(cancel)
                offset = tmp.stat().st_size if tmp.exists() else 0
                meter.update(name, offset, "下载")
                digest = hashlib.sha256() if not offset else None
                try:
                    downloads.receive(downloads.source_url(row), tmp, size,
                                      lambda n: meter.update(name, n, "下载"), cancel, digest=digest, gated=row.get("gated", False))
                    # A resumed file includes a prefix from a previous transfer.
                    if digest is None:
                        actual = catalog.checksum(tmp, cancel, lambda n: meter.update(name, n, "校验断点文件"))
                    else:
                        actual = digest.hexdigest()
                    if actual != expected or tmp.stat().st_size != size:
                        tmp.unlink(missing_ok=True)
                        raise ValueError("下载校验失败")
                    break
                except InterruptedError:
                    raise
                except Exception as exc:
                    if isinstance(exc, HTTPError) and exc.code in (401, 403) and row.get("gated"):
                        raise ModelAccessError("请在 huggingface.co/" + row["repo"] +
                                               " 同意条款，并为 Colab 设置可读取该模型的 HF_TOKEN。") from None
                    print("下载重试", path.name, type(exc).__name__)
                    if attempt == 2:
                        raise RuntimeError("模型下载或校验失败 " + path.name) from None
                    cancel.wait(2**attempt)
        tmp.replace(path)
    catalog.remember_verified(path, expected)
    meter.update(name, size, done=True, hit=hit)
    print("模型已核对", path.name)


def prepare(names, meter, cache, cancel, install=None):
    required = sum(catalog.FILES[n]["size"] for n in names if not catalog.installed(n))
    catalog.MODELS.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(catalog.MODELS).free < required + 12 * 2**30:
        raise ModelSpaceError(f"Colab 磁盘不足，本次需下载 {required/2**30:.1f} GiB 并预留 12 GiB")
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(fetch, name, meter, cache, cancel) for name in names]
        try:
            if install:
                install()
            meter.update(step="准备模型并校验 SHA-256")
            for f in concurrent.futures.as_completed(futures):
                f.result()
        except BaseException:
            cancel.set()
            raise
    meter.update(step="模型校验完成")
