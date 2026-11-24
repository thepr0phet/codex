import tempfile
import unittest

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
        self.assertIn(b"Dashboard overview", response.data)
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


if __name__ == "__main__":
    unittest.main()
