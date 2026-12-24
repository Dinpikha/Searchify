"""Composed status, real retrieval boundaries, minimal exit and contextual evidence."""

import io
import sqlite3
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from searchify.ai.answer_requirements import validate_answer
from searchify.ai.search_request import mode_for, search_proposal
from searchify.ai.status_components import report_scope, requirements
from searchify.ai.status_request import evidence_mode, status_proposal
from searchify.cli import legacy
from searchify.cli import presentation as ui
from searchify.cli.actions import PlanError, Proposal, action_from_data
from searchify.cli.chat_history import save_summary, summary_request
from searchify.cli.conversation import SessionMemory
from searchify.cli.search_diagnostics import followup, unavailable
from searchify.core.file_registry import FileRegistry
from searchify.services.chat_history import ChatSummaryStore
from searchify.services.cloud_status import verify_cloud
from searchify.services.search_policy import candidate_reason


class ComposedSearchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = self.root / "index.db"
        self.folder = self.root / "Searchify"
        self.folder.mkdir()
        self.file = self.folder / "notes.md"
        self.file.write_text("# Synthetic vector databases\nNot private user data")
        self.registry = FileRegistry(self.db)
        self.root_id = self.registry.register(self.folder)
        stat = self.file.stat()
        self.entry = {
            "path": str(self.file),
            "root_id": self.root_id,
            "filename": self.file.name,
            "extension": ".md",
            "size_bytes": stat.st_size,
            "modified_ns": stat.st_mtime_ns,
            "change": "new",
            "content_hash": "synthetic",
        }
        self.registry.refresh([self.entry])
        self.registry.save_state(self.entry, "pending")
        self.context = {
            "location": {"working_directory": str(self.folder)},
            "folders": [{"path": str(self.folder)}],
            "conversation": {"discussed_directory": str(self.folder)},
        }
        self.addCleanup(ui.clear_report)

    def search(self, rows=(), error=None, scope=None):
        with (
            patch(
                "searchify.cli.workspace.local_paths",
                return_value=(self.db, self.root / "reports"),
            ),
            patch("searchify.services.search_service.SearchService") as service,
            patch("searchify.cli.output.is_interactive", return_value=True),
            patch("searchify.cli.output._console", return_value=None),
            redirect_stdout(io.StringIO()) as stream,
        ):
            service.return_value.search.side_effect = error
            service.return_value.search.return_value = list(rows)
            code = legacy.search(
                SimpleNamespace(
                    query="vector databases",
                    semantic=True,
                    limit=10,
                    directory=scope,
                    details=False,
                )
            )
        return code, stream.getvalue(), service

    def row(self, path=None, **extra):
        return {
            "path": str(path or self.file),
            "summary": "Synthetic notes about vector databases.",
            "similarity": 0.8,
            **extra,
        }

    def test_exact_combined_request_selects_single_live_operation(self):
        for request in (
            "Tell me about Searchify sync + cloud.",
            "Show Searchify sync + cloud status.",
            "Give me a complete report.",
            "Is everything synchronized?",
            "What's saved locally and what's saved on the cloud?",
            "Check my cloud records and local sync progress.",
            "Give me the full synchronization report.",
        ):
            with self.subTest(request=request):
                plan = status_proposal(request, self.context)
                self.assertEqual(plan.action.name, "status")
                self.assertTrue(plan.action.get("live"))
                self.assertFalse(plan.action.get("scan"))
                facets = requirements(request)
                self.assertTrue(facets.requires_network)
                self.assertFalse(facets.mutates_data)
                self.assertIn("reconcile_versions", facets.operations)

    def test_missing_component_is_rejected_before_execution(self):
        with self.assertRaises(PlanError):
            validate_answer(
                Proposal(
                    action=action_from_data(
                        "status",
                        {
                            "directory": str(self.folder),
                            "offline": True,
                            "recorded": True,
                        },
                    )
                ),
                "Give me a complete report",
            )

    def test_cloud_filename_question_requires_filename_results(self):
        plan = status_proposal("Which files are saved in Supabase?", self.context)
        self.assertTrue(plan.action.get("live"))
        self.assertTrue(plan.action.get("files"))

    def test_offline_complete_keeps_cloud_explicitly_unknown(self):
        from searchify.cli.workspace import status

        with (
            report_scope("Give me a complete report offline"),
            patch(
                "searchify.cli.workspace.local_paths",
                return_value=(self.db, self.root / "reports"),
            ),
            patch(
                "searchify.cli.cloud_connection.check_live",
                side_effect=AssertionError("No network"),
            ),
            patch("searchify.cli.output.is_interactive", return_value=True),
            redirect_stdout(io.StringIO()) as stream,
        ):
            status(
                SimpleNamespace(
                    directory=str(self.folder), recorded=True, offline=True, files=False
                )
            )
        self.assertIn("COMPLETE STATUS", stream.getvalue())
        self.assertIn("Unknown", stream.getvalue())
        self.assertEqual(
            evidence_mode("Check the live cloud database but stay offline"), "conflict"
        )

    def test_consolidated_live_report_uses_actual_snapshot_once(self):
        from searchify.cli.status_report import render_live

        repo = Mock()
        repo.read.return_value = {
            "files": [],
            "files_after": [],
            "summaries": [],
            "embeddings": [],
        }
        result = verify_cloud(self.db, self.folder, repository=repo)
        with (
            report_scope("Give me a complete report"),
            patch("searchify.cli.output.is_interactive", return_value=True),
            patch("searchify.cli.output._console", return_value=None),
            redirect_stdout(io.StringIO()) as stream,
        ):
            render_live(result)
        text = stream.getvalue()
        self.assertEqual(text.count("COMPLETE STATUS"), 1)
        self.assertIn("Indexed files: 1", text)
        self.assertIn("Visible cloud records: 0", text)
        self.assertIn("Verified synced files: 0", text)
        repo.read.assert_called_once()

    def test_pending_filenames_come_from_local_records(self):
        from searchify.cli.workspace import status

        plan = status_proposal("Which files are still pending?", self.context)
        self.assertFalse(plan.action.get("live"))
        with (
            report_scope("Which files are still pending?"),
            patch(
                "searchify.cli.workspace.local_paths",
                return_value=(self.db, self.root / "reports"),
            ),
            patch("searchify.cli.output.is_interactive", return_value=True),
            patch("searchify.cli.output._console", return_value=None),
            redirect_stdout(io.StringIO()) as stream,
        ):
            status(
                SimpleNamespace(
                    directory=str(self.folder), recorded=True, offline=True, files=False
                )
            )
        self.assertIn("notes.md", stream.getvalue())
        self.assertIn("pending", stream.getvalue())

    def test_sync_action_is_not_reclassified_as_combined_status(self):
        self.assertIsNone(requirements("Can you sync this folder to cloud?"))
        self.assertIsNone(requirements("Explain the sync command and cloud storage"))

    def test_conceptual_queries_use_semantic_existing_search(self):
        for request in (
            "Find a file explaining vector databases.",
            "Find the document explaining Searchify architecture.",
            "Which file talks about cloud authentication?",
            "Find my notes about database synchronization.",
            "Where is the file explaining how claims and leases work?",
            "Find something related to vector embeddings.",
            "Which document should I read to understand this project?",
        ):
            with self.subTest(request=request):
                plan = search_proposal(request, self.context)
                self.assertEqual(plan.action.name, "search")
                self.assertTrue(plan.action.get("semantic"))
                self.assertEqual(plan.action.get("directory"), str(self.folder))

    def test_exact_filename_is_lexical_without_embedding(self):
        plan = search_proposal("Find README.md.", self.context)
        self.assertFalse(plan.action.get("semantic"))
        self.assertEqual(plan.action.get("query"), "README.md")
        self.assertIsNone(
            mode_for("find the most important Python file and explain what it does")
        )

    def test_query_embedding_service_called_once_and_sources_never_read(self):
        with patch(
            "searchify.core.extractor.extract_content",
            side_effect=AssertionError("No source read"),
        ):
            code, text, service = self.search([self.row()])
        self.assertEqual(code, 0)
        service.return_value.search.assert_called_once_with(
            "vector databases", limit=10
        )
        self.assertIn("stored summary", self.ask_evidence().casefold())
        self.assertNotIn("Not private user data", text)

    def ask_evidence(self):
        memory = SessionMemory()
        report = ui.latest_report()
        memory.finished(
            action_from_data("search", {"query": "vector databases", "semantic": True}),
            0,
            True,
            (),
            report,
        )
        with (
            patch("searchify.cli.output._console", return_value=None),
            redirect_stdout(io.StringIO()) as stream,
        ):
            self.assertTrue(
                followup("Show me evidence for that recommendation.", memory)
            )
        return stream.getvalue()

    def test_empty_retrieval_diagnoses_compatibility_not_absent_files(self):
        code, text, _ = self.search([])
        self.assertEqual(code, 0)
        self.assertIn("Missing embeddings", text)
        self.assertIn("permissions", text)
        self.assertNotIn("Try syncing all", text)
        report = ui.latest_report()
        memory = SessionMemory()
        memory.search_report = report
        with redirect_stdout(io.StringIO()) as stream:
            self.assertTrue(followup("No results? Why?", memory))
        self.assertIn("No compatible visible candidates", stream.getvalue())

    def test_expired_auth_is_unavailable_not_no_results(self):
        from searchify.supabase_client import AuthenticationError

        code, text, _ = self.search(
            error=AuthenticationError(
                "SYNTHETIC_PRIVATE_PROVIDER_BODY", reason="expired"
            )
        )
        self.assertEqual(code, 1)
        self.assertIn("SEARCH UNAVAILABLE", text)
        self.assertIn("authentication required", text)
        self.assertNotIn("SYNTHETIC_PRIVATE_PROVIDER_BODY", text)

    def test_network_failure_never_claims_zero_relevant_files(self):
        code, text, _ = self.search(error=TimeoutError("SYNTHETIC_SECRET"))
        self.assertEqual(code, 1)
        self.assertIn("unavailable", text)
        self.assertNotIn("SYNTHETIC_SECRET", text)
        self.assertNotIn("0 matches", text)

    def test_missing_index_does_not_contact_embedding_or_cloud(self):
        with patch.object(FileRegistry, "metadata", return_value={}):
            code, text, service = self.search()
        self.assertEqual(code, 1)
        service.assert_not_called()
        self.assertIn("INDEX INCOMPLETE", text)

    def test_policy_drops_unregistered_excluded_changed_and_unindexed_rows(self):
        outside = self.root / "outside.md"
        outside.write_text("unregistered")
        unindexed = self.folder / "unindexed.md"
        unindexed.write_text("not indexed")
        code, text, _ = self.search(
            [
                self.row(outside, summary="OUTSIDE_MARKER"),
                self.row(unindexed, summary="UNINDEXED_MARKER"),
                self.row(),
            ]
        )
        self.assertEqual(code, 0)
        self.assertNotIn("OUTSIDE_MARKER", text)
        self.assertNotIn("UNINDEXED_MARKER", text)
        self.file.write_text("changed contents and size")
        code, text, _ = self.search([self.row(summary="STALE_MARKER")])
        self.assertNotIn("STALE_MARKER", text)
        self.assertIn("changed since indexing", text)

    def test_nested_root_rules_and_links_remain_authoritative(self):
        nested = self.folder / "nested"
        nested.mkdir()
        file = nested / "secret.md"
        file.write_text("synthetic")
        from searchify.core.scanner import DirectoryRules

        nested_id = self.registry.register(nested, DirectoryRules(exclude=["*"]))
        directories = sorted(
            self.registry.directories(),
            key=lambda row: len(Path(row["path"]).parts),
            reverse=True,
        )
        rules = {row["id"]: self.registry.rules(row["id"]) for row in directories}
        self.assertEqual(
            candidate_reason(
                self.row(file), directories, rules, self.registry.metadata()
            ),
            "excluded by current rules",
        )
        self.assertTrue(nested_id)
        linked = self.folder / "link.md"
        linked.symlink_to(self.file)
        self.assertIn(
            "linked",
            candidate_reason(
                self.row(linked), directories, rules, self.registry.metadata()
            ),
        )

    def test_different_model_or_invalid_vector_has_controlled_diagnostic(self):
        with (
            patch("searchify.cli.output._console", return_value=None),
            redirect_stdout(io.StringIO()) as stream,
        ):
            unavailable(
                ValueError("Expected 768 finite numeric embedding dimensions."), "query"
            )
        self.assertIn("incompatible or invalid", stream.getvalue())

    def test_save_summary_and_exit_is_concise_and_persistent(self):
        memory = SessionMemory()
        memory.chat_id = str(uuid4())
        memory.remember("Synthetic question", "Synthetic answer")
        store = ChatSummaryStore(self.root / "chats.sqlite")
        with redirect_stdout(io.StringIO()) as stream:
            handled, leave = summary_request("Save summary and exit.", memory, store)
        self.assertTrue(handled)
        self.assertTrue(leave)
        self.assertEqual(
            stream.getvalue().strip(), "Conversation summary saved locally."
        )
        self.assertNotIn(memory.chat_id, stream.getvalue())
        self.assertIsNotNone(store.load(memory.chat_id))
        with redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(
                summary_request("Show me the saved summary.", memory, store),
                (True, False),
            )
        self.assertIn("Synthetic", shown.getvalue())

    def test_save_failure_keeps_chat_and_does_not_claim_success(self):
        memory = SessionMemory()
        memory.chat_id = str(uuid4())
        store = Mock()
        store.save.side_effect = sqlite3.OperationalError("SECRET")
        with redirect_stdout(io.StringIO()) as stream:
            handled, leave = summary_request("Save and exit", memory, store)
        self.assertTrue(handled)
        self.assertFalse(leave)
        self.assertIn("still open", stream.getvalue())
        self.assertNotIn("SECRET", stream.getvalue())

    def test_generic_save_and_plain_exit_do_not_implicitly_save(self):
        memory = SessionMemory()
        store = Mock()
        for request in ("save", "exit", "yes", "cancel"):
            self.assertEqual(summary_request(request, memory, store), (False, False))
        store.save.assert_not_called()

    def test_saved_search_restores_reference_without_summary_or_authority(self):
        from searchify.cli.chat_history import start
        from searchify.services.chat_history import ChatPolicy

        self.search([self.row(summary="SYNTHETIC_DERIVED_EVIDENCE")])
        memory = SessionMemory()
        memory.chat_id = str(uuid4())
        memory.finished(
            action_from_data("search", {"query": "vector databases", "semantic": True}),
            0,
            True,
            (),
            ui.latest_report(),
        )
        memory.selected_file = memory.search_report.references[0]
        store = ChatSummaryStore(self.root / "saved.sqlite")
        with redirect_stdout(io.StringIO()):
            self.assertTrue(save_summary(memory, store))
        saved = store.load(memory.chat_id)
        self.assertNotIn("SYNTHETIC_DERIVED_EVIDENCE", str(saved["summary"]))
        restored = SessionMemory()
        with redirect_stdout(io.StringIO()):
            start(SimpleNamespace(resume=memory.chat_id), restored, store, ChatPolicy())
        self.assertEqual(restored.selected_file.path, str(self.file))
        self.assertIsNone(restored.pending)
        self.assertIsNone(restored.last_command)
        with (
            patch("searchify.cli.output._console", return_value=None),
            redirect_stdout(io.StringIO()) as stream,
        ):
            self.assertTrue(followup("Show evidence", restored))
        self.assertIn("Historical reference only", stream.getvalue())

    def test_selected_file_cloud_followup_keeps_parent_and_file_scope(self):
        context = {
            **self.context,
            "conversation": {
                **self.context["conversation"],
                "selected_file": str(self.file),
            },
        }
        plan = status_proposal("Is it saved on cloud?", context)
        self.assertTrue(plan.action.get("live"))
        self.assertTrue(plan.action.get("files"))
        self.assertEqual(plan.action.get("directory"), str(self.folder))

    def test_complete_request_uses_no_model_calls(self):
        from searchify.ai.command_planner import CommandPlanner

        small = Mock(model_name="small")
        large = Mock(model_name="large")
        plan = CommandPlanner(large, router_client=small).propose(
            "Give me a complete report.", self.context
        )
        self.assertTrue(plan.action.get("live"))
        small.post.assert_not_called()
        large.post.assert_not_called()

    def test_freshness_failure_is_cached_with_evidence_requirements_not_sync(self):
        self.search([self.row()])
        memory = SessionMemory()
        memory.search_report = ui.latest_report()
        memory.last_report = memory.search_report
        with (
            patch(
                "searchify.cli.session.execute",
                side_effect=AssertionError("No automatic execution"),
            ),
            redirect_stdout(io.StringIO()),
        ):
            self.assertTrue(
                followup("Show me evidence for that recommendation.", memory)
            )
        self.assertEqual(memory.selected_file.path, str(self.file))

    def test_new_explicit_search_is_not_overridden_by_old_evidence(self):
        self.search([self.row()])
        memory = SessionMemory()
        memory.search_report = ui.latest_report()
        memory.last_report = memory.search_report
        self.assertFalse(followup("Find a file about evidence-based medicine", memory))
        from searchify.cli.review_followups import handle

        self.assertFalse(handle("Find a file about evidence-based medicine", memory))

    def test_exact_path_keeps_its_parent_scope(self):
        plan = search_proposal('Find "/synthetic/project docs/README.md"', self.context)
        self.assertEqual(plan.action.get("directory"), "/synthetic/project docs")
        self.assertEqual(plan.action.get("query"), "README.md")
        self.assertFalse(plan.action.get("semantic"))

    def test_selected_filename_report_displays_requested_file_state(self):
        from searchify.cli.status_report import render_live

        repo = Mock()
        repo.read.return_value = {
            "files": [],
            "files_after": [],
            "summaries": [],
            "embeddings": [],
        }
        result = verify_cloud(self.db, self.folder, repository=repo)
        with (
            report_scope("Is it saved on cloud?", selected_file=str(self.file)),
            patch("searchify.cli.output.is_interactive", return_value=True),
            patch("searchify.cli.output._console", return_value=None),
            redirect_stdout(io.StringIO()) as stream,
        ):
            render_live(result, show_files=True)
        self.assertIn("Requested file state: Not visible", stream.getvalue())
        self.assertIn("notes.md", stream.getvalue())

    def test_historical_search_context_rejects_body_or_arbitrary_fields(self):
        from searchify.services.search_context import validate

        with self.assertRaises(ValueError):
            validate(
                {
                    "mode": "descriptions",
                    "scope": str(self.folder),
                    "files": [
                        {
                            "path": str(self.file),
                            "kind": "semantic",
                            "summary": "DO_NOT_RETAIN",
                        }
                    ],
                }
            )

    def test_explicit_recorded_report_does_not_enable_cloud(self):
        self.assertEqual(
            evidence_mode("Give me a complete recorded report"), "recorded"
        )
        self.assertFalse(
            requirements("Give me a complete recorded report").requires_network
        )

    def test_search_report_context_prunes_optional_references_without_truncating_paths(
        self,
    ):
        from searchify.services.chat_history import bounded_context, encoded

        value = {
            "history": [],
            "saved_chats": [],
            "session_summary": {},
            "recent_search": {
                "files": [{"path": "/synthetic/" + "x" * 3000} for _ in range(5)]
            },
            "selected_file": "/synthetic/selected.md",
        }
        compact = bounded_context(value, 6000)
        self.assertLessEqual(len(encoded(compact)), 6000)
        self.assertEqual(compact["selected_file"], "/synthetic/selected.md")

    def test_rank_fusion_deduplicates_and_combines_actual_rankings(self):
        from searchify.retrieval.fusion import reciprocal_rank_fusion

        a = {"path": "/synthetic/a", "summary": "real summary", "similarity": 0.8}
        b = {"path": "/synthetic/b", "summary": "filename only", "similarity": None}
        rows = reciprocal_rank_fusion([a], [b, a], 2)
        self.assertEqual(
            [row["path"] for row in rows], ["/synthetic/a", "/synthetic/b"]
        )
        self.assertEqual(rows[0]["similarity"], 0.8)
        self.assertIsNone(rows[1]["similarity"])

    def test_hybrid_filename_evidence_does_not_invent_summary_or_score(self):
        with (
            patch(
                "searchify.cli.workspace.local_paths",
                return_value=(self.db, self.root / "reports"),
            ),
            patch("searchify.services.search_service.SearchService") as service,
            patch("searchify.cli.output.is_interactive", return_value=True),
            patch("searchify.cli.output._console", return_value=None),
            redirect_stdout(io.StringIO()) as stream,
        ):
            service.return_value.search.return_value = []
            code = legacy.search(
                SimpleNamespace(
                    query="Find notes.md about vector databases",
                    semantic=True,
                    limit=10,
                    directory=str(self.folder),
                    details=False,
                )
            )
        self.assertEqual(code, 0)
        service.return_value.search.assert_called_once()
        report = ui.latest_report()
        self.assertEqual(dict(report.coverage)["hybrid"], "true")
        self.assertEqual(report.references[0].kind, "metadata")
        self.assertIn("Filename evidence only", stream.getvalue())
        self.assertNotIn("similarity=0.", stream.getvalue())

    def test_saved_search_diagnosis_is_historical_not_current_verification(self):
        from searchify.services.search_context import snapshot, validate

        self.search([])
        record = snapshot(ui.latest_report())
        self.assertEqual(record["outcome"], "no visible compatible candidates")
        self.assertIsNotNone(record["observed_at"])
        self.assertNotIn("summary", record)
        with self.assertRaises(ValueError):
            validate({**record, "outcome": "ARBITRARY_PROVIDER_SECRET"})
