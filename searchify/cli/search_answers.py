"""Concise chat answers grounded exclusively in trusted search reports."""

from pathlib import Path

from searchify.cli import output
from searchify.cli.presentation import short


def show(item):
    coverage = dict(item.coverage)
    mode = coverage.get("search_mode", "filenames")
    scope = coverage.get("registered_roots")
    if mode == "setup":
        output.line(
            "I don’t have a file index to search yet. Add a folder with ‘searchify dirs add PATH’, then run ‘searchify index’. I haven’t looked through your files."
        )
        return
    if item.references:
        output.line(
            "These are possible matches, rather than a confirmed identification:"
        )
        for number, ref in enumerate(item.references[:5], 1):
            output.line(f"{number}. {Path(ref.path).name} — {ref.path}")
            if mode == "descriptions" and ref.evidence:
                output.line("   Saved description: " + short(ref.evidence[0], 220))
        if len(item.references) > 5:
            output.line(
                f"Showing 5 of {len(item.references)} returned matches. /details shows the rest."
            )
        output.line(
            "You can ask ‘tell me about the first file’ or ‘where is the second one?’"
        )
    else:
        output.line(
            "I didn’t find an available match in this search. That doesn’t mean the file isn’t on your computer."
        )
    kind = "saved descriptions" if mode == "descriptions" else "indexed filenames"
    scope_note = (
        f" across {scope} registered folders"
        if scope is not None
        else " within registered folders"
    )
    output.line(
        f"I searched {kind}{scope_note}; I didn’t open original file contents. The index may be incomplete or out of date."
    )
    if mode != "descriptions":
        output.line(
            "This matched names, not the contents of your notes. You can ask to search saved descriptions by meaning if sync is configured."
        )
    output.line(
        "Folders you haven’t added aren’t covered. If you think the file is elsewhere, ask me to list the folders directly inside a location first; I’ll ask before looking."
    )
