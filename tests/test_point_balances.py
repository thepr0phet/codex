import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from codex import create_app
from codex.services.point_balances import (
    PointBalanceError,
    adjust_point_balance,
    get_point_balances_document,
    is_point_balance_user_enabled,
    point_balance_overview,
    purchase_point_balance_item,
    update_point_balance_settings,
)
from codex.services.points import log_points_entry
from codex.services.presets import create_preset
from codex.services.projects import create_project
from codex.services.users import create_user
from codex.storage.csv_store import (
    TASK_OUTCOMES_COLUMNS,
    append_csv_row,
)


class PointBalanceTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.data_dir = Path(self.temporary_directory.name) / "data"
        self.app = create_app({"DATA_DIR": str(self.data_dir)})
        self.client = self.app.test_client()
        self.user = create_user(self.data_dir, "Test User")

    def configure(self, **overrides):
        values = {
            "enabled": True,
            "hide_from_top_bar": False,
            "user_scope": "all",
            "user_ids": [],
            "balance_mode": "per_user",
            "project_scope": "all",
            "project_ids": [],
            "items": [],
        }
        values.update(overrides)
        return update_point_balance_settings(self.data_dir, **values)

    def log_preset_points(self, user_id, name, amount, project_id=""):
        preset = create_preset(
            self.data_dir,
            name,
            project_id=project_id,
        )
        log_points_entry(
            self.data_dir,
            user_id=user_id,
            task_name=name,
            points=amount,
            source="preset",
            preset_id=preset["id"],
        )
        return preset

    def log_outcome(self, user_id, project_id, outcome, amount):
        append_csv_row(
            self.data_dir / "task-outcomes.csv",
            TASK_OUTCOMES_COLUMNS,
            {
                "row_id": str(uuid4()),
                "timestamp_et": "2026-12-07T12:00:00-05:00",
                "user_id": user_id,
                "entry_id": str(uuid4()),
                "task_id": str(uuid4()),
                "task_name": "Completed work",
                "outcome": outcome,
                "project_id": project_id,
                "priority": "",
                "points": str(amount),
                "action": "add",
            },
        )

    def test_selected_projects_include_points_and_completed_outcomes_only(self):
        work = create_project(self.data_dir, self.user["id"], "Work")
        self.log_preset_points(self.user["id"], "Work item", 20, work["id"])
        self.log_preset_points(self.user["id"], "Default item", 50)
        self.log_outcome(self.user["id"], work["id"], "completed", 7)
        self.log_outcome(self.user["id"], work["id"], "rejected", 0)
        self.configure(project_scope="selected", project_ids=[work["id"]])

        overview = point_balance_overview(self.data_dir, self.user["id"])

        self.assertEqual(overview["columns"][0]["balance"], 27)

    def test_purchases_and_manual_adjustments_update_balance_atomically(self):
        self.log_preset_points(self.user["id"], "Work", 50)
        document = self.configure(
            items=[
                {"id": "", "name": "Available item", "cost": "30", "enabled": True},
                {"id": "", "name": "Disabled item", "cost": "1", "enabled": False},
            ]
        )
        available_item = document["items"][0]
        self.assertEqual(
            [item["name"] for item in point_balance_overview(
                self.data_dir,
                self.user["id"],
            )["columns"][0]["items"]],
            ["Available item"],
        )

        purchase_point_balance_item(
            self.data_dir,
            actor_user_id=self.user["id"],
            account_user_id=self.user["id"],
            item_id=available_item["id"],
        )
        self.assertEqual(
            point_balance_overview(self.data_dir, self.user["id"])["columns"][0]["balance"],
            20,
        )
        with self.assertRaisesRegex(PointBalanceError, "not enough points"):
            purchase_point_balance_item(
                self.data_dir,
                actor_user_id=self.user["id"],
                account_user_id=self.user["id"],
                item_id=available_item["id"],
            )

        adjust_point_balance(
            self.data_dir,
            actor_user_id=self.user["id"],
            account_user_id=self.user["id"],
            operation="add",
            amount="5",
        )
        adjust_point_balance(
            self.data_dir,
            actor_user_id=self.user["id"],
            account_user_id=self.user["id"],
            operation="subtract",
            amount="25",
        )
        self.assertEqual(
            point_balance_overview(self.data_dir, self.user["id"])["columns"][0]["balance"],
            0,
        )
        with self.assertRaisesRegex(PointBalanceError, "not enough points"):
            adjust_point_balance(
                self.data_dir,
                actor_user_id=self.user["id"],
                account_user_id=self.user["id"],
                operation="subtract",
                amount="0.25",
            )

    def test_combined_mode_uses_one_shared_balance_for_all_users(self):
        second_user = create_user(self.data_dir, "Second User")
        log_points_entry(
            self.data_dir,
            user_id=self.user["id"],
            task_name="First",
            points=15,
            source="manual",
        )
        log_points_entry(
            self.data_dir,
            user_id=second_user["id"],
            task_name="Second",
            points=8,
            source="manual",
        )
        document = self.configure(
            balance_mode="combined",
            items=[{"id": "", "name": "Reward", "cost": "20", "enabled": True}],
        )

        overview = point_balance_overview(self.data_dir, self.user["id"])

        self.assertEqual(len(overview["columns"]), 1)
        self.assertEqual(overview["columns"][0]["label"], "Shared balance")
        self.assertEqual(overview["columns"][0]["balance"], 23)
        purchase_point_balance_item(
            self.data_dir,
            actor_user_id=self.user["id"],
            account_user_id=self.user["id"],
            item_id=document["items"][0]["id"],
        )
        self.assertEqual(
            point_balance_overview(self.data_dir, second_user["id"])["columns"][0][
                "balance"
            ],
            3,
        )

    def test_selected_user_scope_limits_access_and_balance_columns(self):
        second_user = create_user(self.data_dir, "Second User")
        self.configure(user_scope="selected", user_ids=[second_user["id"]])

        self.assertFalse(
            is_point_balance_user_enabled(
                get_point_balances_document(self.data_dir),
                self.user["id"],
            )
        )
        self.assertTrue(
            is_point_balance_user_enabled(
                get_point_balances_document(self.data_dir),
                second_user["id"],
            )
        )
        self.assertEqual(
            point_balance_overview(self.data_dir, second_user["id"])["columns"][0][
                "user_id"
            ],
            second_user["id"],
        )

    def test_page_settings_purchase_confirmation_and_top_bar_visibility(self):
        self.log_preset_points(self.user["id"], "Earn", 15)
        document = self.configure(
            items=[{"id": "", "name": "Reward", "cost": "10", "enabled": True}]
        )
        item = document["items"][0]

        page = self.client.get("/point-balances")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"point-balance-total", page.data)
        self.assertIn(b"data-confirm-title=\"Confirm purchase\"", page.data)
        self.assertIn(b'href="/point-balances"', page.data)
        self.assertNotIn(b'class="point-balances-nav', page.data)
        settings = self.client.get("/settings?section=point-balances")
        self.assertIn(b"Spending items", settings.data)
        self.assertIn(b'name="item_names"', settings.data)

        self.client.post(
            "/settings/navigation",
            data={"show_point_balances_in_top_bar": "true"},
        )
        visible_nav_page = self.client.get("/point-balances").get_data(as_text=True)
        self.assertIn('class="point-balances-nav', visible_nav_page)

        purchase = self.client.post(
            "/point-balances/purchase",
            data={
                "account_user_id": self.user["id"],
                "item_id": item["id"],
            },
        )
        self.assertEqual(purchase.status_code, 302)
        self.assertEqual(
            point_balance_overview(self.data_dir, self.user["id"])["columns"][0][
                "balance"
            ],
            5,
        )

        saved = self.client.post(
            "/settings/point-balances",
            data={
                "enabled": "true",
                "hide_from_top_bar": "true",
                "user_scope": "all",
                "balance_mode": "per_user",
                "project_scope": "all",
                "item_ids": [item["id"]],
                "item_names": ["Reward"],
                "item_costs": ["10"],
                "item_enabled_indices": ["0"],
            },
        )
        self.assertEqual(saved.status_code, 302)
        hidden_nav_page = self.client.get("/point-balances").get_data(as_text=True)
        self.assertNotIn('class="point-balances-nav', hidden_nav_page)
        self.assertIn("Point Balances", hidden_nav_page)
        self.assertIn('class="profile-menu-link" href="/point-balances"', hidden_nav_page)


if __name__ == "__main__":
    unittest.main()
