"""
Stage 5 - outputs: what happens with each FatigueResult.

AlertOutputs sends the status to the Arduino (serial) on every frame, and on each change
prints a console line, speaks (speech.py) and raises a system notification (notify.py).
It only reads the result; nothing here feeds back into the earlier stages.
"""

import time


class AlertOutputs:
    """Sends the status to the Arduino; prints, speaks and notifies when it changes."""

    def __init__(self, arduino=None, speaker=None, teleop=None, notifier=None):
        self.arduino = arduino
        self.speaker = speaker
        self.teleop = teleop
        self.notifier = notifier
        self.prev_status = None

    def update(self, res):
        if self.arduino:
            self.arduino.send(res.status)
            if self.teleop:
                self.arduino.drive(*self.teleop.wheel_speeds())
        if res.status != self.prev_status:
            why = f" - {res.reason}" if res.reason else ""
            print(f"{time.strftime('%H:%M:%S')}  {res.status}{why}"
                  f"  (PERCLOS {res.perclos * 100:.0f}%, yawns {res.yawns},"
                  f" nods {res.nods}, blinks {res.blink_rate:.0f}/min)")
            if self.speaker:
                self.speaker.on_status_change(res.status, self.prev_status)
            if self.notifier:
                self.notifier.on_status_change(res.status, self.prev_status, res.reason)
            self.prev_status = res.status

    def close(self):
        if self.teleop:
            self.teleop.close()  # restores the terminal
        if self.arduino:  # close() also sends a stop to the motors
            self.arduino.close()
        if self.speaker:
            self.speaker.close()
        if self.notifier:
            self.notifier.close()
