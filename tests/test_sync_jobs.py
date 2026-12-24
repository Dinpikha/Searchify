"""Browser sync jobs wrap SyncService without bypassing its lock or file claims."""

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from threading import Event
from unittest.mock import patch

from searchify.core.file_registry import FileRegistry, RegistryBusy
from searchify.core.scanner import DirectoryRules
from searchify.services.sync_jobs import SyncJobManager


class FakeSync:
    def __init__(self, fail=False, block=None):
        self.fail = fail
        self.block = block
        self.last_result = None
        self.called = None

    def sync(self, progress_callback=None, retry_failed=False, dry_run=False, directory=None):
        self.called = {"retry_failed": retry_failed, "dry_run": dry_run, "directory": directory}
        if self.block:
            self.block[0].set()
            self.block[1].wait(2)
        if self.fail:
            raise RuntimeError("sensitive provider response")
        if progress_callback:
            progress_callback(2, "scanned")
            progress_callback("private-name.md", "completed")
            progress_callback("other.md", "failed")
        self.last_result = {"report": {
            "run_id": "report-123", "run_errors": [],
            "counts": {"completed": 1, "failed": 1, "stale": 0, "skipped": 0},
            "processing": {"summary_generated": 1, "embedding_generated": 1},
        }}


class SyncJobManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.root = base / "source"
        self.root.mkdir()
        self.db = base / "index.sqlite"
        registry = FileRegistry(self.db)
        registry.initialize()
        self.root_id = registry.register(self.root, DirectoryRules.preset("documents"))
        self.instances = []

    def tearDown(self):
        for manager in self.instances:
            manager.executor.shutdown(wait=True)
        self.temp.cleanup()

    def manager(self, factory):
        manager = SyncJobManager(self.db, service_factory=factory)
        self.instances.append(manager)
        return manager

    def wait_status(self, manager, job_id, expected):
        for _ in range(100):
            job = manager.get(job_id)
            if job and job["status"] == expected:
                return job
            time.sleep(.01)
        self.fail(f"Job did not reach {expected}: {manager.get(job_id)}")

    def test_dry_run_records_real_callback_counts_without_remote_writes(self):
        calls = []
        manager = self.manager(lambda: (calls.append(FakeSync()) or calls[-1]))
        job = manager.start(self.root_id, dry_run=True)
        done = self.wait_status(manager, job["id"], "dry_run")
        self.assertEqual(done["discovered"], 2)
        self.assertEqual(done["processed"], 2)
        self.assertEqual(done["failed"], 1)
        self.assertTrue(calls[0].called["dry_run"])
        self.assertNotIn("private-name.md", str(done))
        self.assertTrue(any(event["event_type"] == "embedding_generation" for event in manager.events()))

    def test_duplicate_active_job_is_rejected_and_worker_is_serialized(self):
        entered, release = Event(), Event()
        manager = self.manager(lambda: FakeSync(block=(entered, release)))
        job = manager.start(self.root_id, dry_run=True)
        self.assertTrue(entered.wait(1))
        with self.assertRaises(RegistryBusy):
            manager.start(self.root_id, dry_run=True)
        release.set()
        self.wait_status(manager, job["id"], "dry_run")

    def test_retry_uses_sync_service_retry_failed_option(self):
        attempts = []
        def factory():
            service = FakeSync(fail=not attempts)
            attempts.append(service)
            return service
        manager = self.manager(factory)
        with patch("searchify.services.sync_jobs.settings", SimpleNamespace(SUPABASE_URL="https://configured.invalid", SUPABASE_KEY="local-test")):
            initial = manager.start(self.root_id)
            self.wait_status(manager, initial["id"], "failed")
            retried = manager.retry(initial["id"])
            self.wait_status(manager, retried["id"], "completed")
        self.assertTrue(attempts[-1].called["retry_failed"])
        self.assertEqual(manager.get(retried["id"])["retry_of"], initial["id"])

    def test_expired_job_lease_is_recorded_failed_before_new_run(self):
        manager = self.manager(lambda: FakeSync())
        old_id = "oldjob01"
        with manager.registry.connection(True) as conn:
            conn.execute(
                "INSERT INTO web_sync_jobs(id,root_id,directory,status,dry_run,created_at,lease_until) VALUES(?,?,?,'processing',1,?,?)",
                (old_id, self.root_id, str(self.root), "2020-01-01T00:00:00+00:00", time.time() - 30),
            )
        new = manager.start(self.root_id, dry_run=True)
        old = manager.get(old_id)
        self.assertEqual(old["status"], "failed")
        self.assertEqual(old["recovery_state"], "lease_expired")
        self.wait_status(manager, new["id"], "dry_run")

    def test_filtered_job_list_is_paginated(self):
        manager = self.manager(lambda: FakeSync())
        job = manager.start(self.root_id, dry_run=True)
        self.wait_status(manager, job["id"], "dry_run")
        page = manager.list(status="dry_run", query=job["id"][:5], limit=1, offset=0)
        self.assertEqual(page["total"], 1)
        self.assertEqual(page["jobs"][0]["id"], job["id"])

    def test_status_reads_do_not_create_a_missing_local_database(self):
        absent = Path(self.temp.name) / "not-created.sqlite"
        manager = SyncJobManager(absent, service_factory=FakeSync)
        self.instances.append(manager)
        self.assertEqual(manager.list(), {"jobs": [], "total": 0})
        self.assertEqual(manager.events(), [])
        self.assertFalse(absent.exists())


if __name__ == "__main__":
    unittest.main()
