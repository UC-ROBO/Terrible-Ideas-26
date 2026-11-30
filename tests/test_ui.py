"""Tests for the desktop app: the plain-language layer (no Qt) and, if PySide6 is installed,
that the window builds and shows results without a camera."""

import os
import unittest

from fatigue_monitor.core.fatigue import ALERT, CALIBRATING, DROWSY, NO_FACE, TIRED, DetectorConfig, FatigueResult
from fatigue_monitor.plain_language import (BAD, GOOD, METRIC_ORDER, NEUTRAL, WARN, describe, event_line,
                               explain_reason, metrics)

CFG = DetectorConfig()


class ExplainReasonTest(unittest.TestCase):
    def test_every_detector_reason_has_a_sentence(self):
        cases = {
            "eyes closed 1.7s": "Eyes have been closed for 1.7 seconds.",
            "PERCLOS 27%": "Eyes were closed 27% of the last 30 seconds.",
            "3 head nods": "Head nodded forward 3 times in the last minute.",
            "2 yawns": "Yawned 2 times in the last minute.",
            "head nod": "Head nodded forward.",
            "face lost - eyes were closed": "Face went out of view while the eyes were closed.",
            "face lost - head was dropping":
                "Face went out of view while the head was dropping.",
            "face lost - after a head nod": "Face went out of view just after a head nod.",
            "face lost - was TIRED":
                "Face went out of view while the driver was getting tired.",
        }
        for reason, sentence in cases.items():
            self.assertEqual(explain_reason(reason, CFG), sentence, reason)

    def test_no_jargon_left_in_explanations(self):
        for reason in ("PERCLOS 30%", "eyes closed 2.0s", "face lost - was DROWSY"):
            text = explain_reason(reason, CFG)
            self.assertNotIn("PERCLOS", text)
            self.assertNotIn("DROWSY", text)

    def test_unknown_reason_passes_through(self):
        self.assertEqual(explain_reason("something new", CFG), "Something new.")
        self.assertEqual(explain_reason("", CFG), "")


class DescribeTest(unittest.TestCase):
    def test_status_titles_and_levels(self):
        expect = {ALERT: GOOD, TIRED: WARN, DROWSY: BAD, NO_FACE: NEUTRAL, CALIBRATING: NEUTRAL}
        for status, level in expect.items():
            title, detail, got = describe(FatigueResult(status=status, face=True), CFG)
            self.assertEqual(got, level, status)
            self.assertTrue(title and detail)

    def test_warning_gives_reason_and_advice(self):
        _, detail, _ = describe(FatigueResult(status=DROWSY, reason="eyes closed 2.0s"), CFG)
        self.assertIn("2.0 seconds", detail)
        self.assertIn("Pull over", detail)

    def test_calibrating_without_face_says_so(self):
        _, detail, _ = describe(FatigueResult(status=CALIBRATING, face=False), CFG)
        self.assertIn("Waiting for a face", detail)

    def test_event_line(self):
        self.assertEqual(event_line(ALERT, "", CFG), "Alert")
        self.assertEqual(event_line(TIRED, "2 yawns", CFG),
                         "Getting tired: Yawned 2 times in the last minute.")


class MetricsTest(unittest.TestCase):
    def by_key(self, res):
        out = metrics(res, CFG)
        self.assertEqual([m.key for m in out], list(METRIC_ORDER))
        return {m.key: m for m in out}

    def test_unknown_values_show_dashes(self):
        m = self.by_key(FatigueResult(status=NO_FACE))
        self.assertEqual(m["eyes"].value, "--")
        self.assertEqual(m["perclos"].value, "--")
        self.assertEqual(m["blinks"].value, "--")

    def test_levels_follow_the_detector_thresholds(self):
        ok = self.by_key(FatigueResult(status=ALERT, ratio=0.95, perclos=0.05,
                                       perclos_valid=True))
        self.assertEqual(ok["eyes"].level, GOOD)
        self.assertEqual(ok["perclos"].level, GOOD)
        tired = self.by_key(FatigueResult(status=TIRED, ratio=0.7, perclos=CFG.perclos_tired,
                                          perclos_valid=True, yawns=CFG.yawns_tired,
                                          nods=CFG.nods_tired))
        self.assertEqual(tired["eyes"].level, WARN)
        self.assertEqual(tired["perclos"].level, WARN)
        self.assertEqual(tired["yawns"].level, WARN)
        self.assertEqual(tired["nods"].level, WARN)
        bad = self.by_key(FatigueResult(status=DROWSY, ratio=0.2, closed=True,
                                        perclos=CFG.perclos_drowsy, perclos_valid=True,
                                        longest_closure=CFG.long_closure, nods=CFG.nods_drowsy))
        for key in ("eyes", "perclos", "longest", "nods"):
            self.assertEqual(bad[key].level, BAD, key)

    def test_eye_openness_caps_at_100(self):
        m = self.by_key(FatigueResult(status=ALERT, ratio=1.15))
        self.assertEqual(m["eyes"].value, "100")
        self.assertEqual(m["eyes"].fraction, 1.0)

    def test_yawn_masked_eyes_are_neutral(self):
        m = self.by_key(FatigueResult(status=ALERT, ratio=0.4, eye_source="masked (yawn)"))
        self.assertEqual(m["eyes"].level, NEUTRAL)


try:
    import PySide6  # noqa: F401
    HAVE_QT = True
except ImportError:
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class WindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def make_window(self):
        from fatigue_monitor.config import AppConfig
        from fatigue_monitor.ui.main_window import MainWindow
        w = MainWindow(AppConfig(), "0", None, None, None, autostart=False)
        self.addCleanup(self.dispose, w)
        return w

    def dispose(self, w):
        """Delete the window now, not at interpreter exit (where Qt teardown order is random)."""
        from PySide6.QtCore import QCoreApplication, QEvent
        w.close()
        w.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def frame(self, status, t, **kw):
        from PySide6.QtGui import QImage
        from fatigue_monitor.ui.worker import UiFrame
        img = QImage(64, 48, QImage.Format.Format_RGB888)
        img.fill(0)
        return UiFrame(img, FatigueResult(status=status, **kw), t)

    def test_results_update_cards_log_and_counts(self):
        w = self.make_window()
        w.on_frame(self.frame(CALIBRATING, 0.0, face=True))
        w.on_frame(self.frame(ALERT, 1.0, face=True, ratio=0.9))
        w.on_frame(self.frame(TIRED, 2.0, face=True, reason="2 yawns", yawns=2))
        w.on_frame(self.frame(DROWSY, 3.0, face=True, reason="eyes closed 1.6s", ratio=0.1,
                              closed=True))
        self.assertEqual(w.status_card.title.text(), "Drowsy")
        self.assertEqual(w.counts, {TIRED: 1, DROWSY: 1})
        self.assertIn("1.6 seconds", w.events.item(0).text())
        self.assertEqual(w.metric_cards["eyes"].value.text(), "10")
        self.assertEqual(len(w.timeline.samples), 4)

    def test_panels_toggle(self):
        w = self.make_window()
        w.info_btn.setChecked(True)
        self.assertIs(w.right.currentWidget(), w.info)
        w.info_btn.setChecked(False)
        w.details_btn.setChecked(True)
        self.assertIs(w.bottom.currentWidget(), w.details_card)


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class WorkerTest(unittest.TestCase):
    def test_bad_source_reports_failure_only(self):
        from fatigue_monitor.config import AppConfig
        from fatigue_monitor.ui.worker import MonitorWorker
        worker = MonitorWorker(AppConfig(), "/no/such/video.mp4")
        failed, finished = [], []
        worker.failed.connect(failed.append)
        worker.finished.connect(finished.append)
        worker.run()                      # synchronous here: fails before any thread work
        self.assertEqual(len(failed), 1)
        self.assertIn("neither a camera", failed[0])
        self.assertEqual(finished, [])


if __name__ == "__main__":
    unittest.main()
