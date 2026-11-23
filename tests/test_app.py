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


if __name__ == "__main__":
    unittest.main()
