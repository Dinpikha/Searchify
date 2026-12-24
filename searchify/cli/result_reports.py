"""Shared operation results from observed counters; no filesystem/network work."""

from searchify.cli import presentation as ui
from searchify.reporting.skip_reasons import groups
from searchify.reporting.sync_report import (
    ACTIONS,
    _request_id,
    safe_error_message,
    safe_identifier,
)
from searchify.ui.reporting import StatusText as S


def storage(processing=None):
    processing = processing or {}
    summary_writes = processing.get("summary_saved")
    vector_writes = processing.get("embedding_saved")
    return (
        ("Original files", "Local only · not uploaded as backups"),
        ("Local index", "SQLite · metadata and processing history"),
        (
            "Summaries",
            f"Supabase · {summary_writes} acknowledged writes"
            if type(summary_writes) is int
            else "Supabase when successfully written; no SQLite text copies",
        ),
        (
            "Embeddings",
            f"Supabase · {vector_writes} acknowledged writes"
            if type(vector_writes) is int
            else "Supabase when successfully written",
        ),
        ("Cloud metadata", "Supabase when successfully written"),
    )


def sync_result(report, path=None, local_status=None, save_error=None, verbose=False):
    """Keep run completions, journal pending counts and live verification separate."""
    counts = report["counts"]
    processing = report.get("processing") or {}
    pending = (
        local_status["pending"] + local_status["processing"]
        if local_status
        else 0
        if report.get("remaining") == 0
        else "Unknown"
    )
    sections = [
        (
            "Sync summary",
            (
                ("Completed", S(counts["completed"], "recorded")),
                (
                    "Failed",
                    S(counts["failed"], "failed" if counts["failed"] else "info"),
                ),
                ("Pending", S(pending, "pending")),
                ("Skipped", S(counts["skipped"], "detail")),
                ("Stale", S(counts["stale"], "partial" if counts["stale"] else "info")),
                ("Cloud verified", S("Not checked", "unknown")),
            ),
        ),
        ("Storage details", storage(processing)),
    ]
    if processing:
        sections.append(
            (
                "Processing details",
                (
                    (
                        "Generated now",
                        S(processing.get("summary_generated", "Unknown"), "recorded"),
                    ),
                    (
                        "Reused summaries",
                        S(processing.get("summary_reused", "Unknown"), "info"),
                    ),
                ),
            )
        )
    if verbose:
        metrics = report.get("metrics") or {}
        measured = tuple(
            (key.replace("_", " ").capitalize(), value)
            for key, value in metrics.items()
            if type(value) is int and value >= 0
        )
        if measured:
            sections.append(("Scan details", measured))
    errors = [row.get("error") for row in report.get("outcomes", ())] + list(
        report.get("run_errors", ())
    )
    categories = tuple(
        dict.fromkeys(
            error.get("category")
            for error in errors
            if isinstance(error, dict) and error.get("category") in ACTIONS
        )
    )
    if categories:
        sections.append(
            (
                "Recovery",
                tuple(
                    (category.replace("_", " ").capitalize(), ACTIONS[category])
                    for category in categories
                ),
            )
        )
    skipped = groups(report.get("outcomes", ()))
    if skipped:
        sections.append(
            (
                "Skipped by reason",
                tuple(
                    (key, S(value, "detail")) for key, value in sorted(skipped.items())
                ),
            )
        )
    issues = []
    for error in report.get("run_errors", ()):
        issues.append(safe_error_message(error.get("message")))
    if save_error:
        issues.append(
            "The local JSON report could not be saved; check report-directory permissions."
        )
    if (
        type(processing.get("summary_generated")) is int
        and type(processing.get("summary_saved")) is int
        and processing["summary_generated"] > processing["summary_saved"]
    ):
        issues.append(
            f"{processing['summary_generated'] - processing['summary_saved']} generated summaries have no confirmed summary write. There is no local summary backup."
        )
    if issues:
        sections.append(
            (
                "Needs attention",
                tuple(
                    ("Issue", S(value, "partial")) for value in dict.fromkeys(issues)
                ),
            )
        )
    details = []
    for row in report.get("outcomes", ()):
        reason = (
            row.get("reason")
            or (row.get("error") or {}).get("category")
            or "Completion checks passed; live cloud verification not performed"
        )
        parts = [
            row.get("relative_path") or row.get("filename") or "File",
            "Recorded outcome: " + row["outcome"],
            "Reason: " + reason,
        ]
        error = row.get("error")
        if isinstance(error, dict):
            parts.append("Error: " + safe_error_message(error.get("message")))
            parts.append(
                "Exception: "
                + (safe_identifier(error.get("exception_type")) or "Unknown")
            )
            parts.append(
                "Stage: "
                + (
                    error.get("stage")
                    if error.get("stage")
                    in {"extraction", "summarization", "embedding", "persistence"}
                    else "Unknown"
                )
            )
            parts.append(
                "Retryable: "
                + str(
                    error.get("retryable")
                    if type(error.get("retryable")) is bool
                    else "Unknown"
                )
            )
            if (
                type(error.get("http_status")) is int
                and 100 <= error["http_status"] <= 599
            ):
                parts.append("HTTP " + str(error["http_status"]))
            request = _request_id(error.get("provider_request_id"))
            if request:
                parts.append("Request ID: " + request)
        for label, key in (
            ("Status persistence", "status_error"),
            ("Local journal", "journal_error"),
        ):
            if isinstance(row.get(key), dict):
                parts.append(label + ": " + safe_error_message(row[key].get("message")))
        details.append(tuple(parts))
    details = tuple(details)
    notes = (
        "Completed and skipped describe this run. Pending comes from the local journal; none of these counts is live cloud verification.",
    )
    if skipped:
        notes += (
            "Skip totals cover observed entries, not files inside pruned directories.",
        )
    run_summary = sections.pop(0)[1]
    ui.report(
        "SYNC INTERRUPTED" if report.get("interrupted") else "SEARCHIFY · SYNC SUMMARY",
        summary=run_summary + ((("Saved report", str(path)),) if path else ()),
        sections=tuple(sections),
        details=details,
        columns=("Filename", "Recorded outcome", "Diagnostics") if verbose else (),
        rows=tuple(
            (
                detail[0],
                detail[1].removeprefix("Recorded outcome: "),
                " · ".join(detail[2:]),
            )
            for detail in details
        )
        if verbose
        else (),
        display_limit=None if verbose else 20,
        notes=notes,
        extra_details=(("Local report: " + str(path),) if path else ()),
        coverage=(("operation", "sync"),),
        next_step="/details for filenames and reasons · searchify report --verbose for saved diagnostics.",
        tone="warning" if counts["failed"] or counts["stale"] or issues else "info",
    )


def preview_result(report, path=None):
    """Preview facts remain distinct from execution and provider-health checks."""
    ui.report(
        "SYNC PREVIEW",
        summary=(
            (
                "Work to review",
                S(
                    report.get("remaining")
                    if report.get("remaining") is not None
                    else "Unknown",
                    "pending",
                ),
            ),
        ),
        sections=(
            (
                "Access and changes",
                (
                    (
                        "Source files",
                        "Eligible contents may be read locally for hashing",
                    ),
                    ("AI / network", "Not used"),
                    ("Persisted changes", "None"),
                    ("Cloud verification", S("Not checked", "unknown")),
                ),
            ),
        ),
        coverage=(
            ("operation", "sync-preview"),
            (
                "preview_candidates",
                str(
                    sum(
                        row.get("reason") == "dry_run_would_process"
                        for row in report.get("outcomes", ())
                    )
                )
                if isinstance(report.get("outcomes"), (list, tuple))
                else "Unknown",
            ),
        ),
        details=tuple(
            (
                row.get("relative_path") or row.get("filename") or "File",
                row.get("reason") or "Preview",
            )
            for row in report.get("outcomes", ())
        ),
        extra_details=(("Local report: " + str(path),) if path else ()),
        notes=("A dry run previews work; it does not check provider connections.",),
        next_step="Review and approve a scoped sync when ready.",
    )
