"""Read-only recovery inspection and explicit continuation in a new job directory."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys

import ref2va
from h3 import catalog, graphs as h, runner, video
from h3.paths import COMFY, NODES, SHARED
from h3.validation import digest, require

STAGES = h.STAGES
RECORDS = ("提交", "任务", "历史", "成功")
REF_FIELDS = ("mode", "method", "refs", "clip", "audio", "soundtrack", "prompt", "seed", "effects", "duration")


def private_io(package):
    # Continuations use the original graph's filenames in an isolated namespace.
    return package / ".runtime" / "handoff"


def paths(package, step, graphs, manifest):
    pairs = runner.outputs(step, graphs, manifest, package)
    if step in ("encode", "sample"):
        return [(prefix, private_io(package) / target.relative_to(SHARED)) for prefix, target in pairs]
    return pairs


def intact(path, sha):
    return path.is_file() and not path.is_symlink() and path.stat().st_size > 100 and digest(path) == sha


def check_outputs(step, files, manifest):
    if step == "encode" and manifest.get("mode") == "ref2va":
        ref2va.verify_condition(files[0], manifest["references"])
    else:
        runner.check_result(step, files, manifest)


def validate_version(version, manifest):
    require(version["job"] == manifest, "中间文件的版本与原任务不符")
    effects = [item["id"] for item in manifest.get("loras", [])]
    route = catalog.video_route(manifest)
    names = catalog.required(route, effects)
    if manifest.get("mode") == "ref2va":
        expected = {n: [catalog.FILES[n]["size"], catalog.FILES[n]["sha256"]] for n in names}
    else:
        files = [catalog.model_path(n) for n in names]
        expected = {p.name: [p.stat().st_size, p.stat().st_mtime_ns] for p in files}
        sources = (Path(runner.__file__), NODES / "shot_memory.py", NODES / "conditioning.py",
                   COMFY / "comfyui_version.py")
        current = {p.name: digest(p) for p in sources}
        # Legacy H3 runners predate checkpoint selection and, for the oldest
        # version, variable sizes. Never apply this exception to Sulphur jobs.
        old = "7c11d222fdec84fe31d170ebf1ecbdc98194514806d06fa101aadf8469911d0c"
        sized = "c9103fbdff80a8d7d0846fa4a36d7393ebf03ab0a4f46b84731cdadae5500443"
        new = "1b9e87ead9203322a1b038d1154a0240f1e4e8fa0960479edb66bb5b53bf41a7"
        previous = version["source"].get("runner.py")
        if (current["runner.py"] == new and manifest.get("videoModel", "h3") == "h3"
                and (previous == sized or (previous == old and "output_size" not in manifest))):
            current["runner.py"] = previous
        require(version["source"] == current, "执行环境已变化，无法沿用旧缓存")
    require(version["weights"] == expected, "模型版本不匹配或缺少校验信息，无法沿用旧缓存")


def package_graphs(folder, job):
    """Rebuild from the frozen shot, never execute a graph supplied over HTTP."""
    package = folder / "H3"
    path = folder / "镜头表.json"
    plan = h.load(path)
    key = job.get("packageId", job["id"])
    require(re.fullmatch(r"[0-9a-f]{32}", key), "原任务编号无效")
    size = job.get("size", video.DEFAULT)
    work, output = video.dimensions(size)
    require(plan.get("videoModel", "h3") == job.get("videoModel", "h3"), "视频模型与原任务不一致")
    if job["mode"] == "ref2va":
        expected = dict(id=key, **{k: job[k] for k in REF_FIELDS})
        if "videoModel" in job:
            expected["videoModel"] = job["videoModel"]
        if size != video.DEFAULT:
            expected["size"] = size
        require(plan == expected, "镜头表与原任务不一致")
        graphs, manifest = ref2va.build(plan, h)
        require(h.load(package / "交接.json") == manifest, "交接表不符")
        for step, graph in graphs.items():
            require(h.load(package / (step + ".json")) == graph, "工作流已变化 " + step)
    else:
        shot, = plan["shots"]
        require(job["mode"] in ("fl2va", "t2va") and shot.get("mode","fl2va") == job["mode"]
                and plan["project_id"] == "Canvas_" + key
                and plan["work_size"] == list(work) and plan["preview_size"] == list(output)
                and shot["seed"] == job["seed"] and shot["prompt"] == job["prompt"]
                and plan["method"] == job["method"] and plan["loras"] == job["effects"]
                and shot["frames"] == job["duration"] * 24
                and [g["png"] for g in shot["guides"]] == [f"guide_{i}.png" for i in range(len(job["refs"]))],
                "镜头表与原任务不一致")
        graphs, manifest = runner.validate(path, "S01", package, job["method"])
    for ref in manifest["references"]:
        require(digest(package / "input" / ref["input"]) == ref["sha256"], "原任务的输入素材已变化")
    validate_version(h.load(package / "记录/版本.json"), manifest)
    return graphs, manifest


def check_incomplete(logs, stage, graph):
    """A missing success receipt never proves it is safe to submit the same request again."""
    marker = logs / (stage + ".提交.json")
    if not marker.exists():
        require(not any((logs / f"{stage}.{name}.json").exists() for name in ("任务", "历史")),
                "提交记录不完整，请先核实原任务")
        return
    submit = h.load(marker)
    require(submit["graph"] == h.fingerprint(graph), "提交记录与任务图不匹配")
    pid = submit["pid"]
    require(type(pid) is int and pid > 1, "原服务进程号无效")
    try:
        os.kill(pid, 0)  # existence probe only
    except ProcessLookupError:
        return
    except PermissionError:
        pass
    raise ValueError("原任务进程可能仍在运行，请先核实，暂不重复提交")


class Recovery:
    def __init__(self, folder, job):
        self.folder = folder
        self.package = folder / "H3"
        self.logs = self.package / "记录"
        self.completed = []
        self.files = {}
        self.job = job
        require(not (job.get("sourceJob") or job.get("sourceAsset")), "独立超分请从原素材重新发起")
        require(not folder.is_symlink() and not self.package.is_symlink() and not self.logs.is_symlink(),
                "不能从链接目录恢复任务")
        if not (self.logs / "版本.json").exists():
            require(not self.logs.exists() or not any(self.logs.glob("*.json")), "缺少任务版本记录，无法核对缓存")
            require(not job.get("resumeStages"), "续跑记录不完整，已停止")
            return
        self.graphs, self.manifest = package_graphs(folder, job)
        for stage in STAGES:
            success = self.logs / f"{stage}.成功.json"
            if not success.exists():
                check_incomplete(self.logs, stage, self.graphs[stage])
                break
            self.verify_stage(stage, h.load(success))
            self.completed.append(stage)
        for later in STAGES[len(self.completed) + 1:]:
            require(not any(self.logs.glob(f"{later}.*.json")), "阶段记录不连续，请核实原任务")

    @property
    def next_stage(self):
        return (*STAGES, "mux")[len(self.completed)]

    def summary(self):
        return dict(completed=self.completed, next=self.next_stage,
                    interrupted=(self.logs / (self.next_stage + ".提交.json")).is_file())

    def verify_stage(self, stage, receipt):
        submit, task, history = (h.load(self.logs / f"{stage}.{name}.json") for name in RECORDS[:-1])
        prompt = history["prompt"]
        require(task["prompt_id"] and submit["graph"] == h.fingerprint(self.graphs[stage])
                and prompt[2] == self.graphs[stage] and not task.get("node_errors")
                and receipt["prompt_id"] == task["prompt_id"] == prompt[1]
                and history["status"]["status_str"] == "success" and history["status"]["completed"] is True,
                "阶段凭据不匹配 " + stage)
        pairs = paths(self.package, stage, self.graphs, self.manifest)
        require(len(pairs) == len(receipt["sha256"]), "缓存数量不符 " + stage)
        verified = []
        for (prefix, dest), sha in zip(pairs, receipt["sha256"]):
            candidates = [dest]
            if stage in ("encode", "sample") and not self.job.get("packageId"):
                candidates.append(SHARED / dest.relative_to(private_io(self.package)))
            # A project's own raw output can recover a missing shared copy.
            # Match by receipt digest, never by time, name alone or a different task.
            candidates.extend((self.package / ".runtime/out").glob(prefix + "_*" + dest.suffix))
            match = next((p for p in candidates if intact(p, sha)), None)
            require(match is not None, f"{stage} 缓存缺失或校验失败，已停止，不会自动从头生成")
            verified.append((match, sha))
        check_outputs(stage, [p for p, _ in verified], self.manifest)
        self.files[stage] = verified

    def copy_to(self, target):
        """Fork the verified prefix. Never move, clear or replace a source artifact."""
        if not self.completed:
            return
        package = target / "H3"
        logs = package / "记录"
        logs.mkdir(parents=True)
        private_io(package).mkdir(parents=True)
        shutil.copyfile(self.folder / "镜头表.json", target / "镜头表.json")
        for name in (*STAGES, "交接"):
            shutil.copyfile(self.package / f"{name}.json", package / f"{name}.json")
        shutil.copyfile(self.logs / "版本.json", logs / "版本.json")
        for ref in self.manifest["references"]:
            source = self.package / "input" / ref["input"]
            runner.install_file(source, package / "input" / ref["input"], ref["sha256"])
            runner.install_file(source, target / ref["source"], ref["sha256"])
        for stage in self.completed:
            for name in RECORDS:
                file = f"{stage}.{name}.json"
                shutil.copyfile(self.logs / file, logs / file)
            pairs = paths(package, stage, self.graphs, self.manifest)
            for (src, sha), (_, dest) in zip(self.files[stage], pairs):
                runner.install_file(src, dest, sha)
        runner.record(logs / "续接.json", dict(source=self.job["id"], completed=self.completed))

    def execute(self):
        """Invoked only by the queue, after confirmation and rechecking the private copy."""
        require(self.completed and self.completed == self.job["resumeStages"], "缓存状态变化，已取消续跑")
        require(self.job.get("resumeFrom") and private_io(self.package).is_dir(), "仅允许执行新的续跑副本")
        manifest = self.manifest
        catalog.check_files(catalog.video_route(manifest),
                            [item["id"] for item in manifest.get("loras", [])], verify=True)
        for ref in manifest["references"]:
            runner.install_file(self.package / "input" / ref["input"],
                                private_io(self.package) / "input" / ref["input"], ref["sha256"])
        for stage in STAGES[len(self.completed):]:
            require(shutil.disk_usage(self.package).free > 9 * 1024**3, "可用磁盘不足 9 GiB")
            pairs = paths(self.package, stage, self.graphs, manifest)
            require(not any((self.logs / f"{stage}.{name}.json").exists() for name in RECORDS)
                    and not any(os.path.lexists(dest) for _, dest in pairs), "续跑副本已有提交或输出，停止重复投递")
            out = self.package / ".runtime/out"
            masks = [prefix + "_*" + dest.suffix for prefix, dest in pairs]
            require(not any(any(out.glob(mask)) for mask in masks), "续跑副本中已有同名输出")
            result = runner.submit(self.package, stage, self.graphs[stage])
            files = []
            for mask, (_, dest) in zip(masks, pairs):
                matches = list(out.glob(mask))
                require(len(matches) == 1 and matches[0].stat().st_size > 100, "阶段输出异常 " + stage)
                runner.install_file(matches[0], dest, digest(matches[0]))
                files.append(dest)
            check_outputs(stage, files, manifest)
            runner.record(self.logs / f"{stage}.成功.json", dict(**result, sha256=[digest(p) for p in files]))


def inspect(folder, job):
    try:
        return Recovery(folder, job)
    except (OSError, KeyError, TypeError, IndexError, AttributeError, OverflowError, struct.error,
            subprocess.CalledProcessError) as exc:
        raise ValueError("任务包或缓存不完整，无法继续，请检查原任务目录") from exc


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", action="store_true", required=True)
    args = parser.parse_args()
    try:
        inspect(Path.cwd(), h.load(Path("job.json"))).execute()
    except (ValueError, OSError) as exc:
        sys.exit(f"继续生成未完成 · {exc}")
