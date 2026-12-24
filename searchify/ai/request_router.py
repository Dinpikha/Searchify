"""Authoritative local workflow classification; argument filling cannot change the route."""

import json

from searchify.ai.intent import prompt_text
from searchify.cli.actions import PlanError

ROUTES = (
    "search",
    "sync",
    "status",
    "inspect",
    "documentation",
    "conversation",
    "other",
    "workflow",
)


class RequestRouter:
    """Keep the small model's job narrow instead of asking it to construct commands."""

    def __init__(self, generate):
        self.generate = generate

    def route(self, request, context):
        """Return one validated workflow, never arguments or approval.

        Only bounded reference context is supplied. The selected handler receives
        the original request and a restricted capability schema. It may clarify
        missing arguments, but cannot silently choose another workflow.
        """
        conversation = context.get("conversation", {})
        prompt = json.dumps(
            {
                "context": {
                    "current_directory": context.get("location", {}).get(
                        "working_directory"
                    ),
                    "selected_directory": conversation.get("discussed_directory"),
                    "selected_file": conversation.get("selected_file"),
                    "previous_operation": conversation.get("previous_result_coverage"),
                    "pending_question": conversation.get("pending_clarification"),
                    "recent_turns": conversation.get("history", [])[-2:],
                },
                "current_request": request,
            }
        )
        schema = {
            "type": "object",
            "additionalProperties": False,
            "properties": {"route": {"enum": list(ROUTES)}},
            "required": ["route"],
        }
        result = self.generate(schema, prompt_text("routing"), prompt)
        if set(result) != {"route"} or result["route"] not in ROUTES:
            raise PlanError(
                "The local router returned an invalid workflow. Nothing was run."
            )
        return result["route"]
