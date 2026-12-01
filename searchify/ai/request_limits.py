"""Conservative user read limits. Model output cannot relax explicit restrictions."""

import re
from dataclasses import replace

from searchify.cli.actions import PlanError, action_from_data

LIMITS = ("immediate_only", "no_content", "directories_only")


def explicit_limits(request):
    text = request.casefold().replace("’", "'")
    found = set()
    if re.search(
        r"\b(outer|top[- ]level|immediate|shallow)\b|\b(no recursion|non[- ]recursive|(?:do not|don't|dont|never) (?:peek|look|go|scan|search|recurse) (?:any |further |deeper )?(?:inside|into|within|deeper))\b",
        text,
    ):
        found.update(("immediate_only", "no_content"))
    if re.search(
        r"\b(?:do not|don't|dont|never) (?:read|open|peek)(?:\s+(?:any|the|file|files|their|folder|folders))?\s*(?:contents?|inside|files)?\b|\b(?:names? only|metadata only|without (?:reading|opening))\b",
        text,
    ):
        found.add("no_content")
    if re.search(
        r"\b(?:outer|immediate|top[- ]level) (?:directories|folders)\b|\b(?:only|just) (?:the )?(?:directories|folders)\b|\b(?:directories|folders) only\b",
        text,
    ):
        found.update(("directories_only", "immediate_only", "no_content"))
    return tuple(item for item in LIMITS if item in found)


def enforce_limits(proposal, request):
    """Run before path discovery or approval, including for injected planners."""
    limits = set(explicit_limits(request))
    if proposal.understanding:
        limits.update(proposal.understanding.limits)
    if not limits:
        return proposal
    if proposal.understanding:
        proposal = replace(
            proposal,
            understanding=replace(
                proposal.understanding,
                limits=tuple(item for item in LIMITS if item in limits),
            ),
        )

    def checked(action):
        # Fail closed: none of the other operations guarantees this read boundary.
        if action.name != "inspect_folder":
            raise PlanError(
                "I stopped this plan because it could read beyond the folder names you asked for. Nothing was run. Try “list only the immediate folders in PATH”."
            )
        arguments = dict(action.arguments)
        if "directories_only" in limits:
            arguments["directories_only"] = True
        return action_from_data(action.name, arguments)

    if proposal.steps:
        return replace(proposal, steps=tuple(checked(step) for step in proposal.steps))
    if proposal.action:
        return replace(proposal, action=checked(proposal.action))
    return proposal
