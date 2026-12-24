"""
Synchronization Service - Main Pipeline Orchestration

This module implements the core synchronization pipeline for Searchify.
It coordinates the entire process: scanning registered directories, classifying
files by change status, reconciling with remote Supabase state, and processing
eligible files through summarization and embedding.

Key features:
- Incremental sync: Only processes changed/new files (content-hash based)
- Resumable: Progress persisted after every file; survives interruption
- Workspace locking: Prevents concurrent sync operations (fcntl lock)
- Dry-run mode: Preview changes without modifying data or calling AI/cloud
- Retry logic: Opt-in retry for failed files with permanent/non-permanent distinction
- Rename detection: Uses content hash to detect file moves without reprocessing
- Concurrent claim recovery: Handles interrupted processing claims

Pipeline stages:
1. Scan: Walk registered directories, compute signatures/hashes
2. Classify: Determine file status (new, modified, unchanged, deleted, skipped)
3. Prepare: Reconcile with remote state, detect renames, validate existing summaries
4. Process: Batch process files through summarization -> embedding -> persistence
5. Report: Generate detailed JSON report with outcomes and metrics

Used by: CLI sync command, standalone processing
"""

import logging
from pathlib import Path

from searchify.ai.ollama_client import OllamaUnavailableError, check_processing_runtime
from searchify.config.settings import settings
from searchify.core.file_registry import FileRegistry, RegistryBusy
from searchify.core.scanner import Scanner
from searchify.reporting.sync_report import (
    SyncReport,
    describe_error,
    make_outcome,
    now,
    safe_filename,
)
from searchify.services.processing_claim import recover_claim
from searchify.services.summary_service import StaleContentError, SummaryService

logger = logging.getLogger(__name__)


class SyncError(RuntimeError):
    """General synchronization error."""


def _notify(callback, value, event):
    """
    Safely invoke progress callback with error isolation.

    Progress display failures never affect synchronization state.

    Args:
        callback: Progress callback function (value, event) -> None
        value: Event-specific value (filename, count, etc.)
        event: Event name string
    """
    if callback:
        try:
            callback(value, event)
        except Exception:  # noqa: BLE001 - progress display is non-fatal
            logger.warning(
                "Progress display failed; synchronization state was preserved."
            )


def display_path(path):
    """
    Format path for display, using ~ for home directory.

    Args:
        path: File or directory path

    Returns:
        Display string (e.g., "~/project/file.py" or absolute path)
    """
    path = Path(path).expanduser().resolve()
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)


class SyncService:
    """
    Main synchronization service orchestrating the full pipeline.

    The SyncService coordinates scanning, classification, remote reconciliation,
    and batch processing. It supports dependency injection for testing and
    flexible configuration via constructor parameters.

    Attributes:
        batch_size: Number of files to process per batch (default: 5)
        registry: FileRegistry instance for local metadata
        db_path: Path to local SQLite database
        reports_dir: Directory for sync report output
        files: FileRepository instance (Supabase) - lazy initialized
        summaries: SummaryRepository instance (Supabase) - lazy initialized
        summarizer: Summarizer instance - lazy initialized
        embeddings: Embeddings instance - lazy initialized
        summary_service: SummaryService instance - lazy initialized
    """

    def __init__(
        self,
        batch_size=5,
        db_path=None,
        files=None,
        summaries=None,
        summarizer=None,
        embeddings=None,
        reports_dir=None,
    ):
        """
        Initialize sync service with configuration.

        Args:
            batch_size: Files per processing batch (must be positive int)
            db_path: Local SQLite database path (default: settings.LOCAL_DB_PATH)
            files: FileRepository instance (for dependency injection)
            summaries: SummaryRepository instance (for dependency injection)
            summarizer: Summarizer instance (for dependency injection)
            embeddings: Embeddings instance (for dependency injection)
            reports_dir: Directory for sync reports (default: settings.REPORTS_DIR)

        Raises:
            ValueError: If batch_size is not a positive integer
        """
        if type(batch_size) is not int or batch_size < 1:
            raise ValueError("Batch size must be positive.")
        self.batch_size = batch_size
        self.registry = FileRegistry(db_path or settings.LOCAL_DB_PATH)
        self.db_path = self.registry.path
        self.reports_dir = Path(reports_dir or settings.REPORTS_DIR)
        # Dependency injection for repositories and AI providers
        self.files, self.summaries = files, summaries
        self.summarizer, self.embeddings = summarizer, embeddings
        # Initialize summary_service if all dependencies provided
        self.summary_service = (
            SummaryService(files, summaries, summarizer, embeddings, self.db_path)
            if all(
                value is not None
                for value in (files, summaries, summarizer, embeddings)
            )
            else None
        )
        self.report, self.last_result = SyncReport(), None
        self._queued_files = []
        self._dry_run = False
        self._scope_ids = None
        self._views = {}  # Path -> latest outcome mapping for deduplication

    def _repositories(self):
        """Lazy-initialize Supabase repositories if not injected."""
        if self.files is None:
            from searchify.repositories.files import FileRepository

            self.files = FileRepository(db_path=self.db_path)
        if self.summaries is None:
            from searchify.repositories.summaries import SummaryRepository

            self.summaries = SummaryRepository()

    def _providers(self):
        """Lazy-initialize AI providers and summary service if not injected."""
        from searchify.ai.embeddings import Embeddings
        from searchify.ai.summarizer import Summarizer

        if self.summarizer is None:
            self.summarizer = Summarizer()
        if self.embeddings is None:
            self.embeddings = Embeddings()
        if self.summary_service is None:
            self.summary_service = SummaryService(
                self.files,
                self.summaries,
                self.summarizer,
                self.embeddings,
                self.db_path,
            )

    def _view(self, entry, outcome, stage=None, error=None, reason=None):
        """
        Record an outcome for an entry, deduplicating by path.

        Updates existing view for the same path, or creates new entry
        in report and views dictionary.

        Args:
            entry: File entry dict
            outcome: Outcome string (completed, failed, stale, skipped)
            stage: Processing stage where outcome occurred
            error: Error dict if applicable
            reason: Reason string for skipped/stale outcomes

        Returns:
            Outcome row dict
        """
        row = make_outcome(entry, outcome, stage, error, reason)
        key = entry.get("path")
        if key is not None and key in self._views:
            self._views[key].update(row)
            return self._views[key]
        self.report.outcomes.append(row)
        if key is not None:
            self._views[key] = row
        return row

    def _classify_local(self, entries):
        """
        Classify non-eligible entries based on local state.

        Processes entries that are not eligible for AI processing
        (excluded, protected, errors, deleted, etc.) and records
        appropriate outcomes without calling remote services.

        Args:
            entries: List of file entries from scanner
        """
        states = self.registry.states()
        for entry in entries:
            if entry.get("eligible"):
                continue
            state = states.get(entry["path"], {})
            remote_id = state.get("remote_id")
            reason = entry.get("reason")
            if entry.get("scan_error"):
                row = self._record(entry, "stale", reason=reason, remote_id=remote_id)
                row.update(outcome="failed", error=entry["scan_error"])
                self.registry.save_state(
                    entry, "failed", error=row["error"], remote_id=remote_id
                )
            elif entry["change"] == "deleted":
                if state.get("status") == "unavailable":
                    self._view(entry, "skipped", reason="known_unavailable")
                else:
                    self._record(
                        entry,
                        "stale",
                        StaleContentError("Local file content is missing or changed."),
                        remote_id=remote_id,
                    )
            elif reason == "missing_directory":
                self._record(
                    entry,
                    "stale",
                    StaleContentError("Directory metadata unavailable."),
                    remote_id=remote_id,
                )
            elif reason in {"incomplete_scan", "changed_during_scan"}:
                self._record(entry, "stale", reason=reason, remote_id=remote_id)
            else:
                self._record(entry, "skipped", reason=reason, remote_id=remote_id)

    def _record(
        self,
        entry,
        outcome,
        error=None,
        stage="extraction",
        reason=None,
        remote_id=None,
    ):
        """
        Record outcome and persist state to local registry.

        Creates outcome row via _view, then saves state to SQLite
        registry if not in dry-run mode. For completed files, also
        records model versions for future validation.

        Args:
            entry: File entry dict
            outcome: Outcome string
            error: Error dict
            stage: Processing stage
            reason: Skip/stale reason
            remote_id: Supabase file ID

        Returns:
            Outcome row dict
        """
        row = self._view(
            {**entry, "file_id": remote_id or entry.get("file_id")},
            outcome,
            stage,
            error,
            reason,
        )
        if not self._dry_run and entry.get("root_id") is not None:
            status = (
                "unavailable"
                if entry.get("change") == "deleted"
                or entry.get("reason") == "missing_directory"
                else outcome
            )
            self.registry.save_state(
                entry,
                status,
                error=row.get("error"),
                remote_id=remote_id,
                summary_model=self._summary_identity(entry)
                if outcome == "completed"
                else None,
                embedding_model=settings.EMBEDDING_MODEL
                if outcome == "completed"
                else None,
                summary_version=settings.SUMMARY_VERSION
                if outcome == "completed"
                else None,
            )
        return row

    def _summary_identity(self, entry):
        from searchify.ai.providers import RoleClient, summary_identity

        client = getattr(self.summarizer, "client", None)
        if self.summarizer is not None and not isinstance(client, RoleClient):
            return self.summarizer.model_name
        return summary_identity(
            self.registry, entry["path"], getattr(client, "config", None)
        )

    def _valid_remote_summary(self, remote, entry, state):
        """
        Validate that a remote summary is current and compatible.

        Checks multiple conditions to determine if an existing remote
        summary can be reused without regeneration:
        1. Remote summary_status is "completed"
        2. Content hash matches local file
        3. Local state shows completed with matching models/versions
        4. Remote summary exists with matching content hash, model, version
        5. Remote embedding exists with matching model and valid vector

        Args:
            remote: Remote file metadata dict
            entry: Local file entry dict
            state: Local sync state dict

        Returns:
            True if remote summary is valid and reusable, False otherwise
        """
        if (
            remote.get("summary_status") != "completed"
            or remote.get("content_hash") != entry["content_hash"]
        ):
            return False
        # Fast path: local state confirms completion with current models
        if (
            state.get("status") == "completed"
            and state.get("content_hash") == entry["content_hash"]
            and state.get("summary_model") == self._summary_identity(entry)
            and state.get("embedding_model") == settings.EMBEDDING_MODEL
            and state.get("summary_version") == settings.SUMMARY_VERSION
        ):
            return True
        # Slow path: verify against Supabase
        summary = self.summaries.get_summary(remote["id"])
        if (
            not summary
            or summary.get("source_content_hash") != entry["content_hash"]
            or summary.get("model_name") != self._summary_identity(entry)
            or summary.get("summary_version", 1) != settings.SUMMARY_VERSION
        ):
            return False
        vector = self.summaries.get_summary_embedding(summary["id"])
        if not vector or vector.get("model_name") != settings.EMBEDDING_MODEL:
            return False
        try:
            import json

            from searchify.ai.embeddings import validate_embedding

            validate_embedding(
                json.loads(vector["embedding"])
                if isinstance(vector["embedding"], str)
                else vector["embedding"]
            )
        except (KeyError, TypeError, ValueError):
            return False
        return True

    def _prepare(self, entries, retry_failed, retry_permanent=False):
        """
        Reconcile local entries with remote state and build processing queue.

        This is the core reconciliation logic. For each registered directory:
        1. Fetch remote file metadata from Supabase
        2. Handle nested root conflicts (mark unavailable)
        3. Detect renames via content hash matching
        4. Validate existing summaries for reuse
        4. Classify files for processing, skipping, or retry
        5. Build metadata updates for Supabase
        6. Return queue of files needing AI processing

        Args:
            entries: Local file entries from scanner
            retry_failed: Whether to retry previously failed files
            retry_permanent: Whether to retry known non-retryable failures

        Returns:
            List of file dicts ready for batch processing
        """
        """One paginated metadata fetch per registered remote directory."""
        remote_dirs = {row["path"]: row for row in self.files.list_directories()}
        states = self.registry.states()
        registered = self.registry.directories()
        roots = {Path(d["path"]) for d in registered}
        queue = []
        for directory in registered:
            if self._scope_ids is not None and directory["id"] not in self._scope_ids:
                continue
            local = [entry for entry in entries if entry["root_id"] == directory["id"]]
            remote_dir = remote_dirs.get(display_path(directory["path"]))
            if remote_dir is None:
                if not local:
                    continue
                remote_dir = self.files.ensure_directory(directory["path"])
            rows = self.files.list_files(remote_dir["id"])
            root = Path(directory["path"])
            # Mark files from nested roots as unavailable in parent
            for row in rows:
                candidate = (root / row["relative_path"]).resolve()
                if any(
                    other != root
                    and other.is_relative_to(root)
                    and candidate.is_relative_to(other)
                    for other in roots
                ) and row.get("status") not in {"error", "skipped"}:
                    self.files.mark_unavailable(row["id"])
            remote = {row["relative_path"]: row for row in rows}
            updates, waiting, moved = [], [], set()
            # A unique content hash can identify a rename without regenerating AI artifacts.
            removed = {
                e["relative_path"]: remote[e["relative_path"]]
                for e in local
                if e["change"] == "deleted" and e["relative_path"] in remote
            }
            missing_hashes = {}
            for rel, record in removed.items():
                missing_hashes.setdefault(record.get("content_hash"), []).append(
                    (rel, record)
                )
            new_hash_counts = {}
            for entry in local:
                if entry.get("eligible") and entry["relative_path"] not in remote:
                    h = entry["content_hash"]
                    new_hash_counts[h] = new_hash_counts.get(h, 0) + 1
            for entry in local:
                row = remote.get(entry["relative_path"])
                previous = states.get(entry["path"], {})
                file_id = row["id"] if row else None
                if row and row.get("summary_status") == "processing":
                    # Never adopt a token from a journal as this worker's claim.
                    recovered = (
                        recover_claim(
                            self.files,
                            self.registry,
                            {
                                **row,
                                **entry,
                                "id": row["id"],
                                "content_hash": row["content_hash"],
                                "summary_status": "processing",
                                "summary_updated_at": row.get("summary_updated_at"),
                            },
                        )
                        if entry.get("eligible")
                        else None
                    )
                    if recovered is None:
                        self._view(
                            {**entry, "file_id": file_id},
                            "skipped",
                            reason="processing_elsewhere",
                        )
                        continue
                    row = {**row, **recovered}
                if not remote_dir.get("enabled", True):
                    self._record(
                        entry,
                        "skipped",
                        reason="remote_directory_disabled",
                        remote_id=file_id,
                    )
                    continue
                if entry.get("synthetic"):
                    if entry["reason"] == "missing_directory":
                        for missing in rows:
                            if missing.get("status") != "error":
                                self.files.mark_unavailable(missing["id"])
                        if entry["path"] not in self._views:
                            self._record(
                                entry,
                                "stale",
                                StaleContentError("Directory metadata unavailable."),
                            )
                    else:
                        self._record(
                            entry,
                            "skipped"
                            if entry["reason"]
                            in {
                                "sync_disabled",
                                "internal_metadata",
                                "protected_directory",
                            }
                            else "stale",
                            reason=entry["reason"],
                        )
                    continue
                if entry["change"] == "deleted":
                    # Handle removals after potential rename detection below.
                    continue
                if not entry["eligible"]:
                    outcome = (
                        "failed"
                        if entry.get("scan_error")
                        else "stale"
                        if entry["reason"] == "changed_during_scan"
                        else "skipped"
                    )
                    if row and row.get("status") != "skipped":
                        self.files.mark_skipped(row["id"], entry["reason"])
                    result = self._views.get(entry["path"]) or self._record(
                        entry,
                        "stale" if outcome == "failed" else outcome,
                        reason=entry["reason"],
                        remote_id=file_id,
                    )
                    if file_id:
                        result["file_id"] = file_id
                        self.registry.save_state(
                            entry,
                            result["outcome"],
                            error=result.get("error"),
                            remote_id=file_id,
                        )
                    if outcome == "failed":
                        result["outcome"] = "failed"
                        result["error"] = entry["scan_error"]
                        self.registry.save_state(
                            entry, "failed", error=result["error"], remote_id=file_id
                        )
                    continue
                if row is None:
                    candidates = missing_hashes.get(entry["content_hash"], [])
                    if (
                        len(candidates) == 1
                        and new_hash_counts[entry["content_hash"]] == 1
                        and candidates[0][1].get("summary_status") != "processing"
                    ):
                        old_rel, old_row = candidates[0]
                        result = self.files.move_metadata(
                            old_row["id"],
                            entry["relative_path"],
                            entry["filename"],
                            entry["size_bytes"],
                            entry["modified_ns"],
                            entry["content_hash"],
                        )
                        if result:
                            row = {
                                **old_row,
                                "relative_path": entry["relative_path"],
                                "filename": entry["filename"],
                            }
                            file_id = row["id"]
                            moved.add(old_rel)
                            previous = states.get(str(root / old_rel), previous)
                if row and self._valid_remote_summary(row, entry, previous):
                    if row.get("status") not in {
                        "indexed",
                        "metadata_only",
                    } and not self.files.restore_available(
                        row["id"], entry["content_hash"], row["status"]
                    ):
                        self._view(
                            {**entry, "file_id": file_id},
                            "skipped",
                            reason="concurrent_claim_lost",
                        )
                        continue
                    self.registry.save_state(
                        entry,
                        "completed",
                        remote_id=file_id,
                        summary_model=settings.SUMMARY_MODEL,
                        embedding_model=settings.EMBEDDING_MODEL,
                        summary_version=settings.SUMMARY_VERSION,
                    )
                    self._view(
                        {**entry, "file_id": file_id},
                        "skipped",
                        reason="already_synchronized",
                    )
                    continue
                changed = (
                    row is None or row.get("content_hash") != entry["content_hash"]
                )
                failed = previous.get("status") == "failed" or (
                    row and row.get("summary_status") == "failed"
                )
                retryable = (previous.get("error") or {}).get("retryable")
                same_failed_content = (
                    previous.get("status") == "failed"
                    and previous.get("content_hash") == entry["content_hash"]
                ) or (
                    row is not None
                    and row.get("summary_status") == "failed"
                    and not changed
                )
                if (
                    failed
                    and same_failed_content
                    and (
                        not retry_failed or (retryable is False and not retry_permanent)
                    )
                ):
                    self._view(
                        {**entry, "file_id": file_id},
                        "skipped",
                        reason="retry_required"
                        if retryable is not False
                        else "nonretryable_failure",
                    )
                    continue
                waiting.append((entry, row, previous))
                if changed or (row and row.get("summary_status") == "completed"):
                    updates.append(
                        dict(
                            owner_id=self.files.owner_id,
                            directory_id=remote_dir["id"],
                            relative_path=entry["relative_path"],
                            filename=entry["filename"],
                            extension=entry["extension"],
                            size_bytes=entry["size_bytes"],
                            modified_ns=entry["modified_ns"],
                            content_hash=entry["content_hash"],
                            status="indexed",
                            summary_status="pending",
                            summary_error=None,
                            **({"_expected": row} if row else {}),
                        )
                    )
            returned = (
                {
                    (row["directory_id"], row["relative_path"]): row
                    for row in self.files.upsert_metadata(updates)
                }
                if updates
                else {}
            )
            for entry, old_row, previous in waiting:
                row = (
                    returned.get((remote_dir["id"], entry["relative_path"])) or old_row
                )
                if row is None or (
                    (
                        old_row is None
                        or old_row.get("content_hash") != entry["content_hash"]
                        or old_row.get("summary_status") == "completed"
                    )
                    and (remote_dir["id"], entry["relative_path"]) not in returned
                ):
                    self._view(
                        {**entry, "file_id": old_row["id"] if old_row else None},
                        "skipped",
                        reason="concurrent_claim_lost",
                    )
                    continue
                file = {
                    **entry,
                    **row,
                    "path": entry["path"],
                    "root_id": entry["root_id"],
                    "max_size": entry["max_size"],
                    "allowed_extensions": entry["allowed_extensions"],
                }
                queue.append(file)
            for entry in local:
                if entry["change"] != "deleted":
                    continue
                row = remote.get(entry["relative_path"])
                if row and row.get("summary_status") == "processing":
                    continue
                if entry["relative_path"] in moved:
                    self._record(entry, "skipped", reason="moved_file")
                elif row:
                    if row.get("status") != "error":
                        self.files.mark_unavailable(row["id"])
                    if entry["path"] in self._views:
                        continue
                    if states.get(entry["path"], {}).get("status") == "unavailable":
                        self._view(
                            {**entry, "file_id": row["id"]},
                            "skipped",
                            reason="known_unavailable",
                        )
                    else:
                        self._record(
                            entry,
                            "stale",
                            StaleContentError(
                                "Local file content is missing or changed."
                            ),
                            remote_id=row["id"],
                        )
                else:
                    self._record(entry, "skipped", reason="missing_file")
        return queue

    def _process_batch(self, file_batch, progress_callback=None):
        """
        Process a batch of files through summarization and embedding.

        Initializes AI providers, checks runtime availability, then
        processes each file through SummaryService. Updates progress
        callback and tracks outcome counts.

        Args:
            file_batch: List of file dicts to process
            progress_callback: Optional progress callback

        Returns:
            Dict with counts for each outcome type
        """
        self._providers()
        if file_batch:
            check_processing_runtime(self.summarizer, self.embeddings)
        counts = {"completed": 0, "failed": 0, "stale": 0, "skipped": 0}
        for file in file_batch:
            _notify(progress_callback, safe_filename(file["filename"]), "processing")
            from searchify.services.processing_progress import observe

            observed = {}

            def stage_progress(event, observed=observed):
                if event["event"] != "started":
                    observed[event["event"]] = True
                _notify(progress_callback, event, "processing_stage")

            with observe(stage_progress):
                outcome = self.summary_service.process_file(file)
            outcome["processing"] = observed
            self.report.outcomes.append(outcome)
            if outcome.get("journal_error"):
                self.report.run_errors.append(outcome["journal_error"])
            if file.get("path") is not None:
                self._views[file["path"]] = outcome
            counts[outcome["outcome"]] += 1
            if outcome["error"] and outcome["outcome"] == "failed":
                _notify(progress_callback, outcome["error"]["message"], "error")
            _notify(
                progress_callback, safe_filename(file["filename"]), outcome["outcome"]
            )
        return counts

    def sync(
        self,
        progress_callback=None,
        retry_failed=False,
        dry_run=False,
        retry_permanent=False,
        directory=None,
    ):
        """Scan, reconcile and process registered files, or return a local preview.

        Normal runs hold the workspace lock, refresh metadata, reconcile Supabase,
        process queued files and save a sanitized report. Progress is recorded per
        file; SQLite and remote writes are not one distributed transaction.

        Args:
            progress_callback: Optional callback(value, event) for UI progress.
            retry_failed: Allow eligible failed files to reenter processing.
            dry_run: Scan with the usual hashing behavior and compare local state,
                but skip locking/initialization, metadata writes, remote services,
                AI processing and report-file publication. The returned report is
                in memory only and is not a live connection/remote freshness check.
            retry_permanent: With retry_failed, permit retry of nonretryable errors.
        directory: Optional exact registered root. Scanning and reconciliation
            process only that root; nested registrations retain separate ownership.

        Returns:
            Dictionary with outcome counts, report and optional report_path.
            last_result is set during finalization even when processing raises.

        Raises:
            ValueError: retry_permanent is supplied without retry_failed.
            RegistryBusy: A normal run cannot acquire the workspace lock.
            Exception: Runtime/provider/persistence failure; completed work may
                already have been saved and the caller should inspect last_result.
        """
        if retry_permanent and not retry_failed:
            raise ValueError("retry_permanent requires retry_failed.")
        self.report, self.last_result = SyncReport(), None
        self._dry_run, self._queued_files = dry_run, []
        self._scope_ids = None
        self._views = {}
        self.report.dry_run = dry_run
        result = {}
        lock, locked = None, False
        try:
            if not dry_run:
                lock = self.registry.lock()
                lock.__enter__()
                locked = True
                self.registry.initialize()
            if directory is not None:
                target = Path(directory).expanduser().resolve()
                selected = [
                    row["id"]
                    for row in self.registry.directories()
                    if Path(row["path"]) == target
                ]
                if not selected:
                    raise ValueError(
                        "The sync folder must be an existing registered root."
                    )
                self._scope_ids = frozenset(selected)
            _notify(progress_callback, None, "starting")
            scanner = Scanner(
                self.registry,
                exclude_paths=(
                    self.reports_dir,
                    settings.REVIEWS_DIR,
                    settings.PLANS_DIR,
                ),
            )
            entries, metrics, _ = (
                scanner.scan()
                if self._scope_ids is None
                else scanner.scan(root_ids=self._scope_ids)
            )
            self.report.metrics = metrics
            self._queued_files = entries
            if dry_run:
                states = self.registry.states()
                for entry in entries:
                    state = states.get(entry["path"], {})
                    needed = entry.get("eligible") and not (
                        entry["change"] == "unchanged"
                        and state.get("status") == "completed"
                        and state.get("summary_model") == self._summary_identity(entry)
                        and state.get("embedding_model") == settings.EMBEDDING_MODEL
                        and state.get("summary_version") == settings.SUMMARY_VERSION
                    )
                    reason = (
                        "dry_run_would_process"
                        if needed
                        else entry.get("reason") or "already_synchronized"
                    )
                    if (
                        state.get("status") == "failed"
                        and entry["change"] == "unchanged"
                    ):
                        retryable = (state.get("error") or {}).get("retryable")
                        if not retry_failed or (
                            retryable is False and not retry_permanent
                        ):
                            reason = (
                                "nonretryable_failure"
                                if retryable is False
                                else "retry_required"
                            )
                    self._view(entry, "skipped", reason=reason)
                return result
            self.registry.refresh(entries)
            self._classify_local(entries)
            if not entries:
                return result
            states = self.registry.states()
            if not any(entry.get("eligible") for entry in entries) and not any(
                states.get(entry["path"], {}).get("remote_id") for entry in entries
            ):
                self.report.metrics["cloud_reconciliation"] = (
                    "not attempted: no eligible or previously linked local files"
                )
                return result
            entries = [
                entry
                for entry in entries
                if entry.get("reason")
                not in {"sync_disabled", "protected_directory", "internal_metadata"}
            ]
            if not entries:
                return result
            self._repositories()
            _notify(progress_callback, len(entries), "scanned")
            _notify(
                progress_callback,
                {"stage": "reconciliation", "event": "started"},
                "processing_stage",
            )
            self._queued_files = self._prepare(entries, retry_failed, retry_permanent)
            _notify(progress_callback, self.report.snapshot()["counts"], "classified")
            _notify(progress_callback, len(self._queued_files), "queued")
            if self._queued_files:
                self._providers()
            for start in range(0, len(self._queued_files), self.batch_size):
                self._process_batch(
                    self._queued_files[start : start + self.batch_size],
                    progress_callback,
                )
                _notify(
                    progress_callback,
                    self.report.snapshot()["counts"],
                    "batch_completed",
                )
            return result
        except RegistryBusy:
            self.report.run_errors.append(
                describe_error("persistence", RegistryBusy("Workspace locked."))
            )
            raise
        except BaseException as error:
            stage = (
                getattr(error, "processing_stage", "summarization")
                if isinstance(error, OllamaUnavailableError)
                else "persistence"
            )
            if isinstance(error, KeyboardInterrupt):
                self.report.interrupted = True
            else:
                self.report.run_errors.append(describe_error(stage, error))
            recorded = set(self._views)
            try:
                previous_states = self.registry.states()
            except Exception:  # noqa: BLE001 - state capture is best-effort
                previous_states = {}
            for entry in self._queued_files:
                if entry.get("path") in recorded:
                    continue
                if not isinstance(error, Exception):
                    self._view(entry, "skipped", reason="run_aborted_before_processing")
                    continue
                previous = previous_states.get(entry["path"], {})
                verified = (
                    previous.get("status") == "completed"
                    and previous.get("content_hash") == entry.get("content_hash")
                    and previous.get("root_id") == entry.get("root_id")
                    and previous.get("summary_model") == settings.SUMMARY_MODEL
                    and previous.get("embedding_model") == settings.EMBEDDING_MODEL
                    and previous.get("summary_version") == settings.SUMMARY_VERSION
                )
                if verified:
                    self._view(
                        {**entry, "file_id": previous.get("remote_id")},
                        "skipped",
                        reason="cloud_validation_unavailable",
                    )
                else:
                    try:
                        self._record(
                            entry,
                            "failed",
                            error,
                            stage,
                            reason="batch_setup_failed",
                            remote_id=entry.get("id") or previous.get("remote_id"),
                        )
                    except Exception as status_error:  # noqa: BLE001 - status persistence is non-fatal
                        self._views[entry["path"]]["status_error"] = describe_error(
                            "persistence", status_error
                        )
            raise
        finally:
            if locked:
                lock.__exit__(None, None, None)
            self.report.finished_at = now()
            snapshot = self.report.snapshot()
            result.update(snapshot["counts"], report=snapshot, report_path=None)
            if not dry_run:
                try:
                    result["report_path"] = str(self.report.save(self.reports_dir))
                except OSError as error:
                    result["report_save_error"] = describe_error("persistence", error)
            self.last_result = result
