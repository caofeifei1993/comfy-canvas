#!/usr/bin/env python3
"""Offline diagnostics, dependency installation and explicit model management."""

import argparse
import subprocess
import sys
import threading
import time

from h3 import catalog, diagnostics, downloads
from h3.install import install


def size(value):
    return f"{value / 2**30:.2f} GiB" if value >= 2**30 else f"{value / 2**20:.1f} MiB"


def list_groups(groups):
    for i, item in enumerate(groups, 1):
        missing = item["missing"]
        state = f"缺 {len(missing)} 个文件，{size(item['bytes'])}" if missing else "大小匹配"
        print(f"{i}. {item['label']} ({item['id']})  {state}")


def doctor():
    info = diagnostics.inspect()
    print(
        f"Frame  ·  {info['platform']}  ·  Python {info['python']}  ·  内存 {info['memory'] or '未知'} GiB"
    )
    print("Python", sys.executable, "\nComfyUI", info["comfy"], "\n模型", info["models"])
    print(f"磁盘可用 {info['free']} GiB  ·  ComfyUI 按需使用 127.0.0.1:8197")
    for problem in info["issues"]:
        print("! ", problem)
    if info["upscaleMissing"]:
        print("! 超分还需", "、".join(info["upscaleMissing"]))
    if info["issues"] or info["upscaleMissing"]:
        print("缺少依赖时请双击「安装环境.command」，安装后重启画布。")
    else:
        print("依赖和端口初检通过。未启动推理服务。")
    list_groups(info["groups"])
    ready = any(not g["missing"] for g in info["groups"] if g["id"] in ("ref2va", *catalog.METHODS))
    if not ready:
        print("尚无完整视频模型组。请双击「下载模型.command」或在画布顶部选择下载。")
    return 0 if ready and not info["issues"] else 1


def models(group, plan):
    if not group:
        groups = [downloads.summary(g) for g in catalog.GROUPS]
        list_groups(groups)
        if plan:
            return
        choice = input("请输入模型组序号，回车取消  ").strip()
        if not choice:
            return
        if not choice.isdigit() or not 1 <= int(choice) <= len(groups):
            raise ValueError("序号无效")
        group = groups[int(choice) - 1]["id"]
        print("模型位置", catalog.MODELS)
        if input("确认下载此组并校验已有文件？输入 y 继续  ").strip().lower() != "y":
            return
    item = downloads.summary(group)
    print(item["label"], "缺失文件大小", size(item["bytes"]))
    for name in item["missing"]:
        print(" ", name)
    if plan:
        return
    last = (None, 0)

    def progress(name, done, total, stage):
        nonlocal last
        now = time.monotonic()
        if (name, stage) != last[0] or now - last[1] > 1:
            print(
                f"\r{stage}  {size(done)} / {size(total)}  {name}",
                end="\n" if stage != "下载中" else "",
                flush=True,
            )
            last = ((name, stage), now)

    downloads.download(group, progress, threading.Event())
    print("\n模型校验完成。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("doctor", help="离线检查环境和文件大小")
    setup = sub.add_parser("install", help="安装项目运行环境")
    setup.add_argument("--ui-only", action="store_true")
    fetch = sub.add_parser("models", help="下载并校验模型，省略模型组时显示选择菜单")
    fetch.add_argument("group", nargs="?", choices=catalog.GROUPS)
    fetch.add_argument("--plan", action="store_true", help="只查看缺少哪些文件")
    verify = sub.add_parser("verify", help="离线检查指定组的 SHA-256")
    verify.add_argument("group", choices=catalog.GROUPS)
    args = parser.parse_args()
    if args.action == "doctor":
        return doctor()
    if args.action == "install":
        install(args.ui_only)
    elif args.action == "models":
        models(args.group, args.plan)
    elif args.action == "verify":
        for path in catalog.check_files(args.group, verify=True):
            print("✓", path.name)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (EOFError, KeyboardInterrupt):
        sys.exit("\n已取消。未完成的下载可续传。")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"操作未完成 · {exc}")
