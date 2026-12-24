"""Standalone browser smoke test. No runtime, cloud requests or rendering."""
import json
import os
import subprocess as sp
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,os.getcwd())
import server,colab_control as cc,colab_deploy as dep
from projects import Projects
from colab_link import address_for
from PIL import Image
from http.server import ThreadingHTTPServer
with tempfile.TemporaryDirectory() as td,ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as srv:
    d=Path(td)
    srv.projects=Projects(d)
    srv.projects.scheduler.pause(True)
    addr=address_for("fake")
    info={"address":addr,"gpu":"NVIDIA L4","groups":["pika6"],"expires":dep.MANUAL_EXPIRY,
          "lazy":True,"videoModels":["h3","sulphur3","sulphur3-bf16"],
          "extra":{"ref2va":22*2**30,"sulphur3-ref2va":40225730400,
                   "sulphur3-turbo8":11433462056,"sulphur3-bf16-turbo8":40225724328},
          "cache":dict(state="saving",saved=1,total=4,hits=2,written=123,bytes=456)}
    dep.LEASE=d/"lease.json"
    account=dict(balance=36.52,hourly=0,instances=[])
    def fake_start(*args,**kwargs):
        saved=dict(endpoint="fake",address=addr,expires=dep.MANUAL_EXPIRY)
        dep.LEASE.write_text(json.dumps(saved))
        account.update(hourly=2.73,instances=[dict(gpu="L4",address=addr)])
        return saved
    def fake_release(_):
        account.update(hourly=0,instances=[])
    def wait_ready(lease, report, timeout):
        report("正在准备模型",dict(total=4*2**30, received=2*2**30, speed=80*2**20, eta=26,
              verified=2,files=6,updated=time.time(),sources=["Drive 恢复","下载"],hits=1,file="H3.gguf"))
        time.sleep(3.5)
        return info
    patch('engine.preflight').start()
    patch.object(cc,'account',return_value=account).start()
    patch.object(cc.Transport,'check',return_value=info).start()
    patch.object(dep,'start',side_effect=fake_start).start()
    patch.object(dep,'attach',side_effect=AssertionError).start()
    patch.object(dep,'release',side_effect=fake_release).start()
    patch.object(dep,'deploy').start()
    patch.object(dep,'mount_drive',side_effect=lambda lease,consent:consent("",25)).start()
    patch.object(dep,'wait_ready',side_effect=wait_ready).start()
    Image.new("RGB",(864,480),"navy").save(d/"reference.png")
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    try:
        sp.run(['node','tests/colab.cjs',str(srv.server_port),str(d/'reference.png')],check=True,timeout=65)
        dep.release.assert_called_once()
        dep.start.assert_called_once_with(None,gpu='L4')
        dep.mount_drive.assert_called_once()
        dep.deploy.assert_called_once()
        assert dep.deploy.call_args.args[1] == ["pika6"] and dep.deploy.call_args.kwargs["drive"]
    finally: srv.shutdown()
