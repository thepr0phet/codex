import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from codex.storage import begin_request_cache, end_request_cache
from codex.storage.csv_store import POINTS_LOG_COLUMNS, append_csv_row, read_csv_rows
from codex.storage.json_store import (
    create_json_if_absent,
    read_json,
    update_json,
    write_json,
)
from codex.storage.locking import file_lock


class JsonStoreTestCase(unittest.TestCase):
    def test_write_and_read_json(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "nested" / "settings.json"
            expected = {"schema_version": 1, "name": "CODEX"}

            write_json(path, expected)

            self.assertEqual(read_json(path), expected)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), expected)

    def test_failed_serialization_preserves_existing_file(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "settings.json"
            path.write_text('{"schema_version": 1}\n', encoding="utf-8")

            with self.assertRaises(TypeError):
                write_json(path, {"schema_version": 1, "value": object()})

            self.assertEqual(read_json(path), {"schema_version": 1})
            self.assertEqual(list(path.parent.glob(".settings.json.*.tmp")), [])

    def test_file_lock_serializes_threads(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "shared.json"
            active = 0
            maximum_active = 0
            state_lock = threading.Lock()

            def critical_section():
                nonlocal active, maximum_active
                with file_lock(path):
                    with state_lock:
                        active += 1
                        maximum_active = max(maximum_active, active)
                    time.sleep(0.03)
                    with state_lock:
                        active -= 1

            threads = [threading.Thread(target=critical_section) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

            self.assertEqual(maximum_active, 1)

    def test_read_requires_json_object(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "settings.json"
            path.write_text("[]", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "Expected a JSON object"):
                read_json(path)

    def test_write_requires_schema_version(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "settings.json"

            with self.assertRaisesRegex(ValueError, "schema_version"):
                write_json(path, {"name": "CODEX"})

    def test_create_json_if_absent_does_not_replace_existing_file(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "settings.json"
            original = {"schema_version": 1, "name": "Existing"}
            write_json(path, original)

            created = create_json_if_absent(
                path,
                {"schema_version": 1, "name": "Default"},
            )

            self.assertFalse(created)
            self.assertEqual(read_json(path), original)

    def test_json_updates_are_serialized(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "counter.json"
            write_json(path, {"schema_version": 1, "count": 0})

            def increment():
                for _ in range(10):
                    update_json(
                        path,
                        lambda document: {
                            **document,
                            "count": document["count"] + 1,
                        },
                    )

            threads = [threading.Thread(target=increment) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

            self.assertEqual(read_json(path)["count"], 40)

    def test_json_reads_are_cached_per_request_and_writes_invalidate_cache(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "settings.json"
            write_json(path, {"schema_version": 1, "name": "Before"})
            token = begin_request_cache()
            try:
                with patch(
                    "codex.storage.json_store.file_lock",
                    wraps=file_lock,
                ) as lock:
                    first_read = read_json(path)
                    first_read["name"] = "Changed by caller"
                    self.assertEqual(read_json(path)["name"], "Before")
                    self.assertEqual(lock.call_count, 1)

                    update_json(
                        path,
                        lambda document: {**document, "name": "After"},
                    )

                    self.assertEqual(read_json(path)["name"], "After")
                    self.assertEqual(lock.call_count, 3)
            finally:
                end_request_cache(token)

    def test_csv_reads_are_cached_per_request_and_appends_invalidate_cache(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "points-log.csv"
            row = {column: "" for column in POINTS_LOG_COLUMNS}
            row.update({"row_id": "row-1", "entry_id": "entry-1"})
            token = begin_request_cache()
            try:
                with patch(
                    "codex.storage.csv_store.file_lock",
                    wraps=file_lock,
                ) as lock:
                    first_read = read_csv_rows(path, POINTS_LOG_COLUMNS)
                    first_read.append({"entry_id": "caller-only"})
                    self.assertEqual(read_csv_rows(path, POINTS_LOG_COLUMNS), [])
                    self.assertEqual(lock.call_count, 2)

                    append_csv_row(path, POINTS_LOG_COLUMNS, row)

                    rows = read_csv_rows(path, POINTS_LOG_COLUMNS)
                    self.assertEqual([item["entry_id"] for item in rows], ["entry-1"])
                    self.assertGreater(lock.call_count, 2)
            finally:
                end_request_cache(token)


if __name__ == "__main__":
    unittest.main()
