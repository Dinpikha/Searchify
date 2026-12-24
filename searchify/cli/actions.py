"""Closed command vocabulary: model output is data, never executable shell text."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from searchify.ai.guidance import Guidance
    from searchify.ai.intent import Understanding
import shlex

from searchify.cli.output import literal


class PlanError(ValueError):
    """Messages in this module are safe to display; never include model output."""


@dataclass(frozen=True)
class Field:
    """Describe an assistant argument's type, default, requiredness and bounds.

    This permission subset supplements argparse; adding a native flag does not
    automatically authorize the model to use it.
    """

    kind: type
    default: object = None
    required: bool = False
    choices: tuple = ()
    maximum: int = 1000


TEXT = Field(str, required=True)
FLAG = Field(bool, False)
FIELDS = {
    "importance": {
        "directory": Field(str, "."),
        "limit": Field(int, 5, maximum=20),
        "details": FLAG,
    },
    "inspect_folder": {
        "directory": Field(str, "."),
        "limit": Field(int, 30),
        "directories_only": FLAG,
        "documentation": FLAG,
        "read_contents": FLAG,
    },
    "locate_folder": {
        "name": TEXT,
        "root": Field(str),
        "depth": Field(int, 4, maximum=6),
    },
    "search": {
        "directory": Field(str),
        "query": TEXT,
        "semantic": FLAG,
        "limit": Field(int, 10),
        "details": FLAG,
    },
    "list_folders": {},
    "add_folder": {
        "directory": TEXT,
        "profile": Field(str, "source", choices=("source", "android", "documents")),
        "ai": Field(str, "local-only", choices=("inherit", "local-only")),
    },
    "folder_settings": {"directory": TEXT},
    "configure_folder": {
        "directory": TEXT,
        "ai": Field(str, choices=("inherit", "local-only")),
        "sync": Field(bool),
    },
    "remove_folder": {"directory": TEXT},
    "index": {},
    "status": {
        "live": FLAG,
        "files": FLAG,
        "offline": Field(bool, True),
        "scan": FLAG,
        "directory": Field(str),
        "recorded": FLAG,
    },
    "doctor": {"offline": Field(bool, True), "auth": FLAG},
    "sync": {
        "directory": Field(str),
        "dry_run": FLAG,
        "retry_failed": FLAG,
        "retry_permanent": FLAG,
        "batch_size": Field(int, 5),
    },
    "summarize": {
        "limit": Field(int, 50),
        "retry_failed": FLAG,
        "retry_permanent": FLAG,
    },
    "report": {"history": FLAG, "verbose": FLAG},
    "review": {"save": FLAG},
    "organize": {"save": FLAG},
    "getting_started": {
        "topic": Field(str, "setup", choices=("setup", "privacy", "providers"))
    },
}
DESCRIPTIONS = {
    "importance": "Read selected documentation and Python sources locally, then rank architectural starting points using cited static evidence.",
    "inspect_folder": "Show immediate file/directory names and sizes, with conventional starting-file hints. No contents are read.",
    "locate_folder": "Find folder names in a bounded local search. No files are opened or registered.",
    "search": "Find matching filenames, or search synced descriptions by meaning.",
    "list_folders": "Show the folders registered with Searchify.",
    "add_folder": "Register this folder with the displayed privacy policy. No indexing or sync starts.",
    "folder_settings": "Show this folder’s existing rules.",
    "configure_folder": "Update only the displayed AI/sync rules for this folder.",
    "remove_folder": "Remove local registration and cached metadata. Original files and remote records stay.",
    "index": "Read eligible files locally for hashing and refresh the local file list. No AI or upload.",
    "status": "Read recorded local progress or explicitly verify live cloud metadata without modifying files or synchronized records.",
    "doctor": "Check configuration; network probes or keyring inspection follow the displayed flags.",
    "sync": "Scan registered folders, process eligible changes, and sync derived metadata and descriptions.",
    "summarize": "Process eligible pending file descriptions using the configured AI and database.",
    "report": "Read saved local sync results.",
    "review": "Inspect registered folders for recommendations; original files are not changed.",
    "organize": "Propose an organization plan; no moves, renames or deletions are executed.",
    "getting_started": "Show a read-only setup or privacy guide.",
}
PREFIXES = {
    "importance": ("importance",),
    "inspect_folder": ("inspect",),
    "locate_folder": ("locate",),
    "search": ("search",),
    "list_folders": ("dirs",),
    "add_folder": ("dirs", "add"),
    "folder_settings": ("dirs", "show"),
    "configure_folder": ("dirs", "configure"),
    "remove_folder": ("dirs", "remove"),
    "index": ("index",),
    "status": ("status",),
    "doctor": ("doctor",),
    "sync": ("sync",),
    "summarize": ("summarize",),
    "report": ("report",),
    "review": ("review",),
    "organize": ("organize",),
    "getting_started": ("getting-started",),
}


def checked_text(value, maximum=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise PlanError("Please use a nonempty request of at most 4000 characters.")
    if literal(value) != value:
        raise PlanError(
            "This input contains sensitive values or control characters. Use the provider setup guide rather than pasting credentials."
        )
    return value.strip()


@dataclass(frozen=True)
class Action:
    """Represent a validated operation as immutable argument pairs and argv.

    command is shell-quoted for display only. Execution passes argv directly to
    cli.app.main, never to a shell. Construct through action_from_data so parser
    round-trip and supported-handler checks run before approval.
    """

    name: str
    arguments: tuple[tuple[str, object], ...]
    argv: tuple[str, ...]

    def get(self, key, default=None):
        return dict(self.arguments).get(key, default)

    @property
    def command(self):
        return shlex.join(("searchify", *self.argv))

    @property
    def description(self):
        if self.name == "inspect_folder" and self.get("read_contents"):
            return "Choose and approve bounded local text reading; no AI transmission, upload or source changes."
        if self.name == "sync" and self.get("dry_run"):
            return "Preview sync work without AI, database calls or persisted changes."
        if self.name == "search":
            return (
                "Search synced descriptions by meaning using local query embeddings."
                if self.get("semantic")
                else "Search the local index for matching filenames."
            )
        return DESCRIPTIONS[self.name]


@dataclass(frozen=True)
class Proposal:
    """Carry one conversational decision or a bounded, approval-gated command plan.

    Model-generated fields are recommendations, not executed results. Session
    validation reconstructs commands and trusted guidance before any dispatch.
    """

    action: Action | None = None
    question: str | None = None
    intent: str | None = None
    topic: str | None = None
    target: str | None = None
    result: int | None = None
    reason: str | None = None
    steps: tuple[Action, ...] = ()
    after: str | None = None
    understanding: "Understanding | None" = None
    guidance: "Guidance | None" = None


def action_from_data(name, arguments):
    if (
        not isinstance(name, str)
        or name not in FIELDS
        or not isinstance(arguments, dict)
    ):
        raise PlanError(
            "That plan is not a supported Searchify action. Try one task at a time, or type /help."
        )
    spec = FIELDS[name]
    if set(arguments) - set(spec):
        raise PlanError(
            "The plan contained unsupported options. Nothing was run; please rephrase your request."
        )
    values = {}
    for key, field in spec.items():
        value = arguments.get(key, field.default)
        if value is None:
            if field.required or key in arguments:
                raise PlanError(
                    "The plan is missing a required value. Please specify the folder or search text."
                )
            continue
        if type(value) is not field.kind:
            raise PlanError(
                "The plan contained an invalid option type. Nothing was run."
            )
        if field.kind is str:
            value = checked_text(value)
        if field.choices and value not in field.choices:
            raise PlanError(
                "The plan selected an unsupported setting. Nothing was run."
            )
        if field.kind is int and not 1 <= value <= field.maximum:
            raise PlanError(
                f"The plan selected an out-of-range limit. Use a value between 1 and {field.maximum}."
            )
        values[key] = value
    if name == "status" and values.get("files") and not values.get("live"):
        raise PlanError(
            "Filename-level cloud reconciliation requires a live read; use --live with a folder."
        )
    if name == "status" and values.get("live"):
        if "offline" not in arguments:
            values["offline"] = False
        if values.get("offline") or values.get("recorded") or values.get("scan"):
            raise PlanError(
                "A live cloud check cannot also be offline, recorded-only, or a source scan."
            )
        if not values.get("directory"):
            raise PlanError(
                "Choose a folder for live verification with --directory PATH."
            )
    if values.get("retry_permanent") and not values.get("retry_failed"):
        raise PlanError(
            "Retrying permanent failures requires retry_failed too. Nothing was run."
        )
    if name == "configure_folder" and not {"ai", "sync"}.intersection(values):
        raise PlanError(
            "Specify whether to change this folder’s AI policy or sync setting."
        )
    if name == "doctor" and values.get("auth") and values.get("offline"):
        raise PlanError(
            "Keyring inspection and offline doctor checks must be separate requests."
        )
    argv = list(PREFIXES[name])
    positional = []
    if name == "locate_folder":
        positional.append(values["name"])
    if name == "search":
        positional.append(values["query"])
    if "directory" in values:
        if name in ("status", "search", "sync"):
            argv.append("--directory=" + values["directory"])
        else:
            positional.append(values["directory"])
    for key, value in values.items():
        if key in ("query", "directory", "name"):
            continue
        if key == "scan":
            argv.append("--scan" if value else "--no-scan")
        elif key == "sync":
            argv.extend(("--sync", "on" if value else "off"))
        elif type(value) is bool:
            if value:
                argv.append("--" + key.replace("_", "-"))
        else:
            argv.extend(("--" + key.replace("_", "-"), str(value)))
    if name in ("remove_folder", "importance"):
        # The session's explicit approval replaces the command's second prompt.
        argv.append("--yes")
    if positional:
        # User/model strings beginning with '-' are data, never CLI options.
        argv.extend(("--", *positional))
    from searchify.cli.capabilities import validate_action

    return validate_action(Action(name, tuple(values.items()), tuple(argv)))


TOPICS = {
    "conversation": (
        "greeting",
        "help",
        "about",
        "capability",
        "guidance",
        "personal-name",
    ),
    "environment": ("cwd", "discussed-directory", "directories", "status", "privacy"),
    "follow-up": (
        "explain",
        "location",
        "previous-command",
        "previous-result",
        "conversation-history",
    ),
}
AFTER = ("explain-first", "explain-first-python", "show-python-files")
MAX_STEPS = 3


def proposal_from_data(value):
    if not isinstance(value, dict):
        raise PlanError("The model did not return a valid plan. Nothing was run.")
    # Existing integrations may still supply the original single-action form.
    if set(value) == {"question"}:
        return Proposal(
            question=checked_text(value["question"], maximum=400),
            intent="clarification",
        )
    if set(value) == {"action", "arguments"}:
        return Proposal(
            action=action_from_data(value["action"], value["arguments"]),
            intent="command",
        )
    intent = value.get("intent")
    reason = checked_text(value["reason"], maximum=300) if "reason" in value else None
    if intent == "command":
        if set(value) - {"intent", "action", "arguments", "steps", "after", "reason"}:
            raise PlanError("The plan contained unsupported fields. Nothing was run.")
        after = value.get("after")
        if after is not None and after not in AFTER:
            raise PlanError("That result operation is not supported.")
        if "steps" in value:
            if (
                "action" in value
                or "arguments" in value
                or not isinstance(value["steps"], list)
                or not 1 <= len(value["steps"]) <= MAX_STEPS
            ):
                raise PlanError("Use one plan with at most three sequential commands.")
            actions = []
            for step in value["steps"]:
                if not isinstance(step, dict) or set(step) != {"action", "arguments"}:
                    raise PlanError(
                        "Each step must name one supported command and its arguments."
                    )
                actions.append(action_from_data(step["action"], step["arguments"]))
            return Proposal(
                intent=intent, steps=tuple(actions), after=after, reason=reason
            )
        if not {"action", "arguments"} <= set(value):
            raise PlanError("The command decision is missing its action or arguments.")
        return Proposal(
            action=action_from_data(value["action"], value["arguments"]),
            intent=intent,
            after=after,
            reason=reason,
        )
    if (
        intent == "clarification"
        and set(value) <= {"intent", "question", "reason"}
        and "question" in value
    ):
        return Proposal(
            question=checked_text(value["question"], maximum=400),
            intent=intent,
            reason=reason,
        )
    if intent == "unsupported" and set(value) <= {"intent", "reason"}:
        return Proposal(intent=intent, reason=reason)
    if isinstance(intent, str) and intent in TOPICS:
        if (
            set(value) - {"intent", "topic", "target", "result", "reason"}
            or value.get("topic") not in TOPICS[intent]
        ):
            raise PlanError(
                "The model selected an invalid response type. Nothing was run."
            )
        target = value.get("target")
        if target is not None and (
            intent != "conversation"
            or value["topic"] != "capability"
            or not isinstance(target, str)
            or target not in FIELDS
        ):
            raise PlanError("That command explanation is not supported.")
        number = value.get("result")
        if number is not None and (
            intent != "follow-up" or type(number) is not int or not 1 <= number <= 50
        ):
            raise PlanError("Choose a result number from the latest report.")
        return Proposal(
            intent=intent,
            topic=value["topic"],
            target=target,
            result=number,
            reason=reason,
        )
    raise PlanError(
        "Expected a supported intent or validated command. Nothing was run."
    )


def proposal_schema(allow_steps=True):
    """Constrain local generation; the independent validator remains authoritative."""
    alternatives = []
    for name, fields in FIELDS.items():
        properties = {}
        for key, field in fields.items():
            rule = {
                "type": {str: "string", int: "integer", bool: "boolean"}[field.kind]
            }
            if field.kind is str:
                rule.update(minLength=1, maxLength=4000)
            if field.kind is int:
                rule.update(minimum=1, maximum=field.maximum)
            if field.choices:
                rule["enum"] = list(field.choices)
            properties[key] = rule
        alternatives.append(
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "action": {"const": name},
                    "arguments": {
                        "type": "object",
                        "properties": properties,
                        "additionalProperties": False,
                        "required": [
                            key for key, field in fields.items() if field.required
                        ],
                    },
                },
                "required": ["action", "arguments"],
            }
        )
    commands = list(alternatives)
    alternatives = []
    reason = {"type": "string", "minLength": 1, "maxLength": 300}
    for command in commands:
        properties = dict(
            command["properties"],
            intent={"const": "command"},
            reason=reason,
            after={"enum": list(AFTER)},
        )
        alternatives.append(
            dict(
                command,
                properties=properties,
                required=["intent", "action", "arguments"],
            )
        )
    if allow_steps:
        alternatives.append(
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "intent": {"const": "command"},
                    "steps": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": MAX_STEPS,
                        "items": {"oneOf": commands},
                    },
                    "after": {"enum": list(AFTER)},
                    "reason": reason,
                },
                "required": ["intent", "steps"],
            }
        )
    for intent, topics in TOPICS.items():
        properties = {
            "intent": {"const": intent},
            "topic": {"enum": list(topics)},
            "reason": reason,
        }
        if intent == "conversation":
            properties["target"] = {"enum": list(FIELDS)}
        if intent == "follow-up":
            properties["result"] = {"type": "integer", "minimum": 1, "maximum": 50}
        alternatives.append(
            {
                "type": "object",
                "additionalProperties": False,
                "properties": properties,
                "required": ["intent", "topic"],
            }
        )
    alternatives.append(
        {
            "type": "object",
            "additionalProperties": False,
            "properties": {"intent": {"const": "unsupported"}, "reason": reason},
            "required": ["intent"],
        }
    )
    alternatives.append(
        {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "intent": {"const": "clarification"},
                "question": {"type": "string", "minLength": 1, "maxLength": 400},
                "reason": reason,
            },
            "required": ["intent", "question"],
        }
    )
    return {"oneOf": alternatives}


def explicit_command(text):
    """Support a useful subset of existing CLI syntax inside the session too."""
    try:
        tokens = shlex.split(text)
    except ValueError:
        raise PlanError(
            "That command has an unclosed quote. Please check it and try again."
        ) from None
    if not tokens or tokens[0] != "searchify":
        return None
    import io
    from contextlib import redirect_stderr, redirect_stdout

    from searchify.cli.app import build_parser

    parser, _ = build_parser()
    with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
        try:
            args = parser.parse_args(tokens[1:])
        except SystemExit:
            raise PlanError(
                "That command is incomplete or unsupported here. Type /help, or run it directly in your terminal."
            ) from None
    name = "add_folder" if args.command == "add" else args.command
    if name == "dirs":
        name = {
            None: "list_folders",
            "add": "add_folder",
            "show": "folder_settings",
            "configure": "configure_folder",
            "remove": "remove_folder",
        }.get(args.directory_command)
        if name == "configure_folder" and any(
            getattr(args, key, None) is not None
            for key in ("profile", "include", "exclude", "extensions", "max_size")
        ):
            raise PlanError(
                "This session supports AI and sync rule changes only. Run other folder settings directly in your terminal."
            )
    elif name in ("inspect", "locate"):
        name = {"inspect": "inspect_folder", "locate": "locate_folder"}[name]
    elif name == "getting-started":
        if args.interactive:
            raise PlanError(
                "For a walkthrough inside this session, ask me to add a folder and include its path."
            )
        name = "getting_started"
    if name not in FIELDS:
        raise PlanError(
            "That command is not supported inside this session. Type /help."
        )
    if name in ("review", "organize") and (
        getattr(args, "backup_path", None)
        or getattr(args, "max_files", 50000) != 50000
        or getattr(args, "days", 90) != 90
    ):
        raise PlanError(
            "Use this command directly in your terminal for advanced inspection options."
        )
    if name == "summarize" and getattr(args, "recover_processing", False):
        raise PlanError("Use standalone summarize for the explicit recovery option.")
    from searchify.cli.capabilities import catalog

    native = next(item for item in catalog() if item["action_id"] == name)
    options = tokens[1 : tokens.index("--")] if "--" in tokens else tokens[1:]
    used = {token.partition("=")[0] for token in options}
    for parameter in native["parameters"]:
        if (
            parameter["name"] not in FIELDS[name]
            and parameter["name"] not in ("help", "yes")
            and used.intersection(parameter["flags"])
        ):
            raise PlanError(
                "That option is available in the standalone CLI only. Nothing was run; use searchify help for its syntax."
            )
    values = {
        key: getattr(args, key)
        for key in FIELDS[name]
        if hasattr(args, key) and getattr(args, key) is not None
    }
    if name == "add_folder" and "ai" not in values:
        values["ai"] = "local-only"
    if name == "configure_folder" and "sync" in values:
        values["sync"] = values["sync"] == "on"
    return Proposal(action=action_from_data(name, values))
