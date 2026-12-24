"""Resolve the explicit summarize-and-store workflow before command selection.

This is an outcome contract, not an execution shortcut: scoped sync already owns
rule review, local AI, persistence and recovery. The normal executor still asks
for both configuration and processing consent. Unclear requests stay with Ollama.
"""

import re

from searchify.ai.response_style import request_language
from searchify.ai.status_request import resolve_scope
from searchify.cli.actions import Proposal, action_from_data


def sync_proposal(request, context):
    """Recognize explicit folder processing goals, excluding explanations/status."""
    pending = context.get("conversation", {}).get("pending_clarification") or {}
    source = pending.get("request", "") if pending else ""
    text = request_language(source + " " + request)
    # A question about completed work or how a command works does not authorize
    # processing. Keep evidence/freshness decisions in the status resolver.
    if re.search(r"\b(?:how (?:do|can|to)|what does|explain|whether|how many)\b", text):
        return None
    if re.search(
        r"\b(?:don['’]t|do not|never|not)\b[^.;!?]{0,80}\b(?:summari[sz]e|sync|upload|generate|create)\b",
        text,
    ):
        return None
    if re.search(
        r"\b(?:then|and)\s+(?:find|search|remove|delete|register|list)\b", text
    ):
        return None
    if re.search(r"\b(?:if|unless|otherwise)\b", text):
        return None
    primary = re.search(
        r"\b(find|search|list|inspect|remove|register|summari[sz]e|sync|synchroni[sz]e|generate|create)\b",
        text,
    )
    if primary and primary[1] in {
        "find",
        "search",
        "list",
        "inspect",
        "remove",
        "register",
    }:
        return None
    action = re.search(r"\b(?:summari[sz]e|sync|synchroni[sz]e)\b", text)
    generate = re.search(r"\b(?:generate|create)\b.*\bsummar(?:y|ies)\b", text)
    folder = re.search(r"\b(?:folder|directory|repository|repo|project)\b", text)
    if not folder or not (action or generate):
        return None
    # "Is sync working?" is not an imperative. Unknown phrasing goes through
    # semantic interpretation rather than expanding this small fast path.
    if re.match(r"^(?:is|are|was|were|did|has|have|why)\b", text):
        return None
    from searchify.ai.request_limits import forbids_network
    from searchify.ai.workflows import _meaning

    if forbids_network(source + " " + request):
        return Proposal(
            intent="clarification",
            question="File summary storage currently requires Supabase. Would you prefer a local dry-run preview, or explicitly allow saving derived summaries to the cloud?",
        )

    scope_request = source + " " + request if source else request
    if source and request.strip(" \"'").startswith(("/", "~/", "./", "../")):
        scope_request = request
    subject, question = resolve_scope(scope_request, context)
    if question:
        return Proposal(intent="clarification", question=question)
    directory = subject.value if subject.reference in ("path", "named") else "."
    action = action_from_data("sync", {"directory": directory})
    meaning = _meaning("sync", action, source or request)
    return Proposal(action=action, understanding=meaning)
