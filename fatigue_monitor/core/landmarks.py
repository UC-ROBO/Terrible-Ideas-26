"""
Stage 2 - landmarks: RGB image -> FaceLandmarks (478 points, blendshapes, head-pose matrix).

    with FaceTracker(model_cfg) as tracker:
        face = tracker.process(rgb, t)       # FaceLandmarks, or None when no face is found

MediaPipe runs face detection, the landmark mesh and the blendshape model inside one call,
so this stage's timing covers all three. Keep MediaPipe out of every other stage.
"""

import urllib.request
from dataclasses import dataclass

import numpy as np

from fatigue_monitor.config import resolve_path

# MediaPipe's 52 blendshape categories (from face_blendshapes.tflite), in model order.
BLENDSHAPE_NAMES = [
    "_neutral", "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft",
    "browOuterUpRight", "cheekPuff", "cheekSquintLeft", "cheekSquintRight", "eyeBlinkLeft",
    "eyeBlinkRight", "eyeLookDownLeft", "eyeLookDownRight", "eyeLookInLeft", "eyeLookInRight",
    "eyeLookOutLeft", "eyeLookOutRight", "eyeLookUpLeft", "eyeLookUpRight", "eyeSquintLeft",
    "eyeSquintRight", "eyeWideLeft", "eyeWideRight", "jawForward", "jawLeft", "jawOpen",
    "jawRight", "mouthClose", "mouthDimpleLeft", "mouthDimpleRight", "mouthFrownLeft",
    "mouthFrownRight", "mouthFunnel", "mouthLeft", "mouthLowerDownLeft", "mouthLowerDownRight",
    "mouthPressLeft", "mouthPressRight", "mouthPucker", "mouthRight", "mouthRollLower",
    "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper", "mouthSmileLeft", "mouthSmileRight",
    "mouthStretchLeft", "mouthStretchRight", "mouthUpperUpLeft", "mouthUpperUpRight",
    "noseSneerLeft", "noseSneerRight",
]


@dataclass
class FaceLandmarks:
    pts: np.ndarray                  # (478, 2) pixel coordinates
    blendshapes: dict                # {name: score 0..1}
    matrix: np.ndarray | None        # 4x4 facial transformation matrix


def ensure_model(model_cfg):
    path = resolve_path(model_cfg.path)
    if not path.exists():
        print(f"Downloading face landmarker model to {path} ...")
        urllib.request.urlretrieve(model_cfg.url, path)
    return path


class FaceTracker:
    def __init__(self, model_cfg):
        # Imported here so the other stages (and their tests) never need MediaPipe
        import mediapipe as mp
        from mediapipe.tasks import python as mp_tasks
        from mediapipe.tasks.python import vision

        self._mp = mp
        options = vision.FaceLandmarkerOptions(
            base_options=mp_tasks.BaseOptions(model_asset_path=str(ensure_model(model_cfg))),
            running_mode=vision.RunningMode.VIDEO,
            num_faces=1,
            min_face_detection_confidence=model_cfg.min_detection_confidence,
            min_face_presence_confidence=model_cfg.min_presence_confidence,
            min_tracking_confidence=model_cfg.min_tracking_confidence,
            output_face_blendshapes=True,                # eyeBlinkLeft/Right, jawOpen, ...
            output_facial_transformation_matrixes=True,  # 4x4 matrix -> pitch / yaw / roll
        )
        self._landmarker = vision.FaceLandmarker.create_from_options(options)
        self._last_ts = -1

    def process(self, rgb, t):
        """rgb: HxWx3 uint8. t: seconds. Returns FaceLandmarks or None."""
        ts = max(self._last_ts + 1, int(t * 1000))  # MediaPipe needs strictly increasing ms
        self._last_ts = ts
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        result = self._landmarker.detect_for_video(image, ts)
        if not result.face_landmarks:
            return None
        h, w = rgb.shape[:2]
        pts = np.array([(lm.x * w, lm.y * h) for lm in result.face_landmarks[0]])
        blendshapes = ({c.category_name: c.score for c in result.face_blendshapes[0]}
                       if result.face_blendshapes else {})
        matrix = (np.asarray(result.facial_transformation_matrixes[0])
                  if result.facial_transformation_matrixes else None)
        return FaceLandmarks(pts, blendshapes, matrix)

    def close(self):
        self._landmarker.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
