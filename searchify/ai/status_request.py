"""Resolve evidence freshness and folder scope independently of model arguments.

These are small access-policy facets, not a phrase catalog or another planner.
Explicit live reads may not be downgraded to history, and contradictory access
instructions may not be resolved by guessing which permission the user meant.
"""

import os
import re
from pathlib import Path

from searchify.ai.intent import Subject, Understanding
from searchify.ai.request_limits import progress_question
from searchify.ai.response_style import request_language, requested_format
from searchify.cli.actions import PlanError, Proposal, action_from_data


def asks_for_filenames(request):
    """Name/list questions about synced files require evidence for those identities."""
    text = request_language(request)
    return bool(
        re.search(
            r"\b(?:which|name|list|show|tell me about)\b.*\bfiles\b|\bfile ?names\b",
            text,
        )
    )


def evidence_mode(request):
    """Return live/recorded/conflict for a status request, otherwise None."""
    text = request_language(request)
    if re.search(r"\bhow (?:do|can|should|to|would)\b", text) or re.match(
        r"^(?:(?:can|could|would) you (?:please )?)?(?:please )?(?:explain\b|what does\b)",
        text,
    ):
        return None  # Explaining a cloud operation is not consent to contact it.
    cloud = bool(re.search(r"\b(cloud|supabase|remote)\b", text)) or bool(
        re.search(r"\bdatabase\b", text) and not re.search(r"\b(local|sqlite)\b", text)
    )
    live = cloud and bool(
        re.search(
            r"\b(live|actually|actual|current|now|verify|verification)\b|\bcheck\b.*\b(cloud|supabase|remote|database)\b",
            text,
        )
    )
    if asks_for_filenames(request) and (
        (cloud and re.search(r"\b(?:saved|stored|synced|uploaded)\b", text))
        or (
            re.search(r"\b(?:synced|uploaded)\b", text)
            and not re.search(r"\b(?:local|locally|sqlite|recorded|history)\b", text)
        )
    ):
        live = True
    offline = bool(
        re.search(
            r"\boffline\b|\brecorded\b|\bwithout (?:connecting|network|internet)\b|\b(?:don't|do not|no)\s+(?:connect|network|internet)\b",
            text,
        )
    )
    # A request to start sync is an action, even though sync mentions the cloud.
    if re.search(
        r"(?:^|\bthen\b|[;?!])\s*(?:(?:please|now)\s+|(?:can|could|would) you\s+)?(?:sync|upload|register|index|start|run)\b",
        text,
    ):
        return None
    from searchify.ai.status_components import requirements

    components = requirements(request)
    if components and components.requires_network and not offline:
        live = True
    if live and offline:
        return "conflict"
    if live:
        return "live"
    if components:
        return "recorded"
    if re.search(r"\b(local|sqlite)\b", text) and re.search(
        r"\b(check|show|status|counts|records)\b", text
    ):
        return "recorded"
    if progress_question(request) or (
        cloud
        and re.search(r"\b(saved|stored|uploaded|synced|backup|backed up)\b", text)
    ):
        return "recorded"
    return None


def _path(value, cwd):
    from searchify.core.directory_discovery import SKIP

    raw = Path(value).expanduser()
    raw = raw if raw.is_absolute() else Path(cwd) / raw
    if any(
        (part.startswith(".") and part not in (".", "..")) or part in SKIP
        for part in raw.parts
    ):
        raise PlanError(
            "That is a hidden or protected path. No directory or cloud check was started."
        )
    if any(parent.is_symlink() for parent in (raw, *raw.parents)):
        raise PlanError(
            "This path contains a symbolic link. Give the original folder path; I won't follow or substitute it."
        )
    return str(Path(os.path.abspath(raw)))


def resolve_scope(request, context):
    """Use explicit paths/current references and known names; never model-picked paths.

    No filesystem traversal occurs here. Ambiguity is carried to the existing
    DirectoryContext choice mechanism, which also enforces protected/link policy.
    """
    from searchify.cli.location import HERE, folder_name

    location = context.get("location", {})
    conversation = context.get("conversation", {})
    cwd = location.get("working_directory") or str(Path.cwd())
    selected = conversation.get("discussed_directory") or location.get(
        "resolved_directory"
    )
    continuation = conversation.get("conversation_context", {}).get("resolution", {})
    if continuation.get("kind") == "workflow" and continuation.get("folder"):
        return Subject("directory", "path", _path(continuation["folder"], cwd)), None

    reply_path = request.strip().strip("\"'")
    if conversation.get("pending_clarification") and reply_path.startswith(
        ("/", "~/", "./", "../")
    ):
        # A clarification can be a complete path with spaces, without shell
        # quoting: it is path data, never an executable command string.
        return Subject("directory", "path", _path(reply_path, cwd)), None
    # Exclusion globs describe rules, not absolute filesystem targets. A slash
    # inside **/cache/** must not become a different directory scope.
    scope_text = re.sub(r"(?<!\S)\S*\*\S*", " ", request)
    paths = re.findall(
        r'["\']((?:/|~/|\./|\.\./)[^"\']+)["\']|(?<!\w)((?:/|~/|\./|\.\./)[^\s,;?!]+)',
        scope_text,
    )
    explicit = list(dict.fromkeys(_path(a or b, cwd) for a, b in paths))
    if len(explicit) > 1:
        return None, "Which one folder should I check? Please give its full path."
    if explicit:
        return Subject("directory", "path", explicit[0]), None
    structured = conversation.get("conversation_context", {})
    reference = structured.get("resolution", {})
    if re.search(
        r"\b(those|these)(?: synced)? files\b", request, re.IGNORECASE
    ) and reference.get("paths"):
        folder = reference.get("folder") or structured.get("active_folder")
        if folder and all(
            Path(path).is_relative_to(folder) for path in reference["paths"]
        ):
            return Subject("directory", "path", _path(folder, cwd)), None
    if re.search(
        r"\b(it|that file|this file|those files)\b", request, re.IGNORECASE
    ) and not re.search(r"\b(folder|directory)\b", request, re.IGNORECASE):
        selected_file = conversation.get("selected_file")
        results = conversation.get("results", [])
        if selected_file:
            return Subject(
                "directory", "path", str(Path(_path(selected_file, cwd)).parent)
            ), None
        if len(results) > 1:
            return (
                None,
                "Which suggested file do you mean? Choose a result number before cloud verification.",
            )
        if len(results) == 1:
            return Subject(
                "directory", "path", str(Path(_path(results[0]["path"], cwd)).parent)
            ), None
    if HERE.search(request):
        return Subject("directory", "path", _path(cwd, cwd)), None
    if re.search(r"\bother (?:folder|directory)\b", request, re.IGNORECASE):
        return None, "Which other folder do you mean? Give its name or full path."
    name = folder_name(request)
    known = [cwd, *(row["path"] for row in context.get("folders", []))]
    if selected:
        known.append(selected)
    if not name:
        mentioned = {
            Path(p).name
            for p in known
            if re.search(
                r"(?<!\w)" + re.escape(Path(p).name) + r"(?!\w)", request, re.IGNORECASE
            )
        }
        if len(mentioned) == 1:
            name = mentioned.pop()
    if not name:
        named = re.search(
            r"\b(?:for|under|inside|about)\s+(?:(?:my|the)\s+)?([\w.-]+)",
            request,
            re.IGNORECASE,
        )
        if named and named.group(1).casefold() not in {
            "this",
            "that",
            "it",
            "cloud",
            "folder",
            "directory",
            "files",
        }:
            name = named.group(1)
    if name:
        candidates = list(
            dict.fromkeys(
                _path(p, cwd)
                for p in known
                if Path(p).name.casefold() == name.casefold()
            )
        )
        if len(candidates) == 1 and not context.get("folders_omitted"):
            return Subject("directory", "path", candidates[0]), None
        return Subject("directory", "named", name), None
    if selected:
        return Subject("directory", "path", _path(selected, cwd)), None
    return Subject("directory", "path", _path(cwd, cwd)), None


def status_proposal(request, context):
    """Build a closed read-only operation from trusted scope and evidence requirements."""
    mode = evidence_mode(request)
    scope_request = request
    pending = context.get("conversation", {}).get("pending_clarification") or {}
    previous_mode = evidence_mode(pending.get("request", ""))
    if previous_mode is None and re.search(
        r"\bother (?:folder|directory)\b", pending.get("request", ""), re.IGNORECASE
    ):
        observations = context.get("conversation", {}).get("status_evidence", [])
        if observations:
            previous_mode = (
                "live"
                if observations[-1].get("source") == "live cloud observation"
                else "recorded"
            )
    if (
        mode is None
        and previous_mode in ("live", "recorded")
        and re.search(r"(?:^|[\"'\s])(?:/|~/|\./|\.\./)", request)
    ):
        mode = previous_mode
    if (
        mode is None
        and previous_mode == "conflict"
        and request.strip().casefold()
        in {"offline", "local", "recorded", "live", "cloud"}
    ):
        mode = "live" if request.strip().casefold() in {"live", "cloud"} else "recorded"
        scope_request = pending["request"]
    if mode is None:
        text = request_language(request)
        if re.fullmatch(
            r"(?:what about|and) (?:the )?other (?:folder|directory)[.!? ]*", text
        ):
            return Proposal(
                intent="clarification",
                question="Which other folder do you mean? Give its name or full path.",
            )
        if (
            re.search(r"\bsaved\b", text)
            and re.search(r"\b(folder|directory|files|it|everything)\b", text)
            and not re.search(r"\b(where|find|locate)\b", text)
            and not re.search(
                r"\b(cloud|database|supabase|local|indexed|registered)\b", text
            )
        ):
            return Proposal(
                intent="clarification",
                question="Do you mean registered in Searchify, indexed locally, or synced to the cloud?",
            )
        if re.fullmatch(
            r"(?:please )?check (?:my|these|the) files[.!? ]*", text
        ) or re.search(r"\bwhat(?:'s| is) happening\b", text):
            return Proposal(
                intent="clarification",
                question="Would you like me to find files, show saved indexing/sync progress, or verify the live cloud database?",
            )
        return None
    if mode == "conflict":
        return Proposal(
            intent="clarification",
            question="A live cloud check needs a network connection. Should I check the cloud, or show saved local records while staying offline?",
        )
    if re.search(r"\b[\w-]+\.[a-zA-Z0-9]{1,8}\b", request) and not re.search(
        r"(?:/|~/|\./)", request
    ):
        return Proposal(
            intent="clarification",
            question="Status verification currently covers folders, not an individual file. Which folder should I check without discarding your file-specific question?",
        )
    target, question = resolve_scope(scope_request, context)
    if question:
        return Proposal(intent="clarification", question=question)
    style = requested_format(request)
    meaning = Understanding(
        "question",
        "describe",
        target,
        ("live_cloud_status" if mode == "live" else "sync_status",),
        response_mode="answer",
        response_format=style,
    )
    values = {
        "directory": target.value,
        "scan": False,
        "offline": mode != "live",
        "recorded": mode != "live",
    }
    if mode == "live":
        values["live"] = True
        values["files"] = (
            bool(
                re.search(
                    r"\b(those|these)(?: synced)? files\b", request, re.IGNORECASE
                )
                and context.get("conversation", {})
                .get("conversation_context", {})
                .get("resolution", {})
                .get("paths")
            )
            or asks_for_filenames(request)
            or bool(
                re.search(
                    r"\b(it|that file|this file|those files)\b", request, re.IGNORECASE
                )
                and context.get("conversation", {}).get("selected_file")
            )
        )
    return Proposal(
        intent="command",
        action=action_from_data("status", values),
        understanding=meaning,
    )
