"""Unit tests for config.py and the shipped config.yaml.

    python -m unittest test_config -v
"""

import dataclasses
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

from fatigue_monitor.config import DEFAULT_PATH, AppConfig, ConfigError, load_config


def write_yaml(text):
    f = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False)
    f.write(textwrap.dedent(text))
    f.close()
    return f.name


def leaf_keys(d, prefix=""):
    for k, v in d.items():
        if isinstance(v, dict) and k != "messages":
            yield from leaf_keys(v, f"{prefix}{k}.")
        else:
            yield f"{prefix}{k}"


class ShippedConfigTests(unittest.TestCase):
    def test_shipped_yaml_loads(self):
        load_config(DEFAULT_PATH)  # strict: fails on any unknown or mistyped key

    def test_shipped_yaml_lists_every_setting(self):
        """Every tunable should be visible (and documented) in config.yaml."""
        with open(DEFAULT_PATH) as f:
            in_yaml = set(leaf_keys(yaml.safe_load(f)))
        in_code = set(leaf_keys(dataclasses.asdict(AppConfig())))
        self.assertEqual(in_code - in_yaml, set(), "settings missing from config.yaml")


class LoaderTests(unittest.TestCase):
    def test_partial_override_keeps_other_defaults(self):
        cfg = load_config(write_yaml("""
            detector:
              long_closure: 2      # an int where a float is expected is fine
            camera:
              width: 320
        """))
        self.assertEqual(cfg.detector.long_closure, 2.0)
        self.assertIsInstance(cfg.detector.long_closure, float)
        self.assertEqual(cfg.camera.width, 320)
        self.assertEqual(cfg.camera.height, AppConfig().camera.height)
        self.assertEqual(cfg.detector.close_ratio, AppConfig().detector.close_ratio)

    def test_unknown_key_is_an_error(self):
        with self.assertRaisesRegex(ConfigError, "detector.long_closur"):
            load_config(write_yaml("detector:\n  long_closur: 2\n"))
        with self.assertRaisesRegex(ConfigError, "unknown setting 'detecter'"):
            load_config(write_yaml("detecter: {}\n"))

    def test_wrong_type_is_an_error(self):
        with self.assertRaisesRegex(ConfigError, "camera.width"):
            load_config(write_yaml("camera:\n  width: wide\n"))
        with self.assertRaisesRegex(ConfigError, "speech.enabled"):
            load_config(write_yaml("speech:\n  enabled: 1\n"))

    def test_nullable_settings(self):
        cfg = load_config(write_yaml("serial:\n  port: /dev/ttyACM1\nlogging:\n  path: run.csv\n"))
        self.assertEqual(cfg.serial.port, "/dev/ttyACM1")
        self.assertEqual(cfg.logging.path, "run.csv")

    def test_messages_replaced_wholesale(self):
        cfg = load_config(write_yaml("speech:\n  messages:\n    DROWSY: [Pull over.]\n"))
        self.assertEqual(cfg.speech.messages, {"DROWSY": ["Pull over."]})

    def test_empty_file_and_missing_file(self):
        self.assertEqual(load_config(write_yaml("")), AppConfig())
        with self.assertRaises(ConfigError):
            load_config(Path(tempfile.gettempdir()) / "does-not-exist.yaml")


if __name__ == "__main__":
    unittest.main()
