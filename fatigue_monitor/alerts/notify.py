"""
System notifications when the driver becomes TIRED or DROWSY.

    Linux / Raspberry Pi desktop   notify-send (libnotify; sudo apt install libnotify-bin)
    macOS                          osascript ("display notification")
    Anything else / no daemon      a fallback the caller supplies (the desktop app uses
                                   its tray icon), otherwise notifications are off

When it fires: whenever the status rises to one of `notifications.statuses`. The same status
won't notify again within `cooldown` seconds, except DROWSY, which always does: missing a
second microsleep is worse than a repeated pop-up. Stepping down (DROWSY -> TIRED) is an
improvement, so it never notifies.

The notification command runs as a background process, so a slow notification daemon can
never hold up the pipeline.
"""

import os
import shutil
import subprocess
import sys
import time

from fatigue_monitor.core.fatigue import DROWSY, SEVERITY
from fatigue_monitor.plain_language import describe_status

APP_NAME = "Driver Fatigue Monitor"
BACKENDS = ("auto", "notify-send", "osascript", "qt", "none")


class Notifier:
    def __init__(self, cfg, detector_cfg, fallback=None):
        """cfg: NotificationConfig. fallback: callable(title, body, urgent) or None."""
        if cfg.backend not in BACKENDS:
            raise ValueError(f"notifications.backend must be one of {', '.join(BACKENDS)}, "
                             f"not {cfg.backend!r}")
        unknown = set(cfg.statuses) - set(SEVERITY)
        if unknown:
            raise ValueError(f"notifications.statuses: unknown status {sorted(unknown)} "
                             f"(use {', '.join(SEVERITY)})")
        self.cfg = cfg
        self.detector_cfg = detector_cfg
        self.fallback = fallback
        self.backend = self._pick_backend(cfg.backend)
        self.last_sent = {}          # status -> monotonic time of its last notification
        self._procs = []
        if self.backend is None and cfg.backend != "none":
            print("No way to show system notifications here "
                  "(on Linux: sudo apt install libnotify-bin) - they're off.")

    # ----- choosing how to notify
    def _pick_backend(self, wanted):
        if wanted == "none":
            return None
        if wanted == "qt":
            return "qt" if self.fallback else None
        if wanted in ("notify-send", "osascript"):
            return wanted if shutil.which(wanted) else None
        # auto
        if sys.platform == "darwin" and shutil.which("osascript"):
            return "osascript"
        if sys.platform.startswith("linux") and shutil.which("notify-send") and _has_desktop():
            return "notify-send"
        return "qt" if self.fallback else None

    @property
    def available(self):
        return self.backend is not None

    # ----- deciding when
    def should_notify(self, status, prev_status, now):
        if status not in self.cfg.statuses:
            return False
        if SEVERITY.get(status, 0) <= SEVERITY.get(prev_status, 0):
            return False                                  # same or lower: not a new warning
        if status == DROWSY:
            return True
        last = self.last_sent.get(status)
        return last is None or now - last >= self.cfg.cooldown

    def on_status_change(self, status, prev_status, reason="", now=None):
        """Call on every status change. Returns True if a notification was sent."""
        now = time.monotonic() if now is None else now
        if not self.available or not self.should_notify(status, prev_status, now):
            return False
        title, body = describe_status(status, reason, self.detector_cfg)
        self.last_sent[status] = now
        self.send(title, body, urgent=status == DROWSY)
        return True

    # ----- showing it
    def send(self, title, body, urgent=False):
        if self.backend == "notify-send":
            cmd = ["notify-send", "--app-name", APP_NAME,
                   "--urgency", "critical" if urgent else "normal",
                   "--icon", "dialog-warning" if urgent else "dialog-information",
                   "--category", "device",
                   # replace the previous pop-up instead of stacking (dunst, notify-osd)
                   "--hint", "string:x-dunst-stack-tag:fatigue-monitor",
                   "--hint", "string:x-canonical-private-synchronous:fatigue-monitor"]
            if not urgent:   # critical ones stay until dismissed on most desktops
                cmd += ["--expire-time", str(int(self.cfg.timeout * 1000))]
            self._run(cmd + [title, body])
        elif self.backend == "osascript":
            sound = ' sound name "Sosumi"' if urgent else ""
            script = (f"display notification {_applescript(body)} with title "
                      f"{_applescript(APP_NAME)} subtitle {_applescript(title)}{sound}")
            self._run(["osascript", "-e", script])
        elif self.backend == "qt" and self.fallback:
            self.fallback(title, body, urgent)

    def _run(self, cmd):
        self._procs = [p for p in self._procs if p.poll() is None]   # reap finished ones
        try:
            self._procs.append(subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                                stderr=subprocess.DEVNULL))
        except OSError as e:
            print(f"Notification failed: {e}")

    def close(self):
        for p in self._procs:
            try:
                p.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                p.kill()
        self._procs = []


def _has_desktop():
    """notify-send needs a desktop session (e.g. not a Pi reached only over SSH)."""
    return any(os.environ.get(v) for v in
               ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"))


def _applescript(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
