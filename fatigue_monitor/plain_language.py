"""
Turns a FatigueResult into words and levels a non-technical viewer can read.

No Qt in here, so it can be unit-tested on its own. The widgets only display what these
functions return.
"""

import re
from dataclasses import dataclass

from fatigue_monitor.core.fatigue import ALERT, CALIBRATING, DROWSY, NO_FACE, TIRED

GOOD, WARN, BAD, NEUTRAL = "good", "warn", "bad", "neutral"


@dataclass(frozen=True)
class StatusText:
    title: str        # big word on the status card
    advice: str       # what the driver should do
    level: str        # GOOD / WARN / BAD / NEUTRAL (colour)


STATUS_TEXT = {
    ALERT: StatusText("Alert", "The driver looks awake and focused.", GOOD),
    TIRED: StatusText("Getting tired", "Early signs of tiredness. Plan a break soon.", WARN),
    DROWSY: StatusText("Drowsy", "Pull over safely and take a break.", BAD),
    NO_FACE: StatusText("No driver seen", "Make sure the face is clearly visible to the camera.",
                        NEUTRAL),
    CALIBRATING: StatusText("Learning your face",
                            "Look at the camera with your eyes open and mouth closed.", NEUTRAL),
}

_IMPAIRED = {
    "eyes were closed": "while the eyes were closed",
    "head was dropping": "while the head was dropping",
    "after a head nod": "just after a head nod",
}


def status_text(status):
    return STATUS_TEXT.get(status, StatusText(status.title(), "", NEUTRAL))


def _plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def explain_reason(reason, cfg):
    """The detector's short reason ("PERCLOS 27%") as a sentence. '' when there is none."""
    if not reason:
        return ""
    if m := re.fullmatch(r"eyes closed ([\d.]+)s", reason):
        return f"Eyes have been closed for {float(m[1]):.1f} seconds."
    if m := re.fullmatch(r"PERCLOS (\d+)%", reason):
        return f"Eyes were closed {m[1]}% of the last {cfg.perclos_window:.0f} seconds."
    if m := re.fullmatch(r"(\d+) head nods", reason):
        return f"Head nodded forward {m[1]} times in the last {_window(cfg.nod_window)}."
    if m := re.fullmatch(r"(\d+) yawns", reason):
        return f"Yawned {m[1]} times in the last {_window(cfg.yawn_window)}."
    if reason == "head nod":
        return "Head nodded forward."
    if m := re.fullmatch(r"face lost - (.+)", reason):
        cause = m[1]
        if cause.startswith("was "):
            level = status_text(cause[4:]).title.lower()
            return f"Face went out of view while the driver was {level}."
        return f"Face went out of view {_IMPAIRED.get(cause, cause)}."
    return reason[:1].upper() + reason[1:] + "."


def _window(seconds):
    if seconds % 60 == 0:
        minutes = int(seconds // 60)
        return "minute" if minutes == 1 else f"{minutes} minutes"
    return f"{seconds:.0f} seconds"


def describe(res, cfg):
    """(title, detail, level) for the status card."""
    text = status_text(res.status)
    detail = explain_reason(res.reason, cfg) or text.advice
    if res.status in (TIRED, DROWSY) and res.reason:
        detail = f"{detail} {text.advice}"
    if res.status == CALIBRATING and not res.face:
        detail = "Waiting for a face. " + text.advice
    return text.title, detail, text.level


# --------------------------------------------------------------------------- metric cards

@dataclass(frozen=True)
class Metric:
    key: str
    title: str
    value: str          # big number, already formatted ("--" when unknown)
    unit: str
    hint: str           # one line of plain explanation / context
    level: str
    fraction: float | None = None   # 0..1 for the card's bar; None = no bar


METRIC_ORDER = ("eyes", "perclos", "longest", "blinks", "yawns", "nods")


def metrics(res, cfg):
    """One Metric per card, in METRIC_ORDER."""
    out = {}

    if res.ratio is None:
        out["eyes"] = Metric("eyes", "Eye openness", "--", "%",
                             "Compared with your normal, wide-awake eyes", NEUTRAL)
    else:
        pct = max(0.0, res.ratio)
        level = BAD if res.closed else (WARN if res.ratio < cfg.open_ratio else GOOD)
        hint = "Eyes closed" if res.closed else "Compared with your normal, wide-awake eyes"
        if res.eye_source.startswith("masked"):
            hint, level = "Ignored while yawning", NEUTRAL
        out["eyes"] = Metric("eyes", "Eye openness", f"{min(1.0, pct) * 100:.0f}", "%", hint,
                             level, min(1.0, pct))

    window = f"{cfg.perclos_window:.0f} s"
    if not res.perclos_valid:
        out["perclos"] = Metric("perclos", "Eyes closed (recent)", "--", "%",
                                f"Needs {cfg.perclos_min_coverage:.0f} s of clear view first",
                                NEUTRAL)
    else:
        p = res.perclos
        level = BAD if p >= cfg.perclos_drowsy else WARN if p >= cfg.perclos_tired else GOOD
        out["perclos"] = Metric("perclos", "Eyes closed (recent)", f"{p * 100:.0f}", "%",
                                f"Share of the last {window} with eyes shut", level,
                                min(1.0, p / max(cfg.perclos_drowsy * 1.5, 1e-6)))

    longest = res.longest_closure
    level = (BAD if longest >= cfg.long_closure
             else WARN if longest >= cfg.long_closure / 2 else GOOD)
    out["longest"] = Metric("longest", "Longest eye closure", f"{longest:.1f}", "s",
                            f"In the last {_window(cfg.blink_window)}. "
                            f"Over {cfg.long_closure:g} s is a microsleep",
                            level if res.status != CALIBRATING else NEUTRAL,
                            min(1.0, longest / cfg.long_closure))

    if res.blink_rate <= 0:
        out["blinks"] = Metric("blinks", "Blinks per minute", "--", "/min",
                               "Most people blink 10 to 20 times a minute", NEUTRAL)
    else:
        dur = f", {res.blink_duration * 1000:.0f} ms each" if res.blink_duration else ""
        out["blinks"] = Metric("blinks", "Blinks per minute", f"{res.blink_rate:.0f}", "/min",
                               f"Typical is 10 to 20{dur}", NEUTRAL)

    level = WARN if res.yawns >= cfg.yawns_tired else GOOD
    out["yawns"] = Metric("yawns", "Yawns", str(res.yawns), "",
                          ("Yawning now" if res.yawning
                           else f"In the last {_window(cfg.yawn_window)}"),
                          level if res.status != CALIBRATING else NEUTRAL)

    level = BAD if res.nods >= cfg.nods_drowsy else WARN if res.nods >= cfg.nods_tired else GOOD
    out["nods"] = Metric("nods", "Head nods", str(res.nods), "",
                         f"Head dropping forward, last {_window(cfg.nod_window)}",
                         level if res.status != CALIBRATING else NEUTRAL)

    return [out[k] for k in METRIC_ORDER]


def describe_status(status, reason, cfg):
    """(title, body) for a system notification, e.g. ("Drowsy", "Eyes have been ... break.")."""
    text = status_text(status)
    why = explain_reason(reason, cfg)
    return text.title, f"{why} {text.advice}".strip()


def event_line(status, reason, cfg):
    """One line for the event log when the status changes."""
    title = status_text(status).title
    why = explain_reason(reason, cfg)
    return f"{title}: {why}" if why else title
