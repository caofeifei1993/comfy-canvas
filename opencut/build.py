"""Build the pinned OpenCut Classic editor as a static, local-only application."""
import fcntl
import hashlib
import re
from pathlib import Path
import shutil
import subprocess
import tarfile

HERE = Path(__file__).resolve().parent
RUNTIME = HERE.parent / ".runtime"
WORK = RUNTIME / "oc-build"
REV = "cf5e79e919144200294fb9fed22a222592a0aeea"
URL = f"https://codeload.github.com/OpenCut-app/opencut-classic/tar.gz/{REV}"
DIGEST = "d08e7e11b21142be4bdf88b8dc8e61524f43304b5c8c21c3abbad1bc1fcd2533"


def prepare():
    bundle = RUNTIME / f"opencut-{REV}.tar.gz"
    if not bundle.exists():
        print("下载 OpenCut Classic 官方归档…", flush=True)
        subprocess.run(["curl", "-fsSL", "--retry", "3", "--max-time", "240", URL, "-o", str(bundle)],
                       check=True)
    if hashlib.sha256(bundle.read_bytes()).hexdigest() != DIGEST:
        bundle.unlink()
        raise ValueError("OpenCut 下载校验失败，请重试")
    for part in ("src", "public"):
        if (WORK / part).is_dir():
            shutil.rmtree(WORK / part)
    with tarfile.open(bundle) as archive:
        for item in archive:
            if not item.isfile() or "/apps/web/" not in item.name:
                continue
            relative = item.name.split("/apps/web/", 1)[1]
            if not relative.startswith(("src/", "public/")) or ".." in Path(relative).parts:
                continue
            target = WORK / relative
            if not target.resolve().is_relative_to(WORK.resolve()):
                raise ValueError("归档文件路径无效")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.extractfile(item).read())
    for source in HERE.iterdir():
        if source.suffix in {".html", ".tsx", ".ts", ".mjs", ".css", ".json"}:
            shutil.copy2(source, WORK / source.name)
    shutil.copy2(HERE / "LICENSE-OpenCut.txt", WORK / "public/LICENSE-OpenCut.txt")
    src = WORK / "src"
    page = src / "app/editor/[project_id]/page.tsx"
    # Frame owns navigation and project creation. Keep the original editor layout and commands.
    code = page.read_text().replace("<Onboarding />", "").replace("<ChangelogNotification />", "")
    for component in ("Onboarding", "ChangelogNotification"):
        code = "\n".join(line for line in code.splitlines() if not line.startswith("import { " + component + " }"))
    code = code.replace('<MobileGate>', '<>').replace('</MobileGate>', '</>')
    page.write_text(code.replace('import { MobileGate } from "@/components/editor/mobile-gate";', ""))
    manager = src / "core/managers/project-manager.ts"
    manager.write_text('import { projectId } from "../../../storage";\n' +
                       manager.read_text().replace("id: generateUUID(),", "id: projectId,"))
    # There is no remote project to redirect to. A failed load must not create a replacement.
    provider = src / "components/providers/editor-provider.tsx"
    code = provider.read_text()
    provider.write_text(code[:code.index("const isNotFound =")] +
                        "const message = err instanceof Error ? err.message : '工程加载失败';\n"
                        "setError(message);\nsetIsLoading(false);\n"
                        "parent.postMessage({type: 'frame:failed', message}, location.origin);\n"
                        "\t\t\t}\n\t\t};\n" + code[code.index("\n\t\tloadProject();"):])
    export = src / "components/editor/export-button.tsx"
    code = export.read_text()
    code = re.sub(r"(?m)^(\s*)Export$", r"\1开始导出", code)
    for old, new in ((">Export<", ">导出<"),
                     ("Exporting project", "正在导出"), ("Export project", "导出视频"),
                     ("Include audio in export", "包含音频"), (">Format<", ">格式<"),
                     (">Quality<", ">画质<"), ("Export failed", "导出失败")):
        code = code.replace(old, new)
    export.write_text(code)
    translations = {
        "panels/assets/views/assets.tsx": {"\tImport\n": "\t导入\n"},
        "panels/assets/drag-overlay.tsx": {"Drag and drop videos, photos, and audio files here": "拖入视频、图片或音频"},
        "panels/properties/empty-view.tsx": {
            "It's empty here": "暂未选择片段",
            "Click an element on the timeline to edit its properties": "点击时间线上的片段，编辑它的属性",
        },
    }
    for path, labels in translations.items():
        source = src / "components/editor" / path
        text = source.read_text()
        for label, localized in labels.items():
            text = text.replace(label, localized)
        source.write_text(text)
    # No cloud analytics, model downloads or automatic inference in the local build.
    (src / "services/transcription/worker.ts").write_text(
        'self.onmessage = () => self.postMessage({type:"init-error",error:"本地版未启用语音模型，请导入字幕或手动输入。"});\n')
    for file in src.rglob("*.ts*"):
        text = file.read_text()
        for folder in ("fonts", "effects", "icons", "flags", "platform-guides", "shapes", "logos"):
            for quote in ('"', "'", chr(96)):
                text = text.replace(quote + "/" + folder + "/", quote + "/opencut/" + folder + "/")
        file.write_text(text)


def build():
    WORK.mkdir(parents=True, exist_ok=True)
    if not shutil.which("node") or not shutil.which("npm"):
        raise SystemExit("请先安装 Node.js 22.12 或更高版本（含 npm），然后重新安装剪辑。")
    version = subprocess.check_output(["node", "-p", "process.versions.node"], text=True).strip()
    if tuple(map(int, version.split(".")[:2])) < (22, 12):
        raise SystemExit("请将 Node.js 升级至 22.12 或更高版本后再安装剪辑。")
    with (RUNTIME / "opencut-build.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        prepare()
        stamp = WORK / "node_modules/.frame-lock"
        digest = hashlib.sha256((WORK / "package-lock.json").read_bytes()).hexdigest()
        if not stamp.exists() or stamp.read_text() != digest:
            subprocess.run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=WORK, check=True)
            stamp.write_text(digest)
        subprocess.run(["node", "node_modules/vite/bin/vite.js", "build"], cwd=WORK, check=True)
        dest = RUNTIME / "opencut"
        prev = RUNTIME / "oc-previous"
        if prev.is_dir():
            shutil.rmtree(prev)
        if dest.is_dir():
            dest.rename(prev)
        try:
            (WORK / "dist").rename(dest)
        except OSError:
            if prev.exists():
                prev.rename(dest)
            raise
        if prev.exists():
            shutil.rmtree(prev)
    print("OpenCut Classic 已安装。回到画布点击底部的「剪辑」。")


if __name__ == "__main__":
    build()
