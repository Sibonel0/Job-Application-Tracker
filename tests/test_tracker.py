"""Standalone smoke tests with an isolated, synthetic database."""
import tempfile
import unittest
from pathlib import Path

from web import create_app


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        app = create_app({
            "TESTING": True,
            "DATABASE": str(Path(self.directory.name) / "test.sqlite3"),
            "SECRET_KEY": "test-only",
        })
        self.client = app.test_client()
        self.headers = {
            "X-CSRF-Token": self.client.get("/csrf-token").get_json()["csrf_token"]
        }
        self.payload = {
            "company": "Example Company",
            "job_title": "Analyst",
            "applied_date": "2026-01-01",
            "job_url": None,
            "status": "Applied",
        }

    def create(self):
        response = self.client.post("/applications", json=self.payload,
                                    headers=self.headers)
        self.assertEqual(response.status_code, 201)
        return response.get_json()["application"]["id"]

    def test_dashboard_and_assets(self):
        for path in ("/", "/static/style.css", "/static/app.js", "/statistics"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)

    def test_create_and_search(self):
        ident = self.create()
        rows = self.client.get("/applications?q=Example").get_json()["applications"]
        self.assertEqual([row["id"] for row in rows], [ident])

    def test_missing_csrf_is_rejected(self):
        self.assertEqual(self.client.post("/applications", json=self.payload).status_code, 400)

    def test_status_history_and_archive(self):
        ident = self.create()
        response = self.client.patch(f"/applications/{ident}/status",
                                     json={"status": "Interview"}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        history = self.client.get(f"/applications/{ident}/history").get_json()["history"]
        self.assertEqual(len(history), 2)
        self.assertEqual(self.client.post(f"/applications/{ident}/archive",
                                          headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get("/applications").get_json()["applications"], [])
        self.assertEqual(len(self.client.get(f"/applications/{ident}/history").get_json()["history"]), 2)

    def test_invalid_application(self):
        payload = dict(self.payload, applied_date="not-a-date")
        response = self.client.post("/applications", json=payload, headers=self.headers)
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
