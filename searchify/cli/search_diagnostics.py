"""Structured retrieval outcomes and cached follow-ups, with no automatic sync."""

import re

from searchify.cli import presentation as ui
from searchify.reporting.sync_report import describe_error


def unavailable(error, query, scope=None):
    """Classify safe categories rather than exposing provider response bodies."""
    category = describe_error("embedding", error)["category"]
    if (
        type(error).__name__ in ("AuthenticationError", "CloudAuthenticationRequired")
        or category == "http_authentication"
    ):
        reason, next_step = (
            "Cloud authentication required or expired",
            "Ask for live cloud verification to recover sign-in, then retry this search.",
        )
    elif category in ("timeout", "connection_error", "service_unavailable"):
        reason, next_step = (
            "The embedding runtime or cloud connection is unavailable",
            "Check the local model and connection with searchify doctor; retry when available.",
        )
    elif category == "invalid_embedding":
        reason, next_step = (
            "The query embedding is incompatible or invalid",
            "Check the configured embedding model and required 768 dimensions.",
        )
    elif category in ("database_permission", "http_permission"):
        reason, next_step = (
            "Cloud records are not accessible to this account",
            "Check the authenticated account and row-level permissions; no sync was started.",
        )
    else:
        reason, next_step = (
            "The semantic search could not complete",
            "Check provider configuration, model availability and scoped cloud access before retrying.",
        )
    ui.report(
        "SEARCH UNAVAILABLE",
        summary=(
            ("Query", query),
            ("Scope", scope or "Registered roots"),
            ("Reason", reason),
        ),
        coverage=(
            ("operation", "search"),
            ("search_mode", "descriptions"),
            ("retrieval_state", "unavailable"),
            ("diagnostic", category),
        ),
        notes=(
            "No search results were established. Unknown availability does not mean no relevant files exist.",
        ),
        next_step=next_step,
    )


def followup(request, memory):
    """Answer why/no-results from the last search, independently of review references."""
    report = memory.search_report
    if report is None:
        return False
    text = request.casefold()
    if re.search(
        r"\b(find|search|sync|register|delete|index|inspect)\b", text
    ) and not re.search(
        r"no results|no matches|why no|why nothing|search unavailable", text
    ):
        return False
    if re.search(
        r"\b(no results|no matches|why no|why nothing|search unavailable)\b", text
    ):
        ui.show_cached(report, "auto")
        return True
    if (
        memory.conversation_context.reference_source == "search"
        and not memory.conversation_context.recent_search_results
        and report.references
    ):
        ui.report(
            "SEARCH REFERENCES EXPIRED",
            summary=(
                (
                    "Evidence",
                    "The retained search references have expired; they are not current proof.",
                ),
            ),
            next_step="Ask for a new approved search or bounded content review.",
            remember=False,
        )
        return True
    historical = dict(report.coverage).get("retrieval_state") == "historical"
    asks = bool(re.search(r"\b(proof|evidence|why|second one)\b", text))
    if (
        not asks
        or not report.references
        or re.search(r"\b(review|inspected|developer guide recommendation)\b", text)
    ):
        return False
    # A later content review owns its own proof; a new search supersedes older reviews.
    if (
        not historical
        and memory.last_report is not report
        and memory.subject != "search"
    ):
        return False
    from searchify.cli.conversation import result_number

    resolution = memory.conversation_context.resolve(request)
    if resolution.kind == "clarification":
        ui.report(
            "SEARCH REFERENCE",
            summary=(("Question", resolution.question),),
            remember=False,
        )
        return True
    resolved_number = next(
        (
            n
            for n, ref in enumerate(report.references, 1)
            if resolution.paths and ref.path == resolution.paths[0]
        ),
        None,
    )
    number = (
        result_number(request)
        or resolved_number
        or (
            report.references.index(memory.selected_file) + 1
            if memory.selected_file in report.references
            else 1
        )
    )
    if not 1 <= number <= len(report.references):
        ui.report(
            "SEARCH EVIDENCE",
            summary=(("Choose result", f"1–{len(report.references)}"),),
            remember=False,
        )
        return True
    memory.conversation_context.last_intent = "follow-up:search"
    memory.conversation_context.reference_source = "search"
    ref = report.references[number - 1]
    memory.selected_file = ref
    memory.subject = "search"
    ui.report(
        "SEARCH EVIDENCE",
        summary=(
            ("File", ref.path),
            (
                "Evidence source",
                "Historical reference only; saved descriptions were not retained"
                if historical
                else "Stored summary and vector ranking"
                if ref.kind == "semantic"
                else "Indexed filename",
            ),
        ),
        sections=(
            (
                "Observed evidence",
                tuple(
                    (f"Item {n}", value) for n, value in enumerate(ref.evidence[:3], 1)
                ),
            ),
        ),
        notes=(
            "Semantic similarity is not verified content proof; no original file was read. Saved summaries can be incomplete or stale.",
            "Ask for a separately approved content review if you need excerpts or line references.",
        ),
        remember=False,
    )
    return True
