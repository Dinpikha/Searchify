"""Parser-derived CLI catalog plus explicit assistant safety/semantic metadata.

argparse owns syntax; actions.FIELDS is the intentionally smaller permission set.
Unknown CLI changes fail closed rather than silently enabling an assistant option.
"""

import argparse
import io
from contextlib import redirect_stderr, redirect_stdout

from searchify.cli.actions import DESCRIPTIONS, FIELDS, PREFIXES, PlanError

# Existing compatibility alias; execution still normalizes through actions.py.
ALIASES = {("add",): "add_folder"}

EXAMPLES = {
    "importance": (
        "Which files matter most here?",
        "Find the most important Python file and explain it.",
    ),
    "inspect_folder": ("Show files in this folder.", "Can u find python files here?"),
    "locate_folder": ("Where is my projects folder?",),
    "search": ("Find invoice files.", "Search synced descriptions for billing logic."),
    "list_folders": ("Which folders have I registered?",),
    "add_folder": ("Add ~/Documents with local-only AI.",),
    "folder_settings": ("Show this registered folder’s rules.",),
    "configure_folder": ("Keep this folder local-only.",),
    "remove_folder": ("Unregister this folder; keep originals.",),
    "index": ("Refresh my local file list.",),
    "status": (
        "Check indexing status.",
        "Check the live cloud database for this folder.",
    ),
    "doctor": ("Check provider configuration offline.",),
    "sync": ("Preview a sync.",),
    "summarize": ("Process pending descriptions.",),
    "report": ("Show the last sync report.",),
    "review": ("Review clutter without cleanup.",),
    "organize": ("Suggest an organization plan.",),
    "getting_started": ("How do I set up Searchify?",),
}
USER_GOALS = {
    "importance": ("rank",),
    "inspect_folder": ("describe", "list"),
    "locate_folder": ("locate",),
    "search": ("find",),
    "list_folders": ("list",),
    "folder_settings": ("describe",),
    "add_folder": ("register",),
    "configure_folder": ("configure",),
    "remove_folder": ("unregister",),
    "index": ("refresh",),
    "status": ("describe",),
    "doctor": ("diagnose",),
    "sync": ("sync",),
    "summarize": ("summarize",),
    "report": ("report",),
    "review": ("review",),
    "organize": ("organize",),
    "getting_started": ("help",),
}

LIMITATIONS = {
    "importance": "Bounded static Python/docs review; not business importance or full behavior analysis. No AI/source upload.",
    "inspect_folder": "Default immediate entries only; directories_only lists subfolders. documentation=true finds root documentation names and files inside docs/doc/documentation up to 3 levels, capped at 2000 entries; names only by default. read_contents=true opens interactive choices (all bounded candidates, particular folders/files, or no reading), then a separate approval for local text review (80 files, 32 KiB/file, 512 KiB total); excludes PDFs and binary content.",
    "locate_folder": "Bounded name-only directory discovery, not a whole-computer scan; excludes protected/hidden paths and links.",
    "search": "Eligible registered roots, restricted to directory and descendants when directory is supplied; filename substrings by default, saved descriptions with semantic=true. Semantic directory filtering applies to the returned candidate set and can miss in-scope matches. No date/extension flags.",
    "index": "ALL registered roots. Hashes source files locally; no AI/upload.",
    "sync": "Processes eligible descendants for ALL registered roots by default, or one exact registered directory when directory is supplied. Nested roots remain separate. Non-preview sync uses AI and persists derived metadata remotely; it is not a recursive folder paragraph. Assistant forces AI local even if global cloud opt-in exists.",
    "summarize": "ALL registered roots; derived records go to configured Supabase. Assistant forces AI local.",
    "remove_folder": "Deletes local registration/cache only; NEVER original files or remote records.",
    "configure_folder": "Assistant exposes AI/sync only; other valid CLI rule flags require standalone use.",
    "review": "Recommendations only; may read candidate bytes to verify duplicates. save explicitly writes a local report.",
    "organize": "Proposals only; no moves/renames/deletes. save explicitly writes a local plan.",
    "doctor": "offline skips probes; auth inspects keyring and cannot be combined with offline.",
    "getting_started": "Assistant uses read-only guides, never nested interactive onboarding.",
    "status": "With directory/recorded: historical local counts, never a live cloud claim. With live=true and a directory: read-only owner-scoped cloud metadata comparison using an existing unexpired cached session; requires offline=false, recorded=false, scan=false. Source text, summary bodies and vector values are never read. Interactive authentication recovery is offered only after separate consent; non-interactive runs never prompt or refresh. Bounded paginated reads are not an atomic snapshot. Otherwise: existing workspace health behavior.",
}


GUIDANCE_FACTS = {
    "status": {
        "evidence": "Recorded status reads local processing history. Live status separately checks visible owner-scoped cloud file, summary and embedding metadata; neither operation uploads original files.",
        "counts": "Files, summary rows, embedding rows and processing attempts are different units. Historical completion can differ from current cloud presence because records changed, access is restricted, processing is concurrent, or the local inventory is stale.",
        "registration": "A child folder can be covered by a registered parent without a separate registration. Nested registered roots retain separate sync ownership.",
        "live": "Live verification requires a network connection and an existing valid cached cloud session. It never substitutes offline counts. In a terminal it can offer one consented session refresh/sign-in and retry; non-interactive checks never authenticate.",
    },
    "inspect_folder": {
        "overview": "The folder overview supports one level only; a recursive overview is not currently available.",
        "subfolder": "You can choose a particular subfolder for another approved overview of its immediate contents.",
    },
    "sync": {
        "content_summaries": "For AI descriptions of file contents, sync can process eligible files inside registered subfolders according to their rules. It covers all registered folders, uses local AI here and saves descriptions and search data to the database. That needs a separate plan and approval.",
    },
    "summarize": {
        "scope": "The pending-description command processes files already queued across the registered workspace. It cannot be restricted to a chosen folder.",
    },
    "list_folders": {
        "scope": "The folder list shows folders added to the workspace, not all subfolders on the computer.",
    },
}


def effects(name):
    return {
        "reads": "configuration/metadata; keyring only with auth; service probes unless offline"
        if name == "doctor"
        else "workspace metadata; explicit live owner-scoped cloud metadata/cached session, or optional health scan/probes"
        if name == "status"
        else "metadata by default; bounded eligible local text with read_contents=true after scope selection and approval"
        if name == "inspect_folder"
        else "eligible source bytes"
        if name in ("importance", "index", "sync", "summarize", "review")
        else "metadata/derived records",
        "writes": (
            "authentication session and target-bound keyring only after separate consent; no file/index/summary/vector writes"
            if name == "status"
            else "local registration/rules"
            if name in ("add_folder", "configure_folder")
            else "local metadata"
            if name == "index"
            else "derived local/remote records (except sync dry-run)"
            if name in ("sync", "summarize")
            else "local artifact only when save=true"
            if name in ("review", "organize")
            else "none"
        ),
        "deletes": "local registration/cache only"
        if name == "remove_folder"
        else "none",
        "modifies_original_files": False,
    }


def _parameters(page):
    result = []
    for item in page._actions:
        if isinstance(item, argparse._SubParsersAction):
            continue
        kind = (
            "boolean"
            if isinstance(item, (argparse._StoreTrueAction, argparse._StoreFalseAction))
            else "integer"
            if getattr(item.type, "__name__", "")
            in ("int", "positive_int", "result_limit")
            else "string"
        )
        result.append(
            {
                "name": item.dest,
                "flags": list(item.option_strings),
                "type": kind,
                "required": item.required,
                "nargs": item.nargs,
                "default": item.default
                if isinstance(item.default, (str, int, bool, type(None)))
                else None,
                "choices": list(item.choices) if item.choices is not None else None,
                "repeatable": isinstance(item, argparse._AppendAction),
                "help": item.help or "",
            }
        )
    merged = {}
    for item in result:
        if item["name"] in merged:
            prior = merged[item["name"]]
            prior["flags"].extend(item["flags"])
            prior["help"] += " " + item["help"]
        else:
            merged[item["name"]] = item
    return list(merged.values())


def _parser_pages():
    from searchify.cli.app import build_parser

    parser, _ = build_parser()
    pages = {}

    def visit(page, prefix):
        # These private parser instances produce model data and versioned docs,
        # not terminal help. Python 3.14+ may otherwise inject ANSI styles when
        # stdout is a TTY or colour is forced by the environment.
        if hasattr(page, "color"):
            page.color = False
        pages[prefix] = page
        for action in page._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, child in action.choices.items():
                    visit(child, (*prefix, name))

    visit(parser, ())
    return parser, pages


def catalog():
    """Every actual page/argument, including standalone-only flags and aliases."""
    _, pages = _parser_pages()
    by_prefix = {prefix: name for name, prefix in PREFIXES.items()}
    result = []
    for prefix, page in pages.items():
        name = by_prefix.get(prefix) or ALIASES.get(prefix)
        result.append(
            {
                "command": " ".join(("searchify", *prefix)),
                "syntax": " ".join(page.format_usage().removeprefix("usage: ").split()),
                "purpose": page.description
                or (DESCRIPTIONS.get(name, "") if name else ""),
                "action_id": name,
                "assistant_supported": name is not None,
                "canonical": name is not None and prefix == PREFIXES[name],
                "parameters": _parameters(page),
                "effects": effects(name)
                if name
                else {
                    "reads": "help/session metadata",
                    "writes": "none directly",
                    "deletes": "none",
                    "modifies_original_files": False,
                },
                "confirmation": {
                    "assistant": "always" if name else "not an assistant action",
                    "standalone": "prompt unless --yes"
                    if name in ("importance", "remove_folder")
                    else "see command semantics",
                },
            }
        )
    return result


def planner_capabilities():
    result = []
    entries = catalog()
    registered = {entry["action_id"] for entry in entries if entry["canonical"]}
    if registered != set(FIELDS):
        raise PlanError(
            "The assistant registry is out of sync with registered CLI commands. Nothing was run."
        )
    for entry in entries:
        name = entry["action_id"]
        if not entry["canonical"]:
            continue
        parameters = {item["name"]: item for item in entry["parameters"]}
        arguments = {}
        for key, field in FIELDS[name].items():
            if key not in parameters:
                raise PlanError(
                    "The command registry is out of sync with the CLI. Nothing can run until it is corrected."
                )
            native = parameters[key]
            # Sync's on/off CLI enum deliberately maps to the assistant's boolean.
            if (
                field.choices
                and native["choices"] is not None
                and not set(field.choices).issubset(native["choices"])
            ):
                raise PlanError("The command choices changed. Nothing was run.")
            arguments[key] = {
                "type": field.kind.__name__,
                "required": field.required,
                "default": field.default,
                "cli_default": native["default"],
                "flags": native["flags"],
                "choices": list(field.choices),
                "help": native["help"],
            }
            if field.kind is int:
                arguments[key]["range"] = [1, field.maximum]
        result.append(
            {
                "id": name,
                "command": entry["command"],
                "aliases": [
                    row["command"]
                    for row in entries
                    if row["action_id"] == name and not row["canonical"]
                ],
                "syntax": entry["syntax"],
                "standalone_only_options": [
                    item["name"]
                    for item in entry["parameters"]
                    if item["name"] not in FIELDS[name]
                    and item["name"] not in ("help", "yes")
                ],
                "purpose": DESCRIPTIONS[name],
                "guidance_facts": GUIDANCE_FACTS.get(name, {}),
                "user_goals": USER_GOALS[name],
                "arguments": arguments,
                "effects": effects(name),
                "requires_confirmation": True,
                "examples": EXAMPLES[name],
                "limitations": LIMITATIONS.get(
                    name, "Uses existing registration and privacy rules."
                ),
                "prerequisites": (
                    "Registered roots and configured Supabase; local Ollama for processing/semantic search."
                    if name in ("sync", "summarize")
                    else "Existing index; semantic mode additionally needs synced summaries, local embeddings and Supabase."
                    if name == "search"
                    else "An existing permitted folder."
                    if name
                    in ("importance", "inspect_folder", "add_folder", "locate_folder")
                    else "An existing registered root."
                    if name in ("folder_settings", "configure_folder", "remove_folder")
                    else "See current workspace state."
                ),
            }
        )
    return result


def validate_action(action):
    """Validate immutable argv against the CURRENT parser, without invoking handlers."""
    parser, pages = _parser_pages()
    page = pages.get(PREFIXES[action.name])
    if page is None:
        raise PlanError("This command is no longer registered. Nothing was run.")
    with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
        try:
            args = parser.parse_args(list(action.argv))
        except SystemExit:
            raise PlanError(
                "The generated options do not match the current CLI. Nothing was run."
            ) from None
    if getattr(args, "handler", None) != page.get_default("handler"):
        raise PlanError("The command did not resolve to its registered handler.")
    for key, value in action.arguments:
        expected = ("on" if value else "off") if key == "sync" else value
        if not hasattr(args, key) or getattr(args, key) != expected:
            raise PlanError(
                "The generated command arguments did not round-trip through the CLI."
            )
    return action


def render_handbook():
    """Reviewable documentation generated from the runtime capability registry."""
    lines = [
        "# Searchify assistant command handbook",
        "",
        "Generated by `searchify.cli.capabilities.render_handbook()`. The actual argparse",
        "parser owns syntax; the assistant permission subset owns allowed arguments.",
        "Every execution requires approval. This document grants no permissions.",
        "",
    ]
    for item in planner_capabilities():
        lines.extend(
            [
                f"## {item['id']}",
                "",
                f"`{item['syntax']}`",
                "",
                item["purpose"],
                "",
                "Assistant arguments:",
            ]
        )
        for name, field in item["arguments"].items():
            lines.append(
                f"- `{name}`: {field['type']}; required={field['required']}; default={field['default']}; choices={field['choices']}. {field['help']}"
            )
        if not item["arguments"]:
            lines.append("- None.")
        if item.get("guidance_facts"):
            lines.extend(["", "Verified explanation facts:"])
            lines.extend("- " + text for text in item["guidance_facts"].values())
        lines.extend(
            [
                "",
                f"Effects: {item['effects']}",
                "",
                f"Prerequisites: {item['prerequisites']}",
                "",
                f"Limitations: {item['limitations']}",
                "",
                "Examples: " + " / ".join(item["examples"]),
                "",
                "Standalone-only options: "
                + ", ".join(item["standalone_only_options"]),
                "",
            ]
        )
    return "\n".join(line.rstrip() for line in lines).rstrip() + "\n"
