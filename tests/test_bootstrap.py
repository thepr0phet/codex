import json
import tempfile
import unittest
from pathlib import Path

from codex.bootstrap import (
    BootstrapError,
    PRESETS_DEFAULTS,
    SETTINGS_DEFAULTS,
    USERS_DEFAULTS,
    bootstrap_data,
)
from codex.storage.json_store import read_json


class BootstrapTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.data_dir = Path(self.temporary_directory.name) / "data"

    def test_creates_directories_and_default_json_files(self):
        setup_required = bootstrap_data(self.data_dir)

        self.assertTrue(setup_required)
        self.assertTrue((self.data_dir / "users").is_dir())
        self.assertTrue((self.data_dir / "uploads").is_dir())
        self.assertTrue((self.data_dir / "backups").is_dir())
        self.assertEqual(read_json(self.data_dir / "settings.json"), SETTINGS_DEFAULTS)
        self.assertEqual(read_json(self.data_dir / "users.json"), USERS_DEFAULTS)
        self.assertEqual(read_json(self.data_dir / "presets.json"), PRESETS_DEFAULTS)
        self.assertFalse((self.data_dir / "points-log.csv").exists())
        self.assertFalse((self.data_dir / "task-outcomes.csv").exists())

    def test_existing_settings_are_preserved(self):
        settings_path = self.data_dir / "settings.json"
        settings_path.parent.mkdir(parents=True)
        custom_settings = {
            **SETTINGS_DEFAULTS,
            "access_mode": "allow_list",
            "allowed_ips": ["192.0.2.1"],
        }
        settings_path.write_text(json.dumps(custom_settings), encoding="utf-8")

        bootstrap_data(self.data_dir)

        self.assertEqual(read_json(settings_path), custom_settings)

    def test_corrupt_existing_file_is_not_recreated(self):
        settings_path = self.data_dir / "settings.json"
        settings_path.parent.mkdir(parents=True)
        settings_path.write_text("{", encoding="utf-8")

        with self.assertRaisesRegex(BootstrapError, "Cannot safely load existing"):
            bootstrap_data(self.data_dir)

        self.assertEqual(settings_path.read_text(encoding="utf-8"), "{")

    def test_invalid_allowed_ip_is_rejected(self):
        settings_path = self.data_dir / "settings.json"
        settings_path.parent.mkdir(parents=True)
        invalid_settings = {
            **SETTINGS_DEFAULTS,
            "access_mode": "allow_list",
            "allowed_ips": ["not-an-ip"],
        }
        settings_path.write_text(json.dumps(invalid_settings), encoding="utf-8")

        with self.assertRaisesRegex(BootstrapError, "Invalid allowed IP or CIDR"):
            bootstrap_data(self.data_dir)


if __name__ == "__main__":
    unittest.main()
