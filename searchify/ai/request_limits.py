"""Conservative user read limits. Model output cannot relax explicit restrictions."""

import re
from dataclasses import replace

from searchify.ai.response_style import request_language
from searchify.cli.actions import PlanError, action_from_data

LIMITS = ("immediate_only", "no_content", "directories_only")


def explicit_limits(request):
    text = request_language(request)
    found = set()
    if re.search(
        r"\b(?:top[- ]level|(?:outer|immediate|shallow) (?:directories|folders|entries|listing|scan|view)|shallow only)\b|\b(no recursion|non[- ]recursive|(?:do not|don't|dont|never) (?:peek|look|go|scan|search|recurse) (?:any |further |deeper )?(?:inside|into|within|deeper))\b",
        text,
    ):
        found.update(("immediate_only", "no_content"))
    if re.search(
        r"\b(?:do not|don't|dont|never) (?:read|open|peek)(?:\s+(?:any|the|file|files|their|folder|folders))?\s*(?:contents?|inside|files)?\b|\b(?:names? only|metadata only|without (?:reading|opening))\b",
        text,
    ):
        found.add("no_content")
    if re.search(
        r"\b(?:outer|immediate|top[- ]level) (?:directories|folders|subdirectories|subfolders)\b|\b(?:only|just) (?:the )?(?:directories|folders|subdirectories|subfolders)\b|\b(?:directories|folders|subdirectories|subfolders) only\b",
        text,
    ):
        found.update(("directories_only", "immediate_only", "no_content"))
    if re.search(
        r"\b(?:show|list|what|which)(?: me)?(?: the)? (?:subfolders|subdirectories)\b|\b(?:folders|directories|subfolders|subdirectories)\s*,?\s*(?:not|without) files\b|\b(?:exclude|omit|skip) (?:all )?files(?=[.,;!?]|$)",
        text,
    ):
        found.update(("directories_only", "immediate_only", "no_content"))
    return tuple(item for item in LIMITS if item in found)


def progress_question(request):
    text = request_language(request)
    return bool(
        re.search(
            r"\b(how many|how much|how far|what.*status|has .*finished|did .*finish|are .*waiting)\b",
            text,
        )
        and re.search(
            r"\b(sync|synced|syncing|summari[sz]ed|summaries|uploaded|upload|database|waiting|indexed)\b",
            text,
        )
    )


def enforce_limits(proposal, request):
    """Run before path discovery or approval, including for injected planners."""
    actions = proposal.steps or ((proposal.action,) if proposal.action else ())
    guarded = [(request, action) for action in actions]
    if proposal.steps:
        from searchify.ai.command_planner import sequence_clauses

        clauses = sequence_clauses(request, {})
        if len(clauses) == len(actions):
            guarded = list(zip(clauses, actions))
    for clause, action in guarded:
        if progress_question(clause) and action.name in (
            "sync",
            "summarize",
            "index",
            "add_folder",
            "configure_folder",
            "remove_folder",
            "review",
            "organize",
        ):
            raise PlanError(
                "You asked for progress, so I will not start processing or change your folders. Ask “show recorded sync progress for PATH” to check saved counts."
            )
        if (
            progress_question(clause)
            and action.name == "status"
            and (
                not action.get("recorded")
                or not action.get("offline")
                or action.get("scan")
            )
        ):
            raise PlanError(
                "A progress answer must use saved local records without scanning source files or contacting services. Nothing was run."
            )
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
        if (
            action.name == "status"
            and (action.get("directory") is not None or action.get("recorded"))
            and action.get("offline")
            and not action.get("scan")
        ):
            return action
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
