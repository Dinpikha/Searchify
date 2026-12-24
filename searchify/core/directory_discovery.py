"""Bounded, name-only directory discovery. No source reads, indexing or persistence."""

import os
import time
from collections import deque
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from searchify.core.scanner import PROTECTED_DIRS

SKIP = PROTECTED_DIRS | {
    "node_modules",
    "__pycache__",
    "venv",
    "build",
    "dist",
    "Library",
    "AppData",
    "Windows",
    "System",
    "Program Files",
    "Program Files (x86)",
    "proc",
    "sys",
    "dev",
    "site-packages",
    "Caches",
    "$RECYCLE.BIN",
}


def permitted(path):
    """Reject hidden/protected components and symlinks in a candidate path chain.

    This is a metadata policy predicate, not a durable authorization token.
    Consumers must recheck identity when they later open source contents.
    """
    path = Path(path).absolute()
    return not any(
        part.startswith(".") or part in SKIP
        for part in path.parts
        if part not in ("/", "\\")
    ) and not any(parent.is_symlink() for parent in (path, *path.parents))


def directory_identity(path):
    value = path.stat(follow_symlinks=False)
    return value.st_dev, value.st_ino


def unique_directories(paths):
    """Aliases share an inode; distinct case-sensitive folders remain choices."""
    seen = set()
    result = []
    for path in paths:
        try:
            if not permitted(path) or not path.is_dir() or path.is_symlink():
                continue
            identity = directory_identity(path)
            if identity not in seen:
                result.append(path)
                seen.add(identity)
        except OSError:
            continue
    return tuple(result)


def key(name):
    return "".join(char for char in name.casefold() if char.isalnum())


@dataclass(frozen=True)
class Discovery:
    """Return bounded name matches together with traversal/coverage diagnostics."""

    matches: tuple[Path, ...]
    roots: tuple[Path, ...]
    visited: int
    limited: bool
    unreadable: int
    approximate: bool = False


class DirectoryIndex:
    """Small expiring in-memory listing cache; searches remain bounded each time."""

    def __init__(self, cwd=None, home=None, roots=None):
        self.cwd = Path(cwd or Path.cwd()).resolve()
        self.home = Path(home or Path.home()).resolve()
        defaults = [self.cwd]
        if self.cwd.parent != Path(self.cwd.anchor):
            defaults.append(self.cwd.parent)
        defaults.append(self.home)
        self.roots = tuple(
            dict.fromkeys(
                Path(root).expanduser().absolute()
                for root in (roots if roots is not None else defaults)
            )
        )
        self.cache = {}

    def find_immediate(self, name, known=()):
        """Resolve direct children by path only; never enumerate target contents."""
        needle = key(name)
        candidates = [self.cwd, *self.roots, *(Path(path) for path in known)]
        if Path(name).name == name and name not in (".", ".."):
            candidates.extend(root / name for root in self.roots)
        matches = []
        for path in dict.fromkeys(candidates):
            if key(path.name) == needle and permitted(path) and path.is_dir():
                matches.append(path)
        return Discovery(unique_directories(matches), self.roots, 0, True, 0)

    def nearby(self, limit=20):
        values = []
        if not permitted(self.cwd):
            return values
        try:
            with os.scandir(self.cwd) as entries:
                for count, entry in enumerate(entries):
                    if count >= 1000 or len(values) >= limit:
                        break
                    if (
                        permitted(entry.path)
                        and not entry.is_symlink()
                        and entry.is_dir(follow_symlinks=False)
                    ):
                        values.append(str(Path(entry.path)))
        except OSError:
            pass
        return sorted(values)

    def find(self, name, known=(), depth=4, max_dirs=2000, seconds=1.0, roots=None):
        """Find matching directory names without indexing or reading source files.

        Args:
            name: Nonempty folder name, bounded to 256 characters.
            known: Registered or previously selected paths checked before traversal.
            depth: Maximum traversal depth, between one and six.
            max_dirs: Maximum visited directories, at most 10000.
            seconds: Monotonic-time budget for the traversal.
            roots: Optional roots replacing the instance's default search locations.

        Returns:
            Discovery with exact/approximate candidates, visited roots and partial
            or unreadable counts. A bounded miss is not proof a folder is absent.
            Ten-second child-list caches reduce repeated metadata work; candidates
            are checked again and deduplicated by device/inode before returning.
        """
        if not isinstance(name, str) or not key(name) or len(name) > 256:
            raise ValueError("Use a nonempty folder name of at most 256 characters.")
        if (
            type(depth) is not int
            or not 1 <= depth <= 6
            or type(max_dirs) is not int
            or not 1 <= max_dirs <= 10000
        ):
            raise ValueError("Use depth 1–6 and a directory limit of 1–10000.")
        needle = key(Path(name).name)
        matches = set()
        similar = set()

        def consider(path):
            label = key(path.name)
            if needle in label:
                matches.add(path)
            elif (
                len(needle) >= 4
                and SequenceMatcher(None, needle, label).ratio() >= 0.86
            ):
                similar.add(path)

        selected_roots = tuple(
            dict.fromkeys(
                Path(root).expanduser().absolute()
                for root in (roots if roots is not None else self.roots)
            )
        )
        deadline = time.monotonic() + seconds
        unreadable = 0
        # Current location/ancestors and registered roots are checked before traversal.
        candidates = [
            self.cwd,
            *list(self.cwd.parents)[:4],
            *(Path(path) for path in known),
        ]
        for path in candidates:
            if roots is not None and not any(
                path == root or root in path.parents for root in selected_roots
            ):
                continue
            try:
                if permitted(path) and not path.is_symlink() and path.is_dir():
                    consider(path)
            except OSError:
                continue
        queue = deque((root, 0) for root in selected_roots)
        seen = set()
        entries_seen = 0
        limited = False
        while queue:
            if len(seen) >= max_dirs or time.monotonic() >= deadline:
                limited = True
                break
            path, level = queue.popleft()
            if path in seen or not permitted(path) or path == Path(path.anchor):
                continue
            try:
                if path.is_symlink() or not path.is_dir():
                    continue
                seen.add(path)
                consider(path)
                if level >= depth:
                    # A depth limit is a coverage boundary, not proof of an exhaustive search.
                    limited = True
                    continue
                cached = self.cache.get(path)
                if cached and time.monotonic() - cached[0] < 10:
                    children = cached[1]
                else:
                    children = []
                    with os.scandir(path) as entries:
                        for entry in entries:
                            entries_seen += 1
                            if entries_seen > 20000 or time.monotonic() >= deadline:
                                limited = True
                                break
                            try:
                                if (
                                    permitted(entry.path)
                                    and not entry.is_symlink()
                                    and entry.is_dir(follow_symlinks=False)
                                ):
                                    children.append(Path(entry.path))
                            except OSError:
                                unreadable += 1
                    if not limited:
                        if len(self.cache) >= 2000:
                            self.cache.pop(next(iter(self.cache)))
                        self.cache[path] = (time.monotonic(), tuple(children))
                for child in sorted(children):
                    consider(child)
                    queue.append((child, level + 1))
                if entries_seen > 20000:
                    limited = True
                    break
            except OSError:
                unreadable += 1
        existing = []
        approximate = not matches and bool(similar)
        for path in sorted(matches or similar):
            try:
                if path.is_dir() and not path.is_symlink():
                    existing.append(path)
            except OSError:
                pass
        exact = [path for path in existing if key(path.name) == needle]
        return Discovery(
            unique_directories(exact or existing),
            selected_roots,
            len(seen),
            limited,
            unreadable,
            approximate,
        )
