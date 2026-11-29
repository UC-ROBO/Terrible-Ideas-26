"""
Stage 3 - features: turns one frame's landmarks into numbers the fatigue stage can use.

    obs = observation_from_landmarks(pts, blendshapes, matrix)   # FaceObservation
    quality = frame_quality(gray, pts, prev_pts)                  # FrameQuality

numpy / OpenCV maths only, no camera or MediaPipe, so everything here is unit tested directly.
"""

import math
from dataclasses import dataclass

import cv2
import numpy as np

# Face mesh landmark indices, ordered p1..p6 (corner, top, top, corner, bottom, bottom)
RIGHT_EYE = [33, 160, 158, 133, 153, 144]
LEFT_EYE = [362, 385, 387, 263, 373, 380]
MOUTH = [61, 291, 13, 14]  # left corner, right corner, upper inner lip, lower inner lip

# Landmarks on rigid parts of the face (forehead, nose bridge, temples, chin). Frame-to-frame
# motion of these is head movement or tracking jitter, not expressions.
STABLE_POINTS = [10, 151, 9, 8, 168, 6, 197, 195, 5, 4, 234, 454, 152]


@dataclass
class FaceObservation:
    """What the fatigue stage needs from one frame with a face in it."""
    ear_left: float
    ear_right: float
    width_left: float           # eye corner-to-corner width in pixels (visibility proxy)
    width_right: float
    mar: float
    pitch: float | None = None  # degrees
    yaw: float | None = None
    roll: float | None = None
    blink_left: float | None = None   # blendshape eyeBlinkLeft, 0..1
    blink_right: float | None = None
    jaw_open: float | None = None


@dataclass
class FrameQuality:
    """How well the camera can see the face. Logged per frame; brightness feeds Phase 5.

    MediaPipe's Tasks API reports no per-face confidence, so tracking quality is described
    by proxies: how big the face is, how much of it is inside the frame, and how much the
    rigid landmarks jump between frames.
    """
    frame_brightness: float             # mean grey level of the whole frame, 0..255
    face_brightness: float | None = None    # mean grey level inside the face box, 0..255
    face_contrast: float | None = None      # grey-level std dev inside the face box
    face_width: float | None = None         # face box width in pixels
    in_frame: float | None = None           # fraction of landmarks inside the image
    motion: float | None = None             # mean rigid-landmark movement / face width


def eye_aspect_ratio(pts, idx):
    p = pts[idx]
    vertical = np.linalg.norm(p[1] - p[5]) + np.linalg.norm(p[2] - p[4])
    horizontal = np.linalg.norm(p[0] - p[3])
    return float(vertical / (2.0 * horizontal)) if horizontal else 0.0


def eye_width(pts, idx):
    return float(np.linalg.norm(pts[idx[0]] - pts[idx[3]]))


def mouth_aspect_ratio(pts):
    left, right, top, bottom = pts[MOUTH]
    width = np.linalg.norm(left - right)
    return float(np.linalg.norm(top - bottom) / width) if width else 0.0


def head_pose_from_matrix(matrix):
    """(pitch, yaw, roll) in degrees from MediaPipe's 4x4 facial transformation matrix.

    The rotation is decomposed as R = Rz(roll) Ry(yaw) Rx(pitch). In MediaPipe's camera
    space (y up, face looking along +z) a positive pitch tips the nose down.
    """
    r = np.asarray(matrix, dtype=float)[:3, :3]
    norms = np.linalg.norm(r, axis=0)
    r = r / np.where(norms == 0, 1, norms)  # strip any scale
    pitch = math.degrees(math.atan2(r[2, 1], r[2, 2]))
    yaw = math.degrees(math.asin(max(-1.0, min(1.0, -r[2, 0]))))
    roll = math.degrees(math.atan2(r[1, 0], r[0, 0]))
    return pitch, yaw, roll


def observation_from_landmarks(pts, blendshapes=None, matrix=None):
    """pts: (478, 2) landmark pixels. blendshapes: {name: score}. matrix: 4x4 or None."""
    blendshapes = blendshapes or {}
    pitch = yaw = roll = None
    if matrix is not None:
        pitch, yaw, roll = head_pose_from_matrix(matrix)
    return FaceObservation(
        ear_left=eye_aspect_ratio(pts, LEFT_EYE),
        ear_right=eye_aspect_ratio(pts, RIGHT_EYE),
        width_left=eye_width(pts, LEFT_EYE),
        width_right=eye_width(pts, RIGHT_EYE),
        mar=mouth_aspect_ratio(pts),
        pitch=pitch, yaw=yaw, roll=roll,
        blink_left=blendshapes.get("eyeBlinkLeft"),
        blink_right=blendshapes.get("eyeBlinkRight"),
        jaw_open=blendshapes.get("jawOpen"),
    )


def frame_quality(gray, pts=None, prev_pts=None):
    """gray: HxW uint8 image. pts / prev_pts: this and the previous frame's landmarks."""
    q = FrameQuality(frame_brightness=float(cv2.mean(gray)[0]))
    if pts is None:
        return q
    h, w = gray.shape[:2]
    inside = (pts[:, 0] >= 0) & (pts[:, 0] < w) & (pts[:, 1] >= 0) & (pts[:, 1] < h)
    q.in_frame = float(inside.mean())
    x1, y1 = np.floor(pts.min(axis=0)).astype(int)
    x2, y2 = np.ceil(pts.max(axis=0)).astype(int)
    q.face_width = float(x2 - x1)
    x1, x2 = max(0, x1), min(w, x2)
    y1, y2 = max(0, y1), min(h, y2)
    if x2 > x1 and y2 > y1:
        mean, std = cv2.meanStdDev(gray[y1:y2, x1:x2])
        q.face_brightness, q.face_contrast = float(mean[0, 0]), float(std[0, 0])
    if prev_pts is not None and q.face_width > 0:
        d = np.linalg.norm(pts[STABLE_POINTS] - prev_pts[STABLE_POINTS], axis=1)
        q.motion = float(d.mean() / q.face_width)
    return q
