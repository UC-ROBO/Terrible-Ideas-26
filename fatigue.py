"""
Fatigue decision logic, kept apart from the camera and MediaPipe so it can be unit tested
with made-up sequences and run on recorded video.

    obs = observation_from_landmarks(pts, blendshapes, matrix)   # or None when no face
    result = detector.update(now, obs)                           # -> FatigueResult

`now` is in seconds: wall-clock time for a live camera, the frame's timestamp for a video
file, so replays behave the same as the live run.
"""

import math
from collections import deque
from dataclasses import dataclass, field

import numpy as np

# Face mesh landmark indices, ordered p1..p6 (corner, top, top, corner, bottom, bottom)
RIGHT_EYE = [33, 160, 158, 133, 153, 144]
LEFT_EYE = [362, 385, 387, 263, 373, 380]
MOUTH = [61, 291, 13, 14]  # left corner, right corner, upper inner lip, lower inner lip

# Status names, plus how severe each fatigue level is (used for hysteresis)
ALERT, TIRED, DROWSY = "ALERT", "TIRED", "DROWSY"
NO_FACE, CALIBRATING = "NO FACE", "CALIBRATING"
SEVERITY = {ALERT: 0, TIRED: 1, DROWSY: 2}


@dataclass
class Config:
    # ---- calibration
    calibration_seconds: float = 3.0
    calibration_min_samples: int = 10
    baseline_adapt_tau: float = 120.0     # s; slow drift of the open-eye / mouth / pitch baselines
    baseline_adapt_limit: float = 0.15    # baselines may drift at most +-15% from calibration
    pitch_adapt_limit: float = 10.0       # degrees

    # ---- eye closure (ratios are EAR / your calibrated open-eye EAR)
    close_ratio: float = 0.65             # eyes become "closed" below this...
    open_ratio: float = 0.78              # ...and only count as open again above this
    ear_min_cutoff: float = 1.0           # one-euro filter: Hz of smoothing when the eye is still
    ear_beta: float = 1.0                 # one-euro filter: how fast it follows a quick blink
    max_sample_dt: float = 0.25           # s; longest gap one frame may stand for

    # ---- head pose (degrees, relative to the calibrated pose; + pitch = looking down)
    pitch_sign: float = 1.0               # set to -1 if the HUD shows pitch going negative
                                          # when you look down
    look_down_deg: float = 15.0           # beyond this, EAR is unreliable -> use blendshapes
    yaw_single_eye_deg: float = 25.0      # beyond this, only the eye facing the camera counts
    yaw_max_deg: float = 45.0             # beyond this, neither eye is trusted
    blink_closed: float = 0.55            # blendshape eyeBlink score: closed above...
    blink_open: float = 0.35              # ...open again below

    # ---- PERCLOS
    perclos_window: float = 30.0          # s
    perclos_min_coverage: float = 10.0    # s of usable eye data needed before PERCLOS counts
    perclos_tired: float = 0.15
    perclos_tired_exit: float = 0.11
    perclos_drowsy: float = 0.25
    perclos_drowsy_exit: float = 0.20
    long_closure: float = 1.5             # s of continuous closure -> DROWSY

    # ---- blinks
    blink_window: float = 60.0            # s; rate and mean duration are over this window
    lid_speed_window: float = 0.3         # s; peak lid speed is taken over this long

    # ---- yawns (MAR threshold is calibrated: resting MAR + margin)
    yawn_mar_margin: float = 0.35
    yawn_mar_min: float = 0.45
    yawn_exit_fraction: float = 0.7       # mouth "closes" below 70% of the way to threshold
    yawn_min_duration: float = 1.5        # s
    yawn_mask_tail: float = 0.5           # s after a yawn during which eye closure is ignored
    yawn_window: float = 60.0
    yawns_tired: int = 2

    # ---- head nods: pitch drops quickly, then comes back up
    nod_speed: float = 25.0               # deg/s downward to start a possible nod
    nod_start_deg: float = 5.0
    nod_depth: float = 12.0               # must drop at least this far
    nod_recover_deg: float = 6.0          # ...and come back above this
    nod_max_duration: float = 3.0         # longer than this = looking down, not a nod
    nod_window: float = 60.0
    nods_tired: int = 1
    nods_drowsy: int = 2
    nod_lookback: float = 3.0             # a nod this recent makes a lost face "impaired"

    # ---- face lost / status hysteresis
    no_face_delay: float = 0.5            # s of missing face before showing NO FACE
    face_lost_escalate: float = 1.0       # s of missing face (while impaired) before DROWSY
    status_min_hold: float = 3.0          # s a lower status must persist before stepping down


@dataclass
class FaceObservation:
    """What the detector needs from one frame with a face in it."""
    ear_left: float
    ear_right: float
    width_left: float           # eye corner-to-corner width in pixels (visibility proxy)
    width_right: float
    mar: float
    pitch: float | None = None  # degrees
    yaw: float | None = None
    roll: float | None = None
    blink_left: float | None = None   # blendshape eyeBlinkLeft, 0..1
    blink_right: float | None = None
    jaw_open: float | None = None


@dataclass
class FatigueResult:
    status: str
    reason: str = ""
    face: bool = False
    ear: float | None = None          # raw EAR, weighted across eyes
    ratio: float | None = None        # smoothed EAR / open baseline
    closed: bool = False
    eye_source: str = ""              # "ear", "blendshape" or "masked (...)"
    perclos: float = 0.0
    perclos_valid: bool = False
    closure: float = 0.0              # s of current continuous closure
    longest_closure: float = 0.0      # s, over blink_window
    mar: float | None = None
    yawn_threshold: float | None = None
    yawning: bool = False
    yawns: int = 0
    nods: int = 0
    blink_rate: float = 0.0           # blinks / minute
    blink_duration: float = 0.0       # mean s
    close_speed: float = 0.0          # mean peak lid closing speed, open-eye fractions / s
    reopen_speed: float = 0.0
    pitch: float | None = None        # relative to calibration
    yaw: float | None = None
    roll: float | None = None
    face_lost_for: float = 0.0
    baseline_ear: float | None = None


# --------------------------------------------------------------------------- features

def eye_aspect_ratio(pts, idx):
    p = pts[idx]
    vertical = np.linalg.norm(p[1] - p[5]) + np.linalg.norm(p[2] - p[4])
    horizontal = np.linalg.norm(p[0] - p[3])
    return float(vertical / (2.0 * horizontal)) if horizontal else 0.0


def eye_width(pts, idx):
    return float(np.linalg.norm(pts[idx[0]] - pts[idx[3]]))


def mouth_aspect_ratio(pts):
    left, right, top, bottom = pts[MOUTH]
    width = np.linalg.norm(left - right)
    return float(np.linalg.norm(top - bottom) / width) if width else 0.0


def head_pose_from_matrix(matrix):
    """(pitch, yaw, roll) in degrees from MediaPipe's 4x4 facial transformation matrix.

    The rotation is decomposed as R = Rz(roll) Ry(yaw) Rx(pitch). In MediaPipe's camera
    space (y up, face looking along +z) a positive pitch tips the nose down.
    """
    r = np.asarray(matrix, dtype=float)[:3, :3]
    norms = np.linalg.norm(r, axis=0)
    r = r / np.where(norms == 0, 1, norms)  # strip any scale
    pitch = math.degrees(math.atan2(r[2, 1], r[2, 2]))
    yaw = math.degrees(math.asin(max(-1.0, min(1.0, -r[2, 0]))))
    roll = math.degrees(math.atan2(r[1, 0], r[0, 0]))
    return pitch, yaw, roll


def observation_from_landmarks(pts, blendshapes=None, matrix=None):
    """pts: (478, 2) landmark pixels. blendshapes: {name: score}. matrix: 4x4 or None."""
    blendshapes = blendshapes or {}
    pitch = yaw = roll = None
    if matrix is not None:
        pitch, yaw, roll = head_pose_from_matrix(matrix)
    return FaceObservation(
        ear_left=eye_aspect_ratio(pts, LEFT_EYE),
        ear_right=eye_aspect_ratio(pts, RIGHT_EYE),
        width_left=eye_width(pts, LEFT_EYE),
        width_right=eye_width(pts, RIGHT_EYE),
        mar=mouth_aspect_ratio(pts),
        pitch=pitch, yaw=yaw, roll=roll,
        blink_left=blendshapes.get("eyeBlinkLeft"),
        blink_right=blendshapes.get("eyeBlinkRight"),
        jaw_open=blendshapes.get("jawOpen"),
    )


class OneEuroFilter:
    """Casiez et al. 2012: smooths jitter when the signal is still, follows fast moves."""

    def __init__(self, min_cutoff=1.0, beta=0.0, d_cutoff=1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.reset()

    def reset(self):
        self.x = self.dx = self.t = None

    @staticmethod
    def _alpha(dt, cutoff):
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, x, t):
        if self.t is None:
            self.x, self.dx, self.t = x, 0.0, t
            return x
        dt = t - self.t
        if dt <= 0:
            return self.x
        dx = (x - self.x) / dt
        a_d = self._alpha(dt, self.d_cutoff)
        self.dx = a_d * dx + (1 - a_d) * self.dx
        a = self._alpha(dt, self.min_cutoff + self.beta * abs(self.dx))
        self.x = a * x + (1 - a) * self.x
        self.t = t
        return self.x


# --------------------------------------------------------------------------- detector

class _TimeWindow:
    """Sliding window of (t, dt, closed) samples with running totals, O(1) per frame."""

    def __init__(self, window):
        self.window = window
        self.samples = deque()
        self.covered = self.closed = 0.0

    def add(self, t, dt, closed):
        self.samples.append((t, dt, closed))
        self.covered += dt
        self.closed += dt if closed else 0.0

    def trim(self, now):
        while self.samples and now - self.samples[0][0] > self.window:
            _, dt, closed = self.samples.popleft()
            self.covered -= dt
            self.closed -= dt if closed else 0.0
        if not self.samples:  # clear float drift
            self.covered = self.closed = 0.0

    def fraction(self):
        return max(0.0, self.closed) / self.covered if self.covered > 1e-9 else 0.0


@dataclass
class _Baseline:
    ear_left: float
    ear_right: float
    mar: float
    pitch: float | None
    yaw: float | None
    initial: tuple = field(default=())

    def __post_init__(self):
        self.initial = (self.ear_left, self.ear_right, self.mar, self.pitch)


class FatigueDetector:
    def __init__(self, config=None):
        self.cfg = config or Config()
        self.reset()

    # ----- state
    def reset(self):
        """Forget everything, including calibration (the 'c' key)."""
        self.baseline = None
        self.calib = []          # FaceObservation
        self.calib_start = None
        self._reset_tracking()
        self.status, self.reason = CALIBRATING, ""
        self.status_since = None

    def _reset_tracking(self):
        cfg = self.cfg
        self.last_t = None
        self.ratio_filter = OneEuroFilter(cfg.ear_min_cutoff, cfg.ear_beta)
        self.pitch_filter = OneEuroFilter(1.5, 0.05)
        self.prev_raw_ratio = self.prev_raw_t = None
        self.ratio_slopes = deque()      # (t, d ratio / dt) over lid_speed_window
        self.prev_pitch = self.prev_pitch_t = None
        self.pitch_velocity = 0.0
        # Only frames where the eyes could be judged; dt = the time each one stood for
        self.perclos_win = _TimeWindow(cfg.perclos_window)
        self.observed_win = _TimeWindow(cfg.blink_window)
        self.closed = False
        self.closed_since = None
        self.blink_start = self.blink_close_speed = None
        self.blinks = deque()            # (t, duration, close_speed, reopen_speed)
        self.closures = deque()          # (t, duration) for every closure, incl. long ones
        self.mouth_open = False
        self.yawn_since = None
        self.mask_until = -math.inf      # eye closure ignored until then (yawning)
        self.yawn_times = deque()
        self.nod_start = self.nod_peak = None
        self.nod_times = deque()
        self.lost_since = None
        self.lost_impaired = ""          # why a lost face counts as impaired ("" = it doesn't)
        self.downgrade_since = None

    # ----- main entry
    def update(self, now, obs):
        cfg = self.cfg
        dt = 0.0 if self.last_t is None else max(0.0, min(now - self.last_t, cfg.max_sample_dt))
        self.last_t = now
        self._trim(now)

        if self.baseline is None:
            return self._calibrate(now, obs)

        if obs is None:
            return self._no_face(now)

        if self.lost_since is not None:  # face is back
            # If the eyes were closed when it was lost, closed_since is still running:
            # _eyes() below either continues that closure or ends it as they're seen open.
            self.lost_since = None
            self.lost_impaired = ""

        res = FatigueResult(status=self.status, face=True)
        rel_pitch, rel_yaw = self._head_pose(now, obs, dt, res)
        self._mouth(now, obs, res)
        self._eyes(now, obs, dt, rel_pitch, rel_yaw, res)
        self._adapt_baseline(obs, dt, rel_pitch, res)
        candidate, reason = self._candidate(now)
        self._set_status(now, candidate, reason)
        return self._fill(now, res)

    # ----- calibration
    def _calibrate(self, now, obs):
        cfg = self.cfg
        if obs is not None:
            self.calib_start = self.calib_start if self.calib_start is not None else now
            self.calib.append(obs)
            if (now - self.calib_start >= cfg.calibration_seconds
                    and len(self.calib) >= cfg.calibration_min_samples):
                med = lambda xs: float(np.median(xs)) if xs else None  # noqa: E731
                poses = [o for o in self.calib if o.pitch is not None]
                self.baseline = _Baseline(
                    ear_left=med([o.ear_left for o in self.calib]),
                    ear_right=med([o.ear_right for o in self.calib]),
                    mar=med([o.mar for o in self.calib]),
                    pitch=med([o.pitch * cfg.pitch_sign for o in poses]),
                    yaw=med([o.yaw for o in poses]),
                )
                self.status, self.status_since = ALERT, now
        return FatigueResult(status=CALIBRATING, face=obs is not None,
                             ear=None if obs is None else (obs.ear_left + obs.ear_right) / 2,
                             mar=None if obs is None else obs.mar)

    # ----- face missing
    def _no_face(self, now):
        cfg = self.cfg
        if self.lost_since is None:
            self.lost_since = now
            recent_nod = self.nod_times and now - self.nod_times[-1] <= cfg.nod_lookback
            if self.closed:
                self.lost_impaired = "eyes were closed"
            elif self.nod_start is not None:
                self.lost_impaired = "head was dropping"
            elif recent_nod:
                self.lost_impaired = "after a head nod"
            elif SEVERITY.get(self.status, 0) >= SEVERITY[TIRED]:
                self.lost_impaired = f"was {self.status}"
            # Stop yawn / nod tracking; keep closed_since if the eyes were closed, so a
            # head that drops out of view mid-closure keeps counting towards LONG_CLOSURE.
            self.yawn_since = None
            self.mouth_open = False
            self.nod_start = None
            self.ratio_filter.reset()
            self.pitch_filter.reset()
            self.prev_raw_ratio = self.prev_pitch = None
            self.pitch_velocity = 0.0
            self.ratio_slopes.clear()
            if not self.closed:
                self.closed_since = None

        lost_for = now - self.lost_since
        closure = now - self.closed_since if self.closed_since is not None else 0.0
        if self.lost_impaired:
            if closure >= cfg.long_closure or lost_for >= cfg.face_lost_escalate:
                self._force(now, DROWSY, f"face lost - {self.lost_impaired}")
            # else: keep the current status during the short grace period
        elif lost_for >= cfg.no_face_delay:
            self._force(now, NO_FACE, "")
        res = FatigueResult(status=self.status, reason=self.reason, face=False)
        return self._fill(now, res)

    # ----- head pose and nods
    def _head_pose(self, now, obs, dt, res):
        cfg, base = self.cfg, self.baseline
        if obs.pitch is None or base.pitch is None:
            return None, None
        pitch = self.pitch_filter(obs.pitch * cfg.pitch_sign, now)
        rel_pitch = pitch - base.pitch
        rel_yaw = obs.yaw - base.yaw
        res.pitch, res.yaw, res.roll = rel_pitch, rel_yaw, obs.roll
        if self.prev_pitch is not None and now > self.prev_pitch_t:
            self.pitch_velocity = (pitch - self.prev_pitch) / (now - self.prev_pitch_t)
        self.prev_pitch, self.prev_pitch_t = pitch, now

        if self.nod_start is None:
            if self.pitch_velocity >= cfg.nod_speed and rel_pitch >= cfg.nod_start_deg:
                self.nod_start, self.nod_peak = now, rel_pitch
        else:
            self.nod_peak = max(self.nod_peak, rel_pitch)
            if rel_pitch <= cfg.nod_recover_deg:
                if self.nod_peak >= cfg.nod_depth and now - self.nod_start <= cfg.nod_max_duration:
                    self.nod_times.append(now)
                self.nod_start = None
            elif now - self.nod_start > cfg.nod_max_duration:
                self.nod_start = None  # stayed down: looking down, not nodding
        return rel_pitch, rel_yaw

    # ----- mouth and yawns
    def _mouth(self, now, obs, res):
        cfg, base = self.cfg, self.baseline
        threshold = max(cfg.yawn_mar_min, base.mar + cfg.yawn_mar_margin)
        exit_threshold = base.mar + (threshold - base.mar) * cfg.yawn_exit_fraction
        if self.mouth_open:
            self.mouth_open = obs.mar > exit_threshold
        else:
            self.mouth_open = obs.mar > threshold
        if self.mouth_open:
            self.yawn_since = self.yawn_since if self.yawn_since is not None else now
            self.mask_until = now + cfg.yawn_mask_tail
        elif self.yawn_since is not None:
            if now - self.yawn_since >= cfg.yawn_min_duration:
                self.yawn_times.append(now)
            self.yawn_since = None
        res.mar, res.yawn_threshold, res.yawning = obs.mar, threshold, self.mouth_open

    # ----- eyes
    def _eyes(self, now, obs, dt, rel_pitch, rel_yaw, res):
        cfg, base = self.cfg, self.baseline
        ratio_l = obs.ear_left / base.ear_left if base.ear_left else 0.0
        ratio_r = obs.ear_right / base.ear_right if base.ear_right else 0.0

        # Weight each eye by how much of it the camera sees. When the head is turned far
        # enough, only trust the eye facing the camera (the wider one in the image).
        if rel_yaw is not None and abs(rel_yaw) >= cfg.yaw_single_eye_deg:
            w_l, w_r = (1.0, 0.0) if obs.width_left >= obs.width_right else (0.0, 1.0)
        else:
            w_l, w_r = obs.width_left ** 2, obs.width_right ** 2
        total = w_l + w_r or 1.0
        raw_ratio = (w_l * ratio_l + w_r * ratio_r) / total
        res.ear = (w_l * obs.ear_left + w_r * obs.ear_right) / total
        ratio = self.ratio_filter(raw_ratio, now)
        res.ratio = ratio

        # Lid speed comes from the unsmoothed ratio (the filter would flatten it)
        if self.prev_raw_ratio is not None and 0 < now - self.prev_raw_t <= cfg.max_sample_dt:
            self.ratio_slopes.append((now, (raw_ratio - self.prev_raw_ratio) / (now - self.prev_raw_t)))
        self.prev_raw_ratio, self.prev_raw_t = raw_ratio, now
        while self.ratio_slopes and now - self.ratio_slopes[0][0] > cfg.lid_speed_window:
            self.ratio_slopes.popleft()

        # Pick the eye-closure source, or decide the eyes can't be judged this frame
        if now < self.mask_until:
            source = "masked (yawn)"
        elif rel_yaw is not None and abs(rel_yaw) >= cfg.yaw_max_deg:
            source = "masked (head turned)"
        elif rel_pitch is not None and rel_pitch >= cfg.look_down_deg:
            have_bs = obs.blink_left is not None and obs.blink_right is not None
            source = "blendshape" if have_bs else "masked (looking down)"
        else:
            source = "ear"
        res.eye_source = source

        if source.startswith("masked"):
            # Squinting during a yawn, or eyes we can't see, must not count as closure
            if self.closed:
                self._eyes_opened(now, None)
            return

        if source == "blendshape":
            score = (w_l * obs.blink_left + w_r * obs.blink_right) / total
            closed = score > (cfg.blink_open if self.closed else cfg.blink_closed)
        else:
            closed = ratio < (cfg.open_ratio if self.closed else cfg.close_ratio)

        if closed and not self.closed:
            self.closed, self.closed_since, self.blink_start = True, now, now
            self.blink_close_speed = max((-s for _, s in self.ratio_slopes), default=0.0)
        elif not closed and self.closed:
            self._eyes_opened(now, max((s for _, s in self.ratio_slopes), default=0.0))
        self.perclos_win.add(now, dt, self.closed)
        self.observed_win.add(now, dt, self.closed)

    def _eyes_opened(self, now, reopen_speed):
        cfg = self.cfg
        if self.closed_since is not None:
            duration = now - self.closed_since
            self.closures.append((now, duration))
            if duration < cfg.long_closure and reopen_speed is not None:
                self.blinks.append((now, duration, self.blink_close_speed or 0.0, reopen_speed))
        self.closed, self.closed_since, self.blink_start = False, None, None

    # ----- slow baseline adaptation (only while clearly open, face on, mouth shut)
    def _adapt_baseline(self, obs, dt, rel_pitch, res):
        cfg, base = self.cfg, self.baseline
        if dt <= 0 or self.closed or self.mouth_open or not res.eye_source == "ear":
            return
        if rel_pitch is not None and abs(rel_pitch) > cfg.look_down_deg / 2:
            return
        a = dt / cfg.baseline_adapt_tau
        lim = cfg.baseline_adapt_limit
        init_l, init_r, init_mar, init_pitch = base.initial

        def drift(cur, target, init):
            return min(init * (1 + lim), max(init * (1 - lim), cur + a * (target - cur)))

        if res.ratio is not None and cfg.open_ratio <= res.ratio <= 1.3:
            base.ear_left = drift(base.ear_left, obs.ear_left, init_l)
            base.ear_right = drift(base.ear_right, obs.ear_right, init_r)
        base.mar = min(init_mar + 0.1, max(init_mar - 0.1, base.mar + a * (obs.mar - base.mar)))
        if rel_pitch is not None and self.nod_start is None:
            new = base.pitch + a * rel_pitch
            base.pitch = min(init_pitch + cfg.pitch_adapt_limit,
                             max(init_pitch - cfg.pitch_adapt_limit, new))

    # ----- decision
    def perclos(self, now):
        """(PERCLOS over the window, seconds of usable data in it). Time-weighted."""
        self.perclos_win.trim(now)
        return self.perclos_win.fraction(), self.perclos_win.covered

    def _candidate(self, now):
        cfg = self.cfg
        level = SEVERITY.get(self.status, 0)
        perclos, covered = self.perclos(now)
        perclos_ok = covered >= cfg.perclos_min_coverage
        closure = now - self.closed_since if self.closed_since is not None else 0.0
        drowsy_thr = cfg.perclos_drowsy_exit if level >= 2 else cfg.perclos_drowsy
        tired_thr = cfg.perclos_tired_exit if level >= 1 else cfg.perclos_tired

        if closure >= cfg.long_closure:
            return DROWSY, f"eyes closed {closure:.1f}s"
        if perclos_ok and perclos >= drowsy_thr:
            return DROWSY, f"PERCLOS {perclos * 100:.0f}%"
        if len(self.nod_times) >= cfg.nods_drowsy:
            return DROWSY, f"{len(self.nod_times)} head nods"
        if perclos_ok and perclos >= tired_thr:
            return TIRED, f"PERCLOS {perclos * 100:.0f}%"
        if len(self.yawn_times) >= cfg.yawns_tired:
            return TIRED, f"{len(self.yawn_times)} yawns"
        if len(self.nod_times) >= cfg.nods_tired:
            return TIRED, "head nod"
        return ALERT, ""

    def _set_status(self, now, candidate, reason):
        """Escalate at once; step down only after the lower level has held for a while."""
        cur = SEVERITY.get(self.status)
        new = SEVERITY[candidate]
        if cur is None or new >= cur:
            self.downgrade_since = None
            if candidate != self.status:
                self._force(now, candidate, reason)
            else:
                self.reason = reason
            return
        if self.downgrade_since is None:
            self.downgrade_since = now
        if now - self.downgrade_since >= self.cfg.status_min_hold:
            self._force(now, candidate, reason)

    def _force(self, now, status, reason):
        if status != self.status:
            self.status_since = now
        self.status, self.reason = status, reason
        self.downgrade_since = None

    # ----- housekeeping
    def _trim(self, now):
        cfg = self.cfg
        self.perclos_win.trim(now)
        self.observed_win.trim(now)
        for q, window in ((self.blinks, cfg.blink_window),
                          (self.closures, cfg.blink_window), (self.yawn_times, cfg.yawn_window),
                          (self.nod_times, cfg.nod_window)):
            while q:
                first = q[0][0] if isinstance(q[0], tuple) else q[0]
                if now - first <= window:
                    break
                q.popleft()

    def _fill(self, now, res):
        cfg = self.cfg
        res.status, res.reason = self.status, self.reason
        res.closed = self.closed
        res.perclos, covered = self.perclos(now)
        res.perclos_valid = covered >= cfg.perclos_min_coverage
        res.closure = now - self.closed_since if self.closed_since is not None else 0.0
        res.longest_closure = max([d for _, d in self.closures] + [res.closure])
        res.yawns, res.nods = len(self.yawn_times), len(self.nod_times)
        res.face_lost_for = now - self.lost_since if self.lost_since is not None else 0.0
        if self.baseline:
            res.baseline_ear = (self.baseline.ear_left + self.baseline.ear_right) / 2

        # Blink rate over the time the eyes were actually observed, not wall-clock time
        observed = self.observed_win.covered
        if self.blinks:
            n = len(self.blinks)
            res.blink_duration = sum(b[1] for b in self.blinks) / n
            res.close_speed = sum(b[2] for b in self.blinks) / n
            res.reopen_speed = sum(b[3] for b in self.blinks) / n
        if observed >= cfg.perclos_min_coverage:
            res.blink_rate = len(self.blinks) / observed * 60.0
        return res
