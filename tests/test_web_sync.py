"""Read-only sync views and guarded browser run endpoints."""

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from searchify.core.file_registry import FileRegistry
from searchify.core.scanner import DirectoryRules
from searchify.services.sync_jobs import SyncJobManager
from searchify.web_api import app


class FakeSync:
    def __init__(self):
        self.last_result = None

    def sync(self, progress_callback=None, retry_failed=False, dry_run=False, directory=None):
        if progress_callback:
            progress_callback(2, "scanned")
            progress_callback("private.md", "completed")
        self.last_result = {"report": {
            "run_id": "test-report", "run_errors": [], "counts": {
                "completed": 1, "failed": 0, "stale": 0, "skipped": 0,
            }, "processing": {"summary_generated": 0, "embedding_generated": 0},
        }}


class SyncWebApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.root = base / "notes"
        self.root.mkdir()
        self.db = base / "index.sqlite"
        self.reports = base / "reports"
        self.config = patch("searchify.web_api.settings", SimpleNamespace(
            LOCAL_DB_PATH=self.db, REPORTS_DIR=self.reports,
        ))
        self.config.start()
        registry = FileRegistry(self.db)
        registry.initialize()
        self.root_id = registry.register(self.root, DirectoryRules.preset("documents"))
        from searchify.web_api import _sync_managers
        self.manager = SyncJobManager(self.db, service_factory=FakeSync)
        _sync_managers[str(self.db)] = self.manager
        self.client = TestClient(app)

    def tearDown(self):
        from searchify.web_api import _managers, _sync_managers
        scan_manager = _managers.pop(str(self.db), None)
        if scan_manager:
            scan_manager._executor.shutdown(wait=True)
        _sync_managers.pop(str(self.db), None)
        self.manager.executor.shutdown(wait=True)
        self.config.stop()
        self.temp.cleanup()

    def test_sync_overview_distinguishes_api_reachability_from_remote_counts(self):
        health = {"providers": {"supabase": {"status": "available"}}}
        with patch("searchify.web_api.HealthService.snapshot", return_value=health):
            response = self.client.get("/api/v1/sync/overview")
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["supabase_status"], "available")
        self.assertIsNone(payload["remote_records"])
        self.assertIsNone(payload["eligible_records"])
        self.assertTrue(payload["optional_local_first"])

    def test_start_sync_job_is_explicit_and_returns_saved_job(self):
        response = self.client.post("/api/v1/sync/jobs", json={"root_id": self.root_id, "dry_run": True})
        self.assertEqual(response.status_code, 202, response.text)
        job_id = response.json()["id"]
        for _ in range(100):
            job = self.client.get(f"/api/v1/sync/jobs/{job_id}").json()
            if job["status"] == "dry_run":
                break
            time.sleep(.01)
        self.assertEqual(job["status"], "dry_run")
        self.assertEqual(job["processed"], 1)
        self.assertNotIn("owner", job)
        self.assertNotIn("private.md", str(job))

    def test_activity_filters_and_pages_actual_events(self):
        self.manager.record_event("directory_registered", "completed", "Registered from test.", root_id=self.root_id)
        self.manager.record_event("sync_failed", "failed", "Sync failed from test.", root_id=self.root_id)
        response = self.client.get("/api/v1/activity?status=failed&operation=sync_failed&limit=1&offset=0")
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["events"][0]["category"], "sync_failed")
        self.assertEqual(payload["events"][0]["source"], "Browser activity journal")


if __name__ == "__main__":
    unittest.main()
