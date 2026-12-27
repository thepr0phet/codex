import gzip
import io
import re
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from codex import create_app
from codex.services.updates import UpdateCheck, UpdateResult


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.data_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.data_directory.cleanup)
        self.app = create_app({"DATA_DIR": self.data_directory.name})
        self.client = self.app.test_client()

    def test_index_redirects_to_assets(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/assets")
        self.assertTrue(self.app.config["SETUP_REQUIRED"])

    def test_root_loads_assets_for_tailscale_clients(self):
        response = self.client.get(
            "/",
            follow_redirects=True,
            environ_overrides={"REMOTE_ADDR": "100.100.1.3"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Primary navigation", response.data)

    def test_shared_stylesheet_and_select_script_are_versioned(self):
        response = self.client.get("/assets")
        version = self.app.config["STATIC_ASSET_VERSION"].encode()

        self.assertIn(b"/static/css/app.css?v=" + version, response.data)
        self.assertIn(b"/static/js/custom-select.js?v=" + version, response.data)
        self.assertIn(b"/static/js/profile-menu.js?v=" + version, response.data)
        self.assertIn(b"/static/js/in-place-settings.js?v=" + version, response.data)
        self.assertIn(b"/static/js/confirmation-dialog.js?v=" + version, response.data)

    def test_html_is_gzipped_for_clients_that_accept_it(self):
        response = self.client.get(
            "/assets",
            headers={"Accept-Encoding": "gzip"},
        )

        self.assertEqual(response.headers["Content-Encoding"], "gzip")
        self.assertIn("Accept-Encoding", response.headers["Vary"])
        page = gzip.decompress(response.data)
        self.assertLess(len(response.data), len(page))
        self.assertIn(b"Primary navigation", page)

        uncompressed = self.client.get(
            "/assets",
            headers={"Accept-Encoding": "gzip;q=0"},
        )
        self.assertNotEqual(uncompressed.headers.get("Content-Encoding"), "gzip")
        self.assertIn("Accept-Encoding", uncompressed.headers["Vary"])

    def test_storage_cache_is_shared_within_but_not_across_requests(self):
        from codex.storage.json_store import read_json
        from codex.storage.locking import file_lock

        settings_path = Path(self.data_directory.name) / "settings.json"

        def read_settings_twice():
            return {
                "first": read_json(settings_path),
                "second": read_json(settings_path),
            }

        self.app.add_url_rule(
            "/test-storage-cache",
            endpoint="test_storage_cache",
            view_func=read_settings_twice,
        )

        with patch(
            "codex.storage.json_store.file_lock",
            wraps=file_lock,
        ) as lock:
            response = self.client.get("/test-storage-cache")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(lock.call_count, 1)

            response = self.client.get("/test-storage-cache")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(lock.call_count, 2)

    def test_confirmations_use_the_in_app_dialog_not_native_popups(self):
        repository_root = Path(__file__).resolve().parents[1]
        source_files = [
            *repository_root.joinpath("codex", "templates").rglob("*.html"),
            *repository_root.joinpath("codex", "static", "js").rglob("*.js"),
        ]
        native_popup_call = re.compile(r"\b(?:window\.)?(?:alert|confirm|prompt)\s*\(")
        for source_file in source_files:
            with self.subTest(source_file=source_file.name):
                self.assertIsNone(
                    native_popup_call.search(source_file.read_text(encoding="utf-8"))
                )

        from codex.services.users import create_user

        from codex.services.projects import create_project

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        create_project(self.app.config["DATA_DIR"], user["id"], "Work")
        response = self.client.get("/assets")
        self.assertIn(b'id="app-confirmation"', response.data)
        self.assertIn(b'data-confirm-message=', response.data)

    def test_confirmation_dialog_submits_without_invalid_button_submitter(self):
        repository_root = Path(__file__).resolve().parents[1]
        source = repository_root.joinpath(
            "codex",
            "static",
            "js",
            "confirmation-dialog.js",
        ).read_text(encoding="utf-8")

        self.assertIn("form.requestSubmit()", source)
        self.assertNotIn("form.requestSubmit(submitter)", source)

    def test_host_only_rejects_remote_address(self):
        self.app.config["ACCESS_MODE"] = "host_only"
        response = self.client.get("/assets", environ_overrides={"REMOTE_ADDR": "192.0.2.10"})

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data, b"Forbidden")

    def test_host_only_accepts_loopback_address(self):
        self.app.config["ACCESS_MODE"] = "host_only"
        response = self.client.get("/assets", environ_overrides={"REMOTE_ADDR": "127.0.0.1"})

        self.assertEqual(response.status_code, 200)

    def test_internal_mode_accepts_private_and_tailscale_addresses(self):
        self.app.config["ACCESS_MODE"] = "internal"
        for address in (
            "10.1.2.3",
            "172.20.1.3",
            "192.168.1.3",
            "100.100.1.3",
            "fd7a:115c:a1e0::1234",
            "fd12::1",
            "127.0.0.1",
            "::1",
        ):
            with self.subTest(address=address):
                response = self.client.get(
                    "/assets",
                    environ_overrides={"REMOTE_ADDR": address},
                )
                self.assertEqual(response.status_code, 200)

    def test_internal_mode_rejects_public_addresses(self):
        self.app.config["ACCESS_MODE"] = "internal"
        response = self.client.get(
            "/assets",
            environ_overrides={"REMOTE_ADDR": "198.51.100.20"},
        )

        self.assertEqual(response.status_code, 403)

    def test_allow_list_accepts_exact_ip_and_cidr(self):
        for allowed_ip in ("192.0.2.10", "192.0.2.0/24"):
            with self.subTest(allowed_ip=allowed_ip):
                self.app.config["ACCESS_MODE"] = "allow_list"
                self.app.config["ALLOWED_IPS"] = [allowed_ip]
                response = self.client.get("/assets", environ_overrides={"REMOTE_ADDR": "192.0.2.10"})

                self.assertEqual(response.status_code, 200)

    def test_allow_list_rejects_address_outside_list(self):
        self.app.config["ACCESS_MODE"] = "allow_list"
        self.app.config["ALLOWED_IPS"] = ["192.0.2.10"]
        response = self.client.get("/assets", environ_overrides={"REMOTE_ADDR": "198.51.100.20"})

        self.assertEqual(response.status_code, 403)

    def test_allow_list_has_no_entries_by_default(self):
        self.app.config["ACCESS_MODE"] = "allow_list"
        self.app.config["ALLOWED_IPS"] = []
        response = self.client.get("/assets", environ_overrides={"REMOTE_ADDR": "127.0.0.1"})

        self.assertEqual(response.status_code, 403)

    def test_profile_theme_controls_and_rendered_styles_are_present(self):
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Theme User")
        page = self.client.get("/settings?section=themes").get_data(as_text=True)
        self.assertIn('id="theme-settings"', page)
        self.assertIn('name="theme_preset"', page)
        self.assertIn('data-reload-after-save="true"', page)
        self.assertIn('name="theme_button_style"', page)
        self.assertIn('name="theme_border_style"', page)
        self.assertIn('name="custom_border"', page)
        self.assertIn('data-palette=', page)
        self.assertIn("data-font-stack=", page)
        self.assertIn("const palette = JSON.parse(option.dataset.palette)", page)
        self.assertIn("customThemeSelected =\n                                selectedTheme === \"custom\" || selectedTheme.startsWith(\"saved:\")", page)
        self.assertIn("colorControl.value = color", page)
        self.assertIn("customFontControl.hidden = !customThemeSelected", page)
        self.assertIn("customFontSelect.disabled = !customThemeSelected", page)
        self.assertIn('data-font="humanist"', page)
        self.assertIn("buttonStyleControl.hidden = legacyThemeSelected", page)
        self.assertIn("Legacy keeps the original button shapes", page)
        self.assertIn('value="none"', page)
        self.assertIn('value="none" hidden disabled', page)
        for preset in ("legacy", "coastal", "forest", "sunset", "midnight", "custom"):
            self.assertIn(f'value="{preset}"', page)

        response = self.client.post(
            "/settings/theme",
            data={
                "theme_preset": "midnight",
                "custom_background": "#111827",
                "custom_surface": "#1f2937",
                "custom_text": "#f3f4f6",
                "custom_muted": "#aab4c3",
                "custom_primary": "#60a5fa",
                "custom_accent": "#93c5fd",
                "custom_nav": "#0b1220",
                "custom_nav_text": "#f8fafc",
                "custom_border": "#374151",
                "theme_font": "serif",
                "theme_button_style": "pill",
                "theme_border_style": "dashed",
                "theme_border_strength": "strong",
            },
        )
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.location, "/settings?section=themes&saved=theme")
        themed_settings_page = self.client.get(response.location).get_data(as_text=True)
        self.assertIn("--codex-bg:#111827", themed_settings_page)
        rendered = self.client.get("/assets").get_data(as_text=True)
        self.assertIn("--codex-bg:#111827", rendered)
        self.assertIn('--codex-font:"SFMono-Regular", Consolas, "Liberation Mono", monospace', rendered)
        self.assertIn("--codex-nav:#0b1220", rendered)
        self.assertIn("--codex-primary-button-text:#0b1220", rendered)
        self.assertIn("--codex-secondary-button-bg:#374151", rendered)
        self.assertIn("--codex-secondary-button-text:#f3f4f6", rendered)
        self.assertIn("--codex-action-button-bg:#374151", rendered)
        self.assertIn("--codex-action-button-text:#f3f4f6", rendered)
        self.assertIn("--codex-button-radius:999px", rendered)
        self.assertIn("--codex-danger-button-bg:#b91c1c", rendered)
        self.assertIn("--codex-danger-button-text:#ffffff", rendered)
        self.assertIn("--codex-surface:#1f2937", rendered)
        self.assertIn("--codex-text:#f3f4f6", rendered)
        self.assertIn("--codex-muted:#aab4c3", rendered)
        self.assertIn("@import url('/static/css/themes.css?v=", rendered)
        self.assertIn("--codex-card-border:", rendered)
        self.assertIn("3px dashed #374151", rendered)
        theme_css_response = self.client.get("/static/css/themes.css")
        theme_css = theme_css_response.get_data(as_text=True)
        theme_css_response.close()
        self.assertIn(".settings-sidebar {", theme_css)
        self.assertIn("background: var(--codex-nav", theme_css)
        self.assertIn("color: var(--codex-primary-button-text", theme_css)
        self.assertIn("background: var(--codex-secondary-button-bg", theme_css)
        self.assertIn("background: var(--codex-danger-button-bg", theme_css)
        self.assertIn('input[type="text"]', theme_css)
        self.assertIn("textarea::placeholder", theme_css)
        self.assertIn("background: var(--codex-surface", theme_css)
        self.assertIn("color: var(--codex-muted", theme_css)
        self.assertIn("border-radius: var(--codex-button-radius, 8px) !important", theme_css)
        app_css_response = self.client.get("/static/css/app.css")
        app_css = app_css_response.get_data(as_text=True)
        app_css_response.close()
        self.assertIn(".theme-control-grid [hidden]", app_css)
        self.assertIn("accent-color: var(--codex-primary, #2468d3);", app_css)
        self.assertIn(".custom-select-option-swatch", app_css)
        self.assertIn("background: var(--codex-nav, #eef1f4);", app_css)
        self.assertIn(
            '.settings-sidebar-link[aria-current="page"] {\n'
            "    background: var(--codex-primary, #2468d3);",
            app_css,
        )
        self.assertIn(
            ".primary-button {\n"
            "    width: 100%;\n"
            "    border: 0;\n"
            "    background: var(--codex-primary, #2468d3);",
            app_css,
        )

        custom_response = self.client.post(
            "/settings/theme",
            data={
                "theme_preset": "custom",
                "custom_background": "#111827",
                "custom_surface": "#1f2937",
                "custom_text": "#f3f4f6",
                "custom_muted": "#aab4c3",
                "custom_primary": "#60a5fa",
                "custom_accent": "#93c5fd",
                "custom_nav": "#0b1220",
                "custom_nav_text": "#f8fafc",
                "custom_border": "#456789",
                "theme_font": "serif",
                "theme_button_style": "pill",
                "theme_border_style": "solid",
                "theme_border_strength": "medium",
            },
        )
        self.assertEqual(custom_response.status_code, 303)
        custom_page = self.client.get("/assets").get_data(as_text=True)
        self.assertIn('--codex-font:Georgia, "Times New Roman", serif', custom_page)
        self.assertIn("--codex-border-color:#456789", custom_page)
        self.assertIn("2px solid #456789", custom_page)
        custom_settings = self.client.get("/settings?section=themes").get_data(as_text=True)
        self.assertIn('name="theme_font"', custom_settings)
        self.assertIn("Rounded sans-serif", custom_settings)
        self.assertIn('name="custom_background" value="#111827"', custom_settings)

    def test_saved_custom_theme_can_be_applied_and_deleted_from_settings(self):
        from codex.services.users import create_user
        from codex.services.workspace import (
            get_profile_saved_themes,
            get_profile_theme,
        )

        user = create_user(self.app.config["DATA_DIR"], "Saved Theme User")
        theme_data = {
            "theme_action": "save_as",
            "theme_preset": "custom",
            "theme_name": "Aurora",
            "custom_background": "#111827",
            "custom_surface": "#1f2937",
            "custom_text": "#f3f4f6",
            "custom_muted": "#aab4c3",
            "custom_primary": "#60a5fa",
            "custom_accent": "#93c5fd",
            "custom_nav": "#0b1220",
            "custom_nav_text": "#f8fafc",
            "custom_border": "#374151",
            "theme_font": "mono",
            "theme_button_style": "pill",
            "theme_border_style": "dashed",
            "theme_border_strength": "strong",
        }
        response = self.client.post("/settings/theme", data=theme_data)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.location, "/settings?section=themes&saved=theme")

        saved_theme = get_profile_saved_themes(self.app.config["DATA_DIR"], user["id"])[0]
        theme_id = saved_theme["id"]
        page = self.client.get(response.location).get_data(as_text=True)
        self.assertIn(f'value="saved:{theme_id}"', page)
        self.assertIn(">Aurora</option>", page)
        self.assertIn('data-confirm-message="Delete this saved theme?', page)
        self.assertIn("--codex-primary:#60a5fa", page)

        theme_data.update({
            "theme_action": "save",
            "theme_preset": f"saved:{theme_id}",
            "custom_primary": "#087f8c",
        })
        response = self.client.post("/settings/theme", data=theme_data)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(
            get_profile_theme(self.app.config["DATA_DIR"], user["id"])["saved_theme_id"],
            theme_id,
        )
        self.assertEqual(
            get_profile_saved_themes(self.app.config["DATA_DIR"], user["id"])[0]["theme"]["custom"]["primary"],
            "#087f8c",
        )

        theme_data.update({
            "theme_action": "delete",
            "theme_preset": f"saved:{theme_id}",
        })
        response = self.client.post("/settings/theme", data=theme_data)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.location, "/settings?section=themes&saved=theme-deleted")
        self.assertEqual(
            get_profile_saved_themes(self.app.config["DATA_DIR"], user["id"]),
            [],
        )
        self.assertIn(
            "Saved theme deleted.",
            self.client.get(response.location).get_data(as_text=True),
        )

    def test_theme_border_none_uses_transparent_line_and_keeps_border_width(self):
        from codex.services.users import create_user

        create_user(self.app.config["DATA_DIR"], "No Borders")
        theme_data = {
            "theme_preset": "coastal",
            "custom_background": "#eef7f8",
            "custom_surface": "#ffffff",
            "custom_text": "#16343a",
            "custom_muted": "#58757a",
            "custom_primary": "#087f8c",
            "custom_accent": "#55c2cb",
            "custom_nav": "#164e63",
            "custom_nav_text": "#ffffff",
            "custom_border": "#bed8dc",
            "theme_font": "system",
            "theme_button_style": "rounded",
            "theme_border_style": "none",
            "theme_border_strength": "strong",
        }
        preset_response = self.client.post("/settings/theme", data=theme_data)
        self.assertEqual(preset_response.status_code, 400)

        theme_data["theme_preset"] = "custom"
        response = self.client.post("/settings/theme", data=theme_data)
        self.assertEqual(response.status_code, 303)
        page = self.client.get("/assets").get_data(as_text=True)
        self.assertIn("--codex-box-border-color:transparent", page)
        self.assertIn("--codex-border-style:solid", page)
        self.assertIn("--codex-card-border:3px solid transparent", page)

    def test_legacy_theme_keeps_default_rendering_without_theme_overrides(self):
        from codex.services.users import create_user
        from codex.services.workspace import get_profile_theme

        user = create_user(self.app.config["DATA_DIR"], "Legacy Theme")
        theme = get_profile_theme(self.app.config["DATA_DIR"], user["id"])
        self.assertEqual(theme["preset"], "legacy")

        page = self.client.get("/assets").get_data(as_text=True)
        self.assertNotIn('id="codex-theme"', page)
        self.assertNotIn("/static/css/themes.css", page)

        css = Path("codex/static/css/app.css").read_text(encoding="utf-8")
        self.assertIn("background: var(--codex-bg, #f4f6f8);", css)
        self.assertIn("color: var(--codex-text, #18212b);", css)
        self.assertNotIn("Shared profile theme tokens", css)

    def test_profile_theme_validation_rejects_css_injection_and_invalid_styles(self):
        from codex.services.users import create_user

        create_user(self.app.config["DATA_DIR"], "Theme Validation")
        response = self.client.post(
            "/settings/theme",
            data={
                "theme_preset": "custom",
                "custom_background": "#fff; } body { background:url(evil)",
                "custom_surface": "#ffffff",
                "custom_text": "#111111",
                "custom_muted": "#666666",
                "custom_primary": "#2468d3",
                "custom_accent": "#9dc1ff",
                "custom_nav": "#18212b",
                "custom_nav_text": "#ffffff",
                "custom_border": "#d9e0e7",
                "theme_font": "system",
                "theme_button_style": "rounded",
                "theme_border_style": "solid",
                "theme_border_strength": "thin",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"valid six-digit hex", response.data)

    def test_settings_page_is_visible_and_links_to_preset_gui(self):
        response = self.client.get("/settings")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"General &amp; Profiles", response.data)
        self.assertIn(b'href="/settings?section=themes"', response.data)
        self.assertIn(b"Lists and Dashboards", response.data)
        self.assertIn(b"Task Types", response.data)
        self.assertNotIn(b"Task Types &amp; Folders", response.data)
        self.assertIn(b"Access &amp; Network", response.data)
        self.assertIn(b"Updates", response.data)

        presets_response = self.client.get("/settings?section=presets")
        self.assertEqual(presets_response.status_code, 200)
        self.assertIn(b"Register a task type", presets_response.data)
        self.assertIn(b"Estimated points for usual duration", presets_response.data)
        self.assertNotIn(b"Task folders", presets_response.data)

        access_response = self.client.get("/settings?section=access")
        self.assertEqual(access_response.status_code, 200)
        self.assertIn(b"Internal networks (LAN and Tailscale)", access_response.data)
        self.assertIn(b'name="service_port"', access_response.data)
        self.assertIn(b'value="5000"', access_response.data)

        backups_response = self.client.get("/settings?section=backups")
        self.assertEqual(backups_response.status_code, 200)
        self.assertIn(b"Download export", backups_response.data)
        self.assertIn(b"Restore and replace data", backups_response.data)

    def test_settings_can_check_for_github_updates(self):
        current = "a" * 40
        latest = "b" * 40
        with patch(
            "codex.routes.settings.check_for_updates",
            return_value=UpdateCheck(current, latest, True, True),
        ) as check_updates:
            response = self.client.post("/settings/updates/check")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Update bbbbbbbbbbbb is available.", response.data)
        self.assertIn(b"Back up and install update", response.data)
        check_updates.assert_called_once()

    def test_settings_update_reports_verified_backup_and_restart(self):
        backup_path = Path(self.data_directory.name) / "backups" / "verified.zip"
        with patch(
            "codex.routes.settings.apply_update",
            return_value=UpdateResult("b" * 40, backup_path),
        ) as apply_updates:
            response = self.client.post("/settings/updates/apply")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Verified data backup", response.data)
        self.assertIn(b"Restart the script-mode app", response.data)
        apply_updates.assert_called_once()

    def test_activity_history_edits_and_deletes_both_log_types(self):
        from datetime import datetime, timedelta

        from codex.services.completion import (
            finalize_expired_completions,
            list_task_outcomes,
            set_task_status,
        )
        from codex.services.points import list_points_entries, log_points_entry
        from codex.services.todo_lists import add_task, create_list
        from codex.services.task_schedules import (
            create_recurring_task_schedule,
            list_time_based_tasks,
            normalize_recurrence_pattern,
            process_due_recurring_tasks,
        )
        from codex.services.users import create_user

        data_dir = self.app.config["DATA_DIR"]
        user = create_user(data_dir, "Activity User")
        points_entry = log_points_entry(
            data_dir,
            user_id=user["id"],
            task_name="Read",
            points=2,
            source="manual",
        )
        todo_list = create_list(data_dir, user["id"], "Tasks")
        task = add_task(data_dir, user["id"], todo_list["id"], "Review")
        set_task_status(
            data_dir,
            user["id"],
            todo_list["id"],
            task["id"],
            "completed",
            now=100,
        )
        finalize_expired_completions(data_dir, now=103)
        outcome_entry = list_task_outcomes(data_dir)[0]
        schedule_start = (datetime.now() + timedelta(days=2)).timestamp()
        scheduled_task = add_task(
            data_dir,
            user["id"],
            "all",
            "Water plants",
            available_at=schedule_start,
        )
        recurring_schedule = create_recurring_task_schedule(
            data_dir,
            user["id"],
            "all",
            "Review pantry",
            start_at=schedule_start,
            pattern=normalize_recurrence_pattern(
                "daily",
                start_at=schedule_start,
            ),
        )
        self.assertEqual(
            process_due_recurring_tasks(data_dir, now=schedule_start),
            1,
        )
        schedule_data = list_time_based_tasks(data_dir, user["id"])
        generated_task = schedule_data["generated_tasks"][0]

        page = self.client.get("/settings?section=activity")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Activity History", page.data)
        self.assertIn(b"Read", page.data)
        self.assertIn(b"Review", page.data)
        self.assertIn(b'data-confirm-message="Delete this task outcome?', page.data)
        self.assertIn(b"Scheduled tasks and recurring schedules", page.data)
        self.assertIn(b"Water plants", page.data)
        self.assertIn(b"Review pantry", page.data)
        points_page = self.client.get("/points")
        self.assertIn(b"Scheduled tasks and recurring schedules", points_page.data)
        self.assertIn(b"Water plants", points_page.data)

        points_edit = self.client.post(
            f"/settings/activity/points/{points_entry['entry_id']}/edit",
            data={"task_name": "Read book", "points": "5", "time_spent_minutes": "10"},
        )
        self.assertEqual(points_edit.status_code, 302)
        self.assertEqual(list_points_entries(data_dir)[0]["task_name"], "Read book")

        outcome_edit = self.client.post(
            f"/settings/activity/outcomes/{outcome_entry['entry_id']}/edit",
            data={"task_name": "Review report", "outcome": "completed", "points": "8"},
        )
        self.assertEqual(outcome_edit.status_code, 302)
        self.assertEqual(list_task_outcomes(data_dir)[0]["points"], "8")

        self.assertEqual(
            self.client.post(
                f"/settings/activity/points/{points_entry['entry_id']}/delete"
            ).status_code,
            302,
        )
        self.assertEqual(
            self.client.post(
                f"/settings/activity/outcomes/{outcome_entry['entry_id']}/delete"
            ).status_code,
            302,
        )
        scheduled_task_delete = self.client.post(
            f"/settings/activity/scheduled-tasks/{scheduled_task['id']}/delete",
            data={"return_to": "/points"},
        )
        self.assertEqual(scheduled_task_delete.status_code, 302)
        self.assertEqual(scheduled_task_delete.headers["Location"], "/points")
        self.assertEqual(
            self.client.post(
                f"/settings/activity/schedules/{recurring_schedule['id']}/delete"
            ).status_code,
            302,
        )
        self.assertEqual(
            list_time_based_tasks(data_dir, user["id"])["generated_tasks"][0]["id"],
            generated_task["id"],
        )
        self.assertEqual(
            self.client.post(
                f"/settings/activity/generated-tasks/{generated_task['id']}/delete"
            ).status_code,
            302,
        )
        self.assertEqual(list_points_entries(data_dir), [])
        self.assertEqual(list_task_outcomes(data_dir), [])
        self.assertEqual(list_time_based_tasks(data_dir, user["id"])["scheduled_tasks"], [])
        self.assertEqual(list_time_based_tasks(data_dir, user["id"])["generated_tasks"], [])
        self.assertEqual(list_time_based_tasks(data_dir, user["id"])["recurring_schedules"], [])

    def test_time_based_tasks_page_manages_one_time_and_recurring_schedules(self):
        from datetime import datetime, timedelta

        from codex.services.projects import get_default_project_id
        from codex.services.task_schedules import list_time_based_tasks
        from codex.services.users import create_user

        data_dir = self.app.config["DATA_DIR"]
        user = create_user(data_dir, "Schedule Manager")
        project_id = get_default_project_id(data_dir, user["id"])
        page = self.client.get("/time-based-tasks")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Time-Based Tasks", page.data)
        self.assertIn(b'href="/time-based-tasks"', page.data)

        first_time = (datetime.now() + timedelta(days=1)).replace(
            second=0, microsecond=0
        )
        response = self.client.post(
            "/time-based-tasks/add",
            data={
                "task_name": "Prepare report",
                "project_id": project_id,
                "schedule_action": "once",
                "schedule_at": first_time.strftime("%Y-%m-%dT%H:%M"),
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            list_time_based_tasks(data_dir, user["id"])["scheduled_tasks"][0][
                "task_name"
            ],
            "Prepare report",
        )
        task = list_time_based_tasks(data_dir, user["id"])["scheduled_tasks"][0]

        revised_time = first_time + timedelta(days=2)
        response = self.client.post(
            f"/time-based-tasks/one-time/{task['id']}/edit",
            data={
                "task_name": "Prepare annual report",
                "schedule_at": revised_time.strftime("%Y-%m-%dT%H:%M"),
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            list_time_based_tasks(data_dir, user["id"])["scheduled_tasks"][0][
                "task_name"
            ],
            "Prepare annual report",
        )
        self.assertEqual(
            self.client.post(
                f"/time-based-tasks/one-time/{task['id']}/delete"
            ).status_code,
            302,
        )
        self.assertEqual(
            list_time_based_tasks(data_dir, user["id"])["scheduled_tasks"],
            [],
        )

        first_run = first_time + timedelta(days=2)
        response = self.client.post(
            "/time-based-tasks/add",
            data={
                "task_name": "Water plants",
                "project_id": project_id,
                "schedule_action": "recurring",
                "schedule_at": first_run.strftime("%Y-%m-%dT%H:%M"),
                "recurrence_kind": "weekly",
                "weekdays": ["1", "4"],
            },
        )
        self.assertEqual(response.status_code, 302)
        schedule = list_time_based_tasks(data_dir, user["id"])[
            "recurring_schedules"
        ][0]
        self.assertEqual(schedule["pattern"]["weekdays"], [1, 4])
        next_run = first_run + timedelta(days=1)
        response = self.client.post(
            f"/time-based-tasks/recurring/{schedule['id']}/edit",
            data={
                "task_name": "Water garden",
                "next_run_at": next_run.strftime("%Y-%m-%dT%H:%M"),
                "recurrence_kind": "weekly",
                "weekdays": ["0", "6"],
            },
        )
        self.assertEqual(response.status_code, 302)
        updated_schedule = list_time_based_tasks(data_dir, user["id"])[
            "recurring_schedules"
        ][0]
        self.assertEqual(
            updated_schedule["task_template"]["task_name"],
            "Water garden",
        )
        self.assertEqual(updated_schedule["pattern"]["weekdays"], [0, 6])
        self.assertEqual(
            self.client.post(
                f"/time-based-tasks/recurring/{schedule['id']}/delete"
            ).status_code,
            302,
        )
        self.assertEqual(
            list_time_based_tasks(data_dir, user["id"])["recurring_schedules"],
            [],
        )

    def test_assets_page_combines_projects_dashboards_and_lists(self):
        response = self.client.get("/assets")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Projects", response.data)
        self.assertIn(b"Dashboards", response.data)
        self.assertIn(b"Lists", response.data)
        self.assertNotIn(b"Overview", response.data)
        self.assertIn(b'class="settings-link ', response.data)
        markup = response.get_data(as_text=True)
        first_divider = markup.index('class="nav-divider"')
        second_divider = markup.index('class="nav-divider"', first_divider + 1)
        self.assertLess(markup.index('class="brand"'), first_divider)
        self.assertLess(first_divider, markup.index('class="nav-links"'))
        self.assertLess(markup.index('class="nav-links"'), markup.index('class="nav-spacer"'))
        self.assertLess(markup.index('class="nav-spacer"'), second_divider)
        self.assertLess(second_divider, markup.index('class="assets-nav'))
        css = Path("codex/static/css/app.css").read_text(encoding="utf-8")
        divider_rule = css.split(".nav-divider {", 1)[1].split("}", 1)[0]
        self.assertIn("height: 36px;", divider_rule)
        split_rule = css.split(".top-nav-split {", 1)[1].split("}", 1)[0]
        self.assertIn("grid-template-columns: minmax(0, 1fr) 1px minmax(0, 1fr);", split_rule)
        group_divider_rule = css.split(".nav-group-divider {", 1)[1].split("}", 1)[0]
        self.assertIn("grid-column: 2;", group_divider_rule)

    def test_profile_menu_contains_page_shortcuts_and_topbar_links_are_optional(self):
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        page = self.client.get("/assets").get_data(as_text=True)
        self.assertIn('class="profile-menu-links"', page)
        for path, label in (
            ("/assets", "Assets"),
            ("/points", "Log Points"),
            ("/time-based-tasks", "Time-Based Tasks"),
            ("/settings", "Settings"),
        ):
            self.assertIn(f'href="{path}"', page)
            self.assertIn(label, page)
        self.assertNotIn('class="assets-nav', page)
        self.assertNotIn('class="log-points-nav', page)
        self.assertNotIn("time-based-tasks-nav", page)
        self.assertNotIn('class="settings-link', page)

        response = self.client.post(
            "/settings/navigation",
            data={
                "show_assets_in_top_bar": "true",
                "show_log_points_in_top_bar": "true",
                "show_time_based_tasks_in_top_bar": "true",
                "show_settings_in_top_bar": "true",
            },
        )
        self.assertEqual(response.status_code, 302)
        page = self.client.get("/assets").get_data(as_text=True)
        self.assertIn('class="assets-nav', page)
        self.assertIn('class="log-points-nav', page)
        self.assertIn('class="time-based-tasks-nav', page)
        self.assertIn('class="settings-link', page)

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
        settings_response = self.client.get("/settings?section=presets")
        self.assertIn(b"Dishes", settings_response.data)
        self.assertIn(b"Quick", settings_response.data)

        preset_id = None
        from codex.services.presets import list_presets
        preset_id = list_presets(self.app.config["DATA_DIR"])[0]["id"]
        delete_response = self.client.post(
            f"/settings/presets/{preset_id}/delete"
        )
        self.assertEqual(delete_response.status_code, 302)
        after_delete = self.client.get("/settings?section=presets").data
        self.assertIn(b"No task types registered yet.", after_delete)
        self.assertNotIn(b'class="preset-card"', after_delete)

    def test_settings_gui_assigns_presets_to_projects_and_removes_folder_routes(self):
        from codex.services.presets import create_preset, list_presets
        from codex.services.projects import create_project, delete_project, rename_project
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        chores = create_project(self.app.config["DATA_DIR"], user["id"], "Chores")
        preset = create_preset(self.app.config["DATA_DIR"], "Dishes")

        self.assertEqual(
            self.client.post("/settings/folders", data={"name": "Legacy"}).status_code,
            404,
        )

        edit_response = self.client.post(
            f"/settings/presets/{preset['id']}",
            data={
                "name": "Wash dishes",
                "mode": "formula",
                "usual_minutes": "2",
                "effort_multiplier": "1.5",
                "manual_points": "0",
                "project_id": chores["id"],
            },
        )
        self.assertEqual(edit_response.status_code, 302)
        updated = list_presets(self.app.config["DATA_DIR"])[0]
        self.assertEqual(updated["id"], preset["id"])
        self.assertEqual(updated["name"], "Wash dishes")
        self.assertEqual(updated["project_id"], chores["id"])

        rename_project(self.app.config["DATA_DIR"], user["id"], chores["id"], "Home")
        settings_markup = self.client.get("/settings?section=presets").get_data(as_text=True)
        self.assertIn("Home · Formula mode", settings_markup)
        points_markup = self.client.get("/points").get_data(as_text=True)
        self.assertIn(">Home</h2>", points_markup)

        delete_project(self.app.config["DATA_DIR"], user["id"], chores["id"])
        self.assertEqual(list_presets(self.app.config["DATA_DIR"])[0]["project_id"], "")
        points_after_delete = self.client.get("/points").get_data(as_text=True)
        self.assertIn(">Default</h2>", points_after_delete)

    def test_log_points_link_is_immediately_before_settings(self):
        markup = self.client.get("/points").get_data(as_text=True)
        log_points_position = markup.index('class="log-points-nav')
        settings_position = markup.index('class="settings-link')
        self.assertLess(log_points_position, settings_position)

    def test_real_lists_can_be_deleted_but_all_tasks_cannot(self):
        from codex.services.todo_lists import create_list, list_lists
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        todo_list = create_list(self.app.config["DATA_DIR"], user["id"], "House")
        page = self.client.get("/assets").get_data(as_text=True)

        self.assertIn("Delete this saved filter?", page)
        self.assertEqual(
            len(re.findall(r"<button\b[^>]*>\s*Delete filter\s*</button>", page)),
            1,
        )

        response = self.client.post(f"/lists/{todo_list['id']}/delete")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(list_lists(self.app.config["DATA_DIR"], user["id"]), [])
        self.assertEqual(self.client.get(f"/lists/{todo_list['id']}").status_code, 404)

        all_tasks_delete = self.client.post("/lists/all/delete")
        self.assertEqual(all_tasks_delete.status_code, 400)

    def test_list_detail_has_a_confirmed_delete_action(self):
        from codex.services.todo_lists import create_list
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        todo_list = create_list(self.app.config["DATA_DIR"], user["id"], "House")

        page = self.client.get(f"/lists/{todo_list['id']}/settings").get_data(as_text=True)
        self.assertIn(f'action="/lists/{todo_list["id"]}/delete"', page)
        self.assertIn("Delete this saved filter?", page)

    def test_task_creation_replaces_the_visible_list_without_a_reload(self):
        from codex.services.todo_lists import create_list
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        todo_list = create_list(self.app.config["DATA_DIR"], user["id"], "House")
        page = self.client.get(f"/lists/{todo_list['id']}").get_data(as_text=True)

        self.assertIn(
            "await replaceTaskListContent(html, response.url, true);",
            page,
        )
        self.assertIn("await replaceTaskListContent(html, response.url);", page)

    def test_auto_mapped_task_uses_task_type_project_instead_of_list_default(self):
        from codex.services.presets import create_preset
        from codex.services.projects import create_project
        from codex.services.todo_lists import create_list, get_list
        from codex.services.users import create_user

        data_dir = self.app.config["DATA_DIR"]
        user = create_user(data_dir, "Test User")
        list_project = create_project(data_dir, user["id"], "List default")
        task_type_project = create_project(data_dir, user["id"], "Task type project")
        todo_list = create_list(data_dir, user["id"], "Inbox")
        self.client.post(
            f"/lists/{todo_list['id']}/settings",
            data={"setting": "default_project_id", "value": list_project["id"]},
        )
        create_preset(
            data_dir,
            "Prepare weekly report",
            project_id=task_type_project["id"],
        )

        response = self.client.post(
            f"/lists/{todo_list['id']}/tasks",
            data={
                "task_name": "Prepare weekly report",
                "project_id": list_project["id"],
            },
        )

        self.assertEqual(response.status_code, 302)
        tasks = get_list(data_dir, user["id"], todo_list["id"])["tasks"]
        self.assertEqual(tasks[0]["project_id"], task_type_project["id"])

        self.client.post(
            f"/lists/{todo_list['id']}/tasks",
            data={"task_name": "Unmatched task", "project_id": list_project["id"]},
        )
        tasks = get_list(data_dir, user["id"], todo_list["id"])["tasks"]
        unmatched_task = next(task for task in tasks if task["task_name"] == "Unmatched task")
        self.assertEqual(unmatched_task["project_id"], list_project["id"])

    def test_task_creation_supports_one_time_and_recurring_schedules(self):
        from datetime import datetime, timedelta

        from codex.services.projects import get_default_project_id
        from codex.services.todo_lists import get_list
        from codex.services.users import create_user
        from codex.storage.json_store import read_json

        data_dir = self.app.config["DATA_DIR"]
        user = create_user(data_dir, "Test User")
        project_id = get_default_project_id(data_dir, user["id"])
        page = self.client.get("/lists/all").get_data(as_text=True)
        self.assertIn('aria-label="Schedule task"', page)
        self.assertIn("Schedule once", page)
        self.assertIn("Schedule repeating", page)
        self.assertIn("Selected weekdays", page)
        self.assertLess(page.index('class="task-schedule-popover"'), page.index(">Add task</button>"))

        scheduled_at = (datetime.now() + timedelta(days=1)).replace(
            second=0, microsecond=0
        )
        response = self.client.post(
            "/lists/all/tasks",
            data={
                "task_name": "Prepare weekly report",
                "project_id": project_id,
                "schedule_action": "once",
                "schedule_at": scheduled_at.strftime("%Y-%m-%dT%H:%M"),
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("scheduled=once", response.headers["Location"])
        self.assertIn(
            "It will appear in its task views at the selected time",
            self.client.get(response.headers["Location"]).get_data(as_text=True),
        )

        recurring_start = scheduled_at + timedelta(days=2)
        response = self.client.post(
            "/lists/all/tasks",
            data={
                "task_name": "Review project status",
                "project_id": project_id,
                "schedule_action": "recurring",
                "schedule_at": recurring_start.strftime("%Y-%m-%dT%H:%M"),
                "recurrence_kind": "weekly",
                "weekdays": ["0", "2"],
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("scheduled=recurring", response.headers["Location"])
        self.assertEqual(get_list(data_dir, user["id"], "all")["tasks"], [])

        store = read_json(Path(data_dir) / "tasks.json")
        self.assertEqual(len(store["tasks"]), 1)
        self.assertGreater(store["tasks"][0]["available_at"], datetime.now().timestamp())
        self.assertEqual(len(store["recurring_schedules"]), 1)
        schedule_id = store["recurring_schedules"][0]["id"]
        self.assertEqual(store["recurring_schedules"][0]["pattern"]["weekdays"], [0, 2])

        stop_response = self.client.post(
            f"/lists/all/schedules/{schedule_id}/stop"
        )
        self.assertEqual(stop_response.status_code, 302)
        stopped_store = read_json(Path(data_dir) / "tasks.json")
        self.assertFalse(stopped_store["recurring_schedules"][0]["active"])

    def test_one_time_schedule_without_a_time_adds_task_immediately(self):
        from urllib.parse import urlsplit

        from codex.services.projects import get_default_project_id
        from codex.services.todo_lists import get_list
        from codex.services.users import create_user

        data_dir = self.app.config["DATA_DIR"]
        user = create_user(data_dir, "Test User")
        project_id = get_default_project_id(data_dir, user["id"])

        response = self.client.post(
            "/lists/all/tasks",
            data={
                "task_name": "Start report",
                "project_id": project_id,
                "schedule_action": "once",
                "schedule_at": "",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response.headers["Location"]).path, "/lists/all")
        task = get_list(data_dir, user["id"], "all")["tasks"][0]
        self.assertEqual(task["task_name"], "Start report")
        self.assertNotIn("available_at", task)

    def test_natural_language_task_name_is_previewed_and_scheduled(self):
        from datetime import datetime, timedelta

        from codex.services.projects import get_default_project_id
        from codex.services.users import create_user
        from codex.storage.json_store import read_json

        data_dir = self.app.config["DATA_DIR"]
        user = create_user(data_dir, "Test User")
        project_id = get_default_project_id(data_dir, user["id"])
        preview = self.client.post(
            "/lists/schedule-preview",
            json={"task_name": "Buy groceries tomorrow"},
        )

        self.assertEqual(preview.status_code, 200)
        self.assertTrue(preview.json["matched"])
        self.assertIn("Task title: Buy groceries", preview.json["message"])
        self.assertIn("8:00 AM", preview.json["message"])

        response = self.client.post(
            "/lists/all/tasks",
            data={
                "task_name": "Buy groceries tomorrow",
                "project_id": project_id,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("scheduled=once", response.headers["Location"])
        store = read_json(Path(data_dir) / "tasks.json")
        self.assertEqual(store["tasks"][0]["task_name"], "Buy groceries")
        scheduled = datetime.fromtimestamp(store["tasks"][0]["available_at"])
        self.assertEqual(scheduled.date(), (datetime.now() + timedelta(days=1)).date())
        self.assertEqual((scheduled.hour, scheduled.minute), (8, 0))

    def test_natural_language_recurring_phrase_creates_repeat_schedule(self):
        from pathlib import Path

        from codex.services.projects import get_default_project_id
        from codex.services.users import create_user
        from codex.storage.json_store import read_json

        data_dir = self.app.config["DATA_DIR"]
        user = create_user(data_dir, "Test User")
        project_id = get_default_project_id(data_dir, user["id"])
        response = self.client.post(
            "/lists/all/tasks",
            data={
                "task_name": "Review report every Monday at 8am",
                "project_id": project_id,
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn("scheduled=recurring", response.headers["Location"])
        store = read_json(Path(data_dir) / "tasks.json")
        self.assertEqual(store["recurring_schedules"][0]["task_template"]["task_name"], "Review report")
        self.assertEqual(store["recurring_schedules"][0]["pattern"]["weekdays"], [0])

    def test_schedule_once_uses_relative_task_phrase_when_date_field_is_blank(self):
        from pathlib import Path
        import time

        from codex.services.projects import get_default_project_id
        from codex.services.users import create_user
        from codex.storage.json_store import read_json

        data_dir = self.app.config["DATA_DIR"]
        user = create_user(data_dir, "Test User")
        project_id = get_default_project_id(data_dir, user["id"])
        before_submit = time.time()
        response = self.client.post(
            "/lists/all/tasks",
            data={
                "task_name": "in 10 minutes fold blacks",
                "project_id": project_id,
                "schedule_action": "once",
                "schedule_at": "",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn("scheduled=once", response.headers["Location"])
        store = read_json(Path(data_dir) / "tasks.json")
        self.assertEqual(store["tasks"][0]["task_name"], "fold blacks")
        seconds_until_scheduled = store["tasks"][0]["available_at"] - before_submit
        self.assertGreaterEqual(seconds_until_scheduled, 9 * 60)
        self.assertLessEqual(seconds_until_scheduled, 11 * 60)

    def test_task_creation_edit_and_deletion_can_be_undone_from_a_list(self):
        from urllib.parse import parse_qs, urlsplit

        from codex.services.todo_lists import create_list, get_list
        from codex.services.users import create_user

        data_dir = self.app.config["DATA_DIR"]
        user = create_user(data_dir, "Test User")
        todo_list = create_list(data_dir, user["id"], "House")

        def action_id(response):
            return parse_qs(urlsplit(response.headers["Location"]).query)["task_undo"][0]

        created = self.client.post(
            f"/lists/{todo_list['id']}/tasks",
            data={"task_name": "Wash dishes"},
        )
        self.assertEqual(created.status_code, 302)
        created_page = self.client.get(created.headers["Location"]).get_data(
            as_text=True
        )
        self.assertIn("Task created.", created_page)
        self.assertIn("task-undo-notice", created_page)
        task = get_list(data_dir, user["id"], todo_list["id"])["tasks"][0]
        create_undo = self.client.post(
            f"/lists/{todo_list['id']}/tasks/undo",
            data={"undo_action_id": action_id(created)},
        )
        self.assertEqual(create_undo.status_code, 302)
        self.assertEqual(get_list(data_dir, user["id"], todo_list["id"])["tasks"], [])

        self.client.post(
            f"/lists/{todo_list['id']}/tasks",
            data={"task_name": "Wash dishes"},
        )
        task = get_list(data_dir, user["id"], todo_list["id"])["tasks"][0]
        edit = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/details",
            data={"notes": "Use the blue soap"},
        )
        self.assertEqual(edit.status_code, 302)
        edit_undo = self.client.post(
            f"/lists/{todo_list['id']}/tasks/undo",
            data={"undo_action_id": action_id(edit)},
        )
        self.assertEqual(edit_undo.status_code, 302)
        self.assertEqual(
            get_list(data_dir, user["id"], todo_list["id"])["tasks"][0],
            task,
        )

        page = self.client.get(f"/lists/{todo_list['id']}").get_data(as_text=True)
        self.assertIn('data-confirm-title="Delete task?"', page)
        deleted = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/delete",
        )
        self.assertEqual(deleted.status_code, 302)
        self.assertEqual(get_list(data_dir, user["id"], todo_list["id"])["tasks"], [])
        delete_undo = self.client.post(
            f"/lists/{todo_list['id']}/tasks/undo",
            data={"undo_action_id": action_id(deleted)},
        )
        self.assertEqual(delete_undo.status_code, 302)
        self.assertEqual(
            get_list(data_dir, user["id"], todo_list["id"])["tasks"][0],
            task,
        )

    def test_create_task_with_legacy_n_a_filter_label_does_not_return_400(self):
        from codex.services.todo_lists import create_list, get_list
        from codex.services.users import create_user

        data_dir = self.app.config["DATA_DIR"]
        user = create_user(data_dir, "Test User")
        todo_list = create_list(
            data_dir,
            user["id"],
            "Housekeeping",
            filter_field="status",
            filter_value="N/A",
        )

        response = self.client.post(
            f"/lists/{todo_list['id']}/tasks",
            data={"task_name": "Clean kitchen"},
        )

        self.assertEqual(response.status_code, 302)
        task = get_list(data_dir, user["id"], todo_list["id"])["tasks"][0]
        self.assertEqual(task["status"], "na")

    def test_intermediate_task_status_change_can_be_undone(self):
        from codex.services.todo_lists import create_list, get_list
        from codex.services.users import create_user

        data_dir = self.app.config["DATA_DIR"]
        user = create_user(data_dir, "Test User")
        todo_list = create_list(data_dir, user["id"], "House")
        self.client.post(
            f"/lists/{todo_list['id']}/tasks",
            data={"task_name": "Wash dishes"},
        )
        task = get_list(data_dir, user["id"], todo_list["id"])["tasks"][0]

        changed = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/status",
            data={"status": "in_progress"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(changed.status_code, 200)
        action_id = changed.json["task_undo_action_id"]
        self.assertEqual(
            get_list(data_dir, user["id"], todo_list["id"])["tasks"][0]["status"],
            "in_progress",
        )
        undone = self.client.post(
            f"/lists/{todo_list['id']}/tasks/undo",
            data={"undo_action_id": action_id},
        )

        self.assertEqual(undone.status_code, 302)
        self.assertEqual(
            get_list(data_dir, user["id"], todo_list["id"])["tasks"][0]["status"],
            "na",
        )

    def test_time_based_tasks_stays_in_profile_dropdown_not_top_bar(self):
        from codex.services.users import create_user

        create_user(self.app.config["DATA_DIR"], "Test User")
        page = self.client.get("/time-based-tasks").get_data(as_text=True)

        self.assertNotIn("time-based-tasks-nav", page)
        self.assertIn('class="profile-menu-link" href="/time-based-tasks"', page)

    def test_list_task_routes_support_completion_undo_and_rejection(self):
        from codex.services.completion import finalize_expired_completions
        from codex.services.todo_lists import create_list, get_list
        from codex.services.users import create_user
        from codex.storage.csv_store import TASK_OUTCOMES_COLUMNS, read_csv_rows

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        todo_list = create_list(self.app.config["DATA_DIR"], user["id"], "House")
        add_response = self.client.post(
            f"/lists/{todo_list['id']}/tasks",
            data={"task_name": "Wash dishes"},
        )
        self.assertEqual(add_response.status_code, 302)
        task = get_list(
            self.app.config["DATA_DIR"],
            user["id"],
            todo_list["id"],
        )["tasks"][0]

        complete_response = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/status",
            data={"status": "completed"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(complete_response.status_code, 200)
        self.assertTrue(complete_response.is_json)
        self.assertIn("expires_at", complete_response.json["pending_completion"])
        page = self.client.get(f"/lists/{todo_list['id']}").get_data(as_text=True)
        self.assertIn("Undo completion", page)
        self.assertIn('class="task-countdown"', page)
        self.assertIn(
            'button.dataset.taskStatus === clickedStatus ? "true" : "false"',
            page,
        )
        actions_menu_start = page.index('class="task-actions-menu">')
        undo_form_position = page.index('class="task-undo-form"', actions_menu_start)
        actions_menu_end = page.index("</div>", actions_menu_start)
        self.assertLess(undo_form_position, actions_menu_end)

        undo_response = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/undo"
        )
        self.assertEqual(undo_response.status_code, 302)
        self.assertEqual(
            get_list(
                self.app.config["DATA_DIR"],
                user["id"],
                todo_list["id"],
            )["tasks"][0]["status"],
            "na",
        )

        reject_response = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/status",
            data={"status": "rejected"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(reject_response.status_code, 200)
        self.assertEqual(reject_response.json["pending_action"]["outcome"], "rejected")
        page = self.client.get(f"/lists/{todo_list['id']}").get_data(as_text=True)
        self.assertIn("Undo rejection", page)
        self.assertIn('data-pending-outcome="rejected"', page)

        undo_rejection_response = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/undo"
        )
        self.assertEqual(undo_rejection_response.status_code, 302)
        self.assertEqual(
            get_list(
                self.app.config["DATA_DIR"],
                user["id"],
                todo_list["id"],
            )["tasks"][0]["status"],
            "na",
        )

        reject_response = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/status",
            data={"status": "rejected"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(reject_response.status_code, 200)
        finalize_expired_completions(
            self.app.config["DATA_DIR"],
            now=reject_response.json["pending_action"]["expires_at"],
        )
        outcomes = read_csv_rows(
            Path(self.app.config["DATA_DIR"]) / "task-outcomes.csv",
            TASK_OUTCOMES_COLUMNS,
        )
        self.assertEqual(len(outcomes), 1)
        self.assertEqual(outcomes[0]["outcome"], "rejected")

    def test_task_rejection_uses_an_in_page_confirmation(self):
        from codex.services.todo_lists import add_task, create_list
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        todo_list = create_list(self.app.config["DATA_DIR"], user["id"], "Tasks")
        add_task(
            self.app.config["DATA_DIR"],
            user["id"],
            todo_list["id"],
            "Discard draft",
        )

        response = self.client.get(f"/lists/{todo_list['id']}")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'role="alertdialog"', response.data)
        self.assertIn(b'data-reject-cancel', response.data)
        self.assertIn(b'data-reject-confirm', response.data)

    def test_reject_status_button_submits_without_javascript(self):
        from codex.services.todo_lists import add_task, create_list, get_list
        from codex.services.users import create_user

        data_dir = self.app.config["DATA_DIR"]
        user = create_user(data_dir, "Test User")
        todo_list = create_list(data_dir, user["id"], "Tasks")
        task = add_task(data_dir, user["id"], todo_list["id"], "Discard draft")

        response = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/status",
            data={"status": "na", "status_button": "rejected"},
        )

        self.assertEqual(response.status_code, 302)
        updated_list = get_list(data_dir, user["id"], todo_list["id"])
        self.assertEqual(updated_list["tasks"][0]["status"], "rejected")
        self.assertEqual(
            updated_list["pending_completions"][task["id"]]["outcome"],
            "rejected",
        )

    def test_blinders_tab_toggle_clear_and_undo(self):
        from codex.services.todo_lists import add_task, get_list
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        first = add_task(
            self.app.config["DATA_DIR"],
            user["id"],
            "all",
            "Wash dishes",
            blinders=True,
        )
        second = add_task(self.app.config["DATA_DIR"], user["id"], "all", "Sweep")

        page = self.client.get("/lists/all").get_data(as_text=True)
        self.assertIn('href="/blinders"', page)
        self.assertIn(f'action="/lists/all/tasks/{second["id"]}/blinders"', page)
        blinders_page = self.client.get("/blinders").get_data(as_text=True)
        self.assertIn("Wash dishes", blinders_page)
        self.assertNotIn(">Sweep<", blinders_page)
        self.assertIn("Clear Blinders", blinders_page)
        title_start = blinders_page.index('class="task-title-row"')
        title_end = blinders_page.index("</div>", title_start)
        checkbox_start = blinders_page.index(
            'class="task-blinders-form task-blinders-below-title"',
            title_end,
        )
        self.assertNotIn("task-blinders-form", blinders_page[title_start:title_end])
        self.assertGreater(checkbox_start, title_end)
        css = Path("codex/static/css/app.css").read_text(encoding="utf-8")
        self.assertIn(
            ".task-blinders-below-title {\n    display: flex;\n    align-items: center;",
            css,
        )

        toggle = self.client.post(
            f"/lists/all/tasks/{second['id']}/blinders",
            data={"blinders": "true"},
        )
        self.assertTrue(toggle.headers["Location"].startswith("/lists/all?task_action=edited&task_undo="))

        clear = self.client.post("/blinders/clear")
        self.assertEqual(clear.headers["Location"], "/blinders")
        empty_page = self.client.get("/blinders").get_data(as_text=True)
        self.assertIn("No tasks are currently marked Blinders.", empty_page)
        self.assertIn("Undo clear", empty_page)

        undo = self.client.post("/blinders/undo")
        self.assertEqual(undo.headers["Location"], "/blinders")
        tasks = {
            task["id"]: task
            for task in get_list(self.app.config["DATA_DIR"], user["id"], "all")[
                "tasks"
            ]
        }
        self.assertTrue(tasks[first["id"]]["blinders"])
        self.assertTrue(tasks[second["id"]]["blinders"])

        uncheck = self.client.post(
            f"/lists/all/tasks/{first['id']}/blinders",
            data={"return_to_blinders": "true"},
        )
        self.assertTrue(
            uncheck.headers["Location"].startswith(
                "/blinders?task_action=edited&task_undo="
            )
        )
        updated_tasks = {
            task["id"]: task
            for task in get_list(self.app.config["DATA_DIR"], user["id"], "all")[
                "tasks"
            ]
        }
        self.assertFalse(updated_tasks[first["id"]]["blinders"])
        self.assertTrue(updated_tasks[second["id"]]["blinders"])

    def test_list_tasks_can_be_mapped_and_mapping_can_be_disabled(self):
        from codex.services.presets import create_preset
        from codex.services.todo_lists import add_task, create_list, get_list
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        todo_list = create_list(self.app.config["DATA_DIR"], user["id"], "House")
        task = add_task(
            self.app.config["DATA_DIR"],
            user["id"],
            todo_list["id"],
            "Wash dishes",
        )
        preset = create_preset(
            self.app.config["DATA_DIR"],
            "Dishes",
            usual_minutes=15,
            effort_multiplier=1,
            variants=[
                {"name": "Small", "multiplier": 1},
                {"name": "Large", "multiplier": 2},
            ],
        )

        page = self.client.get(f"/lists/{todo_list['id']}").get_data(as_text=True)
        self.assertNotIn("Suggested preset: Dishes", page)
        self.assertIn(f'value="{preset["id"]}"', page)
        self.assertIn('class="task-mapping-select task-inline-mapping-select"', page)
        self.assertIn('<option value="" selected>Unmapped</option>', page)
        self.assertIn('role="switch"', page)
        self.assertIn('aria-checked="true"', page)
        self.assertIn('class="list-actions-link"', page)
        self.assertNotIn("Delete filter", page)
        settings_page = self.client.get(
            f"/lists/{todo_list['id']}/settings"
        ).get_data(as_text=True)
        self.assertIn("Delete filter", settings_page)
        self.assertIn('document.addEventListener("click"', page)
        self.assertIn('document.addEventListener("keydown"', page)

        map_response = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/mapping",
            data={"preset_id": preset["id"]},
        )
        self.assertEqual(map_response.status_code, 302)
        mapped_page = self.client.get(f"/lists/{todo_list['id']}").get_data(as_text=True)
        self.assertNotIn(">Standard</option>", mapped_page)
        self.assertIn("Small", mapped_page)
        self.assertIn("Large", mapped_page)
        self.assertIn(
            f'<option value="{preset["variants"][0]["id"]}" selected>',
            mapped_page,
        )
        stored_task = get_list(
            self.app.config["DATA_DIR"],
            user["id"],
            todo_list["id"],
        )["tasks"][0]
        self.assertEqual(stored_task["preset_id"], preset["id"])

        unmap_response = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/mapping",
            data={"preset_id": ""},
        )
        self.assertEqual(unmap_response.status_code, 302)
        self.assertEqual(
            get_list(
                self.app.config["DATA_DIR"],
                user["id"],
                todo_list["id"],
            )["tasks"][0]["preset_id"],
            "",
        )
        self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/mapping",
            data={"preset_id": preset["id"]},
        )
        task_mapping_response = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/mapping",
            data={"mapping_enabled": "false"},
        )
        self.assertEqual(task_mapping_response.status_code, 302)
        self.assertFalse(
            get_list(
                self.app.config["DATA_DIR"],
                user["id"],
                todo_list["id"],
            )["tasks"][0]["mapping_enabled"]
        )

        disable_response = self.client.post(
            f"/lists/{todo_list['id']}/mapping",
            data={"mapping_enabled": "false"},
        )
        self.assertEqual(disable_response.status_code, 302)
        self.assertFalse(
            get_list(
                self.app.config["DATA_DIR"],
                user["id"],
                todo_list["id"],
            )["mapping_enabled"]
        )
        disabled_page = self.client.get(
            f"/lists/{todo_list['id']}"
        ).get_data(as_text=True)
        self.assertIn('aria-checked="false"', disabled_page)
        self.assertRegex(
            disabled_page,
            r'role="switch"[\s\S]*?aria-checked="false"[\s\S]*?'
            r'name="mapping_enabled"[\s\S]*?value="true"',
        )

    def test_list_settings_enable_status_buttons_and_task_details(self):
        from codex.services.todo_lists import add_task, create_list, get_list
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        todo_list = create_list(self.app.config["DATA_DIR"], user["id"], "House")
        task = add_task(
            self.app.config["DATA_DIR"],
            user["id"],
            todo_list["id"],
            "Wash dishes",
        )

        page = self.client.get(f"/lists/{todo_list['id']}").get_data(as_text=True)
        self.assertIn('data-task-status="completed"', page)
        self.assertIn('data-task-status="rejected"', page)
        self.assertIn('data-task-status="on_hold"', page)
        self.assertNotIn(f'name="notes"', page)
        self.assertNotIn(f'name="link"', page)

        for setting in ("notes_enabled", "link_enabled"):
            response = self.client.post(
                f"/lists/{todo_list['id']}/settings",
                data={"setting": setting, "value": "true"},
            )
            self.assertEqual(response.status_code, 302)

        details_page = self.client.get(
            f"/lists/{todo_list['id']}"
        ).get_data(as_text=True)
        self.assertIn(f'id="notes-{task["id"]}"', details_page)
        self.assertIn(f'id="link-{task["id"]}"', details_page)
        self.assertIn('class="task-actions"', details_page)

        notes_response = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/details",
            data={"notes": "Clean the plates too"},
        )
        link_response = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/details",
            data={"link": "https://example.com"},
        )
        self.assertEqual(notes_response.status_code, 302)
        self.assertEqual(link_response.status_code, 302)
        stored_task = get_list(
            self.app.config["DATA_DIR"],
            user["id"],
            todo_list["id"],
        )["tasks"][0]
        self.assertEqual(stored_task["notes"], "Clean the plates too")
        self.assertEqual(stored_task["link"], "https://example.com")

        invalid_link = self.client.post(
            f"/lists/{todo_list['id']}/tasks/{task['id']}/details",
            data={"link": "javascript:alert(1)"},
        )
        self.assertEqual(invalid_link.status_code, 400)

        dropdown_response = self.client.post(
            f"/lists/{todo_list['id']}/settings",
            data={"setting": "status_buttons_enabled", "value": "false"},
        )
        self.assertEqual(dropdown_response.status_code, 302)
        dropdown_page = self.client.get(
            f"/lists/{todo_list['id']}"
        ).get_data(as_text=True)
        self.assertIn(f'id="status-{task["id"]}" name="status"', dropdown_page)
        self.assertNotIn('data-task-status="completed"', dropdown_page)

    def test_all_tasks_creation_is_canonical_and_lists_apply_their_filter(self):
        from urllib.parse import urlsplit

        from codex.services.todo_lists import create_list, get_list
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        todo_list = create_list(self.app.config["DATA_DIR"], user["id"], "House")

        page = self.client.get("/lists/all").get_data(as_text=True)
        lists_page = self.client.get("/assets").get_data(as_text=True)
        self.assertIn('action="/lists/all/tasks"', page)
        self.assertNotIn('id="task-list-id"', page)
        self.assertNotIn("Add task to list", page)
        self.assertNotIn('class="eyebrow">Workspace', lists_page)
        self.assertNotIn("Derived view of every task", lists_page)

        response = self.client.post(
            "/lists/all/tasks",
            data={"task_name": "Wash dishes", "list_id": todo_list["id"]},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response.headers["Location"]).path, "/lists/all")
        self.assertEqual(
            get_list(
                self.app.config["DATA_DIR"],
                user["id"],
                "all",
            )["tasks"][0]["task_name"],
            "Wash dishes",
        )
        self.assertEqual(
            get_list(
                self.app.config["DATA_DIR"],
                user["id"],
                todo_list["id"],
            )["tasks"],
            [],
        )

        list_response = self.client.post(
            f"/lists/{todo_list['id']}/tasks",
            data={"task_name": "Clean kitchen"},
        )
        self.assertEqual(list_response.status_code, 302)
        self.assertEqual(
            urlsplit(list_response.headers["Location"]).path,
            f"/lists/{todo_list['id']}",
        )
        self.assertEqual(
            get_list(
                self.app.config["DATA_DIR"],
                user["id"],
                todo_list["id"],
            )["tasks"][0]["task_name"],
            "Clean kitchen",
        )

        global_response = self.client.post(
            "/lists/all/tasks",
            data={"task_name": "Plan week"},
        )
        self.assertEqual(global_response.status_code, 302)
        all_page = self.client.get("/lists/all").get_data(as_text=True)
        self.assertIn("Plan week", all_page)
        self.assertIn("Wash dishes", all_page)
        self.assertNotIn(
            "Plan week",
            self.client.get(f"/lists/{todo_list['id']}").get_data(as_text=True),
        )

    def test_saved_list_supports_multiple_filters_with_all_or_any_matching(self):
        from codex.services.todo_lists import add_task, get_list, list_lists
        from codex.services.users import create_user

        data_dir = self.app.config["DATA_DIR"]
        user = create_user(data_dir, "Test User")
        response = self.client.post(
            "/lists",
            data={
                "name": "Home focus",
                "filter_field": "tag",
                "filter_operator": "equals",
                "filter_value": "Home",
            },
        )
        self.assertEqual(response.status_code, 302)
        todo_list = list_lists(data_dir, user["id"])[0]

        rule_response = self.client.post(
            f"/lists/{todo_list['id']}/filter",
            data={
                "filter_action": "add",
                "filter_field": "blinders",
                "filter_operator": "equals",
                "filter_value": "true",
            },
        )
        self.assertEqual(rule_response.status_code, 302)

        home_blinded = add_task(
            data_dir,
            user["id"],
            "all",
            "Home focus task",
            tags="Home",
            blinders=True,
        )
        home_unblinded = add_task(
            data_dir,
            user["id"],
            "all",
            "Home regular task",
            tags="Home",
        )
        work_blinded = add_task(
            data_dir,
            user["id"],
            "all",
            "Work focus task",
            tags="Work",
            blinders=True,
        )

        and_view = get_list(data_dir, user["id"], todo_list["id"])
        self.assertEqual(
            [task["id"] for task in and_view["tasks"]],
            [home_blinded["id"]],
        )
        self.assertEqual(and_view["filter_mode"], "all")

        and_created = add_task(
            data_dir,
            user["id"],
            todo_list["id"],
            "Created with all filters",
            tags="Other",
        )
        self.assertTrue(and_created["blinders"])
        self.assertIn("Home", and_created["tags"])

        mode_response = self.client.post(
            f"/lists/{todo_list['id']}/filter",
            data={"filter_action": "mode", "filter_mode": "any"},
        )
        self.assertEqual(mode_response.status_code, 302)
        or_view = get_list(data_dir, user["id"], todo_list["id"])
        self.assertEqual(
            {task["id"] for task in or_view["tasks"]},
            {
                home_blinded["id"],
                home_unblinded["id"],
                work_blinded["id"],
                and_created["id"],
            },
        )
        list_page = self.client.get(f"/lists/{todo_list['id']}").get_data(
            as_text=True
        )
        self.assertIn(f'href="/lists/{todo_list["id"]}/settings?', list_page)
        self.assertIn(
            "Any filter (OR)",
            self.client.get(f"/lists/{todo_list['id']}/settings").get_data(as_text=True),
        )

        remove_response = self.client.post(
            f"/lists/{todo_list['id']}/filter",
            data={"filter_action": "remove", "filter_index": "1"},
        )
        self.assertEqual(remove_response.status_code, 302)
        self.assertEqual(
            len(get_list(data_dir, user["id"], todo_list["id"])["filters"]),
            1,
        )

        created_from_view = add_task(
            data_dir,
            user["id"],
            todo_list["id"],
            "New focus task",
            tags="Other",
        )
        self.assertIn(
            created_from_view["id"],
            {task["id"] for task in get_list(data_dir, user["id"], todo_list["id"])["tasks"]},
        )

    def test_saved_list_filter_shows_only_tasks_assigned_to_selected_user(self):
        from codex.services.todo_lists import add_task, create_list, list_tasks
        from codex.services.users import create_user

        data_dir = self.app.config["DATA_DIR"]
        user = create_user(data_dir, "Test User")
        assignee = create_user(data_dir, "Sam")
        other_assignee = create_user(data_dir, "Alex")
        todo_list = create_list(data_dir, user["id"], "Sam's tasks")
        matching = add_task(
            data_dir,
            user["id"],
            "all",
            "Task for Sam",
            assigned_user_id=assignee["id"],
        )
        add_task(
            data_dir,
            user["id"],
            "all",
            "Task for Alex",
            assigned_user_id=other_assignee["id"],
        )

        response = self.client.post(
            f"/lists/{todo_list['id']}/filter",
            data={
                "filter_field": "assigned_user_id",
                "filter_operator": "equals",
                "filter_assigned_user": assignee["id"],
            },
        )

        self.assertEqual(response.status_code, 302)
        filtered_tasks = list_tasks(data_dir, user["id"], todo_list["id"])
        self.assertEqual([task["id"] for task in filtered_tasks], [matching["id"]])
        page = self.client.get(f"/lists/{todo_list['id']}").get_data(as_text=True)
        self.assertIn("Task for Sam", page)
        self.assertNotIn("Task for Alex", page)

    def test_custom_attribute_filter_and_task_creation_apply_filter(self):
        from codex.services.todo_lists import get_list, list_lists
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        response = self.client.post(
            "/lists",
            data={
                "name": "Alex's chores",
                "filter_field": "attribute",
                "filter_attribute": "Person",
                "filter_operator": "equals",
                "filter_value": "Alex",
            },
        )
        self.assertEqual(response.status_code, 302)
        todo_list = list_lists(self.app.config["DATA_DIR"], user["id"])[0]
        self.assertEqual(
            todo_list["filter"],
            {"field": "attribute:Person", "operator": "equals", "value": "Alex"},
        )

        add_response = self.client.post(
            f"/lists/{todo_list['id']}/tasks",
            data={"task_name": "Wash dishes", "tags": "Home, Dishes"},
        )
        self.assertEqual(add_response.status_code, 302)
        task = get_list(
            self.app.config["DATA_DIR"],
            user["id"],
            todo_list["id"],
        )["tasks"][0]
        self.assertEqual(task["attributes"], {"Person": "Alex"})
        self.assertEqual(task["tags"], ["Home", "Dishes"])
        self.assertIn("Wash dishes", self.client.get("/lists/all").get_data(as_text=True))

        filter_update = self.client.post(
            f"/lists/{todo_list['id']}/filter",
            data={
                "filter_field": "tag",
                "filter_operator": "contains",
                "filter_value": "Home",
            },
        )
        self.assertEqual(filter_update.status_code, 302)
        self.assertEqual(
            get_list(
                self.app.config["DATA_DIR"],
                user["id"],
                todo_list["id"],
            )["tasks"][0]["id"],
            task["id"],
        )

        metadata_update = self.client.post(
            f"/lists/all/tasks/{task['id']}/details",
            data={
                "tags": "Home, Work",
                "attributes": "Person=Sam",
                "from_all_tasks": "true",
            },
        )
        self.assertEqual(metadata_update.status_code, 302)
        self.assertEqual(
            get_list(
                self.app.config["DATA_DIR"],
                user["id"],
                "all",
            )["tasks"][0]["attributes"],
            {"Person": "Sam"},
        )

    def test_enabled_list_automatically_maps_tasks(self):
        from codex.services.presets import create_preset
        from codex.services.todo_lists import create_list, get_list
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        todo_list = create_list(self.app.config["DATA_DIR"], user["id"], "House")
        preset = create_preset(
            self.app.config["DATA_DIR"],
            "Dishes",
            usual_minutes=15,
            effort_multiplier=1,
        )

        self.client.post(
            f"/lists/{todo_list['id']}/mapping",
            data={"mapping_enabled": "false"},
        )
        self.client.post(
            f"/lists/{todo_list['id']}/tasks",
            data={"task_name": "Wash dishes"},
        )
        list_after_creation = get_list(
            self.app.config["DATA_DIR"],
            user["id"],
            todo_list["id"],
        )
        self.assertEqual(list_after_creation["tasks"][0]["preset_id"], "")

        self.client.post(
            f"/lists/{todo_list['id']}/mapping",
            data={"mapping_enabled": "true"},
        )
        list_after_enabling = get_list(
            self.app.config["DATA_DIR"],
            user["id"],
            todo_list["id"],
        )
        self.assertEqual(
            list_after_enabling["tasks"][0]["preset_id"],
            preset["id"],
        )

        self.client.post(
            f"/lists/{todo_list['id']}/tasks",
            data={"task_name": "Dishes"},
        )
        list_after_second_creation = get_list(
            self.app.config["DATA_DIR"],
            user["id"],
            todo_list["id"],
        )
        self.assertEqual(
            list_after_second_creation["tasks"][1]["preset_id"],
            preset["id"],
        )

    def test_points_page_has_task_search_and_hard_overscroll_styles(self):
        markup = self.client.get("/points").get_data(as_text=True)
        css = (Path("codex/static/css/app.css")).read_text(encoding="utf-8")

        self.assertIn('id="task-search-input"', markup)
        self.assertIn("id=\"clear-task-search\"", markup)
        self.assertIn("overscroll-behavior-y: none", css)

    def test_task_wall_shows_estimated_points_per_task(self):
        from codex.services.presets import create_preset

        create_preset(
            self.app.config["DATA_DIR"],
            "Dishes",
            usual_minutes=2,
            effort_multiplier=2,
        )
        page = self.client.get("/points").get_data(as_text=True)

        self.assertIn("2.0 usual min · 4.0 estimated pts/task", page)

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

        primary_user = create_user(self.app.config["DATA_DIR"], "Test User")
        sam = create_user(self.app.config["DATA_DIR"], "Sam")
        set_ip_user(self.app.config["DATA_DIR"], "127.0.0.1", primary_user["id"])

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

    def test_assets_lists_user_profiles_and_switches_to_selected_profile(self):
        from codex.services.users import create_user

        primary_user = create_user(self.app.config["DATA_DIR"], "Test User")
        sam = create_user(self.app.config["DATA_DIR"], "Sam")
        from codex.services.dashboards import create_dashboard
        dashboard = create_dashboard(
            self.app.config["DATA_DIR"],
            primary_user["id"],
            "Primary dashboard",
        )

        page = self.client.get("/assets").get_data(as_text=True)
        self.assertIn('id="users-heading">Users</h2>', page)
        self.assertIn("Test User", page)
        self.assertIn("Sam", page)
        self.assertIn("Current profile", page)
        self.assertIn('action="/users/create"', page)

        response = self.client.post(
            "/users/select",
            data={
                "user_id": sam["id"],
                "return_to": f"/dashboards/{dashboard['id']}",
            },
            headers={"Referer": f"/dashboards/{dashboard['id']}"},
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/assets")

        from codex.services.workspace import get_active_user_id
        self.assertEqual(
            get_active_user_id(self.app.config["DATA_DIR"], "127.0.0.1"),
            sam["id"],
        )
        updated_page = self.client.get("/assets").get_data(as_text=True)
        self.assertIn("Sam", updated_page)
        self.assertIn("Switch to profile", updated_page)
        self.assertNotEqual(primary_user["id"], sam["id"])

    def test_duplicate_member_name_keeps_user_on_current_gui(self):
        from codex.services.users import create_user

        create_user(self.app.config["DATA_DIR"], "Test User")
        response = self.client.post(
            "/users/create",
            data={"display_name": "Test User", "return_to": "/points"},
            environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].startswith("/points?member_error="))
        page = self.client.get(response.headers["Location"])
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"already exists", page.data)
        self.assertIn(b"Log Points", page.data)
        self.assertIn(b"<details class=\"profile-switcher\" open>", page.data)

    def test_legacy_manager_routes_redirect_to_assets(self):
        response = self.client.get("/lists")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/assets")

        dashboard_response = self.client.get("/dashboards")
        self.assertEqual(dashboard_response.status_code, 302)
        self.assertEqual(dashboard_response.headers["Location"], "/assets")

    def test_points_gui_logs_formula_entry(self):
        from codex.services.presets import create_preset
        from codex.services.projects import create_project
        from codex.services.users import create_user
        from codex.services.points import list_points_entries

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        chores = create_project(self.app.config["DATA_DIR"], user["id"], "Chores")
        preset = create_preset(
            self.app.config["DATA_DIR"],
            "Dishes",
            usual_minutes=2,
            effort_multiplier=2,
            project_id=chores["id"],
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
        self.assertIn(b"4.0 estimated pts/task", points_page.data)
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

        user = create_user(self.app.config["DATA_DIR"], "Test User")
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

        create_user(self.app.config["DATA_DIR"], "Test User")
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

    def test_task_row_aligns_project_metadata_and_wraps_long_names(self):
        from codex.services.presets import create_preset
        from codex.services.todo_lists import add_task, create_list
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        todo_list = create_list(self.app.config["DATA_DIR"], user["id"], "House")
        add_task(
            self.app.config["DATA_DIR"],
            user["id"],
            todo_list["id"],
            "Wash dishes",
        )
        long_name = "UnbrokenTaskName" * 10
        add_task(
            self.app.config["DATA_DIR"],
            user["id"],
            todo_list["id"],
            long_name,
        )
        preset = create_preset(
            self.app.config["DATA_DIR"],
            "Dishes",
            usual_minutes=15,
            effort_multiplier=1,
        )

        page = self.client.get(f"/lists/{todo_list['id']}").get_data(as_text=True)

        self.assertNotIn('class="task-meta-row"', page)
        self.assertNotIn("Suggested preset:", page)
        self.assertIn(f'<h2 title="{long_name}">{long_name}</h2>', page)
        wash_title = '<h2 title="Wash dishes">Wash dishes</h2>'
        wash_title_index = page.index(wash_title)
        title_row_start = page.rindex('class="task-title-row"', 0, wash_title_index)
        title_row_end = page.index("</div>", title_row_start)
        title_row = page[title_row_start:title_row_end]
        self.assertIn(wash_title, title_row)
        self.assertNotIn("task-project-name", title_row)
        self.assertIn('class="task-blinders-form"', title_row)
        self.assertIn("Blinders", title_row)
        metadata_start = page.index('class="task-side-metadata"', title_row_end)
        main_end = page.index('class="task-inline-mapping-form"', metadata_start)
        metadata = page[metadata_start:main_end]
        self.assertIn('<p class="task-project-name" title="Default">Default</p>', metadata)
        self.assertIn('class="task-assignment-form"', metadata)
        status_index = page.index('class="task-status-form"', main_end)
        self.assertLess(main_end, status_index)
        css = Path("codex/static/css/app.css").read_text(encoding="utf-8")
        title_rule = css.split(".task-main h2 {", 1)[1].split("}", 1)[0]
        self.assertIn("overflow-wrap: anywhere;", title_rule)
        self.assertIn("white-space: normal;", title_rule)
        self.assertNotIn("text-overflow: ellipsis;", title_rule)
        mapping_slice = page[main_end:status_index]
        self.assertIn('<option value="" selected>Unmapped</option>', mapping_slice)
        self.assertIn(f'<option value="{preset["id"]}" >Dishes</option>', mapping_slice)

    def test_blinders_can_be_disabled_across_instance_and_per_list_or_project(self):
        from codex.services.projects import create_project, get_default_project_id
        from codex.services.todo_lists import add_task, create_list, get_list
        from codex.services.users import create_user

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        default_project_id = get_default_project_id(self.app.config["DATA_DIR"], user["id"])
        work_project = create_project(self.app.config["DATA_DIR"], user["id"], "Work")
        house_list = create_list(self.app.config["DATA_DIR"], user["id"], "House")
        work_list = create_list(
            self.app.config["DATA_DIR"],
            user["id"],
            "Work List",
            filter_field="project_id",
            filter_operator="equals",
            filter_value=work_project["id"],
        )
        house_task = add_task(
            self.app.config["DATA_DIR"],
            user["id"],
            house_list["id"],
            "Vacuum",
            blinders=True,
        )
        work_task = add_task(
            self.app.config["DATA_DIR"],
            user["id"],
            work_list["id"],
            "Submit report",
            blinders=True,
        )

        # Disable Blinders for house_list and work_project while keeping instance enabled.
        save_scope = self.client.post(
            "/settings/blinders",
            data={
                "enabled": "true",
                "allowed_list_ids": ["all", work_list["id"]],
                "allowed_project_ids": [default_project_id],
            },
        )
        self.assertEqual(save_scope.status_code, 302)

        house_page = self.client.get(f"/lists/{house_list['id']}").get_data(as_text=True)
        self.assertIn('href="/blinders"', house_page)
        self.assertNotIn('class="task-blinders-form"', house_page)
        self.assertEqual(
            self.client.post(
                f"/lists/{house_list['id']}/tasks/{house_task['id']}/blinders",
                data={"blinders": "false"},
            ).status_code,
            400,
        )

        work_page = self.client.get(f"/lists/{work_list['id']}").get_data(as_text=True)
        self.assertNotIn('class="task-blinders-form"', work_page)

        all_tasks_page = self.client.get("/lists/all").get_data(as_text=True)
        self.assertIn(
            f'action="/lists/all/tasks/{house_task["id"]}/blinders"',
            all_tasks_page,
        )
        self.assertNotIn(
            f'action="/lists/all/tasks/{work_task["id"]}/blinders"',
            all_tasks_page,
        )

        blinders_page = self.client.get("/blinders").get_data(as_text=True)
        self.assertIn("Vacuum", blinders_page)
        self.assertNotIn("Submit report", blinders_page)

        # Re-enable house_list via the list view setting toggle.
        toggle_list = self.client.post(
            f"/lists/{house_list['id']}/settings",
            data={"setting": "blinders_enabled", "value": "true"},
        )
        self.assertEqual(toggle_list.status_code, 302)
        self.assertIn(
            'class="task-blinders-form"',
            self.client.get(f"/lists/{house_list['id']}").get_data(as_text=True),
        )

        # Disable Blinders across the entire instance.
        disable_instance = self.client.post(
            "/settings/blinders",
            data={
                "allowed_list_ids": ["all", house_list["id"], work_list["id"]],
                "allowed_project_ids": [default_project_id, work_project["id"]],
            },
        )
        self.assertEqual(disable_instance.status_code, 302)
        disabled_all_page = self.client.get("/lists/all").get_data(as_text=True)
        self.assertNotIn('href="/blinders"', disabled_all_page)
        self.assertNotIn('class="task-blinders-form"', disabled_all_page)
        self.assertEqual(self.client.get("/blinders").status_code, 404)
        self.assertEqual(self.client.post("/blinders/clear").status_code, 404)
        self.assertEqual(self.client.post("/blinders/undo").status_code, 404)
        self.assertEqual(
            self.client.post(
                f"/lists/all/tasks/{house_task['id']}/blinders",
                data={"blinders": "false"},
            ).status_code,
            400,
        )
        # Existing blinders flag is preserved when disabled.
        stored_tasks = {
            item["id"]: item
            for item in get_list(self.app.config["DATA_DIR"], user["id"], "all")["tasks"]
        }
        self.assertTrue(stored_tasks[house_task["id"]]["blinders"])
        self.assertTrue(stored_tasks[work_task["id"]]["blinders"])

    def test_instance_settings_services_and_validation(self):
        from codex.bootstrap import BootstrapError, bootstrap_data
        from codex.services.users import create_user
        from codex.services.workspace import (
            InstanceSettingsError,
            get_instance_settings,
            set_ip_user_mapping,
            update_access_settings,
            update_matching_feedback_settings,
            update_sanity_check_settings,
            update_setup_complete,
        )
        from codex.storage.json_store import update_json

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        defaults = get_instance_settings(self.app.config["DATA_DIR"])
        self.assertEqual(defaults["access_mode"], "internal")
        self.assertEqual(defaults["service_port"], 5000)
        self.assertEqual(defaults["undo_window_seconds"], 3.0)
        self.assertEqual(defaults["matcher_min_score"], 0.4)
        self.assertEqual(defaults["log_animation_delay_ms"], 750)
        self.assertTrue(defaults["log_sound_enabled"])
        self.assertTrue(defaults["complete_sound_enabled"])

        update_access_settings(
            self.app.config["DATA_DIR"],
            access_mode="allow_list",
            allowed_ips=["192.168.1.10", "10.0.0.0/8", "192.168.1.10"],
            service_port=5000,
        )
        update_sanity_check_settings(
            self.app.config["DATA_DIR"],
            enabled=True,
            threshold=45,
            name="Water break",
        )
        update_matching_feedback_settings(
            self.app.config["DATA_DIR"],
            undo_window_seconds=5.5,
            matcher_min_score=0.65,
            log_animation_delay_ms=500,
            log_sound_enabled=False,
            complete_sound_enabled=True,
        )
        update_setup_complete(self.app.config["DATA_DIR"], True)
        set_ip_user_mapping(self.app.config["DATA_DIR"], "192.168.1.10", user["id"])

        updated = get_instance_settings(self.app.config["DATA_DIR"])
        self.assertEqual(updated["access_mode"], "allow_list")
        self.assertEqual(updated["allowed_ips"], ["192.168.1.10", "10.0.0.0/8"])
        self.assertEqual(
            updated["sanity_check"],
            {"enabled": True, "threshold": 45, "name": "Water break"},
        )
        self.assertEqual(updated["undo_window_seconds"], 5.5)
        self.assertEqual(updated["matcher_min_score"], 0.65)
        self.assertEqual(updated["log_animation_delay_ms"], 500)
        self.assertFalse(updated["log_sound_enabled"])
        self.assertTrue(updated["complete_sound_enabled"])
        self.assertTrue(updated["setup_complete"])
        self.assertEqual(updated["ip_users"]["192.168.1.10"], user["id"])

        set_ip_user_mapping(self.app.config["DATA_DIR"], "192.168.1.10", None)
        self.assertNotIn(
            "192.168.1.10",
            get_instance_settings(self.app.config["DATA_DIR"])["ip_users"],
        )

        with self.assertRaises(InstanceSettingsError):
            update_access_settings(
                self.app.config["DATA_DIR"],
                access_mode="allow_list",
                allowed_ips=["not-an-ip"],
                service_port=5000,
            )
        with self.assertRaises(InstanceSettingsError):
            update_access_settings(
                self.app.config["DATA_DIR"],
                access_mode="internal",
                allowed_ips=[],
                service_port=65536,
            )
        with self.assertRaises(InstanceSettingsError):
            update_matching_feedback_settings(
                self.app.config["DATA_DIR"],
                undo_window_seconds=3.0,
                matcher_min_score=1.5,
                log_animation_delay_ms=750,
                log_sound_enabled=True,
                complete_sound_enabled=True,
            )

        update_json(
            Path(self.app.config["DATA_DIR"]) / "settings.json",
            lambda doc: {**doc, "matcher_min_score": 2.0},
        )
        with self.assertRaises(BootstrapError):
            bootstrap_data(self.app.config["DATA_DIR"])
        update_json(
            Path(self.app.config["DATA_DIR"]) / "settings.json",
            lambda doc: {**doc, "matcher_min_score": 0.65, "service_port": 65536},
        )
        with self.assertRaises(BootstrapError):
            bootstrap_data(self.app.config["DATA_DIR"])

    def test_rename_user_list_dashboard_and_isolated_all_tasks_settings(self):
        from codex.services.dashboards import (
            DashboardError,
            create_dashboard,
            get_dashboard,
            rename_dashboard,
        )
        from codex.services.presets import create_preset
        from codex.services.todo_lists import (
            TodoListError,
            create_list,
            get_list,
            rename_list,
        )
        from codex.services.users import create_user, list_users
        from codex.services.workspace import update_matching_feedback_settings

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        create_user(self.app.config["DATA_DIR"], "Sam")
        rename_resp = self.client.post(
            f"/users/{user['id']}/rename",
            data={"display_name": "Eleanor", "return_to": "/assets"},
        )
        self.assertEqual(rename_resp.status_code, 302)
        self.assertEqual(rename_resp.headers["Location"], "/assets")
        self.assertEqual(list_users(self.app.config["DATA_DIR"])[0]["display_name"], "Eleanor")

        dup_resp = self.client.post(
            f"/users/{user['id']}/rename",
            data={"display_name": "sam", "return_to": "/assets"},
        )
        self.assertEqual(dup_resp.status_code, 302)
        self.assertIn("member_error=", dup_resp.headers["Location"])

        house = create_list(self.app.config["DATA_DIR"], user["id"], "House")
        renamed_list = rename_list(
            self.app.config["DATA_DIR"], user["id"], house["id"], "Home"
        )
        self.assertEqual(renamed_list["name"], "Home")
        with self.assertRaises(TodoListError):
            rename_list(self.app.config["DATA_DIR"], user["id"], "all", "Everything")

        dash = create_dashboard(self.app.config["DATA_DIR"], user["id"], "Daily")
        rename_dashboard(self.app.config["DATA_DIR"], user["id"], dash["id"], "Weekly")
        self.assertEqual(
            get_dashboard(self.app.config["DATA_DIR"], user["id"], dash["id"])["name"],
            "Weekly",
        )
        with self.assertRaises(DashboardError):
            rename_dashboard(self.app.config["DATA_DIR"], user["id"], dash["id"], " ")

        # Enabling notes/link/status/mapping on All Tasks stays isolated from saved lists.
        self.client.post(
            "/lists/all/settings",
            data={"setting": "notes_enabled", "value": "true", "return_to": "/lists/all"},
        )
        all_view = get_list(self.app.config["DATA_DIR"], user["id"], "all")
        house_view = get_list(self.app.config["DATA_DIR"], user["id"], house["id"])
        self.assertTrue(all_view["notes_enabled"])
        self.assertFalse(house_view["notes_enabled"])

        # Configured undo window and matcher threshold are honored by list routes.
        create_preset(self.app.config["DATA_DIR"], "Dishes")
        update_matching_feedback_settings(
            self.app.config["DATA_DIR"],
            undo_window_seconds=10.0,
            matcher_min_score=0.95,
            log_animation_delay_ms=750,
            log_sound_enabled=True,
            complete_sound_enabled=True,
        )
        self.client.post(
            f"/lists/{house['id']}/tasks",
            data={"task_name": "Wash dishes"},
        )
        task = get_list(self.app.config["DATA_DIR"], user["id"], house["id"])["tasks"][0]
        self.assertEqual(task["preset_id"], "")
        from time import time as now_seconds
        before_complete = now_seconds()
        status_resp = self.client.post(
            f"/lists/{house['id']}/tasks/{task['id']}/status",
            data={"status": "completed"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(status_resp.status_code, 200)
        pending = status_resp.json["pending_completion"]
        self.assertGreaterEqual(pending["expires_at"] - before_complete, 9.0)

    def test_list_and_dashboard_settings_pages_sync_with_three_dot_menus(self):
        from codex.services.dashboards import create_dashboard, get_dashboard
        from codex.services.todo_lists import create_list, get_list
        from codex.services.users import create_user
        from codex.services.workspace import (
            get_profile_settings,
            update_matching_feedback_settings,
        )

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        todo_list = create_list(self.app.config["DATA_DIR"], user["id"], "Errands")
        dashboard = create_dashboard(self.app.config["DATA_DIR"], user["id"], "Overview")

        assets_page = self.client.get("/assets").get_data(as_text=True)
        self.assertIn(
            f'href="/lists/{todo_list["id"]}/settings?return_to=%2Fassets"',
            assets_page,
        )
        self.assertIn(
            f'href="/dashboards/{dashboard["id"]}/settings?return_to=%2Fassets"',
            assets_page,
        )
        settings_hub = self.client.get(
            "/settings?section=lists-dashboards"
        ).get_data(as_text=True)
        self.assertIn(
            f'href="/lists/{todo_list["id"]}/settings?return_to=%2Fsettings%3Fsection%3Dlists-dashboards"',
            settings_hub,
        )
        self.assertIn(
            f'href="/dashboards/{dashboard["id"]}/settings?return_to=%2Fsettings%3Fsection%3Dlists-dashboards"',
            settings_hub,
        )

        # List 3-dot links directly to the draft settings page.
        list_page = self.client.get(f"/lists/{todo_list['id']}").get_data(as_text=True)
        self.assertIn(
            f'href="/lists/{todo_list["id"]}/settings?return_to=%2Flists%2F{todo_list["id"]}"',
            list_page,
        )
        self.assertNotIn('class="list-rename-form"', list_page)

        # Changes stay on the page until the single save action is submitted.
        settings_page = self.client.get(
            f"/lists/{todo_list['id']}/settings?return_to=%2Fassets"
        ).get_data(as_text=True)
        self.assertNotIn("data-in-place-settings", settings_page)
        self.assertIn("List settings", settings_page)
        self.assertIn('name="list_name"', settings_page)
        self.assertIn("Notes section", settings_page)
        self.assertIn("Save and Return", settings_page)
        self.assertIn('href="/assets">Discard and Return', settings_page)
        self.assertIn("Delete filter", settings_page)

        from codex.services.projects import get_default_project_id

        list_save = self.client.post(
            f"/lists/{todo_list['id']}/settings/save",
            data={
                "list_name": "Weekend Errands",
                "task_user_scope": "selected",
                "task_user_ids": [user["id"]],
                "visibility_control": "true",
                "filter_mode": "any",
                "filter_field": ["tag", "status"],
                "filter_attribute": ["", ""],
                "filter_operator": ["contains", "equals"],
                "filter_value": ["home", "in_progress"],
                "filter_project": ["", ""],
                "filter_assigned_user": ["", ""],
                "filter_urgency": ["", ""],
                "default_project_id": get_default_project_id(
                    self.app.config["DATA_DIR"], user["id"]
                ),
                "default_assigned_user_id": user["id"],
                "default_urgency": "",
                "mapping_enabled": "true",
                "status_buttons_enabled": "true",
                "notes_enabled": "true",
                "link_enabled": "true",
                "tags_enabled": "true",
                "attributes_enabled": "true",
                "return_to": "/assets",
            },
        )
        self.assertEqual(list_save.status_code, 302)
        self.assertEqual(list_save.headers["Location"], "/assets")
        saved_list = get_list(self.app.config["DATA_DIR"], user["id"], todo_list["id"])
        self.assertEqual(saved_list["name"], "Weekend Errands")
        self.assertEqual(saved_list["filter_mode"], "any")
        self.assertEqual(len(saved_list["filters"]), 2)
        self.assertTrue(saved_list["notes_enabled"])
        self.assertEqual(saved_list["default_assigned_user_id"], user["id"])
        self.assertEqual(saved_list["task_user_ids"], [user["id"]])

        hide_resp = self.client.post(
            f"/lists/{todo_list['id']}/hide",
            data={"hidden": "false", "return_to": f"/lists/{todo_list['id']}"},
        )
        self.assertEqual(hide_resp.status_code, 302)
        self.assertEqual(
            hide_resp.headers["Location"], f"/lists/{todo_list['id']}"
        )
        self.assertNotIn(
            todo_list["id"],
            get_profile_settings(self.app.config["DATA_DIR"], user["id"])["hidden_lists"],
        )

        # All Tasks dedicated settings page and 3-dot parity.
        all_settings = self.client.get("/lists/all/settings").get_data(as_text=True)
        self.assertIn("All Tasks", all_settings)
        self.assertIn("Notes section", all_settings)
        self.assertIn("Save and Return", all_settings)
        self.assertNotIn("Delete filter", all_settings)
        default_project_id = get_default_project_id(
            self.app.config["DATA_DIR"], user["id"]
        )
        all_project_settings = self.client.get(
            f"/lists/all/settings?project_id={default_project_id}&return_to=%2Fassets"
        ).get_data(as_text=True)
        self.assertIn(
            f'name="return_project_id" value="{default_project_id}"',
            all_project_settings,
        )
        self.assertIn('href="/assets">Discard and Return', all_project_settings)
        all_project_save = self.client.post(
            "/lists/all/settings/save",
            data={
                "return_project_id": default_project_id,
                "task_user_scope": "all",
                "task_user_ids": [user["id"]],
                "mapping_enabled": "true",
                "status_buttons_enabled": "true",
                "notes_enabled": "true",
                "link_enabled": "true",
                "tags_enabled": "true",
                "attributes_enabled": "true",
                "return_to": f"/lists/all?project_id={default_project_id}",
            },
        )
        self.assertEqual(all_project_save.status_code, 302)
        self.assertEqual(
            all_project_save.headers["Location"],
            f"/lists/all?project_id={default_project_id}",
        )

        # Dashboard three-dot links directly to a single-save settings page.
        dash_page = self.client.get(f"/dashboards/{dashboard['id']}").get_data(as_text=True)
        self.assertIn(
            f'href="/dashboards/{dashboard["id"]}/settings?return_to=%2Fdashboards%2F{dashboard["id"]}"',
            dash_page,
        )
        self.assertNotIn("Rename dashboard", dash_page)

        dash_settings = self.client.get(
            f"/dashboards/{dashboard['id']}/settings?return_to=%2Fassets"
        ).get_data(as_text=True)
        self.assertNotIn("data-in-place-settings", dash_settings)
        self.assertIn("Dashboard settings", dash_settings)
        self.assertIn("Save and Return", dash_settings)
        self.assertIn("Discard and Return", dash_settings)
        self.assertIn("Delete dashboard", dash_settings)
        dash_save = self.client.post(
            f"/dashboards/{dashboard['id']}/settings/save",
            data={
                "dashboard_name": "Weekly Points",
                "project_ids": [default_project_id],
                "user_ids": [user["id"]],
                "widget_ids": ["total", "tasks", "chart", "pie"],
                "widget_types": ["total", "tasks", "timechart", "pie"],
                "widget_time_ranges": ["all", "all", "week", "month"],
                "widget_names": ["", "", "", ""],
                "widget_start_dates": ["", "", "", ""],
                "widget_end_dates": ["", "", "", ""],
                "widget_metrics": ["project", "project", "task", "priority"],
                "return_to": "/assets",
            },
        )
        self.assertEqual(dash_save.status_code, 302)
        self.assertEqual(dash_save.headers["Location"], "/assets")
        saved_dashboard = get_dashboard(
            self.app.config["DATA_DIR"], user["id"], dashboard["id"]
        )
        self.assertEqual(saved_dashboard["name"], "Weekly Points")
        self.assertEqual(saved_dashboard["widgets"][2]["time_range"], "week")
        self.assertEqual(saved_dashboard["widgets"][3]["time_range"], "month")
        self.assertEqual(saved_dashboard["widget_metrics"]["timechart"], "task")
        self.assertNotIn("recent", [widget["type"] for widget in saved_dashboard["widgets"]])

        # Sound & animation settings flow into rendered list and points templates.
        update_matching_feedback_settings(
            self.app.config["DATA_DIR"],
            undo_window_seconds=7.0,
            matcher_min_score=0.4,
            log_animation_delay_ms=1200,
            log_sound_enabled=False,
            complete_sound_enabled=False,
        )
        updated_list_page = self.client.get(f"/lists/{todo_list['id']}").get_data(as_text=True)
        self.assertIn("const COMPLETE_SOUND_ENABLED = false;", updated_list_page)
        self.assertIn('const UNDO_WINDOW_LABEL = "7";', updated_list_page)
        updated_points_page = self.client.get("/points").get_data(as_text=True)
        self.assertIn("const LOG_SOUND_ENABLED = false;", updated_points_page)
        self.assertIn("const LOG_ANIMATION_DELAY_MS = 1200;", updated_points_page)

    def test_revamped_settings_sidebar_sections_and_lists_dashboards_hub(self):
        from codex.services.dashboards import create_dashboard, get_dashboard
        from codex.services.todo_lists import create_list, get_list
        from codex.services.users import create_user, list_users
        from codex.services.workspace import get_instance_settings

        user = create_user(self.app.config["DATA_DIR"], "Test User")
        todo_list = create_list(self.app.config["DATA_DIR"], user["id"], "Chores")
        dashboard = create_dashboard(self.app.config["DATA_DIR"], user["id"], "Stats")

        general_page = self.client.get("/settings?section=general").get_data(as_text=True)
        self.assertIn('class="settings-sidebar"', general_page)
        self.assertIn('class="settings-sidebar-divider"', general_page)
        self.assertIn("Workspace", general_page)
        self.assertIn("Points &amp; Tracker", general_page)
        self.assertIn("System", general_page)
        self.assertIn('href="/settings?section=lists-dashboards"', general_page)

        # General & Profiles: rename user, set IP mapping, mark setup complete.
        self.client.post(
            f"/users/{user['id']}/rename",
            data={"display_name": "Test User W", "return_to": "/settings?section=general"},
        )
        self.assertEqual(list_users(self.app.config["DATA_DIR"])[0]["display_name"], "Test User W")
        self.client.post(
            "/settings/general/ip-users",
            data={"ip_address": "10.0.0.5", "user_id": user["id"]},
        )
        self.client.post(
            "/settings/general/setup",
            data={"setup_complete": "true"},
        )
        instance = get_instance_settings(self.app.config["DATA_DIR"])
        self.assertEqual(instance["ip_users"]["10.0.0.5"], user["id"])
        self.assertTrue(instance["setup_complete"])

        # Lists and Dashboards hub configures list and dashboard with matching settings.
        hub_page = self.client.get("/settings?section=lists-dashboards").get_data(
            as_text=True
        )
        self.assertIn("All Tasks", hub_page)
        self.assertIn("Chores", hub_page)
        self.assertIn("Stats", hub_page)
        self.assertIn(
            f'href="/lists/{todo_list["id"]}/settings?return_to=%2Fsettings%3Fsection%3Dlists-dashboards"',
            hub_page,
        )
        self.assertIn(
            f'href="/dashboards/{dashboard["id"]}/settings?return_to=%2Fsettings%3Fsection%3Dlists-dashboards"',
            hub_page,
        )
        self.assertNotIn("Rename dashboard", hub_page)

        hub_list_save = self.client.post(
            f"/lists/{todo_list['id']}/settings",
            data={
                "setting": "notes_enabled",
                "value": "true",
                "return_to": "/settings?section=lists-dashboards",
            },
        )
        self.assertEqual(hub_list_save.status_code, 302)
        self.assertEqual(
            hub_list_save.headers["Location"], "/settings?section=lists-dashboards"
        )
        self.assertTrue(
            get_list(self.app.config["DATA_DIR"], user["id"], todo_list["id"])["notes_enabled"]
        )

        hub_dash_save = self.client.post(
            f"/dashboards/{dashboard['id']}/settings",
            data={
                "setting": "name",
                "value": "Daily Stats",
                "return_to": "/settings?section=lists-dashboards",
            },
        )
        self.assertEqual(hub_dash_save.status_code, 302)
        self.assertEqual(
            hub_dash_save.headers["Location"], "/settings?section=lists-dashboards"
        )
        self.assertEqual(
            get_dashboard(self.app.config["DATA_DIR"], user["id"], dashboard["id"])["name"],
            "Daily Stats",
        )

        # Matching, Sanity Check, and Access settings forms persist cleanly.
        self.client.post(
            "/settings/matching",
            data={
                "undo_window_seconds": "4.5",
                "matcher_min_score": "0.55",
                "log_animation_delay_ms": "900",
                "complete_sound_enabled": "true",
            },
        )
        self.client.post(
            "/settings/sanity-check",
            data={"enabled": "true", "threshold": "90", "name": "Stretch"},
        )
        bad_access = self.client.post(
            "/settings/access",
            data={"access_mode": "allow_list", "allowed_ips": "bad-ip"},
        )
        self.assertEqual(bad_access.status_code, 400)
        bad_port = self.client.post(
            "/settings/access",
            data={
                "access_mode": "internal",
                "allowed_ips": "",
                "service_port": "65536",
            },
        )
        self.assertEqual(bad_port.status_code, 400)
        self.assertEqual(
            get_instance_settings(self.app.config["DATA_DIR"])["service_port"],
            5000,
        )
        self.client.post(
            "/settings/access",
            data={
                "access_mode": "allow_list",
                "allowed_ips": "127.0.0.1\n192.168.1.0/24",
                "service_port": "8765",
            },
        )
        updated = get_instance_settings(self.app.config["DATA_DIR"])
        self.assertEqual(updated["undo_window_seconds"], 4.5)
        self.assertEqual(updated["matcher_min_score"], 0.55)
        self.assertEqual(updated["log_animation_delay_ms"], 900)
        self.assertFalse(updated["log_sound_enabled"])
        self.assertTrue(updated["complete_sound_enabled"])
        self.assertEqual(
            updated["sanity_check"],
            {"enabled": True, "threshold": 90, "name": "Stretch"},
        )
        self.assertEqual(updated["access_mode"], "allow_list")
        self.assertEqual(updated["allowed_ips"], ["127.0.0.1", "192.168.1.0/24"])
        self.assertEqual(updated["service_port"], 8765)
        self.assertEqual(self.app.config["ACCESS_MODE"], "allow_list")
        self.assertEqual(self.app.config["BIND_HOST"], "0.0.0.0")
        self.assertEqual(self.app.config["SERVICE_PORT"], 5000)
        restarted_app = create_app({"DATA_DIR": self.data_directory.name})
        self.assertEqual(restarted_app.config["SERVICE_PORT"], 8765)
        self.client.post(
            "/settings/access",
            data={"access_mode": "internal", "allowed_ips": ""},
        )
        self.assertEqual(
            get_instance_settings(self.app.config["DATA_DIR"])["access_mode"],
            "internal",
        )
        self.assertEqual(
            get_instance_settings(self.app.config["DATA_DIR"])["service_port"],
            8765,
        )
        self.assertEqual(self.app.config["ACCESS_MODE"], "internal")

    def test_user_assignment_and_task_criticality_off_by_default_and_scoped_like_blinders(self):
        from codex.services.projects import create_project, get_default_project_id
        from codex.services.todo_lists import add_task, create_list, get_list
        from codex.services.users import create_user
        from codex.services.workspace import get_instance_settings

        primary_user = create_user(self.app.config["DATA_DIR"], "Test User")
        sam = create_user(self.app.config["DATA_DIR"], "Sam")
        default_project_id = get_default_project_id(self.app.config["DATA_DIR"], primary_user["id"])
        work_project = create_project(self.app.config["DATA_DIR"], primary_user["id"], "Work")
        house_list = create_list(self.app.config["DATA_DIR"], primary_user["id"], "House")
        work_list = create_list(
            self.app.config["DATA_DIR"],
            primary_user["id"],
            "Work List",
            filter_field="project_id",
            filter_operator="equals",
            filter_value=work_project["id"],
        )
        house_first = add_task(
            self.app.config["DATA_DIR"],
            primary_user["id"],
            house_list["id"],
            "Vacuum",
        )
        house_second = add_task(
            self.app.config["DATA_DIR"],
            primary_user["id"],
            house_list["id"],
            "Fix leak",
        )
        work_task = add_task(
            self.app.config["DATA_DIR"],
            primary_user["id"],
            work_list["id"],
            "Submit report",
        )

        # Assignment is available by default; criticality remains opt-in.
        defaults = get_instance_settings(self.app.config["DATA_DIR"])
        self.assertTrue(defaults["task_assignment"]["enabled"])
        self.assertFalse(defaults["task_criticality"]["enabled"])
        default_house_page = self.client.get(f"/lists/{house_list['id']}").get_data(as_text=True)
        self.assertIn('class="task-assignment-form"', default_house_page)
        self.assertNotIn('class="task-criticality-form"', default_house_page)
        self.assertEqual(
            self.client.post(
                f"/lists/{house_list['id']}/tasks/{house_first['id']}/assignment",
                data={"assigned_user_id": sam["id"]},
            ).status_code,
            302,
        )
        self.assertEqual(
            self.client.post(
                f"/lists/{house_list['id']}/tasks/{house_second['id']}/criticality",
                data={"urgency": "critical"},
            ).status_code,
            400,
        )

        # Enable both for some lists (house_list enabled, work_list disabled) and projects.
        for slug in ("task-assignment", "task-criticality"):
            settings_page = self.client.get(f"/settings?section={slug}").get_data(as_text=True)
            self.assertIn(f'action="/settings/{slug}"', settings_page)
            save_resp = self.client.post(
                f"/settings/{slug}",
                data={
                    "enabled": "true",
                    "allowed_list_ids": ["all", house_list["id"]],
                    "allowed_project_ids": [default_project_id],
                },
            )
            self.assertEqual(save_resp.status_code, 302)

        house_page = self.client.get(f"/lists/{house_list['id']}").get_data(as_text=True)
        self.assertIn('class="task-assignment-form"', house_page)
        self.assertIn('class="task-criticality-form"', house_page)
        self.assertLess(
            house_page.index('class="task-side-metadata"'),
            house_page.index('class="task-assignment-form"'),
        )
        self.assertLess(
            house_page.index('class="task-assignment-form"'),
            house_page.index('class="task-inline-mapping-form"'),
        )
        work_page = self.client.get(f"/lists/{work_list['id']}").get_data(as_text=True)
        self.assertNotIn('class="task-assignment-form"', work_page)
        self.assertNotIn('class="task-criticality-form"', work_page)
        self.assertEqual(
            self.client.post(
                f"/lists/{work_list['id']}/tasks/{work_task['id']}/assignment",
                data={"assigned_user_id": sam["id"]},
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                f"/lists/{work_list['id']}/tasks/{work_task['id']}/criticality",
                data={"urgency": "high"},
            ).status_code,
            400,
        )

        # Update assignee and criticality on house_list; verify Critical sorts before Low.
        assign_resp = self.client.post(
            f"/lists/{house_list['id']}/tasks/{house_first['id']}/assignment",
            data={"assigned_user_id": sam["id"]},
        )
        self.assertEqual(assign_resp.status_code, 302)
        crit_resp = self.client.post(
            f"/lists/{house_list['id']}/tasks/{house_second['id']}/criticality",
            data={"urgency": "critical"},
        )
        self.assertEqual(crit_resp.status_code, 302)

        reloaded_house = self.client.get(f"/lists/{house_list['id']}").get_data(as_text=True)
        self.assertLess(reloaded_house.index("Fix leak"), reloaded_house.index("Vacuum"))
        self.assertIn(f'<option value="{sam["id"]}" selected>Sam</option>', reloaded_house)
        self.assertIn("task-criticality-critical", reloaded_house)

        # Turn both back off instance-wide and verify existing task values are preserved.
        for slug in ("task-assignment", "task-criticality"):
            self.client.post(
                f"/settings/{slug}",
                data={
                    "allowed_list_ids": ["all", house_list["id"]],
                    "allowed_project_ids": [default_project_id],
                },
            )
        disabled_house = self.client.get(f"/lists/{house_list['id']}").get_data(as_text=True)
        self.assertNotIn('class="task-assignment-form"', disabled_house)
        self.assertNotIn('class="task-criticality-form"', disabled_house)
        stored = {
            item["id"]: item
            for item in get_list(self.app.config["DATA_DIR"], primary_user["id"], "all")["tasks"]
        }
        self.assertEqual(stored[house_first["id"]]["assigned_user_id"], sam["id"])
        self.assertEqual(stored[house_second["id"]]["urgency"], "critical")

    def test_configurable_per_project_criticality_levels_and_list_creation_defaults(self):
        from codex.services.projects import create_project, get_default_project_id
        from codex.services.todo_lists import create_list, get_list
        from codex.services.users import create_user

        primary_user = create_user(self.app.config["DATA_DIR"], "Test User")
        sam = create_user(self.app.config["DATA_DIR"], "Sam")
        default_project_id = get_default_project_id(self.app.config["DATA_DIR"], primary_user["id"])
        work_project = create_project(self.app.config["DATA_DIR"], primary_user["id"], "Work")

        # Enable both user assignment and task criticality across the instance.
        for slug in ("task-assignment", "task-criticality"):
            self.client.post(
                f"/settings/{slug}",
                data={
                    "enabled": "true",
                    "allowed_list_ids": ["all"],
                    "allowed_project_ids": [default_project_id, work_project["id"]],
                },
            )

        # Customize instance default criticality levels via Settings -> Task Criticality.
        levels_resp = self.client.post(
            "/settings/task-criticality/levels",
            data={
                "level_key": ["critical", "", "low"],
                "level_label": ["Blocker", "Elevated", "Routine"],
                "level_color": ["danger", "info", "neutral"],
            },
        )
        self.assertEqual(levels_resp.status_code, 302)

        # Configure custom levels specifically for Work while Default inherits instance defaults.
        work_levels_resp = self.client.post(
            f"/settings/task-criticality/projects/{work_project['id']}",
            data={
                "mode": "custom",
                "level_key": ["", ""],
                "level_label": ["P0", "P2"],
                "level_color": ["danger", "warning"],
            },
        )
        self.assertEqual(work_levels_resp.status_code, 302)

        crit_settings_page = self.client.get("/settings?section=task-criticality").get_data(as_text=True)
        self.assertIn('value="Blocker"', crit_settings_page)
        self.assertIn('value="P0"', crit_settings_page)
        self.assertIn("Custom (2 levels)", crit_settings_page)

        # Create a saved list and configure default_project_id, default_assigned_user_id, and default_urgency.
        inbox_list = create_list(self.app.config["DATA_DIR"], primary_user["id"], "Inbox")
        self.client.post(
            "/settings/task-assignment",
            data={
                "enabled": "true",
                "allowed_list_ids": ["all", inbox_list["id"]],
                "allowed_project_ids": [default_project_id, work_project["id"]],
            },
        )
        self.client.post(
            "/settings/task-criticality",
            data={
                "enabled": "true",
                "allowed_list_ids": ["all", inbox_list["id"]],
                "allowed_project_ids": [default_project_id, work_project["id"]],
            },
        )

        self.assertEqual(
            self.client.post(
                f"/lists/{inbox_list['id']}/settings",
                data={"setting": "default_project_id", "value": work_project["id"]},
            ).status_code,
            302,
        )
        self.assertEqual(
            self.client.post(
                f"/lists/{inbox_list['id']}/settings",
                data={"setting": "default_assigned_user_id", "value": sam["id"]},
            ).status_code,
            302,
        )
        # An instance-only key cannot be saved as default_urgency for a list whose default project is Work.
        self.assertEqual(
            self.client.post(
                f"/lists/{inbox_list['id']}/settings",
                data={"setting": "default_urgency", "value": "elevated"},
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                f"/lists/{inbox_list['id']}/settings",
                data={"setting": "default_urgency", "value": "p0"},
            ).status_code,
            302,
        )

        # Verify the dedicated List settings page and task view expose the defaults.
        list_settings_html = self.client.get(f"/lists/{inbox_list['id']}/settings").get_data(as_text=True)
        self.assertIn("Default assignee for new tasks", list_settings_html)
        self.assertIn("Default criticality for new tasks", list_settings_html)
        self.assertIn(f'<option value="{sam["id"]}" selected>Sam</option>', list_settings_html)
        self.assertIn('<option value="p0" selected>P0</option>', list_settings_html)
        self.assertIn('name="default_assigned_user_id"', list_settings_html)
        self.assertIn('name="default_urgency"', list_settings_html)

        hub_html = self.client.get("/settings?section=lists-dashboards").get_data(as_text=True)
        self.assertIn(
            f'href="/lists/{inbox_list["id"]}/settings?return_to=%2Fsettings%3Fsection%3Dlists-dashboards"',
            hub_html,
        )
        self.assertNotIn("Default assignee for new tasks", hub_html)

        list_html = self.client.get(f"/lists/{inbox_list['id']}").get_data(as_text=True)
        self.assertIn('id="new-task-assignee"', list_html)
        self.assertIn('id="new-task-criticality"', list_html)

        # Creating a task without explicit assignee/urgency inherits the list's configured defaults.
        create_resp = self.client.post(
            f"/lists/{inbox_list['id']}/tasks",
            data={"task_name": "Respond to incident"},
        )
        self.assertEqual(create_resp.status_code, 302)

        # Creating a second task in Work with lower criticality P2 should sort after P0.
        self.client.post(
            f"/lists/{inbox_list['id']}/tasks",
            data={
                "task_name": "Clean up notes",
                "project_id": work_project["id"],
                "assigned_user_id": "",
                "urgency": "p2",
            },
        )
        # Also create a Default-project task using the customized instance default ("elevated").
        self.client.post(
            "/lists/all/tasks",
            data={
                "task_name": "Pay bills",
                "project_id": default_project_id,
                "urgency": "elevated",
            },
        )

        tasks_by_name = {
            item["task_name"]: item
            for item in get_list(self.app.config["DATA_DIR"], primary_user["id"], "all")["tasks"]
        }
        self.assertEqual(tasks_by_name["Respond to incident"]["project_id"], work_project["id"])
        self.assertEqual(tasks_by_name["Respond to incident"]["assigned_user_id"], sam["id"])
        self.assertEqual(tasks_by_name["Respond to incident"]["urgency"], "p0")
        self.assertEqual(tasks_by_name["Clean up notes"]["assigned_user_id"], "")
        self.assertEqual(tasks_by_name["Clean up notes"]["urgency"], "p2")
        self.assertEqual(tasks_by_name["Pay bills"]["urgency"], "elevated")

        rendered_inbox = self.client.get(f"/lists/{inbox_list['id']}").get_data(as_text=True)
        self.assertLess(rendered_inbox.index("Respond to incident"), rendered_inbox.index("Clean up notes"))
        self.assertIn("task-criticality-color-danger", rendered_inbox)
        self.assertIn("task-criticality-color-warning", rendered_inbox)

        rendered_all = self.client.get("/lists/all").get_data(as_text=True)
        self.assertIn("task-criticality-color-info", rendered_all)
        self.assertIn(">Elevated</option>", rendered_all)

        # Reverting Work back to inherit instance defaults preserves existing tasks cleanly as legacy values.
        revert_resp = self.client.post(
            f"/settings/task-criticality/projects/{work_project['id']}",
            data={"mode": "inherit"},
        )
        self.assertEqual(revert_resp.status_code, 302)
        reverted_view = self.client.get(f"/lists/{inbox_list['id']}").get_data(as_text=True)
        self.assertIn("P0 (legacy)", reverted_view)
        self.assertIn(">Blocker</option>", reverted_view)

    def test_task_status_settings_support_scopes_and_custom_intermediate_states(self):
        from codex.services.projects import create_project, get_default_project_id
        from codex.services.todo_lists import add_task, get_list
        from codex.services.users import create_user
        from codex.storage.csv_store import TASK_OUTCOMES_COLUMNS, read_csv_rows
        from codex.services.workspace import get_instance_settings

        data_dir = self.app.config["DATA_DIR"]
        primary_user = create_user(data_dir, "Test User")
        default_project_id = get_default_project_id(data_dir, primary_user["id"])
        work_project = create_project(data_dir, primary_user["id"], "Work")

        settings_response = self.client.post(
            "/settings/task-status/levels",
            data={
                "status_key": ["in_progress", "na", "on_hold", "awaiting_review"],
                "status_label": ["In progress", "N/A", "On hold", "Awaiting review"],
                "status_color": ["info", "neutral", "warning", "teal"],
            },
        )
        self.assertEqual(settings_response.status_code, 302)
        project_response = self.client.post(
            f"/settings/task-status/projects/{work_project['id']}",
            data={
                "mode": "custom",
                "status_key": ["na", "approval"],
                "status_label": ["N/A", "Approval"],
                "status_color": ["neutral", "purple"],
            },
        )
        self.assertEqual(project_response.status_code, 302)
        status_page = self.client.get("/settings?section=task-status").get_data(as_text=True)
        self.assertIn("Awaiting review", status_page)
        self.assertIn("Approval", status_page)
        self.assertIn("Completed and Rejected remain fixed terminal states", status_page)
        self.assertIn('<option value="purple">Purple</option>', status_page)

        task = add_task(
            data_dir,
            primary_user["id"],
            "all",
            "Review deployment",
            project_id=work_project["id"],
        )
        update_response = self.client.post(
            f"/lists/all/tasks/{task['id']}/status",
            data={"status": "approval"},
        )
        self.assertEqual(update_response.status_code, 302)
        saved = get_list(data_dir, primary_user["id"], "all")["tasks"][0]
        self.assertEqual(saved["status"], "approval")
        status_view = self.client.get("/lists/all").get_data(as_text=True)
        self.assertIn('data-task-status="approval"', status_view)
        self.assertIn("task-status-color-purple", status_view)
        self.assertEqual(
            read_csv_rows(
                Path(data_dir) / "task-outcomes.csv",
                TASK_OUTCOMES_COLUMNS,
            ),
            [],
        )

        pending = self.client.post(
            f"/lists/all/tasks/{task['id']}/status",
            data={"status": "completed"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(pending.status_code, 200)
        self.assertEqual(pending.json["pending_action"]["previous_status"], "approval")

        save_scope = self.client.post(
            "/settings/task-status",
            data={
                "enabled": "true",
                "allowed_list_ids": ["all"],
                "allowed_project_ids": [default_project_id],
            },
        )
        self.assertEqual(save_scope.status_code, 302)
        self.assertTrue(get_instance_settings(data_dir)["task_status"]["enabled"])
        scoped_view = self.client.get("/lists/all").get_data(as_text=True)
        self.assertNotIn('data-task-status="approval"', scoped_view)
        self.assertEqual(
            self.client.post(
                f"/lists/all/tasks/{task['id']}/status",
                data={"status": "na"},
            ).status_code,
            400,
        )


if __name__ == "__main__":
    unittest.main()
