"""Answer-oriented guardrails independent of model-proposed command names."""

import re

from searchify.cli.actions import PlanError


def estimation_question(request):
    text = request.casefold()
    return bool(
        re.search(r"\b(how long|estimate|estimated|eta|how much time)\b", text)
        and re.search(
            r"\b(sync|syncing|summari[sz]|remaining|processing|files)\w*\b", text
        )
    )


def validate_answer(proposal, request):
    """Reject nearest-command substitutions that cannot supply the requested evidence."""
    from searchify.cli.review_followups import evidence_question

    actions = proposal.steps or ((proposal.action,) if proposal.action else ())
    if not actions:
        return
    if estimation_question(request):
        raise PlanError(
            "An execution or generic status command cannot answer a timing estimate. No work was started; timing and eligible-work evidence are required."
        )
    from searchify.ai.search_request import mode_for

    if mode_for(request) == "semantic" and any(
        action.name != "search" or not action.get("semantic") for action in actions
    ):
        raise PlanError(
            "A meaning-based file request requires semantic retrieval or an explicit availability explanation. Filename matching alone cannot answer it."
        )
    review_evidence = evidence_question(request) and not re.search(
        r"\b(cloud|supabase|remote)\b", request, re.IGNORECASE
    )
    if review_evidence and any(
        action.name in ("list_folders", "status", "locate_folder") for action in actions
    ):
        raise PlanError(
            "That operation cannot provide proof for a file recommendation. Use the prior review evidence or request an approved content review."
        )

    from searchify.ai.status_components import requirements

    components = requirements(request)
    if (
        components
        and components.requires_network
        and not all(
            action.name == "status" and action.get("live") for action in actions
        )
    ):
        raise PlanError(
            "This report needs both local records and live cloud verification. A local-only operation would omit a requested component. Nothing was run."
        )
    from searchify.ai.status_request import asks_for_filenames, evidence_mode

    if (
        evidence_mode(request) == "live"
        and asks_for_filenames(request)
        and not all(
            action.name == "status" and action.get("live") and action.get("files")
            for action in actions
        )
    ):
        raise PlanError(
            "A filename answer needs live file-level verification, not aggregate counts. Nothing was run."
        )
