"""API and service behavior for explicit local directory management."""

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from searchify.core.file_registry import FileRegistry
from searchify.web_api import app


RULES = {
    "include": ["*"],
    "exclude": [".git/**", "**/node_modules/**"],
    "extensions": [".txt", ".md"],
    "max_size": 2097152,
    "sync_enabled": True,
    "profile": "documents",
    "ai": "inherit",
}


class DirectoryApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.root = base / "notes"
        self.root.mkdir()
        (self.root / "readme.md").write_text("Directory scan test", encoding="utf-8")
        self.db = base / "searchify.sqlite"
        self.settings = patch("searchify.web_api.settings", SimpleNamespace(LOCAL_DB_PATH=self.db))
        self.settings.start()
        self.addCleanup(self.settings.stop)
        self.client = TestClient(app)

    def tearDown(self):
        from searchify.web_api import _managers, _selections

        manager = _managers.pop(str(self.db), None)
        if manager:
            manager._executor.shutdown(wait=True)
        _selections.clear()
        self.temp.cleanup()

    def select_folder(self):
        with patch("searchify.web_api.subprocess.run") as picker:
            picker.return_value = SimpleNamespace(returncode=0, stdout=f"{self.root}\n")
            response = self.client.post("/api/v1/directories/pick")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def register(self, rules=None, start_scan=False):
        selection = self.select_folder()
        response = self.client.post("/api/v1/directories", json={
            "selection_id": selection["selection_id"],
            "rules": rules or RULES,
            "start_scan": start_scan,
        })
        return response

    def test_picker_selection_is_required_and_single_use(self):
        response = self.client.post("/api/v1/directories", json={"selection_id": "x" * 32, "rules": RULES})
        self.assertEqual(response.status_code, 403)
        registered = self.register()
        self.assertEqual(registered.status_code, 201, registered.text)
        self.assertEqual(Path(registered.json()["path"]), self.root.resolve())
        self.assertEqual(registered.json()["scan_status"], "idle")

    def test_duplicate_registration_and_invalid_rules_are_rejected(self):
        invalid = {**RULES, "extensions": [".exe"]}
        self.assertEqual(self.register(invalid).status_code, 422)
        self.assertEqual(self.register().status_code, 201)
        self.assertEqual(self.register().status_code, 409)

    def test_rules_update_and_files_listing_use_registered_index(self):
        root = self.register().json()
        response = self.client.put(f"/api/v1/directories/{root['id']}/rules", json={**RULES, "include": ["docs/**"]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["rules"]["include"], ["docs/**"])
        # Restore a matching rule before scanning.
        self.client.put(f"/api/v1/directories/{root['id']}/rules", json=RULES)
        job_response = self.client.post(f"/api/v1/directories/{root['id']}/scan")
        self.assertEqual(job_response.status_code, 202, job_response.text)
        for _ in range(100):
            jobs = self.client.get(f"/api/v1/directories/{root['id']}/jobs").json()
            if jobs and jobs[0]["status"] in ("completed", "failed"):
                break
            time.sleep(0.02)
        self.assertEqual(jobs[0]["status"], "completed", jobs[0])
        self.assertEqual(jobs[0]["processed"], 1)
        files = self.client.get(f"/api/v1/directories/{root['id']}/files").json()
        self.assertEqual(files["total"], 1)
        self.assertEqual(files["files"][0]["name"], "readme.md")
        first_indexed_at = files["files"][0]["indexed_at"]
        second = self.client.post(f"/api/v1/directories/{root['id']}/scan")
        self.assertEqual(second.status_code, 202)
        for _ in range(100):
            jobs = self.client.get(f"/api/v1/directories/{root['id']}/jobs").json()
            if jobs and jobs[0]["status"] in ("completed", "failed"):
                break
            time.sleep(0.02)
        self.assertEqual(jobs[0]["status"], "completed")
        files_after = self.client.get(f"/api/v1/directories/{root['id']}/files").json()
        self.assertEqual(files_after["files"][0]["indexed_at"], first_indexed_at)

    def test_scan_rejects_concurrent_request_and_remove_preserves_source_files(self):
        root = self.register().json()
        from searchify.web_api import _manager

        manager = _manager()
        entered = __import__("threading").Event()
        release = __import__("threading").Event()
        original_scan = __import__("searchify.core.scanner", fromlist=["Scanner"]).Scanner.scan

        def blocked_scan(scanner, *args, **kwargs):
            entered.set()
            release.wait(2)
            return original_scan(scanner, *args, **kwargs)

        with patch("searchify.core.scanner.Scanner.scan", blocked_scan):
            first = manager.start_scan(root["id"])
            self.assertTrue(entered.wait(1))
            second = self.client.post(f"/api/v1/directories/{root['id']}/scan")
            self.assertEqual(second.status_code, 409)
            release.set()
            for _ in range(100):
                state = manager.jobs(limit=1, root_id=root["id"])[0]["status"]
                if state == "completed":
                    break
                time.sleep(0.02)
        self.assertIn(first["status"], ("pending", "processing"))
        response = self.client.delete(f"/api/v1/directories/{root['id']}")
        self.assertEqual(response.status_code, 204)
        self.assertTrue((self.root / "readme.md").is_file())
        self.assertEqual(FileRegistry(self.db).directories(), [])
        manager._executor.shutdown(wait=True)

    def test_cancelled_picker_does_not_register(self):
        with patch("searchify.web_api.subprocess.run") as picker:
            picker.return_value = SimpleNamespace(returncode=1, stdout="")
            response = self.client.post("/api/v1/directories/pick")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.db.exists())

    def test_picker_rejects_protected_folder_and_failed_scan_is_reported(self):
        protected = self.root / ".private"
        protected.mkdir()
        with patch("searchify.web_api.subprocess.run") as picker:
            picker.return_value = SimpleNamespace(returncode=0, stdout=f"{protected}\n")
            response = self.client.post("/api/v1/directories/pick")
        self.assertEqual(response.status_code, 422)
        root = self.register().json()
        from searchify.web_api import _manager

        manager = _manager()
        with patch("searchify.core.scanner.Scanner.scan", side_effect=RuntimeError("private provider detail")):
            manager.start_scan(root["id"])
            for _ in range(100):
                job = manager.jobs(limit=1, root_id=root["id"])[0]
                if job["status"] == "failed":
                    break
                time.sleep(0.02)
        self.assertEqual(job["status"], "failed")
        self.assertNotIn("private provider detail", job["error"])


if __name__ == "__main__":
    unittest.main()
