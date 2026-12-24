"""Resumable downloads from the fixed catalog. Only publish a verified, complete file."""

import fcntl
import http.client
import os
import shutil
import threading
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from .catalog import FILES, GROUPS, LABELS, MODELS, checksum, installed, model_path

RESERVE = 9 * 1024**3
hf_access = ""


def source_url(row):
    if "url" in row:
        return row["url"]
    base = os.getenv("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
    parts = urlsplit(base)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.query or parts.fragment:
        raise ValueError("HF_ENDPOINT 需要不含凭据的 HTTPS 地址")
    return base + "/" + row["repo"] + "/resolve/" + row["revision"] + "/" + quote(row["source"])


def partial(path):
    return path.with_name("." + path.name + ".part")


def summary(group):
    files = GROUPS[group]
    missing = [name for name in files if not installed(name)]
    return dict(
        id=group,
        label=LABELS[group],
        count=len(files),
        missing=missing,
        bytes=sum(FILES[name]["size"] for name in missing),
    )


def check_cancel(cancel):
    if cancel.is_set():
        raise InterruptedError("下载已停止，再次选择同一组可继续")


def receive(url, part, size, report, cancel, *, digest=None, gated=False):
    offset = part.stat().st_size if part.exists() else 0
    if offset == size:
        return
    if offset > size:
        raise ValueError(f"临时文件过大，请检查 {part.name}")
    headers = {"Accept-Encoding": "identity", "User-Agent": "Frame-Canvas/1.0"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    request = Request(url, headers=headers)
    token = hf_access if gated else ""
    if token and url.startswith("https://huggingface.co/"):
        # Do not forward an access token to signed object storage or configured mirrors.
        request.add_unredirected_header("Authorization", "Bearer " + token)
    with urlopen(request, timeout=45) as response:
        if urlsplit(response.geturl()).scheme != "https":
            raise ValueError("只允许 HTTPS 下载")
        if response.status == 206:
            expected = f"bytes {offset}-{size - 1}/{size}"
            if response.headers.get("Content-Range") != expected:
                raise ValueError("返回的续传范围错误，未改动临时文件")
        elif response.status == 200:
            offset = 0
        else:
            raise ValueError("下载请求失败")
        if int(response.headers.get("Content-Length", size - offset)) != size - offset:
            raise ValueError("服务器返回的文件大小与清单不符")
        flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (os.O_APPEND if offset else os.O_TRUNC)
        with os.fdopen(os.open(part, flags, 0o600), "wb") as out:
            while True:
                check_cancel(cancel)
                block = response.read(2 * 1024**2)
                if not block:
                    break
                if offset + len(block) > size:
                    raise ValueError("下载内容超过声明大小")
                out.write(block)
                if digest is not None:
                    digest.update(block)
                offset += len(block)
                report(offset)
    if offset != size:
        raise ConnectionError("下载中断，进度已保留")


def download(group, report, cancel):
    if group not in GROUPS:
        raise ValueError("未知模型组")
    MODELS.mkdir(parents=True, exist_ok=True)
    lock = os.open(MODELS / ".frame-download.lock", os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(lock, "r+b") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("已有下载进程，请稍后再试") from None
        plan = summary(group)
        need = 0
        for name in plan["missing"]:
            path = MODELS / name
            part = partial(path)
            if os.path.lexists(path):
                raise ValueError(f"同名文件大小不符，请先移走 {name}。不会覆盖已有文件")
            if part.is_symlink() or (
                part.exists() and (not part.is_file() or part.stat().st_nlink != 1)
            ):
                raise ValueError("异常临时文件 " + part.name)
            need += max(0, FILES[name]["size"] - (part.stat().st_size if part.exists() else 0))
        if plan["missing"] and shutil.disk_usage(MODELS).free < need + RESERVE:
            raise ValueError(f"空间不足，还需下载 {need / 2**30:.2f} GiB 并预留 9 GiB")
        done = 0
        for name in GROUPS[group]:
            check_cancel(cancel)
            path = MODELS / name
            item = FILES[name]
            if name not in plan["missing"]:
                path = model_path(name)
                report(name, done, plan["bytes"], "校验已有文件")
                if checksum(path, cancel) != item["sha256"]:
                    raise ValueError("已有文件摘要不符，请移走后重试 " + name)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            part = partial(path)
            for attempt in range(3):
                try:
                    report(name, done, plan["bytes"], "连接下载源")
                    receive(
                        source_url(item),
                        part,
                        item["size"],
                        lambda n, key=name, base=done: report(key, base + n, plan["bytes"], "下载中"),
                        cancel,
                    )
                    break
                except InterruptedError:
                    raise
                except (OSError, http.client.HTTPException) as exc:
                    if attempt == 2 or (isinstance(exc, HTTPError) and exc.code in (401, 403, 404)):
                        raise ValueError(f"{name} 下载失败，检查网络和下载源后重试。{exc}") from None
                    cancel.wait(2**attempt)
                    check_cancel(cancel)
            done += item["size"]
            report(name, done, plan["bytes"], "校验新文件")
            if checksum(part, cancel) != item["sha256"]:
                part.unlink()
                raise ValueError("下载文件 SHA-256 不符，已移除损坏的临时文件 " + name)
            check_cancel(cancel)
            os.link(part, path)  # Atomic publication, never overwrites an existing destination.
            part.unlink()


class Transfers:
    def __init__(self):
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.status = {"state": "idle"}

    def start(self, group):
        if not isinstance(group, str) or group not in GROUPS:
            raise ValueError("请选择已有的模型组")
        with self.lock:
            if self.status["state"] == "running":
                raise ValueError("已有下载任务")
            self.cancel.clear()
            self.status = dict(state="running", group=group, stage="准备下载")
            threading.Thread(target=self.worker, args=(group,), daemon=True).start()
            return self.status.copy()

    def stop(self):
        with self.lock:
            self.cancel.set()

    def worker(self, group):
        def update(name, done, total, stage):
            with self.lock:
                self.status.update(file=name, received=done, total=total, stage=stage)

        try:
            download(group, update, self.cancel)
        except InterruptedError as exc:
            result = dict(state="cancelled", message=str(exc))
        except Exception as exc:
            result = dict(state="failed", message=str(exc))
        else:
            result = dict(state="done", message=LABELS[group] + " 已校验完成")
        with self.lock:
            self.status = dict(group=group, **result)
