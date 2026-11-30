"""Tests for system notifications (no notification is actually shown)."""

import unittest
from unittest import mock

from fatigue_monitor.alerts.notify import Notifier
from fatigue_monitor.alerts.outputs import AlertOutputs
from fatigue_monitor.config import ConfigError, NotificationConfig
from fatigue_monitor.core.fatigue import (ALERT, CALIBRATING, DROWSY, NO_FACE, TIRED,
                                          DetectorConfig, FatigueResult)
from fatigue_monitor.runtime import build_config, build_outputs, parse_args


def make(cfg=None, fallback=None, backend="qt"):
    cfg = cfg or NotificationConfig(backend=backend)
    sent = []
    fallback = fallback or (lambda title, body, urgent: sent.append((title, body, urgent)))
    return Notifier(cfg, DetectorConfig(), fallback), sent


class WhenTest(unittest.TestCase):
    def test_rising_to_tired_or_drowsy_notifies(self):
        n, sent = make()
        self.assertTrue(n.on_status_change(TIRED, ALERT, "2 yawns", now=0))
        self.assertTrue(n.on_status_change(DROWSY, TIRED, "eyes closed 1.6s", now=1))
        self.assertEqual([s[0] for s in sent], ["Getting tired", "Drowsy"])
        self.assertEqual([s[2] for s in sent], [False, True])   # only DROWSY is urgent

    def test_alert_no_face_and_calibrating_never_notify(self):
        n, sent = make()
        for status, prev in ((ALERT, TIRED), (NO_FACE, ALERT), (CALIBRATING, None),
                             (ALERT, CALIBRATING)):
            self.assertFalse(n.on_status_change(status, prev, now=0))
        self.assertEqual(sent, [])

    def test_stepping_down_does_not_notify(self):
        n, sent = make()
        n.on_status_change(DROWSY, ALERT, now=0)
        self.assertFalse(n.on_status_change(TIRED, DROWSY, now=100))
        self.assertEqual(len(sent), 1)

    def test_tired_cooldown(self):
        n, sent = make()
        n.on_status_change(TIRED, ALERT, now=0)
        self.assertFalse(n.on_status_change(TIRED, ALERT, now=30))
        self.assertTrue(n.on_status_change(TIRED, ALERT, now=61))
        self.assertEqual(len(sent), 2)

    def test_drowsy_ignores_cooldown(self):
        n, sent = make()
        n.on_status_change(DROWSY, ALERT, now=0)
        self.assertTrue(n.on_status_change(DROWSY, ALERT, now=5))
        self.assertEqual(len(sent), 2)

    def test_from_no_face_counts_as_rising(self):
        n, _ = make()
        self.assertTrue(n.on_status_change(DROWSY, NO_FACE, "face lost - eyes were closed",
                                           now=0))

    def test_statuses_setting(self):
        n, sent = make(NotificationConfig(backend="qt", statuses=["DROWSY"]))
        self.assertFalse(n.on_status_change(TIRED, ALERT, now=0))
        self.assertTrue(n.on_status_change(DROWSY, TIRED, now=1))

    def test_text_is_plain_language(self):
        n, sent = make()
        n.on_status_change(DROWSY, ALERT, "PERCLOS 30%", now=0)
        title, body, _ = sent[0]
        self.assertEqual(title, "Drowsy")
        self.assertIn("closed 30% of the last 30 seconds", body)
        self.assertIn("Pull over", body)
        self.assertNotIn("PERCLOS", body)


class BackendTest(unittest.TestCase):
    def test_none_backend_sends_nothing(self):
        n, sent = make(backend="none")
        self.assertFalse(n.available)
        self.assertFalse(n.on_status_change(DROWSY, ALERT, now=0))
        self.assertEqual(sent, [])

    def test_qt_without_fallback_is_unavailable(self):
        n = Notifier(NotificationConfig(backend="qt"), DetectorConfig())
        self.assertFalse(n.available)

    def test_auto_uses_fallback_without_a_notification_command(self):
        with mock.patch("fatigue_monitor.alerts.notify.shutil.which", return_value=None):
            n, sent = make(backend="auto")
        self.assertEqual(n.backend, "qt")
        n.on_status_change(TIRED, ALERT, now=0)
        self.assertEqual(len(sent), 1)

    def test_notify_send_command(self):
        with mock.patch("fatigue_monitor.alerts.notify.shutil.which", return_value="/x"):
            n = Notifier(NotificationConfig(backend="notify-send", timeout=7),
                         DetectorConfig())
        with mock.patch.object(n, "_run") as run:
            n.on_status_change(TIRED, ALERT, "2 yawns", now=0)
            n.on_status_change(DROWSY, TIRED, "eyes closed 2.0s", now=1)
        tired, drowsy = (c.args[0] for c in run.call_args_list)
        self.assertEqual(tired[0], "notify-send")
        self.assertIn("normal", tired)
        self.assertIn("7000", tired)                     # TIRED expires
        self.assertEqual(tired[-2], "Getting tired")
        self.assertIn("critical", drowsy)
        self.assertNotIn("--expire-time", drowsy)        # DROWSY stays until dismissed

    def test_osascript_escapes_quotes(self):
        with mock.patch("fatigue_monitor.alerts.notify.shutil.which", return_value="/x"):
            n = Notifier(NotificationConfig(backend="osascript"), DetectorConfig())
        with mock.patch.object(n, "_run") as run:
            n.send('Say "hi"', 'back\\slash', urgent=True)
        script = run.call_args.args[0][2]
        self.assertIn('subtitle "Say \\"hi\\""', script)
        self.assertIn('"back\\\\slash"', script)
        self.assertIn("sound name", script)

    def test_bad_settings_rejected(self):
        with self.assertRaises(ValueError):
            Notifier(NotificationConfig(backend="pigeon"), DetectorConfig())
        with self.assertRaises(ValueError):
            Notifier(NotificationConfig(statuses=["SLEEPY"]), DetectorConfig())


class WiringTest(unittest.TestCase):
    def test_alert_outputs_notify_on_change_only(self):
        n, sent = make()
        alerts = AlertOutputs(notifier=n)
        with mock.patch("builtins.print"):
            for status in (CALIBRATING, ALERT, TIRED, TIRED, TIRED, DROWSY, DROWSY):
                alerts.update(FatigueResult(status=status))
        self.assertEqual([s[0] for s in sent], ["Getting tired", "Drowsy"])

    def test_no_notify_flag_and_bad_backend(self):
        args = parse_args(["--no-serial", "--no-tts", "--no-notify"])
        cfg = build_config(args)
        self.assertFalse(cfg.notifications.enabled)
        self.assertIsNone(build_outputs(cfg, args).notifier)
        cfg.notifications.enabled, cfg.notifications.backend = True, "pigeon"
        with self.assertRaises(ConfigError):
            build_outputs(cfg, args)

    def test_drive_needs_serial(self):
        with self.assertRaises(ConfigError):
            build_config(parse_args(["--no-serial", "--drive"]))


if __name__ == "__main__":
    unittest.main()
