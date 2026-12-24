"""Explicit scope selection and safe local text review; no AI or persistence."""

import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.cli.conversation import FileReference
from searchify.core.importance import (
    FILE_BYTES,
    MAX_FILES,
    TOTAL_BYTES,
    inventory,
    read_source,
)
from searchify.core.review_evidence import collect

_goal = ContextVar("searchify_review_goal", default="developer onboarding")


@contextmanager
def review_goal(request):
    """Carry the current user's reading goal into the existing approved review."""
    text = request.casefold()
    goal = "developer onboarding"
    for pattern, value in (
        (r"beginner|new to|student|introduction", "beginner introduction"),
        (r"troubleshoot|debug|recovery", "troubleshooting"),
        (r"cloud|supabase|synchronization", "cloud synchronization"),
        (r"cli|command.line", "CLI usage"),
        (r"architect", "architecture"),
    ):
        if re.search(pattern, text):
            goal = value
            break
    token = _goal.set(goal)
    try:
        yield
    finally:
        _goal.reset(token)


TEXT_TYPES = {".md", ".rst", ".txt", ".py", ".toml"}


def choose(root, paths):
    """Return selected paths from an already enumerated candidate collection.

    Args:
        root: Approved review root used only for relative display names.
        paths: Eligible candidate paths produced by bounded metadata inventory.

    Returns:
        Chosen candidates, or an empty tuple for cancellation/invalid input.
        Folder selection matches candidate parent folders exactly; it does not
        authorize arbitrary new paths or recursively expand into other folders.
        Selecting scope is not the later content-read confirmation.
    """
    output.line(
        "The earlier view used names or saved descriptions, not a fresh content review."
    )
    output.line(
        "What would you like me to read?\n  1. All eligible candidates in this bounded review\n  2. Candidates in particular folders\n  3. Particular candidate files\n  4. Don’t read contents"
    )
    try:
        choice = output.prompt("Choose 1–4 [4]: ").strip()
        if choice in ("", "4"):
            return ()
        if choice == "1":
            return paths
        if choice not in ("2", "3"):
            output.line(
                "That wasn’t a listed choice. Nothing was read; try again when ready."
            )
            return ()
        options = (
            sorted({p.parent for p in paths}, key=str) if choice == "2" else list(paths)
        )
        for n, path in enumerate(options, 1):
            output.line(f"  {n}. {path.relative_to(root) or '.'}")
        selected = output.prompt(
            "Choose numbers separated by commas, or Enter to cancel: "
        ).strip()
        if not selected:
            return ()
        numbers = [int(n.strip()) for n in selected.split(",")]
        if any(n < 1 or n > len(options) for n in numbers):
            raise ValueError
        picked = {options[n - 1] for n in numbers}
        return tuple(p for p in paths if (p.parent if choice == "2" else p) in picked)
    except (EOFError, KeyboardInterrupt, ValueError):
        output.line("Selection cancelled. No contents were read.")
        return ()


def signals(path, text, documentation):
    """Compatibility wrapper around the shared citation/scoring implementation."""
    evidence = collect(path.parent, path, text.encode("utf-8"), False, documentation)
    return evidence.score, tuple(c.reason for c in evidence.citations)


def run(args):
    """Select candidates, obtain read consent and suggest a bounded starting document.

    Args:
        args: Parsed inspect options: directory, documentation, directories_only
            and result limit. documentation restricts inventory, not read budgets.

    Returns:
        CLI code: 0 for a completed review or cancellation, 1 for no readable
        selected files/unavailable root, and 2 for invalid/noninteractive use.

    Metadata enumeration precedes scope selection. No source bytes are read
    until the selected paths and limits receive separate confirmation. Reads
    stay local and fixed labels, not raw bodies, become session evidence.
    """
    root = Path(os.path.abspath(Path(args.directory).expanduser()))
    if getattr(args, "directories_only", False):
        output.line("Folders-only inspection cannot read contents. Nothing was read.")
        return 2
    documentation = getattr(args, "documentation", False)
    if documentation:
        from searchify.cli.documentation import discover
        from searchify.core.directory_discovery import permitted

        if not permitted(root) or not root.is_dir():
            output.line("This folder is unavailable or protected.")
            return 1
        found, partial = discover(root)
    else:
        found_inventory = inventory(root, extensions=TEXT_TYPES)
        found = [root / path for path in found_inventory.paths]
        partial = found_inventory.limited or bool(found_inventory.unreadable)
    paths = tuple(p for p in found if p.suffix.casefold() in TEXT_TYPES)[:MAX_FILES]
    unsupported = len(found) - len(paths)
    if not output.is_interactive():
        output.line(
            "Content review needs interactive scope selection and approval. Nothing was read."
        )
        return 2
    output.line(
        "Supported text: Markdown, reStructuredText, TXT, Python and TOML; bounded candidates only, not every file on the computer."
    )
    output.line(
        f"Found {len(paths)} eligible text candidates under {root}. Protected files and links are excluded."
    )
    if unsupported:
        output.line(
            f"{unsupported} candidates are outside the text-reader types or file limit; they won’t be read (including PDFs)."
        )
    if not paths:
        output.line("No supported candidates to read. Nothing was read.")
        return 0
    selected = choose(root, paths)
    if not selected:
        output.line("No contents were read.")
        return 0
    output.line(
        f"Read {len(selected)} selected files locally, up to {FILE_BYTES // 1024} KiB each and {TOTAL_BYTES // 1024} KiB total. No AI transmission, uploads, changes or saved report."
    )
    for path in selected:
        output.line("  " + str(path.relative_to(root)))
    from searchify.services.conversation_context import Confirmation, current_context

    context = current_context()
    if context:
        context.pending_confirmation = Confirmation(
            "content_review", str(root), kind="read_prefix"
        )
    try:
        approved = output.prompt(
            "Read only these files now? [y/N] "
        ).strip().lower() in (
            "y",
            "yes",
        )
    except (EOFError, KeyboardInterrupt):
        approved = False
    finally:
        if context:
            context.pending_confirmation = None
    if not approved:
        output.line("Cancelled. No contents were read.")
        return 0
    if context:
        context.authorize(
            str(root), [str(path) for path in selected], "read_prefix", FILE_BYTES
        )
    ranked = []
    evidence = {}
    used = skipped = truncated = 0
    with ui.activity("Reading the selected files locally"):
        for path in selected:
            if used >= TOTAL_BYTES:
                break
            try:
                if context and not context.can_read(
                    str(path), min(FILE_BYTES, TOTAL_BYTES - used)
                ):
                    raise OSError("Read approval expired.")
                data, clipped, size = read_source(
                    root, path.relative_to(root), min(FILE_BYTES, TOTAL_BYTES - used)
                )
                used += size
                text = data.decode("utf-8")
                if "\x00" in text:
                    raise ValueError
                truncated += bool(clipped)
                observed = collect(
                    root, path, data, clipped, documentation, _goal.get()
                )
                score = observed.score
                reasons = tuple(c.reason for c in observed.citations)
                if documentation and path.name.casefold().startswith("readme"):
                    reasons += ("is a conventional project starting point",)
                evidence[str(path)] = observed
                ranked.append((score, path, reasons))
            except (OSError, UnicodeError, ValueError):
                skipped += 1
    ranked.sort(key=lambda row: (-row[0], str(row[1]).casefold()))
    refs = [
        FileReference(
            str(path),
            "content-review",
            reasons
            or ("Read locally; no strong documentation-orientation signals found.",),
            evidence[str(path)],
        )
        for _, path, reasons in ranked
    ]
    best = (
        refs[0]
        if refs
        and ranked[0][0]
        > (2 if Path(refs[0].path).name.casefold().startswith("readme") else 0)
        else None
    )
    answer = (
        "I read the selected text, but couldn’t identify a clear documentation starting point from its headings. I won’t guess which is most important."
        if refs
        else "I couldn’t safely read any selected files. No recommendation is available."
    )
    sections = []
    if best:
        sections.append(
            (
                "Why",
                tuple(
                    (f"Reason {n}", reason) for n, reason in enumerate(best.evidence, 1)
                ),
            )
        )
        sections.append(
            (
                "Evidence",
                tuple(
                    (
                        f"Line {c.line}",
                        f"{best.path}:{c.line} · heading match: {c.heading_match}",
                    )
                    for c in best.review.citations
                ),
            )
        )
    ui.report(
        "CONTENT REVIEW",
        summary=(
            ("Recommended file", best.path if best else "No clear recommendation"),
            ("Goal", _goal.get()),
            ("Review coverage", f"Read {len(refs)} of {len(selected)} selected files"),
            ("Skipped / truncated", f"{skipped} skipped · {truncated} truncated"),
        ),
        sections=tuple(sections),
        columns=("Alternative", "Why / tradeoff"),
        rows=[
            (ref.path, "; ".join(ref.evidence) + f" · heading score {ref.review.score}")
            for ref in refs[1:3]
        ],
        table_title="Alternatives",
        references=refs[: args.limit],
        details=[
            (
                ref.path,
                f"Score: {ref.review.score}",
                *(
                    f"Line {c.line}: heading match {c.heading_match}"
                    for c in ref.review.citations
                ),
            )
            for ref in refs
        ],
        notes=(
            "Recommendation applies only to the inspected candidates, using fixed heading criteria; scores are not confidence percentages.",
            "No source contents retained in session evidence; only matched criterion terms, line references, prefix hashes and read scope.",
            "I suggest starting with the recommended file; ask why, show proof, or compare the second option."
            if best
            else answer,
        ),
        coverage=(
            ("operation", "content-review"),
            ("folder", str(root)),
            (
                "partial",
                str(
                    bool(
                        partial
                        or unsupported
                        or skipped
                        or truncated
                        or len(refs) < len(selected)
                    )
                ).lower(),
            ),
        ),
    )
    return 0 if refs else 1
