"""Permission-gated, read-only importance review."""

from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.cli.conversation import FileReference
from searchify.core.importance import (
    FILE_BYTES,
    MAX_FILES,
    TOTAL_BYTES,
    analyze,
    inventory,
)

CRITERIA = (
    "Criteria: declared command entry +20; Python entry guard +12; local importers +2 each (max 12); "
    "local dependencies +1 each (max 3); documentation references +1 each (max 3); README +6; script manifest +5 per declaration."
)


def scope(selected):
    return (
        f"Read up to {len(selected.paths)} selected Python/documentation/pyproject files under {selected.root}; "
        f"max {FILE_BYTES // 1024} KiB per file and {TOTAL_BYTES // 1024} KiB total. "
        "Hidden/protected files, tests, dependencies, links and non-text files are excluded. "
        "Analysis is static and local: no source execution, AI transmission or saved report."
    )


def run(args):
    selected = inventory(args.directory)
    if not args.yes:
        output.line(scope(selected))
        output.line(
            "Criteria: entry points · imports · documentation. Weights are available in result details."
            if output.is_interactive()
            else CRITERIA
        )
        if not output.is_interactive():
            output.line(
                "Content reading needs approval. Run in a terminal, or use --yes to authorize this bounded review."
            )
            return 2
        try:
            approved = output.prompt(
                "Read these eligible files and rank them? [y/N] "
            ).strip().lower() in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            approved = False
        if not approved:
            output.line("Cancelled. No file contents were read.")
            return 0
    with ui.activity("Reviewing approved project files") as activity:
        result = analyze(
            selected, progress=lambda current, total: activity.update(current, total)
        )
    if output.is_interactive():
        rows = []
        details = []
        for number, item in enumerate(result.ranked[: args.limit], 1):
            reasons = sorted(
                item.reasons,
                key=lambda reason: (
                    0
                    if reason.startswith("Declared ")
                    else 1
                    if reason.startswith("Imported ")
                    else 3
                    if reason.startswith("Defines ")
                    else 2
                ),
            )
            primary = (
                "Project README · orientation"
                if reasons[0].startswith("Project README")
                else reasons[0]
            )
            rows.append(
                (
                    str(number),
                    ui.compact_path(item.path),
                    ui.short(primary, 85) + f" · score {item.score}",
                )
            )
            details.append((f"{number}. {item.path} · score {item.score}", *reasons))
        partial = result.limited or result.truncated or result.skipped
        ui.report(
            "FILES TO UNDERSTAND FIRST",
            summary=(
                ("Review", "Partial" if partial else "Complete within selected scope"),
                (
                    "Coverage",
                    f"{result.read} files · {result.bytes_read} bytes · {result.skipped} skipped · {result.truncated} truncated",
                ),
            ),
            columns=("#", "File", "Why it matters"),
            rows=rows,
            details=details,
            references=[
                FileReference(
                    str(selected.root / item.path), "importance", item.reasons
                )
                for item in result.ranked[: args.limit]
            ],
            notes=(("No supported importance signals found.",) if not rows else ())
            + (
                "Local static Python analysis · no files changed",
                "Partial review; ranking may change with more coverage."
                if partial
                else "Dynamic imports and other languages are outside this review.",
                "Signals: entry points · imports · documentation",
            ),
            extra_details=(
                CRITERIA,
                f"Review caps: {MAX_FILES} files · {FILE_BYTES // 1024} KiB/file · {TOTAL_BYTES // 1024} KiB total",
            ),
            next_step="/details 1 for evidence · --details in the CLI",
        )
        if getattr(args, "details", False):
            ui.show_details()
        return 0
    output.heading("FILES TO UNDERSTAND FIRST")
    output.line(CRITERIA)
    for number, item in enumerate(result.ranked[: args.limit], 1):
        output.line(f"{number}. {item.path} · score {item.score}")
        # Signal-bearing reasons precede optional symbol inventory.
        ordered = sorted(item.reasons, key=lambda reason: reason.startswith("Defines "))
        for reason in ordered[:4]:
            output.line("   " + reason)
    if not result.ranked:
        output.line(
            "No supported importance signals found in the readable files. No ranking can be established."
        )
    output.line(
        f"Coverage: {result.read} files read, {result.bytes_read} bytes; {result.skipped} skipped/unreadable/unparseable; {result.truncated} truncated."
    )
    if result.limited or result.truncated or result.skipped:
        output.line("Partial review: limits or skipped content may change the ranking.")
    output.line(
        "This ranks architectural starting points, not business importance. Dependencies cover static Python imports only; dynamic imports and other languages are not resolved."
    )
    output.line(
        f"No files were changed or report saved. Review caps: {MAX_FILES} files, depth 6, 4000 directory entries."
    )
    return 0
