"""Concise chat answers grounded exclusively in trusted search reports."""

from pathlib import Path

from searchify.cli import output
from searchify.cli.presentation import short


def indented(value, width=4):
    """Keep wrapped paths/evidence aligned; all untrusted strings stay literal."""
    console = output._console()
    if console is None:
        output.line(" " * width + value)
        return
    from rich.padding import Padding
    from rich.text import Text

    console.print(
        Padding(Text(output.literal(value), overflow="fold"), (0, 0, 0, width))
    )


def show_documentation(item):
    """Compatibility entry point for the shared structured documentation report."""
    from searchify.cli.presentation import show_cached

    show_cached(item, "auto")


def show(item):
    """Compatibility entry point; search results use the shared report renderer."""
    from searchify.cli.presentation import show_cached

    show_cached(item, "auto")


def structured(item):
    """Adapt cached search metadata to shared report components without new reads."""
    from dataclasses import replace

    from searchify.cli.presentation import compact_path as ui_path
    from searchify.ui.reporting import PathText

    coverage = dict(item.coverage)
    mode = coverage.get("search_mode", "filenames")
    refs = item.references
    if item.title == "DOCUMENTATION FILES":
        notes = (
            *item.notes,
            "These files may help explain this folder; I haven’t read their contents."
            if refs
            else "I didn’t find documentation filenames in the checked locations.",
        )
        return replace(item, paragraph=None, notes=notes, display_limit=5)
    scope = (
        (" inside " + coverage["folder"])
        if coverage.get("folder")
        else (" across " + coverage["registered_roots"] + " registered folders")
        if coverage.get("registered_roots")
        else " within registered folders"
    )
    source = (
        "saved descriptions" if mode == "descriptions" else "indexed filenames"
    ) + scope
    if coverage.get("hybrid") == "true":
        source += " + exact indexed filenames"
    columns = (
        ("#", "Filename", "Location", "Saved description")
        if mode == "descriptions"
        else ("#", "Filename", "Location")
    )
    rows = tuple(
        (
            str(n),
            PathText(Path(ref.path).name, ref.path),
            PathText(ui_path(ref.path), ref.path),
            *(
                (
                    (
                        "Filename evidence only; no saved description inspected"
                        if ref.kind == "metadata"
                        else short(ref.evidence[0], 220)
                    )
                    if ref.evidence
                    else "No saved description available",
                )
                if mode == "descriptions"
                else ()
            ),
        )
        for n, ref in enumerate(refs, 1)
    )
    notes = [
        "These are possible matches, rather than a confirmed identification."
        if refs or item.rows
        else "This doesn’t mean the file isn’t on your computer.",
        "Original file contents were not read; the index may be incomplete or out of date.",
    ]
    if mode != "descriptions":
        notes.append("This matched names, not the contents of your notes.")
    notes.append(
        "Folders you haven’t added aren’t covered. Type /scan to choose a separately approved content review."
    )
    if coverage.get("bounded_candidates") == "true":
        notes.append(
            "Folder filtering applies to a limited set of ranked candidates; other matches may not have been returned."
        )
    return replace(
        item,
        summary=(
            *(row for row in item.summary if row[0] != "Source"),
            ("Source", source),
        ),
        columns=columns if refs else item.columns or columns,
        rows=rows if refs else item.rows,
        notes=tuple(
            dict.fromkeys(
                (
                    *notes,
                    *(
                        note
                        for note in item.notes
                        if note != "Original file contents were not read."
                    ),
                )
            )
        ),
        paragraph=None,
        details=item.details or tuple((ref.path, *ref.evidence) for ref in refs),
        display_limit=5,
    )
