import tempfile
import unittest
from pathlib import Path

from codex.bootstrap import bootstrap_data
from codex.services.points import (
    PointsError,
    delete_points_entry,
    edit_points_entry,
    list_points_entries,
    log_points_entry,
)


class PointsServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.data_dir = Path(self.temporary_directory.name) / "data"
        bootstrap_data(self.data_dir)

    def test_log_entry_uses_eastern_timestamp_and_unique_ids(self):
        first = log_points_entry(
            self.data_dir,
            user_id="user-1",
            task_name="Dishes",
            points=12,
            source="preset",
            time_spent_minutes=6,
        )
        second = log_points_entry(
            self.data_dir,
            user_id="user-1",
            task_name="Custom",
            points=3,
            source="manual",
        )

        self.assertNotEqual(first["entry_id"], second["entry_id"])
        self.assertNotEqual(first["row_id"], second["row_id"])
        self.assertRegex(first["timestamp_et"], r"-0[45]:00$")
        self.assertEqual(len(list_points_entries(self.data_dir)), 2)

    def test_edits_and_deletes_append_revisions(self):
        original = log_points_entry(
            self.data_dir,
            user_id="user-1",
            task_name="Read",
            points=2,
            source="manual",
        )

        edited = edit_points_entry(
            self.data_dir,
            original["entry_id"],
            user_id="user-1",
            task_name="Read book",
            points=5,
            time_spent_minutes=10,
        )
        self.assertEqual(edited["action"], "edit")
        current = list_points_entries(self.data_dir)
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]["task_name"], "Read book")
        self.assertEqual(current[0]["points"], "5")

        deleted = delete_points_entry(
            self.data_dir,
            original["entry_id"],
            user_id="user-1",
        )
        self.assertEqual(deleted["action"], "delete")
        self.assertEqual(list_points_entries(self.data_dir), [])

    def test_users_cannot_edit_other_users_entries(self):
        original = log_points_entry(
            self.data_dir,
            user_id="user-1",
            task_name="Read",
            points=2,
            source="manual",
        )

        with self.assertRaisesRegex(PointsError, "another user's"):
            edit_points_entry(
                self.data_dir,
                original["entry_id"],
                user_id="user-2",
                task_name="Changed",
                points=3,
            )


if __name__ == "__main__":
    unittest.main()
