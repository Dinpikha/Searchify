"""Local-only intent -> validated command data. Never reads source contents."""

import difflib
import json
import re
from dataclasses import replace

from searchify.ai.intent import IntentInterpreter, prompt_text
from searchify.ai.intent_planning import allowed_actions, answer_or_plan
from searchify.ai.providers import RoleClient
from searchify.cli.actions import (
    PlanError,
    Proposal,
    action_from_data,
    checked_text,
    proposal_from_data,
    proposal_schema,
)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate response field.")
        result[key] = value
    return result


OPERATION_WORDS = r"\b(register|add|index|search|find|inspect|sync|summarize|review|organize|locate)\b"


def _sequence_source(request, context):
    pending = context.get("conversation", {}).get("pending_clarification") or {}
    reply = request.strip(" \"'").casefold()
    path_reply = reply.startswith(("/", "~/", "./", "../")) or reply in (
        "here",
        "this folder",
        "this directory",
        "current directory",
    )
    return pending["request"] if pending.get("request") and path_reply else request


def _mask_literals(text):
    literals = {}
    prefix = "__searchify_literal_"
    while prefix in text:
        prefix += "_"

    def save(match):
        key = prefix + str(len(literals)) + "__"
        literals[key] = match[0]
        return key

    return re.sub(r"([\"']).*?\1", save, text), literals


def sequence_requested(request, context):
    """Sequential execution needs an explicit user request, not model initiative."""
    text, _ = _mask_literals(_sequence_source(request, context))
    if re.search(
        r"\b(then|followed by|afterwards|after that)\b|;", text, re.IGNORECASE
    ):
        return True
    verbs = re.findall(OPERATION_WORDS, text, re.IGNORECASE)
    return bool(
        re.search(r"\b(and|next)\b|,\s+", text, re.IGNORECASE) and len(verbs) >= 2
    )


def sequence_clauses(request, context):
    text, literals = _mask_literals(_sequence_source(request, context))
    parts = re.split(
        r"\b(?:then|followed by|afterwards|after that|and)\b|;|,\s+",
        text,
        flags=re.IGNORECASE,
    )
    result = []
    for part in parts:
        part = re.sub(
            r"^(first|second|third|next|finally)[,: ]+",
            "",
            part.strip(" ,"),
            flags=re.IGNORECASE,
        )
        if not part or re.match(
            r"(?:please )?(?:explain|describe|why|where is)\b", part, re.IGNORECASE
        ):
            continue
        for marker, original in literals.items():
            part = part.replace(marker, original)
        result.append(part)
    return result


def requested_step_count(request, context):
    if not sequence_requested(request, context):
        return None
    count = max(1, len(sequence_clauses(request, context)))
    if count > 3:
        raise PlanError(
            "A plan supports at most three commands. Split this request into smaller sequences."
        )
    return count


def language_hint(request, capabilities):
    """Optional spelling aid from real capability examples; never rewrites argv."""
    text = " ".join(
        " ".join((item["command"], item["purpose"], *item["examples"]))
        for item in capabilities
    )
    words = set(re.findall(r"[a-z]+", text.casefold()))
    correction_text = " ".join(
        " ".join(
            (*item["examples"], item["command"].split()[-1], item["purpose"].split()[0])
        )
        for item in capabilities
    )
    corrections = set(re.findall(r"[a-z]+", correction_text.casefold()))
    masked, literals = _mask_literals(request)
    pieces = []
    for token in masked.split():
        match = re.fullmatch(r"([A-Za-z]{3,16})([?!,;]*)", token)
        if match and match[1].casefold() not in words:
            matches = difflib.get_close_matches(
                match[1].casefold(), sorted(corrections), n=2, cutoff=0.75
            )
            if matches and (
                len(matches) == 1
                or difflib.SequenceMatcher(
                    None, match[1].casefold(), matches[0]
                ).ratio()
                > difflib.SequenceMatcher(None, match[1].casefold(), matches[1]).ratio()
            ):
                token = matches[0] + match[2]
        pieces.append(token)
    hint = " ".join(pieces)
    for marker, original in literals.items():
        hint = hint.replace(marker, original)
    return hint


class CommandPlanner:
    def __init__(self, client=None):
        self.client = client if client is not None else RoleClient("command-planning")

    def propose(self, request: str, context: dict):
        request = checked_text(request)
        from searchify.cli.capabilities import planner_capabilities

        vocabulary = planner_capabilities()
        prompt = json.dumps(
            {
                "capabilities": vocabulary,
                "workspace": context,
                "request": request,
                "spelling_hint": language_hint(request, vocabulary),
            }
        )
        if len(prompt) > 60000:
            raise PlanError(
                "The planning context is too large. Start a narrower request; nothing was run."
            )
        full_schema = proposal_schema(allow_steps=False)
        command_shapes = [
            shape
            for shape in full_schema["oneOf"]
            if shape["properties"].get("intent", {}).get("const") == "command"
        ]
        meaning = IntentInterpreter(self._generate).interpret(
            request, context, vocabulary, language_hint(request, vocabulary)
        )
        if "user_name" in meaning.information_needed:
            return Proposal(
                intent="conversation",
                topic="personal-name",
                understanding=replace(meaning, response_mode="answer"),
            )
        if "conversation_history" in meaning.information_needed:
            return Proposal(
                intent="follow-up",
                topic="conversation-history",
                understanding=replace(meaning, response_mode="answer"),
            )
        unsupported_recursive_overview = (
            meaning.requested_depth == "recursive"
            and meaning.subject.kind == "directory"
            and meaning.goal in ("describe", "list", "explain", "summarize")
            and "sync_status" not in meaning.information_needed
        )
        if meaning.response_mode == "guidance" or unsupported_recursive_overview:
            from searchify.ai.guidance import compose

            meaning = replace(meaning, response_mode="guidance")
            advice = compose(self._generate, request, meaning, context, vocabulary)
            return Proposal(
                intent="conversation",
                topic="guidance",
                guidance=advice,
                understanding=meaning,
            )
        expected_steps = requested_step_count(request, context)
        direct = answer_or_plan(meaning, context, vocabulary)
        preferred = None
        if (
            direct is not None
            and direct.action is not None
            and re.search(
                r"\d|\b(top|first|limit|details|profile|semantic|save)\b|--",
                request,
                re.IGNORECASE,
            )
        ):
            preferred = direct.action.name
            direct = None  # Preserve requested options through the existing planner.
        if direct is not None:
            return replace(
                self._result_view(direct, request, vocabulary), understanding=meaning
            )
        terminal_shapes = [
            shape
            for shape in full_schema["oneOf"]
            if shape["properties"].get("intent", {}).get("const") == "clarification"
        ]
        selection_schema = {"oneOf": command_shapes + terminal_shapes}
        if expected_steps and expected_steps > 1:
            plans = []
            final_after = None
            for number, clause in enumerate(sequence_clauses(request, context), 1):
                decision = self._select(
                    clause,
                    context,
                    vocabulary,
                    selection_schema,
                    plans,
                    exact_clause=True,
                    understanding=meaning,
                )
                if decision.intent != "command":
                    return replace(decision, understanding=meaning)
                if decision.after and number != expected_steps:
                    raise PlanError(
                        "Ask for an intermediate result explanation separately; this sequence has not run."
                    )
                plans.append(decision.action)
                final_after = decision.after
            return Proposal(
                intent="command",
                steps=tuple(plans),
                after=final_after,
                understanding=meaning,
            )
        candidates = (
            [preferred] if preferred else list(allowed_actions(meaning, vocabulary))
        )
        if not candidates:
            return Proposal(intent="unsupported", understanding=meaning)
        if len(candidates) == 1:
            from searchify.cli.actions import FIELDS, action_from_data

            if not FIELDS[candidates[0]]:
                return Proposal(
                    intent="command",
                    action=action_from_data(candidates[0], {}),
                    understanding=meaning,
                )
        selection_schema = {
            "oneOf": [
                shape
                for shape in selection_schema["oneOf"]
                if shape["properties"].get("intent", {}).get("const") == "clarification"
                or shape["properties"].get("action", {}).get("const") in candidates
            ]
        }
        return replace(
            self._select(
                request, context, vocabulary, selection_schema, understanding=meaning
            ),
            understanding=meaning,
        )

    def _select(
        self,
        request,
        context,
        vocabulary,
        schema,
        planned=(),
        exact_clause=False,
        understanding=None,
    ):
        if exact_clause:
            # An explicitly named CLI operation must not become a repetition of
            # another step. Derive unambiguous verbs from existing registry data.
            words = re.findall(r"[a-z]+", language_hint(request, vocabulary).casefold())
            while words and words[0] in ("please", "plz"):
                words.pop(0)
            candidates = [
                item["id"]
                for item in vocabulary
                if words
                and (
                    words[0] == item["command"].split()[-1]
                    or words[0] == item["purpose"].split()[0].casefold()
                )
            ]
            if len(candidates) == 1:
                schema = {
                    "oneOf": [
                        shape
                        for shape in schema["oneOf"]
                        if shape["properties"].get("intent", {}).get("const")
                        == "clarification"
                        or shape["properties"].get("action", {}).get("const")
                        == candidates[0]
                    ]
                }
        prompt = json.dumps(
            {
                "capabilities": vocabulary,
                "workspace": context,
                "prior_planned_steps": [
                    {"action": action.name, "arguments": dict(action.arguments)}
                    for action in planned
                ],
                "plan_state": "not executed; each step will require approval and fresh checks",
                "user_understanding": understanding.data() if understanding else None,
                "request": request,
                "spelling_hint": language_hint(request, vocabulary),
            }
        )
        value = self._generate(schema, prompt_text("planner"), prompt)
        decision = self._decision(value, False)
        if decision.intent not in ("command", "clarification"):
            raise PlanError(
                "The command stage returned a non-command decision. Nothing was run."
            )
        return self._result_view(decision, request, vocabulary)

    @staticmethod
    def _result_view(decision, request, vocabulary):
        # These operations only present already-approved results; they cannot
        # introduce commands, source reads or inference. The model chooses the
        # actual capability, Python keeps requested result filtering consistent.
        if decision.after or decision.intent != "command":
            return decision
        action = decision.steps[-1] if decision.steps else decision.action
        hint = language_hint(request, vocabulary).casefold()
        python_files = bool(
            re.search(r"\bpython (files?|modules?)\b|(?<!\w)\.py\b", hint)
        )
        if action.name == "inspect_folder" and python_files:
            return replace(decision, after="show-python-files")
        if action.name == "importance" and python_files:
            if action.get("limit") == 5 and not re.search(r"\d", request):
                values = dict(action.arguments)
                values["limit"] = 20
                decision = replace(
                    decision, action=action_from_data("importance", values)
                )
            return replace(decision, after="explain-first-python")
        if action.name == "importance" and re.search(
            r"\b(explain|describe)\b|what.*does", hint
        ):
            return replace(decision, after="explain-first")
        return decision

    def _generate(self, schema, system, prompt):
        if len(prompt) > 60000:
            raise PlanError("The planning context is too large. Nothing was run.")
        response = self.client.post(
            "/api/generate",
            {
                "model": self.client.model_name,
                "stream": False,
                "format": schema,
                "system": system,
                "prompt": prompt,
                "options": {"temperature": 0, "num_ctx": 16384, "num_predict": 1536},
            },
        )
        if not isinstance(response, dict):
            raise PlanError(
                "The local model returned an invalid response. Nothing was run."
            )
        if response.get("done") is not True or response.get("done_reason") == "length":
            raise PlanError(
                "The model did not finish its plan. Nothing was run; please try again."
            )
        raw = response.get("response")
        if not isinstance(raw, str) or len(raw) > 16384:
            raise PlanError("The model returned an invalid plan. Nothing was run.")
        try:
            value = json.loads(raw, object_pairs_hook=_unique_object)
        except (ValueError, RecursionError):
            raise PlanError(
                "The model did not return valid command data. Nothing was run; please rephrase."
            ) from None
        if not isinstance(value, dict):
            raise PlanError(
                "The model did not return a decision object. Nothing was run."
            )
        return value

    @staticmethod
    def _decision(value, allow_steps, expected_steps=None):
        decision = proposal_from_data(value)
        if decision.steps and not allow_steps:
            raise PlanError(
                "The model proposed extra commands that were not requested. Nothing was run; ask for one task or an explicit sequence."
            )
        if expected_steps and decision.intent == "command":
            count = len(decision.steps) if decision.steps else 1
            if count != expected_steps:
                raise PlanError(
                    "The proposed plan omitted or added a requested step. Nothing was run; use one task or an explicit sequence."
                )
        return decision
