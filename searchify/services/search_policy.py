"""Local authorization of remote candidates; metadata only, never source reads."""

from pathlib import Path

from searchify.core.directory_discovery import permitted
from searchify.core.scanner import PROTECTED, PROTECTED_DIRS, matches


def candidate_reason(result, directories, rules, metadata, scope=None):
    """Return a controlled exclusion reason, or None for an available indexed path.

    The pgvector RPC checks remote ownership/model/hash joins. This additional
    boundary checks local registration, nested-root rules and index freshness;
    neither comparison proves the source bytes have not changed without a reread.
    """
    if not isinstance(result, dict):
        return "malformed candidate"
    raw = result.get("path")
    if (
        not isinstance(raw, str)
        or not Path(raw).expanduser().is_absolute()
        or ".." in Path(raw).parts
    ):
        return "invalid path"
    path = Path(raw).expanduser().absolute()
    if scope is not None and not path.is_relative_to(scope):
        return "outside selected scope"
    directory = next(
        (
            row
            for row in directories
            if path.is_relative_to(Path(row["path"]).expanduser())
        ),
        None,
    )
    if directory is None:
        return "outside registered roots"
    if not permitted(path):
        return "protected or linked path"
    try:
        if path.is_symlink() or not path.is_file():
            return "local file unavailable"
        resolved = path.resolve()
        if not resolved.is_relative_to(Path(directory["path"]).expanduser()) or (
            scope is not None and not resolved.is_relative_to(scope)
        ):
            return "outside selected scope"
        relative = resolved.relative_to(Path(directory["path"]).expanduser()).as_posix()
        rule = rules[directory["id"]]
        stat = path.stat()
        if (
            not matches(relative, rule.include)
            or matches(relative, rule.exclude)
            or matches(path.name, PROTECTED)
            or any(part in PROTECTED_DIRS for part in Path(relative).parts)
            or path.suffix.casefold() not in rule.extensions
            or stat.st_size > rule.max_size
        ):
            return "excluded by current rules"
        indexed = metadata.get(str(path))
        if indexed is None:
            return "not in local index"
        if (
            indexed.get("size") != stat.st_size
            or indexed.get("mtime_ns") != stat.st_mtime_ns
        ):
            return "changed since indexing"
        if result.get("content_hash") and result["content_hash"] != indexed.get(
            "sha256"
        ):
            return "indexed version mismatch"
    except (OSError, ValueError):
        return "local file unavailable"
    if not isinstance(result.get("summary"), str) or not result["summary"].strip():
        return "stored summary unavailable"
    score = result.get("similarity")
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        return "invalid similarity"
    import math

    if not math.isfinite(score) or not -1 <= score <= 1.000001:
        return "invalid similarity"
    return None
