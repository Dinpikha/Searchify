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


def snapshot(db_path, directory=None, include_files=False):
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
        "registered": None,
        "registration_path": None,
        "covered_by_parent": None,
        "nested_folders": [],
        "last_indexed_at": None,
        "records": [] if include_files else None,
        "folder_available": None,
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
            journal_columns = (
                {row[1] for row in conn.execute("PRAGMA table_info(sync_state)")}
                if journal
                else set()
            )
            receipt_columns = ",".join(
                "s." + name + " AS " + name
                if name in journal_columns
                else "NULL AS " + name
                for name in ("remote_id", "reason")
            )
            query = (
                (
                    "SELECT f.path,f.root_id,f.sha256,f.indexed_at,s.status,s.content_hash,s.error,"
                    + receipt_columns
                    + " "
                    "FROM files f LEFT JOIN sync_state s ON s.path=f.path AND s.root_id=f.root_id"
                )
                if journal
                else (
                    "SELECT path,root_id,sha256,indexed_at,NULL AS status,NULL AS content_hash,NULL AS error,NULL AS remote_id,NULL AS reason FROM files"
                )
            )
            counts = Counter()
            per_root = {key: Counter() for key in related}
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
                if row["indexed_at"] and (
                    result["last_indexed_at"] is None
                    or row["indexed_at"] > result["last_indexed_at"]
                ):
                    result["last_indexed_at"] = row["indexed_at"]
                if include_files:
                    result["records"].append(
                        {
                            "path": str(path),
                            "hash": row["sha256"],
                            "status": row["status"],
                            "remote_id": row["remote_id"],
                            "reason": row["reason"],
                        }
                    )
                status = row["status"] if row["status"] is not None else "unrecorded"
                counts[status if status in STATES else "unknown"] += 1
                per_root[row["root_id"]][status if status in STATES else "unknown"] += 1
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
                registered=target in roots.values() if target else None,
                registration_path=str(
                    max(
                        (
                            root
                            for root in roots.values()
                            if target and within(target, root)
                        ),
                        key=lambda root: len(root.parts),
                    )
                )
                if any(target and within(target, root) for root in roots.values())
                else None,
                covered_by_parent=any(
                    target != root and within(target, root) for root in roots.values()
                )
                if target
                else None,
                nested_folders=[
                    {
                        "path": str(root),
                        "indexed": sum(per_root[key].values()),
                        "completed": per_root[key]["completed"] if journal else None,
                    }
                    for key, root in sorted(
                        related.items(), key=lambda item: str(item[1])
                    )
                    if target is not None and root != target and within(root, target)
                ],
            )
    except (sqlite3.Error, OSError, ValueError):
        result["database"] = "unavailable"
    return result


def folder_paragraph(facts):
    """Describe registration and saved processing evidence without implying a cloud probe.

    Completion is written only after summary/vector persistence succeeds. Counts
    describe indexed records, not a fresh scan or a stored folder-level summary.
    Unknown and empty histories must never be presented as a fully synced folder.
    """
    if facts["database"] != "available" or not facts["registered_roots"]:
        return paragraph(facts)
    label = Path(facts["directory"]).name if facts["directory"] else "Your workspace"
    if facts["registered"]:
        text = f"{label} is registered with Searchify."
    elif facts["covered_by_parent"]:
        text = f"{label} is covered by a registered parent folder, rather than registered separately."
    elif facts["directory"]:
        text = f"{label} is not registered itself, but it contains registered folders."
    else:
        text = "These are the saved records for your registered folders."
    states = facts["statuses"]
    if states is None:
        text += f" There are {facts['indexed']} indexed files, but summary and upload counts are unknown because processing history is unavailable."
    elif not facts["indexed"]:
        text += " No files have been indexed here yet, so I cannot confirm any summaries or uploads."
    else:
        text += (
            f" Of {facts['indexed']} indexed files, {states['completed']} have completed "
            "summarization and syncing according to saved records"
            f", {states['failed']} failed, and {states['pending'] + states['processing']} are waiting or in progress."
        )
        other = facts["indexed"] - sum(
            states[key] for key in ("completed", "failed", "pending", "processing")
        )
        if other:
            text += f" Another {other} have no confirmed completed sync."
        if facts["changed_metadata"]:
            text += f" {facts['changed_metadata']} files have changed in the index since processing and need another check."
    incomplete = [
        row
        for row in facts["nested_folders"]
        if not row["indexed"] or row["completed"] != row["indexed"]
    ]
    if incomplete:
        descriptions = [
            f"{Path(row['path']).relative_to(facts['directory'])} ({row['completed'] if row['completed'] is not None else 'unknown'} of {row['indexed']} indexed files completed)"
            for row in incomplete[:3]
        ]
        text += (
            " Nested registered folders without confirmed full completion: "
            + "; ".join(descriptions)
            + "."
        )
        if len(incomplete) > 3:
            text += f" {len(incomplete) - 3} more nested registrations also need checking; use /details."
        text += " Nested registrations require separate scoped syncs."
    text += (
        " I haven't checked the live cloud database or scanned for new files. "
        "Sync saves file summaries and search information, not copies of the original files."
    )
    if facts.get("folder_available") is False:
        text += " The folder is no longer available at this path; these records may refer to its previous location."
    return text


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
