"""Bounded session memory and deterministic answers to known-state questions.

File references come only from successful trusted command reports. Evidence is
untrusted display data, never instructions, command arguments or planner policy.
"""

import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.cli.actions import Proposal
from searchify.core.review_evidence import ReviewEvidence


@dataclass(frozen=True)
class FileReference:
    """Keep a trusted producer's observed path and bounded evidence for follow-ups.

    Evidence may describe metadata, saved descriptions or a static review. It is
    display data, never instructions, approval or authority to read the path.
    """

    path: str
    kind: str
    evidence: tuple[str, ...] = ()
    review: ReviewEvidence | None = None
    content_hash: str | None = None


NEW_TASK = re.compile(
    r"\b(find|search|index|sync|register|add|inspect|analyze|analyse)\b", re.IGNORECASE
)

ORDINALS = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
}


def result_number(request):
    text = request.casefold()
    for word, number in ORDINALS.items():
        if re.search(r"\b" + word + r"\b", text):
            return number
    match = re.search(
        r"(?:\b(?:result|file|number)\s*|#)(\d+)\b|\b(\d+)(?:st|nd|rd|th)\b", text
    )
    if match:
        return int(match[1] or match[2])
    return int(text) if text.isdecimal() else None


def local_intent(request, memory):
    """Narrow fast paths; varied/unknown language is still interpreted by Ollama."""
    text = re.sub(r"[^\w\s]", "", request.casefold()).strip()
    text = " ".join(text.split())
    if re.fullmatch(
        r"(hi+|hello|hey|hiya|yo|good morning|good evening|thanks|thank you)", text
    ):
        return Proposal(intent="conversation", topic="greeting")
    if text in (
        "where am i",
        "wher am i",
        "where are we",
        "where r we",
        "pwd",
        "what directory are we in",
        "which directory are we in",
        "what folder am i in",
        "what is my current directory",
        "whats my current directory",
        "current working directory",
    ):
        return Proposal(intent="environment", topic="cwd")
    if re.fullmatch(
        r"(?:where (?:is|are)|(?:the )?(?:location|path) (?:of|for)) (?:the )?(?:this|that|selected|discussed) (?:folder|directory)",
        text,
    ):
        return Proposal(intent="environment", topic="discussed-directory")
    if text in (
        "what can you do",
        "what commands are available",
        "show commands",
        "help me",
    ):
        return Proposal(intent="conversation", topic="help")
    if re.fullmatch(
        r"(?:please )?(?:(?:can|could|would) you (?:please )?(?:tell me|explain) )?"
        r"(?:what is searchify|what does searchify do|what searchify does)(?: please)?",
        text,
    ):
        return Proposal(intent="conversation", topic="about")
    if text in (
        "which ai provider is active",
        "which provider is active",
        "is ai local",
        "is cloud enabled",
        "what are my privacy settings",
    ):
        return Proposal(intent="environment", topic="privacy")
    if text in (
        "how is indexing",
        "is indexing healthy",
        "what is indexing status",
        "how many files are indexed",
    ):
        return Proposal(intent="environment", topic="status")
    if text in (
        "which folders are registered",
        "show registered folders",
        "what folders have i registered",
    ):
        return Proposal(intent="environment", topic="directories")
    if re.match(r"(?:please )?(?:delete|erase|wipe|rm)\b", text) and not re.search(
        r"\b(registration|unregister|cache|metadata)\b", text
    ):
        return Proposal(intent="unsupported")
    if re.search(r"\b(previous|last) command\b", text):
        return Proposal(intent="follow-up", topic="previous-command")
    if (
        re.search(r"\b(previous|last) (result|operation|outcome)\b", text)
        and result_number(text) is None
    ):
        return Proposal(intent="follow-up", topic="previous-result")
    if re.search(r"\b(folder|directory)\b", text):
        return None  # Explicit filesystem subjects need semantic interpretation.
    from searchify.ai.response_style import requested_format

    if (
        re.fullmatch(
            r"(?:please )?(?:summari[sz]e|rephrase|put|give me|make|describe) (?:that|it|this|the results?|the previous results?)(?: .*)?",
            text,
        )
        and not re.search(r"\bfile\b", text)
        and (memory.selected_file is None or re.search(r"\bresults?\b", text))
        and (
            requested_format(request) != "auto" or re.search(r"\bsummari[sz]e\b", text)
        )
    ):
        return Proposal(intent="follow-up", topic="previous-result")
    number = result_number(text)
    if (
        memory.pending
        and memory.pending.get("kind") == "result"
        and not NEW_TASK.search(text)
        and (number is not None or text in ("it", "that one", "the previous one"))
    ):
        return Proposal(
            intent="follow-up", topic=memory.pending["topic"], result=number
        )
    # Explicit new requests such as finding files are not follow-up answers.
    if (
        re.search(r"\b(it|that|this|one|file|result)\b", text)
        and re.search(
            r"\b(why|explain|describe|summarize|summarise|where|located|location|does|about)\b",
            text,
        )
        and not NEW_TASK.search(text)
        and (
            number is not None
            or re.fullmatch(
                r"(?:what does it do|where is it(?: located)?|(?:explain|describe|summari[sz]e) (?:it|that file|this file)(?: in a paragraph)?)",
                text,
            )
        )
    ):
        return Proposal(
            intent="follow-up",
            topic="location"
            if re.search(r"\b(where|located|location|path)\b", text)
            else "explain",
            result=number,
        )
    return None


def _context_property(name):
    """Bridge existing handlers to the authoritative typed context, not a mirror."""

    def get(memory):
        return getattr(memory.conversation_context, name)

    def set_value(memory, value):
        if name == "active_folder":
            memory.conversation_context.set_folder(value)
        else:
            setattr(memory.conversation_context, name, value)

    return property(get, set_value)


class SessionMemory:
    """Hold bounded live references and summary notes for one interactive session.

    Commands become observed results only after trusted dispatch/verification.
    Startup may load historical summary context, but no approvals are restored.
    Persistence is handled separately by explicit exit-time save consent.
    """

    cwd = _context_property("working_directory")
    directory = _context_property("active_folder")
    active_root = _context_property("registered_root")
    last_requested_intent = _context_property("last_intent")

    @property
    def pending(self):
        return self.conversation_context.pending_question

    @pending.setter
    def pending(self, value):
        from searchify.services.conversation_context import PendingQuestion, _decode

        self.conversation_context.pending_question = (
            _decode(PendingQuestion, value) if isinstance(value, dict) else value
        )

    @property
    def workflow(self):
        return self.conversation_context.workflow

    @workflow.setter
    def workflow(self, value):
        from searchify.services.conversation_context import Workflow, _decode

        self.conversation_context.start_workflow(
            _decode(Workflow, value) if isinstance(value, dict) else value
        )

    @property
    def selected_file(self):
        path = self.conversation_context.selected_file
        return next(
            (
                ref
                for ref in (self._selected_file, *self.files, *self.review_files)
                if ref is not None and ref.path == path
            ),
            None,
        )

    @selected_file.setter
    def selected_file(self, value):
        self._selected_file = value
        self.conversation_context.selected_file = value.path if value else None
        if value is not None:
            references = self.review_files if value.review else self.files
            rank = next(
                (n for n, ref in enumerate(references, 1) if ref.path == value.path),
                None,
            )
            if rank is not None:
                self.conversation_context.select_reference(value, rank)

    @property
    def last_completed_operation(self):
        value = self.conversation_context.last_successful_operation
        return value.name if value else None

    @last_completed_operation.setter
    def last_completed_operation(self, value):
        from searchify.services.conversation_context import Operation

        self.conversation_context.last_successful_operation = (
            Operation(value, self.directory) if value else None
        )

    def __init__(self):
        from searchify.services.conversation_context import ConversationContext

        self.conversation_context = ConversationContext()
        self._selected_file = None
        self.personal_name = None
        self.pending_name_recall = False
        self.history = deque(maxlen=6)
        self.pending = None
        self.last_plan = None
        self.last_command = None
        self.last_result = None
        self.last_report = None
        self.status_evidence = deque(maxlen=2)
        self.review_files = ()
        self.review_report = None
        self.review_selected = None
        self.review_validation = {}
        self.pending_review = None
        self.workflow = None
        self.workload_report = None
        self.search_report = None
        self.last_requested_intent = None
        self.last_completed_operation = None
        self.files = ()
        self.selected_file = None
        self.previous_file = None
        self.cwd = None
        self.active_root = None
        self.directory = None
        self.subject = None
        self.subject_action = None
        self.understanding = None
        self.last_guidance = None
        from searchify.services.chat_history import ChatPolicy, RollingSummary

        self.digest = RollingSummary()
        self.chat_policy = ChatPolicy()
        self.chat_id = None
        self.parent_chat_id = None
        self.saved_chats = []

    def remember(self, request, response):
        self.digest.remember(request, response)
        self.history.append(
            {
                "user": output.literal(request)[:400],
                "response": output.literal(response)[:400],
            }
        )

    def context(self):
        """Return budgeted model context without source or report evidence bodies.

        Includes selected paths, current interaction state, bounded turn notes and
        saved summaries. Returns a dictionary or raises PlanError if critical scope
        cannot fit; never silently truncates a current path into a different target.
        """
        from copy import deepcopy
        from dataclasses import asdict

        from searchify.services.chat_history import bounded_context

        self.conversation_context.expire()
        summary = self.digest.snapshot(self, self.chat_policy.summary_chars)
        saved = deepcopy(self.saved_chats)
        # Canonical current context appears once. Saved reference payloads are
        # redundant in the model prompt and otherwise evict current evidence.
        for notes in [summary, *(row.get("summary", {}) for row in saved)]:
            for key in ("conversation_context", "review_refs", "search_context"):
                notes.pop(key, None)
        value = {
            "conversation_context": self.conversation_context.to_record(max_chars=6000),
            "chat_id": self.chat_id,
            "parent_chat_id": self.parent_chat_id,
            "saved_chats": saved,
            "session_summary": summary,
            "history": list(self.history),
            "last_understanding": self.understanding,
            "last_guidance": self.last_guidance,
            "previous_result_coverage": (
                {
                    "capability": self.last_command.name if self.last_command else None,
                    "title": self.last_report.title,
                    "coverage": dict(self.last_report.coverage),
                    "verified": (
                        dict(self.last_report.coverage).get("evidence_state")
                        == "live observation"
                        if dict(self.last_report.coverage).get("operation")
                        == "live-status"
                        else True
                    ),
                    "execution_verified": True,
                }
                if self.last_report is not None
                else None
            ),
            "last_requested_intent": self.last_requested_intent,
            "last_cloud_verification": asdict(
                self.conversation_context.last_cloud_verification
            )
            if self.conversation_context.last_cloud_verification
            else None,
            "last_completed_operation": self.last_completed_operation,
            "recent_search": (
                {
                    "coverage": dict(self.search_report.coverage),
                    "files": [
                        {"path": ref.path, "kind": ref.kind}
                        for ref in self.search_report.references[:5]
                    ],
                }
                if self.search_report
                else None
            ),
            "working_directory": self.cwd,
            "active_registered_root": self.active_root,
            "review_context": {
                "folder": self.review_files[0].review.root
                if self.review_files and self.review_files[0].review
                else None,
                "candidates": [
                    {
                        "path": ref.path,
                        "score": ref.review.score,
                        "reviewed_at": ref.review.reviewed_at,
                        "truncated": ref.review.truncated,
                    }
                    for ref in self.review_files[:5]
                    if ref.review
                ],
                "pending_evidence_question": self.pending_review,
            },
            "workflow": asdict(self.workflow) if self.workflow else None,
            "discussed_directory": self.directory,
            "selected_file": self.selected_file.path if self.selected_file else None,
            "previous_file": self.previous_file.path if self.previous_file else None,
            "results": [
                {"number": n, "path": ref.path, "kind": ref.kind}
                for n, ref in enumerate(self.files[:20], 1)
            ],
            "last_plan": list(self.last_plan.argv) if self.last_plan else None,
            "last_command": list(self.last_command.argv) if self.last_command else None,
            "last_result": self.last_result,
            "status_evidence": list(self.status_evidence),
            "pending_clarification": asdict(self.pending) if self.pending else None,
            "discussed_subject": self.subject,
            "explained_capability": self.subject_action,
            "interaction_state": "awaiting_clarification"
            if self.pending
            else "awaiting_request",
        }
        try:
            return bounded_context(value, self.chat_policy.context_chars)
        except ValueError as error:
            from searchify.cli.actions import PlanError

            raise PlanError(str(error)) from None

    def requested(self, proposal, request):
        """Record semantic intent independently of the most recent executed command."""
        from searchify.ai.status_components import requirements

        action = proposal.action
        if action is None:
            self.last_requested_intent = (
                proposal.intent + ":" + proposal.topic
                if proposal.topic
                else proposal.intent
            )
        elif action.name == "search":
            self.last_requested_intent = (
                "semantic_search" if action.get("semantic") else "lexical_search"
            )
        elif action.name == "inspect_folder" and action.get("read_contents"):
            self.last_requested_intent = "recommend_document"
        elif action.name == "status" and requirements(request):
            self.last_requested_intent = "combined_status"
        else:
            self.last_requested_intent = action.name

    def planned(self, action):
        self.last_plan = action
        self.subject = "command"
        self.subject_action = action.name

    def finished(self, action, code, verified, checks, report):
        """Record a real dispatch outcome and retain references only for verified success.

        Args:
            action: Validated action that was actually dispatched.
            code: Actual CLI exit code.
            verified: Result of trusted post-execution checks.
            checks: Sanitized outcome descriptions from those checks.
            report: Fresh producer report, or None if this dispatch produced none.

        Updates session-only result/evidence state and rolling summary notes. Source
        bodies are not copied into the digest or automatically persisted here.
        """
        self.digest.finished(action, code, verified)
        for check in checks[:3]:
            self.digest._add(
                self.digest.outcomes,
                ("Verified then: " if verified else "Unverified: ")
                + output.literal(check)[:240],
            )
        if (
            report is not None
            and action.name == "status"
            and (action.get("recorded") or action.get("directory"))
            and report.title == "RECORDED SYNC PROGRESS"
            and report.paragraph
        ):
            self.digest._add(
                self.digest.outcomes,
                "Historical local progress (not a live database count): "
                + output.literal(report.paragraph)[:240],
            )
        if report is not None and report.coverage:
            labels = {
                "depth": "Depth",
                "content_access": "Read access",
                "selection": "Included",
                "observed_entries": "Entries observed",
                "shown_entries": "Entries shown",
                "partial": "Partial listing",
            }
            fields = [
                labels[key] + ": " + output.literal(value)
                for key, value in report.coverage
                if key in labels
            ]
            self.digest._add(
                self.digest.outcomes, "Observed coverage — " + "; ".join(fields)[:240]
            )
        self.last_command = action
        if report is not None and (
            dict(report.coverage).get("operation") == "search"
            or report.title == "SEARCH RESULTS"
        ):
            self.search_report = report
        if (
            code == 0
            and verified
            and not (
                action.name == "inspect_folder"
                and action.get("read_contents")
                and report is None
            )
        ):
            from searchify.services.conversation_context import Operation, stamp

            scope = action.get("directory")
            if scope is not None and not Path(scope).is_absolute():
                scope = dict(report.coverage).get("folder") if report else None
            self.conversation_context.last_successful_operation = Operation(
                action.name, scope
            )
            self.conversation_context.updated_at = stamp()
        if (
            report is not None
            and dict(report.coverage).get("operation") == "sync-preview"
        ):
            from dataclasses import replace

            self.workload_report = replace(
                report,
                coverage=report.coverage
                + (("folder", action.get("directory") or "all registered folders"),),
            )
        if report is not None and action.name == "status":
            fields = {key: value for _, rows in report.sections for key, value in rows}
            metadata = dict(report.coverage)
            names = {
                "Indexed files": "indexed_files",
                "Recorded completed": "recorded_completed",
                "Visible cloud file rows": "cloud_records",
                "Verified indexed files": "cloud_verified",
            }

            def count(key):
                # Evidence keys are independent of human-facing label changes.
                value = metadata.get(names.get(key), fields.get(key, ""))
                return (
                    int(value)
                    if isinstance(value, str) and value.isdecimal() and len(value) <= 12
                    else None
                )

            self.status_evidence.append(
                {
                    "directory": output.literal(
                        action.get("directory") or "all folders"
                    ),
                    "source": "live cloud observation"
                    if action.get("live")
                    else "recorded local history",
                    "observed_at": dict(report.coverage).get("verified_at"),
                    "indexed": count("Indexed files"),
                    "recorded_completed": count("Recorded completed"),
                    "cloud_records": count("Visible cloud file rows"),
                    "cloud_matches": count("Verified indexed files"),
                    "result_available": code == 0,
                    "verification_state": metadata.get(
                        "evidence_state", fields.get("Verification", "not checked")
                    ),
                }
            )
        if report is not None and action.name == "status":
            self.observe_status(action, code, report)
        self.last_result = {
            "action": action.name,
            "exit_code": code,
            "verified": verified,
            "checks": [output.literal(value)[:200] for value in checks[:3]],
        }
        self.pending = None
        self.last_report = report if verified and code == 0 else None
        if code == 0 and report is not None:
            if dict(report.coverage).get("operation") == "content-review":
                self.review_files = tuple(report.references[:50])
                self.review_selected = None
                self.review_validation = {}
                self.pending_review = None
                self.review_report = report
                if self.review_files:
                    self.directory = (
                        self.review_files[0].review.root
                        if self.review_files[0].review
                        else str(Path(self.review_files[0].path).parent)
                    )
            if verified and report.references:
                count = None
                if dict(report.coverage).get("operation") == "content-review":
                    count_text = dict(report.summary).get("Review coverage", "")
                    match = re.search(r"Read (\d+)", count_text)
                    count = int(match[1]) if match else len(report.references)
                self.conversation_context.remember_references(report.references, count)
            self.subject = "results"
            self.files = tuple(report.references[:50])
            self.selected_file = None
            self.previous_file = None

    def restore_structured_context(self, record=None, saved_at=None):
        """Migrate reference-only history or restore typed state without old approvals."""
        from searchify.core.review_evidence import Citation, ReviewEvidence
        from searchify.services.conversation_context import ConversationContext

        cwd = self.cwd
        if record is not None:
            context = ConversationContext.from_record(record)
        else:
            context = self.conversation_context
            if self.review_files:
                context.remember_references(self.review_files, len(self.review_files))
                context.reviewed_file_count = (
                    None  # Legacy summaries saved only a subset.
                )
            if self.search_report:
                context.remember_references(self.search_report.references)
            context.restored = True
            for item in context.evidence_references:
                item.state = "historical"
            if saved_at:
                context.updated_at = saved_at
            context.expire()
        context.working_directory = cwd
        self.conversation_context = context
        reconstructed = []
        order = {row.path: row.rank for row in context.ranked_documents}
        for entry in sorted(
            context.evidence_references, key=lambda entry: order.get(entry.path, 50)
        ):
            if entry.state == "expired":
                continue
            review = ReviewEvidence(
                entry.root,
                entry.digest,
                entry.reviewed_at,
                entry.read_limit,
                entry.truncated,
                entry.score,
                tuple(
                    Citation(match, line, reason)
                    for match, line, reason in zip(
                        entry.matches, entry.lines, entry.reasons
                    )
                ),
                entry.goal,
            )
            reconstructed.append(
                FileReference(
                    entry.path, "content-review", tuple(entry.reasons), review
                )
            )
        if reconstructed:
            self.review_files = tuple(reconstructed)
            self.review_selected = next(
                (ref for ref in reconstructed if ref.path == context.selected_file),
                None,
            )
        if context.recent_search_results and self.search_report is None:
            from searchify.cli.presentation import Report

            refs = tuple(
                FileReference(row.path, row.source)
                for row in context.recent_search_results
            )
            self.search_report = Report(
                "HISTORICAL SEARCH",
                (),
                (),
                (),
                (),
                ("Historical references only; no stored descriptions retained.",),
                (),
                None,
                references=refs,
                coverage=(
                    ("operation", "search"),
                    ("search_mode", "descriptions"),
                    ("retrieval_state", "historical"),
                ),
            )
            self.files = refs

    def observe_local_snapshot(self, facts):
        """Retain actual journal totals after indexing/processing, never run-count arithmetic."""
        from searchify.services.conversation_context import StatusObservation, stamp

        states = facts.get("statuses") or {}
        known = facts.get("database") == "available"
        pending_paths = [
            row["path"]
            for row in facts.get("records", ())
            if row.get("status") in ("pending", "processing", "stale")
        ][:20]
        self.conversation_context.last_local_sync_status = StatusObservation(
            facts.get("directory"),
            stamp(),
            "cached" if known else "unavailable",
            known,
            indexed=facts.get("indexed"),
            completed=states.get("completed"),
            pending=states.get("pending"),
            processing=states.get("processing"),
            skipped=states.get("skipped"),
            failed=states.get("failed"),
            files=pending_paths,
        )
        if self.conversation_context.last_cloud_verification:
            self.conversation_context.last_cloud_verification.freshness = "expired"

    def observe_status(self, action, code, report):
        """Promote only measured counts/filenames; cloud freshness belongs to the context."""
        from searchify.services.conversation_context import StatusObservation, stamp

        metadata = dict(report.coverage)
        rows = {key: value for _, values in report.sections for key, value in values}

        def count(key):
            value = metadata.get(key)
            return int(value) if isinstance(value, str) and value.isdecimal() else None

        folder = (
            metadata.get("directory")
            or metadata.get("folder")
            or action.get("directory")
            or self.directory
        )
        if folder is not None and not Path(folder).is_absolute():
            folder = None
        pending = rows.get("Pending")
        failed = rows.get("Failed")
        local = StatusObservation(
            folder,
            stamp(),
            "cached" if count("indexed_files") is not None else "unavailable",
            count("indexed_files") is not None,
            indexed=count("indexed_files"),
            completed=count("recorded_completed"),
            pending=int(pending)
            if isinstance(pending, str) and pending.isdecimal()
            else None,
            failed=int(failed)
            if isinstance(failed, str) and failed.isdecimal()
            else None,
        )
        for detail in report.details[:20]:
            if not detail or folder is None:
                continue
            path = Path(detail[0])
            path = path if path.is_absolute() else Path(folder) / path
            if ".." in path.parts:
                continue
            if any(
                value
                in (
                    "Local state: pending",
                    "Local state: processing",
                    "Local state: stale",
                )
                for value in detail[1:]
            ):
                local.files.append(str(path))
        self.conversation_context.last_local_sync_status = local
        if action.get("live"):
            cloud = StatusObservation(
                folder,
                metadata.get("verified_at")
                if metadata.get("verified_at") not in (None, "not verified")
                else stamp(),
                "live"
                if code == 0 and metadata.get("evidence_state") == "live observation"
                else "unavailable"
                if code
                else "cached",
                code == 0,
                cloud_records=count("cloud_records"),
                verified_files=count("cloud_verified"),
            )
            cloud.verification_state = (
                metadata.get("evidence_state")
                if metadata.get("evidence_state")
                in ("live observation", "partial observation")
                else "not verified"
            )
            for detail in report.details[:20]:
                if detail and folder and "Cloud state: Cloud verified" in detail[1:]:
                    path = Path(detail[0])
                    path = path if path.is_absolute() else Path(folder) / path
                    if ".." not in path.parts:
                        cloud.files.append(str(path))
            self.conversation_context.last_cloud_verification = cloud

    def clarify(self, request, question, kind="model", topic=None):
        repeated = (
            self.pending and self.pending["question"].casefold() == question.casefold()
        )
        self.pending_name_recall = False
        self.pending = {
            # Preserve constraints across clarification; bounded_context fails
            # closed rather than silently truncating the user's original goal.
            "request": request[:4000],
            "question": question[:400],
            "reply_kind": "yes-no"
            if re.match(
                r"^(?:would you like|do you want|should I|may I|can I)\b",
                question,
                re.IGNORECASE,
            )
            and not re.search(r"\bor\b", question, re.IGNORECASE)
            else "choice",
            "kind": kind,
            "topic": topic,
        }
        answer = (
            "I could not resolve that answer. Try a listed result number, a full folder path, or a literal searchify command."
            if repeated
            else "Question: " + question
        )
        output.line(answer)
        self.remember(request, answer)

    def _choose_file(self, number, request, topic):
        if number is not None:
            if not 1 <= number <= len(self.files):
                self.clarify(
                    request,
                    f"Choose a result from 1–{len(self.files)} in the last successful report.",
                    "result",
                    topic,
                )
                return None
            selected = self.files[number - 1]
        elif (
            re.search(r"\bprevious one\b", request, re.IGNORECASE)
            and self.previous_file
        ):
            selected = self.previous_file
        elif self.selected_file:
            selected = self.selected_file
        elif len(self.files) == 1:
            selected = self.files[0]
        else:
            choices = "; ".join(
                f"{n}. {Path(ref.path).name}" for n, ref in enumerate(self.files[:5], 1)
            )
            self.clarify(
                request, "Which result do you mean? " + choices, "result", topic
            )
            return None
        if selected != self.selected_file:
            self.previous_file = self.selected_file
        self.selected_file = selected
        self.subject = "file"
        self.pending = None
        return selected

    def follow_up(self, proposal, request):
        """Answer from current references or historical summaries without new file reads.

        Args:
            proposal: Validated follow-up topic and optional result number.
            request: Current turn used for reference/format resolution.

        Prints factual cached evidence, or a focused clarification when references
        are ambiguous. Historical summaries are labeled as unverified current state.
        """
        from searchify.ai.response_style import requested_format

        if proposal.topic == "conversation-history":
            from searchify.services.chat_history import render_summary

            if self.saved_chats:
                output.heading("SAVED CHAT SUMMARY")
                output.line(render_summary(self.saved_chats[0]["summary"]))
                output.line(
                    "Historical notes only; current files and online records have not been checked."
                )
            elif self.digest.turn_count:
                output.heading("THIS CHAT SO FAR")
                output.line(
                    render_summary(
                        self.digest.snapshot(self, self.chat_policy.summary_chars)
                    )
                )
                output.line(
                    "No previous saved chat is loaded. This recap has not been saved."
                )
            else:
                output.line(
                    "There is no saved previous chat or earlier discussion to recap yet."
                )
            return
        if (
            proposal.topic in ("previous-result", "previous-command")
            and self.last_result is None
            and self.saved_chats
        ):
            from searchify.services.chat_history import render_summary

            output.heading("SAVED CHAT SUMMARY")
            output.line(render_summary(self.saved_chats[0]["summary"]))
            output.line(
                "Historical notes only; current files and online records have not been checked."
            )
            return
        if (
            proposal.topic == "previous-result"
            and requested_format(request) == "paragraph"
        ):
            if self.last_report is not None:
                ui.show_cached(self.last_report, requested_format(request))
                output.line(
                    "From the previous approved result; nothing was read again."
                )
            else:
                output.line(
                    "There is no successful report to summarize yet. Ask me to inspect a folder first."
                )
            return
        if proposal.topic == "previous-command":
            output.line(
                "Last executed command: " + self.last_command.command
                if self.last_command
                else "No command has run in this session."
            )
            return
        if proposal.topic == "previous-result":
            if self.last_result:
                output.line(
                    f"Last command: {self.last_result['action']} · exit {self.last_result['exit_code']} · verification {'passed' if self.last_result['verified'] else 'needs attention'}"
                )
                for check in self.last_result["checks"]:
                    output.line(check)
            else:
                output.line("No command result is available yet.")
            return
        explicit_file = proposal.result is not None or bool(
            re.search(r"\b(file|result|first|second|third)\b", request, re.IGNORECASE)
        )
        if (
            not explicit_file
            and self.subject == "application"
            and proposal.topic == "explain"
        ):
            output.line(
                "Searchify helps you find and understand local files. I plan locally and ask before running commands."
            )
            return
        if not explicit_file and self.subject == "directory" and self.directory:
            output.line("Discussed folder: " + self.directory)
            if proposal.topic == "explain":
                output.line(
                    "I know its location; an approved inspection or importance review can explain its files."
                )
            return
        if (
            not explicit_file
            and self.subject == "command"
            and self.subject_action
            and proposal.topic == "explain"
        ):
            from searchify.cli.actions import DESCRIPTIONS

            output.line(self.subject_action + ": " + DESCRIPTIONS[self.subject_action])
            output.line(
                "This describes the capability, not an assertion that it succeeded."
            )
            return
        if not self.files:
            if proposal.topic == "location" and self.directory:
                output.line("Discussed folder: " + self.directory)
                return
            if self.last_plan and proposal.topic == "explain":
                output.line(self.last_plan.command + ": " + self.last_plan.description)
                output.line(
                    "This explains the command’s capability; it does not claim that it succeeded."
                )
            else:
                output.line(
                    "No file result is available yet. Ask to inspect this folder or run an importance review."
                )
            return
        ref = self._choose_file(proposal.result, request, proposal.topic)
        if ref is None:
            return
        if proposal.topic == "location":
            ui.report(
                "FILE LOCATION", summary=(("Location", ref.path),), remember=False
            )
        else:
            if (
                ref.kind in ("semantic", "metadata")
                and requested_format(request) == "auto"
            ):
                output.line(Path(ref.path).name + " — " + ref.path)
                if ref.kind == "semantic" and ref.evidence:
                    output.line(
                        "Its saved description says: " + ui.short(ref.evidence[0], 700)
                    )
                    output.line(
                        "This description may be out of date; I haven’t reopened the file."
                    )
                else:
                    output.line(
                        "I only have filename and size information for this result, so I can’t describe its contents yet."
                    )
                self.remember(request, "Discussed " + ref.path)
                return
            with ui.response_format(requested_format(request)):
                ui.report(
                    "FILE EVIDENCE",
                    summary=(("File", ref.path),),
                    columns=("Evidence",),
                    rows=[(value,) for value in ref.evidence[:6]],
                    notes=(
                        "From the previous approved result; no new file reads or AI calls.",
                        "Static importance evidence explains architectural relevance, not complete runtime behavior."
                        if ref.kind == "importance"
                        else "Only previously observed metadata or stored descriptions are available.",
                    ),
                    remember=False,
                )
        self.remember(request, "Discussed " + ref.path)

    def after_steps(self, operation):
        if operation == "show-python-files":
            files = [
                ref
                for ref in self.files
                if Path(ref.path).suffix.casefold() == ".py" and ref.kind != "folder"
            ]
            ui.report(
                "PYTHON FILES OBSERVED",
                summary=(("Shown", str(len(files))),),
                columns=("#", "File"),
                rows=[(str(n), ref.path) for n, ref in enumerate(files, 1)],
                details=[(ref.path, *ref.evidence) for ref in files],
                references=files,
                notes=(
                    "Filtered from the approved listing only; unlisted entries/subfolders were not searched.",
                ),
            )
            self.subject = "results"
            self.files = tuple(files)
            self.selected_file = None
            self.previous_file = None
            return
        files = [
            ref
            for ref in self.files
            if ref.kind != "folder"
            and (
                operation != "explain-first-python"
                or Path(ref.path).suffix.casefold() == ".py"
            )
        ]
        if not files:
            output.line(
                "No matching file was reported by the approved operation. There is no supported evidence to explain."
            )
            return
        chosen = files[0]
        self.selected_file = chosen
        self.subject = "file"
        self.follow_up(
            Proposal(intent="follow-up", topic="explain"), "Explain the selected result"
        )


def respond(proposal, request, memory, cwd, state=None):
    """Answers are derived from trusted metadata, never model-supplied prose."""
    if proposal.topic == "personal-name" and proposal.intent == "conversation":
        from searchify.cli.personal_memory import answer

        answer(request, memory)
        return
    if proposal.intent == "follow-up":
        memory.follow_up(proposal, request)
        return
    if proposal.intent == "unsupported":
        output.line(
            "That operation is not available here. I can search, inspect, review and manage registrations; I cannot edit/delete originals, run shell scripts or use cloud AI. Type /help for supported tasks."
        )
        memory.remember(request, "Unsupported operation; nothing ran.")
        return
    if proposal.intent == "conversation" and proposal.topic == "guidance":
        advice = proposal.guidance
        if advice is None:
            output.line("No validated explanation is available. Nothing was run.")
            return
        memory.pending = None
        memory.digest.historical_pending = None
        output.line(advice.answer)
        if advice.question:
            output.line(advice.question)
            memory.pending = {
                "request": request[:400],
                "question": advice.question,
                "kind": "guidance",
                "topic": None,
            }
        memory.last_guidance = {
            "capabilities": list(advice.capabilities),
            "question": advice.question,
        }
        memory.remember(
            request, advice.answer + (" " + advice.question if advice.question else "")
        )
        return
    if proposal.intent == "conversation":
        if proposal.topic != "greeting" or memory.subject is None:
            memory.subject = "application"
        if proposal.topic == "greeting":
            answer = (
                "You’re welcome. Ask another question whenever you’re ready."
                if re.fullmatch(r"(thanks|thank you)[.! ]*", request, re.IGNORECASE)
                else "Hi! Ask me to find a file, inspect this folder, or explain which files matter most."
            )
        elif proposal.topic == "about":
            answer = "Searchify helps you find and understand local files. I plan locally and ask before running commands."
        elif proposal.topic == "capability" and proposal.target:
            from searchify.cli.capabilities import planner_capabilities

            item = next(
                item for item in planner_capabilities() if item["id"] == proposal.target
            )
            memory.subject = "command"
            memory.subject_action = proposal.target
            answer = (
                item["command"] + ": " + item["purpose"] + " " + item["limitations"]
            )
        else:
            answer = "Try: what’s in this folder?; find lecture notes; which files matter most?; how many files finished syncing in Desktop?; explain sync; add a folder. I’ll show a plan before actions. /help lists supported tasks; /details expands results; /exit leaves."
    elif proposal.topic == "cwd":
        memory.directory = str(cwd)
        memory.subject = "directory"
        answer = "You're currently in " + str(cwd)
    elif proposal.topic == "discussed-directory":
        memory.subject = "directory"
        answer = "Discussed folder: " + (memory.directory or str(cwd))
    elif proposal.topic == "directories":
        answer = (
            (
                "Registered directories: "
                + str(len(state.folders))
                + "\n"
                + "\n".join(folder.path for folder in state.folders[:20])
            )
            if state.database != "unavailable"
            else "Registered directories could not be read. Try searchify doctor --offline."
        )
    elif proposal.topic == "privacy":
        answer = f"Assistant AI: Ollama, local only. Global summary provider: {state.summary_provider}; cloud policy: {state.cloud_access}. Folder restrictions remain enforced."
    else:
        answer = f"Indexed records: {state.indexed if state.indexed is not None else 'unknown'}; failed files: {state.failed if state.failed is not None else 'unknown'}. Use searchify status for full checks."
    output.line(answer)
    memory.remember(request, answer)
