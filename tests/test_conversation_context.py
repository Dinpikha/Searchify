"""Typed context authority, persistence, precedence and real evidence integration."""

import io
import json
import unittest
from contextlib import redirect_stdout
from dataclasses import is_dataclass
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from searchify.cli import content_review, output
from searchify.cli import presentation as ui
from searchify.cli.actions import Proposal, action_from_data
from searchify.cli.chat_history import save_summary, start
from searchify.cli.conversation import FileReference, SessionMemory
from searchify.cli.interaction import resolve_reply
from searchify.cli.review_followups import handle
from searchify.services.chat_history import (
    ChatPolicy,
    ChatSummaryStore,
    validate_summary,
)
from searchify.services.conversation_context import (
    CLOUD_TTL,
    REFERENCE_TTL,
    Confirmation,
    ConversationContext,
    PendingQuestion,
    RankedReference,
    StatusObservation,
    Workflow,
    bind_context,
    now,
)


class ConversationContextTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "docs").mkdir()
        self.guide = self.root / "docs" / "DEVELOPER_GUIDE.md"
        self.guide.write_text(
            "# Developer Guide\n## Architecture\n## Execution flow\nSYNTHETIC_BODY_NOT_RETAINED"
        )
        self.readme = self.root / "README.md"
        self.readme.write_text("# Quick Start\nSynthetic introduction")
        self.memory = SessionMemory()
        self.memory.cwd = str(self.root)
        self.memory.directory = str(self.root)
        self.memory.chat_id = str(uuid4())
        self.addCleanup(ui.clear_report)
        self.action = action_from_data(
            "inspect_folder",
            {"directory": str(self.root), "documentation": True, "read_contents": True},
        )

    def review(self, extra=0, limit=30):
        for index in range(extra):
            (self.root / "docs" / f"candidate-{index:02}.md").write_text(
                "# Quick Start\nSynthetic candidate"
            )
        with (
            patch("searchify.cli.output.is_interactive", return_value=True),
            patch("searchify.cli.output._console", return_value=None),
            patch("builtins.input", side_effect=["1", "yes"]),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(
                content_review.run(
                    SimpleNamespace(
                        directory=str(self.root), documentation=True, limit=limit
                    )
                ),
                0,
            )
        report = ui.latest_report()
        self.memory.requested(
            Proposal(action=self.action), "Recommend developer documentation"
        )
        self.memory.finished(self.action, 0, True, (), report)
        return report

    def ask(self, request, answers=()):
        self.memory.conversation_context.begin_turn(request, self.root)
        with (
            patch("searchify.cli.output.is_interactive", return_value=True),
            patch("searchify.cli.output._console", return_value=None),
            patch("builtins.input", side_effect=answers),
            redirect_stdout(io.StringIO()) as stream,
        ):
            self.assertTrue(handle(request, self.memory))
        return stream.getvalue()

    def test_model_is_actual_state_authority_not_mirrored_dictionary(self):
        context = self.memory.conversation_context
        self.assertTrue(is_dataclass(context))
        self.assertIsInstance(context, ConversationContext)
        self.memory.directory = str(self.root / "docs")
        self.assertEqual(context.active_folder, str(self.root / "docs"))
        context.active_folder = str(self.root)
        self.assertEqual(self.memory.directory, str(self.root))
        self.memory.pending = {
            "question": "Which file?",
            "kind": "result",
            "topic": "explain",
        }
        self.assertIsInstance(context.pending_question, PendingQuestion)
        self.assertIs(self.memory.pending, context.pending_question)
        self.memory.workflow = {
            "goal": "check status",
            "steps": ["status"],
            "remaining": ["status"],
        }
        self.assertIsInstance(context.workflow, Workflow)
        self.memory.workflow.update(stage=1, state="running")
        self.assertEqual(context.workflow.stage, 1)

    def test_actual_review_count_not_result_limit_populates_context(self):
        self.review(extra=23, limit=5)
        context = self.memory.conversation_context
        self.assertEqual(context.reviewed_file_count, 25)
        self.assertEqual(context.last_recommended_file, str(self.guide))
        self.assertEqual(context.last_intent, "recommend_document")
        self.assertEqual(context.last_successful_operation.name, "inspect_folder")
        self.assertEqual(context.ranked_documents[0].rank, 1)
        self.assertNotIn("SYNTHETIC_BODY_NOT_RETAINED", json.dumps(context.to_record()))
        self.assertIn("conversation_context", self.memory.context())

    def test_hash_versions_and_line_references_are_real(self):
        self.review()
        import hashlib

        evidence = self.memory.conversation_context.evidence_references[0]
        self.assertEqual(evidence.path, str(self.guide))
        self.assertEqual(
            evidence.digest, hashlib.sha256(self.guide.read_bytes()).hexdigest()
        )
        self.assertEqual(evidence.lines, [1, 2, 3])
        self.assertEqual(
            evidence.matches, ["developer guide", "architecture", "execution flow"]
        )
        self.assertTrue(evidence.id.startswith("review_"))

    def test_failed_and_cancelled_review_do_not_replace_success(self):
        self.review()
        prior = self.memory.conversation_context.last_successful_operation
        self.memory.finished(
            action_from_data("status", {"directory": str(self.root), "recorded": True}),
            1,
            False,
            (),
            None,
        )
        self.assertIs(self.memory.conversation_context.last_successful_operation, prior)
        self.memory.finished(self.action, 0, True, (), None)
        self.assertIs(self.memory.conversation_context.last_successful_operation, prior)

    def test_why_proof_and_second_document_need_no_model_or_reread(self):
        self.review()
        with (
            patch(
                "searchify.cli.review_followups.read_source",
                side_effect=AssertionError("No reread"),
            ),
            patch("socket.socket.connect", side_effect=AssertionError("No network")),
        ):
            self.assertIn("developer guide", self.ask("Why?").casefold())
            self.assertIn("Line", self.ask("Show me evidence."))
            self.assertIn("README.md", self.ask("What about the second-best document?"))
        self.assertEqual(
            self.memory.conversation_context.selected_file, str(self.readme)
        )
        self.assertEqual(
            self.memory.conversation_context.focus_paths,
            [str(self.guide), str(self.readme)],
        )

    def test_other_document_resolves_when_only_two_candidates(self):
        self.review()
        resolution = self.memory.conversation_context.resolve("The other document")
        self.assertEqual(resolution.paths, [str(self.readme)])

    def test_other_document_asks_when_multiple_alternatives(self):
        self.review(extra=2)
        self.assertEqual(
            self.memory.conversation_context.resolve("The other document").kind,
            "clarification",
        )

    def test_current_folder_beats_old_selection_and_registered_root(self):
        self.review()
        context = self.memory.conversation_context
        other = self.root / "other"
        other.mkdir()
        context.registered_root = str(self.root)
        context.set_folder(str(other))
        resolution = context.begin_turn("The folder I'm currently in", self.root)
        self.assertEqual(resolution.folder, str(self.root))
        self.assertEqual(context.active_folder, str(self.root))
        explicit = context.begin_turn("Find a file in another folder", self.root)
        self.assertEqual(explicit.kind, "none")

    def test_new_folder_does_not_resolve_unrelated_old_recommendation(self):
        self.review()
        context = self.memory.conversation_context
        other = self.root / "other"
        other.mkdir()
        context.set_folder(str(other))
        self.assertEqual(context.resolve("Why this one?").kind, "none")
        self.assertEqual(context.authorized_scopes, [])

    def test_new_explicit_request_overrides_pending_question(self):
        context = self.memory.conversation_context
        self.memory.pending = {"question": "Which file?", "request": "review docs"}
        self.memory.workflow = {
            "goal": "review",
            "steps": ["inspect_folder"],
            "state": "running",
        }
        context.begin_turn("Find README.md", self.root)
        self.assertIsNone(context.pending_question)
        self.assertEqual(context.workflow.state, "paused")
        self.assertEqual(
            context.resolve("Find evidence-based medicine notes").kind, "none"
        )

    def test_bare_yes_does_not_reuse_historical_confirmation(self):
        self.memory.pending = PendingQuestion(
            "May I read that file?", historical=True, reply_kind="yes-no"
        )
        answer = resolve_reply("yes", self.memory)
        self.assertTrue(answer.consumed)
        self.assertIn("historical", answer.message)

    def test_new_request_at_confirmation_is_queued_without_approval(self):
        context = self.memory.conversation_context
        context.pending_confirmation = Confirmation("status", str(self.root))
        with (
            bind_context(context),
            patch("builtins.input", return_value="Find README.md"),
        ):
            answer = output.prompt("Run this command? [y/N] ")
        self.assertEqual(answer, "n")
        self.assertEqual(context.deferred_request, "Find README.md")
        self.assertIsNone(context.to_record(persistent=True)["deferred_request"])

    def test_confirmation_reply_is_not_deferred(self):
        context = self.memory.conversation_context
        context.pending_confirmation = Confirmation("status", str(self.root))
        with bind_context(context), patch("builtins.input", return_value="yes"):
            self.assertEqual(output.prompt("Run?"), "yes")
        self.assertIsNone(context.deferred_request)

    def test_access_scopes_are_exact_bounded_expiring_and_not_restored(self):
        context = self.memory.conversation_context
        context.authorize(str(self.root), [str(self.guide)], "read_prefix", 100)
        self.assertTrue(context.can_read(str(self.guide), 100))
        self.assertFalse(context.can_read(str(self.guide), 101))
        self.assertFalse(context.can_read(str(self.readme), 10))
        with self.assertRaises(ValueError):
            context.authorize(str(self.root), ["/outside/file.md"], "read_prefix", 100)
        restored = ConversationContext.from_record(context.to_record(persistent=True))
        self.assertEqual(restored.authorized_scopes, [])
        context.expire(now() + timedelta(minutes=11))
        self.assertFalse(context.can_read(str(self.guide), 10))

    def test_stale_evidence_requires_confirmed_prefix_reread(self):
        self.review()
        self.guide.write_text("# Changed")
        self.assertIn("EVIDENCE CHANGED", self.ask("Verify the evidence", ["yes"]))
        evidence = self.memory.conversation_context.evidence_references[0]
        self.assertEqual(evidence.state, "stale")
        self.assertEqual(self.memory.conversation_context.authorized_scopes, [])

    def test_expired_evidence_is_not_presented_as_current_proof(self):
        self.review()
        context = self.memory.conversation_context
        context.evidence_references[0].reviewed_at = (
            now() - REFERENCE_TTL - timedelta(seconds=1)
        ).isoformat()
        self.assertIn("EVIDENCE EXPIRED", self.ask("Show me evidence"))

    def test_pending_confirmation_and_question_expire(self):
        context = self.memory.conversation_context
        context.pending_confirmation = Confirmation(
            "status",
            str(self.root),
            created_at=(now() - timedelta(minutes=11)).isoformat(),
        )
        context.pending_question = PendingQuestion(
            "Which folder?", created_at=(now() - timedelta(hours=2)).isoformat()
        )
        context.expire()
        self.assertIsNone(context.pending_confirmation)
        self.assertIsNone(context.pending_question)

    def test_cloud_transitions_live_cached_historical_expired(self):
        context = self.memory.conversation_context
        context.last_cloud_verification = StatusObservation(
            str(self.root),
            now().isoformat(),
            "live",
            True,
            cloud_records=35,
            verified_files=10,
        )
        context.begin_turn("Why?", self.root)
        self.assertEqual(context.last_cloud_verification.freshness, "cached")
        restored = ConversationContext.from_record(context.to_record(persistent=True))
        self.assertEqual(restored.last_cloud_verification.freshness, "historical")
        restored.expire(now() + CLOUD_TTL + timedelta(seconds=1))
        self.assertEqual(restored.last_cloud_verification.freshness, "expired")
        self.assertEqual(restored.last_cloud_verification.verified_files, 10)

    def test_those_synced_files_uses_verified_filename_evidence(self):
        context = self.memory.conversation_context
        context.last_cloud_verification = StatusObservation(
            str(self.root),
            now().isoformat(),
            "cached",
            True,
            files=[str(self.guide)],
            verified_files=1,
        )
        resolution = context.resolve("Those synced files")
        self.assertEqual(resolution.kind, "synced_files")
        self.assertEqual(resolution.paths, [str(self.guide)])

    def test_remaining_files_use_known_scope_without_inventing_eligibility(self):
        context = self.memory.conversation_context
        context.last_local_sync_status = StatusObservation(
            str(self.root),
            now().isoformat(),
            "cached",
            True,
            pending=1,
            files=[str(self.readme)],
        )
        resolution = context.resolve("How long would the remaining files take?")
        self.assertEqual(resolution.kind, "remaining")
        self.assertEqual(resolution.folder, str(self.root))
        self.assertEqual(resolution.paths, [str(self.readme)])

    def test_roundtrip_existing_local_store_retains_context_not_source_or_approval(
        self,
    ):
        self.review(extra=23, limit=5)
        self.ask("What about the second-best document?")
        context = self.memory.conversation_context
        context.pending_confirmation = Confirmation("status", str(self.root))
        context.workflow = Workflow(
            "Check cloud", ["status"], 1, str(self.root), "interrupted", ["status"]
        )
        context.authorize(str(self.root), [], "cloud_read")
        store = ChatSummaryStore(self.root / "chats.sqlite")
        with redirect_stdout(io.StringIO()):
            self.assertTrue(save_summary(self.memory, store))
        saved = store.load(self.memory.chat_id)
        self.assertIn("conversation_context", saved["summary"])
        self.assertNotIn("SYNTHETIC_BODY_NOT_RETAINED", str(saved["summary"]))
        restored = SessionMemory()
        restored.cwd = str(self.root)
        with redirect_stdout(io.StringIO()):
            start(
                SimpleNamespace(resume=self.memory.chat_id),
                restored,
                store,
                ChatPolicy(),
            )
        self.assertIsInstance(restored.conversation_context, ConversationContext)
        self.assertEqual(restored.conversation_context.reviewed_file_count, 25)
        self.assertIsNone(restored.conversation_context.pending_confirmation)
        self.assertEqual(restored.conversation_context.authorized_scopes, [])
        self.assertEqual(restored.conversation_context.workflow.state, "paused")
        self.assertEqual(restored.conversation_context.selected_file, str(self.readme))

    def test_legacy_summaries_without_new_field_still_load(self):
        summary = self.memory.digest.snapshot(self.memory, 6000)
        summary.pop("conversation_context")
        self.assertNotIn("conversation_context", validate_summary(summary))
        store = ChatSummaryStore(self.root / "old.sqlite")
        chat_id = str(uuid4())
        store.save(chat_id, None, summary, 6000)
        restored = SessionMemory()
        with redirect_stdout(io.StringIO()):
            start(SimpleNamespace(resume=chat_id), restored, store, ChatPolicy())
        self.assertTrue(restored.conversation_context.restored)

    def test_version_zero_flat_record_migrates_without_approval(self):
        restored = ConversationContext.from_record(
            {
                "schema_version": 0,
                "active_folder": str(self.root),
                "reviewed_files": 25,
                "last_recommended_file": str(self.guide),
                "pending_question": "Which document?",
            }
        )
        self.assertEqual(restored.schema_version, 1)
        self.assertEqual(restored.reviewed_file_count, 25)
        self.assertTrue(restored.pending_question.historical)
        self.assertEqual(restored.authorized_scopes, [])

    def test_invalid_schema_credentials_types_and_paths_rejected(self):
        for value in (
            {"schema_version": 2},
            {"schema_version": True},
            {"schema_version": 1, "api_key": "secret"},
            {"schema_version": 1, "reviewed_file_count": True},
            {"schema_version": 1, "selected_file": "../outside"},
            {"schema_version": 1, "updated_at": "not a timestamp"},
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ConversationContext.from_record(value)

    def test_invalid_workflow_update_does_not_mutate_valid_state(self):
        workflow = Workflow("status", ["status"])
        with self.assertRaises(ValueError):
            workflow.update(stage=4)
        self.assertEqual(workflow.stage, 0)
        with self.assertRaises(ValueError):
            workflow.update(credentials="secret")

    def test_record_budget_is_bounded_and_does_not_truncate_paths(self):
        self.review(extra=23)
        record = self.memory.conversation_context.to_record(
            persistent=True, max_chars=4000
        )
        self.assertLessEqual(len(json.dumps(record, ensure_ascii=True)), 4000)
        self.assertEqual(record["active_folder"], str(self.root))
        self.assertEqual(record["last_recommended_file"], str(self.guide))

    def test_paused_workflow_resolves_for_replanning_not_execution(self):
        context = self.memory.conversation_context
        context.workflow = Workflow(
            "Check cloud", ["status"], 1, str(self.root), "interrupted", ["status"]
        )
        restored = ConversationContext.from_record(context.to_record(persistent=True))
        resolution = restored.begin_turn("Resume that task", self.root)
        self.assertEqual(resolution.kind, "workflow")
        self.assertEqual(restored.workflow.state, "paused")
        self.assertIsNone(restored.pending_confirmation)
        self.assertEqual(restored.authorized_scopes, [])

    def test_context_is_in_planner_payload_with_real_dynamic_values(self):
        self.review()
        payload = self.memory.context()["conversation_context"]
        self.assertEqual(payload["active_folder"], str(self.root))
        self.assertEqual(payload["reviewed_file_count"], 2)
        self.assertEqual(payload["evidence_references"][0]["path"], str(self.guide))
        self.assertNotIn("SYNTHETIC_BODY_NOT_RETAINED", json.dumps(payload))

    def test_semantic_reference_is_tied_to_known_local_index_version(self):
        import hashlib

        digest = hashlib.sha256(self.guide.read_bytes()).hexdigest()
        reference = FileReference(
            str(self.guide),
            "semantic",
            ("Synthetic stored description",),
            content_hash=digest,
        )
        context = self.memory.conversation_context
        context.remember_references([reference])
        self.assertEqual(context.recent_search_results[0].version_hash, digest)
        self.assertEqual(context.recent_search_results[0].version_kind, "local-index")
        self.assertTrue(context.evidence_reference.startswith("index_"))

    def test_deleted_file_marks_reference_unavailable_without_claiming_hash_change(
        self,
    ):
        self.review()
        self.guide.unlink()
        self.assertIn("could not safely validate", self.ask("Verify those", ["yes"]))
        self.assertEqual(
            self.memory.conversation_context.evidence_references[0].state, "unavailable"
        )

    def test_recorded_context_contains_no_credentials_or_live_grants(self):
        context = self.memory.conversation_context
        context.pending_question = PendingQuestion(
            "Use password=SYNTHETIC_NOT_A_REAL_SECRET?"
        )
        record = context.to_record(persistent=True)
        self.assertNotIn("SYNTHETIC_NOT_A_REAL_SECRET", json.dumps(record))
        self.assertIsNone(record["pending_confirmation"])
        self.assertEqual(record["authorized_scopes"], [])

    def test_registration_is_rebound_from_current_registry_after_restore(self):
        context = self.memory.conversation_context
        context.registered_root = str(self.root)
        restored = ConversationContext.from_record(context.to_record(persistent=True))
        self.assertIsNone(restored.registered_root)
        restored.reconcile_roots([str(self.root)])
        self.assertEqual(restored.registered_root, str(self.root))
        restored.reconcile_roots([])
        self.assertIsNone(restored.registered_root)

    def test_truncated_saved_goal_is_explicitly_marked(self):
        context = self.memory.conversation_context
        context.workflow = Workflow(
            goal="Synthetic task " + ("x" * 1000),
            steps=["status"],
            directory=str(self.root),
            state="interrupted",
            remaining=["status"],
        )
        record = context.to_record(persistent=True)
        self.assertTrue(record["workflow"]["goal_truncated"])
        self.assertLessEqual(len(record["workflow"]["goal"]), 600)
        self.assertEqual(record["workflow"]["state"], "paused")

    def test_resumed_here_is_bound_to_original_folder_not_new_cwd(self):
        from searchify.ai.status_request import status_proposal

        other = self.root / "new-cwd"
        other.mkdir()
        context = self.memory.conversation_context
        context.workflow = Workflow(
            "Check live cloud for here",
            ["status"],
            1,
            str(self.root),
            "interrupted",
            ["status"],
        )
        context.begin_turn("Resume that task", other)
        plan = status_proposal(
            "Check live cloud for here Resume only remaining operations: status",
            {
                "location": {"working_directory": str(other)},
                "conversation": {"conversation_context": context.to_record()},
            },
        )
        self.assertEqual(plan.action.get("directory"), str(self.root))

    def test_unknown_permission_cannot_become_a_read_grant(self):
        with self.assertRaises(ValueError):
            self.memory.conversation_context.authorize(
                str(self.root), [str(self.guide)], "write_source", 100
            )

    def test_reference_expiration_is_not_extended_by_unrelated_chat_activity(self):
        context = self.memory.conversation_context
        reference = RankedReference(
            str(self.guide),
            1,
            "semantic",
            observed_at=(now() - REFERENCE_TTL - timedelta(seconds=1)).isoformat(),
        )
        context.recent_search_results = [reference]
        context.reference_source = "search"
        context.last_recommended_file = str(self.guide)
        context.begin_turn("hello", self.root)
        self.assertEqual(context.recent_search_results, [])
        self.assertIsNone(context.last_recommended_file)

    def test_selected_tail_reference_survives_bounded_save_and_restore(self):
        self.review(extra=23)
        selected = self.memory.review_files[24]
        self.memory.selected_file = selected
        self.assertEqual(
            self.memory.conversation_context.resolve("Why this one?").paths,
            [selected.path],
        )
        store = ChatSummaryStore(self.root / "tail.sqlite")
        with redirect_stdout(io.StringIO()):
            self.assertTrue(save_summary(self.memory, store))
        restored = SessionMemory()
        restored.cwd = str(self.root)
        with redirect_stdout(io.StringIO()):
            start(
                SimpleNamespace(resume=self.memory.chat_id),
                restored,
                store,
                ChatPolicy(),
            )
        self.assertEqual(restored.conversation_context.selected_file, selected.path)
        self.assertTrue(any(ref.path == selected.path for ref in restored.review_files))

    def test_omitted_original_rank_is_not_silently_renumbered(self):
        context = self.memory.conversation_context
        context.reference_source = "review"
        context.ranked_documents = [
            RankedReference(str(self.guide), 1, "content-review"),
            RankedReference(str(self.readme), 25, "content-review"),
        ]
        self.assertEqual(
            context.resolve("What about the second-best document?").kind,
            "clarification",
        )
        self.assertEqual(
            context.resolve("Show evidence for #25").paths, [str(self.readme)]
        )

    def test_local_sync_snapshot_uses_journal_counts_and_invalidates_old_cloud_check(
        self,
    ):
        context = self.memory.conversation_context
        context.last_cloud_verification = StatusObservation(
            str(self.root), now().isoformat(), "cached", True, verified_files=1
        )
        self.memory.observe_local_snapshot(
            {
                "directory": str(self.root),
                "database": "available",
                "indexed": 12,
                "statuses": {
                    "completed": 7,
                    "pending": 2,
                    "processing": 1,
                    "failed": 1,
                    "skipped": 1,
                },
                "records": [{"path": str(self.guide), "status": "pending"}],
            }
        )
        observed = context.last_local_sync_status
        self.assertEqual(observed.completed, 7)
        self.assertEqual(observed.pending, 2)
        self.assertEqual(observed.processing, 1)
        self.assertEqual(context.last_cloud_verification.freshness, "expired")
        self.assertEqual(context.last_cloud_verification.verified_files, 1)

    def test_intermediate_report_preserves_unfinished_goal_for_resume(self):
        self.memory.workflow = Workflow(
            "Sync this folder", ["sync"], 1, str(self.root), "interrupted", ["sync"]
        )
        self.memory.workflow = Workflow(
            "Check status", ["status"], 0, str(self.root), "running", ["status"]
        )
        self.assertEqual(
            self.memory.conversation_context.suspended_workflow.goal, "Sync this folder"
        )
        self.memory.workflow.update(state="completed", remaining=[])
        restored = ConversationContext.from_record(
            self.memory.conversation_context.to_record(persistent=True)
        )
        self.assertEqual(
            restored.begin_turn("Resume that task", self.root).kind, "workflow"
        )
        self.assertEqual(restored.workflow.goal, "Sync this folder")
        self.assertEqual(restored.workflow.remaining, ["sync"])
        self.assertIsNone(restored.pending_confirmation)

    def test_suspended_goal_is_redacted_and_never_carries_an_approval(self):
        context = self.memory.conversation_context
        context.suspended_workflow = Workflow(
            "Use password=SYNTHETIC_VALUE", ["status"], state="interrupted"
        )
        record = context.to_record(persistent=True)
        self.assertNotIn("SYNTHETIC_VALUE", json.dumps(record))
        self.assertEqual(record["suspended_workflow"]["state"], "paused")
        self.assertEqual(record["authorized_scopes"], [])
