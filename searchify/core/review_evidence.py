"""Bounded, body-free citations from approved local text reads.

Only matched vocabulary from fixed criteria is retained, never arbitrary headings
or document instructions. Line numbers refer to the reviewed byte prefix, not a
claim that an entire file was read. A digest identifies that prefix for rereads.
"""

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone

CRITERIA = (
    (
        r"developer guide|guided tour|understanding the project",
        12,
        "introduces the project for readers",
    ),
    (
        r"architecture|repository structure|codebase|source files",
        8,
        "covers project structure or architecture",
    ),
    (
        r"getting started|quick start|installation",
        4,
        "includes setup or getting-started guidance",
    ),
    (r"execution flow|pipeline|data flow", 6, "explains execution or data flow"),
    (r"command line|cli usage|commands", 6, "documents CLI usage"),
    (r"synchronization|cloud storage|supabase", 6, "documents cloud synchronization"),
    (r"troubleshooting|debugging|recovery", 6, "documents troubleshooting or recovery"),
)


@dataclass(frozen=True)
class Citation:
    heading_match: str
    line: int
    reason: str


@dataclass(frozen=True)
class ReviewEvidence:
    root: str
    digest: str
    reviewed_at: str
    read_limit: int
    truncated: bool
    score: int
    citations: tuple[Citation, ...]
    goal: str = "developer onboarding"


def collect(root, path, data, clipped, documentation=True, goal="developer onboarding"):
    """Score observed headings and retain only fixed matched terms and references."""
    text = data.decode("utf-8")
    lines = text.splitlines()
    headings = [
        (n, line)
        for n, line in enumerate(lines, 1)
        if line.startswith("#")
        or line.isupper()
        or (n < len(lines) and re.fullmatch(r"[=-]{3,}\s*", lines[n]))
    ]
    score, citations = 0, []
    weights = {
        "beginner introduction": (0, 1, 8, 1, 1, 0, 0),
        "architecture": (1, 5, 0, 3, 0, 0, 0),
        "CLI usage": (0, 0, 1, 0, 8, 0, 1),
        "cloud synchronization": (0, 1, 0, 1, 0, 8, 1),
        "troubleshooting": (0, 0, 1, 0, 0, 1, 8),
    }.get(goal, (1,) * len(CRITERIA))
    for index, (pattern, points, reason) in enumerate(CRITERIA):
        for number, heading in headings:
            match = re.search(pattern, heading, re.IGNORECASE)
            if match:
                # Terms are selected from the fixed pattern, not whole source lines.
                citations.append(Citation(match[0].casefold(), number, reason))
                score += points * weights[index]
                break
    if documentation and path.name.casefold().startswith("readme"):
        score += 2
    return ReviewEvidence(
        str(root),
        hashlib.sha256(data).hexdigest(),
        datetime.now(timezone.utc).isoformat(),
        len(data),
        bool(clipped),
        score,
        tuple(citations),
        goal,
    )


def record(path, evidence):
    """Serialize body-free references only; this does not serialize authorization."""
    return {
        "path": path,
        "root": evidence.root,
        "digest": evidence.digest,
        "reviewed_at": evidence.reviewed_at,
        "read_limit": evidence.read_limit,
        "truncated": evidence.truncated,
        "score": evidence.score,
        "goal": evidence.goal,
        "citations": [
            {"heading_match": c.heading_match, "line": c.line, "reason": c.reason}
            for c in evidence.citations
        ],
    }


def restore(value):
    """Validate persisted historical references before admitting them to memory."""
    from pathlib import Path

    from searchify.core.importance import FILE_BYTES

    keys = {
        "path",
        "root",
        "digest",
        "reviewed_at",
        "read_limit",
        "truncated",
        "score",
        "goal",
        "citations",
    }
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError("Invalid historical review reference.")
    if any(
        type(value[key]) is not str or len(value[key]) > 4096
        for key in ("path", "root")
    ):
        raise ValueError("Invalid historical review path.")
    path, root = Path(value["path"]), Path(value["root"])
    if (
        not path.is_absolute()
        or not root.is_absolute()
        or ".." in path.parts
        or ".." in root.parts
    ):
        raise ValueError("Invalid historical review scope.")
    path.relative_to(root)
    if (
        type(value["digest"]) is not str
        or not re.fullmatch(r"[a-f0-9]{64}", value["digest"])
        or type(value["read_limit"]) is not int
        or not 0 <= value["read_limit"] <= FILE_BYTES
        or type(value["score"]) is not int
        or not 0 <= value["score"] <= 1000
        or type(value["truncated"]) is not bool
        or value["goal"]
        not in (
            "developer onboarding",
            "beginner introduction",
            "architecture",
            "CLI usage",
            "cloud synchronization",
            "troubleshooting",
        )
    ):
        raise ValueError("Invalid historical review metadata.")
    if type(value["reviewed_at"]) is not str or len(value["reviewed_at"]) > 64:
        raise ValueError("Invalid historical timestamp.")
    timestamp = datetime.fromisoformat(value["reviewed_at"])
    if timestamp.tzinfo is None:
        raise ValueError("Historical timestamp requires timezone.")
    if not isinstance(value["citations"], list) or len(value["citations"]) > len(
        CRITERIA
    ):
        raise ValueError("Invalid historical citations.")
    citations = []
    for citation in value["citations"]:
        if not isinstance(citation, dict) or set(citation) != {
            "heading_match",
            "line",
            "reason",
        }:
            raise ValueError("Invalid historical citation.")
        if type(citation["line"]) is not int or not 1 <= citation["line"] <= FILE_BYTES:
            raise ValueError("Invalid historical citation line.")
        if not any(
            citation["reason"] == reason
            and type(citation["heading_match"]) is str
            and re.fullmatch(pattern, citation["heading_match"])
            for pattern, _, reason in CRITERIA
        ):
            raise ValueError("Invalid historical citation vocabulary.")
        citations.append(Citation(**citation))
    return str(path), ReviewEvidence(
        str(root),
        value["digest"],
        value["reviewed_at"],
        value["read_limit"],
        value["truncated"],
        value["score"],
        tuple(citations),
        value["goal"],
    )
