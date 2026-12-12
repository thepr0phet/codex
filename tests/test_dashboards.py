import tempfile
import unittest
from datetime import datetime
from uuid import uuid4

from codex import create_app
from codex.dashboards.engine import dashboard_data
from codex.services.dashboards import (
    create_dashboard,
    list_dashboards,
    update_dashboard_filters,
)
from codex.services.points import log_points_entry
from codex.services.presets import create_preset
from codex.services.projects import create_project, list_projects
from codex.services.todo_lists import add_task
from codex.services.users import create_user
from codex.services.workspace import get_profile_settings, set_profile_visibility
from codex.storage.csv_store import (
    POINTS_LOG_COLUMNS,
    TASK_OUTCOMES_COLUMNS,
    append_csv_row,
)


class DashboardTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.app = create_app({"DATA_DIR": self.temporary_directory.name})
        self.client = self.app.test_client()
        self.user = create_user(self.temporary_directory.name, "Test User")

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

    def test_dashboard_task_widget_can_filter_tasks_by_profile(self):
        second_user = create_user(
            self.temporary_directory.name,
            "Second User",
        )
        task = add_task(
            self.temporary_directory.name,
            second_user["id"],
            "all",
            "Task from second profile",
        )
        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "Shared tasks",
        )
        dashboard = update_dashboard_filters(
            self.temporary_directory.name,
            self.user["id"],
            dashboard["id"],
            project_ids=[],
            project_filter_enabled=False,
            user_ids=[second_user["id"]],
            user_filter_enabled=True,
            time_range="all",
            sections={"tasks": True},
        )

        data = dashboard_data(
            self.temporary_directory.name,
            self.user["id"],
            dashboard,
        )
        page = self.client.get(f"/dashboards/{dashboard['id']}")
        self.assertEqual([item["id"] for item in data["tasks"]], [task["id"]])
        self.assertIn(b"Task from second profile", page.data)
        settings_page = self.client.get(
            f"/dashboards/{dashboard['id']}/settings"
        )
        self.assertIn(b'name="widget_types"', settings_page.data)
        self.assertIn(b"Tasks", settings_page.data)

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

    def test_dashboard_user_filter_saves_selected_profiles(self):
        second_user = create_user(self.temporary_directory.name, "Morgan")
        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "My points",
        )

        response = self.client.post(
            f"/dashboards/{dashboard['id']}/settings",
            data={
                "setting": "filters",
                "project_ids": [],
                "user_ids": [self.user["id"]],
                "project_filter_enabled": "true",
                "user_filter_enabled": "true",
                "time_range": "all",
            },
        )

        self.assertEqual(response.status_code, 302)
        saved = list_dashboards(
            self.temporary_directory.name,
            self.user["id"],
        )[0]
        self.assertEqual(saved["user_ids"], [self.user["id"]])
        self.assertTrue(saved["user_filter_enabled"])
        self.assertNotIn(second_user["id"], saved["user_ids"])

    def test_dashboard_user_filter_limits_totals_and_widgets(self):
        second_user = create_user(self.temporary_directory.name, "Morgan")
        my_project = create_project(
            self.temporary_directory.name,
            self.user["id"],
            "Shared",
        )
        from codex.services.projects import update_project_access

        update_project_access(
            self.temporary_directory.name,
            self.user["id"],
            my_project["id"],
            everyone=True,
            user_ids=[],
        )
        morgan_project = my_project
        morgan_preset = create_preset(
            self.temporary_directory.name,
            "Morgan task",
            project_id=morgan_project["id"],
        )
        log_points_entry(
            self.temporary_directory.name,
            user_id=self.user["id"],
            task_name="My task",
            points=12,
            source="manual",
        )
        log_points_entry(
            self.temporary_directory.name,
            user_id=second_user["id"],
            task_name="Morgan task",
            points=8,
            source="preset",
            preset_id=morgan_preset["id"],
        )
        append_csv_row(
            f"{self.temporary_directory.name}/task-outcomes.csv",
            TASK_OUTCOMES_COLUMNS,
            {
                "row_id": "morgan-outcome-row",
                "timestamp_et": datetime.now().astimezone().isoformat(timespec="seconds"),
                "user_id": second_user["id"],
                "entry_id": "morgan-outcome-entry",
                "task_id": "morgan-outcome-task",
                "task_name": "Morgan completion",
                "outcome": "completed",
                "project_id": morgan_project["id"],
                "priority": "",
                "points": "5",
                "action": "add",
            },
        )
        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "Morgan only",
        )
        dashboard = update_dashboard_filters(
            self.temporary_directory.name,
            self.user["id"],
            dashboard["id"],
            project_ids=[my_project["id"]],
            project_filter_enabled=True,
            user_ids=[second_user["id"]],
            user_filter_enabled=True,
            time_range="all",
            widget_metrics={
                "projects": "user",
                "timechart": "user",
                "pie": "user",
            },
        )

        data = dashboard_data(
            self.temporary_directory.name,
            self.user["id"],
            dashboard,
        )

        self.assertEqual(data["total_points"], 13)
        self.assertEqual(
            {item["name"]: item["points"] for item in data["breakdown_totals"]},
            {"Morgan": 13},
        )
        self.assertEqual(
            {item["name"]: item["points"] for item in data["pie_totals"]},
            {"Morgan": 13},
        )
        self.assertEqual(
            {name for day in data["daily_totals"] for name in day["series"]},
            {"Morgan"},
        )
        self.assertEqual(
            {entry["task_name"] for entry in data["recent_entries"]},
            {"Morgan task", "Morgan completion"},
        )
        self_dashboard = update_dashboard_filters(
            self.temporary_directory.name,
            self.user["id"],
            dashboard["id"],
            project_ids=[],
            project_filter_enabled=False,
            user_ids=[self.user["id"]],
            user_filter_enabled=True,
            time_range="all",
            widget_metrics={
                "projects": "user",
                "timechart": "user",
                "pie": "user",
            },
        )
        self_data = dashboard_data(
            self.temporary_directory.name,
            self.user["id"],
            self_dashboard,
        )
        self.assertEqual(self_data["total_points"], 12)
        self.assertEqual(
            {entry["task_name"] for entry in self_data["recent_entries"]},
            {"My task"},
        )

    def test_enabled_user_filter_with_no_users_counts_no_points(self):
        log_points_entry(
            self.temporary_directory.name,
            user_id=self.user["id"],
            task_name="My task",
            points=12,
            source="manual",
        )
        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "No users",
        )
        dashboard = update_dashboard_filters(
            self.temporary_directory.name,
            self.user["id"],
            dashboard["id"],
            project_ids=[],
            project_filter_enabled=False,
            user_ids=[],
            user_filter_enabled=True,
            time_range="all",
        )

        data = dashboard_data(
            self.temporary_directory.name,
            self.user["id"],
            dashboard,
        )

        self.assertEqual(data["total_points"], 0)
        self.assertEqual(data["recent_entries"], [])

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
        self.assertIn(b"Dashboard settings", page.data)
        self.assertNotIn(b"Count points from Projects", page.data)
        settings_page = self.client.get(
            f"/dashboards/{dashboard['id']}/settings"
        )
        self.assertIn(b"Count points from Projects", settings_page.data)
        self.assertIn(b"Count points from Users", settings_page.data)
        self.assertIn(b'name="user_ids"', settings_page.data)
        self.assertIn(chores["id"].encode(), settings_page.data)
        self.assertIn(work["id"].encode(), settings_page.data)
        settings_hub = self.client.get("/settings?section=lists-dashboards")
        self.assertIn(b"Settings for Project filter menu", settings_hub.data)
        self.assertNotIn(b"Count points from Users", settings_hub.data)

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

    def test_dashboard_widgets_group_by_task_user_and_priority(self):
        create_preset(self.temporary_directory.name, "Dishes")
        log_points_entry(
            self.temporary_directory.name,
            user_id=self.user["id"],
            task_name="Dishes",
            points=12,
            source="manual",
        )
        second_user = create_user(self.temporary_directory.name, "Morgan")
        log_points_entry(
            self.temporary_directory.name,
            user_id=second_user["id"],
            task_name="Planning",
            points=8,
            source="manual",
        )
        project = create_project(
            self.temporary_directory.name,
            self.user["id"],
            "Work",
        )
        append_csv_row(
            f"{self.temporary_directory.name}/task-outcomes.csv",
            TASK_OUTCOMES_COLUMNS,
            {
                "row_id": "row-priority",
                "timestamp_et": "2026-11-27T12:00:00-05:00",
                "user_id": self.user["id"],
                "entry_id": "entry-priority",
                "task_id": "task-priority",
                "task_name": "Urgent task",
                "outcome": "completed",
                "project_id": project["id"],
                "priority": "critical",
                "points": "5",
                "action": "add",
            },
        )
        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "Grouped",
        )

        updated = update_dashboard_filters(
            self.temporary_directory.name,
            self.user["id"],
            dashboard["id"],
            project_ids=[],
            project_filter_enabled=False,
            time_range="all",
            widget_metrics={
                "projects": "task",
                "timechart": "priority",
                "pie": "user",
            },
        )
        data = dashboard_data(self.temporary_directory.name, self.user["id"], updated)
        self.assertEqual(data["total_points"], 17)
        self.assertEqual(
            {item["name"]: item["points"] for item in data["breakdown_totals"]},
            {"Dishes": 12, "Urgent task": 5},
        )
        self.assertEqual(data["pie_totals"][0]["name"], "Test User")
        self.assertEqual(
            {item["name"]: item["points"] for item in data["pie_totals"]},
            {"Test User": 17, "Morgan": 8},
        )
        self.assertEqual(
            {name for day in data["daily_totals"] for name in day["series"]},
            {"Critical", "Unspecified"},
        )

    def test_dashboard_widget_metrics_are_selectable_from_settings(self):
        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "Widget choices",
        )
        page = self.client.get(f"/dashboards/{dashboard['id']}").get_data(
            as_text=True
        )
        self.assertIn('data-widget-chart="pie"', page)
        self.assertNotIn("getElementByById", page)
        settings_page = self.client.get(
            f"/dashboards/{dashboard['id']}/settings"
        ).get_data(as_text=True)
        self.assertIn("Group points by", settings_page)
        self.assertIn("Task Type", settings_page)
        self.assertIn("User", settings_page)
        self.assertIn("Priority", settings_page)
        self.assertIn('name="widget_types"', settings_page)
        self.assertIn("Save and Return", settings_page)

        response = self.client.post(
            f"/dashboards/{dashboard['id']}/settings",
            data={
                "setting": "filters",
                "widget_controls": "true",
                "widget_projects": "priority",
                "widget_timechart": "disabled",
                "widget_pie": "user",
                "time_range": "all",
            },
        )
        self.assertEqual(response.status_code, 302)
        saved = list_dashboards(self.temporary_directory.name, self.user["id"])[0]
        self.assertEqual(
            saved["widget_metrics"],
            {
                "projects": "priority",
                "timechart": "disabled",
                "pie": "user",
            },
        )

    def test_widget_instances_can_repeat_with_independent_calendar_timeframes(self):
        preset = create_preset(self.temporary_directory.name, "Daily task")
        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "Independent periods",
        )
        default_project = next(
            project
            for project in list_projects(
                self.temporary_directory.name,
                self.user["id"],
            )
            if project["is_default"]
        )
        for date, amount in (
            ("2026-12-07T10:00:00-05:00", "5"),
            ("2026-12-02T10:00:00-05:00", "7"),
            ("2026-11-30T10:00:00-05:00", "11"),
        ):
            append_csv_row(
                f"{self.temporary_directory.name}/points-log.csv",
                POINTS_LOG_COLUMNS,
                {
                    "row_id": str(uuid4()),
                    "timestamp_et": date,
                    "user_id": self.user["id"],
                    "entry_id": str(uuid4()),
                    "task_name": preset["name"],
                    "preset_id": preset["id"],
                    "variant": "",
                    "source": "preset",
                    "points": amount,
                    "time_spent_minutes": "",
                    "action": "add",
                },
            )

        response = self.client.post(
            f"/dashboards/{dashboard['id']}/settings/save",
            data={
                "dashboard_name": dashboard["name"],
                "project_ids": [default_project["id"]],
                "user_ids": [self.user["id"]],
                "visible_in_top_bar": "true",
                "widget_ids": [
                    "today",
                    "week",
                    "month",
                    "all",
                    "today-copy",
                    "month-chart",
                    "custom-chart",
                ],
                "widget_types": [
                    "total",
                    "total",
                    "total",
                    "total",
                    "total",
                    "timechart",
                    "timechart",
                ],
                "widget_time_ranges": [
                    "day",
                    "week",
                    "month",
                    "all",
                    "day",
                    "month",
                    "custom",
                ],
                "widget_names": ["", "", "", "", "", "", "Selected dates"],
                "widget_start_dates": ["", "", "", "", "", "", "2026-12-01"],
                "widget_end_dates": ["", "", "", "", "", "", "2026-12-04"],
                "widget_metrics": [
                    "project",
                    "project",
                    "project",
                    "project",
                    "project",
                    "project",
                    "project",
                ],
            },
        )

        self.assertEqual(response.status_code, 302)
        saved = list_dashboards(self.temporary_directory.name, self.user["id"])[0]
        self.assertEqual(
            [(widget["id"], widget["type"], widget["time_range"])
             for widget in saved["widgets"]],
            [
                ("today", "total", "day"),
                ("week", "total", "week"),
                ("month", "total", "month"),
                ("all", "total", "all"),
                ("today-copy", "total", "day"),
                ("month-chart", "timechart", "month"),
                ("custom-chart", "timechart", "custom"),
            ],
        )
        data = dashboard_data(
            self.temporary_directory.name,
            self.user["id"],
            saved,
            now=datetime.fromisoformat("2026-12-07T12:00:00-05:00"),
        )
        self.assertEqual(data["widgets"]["today"]["total_points"], 5)
        self.assertEqual(data["widgets"]["week"]["total_points"], 5)
        self.assertEqual(data["widgets"]["month"]["total_points"], 12)
        self.assertEqual(data["widgets"]["all"]["total_points"], 23)
        self.assertEqual(data["widgets"]["today-copy"]["total_points"], 5)
        self.assertEqual(
            [item["date"] for item in data["widgets"]["month-chart"]["daily_totals"]],
            ["2026-12-02", "2026-12-07"],
        )
        self.assertEqual(
            [item["date"] for item in data["widgets"]["custom-chart"]["daily_totals"]],
            ["2026-12-02"],
        )
        custom_widget = next(
            widget for widget in saved["widgets"] if widget["id"] == "custom-chart"
        )
        self.assertEqual(custom_widget["name"], "Selected dates")
        self.assertEqual(custom_widget["custom_start_date"], "2026-12-01")
        self.assertEqual(custom_widget["custom_end_date"], "2026-12-04")

        page = self.client.get(f"/dashboards/{dashboard['id']}").get_data(
            as_text=True
        )
        self.assertEqual(page.count('data-widget-id="today"'), 1)
        self.assertEqual(page.count('data-widget-id="month"'), 1)
        self.assertEqual(page.count('data-widget-id="today-copy"'), 1)
        self.assertIn("Selected dates", page)
        self.assertIn("2026-12-01 to 2026-12-04", page)

    def test_recent_activity_can_be_disabled_and_has_a_bounded_scroll_list(self):
        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "Recent activity",
        )
        page = self.client.get(f"/dashboards/{dashboard['id']}").get_data(as_text=True)
        self.assertIn('data-widget-id="recent"', page)
        self.assertIn("dashboard-recent-list", page)
        settings_page = self.client.get(
            f"/dashboards/{dashboard['id']}/settings"
        ).get_data(as_text=True)
        self.assertIn('name="widget_types"', settings_page)

        response = self.client.post(
            f"/dashboards/{dashboard['id']}/settings",
            data={
                "setting": "filters",
                "widget_controls": "true",
                "widget_recent": "disabled",
                "widget_projects": "project",
                "widget_timechart": "project",
                "widget_pie": "project",
                "time_range": "all",
            },
        )
        self.assertEqual(response.status_code, 302)
        saved = list_dashboards(self.temporary_directory.name, self.user["id"])[0]
        self.assertFalse(saved["sections"]["recent"])
        disabled_page = self.client.get(
            f"/dashboards/{dashboard['id']}"
        ).get_data(as_text=True)
        self.assertNotIn('data-widget-id="recent"', disabled_page)

        self.client.post(
            f"/dashboards/{dashboard['id']}/settings",
            data={
                "setting": "filters",
                "widget_controls": "true",
                "widget_recent": "enabled",
                "widget_projects": "project",
                "widget_timechart": "project",
                "widget_pie": "project",
                "time_range": "all",
            },
        )
        enabled_page = self.client.get(
            f"/dashboards/{dashboard['id']}"
        ).get_data(as_text=True)
        self.assertIn('data-widget-id="recent"', enabled_page)

    def test_widget_order_is_persisted_by_dashboard_layout_route(self):
        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "Rearrange",
        )
        response = self.client.post(
            f"/dashboards/{dashboard['id']}/layout",
            data={"widget_order": ["pie", "total", "timechart"]},
        )
        self.assertEqual(response.status_code, 204)
        saved = list_dashboards(self.temporary_directory.name, self.user["id"])[0]
        self.assertEqual(
            saved["widget_order"],
            ["pie", "total", "timechart", "recent", "tasks", "projects"],
        )
        page = self.client.get(f"/dashboards/{dashboard['id']}").get_data(
            as_text=True
        )
        self.assertLess(page.index('data-widget-id="pie"'), page.index('data-widget-id="total"'))

    def test_settings_can_toggle_divider_and_reorder_visible_navigation_items(self):
        from codex.services.todo_lists import create_list as make_list

        todo_list = make_list(
            self.temporary_directory.name,
            self.user["id"],
            "Errands",
        )
        dashboard = create_dashboard(
            self.temporary_directory.name,
            self.user["id"],
            "Stats",
        )
        settings_page = self.client.get(
            "/settings?section=lists-dashboards"
        ).get_data(as_text=True)
        self.assertIn("Show a center divider between Dashboards and Lists", settings_page)
        self.assertIn("Show Time-Based Tasks", settings_page)
        self.assertIn("top-nav-order-table", settings_page)
        response = self.client.post(
            "/settings/navigation",
            data={
                "top_nav_divider_enabled": "true",
                "show_assets_in_top_bar": "true",
                "show_log_points_in_top_bar": "true",
                "show_time_based_tasks_in_top_bar": "true",
                "show_point_balances_in_top_bar": "true",
                "show_settings_in_top_bar": "true",
                "nav_item_order": [
                    f"list:{todo_list['id']}",
                    f"dashboard:{dashboard['id']}",
                    "list:all",
                ],
            },
        )
        self.assertEqual(response.status_code, 302)
        settings = get_profile_settings(
            self.temporary_directory.name,
            self.user["id"],
        )
        self.assertTrue(settings["top_nav_divider_enabled"])
        self.assertTrue(settings["show_assets_in_top_bar"])
        self.assertTrue(settings["show_log_points_in_top_bar"])
        self.assertTrue(settings["show_time_based_tasks_in_top_bar"])
        self.assertTrue(settings["show_point_balances_in_top_bar"])
        self.assertTrue(settings["show_settings_in_top_bar"])
        self.assertEqual(
            settings["top_nav_order"],
            [
                f"list:{todo_list['id']}",
                f"dashboard:{dashboard['id']}",
                "list:all",
            ],
        )
        nav = self.client.get(f"/dashboards/{dashboard['id']}").get_data(
            as_text=True
        )
        self.assertIn('class="nav-group-divider"', nav)
        self.assertIn('class="nav-side nav-side-dashboards"', nav)
        self.assertIn('class="nav-side nav-side-lists"', nav)
        self.assertIn('class="assets-nav', nav)
        self.assertIn('class="log-points-nav', nav)
        self.assertIn('class="settings-link', nav)
        self.assertNotIn('class="point-balances-nav', nav)
        self.assertLess(nav.index(">Stats</a>"), nav.index(">Errands</a>"))


if __name__ == "__main__":
    unittest.main()
