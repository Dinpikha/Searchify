"""Translate user meaning into answers or permitted information-acquisition plans.

This layer never executes commands or inspects the filesystem. Actual availability,
path resolution, privacy, approval and verification belong to the executor.
"""

from searchify.ai.intent import Understanding
from searchify.cli.actions import Proposal, action_from_data


def directory_subject(meaning):
    # An explicit directory is authoritative; scope qualifies file/workspace subjects.
    """Prefer an explicit directory subject; otherwise use the request’s directory scope."""
    return meaning.subject if meaning.subject.kind == "directory" else meaning.scope


def directory_target(meaning: Understanding, context):
    """Resolve known directory references from context without scanning the filesystem."""
    subject = directory_subject(meaning)
    if subject is None or subject.reference == "current":
        return "."
    if subject.reference in ("named", "path"):
        return subject.value
    if subject.reference == "selected":
        return context.get("location", {}).get("resolved_directory") or context.get(
            "conversation", {}
        ).get("discussed_directory")
    return None


def capability_id(value, handbook):
    """Match an explanation target against real capability names and aliases only."""
    if not value:
        return None
    label = value.casefold().strip()
    found = set()
    for item in handbook:
        labels = (
            item["id"],
            item["command"],
            item["command"].removeprefix("searchify "),
            *item.get("aliases", ()),
        )
        if any(
            label == text.casefold()
            or label == text.removeprefix("searchify ").casefold()
            for text in labels
        ):
            found.add(item["id"])
    return next(iter(found)) if len(found) == 1 else None


def answer_or_plan(meaning, context, handbook):
    """Return a complete reply/plan when facts and existing metadata suffice.

    None means the command planner must fill supported arguments from the request.
    Information needs are advisory, never permissions to read or mutate data.
    """
    kind, goal = meaning.subject.kind, meaning.goal
    if meaning.request_type == "unsupported" or goal == "unsupported":
        return Proposal(intent="unsupported")
    if meaning.request_type == "clarification" or goal == "clarify":
        return Proposal(intent="clarification", question=meaning.question)
    if "sync_rule_review" in meaning.information_needed:
        target = (
            directory_target(meaning, context) if directory_subject(meaning) else None
        )
        if not target:
            return Proposal(
                intent="clarification",
                question="Which registered folder should I prepare rules for and sync?",
            )
        return Proposal(
            intent="command", action=action_from_data("sync", {"directory": target})
        )
    if "documentation_files" in meaning.information_needed:
        if "immediate_only" in meaning.limits:
            return Proposal(
                intent="clarification",
                question="Documentation lookup checks names inside documentation folders too. May I check those folders, or should I list only the top level?",
            )
        target = directory_target(meaning, context) or "."
        return Proposal(
            intent="command",
            action=action_from_data(
                "inspect_folder",
                {
                    "directory": target,
                    "documentation": True,
                    "read_contents": "source_evidence" in meaning.information_needed,
                },
            ),
        )
    if "content_review" in meaning.information_needed:
        return Proposal(
            intent="command",
            action=action_from_data(
                "inspect_folder",
                {
                    "directory": directory_target(meaning, context) or ".",
                    "read_contents": True,
                },
            ),
        )
    if "sync_status" in meaning.information_needed and goal != "workflow":
        if kind == "file":
            return Proposal(
                intent="clarification",
                question="I can show saved progress for a whole folder, but cannot yet isolate one file or file type in this check. Would you like the folder totals?",
            )
        target = (
            directory_target(meaning, context) if directory_subject(meaning) else None
        )
        if directory_subject(meaning) is not None and not target:
            return Proposal(
                intent="clarification",
                question="Which folder’s progress should I check? Give its name or path; I won’t substitute workspace-wide totals.",
            )
        arguments = {"offline": True, "scan": False, "recorded": True}
        if target:
            arguments["directory"] = target
        if kind not in ("directory", "workspace"):
            return Proposal(
                intent="clarification",
                question="Which folder should I check? Say its name, its path, or “all my registered folders”.",
            )
        return Proposal(intent="command", action=action_from_data("status", arguments))
    if (
        meaning.limits
        and kind == "directory"
        and goal in ("describe", "list", "explain", "find", "summarize")
    ):
        target = directory_target(meaning, context)
        if target:
            return Proposal(
                intent="command",
                action=action_from_data(
                    "inspect_folder",
                    {
                        "directory": target,
                        "directories_only": "directories_only" in meaning.limits,
                    },
                ),
            )
    if goal == "greet":
        return Proposal(intent="conversation", topic="greeting")
    if kind == "application":
        if goal in ("explain", "describe"):
            return Proposal(intent="conversation", topic="about")
        if goal in ("help", "list", "find"):
            return Proposal(intent="conversation", topic="help")
        return Proposal(intent="unsupported")
    if kind == "capability":
        target = capability_id(meaning.subject.value, handbook)
        if target:
            return Proposal(intent="conversation", topic="capability", target=target)
        name = meaning.subject.value or "that subject"
        return Proposal(
            intent="clarification",
            question=f"Do you mean a folder named {name}, or a Searchify capability? No supported command matches that name.",
        )
    if kind in ("previous_command", "previous_result"):
        return Proposal(
            intent="follow-up",
            topic="previous-command"
            if kind == "previous_command"
            else "previous-result",
        )
    if kind == "file" and (
        meaning.subject.reference in ("selected", "result")
        or "cached_results" in meaning.information_needed
    ):
        return Proposal(
            intent="follow-up",
            topic="location" if goal == "locate" else "explain",
            result=meaning.subject.number,
        )
    if kind == "policy" and goal in ("explain", "describe", "list"):
        if meaning.scope is not None:
            target = directory_target(meaning, context)
            if target:
                return Proposal(
                    intent="command",
                    action=action_from_data("folder_settings", {"directory": target}),
                )
        return Proposal(intent="environment", topic="privacy")
    if kind == "workspace" and goal in ("describe", "explain"):
        return Proposal(intent="environment", topic="status")
    if (
        kind == "workspace"
        and goal == "list"
        and "known_state" in meaning.information_needed
    ):
        return Proposal(intent="environment", topic="directories")
    if kind == "directory" and goal == "locate":
        if meaning.subject.reference == "current":
            return Proposal(intent="environment", topic="cwd")
        if meaning.subject.reference == "selected":
            return Proposal(intent="environment", topic="discussed-directory")
        if meaning.subject.value:
            return Proposal(
                intent="command",
                action=action_from_data(
                    "locate_folder", {"name": meaning.subject.value}
                ),
            )
    if (
        kind == "directory"
        and goal in ("describe", "list", "explain", "find", "summarize")
        and "source_evidence" in meaning.information_needed
    ):
        target = directory_target(meaning, context)
        if target:
            return Proposal(
                intent="command",
                action=action_from_data("importance", {"directory": target}),
            )
    if kind == "directory" and goal in (
        "describe",
        "list",
        "explain",
        "find",
        "summarize",
    ):
        target = directory_target(meaning, context)
        if target:
            return Proposal(
                intent="command",
                action=action_from_data("inspect_folder", {"directory": target}),
            )
        return Proposal(
            intent="clarification",
            question="Which folder do you mean? Give its name, its path, or say “here”.",
        )
    if (
        goal == "find"
        and kind == "file"
        and "directory_metadata" in meaning.information_needed
    ):
        target = directory_target(meaning, context)
        if target:
            return Proposal(
                intent="command",
                action=action_from_data("inspect_folder", {"directory": target}),
            )
        return Proposal(
            intent="clarification",
            question="Which folder should the bounded file listing inspect?",
        )
    if goal == "rank" and kind in ("file", "directory"):
        target = directory_target(meaning, context)
        if target:
            return Proposal(
                intent="command",
                action=action_from_data("importance", {"directory": target}),
            )
        return Proposal(
            intent="clarification",
            question="Which project folder should the importance review inspect?",
        )
    if kind == "file" and goal in ("explain", "describe"):
        return Proposal(
            intent="clarification",
            question="I can explain a previous result or run an approved static review of its project folder. Which would you like?",
        )
    if (
        goal in ("register", "configure", "unregister")
        and kind != "directory"
        and not (goal == "configure" and kind == "policy" and meaning.scope)
    ):
        return Proposal(intent="unsupported")
    return None


def allowed_actions(meaning, handbook):
    """Semantic compatibility is enforced again by trusted code, not just prompts."""
    if "sync_rule_review" in meaning.information_needed:
        return {"sync"}
    if (
        "documentation_files" in meaning.information_needed
        or "content_review" in meaning.information_needed
    ):
        return {"inspect_folder"}
    if (
        meaning.response_mode == "guidance"
        or "conversation_history" in meaning.information_needed
        or "user_name" in meaning.information_needed
    ):
        return set()
    if meaning.request_type in ("unsupported", "clarification") or meaning.goal in (
        "greet",
        "clarify",
        "unsupported",
    ):
        return set()
    if {"sync_status", "live_cloud_status"}.intersection(
        meaning.information_needed
    ) and meaning.goal != "workflow":
        return (
            {"status"} if meaning.subject.kind in ("directory", "workspace") else set()
        )
    if meaning.limits:
        read_goal = meaning.goal in ("describe", "list", "find", "explain", "summarize")
        return (
            {"inspect_folder"}
            if (meaning.subject.kind == "directory" and read_goal)
            or (meaning.subject.kind == "file" and meaning.goal == "find")
            else set()
        )
    kind, goal = meaning.subject.kind, meaning.goal
    if kind in ("application", "capability", "previous_command", "previous_result"):
        return set()
    if meaning.subject.reference in ("result", "selected") and kind == "file":
        return set()
    if goal == "workflow":
        return {item["id"] for item in handbook}
    if kind == "policy":
        return (
            {"configure_folder"}
            if goal == "configure" and meaning.scope
            else {"folder_settings"}
            if meaning.scope and goal in ("describe", "list", "explain")
            else set()
        )
    if kind == "directory" and goal in (
        "describe",
        "list",
        "find",
        "explain",
        "summarize",
    ):
        return (
            {"importance"}
            if "source_evidence" in meaning.information_needed
            else {"inspect_folder"}
        )
    if kind == "file" and goal == "find":
        return (
            {"inspect_folder"}
            if "directory_metadata" in meaning.information_needed
            else {"search"}
        )
    return {item["id"] for item in handbook if goal in item["user_goals"]}
