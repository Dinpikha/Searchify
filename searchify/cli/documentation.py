"""Bounded documentation-name discovery; never opens source contents."""

import fnmatch
import os
from pathlib import Path

from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.cli.conversation import FileReference
from searchify.core.directory_discovery import permitted
from searchify.core.scanner import PROTECTED

DOC_DIRS = {"docs", "doc", "documentation"}
DOC_NAMES = {
    "readme",
    "documentation",
    "developer_guide",
    "developer-guide",
    "architecture",
    "getting_started",
    "getting-started",
    "master_plan",
    "master-plan",
    "index",
}
EXTENSIONS = {".md", ".rst", ".txt", ".pdf", ".html"}


def discover(root):
    """Find actual documentation candidates by bounded metadata traversal.

    Args:
        root: Validated absolute directory; callers check root availability.

    Returns:
        Sorted absolute candidate paths and a partial-coverage flag. Root names
        use a conventional allowlist; descendants are restricted to docs/doc/
        documentation subtrees. Links, hidden and protected paths are skipped.
        No file content, database or AI provider is accessed.
    """
    candidates = []
    pending = [(root, 0)]
    visited = 0
    partial = False
    while pending and visited < 2000:
        folder, depth = pending.pop()
        try:
            if not permitted(folder):
                continue
            with os.scandir(folder) as entries:
                for entry in entries:
                    visited += 1
                    if visited > 2000:
                        partial = True
                        break
                    path = Path(entry.path)
                    if not permitted(path) or any(
                        fnmatch.fnmatch(entry.name.casefold(), p) for p in PROTECTED
                    ):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if depth < 3 and (
                            depth > 0 or entry.name.casefold() in DOC_DIRS
                        ):
                            pending.append((path, depth + 1))
                        elif depth >= 3:
                            partial = True
                    elif (
                        entry.is_file(follow_symlinks=False)
                        and path.suffix.casefold() in EXTENSIONS
                        and (depth > 0 or path.stem.casefold() in DOC_NAMES)
                    ):
                        candidates.append(path)
        except OSError:
            partial = True
    partial = partial or bool(pending)
    candidates.sort(
        key=lambda p: (
            p.stem.casefold() not in {"documentation", "readme"},
            len(p.relative_to(root).parts),
            p.as_posix().casefold(),
        )
    )
    return candidates, partial


def run(args):
    """Publish actual filename candidates or delegate an explicitly requested content-review workflow."""
    root = Path(args.directory).expanduser().absolute()
    if not permitted(root) or not root.is_dir():
        output.line("This folder is unavailable or protected.")
        return 1
    if getattr(args, "directories_only", False):
        output.line(
            "Choose documentation files or folders-only inspection, rather than both."
        )
        return 2
    if getattr(args, "read_contents", False):
        from searchify.cli.content_review import run as review

        return review(args)
    candidates, partial = discover(root)
    refs = [
        FileReference(
            str(path),
            "documentation",
            ("Documentation filename; content has not been read.",),
        )
        for path in candidates[: args.limit]
    ]
    intro = (
        "These files may help explain this folder:"
        if refs
        else "I didn’t find documentation filenames in the locations checked."
    )
    paragraph = (
        intro
        + " "
        + "; ".join(ref.path for ref in refs[:5])
        + " I checked names at the root and in documentation folders up to 3 levels deep, without reading contents."
    )
    ui.report(
        "DOCUMENTATION FILES",
        summary=(("Folder", str(root)), ("Found", str(len(candidates)))),
        rows=[(str(n), ref.path) for n, ref in enumerate(refs, 1)],
        columns=("#", "File"),
        references=refs,
        details=[(ref.path, *ref.evidence) for ref in refs],
        paragraph=paragraph,
        coverage=(
            ("operation", "documentation"),
            ("folder", str(root)),
            ("partial", str(partial or len(candidates) > args.limit).lower()),
        ),
        notes=(
            "Names only; these are suggestions, not verified descriptions of their contents.",
            "Partial search."
            if partial
            else "Root and conventional documentation folders only; other subfolders were not searched.",
        ),
        next_step="Open a suggested file, or ask for an approved importance review to read bounded project documentation.",
    )
    return 0
