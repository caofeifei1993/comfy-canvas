"""Copy pinned weights already on a live L4 to Drive without restarting the H3 service."""
import argparse
import inspect
import json
import subprocess as sp
import sys
import time
from pathlib import Path

from colab_deploy import CLI, LEASE, mount_drive
from colab_link import Transport, address_for, directory
from h3 import catalog, cloud_models

STATUS = 'drive-copy-v1.json'


def cache_weights():
    """All selectable video weights, excluding image and upscaling models."""
    return cloud_models.files_for([*catalog.VIDEO_ROUTES, "effects"])


def copy_in_vm(files, status_path, sources=None):
    import json,os,time,shutil,subprocess,hashlib,fcntl,uuid
    from pathlib import Path
    os.umask(0o077)
    os.nice(15)
    if shutil.which('ionice'):
        subprocess.run(['ionice','-c','3','-p',str(os.getpid())],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    mount=Path('/content/drive')
    models=Path('/content/frame-weights/models')
    matched=Path('/content/Frame-H3-4b53a3519143/models')
    def source_path(name):
        direct=models/name
        return direct if direct.is_file() else matched/name
    runtime=Path('/content')
    state=Path(status_path)
    lock=state.with_suffix('.lock').open("a")
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    started=time.time()
    result=dict(total=sum(s for s,h in files.values()),done=0,skipped=0,bytes=0,current=0,started=started,pid=os.getpid(),index=0)
    def report(step,**kw):
        result.update(step=step,updated=time.time(),**kw)
        p=state.with_suffix('.tmp')
        p.write_text(json.dumps(result))
        p.replace(state)
    def busy():
        for p in runtime.glob('frame-*/data/jobs/*/job.json'):
            try:
                if json.loads(p.read_text()).get("state") in ("queued","running","stopping"):return True
            except (OSError,ValueError):return True
        return False
    def wait_idle():
        while busy():
            report("waiting_for_video")
            time.sleep(10)
    def resume_weight(name, target, size, expected):
        """Complete one pinned file in Drive without requiring a GPU inference job."""
        from http.client import HTTPException
        from urllib.parse import urlsplit
        from urllib.request import Request, urlopen
        tmp = target.with_name("." + expected + ".canvas-s3-cache.part")
        if tmp.is_symlink() or (tmp.exists() and (not tmp.is_file() or tmp.stat().st_nlink != 1)):
            raise ValueError("bad_target")
        digest = hashlib.sha256()
        md5 = hashlib.md5()
        offset = 0
        last = 0

        def consume(stream, dest=None):
            nonlocal offset, last
            while offset < size:
                if time.monotonic() - last > 4:
                    wait_idle()
                    if not os.path.ismount(mount) or folder.is_symlink():
                        raise ValueError("missing_mount")
                    report("copying" if dest else "checking", current=offset)
                    last = time.monotonic()
                block = stream.read(min(8 * 1024**2, size - offset))
                if not block:
                    break
                if dest and dest.write(block) != len(block):
                    raise ValueError("short_write")
                digest.update(block)
                md5.update(block)
                offset += len(block)

        existing = target if target.exists() else tmp
        if existing.exists():
            if not existing.is_file() or existing.stat().st_size > size:
                raise ValueError("conflict")
            with existing.open("rb") as src:
                consume(src)
            if existing.stat().st_size != offset or (existing == target and offset != size):
                raise ValueError("conflict")
        for attempt in range(6):
            if offset == size:
                break
            wait_idle()
            if shutil.disk_usage(folder).free < size - offset + 10 * 2**30:
                raise ValueError("quota")
            if target.exists() or tmp.is_symlink() or (tmp.exists() and tmp.stat().st_size != offset):
                raise ValueError("conflict")
            try:
                source = source_path(name)
                if not source.is_symlink() and source.is_file() and source.stat().st_size == size:
                    stream = source.open("rb")
                    stream.seek(offset)
                else:
                    headers = {"Accept-Encoding": "identity"}
                    if offset:
                        headers["Range"] = f"bytes={offset}-"
                    stream = urlopen(Request(sources[name], headers=headers), timeout=60)
                    if (urlsplit(stream.geturl()).scheme != "https" or stream.status not in (200,206)
                            or (offset and stream.status != 206)
                            or (stream.status == 206 and stream.headers.get("Content-Range") !=
                                f"bytes {offset}-{size-1}/{size}")):
                        stream.close()
                        raise ValueError("range")
                with stream, tmp.open("ab") as dest:
                    consume(stream, dest)
                    dest.flush()
                    os.fsync(dest.fileno())
                if offset != size:
                    raise ConnectionError("short")
            except (HTTPException, OSError):
                if attempt == 5:
                    raise
                time.sleep(2**attempt)
        if offset != size or digest.hexdigest() != expected:
            raise ValueError("digest")
        if existing != target:
            if target.exists() or target.is_symlink() or tmp.is_symlink() or tmp.stat().st_size != size:
                raise ValueError("conflict")
            tmp.rename(target)
        return md5.hexdigest()
    def transfer(src,dest,expected,sz):
        sha=hashlib.sha256()
        last=0
        count=0
        with src.open('rb') as source:
            while True:
                if time.monotonic()-last>2:
                    wait_idle()
                    report("copying" if dest else "checking",current=count)
                    last=time.monotonic()
                block=source.read(8*1024**2)
                if not block:break
                count+=len(block)
                sha.update(block)
                if dest is not None:dest.write(block)
        if count!=sz or sha.hexdigest()!=expected:
            raise ValueError("digest")
    try:
        report('prepare')
        if not os.path.ismount(mount):raise ValueError('no_mount')
        home=next(p for p in (mount/'MyDrive',mount/'My Drive') if p.is_dir() and not p.is_symlink())
        folder=home/'Frame-H3'/'models-v1'
        for d in (folder.parent,folder):
            if d.is_symlink():raise ValueError('bad_folder')
            d.mkdir(exist_ok=True)
        needed=0
        for name,(size,sha) in files.items():
            src=source_path(name)
            if not sources and (src.is_symlink() or not src.is_file() or src.stat().st_size!=size):
                raise ValueError('source')
            target=folder/(sha+'.bin')
            if target.is_symlink():raise ValueError('bad_target')
            if not target.exists():needed+=size
        if not sources and shutil.disk_usage(folder).free < needed:raise ValueError('quota')
        pending = {}
        for i,(name,(size,sha)) in enumerate(files.items(),1):
            src=source_path(name)
            target=folder/(sha+'.bin')
            report('next',index=i,size=size,current=0)
            wait_idle()
            if not os.path.ismount(mount) or folder.is_symlink() or target.is_symlink():raise ValueError('missing_mount')
            if sources:
                pending[target] = resume_weight(name, target, size, sha)
            elif target.exists():
                transfer(target,None,sha,size)
                result['skipped']+=1
            else:
                tmp=folder/('.'+sha+'.'+uuid.uuid4().hex+'.part')
                try:
                    with tmp.open('xb') as dest:
                        transfer(src,dest,sha,size)
                        report('syncing',current=size)
                        dest.flush()
                        os.fsync(dest.fileno())
                    if tmp.stat().st_size!=size:raise ValueError('size')
                    if target.exists():raise ValueError('target_changed')
                    os.rename(tmp,target)
                    if target.stat().st_size!=size:raise ValueError('published_size')
                finally:
                    tmp.unlink(missing_ok=True)
            report('saved',done=i,bytes=result['bytes']+size,current=0)
        if not all((folder/(sha+'.bin')).stat().st_size==size for size,sha in files.values()):raise ValueError('check')
        deadline = time.monotonic() + 1800
        while pending:
            for target, checksum in list(pending.items()):
                try:
                    if (os.getxattr(target, "user.drive.uncommitted") != b"0"
                            or not os.getxattr(target, "user.drive.id")):
                        continue
                    if os.getxattr(target, "user.drive.md5").decode().lower() != checksum:
                        raise ValueError("digest")
                    del pending[target]
                except OSError:
                    pass
            if pending:
                report("syncing", pending=len(pending))
                if time.monotonic() > deadline:
                    raise ValueError("sync")
                time.sleep(12)
        report("complete")
    except BaseException as exc:
        report("failed",error=type(exc).__name__,errno=getattr(exc,'errno',None),why=str(exc) if isinstance(exc,ValueError) else "")


def inspect_in_vm(files, box, program, sources=None):
    import os
    import json
    import sys
    import time
    import shutil
    import subprocess as sp
    from pathlib import Path
    active = Path("/content/frame-weights/models")
    staged = Path("/content/Frame-H3-4b53a3519143/models")
    target = Path("/content/drive")
    status = next((parent / box for parent in (Path("/content"), Path("/"))
                   if (parent / box / "health.json").is_file()), None)
    if not status or time.time() - (status/"health.json").stat().st_mtime > 90:
        raise RuntimeError("service")
    present = {}
    for name, (size, sha) in files.items():
        file = active / name
        if not file.is_file():
            file = staged / name
        if file.is_file() and not file.is_symlink() and file.stat().st_size == size:
            present[name] = [size,sha]
    mounted = os.path.ismount(target)
    home = next((p for p in (target/"MyDrive", target/"My Drive") if mounted and p.is_dir()
                 and not p.is_symlink()), None)
    other = any("drivefs" in line.lower() or "fuse.drive" in line.lower()
                for line in Path("/proc/mounts").read_text().splitlines())
    data = dict(mounted=bool(home), count=len(present), size=sum(r[0] for r in present.values()),
                other=other or mounted or target.is_symlink() or (target.exists() and any(target.iterdir())))
    if home:
        cache = home / "Frame-H3" / "models-v1"
        data["free"] = shutil.disk_usage(home).free
        data["need"] = sum(n for n,h in present.values() if not (cache / (h+".bin")).is_file())
    if sources:
        present = files
    if program and home and present and (sources or data["free"] >= data["need"]):
        state = status / "drive-copy-v1.json"
        data["launched"] = True
        if state.exists():
            old = json.loads(state.read_text())
            if old["step"] not in ("complete","failed") and Path("/proc",str(old["pid"])).exists():
                data["busy"] = True
                return data
        code = program + "\ncopy_in_vm(*" + repr((present, str(state), sources)) + ")"
        compile(code, "cache", "exec")
        with (status / "drive-export.log").open("w") as log:
            proc = sp.Popen([sys.executable,"-Bu","-c",code], stdin=sp.DEVNULL, stdout=log,
                            stderr=sp.STDOUT, start_new_session=True)
        data["pid"] = proc.pid
    return data


def remote(s, launch=False, *, sulphur=False):
    from colab_cli.common import state
    existing = state.store.get(s["name"])
    if not existing or existing.endpoint != s["endpoint"] or not any(
            a.accelerator.name == "L4" and address_for(a.endpoint) == s["address"]
            for a in state.client.list_assignments()):
        raise ValueError("没有匹配的 L4，不申请新实例")
    names = cache_weights()
    sources = None
    if sulphur:
        from urllib.parse import quote
        names = [n for n in names if catalog.FILES[n].get("repo") == "SulphurAI/Sulphur-3"]
        sources = {n: "https://huggingface.co/SulphurAI/Sulphur-3/resolve/" + catalog.S3_REVISION +
                   "/" + quote(catalog.FILES[n]["source"]) for n in names}
    files = {n:[catalog.FILES[n]["size"],catalog.FILES[n]["sha256"]] for n in names}
    script = inspect.getsource(copy_in_vm) if launch else ""
    args = repr((files,directory(s["address"]),script,sources))
    code = (inspect.getsource(inspect_in_vm) +
            "\nprint('FRAME_DRIVE_REPORT', __import__('json').dumps(inspect_in_vm(*"+args+")))\n"
            "del inspect_in_vm")
    try:
        result = sp.run([*CLI,"exec","-s",s["name"],"--timeout","115"], input=code,
                        capture_output=True,text=True,timeout=160)
    except sp.TimeoutExpired:
        if launch:
            raise ValueError("启动请求超时，请用 --watch 检查云端是否已开始复制") from None
        raise ValueError("读取 L4 状态超时，请稍后重试") from None
    for line in result.stdout.splitlines():
        if line.startswith("FRAME_DRIVE_REPORT "):
            return json.loads(line.split(" ",1)[1])
    raise ValueError("未能确认当前 L4 的文件状态，未操作 GPU")


def watch(link, expected=None):
    failures = 0
    while True:
        try:
            data = link.read(STATUS)
            if not data or (expected and data.get("pid") != expected):
                raise ValueError
            failures = 0
        except (OSError,ValueError):
            failures += 1
            if failures >= 6:
                raise ValueError("暂时无法读取进度，请重新打开本工具查看")
            time.sleep(5)
            continue
        phase = data["step"]
        if phase == "failed":
            why = {"quota":"Drive 挂载点可用空间不足，请检查运行时磁盘和云盘配额", "digest":"文件校验不通过", "source":"源文件不完整"}
            why.update(sync="已写入挂载目录，暂时无法确认云盘同步，请稍后核对",
                       conflict="云盘已有文件或断点发生变化，已保留原文件",
                       range="发布源不支持本次断点续传，已保留断点")
            raise ValueError(why.get(data.get("why"), "缓存写入未完成，请检查 Drive 挂载和空间"))
        if phase == "complete":
            print(f"已核对 {data['done']} 个模型，合计 {data['total']/2**30:.2f} GiB。请在 Drive 中核对同步状态。")
            return
        label = {"waiting_for_video":"视频任务运行中，暂停复制", "syncing":"正在同步",
                 "checking":"核验已有文件"}.get(phase,"正在复制")
        print(f"{label} · 已核对 {data['done']} 个 · {(data['bytes']+data['current'])/2**30:.2f} / {data['total']/2**30:.2f} GiB")
        time.sleep(12)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check",action="store_true")
    parser.add_argument("--watch",action="store_true")
    parser.add_argument("--sulphur",action="store_true", help="从已挂载的 Drive 断点和发布源补齐三个 Sulphur-3 权重")
    args = parser.parse_args()
    s=json.loads(LEASE.read_text())
    link=Transport(s["address"])
    if link.check()["gpu"].replace("NVIDIA ","")!="L4":
        raise ValueError("当前服务设备不是 L4")
    if args.watch:
        return watch(link)
    if args.sulphur and not args.check:
        print("将核对并补齐三个 Sulphur-3 权重，合计 85.57 GiB。已有文件只读核验。")
        info = remote(s, launch=True, sulphur=True)
        if not info.get("launched"):
            raise ValueError("请在该 L4 上先挂载 Google Drive，再继续缓存")
        if info.get("busy"):
            raise ValueError("已有缓存任务，未创建新任务。请用 --watch 查看进度，完成后再补齐。")
        print("已启动云端缓存。请保留现有 L4，运行时仍按当前方式计费。")
        return watch(link, info.get("pid"))
    before=remote(s)
    print(f"当前 L4 · 找到 {before['count']} 个模型 · {before['size']/2**30:.2f} GiB")
    print("Google Drive 已挂载" if before["mounted"] else "Google Drive 尚未挂载")
    if args.check or not before["count"]:
        return
    print("仅复制到 我的云端硬盘 / Frame-H3 / models-v1。原模型与 GPU 保持运行。")
    if not before["mounted"]:
        if before["other"]:
            raise ValueError("检测到其他挂载或非空目录，保持原样")
        print("将在 Google 页面授权此运行时访问 Drive。完成后请回到终端按回车。")
        if not mount_drive(s):
            raise ValueError("Drive 挂载未完成，请重新授权")
    check=remote(s)
    if not check["mounted"]:
        raise ValueError("Google Drive 尚未挂载，未写入缓存")
    if check["free"]<check["need"]:
        raise ValueError(f"Drive 挂载点可用 {check['free']/2**30:.2f} GiB，需要约 {check['need']/2**30:.2f} GiB。请检查运行时磁盘和云盘配额。")
    info=remote(s,launch=True)
    if not info.get("launched"):
        raise ValueError("未能开始缓存，请检查挂载和剩余空间")
    print("云端后台复制已启动。请在完成前保留此 L4，GPU 仍按当前计费方式运行。")
    watch(link,info.get("pid"))


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    except Exception:
        raise SystemExit("连接或读取失败，请检查现有 L4 的状态。此操作不会分配或释放 GPU。") from None
