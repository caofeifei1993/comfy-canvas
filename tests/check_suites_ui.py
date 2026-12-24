"""Exercise both A100 profiles against temporary, paused canvas projects."""
import os
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.getcwd())
import colab_control
import colab_deploy
import colab_link
import server
from h3 import catalog, cloud_models, suites, video
from projects import Projects

for tier, memory in [(40, 40536), (80, 81198)]:
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as srv:
        srv.projects = Projects(Path(tmp))
        scheduler = srv.projects.scheduler
        scheduler.pause(True)
        address = colab_link.address_for("test")
        videos, images = suites.supported(memory)
        scheduler.remote = dict(address=address, vramMiB=memory, tier=tier, profile="a100-auto",
                                gpu=f"NVIDIA A100-SXM4-{tier}GB", groups=[], lazy=True,
                                videoModels=[*catalog.VIDEO_MODELS, *videos], videoSizes=list(video.PRESETS),
                                imageModels=["qwen21", "qwenpose", *images],
                                extra={k: cloud_models.size_for([k]) for k in suites.GROUPS},
                                hfConfigured=False, expires=colab_deploy.MANUAL_EXPIRY)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with patch.object(colab_control, "lease", return_value=dict(address=address)), \
                 patch.object(colab_control, "account", return_value=dict(instances=[], balance=10, hourly=0)), \
                 patch.object(colab_control, "live", return_value=dict(groups=[])):
                subprocess.run(["node", "tests/suites.cjs", str(srv.server_port), str(tier)], check=True, timeout=45)
        finally:
            srv.shutdown()
