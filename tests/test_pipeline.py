"""Tests for pipeline.py and frame_logger.py, with a fake camera and a fake landmarker,
so they run without MediaPipe or hardware.

    python -m unittest test_pipeline -v
"""

import csv
import gzip
import os
import tempfile
import unittest

import numpy as np

from fatigue_monitor.core.capture import Frame
from fatigue_monitor.core.fatigue import ALERT, CALIBRATING, DROWSY, FatigueDetector
from fatigue_monitor.core.frame_logger import FrameLogger
from fatigue_monitor.core.landmarks import BLENDSHAPE_NAMES, FaceLandmarks
from fatigue_monitor.core.pipeline import STAGES, Pipeline
from tests.test_features import make_face

FPS = 30


class FakeSource:
    """`script` gives, per frame index, "open", "closed" or None (no face)."""

    live = False
    mirror = False

    def __init__(self, script):
        self.script = script
        self.i = 0

    def read(self):
        if self.i >= len(self.script):
            return None
        frame = Frame(np.full((480, 640, 3), 120, np.uint8), self.i / FPS, self.i)
        frame.state = self.script[self.i]
        self.i += 1
        return frame

    def release(self):
        pass


class FakeTracker:
    """Returns landmarks matching what the source said this frame should show."""

    def __init__(self, source):
        self.source = source

    def process(self, rgb, t):
        state = self.source.script[self.source.i - 1]
        if state is None:
            return None
        closed = state == "closed"
        bs = {"eyeBlinkLeft": 0.9 if closed else 0.05, "eyeBlinkRight": 0.9 if closed else 0.05}
        return FaceLandmarks(make_face(eye_open=2 if closed else 10), bs, np.eye(4))


def run(script, logger=None):
    source = FakeSource(script)
    pipe = Pipeline(source, FakeTracker(source), FatigueDetector())
    records = []
    while (rec := pipe.step()) is not None:
        records.append(rec)
        if logger:
            logger.write(rec, {"output": 0.1})
    return records


class PipelineTests(unittest.TestCase):
    def test_stages_run_in_order_and_are_timed(self):
        records = run(["open"] * 5)
        self.assertEqual(len(records), 5)
        for rec in records:
            self.assertEqual(set(STAGES) | {"frame_age"}, set(rec.timings))
            self.assertIsNotNone(rec.obs)
            self.assertIsNotNone(rec.quality.face_brightness)
        self.assertIsNone(records[0].quality.motion)       # needs a previous frame
        self.assertEqual(records[1].quality.motion, 0.0)   # same face, no movement

    def test_end_to_end_eyes_closed_then_face_lost(self):
        script = ["open"] * (4 * FPS) + ["closed"] * FPS + [None] * (2 * FPS)
        statuses = [r.result.status for r in run(script)]
        self.assertEqual(statuses[0], CALIBRATING)
        self.assertEqual(statuses[4 * FPS - 1], ALERT)
        self.assertEqual(statuses[-1], DROWSY)


class LoggerTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def read_rows(self, path):
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt", newline="") as f:
            return list(csv.DictReader(f))

    def test_one_row_per_frame_with_fixed_columns(self):
        path = os.path.join(self.dir, "run.csv")
        script = ["open"] * (4 * FPS) + [None] * 3
        with FrameLogger(path) as log:
            run(script, log)
        rows = self.read_rows(path)
        self.assertEqual(len(rows), len(script))
        cols = rows[0].keys()
        for c in ("t", "status", "obs_ear_left", "obs_ear_right", "obs_mar", "obs_pitch",
                  "face_brightness", "frame_brightness", "in_frame", "ms_landmarks",
                  "ms_decision", "ms_output", "ms_total", "bs_eyeBlinkLeft"):
            self.assertIn(c, cols)
        self.assertEqual(sum(c.startswith("bs_") for c in cols), len(BLENDSHAPE_NAMES))
        last_face = rows[4 * FPS - 1]
        self.assertAlmostEqual(float(last_face["obs_ear_left"]), 0.25)
        self.assertEqual(last_face["status"], ALERT)
        no_face = rows[-1]
        self.assertEqual(no_face["face"], "0")
        self.assertEqual(no_face["obs_ear_left"], "")     # empty, not missing
        self.assertNotEqual(no_face["frame_brightness"], "")

    def test_gzip_and_no_blendshapes(self):
        path = os.path.join(self.dir, "run.csv.gz")
        with FrameLogger(path, blendshapes=False) as log:
            run(["open"] * 3, log)
        rows = self.read_rows(path)
        self.assertEqual(len(rows), 3)
        self.assertFalse(any(c.startswith("bs_") for c in rows[0]))


if __name__ == "__main__":
    unittest.main()
