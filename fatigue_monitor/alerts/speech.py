"""Spoken messages when the status changes (espeak-ng on Linux / the Pi, `say` on macOS)."""

import random
import shutil
import subprocess
import time

from fatigue_monitor.core.fatigue import DROWSY


class Speaker:
    """Speaks a random message from the config when the status changes.

    Runs the OS speech engine as a background process, so the pipeline never pauses
    while it talks. Linux/Pi: espeak-ng (sudo apt install espeak-ng). macOS: built-in `say`.
    """

    def __init__(self, speech_cfg):
        self.cfg = speech_cfg
        self.proc = None
        self.last_message = {}
        self.last_spoken_at = 0.0
        self.engine = self._find_engine()
        if self.engine is None:
            print("No speech engine found - messages will only be printed. "
                  "On the Pi: sudo apt install espeak-ng")

    @staticmethod
    def _find_engine():
        for name in ("espeak-ng", "espeak", "say"):
            if shutil.which(name):
                return name
        return None

    def pick(self, status):
        """Random message for this status, avoiding the one used last time."""
        options = self.cfg.messages.get(status)
        if not options:
            return None
        choices = [m for m in options if m != self.last_message.get(status)] or options
        msg = random.choice(choices)
        self.last_message[status] = msg
        return msg

    def on_status_change(self, status, prev_status):
        if status not in self.cfg.messages:
            return
        now = time.monotonic()
        escalating = status == DROWSY and prev_status != DROWSY
        if not escalating and now - self.last_spoken_at < self.cfg.cooldown:
            return
        msg = self.pick(status)
        if msg:
            self.say(msg)
            self.last_spoken_at = now

    def say(self, text):
        print(f"Speaking: {text}")
        if self.engine is None:
            return
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()  # newer message wins (e.g. DROWSY interrupts TIRED)
        rate = str(self.cfg.rate)
        rate_flag = ["-r", rate] if self.engine == "say" else ["-s", rate]
        try:
            self.proc = subprocess.Popen(
                [self.engine, *rate_flag, text],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError as e:
            print(f"Speech failed: {e}")

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
