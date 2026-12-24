"""Chat lifecycle UI: IDs, summary-only carryover and explicit save consent."""

import sqlite3
from uuid import uuid4

from searchify.cli import output
from searchify.services.chat_history import (
    ChatPolicy,
    ChatSummaryStore,
    database_path,
    render_summary,
)


def resources():
    """Resolve the local summary store and validated context budget without creating stored history."""
    from searchify.cli.workspace import local_paths
    from searchify.config.settings import settings

    db, _ = local_paths()
    return ChatSummaryStore(database_path(db)), ChatPolicy.from_settings(settings)


def start(args, memory, store, policy):
    """Assign the chat ID and load bounded summary context without restoring old approvals."""
    fresh = getattr(args, "fresh", False)
    resume = getattr(args, "resume", None)
    records = [] if fresh else store.chain(resume)
    if resume and not records:
        raise ValueError("That saved chat ID was not found. Use searchify chat --list.")
    memory.chat_id = records[0]["chat_id"] if resume else str(uuid4())
    memory.parent_chat_id = (
        (records[0]["parent_chat_id"] if resume else records[0]["chat_id"])
        if records
        else None
    )
    memory.saved_chats = records
    memory.chat_policy = policy
    if records:
        from searchify.cli.conversation import FileReference
        from searchify.core.review_evidence import restore

        # Historical references restore context, never pending execution or consent.
        restored = []
        for item in records[0]["summary"].get("review_refs", []):
            path, evidence = restore(item)
            restored.append(
                FileReference(
                    path,
                    "content-review",
                    tuple(c.reason for c in evidence.citations),
                    evidence,
                )
            )
        memory.review_files = tuple(restored)
        memory.review_selected = next(
            (
                ref
                for ref in restored
                if ref.path == records[0]["summary"].get("selected_file")
            ),
            None,
        )
        if restored:
            memory.directory = restored[0].review.root
    if records and records[0]["summary"].get("search_context"):
        from searchify.cli.conversation import FileReference
        from searchify.cli.presentation import Report

        historical = records[0]["summary"]["search_context"]
        refs = tuple(
            FileReference(item["path"], item["kind"]) for item in historical["files"]
        )
        memory.search_report = Report(
            "HISTORICAL SEARCH",
            (
                ("Recorded outcome", historical.get("outcome", "historical")),
                ("Current availability", "Unverified after restart"),
            ),
            (),
            (),
            (),
            (
                "Saved reference metadata only; descriptions and current availability were not retained or verified.",
            ),
            (),
            None,
            references=refs,
            coverage=(
                ("operation", "search"),
                ("search_mode", historical["mode"]),
                ("retrieval_state", "historical"),
                ("folder", historical.get("scope") or ""),
            ),
        )
        memory.files = refs
        memory.selected_file = next(
            (
                ref
                for ref in refs
                if ref.path == records[0]["summary"].get("selected_file")
            ),
            None,
        )
    if records:
        memory.restore_structured_context(
            records[0]["summary"].get("conversation_context"),
            records[0].get("updated_at"),
        )
    if resume:
        memory.digest.seed(records[0]["summary"])
    if records:
        output.line("Loaded a saved conversation summary.")


def _read_exit_choice():
    """Keep continue, explicit save and no-save exit as separate user choices."""
    return (
        output.prompt(
            "Continue chatting [c] · save summary and exit [s] · exit without saving [Enter]: "
        )
        .strip()
        .lower()
    )


def finish(memory, store):
    """Save only after explicit consent; a failed save leaves the current chat available."""
    while True:
        try:
            choice = _read_exit_choice()
        except EOFError:
            choice = ""
        except KeyboardInterrupt:
            output.line("Exit cancelled. You’re still in this chat.")
            return False
        if choice in ("c", "continue"):
            output.line("Continuing this chat.")
            return False
        if choice in ("", "d", "discard", "n", "no"):
            output.line("Goodbye. No new chat summary was saved.")
            return True
        if choice in ("s", "save"):
            return save_summary(memory, store)
        output.line(
            "Choose c to continue, s to save, or press Enter to exit without saving."
        )


def list_saved(store):
    """List saved summary IDs through the store’s read-only interface."""
    rows = store.list()
    if not rows:
        output.line("No saved chat summaries. Exit a chat and choose s to save one.")
    else:
        output.table("SAVED CHAT SUMMARIES", ("Chat ID", "Last saved"), rows)
        output.line("Continue with: searchify chat --resume CHAT_ID")


def save_summary(memory, store):
    """Persist only after explicit save intent; acknowledge without dumping history."""
    try:
        summary = memory.digest.snapshot(memory, memory.chat_policy.summary_chars)
        store.save(
            memory.chat_id,
            memory.parent_chat_id,
            summary,
            memory.chat_policy.summary_chars,
        )
    except (sqlite3.Error, OSError, ValueError):
        output.line(
            "The summary could not be saved. This chat is still open; try again or exit without saving."
        )
        return False
    memory.saved_chats = [
        {
            "chat_id": memory.chat_id,
            "parent_chat_id": memory.parent_chat_id,
            "summary": summary,
        }
    ]
    output.line("Conversation summary saved locally.")
    return True


def summary_request(request, memory, store):
    """Return handled/exit flags; explicit save-and-exit needs no second consent."""
    import re

    text = " ".join(request.casefold().strip().rstrip(".!?").split())
    if re.fullmatch(
        r"(?:please )?(?:show|view)(?: me)? (?:the )?(?:saved|conversation|chat) summary",
        text,
    ):
        if memory.saved_chats:
            output.line(render_summary(memory.saved_chats[0]["summary"]))
        else:
            output.line(
                "There is no saved summary loaded. Save this chat first or resume a saved chat."
            )
        return True, False
    if re.fullmatch(
        r"(?:please )?(?:save (?:and exit|(?:(?:this|the) )?(?:summary|conversation|chat)(?: summary)?(?: and exit)?)|remember this chat)",
        text,
    ):
        saved = save_summary(memory, store)
        return True, saved and "exit" in text
    return False, False
