"""Folder-scoped historical sync facts. Read local SQLite only, never source files."""

import json
import os
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from searchify.reporting.sync_report import ACTIONS

STATES = (
    "completed",
    "pending",
    "processing",
    "failed",
    "stale",
    "skipped",
    "unavailable",
    "unrecorded",
    "unknown",
)


def normalized(path):
    return Path(os.path.abspath(os.path.expanduser(str(path))))


def within(path, parent):
    return path == parent or parent in path.parents


def snapshot(db_path, directory=None):
    """Counts are local records, never present-day remote database verification.

    Scope includes indexed descendants across nested registrations, once per path.
    A read transaction keeps registrations, metadata and journal in one snapshot.
    """
    db = normalized(db_path)
    target = normalized(directory) if directory is not None else None
    result = {
        "directory": str(target) if target else None,
        "database": "not created",
        "indexed": None,
        "statuses": None,
        "registered_roots": None,
        "changed_metadata": None,
        "live_database_verified": False,
        "failure_categories": {},
    }
    if not db.is_file():
        return result
    try:
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            roots = {
                row["id"]: normalized(row["path"])
                for row in conn.execute("SELECT id,path FROM directories")
            }
            related = {
                key: root
                for key, root in roots.items()
                if target is None or within(root, target) or within(target, root)
            }
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            journal = "sync_state" in tables
            query = (
                (
                    "SELECT f.path,f.root_id,f.sha256,s.status,s.content_hash,s.error "
                    "FROM files f LEFT JOIN sync_state s ON s.path=f.path AND s.root_id=f.root_id"
                )
                if journal
                else (
                    "SELECT path,root_id,sha256,NULL AS status,NULL AS content_hash,NULL AS error FROM files"
                )
            )
            counts = Counter()
            failures = Counter()
            indexed = changed = 0
            for row in conn.execute(query):
                path = normalized(row["path"])
                root = related.get(row["root_id"])
                if (
                    root is None
                    or not within(path, root)
                    or (target is not None and not within(path, target))
                ):
                    continue
                indexed += 1
                status = row["status"] if row["status"] is not None else "unrecorded"
                counts[status if status in STATES else "unknown"] += 1
                if status == "failed":
                    raw = row["error"]
                    try:
                        error = (
                            json.loads(raw)
                            if isinstance(raw, str) and len(raw) <= 16384
                            else {}
                        )
                        category = (
                            error.get("category") if isinstance(error, dict) else None
                        )
                    except ValueError:
                        category = None
                    failures[
                        category
                        if isinstance(category, str) and category in ACTIONS
                        else "unknown"
                    ] += 1
                changed += bool(
                    row["content_hash"]
                    and row["sha256"]
                    and row["content_hash"] != row["sha256"]
                )
            result.update(
                failure_categories=dict(failures),
                database="available",
                indexed=indexed,
                registered_roots=len(related),
                statuses={key: counts[key] for key in STATES} if journal else None,
                changed_metadata=changed if journal else None,
            )
    except (sqlite3.Error, OSError, ValueError):
        result["database"] = "unavailable"
    return result


def paragraph(facts):
    label = (
        Path(facts["directory"]).name
        if facts["directory"]
        else "your Searchify workspace"
    )
    if facts["database"] != "available":
        return (
            f"I cannot determine recorded progress for {label}: the local index is {facts['database']}. "
            "This does not mean zero uploads. No source files were opened or online records checked."
        )
    if not facts["registered_roots"]:
        return (
            f"I have no registered folders covering {label}, so I have no local progress to report for it. "
            "Add that folder first if you want to index it. The online database was not checked."
        )
    text = f"For {label}, the local index contains {facts['indexed']} file records"
    states = facts["statuses"]
    if states is None:
        text += ", but processing history is unavailable, so completed and uploaded counts are unknown."
    else:
        text += (
            f"; {states['completed']} are marked completed, {states['failed']} failed, "
            f"{states['pending']} are waiting and {states['processing']} were recorded as processing."
        )
        extra = (
            states["stale"]
            + states["skipped"]
            + states["unavailable"]
            + states["unknown"]
        )
        if extra:
            text += (
                f" Another {extra} have stale, skipped, unavailable or unknown status."
            )
        if states["unrecorded"]:
            text += f" {states['unrecorded']} have no processing record, so their readiness is unknown."
        if facts["changed_metadata"]:
            text += f" {facts['changed_metadata']} indexed records changed hashes since processing."
        if facts["failure_categories"]:
            category = max(
                facts["failure_categories"], key=facts["failure_categories"].get
            )
            text += " Recorded failure guidance: " + (
                "The saved record does not explain the failure. Ask me to check configuration."
                if category == "unknown"
                else ACTIONS[category]
            )
    text += (
        " These are local historical records; the current online database count is unverified. "
        "Completed processing concerns descriptions and search information, not original-file backups. "
        "No sync was started or source files opened."
    )
    return text
