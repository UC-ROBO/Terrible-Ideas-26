"""Unit tests for features.py (stage 3).

    python -m unittest test_features -v
"""

import unittest

import numpy as np

from fatigue_monitor.core.features import (LEFT_EYE, MOUTH, RIGHT_EYE, STABLE_POINTS, eye_aspect_ratio, eye_width,
                      frame_quality, mouth_aspect_ratio, observation_from_landmarks)


def make_face(eye_open=10.0, mouth_open=4.0, offset=(0.0, 0.0), n=478):
    """478 landmarks spread over a 200x240 box, with eyes and mouth set to known shapes."""
    rng = np.random.default_rng(0)
    pts = rng.uniform([200, 120], [400, 360], size=(n, 2))
    for idx, cx in ((RIGHT_EYE, 260.0), (LEFT_EYE, 340.0)):
        cy = 200.0
        # p1 corner, p2/p3 top, p4 corner, p5/p6 bottom; 40 px wide
        pts[idx] = [(cx - 20, cy), (cx - 7, cy - eye_open / 2), (cx + 7, cy - eye_open / 2),
                    (cx + 20, cy), (cx + 7, cy + eye_open / 2), (cx - 7, cy + eye_open / 2)]
    pts[MOUTH] = [(270, 300), (330, 300), (300, 300 - mouth_open / 2), (300, 300 + mouth_open / 2)]
    return pts + np.asarray(offset)


class ShapeTests(unittest.TestCase):
    def test_eye_aspect_ratio(self):
        pts = make_face(eye_open=10)
        self.assertAlmostEqual(eye_aspect_ratio(pts, LEFT_EYE), 10 / 40)
        self.assertAlmostEqual(eye_aspect_ratio(pts, RIGHT_EYE), 10 / 40)
        self.assertAlmostEqual(eye_aspect_ratio(make_face(eye_open=2), LEFT_EYE), 2 / 40)
        self.assertAlmostEqual(eye_width(pts, LEFT_EYE), 40)

    def test_degenerate_eye_is_zero_not_crash(self):
        pts = np.zeros((478, 2))
        self.assertEqual(eye_aspect_ratio(pts, LEFT_EYE), 0.0)
        self.assertEqual(mouth_aspect_ratio(pts), 0.0)

    def test_mouth_aspect_ratio(self):
        self.assertAlmostEqual(mouth_aspect_ratio(make_face(mouth_open=30)), 30 / 60)

    def test_observation_reads_blendshapes_and_pose(self):
        obs = observation_from_landmarks(make_face(), {"eyeBlinkLeft": 0.8, "jawOpen": 0.1},
                                         np.eye(4))
        self.assertEqual(obs.blink_left, 0.8)
        self.assertIsNone(obs.blink_right)
        self.assertEqual(obs.jaw_open, 0.1)
        self.assertEqual((obs.pitch, obs.yaw, obs.roll), (0.0, 0.0, 0.0))
        self.assertIsNone(observation_from_landmarks(make_face()).pitch)


class QualityTests(unittest.TestCase):
    def test_brightness_of_face_region(self):
        gray = np.full((480, 640), 50, np.uint8)
        gray[120:360, 200:400] = 200   # the face box is lit, the rest is dark
        q = frame_quality(gray, make_face())
        self.assertGreater(q.face_brightness, 190)
        self.assertLess(q.frame_brightness, 100)
        self.assertAlmostEqual(q.in_frame, 1.0)
        self.assertAlmostEqual(q.face_width, 200, delta=2)
        self.assertIsNone(q.motion)

    def test_no_face_still_reports_frame_brightness(self):
        q = frame_quality(np.full((10, 10), 7, np.uint8))
        self.assertEqual(q.frame_brightness, 7)
        self.assertIsNone(q.face_brightness)

    def test_face_partly_out_of_frame(self):
        q = frame_quality(np.zeros((480, 640), np.uint8), make_face(offset=(340, 0)))
        self.assertLess(q.in_frame, 0.8)
        self.assertIsNotNone(q.face_brightness)

    def test_motion_is_relative_to_face_size(self):
        gray = np.zeros((480, 640), np.uint8)
        a = make_face()
        b = a.copy()
        b[STABLE_POINTS] += [10, 0]    # rigid points moved 10 px on a 200 px face
        self.assertAlmostEqual(frame_quality(gray, b, a).motion, 10 / 200, delta=0.002)


if __name__ == "__main__":
    unittest.main()
