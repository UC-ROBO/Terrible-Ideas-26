"""Unit tests for fatigue.py, driven by made-up frame sequences.

    python -m unittest test_fatigue -v
"""

import math
import unittest

import numpy as np

from fatigue_monitor.core.fatigue import (ALERT, CALIBRATING, DROWSY, NO_FACE, TIRED, DetectorConfig as Config,
                     FatigueDetector, OneEuroFilter)
from fatigue_monitor.core.features import FaceObservation, head_pose_from_matrix

FPS = 30
DT = 1.0 / FPS
OPEN_EAR, CLOSED_EAR = 0.30, 0.08
REST_MAR, YAWN_MAR = 0.05, 0.8


def face(ear=OPEN_EAR, mar=REST_MAR, pitch=0.0, yaw=0.0, blink=None,
         ear_left=None, ear_right=None, width_left=40.0, width_right=40.0):
    if blink is None:
        blink = 0.9 if ear < OPEN_EAR * 0.5 else 0.05
    return FaceObservation(
        ear_left=ear if ear_left is None else ear_left,
        ear_right=ear if ear_right is None else ear_right,
        width_left=width_left, width_right=width_right, mar=mar,
        pitch=pitch, yaw=yaw, roll=0.0, blink_left=blink, blink_right=blink, jaw_open=0.0,
    )


class Sim:
    """Feeds a detector one frame at a time at FPS, tracking the clock."""

    def __init__(self, config=None):
        self.det = FatigueDetector(config or Config())
        self.t = 0.0
        self.res = None
        self.history = []

    def run(self, seconds, obs):
        for _ in range(int(round(seconds * FPS))):
            o = obs(self.t) if callable(obs) else obs
            self.res = self.det.update(self.t, o)
            self.history.append((self.t, self.res.status))
            self.t += DT
        return self.res

    def calibrate(self):
        self.run(3.5, face())
        assert self.res.status == ALERT, self.res.status
        return self

    def statuses(self):
        return {s for _, s in self.history}


class CalibrationTests(unittest.TestCase):
    def test_calibrates_eye_and_mouth_baselines(self):
        sim = Sim()
        self.assertEqual(sim.run(1.0, face()).status, CALIBRATING)
        sim.run(2.5, face(ear_left=0.32, ear_right=0.28, mar=0.1))
        b = sim.det.baseline
        self.assertAlmostEqual(b.ear_left, 0.32, places=2)
        self.assertAlmostEqual(b.ear_right, 0.28, places=2)
        self.assertAlmostEqual(b.mar, 0.1, places=2)
        # yawn threshold follows the calibrated resting MAR
        self.assertAlmostEqual(sim.run(0.1, face(mar=0.1)).yawn_threshold, 0.45)

    def test_baseline_drift_is_bounded(self):
        sim = Sim().calibrate()
        sim.run(600, face(ear=0.45))  # 10 minutes of wider-open eyes
        self.assertLessEqual(sim.det.baseline.ear_left, OPEN_EAR * 1.15 + 1e-9)


class FaceLostTests(unittest.TestCase):
    """Problem 1: a lost face must not reset the alarm."""

    def test_eyes_closed_then_face_lost_escalates(self):
        sim = Sim().calibrate()
        sim.run(1.0, face(ear=CLOSED_EAR))
        self.assertEqual(sim.res.status, ALERT)
        self.assertTrue(sim.res.closed)
        sim.run(1.0, None)  # head drops out of view
        self.assertEqual(sim.res.status, DROWSY)
        self.assertIn("face lost", sim.res.reason)
        sim.run(10.0, None)  # and it stays escalated for as long as the face is gone
        self.assertEqual(sim.res.status, DROWSY)

    def test_closed_2s_then_face_lost_stays_drowsy(self):
        sim = Sim().calibrate()
        sim.run(2.0, face(ear=CLOSED_EAR))
        self.assertEqual(sim.res.status, DROWSY)
        sim.run(5.0, None)
        self.assertEqual(sim.res.status, DROWSY)
        self.assertNotIn(NO_FACE, {s for t, s in sim.history if t > 3.5})

    def test_tired_then_face_lost_escalates(self):
        sim = Sim().calibrate()
        for _ in range(2):  # two yawns -> TIRED
            sim.run(2.0, face(mar=YAWN_MAR))
            sim.run(1.0, face())
        self.assertEqual(sim.res.status, TIRED)
        sim.run(0.5, None)
        self.assertEqual(sim.res.status, TIRED)  # short grace for a tracking glitch
        sim.run(1.0, None)
        self.assertEqual(sim.res.status, DROWSY)

    def test_alert_face_lost_is_just_no_face(self):
        sim = Sim().calibrate()
        sim.run(0.2, None)
        self.assertEqual(sim.res.status, ALERT)  # brief dropout doesn't flicker
        sim.run(5.0, None)
        self.assertEqual(sim.res.status, NO_FACE)
        self.assertEqual(sim.run(0.2, face()).status, ALERT)

    def test_closure_continues_when_face_returns_still_closed(self):
        sim = Sim().calibrate()
        sim.run(0.5, face(ear=CLOSED_EAR))
        sim.run(0.5, None)
        res = sim.run(0.4, face(ear=CLOSED_EAR))
        self.assertGreater(res.closure, 1.3)


class PerclosTests(unittest.TestCase):
    """Problem 3: PERCLOS is weighted by time, and needs enough data to count."""

    def test_time_weighted_despite_uneven_frame_rate(self):
        det = FatigueDetector()
        t = 0.0
        while t < 3.5:
            det.update(t, face())
            t += DT
        # 20 s: open frames arrive at 30 fps, closed frames at 5 fps, equal time each
        start = t
        while t < start + 20:
            closed = int((t - start) / 0.25) % 2 == 1  # alternate every 0.25 s
            det.update(t, face(ear=CLOSED_EAR if closed else OPEN_EAR))
            t += 0.2 if closed else DT
        perclos, covered = det.perclos(t)
        # frame counting would give ~1/7 (14%); time weighting gives about a third
        self.assertGreater(perclos, 0.25)
        self.assertGreater(covered, 15)

    def test_needs_coverage_before_counting(self):
        sim = Sim().calibrate()
        res = sim.run(3.0, lambda t: face(ear=CLOSED_EAR if (t * 10) % 3 < 1 else OPEN_EAR))
        self.assertFalse(res.perclos_valid)
        self.assertEqual(res.status, ALERT)

    def test_window_does_not_shrink_while_face_missing(self):
        sim = Sim().calibrate()
        sim.run(20, face())
        sim.run(25, None)  # most of the window is now "no data", not a smaller window
        res = sim.run(1.0, face(ear=CLOSED_EAR))
        self.assertFalse(res.perclos_valid)


class HysteresisTests(unittest.TestCase):
    """Problem 4: smoothing, separate close/open thresholds, minimum time per status."""

    def test_noisy_ear_near_threshold_does_not_flicker(self):
        rng = np.random.default_rng(0)
        sim = Sim().calibrate()
        sim.run(30, lambda t: face(ear=OPEN_EAR * (0.68 + rng.normal(0, 0.03))))
        changes = sum(1 for (_, a), (_, b) in zip(sim.history, sim.history[1:]) if a != b)
        self.assertLessEqual(changes, 2)

    def test_status_steps_down_only_after_hold(self):
        cfg = Config()
        sim = Sim(cfg).calibrate()
        sim.run(2.0, face(ear=CLOSED_EAR))
        self.assertEqual(sim.res.status, DROWSY)
        sim.run(cfg.status_min_hold - 0.5, face())
        self.assertEqual(sim.res.status, DROWSY)
        sim.run(1.0, face())
        self.assertEqual(sim.res.status, ALERT)

    def test_one_euro_smooths_jitter_but_follows_steps(self):
        f = OneEuroFilter(1.0, 1.0)
        rng = np.random.default_rng(1)
        out = [f(1.0 + rng.normal(0, 0.05), i * DT) for i in range(60)]
        self.assertLess(np.std(out[30:]), 0.03)
        for i in range(60, 66):
            y = f(0.3, i * DT)
        self.assertLess(y, 0.5)  # within 200 ms of a blink-sized step


class HeadPoseTests(unittest.TestCase):
    """Problem 2: head pose from the matrix; looking down isn't eye closure; nods count."""

    def test_pose_from_matrix(self):
        def rx(a):
            c, s = math.cos(a), math.sin(a)
            return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])

        def ry(a):
            c, s = math.cos(a), math.sin(a)
            return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])

        m = np.eye(4)
        m[:3, :3] = ry(math.radians(-15)) @ rx(math.radians(20))
        pitch, yaw, roll = head_pose_from_matrix(m)
        self.assertAlmostEqual(pitch, 20, places=5)
        self.assertAlmostEqual(yaw, -15, places=5)
        self.assertAlmostEqual(roll, 0, places=5)

    def test_looking_down_with_open_eyes_is_not_closure(self):
        sim = Sim().calibrate()
        # EAR drops when looking down, but the blendshapes say the eyes are open
        res = sim.run(5.0, face(ear=CLOSED_EAR, pitch=25, blink=0.1))
        self.assertEqual(res.eye_source, "blendshape")
        self.assertFalse(res.closed)
        self.assertEqual(res.status, ALERT)

    def test_eyes_really_closed_while_looking_down(self):
        sim = Sim().calibrate()
        res = sim.run(2.0, face(ear=CLOSED_EAR, pitch=25, blink=0.9))
        self.assertEqual(res.status, DROWSY)

    @staticmethod
    def nod(t0):
        """Head falls 25 deg over 0.6 s, then jerks back up over 0.2 s."""
        def pitch(t):
            dt = t - t0
            if 0 <= dt < 0.6:
                return 25 * dt / 0.6
            if 0.6 <= dt < 0.8:
                return 25 * (1 - (dt - 0.6) / 0.2)
            return 0.0
        return pitch

    def test_head_nods_detected(self):
        sim = Sim().calibrate()
        p = self.nod(sim.t + 0.5)
        sim.run(2.0, lambda t: face(pitch=p(t)))
        self.assertEqual(sim.res.nods, 1)
        self.assertEqual(sim.res.status, TIRED)
        p = self.nod(sim.t + 0.5)
        sim.run(2.0, lambda t: face(pitch=p(t)))
        self.assertEqual(sim.res.status, DROWSY)

    def test_slowly_looking_down_is_not_a_nod(self):
        sim = Sim().calibrate()
        t0 = sim.t
        sim.run(8.0, lambda t: face(pitch=min(30, 10 * (t - t0))))  # 10 deg/s, stays down
        sim.run(3.0, face())
        self.assertEqual(sim.res.nods, 0)

    def test_face_lost_while_head_dropping(self):
        sim = Sim().calibrate()
        t0 = sim.t
        sim.run(0.4, lambda t: face(pitch=60 * (t - t0)))  # falling fast...
        sim.run(1.5, None)                                 # ...and out of view
        self.assertEqual(sim.res.status, DROWSY)


class CalibrationExtrasTests(unittest.TestCase):
    """Problem 5: yaw-weighted eyes, yawn masking."""

    def test_turned_head_uses_visible_eye(self):
        sim = Sim().calibrate()
        # head turned 35 deg: far (right) eye looks closed from foreshortening, near eye open
        res = sim.run(3.0, face(yaw=35, ear_left=OPEN_EAR, ear_right=0.05,
                                width_left=45, width_right=15))
        self.assertFalse(res.closed)
        self.assertEqual(res.status, ALERT)

    def test_squint_during_yawn_is_ignored(self):
        sim = Sim().calibrate()
        res = sim.run(3.0, face(ear=CLOSED_EAR, mar=YAWN_MAR))
        self.assertTrue(res.yawning)
        self.assertFalse(res.closed)
        self.assertEqual(res.closure, 0.0)
        self.assertEqual(res.status, ALERT)


class BlinkTests(unittest.TestCase):
    """Problem 6: blink rate, duration and lid speed."""

    def test_blink_metrics(self):
        sim = Sim().calibrate()
        # a 200 ms blink every 3 s for 30 s
        res = sim.run(30, lambda t: face(ear=CLOSED_EAR if (t % 3.0) < 0.2 else OPEN_EAR))
        self.assertAlmostEqual(res.blink_rate, 20, delta=3)
        self.assertAlmostEqual(res.blink_duration, 0.2, delta=0.1)
        self.assertGreater(res.close_speed, 2)   # open-eye fractions per second
        self.assertGreater(res.reopen_speed, 2)
        self.assertEqual(res.status, ALERT)


if __name__ == "__main__":
    unittest.main()
