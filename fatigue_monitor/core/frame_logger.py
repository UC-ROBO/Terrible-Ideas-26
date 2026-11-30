"""
Per-frame logger: one CSV row per frame with every stage's output and timing.

Stores numbers, never images, so recordings of people stay private by default. Use a
.csv.gz path to compress. Columns are fixed when the file is opened, so every row lines up
even when there is no face (those cells are left empty).

    with FrameLogger("run.csv") as log:
        log.write(record, extra_timings)
"""

import csv
import gzip
from dataclasses import fields

from fatigue_monitor.core.features import FaceObservation, FrameQuality
from fatigue_monitor.core.landmarks import BLENDSHAPE_NAMES
from fatigue_monitor.core.pipeline import STAGES

# Columns taken from FatigueResult, in this order
RESULT_COLUMNS = [
    "status", "reason", "face", "ear", "ratio", "closed", "eye_source", "perclos",
    "perclos_valid", "closure", "longest_closure", "yawn_threshold", "yawning", "yawns",
    "nods", "blink_rate", "blink_duration", "close_speed", "reopen_speed", "pitch", "yaw",
    "roll", "face_lost_for", "baseline_ear",
]
OBS_COLUMNS = [f.name for f in fields(FaceObservation)]
QUALITY_COLUMNS = [f.name for f in fields(FrameQuality)]
OUTPUT_STAGES = ("output", "display")


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, float):
        return f"{v:.6g}"
    return v


class FrameLogger:
    def __init__(self, path, flush_every=30, blendshapes=True):
        self.path = str(path)
        opener = gzip.open if self.path.endswith(".gz") else open
        self._file = opener(self.path, "wt", newline="")
        self._writer = csv.writer(self._file)
        self._blendshapes = BLENDSHAPE_NAMES if blendshapes else []
        self._flush_every = max(1, flush_every)
        self._rows = 0
        self.columns = (
            ["wall_time", "t", "frame"]
            + RESULT_COLUMNS
            + [f"obs_{c}" for c in OBS_COLUMNS]          # raw per-frame features
            + QUALITY_COLUMNS
            + [f"ms_{s}" for s in ("frame_age",) + STAGES + OUTPUT_STAGES]
            + ["ms_total"]
            + [f"bs_{n}" for n in self._blendshapes]
        )
        self._writer.writerow(self.columns)

    def write(self, record, extra_timings=None):
        r, obs, q = record.result, record.obs, record.quality
        timings = dict(record.timings, **(extra_timings or {}))
        total = sum(v for k, v in timings.items() if k != "frame_age")
        bs = record.face.blendshapes if record.face is not None else {}
        row = [f"{record.wall_time:.3f}", f"{record.frame.t:.4f}", record.frame.index]
        row += [_fmt(getattr(r, c)) for c in RESULT_COLUMNS]
        row += [_fmt(getattr(obs, c)) if obs is not None else "" for c in OBS_COLUMNS]
        row += [_fmt(getattr(q, c)) for c in QUALITY_COLUMNS]
        row += [_fmt(timings.get(s)) for s in ("frame_age",) + STAGES + OUTPUT_STAGES]
        row += [_fmt(total)]
        row += [_fmt(bs.get(n)) for n in self._blendshapes]
        self._writer.writerow(row)
        self._rows += 1
        if self._rows % self._flush_every == 0:
            self._file.flush()

    def close(self):
        if not self._file.closed:
            self._file.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
