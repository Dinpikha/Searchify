"""Answer review references from bounded trusted state, without model routing.

Stored citations are historical observations. Only an explicitly confirmed reread
can update them; neither a saved chat summary nor a filename grants read access.
"""

import re
from pathlib import Path

from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.core.importance import read_source
from searchify.core.review_evidence import collect
from searchify.ui.reporting import PathText


def evidence_question(request):
    text = request.casefold()
    return bool(
        re.search(
            r"\b(proof|evidence|rationale)\b|\bwhy\b.*\b(that|it|choose|recommend|one)\b",
            text,
        )
    )


def handle(request, memory):
    """Consume review follow-ups, preserving recommendations across other commands."""
    from searchify.cli.conversation import result_number

    text = request.casefold()
    if re.search(r"\b(find|search|sync|register|delete|index|inspect)\b", text):
        return False
    refs = tuple(ref for ref in memory.review_files if ref.review)
    resolution = memory.conversation_context.resolve(request)
    if resolution.kind == "clarification" and refs:
        output.line(resolution.question)
        return True
    if resolution.paths and refs:
        chosen = next((ref for ref in refs if ref.path == resolution.paths[0]), None)
        if chosen:
            memory.review_selected = chosen
        elif resolution.kind in ("file", "evidence"):
            ui.report(
                "EVIDENCE NOT RETAINED",
                summary=(
                    ("File", resolution.paths[0]),
                    (
                        "Evidence",
                        "This reference was omitted by the context limit; no source proof is retained.",
                    ),
                ),
                next_step="Request an approved bounded review of that file.",
                remember=False,
            )
            return True
    number = result_number(request)
    proof = evidence_question(request) or text.strip().rstrip(".!?") == "why"
    active_review = bool(
        refs
        and (
            (
                memory.last_report
                and dict(memory.last_report.coverage).get("operation")
                == "content-review"
            )
            or (memory.review_selected and memory.subject == "file")
            or memory.last_command is None
        )
    )
    if (
        refs
        and not active_review
        and memory.files
        and any(ref.kind == "importance" for ref in memory.files)
        and not re.search(r"\b(review|recommendation|documentation)\b", text)
    ):
        return False
    compare = bool(
        re.search(r"\b(compare|alternative|second.best|other document)\b", text)
    ) or (number is not None and active_review)
    location = bool(re.search(r"\b(where|location|stored)\b", text)) and bool(
        re.search(r"\b(those|these|that|it|files)\b", text)
    )
    verify = bool(
        re.search(r"\b(verify|validate|changed|current|reread|re-read)\b", text)
    )
    if re.search(r"\b(cloud|supabase|remote)\b", text) and not location:
        return False  # Cloud verification uses the existing read-only status workflow.
    if not proof and not compare and not active_review:
        return False
    if (
        refs
        and memory.directory
        and all(not Path(ref.path).is_relative_to(memory.directory) for ref in refs)
    ):
        return False
    if (
        refs
        and (proof or compare or location)
        and not verify
        and any(
            item.path == refs[0].path and item.state == "expired"
            for item in memory.conversation_context.evidence_references
        )
    ):
        ui.report(
            "EVIDENCE EXPIRED",
            summary=(
                ("File", refs[0].path),
                ("Status", "Cached evidence expired; no current proof is available"),
            ),
            next_step="Ask to verify the bounded evidence or approve a new content review.",
            remember=False,
        )
        return True
    if not (proof or (refs and (compare or location or verify))):
        return False
    # An explicit unrelated action is still a new request, not a cached review answer.
    if re.search(r"\b(sync|upload|delete|register|find)\b", text) and not proof:
        return False
    if not refs and memory.files:
        return False  # Existing importance/search evidence keeps its own resolver.
    if not refs:
        ui.report(
            "REVIEW EVIDENCE",
            summary=(
                (
                    "Evidence",
                    "No reviewed recommendation is available in this session.",
                ),
            ),
            notes=(
                "A saved chat summary is historical context, not source evidence or permission to read files.",
            ),
            next_step="Ask to review documentation in the current folder; I’ll confirm the read scope.",
            remember=False,
        )
        memory.pending_review = request
        return True
    if number is not None and not 1 <= number <= len(refs):
        output.line(f"Choose a reviewed candidate from 1–{len(refs)}.")
        return True
    selected = refs[number - 1] if number else memory.review_selected or refs[0]
    memory.conversation_context.last_intent = "follow-up:evidence"
    memory.conversation_context.reference_source = "review"
    memory.review_selected = selected
    memory.selected_file = selected
    memory.subject = "file"
    memory.directory = selected.review.root
    memory.pending_review = None
    if location:
        ui.report(
            "REVIEWED FILE LOCATIONS",
            columns=("File", "Storage"),
            rows=[
                (ref.path, "Local source file; this review made no uploads")
                for ref in (
                    refs[:3]
                    if re.search(r"\b(those|these|files)\b", text)
                    else (selected,)
                )
            ],
            notes=(
                "The review does not establish whether separate indexing/sync operations stored derived records in Supabase.",
            ),
            remember=False,
        )
        return True
    if verify:
        if not output.is_interactive():
            output.line(
                "Current evidence verification needs interactive read approval. Cached citations remain historical."
            )
            return True
        ui.report(
            "PLAN · VALIDATE EVIDENCE",
            summary=(
                ("File", selected.path),
                (
                    "Access",
                    f"Local read of the previously reviewed prefix only, up to {selected.review.read_limit} bytes",
                ),
                ("Network / changes", "None"),
            ),
            remember=False,
        )
        from searchify.services.conversation_context import Confirmation

        memory.conversation_context.pending_confirmation = Confirmation(
            "evidence_check", selected.review.root, kind="read_prefix"
        )
        from searchify.services.conversation_context import bind_context

        try:
            with bind_context(memory.conversation_context):
                approved = output.prompt(
                    "Reread only this prefix to validate the evidence? [y/N] "
                ).strip().casefold() in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            approved = False
        finally:
            memory.conversation_context.pending_confirmation = None
        if not approved:
            output.line(
                "Cancelled. Cached evidence was not refreshed; no contents were read."
            )
            return True
        memory.conversation_context.authorize(
            selected.review.root,
            [selected.path],
            "read_prefix",
            selected.review.read_limit,
        )
        if not memory.conversation_context.can_read(
            selected.path, selected.review.read_limit
        ):
            output.line(
                "The approved read scope expired. Please confirm the read again."
            )
            return True
        try:
            data, clipped, _ = read_source(
                Path(selected.review.root),
                Path(selected.path).relative_to(selected.review.root),
                selected.review.read_limit,
            )
            observed = collect(selected.review.root, Path(selected.path), data, clipped)
        except (OSError, ValueError, UnicodeError):
            memory.conversation_context.invalidate_evidence(
                selected.path, "unavailable"
            )
            memory.review_validation[selected.path] = (
                "Unavailable at last approved validation"
            )
            output.line(
                "I could not safely validate that file. The previous citations remain historical and unverified now."
            )
            return True
        if observed.digest != selected.review.digest:
            memory.conversation_context.invalidate_evidence(selected.path)
            memory.review_validation[selected.path] = (
                "Changed since the recorded review"
            )
            ui.report(
                "EVIDENCE CHANGED",
                summary=(
                    ("File", selected.path),
                    ("Status", "Reviewed prefix differs from the earlier version"),
                ),
                notes=(
                    "Old line references must not be treated as current proof. Request a new approved review to update the comparison.",
                ),
                remember=False,
            )
            return True
        memory.review_validation[selected.path] = (
            "Reviewed prefix matched at last approved check"
        )
        from searchify.services.conversation_context import Operation

        for entry in memory.conversation_context.evidence_references:
            if entry.path == selected.path:
                entry.state = "cached"
                entry.reviewed_at = observed.reviewed_at
                entry.truncated = observed.truncated
        memory.conversation_context.last_successful_operation = Operation(
            "verify_evidence", selected.review.root, observed.reviewed_at
        )

        output.line(
            "The previously reviewed prefix still matches. This does not verify unread portions or freeze future edits."
        )
    candidates = [selected]
    if compare and len(refs) > 1:
        candidates = [refs[0], selected if selected != refs[0] else refs[1]]
    sections = []
    for ref in candidates:
        observed = ref.review
        sections.append(
            (
                Path(ref.path).name,
                (
                    ("File", ref.path),
                    ("Goal", observed.goal),
                    ("Heading score", str(observed.score)),
                    ("Reviewed at", observed.reviewed_at),
                    (
                        "Current check",
                        memory.review_validation.get(
                            ref.path, "Not checked; historical evidence"
                        ),
                    ),
                    ("Version", observed.digest[:16] + "… (SHA-256 prefix hash)"),
                    (
                        "Read scope",
                        f"First {observed.read_limit} bytes · {'truncated' if observed.truncated else 'complete at review'}",
                    ),
                ),
            )
        )
    memory.conversation_context.focus_paths = [ref.path for ref in candidates]
    rows = [
        (
            PathText(Path(ref.path).name, ref.path),
            str(c.line),
            c.heading_match,
            c.reason,
        )
        for ref in candidates
        for c in ref.review.citations
    ]
    ui.report(
        "RECOMMENDATION EVIDENCE",
        sections=sections,
        columns=("File", "Line", "Heading match", "Supports"),
        rows=rows,
        notes=(
            "Matched terms were observed in headings at review time; full source headings and body text are not retained.",
            "Higher scores reflect coverage of fixed onboarding criteria, not proof of an objectively best file. Only inspected candidates were compared.",
            "Cached historical evidence; ask to verify it for an approved bounded reread.",
        ),
        remember=False,
    )
    memory.remember(request, "Discussed reviewed evidence for " + selected.path)
    return True


def recover_current_folder(request, memory, cwd):
    """Ground a pending evidence review in known CWD, through normal approval.

    This supplies an allowlisted action recommendation, not execution or consent.
    It never treats an old approval or saved summary as permission to read.
    """
    from searchify.cli.actions import Proposal, action_from_data

    if memory.pending_review and re.search(
        r"\b(here|where i am|current (?:folder|directory))\b", request, re.IGNORECASE
    ):
        return Proposal(
            action=action_from_data(
                "inspect_folder",
                {"directory": str(cwd), "documentation": True, "read_contents": True},
            )
        )
    return None
