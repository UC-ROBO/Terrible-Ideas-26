"""
Serial link from the Raspberry Pi to the Arduino, shared by drowsiness_poc.py and teleop.py.

Protocol (115200 baud, one message per line):
    ALERT | TIRED | DROWSY | NOFACE | CALIBRATING   drowsiness status
    M <left> <right>                                 wheel speeds, -255..255 (negative = reverse)

Status is sent on change and repeated every second as a heartbeat. Drive commands are
repeated every 100 ms; the Arduino stops the motors if they stop arriving, so the robot
halts if this program crashes or the cable is pulled.

All serial I/O (connecting, the 2 s wait for the Arduino to reset, writes and reads) runs
in a background thread, so send() / drive() never block the caller. Never raises if the
Arduino is missing or unplugged - it just keeps trying to reconnect.
"""

import glob
import threading
import time

BAUD = 115200
STATUS_HEARTBEAT = 1.0   # seconds
DRIVE_RESEND = 0.1       # seconds - keep well under the Arduino's DRIVE_TIMEOUT_MS
RECONNECT_EVERY = 3.0    # seconds
RESET_WAIT = 2.0         # most Arduinos reset when the port opens; wait for the bootloader
LOOP_PERIOD = 0.02       # seconds between worker passes


class ArduinoLink:
    def __init__(self, port=None):
        self.port_arg = port
        self.ser = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._status = None          # latest requested status / drive (set by the caller)
        self._drive = None
        self._sent_status, self._sent_status_at = None, 0.0
        self._sent_drive, self._sent_drive_at = None, 0.0
        self._rx = ""
        self._thread = threading.Thread(target=self._run, name="arduino-link", daemon=True)
        self._thread.start()

    @property
    def connected(self):
        return self.ser is not None

    @staticmethod
    def find_port():
        candidates = sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*"))
        return candidates[0] if candidates else None

    # ----- called from the main thread (never blocks)
    def send(self, status):
        """Drowsiness status, e.g. 'TIRED'. Sent on change, repeated as a heartbeat."""
        msg = status.replace(" ", "")  # "NO FACE" -> "NOFACE"
        with self._lock:
            changed = msg != self._status
            self._status = msg
        if changed:
            self._wake.set()

    def drive(self, left, right):
        """Wheel speeds -255..255. Sent immediately on change, otherwise every DRIVE_RESEND."""
        cmd = (max(-255, min(255, int(left))), max(-255, min(255, int(right))))
        with self._lock:
            changed = cmd != self._drive
            self._drive = cmd
        if changed:
            self._wake.set()

    def poll(self):
        """Kept for compatibility: replies are now read and printed by the worker thread."""

    def close(self):
        self._stop.set()
        self._wake.set()
        self._thread.join(timeout=RESET_WAIT + 1.0)
        if self.ser is not None:
            try:
                self.ser.write(b"M 0 0\n")  # stop the motors on the way out
                self.ser.flush()
            except Exception:  # noqa: BLE001
                pass
            self._drop()

    # ----- worker thread
    def _run(self):
        next_retry = 0.0
        while not self._stop.is_set():
            if self.ser is None:
                now = time.monotonic()
                if now >= next_retry:
                    next_retry = now + RECONNECT_EVERY
                    self._connect()
                if self.ser is None:
                    self._stop.wait(0.2)
                    continue
            self._service()
            self._wake.wait(LOOP_PERIOD)
            self._wake.clear()

    def _connect(self):
        import serial  # pyserial

        port = self.port_arg or self.find_port()
        if not port:
            return
        try:
            ser = serial.Serial(port, BAUD, timeout=0, write_timeout=0.5)
        except Exception as e:  # noqa: BLE001
            print(f"\nCouldn't open {port}: {e}")
            return
        if self._stop.wait(RESET_WAIT):  # interruptible, unlike time.sleep()
            ser.close()
            return
        try:
            ser.reset_input_buffer()
        except Exception:  # noqa: BLE001
            ser.close()
            return
        print(f"\nArduino connected on {port}")
        self.ser = ser
        self._rx = ""
        # Force everything to be re-sent after a (re)connect
        self._sent_status = self._sent_drive = None

    def _service(self):
        now = time.monotonic()
        with self._lock:
            status, drive = self._status, self._drive
        if status is not None and (status != self._sent_status
                                   or now - self._sent_status_at >= STATUS_HEARTBEAT):
            if not self._write(status):
                return
            self._sent_status, self._sent_status_at = status, now
        if drive is not None and (drive != self._sent_drive
                                  or now - self._sent_drive_at >= DRIVE_RESEND):
            if not self._write(f"M {drive[0]} {drive[1]}"):
                return
            self._sent_drive, self._sent_drive_at = drive, now
        self._read()

    def _write(self, line):
        try:
            self.ser.write(f"{line}\n".encode())
            return True
        except Exception as e:  # noqa: BLE001
            print(f"\nLost Arduino connection: {e}")
            self._drop()
            return False

    def _read(self):
        """Print anything the Arduino sent back (handy when debugging the sketch)."""
        try:
            data = self.ser.read(self.ser.in_waiting or 0)
        except Exception:  # noqa: BLE001
            self._drop()
            return
        if not data:
            return
        self._rx += data.decode(errors="replace")
        *lines, self._rx = self._rx.split("\n")
        for line in lines:
            if line.strip():
                print(f"\nArduino: {line.strip()}")

    def _drop(self):
        ser, self.ser = self.ser, None
        try:
            ser.close()
        except Exception:  # noqa: BLE001
            pass
