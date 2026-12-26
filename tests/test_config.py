import json
import tempfile
import unittest
from pathlib import Path

from sunshinecloud.config import (
    ApplicationSettings, PlatformConfig, config_from_dict, load_config, write_config,
)
from sunshinecloud.errors import ConfigurationError


class PlatformConfigTests(unittest.TestCase):
    def test_default_configuration_is_versioned(self):
        with tempfile.TemporaryDirectory() as directory:
            config = load_config(Path(directory) / "missing.json")
        self.assertEqual(config.schema_version, 1)
        self.assertEqual(config.log_level, "INFO")
        self.assertEqual(config.applications, {})

    def test_round_trip_versioned_application_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "platform.json"
            config = PlatformConfig(
                log_level="DEBUG",
                applications={"automatic1111": ApplicationSettings(False, "cuda-12.8")},
            )
            write_config(config, path)
            loaded = load_config(path)
            mode = path.stat().st_mode & 0o777
        self.assertEqual(loaded, config)
        self.assertEqual(mode, 0o644)

    def test_schema_version_is_required_and_strict(self):
        with self.assertRaisesRegex(ConfigurationError, "missing required field"):
            config_from_dict({"platform": {}, "applications": {}})
        for value in (0, 2, "1", True, None):
            with self.subTest(version=value):
                with self.assertRaisesRegex(ConfigurationError, "unsupported"):
                    config_from_dict({"schema_version": value})

    def test_unknown_fields_and_invalid_types_are_rejected(self):
        valid = {"schema_version": 1}
        with self.assertRaisesRegex(ConfigurationError, "unknown platform"):
            config_from_dict({**valid, "legacy": True})
        with self.assertRaisesRegex(ConfigurationError, "log_level"):
            config_from_dict({**valid, "platform": {"log_level": "TRACE"}})
        with self.assertRaisesRegex(ConfigurationError, "enabled must be boolean"):
            config_from_dict({**valid, "applications": {"automatic1111": {"enabled": 1}}})
        with self.assertRaisesRegex(ConfigurationError, "valid backend"):
            config_from_dict({**valid, "applications": {"automatic1111": {"compute_backend": "../bad"}}})

    def test_invalid_json_and_symlink_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "platform.json"
            path.write_text("{invalid", encoding="utf-8")
            with self.assertRaisesRegex(ConfigurationError, "invalid JSON"):
                load_config(path)
            target = Path(directory) / "target.json"
            target.write_text(json.dumps({"schema_version": 1}), encoding="utf-8")
            path.unlink()
            path.symlink_to(target)
            with self.assertRaisesRegex(ConfigurationError, "symbolic[- ]link"):
                load_config(path)
            with self.assertRaisesRegex(ConfigurationError, "symbolic[- ]link"):
                write_config(PlatformConfig(), path)

    def test_failed_atomic_write_does_not_replace_previous_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "platform.json"
            original = PlatformConfig(log_level="WARNING")
            write_config(original, path)
            with self.assertRaises(ConfigurationError):
                write_config(PlatformConfig(log_level="TRACE"), path)
            self.assertEqual(load_config(path), original)


    def test_parent_symlink_is_rejected_for_read_and_write(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / "real"
            real.mkdir()
            alias = root / "alias"
            alias.symlink_to(real, target_is_directory=True)
            path = alias / "platform.json"
            with self.assertRaisesRegex(ConfigurationError, "symbolic[- ]link"):
                load_config(path)
            with self.assertRaisesRegex(ConfigurationError, "symbolic[- ]link"):
                write_config(PlatformConfig(), path)

if __name__ == "__main__":
    unittest.main()
