"""Explain timing evidence without starting work or pretending index totals are work.

Current saved reports contain whole-run wall time, including scanning, retries and
possibly concurrent/reused processing. They do not retain compatible per-file
samples or model/batch configuration. Dividing that duration by completed files
would create an unsupported estimate, so missing inputs remain explicit.
"""

from searchify.ai.answer_requirements import estimation_question
from searchify.cli import presentation as ui


def handle(request, memory):
    """Answer estimation questions from cached scope evidence; perform no reads."""
    if not estimation_question(request):
        return False
    memory.conversation_context.last_intent = "estimate_sync"
    report = memory.workload_report
    coverage = dict(report.coverage) if report else {}
    remaining = coverage.get("preview_candidates")
    directory = coverage.get("folder") or memory.directory
    ui.report(
        "SYNC TIME ESTIMATE",
        summary=(
            ("Folder", directory or "No folder selected"),
            (
                "Eligible at preview",
                remaining
                if remaining is not None
                else "Unknown; a current scoped preview is needed",
            ),
            ("Estimated time", "Not reliable from the available measurements"),
        ),
        sections=(
            (
                "Missing evidence",
                (
                    ("Timing", "Comparable per-file samples are not saved across runs"),
                    (
                        "Run duration",
                        "Includes scanning, cloud overhead and possible concurrency/reuse",
                    ),
                    (
                        "Eligibility",
                        "Index totals minus completions do not account for rules, stale files or active claims",
                    ),
                ),
            ),
        ),
        notes=(
            "Cached eligible candidates are not a guarantee of claim availability or permission to retry failures. Any preview is historical, not a current guarantee. No scanning, AI, uploads or sync was started to answer this question.",
            "An approved scoped dry-run can identify work under current rules, but it does not measure model or cloud processing time. A timed processing sample requires separate approval.",
        ),
        next_step="Ask for a sync dry-run for this folder, or explicitly approve a scoped processing run to observe its live ETA.",
        remember=False,
    )
    memory.remember(
        request,
        "Sync duration unknown; compatible timing samples are unavailable. No processing started.",
    )
    return True
