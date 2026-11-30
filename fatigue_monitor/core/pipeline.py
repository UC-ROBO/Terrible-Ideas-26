"""
The one-way pipeline: each stage only consumes the previous stage's output.

    1 capture      capture.py     camera / video file      -> Frame
    2 landmarks    landmarks.py   MediaPipe Face Landmarker -> FaceLandmarks | None
    3 features     features.py    EAR, MAR, head pose, quality -> FaceObservation, FrameQuality
    4 decision     fatigue.py     PERCLOS, blinks, yawns, nods -> FatigueResult (status)
    5 outputs      alerts/        serial to the Arduino, speech, notifications (+ the app window)

The per-frame logger (frame_logger.py) records every stage's output and how long each took.
Pipeline.step() runs stages 1-4 and returns a FrameRecord; the caller sends it to the
outputs and the logger. A benchmark harness can call step() on its own, headless.
"""

import time
from dataclasses import dataclass, field

import cv2

from fatigue_monitor.core.features import frame_quality, observation_from_landmarks

STAGES = ("capture", "preprocess", "landmarks", "features", "decision")


@dataclass
class FrameRecord:
    frame: object                 # capture.Frame
    image: object                 # BGR image after mirroring (what the window shows)
    face: object                  # landmarks.FaceLandmarks | None
    obs: object                   # features.FaceObservation | None
    quality: object               # features.FrameQuality
    result: object                # fatigue.FatigueResult
    wall_time: float              # time.time() when the frame was processed
    timings: dict = field(default_factory=dict)   # stage -> milliseconds


class Pipeline:
    def __init__(self, source, tracker, detector):
        self.source = source
        self.tracker = tracker
        self.detector = detector
        self._prev_pts = None

    def step(self):
        """Run stages 1-4 on the next frame. None when the source has no more frames."""
        timings = {}
        frame = self.source.read()                                    # 1 capture
        if frame is None:
            return None
        timings["capture"] = frame.wait_ms
        timings["frame_age"] = frame.age_ms

        t = time.perf_counter()
        image = cv2.flip(frame.image, 1) if self.source.mirror else frame.image
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        t = _lap(timings, "preprocess", t)

        face = self.tracker.process(rgb, frame.t)                     # 2 landmarks
        t = _lap(timings, "landmarks", t)

        if face is not None:                                          # 3 features
            obs = observation_from_landmarks(face.pts, face.blendshapes, face.matrix)
            quality = frame_quality(gray, face.pts, self._prev_pts)
            self._prev_pts = face.pts
        else:
            obs = None
            quality = frame_quality(gray)
            self._prev_pts = None
        t = _lap(timings, "features", t)

        result = self.detector.update(frame.t, obs)                   # 4 decision
        _lap(timings, "decision", t)

        return FrameRecord(frame, image, face, obs, quality, result, time.time(), timings)


def _lap(timings, name, start):
    now = time.perf_counter()
    timings[name] = (now - start) * 1000
    return now
