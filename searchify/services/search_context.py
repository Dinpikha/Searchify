"""Bounded historical search references; no summary bodies, authorization or tokens."""

from pathlib import Path

from searchify.cli.output import literal


def validate(value):
    """Accept only bounded reference metadata, rejecting bodies and unknown keys."""
    if (
        not isinstance(value, dict)
        or not {"mode", "scope", "files"}
        <= set(value)
        <= {"mode", "scope", "files", "outcome", "observed_at"}
        or value["mode"] not in ("filenames", "descriptions")
    ):
        raise ValueError("Invalid historical search context.")
    scope = value["scope"]
    if scope is not None and (
        type(scope) is not str or len(scope) > 4096 or literal(scope) != scope
    ):
        raise ValueError("Invalid historical search scope.")
    files = value["files"]
    if not isinstance(files, list) or len(files) > 5:
        raise ValueError("Invalid historical search references.")
    for file in files:
        if (
            not isinstance(file, dict)
            or set(file) != {"path", "kind"}
            or file["kind"] not in ("semantic", "metadata")
        ):
            raise ValueError("Invalid historical search reference.")
        path = file["path"]
        if (
            type(path) is not str
            or len(path) > 4096
            or literal(path) != path
            or not Path(path).is_absolute()
            or ".." in Path(path).parts
        ):
            raise ValueError("Invalid historical search path.")
    outcome = value.get("outcome", "historical")
    if outcome not in (
        "matches",
        "unavailable",
        "scope mismatch",
        "index incomplete",
        "no visible compatible candidates",
        "scope or freshness mismatch",
        "historical",
    ):
        raise ValueError("Invalid historical search outcome.")
    observed = value.get("observed_at")
    if observed is not None:
        from datetime import datetime

        if (
            type(observed) is not str
            or len(observed) > 64
            or datetime.fromisoformat(observed).tzinfo is None
        ):
            raise ValueError("Invalid historical search timestamp.")
    return {
        "mode": value["mode"],
        "scope": scope,
        "files": [dict(file) for file in files],
        "outcome": outcome,
        "observed_at": observed,
    }


def snapshot(report):
    """Extract paths/provenance only, never stored descriptions or live guarantees."""
    if report is None:
        return None
    data = dict(report.coverage)
    return validate(
        {
            "mode": data.get("search_mode", "filenames"),
            "scope": data.get("folder"),
            "outcome": data.get("retrieval_state", "historical"),
            "observed_at": data.get("observed_at"),
            "files": [
                {"path": ref.path, "kind": ref.kind}
                for ref in report.references[:5]
                if ref.kind in ("semantic", "metadata")
            ],
        }
    )
