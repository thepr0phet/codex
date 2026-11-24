import tempfile
import unittest

from codex import create_app
from codex.services.dashboards import create_dashboard, list_dashboards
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

        page = self.client.get("/dashboards")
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


if __name__ == "__main__":
    unittest.main()
