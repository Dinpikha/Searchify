"""
CLI Legacy Module - Compatibility Adapters

This module provides backward-compatible command implementations that
delegate to the working indexer and semantic search service. These
are used as legacy aliases for the new command structure.

Commands:
- add: Alias for `dirs add` (register directory)
- index: Alias for metadata index refresh
- search: Legacy search supporting both metadata (FTS5) and semantic modes

Search modes:
- Metadata search (default): Uses local SQLite substring matching on filenames
- Semantic search (--semantic): Uses Supabase pgvector on summaries

Both modes respect directory rules (include/exclude/protected) and
never read original file contents during search.

Used by: CLI app.py command dispatcher (legacy aliases)
"""

import sys
from pathlib import Path

from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.cli.conversation import FileReference
from searchify.cli.output import line, literal


def add(args):
    """
    Legacy alias for directory registration.

    Args:
        args: Parsed arguments (directory)

    Returns:
        Exit code
    """
    path = Path(args.directory).expanduser().resolve()
    if not path.is_dir():
        print("Directory does not exist or is not a directory.", file=sys.stderr)
        return 1
    from searchify.indexer import register_directory

    register_directory(path)
    return 0


def index(args):
    """
    Legacy alias for explicit metadata index refresh.

    Args:
        args: Parsed arguments

    Returns:
        Exit code
    """
    from searchify.indexer import index_all

    index_all()
    return 0


def search(args):
    """
    Execute legacy search command.

    Supports two modes:
    1. Metadata search (default): Parameterized SQLite matching on indexed filenames
    2. Semantic search (--semantic): Vector similarity on Supabase summaries

    Both modes filter results by directory rules and protected patterns.

    Args:
        args: Parsed arguments (query, limit, semantic)

    Returns:
        Exit code
    """
    if not args.query.strip():
        print("Search query must not be empty.", file=sys.stderr)
        return 2
    if not args.semantic:
        from searchify.indexer import search_files

        if getattr(args, "directory", None):
            search_files(
                args.query,
                args.limit,
                details=getattr(args, "details", False),
                directory=args.directory,
            )
        elif getattr(args, "details", False):
            search_files(args.query, args.limit, details=True)
        else:
            search_files(args.query, args.limit)
        return 0
    from searchify.cli.workspace import local_paths
    from searchify.core.file_registry import FileRegistry
    from searchify.services.search_service import SearchService

    db, _ = local_paths()
    registry = FileRegistry(db)
    directories = sorted(
        registry.directories(), key=lambda d: len(Path(d["path"]).parts), reverse=True
    )
    rules = {d["id"]: registry.rules(d["id"]) for d in directories}
    scope = (
        Path(args.directory).expanduser().absolute()
        if getattr(args, "directory", None)
        else None
    )
    from searchify.core.directory_discovery import permitted

    if scope is not None and (not permitted(scope) or not scope.is_dir()):
        output.line("The requested search folder is unavailable or protected.")
        return 1
    # Normalize lexical aliases only after checking the original path for links.
    if scope is not None:
        import os

        scope = Path(os.path.abspath(scope))
    from collections import Counter
    from datetime import datetime, timezone

    from searchify.cli.search_diagnostics import unavailable
    from searchify.services.search_policy import candidate_reason

    try:
        metadata = registry.metadata()
        if scope and not any(
            scope == Path(row["path"]).expanduser()
            or Path(row["path"]).expanduser() in scope.parents
            or scope in Path(row["path"]).expanduser().parents
            for row in directories
        ):
            ui.report(
                "SEARCH · SCOPE MISMATCH",
                summary=(
                    ("Folder", str(scope)),
                    ("Reason", "This folder is outside registered roots"),
                ),
                coverage=(
                    ("operation", "search"),
                    ("search_mode", "descriptions"),
                    ("retrieval_state", "scope mismatch"),
                ),
                next_step="Choose an existing registered root or explicitly register this folder.",
            )
            return 1
        if scope is not None:
            metadata = {
                path: row
                for path, row in metadata.items()
                if Path(path).is_relative_to(scope)
            }
        if not directories or not metadata:
            ui.report(
                "SEARCH · INDEX INCOMPLETE",
                summary=(
                    ("Query", args.query),
                    (
                        "Semantic index",
                        "No local indexed inventory available for authorized retrieval",
                    ),
                ),
                coverage=(
                    ("operation", "search"),
                    ("search_mode", "descriptions"),
                    ("retrieval_state", "index incomplete"),
                ),
                notes=(
                    "No embedding or cloud request was made. This does not mean the file is absent from your computer.",
                ),
                next_step="Check the selected registered folder and preview its eligible indexing work before approving processing.",
            )
            return 1
        with ui.activity("Searching synced descriptions"):
            ranked = SearchService().search(args.query, limit=args.limit)
    except Exception as error:  # noqa: BLE001 - provider and database errors may contain secrets.
        unavailable(error, args.query, str(scope) if scope else None)
        return 1
    results = []
    filtered = Counter()
    # All remote metadata is untrusted; rejected rows never become display evidence.
    for result in ranked:
        reason = candidate_reason(result, directories, rules, metadata, scope)
        if reason:
            filtered[reason] += 1
        else:
            results.append({**result, "evidence_source": "semantic"})
    # Mixed requests can name an exact file and describe its subject. Fuse local
    # filename evidence only after semantic retrieval succeeds, using the same
    # path/rule/freshness boundary. No source text or extra embeddings are needed.
    import re

    from searchify.retrieval.fusion import reciprocal_rank_fusion

    names = {
        name.casefold()
        for name in re.findall(r"[\w.-]+\.[a-zA-Z0-9]{1,10}\b", args.query)
    }
    lexical = []
    if names:
        for path in sorted(metadata):
            if Path(path).name.casefold() not in names:
                continue
            row = {
                "path": path,
                "summary": "Exact indexed filename match",
                "similarity": 0.0,
            }
            if candidate_reason(row, directories, rules, metadata, scope) is None:
                lexical.append(
                    {**row, "similarity": None, "evidence_source": "filename"}
                )
    hybrid = bool(lexical)
    if hybrid:
        results = reciprocal_rank_fusion(results, lexical, args.limit)
    if output.is_interactive() or not results:
        ui.report(
            "SEARCH RESULTS",
            coverage=(
                ("operation", "search"),
                ("search_mode", "descriptions"),
                ("hybrid", str(hybrid).lower()),
                ("observed_at", datetime.now(timezone.utc).isoformat()),
                (
                    "retrieval_state",
                    "matches"
                    if results
                    else "scope or freshness mismatch"
                    if ranked
                    else "no visible compatible candidates",
                ),
                ("candidate_count", str(len(ranked))),
                ("excluded_candidates", str(sum(filtered.values()))),
                ("registered_roots", str(len(directories))),
                *(
                    ((("folder", str(scope)), ("bounded_candidates", "true")))
                    if scope
                    else ()
                ),
            ),
            summary=(
                ("Query", args.query),
                (
                    "Search",
                    f"Hybrid · {len(results)} candidates shown"
                    if hybrid
                    else f"Meaning · {len(results)} {'match' if len(results) == 1 else 'matches'} shown",
                ),
            ),
            columns=("#", "File", "Match"),
            rows=[
                (str(n), ui.compact_path(row["path"]), ui.short(row["summary"], 85))
                for n, row in enumerate(results, 1)
            ],
            details=[
                (
                    f"{n}. {row['path']}",
                    f"Similarity: {row['similarity']:.4f}"
                    if row["similarity"] is not None
                    else "Evidence: exact indexed filename only; no semantic score",
                    row["summary"],
                )
                for n, row in enumerate(results, 1)
            ],
            references=[
                FileReference(
                    str(Path(row["path"]).absolute()),
                    "metadata"
                    if row.get("evidence_source") == "filename"
                    else "semantic",
                    (row["summary"],),
                    content_hash=metadata.get(
                        str(Path(row["path"]).expanduser().absolute()), {}
                    ).get("sha256"),
                )
                for row in results
            ],
            notes=(
                "No compatible visible candidates were returned. Missing embeddings, model mismatch, permissions or incomplete synchronization may explain this; their counts were not checked."
                if not ranked
                else "Returned candidates did not pass current local scope, rules or freshness checks."
                if not results
                else "Ranked by semantic and filename rank fusion; scores are not confidence percentages."
                if hybrid
                else "Ranked by similarity; scores are not confidence percentages.",
                "Original file contents were not read.",
                *(
                    f"Filtered: {reason} · {count}"
                    for reason, count in sorted(filtered.items())
                ),
            ),
            next_step="/details 1 for evidence · --details in the CLI"
            if results
            else "Ask for scoped live cloud verification to check index availability; no automatic synchronization.",
        )
        if getattr(args, "details", False):
            ui.show_details()
        return 0
    if not results:
        line("No matching summaries found.")
    for position, result in enumerate(results, 1):
        line(
            f"{position}. {literal(result['path'])}  similarity={result['similarity']:.4f}"
            if result["similarity"] is not None
            else f"{position}. {literal(result['path'])}  exact filename match"
        )
        line(f"   {literal(result['summary'])}")
    return 0
