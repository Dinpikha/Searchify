"""
CLI Reports Module - Display Local Sync History

This module implements the `searchify report` command for viewing
saved synchronization reports. It loads JSON report files from the
local reports directory and renders them with sanitized output.

Features:
- Lists report history with summary counts (--history)
- Renders latest report with metrics, outcomes, and error details
- Sanitizes filenames, error messages, and identifiers
- Groups failures by category and stage for actionable insights
- Verbose mode shows status persistence errors

Report structure:
- Metrics: scan statistics (discovered, new, modified, etc.)
- Counts: outcome tallies (completed, failed, stale, skipped)
- Outcomes: per-file results with reasons and errors
- Problem groups: failures grouped by category/stage
- Run errors: pipeline-level errors

Used by: CLI app.py command dispatcher
"""

from searchify.cli import workspace
from searchify.reporting.history import load_reports
from searchify.reporting.sync_report import (
    safe_filename,
)


def render_report(report, path=None, verbose=False):
    """
    Render a synchronization report to console.

    Args:
        report: Report dict from load_reports()
        path: Optional report file path for display
        verbose: Include status persistence errors
    """
    from searchify.cli.result_reports import preview_result, sync_result

    if report.get("dry_run"):
        preview_result(report, path)
    else:
        sync_result(report, path, verbose=verbose)


def run(args):
    """
    Execute report command.

    Args:
        args: Parsed arguments (history, verbose flags)

    Returns:
        Exit code (0=OK, 1=no reports or invalid reports)
    """
    _, directory = workspace.local_paths()
    reports, invalid = load_reports(directory)
    from searchify.cli import presentation as ui
    from searchify.ui.reporting import StatusText

    warning = (
        (f"{invalid} unreadable or invalid report(s) were ignored.",) if invalid else ()
    )
    if not reports:
        ui.report(
            "SYNC HISTORY",
            summary=(
                (
                    "Saved reports",
                    StatusText(
                        "No readable reports" if invalid else "None yet", "unknown"
                    ),
                ),
            ),
            notes=warning
            + (
                (
                    "No readable synchronization reports available."
                    if invalid
                    else "No saved synchronization reports yet."
                ),
            ),
            next_step="searchify sync --dry-run to preview your first sync.",
        )
        return 1 if invalid else 0
    if args.history:
        ui.report(
            "SYNC HISTORY",
            columns=("Report", "Completed", "Failed", "Stale", "Skipped"),
            rows=[
                (
                    safe_filename(path.name),
                    StatusText(report["counts"]["completed"], "recorded"),
                    StatusText(
                        report["counts"]["failed"],
                        "failed" if report["counts"]["failed"] else "info",
                    ),
                    report["counts"]["stale"],
                    report["counts"]["skipped"],
                )
                for path, report in reports
            ],
            table_title="Saved operations",
            notes=warning,
            next_step="searchify report --verbose for latest operation details.",
        )
    else:
        path, report = reports[0]
        render_report(report, path, verbose=getattr(args, "verbose", False))
    return 0
