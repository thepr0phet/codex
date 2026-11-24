import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from codex import create_app


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.data_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.data_directory.cleanup)
        self.app = create_app({"DATA_DIR": self.data_directory.name})
        self.client = self.app.test_client()

    def test_index_returns_dashboard(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"CODEX", response.data)
        self.assertIn(b"class=\"dashboard-sidebar\"", response.data)
        self.assertIn(b"class=\"lists-workspace\"", response.data)
        self.assertNotIn(b"New list", response.data)
        self.assertNotIn(b"Create first list", response.data)
        self.assertNotIn(b"Today", response.data)
        self.assertTrue(self.app.config["SETUP_REQUIRED"])

    def test_host_only_rejects_remote_address(self):
        self.app.config["ACCESS_MODE"] = "host_only"
        response = self.client.get("/", environ_overrides={"REMOTE_ADDR": "192.0.2.10"})

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data, b"Forbidden")

    def test_host_only_accepts_loopback_address(self):
        self.app.config["ACCESS_MODE"] = "host_only"
        response = self.client.get("/", environ_overrides={"REMOTE_ADDR": "127.0.0.1"})

        self.assertEqual(response.status_code, 200)

    def test_allow_list_accepts_exact_ip_and_cidr(self):
        for allowed_ip in ("192.0.2.10", "192.0.2.0/24"):
            with self.subTest(allowed_ip=allowed_ip):
                self.app.config["ACCESS_MODE"] = "allow_list"
                self.app.config["ALLOWED_IPS"] = [allowed_ip]
                response = self.client.get("/", environ_overrides={"REMOTE_ADDR": "192.0.2.10"})

                self.assertEqual(response.status_code, 200)

    def test_allow_list_rejects_address_outside_list(self):
        self.app.config["ACCESS_MODE"] = "allow_list"
        self.app.config["ALLOWED_IPS"] = ["192.0.2.10"]
        response = self.client.get("/", environ_overrides={"REMOTE_ADDR": "198.51.100.20"})

        self.assertEqual(response.status_code, 403)

    def test_allow_list_has_no_entries_by_default(self):
        self.app.config["ACCESS_MODE"] = "allow_list"
        self.app.config["ALLOWED_IPS"] = []
        response = self.client.get("/", environ_overrides={"REMOTE_ADDR": "127.0.0.1"})

        self.assertEqual(response.status_code, 403)

    def test_settings_page_is_visible_and_links_to_preset_gui(self):
        response = self.client.get("/settings")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Register a task type", response.data)
        self.assertIn(b"Quick point preview", response.data)
        self.assertIn(b"Download export", response.data)
        self.assertIn(b"Restore and replace data", response.data)

    def test_dashboard_layout_places_settings_right_and_lists_in_center(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'class="dashboard-sidebar"', response.data)
        self.assertIn(b'class="lists-workspace"', response.data)
        self.assertIn(b'class="settings-link"', response.data)

    def test_preset_gui_can_create_and_remove_a_preset(self):
        create_response = self.client.post(
            "/settings/presets",
            data={
                "name": "Dishes",
                "mode": "formula",
                "usual_minutes": "2",
                "effort_multiplier": "1",
                "variant_name": ["Quick", "Huge"],
                "variant_multiplier": ["1", "3"],
            },
        )

        self.assertEqual(create_response.status_code, 302)
        settings_response = self.client.get("/settings")
        self.assertIn(b"Dishes", settings_response.data)
        self.assertIn(b"Quick", settings_response.data)

        preset_id = None
        from codex.services.presets import list_presets
        preset_id = list_presets(self.app.config["DATA_DIR"])[0]["id"]
        delete_response = self.client.post(
            f"/settings/presets/{preset_id}/delete"
        )
        self.assertEqual(delete_response.status_code, 302)
        after_delete = self.client.get("/settings").data
        self.assertIn(b"No task types registered yet.", after_delete)
        self.assertNotIn(b'class="preset-card"', after_delete)

    def test_settings_gui_edits_presets_and_manages_task_folders(self):
        from codex.services.presets import create_preset, list_folders, list_presets

        preset = create_preset(self.app.config["DATA_DIR"], "Dishes")
        folder_response = self.client.post(
            "/settings/folders",
            data={"name": "Chores"},
        )
        self.assertEqual(folder_response.status_code, 302)

        edit_response = self.client.post(
            f"/settings/presets/{preset['id']}",
            data={
                "name": "Wash dishes",
                "mode": "formula",
                "usual_minutes": "2",
                "effort_multiplier": "1.5",
                "manual_points": "0",
                "section": "Chores",
            },
        )
        self.assertEqual(edit_response.status_code, 302)
        updated = list_presets(self.app.config["DATA_DIR"])[0]
        self.assertEqual(updated["id"], preset["id"])
        self.assertEqual(updated["name"], "Wash dishes")
        self.assertEqual(updated["section"], "Chores")

        rename_response = self.client.post(
            "/settings/folders/rename",
            data={"folder_name": "Chores", "new_name": "Home"},
        )
        self.assertEqual(rename_response.status_code, 302)
        self.assertEqual(list_presets(self.app.config["DATA_DIR"])[0]["section"], "Home")
        self.assertIn("Home", list_folders(self.app.config["DATA_DIR"]))

    def test_log_points_link_is_immediately_before_settings(self):
        markup = self.client.get("/points").get_data(as_text=True)
        log_points_position = markup.index('class="log-points-nav"')
        settings_position = markup.index('class="settings-link"')
        self.assertLess(log_points_position, settings_position)

    def test_real_lists_can_be_deleted_but_all_tasks_cannot(self):
        from codex.services.todo_lists import create_list, list_lists
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Eli")
        todo_list = create_list(self.app.config["DATA_DIR"], user["id"], "House")
        page = self.client.get("/lists").get_data(as_text=True)

        self.assertIn("Delete this list and all its tasks?", page)
        self.assertEqual(page.count("Delete list"), 1)

        response = self.client.post(f"/lists/{todo_list['id']}/delete")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(list_lists(self.app.config["DATA_DIR"], user["id"]), [])
        self.assertEqual(self.client.get(f"/lists/{todo_list['id']}").status_code, 404)

    def test_settings_can_create_and_download_archives(self):
        backup_response = self.client.post("/settings/backup")
        self.assertEqual(backup_response.status_code, 302)
        backups = list((Path(self.app.config["DATA_DIR"]) / "backups").glob("*.zip"))
        self.assertEqual(len(backups), 1)

        export_response = self.client.get("/settings/export")
        self.assertEqual(export_response.status_code, 200)
        self.assertEqual(export_response.mimetype, "application/zip")
        with zipfile.ZipFile(io.BytesIO(export_response.data)) as archive:
            self.assertIn("settings.json", archive.namelist())
            self.assertFalse(any(name.startswith("backups/") for name in archive.namelist()))
        export_response.close()

    def test_restore_route_replaces_data_and_reports_success(self):
        from codex.bootstrap import bootstrap_data
        from codex.services.users import create_user, list_users
        from codex.storage.backup import create_archive

        source_dir = tempfile.TemporaryDirectory()
        self.addCleanup(source_dir.cleanup)
        bootstrap_data(source_dir.name)
        create_user(source_dir.name, "Restored member")
        archive_stream = io.BytesIO()
        create_archive(source_dir.name, archive_stream)
        archive_stream.seek(0)
        create_user(self.app.config["DATA_DIR"], "Current member")

        response = self.client.post(
            "/settings/restore",
            data={"archive": (archive_stream, "codex-export.zip")},
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn("restore=complete", response.headers["Location"])
        self.assertEqual(
            [user["display_name"] for user in list_users(self.app.config["DATA_DIR"])],
            ["Restored member"],
        )
        self.assertTrue(list((Path(self.app.config["DATA_DIR"]) / "backups").glob("codex-safety-backup-*.zip")))

    def test_ip_can_be_assigned_to_a_user_and_is_remembered(self):
        from codex.services.users import create_user, set_ip_user

        eli = create_user(self.app.config["DATA_DIR"], "Eli")
        sam = create_user(self.app.config["DATA_DIR"], "Sam")
        set_ip_user(self.app.config["DATA_DIR"], "127.0.0.1", eli["id"])

        response = self.client.post(
            "/users/select",
            data={"user_id": sam["id"]},
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(response.status_code, 302)

        from codex.storage.json_store import read_json
        settings = read_json(
            f"{self.app.config['DATA_DIR']}/settings.json"
        )
        self.assertEqual(settings["ip_users"]["127.0.0.1"], sam["id"])

    def test_profile_menu_creates_user_and_assigns_current_ip(self):
        response = self.client.post(
            "/users/create",
            data={"display_name": "Household"},
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )

        self.assertEqual(response.status_code, 302)
        from codex.services.users import list_users
        from codex.services.workspace import get_active_user_id
        user = list_users(self.app.config["DATA_DIR"])[0]
        self.assertEqual(
            get_active_user_id(self.app.config["DATA_DIR"], "127.0.0.1"),
            user["id"],
        )

    def test_duplicate_member_name_keeps_user_on_current_gui(self):
        from codex.services.users import create_user

        create_user(self.app.config["DATA_DIR"], "Eli")
        response = self.client.post(
            "/users/create",
            data={"display_name": "Eli", "return_to": "/points"},
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].startswith("/points?member_error="))
        page = self.client.get(response.headers["Location"])
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"already exists", page.data)
        self.assertIn(b"Log Points", page.data)
        self.assertIn(b"<details class=\"profile-switcher\" open>", page.data)

    def test_lists_and_dashboards_have_dedicated_pages(self):
        response = self.client.get("/lists")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"All Tasks", response.data)

        dashboard_response = self.client.get("/dashboards")
        self.assertEqual(dashboard_response.status_code, 200)
        self.assertIn(b"Dashboards", dashboard_response.data)

    def test_points_gui_logs_formula_entry(self):
        from codex.services.presets import create_folder, create_preset
        from codex.services.users import create_user
        from codex.services.points import list_points_entries

        create_user(self.app.config["DATA_DIR"], "Eli")
        create_folder(self.app.config["DATA_DIR"], "Chores")
        preset = create_preset(
            self.app.config["DATA_DIR"],
            "Dishes",
            usual_minutes=2,
            effort_multiplier=2,
            section="Chores",
        )
        response = self.client.post(
            "/points",
            data={
                "preset_id": preset["id"],
                "task_name": "Dishes",
                "time_spent_minutes": "5",
                "manual_points": "0",
            },
        )

        self.assertEqual(response.status_code, 302)
        entry = list_points_entries(self.app.config["DATA_DIR"])[0]
        self.assertEqual(entry["points"], "10")
        self.assertEqual(entry["time_spent_minutes"], "5")
        points_page = self.client.get("/points")
        self.assertIn(b"Chores", points_page.data)
        self.assertIn(b"2.0 usual min", points_page.data)
        self.assertIn(b"2.0 pts/min", points_page.data)
        self.assertIn(b'class="task-button"', points_page.data)
        self.assertIn(b'title="Double-click to log this task"', points_page.data)
        markup = points_page.get_data(as_text=True)
        wall_index = markup.index('class="task-wall"')
        panel_index = markup.index('class="log-details"')
        history_index = markup.index('class="recent-history"')
        panel_end = markup.index("</aside>", panel_index)
        self.assertLess(wall_index, panel_index)
        self.assertLess(panel_index, history_index)
        self.assertLess(panel_end, history_index)
        self.assertIn("<h1>Log Points</h1>", markup)
        self.assertIn(">Log Points</button>", markup)

    def test_latest_logged_entry_is_at_the_bottom_of_recent_history(self):
        from codex.services.points import log_points_entry
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Eli")
        older = log_points_entry(
            self.app.config["DATA_DIR"],
            user_id=user["id"],
            task_name="Older task",
            points=1,
            source="manual",
        )
        latest = log_points_entry(
            self.app.config["DATA_DIR"],
            user_id=user["id"],
            task_name="Latest task",
            points=2,
            source="manual",
        )

        response = self.client.get(f"/points?logged={latest['entry_id']}")

        self.assertEqual(response.status_code, 200)
        markup = response.get_data(as_text=True)
        older_position = markup.index(f'data-entry-id="{older["entry_id"]}"')
        latest_position = markup.index(f'data-entry-id="{latest["entry_id"]}"')
        entry_positions = [
            markup.index(f'data-entry-id="{entry_id}"')
            for entry_id in (older["entry_id"], latest["entry_id"])
        ]
        self.assertLess(older_position, latest_position)
        self.assertEqual(latest_position, max(entry_positions))

    def test_formula_log_blank_minutes_uses_preset_usual_duration(self):
        from codex.services.presets import create_preset
        from codex.services.users import create_user
        from codex.services.points import list_points_entries

        create_user(self.app.config["DATA_DIR"], "Eli")
        preset = create_preset(
            self.app.config["DATA_DIR"],
            "Quick task",
            usual_minutes=3,
            effort_multiplier=2,
        )
        response = self.client.post(
            "/points",
            data={
                "preset_id": preset["id"],
                "task_name": "Quick task",
                "time_spent_minutes": "",
                "manual_points": "0",
            },
        )

        self.assertEqual(response.status_code, 302)
        entry = list_points_entries(self.app.config["DATA_DIR"])[0]
        self.assertEqual(entry["points"], "6")
        self.assertEqual(entry["time_spent_minutes"], "3")


if __name__ == "__main__":
    unittest.main()
