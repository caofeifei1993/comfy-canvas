"""Deploy a private, time-bounded Frame H3 worker with the Google Colab CLI."""
import argparse
import json
import os
import secrets
import selectors
import subprocess as sp
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

from colab_link import address_for, Transport, ROUTES
from h3.suites import PROFILES

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / ".runtime"
LEASE = RUNTIME / "colab-session.json"
# Protocol 1 requires a numeric expiry even when both release timers have been removed.
MANUAL_EXPIRY = (1 << 53) - 1
CLI = [sys.executable, "-m", "colab_cli.cli"]
SOURCES = ["engine.py", "talk_video.py", "ltx_video.py", "fl2va.py", "ref2va.py", "media.py", "upscale.py", "resume.py",
           "image_api.py", "image_generation.py", "video_api.py", "video_models.py",
           "colab_link.py", "colab_worker.py", "colab_setup.py", "manage.py", "requirements.txt", "tests/check_comfy.py"]


def bundle(dest):
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as out:
        paths = [ROOT / f for f in SOURCES]
        paths += [p for p in (ROOT / "h3").rglob("*") if p.suffix in (".py", ".json")]
        for path in paths:
            if path.is_symlink() or not path.is_file():
                raise ValueError("无效的代码文件 " + path.name)
            out.write(path, path.relative_to(ROOT))


def deadline(start, units, rate):
    # Reserve time for usage reporting, shutdown and clock skew. Never extend an active lease.
    if not 0 < rate or not 1 <= units <= 100:
        raise ValueError("计费速率或预算无效")
    return int(start + min(12 * 3600, 3600 * (units - max(0.5, units * 0.05)) / (rate + 0.1)))


def release(lease):
    from colab_cli.common import state
    for _ in range(12):
        try:
            existing = state.store.get(lease["name"])
            if any(a.endpoint == lease["endpoint"] for a in state.client.list_assignments()):
                state.client.unassign(lease["endpoint"])
                time.sleep(2)
                continue
            if existing and existing.endpoint == lease["endpoint"]:
                state.store.remove(lease["name"])
            print(time.ctime(), "已确认释放", lease["name"], flush=True)
            return
        except Exception:
            time.sleep(5)
    raise SystemExit("未能确认释放，请运行 colab sessions 检查")


def watch(lease):
    if lease["expires"] == MANUAL_EXPIRY:
        return
    from colab_cli.common import state
    limit = lease["expires"]
    print("开始监督预算", lease["name"], time.ctime(limit), flush=True)
    while time.time() < limit:
        try:
            usage = state.client.get_consumption_user_info()
            if usage.assignments_count == 0:
                break
            if usage.consumption_rate_hourly > 0:
                limit = min(limit, deadline(lease["start"], lease["units"], usage.consumption_rate_hourly))
            spent = lease["balance"] - usage.paid_compute_units_balance
            if spent >= lease["units"] - max(0.4, usage.consumption_rate_hourly / 50):
                break
        except Exception:
            pass
        time.sleep(max(0, min(30, limit - time.time())))
    release(lease)


def start(units, high_mem=False, gpu="A100"):
    from colab_cli.common import state
    before = state.client.get_consumption_user_info()
    if before.paid_compute_units_balance <= 0 or (units is not None and not 1 <= units <= min(100, before.paid_compute_units_balance)):
        raise SystemExit("请检查预算和账号余额")
    if before.assignments_count or state.client.list_assignments():
        raise SystemExit("请先检查正在计费的 Colab 实例，本次不会再分配")
    name = "frame-" + secrets.token_hex(5)
    t0 = time.time()
    sp.run([*CLI, "new", "-s", name, "--gpu", gpu, *(["--high-mem"] if high_mem else [])], check=True)
    session = state.store.get(name)
    return arm(session, units, before.paid_compute_units_balance, t0)


def attach(units, gpu, elapsed=0, expected=None):
    """Reuse a single, explicitly selected Colab assignment without allocating a second VM."""
    from colab_cli.common import state
    from colab_cli.state import SessionState
    assignments = state.client.list_assignments()
    if len(assignments) != 1 or assignments[0].accelerator.name != gpu:
        raise SystemExit("请检查当前账号的运行时，需有且仅有一台所选 GPU")
    a = assignments[0]
    if expected is not None and address_for(a.endpoint) != expected:
        raise SystemExit("运行时已变化，请在画布中重新检测")
    if LEASE.exists() and json.loads(LEASE.read_text())["endpoint"] == a.endpoint:
        raise SystemExit("已登记此实例，请使用 status 或 setup，不会重置预算")
    info = state.client.get_consumption_user_info()
    if (units is not None and not 1 <= units <= min(100, info.paid_compute_units_balance)) or elapsed < 0:
        raise SystemExit("请检查预算、已用时间和账号余额")
    r = a.runtime_proxy_info
    session = SessionState(name="frame-" + secrets.token_hex(5), token=r.token, url=r.url,
                           endpoint=a.endpoint, token_expires_at=r.expires_at(), variant="GPU", accelerator=gpu)
    state.store.add(session)
    return arm(session, units, info.paid_compute_units_balance, time.time() - elapsed, attached=True)


def arm(session, units, balance, t0, attached=False):
    from colab_cli.common import state
    name = session.name
    lease = dict(name=name, endpoint=session.endpoint, address=address_for(session.endpoint),
                 units=units, balance=balance, start=t0)
    RUNTIME.mkdir(exist_ok=True)
    if units is None:
        lease.update(expires=MANUAL_EXPIRY)
        LEASE.write_text(json.dumps(lease))
        return lease
    try:
        for _ in range(10):
            usage = state.client.get_consumption_user_info()
            if usage.consumption_rate_hourly > 0:
                break
            time.sleep(2)
        rate = usage.consumption_rate_hourly
        lease.update(rate=rate, expires=deadline(t0, units, rate))
        RUNTIME.mkdir(exist_ok=True)
        LEASE.write_text(json.dumps(lease))
        print("会话", name, "每小时", rate, "自动释放", time.ctime(lease["expires"]), flush=True)
        cmd = [sys.executable, "-Bu", str(Path(__file__).resolve()), "watch", "--session", name]
        log = RUNTIME / (name + ".log")
        with log.open("ab") as f:
            guard = sp.Popen(cmd, stdin=sp.DEVNULL, stdout=f, stderr=sp.STDOUT, start_new_session=True)
        time.sleep(1)
        if guard.poll() is not None:
            raise RuntimeError("本机计时器启动失败")
        # The second timer lives on the VM. It survives a laptop sleeping or losing its network.
        timer = """import time, sys
from google.colab import runtime
while time.time() < float(sys.argv[1]):
    time.sleep(min(10, max(0, float(sys.argv[1])-time.time())))
for _ in range(20):
    try:
        runtime.unassign()
        break
    except Exception:
        time.sleep(3)
"""
        code = f"""import subprocess as sp, sys, time, os, pathlib, shutil
assert os.environ.get("TBE_RUNTIME_ADDR"), "No Colab runtime management service"
assert abs(time.time() - {time.time()}) < 100, "Clock skew"
_frame_guard = sp.Popen([sys.executable,'-c',{timer!r},str({lease['expires']})], stdin=sp.DEVNULL, stdout=open('/content/frame_guard.log','a'), stderr=sp.STDOUT, start_new_session=True)
time.sleep(2)
assert _frame_guard.poll() is None
print('VM guard', _frame_guard.pid, 'free GiB',shutil.disk_usage('/content').free//2**30)
print(sp.check_output(['nvidia-smi','--query-gpu=name,memory.total','--format=csv,noheader'],text=True))
print(sys.version, os.getcwd())"""
        sp.run([*CLI, "exec", "-s", name, "--timeout", "100"], input=code, text=True, timeout=140, check=True)
    except BaseException:
        if not attached:
            release(lease)
        raise
    return lease


def mount_drive(lease, consent=None):
    """Run the official CLI. Never persist or relay its raw stdout to the canvas."""
    from colab_cli.common import state
    session = state.store.get(lease["name"])
    if not session or session.endpoint != lease["endpoint"] or time.time() >= lease["expires"]:
        raise ValueError("运行时已变化，请先核对实例")
    command = [*CLI, "drivemount", "-s", lease["name"], "/content/drive"]
    if consent is None:
        return sp.run(command).returncode == 0
    with sp.Popen(command, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT, start_new_session=True,
                  env=dict(os.environ, PYTHONUNBUFFERED="1", NO_COLOR="1")) as proc:
        try:
            return drive_dialog(proc, consent, min(time.time()+300, lease["expires"]))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def drive_dialog(proc, consent, deadline):
    buffer = ""
    accepted = True
    with selectors.DefaultSelector() as events:
        events.register(proc.stdout, selectors.EVENT_READ)
        while time.time() < deadline:
            if not events.select(timeout=1):
                continue
            chunk = os.read(proc.stdout.fileno(), 8192)
            if not chunk:
                return proc.wait(timeout=5) == 0 and accepted
            buffer = (buffer + chunk.decode(errors="replace"))[-32768:]
            # The CLI writes this prompt without a newline and expects a single Enter.
            if "Press Enter after you have granted access" not in buffer:
                continue
            link = ""
            for line in buffer.splitlines():
                value = line.strip()
                if value.startswith("https://") and urlsplit(value).netloc in (
                        "accounts.google.com", "colab.research.google.com", "colab.google"):
                    link = value
            accepted = consent(link, min(180, max(0, deadline-time.time()-30)))
            buffer = ""
            proc.stdin.write(b"\n")
            proc.stdin.flush()
    return False


def deploy(lease, groups, drive=False, profile="legacy"):
    from colab_cli.common import state
    name = lease["name"]
    s = state.store.get(name)
    if not s or s.endpoint != lease["endpoint"] or time.time() >= lease["expires"]:
        raise SystemExit("该会话已结束")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "frame_src.zip"
        bundle(path)
        sp.run([*CLI, "upload", "-s", name, str(path), "frame_src.zip"], check=True)
    args = [*groups, "--profile", profile, *(["--drive"] if drive else [])]
    code = f"""import os, sys, pathlib, zipfile, subprocess as sp
_frame_src=next(pathlib.Path(p) for p in ['/content/frame_src.zip','/frame_src.zip'] if pathlib.Path(p).exists())
_frame_dir=pathlib.Path('/content/frame-model')
with zipfile.ZipFile(_frame_src) as _frame_zip: _frame_zip.extractall(_frame_dir)
_frame_log=open('/content/frame_install.log','w')
_frame_env=os.environ.copy()
if {profile in PROFILES!r} and not _frame_env.get("HF_TOKEN"):
    try:
        from google.colab import userdata
        _frame_env["HF_TOKEN"]=userdata.get("HF_TOKEN")
    except Exception:
        pass
_frame_install=sp.Popen([sys.executable,'-Bu','colab_setup.py',{lease['address']!r},str({lease['expires']}),str(_frame_src.parent),*{args!r}], cwd=_frame_dir,stdin=sp.DEVNULL,stdout=_frame_log,stderr=sp.STDOUT,start_new_session=True,env=_frame_env)
del _frame_env
print('安装进程',_frame_install.pid, '工作目录',_frame_src.parent)"""
    sp.run([*CLI, "exec", "-s", name, "--timeout", "90"], input=code, text=True, timeout=120, check=True)
    print("启动成功后连接", lease["address"], flush=True)


def wait_ready(lease, progress=None, timeout=None):
    link = Transport(lease["address"])
    started = time.monotonic()
    previous = None
    next_health = 0
    while time.time() < lease["expires"]:
        if timeout and time.monotonic() - started >= timeout:
            raise RuntimeError("等待模型服务超时")
        if time.monotonic() >= next_health:
            try:
                info = link.check()
                print("已就绪", info["gpu"], " · ".join(info["groups"]), flush=True)
                print("请复制到画布的「环境与模型」\n" + info["address"], flush=True)
                return info
            except ValueError:
                next_health = time.monotonic() + 15
        status = link.read("install.json")
        if status and status != previous:
            previous = status
            title = status["step"]
            if status.get("total"):
                title += f" · {100*status['received']/status['total']:.1f}% · {status['speed']/2**20:.1f} MiB/s"
                if status.get("eta") is not None:
                    title += f" · 传输约剩 {status['eta']} 秒"
                if status.get("verified") == status.get("files"):
                    next_health = 0
            print(title, flush=True)
            if progress:
                progress(status["step"], status)
        if status and status.get("failed"):
            raise RuntimeError("安装失败，请查看 Colab 的 /content/frame_install.log")
        time.sleep(2)
    raise RuntimeError("运行时间已结束")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "attach", "setup", "stop", "watch", "status"))
    parser.add_argument("--elapsed", type=int, default=0, help="已使用的秒数，仅用于 attach")
    parser.add_argument("--units", type=float)
    parser.add_argument("--gpu", choices=("A100", "G4", "L4"), default="A100")
    parser.add_argument("--high-mem", action="store_true", help="申请大内存 A100")
    parser.add_argument("--session")
    parser.add_argument("--drive", action="store_true", help="通过官方 CLI 授权并挂载 Google Drive 缓存")
    parser.add_argument("--groups", nargs="+", default=["turbo8"],
                        choices=[*ROUTES, "effects", "lazy", *PROFILES])
    args = parser.parse_args()
    profile = next((p for p in PROFILES if p in args.groups), "legacy")
    if "lazy" in args.groups or profile in PROFILES:
        if len(args.groups) != 1:
            parser.error("按需加载不能与预载模型组同时使用")
        args.groups = []
    if args.action in ("start", "attach"):
        if args.units is None:
            parser.error("请用 --units 指定本次预算")
        active = (attach(args.units, args.gpu, args.elapsed) if args.action == "attach"
                  else start(args.units, args.high_mem, args.gpu))
        try:
            deploy(active, args.groups, args.drive and mount_drive(active), profile)
            wait_ready(active)
        except BaseException:
            if args.action == "start":
                release(active)
            raise
    else:
        active = json.loads(LEASE.read_text())
        if args.action == "watch" and args.session == active["name"]:
            watch(active)
        elif args.action == "setup":
            deploy(active, args.groups, args.drive and mount_drive(active), profile)
        elif args.action == "stop":
            release(active)
        elif args.action == "status":
            print(active["address"], "手动释放" if active["expires"] == MANUAL_EXPIRY else time.ctime(active["expires"]))
            sp.run([*CLI, "usage"], check=True)
