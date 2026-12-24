"""Conservative user read limits. Model output cannot relax explicit restrictions."""

import re
from dataclasses import replace

from searchify.ai.response_style import request_language
from searchify.cli.actions import PlanError, action_from_data

LIMITS = ("immediate_only", "no_content", "directories_only")


def explicit_limits(request):
    """Extract current user restrictions independently of the model’s interpretation."""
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
    """Recognize requests for saved processing counts rather than permission to start processing."""
    text = request_language(request)
    # Questions about existing state are never permission to mutate it. Explicit
    # action clauses still go through normal planning and separate approvals.
    if re.search(
        r"(?:^|[;?!,]|\bthen\b|\band\b)\s*(?:(?:please|now)\s+|(?:can|could|would) you\s+)?"
        r"(?:sync|upload|register|index|summari[sz]e|start|run|configure|change|add|remove)\b",
        text,
    ):
        return False
    return bool(
        re.search(
            r"\b(how many|how much|how far|status|has .*finished|did .*finish|are .*waiting|"
            r"(?:is|are|was|were|has|have|did)\b.*\b(?:synced|registered|summari[sz]ed|uploaded|upload|indexed))\b",
            text,
        )
        and re.search(
            r"\b(sync|synced|syncing|summari[sz]ed|summaries|registered|uploaded|upload|database|waiting|indexed|folder|directory)\b",
            text,
        )
    )


def forbids_network(request):
    """Treat explicit offline/no-transmission wording as a boundary, not a hint."""
    return bool(
        re.search(
            r"\boffline\b|\bwithout (?:network|internet|connecting)\b|\bno (?:network|internet)\b|"
            r"\b(?:do not|don't|never)\s+(?:upload|send|connect)\b",
            request_language(request),
        )
    )


def enforce_limits(proposal, request):
    """Run before path discovery or approval, including for injected planners."""
    from searchify.ai.answer_requirements import validate_answer

    validate_answer(proposal, request)
    actions = proposal.steps or ((proposal.action,) if proposal.action else ())
    guarded = [(request, action) for action in actions]
    if proposal.steps:
        from searchify.ai.command_planner import sequence_clauses

        clauses = sequence_clauses(request, {})
        if len(clauses) == len(actions):
            guarded = list(zip(clauses, actions))
    for clause, action in guarded:
        from searchify.ai.status_request import evidence_mode

        requires_cloud = (
            (action.name in ("sync", "summarize") and not action.get("dry_run"))
            or (action.name == "search" and action.get("semantic"))
            or (action.name == "status" and action.get("live"))
        )
        if requires_cloud and forbids_network(clause):
            raise PlanError(
                "This operation needs cloud access, but you asked to stay offline or avoid transmission. Nothing was run; choose a local preview or explicitly allow the cloud operation."
            )
        mode = evidence_mode(clause)
        if mode == "conflict":
            raise PlanError(
                "A live cloud check needs a network connection. Choose live verification or offline records; nothing was run."
            )
        if mode == "live" and (action.name != "status" or not action.get("live")):
            raise PlanError(
                "You requested live cloud verification; an offline result cannot answer that. Nothing was run."
            )
        if mode == "recorded" and action.name == "status" and action.get("live"):
            raise PlanError(
                "This question only authorizes saved local records. Ask explicitly for a live cloud check."
            )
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
            and mode != "live"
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
        """Keep compatible read-only actions and reject operations that cross the requested access boundary."""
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
        if action.get("read_contents") and limits.intersection(
            {"no_content", "immediate_only", "directories_only"}
        ):
            raise PlanError(
                "This request excludes content reading or subfolder access. Nothing was read."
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
