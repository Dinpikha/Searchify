"""Explicit ownership of short replies at the chat-turn boundary.

Execution confirmations consume input synchronously inside the trusted executor.
A bare yes in the outer chat loop therefore cannot approve or resume a command.
Only an outstanding clarification or the specific name-recall consent owns it.
"""

from dataclasses import dataclass

YES = frozenset({"y", "yes", "yes please", "sure", "okay", "ok"})
NO = frozenset({"n", "no", "cancel", "never mind", "nevermind"})


@dataclass(frozen=True)
class Reply:
    consumed: bool = False
    message: str | None = None
    cancelled: bool = False


def resolve_reply(request, memory):
    """Resolve acknowledgements from pending state, never from an old command."""
    value = request.casefold().strip().rstrip(".!?")
    if value not in YES | NO:
        return Reply()
    if (
        memory.pending_name_recall
        and memory.pending is None
        and value in YES | {"n", "no"}
    ):
        return Reply()  # The existing secure recall handler owns this consent.
    if value in NO:
        memory.pending_review = None
        memory.conversation_context.pending_confirmation = None
        memory.conversation_context.authorized_scopes = []
        if (
            memory.workflow is None or memory.workflow.state == "completed"
        ) and memory.conversation_context.suspended_workflow:
            memory.conversation_context.suspended_workflow.state = "cancelled"
        if memory.workflow and memory.workflow.get("state") != "completed":
            memory.workflow["state"] = "cancelled"
        memory.pending = None
        memory.pending_name_recall = False
        return Reply(True, "Cancelled. No further operation will run.", True)
    if memory.pending:
        if memory.pending.historical:
            return Reply(
                True,
                "That question is historical. Restate the task or ask to resume it; a saved yes cannot approve execution.",
            )
        if memory.pending.get("reply_kind") == "yes-no":
            return Reply()  # Interpret the answer; execution still needs approval.
        return Reply(True, "I still need an answer to: " + memory.pending["question"])
    return Reply(
        True,
        "There’s nothing waiting for approval. Tell me what you’d like to do next.",
    )
