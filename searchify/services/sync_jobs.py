"""Durable browser sync-run records around the existing SyncService.

This module owns presentation-level job history only. SyncService remains the
only execution engine and retains the workspace lock, file claims, CAS and
recovery behavior. Activity details deliberately contain no file names.
"""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from searchify.config.settings import settings
from searchify.core.file_registry import FileRegistry, RegistryBusy

LEASE_SECONDS = 60
HEARTBEAT_SECONDS = 15
JOB_STATES = {"queued", "processing", "completed", "failed", "dry_run"}


def _now():
    return datetime.now(timezone.utc).isoformat()


class SyncJobManager:
    """Schedule one SyncService run at a time and persist safe job summaries."""

    def __init__(self, db_path=None, service_factory=None):
        self.registry = FileRegistry(db_path or settings.LOCAL_DB_PATH)
        self.service_factory = service_factory
        self.executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="searchify-sync"
        )
        self._guard = threading.Lock()
        self._active: set[str] = set()
        if not self.registry.path.is_file():
            return
        self.registry.initialize()
        with self.registry.connection(True) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS web_sync_jobs (
                id TEXT PRIMARY KEY,
                root_id INTEGER,
                directory TEXT NOT NULL,
                status TEXT NOT NULL,
                dry_run INTEGER NOT NULL,
                retry_failed INTEGER NOT NULL DEFAULT 0,
                retry_of TEXT,
                owner TEXT,
                lease_until REAL,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                heartbeat_at TEXT,
                discovered INTEGER NOT NULL DEFAULT 0,
                processed INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0,
                report_id TEXT,
                recovery_state TEXT,
                error TEXT
            )""")
            conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS web_sync_one_active
                ON web_sync_jobs((1)) WHERE status IN ('queued','processing')""")
            conn.execute("""CREATE TABLE IF NOT EXISTS web_activity_events (
                id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                root_id INTEGER,
                job_id TEXT,
                status TEXT NOT NULL,
                detail TEXT NOT NULL
            )""")

    def record_event(self, event_type, status, detail, root_id=None, job_id=None):
        """Persist one short, curated event; callers must not pass file content."""
        if not self.registry.path.is_file():
            return
        with self.registry.connection(True) as conn:
            conn.execute(
                "INSERT INTO web_activity_events(id,event_type,occurred_at,root_id,job_id,status,detail) VALUES(?,?,?,?,?,?,?)",
                (
                    uuid.uuid4().hex,
                    event_type[:60],
                    _now(),
                    root_id,
                    job_id,
                    status[:30],
                    detail[:240],
                ),
            )

    def _event(self, conn, event_type, status, detail, root_id=None, job_id=None):
        conn.execute(
            "INSERT INTO web_activity_events(id,event_type,occurred_at,root_id,job_id,status,detail) VALUES(?,?,?,?,?,?,?)",
            (
                uuid.uuid4().hex,
                event_type,
                _now(),
                root_id,
                job_id,
                status,
                detail[:240],
            ),
        )

    def _expire_stale(self, conn):
        now = time.time()
        rows = conn.execute(
            "SELECT id,root_id FROM web_sync_jobs WHERE status IN ('queued','processing') AND (lease_until IS NULL OR lease_until < ?)",
            (now,),
        ).fetchall()
        for row in rows:
            conn.execute(
                "UPDATE web_sync_jobs SET status='failed',finished_at=?,recovery_state=?,error=? WHERE id=? AND status IN ('queued','processing') AND (lease_until IS NULL OR lease_until < ?)",
                (
                    _now(),
                    "lease_expired",
                    "The sync worker stopped before recording completion.",
                    row["id"],
                    now,
                ),
            )
            self._event(
                conn,
                "sync_recovery",
                "failed",
                "Worker lease expired. A later approved SyncService run can recover eligible file claims.",
                row["root_id"],
                row["id"],
            )

    def _scope(self, root_id):
        roots = self.registry.directories()
        if root_id is not None:
            row = next((item for item in roots if item["id"] == root_id), None)
            if row is None:
                raise KeyError("Registered directory was not found.")
            if not self.registry.rules(root_id).sync_enabled:
                raise ValueError(
                    "Remote synchronization is turned off for this directory."
                )
            return row["path"]
        enabled = [row for row in roots if self.registry.rules(row["id"]).sync_enabled]
        if not enabled:
            raise ValueError(
                "No registered directory has remote synchronization enabled."
            )
        return "All sync-enabled directories"

    def start(self, root_id=None, dry_run=False, retry_failed=False, retry_of=None):
        if retry_failed and dry_run:
            raise ValueError("A retry must be an actual sync run.")
        directory = self._scope(root_id)
        if not dry_run and (not settings.SUPABASE_URL or not settings.SUPABASE_KEY):
            raise ValueError("Supabase is not configured for this workspace.")
        job_id, owner = uuid.uuid4().hex, uuid.uuid4().hex
        try:
            with self.registry.connection(True) as conn:
                conn.execute("BEGIN IMMEDIATE")
                self._expire_stale(conn)
                active = conn.execute(
                    "SELECT id FROM web_sync_jobs WHERE status IN ('queued','processing') LIMIT 1"
                ).fetchone()
                if active:
                    raise RegistryBusy("A sync run is already active.")
                conn.execute(
                    "INSERT INTO web_sync_jobs(id,root_id,directory,status,dry_run,retry_failed,retry_of,owner,lease_until,created_at,heartbeat_at) VALUES(?,?,?,'queued',?,?,?,?,?,?,?)",
                    (
                        job_id,
                        root_id,
                        directory,
                        int(dry_run),
                        int(retry_failed),
                        retry_of,
                        owner,
                        time.time() + LEASE_SECONDS,
                        _now(),
                        _now(),
                    ),
                )
                self._event(
                    conn,
                    "sync_preview" if dry_run else "sync_started",
                    "queued",
                    "A dry-run preview was queued."
                    if dry_run
                    else "An explicitly requested sync was queued.",
                    root_id,
                    job_id,
                )
        except sqlite3.IntegrityError:
            raise RegistryBusy("A sync run is already active.") from None
        with self._guard:
            self._active.add(job_id)
        self.executor.submit(self._run, job_id, owner, root_id, dry_run, retry_failed)
        return self.get(job_id)

    def retry(self, job_id):
        job = self.get(job_id)
        if job is None:
            raise KeyError("Sync job was not found.")
        if job["status"] != "failed":
            raise ValueError("Only failed sync jobs can be retried.")
        if job["dry_run"]:
            raise ValueError("A dry-run preview has no remote work to retry.")
        return self.start(
            job["root_id"], dry_run=False, retry_failed=True, retry_of=job_id
        )

    def _lease_heartbeat(self, job_id, owner, stop):
        while not stop.wait(HEARTBEAT_SECONDS):
            with self.registry.connection(True) as conn:
                changed = conn.execute(
                    "UPDATE web_sync_jobs SET heartbeat_at=?,lease_until=? WHERE id=? AND owner=? AND status IN ('queued','processing')",
                    (_now(), time.time() + LEASE_SECONDS, job_id, owner),
                ).rowcount
            if changed != 1:
                return

    def _run(self, job_id, owner, root_id, dry_run, retry_failed):
        stop = threading.Event()
        heartbeat = threading.Thread(
            target=self._lease_heartbeat, args=(job_id, owner, stop), daemon=True
        )
        heartbeat.start()
        service = None
        try:
            with self.registry.connection(True) as conn:
                claimed = conn.execute(
                    "UPDATE web_sync_jobs SET status='processing',started_at=?,heartbeat_at=?,lease_until=? WHERE id=? AND owner=? AND status='queued'",
                    (_now(), _now(), time.time() + LEASE_SECONDS, job_id, owner),
                ).rowcount
            if claimed != 1:
                return
            service = self.service_factory() if self.service_factory else None
            if service is None:
                from searchify.services.sync_service import SyncService

                service = SyncService(db_path=self.registry.path)
            directory = (
                next(
                    (
                        row["path"]
                        for row in self.registry.directories()
                        if row["id"] == root_id
                    ),
                    None,
                )
                if root_id is not None
                else None
            )

            def progress(value, event):
                with self.registry.connection(True) as conn:
                    if event == "scanned" and type(value) is int:
                        conn.execute(
                            "UPDATE web_sync_jobs SET discovered=? WHERE id=? AND owner=?",
                            (value, job_id, owner),
                        )
                    elif event in {"completed", "failed", "stale", "skipped"}:
                        conn.execute(
                            "UPDATE web_sync_jobs SET processed=processed+1,failed=failed+? WHERE id=? AND owner=?",
                            (int(event == "failed"), job_id, owner),
                        )

            service.sync(
                progress_callback=progress,
                retry_failed=retry_failed,
                dry_run=dry_run,
                directory=directory if root_id is not None else None,
            )
            result = service.last_result or {}
            report = (
                result.get("report") if isinstance(result.get("report"), dict) else {}
            )
            counts = (
                report.get("counts") if isinstance(report.get("counts"), dict) else {}
            )
            run_errors = (
                report.get("run_errors")
                if isinstance(report.get("run_errors"), list)
                else []
            )
            final_status = (
                "dry_run" if dry_run else "failed" if run_errors else "completed"
            )
            failed = counts.get("failed") if type(counts.get("failed")) is int else 0
            processed = sum(
                counts.get(key, 0)
                for key in ("completed", "failed", "stale", "skipped")
                if type(counts.get(key)) is int
            )
            report_id = (
                report.get("run_id") if isinstance(report.get("run_id"), str) else None
            )
            detail = (
                "Sync finished with recorded errors."
                if run_errors
                else "Sync run finished."
                if not dry_run
                else "Dry-run preview finished; no remote writes were made."
            )
            with self.registry.connection(True) as conn:
                conn.execute(
                    "UPDATE web_sync_jobs SET status=?,finished_at=?,lease_until=NULL,processed=?,failed=?,report_id=?,error=?,recovery_state=NULL WHERE id=? AND owner=? AND status='processing'",
                    (
                        final_status,
                        _now(),
                        processed,
                        failed,
                        report_id,
                        "The sync encountered an error. Review the saved report."
                        if run_errors
                        else None,
                        job_id,
                        owner,
                    ),
                )
                self._event(
                    conn,
                    "sync_completed"
                    if final_status in {"completed", "dry_run"}
                    else "sync_failed",
                    final_status,
                    detail,
                    root_id,
                    job_id,
                )
                processing = (
                    report.get("processing")
                    if isinstance(report.get("processing"), dict)
                    else {}
                )
                for key, event_type, label in (
                    ("summary_generated", "summary_generation", "Summaries generated"),
                    (
                        "embedding_generated",
                        "embedding_generation",
                        "Embeddings generated",
                    ),
                ):
                    count = processing.get(key)
                    if type(count) is int and count > 0:
                        self._event(
                            conn,
                            event_type,
                            "completed",
                            f"{count} {label.casefold()} during this run.",
                            root_id,
                            job_id,
                        )
        except Exception as error:  # noqa: BLE001 - persist terminal state for any worker failure.
            message = (
                "Another Searchify operation is using the workspace."
                if isinstance(error, RegistryBusy)
                else "The sync could not complete. Check connection and saved job details."
            )
            result = (
                service.last_result
                if service is not None and isinstance(service.last_result, dict)
                else {}
            )
            report = (
                result.get("report") if isinstance(result.get("report"), dict) else {}
            )
            counts = (
                report.get("counts") if isinstance(report.get("counts"), dict) else {}
            )
            processed = sum(
                counts.get(key, 0)
                for key in ("completed", "failed", "stale", "skipped")
                if type(counts.get(key)) is int
            )
            failed = counts.get("failed") if type(counts.get("failed")) is int else 0
            report_id = (
                report.get("run_id") if isinstance(report.get("run_id"), str) else None
            )
            with self.registry.connection(True) as conn:
                conn.execute(
                    "UPDATE web_sync_jobs SET status='failed',finished_at=?,lease_until=NULL,error=?,recovery_state=?,processed=?,failed=?,report_id=? WHERE id=? AND owner=? AND status IN ('queued','processing')",
                    (
                        _now(),
                        message,
                        "workspace_busy" if isinstance(error, RegistryBusy) else None,
                        processed,
                        failed,
                        report_id,
                        job_id,
                        owner,
                    ),
                )
                self._event(conn, "sync_failed", "failed", message, root_id, job_id)
        finally:
            stop.set()
            heartbeat.join(timeout=1)
            with self._guard:
                self._active.discard(job_id)

    def get(self, job_id):
        if not self.registry.path.is_file():
            return None
        with self.registry.connection() as conn:
            row = conn.execute(
                "SELECT * FROM web_sync_jobs WHERE id=?", (job_id,)
            ).fetchone()
            return dict(row) if row else None

    def list(self, status=None, query=None, limit=50, offset=0):
        if not self.registry.path.is_file():
            return {"jobs": [], "total": 0}
        with self.registry.connection(True) as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._expire_stale(conn)
            clauses, params = [], []
            if status:
                if status not in JOB_STATES:
                    raise ValueError("Unsupported sync job status.")
                clauses.append("status=?")
                params.append(status)
            if query:
                clauses.append("(id LIKE ? OR directory LIKE ?)")
                params.extend((f"%{query}%", f"%{query}%"))
            where = " WHERE " + " AND ".join(clauses) if clauses else ""
            total = conn.execute(
                "SELECT count(*) FROM web_sync_jobs" + where, params
            ).fetchone()[0]
            rows = [
                dict(row)
                for row in conn.execute(
                    "SELECT * FROM web_sync_jobs"
                    + where
                    + " ORDER BY created_at DESC LIMIT ? OFFSET ?",
                    (*params, limit, offset),
                )
            ]
        return {"jobs": rows, "total": total}

    def events(self, limit=500):
        if not self.registry.path.is_file():
            return []
        with self.registry.connection() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    "SELECT * FROM web_activity_events ORDER BY occurred_at DESC LIMIT ?",
                    (limit,),
                )
            ]
