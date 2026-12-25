"""Canvas controls for paid Colab runtimes. Never accept an endpoint, path or shell command."""
import json
import secrets
import threading
import time
import subprocess

import colab_deploy as deploy
from colab_link import Transport, address_for, directory
from h3.validation import require
from h3.suites import PROFILES
from h3.cloud_models import size_for

GPUS = ("L4", "G4", "A100")
GROUPS = ["pika6", "turbo8", "turbo4", "ref2va"]
PLANS = {**{g: [g] for g in GROUPS}, "all": GROUPS, "studio": [*GROUPS, "effects"]}
PLANS["lazy"] = []
PLANS.update({profile: [] for profile in PROFILES})
for route in ("sulphur3-turbo8", "sulphur3-bf16-turbo8", "sulphur3-ref2va"):
    PLANS[route] = [route]
PLAN_BYTES = {k: size_for(groups) for k, groups in PLANS.items()}


def lease():
    try:
        data = json.loads(deploy.LEASE.read_text())
        if not data.get("released") and data["address"] == address_for(data["endpoint"]):
            return data
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def panel(scheduler):
    saved = lease() or {}
    with scheduler.lock:
        prompt = scheduler.drive_prompt
        return dict(managed=saved.get("address"), last=scheduler.last_address or saved.get("address"),
                    operation=scheduler.gpu_operation, busy=scheduler.busy(), gpus=GPUS, plans=PLAN_BYTES,
                    authorization=prompt["public"] if prompt else None)


def set_hf_access(scheduler, data):
    from h3 import hf_access
    from colab_cli.common import state
    require(isinstance(data, dict) and set(data) == {"address", "token"} and
            (data["token"] == "" or hf_access.valid(data["token"])), "请输入有效的 Hugging Face 只读令牌")
    with scheduler.lock:
        remote = scheduler.remote
        require(remote and "hfConfigured" in remote and remote["address"] == data["address"],
                "连接已变化，请重新打开面板")
        saved = managed(remote["address"])
    try:
        session = state.get_session(saved["name"])
        require(session.endpoint == saved["endpoint"], "运行时已变化")
        hf_access.update(session, directory(remote["address"]), data["token"])
    except (Exception, SystemExit):
        raise ValueError("未能更新授权，请检查 Colab 连接和运行时") from None
    with scheduler.lock:
        require(remote is scheduler.remote, "连接已变化，请刷新")
        remote["hfConfigured"] = bool(data["token"])
    return {"configured": bool(data["token"])}


def drive_answer(scheduler, data):
    with scheduler.lock:
        prompt = scheduler.drive_prompt
        require(prompt and isinstance(data, dict) and set(data) == {"id", "approved"}
                and data["id"] == prompt["public"]["id"] and type(data["approved"]) is bool
                and not prompt["event"].is_set(), "授权步骤已结束，请刷新")
        prompt["approved"] = data["approved"]
        prompt["event"].set()
        return {"ok": True}


def live(scheduler):
    with scheduler.lock:
        remote = scheduler.remote
        require(remote and remote.get("lazy"), "此实例不支持实时模型进度")
    info = Transport(remote["address"]).check()
    with scheduler.lock:
        require(remote is scheduler.remote, "连接已变化")
        # Share this model inventory with the main canvas, not just the settings drawer.
        remote.update({k: info[k] for k in ("cache", "groups", "extra") if k in info})
        return dict(cache=info.get("cache"), progress=info.get("progress"), groups=info["groups"])


def account():
    try:
        from colab_cli.common import state
        info = state.client.get_consumption_user_info()
        assignments = state.client.list_assignments()
        return dict(balance=round(info.paid_compute_units_balance, 2),
                    hourly=round(info.consumption_rate_hourly, 2),
                    instances=[dict(gpu=a.accelerator.name, address=address_for(a.endpoint))
                               for a in assignments])
    except (Exception, SystemExit):
        raise ValueError("无法读取 Colab 账号。请在画布服务器执行 .venv/bin/colab usage 登录并检查网络。") from None


def validate(data):
    require(isinstance(data, dict), "无效的 GPU 操作")
    action = data.get("action")
    require(action in ("create", "attach", "release"), "不支持的 GPU 操作")
    expected = {"action", "confirm", "address"}
    if action != "release":
        expected.update(("gpu", "units"))
        if "plan" in data or "drive" in data:
            expected.update(("plan", "drive"))
            require(isinstance(data.get("plan"), str) and data["plan"] in PLANS
                    and type(data.get("drive")) is bool, "请选择模型方案和 Drive 缓存选项")
        require(data.get("gpu") in GPUS, "请选择支持的 GPU")
        units = data.get("units")
        require(units is None or (type(units) in (int, float) and 1 <= units <= 100), "预算需为 1 至 100 个计算单元")
    require(set(data) == expected and data["confirm"] is True, "请先确认本次操作")
    if action == "create":
        require(data["address"] == "", "不能对已有实例申请新 GPU")
    else:
        directory(data["address"])
    return action


def managed(address):
    saved = lease()
    require(saved and saved["address"] == address, "仅可释放本项目登记的实例，请刷新后核对地址")
    return saved


def begin(scheduler, data):
    action = validate(data)
    with scheduler.lock:
        scheduler.check_gpu_idle()
        require(not scheduler.closing and not scheduler.busy() and scheduler.transfers.status["state"] != "running",
                "请等生成队列和下载完成后再操作 GPU")
        if action == "release":
            managed(data["address"])
            require(not scheduler.remote or scheduler.remote["address"] == data["address"], "当前连接已变化")
        else:
            require(not scheduler.remote, "请先断开当前连接")
        operation = dict(action=action, running=True, message="正在核对运行环境…")
        scheduler.gpu_operation = operation
        threading.Thread(target=run, args=(scheduler, data), name="Colab", daemon=True).start()
        return operation


def run(scheduler, data):
    action, address = data["action"], data["address"]
    notice = ""

    def report(message, progress=None):
        with scheduler.lock:
            scheduler.gpu_operation = dict(action=action, running=True, message=message,
                                           progress=progress, notice=notice)

    def consent(link, seconds):
        prompt = dict(public=dict(id=secrets.token_hex(16), link=link, until=int(time.time()+seconds)),
                      approved=False, event=threading.Event())
        with scheduler.lock:
            scheduler.drive_prompt = prompt
            report("请在 Google 页面授权云端运行时访问 Drive")
        try:
            return prompt["event"].wait(seconds) and prompt["approved"]
        finally:
            with scheduler.lock:
                scheduler.drive_prompt = None
                report("正在确认 Google Drive 挂载状态…")

    try:
        if action == "release":
            report("正在释放 GPU 并核对会话…")
            deploy.release(managed(address))
            current = lease()
            if current and current["address"] == address:
                deploy.LEASE.write_text(json.dumps(dict(current, released=True)))
            config = None
            message = "已确认释放 GPU"
        else:
            if action == "create":
                report("正在申请 " + data["gpu"] + "，请勿重复申请…")
                saved = deploy.start(data["units"], gpu=data["gpu"])
            else:
                report("正在检查已有实例…")
                link = Transport(address)
                # A running worker must be connected directly, never reinstalled.
                if link.read("health.json"):
                    raise ValueError("请使用连接按钮接入已有服务")
                if link.read("install.json"):
                    raise ValueError("已有部署记录，请检查安装日志")
                saved = deploy.attach(data["units"], data["gpu"], expected=address)
            drive = False
            if data.get("drive"):
                report("正在挂载 Google Drive，请留意浏览器授权页…")
                try:
                    drive = deploy.mount_drive(saved, consent)
                except (OSError, subprocess.SubprocessError):
                    drive = False
                if not drive:
                    notice = "本次未启用 Drive 缓存，模型仅保留在当前运行时。"
            report("正在安装 ComfyUI 和模型服务…")
            groups = PLANS[data.get("plan", "all")]
            if data.get("plan") in PROFILES:
                deploy.deploy(saved, groups, drive=drive, profile=data["plan"])
            elif drive:
                deploy.deploy(saved, groups, drive=True)
            else:
                deploy.deploy(saved, groups)
            config = deploy.wait_ready(saved, report, timeout=3600)
            message = "已连接 Colab · " + config["gpu"]
            if config.get("profile") in PROFILES:
                if not config.get("tier"):
                    notice += " 显存不足 40 GB 档，已保留原有轻量模型。"
                elif config["profile"] == "a100-80" and config["tier"] == 40:
                    notice += " 实际显存低于 80 GB 档，已使用 40 GB 方案。"
        with scheduler.lock:
            scheduler.remote = config
            scheduler.last_address = config["address"] if config else ""
            scheduler.gpu_operation = dict(action=action, running=False, message=message, notice=notice)
    except (Exception, SystemExit) as exc:
        # CLI exceptions may include credentials. Only return locally composed messages.
        message = "操作未完成，请刷新账号并检查实例。运行中的 GPU 可能仍在计费。"
        if action == "release":
            message = "未能确认释放。请在 Colab 的「管理会话」中核对实例。"
        elif action == "create" and isinstance(exc, subprocess.CalledProcessError) and "new" in exc.cmd:
            message = "未能申请 GPU。请刷新账号确认分配情况，或稍后尝试其他型号。"
        elif type(exc) in (SystemExit, ValueError) and str(exc).startswith(
                ("请使用连接按钮", "已有部署记录", "请先检查正在计费", "请检查预算", "请检查当前账号", "运行时已变化", "已登记此实例")):
            message = str(exc)
        with scheduler.lock:
            scheduler.gpu_operation = dict(action=action, running=False, failed=True, message=message)
