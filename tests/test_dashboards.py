import tempfile
import unittest

from codex import create_app
from codex.dashboards.engine import dashboard_data
from codex.services.dashboards import (
    create_dashboard,
    list_dashboards,
    update_dashboard_filters,
)
from codex.services.points import log_points_entry
from codex.services.presets import create_preset
from codex.services.projects import create_project
from codex.services.users import create_user
from codex.services.workspace import get_profile_settings, set_profile_visibility


class DashboardTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.app = create_app({"DATA_DIR": self.temporary_directory.name})
        self.client = self.app.test_client()
        self.user = create_user(self.temporary_directory.name, "Eli")

    def test_dashboard_can_be_deleted_with_confirmation_ui(self):
        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "Household",
        )
        set_profile_visibility(
            self.temporary_directory.name,
            self.user["id"],
            kind="dashboards",
            item_id=dashboard["id"],
            hidden=True,
        )

        page = self.client.get("/assets")
        self.assertIn(b"Delete this dashboard? This cannot be undone.", page.data)

        response = self.client.post(f"/dashboards/{dashboard['id']}/delete")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(list_dashboards(self.temporary_directory.name, self.user["id"]), [])
        self.assertNotIn(
            dashboard["id"],
            get_profile_settings(self.temporary_directory.name, self.user["id"])[
                "hidden_dashboards"
            ],
        )
        self.assertEqual(self.client.get(f"/dashboards/{dashboard['id']}").status_code, 404)

    def test_dashboard_counts_only_selected_project_points(self):
        chores = create_project(
            self.temporary_directory.name,
            self.user["id"],
            "Chores",
        )
        work = create_project(
            self.temporary_directory.name,
            self.user["id"],
            "Work",
        )
        dishes = create_preset(
            self.temporary_directory.name,
            "Dishes",
            project_id=chores["id"],
        )
        report = create_preset(
            self.temporary_directory.name,
            "Report",
            project_id=work["id"],
        )
        log_points_entry(
            self.temporary_directory.name,
            user_id=self.user["id"],
            task_name="Dishes",
            points=10,
            source="preset",
            preset_id=dishes["id"],
        )
        log_points_entry(
            self.temporary_directory.name,
            user_id=self.user["id"],
            task_name="Report",
            points=25,
            source="preset",
            preset_id=report["id"],
        )

        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "Chores only",
        )
        dashboard = update_dashboard_filters(
            self.temporary_directory.name,
            self.user["id"],
            dashboard["id"],
            project_ids=[chores["id"]],
            time_range="all",
        )

        data = dashboard_data(
            self.temporary_directory.name,
            self.user["id"],
            dashboard,
        )
        self.assertEqual(data["total_points"], 10)
        self.assertEqual(
            [(item["name"], item["points"]) for item in data["project_totals"]],
            [("Chores", 10)],
        )
        self.assertEqual(len(data["recent_entries"]), 1)

    def test_dashboard_filter_settings_route_saves_projects_and_time_range(self):
        chores = create_project(
            self.temporary_directory.name,
            self.user["id"],
            "Chores",
        )
        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "Filtered",
        )

        response = self.client.post(
            f"/dashboards/{dashboard['id']}/settings",
            data={
                "setting": "filters",
                "project_ids": chores["id"],
                "time_range": "30d",
                "return_to": f"/dashboards/{dashboard['id']}/settings",
            },
        )

        self.assertEqual(response.status_code, 302)
        saved = list_dashboards(
            self.temporary_directory.name,
            self.user["id"],
        )[0]
        self.assertEqual(saved["project_ids"], [chores["id"]])
        self.assertEqual(saved["time_range"], "30d")
        self.assertTrue(saved["project_filter_enabled"])

    def test_dashboard_menu_selects_projects_and_excludes_unchecked_points(self):
        chores = create_project(
            self.temporary_directory.name,
            self.user["id"],
            "Chores",
        )
        work = create_project(
            self.temporary_directory.name,
            self.user["id"],
            "Work",
        )
        dishes = create_preset(
            self.temporary_directory.name,
            "Dishes",
            project_id=chores["id"],
        )
        report = create_preset(
            self.temporary_directory.name,
            "Report",
            project_id=work["id"],
        )
        for task_name, points, preset in (
            ("Dishes", 10, dishes),
            ("Report", 25, report),
        ):
            log_points_entry(
                self.temporary_directory.name,
                user_id=self.user["id"],
                task_name=task_name,
                points=points,
                source="preset",
                preset_id=preset["id"],
            )
        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "Project filter menu",
        )

        page = self.client.get(f"/dashboards/{dashboard['id']}")
        self.assertIn(b"Count points from Projects", page.data)
        self.assertIn(chores["id"].encode(), page.data)
        self.assertIn(work["id"].encode(), page.data)

        response = self.client.post(
            f"/dashboards/{dashboard['id']}/settings",
            data={
                "setting": "filters",
                "section_controls": "true",
                "project_filter_enabled": "true",
                "project_ids": [chores["id"]],
                "time_range": "all",
            },
        )
        self.assertEqual(response.status_code, 302)

        saved = list_dashboards(
            self.temporary_directory.name,
            self.user["id"],
        )[0]
        self.assertEqual(saved["project_ids"], [chores["id"]])
        self.assertTrue(saved["project_filter_enabled"])
        filtered = dashboard_data(self.temporary_directory.name, self.user["id"], saved)
        self.assertEqual(filtered["total_points"], 10)

        self.client.post(
            f"/dashboards/{dashboard['id']}/settings",
            data={
                "setting": "filters",
                "section_controls": "true",
                "project_filter_enabled": "true",
                "time_range": "all",
            },
        )
        saved_empty = list_dashboards(
            self.temporary_directory.name,
            self.user["id"],
        )[0]
        no_projects = dashboard_data(
            self.temporary_directory.name,
            self.user["id"],
            saved_empty,
        )
        self.assertEqual(no_projects["total_points"], 0)

    def test_all_projects_dashboard_has_nonzero_project_totals(self):
        chores = create_project(
            self.temporary_directory.name,
            self.user["id"],
            "Chores",
        )
        work = create_project(
            self.temporary_directory.name,
            self.user["id"],
            "Work",
        )
        dishes = create_preset(
            self.temporary_directory.name,
            "Dishes",
            project_id=chores["id"],
        )
        report = create_preset(
            self.temporary_directory.name,
            "Report",
            project_id=work["id"],
        )
        log_points_entry(
            self.temporary_directory.name,
            user_id=self.user["id"],
            task_name="Dishes",
            points=10,
            source="preset",
            preset_id=dishes["id"],
        )
        log_points_entry(
            self.temporary_directory.name,
            user_id=self.user["id"],
            task_name="Report",
            points=25,
            source="preset",
            preset_id=report["id"],
        )
        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "All projects",
        )

        data = dashboard_data(
            self.temporary_directory.name,
            self.user["id"],
            dashboard,
        )

        totals = {item["name"]: item["points"] for item in data["project_totals"]}
        self.assertEqual(totals["Chores"], 10)
        self.assertEqual(totals["Work"], 25)
        self.assertEqual(data["pie_totals"][0]["points"], 25)
        self.assertTrue(data["daily_totals"])


if __name__ == "__main__":
    unittest.main()
