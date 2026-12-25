#!/usr/bin/env python3
"""Loopback-only HTTP interface. Assets and job paths are never supplied by the browser."""
from __future__ import annotations

import argparse
import fcntl
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

import tempfile
from pathlib import Path

import drama_export
import drama_tools
import media
import colab_control
import gallery
import image_generation
import video_models
import oc_storage
from background import LaunchAgent
from h3 import diagnostics, style_lora
from engine import ROOT, ASSET_PATTERN, JOB_PATTERN, normalize_image, require, ACTIVE
from projects import Projects, Conflict, ID, MAX_BOARD, ORIGINAL

WEB = ROOT / "web"
DATA = ROOT / "data"
STATIC = {"/" + p.name: p for p in WEB.iterdir() if p.is_file()}
STATIC["/"] = WEB / "index.html"


class Handler(BaseHTTPRequestHandler):
    def guard(self):
        host = self.headers.get("Host")
        port = self.server.server_port
        require(host in (f"127.0.0.1:{port}", f"localhost:{port}"), "仅允许本机访问")
        require(self.headers.get("Origin", "http://" + host) == "http://" + host,
                "不允许跨域访问")
        require(self.headers.get("Sec-Fetch-Site") != "cross-site" or self.path == "/",
                "请从本机画布操作")
        if self.command == "POST":
            require(self.headers.get("X-Canvas") == "1", "请从画布发起请求")
        return urlsplit(self.path).path

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cache-Control", "no-store")
        if getattr(self, "editor_page", False):
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; "
                             "style-src 'self' 'unsafe-inline'; media-src 'self' blob: data:; "
                             "img-src 'self' blob: data:; font-src 'self' blob: data:; worker-src 'self' blob:; "
                             "connect-src 'self' blob: data:; frame-ancestors 'self'; "
                             "base-uri 'none'; object-src 'none'; form-action 'none'")
            return super().end_headers()
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
                         "base-uri 'none'; object-src 'none'; form-action 'none'")
        super().end_headers()

    def reply(self, data, code=200):
        raw = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def file(self, path, content_type=None):
        size = path.stat().st_size
        start, end = 0, size-1
        requested = self.headers.get("Range")
        if requested:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested)
            if not match or not any(match.groups()):
                return self.reply({"error": "无效范围"}, 416)
            a, b = match.groups()
            if a:
                start, end = int(a), min(end, int(b)) if b else end
            else:
                start = max(0, size-int(b))
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        self.send_response(206 if requested else 200)
        if requested:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Type", content_type or mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end-start+1))
        self.end_headers()
        if self.command == "HEAD":
            return
        with path.open("rb") as f:
            f.seek(start)
            while start <= end:
                data = f.read(min(end-start+1, 256*1024))
                if not data:
                    break
                self.wfile.write(data)
                start += len(data)

    def output_path(self, engine, job_id):
        require(engine.records.get(job_id, {}).get("state") == "done", "请先完成上一幕的视频生成")
        path = engine.jobs / job_id / "video.mp4"
        require(path.is_file(), "找不到上一幕的成片")
        return path

    def project_api(self, projects, path):
        if self.command in ("GET", "HEAD"):
            if match := re.fullmatch(f"/api/projects/({ID})/job-trash", path):
                return self.reply(projects.recycled(match[1]))
            if path == "/api/projects/queue":
                return self.reply(projects.queue_view())
            if path in ("/api/projects", "/api/status"):
                return self.reply(projects.listing())
            if match := re.fullmatch(f"/api/projects/({ID})", path):
                return self.reply(projects.get(match[1]))
        else:
            n = int(self.headers.get("Content-Length", "0"))
            require(0 < n <= MAX_BOARD, "项目数据过大，单次上限 12 MiB")
            data = json.loads(self.rfile.read(n))
            require(isinstance(data, dict), "项目参数无效")
            if match := re.fullmatch(f"/api/projects/({ID})/jobs/({JOB_PATTERN})/(trash|restore|purge)", path):
                return self.reply(projects.change_record(match[1], match[2], match[3], data))
            if path == "/api/projects/queue":
                return self.reply(projects.queue_view(data))
            if path == "/api/projects":
                return self.reply(projects.create(data.get("name")), 201)
            if path == "/api/projects/import":
                return self.reply(projects.migrate(data.get("board")))
            if match := re.fullmatch(f"/api/projects/({ID})/(save|rename|copy|copy-shot|delete|restore)", path):
                return self.reply(projects.action(match[1], match[2], data))
        self.reply({"error": "未找到项目操作"}, 404)

    def handle_api(self):
        path = self.guard()
        if self.command in ("GET", "HEAD") and path.startswith("/pose3d/"):
            suffix = path.rsplit(".", 1)[-1]
            types = {"mjs": "text/javascript", "js": "text/javascript", "json": "application/json",
                     "gz": "application/octet-stream", "png": "image/png"}
            require(suffix in types, "无效姿势资源")
            return self.file(gallery.studio(path.removeprefix("/pose3d/")), types[suffix])
        if self.command in ("GET", "HEAD") and path.startswith("/opencut/"):
            self.editor_page = path in ("/opencut/", "/opencut/index.html")
            return self.file(oc_storage.static(path))
        if self.command in ("GET", "HEAD") and path in STATIC:
            return self.file(STATIC[path])
        projects = getattr(self.server, "projects", None)
        if projects is None:
            return self.project_request(path, self.server.engine)
        if path == "/api/projects" or path.startswith("/api/projects/") or self.path == "/api/status?projects=1":
            return self.project_api(projects, path)
        if match := re.fullmatch(f"/p/({ID})(/.*)", path):
            key, path = match.groups()
        elif path in ("/api/stop", "/api/environment", "/api/models", "/api/models/cancel", "/api/colab",
                      "/api/colab/account", "/api/colab/manage", "/api/colab/live", "/api/colab/drive", "/api/colab/hf"):
            key = projects.default
        elif path == "/api/status" and ORIGINAL not in projects.entries:
            return self.reply(dict(app="framecanvas-h3", jobs=[], error="请刷新画布切换项目"))
        else:
            # Old tabs can only access their original workspace.
            key = ORIGINAL
        with projects.access(key, writing=self.command == "POST") as engine:
            return self.project_request(path, engine)

    def project_request(self, path, engine):
        if self.command in ("GET", "HEAD"):
            if path == "/api/drama/voices":
                return self.reply(list(drama_tools.mac_voices()))
            if path == "/api/video-models":
                return self.reply(dict(video_models.inventory(), **engine.scheduler.video_profiles.settings()))
            if path == "/api/images/settings":
                remote = engine.scheduler.remote or {}
                qwen = dict(models=remote.get("imageModels", []), sizes=image_generation.SIZES["qwen21"],
                            connected=bool(remote), tier=remote.get("tier"), extra={k: remote.get("extra", {}).get(k)
                                                          for k in remote.get("imageModels", [])})
                return self.reply(dict(image_generation.inventory(), qwen=qwen,
                                       api=engine.scheduler.image_credentials.public()))
            if match := re.fullmatch(f"/images/({JOB_PATTERN})[.]png", path):
                return self.file(engine.image_path(match[1]))
            if match := re.fullmatch(f"/api/frames/({JOB_PATTERN})/([0-9]{{1,3}})[.]png", path):
                frame = media.decode_frame(self.output_path(engine, match[1]), int(match[2]))
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(frame)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(frame)
                return
            if path == "/api/opencut":
                return self.reply(oc_storage.document(engine))
            if match := re.fullmatch(f"/opencut-media/({ASSET_PATTERN})", path):
                return self.file(oc_storage.asset(engine, match[1]))
            if path == "/api/environment":
                busy = engine.scheduler.busy()
                return self.reply(dict(diagnostics.inspect(busy=busy), transfer=engine.transfers.status.copy(),
                                       remote=engine.scheduler.remote, colab=colab_control.panel(engine.scheduler)))
            if path == "/api/colab/account":
                return self.reply(colab_control.account())
            if path == "/api/colab/live":
                return self.reply(colab_control.live(engine.scheduler))
            if match := re.fullmatch(r"/api/gallery/([a-z]+)", path):
                return self.reply({"items": list(gallery.catalog(match[1]).values())})
            if match := re.fullmatch(rf"/api/gallery/([a-z]+)/({gallery.KEY})/(normal|depth)(/preview)?", path):
                kind, key, view, preview = match.groups()
                return self.file(gallery.asset(kind, key, view, thumb=not preview))
            if match := re.fullmatch(f"/api/jobs/({JOB_PATTERN})/resume", path):
                return self.reply(engine.resume_plan(match[1]).summary())
            if path == "/api/status":
                return self.reply(engine.snapshot())
            if match := re.fullmatch(f"/assets/({ASSET_PATTERN})[.](png|mp4|wav)", path):
                return self.file(engine.assets / (match[1]+"."+match[2]))
            if match := re.fullmatch(f"/(original|enhanced)/({JOB_PATTERN})[.]png", path):
                job = engine.records.get(match[2], {})
                if job.get("state") == "done" and job.get("assetKind") == "image":
                    if match[1] == "original" or job.get("upscaleReady"):
                        return self.file(engine.jobs / match[2] / ("original.png" if match[1] == "original" else "upscaled.png"))
            if match := re.fullmatch(f"/enhanced/({JOB_PATTERN})[.]mp4", path):
                job = engine.records.get(match[1], {})
                if job.get("state") == "done" and job.get("upscaleReady"):
                    return self.file(engine.jobs / match[1] / "upscaled.mp4")
            if match := re.fullmatch(f"/video/({JOB_PATTERN})[.]mp4", path):
                if engine.records.get(match[1], {}).get("state") == "done":
                    return self.file(engine.jobs / match[1] / "video.mp4")
        else:
            n = int(self.headers.get("Content-Length", "0"))
            if path == "/api/drama/voice":
                require(0 < n < 8192, "配音请求过大")
                data = json.loads(self.rfile.read(n))
                require(isinstance(data, dict), "配音参数无效")
                if data.get("engine") in ("indextts2", "qwen3tts"):
                    import colab_voice
                    return self.reply(colab_voice.record(engine, data))
                require(data.get("engine", "mac") == "mac", "未知配音引擎")
                return self.reply(drama_tools.record(engine.assets, data))
            if path == "/api/drama/dub-shot":
                require(0 < n <= 32768, "镜头配音数据过大")
                with tempfile.TemporaryDirectory() as folder:
                    return self.file(drama_export.dub_shot(engine, json.loads(self.rfile.read(n)), Path(folder)))
            if path == "/api/drama/export":
                require(0 < n <= MAX_BOARD, "导出清单过大")
                with tempfile.TemporaryDirectory() as folder:
                    result = drama_export.export(engine, json.loads(self.rfile.read(n)), Path(folder))
                    return self.file(result)
            if path == "/api/drama/lora":
                return self.reply(style_lora.upload(engine.assets, self.rfile, n))
            if path == "/api/drama/images":
                require(0 < n <= MAX_BOARD, "请分批提交分镜图")
                plans = json.loads(self.rfile.read(n))
                require(isinstance(plans, list) and 0 < len(plans) <= 300, "请分批提交分镜图")
                return self.reply(engine.add_boards([drama_tools.pack_references(engine.assets, plan)
                                                     for plan in plans]), 202)
            if path == "/api/jobs/batch":
                require(0 < n <= MAX_BOARD, "请分批提交镜头")
                return self.reply(engine.add_many(json.loads(self.rfile.read(n))), 202)
            if path == "/api/opencut/media":
                return self.reply(oc_storage.upload(engine, self.rfile, n))
            if path == "/api/opencut":
                require(0 < n <= oc_storage.MAX_DOCUMENT, "剪辑工程文件过大，上限 32 MiB")
                return self.reply(oc_storage.save(engine, self.rfile.read(n)))
            if path in ("/api/assets/video", "/api/assets/audio"):
                return self.reply(media.receive(self.rfile, n, path.rsplit("/", 1)[1], engine.assets))
            require(0 <= n <= (25*1024**2 if path == "/api/assets" else 65536), "文件过大，单图上限 25 MB")
            if path == "/api/gallery/import":
                require(0 < n <= 2048, "无效的图库请求")
                return self.reply(gallery.import_images(json.loads(self.rfile.read(n)), engine.assets))
            if path == "/api/video-models":
                return self.reply(engine.scheduler.video_profiles.configure(json.loads(self.rfile.read(n))))
            if path == "/api/images/settings":
                return self.reply(engine.scheduler.image_credentials.configure(json.loads(self.rfile.read(n))))
            if path == "/api/images":
                return self.reply(engine.add_image(json.loads(self.rfile.read(n))), 202)
            if match := re.fullmatch(f"/api/images/({JOB_PATTERN})/material", path):
                self.rfile.read(n)
                with engine.lock:
                    raw = engine.image_path(match[1]).read_bytes()
                return self.reply(normalize_image(raw, engine.assets, preserve=True))
            if match := re.fullmatch(f"/api/frames/({JOB_PATTERN})", path):
                source = self.output_path(engine, match[1])
                data = json.loads(self.rfile.read(n))
                require(isinstance(data, dict) and "frame" in data, "请指定取帧方式")
                pick = data["frame"]
                require(pick is None or type(pick) is int and 0 <= pick < 1000, "帧号无效")
                count = media.frame_count(source)
                index = count - 1 if pick is None else min(pick, count - 1)
                image = normalize_image(media.decode_frame(source, index), engine.assets, preserve=True)
                return self.reply(dict(id=image["id"], index=index, count=count))
            if path == "/api/colab/hf":
                require(0 < n <= 512, "授权参数无效")
                return self.reply(colab_control.set_hf_access(engine.scheduler, json.loads(self.rfile.read(n))))
            if path == "/api/colab/drive":
                require(0 < n <= 256, "授权操作无效")
                return self.reply(colab_control.drive_answer(engine.scheduler, json.loads(self.rfile.read(n))))
            if path == "/api/colab/manage":
                require(0 < n <= 512, "无效的 GPU 操作")
                return self.reply(colab_control.begin(engine.scheduler, json.loads(self.rfile.read(n))), 202)
            if path == "/api/colab":
                require(0 < n <= 512, "模型地址过长")
                data = json.loads(self.rfile.read(n))
                require(isinstance(data, dict) and set(data) == {"address"}, "请填写模型服务地址")
                return self.reply(engine.connect(data["address"]))
            if path == "/api/models":
                data = json.loads(self.rfile.read(n))
                require(isinstance(data, dict) and set(data) == {"group"}, "仅支持清单中的模型组")
                return self.reply(engine.start_download(data["group"]), 202)
            if path == "/api/models/cancel":
                self.rfile.read(n)
                engine.transfers.stop()
                return self.reply({"ok": True})
            if path == "/api/stop":
                engine.stop_when_idle()
                self.reply({"stopped": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            if path == "/api/assets":
                return self.reply(normalize_image(self.rfile.read(n), engine.assets, preserve=True))
            if path == "/api/upscale/asset":
                return self.reply(engine.enhance_asset(json.loads(self.rfile.read(n))), 202)
            if match := re.fullmatch(f"/api/upscale/({JOB_PATTERN})", path):
                return self.reply(engine.enhance_existing(match[1], json.loads(self.rfile.read(n))), 202)
            if match := re.fullmatch(f"/api/jobs/({JOB_PATTERN})/resume", path):
                return self.reply(engine.resume_job(match[1], json.loads(self.rfile.read(n))), 202)
            if path == "/api/jobs":
                return self.reply(engine.add(json.loads(self.rfile.read(n))), 202)
            if match := re.fullmatch(f"/api/jobs/({JOB_PATTERN})/(cancel|reveal)", path):
                if match[2] == "cancel":
                    return self.reply(engine.cancel(match[1]))
                require(match[1] in engine.records, "任务不存在")
                folder = engine.jobs / match[1]
                subprocess.run(["/usr/bin/open", str(folder)], check=True)
                return self.reply({"ok": True})
        self.reply({"error": "未找到"}, 404)

    def dispatch(self):
        try:
            self.handle_api()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except FileNotFoundError:
            self.reply({"error": "未找到本地文件"}, 404)
        except Conflict as exc:
            self.reply({"error": str(exc)}, 409)
        except ValueError as exc:
            self.reply({"error": str(exc)}, 400)
        except Exception:
            traceback.print_exc()
            self.reply({"error": "服务异常，请查看画布服务日志"}, 500)

    do_GET = do_HEAD = do_POST = dispatch

    def log_message(self, fmt, *args):
        if len(args) >= 2 and str(args[1])[0] in "45":
            super().log_message(fmt, *args)


def serve(port):
    DATA.mkdir(exist_ok=True)
    with (DATA / "service.lock").open("a") as lock, ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        # A second process must never mark the first worker's renders as interrupted.
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        server.projects = Projects(DATA)
        print(f"画布已启动 http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("正在退出")
            scheduler = server.projects.scheduler
            with scheduler.lock:
                scheduler.closing = True
                scheduler.transfers.stop()
                for engine in scheduler.engines:
                    for job in engine.records.values():
                        if job["state"] in ACTIVE:
                            engine.cancel(job["id"])
            while scheduler.busy() or scheduler.transfers.status["state"] == "running":
                time.sleep(0.2)


def upgrade_idle_canvas(opener, url):
    """Only upgrade this checkout's old, detached backend on an explicit launcher open."""
    try:
        with opener.open(url + "api/environment", timeout=3) as res:
            info = json.load(res)
        panel = info["colab"]
        if (any(g.get("id") == "zimage" for g in info.get("groups", []))
                or info["models"] != str(ROOT / ".runtime/test-shared/models")
                or info["remote"] is not None or panel["busy"]
                or (panel["operation"] or {}).get("running") or info["transfer"]["state"] == "running"):
            return False
        # The service checks the global queue again while holding the scheduler lock.
        request = Request(url+"api/stop", data=b"", headers={"X-Canvas":"1"})
        with opener.open(request, timeout=5) as res:
            return json.load(res).get("stopped") is True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def launch(port, stop=False, *, open_browser=True):
    url = f"http://127.0.0.1:{port}/"
    opener = build_opener(ProxyHandler({}))
    agent = LaunchAgent(ROOT, port) if sys.platform == "darwin" and not os.getenv("FRAME_STANDALONE") else None
    def online():
        try:
            with opener.open(url+"api/status", timeout=2) as res:
                return json.load(res).get("app") == "framecanvas-h3"
        except (OSError, ValueError):
            return False
    if stop:
        if not online():
            print("画布未运行")
            return
        request = Request(url+"api/stop", data=b"", headers={"X-Canvas":"1"})
        try:
            with opener.open(request, timeout=5) as res:
                if json.load(res).get("stopped"):
                    if agent:
                        agent.after_stop()
                    print("画布已关闭。重新打开请双击「启动画布.command」。")
        except HTTPError as exc:
            raise SystemExit(json.load(exc)["error"])
        return
    if (open_browser and port == 8798 and os.getenv("FRAME_TEST_UPGRADE") == "1" and online()
            and upgrade_idle_canvas(opener, url)):
        for _ in range(50):
            time.sleep(0.1)
            if not online():
                break
        time.sleep(0.25)
    if not online():
        DATA.mkdir(exist_ok=True)
        proc = None
        log_path = agent.log if agent else DATA / "server.log"
        if agent:
            agent.start()
        else:
            with log_path.open("ab") as log:
                proc = subprocess.Popen([sys.executable, "-B", __file__, "--port", str(port)], cwd=ROOT,
                                        stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        for i in range(600 if agent else 100):
            if online():
                break
            if proc and proc.poll() is not None:
                break
            if agent and i % 10 == 9 and agent.status() != "running":
                break
            if agent and i == 29:
                print("如 macOS 询问，请允许 Python 访问画布所在文件夹。", flush=True)
            time.sleep(0.1)
        if not online():
            raise SystemExit(f"画布尚未就绪，请检查文件夹权限、端口 {port} 以及 {log_path}")
    if open_browser:
        subprocess.run(["/usr/bin/open", url], check=True)
    print(f"画布已在后台运行，可以关闭终端。\n{url}\n如需退出画布，请双击「停止画布.command」。")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=os.getenv("FRAME_CANVAS_PORT", "8798"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--open", action="store_true")
    mode.add_argument("--background", action="store_true", help="在后台启动画布，不打开浏览器")
    mode.add_argument("--stop", action="store_true")
    args = parser.parse_args()
    if args.open or args.background or args.stop:
        launch(args.port, args.stop, open_browser=args.open)
    else:
        serve(args.port)
