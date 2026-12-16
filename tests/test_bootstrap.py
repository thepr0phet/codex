import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codex.bootstrap import (
    BootstrapError,
    POINT_BALANCES_DEFAULTS,
    PRESETS_DEFAULTS,
    SETTINGS_DEFAULTS,
    USERS_DEFAULTS,
    bootstrap_data,
)

from codex.storage import begin_request_cache, end_request_cache
from codex.storage.csv_store import (
    POINTS_LOG_COLUMNS,
    TASK_OUTCOMES_COLUMNS,
    ensure_csv,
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
        self.assertEqual(
            read_json(self.data_dir / "point-balances.json"),
            POINT_BALANCES_DEFAULTS,
        )
        with (self.data_dir / "points-log.csv").open(encoding="utf-8", newline="") as source:
            self.assertEqual(tuple(next(csv.reader(source))), POINTS_LOG_COLUMNS)
        with (self.data_dir / "task-outcomes.csv").open(encoding="utf-8", newline="") as source:
            self.assertEqual(tuple(next(csv.reader(source))), TASK_OUTCOMES_COLUMNS)

    def test_bootstrap_runs_once_per_request(self):
        token = begin_request_cache()
        try:
            with patch(
                "codex.bootstrap.ensure_csv",
                wraps=ensure_csv,
            ) as ensure:
                first_result = bootstrap_data(self.data_dir)
                second_result = bootstrap_data(self.data_dir)

            self.assertEqual(first_result, second_result)
            self.assertEqual(ensure.call_count, 2)
        finally:
            end_request_cache(token)

    def test_existing_csv_with_unexpected_header_is_not_overwritten(self):
        points_path = self.data_dir / "points-log.csv"
        points_path.parent.mkdir(parents=True)
        points_path.write_text("wrong,header\nexisting,row\n", encoding="utf-8")

        with self.assertRaisesRegex(BootstrapError, "Cannot safely initialize CSV logs"):
            bootstrap_data(self.data_dir)

        self.assertEqual(points_path.read_text(encoding="utf-8"), "wrong,header\nexisting,row\n")

    def test_legacy_task_outcomes_header_migrates_project_and_priority_columns(self):
        from codex.storage.csv_store import LEGACY_TASK_OUTCOMES_COLUMNS

        outcomes_path = self.data_dir / "task-outcomes.csv"
        outcomes_path.parent.mkdir(parents=True)
        with outcomes_path.open("w", encoding="utf-8", newline="") as destination:
            writer = csv.writer(destination)
            writer.writerow(LEGACY_TASK_OUTCOMES_COLUMNS)
            writer.writerow(
                [
                    "row-1",
                    "2026-11-27T12:00:00-05:00",
                    "user-1",
                    "entry-1",
                    "task-1",
                    "Dishes",
                    "completed",
                    "10",
                    "add",
                ]
            )

        bootstrap_data(self.data_dir)

        with outcomes_path.open(encoding="utf-8", newline="") as source:
            reader = csv.DictReader(source)
            self.assertEqual(tuple(reader.fieldnames or ()), TASK_OUTCOMES_COLUMNS)
            rows = list(reader)
        self.assertEqual(rows[0]["project_id"], "")
        self.assertEqual(rows[0]["priority"], "")
        self.assertEqual(rows[0]["task_name"], "Dishes")

    def test_project_task_outcomes_header_migrates_priority_column(self):
        from codex.storage.csv_store import PREVIOUS_TASK_OUTCOMES_COLUMNS

        outcomes_path = self.data_dir / "task-outcomes.csv"
        outcomes_path.parent.mkdir(parents=True)
        with outcomes_path.open("w", encoding="utf-8", newline="") as destination:
            writer = csv.writer(destination)
            writer.writerow(PREVIOUS_TASK_OUTCOMES_COLUMNS)
            writer.writerow(
                [
                    "row-2",
                    "2026-11-27T12:00:00-05:00",
                    "user-1",
                    "entry-2",
                    "task-2",
                    "Laundry",
                    "completed",
                    "project-1",
                    "5",
                    "add",
                ]
            )

        bootstrap_data(self.data_dir)

        with outcomes_path.open(encoding="utf-8", newline="") as source:
            reader = csv.DictReader(source)
            rows = list(reader)
        self.assertEqual(tuple(reader.fieldnames or ()), TASK_OUTCOMES_COLUMNS)
        self.assertEqual(rows[0]["project_id"], "project-1")
        self.assertEqual(rows[0]["priority"], "")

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

    def test_existing_point_balance_settings_are_preserved(self):
        point_balances_path = self.data_dir / "point-balances.json"
        point_balances_path.parent.mkdir(parents=True)
        custom = {**POINT_BALANCES_DEFAULTS, "enabled": True}
        point_balances_path.write_text(json.dumps(custom), encoding="utf-8")

        bootstrap_data(self.data_dir)

        self.assertEqual(read_json(point_balances_path), custom)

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
