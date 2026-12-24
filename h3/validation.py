import hashlib
import json
import struct
import subprocess
from fractions import Fraction

from . import options

FPS = 24


def require(condition, message):
    if not condition:
        raise ValueError(message)


def number(value):
    return type(value) is int and value >= 0


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for part in iter(lambda: f.read(1024 * 1024), b""):
            h.update(part)
    return h.hexdigest()


def file(root, name, label, expected=None):
    require(isinstance(name, str) and name.strip(), f"{label} 缺文件名")
    path = (root / name).resolve()
    require(path.is_file(), f"{label} 找不到 {path}")
    if expected:
        require(expected == digest(path), f"{label} 文件内容已改变，需复核后更新版本与摘要")
    return path


def png_size(path):
    with path.open("rb") as f:
        header = f.read(24)
    require(
        len(header) == 24 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR",
        f"{path.name} 需要 PNG",
    )
    return struct.unpack(">II", header[16:])


def probe(path):
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-count_frames",
        "-show_entries",
        "stream=codec_type,avg_frame_rate,nb_read_frames,duration,width,height",
        "-of",
        "json",
        str(path),
    ]
    return json.loads(subprocess.check_output(cmd))["streams"]


def center(box, working):
    # 对应本机 MiniMaxH3AddGuide → common_upscale(..., "center")
    x, y, w, h = box
    ratio = working[0] / working[1]
    dx = max(0, round((w - w * (ratio / (w / h))) / 2))
    dy = max(0, round((h - h * ((w / h) / ratio)) / 2))
    return (x + dx, y + dy, w - dx * 2, h - dy * 2)


def video_check(path, size, frames, sound=False):
    streams = probe(path)
    v = [s for s in streams if s["codec_type"] == "video"]
    require(len(v) == 1, f"{path.name} 应只有一条画面流")
    v = v[0]
    require(
        [v["width"], v["height"]] == size
        and Fraction(v["avg_frame_rate"]) == FPS
        and int(v["nb_read_frames"]) == frames,
        f"{path.name} 尺寸、帧率或帧数不符",
    )
    if sound:
        aud = [s for s in streams if s["codec_type"] == "audio"]
        require(
            len(aud) == 1 and abs(float(aud[0]["duration"]) - frames / FPS) < 1 / FPS,
            f"{path.name} 音轨数量或时长不符",
        )


def check(data, root, mode):
    require(data["fps"] == FPS, "此工具只针对 24 fps H3 工作流")
    methods = options.METHODS
    options.resolve(data.get("loras", []))
    require(data.get("method", "turbo8") in methods, "全片 method 仅支持 " + ", ".join(methods))
    work, out = data["work_size"], data["preview_size"]
    for size in (work, out):
        require(
            len(size) == 2 and all(number(n) and 0 < n <= 8192 and n % 2 == 0 for n in size),
            "尺寸须为两个正偶数，单边不大于 8192",
        )
    require(data["shots"] and number(data["target_frames"]), "需要镜头和目标总帧数")
    cursor, prev_fade, count = 0, 0, 0
    seen, state, clips, notes = set(), {}, [], []
    for i, shot in enumerate(data["shots"]):
        tag, n = shot["id"], shot["frames"]
        require(isinstance(tag, str) and tag.strip() and tag not in seen, f"镜号有误或重复 {tag}")
        require(
            shot.get("method", data.get("method", "turbo8")) in methods,
            f"{tag} method 仅支持 " + ", ".join(methods),
        )
        addons = options.effects(data, shot)
        locks = options.lock_assets(data, shot, root if mode in ("检查", "预演") else None)
        if addons or locks:
            print(tag, "效果", [x["id"] for x in addons], "设定", [x["id"] for x in locks])
        seen.add(tag)
        require(number(n) and 0 < n <= 3592, f"{tag} 留用帧数需在 1–3592 内")
        raw = 5 + 17 * ((n - 5 + 16) // 17)
        require(shot.get("request_frames", raw) == raw, f"{tag} 按本片最短够用规则，应请求 {raw} 帧")
        if not 124 <= raw <= 362:
            notes.append(f"{tag} 请求 {raw} 帧超出本机节点标注的常见训练区间，先试镜")
        fade = shot.get("dissolve_after", 0)
        require(
            number(fade)
            and fade % 2 == 0
            and (not fade or i < len(data["shots"]) - 1)
            and prev_fade // 2 + fade // 2 < n,
            f"{tag} 对称叠化须为偶数，有后镜且不跨越整镜",
        )
        prev_fade = fade
        bridge = shot.get("bridge", {})
        require(isinstance(bridge, dict), f"{tag} bridge 须按道具或人物名称单独解释")
        for key, value in shot.get("in", {}).items():
            if key in state and state[key] != value and not bridge.get(key):
                notes.append(f"{tag} 连戏待确认：{key} 从「{state[key]}」变成「{value}」")
            state[key] = value
        state.update(shot.get("out", {}))
        guides = shot["guides"]
        text_only = shot.get("mode") == "t2va"
        if text_only:
            require(guides == [], f"{tag} 文生视频不使用参考图")
        else:
            require(isinstance(guides, list) and guides, f"{tag} 缺首帧")
        count += len(guides)
        box = shot["crop"]
        require(len(box) == 4 and all(number(x) for x in box) and min(box[2:]) > 0, f"{tag} 裁切框有误")
        actual = center(box, work)
        require(min(actual[2:]) > 0, f"{tag} 二次裁切无可用区域")
        for key in ("frame", "show"):
            ix = [g[key] for g in guides]
            require(
                text_only or (all(number(x) and x < n for x in ix) and ix[0] == 0 and ix == sorted(set(ix))),
                f"{tag} {key} 须从 0 起严格递增，不能越过留用末帧 {n - 1}",
            )
        for j, g in enumerate(guides):
            require(isinstance(g["png"], str) and g["png"].strip(), f"{tag} 缺 PNG 名称")
            if mode in ("结构", "粗剪"):
                continue
            path = file(root, g["png"], tag, g.get("sha256"))
            w, h = png_size(path)
            require(
                box[0] + box[2] <= w and box[1] + box[3] <= h,
                f"{tag} {path.name} 裁切越界，原图 {w}×{h}",
            )
            end = guides[j + 1]["show"] if j + 1 < len(guides) else n
            clips.append((path, actual, end - g["show"]))
        if mode == "粗剪":
            require(shot.get("take"), f"{tag} 还没有入选原片 take")
            path = file(root, shot["take"], tag, shot.get("take_sha256"))
            video_check(path, work, n)
            clips.append((path, None, n))
        print(
            f"{tag:8} {cursor / FPS:6.2f}–{(cursor + n) / FPS:6.2f} 秒   请求/留用 {raw}/{n}   引导 {','.join(str(g['frame']) for g in guides)}   有效框 {actual}"
        )
        cursor += n
    require(cursor == data["target_frames"], f"留用 {cursor} 帧，与目标 {data['target_frames']} 不符")
    audio = None
    if data.get("audio") and mode != "结构":
        audio = file(root, data["audio"], "参考声轨")
        streams = [s for s in probe(audio) if s["codec_type"] == "audio"]
        require(streams, "未找到参考音轨")
        if abs(float(streams[0].get("duration", 0)) - cursor / FPS) >= 1 / FPS:
            notes.append("参考声轨与片长不齐，预览将截尾或补静音")
    for note in notes:
        print("提示 ·", note)
    print(
        f"表格核对完成 · {len(seen)} 镜 / {count} 张 / {cursor} 帧 / {cursor / FPS:g} 秒 / {len(notes)} 项提示"
    )
    return clips, audio
