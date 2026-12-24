"""CLI for incremental file synchronization."""

import argparse
import sys
import time
from collections import Counter, deque
from threading import RLock


# Reject zero/negative batch sizes during argument parsing, before constructing services.
def positive_int(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return number


# Share sync flags with the unified parser; permanent retries require the normal retry opt-in.
def add_arguments(parser):
    parser.add_argument(
        "--batch-size",
        type=positive_int,
        default=5,
        help="Number of files to process per batch (default: 5)",
    )
    parser.add_argument(
        "--directory",
        help="Sync one registered root only; nested registered roots keep separate ownership",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview local changes without modifying data or calling AI/cloud services",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="Retry eligible failed files unless their recorded error is known to be nonretryable; interrupted work resumes automatically",
    )
    parser.add_argument(
        "--retry-permanent",
        action="store_true",
        help="With --retry-failed, explicitly retry known nonretryable errors after fixing their configuration or cause",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Show additional sanitized diagnostics; never raw tracebacks or provider bodies",
    )


# Translate SyncService callback events into terminal progress and a final sanitized report.
class ProgressDisplay:
    # Track per-outcome counters locally; service reports remain the authoritative saved
    # results.
    def __init__(self, verbose=False, detailed=False):
        from searchify.cli.output import is_interactive

        self.interactive = is_interactive()
        self.verbose = verbose
        self.detailed = detailed
        self.lock = RLock()
        self.activity = None
        self.stage = "scanning"
        self.centered = False
        self.queue_total = None
        self.queue_done = 0
        self.file_start = None
        self.durations = deque(maxlen=20)
        self.start_time = time.time()
        self.last_update = 0
        self.current_file = None
        self.state = {}
        self.processing_counts = Counter()
        self.total = 0
        self.completed = 0
        self.failed = 0
        self.stale = 0
        self.skipped = 0

    # Classification seeds counters; subsequent file and batch events update visible progress.
    def __call__(self, value, event):
        with self.lock:
            self._event(value, event)

    def _event(self, value, event):
        now = time.time()
        if event == "processing_stage":
            self.stage = value["stage"]
            if value.get("event") != "started":
                self.processing_counts[value["event"]] += 1
            return
        if self.interactive and not self.verbose:
            self._compact_event(value, event)
            return
        if event == "starting":
            print("Starting synchronization...")
        elif event == "scanned":
            self.total = value
            print(f"Found {self.total} discovered or indexed entries to classify.")
        elif event == "metadata_upserted":
            print(f"Updated metadata for {value} file(s).")
        elif event == "classified":
            self.completed = value.get("completed", 0)
            self.failed = value.get("failed", 0)
            self.stale = value.get("stale", 0)
            self.skipped = value.get("skipped", 0)
            print(
                f"Classified {value['total']} entries; {max(0, self.total - value['total'])} awaiting processing."
            )
        elif event == "skipped":
            self.skipped += 1
            self._print_progress(value, "skipped")
        elif event == "processing":
            self.current_file = value
            print(f"  Processing: {value}...")
        elif event == "completed":
            self.completed += 1
            self._print_progress(value, "done")
        elif event == "failed":
            self.failed += 1
            self._print_progress(value, "FAILED")
        elif event == "stale":
            self.stale += 1
            self._print_progress(value, "stale (skipped)")
        elif event == "batch_completed":
            self.state = value
            elapsed = time.time() - self.start_time
            print(
                f"  Batch complete: {self.state.get('completed', 0)} completed, "
                f"{self.state.get('failed', 0)} failed, {self.state.get('stale', 0)} stale "
                f"({elapsed:.1f}s elapsed)"
            )
        elif event == "error":
            print(f"Error: {value}")

        self.last_update = now

    def _eta(self):
        """Estimate from completed-file durations only; cold start has no invented ETA."""
        from searchify.ui.sync_progress import estimate

        remaining = (
            max(0, self.queue_total - self.queue_done)
            if self.queue_total is not None
            else None
        )
        return estimate(self.durations, remaining)

    def _compact_event(self, value, event):
        """Update live state only; never append per-file lines to scrollback."""
        if event == "scanned":
            self.total = value
        elif event == "classified":
            self.completed = value.get("completed", 0)
            self.failed = value.get("failed", 0)
            self.stale = value.get("stale", 0)
            self.skipped = value.get("skipped", 0)
        elif event == "queued":
            self.queue_total = value
            self.queue_done = 0
            self.durations.clear()
        elif event == "processing":
            self.current_file = value
            self.stage = "extraction"
            self.file_start = time.monotonic()
        elif event in ("completed", "failed", "stale", "skipped"):
            if event == "completed" and self.file_start is not None:
                self.durations.append(max(0.001, time.monotonic() - self.file_start))
            self.file_start = None
            self.queue_done += 1
            setattr(self, event, getattr(self, event) + 1)
        elif event == "batch_completed":
            self.state = value
            for name in ("completed", "failed", "stale", "skipped"):
                setattr(self, name, value.get(name, 0))

    # Include skipped/stale entries in progress because they also finish classification.
    def _print_progress(self, filename, status):
        elapsed = time.time() - self.start_time
        processed = self.completed + self.failed + self.stale + self.skipped
        print(f"  [{processed}/{self.total}] {filename}: {status} ({elapsed:.1f}s)")

    # Render persisted results and separately warn when report publication failed.
    def final_summary(self, result, local_status=None):
        from searchify.cli.reports import render_report

        if self.interactive and not self.verbose:
            report = result["report"]
            if report.get("dry_run"):
                from searchify.cli.result_reports import preview_result

                preview_result(report, result.get("report_path"))
            else:
                from searchify.cli.result_reports import sync_result

                sync_result(
                    report,
                    result.get("report_path"),
                    local_status,
                    result.get("report_save_error"),
                )
        else:
            render_report(
                result["report"], result.get("report_path"), verbose=self.verbose
            )
        if result.get("report_save_error") and (not self.interactive or self.verbose):
            print(
                "Warning: the local JSON report could not be saved; check reports-directory permissions."
            )


# Run searchify sync with lazy dependencies; return 2 for invalid flags, 130 for
# interruption, 1 for failure.
def run(args):
    try:
        from searchify.services.sync_service import SyncService
    except ImportError:
        print(
            "Sync runtime dependencies are unavailable. Use the intended environment and run: python -m pip install -e .",
            file=sys.stderr,
        )
        return 1
    try:
        from searchify.ui.layout import active
        from searchify.ui.mascot import show_banner

        if not active.get():
            show_banner()
    except Exception:  # noqa: BLE001,S110 - banner is cosmetic
        pass

    display = ProgressDisplay(verbose=args.verbose, detailed=True)

    if args.retry_permanent and not args.retry_failed:
        print("--retry-permanent requires --retry-failed.", file=sys.stderr)
        return 2
    service = SyncService(batch_size=args.batch_size)
    options = {"directory": args.directory} if getattr(args, "directory", None) else {}
    try:
        from searchify.ui.sync_progress import live

        with live(display):
            result = service.sync(
                progress_callback=display,
                retry_failed=args.retry_failed,
                dry_run=args.dry_run,
                retry_permanent=args.retry_permanent,
                **options,
            )
    except KeyboardInterrupt:
        from searchify.cli import output
        from searchify.cli import presentation as ui
        from searchify.services.sync_status import snapshot
        from searchify.ui.reporting import StatusText

        facts = snapshot(service.db_path, getattr(args, "directory", None))
        completed = (facts.get("statuses") or {}).get("completed")
        if output.is_interactive():
            ui.report(
                "SYNC INTERRUPTED",
                summary=(
                    ("Result", StatusText("Cancelled", "pending")),
                    (
                        "Recorded completed",
                        StatusText(
                            completed if completed is not None else "Unknown",
                            "recorded",
                        ),
                    ),
                    ("Cloud verification", StatusText("Pending", "unknown")),
                ),
                notes=(
                    "No further work will run. A later approved sync can recover eligible interrupted/expired claims.",
                ),
                remember=False,
            )
        else:
            count = (
                f"{completed} file{'s' if completed != 1 else ''} recorded as completed."
                if completed is not None
                else "Local completed count unavailable."
            )
            print(
                "Sync interrupted. " + count + " Cloud verification pending.",
                file=sys.stderr,
            )
        return 130
    except Exception as error:  # noqa: BLE001 - sanitize unexpected errors for CLI
        if service.last_result:
            display.final_summary(service.last_result)
            if display.interactive:
                return 1
        from searchify.reporting.sync_report import describe_error

        diagnostic = describe_error("persistence", error)
        if display.interactive:
            from searchify.cli import presentation as ui

            ui.error(
                "SYNC STOPPED",
                diagnostic["exception_type"],
                diagnostic["corrective_action"],
            )
        else:
            print(
                f"Sync stopped: {diagnostic['exception_type']}. {diagnostic['corrective_action']}",
                file=sys.stderr,
            )
        return 1
    from searchify.services.sync_status import snapshot

    local_status = snapshot(service.db_path, getattr(args, "directory", None)).get(
        "statuses"
    )
    display.final_summary(result, local_status=local_status)
    return (
        1
        if result.get("failed")
        or result.get("report_save_error")
        or result["report"]["run_errors"]
        else 0
    )
