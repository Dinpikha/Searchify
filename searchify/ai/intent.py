"""User meaning, independent of CLI operations. The interpreter has no executor."""

import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from importlib.resources import files

from searchify.cli.actions import PlanError, checked_text

REQUEST_TYPES = ("conversation", "question", "task", "clarification", "unsupported")
GOALS = (
    "greet",
    "help",
    "explain",
    "describe",
    "list",
    "find",
    "rank",
    "locate",
    "register",
    "configure",
    "unregister",
    "refresh",
    "sync",
    "summarize",
    "diagnose",
    "report",
    "review",
    "organize",
    "workflow",
    "clarify",
    "unsupported",
)
SUBJECTS = (
    "application",
    "capability",
    "directory",
    "file",
    "workspace",
    "policy",
    "previous_command",
    "previous_result",
    "unknown",
)
REFERENCES = ("none", "current", "named", "path", "selected", "result")
INFORMATION = (
    "none",
    "known_state",
    "sync_status",
    "live_cloud_status",
    "sync_rule_review",
    "capability_docs",
    "directory_metadata",
    "documentation_files",
    "content_review",
    "indexed_metadata",
    "source_evidence",
    "cached_results",
    "conversation_history",
    "user_name",
    "change_state",
    "missing_input",
)


def prompt_text(name):
    """Load only the bundled, allowlisted planning instruction files."""
    if name not in (
        "intent",
        "planner",
        "routing",
        "interpretation",
        "workflow_arguments",
    ):
        raise PlanError("Unknown planning instructions.")
    return (
        files("searchify.ai")
        .joinpath("prompts", name + ".md")
        .read_text(encoding="utf-8")
    )


@dataclass(frozen=True)
class Subject:
    """Represent a schema-validated entity reference such as cwd, path or result number."""

    kind: str
    reference: str = "none"
    value: str | None = None
    number: int | None = None

    def data(self):
        """Serialize the typed value while omitting optional fields that were not supplied."""
        return {key: value for key, value in asdict(self).items() if value is not None}


@dataclass(frozen=True)
class Understanding:
    """Carry interpreted intent, scope, format and access restrictions into planning.

    These fields guide compatible capability selection; they are not proof of
    user authorization or observed file contents. Deterministic checks enforce
    supported actions and current restrictions before dispatch.
    """

    request_type: str
    goal: str
    subject: Subject
    information_needed: tuple[str, ...]
    scope: Subject | None = None
    question: str | None = None
    limits: tuple[str, ...] = ()
    response_format: str = "auto"
    response_mode: str = "auto"
    requested_depth: str = "unspecified"

    def data(self):
        """Serialize the typed value while omitting optional fields that were not supplied."""
        value = {
            "request_type": self.request_type,
            "goal": self.goal,
            "subject": self.subject.data(),
            "information_needed": list(self.information_needed),
        }
        if self.response_mode != "auto":
            value["response_mode"] = self.response_mode
        if self.requested_depth != "unspecified":
            value["requested_depth"] = self.requested_depth
        if self.response_format != "auto":
            value["response_format"] = self.response_format
        if self.limits:
            value["limits"] = list(self.limits)
        if self.scope:
            value["scope"] = self.scope.data()
        if self.question:
            value["question"] = self.question
        return value

    @property
    def summary(self):
        """Build a short display label from validated goal and subject information."""
        if self.goal == "workflow":
            return "Carry out the requested steps in order"
        label = self.subject.value or (
            "the current folder"
            if self.subject.reference == "current"
            else self.subject.kind.replace("_", " ")
        )
        noun = self.subject.kind + " " if self.subject.value else ""
        if self.scope:
            label += " in " + (self.scope.value or "the current folder")
        return f"{self.goal.capitalize()} {noun}{label}"


def _subject(value, scope=False):
    """Validate reference types and require the fields appropriate to each subject shape."""
    if (
        not isinstance(value, dict)
        or set(value) - {"kind", "reference", "value", "number"}
        or not {"kind", "reference"} <= set(value)
    ):
        raise PlanError("The interpreter returned an invalid subject.")
    if value["kind"] not in SUBJECTS or value["reference"] not in REFERENCES:
        raise PlanError("The interpreter returned an unknown subject or reference.")
    name = checked_text(value["value"], maximum=1000) if "value" in value else None
    number = value.get("number")
    if value["reference"] in ("named", "path") and name is None:
        raise PlanError("A named subject requires a name or path.")
    if name is not None and value["reference"] not in ("named", "path"):
        raise PlanError("The subject name does not match its reference type.")
    if value["reference"] == "result":
        if value["kind"] != "file" or type(number) is not int or not 1 <= number <= 50:
            raise PlanError("A file result reference requires a number from 1–50.")
    elif number is not None:
        raise PlanError("Only a result reference can have a result number.")
    if scope and (
        value["kind"] != "directory"
        or value["reference"] not in ("current", "named", "path", "selected")
    ):
        raise PlanError("A directory scope must identify a directory.")
    return Subject(value["kind"], value["reference"], name, number)


def understanding_from_data(value):
    """Reject unknown intent fields and construct the typed interpretation used by planning."""
    required = {"request_type", "goal", "subject", "information_needed"}
    if (
        not isinstance(value, dict)
        or not required <= set(value)
        or set(value)
        - required
        - {
            "scope",
            "question",
            "limits",
            "response_format",
            "response_mode",
            "requested_depth",
        }
    ):
        raise PlanError("Expected user meaning, not a command or executable plan.")
    if value["request_type"] not in REQUEST_TYPES or value["goal"] not in GOALS:
        raise PlanError("The interpreter returned an unknown request type or goal.")
    needed = value["information_needed"]
    if (
        not isinstance(needed, list)
        or not 1 <= len(needed) <= 3
        or any(type(item) is not str or item not in INFORMATION for item in needed)
        or len(set(needed)) != len(needed)
    ):
        raise PlanError("The interpreter returned invalid information needs.")
    from searchify.ai.request_limits import LIMITS

    limits = value.get("limits", [])
    if (
        not isinstance(limits, list)
        or any(type(item) is not str or item not in LIMITS for item in limits)
        or len(limits) != len(set(limits))
    ):
        raise PlanError("The interpreter returned invalid read limits.")
    from searchify.ai.response_style import FORMATS

    response_format = value.get("response_format", "auto")
    if response_format not in FORMATS:
        raise PlanError("The interpreter returned an unsupported response format.")
    response_mode = value.get("response_mode", "auto")
    requested_depth = value.get("requested_depth", "unspecified")
    if response_mode not in (
        "auto",
        "answer",
        "guidance",
        "action",
    ) or requested_depth not in ("unspecified", "immediate", "recursive"):
        raise PlanError(
            "The interpreter returned an invalid response mode or requested depth."
        )
    subject = _subject(value["subject"])
    scope = _subject(value["scope"], scope=True) if "scope" in value else None
    question = (
        checked_text(value["question"], maximum=400) if "question" in value else None
    )
    if (
        value["goal"] == "clarify" or value["request_type"] == "clarification"
    ) and not question:
        raise PlanError(
            "I couldn’t understand that request clearly. Could you rephrase it? Nothing was run."
        )
    if question and value["goal"] != "clarify":
        raise PlanError("Only a clarification can ask for missing information.")
    if "none" in needed and len(needed) > 1:
        raise PlanError(
            "No information needed cannot be combined with acquisition needs."
        )
    if value["request_type"] == "conversation" and value["goal"] not in (
        "greet",
        "help",
        "describe",
        "explain",
    ):
        raise PlanError(
            "A conversational request cannot authorize a state-changing goal."
        )
    if "missing_input" in needed and value["goal"] != "clarify":
        raise PlanError("Missing input requires a clarification goal.")
    if (
        "capability_docs" in needed
        and subject.kind
        not in (
            "application",
            "capability",
        )
        and response_mode != "guidance"
    ):
        raise PlanError("Command documentation cannot describe filesystem contents.")
    if value["goal"] == "rank" and subject.kind not in ("file", "directory"):
        raise PlanError("Importance analysis needs a file or directory subject.")
    return Understanding(
        value["request_type"],
        value["goal"],
        subject,
        tuple(needed),
        scope,
        question,
        tuple(limits),
        response_format,
        response_mode,
        requested_depth,
    )


def understanding_schema():
    """Generate the closed interpretation schema supplied to local structured inference."""

    def shape(references, kinds=SUBJECTS, extra=None):
        """Build one strict subject variant without permitting additional model-generated fields."""
        properties = {
            "kind": {"enum": list(kinds)},
            "reference": {"enum": list(references)},
        }
        properties.update(extra or {})
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": properties,
            "required": list(properties),
        }

    named = {"value": {"type": "string", "minLength": 1, "maxLength": 1000}}
    subject = {
        "oneOf": [
            shape(("none", "current", "selected")),
            shape(("named", "path"), extra=named),
            shape(
                ("result",),
                ("file",),
                {"number": {"type": "integer", "minimum": 1, "maximum": 50}},
            ),
        ]
    }
    scope = {
        "oneOf": [
            shape(("current", "selected"), ("directory",)),
            shape(("named", "path"), ("directory",), named),
        ]
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "request_type": {"enum": list(REQUEST_TYPES)},
            "goal": {"enum": list(GOALS)},
            "subject": subject,
            "scope": scope,
            "response_mode": {"enum": ["answer", "guidance", "action"]},
            "requested_depth": {"enum": ["unspecified", "immediate", "recursive"]},
            "response_format": {"enum": ["auto", "paragraph", "bullets", "table"]},
            "limits": {
                "type": "array",
                "uniqueItems": True,
                "maxItems": 3,
                "items": {"enum": ["immediate_only", "no_content", "directories_only"]},
            },
            "information_needed": {
                "type": "array",
                "minItems": 1,
                "maxItems": 3,
                "uniqueItems": True,
                "items": {"enum": list(INFORMATION)},
            },
            "question": {"type": "string", "minLength": 1, "maxLength": 400},
        },
        "required": [
            "request_type",
            "goal",
            "subject",
            "information_needed",
            "response_mode",
            "requested_depth",
        ],
    }


class IntentInterpreter:
    """Turn local structured inference into typed meaning with deterministic guards.

    The injected generator makes unit tests independent of a model runtime.
    Malformed output fails validation; current explicit restrictions and format
    requests are applied after inference rather than delegated entirely to it.
    """

    def __init__(self, generate: Callable[[dict, str, str], dict]):
        """Inject structured generation so interpretation can be tested without a running model."""
        self.generate = generate

    def interpret(self, request, context, handbook, spelling_hint):
        """Interpret the current turn, then apply deterministic presentation and access-limit checks."""
        prompt = json.dumps(
            {
                "application": "Searchify, a local-first file companion",
                "capabilities": [
                    {
                        "id": item["id"],
                        "purpose": item["purpose"],
                        "limitations": item["limitations"],
                    }
                    for item in handbook
                ],
                "workspace": context,
                "request": request,
                "spelling_hint": spelling_hint,
            }
        )
        from dataclasses import replace

        from searchify.ai.request_limits import LIMITS, explicit_limits

        meaning = understanding_from_data(
            self.generate(
                understanding_schema(),
                prompt_text("intent"),
                prompt,
            )
        )
        from searchify.ai.response_style import requested_format

        if (
            meaning.request_type == "task"
            and meaning.goal
            in ("sync", "summarize", "register", "configure", "unregister", "refresh")
            and "sync_status" in meaning.information_needed
        ):
            meaning = replace(meaning, information_needed=("change_state",))
        if (
            "sync_status" in meaning.information_needed
            and meaning.response_format == "auto"
        ):
            meaning = replace(meaning, response_format="paragraph")
        explicit = set(explicit_limits(request))
        # Content/depth limits remain conservative. Folder-only is a selection
        # filter, not read authorization: history cannot silently hide files.
        limits = (set(meaning.limits) - {"directories_only"}) | explicit
        meaning = replace(
            meaning,
            limits=tuple(item for item in LIMITS if item in limits),
            response_format=requested_format(request)
            if requested_format(request) != "auto"
            else meaning.response_format,
        )
        if (
            explicit
            and meaning.subject.kind == "directory"
            and meaning.request_type not in ("clarification", "unsupported")
            and meaning.goal == "sync"
            and re.search(
                r"\b(inspect|list|show|overview|summary|summari[sz]e|tell)\b",
                request,
                re.IGNORECASE,
            )
        ):
            meaning = replace(
                meaning, goal="list", information_needed=("directory_metadata",)
            )
        return meaning
