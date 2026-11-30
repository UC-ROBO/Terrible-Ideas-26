"""
All tunables in one place, loaded from config.yaml.

The dataclasses below hold the defaults; config.yaml overrides any of them. Unknown keys
are an error, so a typo in the YAML fails loudly instead of being silently ignored.

    cfg = load_config("config.yaml")     # AppConfig
    cfg.detector.long_closure            # 1.5
"""

from dataclasses import asdict, dataclass, field, fields, is_dataclass
from pathlib import Path

import yaml

from fatigue_monitor.core.fatigue import DetectorConfig

PROJECT_ROOT = Path(__file__).resolve().parent.parent   # the folder holding config.yaml
DEFAULT_PATH = PROJECT_ROOT / "config.yaml"


@dataclass
class ModelConfig:
    path: str = "models/face_landmarker.task"   # relative paths are from the project folder
    url: str = ("https://storage.googleapis.com/mediapipe-models/face_landmarker/"
                "face_landmarker/float16/1/face_landmarker.task")
    min_detection_confidence: float = 0.5
    min_presence_confidence: float = 0.5
    min_tracking_confidence: float = 0.5


@dataclass
class CameraConfig:
    width: int = 640
    height: int = 480
    mirror: bool = True          # flip live camera frames like a mirror (not video files)


@dataclass
class SpeechConfig:
    enabled: bool = True
    rate: int = 160              # words per minute (espeak-ng / say)
    cooldown: float = 5.0        # s; extra guard against repeats
    # One message is picked at random each time the status changes to that state.
    messages: dict = field(default_factory=lambda: {
        "TIRED": ["Have a Redbull.", "YEET.", "Fly, you fool."],
        "DROWSY": ["You need this Redbull.", "Think Fast Chucklenuts.", "You look like hell."],
    })


@dataclass
class NotificationConfig:
    enabled: bool = True
    # A notification pops up when the status rises to one of these
    statuses: list = field(default_factory=lambda: ["TIRED", "DROWSY"])
    cooldown: float = 60.0       # s before the same status notifies again (DROWSY always does)
    timeout: float = 10.0        # s a TIRED notification stays up; DROWSY stays until dismissed
    backend: str = "auto"        # auto, notify-send, osascript, qt (app tray icon), none


@dataclass
class SerialConfig:
    enabled: bool = True
    port: str | None = None      # null = auto-detect /dev/ttyACM* or /dev/ttyUSB*
    baud: int = 115200
    status_heartbeat: float = 1.0
    drive_resend: float = 0.1    # keep well under the Arduino's DRIVE_TIMEOUT_MS
    reconnect_every: float = 3.0
    reset_wait: float = 2.0      # most Arduinos reset when the port opens
    loop_period: float = 0.02


@dataclass
class TeleopConfig:
    default_speed: int = 150     # 0..255 PWM
    speed_step: int = 25
    min_speed: int = 50
    max_speed: int = 255
    turn_scale: float = 0.7      # spin turns at 70% of drive speed
    hold_timeout: float = 0.6    # --hold: stop if no key-repeat arrives for this long


@dataclass
class LoggingConfig:
    path: str | None = None      # per-frame CSV (.csv or .csv.gz); null = off
    flush_every: int = 30        # rows between flushes to disk
    blendshapes: bool = True     # one column per MediaPipe blendshape


@dataclass
class AppConfig:
    model: ModelConfig = field(default_factory=ModelConfig)
    camera: CameraConfig = field(default_factory=CameraConfig)
    detector: DetectorConfig = field(default_factory=DetectorConfig)
    speech: SpeechConfig = field(default_factory=SpeechConfig)
    notifications: NotificationConfig = field(default_factory=NotificationConfig)
    serial: SerialConfig = field(default_factory=SerialConfig)
    teleop: TeleopConfig = field(default_factory=TeleopConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)


class ConfigError(ValueError):
    pass


def _apply(obj, data, where):
    if not isinstance(data, dict):
        raise ConfigError(f"{where or 'config'}: expected a mapping, got {type(data).__name__}")
    known = {f.name for f in fields(obj)}
    for key, value in data.items():
        path = f"{where}.{key}" if where else key
        if key not in known:
            raise ConfigError(f"unknown setting '{path}' (valid: {', '.join(sorted(known))})")
        current = getattr(obj, key)
        if is_dataclass(current):
            _apply(current, value or {}, path)
        else:
            setattr(obj, key, _coerce(current, value, path))


def _coerce(current, value, path):
    """Keep each setting the type of its default (an int is fine where a float is expected)."""
    if value is None or current is None:
        return value
    if isinstance(current, bool):
        if not isinstance(value, bool):
            raise ConfigError(f"{path}: expected true/false, got {value!r}")
        return value
    if isinstance(current, float) and isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(current, int) and isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(current, (str, dict, list)) and isinstance(value, type(current)):
        return value
    raise ConfigError(f"{path}: expected {type(current).__name__}, got {value!r}")


def load_config(path=None):
    """AppConfig with defaults overridden by the YAML at `path` (default: config.yaml).

    A missing default config.yaml just means "all defaults"; a missing explicit path is an error.
    """
    cfg = AppConfig()
    if path is None:
        path = DEFAULT_PATH
        if not path.exists():
            return cfg
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"config file {path} not found")
    with open(path) as f:
        data = yaml.safe_load(f) or {}
    try:
        _apply(cfg, data, "")
    except ConfigError as e:
        raise ConfigError(f"{path}: {e}") from None
    return cfg


def config_to_dict(cfg):
    return asdict(cfg)


def resolve_path(p):
    """Relative paths in the config are from the project folder, not the working directory."""
    p = Path(p).expanduser()
    return p if p.is_absolute() else PROJECT_ROOT / p
