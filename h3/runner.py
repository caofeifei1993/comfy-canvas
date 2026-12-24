import http.client
import json
import os
import shutil
import socket
import subprocess as sp
import tempfile
import time
from pathlib import Path

from . import graphs as h
from .catalog import check_files, video_route
from .launcher import command, environment
from .paths import COMFY, CUDA, NODES, PORT, SHARED
from .validation import digest, require, video_check


def record(p, data):
    with p.open("x", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def validate(plan, shot, folder, override=None, lora_override=None):
    data = h.load(plan)
    h.check(data, plan.parent, "结构")
    matches = [x for x in data["shots"] if x["id"] == shot]
    require(len(matches) == 1, "镜号不存在")
    one = matches[0]
    h.check(
        dict(data, shots=[dict(one, dissolve_after=0)], target_frames=one["frames"], audio=""),
        plan.parent,
        "检查",
    )
    graphs, m = h.compile_one(data, plan, one, override, lora_override)
    recorded = h.load(folder / "交接.json")
    if "method" not in recorded and "steps" not in recorded and m["method"] == "turbo8":
        # Historical Turbo 8 receipts predate named methods. Still compare every graph.
        m.pop("method")
        m.pop("steps")
    require(
        recorded.get("method", "turbo8") == m.get("method", "turbo8"),
        "任务包与所选生成方法不符，请核对 --method 和镜头表",
    )
    require(recorded == m, "镜头表与交接表不符，请另开版本打包")
    for step, g in graphs.items():
        require(h.load(folder / (step + ".json")) == g, step + " 执行图不符")
    for item in m["references"]:
        require(digest(folder / "input" / item["input"]) == item["sha256"], "输入图片摘要不符")
    print(
        "核包通过",
        m.get("method", "turbo8"),
        m["project"],
        shot,
        m["version"],
        "请求",
        m["requested"],
        "留用",
        m["keep"],
        "帧",
    )
    return graphs, m


def install_file(src, dst, sha):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(dst):
        require(
            dst.is_file() and not dst.is_symlink() and digest(dst) == sha,
            "同名异物，请另开版本 " + str(dst),
        )
        return
    with tempfile.TemporaryDirectory(dir=dst.parent) as td:
        temp = Path(td) / "part"
        shutil.copyfile(src, temp)
        require(digest(temp) == sha, "复制文件校验失败")
        os.link(temp, dst)


def api(path, data=None, timeout=20):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    try:
        c.request(
            "GET" if data is None else "POST",
            "/" + path,
            None if data is None else json.dumps(data).encode(),
            {"Content-Type": "application/json"},
        )
        r = c.getresponse()
        payload = r.read()
        require(r.status == 200, payload.decode(errors="replace")[:1800])
        return json.loads(payload)
    finally:
        c.close()


def submit(folder, stage, g):
    with socket.socket() as s:
        require(s.connect_ex(("127.0.0.1", PORT)) != 0, "8197 已占用，保留现有服务并停止本次启动")
    logdir = folder / "记录"
    with (logdir / "server.log").open("ab", buffering=0) as out:
        proc = sp.Popen(
            command(folder),
            stdin=sp.DEVNULL,
            stdout=out,
            stderr=sp.STDOUT,
            cwd=COMFY,
            env=environment(stage == "sample"),
        )
        try:
            for _ in range(150):
                require(proc.poll() is None, "本镜服务已退出，请查看记录/server.log")
                try:
                    if api("system_stats", timeout=2):
                        break
                except (OSError, http.client.HTTPException):
                    pass
                time.sleep(1)
            else:
                raise ValueError("服务启动超时")
            if CUDA:
                import psutil
                owners = [s.pid for s in psutil.net_connections(kind="tcp4")
                          if s.laddr.port == PORT and s.status == psutil.CONN_LISTEN]
            else:
                owners = [int(pid) for pid in sp.check_output(
                    ["/usr/sbin/lsof", "-nP", "-t", f"-iTCP:{PORT}", "-sTCP:LISTEN"], text=True
                ).split()]
            require(owners == [proc.pid], "监听进程与新启动服务不一致")
            q = api("queue")
            require(not q["queue_running"] and not q["queue_pending"], "独立队列非空")
            available = api("object_info")
            missing = {x["class_type"] for x in g.values()} - available.keys()
            require(not missing, f"缺少已注册节点 {missing}")
            start = time.monotonic()
            record(
                logdir / (stage + ".提交.json"),
                dict(utc=time.time(), pid=proc.pid, graph=h.fingerprint(g)),
            )
            r = api("prompt", {"prompt": g, "client_id": "frame-canvas"}, timeout=100)
            require(not r.get("node_errors"), str(r.get("node_errors")))
            pid = r["prompt_id"]
            record(logdir / (stage + ".任务.json"), r)
            print(stage, pid, flush=True)
            while True:
                require(proc.poll() is None, "服务中断，请核实已记录的任务")
                require(
                    min(shutil.disk_usage(p).free for p in (folder, SHARED)) > 3600 * 1024**2,
                    "剩余磁盘空间不足",
                )
                time.sleep(3)
                try:
                    done = api("history/" + pid).get(pid)
                except (OSError, http.client.HTTPException):
                    continue
                if done:
                    record(logdir / (stage + ".历史.json"), done)
                    require(done["status"]["status_str"] == "success", "任务失败，请查看历史与服务日志")
                    return dict(prompt_id=pid, seconds=round(time.monotonic() - start, 2))
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=20)
                except sp.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def outputs(stage, graphs, m, folder):
    if stage in ("encode", "sample"):
        return [(x["prefix"], SHARED / x["to"]) for x in m["transfer"] if x["stage"] == stage]
    node, filename = ("4", "sound.flac") if stage == "audio" else ("6", "base_v001.mp4")
    return [(graphs[stage][node]["inputs"]["filename_prefix"], folder / "原片" / filename)]


def check_result(step, files, m):
    if step == "encode":
        require(h.frames_in_cache(files[0]) == [r["frame"] for r in m["references"]], "实际引导帧不一致")
    elif step == "audio":
        sp.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-xerror",
                "-i",
                str(files[0]),
                "-map",
                "0:a:0",
                "-f",
                "null",
                "-",
            ],
            check=True,
        )
    elif step == "decode":
        video_check(files[0], m.get("output_size", [864, 480]), m["keep"])


def execute(folder, graphs, m):
    extra = m.get("loras", [])
    logs = folder / "记录"
    logs.mkdir(exist_ok=True)
    out = folder / ".runtime/out"
    models = check_files(video_route(m), [x["id"] for x in extra], verify=True)
    stamp = dict(
        job=m,
        weights={p.name: [p.stat().st_size, p.stat().st_mtime_ns] for p in models},
        source={
            p.name: digest(p)
            for p in [
                Path(__file__),
                NODES / "shot_memory.py",
                NODES / "conditioning.py",
                COMFY / "comfyui_version.py",
            ]
        },
    )
    marker = logs / "版本.json"
    if marker.exists():
        require(h.load(marker) == stamp, "任务或环境版本变动，请另开版本")
    else:
        record(marker, stamp)
    for r in m["references"]:
        install_file(folder / "input" / r["input"], SHARED / "input" / r["input"], r["sha256"])
    for step in h.STAGES:
        pairs = outputs(step, graphs, m, folder)
        dest = [p for _, p in pairs]
        receipt = logs / (step + ".成功.json")
        if receipt.is_file():
            previous = h.load(receipt)
            require(previous["sha256"] == [digest(p) for p in dest], "缓存变动 " + step)
            check_result(step, dest, m)
            print("复核并沿用", step, previous["prompt_id"])
            continue
        require(not (logs / (step + ".提交.json")).exists(), "已有未核实的提交，停止重复投递 " + step)
        require(not any(os.path.lexists(p) for p in dest), "已有同名产物但缺少成功记录，请另开版本")
        require(
            min(shutil.disk_usage(p).free for p in (folder, SHARED)) > 9 * 1024**3, "可用磁盘不足 9 GiB"
        )
        masks = [prefix + "_*" + p.suffix for prefix, p in pairs]
        before = [set(out.glob(mask)) for mask in masks]
        result = submit(folder, step, graphs[step])
        for mask, old, p in zip(masks, before, dest):
            fresh = list(set(out.glob(mask)) - old)
            require(
                len(fresh) == 1 and fresh[0].is_file() and fresh[0].stat().st_size > 100,
                "未找到唯一的新增输出 " + mask,
            )
            install_file(fresh[0], p, digest(fresh[0]))
        check_result(step, dest, m)
        record(receipt, dict(**result, sha256=[digest(p) for p in dest]))
    print("单镜完成，待审", folder / "原片")
