"""Bounded static project review. Never imports/executes analyzed code or uses AI."""

import ast
import fnmatch
import os
import re
import stat
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from searchify.core.directory_discovery import permitted
from searchify.core.scanner import PROTECTED

MAX_FILES = 80
FILE_BYTES = 32768
TOTAL_BYTES = 524288
MAX_ENTRIES = 4000
EXCLUDED = {"tests", "test", "fixtures", "vendor", "target"}


@dataclass(frozen=True)
class Inventory:
    root: Path
    paths: tuple[Path, ...]
    limited: bool
    unreadable: int


@dataclass(frozen=True)
class RankedFile:
    path: str
    score: int
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class Analysis:
    ranked: tuple[RankedFile, ...]
    read: int
    skipped: int
    truncated: int
    bytes_read: int
    limited: bool


def inventory(directory, extensions=None):
    """Collect bounded source-review candidates using filesystem metadata only.

    Args:
        directory: Permitted root to inspect without following links.
        extensions: Optional suffix allowlist for the interactive text reader.
            None preserves the importance workflow's Python/Markdown/RST scope;
            named README/pyproject candidates are also accepted.

    Returns:
        Inventory with relative candidate paths and partial/unreadable flags.
        Traversal is capped by depth, entry count and MAX_FILES; no source
        content is read. Prioritization is a filename heuristic, not ranking.
    """
    root = Path(directory).expanduser().absolute()
    if not permitted(root) or not root.is_dir():
        raise ValueError("Folder is unavailable or protected.")
    paths = []
    queue = deque([(root, 0)])
    count = 0
    unreadable = 0
    limited = False
    while queue and count < MAX_ENTRIES:
        folder, depth = queue.popleft()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    count += 1
                    if count > MAX_ENTRIES:
                        limited = True
                        break
                    path = Path(entry.path)
                    if not permitted(path) or any(
                        fnmatch.fnmatch(entry.name.casefold(), pattern)
                        for pattern in PROTECTED
                    ):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name.casefold() in EXCLUDED:
                                continue
                            if depth < 6:
                                queue.append((path, depth + 1))
                            else:
                                limited = True
                        elif entry.is_file(follow_symlinks=False) and (
                            path.suffix.casefold()
                            in (
                                extensions
                                if extensions is not None
                                else (".py", ".md", ".rst")
                            )
                            or entry.name.casefold() in ("pyproject.toml", "readme.txt")
                        ):
                            paths.append(path.relative_to(root))
                    except OSError:
                        unreadable += 1
        except OSError:
            unreadable += 1
    limited = limited or bool(queue) or len(paths) > MAX_FILES

    def priority(path):
        name = path.name.casefold()
        priority = (
            0
            if name == "pyproject.toml"
            else 1
            if name.startswith("readme")
            else 2
            if name in ("__main__.py", "main.py", "app.py", "cli.py")
            else 3
            if path.suffix == ".py"
            else 4
        )
        return priority, len(path.parts), str(path)

    return Inventory(
        root, tuple(sorted(paths, key=priority)[:MAX_FILES]), limited, unreadable
    )


def read_source(root, relative, maximum):
    """Read bounded bytes while rejecting symlink and hardlink redirection.

    Args:
        root: Absolute approved directory path.
        relative: Candidate path under root, with no parent traversal.
        maximum: Maximum bytes to read, supplied from per-file/total budgets.

    Returns:
        A (bytes, truncated, bytes_read) tuple. No decoded text is retained here.

    Raises:
        OSError: Safe platform flags are unavailable, a path cannot be opened
            without following links, or the target is not a singly linked file.

    Every component is opened with directory-relative descriptors and O_NOFOLLOW
    after approval. This prevents path substitution via links, but does not freeze
    a regular file against another process editing its contents in place.
    """
    if (
        not permitted(root / relative)
        or relative.is_absolute()
        or ".." in relative.parts
    ):
        raise OSError("Protected path.")
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise OSError("Safe file reading is unavailable on this platform.")
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root.anchor, directory_flags)
    try:
        for part in (*root.parts[1:], *relative.parts[:-1]):
            child = os.open(part, directory_flags, dir_fd=fd)
            os.close(fd)
            fd = child
        source = os.open(
            relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd
        )
        try:
            metadata = os.fstat(source)
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                raise OSError("Not a singly linked regular source file.")
            chunks = []
            remaining = maximum
            while remaining:
                chunk = os.read(source, remaining)
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            data = b"".join(chunks)
            return data, metadata.st_size > len(data), len(data)
        finally:
            os.close(source)
    finally:
        os.close(fd)


def module_name(path):
    parts = list(path.with_suffix("").parts)
    if parts and parts[0] == "src":
        parts.pop(0)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def analyze(selected, progress=None):
    """Rank an approved inventory using bounded local Python/documentation signals.

    Args:
        selected: Inventory whose relative paths are passed through read_source.
        progress: Optional callback(current, total) after candidate processing.

    Returns:
        Analysis containing ranked reasons, bytes read and partial/skipped counts.
        Sources are parsed as text/AST, never imported or executed. Static import
        and entry-point signals do not establish runtime or business importance.
    """
    texts = {}
    used = 0
    skipped = selected.unreadable
    truncated = 0
    for number, path in enumerate(selected.paths, 1):
        if used >= TOTAL_BYTES:
            break
        try:
            data, partial, size = read_source(
                selected.root, path, min(FILE_BYTES, TOTAL_BYTES - used)
            )
            used += size
            truncated += int(partial)
            if b"\0" in data:
                raise ValueError("Binary file.")
            texts[path] = data.decode("utf-8")
        except (OSError, ValueError, UnicodeError):
            skipped += 1
        if progress is not None:
            progress(number, len(selected.paths))
    modules = {module_name(path): path for path in texts if path.suffix == ".py"}
    reasons = {path: [] for path in texts}
    scores = {path: 0 for path in texts}
    incoming = {path: set() for path in texts}
    outgoing = {path: set() for path in texts}
    for path, text in texts.items():
        if path.suffix != ".py":
            continue
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            skipped += 1
            continue
        package = module_name(path).split(".")
        if path.name != "__init__.py":
            package = package[:-1]
        symbols = [
            node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ]
        if symbols:
            reasons[path].append(
                "Defines "
                + ", ".join(
                    f"{node.name} ({path}:{node.lineno})" for node in symbols[:3]
                )
            )
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level > len(package):
                    continue
                prefix = (
                    ".".join(package[: len(package) - node.level + 1])
                    if node.level
                    else ""
                )
                base = ".".join(part for part in (prefix, node.module) if part)
                targets = [base, *(base + "." + alias.name for alias in node.names)]
            elif isinstance(node, ast.If) and isinstance(node.test, ast.Compare):
                test = node.test
                if (
                    isinstance(test.left, ast.Name)
                    and test.left.id == "__name__"
                    and len(test.ops) == 1
                    and isinstance(test.ops[0], ast.Eq)
                    and len(test.comparators) == 1
                    and isinstance(test.comparators[0], ast.Constant)
                    and test.comparators[0].value == "__main__"
                ):
                    scores[path] += 12
                    reasons[path].append(
                        f"Executable Python entry guard ({path}:{node.lineno})"
                    )
            for target in targets:
                dependency = modules.get(target)
                if (
                    dependency
                    and dependency != path
                    and dependency not in outgoing[path]
                ):
                    outgoing[path].add(dependency)
                    incoming[dependency].add((path, node.lineno))
    # Parse only literal console-script assignments inside [project.scripts].
    for path, text in texts.items():
        if path.name != "pyproject.toml":
            continue
        section = ""
        for line_number, line in enumerate(text.splitlines(), 1):
            if line.strip().startswith("["):
                section = line.strip().split("#")[0].strip()
            if section == "[project.scripts]":
                match = re.fullmatch(
                    r"\s*([\w.-]+)\s*=\s*[\"\']([\w.]+):([\w.]+)[\"\']\s*(?:#.*)?", line
                )
                if match and match[2] in modules:
                    target = modules[match[2]]
                    scores[target] += 20
                    reasons[target].append(
                        f"Declared {match[1]} command entry point: {match[2]}:{match[3]} ({path}:{line_number})"
                    )
                    scores[path] += 5
                    reasons[path].append(
                        f"Declares the {match[1]} command ({path}:{line_number})"
                    )
    doc_scores = {path: 0 for path in texts}
    for path, text in texts.items():
        if (
            path.suffix.casefold() in (".md", ".rst")
            or path.name.casefold() == "readme.txt"
        ):
            if path.name.casefold().startswith("readme"):
                scores[path] += 6
                reasons[path].append(
                    "Project README; an orientation document rather than a runtime module"
                )
            for target in texts:
                if target == path:
                    continue
                for line_number, line in enumerate(text.splitlines(), 1):
                    if str(target) in line and re.search(
                        r"(?<![\w/.-])" + re.escape(str(target)) + r"(?![\w/.-])", line
                    ):
                        if doc_scores[target] >= 3:
                            break
                        doc_scores[target] += 1
                        scores[target] += 1
                        reasons[target].append(
                            f"Referenced by documentation ({path}:{line_number})"
                        )
                        break
    for path in texts:
        edges = sorted(incoming[path])
        if edges:
            scores[path] += min(12, len(edges) * 2)
            examples = ", ".join(f"{source}:{line}" for source, line in edges[:3])
            reasons[path].append(
                f"Imported by {len(edges)} analyzed local modules ({examples})"
            )
        if outgoing[path]:
            scores[path] += min(3, len(outgoing[path]))
            reasons[path].append(
                f"Connects {len(outgoing[path])} analyzed local dependencies"
            )
    ranked = tuple(
        RankedFile(str(path), scores[path], tuple(reasons[path]))
        for path in sorted(texts, key=lambda path: (-scores[path], str(path)))
        if scores[path] > 0
    )
    return Analysis(
        ranked,
        len(texts),
        skipped,
        truncated,
        used,
        selected.limited or len(texts) < len(selected.paths),
    )
