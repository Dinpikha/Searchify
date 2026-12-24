"""Authoritative workflow boundaries above the existing argument planner/executor.

Routing happens once per user request (or explicit sequence clause). The argument
model sees only that workflow's capability schema. It can ask a focused question,
but cannot reclassify the request or select a command from another workflow.
"""

import re
from dataclasses import replace

from searchify.ai.intent import Subject, Understanding, prompt_text
from searchify.ai.request_limits import explicit_limits
from searchify.ai.response_style import request_language, requested_format
from searchify.cli.actions import PlanError, Proposal, action_from_data, proposal_schema

ACTIONS = {
    "search": frozenset({"search"}),
    "sync": frozenset({"sync"}),
    "status": frozenset({"status"}),
    "inspect": frozenset({"inspect_folder"}),
    "documentation": frozenset({"inspect_folder"}),
    "other": frozenset(
        {
            "importance",
            "locate_folder",
            "list_folders",
            "add_folder",
            "folder_settings",
            "configure_folder",
            "remove_folder",
            "index",
            "doctor",
            "summarize",
            "report",
            "review",
            "organize",
            "getting_started",
        }
    ),
}


def _directory(raw):
    if not raw or raw == ".":
        return Subject("directory", "current")
    return Subject(
        "directory", "path" if "/" in raw or raw.startswith("~") else "named", raw
    )


def _meaning(route, action, request):
    """Derive an execution record from the fixed workflow and validated arguments."""
    from searchify.cli.capabilities import USER_GOALS

    directory = _directory(action.get("directory")) if action.get("directory") else None
    goal = USER_GOALS[action.name][0]
    subject = directory or Subject("workspace")
    scope = None
    information = ("change_state",)
    mode = "action"
    if action.name == "sync" and action.get("directory") and not action.get("dry_run"):
        information = ("sync_rule_review",)
    if action.name == "search":
        subject, scope, information = Subject("file"), directory, ("indexed_metadata",)
    elif route == "status":
        goal, information, mode = "describe", ("sync_status",), "answer"
    elif route == "documentation":
        goal, subject, scope = (
            "rank" if action.get("read_contents") else "find",
            Subject("file"),
            directory,
        )
        information = (
            ("documentation_files", "source_evidence")
            if action.get("read_contents")
            else ("documentation_files",)
        )
    elif action.name == "inspect_folder":
        goal, subject = "describe", directory or _directory(".")
        information = ("directory_metadata",)
    elif action.name == "importance":
        goal, subject, scope, information = (
            "rank",
            Subject("file"),
            directory,
            ("source_evidence",),
        )
    elif action.name in ("folder_settings", "configure_folder"):
        subject, scope = Subject("policy"), directory
    elif action.name == "locate_folder":
        goal, subject, information = (
            "locate",
            Subject("unknown"),
            ("directory_metadata",),
        )
    elif action.name in ("doctor", "report", "list_folders", "getting_started"):
        information = ("known_state",)
    return Understanding(
        "task",
        goal,
        subject,
        information,
        scope=scope,
        limits=explicit_limits(request),
        response_mode=mode,
        response_format=(requested_format(request)),
    )


class WorkflowPlanner:
    """Constrain argument filling and responses to the route selected by the router."""

    def __init__(self, planner, context, handbook, client=None, command_id=None):
        self.planner, self.context, self.handbook = planner, context, handbook
        self.client, self.command_id = client, command_id

    def plan(self, route, request, exact_clause=False):
        if route == "conversation":
            from searchify.ai.workflow_response import reply

            decision = reply(
                self.planner._generate, request, self.context, self.handbook
            )
            if decision.action or decision.steps:
                raise PlanError(
                    "Conversation cannot execute a command. Nothing was run."
                )
            self.planner.last_trace += (
                "conversation response: " + (decision.topic or decision.intent),
            )
            return decision
        if route == "workflow":
            return self.sequence(request)
        if route == "single":
            allowed = frozenset().union(*ACTIONS.values())
        elif route not in ACTIONS:
            raise PlanError(
                "The router selected an unsupported workflow. Nothing was run."
            )
        else:
            allowed = ACTIONS[route]
        if self.command_id is not None:
            if self.command_id not in allowed:
                raise PlanError(
                    "The selected command does not belong to this workflow."
                )
            allowed = frozenset({self.command_id})
        vocabulary = [c for c in self.handbook if c["id"] in allowed]
        shapes = proposal_schema(allow_steps=False)["oneOf"]
        schema = {
            "oneOf": [
                s
                for s in shapes
                if s["properties"].get("action", {}).get("const") in allowed
                or s["properties"].get("intent", {}).get("const") == "clarification"
            ]
        }
        global_scope = bool(
            re.search(
                r"\b(?:all (?:my |the )?(?:registered )?(?:folders|directories|roots|files)|workspace|overall)\b",
                request_language(request),
            )
        )
        if (route in ("sync", "status") or route == "single") and not global_scope:
            for shape in schema["oneOf"]:
                arguments = shape["properties"].get("arguments")
                if arguments is not None and shape["properties"].get("action", {}).get(
                    "const"
                ) in ("sync", "status"):
                    required = arguments.setdefault("required", [])
                    if "directory" not in required:
                        required.append("directory")
        context = {
            **self.context,
            "workflow_contract": {"route": route, "allowed_actions": sorted(allowed)},
        }
        decision = self.planner._select(
            request,
            context,
            vocabulary,
            schema,
            exact_clause=exact_clause,
            system=prompt_text("workflow_arguments"),
            client=self.client,
        )
        if decision.question:
            self.planner.last_trace += (route + ": focused clarification",)
            return decision
        if (
            decision.steps
            or decision.action is None
            or decision.action.name not in allowed
        ):
            raise PlanError(
                "The argument planner tried to leave its selected workflow. Nothing was run."
            )
        action = decision.action
        values = dict(action.arguments)
        if route == "single":
            route = next(
                name for name, actions in ACTIONS.items() if action.name in actions
            )
            if action.name == "inspect_folder" and action.get("documentation"):
                route = "documentation"
        if route == "status":
            values.update(offline=True, recorded=True, scan=False)
        if route == "documentation":
            values.update(documentation=True, directories_only=False)
        if (
            route == "inspect"
            and action.name == "inspect_folder"
            and (action.get("read_contents") or action.get("documentation"))
        ):
            raise PlanError(
                "The folder-listing workflow cannot read file contents. Nothing was run."
            )
        action = action_from_data(action.name, values)
        if (
            route == "inspect"
            and action.name == "inspect_folder"
            and "immediate_only" not in explicit_limits(request)
            and re.search(
                r"\brecursive(?:ly)?\b|\ball (?:nested )?(?:subfolders|subdirectories)\b|\binclude (?:the |all )?subfolders\b",
                request,
                re.IGNORECASE,
            )
        ):
            return Proposal(
                question="Folder inspection covers one level only. Which subfolder should I inspect, or would you like a separate content-review plan?",
                intent="clarification",
            )
        if (
            route == "sync"
            and not action.get("directory")
            and not re.search(
                r"\ball (?:my |the )?(?:registered )?(?:folders|directories|roots|files)\b",
                request,
                re.IGNORECASE,
            )
        ):
            return Proposal(
                question="Which registered folder should I sync? Say its name, “here”, or “all registered folders”.",
                intent="clarification",
            )
        self.planner.last_trace += (route + " arguments: " + action.name,)
        return replace(
            decision, action=action, understanding=_meaning(route, action, request)
        )

    def sequence(self, request):
        """Route explicit clauses independently; preserve the existing three-step limit."""
        from searchify.ai.command_planner import requested_step_count, sequence_clauses

        count = requested_step_count(request, self.context)
        if count is None or count < 2:
            return Proposal(
                question="Which operations should I run in order? Please name the steps.",
                intent="clarification",
            )
        plans = []
        after = None
        for clause in sequence_clauses(request, self.context):
            route = self.planner._route(clause, self.context)
            if route in ("workflow", "conversation"):
                return Proposal(
                    question="Please separate the executable steps from the explanation you want.",
                    intent="clarification",
                )
            decision = self.plan(route, clause, exact_clause=True)
            if decision.question or decision.action is None:
                return decision
            plans.append(decision.action)
            after = decision.after
        if len(plans) != count:
            raise PlanError(
                "The workflow did not match the requested step count. Nothing was run."
            )
        scope = (
            Subject("directory", "current")
            if re.search(r"\bhere\b", request, re.IGNORECASE)
            else None
        )
        meaning = Understanding(
            "task",
            "workflow",
            Subject("workspace"),
            ("change_state",),
            scope=scope,
            limits=explicit_limits(request),
            response_mode="action",
        )
        return Proposal(
            intent="command", steps=tuple(plans), after=after, understanding=meaning
        )
