"""Local directory controls that delegate scanning to Searchify's scanner.

The service stores only scan-operation metadata. Source file inventory and
rules remain in FileRegistry, and every scan holds the same advisory workspace
lock as the CLI index command.
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from searchify.core.file_registry import FileRegistry, RegistryBusy
from searchify.indexer import refresh_registered


def _now():
    return datetime.now(timezone.utc).isoformat()


class DirectoryManager:
    """Expose directory registration, rules, inventory and honest scan jobs."""

    def __init__(self, db_path):
        self.registry = FileRegistry(db_path)
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="searchify-scan"
        )
        self._guard = threading.Lock()
        self._active: set[str] = set()
        self.registry.initialize()
        with self.registry.connection(True) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS web_scan_jobs (
                id TEXT PRIMARY KEY,
                root_id INTEGER NOT NULL,
                directory TEXT NOT NULL,
                status TEXT NOT NULL,
                discovered INTEGER NOT NULL DEFAULT 0,
                processed INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                error TEXT
            )""")
            # A process restart interrupts an in-process scan. Surface that as a
            # failure rather than leaving a false "running" state forever.
            conn.execute(
                "UPDATE web_scan_jobs SET status='failed', finished_at=?, error=? WHERE status IN ('pending','processing')",
                (_now(), "Scan process stopped before completion."),
            )

    def _directory(self, root_id):
        row = next(
            (item for item in self.registry.directories() if item["id"] == root_id),
            None,
        )
        if row is None:
            raise KeyError("Registered directory was not found.")
        return row

    def snapshot(self):
        directories = self.registry.directories()
        metadata = self.registry.metadata()
        jobs = self.jobs(limit=100)
        counts = {row["id"]: 0 for row in directories}
        for item in metadata.values():
            if item.get("root_id") in counts:
                counts[item["root_id"]] += 1
        latest = {}
        for job in jobs:
            latest.setdefault(job["root_id"], job)
        return {
            "registered": len(directories),
            "indexed": len(metadata),
            "active_jobs": sum(
                job["status"] in ("pending", "processing") for job in jobs
            ),
            "last_successful_scan": next(
                (job["finished_at"] for job in jobs if job["status"] == "completed"),
                None,
            ),
            "directories": [
                {
                    **row,
                    "name": row["path"].rstrip("/").rsplit("/", 1)[-1] or row["path"],
                    "files": counts[row["id"]],
                    "rules": self.registry.rules(row["id"]).to_dict(),
                    "last_scan": latest.get(row["id"], {}).get("finished_at")
                    or latest.get(row["id"], {}).get("started_at"),
                    "scan_status": latest.get(row["id"], {}).get("status", "idle"),
                    "available": Path(row["path"]).is_dir(),
                }
                for row in directories
            ],
        }

    def jobs(self, limit=50, root_id=None):
        if not self.registry.path.is_file():
            return []
        with self.registry.connection() as conn:
            sql = "SELECT * FROM web_scan_jobs"
            params = []
            if root_id is not None:
                sql += " WHERE root_id=?"
                params.append(root_id)
            sql += " ORDER BY started_at DESC LIMIT ?"
            params.append(limit)
            return [dict(row) for row in conn.execute(sql, params)]

    def files(self, root_id, limit=100, offset=0, sort="name", extension=None):
        self._directory(root_id)
        order = {
            "name": "name COLLATE NOCASE",
            "modified": "mtime_ns DESC",
            "indexed": "indexed_at DESC",
        }[sort]
        query = "SELECT path,name,extension,size,mtime_ns,indexed_at FROM files WHERE root_id=?"
        params = [root_id]
        if extension:
            query += " AND extension=?"
            params.append(extension)
        query += f" ORDER BY {order} LIMIT ? OFFSET ?"
        params.extend((limit, offset))
        with self.registry.connection() as conn:
            rows = [dict(row) for row in conn.execute(query, params)]
        states = self.registry.states()
        for row in rows:
            row["modified_at"] = datetime.fromtimestamp(
                row.pop("mtime_ns") / 1_000_000_000, timezone.utc
            ).isoformat()
            row["status"] = (states.get(row["path"]) or {}).get("status", "indexed")
        return rows

    def configure(self, root_id, rules):
        self._directory(root_id)
        with self.registry.lock():
            self.registry.save_rules(root_id, rules)

    def remove(self, root_id):
        row = self._directory(root_id)
        with self.registry.lock():
            if not self.registry.unregister(row["path"]):
                raise KeyError("Registered directory was not found.")
        return row["path"]

    def start_scan(self, root_id):
        row = self._directory(root_id)
        with self._guard:
            if self._active:
                raise RegistryBusy("A Searchify scan is already running.")
            job_id = uuid.uuid4().hex
            self._active.add(job_id)
            with self.registry.connection(True) as conn:
                conn.execute(
                    "INSERT INTO web_scan_jobs(id,root_id,directory,status,started_at) VALUES(?,?,?,'pending',?)",
                    (job_id, root_id, row["path"], _now()),
                )
            self._executor.submit(self._run_scan, job_id, root_id)
        return next(
            job for job in self.jobs(limit=1, root_id=root_id) if job["id"] == job_id
        )

    def _run_scan(self, job_id, root_id):
        try:
            with self.registry.connection(True) as conn:
                conn.execute(
                    "UPDATE web_scan_jobs SET status='processing' WHERE id=? AND status='pending'",
                    (job_id,),
                )
            with self.registry.lock():
                self._directory(root_id)
                result = refresh_registered(self.registry, root_ids={root_id})
                if result is None:
                    raise RuntimeError("The registered directory is unavailable.")
                entries, metrics = result
                selected = [
                    entry for entry in entries if entry.get("root_id") == root_id
                ]
                processed = sum(1 for entry in selected if not entry.get("synthetic"))
                discovered = metrics["total_discovered"]
                failed = metrics["unverified"] + sum(
                    1 for entry in selected if entry.get("synthetic")
                )
                root_failure = any(entry.get("synthetic") for entry in selected)
                with self.registry.connection(True) as conn:
                    conn.execute(
                        "UPDATE web_scan_jobs SET status=?, discovered=?, processed=?, failed=?, finished_at=?, error=? WHERE id=?",
                        (
                            "failed" if root_failure else "completed",
                            discovered,
                            processed,
                            failed,
                            _now(),
                            "Directory could not be safely scanned."
                            if root_failure
                            else None,
                            job_id,
                        ),
                    )
        except Exception as error:  # noqa: BLE001 - sanitize scanner/provider failures into a persisted job error.
            message = (
                "Another Searchify processing command holds the workspace lock."
                if isinstance(error, RegistryBusy)
                else "The scan could not complete. Check that the directory is available and try again."
            )
            try:
                with self.registry.connection(True) as conn:
                    conn.execute(
                        "UPDATE web_scan_jobs SET status='failed', finished_at=?, error=? WHERE id=?",
                        (_now(), message, job_id),
                    )
            except sqlite3.Error:
                pass
        finally:
            with self._guard:
                self._active.discard(job_id)
