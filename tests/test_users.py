from concurrent.futures import ThreadPoolExecutor
import threading
import tempfile
import unittest
import uuid
from pathlib import Path

from codex.services.users import (
    UserError,
    UserNotFoundError,
    create_user,
    list_users,
    rename_user,
)
from codex.storage.json_store import read_json


class UserServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.data_dir = Path(self.temporary_directory.name) / "data"

    def test_profile_theme_defaults_preserve_existing_settings(self):
        from codex.services.workspace import (
            get_profile_settings,
            set_profile_theme,
        )

        user = create_user(self.data_dir, "Theme Profile")
        settings = get_profile_settings(self.data_dir, user["id"])
        self.assertEqual(settings["theme"]["preset"], "legacy")
        set_profile_theme(
            self.data_dir,
            user["id"],
            preset="coastal",
            custom={
                "background": "#ffffff",
                "surface": "#f8fafc",
                "text": "#111111",
                "muted": "#666666",
                "primary": "#087f8c",
                "accent": "#55c2cb",
                "nav": "#164e63",
                "nav_text": "#ffffff",
                "border": "#bed8dc",
            },
            font="serif",
            button_style="square",
            border_style="dotted",
            border_strength="medium",
        )
        updated = get_profile_settings(self.data_dir, user["id"])
        self.assertEqual(updated["theme"]["preset"], "coastal")
        self.assertEqual(updated["theme"]["font"], "serif")
        self.assertEqual(updated["theme"]["border_style"], "dotted")

    def test_create_user_creates_stable_identity_and_profile(self):
        user = create_user(self.data_dir, "  Test User  ")
        parsed_id = uuid.UUID(user["id"])
        profile_dir = self.data_dir / "users" / user["id"]

        self.assertEqual(parsed_id.version, 4)
        self.assertEqual(user["display_name"], "Test User")
        self.assertEqual(list_users(self.data_dir), [user])
        self.assertTrue((profile_dir / "lists").is_dir())
        self.assertEqual(
            read_json(profile_dir / "settings.json"),
            {"schema_version": 1},
        )
        self.assertEqual(
            read_json(profile_dir / "dashboards.json"),
            {"schema_version": 1},
        )

    def test_display_names_are_case_insensitively_unique(self):
        create_user(self.data_dir, "Test User")

        with self.assertRaisesRegex(UserError, "already exists"):
            create_user(self.data_dir, "test user")

        self.assertEqual(len(list_users(self.data_dir)), 1)

    def test_concurrent_duplicate_creations_only_create_one_user(self):
        barrier = threading.Barrier(2)

        def attempt_create():
            barrier.wait()
            try:
                return create_user(self.data_dir, "Same Name")
            except UserError:
                return None

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: attempt_create(), range(2)))

        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(len(list_users(self.data_dir)), 1)

    def test_rename_keeps_id_and_rejects_duplicate_name(self):
        first = create_user(self.data_dir, "First")
        second = create_user(self.data_dir, "Second")

        renamed = rename_user(self.data_dir, first["id"], "New Name")

        self.assertEqual(renamed["id"], first["id"])
        self.assertEqual(renamed["display_name"], "New Name")
        with self.assertRaisesRegex(UserError, "already exists"):
            rename_user(self.data_dir, first["id"], "second")
        self.assertEqual(
            {user["id"] for user in list_users(self.data_dir)},
            {first["id"], second["id"]},
        )

    def test_empty_name_and_unknown_user_are_rejected(self):
        with self.assertRaisesRegex(UserError, "must not be empty"):
            create_user(self.data_dir, "  ")

        with self.assertRaises(UserNotFoundError):
            rename_user(self.data_dir, str(uuid.uuid4()), "Name")


if __name__ == "__main__":
    unittest.main()
