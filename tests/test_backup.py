import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from codex.bootstrap import bootstrap_data
from codex.services.users import create_user, list_users
from codex.storage.backup import (
    BackupError,
    create_archive,
    create_backup,
    restore_archive,
    verify_archive,
)


class BackupTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.data_dir = Path(self.temporary_directory.name) / "data"
        bootstrap_data(self.data_dir)

    def test_backup_contains_instance_data_but_not_backups_or_lock_files(self):
        create_user(self.data_dir, "Test User")

        backup = create_backup(self.data_dir)

        self.assertEqual(backup.parent, self.data_dir / "backups")
        with zipfile.ZipFile(backup) as archive:
            names = archive.namelist()
        self.assertIn("settings.json", names)
        self.assertIn("point-balances.json", names)
        self.assertIn("users.json", names)
        self.assertIn("users/" + list_users(self.data_dir)[0]["id"] + "/settings.json", names)
        self.assertFalse(any(name.startswith("backups/") for name in names))
        self.assertFalse(any(name.endswith((".lock", ".tmp")) for name in names))

    def test_backup_verification_checks_restoreability_and_corruption(self):
        backup = create_backup(self.data_dir)

        verify_archive(backup)
        backup.write_bytes(b"not a zip archive")
        with self.assertRaises(BackupError):
            verify_archive(backup)

    def test_restore_replaces_data_and_keeps_a_safety_backup(self):
        source_dir = Path(self.temporary_directory.name) / "source"
        bootstrap_data(source_dir)
        create_user(source_dir, "Archive user")
        archive_stream = io.BytesIO()
        create_archive(source_dir, archive_stream)

        create_user(self.data_dir, "Current user")
        previous_backup = create_backup(self.data_dir)
        archive_stream.seek(0)
        safety_backup = restore_archive(self.data_dir, archive_stream)

        self.assertEqual([user["display_name"] for user in list_users(self.data_dir)], ["Archive user"])
        self.assertTrue(safety_backup.is_file())
        self.assertTrue((self.data_dir / "backups" / previous_backup.name).is_file())
        with zipfile.ZipFile(safety_backup) as archive:
            users = json.loads(archive.read("users.json"))
        self.assertEqual(users["users"][0]["display_name"], "Current user")

    def test_restore_accepts_legacy_archive_without_point_balance_document(self):
        source_dir = Path(self.temporary_directory.name) / "legacy-source"
        bootstrap_data(source_dir)
        create_user(source_dir, "Archive user")
        original = io.BytesIO()
        create_archive(source_dir, original)
        original.seek(0)
        legacy = io.BytesIO()
        with zipfile.ZipFile(original) as source, zipfile.ZipFile(
            legacy,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
        ) as destination:
            for name in source.namelist():
                if name != "point-balances.json":
                    destination.writestr(name, source.read(name))
        legacy.seek(0)

        restore_archive(self.data_dir, legacy)

        from codex.storage.json_store import read_json

        self.assertFalse(read_json(self.data_dir / "point-balances.json")["enabled"])

    def test_invalid_archive_does_not_change_live_data(self):
        create_user(self.data_dir, "Keep user")
        invalid_archive = io.BytesIO()
        with zipfile.ZipFile(invalid_archive, mode="w") as archive:
            archive.writestr("../outside.txt", "unsafe")
        invalid_archive.seek(0)

        with self.assertRaises(BackupError):
            restore_archive(self.data_dir, invalid_archive)

        self.assertEqual([user["display_name"] for user in list_users(self.data_dir)], ["Keep user"])
        self.assertFalse((Path(self.temporary_directory.name) / "outside.txt").exists())


if __name__ == "__main__":
    unittest.main()
