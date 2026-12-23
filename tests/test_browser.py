"""End-to-end browser test. Substitute color bars ONLY for the model execution step."""
import os
from pathlib import Path
import subprocess as sp
import tempfile
import threading

from test_engine import Engine, fixture_asset
from test_ref import sample_media
from unittest.mock import patch
from engine import FILM, ROOT
from server import Handler, ThreadingHTTPServer


class FixtureEngine(Engine):
    def invoke(self, job, folder, args):
        if args[0] == "ffmpeg" or args[3] in ("打包", "核包"):
            return super().invoke(job, folder, args)
        assert args[2] in (str(FILM),str(ROOT/"ref2va.py")) and args[3]=="执行" and args[-1]=="--run"
        dest = folder / "H3/原片"
        dest.mkdir()
        # H3 keeps a slightly longer audio file for some request lengths.
        common = ["ffmpeg","-v","error","-f","lavfi","-i"]
        sp.run([*common, "smptebars=s=864x480:r=24:d=6","-c:v","libx264","-pix_fmt","yuv420p",
                str(dest/"base_v001.mp4")],check=True)
        sp.run([*common, "sine=frequency=440:duration=6.2",str(dest/"sound.flac")],check=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        patch("ref2va.missing_weights",return_value=[]).start()
        video,audio=sample_media(Path(tmp))
        engine = server.engine = FixtureEngine(Path(tmp))
        path = engine.assets / (fixture_asset(engine.assets)+".png")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            env = os.environ.copy()
            env.setdefault("NODE_PATH",str(Path.home()/".cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules"))
            sp.run(["node",str(ROOT/"tests/browser.cjs"),str(server.server_port),str(path),str(video),str(audio)],check=True,env=env,timeout=115)
        finally:
            server.shutdown()
