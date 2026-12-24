"""Read-only evidence and deterministic before/after checks for approved actions."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from searchify.cli.actions import Action, PlanError


@dataclass(frozen=True)
class Folder:
    path: str
    ai: str
    sync: bool
    available: bool


@dataclass(frozen=True)
class Evidence:
    """Capture local workspace facts for planning, approval stamps and after-checks.

    This is observed local metadata, not a transaction spanning SQLite, the
    filesystem and Supabase. A fingerprint detects selected changes, not every
    possible concurrent edit.
    """

    folders: tuple[Folder, ...]
    indexed: int | None
    database: str
    failed: int | None
    remaining: int | None
    summary_provider: str
    cloud_access: str
    sync_configured: bool
    fingerprint: str
    report_id: str | None = None
    report_counts: tuple[tuple[str, int], ...] = ()

    def context(self, last_action=None):
        return {
            "folders": [
                {"path": folder.path, "ai": folder.ai, "sync": folder.sync}
                for folder in self.folders[:20]
            ],
            "folder_count": len(self.folders),
            "folders_omitted": max(0, len(self.folders) - 20),
            "indexed_files": self.indexed,
            "summary_provider": self.summary_provider,
            "cloud_access": self.cloud_access,
            "sync_configured": self.sync_configured,
            "last_approved_command": list(last_action.argv) if last_action else None,
        }


def capture():
    """Read local workspace evidence without probing AI or remote storage.

    Returns an Evidence snapshot with sanitized policy labels, registration
    details, local counts and latest saved-report identity. Failures remain
    explicit unavailable/unknown state rather than invented zero counts.
    """
    from searchify.cli.workspace import local_paths
    from searchify.config.settings import settings
    from searchify.reporting.history import load_reports
    from searchify.services.health_service import HealthService

    db, reports = local_paths()
    snapshot = HealthService(db, reports).snapshot(scan=False, offline=True)
    folders = tuple(
        Folder(
            row["path"],
            row["rules"].get("ai", "inherit"),
            row["rules"]["sync_enabled"],
            row["available"],
        )
        for row in snapshot["directories"]
    )
    roles = snapshot.get("ai_policy", {}).get("roles", [])
    provider = next((row[1] for row in roles if row[0] == "Summarization"), "unknown")
    access = snapshot.get("ai_policy", {}).get("cloud_access", "not checked")
    history, _ = load_reports(reports)
    latest = history[0][1] if history else {}
    # This stamp stays in memory. No credentials, source contents or transcript
    # are included in the model context or saved by the session.
    material = {
        "db": str(db),
        "folders": snapshot["directories"],
        "indexed": snapshot["indexed_files"],
        "statuses": snapshot["statuses"],
        "report_id": latest.get("run_id"),
        "policy": snapshot.get("ai_policy"),
        "target": settings.SUPABASE_URL,
        "key_present": bool(settings.SUPABASE_KEY),
        "models": [settings.SUMMARY_MODEL, settings.EMBEDDING_MODEL],
    }
    stamp = hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()
    return Evidence(
        folders,
        snapshot["indexed_files"]
        if snapshot["local_database"] == "available"
        else None,
        snapshot["local_database"],
        snapshot["statuses"].get("failed"),
        snapshot["remaining"],
        provider,
        access,
        bool(settings.SUPABASE_URL and settings.SUPABASE_KEY),
        stamp,
        latest.get("run_id"),
        tuple(latest.get("counts", {}).items()),
    )


def target_path(action):
    raw = action.get("directory") or action.get("root")
    if raw is None:
        return None
    try:
        return Path(raw).expanduser().resolve()
    except (OSError, RuntimeError):
        raise PlanError(
            "The folder path could not be resolved. Nothing was run."
        ) from None


def target_folder(action, state):
    path = target_path(action)
    return next((folder for folder in state.folders if folder.path == str(path)), None)


def approval_stamp(action, state):
    """Return the workspace fingerprint and target identity reviewed for approval.

    Rechecking this tuple detects selected stale-plan changes, but is not an
    atomic lock on the target or a substitute for backend source verification.
    """
    path = target_path(action)
    identity = None
    if path is not None:
        try:
            stat = path.stat()
            identity = (str(path), stat.st_dev, stat.st_ino, path.is_dir())
        except OSError:
            identity = (str(path), "unavailable")
    return state.fingerprint, identity


@dataclass(frozen=True)
class Review:
    before: tuple[str, ...]
    expected: tuple[str, ...]
    blocked: str | None = None


def review(action: Action, state: Evidence):
    """Derive before/expected facts and blocking prerequisites from a real action.

    Args:
        action: Closed, parser-validated action with grounded directory scope.
        state: Current local Evidence snapshot.

    Returns:
        Review describing read/write effects and any reason execution must stop.
        Inspection may inventory candidate names but does not read source bytes.
    """
    before = [
        f"Registered folders: {len(state.folders)}; indexed entries: {state.indexed if state.indexed is not None else 'not available'}."
    ]
    expected = [action.description]
    name = action.name
    blocked = None
    target = target_path(action)
    folder = target_folder(action, state) if target else None
    if target is not None:
        before.append("Folder: " + str(target))
        before.append("Registered: " + ("yes" if folder else "no"))
        if folder:
            before.append(
                f"Current policy: {folder.ai}; sync {'on' if folder.sync else 'off'}."
            )
        if name == "add_folder" and not target.is_dir():
            blocked = "This folder does not exist. Specify an existing folder."
        elif name == "add_folder" and folder is not None:
            blocked = "This folder is already registered. Ask to inspect its settings or change its AI/sync policy."
        elif (
            name in ("folder_settings", "configure_folder", "remove_folder")
            and folder is None
        ):
            blocked = "This folder is not registered. Ask me to add it first."
    if name in ("inspect_folder", "importance") and (
        target is None or not target.is_dir()
    ):
        blocked = "This folder is unavailable. Ask to locate it first."
    if state.database == "unavailable" and name not in (
        "doctor",
        "report",
        "getting_started",
        "inspect_folder",
        "locate_folder",
        "importance",
    ):
        blocked = "The index could not be read. Run searchify doctor --offline before changing it."
    if name == "sync" and target:
        before.append(
            f"Scope: registered root {target} only; nested registered roots are excluded."
        )
        if folder is None:
            blocked = "This folder is not registered. Add it before a scoped sync."
    elif name == "search" and target:
        before.append(
            f"Scope: indexed matches inside {target} only, including descendants; directory rules still apply."
        )
    elif name in ("index", "sync", "summarize", "review", "organize", "search"):
        before.append(
            f"Scope: ALL {len(state.folders)} registered folders; their rules decide which files are eligible."
        )
    if name in ("index", "sync", "summarize") and not state.folders:
        blocked = "No folders are registered. Ask me to add a folder first."
    if name == "importance" and not blocked:
        from searchify.cli.importance import scope
        from searchify.core.importance import inventory

        selected = inventory(target)
        expected.extend(
            (
                scope(selected),
                "Criteria: declared entry points, static local imports, documentation references.",
            )
        )
    if name == "add_folder":
        expected.append("Folder AI policy: " + action.get("ai") + ".")
    if name == "configure_folder":
        for key in ("ai", "sync"):
            value = action.get(key)
            if value is not None:
                label = ("on" if value else "off") if key == "sync" else value
                expected.append(f"New {key} setting: {label}.")
        if action.get("ai") == "inherit":
            expected.append(
                "Local-only restrictions on registered ancestor folders still apply."
            )
    uses_ai = name == "summarize" or (name == "sync" and not action.get("dry_run"))
    needs_database = uses_ai or (name == "search" and action.get("semantic"))
    if needs_database and not state.sync_configured:
        blocked = "The sync connection is not configured. Use searchify getting-started --topic providers first."
    if uses_ai:
        if (
            state.summary_provider not in ("Ollama", "OpenAI")
            or state.cloud_access == "blocked"
        ):
            blocked = (
                "AI configuration is blocked. Run searchify doctor --offline first."
            )
        expected.append(
            "Summary AI: "
            + state.summary_provider
            + "; folder local-only restrictions still apply."
        )
        if state.summary_provider == "OpenAI":
            expected.append(
                "Eligible source text and filenames from unrestricted folders may be sent to OpenAI."
            )
        expected.append(
            "Derived metadata, summaries and vectors are sent to the configured Supabase service."
        )
    elif name == "sync":
        expected = [
            "Preview only: eligible source contents are read locally for hashing. No AI, database calls or persisted changes."
        ]
    elif name == "search" and action.get("semantic"):
        expected.append(
            "Query embedding is local; the query vector is sent to Supabase. No source file contents are read."
        )
    elif name == "doctor" and action.get("auth"):
        expected.append(
            "Inspects the secure keyring and database access; the OS may ask for permission. Credentials are not displayed."
        )
    elif name in ("doctor", "status") and not action.get("offline"):
        expected.append(
            "Contacts configured local/database services for read-only connectivity checks."
        )
    else:
        expected.append("No cloud AI request is made by this command.")
    if name in ("review", "organize") and action.get("save"):
        expected.append("A metadata-only report or plan is saved locally.")
    return Review(tuple(before), tuple(expected), blocked)


def verify(action, before, after, exit_code):
    """Return (verified, checks) after dispatch using observable local evidence.

    Exit failure, unexpected folder changes or missing/failed sync reports are
    reported conservatively. Verification strength varies by command; a generic
    successful read-only exit does not establish complete content understanding
    or a live remote audit.
    """
    if exit_code == 130:
        return False, (
            "Operation interrupted by the user. Cloud verification remains pending.",
            "No remaining plan steps are approved to run.",
        )
    if exit_code != 0:
        if action.name == "search":
            return False, (
                "The search did not complete. No synchronization or file changes were started.",
                "See the specific retrieval diagnosis above before retrying.",
            )
        if action.name == "status":
            return False, (
                f"The read-only status check did not complete (exit code {exit_code}).",
                "No sync was started. See the specific status error above; cloud counts remain unverified if the live read failed.",
            )
        return False, (
            f"Command returned exit code {exit_code}. Some progress may have been saved.",
            "Check the output above; use searchify report --verbose for sync failures.",
        )
    if action.name in ("inspect_folder", "locate_folder", "importance"):
        return True, (
            "Read-only folder command finished; see results and coverage limits above.",
        )
    if after.database == "unavailable":
        return False, (
            "Command returned success, but the index could not be read for verification.",
        )
    if action.name in ("add_folder", "configure_folder", "remove_folder"):
        folder = target_folder(action, after)
        if action.name == "remove_folder":
            success = folder is None
        else:
            success = folder is not None
            if folder:
                if action.get("ai") is not None:
                    success = success and folder.ai == action.get("ai")
                if action.get("sync") is not None:
                    success = success and folder.sync == action.get("sync")
        return success, (
            "Folder settings verified."
            if success
            else "The expected folder change could not be verified.",
            f"Registered folders: {len(before.folders)} → {len(after.folders)}.",
        )
    if action.name == "index":
        return after.database == "available", (
            f"Index entries: {before.indexed if before.indexed is not None else 'not created'} → {after.indexed if after.indexed is not None else 'unknown'}.",
        )
    if action.name == "sync" and action.get("dry_run"):
        same = before.fingerprint == after.fingerprint
        return same, (
            "Preview finished; saved workspace metadata is unchanged."
            if same
            else "Workspace metadata changed during the preview; unchanged-state verification is not available.",
        )
    if action.name == "sync" and after.report_id != before.report_id:
        counts = dict(after.report_counts)
        return not counts.get("failed") and not counts.get(
            "stale"
        ) and after.remaining == 0, (
            f"New sync report: {counts.get('completed', 'unknown')} completed, {counts.get('failed', 'unknown')} failed, {counts.get('stale', 'unknown')} stale.",
            f"Files still needing processing: {after.remaining if after.remaining is not None else 'unknown'}.",
        )
    if action.name == "sync":
        return False, (
            "The command returned success, but no new saved sync report was found for verification.",
        )
    if action.name == "summarize":
        return True, (
            f"Files still needing processing: {after.remaining if after.remaining is not None else 'unknown'}.",
        )
    return True, ("Command finished. Results are shown above.",)
