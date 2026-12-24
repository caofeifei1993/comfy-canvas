"""End-to-end browser test. Substitute color bars ONLY for the model execution step."""
import os
from pathlib import Path
import subprocess as sp
import tempfile
import threading

from test_engine import Engine, fixture_asset
from test_ref import sample_media
from unittest.mock import patch
from engine import FL2VA, ROOT
from projects import Projects, ORIGINAL
from server import Handler, ThreadingHTTPServer


class FixtureEngine(Engine):
    def invoke(self, job, folder, args):
        if args[0] == "ffmpeg" or args[3] in ("打包", "核包"):
            return super().invoke(job, folder, args)
        assert args[2] in (str(FL2VA),str(ROOT/"ref2va.py")) and args[3]=="执行" and args[-1]=="--run"
        dest = folder / "H3/原片"
        dest.mkdir()
        # H3 keeps a slightly longer audio file for some request lengths.
        common = ["ffmpeg","-v","error","-f","lavfi","-i"]
        sp.run([*common, "smptebars=s=864x480:r=24:d=6","-c:v","libx264","-pix_fmt","yuv420p",
                str(dest/"base_v001.mp4")],check=True)
        sp.run([*common, "sine=frequency=440:duration=6.2",str(dest/"sound.flac")],check=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        def simulated_download(group, report, cancel):
            assert group == "ref2va"
            report("dummy", 1, 2, "测试续传")
            if not cancel.wait(15):
                raise AssertionError("未停止模拟下载")
            raise InterruptedError("模拟下载已停止")

        patch("h3.catalog.MODELS", Path(tmp)/"empty").start()
        patch("h3.downloads.download", simulated_download).start()
        import time
        address = "colab://" + "a"*24 + "/h3"
        patch("colab_control.lease",return_value=None).start()
        patch("colab_control.account",return_value=dict(balance=30, hourly=0, instances=[])).start()
        patch("colab_link.Transport.check", return_value=dict(
            address=address, gpu="Test GPU", groups=["turbo8","ref2va"], expires=time.time()+300)).start()
        patch("engine.preflight").start()
        patch("ref2va.missing_weights",return_value=[]).start()
        video,audio=sample_media(Path(tmp))
        server.projects = Projects(Path(tmp), FixtureEngine)
        engine = server.projects.engines[ORIGINAL]
        path = engine.assets / (fixture_asset(engine.assets)+".png")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            env = os.environ.copy()
            sp.run(["node",str(ROOT/"tests/browser.cjs"),str(server.server_port),str(path),str(video),str(audio)],check=True,env=env,timeout=115)
        finally:
            server.shutdown()
