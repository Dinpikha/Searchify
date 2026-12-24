"""Retrieval-mode facets: exact identifiers stay lexical; descriptions use vectors.

This only builds existing allowlisted search actions. It neither reads files nor
contacts providers. Unknown requests continue through the current local router.
"""

import re
from pathlib import Path

from searchify.cli.actions import Proposal, action_from_data


def mode_for(request):
    """Resolve explicit retrieval facets; defer other language and multi-step tasks."""
    text = request.casefold().strip()
    if text.startswith(("searchify ", "/")) or re.search(
        r"\b(explain the command|how (?:do|can|to)|sync|register|delete)\b", text
    ):
        return None
    if re.search(
        r"\bthen\b|\band (?:read|summari[sz]e|sync)\b|\bread (?:all |the )?(?:contents|documentation)\b",
        text,
    ):
        return None
    if re.search(r"\b(most important|rank|entry points?|files matter)\b", text):
        return None
    finding = bool(
        re.search(
            r"\bfind\b|\bwhich (?:file|document)\b|\bwhere\b.*\b(file|notes)\b", text
        )
    )
    if not finding:
        return None
    if re.search(r"\bbest\b", text) and re.search(
        r"\b(document|documentation)\b", text
    ):
        return None  # A comparative document review has its own approved scope.
    conceptual = bool(
        re.search(
            r"\b(explain\w*|about|related|talks?|understand|purpose|meaning)\b", text
        )
    )
    if conceptual:
        return "semantic"
    if re.search(
        r"\b[\w-]+\.[a-z0-9]{1,10}\b|(?:/|~/)[\w./-]+|\b[A-Z][A-Z_]+\d+\b", request
    ):
        return "lexical"
    return None


def search_proposal(request, context):
    """Build a closed search action with known scope; execution still needs approval."""
    mode = mode_for(request)
    if mode is None:
        return None
    values = {"query": request, "semantic": mode == "semantic"}
    if mode == "lexical":
        match = re.search(r"[\w.-]+\.[a-zA-Z0-9]{1,10}\b", request)
        if match:
            values["query"] = match[0]
    explicit_path = re.search(
        r"[\"']((?:/|~/)[^\"']+)[\"']|(?<!\w)((?:/|~/)[^\s,;?!]+)", request
    )
    if mode == "lexical" and explicit_path:
        path = Path(explicit_path[1] or explicit_path[2]).expanduser()
        values.update(query=path.name, directory=str(path.parent))
        return Proposal(action=action_from_data("search", values))
    if mode == "lexical" and values["query"] == request:
        token = re.search(r"\b[A-Z][A-Z_]+\d*\b", request)
        if token:
            values["query"] = token[0]
    location = context.get("location", {})
    cwd = location.get("working_directory")
    selected = context.get("conversation", {}).get("discussed_directory")
    # Explicit current scope beats session history; absent scope, search the current
    # registered workspace or all registered roots rather than inventing a folder.
    from searchify.ai.status_request import resolve_scope
    from searchify.cli.location import HERE

    if HERE.search(request) or re.search(
        r"\b(?:inside|under|in) (?:my |the )?.*(?:folder|directory)\b",
        request,
        re.IGNORECASE,
    ):
        target, question = resolve_scope(request, context)
        if question:
            return Proposal(intent="clarification", question=question)
        values["directory"] = target.value
    else:
        candidate = selected or cwd
        if candidate and any(
            Path(candidate) == Path(row["path"]).expanduser()
            or Path(row["path"]).expanduser() in Path(candidate).parents
            for row in context.get("folders", ())
        ):
            values["directory"] = candidate
    return Proposal(action=action_from_data("search", values))


def document_review_proposal(request, context):
    """Explicit best-document questions need inspected comparative evidence."""
    text = request.casefold()
    if not (
        re.search(r"\bbest\b", text)
        and re.search(r"\b(document|documentation)\b", text)
    ) or re.search(r"\b(sync|upload|delete)\b", text):
        return None
    from searchify.ai.status_request import resolve_scope

    target, question = resolve_scope(request, context)
    if question:
        return Proposal(intent="clarification", question=question)
    return Proposal(
        action=action_from_data(
            "inspect_folder",
            {"directory": target.value, "documentation": True, "read_contents": True},
        )
    )
