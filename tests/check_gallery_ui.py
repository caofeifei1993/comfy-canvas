"""Exercise the real gallery in an isolated, paused project. No cloud execution."""
import os
import subprocess as sp
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, os.getcwd())
import colab_link
import engine
import server
from projects import Projects


with tempfile.TemporaryDirectory() as td, ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as srv:
    folder = Path(td)
    srv.projects = Projects(folder / "projects")
    scheduler = srv.projects.scheduler
    scheduler.pause(True)
    scheduler.remote = dict(address=colab_link.address_for("test-gallery"), gpu="NVIDIA L4",
                            groups=["pika6", "turbo8", "ref2va"], expires=2**53-1)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        sp.run(["node", "tests/gallery.cjs", str(srv.server_port)], check=True, timeout=125)
        project = srv.projects.engines[srv.projects.default]
        job, = project.records.values()
        assert job["state"] == "queued" and job["backend"] == "colab"
        assert len(colab_link.media_names(job)) == 3
        target = folder / "pack"
        target.mkdir()
        command, args = engine.prepare(target, job, project.assets)
        for step in ("打包", "核包"):
            sp.run([*command, step, *args], check=True, env=dict(os.environ, FRAME_CUDA="1"))
        print("Verified Ref2VA workflow locally. No submission to Colab.")
    finally:
        srv.shutdown()
