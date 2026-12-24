"""Typed operational conversation state, not an executable plan or transcript.

Current requests outrank pending work, recent references and restored history.
Serialization stores bounded reference metadata; live approvals never survive a
restart. Source bodies, arbitrary excerpts and provider credentials have no field.
"""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import UnionType
from typing import Literal, Union, get_args, get_origin, get_type_hints

_current = ContextVar("searchify_conversation_context", default=None)


@contextmanager
def bind_context(context):
    token = _current.set(context)
    try:
        yield
    finally:
        _current.reset(token)


def current_context():
    return _current.get()


VERSION = 1
MAX_RECORD = 16000
REFERENCE_TTL = timedelta(days=7)
CLOUD_TTL = timedelta(minutes=5)
APPROVAL_TTL = timedelta(minutes=10)
Freshness = Literal["live", "cached", "historical", "expired", "unavailable"]


def now():
    return datetime.now(timezone.utc)


def stamp():
    return now().isoformat()


def timestamp(value):
    try:
        result = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValueError("Invalid context timestamp.") from None
    if result.tzinfo is None:
        raise ValueError("Context timestamps require a timezone.")
    return result


class LegacyView:
    """Small mapping bridge for existing handlers; storage remains a typed object."""

    def __getitem__(self, key):
        if key not in {item.name for item in fields(self)}:
            raise KeyError(key)
        return getattr(self, key)

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def __setitem__(self, key, value):
        self.update(**{key: value})

    def update(self, **values):
        allowed = {item.name for item in fields(self)}
        if set(values) - allowed:
            raise ValueError("Unknown context state field.")
        if "updated_at" in allowed and "updated_at" not in values:
            values["updated_at"] = stamp()
        candidate = _decode(type(self), {**asdict(self), **values})
        for key in values:
            setattr(self, key, getattr(candidate, key))


@dataclass
class PendingQuestion(LegacyView):
    question: str = ""
    request: str = ""
    kind: str = "model"
    topic: str | None = None
    reply_kind: Literal["choice", "yes-no"] = "choice"
    created_at: str = field(default_factory=stamp)
    historical: bool = False


@dataclass
class Workflow(LegacyView):
    goal: str = ""
    steps: list[str] = field(default_factory=list)
    stage: int = 0
    directory: str | None = None
    state: Literal[
        "awaiting approval",
        "awaiting approval or running",
        "running",
        "stopped",
        "completed",
        "cancelled",
        "interrupted",
        "blocked",
        "failed",
        "paused",
    ] = "paused"
    remaining: list[str] = field(default_factory=list)
    updated_at: str = field(default_factory=stamp)
    goal_truncated: bool = False

    def __post_init__(self):
        if (
            len(self.steps) > 3
            or len(self.remaining) > 3
            or not 0 <= self.stage <= 3
            or any(
                not re.fullmatch(r"[a-z_]{1,64}", step)
                for step in self.steps + self.remaining
            )
        ):
            raise ValueError("Invalid context workflow.")


@dataclass
class Confirmation:
    operation: str
    folder: str | None
    created_at: str = field(default_factory=stamp)
    kind: Literal["command", "read_prefix", "authentication"] = "command"


@dataclass
class Operation:
    name: str
    folder: str | None
    completed_at: str = field(default_factory=stamp)


@dataclass
class RankedReference:
    path: str
    rank: int
    source: Literal[
        "semantic", "metadata", "content-review", "importance", "documentation", "other"
    ]
    observed_at: str = field(default_factory=stamp)
    evidence_id: str | None = None
    version_hash: str | None = None
    version_kind: Literal["unknown", "review-prefix", "local-index"] = "unknown"

    def __post_init__(self):
        _path(self.path)
        if self.version_hash is not None and not re.fullmatch(
            r"[a-f0-9]{64}", self.version_hash
        ):
            raise ValueError("Invalid reference version hash.")
        if not 1 <= self.rank <= 50:
            raise ValueError("Invalid context ranking.")


@dataclass
class EvidenceReference:
    id: str
    path: str
    root: str
    digest: str
    reviewed_at: str
    read_limit: int
    truncated: bool
    lines: list[int] = field(default_factory=list)
    matches: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    score: int = 0
    goal: str = "developer onboarding"
    state: Literal["cached", "historical", "stale", "expired", "unavailable"] = "cached"

    def __post_init__(self):
        _path(self.path)
        _path(self.root)
        Path(self.path).relative_to(self.root)
        from searchify.core.review_evidence import CRITERIA

        if (
            len(self.matches) != len(self.reasons)
            or len(self.matches) != len(self.lines)
            or any(
                not any(
                    re.fullmatch(pattern, match) and reason == label
                    for pattern, _, label in CRITERIA
                )
                for match, reason in zip(self.matches, self.reasons)
            )
        ):
            raise ValueError("Invalid evidence vocabulary.")
        if not 0 <= self.score <= 1000:
            raise ValueError("Invalid evidence score.")
        if (
            not re.fullmatch(r"[a-f0-9]{64}", self.digest)
            or not re.fullmatch(r"review_[a-f0-9]{20}", self.id)
            or not 0 <= self.read_limit <= 32768
            or len(self.lines) > 10
            or any(
                type(line) is not int or not 1 <= line <= 32768 for line in self.lines
            )
        ):
            raise ValueError("Invalid context evidence.")


@dataclass
class StatusObservation:
    folder: str | None
    observed_at: str
    freshness: Freshness
    available: bool
    indexed: int | None = None
    completed: int | None = None
    pending: int | None = None
    processing: int | None = None
    skipped: int | None = None
    failed: int | None = None
    cloud_records: int | None = None
    verified_files: int | None = None
    files: list[str] = field(default_factory=list)
    verification_state: Literal[
        "recorded", "live observation", "partial observation", "not verified"
    ] = "recorded"

    def __post_init__(self):
        if len(self.files) > 20 or any(
            value is not None and (type(value) is not int or value < 0)
            for value in (
                self.indexed,
                self.completed,
                self.pending,
                self.processing,
                self.skipped,
                self.failed,
                self.cloud_records,
                self.verified_files,
            )
        ):
            raise ValueError("Invalid context counts.")
        for path in self.files:
            _path(path)


@dataclass
class AccessScope:
    root: str
    paths: list[str]
    permission: Literal["operation", "read_prefix", "cloud_read"]
    max_bytes: int
    expires_at: str


@dataclass
class Resolution:
    kind: Literal[
        "none",
        "folder",
        "file",
        "evidence",
        "synced_files",
        "remaining",
        "workflow",
        "clarification",
    ] = "none"
    folder: str | None = None
    paths: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    question: str | None = None


@dataclass
class ConversationContext:
    """Authority for operational scope, reference identity and pending interaction state."""

    schema_version: int = VERSION
    working_directory: str | None = None
    active_folder: str | None = None
    registered_root: str | None = None
    last_intent: str | None = None
    reference_source: Literal["none", "review", "search"] = "none"
    last_successful_operation: Operation | None = None
    last_recommended_file: str | None = None
    selected_file: str | None = None
    recent_search_results: list[RankedReference] = field(default_factory=list)
    ranked_documents: list[RankedReference] = field(default_factory=list)
    reviewed_file_count: int | None = 0
    evidence_references: list[EvidenceReference] = field(default_factory=list)
    pending_question: PendingQuestion | None = None
    pending_confirmation: Confirmation | None = None
    workflow: Workflow | None = None
    suspended_workflow: Workflow | None = None
    last_local_sync_status: StatusObservation | None = None
    last_cloud_verification: StatusObservation | None = None
    authorized_scopes: list[AccessScope] = field(default_factory=list)
    focus_paths: list[str] = field(default_factory=list)
    updated_at: str = field(default_factory=stamp)
    restored: bool = False
    resolution: Resolution = field(default_factory=Resolution)
    deferred_request: str | None = None

    @property
    def evidence_reference(self):
        """Resolve the selected recommendation's versioned evidence identifier."""
        path = self.selected_file or self.last_recommended_file
        evidence = next(
            (item.id for item in self.evidence_references if item.path == path), None
        )
        return evidence or next(
            (
                item.evidence_id
                for item in self.recent_search_results
                if item.path == path
            ),
            None,
        )

    def set_folder(self, value):
        """Change discussion scope without carrying authorizations into a new folder."""
        if value is not None:
            _path(value)
        if value != self.active_folder:
            self.authorized_scopes = []
            self.pending_confirmation = None
            if value is None or (
                self.registered_root
                and not Path(value).is_relative_to(self.registered_root)
            ):
                self.registered_root = None
        self.active_folder = value
        self.updated_at = stamp()

    def reconcile_roots(self, roots):
        """Rebind registration from current local metadata, never restored authority."""
        scope = self.active_folder or self.working_directory
        matches = [
            str(Path(root).expanduser().absolute())
            for root in roots
            if scope and Path(scope).is_relative_to(Path(root).expanduser().absolute())
        ]
        self.registered_root = (
            max(matches, key=lambda value: len(Path(value).parts)) if matches else None
        )

    def start_workflow(self, workflow):
        """Keep one unfinished goal while an intermediate request runs."""
        if (
            workflow
            and self.workflow
            and self.workflow.state not in ("completed", "cancelled")
            and workflow.goal != self.workflow.goal
        ):
            from copy import deepcopy

            self.suspended_workflow = deepcopy(self.workflow)
            self.suspended_workflow.state = "paused"
        self.workflow = workflow

    def begin_turn(self, request, cwd=None):
        """Apply precedence and expire ephemeral state before resolving a new turn."""
        if cwd is not None:
            self.working_directory = str(cwd)
        self.expire()
        if (
            request.casefold().strip().rstrip(".!?")
            in ("resume that task", "continue that task", "resume workflow")
            and self.suspended_workflow
            and (
                self.workflow is None
                or self.workflow.state in ("completed", "cancelled")
            )
        ):
            self.workflow = self.suspended_workflow
            self.suspended_workflow = None
            self.pending_confirmation = None
            self.authorized_scopes = []
        if (
            self.last_cloud_verification
            and self.last_cloud_verification.freshness == "live"
        ):
            self.last_cloud_verification.freshness = "cached"
        if explicit_request(request):
            self.pending_question = None
            self.pending_confirmation = None
            self.authorized_scopes = []
            if self.workflow and self.workflow.state in (
                "running",
                "awaiting approval",
                "awaiting approval or running",
            ):
                self.workflow.state = "paused"
        self.updated_at = stamp()
        self.resolution = self.resolve(request)
        if self.resolution.kind == "folder" and self.resolution.folder:
            self.set_folder(self.resolution.folder)
        return self.resolution

    def resolve(self, request):
        """Resolve references from observed identity, never inferred source content."""
        text = request.casefold().strip().rstrip(".!?")
        if not explicit_request(request) and re.search(
            r"\b(current (?:folder|directory)|folder i.m (?:currently )?in|where i am|right here)\b",
            text,
        ):
            return Resolution("folder", self.working_directory)
        if explicit_request(request):
            return Resolution()
        if self.workflow and text in (
            "continue that task",
            "resume that task",
            "resume workflow",
        ):
            return Resolution("workflow", self.workflow.directory)
        if "remaining" in text:
            return Resolution(
                "remaining",
                self.active_folder,
                list(self.last_local_sync_status.files)
                if self.last_local_sync_status
                else [],
            )
        if re.search(r"\b(those|these) synced files\b", text):
            observation = self.last_cloud_verification
            if observation and observation.files:
                return Resolution(
                    "synced_files", observation.folder, list(observation.files)
                )
            return Resolution(
                "clarification",
                self.active_folder,
                question="No verified filename references are available; shall I check this folder after approval?",
            )
        if re.search(r"\b(those|these) files\b", text) and self.focus_paths:
            return Resolution("file", self.active_folder, list(self.focus_paths))
        candidates = (
            self.ranked_documents
            if self.reference_source == "review"
            else self.recent_search_results
            if self.reference_source == "search"
            else self.ranked_documents or self.recent_search_results
        )
        if not candidates:
            candidates = self.ranked_documents
        if self.active_folder:
            candidates = [
                row
                for row in candidates
                if Path(row.path).is_relative_to(self.active_folder)
            ]
        if not candidates:
            return Resolution()
        index = None
        match = re.search(
            r"\b(first|second|third)\b|(?:#|number )([1-9]\d*)|\b([1-9]\d*)(?:st|nd|rd|th)\b",
            text,
        )
        if match:
            requested_rank = {"first": 1, "second": 2, "third": 3}.get(
                match[1], int(match[2]) if match[2] else None
            )
            index = next(
                (n for n, item in enumerate(candidates) if item.rank == requested_rank),
                None,
            )
            if index is None:
                return Resolution(
                    "clarification",
                    self.active_folder,
                    question="That ranking was not retained. Choose a retained candidate or request a new approved review.",
                )
        if "other document" in text:
            other = [
                row
                for row in candidates
                if row.path != (self.selected_file or self.last_recommended_file)
            ]
            if len(other) != 1:
                return Resolution(
                    "clarification",
                    self.active_folder,
                    question="Which other document? Choose a candidate number.",
                )
            index = candidates.index(other[0])
        reference = text in (
            "why",
            "that file",
            "this file",
            "why this one",
            "why that one",
            "show me evidence",
            "show proof",
        ) or bool(
            re.search(
                r"\b(evidence|proof|that file|this file|second.best|other document)\b",
                text,
            )
        )
        if index is None and not reference:
            return Resolution()
        if index is not None and not 0 <= index < len(candidates):
            return Resolution(
                "clarification",
                self.active_folder,
                question=f"Choose a candidate from 1–{len(candidates)}.",
            )
        selected = (
            candidates[index].path
            if index is not None
            else (
                self.selected_file
                if self.selected_file
                and (
                    not self.active_folder
                    or Path(self.selected_file).is_relative_to(self.active_folder)
                )
                else None
            )
            or (
                self.last_recommended_file
                if any(row.path == self.last_recommended_file for row in candidates)
                else None
            )
            or candidates[0].path
        )
        evidence = [
            row.id
            for row in self.evidence_references
            if row.path == selected and row.state != "expired"
        ]
        return Resolution(
            "evidence"
            if "evidence" in text or "proof" in text or text == "why"
            else "file",
            self.active_folder,
            [selected],
            evidence,
        )

    def remember_references(self, refs, reviewed_count=None):
        """Accept references only from a successful trusted producer, not an LLM reply."""
        ranking = []
        for number, ref in enumerate(refs[:20], 1):
            observed = getattr(ref, "review", None)
            evidence_id = None
            if observed:
                evidence_id = (
                    "review_"
                    + hashlib.sha256((ref.path + observed.digest).encode()).hexdigest()[
                        :20
                    ]
                )
                entry = EvidenceReference(
                    evidence_id,
                    ref.path,
                    observed.root,
                    observed.digest,
                    observed.reviewed_at,
                    observed.read_limit,
                    observed.truncated,
                    [c.line for c in observed.citations],
                    matches=[c.heading_match for c in observed.citations],
                    reasons=[c.reason for c in observed.citations],
                    score=observed.score,
                    goal=observed.goal,
                )
                self.evidence_references = [
                    item for item in self.evidence_references if item.path != ref.path
                ] + [entry]
            ranking.append(
                RankedReference(
                    ref.path,
                    number,
                    ref.kind
                    if ref.kind
                    in (
                        "semantic",
                        "metadata",
                        "content-review",
                        "importance",
                        "documentation",
                    )
                    else "other",
                    observed_at=observed.reviewed_at if observed else stamp(),
                    evidence_id=evidence_id
                    or (
                        "index_"
                        + hashlib.sha256(
                            (ref.path + ref.content_hash).encode()
                        ).hexdigest()[:20]
                        if getattr(ref, "content_hash", None)
                        else None
                    ),
                    version_hash=observed.digest
                    if observed
                    else getattr(ref, "content_hash", None),
                    version_kind="review-prefix"
                    if observed
                    else "local-index"
                    if getattr(ref, "content_hash", None)
                    else "unknown",
                )
            )
        self.evidence_references = self.evidence_references[-20:]
        if reviewed_count is not None or (
            ranking and ranking[0].source == "importance"
        ):
            self.reference_source = "review"
            self.ranked_documents = ranking
            if reviewed_count is not None:
                self.reviewed_file_count = reviewed_count
        else:
            self.reference_source = "search"
            self.recent_search_results = ranking
        if ranking:
            self.last_recommended_file = ranking[0].path
            self.focus_paths = [row.path for row in ranking[:3]]
        self.updated_at = stamp()

    def select_reference(self, ref, rank):
        """Keep an explicitly selected result even when bounded rankings omit its tail."""
        review = bool(getattr(ref, "review", None)) or ref.kind == "importance"
        key = "ranked_documents" if review else "recent_search_results"
        existing = getattr(self, key)
        if any(item.path == ref.path for item in existing):
            return
        temporary = ConversationContext()
        temporary.remember_references([ref], 0 if review else None)
        item = (
            temporary.ranked_documents if review else temporary.recent_search_results
        )[0]
        item.rank = rank
        setattr(self, key, sorted(existing[:19] + [item], key=lambda item: item.rank))
        for evidence in temporary.evidence_references:
            if not any(item.id == evidence.id for item in self.evidence_references):
                self.evidence_references = self.evidence_references[:19] + [evidence]

    def invalidate_evidence(self, path, state="stale"):
        for evidence in self.evidence_references:
            if evidence.path == path:
                evidence.state = state
        self.authorized_scopes = []

    def authorize(self, root, paths, permission="operation", max_bytes=0):
        """Record a consented bounded scope; never used to authorize another command."""
        _path(root)
        if permission not in ("operation", "read_prefix", "cloud_read"):
            raise ValueError("Unknown access permission.")
        if type(max_bytes) is not int or not 0 <= max_bytes <= 32768 or len(paths) > 80:
            raise ValueError("Invalid access scope budget.")
        for path in paths:
            _path(path)
            Path(path).relative_to(root)
        self.updated_at = stamp()
        if self.workflow and self.workflow.state == "running":
            self.workflow.update(updated_at=stamp())
        self.authorized_scopes = (
            self.authorized_scopes
            + [
                AccessScope(
                    root,
                    list(paths),
                    permission,
                    max_bytes,
                    (now() + APPROVAL_TTL).isoformat(),
                )
            ]
        )[-10:]

    def can_read(self, path, maximum):
        self.expire()
        return any(
            scope.permission == "read_prefix"
            and path in scope.paths
            and maximum <= scope.max_bytes
            for scope in self.authorized_scopes
        )

    def expire(self, at=None):
        at = at or now()
        self.authorized_scopes = [
            scope
            for scope in self.authorized_scopes
            if timestamp(scope.expires_at) > at
        ]
        if (
            self.pending_confirmation
            and at - timestamp(self.pending_confirmation.created_at) > APPROVAL_TTL
        ):
            self.pending_confirmation = None
        if self.pending_question and at - timestamp(
            self.pending_question.created_at
        ) > timedelta(hours=1):
            self.pending_question = None
        for item in self.evidence_references:
            if at - timestamp(item.reviewed_at) > REFERENCE_TTL:
                item.state = "expired"
        for item in (self.last_cloud_verification, self.last_local_sync_status):
            if (
                item
                and item.freshness != "unavailable"
                and at - timestamp(item.observed_at) > CLOUD_TTL
            ):
                item.freshness = "expired"
        if (
            self.workflow
            and at - timestamp(self.workflow.updated_at) > timedelta(hours=1)
            and self.workflow.state
            in ("running", "awaiting approval", "awaiting approval or running")
        ):
            self.workflow.state = "paused"
        prior_paths = {
            item.path for item in self.ranked_documents + self.recent_search_results
        }
        for key in ("ranked_documents", "recent_search_results"):
            setattr(
                self,
                key,
                [
                    item
                    for item in getattr(self, key)
                    if at - timestamp(item.observed_at) <= REFERENCE_TTL
                ],
            )
        valid = {
            item.path for item in self.ranked_documents + self.recent_search_results
        }
        self.focus_paths = [path for path in self.focus_paths if path in valid]
        if self.last_recommended_file in prior_paths - valid:
            self.last_recommended_file = None
        if self.selected_file in prior_paths - valid:
            self.selected_file = None
        if at - timestamp(self.updated_at) > REFERENCE_TTL:
            self.ranked_documents = []
            self.recent_search_results = []
            self.focus_paths = []
            self.last_recommended_file = None
            self.selected_file = None
            self.active_folder = None
            self.registered_root = None

    def to_record(self, persistent=False, max_chars=MAX_RECORD):
        """Bound metadata without truncating a path into a different target."""
        data = asdict(self)
        if persistent:
            data["working_directory"] = None
            data["deferred_request"] = None
            data["pending_confirmation"] = None
            if data["pending_question"]:
                data["pending_question"]["request"] = ""
            from searchify.services.chat_history import clean

            for key in ("workflow", "suspended_workflow"):
                workflow = data[key]
                if workflow:
                    workflow["goal_truncated"] = (
                        workflow["goal_truncated"] or len(workflow["goal"]) > 600
                    )
                    workflow["goal"] = clean(workflow["goal"], 600)
                    if workflow["state"] not in ("completed", "cancelled"):
                        workflow["state"] = "paused"
            if data["pending_question"]:
                data["pending_question"]["question"] = clean(
                    data["pending_question"]["question"], 400
                )
            data["authorized_scopes"] = []
            data["resolution"] = asdict(Resolution())
            data["restored"] = True
            if data["pending_question"]:
                data["pending_question"]["historical"] = True
            for key in ("last_cloud_verification", "last_local_sync_status"):
                if data[key]:
                    data[key]["freshness"] = (
                        "historical" if data[key]["available"] else "unavailable"
                    )
            for evidence in data["evidence_references"]:
                if evidence["state"] == "cached":
                    evidence["state"] = "historical"
        for key in ("recent_search_results", "ranked_documents", "evidence_references"):
            if persistent:
                all_items = data[key]
                data[key] = all_items[:5]
                selected = next(
                    (item for item in all_items if item["path"] == self.selected_file),
                    None,
                )
                if selected and selected not in data[key]:
                    data[key] = data[key][:4] + [selected]
        while len(json.dumps(data, ensure_ascii=True)) > max_chars:
            choices = (
                "authorized_scopes",
                "recent_search_results",
                "ranked_documents",
                "evidence_references",
                "focus_paths",
            )
            key = next(
                (key for key in choices if key == "authorized_scopes" and data[key]),
                None,
            )
            if key is None:
                key = next(
                    (
                        key
                        for minimum in (2, 1, 0)
                        for key in choices
                        if len(data[key]) > minimum
                    ),
                    None,
                )
            if key:
                protected = {self.selected_file, self.last_recommended_file}
                removable = next(
                    (
                        n
                        for n in range(len(data[key]) - 1, -1, -1)
                        if not isinstance(data[key][n], dict)
                        or data[key][n].get("path") not in protected
                    ),
                    len(data[key]) - 1,
                )
                data[key].pop(removable)
            elif data["workflow"] and data["workflow"]["state"] in (
                "completed",
                "cancelled",
            ):
                data["workflow"] = None
            elif data["suspended_workflow"] and data["suspended_workflow"]["state"] in (
                "completed",
                "cancelled",
            ):
                data["suspended_workflow"] = None
            elif data["last_local_sync_status"] or data["last_cloud_verification"]:
                data["last_local_sync_status"] = None
                data["last_cloud_verification"] = None
            else:
                raise ValueError("Critical conversation context exceeds its budget.")
        return data

    @classmethod
    def from_record(cls, value):
        """Restore versioned metadata and demote all persisted authority/freshness."""
        if not isinstance(value, dict):
            raise ValueError("Invalid context record.")  # noqa: TRY004 - persistence exposes one validation error type.
        value = dict(value)
        if type(value.get("schema_version")) is not int:
            raise ValueError("Invalid context version.")
        if value.get("schema_version") == 0:
            # The only earlier conceptual schema stored flat reference fields.
            allowed = {
                "schema_version",
                "active_folder",
                "last_intent",
                "last_recommended_file",
                "reviewed_files",
                "pending_question",
            }
            if set(value) - allowed:
                raise ValueError("Invalid legacy context.")
            question = value.get("pending_question")
            value = {
                "schema_version": VERSION,
                "active_folder": value.get("active_folder"),
                "last_intent": value.get("last_intent"),
                "last_recommended_file": value.get("last_recommended_file"),
                "reviewed_file_count": value.get("reviewed_files", 0),
                "pending_question": {"question": question, "historical": True}
                if question
                else None,
            }
        if (
            value.get("schema_version") != VERSION
            or len(json.dumps(value, ensure_ascii=True)) > MAX_RECORD
        ):
            raise ValueError("Unsupported or oversized conversation context.")
        result = _decode(cls, value)
        for path in (
            result.active_folder,
            result.registered_root,
            result.last_recommended_file,
            result.selected_file,
        ):
            if path is not None:
                _path(path)
        if (
            result.reviewed_file_count is not None
            and not 0 <= result.reviewed_file_count <= 1000000
        ) or any(
            len(items) > 20
            for items in (
                result.recent_search_results,
                result.ranked_documents,
                result.evidence_references,
            )
        ):
            raise ValueError("Context reference limits exceeded.")
        for path in result.focus_paths:
            _path(path)
        for item in (
            result.last_successful_operation,
            result.workflow,
            result.suspended_workflow,
            result.last_local_sync_status,
            result.last_cloud_verification,
        ):
            folder = (
                getattr(item, "folder", getattr(item, "directory", None))
                if item
                else None
            )
            if folder is not None:
                _path(folder)
        result.deferred_request = None
        result.registered_root = None
        result.working_directory = None
        result.authorized_scopes = []
        result.pending_confirmation = None
        result.resolution = Resolution()
        result.restored = True
        if result.pending_question:
            result.pending_question.historical = True
        if result.workflow and result.workflow.state not in ("completed", "cancelled"):
            result.workflow.state = "paused"
        if result.suspended_workflow and result.suspended_workflow.state not in (
            "completed",
            "cancelled",
        ):
            result.suspended_workflow.state = "paused"
        for item in (result.last_cloud_verification, result.last_local_sync_status):
            if item:
                item.freshness = "historical" if item.available else "unavailable"
        for item in result.evidence_references:
            if item.state == "cached":
                item.state = "historical"
        result.expire()
        return result


def explicit_request(request):
    """A new imperative outranks references, but bare answers still belong to a question."""
    return bool(
        re.match(
            r"^(?:(?:please|now)\s+|(?:can|could|would) you\s+)?(?:searchify\s|find\b|search\b|sync\b|register\b|inspect\b|index\b|delete\b|give me\b|tell me about\b)",
            request.strip(),
            re.IGNORECASE,
        )
    )


def _path(value):
    if (
        type(value) is not str
        or len(value) > 4096
        or not Path(value).is_absolute()
        or ".." in Path(value).parts
        or re.search(r"[\x00-\x1f\x7f-\x9f]", value)
    ):
        raise ValueError("Invalid context path.")


def _decode(kind, value):
    """Strict JSON-to-dataclass decoding; unknown fields/types fail closed."""
    origin = get_origin(kind)
    if origin in (Union, UnionType):
        for option in get_args(kind):
            try:
                return _decode(option, value)
            except (ValueError, TypeError):
                pass
        raise ValueError("Invalid optional context field.")
    if origin is Literal:
        if value not in get_args(kind):
            raise ValueError("Invalid context enum.")
        return value
    if origin is list:
        if not isinstance(value, list) or len(value) > 80:
            raise ValueError("Invalid context collection.")
        return [_decode(get_args(kind)[0], item) for item in value]
    if is_dataclass(kind):
        allowed = {item.name for item in fields(kind)}
        if not isinstance(value, dict) or set(value) - allowed:
            raise ValueError("Unknown context fields.")
        hints = get_type_hints(kind)
        for key, item in value.items():
            if key.endswith("_at") and isinstance(item, str):
                timestamp(item)
        try:
            return kind(
                **{key: _decode(hints[key], item) for key, item in value.items()}
            )
        except TypeError as error:
            raise ValueError("Missing or invalid context fields.") from error
    if kind is type(None):
        if value is not None:
            raise ValueError("Expected empty context value.")
    elif type(value) is not kind or (kind is str and len(value) > 4096):
        raise ValueError("Invalid context field type or length.")
    if kind is str:
        from searchify.cli.output import literal

        if literal(value) != value or re.search(
            r"(?i)\b(password|token|api[_ -]?key|secret|credential)\s*[:=]\s*(?!\[redacted\])[^\s,;]+",
            value,
        ):
            raise ValueError("Unsafe context string.")
    return value
