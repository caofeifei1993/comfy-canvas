"""Convert one normalized reference clip to a silent open-pose style control video."""
import colorsys
import subprocess as sp

from . import catalog, suites
from .validation import require

# OpenPose body order, with a synthetic neck at index 1.
POINTS = (0, None, 12, 14, 16, 11, 13, 15, 24, 26, 28, 23, 25, 27, 5, 2, 8, 7)
LIMBS = ((1,2),(1,5),(2,3),(3,4),(5,6),(6,7),(1,8),(8,9),(9,10),(1,11),(11,12),
         (12,13),(1,0),(0,14),(14,16),(0,15),(15,17))
COLORS = [tuple(int(c*255) for c in colorsys.hsv_to_rgb(i/18, 1, 1)) for i in range(18)]


def skeleton(source, dest, size, frames):
    import cv2
    import mediapipe as mp
    import numpy as np
    from mediapipe.tasks.python import vision
    options = vision.PoseLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(catalog.model_path(suites.POSE))),
        running_mode=vision.RunningMode.VIDEO, num_poses=1)
    reader = cv2.VideoCapture(str(source))
    width, height = size
    total = int(reader.get(cv2.CAP_PROP_FRAME_COUNT))
    require(reader.isOpened() and total > 1, "无法读取动作视频")
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-n", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{width}x{height}", "-r", "24", "-i", "-", "-an", "-c:v", "libx264",
           "-crf", "12", "-pix_fmt", "yuv420p", str(dest)]
    found = 0
    previous = -1
    try:
        with vision.PoseLandmarker.create_from_options(options) as tracker, sp.Popen(cmd, stdin=sp.PIPE) as out:
            for i in range(frames):
                # Preserve the full source motion when input and target durations differ.
                index = round(i * (total - 1) / (frames - 1))
                while previous < index:
                    ok, frame = reader.read()
                    require(ok, "动作视频提前结束")
                    previous += 1
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                poses = tracker.detect_for_video(image, round(i * 1000 / 24)).pose_landmarks
                canvas = np.zeros((height, width, 3), dtype=np.uint8)
                if poses:
                    found += 1
                    pose = poses[0]
                    scale = min(width / image.width, height / image.height)
                    def point(k):
                        if k is None or pose[k].visibility < 0.45:
                            return None
                        return (round(width/2 + (pose[k].x-.5)*image.width*scale),
                                round(height/2 + (pose[k].y-.5)*image.height*scale))
                    points = [point(k) for k in POINTS]
                    if points[2] and points[5]:
                        points[1] = tuple((a+b)//2 for a,b in zip(points[2], points[5]))
                    radius = max(3, min(size)//110)
                    for j, (a,b) in enumerate(LIMBS):
                        if points[a] and points[b]:
                            cv2.line(canvas, points[a], points[b], tuple(c*3//5 for c in COLORS[j]),
                                     radius*2, cv2.LINE_AA)
                    for j, p in enumerate(points):
                        if p:
                            cv2.circle(canvas, p, radius, COLORS[j], -1, cv2.LINE_AA)
                out.stdin.write(canvas.tobytes())
            out.stdin.close()
            require(out.wait() == 0, "无法写入骨架引导视频")
    finally:
        reader.release()
    require(found >= frames / 4, "未检测到连续人体动作，请换用单人全身视频")
