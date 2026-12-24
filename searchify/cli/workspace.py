"""
CLI Workspace Module - Read-Only Dashboard and Directory Listing

This module implements the `searchify status`, `searchify dirs`, and welcome
commands. File/index/cloud-data operations are read-only. Interactive live status
may separately offer consented authentication that updates session/keyring state;
it never starts indexing or synchronization.

Commands:
- status: Comprehensive health and sync status dashboard
- welcome: Default command (shows banner + status)
- directories: List registered directories with rules

Key principle: Never modifies state; safe to run anytime.

Used by: CLI app.py command dispatcher
"""

import sqlite3
from contextlib import closing
from pathlib import Path

from searchify.cli.output import line, literal, table


def local_paths():
    """
    Get local database and reports directory paths from settings.

    Returns:
        Tuple of (LOCAL_DB_PATH, REPORTS_DIR)
    """
    from searchify.config.settings import settings

    return settings.LOCAL_DB_PATH, settings.REPORTS_DIR


def read_workspace(db_path):
    """
    Read workspace metadata from local SQLite database.

    Opens database in read-only mode for safe concurrent access.

    Args:
        db_path: Path to SQLite database

    Returns:
        Dict with database status, directory list with file counts, total indexed
    """
    path = Path(db_path).expanduser().resolve()
    if not path.is_file():
        return {"database": "not created", "directories": [], "indexed": None}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT d.id,d.path,COUNT(f.path) FROM directories d LEFT JOIN files f ON f.root_id=d.id GROUP BY d.id,d.path ORDER BY d.path"
        ).fetchall()
        total = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
    return {"database": "available", "directories": rows, "indexed": total}


def status(args):
    """
    Display comprehensive status dashboard.

    Shows:
    - Local database status
    - Registered directories with availability
    - File counts (indexed, supported, unsupported)
    - Workspace metrics (new, modified, deleted, etc.)
    - Sync state counts (completed, pending, failed, etc.)
    - Last sync timestamps
    - AI model configuration
    - Provider connectivity
    - Authentication status
    - Health issues

    Args:
        args: Parsed command arguments (scan, offline flags)

    Returns:
        Exit code (0=OK, 1=database unavailable)
    """
    if getattr(args, "live", False):
        from searchify.cli.cloud_connection import check_live
        from searchify.cli.status_report import render_live
        from searchify.core.directory_discovery import permitted

        directory = getattr(args, "directory", None)
        if getattr(args, "offline", False) or getattr(args, "recorded", False):
            line(
                "Live verification needs a network connection and cannot use --offline or --recorded. Nothing was checked."
            )
            return 2
        if not directory:
            line("Choose a folder: searchify status --live --directory PATH --no-scan")
            return 2
        if not permitted(Path(directory).expanduser().absolute()):
            line(
                "That path is protected or a symbolic link. No cloud check was started."
            )
            return 1
        db, _ = local_paths()
        result = check_live(db, directory)
        try:
            result["local"]["folder_available"] = Path(directory).expanduser().is_dir()
        except OSError:
            pass
        render_live(result, show_files=getattr(args, "files", False))
        return 1 if result["cloud_records"] is None else 0

    if getattr(args, "files", False):
        line(
            "Per-file cloud reconciliation requires --live --directory PATH --no-scan. Nothing was checked."
        )
        return 2

    if getattr(args, "directory", None) is not None or getattr(args, "recorded", False):
        from searchify.cli import presentation as ui
        from searchify.cli.status_report import nested_notes, report_sections
        from searchify.core.directory_discovery import permitted
        from searchify.services.sync_status import paragraph, snapshot

        directory = getattr(args, "directory", None)
        if directory is not None and not permitted(
            Path(directory).expanduser().absolute()
        ):
            line("That folder is protected. No processing records were read.")
            return 1
        db, _ = local_paths()
        with ui.activity("Reading saved progress without scanning source files"):
            from searchify.ai.status_components import pending_active

            facts = snapshot(db, directory, include_files=pending_active())
        if directory:
            try:
                facts["folder_available"] = Path(directory).expanduser().is_dir()
            except OSError:
                pass
        from searchify.ai.status_components import active as complete_status

        ui.report(
            "SEARCHIFY · COMPLETE STATUS"
            if complete_status()
            else "RECORDED SYNC PROGRESS",
            summary=(("Folder", facts["directory"] or "All registered folders"),),
            sections=report_sections(facts),
            columns=("Filename", "Recorded local state") if pending_active() else (),
            rows=tuple(
                (row["path"], row["status"])
                for row in facts.get("records", ())
                if row.get("status") in ("pending", "processing")
            )
            if pending_active()
            else (),
            coverage=(
                ("operation", "recorded-status"),
                (
                    "indexed_files",
                    str(facts.get("indexed"))
                    if facts.get("indexed") is not None
                    else "unknown",
                ),
                (
                    "recorded_completed",
                    str((facts.get("statuses") or {}).get("completed", "unknown")),
                ),
                ("directory", facts["directory"] or "all folders"),
            ),
            extra_details=tuple(
                f"{row['path']}: {row['completed'] if row['completed'] is not None else 'unknown'} of {row['indexed']} indexed files recorded as completed."
                for row in facts["nested_folders"]
            ),
            notes=(
                (paragraph(facts),)
                if facts["database"] != "available"
                or facts["statuses"] is None
                or not facts["registered_roots"]
                else (
                    "Local history only; the current online database count has not been verified.",
                    "Saved descriptions and search information are not original-file backups. No sync was started or source files opened.",
                )
            )
            + nested_notes(facts),
            next_step="Ask what sync does, or check searchify help status for read-only status options.",
        )
        return 1 if facts["database"] == "unavailable" else 0

    from searchify.services.health_service import HealthService

    db, reports = local_paths()
    try:
        snapshot = HealthService(db, reports).snapshot(
            scan=getattr(args, "scan", False), offline=getattr(args, "offline", False)
        )
    except (sqlite3.Error, OSError, ValueError):
        line("Local database: unavailable or incompatible; no data was changed.")
        return 1
    from searchify.cli.output import is_interactive

    if is_interactive():
        from searchify.cli import presentation as ui
        from searchify.ui.reporting import StatusText as S

        policy = snapshot.get("ai_policy") or {}
        ui.report(
            "SEARCHIFY STATUS",
            sections=(
                (
                    "Local storage",
                    (
                        ("Local database", snapshot["local_database"]),
                        (
                            "Registered folders",
                            len(snapshot["directories"])
                            if snapshot["local_database"] != "unavailable"
                            else "Unknown",
                        ),
                        ("Indexed files", snapshot["indexed_files"]),
                        (
                            "Recorded completed",
                            S(
                                snapshot["statuses"].get("completed", "Unknown"),
                                "recorded",
                            ),
                        ),
                        (
                            "Pending / failed",
                            S(
                                f"{snapshot['statuses'].get('pending', 'Unknown')} / {snapshot['statuses'].get('failed', 'Unknown')}",
                                "pending",
                            ),
                        ),
                        ("Last sync", snapshot["last_sync"] or "No local history"),
                    ),
                ),
                (
                    "Cloud storage",
                    (
                        ("Provider", "Supabase"),
                        (
                            "Folder verification",
                            S(
                                "Not checked; connectivity is not file verification",
                                "unknown",
                            ),
                        ),
                    ),
                ),
                (
                    "AI and privacy",
                    (
                        ("Global policy", policy.get("global_policy", "Unknown")),
                        ("Cloud AI access", policy.get("cloud_access", "Unknown")),
                    ),
                ),
                (
                    "Services",
                    tuple(
                        (name, value["status"])
                        for name, value in snapshot["providers"].items()
                    ),
                ),
                (
                    "Registered folders",
                    tuple(
                        (str(n), directory["path"])
                        for n, directory in enumerate(snapshot["directories"], 1)
                    ),
                ),
            ),
            columns=("AI role", "Provider", "Mode", "Availability"),
            table_title="AI roles",
            rows=policy.get("roles", ()),
            notes=tuple(snapshot["errors"])
            + (
                "No indexing, summarization, embedding generation or synchronization was started.",
            ),
            next_step="Use searchify status --directory PATH --live --no-scan for approved live file verification.",
        )
        return 1 if snapshot["local_database"] == "unavailable" else 0
    line("SEARCHIFY STATUS")
    from searchify.cli.ai_policy import render

    render(snapshot)
    line(f"Local database: {snapshot['local_database']}")
    line(
        f"Registered directories: {len(snapshot['directories']) if snapshot['local_database'] != 'unavailable' else 'unknown'}"
    )
    line(f"Indexed file records: {snapshot['indexed_files']}")
    line(
        f"Supported: {snapshot['supported_files']} | Unsupported: {snapshot['unsupported_files']}"
    )
    for directory in snapshot["directories"]:
        line(
            f"  {literal(directory['path'])} — {'available' if directory['available'] else 'unavailable'}"
        )
        line(
            "    Exclusions: "
            + ", ".join(literal(p) for p in directory["rules"]["exclude"])
        )
    for key, value in snapshot["workspace"].items():
        line(
            f"{key.replace('_', ' ').capitalize()}: {value if value is not None else 'not scanned (status --scan)'}"
        )
    table(
        "Synchronization (local journal, checked against current file metadata)",
        ["State", "Files"],
        list(snapshot["statuses"].items()),
    )
    line(f"Remaining: {snapshot['remaining']}")
    line(f"Last sync: {snapshot['last_sync'] or 'no local history'}")
    line(
        f"Last successful sync: {snapshot['last_successful_sync'] or 'no local history'}"
    )
    line(f"Summarization: {literal(snapshot['models']['summarization'])}")
    line(
        f"Embeddings: {snapshot['models']['provider']} / {literal(snapshot['models']['embedding'])} / {snapshot['models']['dimensions']} dimensions"
    )
    table(
        "AI and cloud services",
        ["Service", "Connectivity"],
        [(name, value["status"]) for name, value in snapshot["providers"].items()],
    )
    line("Authentication: " + snapshot["authentication"]["status"])
    line(
        "Owner-scoped database connectivity: "
        + snapshot["authentication"].get("database", "not verified")
    )
    line("Runtime dimensions: " + snapshot["models"]["runtime_dimensions"])
    line(
        "Outstanding health issues: "
        + ("; ".join(snapshot["errors"]) if snapshot["errors"] else "none detected")
    )
    line(
        "Saved recommendations awaiting review: "
        + (
            str(snapshot["pending_recommendations"])
            if snapshot["pending_recommendations"] is not None
            else "not evaluated; use searchify review --save"
        )
    )
    line(
        "No indexing, summarization, embedding generation or synchronization was started."
    )
    return 1 if snapshot["local_database"] == "unavailable" else 0


def welcome(args):
    """Show a compact terminal home, preserving status fields in redirected output."""
    from searchify.cli.output import is_interactive

    if not is_interactive():
        # Keep the established status fields for scripts and redirected output.
        result = status(args)
        line("Run searchify help to discover commands.")
        return result
    from searchify.cli.session import run

    return run(args)


def directories(args):
    """
    List registered directories with their rules.

    Shows directory ID, path, availability, profile, and sync status.

    Args:
        args: Parsed command arguments

    Returns:
        Exit code (0)
    """
    from searchify.core.file_registry import FileRegistry

    db, _ = local_paths()
    registry = FileRegistry(db)
    dirs = registry.directories()
    if not dirs:
        line("No registered directories. Register one with searchify dirs add PATH.")
    for directory in dirs:
        rules = registry.rules(directory["id"])
        line(
            f"{directory['id']}  {literal(directory['path'])}  ({'available' if Path(directory['path']).is_dir() else 'unavailable'}; {rules.profile}; sync={'on' if rules.sync_enabled else 'off'}; ai={rules.ai})"
        )
    return 0
