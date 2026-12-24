"""Opt-in local chat summaries, rolling notes and bounded reference-only context."""

import json
import os
import re
import sqlite3
from collections import deque
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from searchify.cli.output import literal

VERSION = 1
HARD_LIMIT = 16000
LIST_FIELDS = ("topics", "outcomes", "directories", "restrictions")


def canonical_id(value):
    """Validate chat identifiers before using them in queries or resume links."""
    if type(value) is not str:
        raise ValueError("Invalid chat ID.")
    return str(UUID(value))


def database_path(workspace_db):
    """Keep optional chat summaries in a separate SQLite file beside the workspace database."""
    path = Path(workspace_db).expanduser().absolute()
    return path.with_name(path.name + ".chats.sqlite")


@dataclass(frozen=True)
class ChatPolicy:
    """Validate serialized-character budgets for session context and saved summaries.

    These limits count JSON characters, not model tokens. Summary detail may be
    omitted to fit; current critical paths must remain intact or context fails.
    """

    context_chars: int = 12000
    summary_chars: int = 6000

    def __post_init__(self):
        """Reject invalid or inconsistent context and summary character budgets centrally."""
        if (
            type(self.context_chars) is not int
            or type(self.summary_chars) is not int
            or not 6000 <= self.context_chars <= 24000
            or not 2000 <= self.summary_chars <= 12000
            or self.summary_chars > self.context_chars - 2000
        ):
            raise ValueError("Invalid chat context/summary character budgets.")

    @classmethod
    def from_settings(cls, settings):
        """Validate configured character limits before creating the session’s memory policy."""
        try:
            context = int(settings.CHAT_CONTEXT_CHARS)
            summary = int(settings.CHAT_SUMMARY_CHARS)
        except (ValueError, TypeError):
            raise ValueError(
                "Chat context and summary budgets must be integers."
            ) from None
        if (
            not 6000 <= context <= 24000
            or not 2000 <= summary <= 12000
            or summary > context - 2000
        ):
            raise ValueError(
                "Chat context must be 6000–24000 characters; summary 2000–12000, leaving at least 2000 for recent context."
            )
        return cls(context, summary)


def clean(value, size=300):
    """Redact credential-like values and terminal controls before bounding stored display text."""
    text = literal(value)
    text = re.sub(
        r"(?i)\b(password|token|api[_ -]?key|secret|credential)\s*(?::|=|\bis\b)\s*[\"']?[^\s,;]+",
        r"\1=[redacted]",
        text,
    )
    text = " ".join(text.split())
    return text if len(text) <= size else text[: size - 1] + "…"


def encoded(value):
    """Use one stable JSON encoding for reproducible serialized-character budget checks."""
    return json.dumps(value, ensure_ascii=True, sort_keys=True)


def validate_summary(value):
    """Enforce the versioned summary-only schema and redact accepted strings again."""
    keys = {
        "version",
        "topics",
        "outcomes",
        "directories",
        "restrictions",
        "work",
        "pending_question",
        "selected_file",
        "turn_count",
        "omitted_items",
    }
    if (
        not isinstance(value, dict)
        or not keys
        <= set(value)
        <= keys | {"review_refs", "search_context", "conversation_context"}
        or type(value["version"]) is not int
        or value["version"] != VERSION
    ):
        raise ValueError("Unsupported chat summary format.")
    result = {"version": VERSION}
    for key in LIST_FIELDS:
        items = value[key]
        if (
            not isinstance(items, list)
            or len(items) > 64
            or any(type(item) is not str or len(item) > 4096 for item in items)
        ):
            raise ValueError("Invalid summary notes.")
        result[key] = [
            clean(item, 4096 if key == "directories" else 300) for item in items
        ]
    work = value["work"]
    if not isinstance(work, list) or len(work) > 32:
        raise ValueError("Invalid recorded work.")
    result["work"] = []
    for item in work:
        if (
            not isinstance(item, dict)
            or set(item) != {"command", "directory", "exit_code", "verified"}
            or type(item["command"]) is not str
            or type(item["exit_code"]) is not int
            or type(item["verified"]) is not bool
            or not (item["directory"] is None or type(item["directory"]) is str)
        ):
            raise ValueError("Invalid recorded work.")
        result["work"].append(
            {
                "command": clean(item["command"], 80),
                "directory": clean(item["directory"], 4096)
                if item["directory"]
                else None,
                "exit_code": item["exit_code"],
                "verified": item["verified"],
            }
        )
    for key in ("pending_question", "selected_file"):
        if value[key] is not None and type(value[key]) is not str:
            raise ValueError("Invalid summary reference.")
        result[key] = clean(value[key], 4096) if value[key] else None
    for key in ("turn_count", "omitted_items"):
        if type(value[key]) is not int or value[key] < 0:
            raise ValueError("Invalid summary counters.")
        result[key] = value[key]
    if "review_refs" in value:
        from searchify.core.review_evidence import record, restore

        refs = value["review_refs"]
        if not isinstance(refs, list) or len(refs) > 5:
            raise ValueError("Invalid saved review references.")
        result["review_refs"] = []
        for ref in refs:
            path, evidence = restore(ref)
            if literal(path) != path or literal(evidence.root) != evidence.root:
                raise ValueError("Sensitive or unsafe saved review path.")
            result["review_refs"].append(record(path, evidence))
    if "search_context" in value:
        from searchify.services.search_context import validate

        result["search_context"] = validate(value["search_context"])
    if "conversation_context" in value:
        from searchify.services.conversation_context import ConversationContext

        result["conversation_context"] = ConversationContext.from_record(
            value["conversation_context"]
        ).to_record(persistent=True)
    if len(encoded(result)) > HARD_LIMIT:
        raise ValueError("Saved summary is too large.")
    return result


class RollingSummary:
    """Accumulate bounded structured notes without retaining a raw transcript.

    Only callers' compact turn/outcome strings are summarized. This is deterministic
    note compaction, not an additional LLM call or lossless conversation memory.
    """

    def __init__(self):
        """Initialize in-memory state or the store path without persisting a chat automatically."""
        self.topics = deque(maxlen=64)
        self.outcomes = deque(maxlen=64)
        self.work = deque(maxlen=32)
        self.directories = deque(maxlen=16)
        self.restrictions = deque(maxlen=32)
        self.turn_count = 0
        self.omitted = 0
        self.historical_pending = None
        self.historical_selected_file = None

    def seed(self, value):
        """Merge saved historical notes into the rolling digest without reviving live actions."""
        value = validate_summary(value)
        for key in (*LIST_FIELDS, "work"):
            field = getattr(self, key)
            for item in value[key]:
                self._add(field, item)
        self.historical_pending = value["pending_question"]
        self.historical_selected_file = value["selected_file"]
        self.turn_count = value["turn_count"]
        self.omitted += value["omitted_items"]

    def _add(self, field, value):
        """Deduplicate bounded note fields while preserving their most recent occurrence."""
        if value in field:
            field.remove(value)
        elif len(field) == field.maxlen:
            self.omitted += 1
        field.append(value)

    def remember(self, request, response):
        """Capture compact turn notes while omitting greeting-only topics from substantive history."""
        from searchify.ai.request_limits import explicit_limits

        self.turn_count += 1
        # Conversation filler is not useful durable context.
        if request.strip().casefold().strip("!. ") not in (
            "hi",
            "hello",
            "hey",
            "thanks",
            "thank you",
        ):
            self._add(self.topics, clean(request))
            self._add(self.outcomes, clean(response))
        for limit in explicit_limits(request):
            self._add(
                self.restrictions,
                limit + " (historical request: " + clean(request, 180) + ")",
            )

    def finished(self, action, code, verified):
        """Record trusted command outcomes and scope rather than raw source contents."""
        self.historical_pending = None
        self.historical_selected_file = None
        self._add(
            self.work,
            {
                "command": action.name,
                "directory": clean(action.get("directory"), 4096)
                if action.get("directory")
                else None,
                "exit_code": code,
                "verified": bool(verified),
            },
        )

    def snapshot(self, memory, limit):
        """Build a bounded summary and disclose omissions when old detail must be pruned."""
        if memory.directory:
            self._add(self.directories, clean(memory.directory, 4096))
        value = {
            "version": VERSION,
            "topics": list(self.topics),
            "outcomes": list(self.outcomes),
            "work": list(self.work),
            "directories": list(self.directories),
            "restrictions": list(self.restrictions),
            "pending_question": clean(memory.pending["question"])
            if memory.pending
            else clean(memory.pending_review)
            if memory.pending_review
            else self.historical_pending,
            "selected_file": clean(memory.selected_file.path, 4096)
            if memory.selected_file
            else self.historical_selected_file,
            "turn_count": self.turn_count,
            "omitted_items": self.omitted,
        }
        from searchify.core.review_evidence import record

        refs = [
            record(ref.path, ref.review)
            for ref in memory.review_files[:5]
            if ref.review
        ]
        if refs:
            value["review_refs"] = refs
        from searchify.services.search_context import snapshot as search_snapshot

        search_context = search_snapshot(memory.search_report)
        if search_context is not None:
            value["search_context"] = search_context
        value["conversation_context"] = memory.conversation_context.to_record(
            persistent=True, max_chars=max(1200, min(4000, limit - 600))
        )
        while len(encoded(value)) > limit:
            if value.get("search_context"):
                value.pop("search_context")
                value["omitted_items"] += 1
                continue
            if value.get("review_refs"):
                value["review_refs"].pop()
                value["omitted_items"] += 1
                continue
            # Remove older routine detail first. Keep decisions, scope and open questions longer.
            choices = [
                key
                for key in ("outcomes", "topics", "work", "directories", "restrictions")
                if len(value[key]) > 1
            ]
            if choices:
                value[choices[0]].pop(0)
            else:
                choices = [
                    key
                    for key in (
                        "outcomes",
                        "topics",
                        "work",
                        "directories",
                        "restrictions",
                    )
                    if value[key]
                ]
                if choices:
                    value[choices[0]].pop(0)
                elif value["selected_file"]:
                    value["selected_file"] = None
                elif value["pending_question"]:
                    value["pending_question"] = None
                else:
                    raise ValueError("Summary budget is too small.")
            value["omitted_items"] += 1
        return validate_summary(value)


def bounded_context(value, budget):
    """Bound the complete conversation portion, preserving current scope/coverage."""
    value["context_budget_chars"] = budget
    value["context_compacted"] = False
    while len(encoded(value)) > budget:
        history = value.get("history", [])
        past = value.get("saved_chats", [])
        summary = value.get("session_summary", {})
        if len(history) > 2:
            history.pop(0)
        elif value.get("results"):
            value["results"].pop()
        elif (value.get("recent_search") or {}).get("files"):
            value["recent_search"]["files"].pop()
        elif len(value.get("status_evidence", [])) > 1:
            value["status_evidence"].pop(0)
        elif value.get("last_cloud_verification"):
            value["last_cloud_verification"] = None
        elif summary.get("search_context"):
            summary.pop("search_context")
            summary["omitted_items"] = summary.get("omitted_items", 0) + 1
        elif summary.get("review_refs"):
            summary["review_refs"].pop()
            summary["omitted_items"] = summary.get("omitted_items", 0) + 1
        elif len(value.get("review_context", {}).get("candidates", [])) > 1:
            value["review_context"]["candidates"].pop()
        elif len(past) > 1:
            past.pop()
        elif any(
            summary.get(key)
            for key in ("outcomes", "topics", "work", "directories", "restrictions")
        ):
            for key in ("outcomes", "topics", "work", "directories", "restrictions"):
                if summary.get(key):
                    summary[key].pop(0)
                    summary["omitted_items"] = summary.get("omitted_items", 0) + 1
                    break
        elif past:
            value["saved_chats"].pop()
        elif history:
            history.pop(0)
        elif (value.get("conversation_context") or {}).get("recent_search_results"):
            value["conversation_context"]["recent_search_results"].pop()
        elif (value.get("conversation_context") or {}).get("ranked_documents"):
            value["conversation_context"]["ranked_documents"].pop()
        elif (value.get("conversation_context") or {}).get("evidence_references"):
            value["conversation_context"]["evidence_references"].pop()
        else:
            # Never truncate a path into a different executable argument.
            raise ValueError(
                "Current conversation references exceed the configured context budget; use an explicit command or a fresh chat."
            )
        value["context_compacted"] = True
    return value


def render_summary(summary):
    """Render historical structured notes without presenting them as current file evidence."""
    value = validate_summary(summary)
    lines = []
    if value["topics"]:
        lines.append("Goals and questions: " + " • ".join(value["topics"]))
    if value["work"]:
        lines.append(
            "Recorded work: "
            + "; ".join(
                item["command"]
                + ((" for " + item["directory"]) if item["directory"] else "")
                + (
                    " (verified then)"
                    if item["verified"] and item["exit_code"] == 0
                    else " (failed or unverified)"
                )
                for item in value["work"]
            )
        )
    if value["outcomes"]:
        lines.append("Decisions and outcomes: " + " • ".join(value["outcomes"]))
    if value["directories"]:
        lines.append("Discussed folders: " + ", ".join(value["directories"]))
    if value["restrictions"]:
        lines.append("Historical access requests: " + "; ".join(value["restrictions"]))
    if value["pending_question"]:
        lines.append("Unresolved: " + value["pending_question"])
    if value["selected_file"]:
        lines.append("Last discussed file: " + value["selected_file"])
    if value["omitted_items"]:
        lines.append(
            f"{value['omitted_items']} older details omitted to fit the budget."
        )
    return "\n".join(lines) or "No substantive tasks were discussed."


class ChatSummaryStore:
    """Read optional summaries and transactionally save only consented chat notes.

    Reads do not create storage. Save validates the versioned JSON payload and
    creates a private SQLite sidecar when needed; concurrent saves to the same
    chat ID use last-save-wins behavior. Conversation approvals are never stored.
    """

    def __init__(self, path):
        """Initialize in-memory state or the store path without persisting a chat automatically."""
        self.path = Path(path).expanduser().absolute()

    def _safe(self):
        """Reject a symlink at the summary database path before opening storage."""
        if self.path.is_symlink():
            raise ValueError("Chat storage cannot be a symbolic link.")

    def load(self, chat_id: str | None = None) -> dict | None:
        """Read and revalidate a saved summary through a read-only SQLite connection."""
        self._safe()
        if chat_id is not None:
            chat_id = canonical_id(chat_id)
        if not self.path.is_file():
            return None
        with closing(
            sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
        ) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT chat_id,parent_chat_id,created_at,updated_at,summary FROM chat_summaries "
                + (
                    "WHERE chat_id=?"
                    if chat_id
                    else "ORDER BY updated_at DESC,chat_id LIMIT 1"
                ),
                (chat_id,) if chat_id else (),
            ).fetchone()
        if row is None:
            return None
        if len(row["summary"]) > HARD_LIMIT:
            raise ValueError("Saved summary exceeds the supported size.")
        try:
            summary = validate_summary(json.loads(row["summary"]))
        except (ValueError, TypeError, RecursionError):
            raise ValueError("Saved chat summary is invalid.") from None
        return {
            "chat_id": canonical_id(row["chat_id"]),
            "parent_chat_id": canonical_id(row["parent_chat_id"])
            if row["parent_chat_id"]
            else None,
            "summary": summary,
            "saved_at": datetime.fromisoformat(row["updated_at"]).isoformat(),
        }

    def chain(self, chat_id: str | None = None, count: int = 3) -> list[dict]:
        """Follow a bounded parent-summary chain while protecting against cycles."""
        result = []
        seen = set()
        current = self.load(chat_id)
        while current and len(result) < count and current["chat_id"] not in seen:
            seen.add(current["chat_id"])
            result.append(current)
            if len(result) >= count or not current["parent_chat_id"]:
                break
            current = self.load(current["parent_chat_id"])
        return result

    def list(self, limit=20):
        """Read a bounded list of saved chat IDs without creating or modifying storage."""
        self._safe()
        if not self.path.is_file():
            return []
        with closing(
            sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
        ) as conn:
            rows = conn.execute(
                "SELECT chat_id,updated_at FROM chat_summaries ORDER BY updated_at DESC,chat_id LIMIT ?",
                (min(max(int(limit), 1), 100),),
            ).fetchall()
            return [
                (canonical_id(row[0]), datetime.fromisoformat(row[1]).isoformat())
                for row in rows
            ]

    def save(
        self, chat_id: str, parent_chat_id: str | None, summary: dict, limit: int
    ) -> None:
        """Validate first, then create private storage and transactionally upsert only the consented summary."""
        chat_id = canonical_id(chat_id)
        parent_chat_id = canonical_id(parent_chat_id) if parent_chat_id else None
        if parent_chat_id == chat_id:
            raise ValueError("A chat cannot be its own parent.")
        text = encoded(validate_summary(summary))
        if len(text) > limit:
            raise ValueError("Summary exceeds its configured budget.")
        self._safe()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(descriptor)
        except FileExistsError:
            self._safe()
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("PRAGMA secure_delete=ON")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS chat_summaries (chat_id TEXT PRIMARY KEY,parent_chat_id TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,summary TEXT NOT NULL)"
            )
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                "INSERT INTO chat_summaries VALUES (?,?,?,?,?) ON CONFLICT(chat_id) DO UPDATE SET parent_chat_id=excluded.parent_chat_id,updated_at=excluded.updated_at,summary=excluded.summary",
                (chat_id, parent_chat_id, now, now, text),
            )
