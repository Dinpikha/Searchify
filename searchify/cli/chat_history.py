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
    from searchify.cli.workspace import local_paths
    from searchify.config.settings import settings

    db, _ = local_paths()
    return ChatSummaryStore(database_path(db)), ChatPolicy.from_settings(settings)


def start(args, memory, store, policy):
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
    if resume:
        memory.digest.seed(records[0]["summary"])
    output.line("Chat: " + memory.chat_id)
    if records:
        output.line(
            "Loaded saved summary context from chat "
            + records[0]["chat_id"]
            + ". Actions still need approval."
        )
    output.line("History uses summaries only. Saving is optional.")


def _read_exit_choice():
    return (
        input(
            "Continue chatting [c] · save summary and exit [s] · exit without saving [Enter]: "
        )
        .strip()
        .lower()
    )


def finish(memory, store):
    while True:
        try:
            choice = _read_exit_choice()
        except EOFError:
            choice = ""
        except KeyboardInterrupt:
            output.line("Exit cancelled. You’re still in this chat.")
            return False
        if choice in ("c", "continue"):
            output.line("Continuing chat " + memory.chat_id + ".")
            return False
        if choice in ("", "d", "discard", "n", "no"):
            output.line("Goodbye. No new chat summary was saved.")
            return True
        if choice in ("s", "save"):
            try:
                summary = memory.digest.snapshot(
                    memory, memory.chat_policy.summary_chars
                )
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
            output.heading("CHAT SUMMARY SAVED LOCALLY")
            output.line(render_summary(summary))
            output.line("Resume with: searchify chat --resume " + memory.chat_id)
            return True
        output.line(
            "Choose c to continue, s to save, or press Enter to exit without saving."
        )


def list_saved(store):
    rows = store.list()
    if not rows:
        output.line("No saved chat summaries. Exit a chat and choose s to save one.")
    else:
        output.table("SAVED CHAT SUMMARIES", ("Chat ID", "Last saved"), rows)
        output.line("Continue with: searchify chat --resume CHAT_ID")
