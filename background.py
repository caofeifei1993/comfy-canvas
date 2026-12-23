"""Start a per-checkout, on-demand macOS user service, independent of its caller."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit


class LaunchAgent:
    def __init__(self, root, port):
        self.root, self.port = root.resolve(), port
        key = hashlib.sha256(os.fsencode(self.root)).hexdigest()[:16]
        self.domain = f"gui/{os.getuid()}"
        self.label = f"local.framecanvas.{key}.{port}"
        self.service = self.domain + "/" + self.label
        self.log = Path.home() / "Library/Logs/FrameCanvas" / (self.label + ".log")

    def configuration(self):
        env = {k: os.environ[k] for k in ("PATH", "FRAME_COMFY_DIR", "FRAME_SHARED_DIR") if k in os.environ}
        env.update(PYTHONNOUSERSITE="1", PYTHONUNBUFFERED="1", LANG="zh_CN.UTF-8")
        if base := os.getenv("HF_ENDPOINT"):
            url = urlsplit(base)
            if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
                raise SystemExit("HF_ENDPOINT 需要不含凭据的 HTTPS 地址")
            env["HF_ENDPOINT"] = base
        return dict(Label=self.label, ProgramArguments=[
            sys.executable, "-B", str(self.root / "server.py"), "--port", str(self.port)
        ], RunAtLoad=True, KeepAlive=False, EnvironmentVariables=env,
            StandardOutPath=str(self.log), StandardErrorPath=str(self.log))

    @staticmethod
    def control(*args):
        return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True, timeout=15)

    def status(self):
        result = self.control("print", self.service)
        if result.returncode:
            return "absent"
        return "running" if re.search(r"(?m)^\s*pid = \d+", result.stdout) else "idle"

    def unload_idle(self):
        # Never terminate a live worker, even on a startup timeout or a slow shutdown.
        if self.status() == "idle":
            self.control("bootout", self.service)

    def start(self):
        self.log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.status() == "running":
            return
        self.unload_idle()
        # Not installed in LaunchAgents: login/reboot never starts jobs automatically.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / (self.label + ".plist")
            path.write_bytes(plistlib.dumps(self.configuration()))
            result = self.control("bootstrap", self.domain, str(path))
            if result.returncode and self.status() != "running":
                raise SystemExit("无法启动 macOS 后台服务，请在当前用户的桌面登录后重试。\n" + result.stderr.strip())

    def after_stop(self):
        for _ in range(50):
            if self.status() != "running":
                self.unload_idle()
                return
            time.sleep(0.1)
