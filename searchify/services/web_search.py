"""Structured, policy-checked search results for the local web workspace."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from searchify.config.settings import settings
from searchify.core.directory_discovery import permitted
from searchify.core.file_registry import FileRegistry
from searchify.core.scanner import PROTECTED, PROTECTED_DIRS, matches
from searchify.services.search_policy import candidate_reason


def _eligible(path: Path, root: Path, rule) -> bool:
    try:
        if not permitted(path) or path.is_symlink() or not path.is_file():
            return False
        resolved_root = root.resolve()
        resolved_path = path.resolve()
        if not resolved_path.is_relative_to(resolved_root):
            return False
        relative = resolved_path.relative_to(resolved_root)
        return bool(
            rule.sync_enabled
            and path.suffix.lower() in rule.extensions
            and path.stat().st_size <= rule.max_size
            and matches(relative.as_posix(), rule.include)
            and not matches(relative.as_posix(), rule.exclude)
            and not matches(path.name, PROTECTED)
            and not any(part in PROTECTED_DIRS for part in relative.parts)
        )
    except (OSError, ValueError):
        return False


def search_workspace(
    query,
    mode="lexical",
    limit=30,
    offset=0,
    root_id=None,
    extension=None,
    modified_after=None,
    max_size=None,
    sort="relevance",
    registry=None,
    semantic_service=None,
):
    """Search registered, currently available files and return safe metadata.

    Lexical search matches indexed filename and path metadata only. Semantic
    search delegates to SearchService, then applies the existing local candidate
    policy before exposing remote summaries. Neither mode reads source contents.
    """
    if not isinstance(query, str) or not query.strip() or len(query) > 500:
        raise ValueError("Enter a search query between 1 and 500 characters.")
    if mode not in {"lexical", "semantic"}:
        raise ValueError("Search mode must be lexical or semantic.")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Result limit must be between 1 and 100.")
    if type(offset) is not int or not 0 <= offset <= 10000:
        raise ValueError("Result offset is invalid.")
    if sort not in {"relevance", "name", "modified"}:
        raise ValueError("Unsupported sort order.")
    if extension:
        extension = extension.lower().strip()
        if not re.fullmatch(r"\.[a-z0-9]{1,12}", extension):
            raise ValueError("File extension filter is invalid.")
    if max_size is not None and (type(max_size) is not int or max_size < 0):
        raise ValueError("Maximum file size is invalid.")
    try:
        cutoff = datetime.fromisoformat(modified_after) if modified_after else None
    except (TypeError, ValueError):
        raise ValueError("Modification date is invalid.") from None

    registry = registry or FileRegistry(settings.LOCAL_DB_PATH)
    directories = registry.directories()
    if root_id is not None and not any(row["id"] == root_id for row in directories):
        raise ValueError("Directory filter must select a registered directory.")
    rules = {row["id"]: registry.rules(row["id"]) for row in directories}
    metadata = registry.metadata()
    normalized_metadata = {
        str(Path(path).expanduser().absolute()): row for path, row in metadata.items()
    }
    roots = {
        row["id"]: Path(row["path"]).expanduser().absolute() for row in directories
    }

    if mode == "semantic":
        if not directories or not normalized_metadata:
            return {"mode": mode, "query": query.strip(), "total": 0, "results": []}
        semantic_service = semantic_service or _default_semantic_service()
        ranked = semantic_service.search(
            query.strip(), limit=min(1000, max(limit + offset, 30))
        )
        candidates = []
        for result in ranked:
            if not isinstance(result, dict):
                continue
            path_text = result.get("path")
            if not isinstance(path_text, str):
                continue
            path = str(Path(path_text).expanduser().absolute())
            local = normalized_metadata.get(path)
            if local is None:
                continue
            reason = candidate_reason(result, directories, rules, normalized_metadata)
            if reason:
                continue
            candidates.append((path, local, result, "semantic"))
    else:
        terms = re.findall(r"[\w+-]+", query.strip())
        if not terms:
            raise ValueError("Enter words or a filename to search.")
        candidates = []
        if registry.path.is_file():
            clauses = " OR ".join(
                "instr(lower(f.name),lower(?))>0 OR instr(lower(f.path),lower(?))>0"
                for _ in terms
            )
            parameters = [value for term in terms for value in (term, term)]
            with registry.connection() as conn:
                rows = conn.execute(
                    "SELECT f.path,f.name,f.extension,f.size,f.mtime_ns,f.root_id,d.path AS root_path "
                    "FROM files f JOIN directories d ON d.id=f.root_id WHERE "
                    + clauses,
                    parameters,
                ).fetchall()
            for row in rows:
                root_path = roots.get(row["root_id"])
                if root_path is None or (
                    root_id is not None and row["root_id"] != root_id
                ):
                    continue
                path = Path(row["path"])
                rule = rules[row["root_id"]]
                if not _eligible(path, root_path, rule):
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if extension and path.suffix.lower() != extension:
                    continue
                if max_size is not None and stat.st_size > max_size:
                    continue
                if cutoff and datetime.fromtimestamp(
                    stat.st_mtime, timezone.utc
                ) < cutoff.astimezone(timezone.utc):
                    continue
                local = normalized_metadata.get(str(path.expanduser().absolute()), {})
                candidates.append((str(path), local, None, "lexical"))

    results = []
    for path_text, local, remote, evidence in candidates:
        path = Path(path_text)
        root = next(
            (
                root
                for root_id_value, root in roots.items()
                if root_id_value == local.get("root_id")
            ),
            None,
        )
        if root is None:
            root = next(
                (base for base in roots.values() if path.is_relative_to(base)), None
            )
        if root is None:
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        if root_id is not None and local.get("root_id") != root_id:
            continue
        if extension and path.suffix.lower() != extension:
            continue
        if max_size is not None and stat.st_size > max_size:
            continue
        modified = datetime.fromtimestamp(stat.st_mtime, timezone.utc)
        if cutoff and modified < cutoff.astimezone(timezone.utc):
            continue
        similarity = remote.get("similarity") if remote else None
        results.append(
            {
                "name": path.name,
                "path": str(path),
                "directory": str(root),
                "root_id": local.get("root_id"),
                "extension": path.suffix.lower(),
                "size": stat.st_size,
                "modified_at": modified.isoformat(),
                "summary": remote.get("summary") if remote else None,
                "relevance": similarity,
                "evidence": evidence,
            }
        )
    if sort == "name":
        results.sort(key=lambda item: item["name"].casefold())
    elif sort == "modified":
        results.sort(key=lambda item: item["modified_at"], reverse=True)
    elif mode == "semantic":
        results.sort(
            key=lambda item: item["relevance"] if item["relevance"] is not None else -1,
            reverse=True,
        )
    else:
        results.sort(key=lambda item: item["name"].casefold())
    total = len(results)
    return {
        "mode": mode,
        "query": query.strip(),
        "total": total,
        "results": results[offset : offset + limit],
    }


def _default_semantic_service():
    from searchify.services.search_service import SearchService

    return SearchService()
