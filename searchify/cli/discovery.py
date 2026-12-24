"""Read-only folder discovery and metadata overview. Never opens source files."""

import fnmatch
import os
from pathlib import Path

from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.cli.conversation import FileReference
from searchify.core.directory_discovery import DirectoryIndex, permitted
from searchify.core.scanner import PROTECTED

STARTING_FILES = {
    "readme.md",
    "readme.rst",
    "readme.txt",
    "readme",
    "pyproject.toml",
    "package.json",
    "cargo.toml",
    "go.mod",
    "main.py",
    "__main__.py",
}


def folder_paragraph(path, rows, directories_only, limited, unreadable):
    folders = sum(directory for _, directory, _ in rows)
    files = len(rows) - folders
    label = path.name or str(path)
    if not rows:
        text = f"I found no visible eligible {'folders' if directories_only else 'entries'} directly inside {label}."
    else:
        observed = f"{folders} folder{'s' if folders != 1 else ''}"
        if not directories_only:
            observed += f" and {files} file{'s' if files != 1 else ''}"
        examples = ", ".join(
            ui.short(name, 48) + ("/" if directory else "")
            for name, directory, _ in rows[:4]
        )
        text = (
            f"At the top level of {label}, I observed {observed}, including {examples}."
        )
    text += (
        " This is a names-only folder view; files were excluded."
        if directories_only
        else " This overview uses names and file sizes, not file contents."
    )
    text += (
        " No subfolders were opened; hidden/protected entries and links were skipped."
    )
    if limited or unreadable:
        text += " Coverage is partial because the scan limit was reached or some entries could not be checked."
    return text


def inspect_folder(args):
    if getattr(args, "read_contents", False):
        from searchify.cli.content_review import run

        return run(args)
    if getattr(args, "documentation", False):
        from searchify.cli.documentation import run

        return run(args)
    path = Path(args.directory).expanduser().absolute()
    if not permitted(path) or not path.is_dir():
        output.line(
            "This folder is unavailable or protected. Try searchify locate NAME."
        )
        return 1
    directories_only = getattr(args, "directories_only", False)
    rows = []
    limited = False
    unreadable = 0
    with ui.activity("Checking folder entries"), os.scandir(path) as entries:
        for count, entry in enumerate(entries):
            if count >= 2000:
                limited = True
                break
            if entry.name.startswith(".") or any(
                fnmatch.fnmatch(entry.name.casefold(), pattern) for pattern in PROTECTED
            ):
                continue
            if not permitted(entry.path) or entry.is_symlink():
                continue
            try:
                directory = entry.is_dir(follow_symlinks=False)
                if directories_only and not directory:
                    continue
                size = None if directory else entry.stat(follow_symlinks=False).st_size
                rows.append((entry.name, directory, size))
            except OSError:
                unreadable += 1
                continue
    rows.sort(
        key=lambda row: (
            row[0].casefold() not in STARTING_FILES,
            not row[1],
            row[0].casefold(),
        )
    )
    if output.is_interactive():
        shown = rows[: args.limit]
        ui.report(
            "FOLDERS" if directories_only else "FOLDER OVERVIEW",
            summary=(
                ("Folder", str(path)),
                ("Shown", f"{len(shown)} of {len(rows)} eligible entries observed"),
                ("Folders shown", str(sum(directory for _, directory, _ in shown))),
                ("Files shown", str(sum(not directory for _, directory, _ in shown))),
            ),
            columns=("Name", "Kind / size", "Hint"),
            rows=[
                (
                    name + ("/" if directory else ""),
                    "Folder" if directory else f"{size} bytes",
                    "conventional starting point"
                    if not directory and name.casefold() in STARTING_FILES
                    else "",
                )
                for name, directory, size in shown
            ],
            details=[
                (name, "Folder" if directory else f"{size} bytes")
                for name, directory, size in shown
            ],
            references=[
                FileReference(
                    str(path / name),
                    "folder" if directory else "metadata",
                    (
                        "Directory"
                        if directory
                        else f"Observed file size: {size} bytes",
                    ),
                )
                for name, directory, size in shown
            ],
            notes=(
                (
                    "No visible eligible entries found."
                    if not rows
                    else "Folder names only · nothing inside these folders was opened."
                    if directories_only
                    else "Metadata only · no file contents were read."
                ),
                "Partial listing; increase --limit (scan cap 2000)."
                if len(rows) > args.limit or limited
                else "Immediate entries only · protected paths and links skipped.",
            ),
            coverage=(
                ("operation", "inspect_folder"),
                ("folder", str(path)),
                ("depth", "immediate"),
                ("content_access", "names and sizes only; no contents read"),
                (
                    "selection",
                    "folders only" if directories_only else "files and folders",
                ),
                ("observed_entries", str(len(rows))),
                ("shown_entries", str(len(shown))),
                ("partial", "yes" if limited or unreadable else "no"),
            ),
            paragraph=folder_paragraph(
                path, rows, directories_only, limited, unreadable
            ),
            next_step="Ask about another folder when you’re ready."
            if directories_only
            else "searchify importance PATH for an approved source review",
        )
        return 0
    output.heading("FOLDER OVERVIEW")
    output.line(str(path))
    for name, directory, size in rows[: args.limit]:
        hint = (
            " · conventional starting point"
            if name.casefold() in STARTING_FILES
            else ""
        )
        output.line(
            f"  {name}{'/' if directory else ''} · {'folder' if directory else str(size) + ' bytes'}{hint}"
        )
    if not rows:
        output.line("No visible eligible entries found.")
    if len(rows) > args.limit or limited:
        output.line(
            "Partial listing: increase --limit to show more entries (scan cap: 2000)."
        )
    output.line(
        "Immediate entries only; hidden/protected locations and symbolic links are skipped."
    )
    output.line(
        "Folder names only; nothing inside these folders was opened."
        if directories_only
        else "Names and sizes cannot establish which file is most important. No file contents were read."
    )
    return 0


def locate_folder(args):
    index = DirectoryIndex()
    roots = [Path(args.root).expanduser().absolute()] if args.root else None
    with ui.activity("Finding matching folders"):
        result = index.find(args.name, roots=roots, depth=args.depth)
    if output.is_interactive():
        if result.approximate:
            output.line("Similar folder names only; verify the path before using it.")
        ui.report(
            "FOLDER MATCHES",
            summary=(
                ("Name", args.name),
                (
                    "Coverage",
                    f"{result.visited} directories checked · {result.unreadable} unreadable",
                ),
            ),
            columns=("#", "Folder"),
            rows=[
                (str(n), ui.compact_path(str(path), 64))
                for n, path in enumerate(result.matches[:20], 1)
            ],
            details=[(str(path),) for path in result.matches[:20]],
            references=[
                FileReference(str(path), "folder") for path in result.matches[:20]
            ],
            notes=(
                (
                    "No matching folder found."
                    if not result.matches
                    else f"{min(20, len(result.matches))} of {len(result.matches)} matches shown."
                ),
                "Bounded search; not a whole-computer inventory. No files opened or registered.",
            ),
            extra_details=(
                "Search roots: " + ", ".join(str(root) for root in result.roots),
                f"Depth {args.depth} · 2000 directories · 20000 entries · one-second traversal budget",
            ),
            next_step="searchify locate NAME --root PATH to search another location",
        )
        return 0
    if result.approximate:
        output.line("Similar folder names only; verify the path before using it.")
    output.heading("FOLDER MATCHES")
    for path in result.matches:
        output.line(str(path))
    if not result.matches:
        output.line("No matching folder found in this bounded search.")
    output.line("Search roots: " + ", ".join(str(root) for root in result.roots))
    output.line(
        f"Visited {result.visited} directories; unreadable locations: {result.unreadable}."
    )
    output.line(
        "Coverage is bounded by depth, 2000 directories, 20000 entries and a one-second traversal budget; this is not a whole-computer inventory."
    )
    output.line(
        "Try --root PATH or --depth 6 to search another location. No files were opened or registered."
    )
    return 0
