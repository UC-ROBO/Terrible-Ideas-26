"""
Stage 1 - capture: camera or video file -> Frame (image + timestamp).

    source = open_source("0", camera_cfg)        # camera 0, /dev/videoN, or a video file
    frame = source.read()                        # Frame, or None at the end / on failure
"""

import threading
import time
from dataclasses import dataclass
from pathlib import Path

import cv2


@dataclass
class Frame:
    image: object            # BGR numpy array
    t: float                 # seconds: monotonic clock (camera) or video position (file)
    index: int               # frames read so far, starting at 0
    wait_ms: float = 0.0     # how long read() waited for this frame
    age_ms: float = 0.0      # how old the frame was when read() returned it (camera only)


class CameraSource:
    """Reads the camera in a background thread and keeps only the newest frame.

    CAP_PROP_BUFFERSIZE is ignored by many V4L2 drivers, so reading in the main loop can
    return frames that are several hundred ms old. Draining the camera continuously here
    means the pipeline always gets the latest one, and a slow frame never piles up a queue.
    """

    live = True

    def __init__(self, device, width, height, mirror=True):
        self.cap = cv2.VideoCapture(device)
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if not self.cap.isOpened():
            raise SystemExit(f"Couldn't open camera {device} (try --source 1).")
        self.mirror = mirror
        self.description = f"camera {device}"
        self._cond = threading.Condition()
        self._image, self._t, self._seq, self._read_seq = None, 0.0, 0, 0
        self._index = 0
        self._running = True
        self._thread = threading.Thread(target=self._reader, name="camera", daemon=True)
        self._thread.start()

    def _reader(self):
        while self._running:
            ok, image = self.cap.read()
            t = time.monotonic()
            with self._cond:
                if not ok:
                    self._running = False
                else:
                    self._image, self._t, self._seq = image, t, self._seq + 1
                self._cond.notify_all()

    def read(self, timeout=2.0):
        """Waits for a frame newer than the last one returned. None if the camera stopped."""
        start = time.monotonic()
        with self._cond:
            self._cond.wait_for(lambda: self._seq != self._read_seq or not self._running, timeout)
            if self._seq == self._read_seq:
                return None
            self._read_seq = self._seq
            image, t = self._image, self._t
        now = time.monotonic()
        frame = Frame(image, t, self._index, (now - start) * 1000, (now - t) * 1000)
        self._index += 1
        return frame

    def release(self):
        self._running = False
        self._thread.join(timeout=1.0)
        self.cap.release()


class VideoFileSource:
    """Reads every frame of a recording in order, timestamped by the video, not the clock."""

    live = False

    def __init__(self, path):
        self.cap = cv2.VideoCapture(str(path))
        if not self.cap.isOpened():
            raise SystemExit(f"Couldn't open video file {path}.")
        self.mirror = False
        self.description = str(path)
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 30.0
        self._index = 0

    def read(self):
        start = time.monotonic()
        ok, image = self.cap.read()
        if not ok:
            return None
        t = self.cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
        if t <= 0 and self._index:  # some containers don't report positions
            t = self._index / self.fps
        frame = Frame(image, t, self._index, (time.monotonic() - start) * 1000)
        self._index += 1
        return frame

    def release(self):
        self.cap.release()


def list_cameras(max_index=4):
    """[(label, source)] of cameras worth offering, without opening them.

    On Linux this reads /sys, which names each camera and skips the extra metadata node
    most USB webcams register (index != 0). Elsewhere it offers the first few numbers.
    """
    root = Path("/sys/class/video4linux")
    if root.is_dir():
        cams = []
        for dev in sorted(root.glob("video*"), key=lambda p: int(p.name[5:] or 0)):
            try:
                if (dev / "index").read_text().strip() != "0":
                    continue
                name = (dev / "name").read_text().strip().split(":")[0]
            except OSError:
                continue
            cams.append((name or dev.name, dev.name[5:]))
        return cams
    return [(f"Camera {i}", str(i)) for i in range(max_index)]


def open_source(source, camera_cfg):
    """source: "0", "1", ... (camera number), "/dev/videoN", or a path to a video file."""
    source = str(source)
    if source.isdigit():
        return CameraSource(int(source), camera_cfg.width, camera_cfg.height, camera_cfg.mirror)
    if source.startswith("/dev/video"):
        return CameraSource(source, camera_cfg.width, camera_cfg.height, camera_cfg.mirror)
    if not Path(source).exists():
        raise SystemExit(f"--source {source!r} is neither a camera number nor an existing file.")
    return VideoFileSource(source)
