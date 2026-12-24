"""Scope-correct historical progress, independent of profession or source contents."""

import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import test_cli_agent as agent_tests
from intent_support import meaning, response

from searchify.ai.command_planner import CommandPlanner
from searchify.ai.intent import understanding_from_data
from searchify.ai.request_limits import enforce_limits
from searchify.cli.actions import PlanError, Proposal, action_from_data
from searchify.cli.session import _validated
from searchify.core.file_registry import FileRegistry
from searchify.services.sync_status import folder_paragraph, paragraph, snapshot


class RecordedStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.desktop = self.base / "Desktop"
        self.desktop.mkdir()
        self.child = self.desktop / "Project"
        self.child.mkdir()
        self.other = self.base / "Desktop-other"
        self.other.mkdir()
        self.db = self.base / "index.sqlite"
        self.registry = FileRegistry(self.db)
        self.root = self.registry.register(self.desktop)
        self.nested = self.registry.register(self.child)
        self.outside = self.registry.register(self.other)
        self.add(self.desktop / "a.txt", self.root, "completed")
        self.add(
            self.desktop / "b.txt",
            self.root,
            "failed",
            error={
                "category": "connection_error",
                "message": "SYNTHETIC_SECRET_NEVER_SHOW",
            },
        )
        self.add(self.child / "c.py", self.nested, "completed")
        self.add(self.child / "d.py", self.nested, None)
        self.add(self.other / "outside.txt", self.outside, "completed")

    def add(self, path, root, status, error=None):
        with self.registry.connection(True) as conn:
            conn.execute(
                "INSERT INTO files(path,root_id,name,size,mtime_ns,sha256) VALUES (?,?,?,?,?,?)",
                (str(path), root, path.name, 1, 1, "synthetic-hash"),
            )
        if status:
            self.registry.save_state(
                {
                    "path": str(path),
                    "root_id": root,
                    "signature": "synthetic",
                    "content_hash": "synthetic-hash",
                },
                status,
                error=error,
            )

    def test_counts_include_nested_roots_exclude_sibling_prefix(self):
        facts = snapshot(self.db, self.desktop)
        self.assertEqual(facts["indexed"], 4)
        self.assertEqual(facts["statuses"]["completed"], 2)
        self.assertEqual(facts["statuses"]["failed"], 1)
        self.assertEqual(facts["statuses"]["pending"], 0)
        self.assertEqual(facts["statuses"]["unrecorded"], 1)
        self.assertFalse(facts["live_database_verified"])

    def test_parent_folder_can_cover_registered_children(self):
        facts = snapshot(self.db, self.base)
        self.assertEqual(facts["indexed"], 5)
        self.assertEqual(facts["statuses"]["completed"], 3)

    def test_friendly_paragraph_distinguishes_nested_partial_sync(self):
        facts = snapshot(self.db, self.desktop)
        text = folder_paragraph(facts)
        self.assertIn("Desktop is registered", text)
        self.assertIn("2 have completed summarization and syncing", text)
        self.assertIn("Project (1 of 2 indexed files completed)", text)
        self.assertIn("haven't checked the live cloud database", text)
        self.assertNotIn("SYNTHETIC_SECRET_NEVER_SHOW", text)

    def test_parent_scope_is_not_claimed_to_be_registered(self):
        text = folder_paragraph(snapshot(self.db, self.base))
        self.assertIn("not registered itself", text)

    def test_empty_registration_is_not_claimed_to_be_synced(self):
        empty = self.base / "Empty"
        empty.mkdir()
        self.registry.register(empty)
        text = folder_paragraph(snapshot(self.db, empty))
        self.assertIn("Empty is registered", text)
        self.assertIn("cannot confirm any summaries or uploads", text)

    def test_descendant_scope_never_uses_parent_totals(self):
        facts = snapshot(self.db, self.child)
        self.assertEqual(facts["indexed"], 2)
        self.assertEqual(facts["statuses"]["completed"], 1)
        self.assertEqual(facts["statuses"]["failed"], 0)

    def test_unknown_folder_does_not_return_global_counts(self):
        facts = snapshot(self.db, self.base / "Unknown")
        self.assertEqual(facts["indexed"], 0)
        self.assertEqual(facts["registered_roots"], 0)
        self.assertIn("no registered folders", paragraph(facts))

    def test_missing_database_is_unknown_without_creating_it(self):
        path = self.base / "does-not-exist.sqlite"
        facts = snapshot(path, self.desktop)
        self.assertIsNone(facts["indexed"])
        self.assertIsNone(facts["statuses"])
        self.assertFalse(path.exists())
        self.assertIn("does not mean zero uploads", paragraph(facts))

    def test_missing_journal_is_not_zero_completions(self):
        with self.registry.connection(True) as conn:
            conn.execute("DROP TABLE sync_state")
        facts = snapshot(self.db, self.desktop)
        self.assertEqual(facts["indexed"], 4)
        self.assertIsNone(facts["statuses"])
        self.assertIn("counts are unknown", paragraph(facts))

    def test_query_reads_no_sources_or_network_and_does_not_write(self):
        before = self.db.read_bytes()
        with (
            patch("os.scandir", side_effect=AssertionError("No source scan")),
            patch.object(
                Path, "read_text", side_effect=AssertionError("No source read")
            ),
            patch("socket.create_connection", side_effect=AssertionError("No network")),
        ):
            facts = snapshot(self.db, self.desktop)
        self.assertEqual(self.db.read_bytes(), before)
        text = paragraph(facts)
        self.assertIn("2 are marked completed", text)
        self.assertIn("current online database count is unverified", text)
        self.assertNotIn("SYNTHETIC_SECRET_NEVER_SHOW", text)
        self.assertIn("Check provider availability", text)

    def test_metadata_changes_are_disclosed(self):
        with self.registry.connection(True) as conn:
            conn.execute(
                "UPDATE files SET sha256=? WHERE path=?",
                ("changed", str(self.desktop / "a.txt")),
            )
        self.assertEqual(snapshot(self.db, self.desktop)["changed_metadata"], 1)

    def test_corrupt_database_is_not_empty(self):
        bad = self.base / "bad.sqlite"
        bad.write_text("SYNTHETIC_NOT_SQLITE")
        facts = snapshot(bad, self.desktop)
        self.assertEqual(facts["database"], "unavailable")
        self.assertIsNone(facts["indexed"])

    def test_native_status_dispatch_is_scoped_and_local(self):
        from searchify.cli.app import main

        with (
            patch("searchify.cli.output._console", return_value=None),
            patch(
                "searchify.cli.workspace.local_paths",
                return_value=(self.db, self.base / "reports"),
            ),
            patch(
                "searchify.services.health_service.HealthService.snapshot",
                side_effect=AssertionError("No global source stat/probe"),
            ),
            redirect_stdout(StringIO()) as out,
        ):
            code = main(
                [
                    "status",
                    "--directory",
                    str(self.desktop),
                    "--recorded",
                    "--offline",
                    "--no-scan",
                ]
            )
        self.assertEqual(code, 0)
        self.assertIn("Recorded completed: 2", " ".join(out.getvalue().split()))
        self.assertIn("has not been verified", out.getvalue())

    def test_global_recorded_status_does_not_need_directory(self):
        from searchify.cli.app import main

        with (
            patch("searchify.cli.output._console", return_value=None),
            patch(
                "searchify.cli.workspace.local_paths",
                return_value=(self.db, self.base / "reports"),
            ),
            redirect_stdout(StringIO()) as out,
        ):
            code = main(["status", "--recorded"])
        self.assertEqual(code, 0)
        self.assertIn("Recorded completed: 3", " ".join(out.getvalue().split()))


class ProgressPlanningTests(unittest.TestCase):
    def test_actual_small_model_path_cannot_choose_sync_for_a_status_question(self):
        request = (
            "give me the searchify folder status, is it synced, registered?summarized>"
        )
        small, large = Mock(), Mock()
        small.post.return_value = response(
            {
                "intent": "command",
                "action": "status",
                "arguments": {"directory": "/synthetic/Searchify"},
            }
        )
        plan = CommandPlanner(large, router_client=small).propose(request, {})
        self.assertEqual(plan.action.name, "status")
        self.assertTrue(plan.action.get("offline"))
        self.assertTrue(plan.action.get("recorded"))
        self.assertEqual(plan.understanding.response_format, "auto")
        small.post.assert_not_called()
        large.post.assert_not_called()
        small.post.return_value = response(
            {
                "intent": "command",
                "action": "sync",
                "arguments": {"directory": "/synthetic/Searchify"},
            }
        )
        self.assertEqual(
            CommandPlanner(large, router_client=small).propose(request, {}).action.name,
            "status",
        )
        small.post.assert_not_called()

    def test_status_wording_cannot_authorize_processing(self):
        for request in (
            "give me the searchify folder status, is it synced, registered?summarized>",
            "Is my folder registered?",
            "Are these files summarized?",
            "Show this directory status",
        ):
            with self.subTest(request=request), self.assertRaises(PlanError):
                enforce_limits(
                    Proposal(action=action_from_data("sync", {"directory": "."})),
                    request,
                )

    def test_explicit_followup_can_propose_sync_for_the_selected_folder(self):
        small, large = Mock(), Mock()
        small.post.side_effect = [
            response(value)
            for value in (
                {"route": "single"},
                {"command_id": "sync"},
                {
                    "intent": "command",
                    "action": "sync",
                    "arguments": {"directory": "/synthetic/Searchify"},
                },
            )
        ]
        plan = CommandPlanner(large, router_client=small).propose(
            "sync it to the cloud",
            {"conversation": {"discussed_directory": "/synthetic/Searchify"}},
        )
        self.assertEqual(plan.action.name, "sync")
        self.assertEqual(plan.action.get("directory"), "/synthetic/Searchify")
        self.assertIn("sync_rule_review", plan.understanding.information_needed)
        large.post.assert_not_called()

    def test_cross_audience_progress_language_is_read_only(self):
        requests = (
            "tell me about the sync, through my desktop, how many files are summarized amd uploaded on the database?",
            "Has my assignment folder finished syncing?",
            "What is the completed vs pending sync count under Desktop?",
            "Did my synthetic reports finish uploading?",
            "How many documents are still waiting in Desktop?",
            "I am new: are my Desktop files done yet?",
            "Show recorded database progress for Desktop in a table",
            "Why did files in Desktop fail to sync?",
        )
        for request in requests:
            with self.subTest(request=request):
                client = Mock()
                client.post.return_value = response(
                    meaning(
                        "describe",
                        "directory",
                        "named",
                        "Desktop",
                        information="sync_status",
                    )
                )
                proposal = CommandPlanner(client).propose(request, {})
                self.assertEqual(proposal.action.name, "status")
                self.assertEqual(proposal.action.get("directory"), "Desktop")
                self.assertTrue(proposal.action.get("recorded"))
                self.assertTrue(proposal.action.get("offline"))
                self.assertFalse(proposal.action.get("scan"))
                self.assertEqual(_validated(proposal).action.name, "status")

    def test_missing_scope_is_clarification_never_global(self):
        client = Mock()
        client.post.return_value = response(
            meaning("describe", "directory", "selected", information="sync_status")
        )
        proposal = CommandPlanner(client).propose("what about that folder?", {})
        self.assertIsNone(proposal.action)
        self.assertTrue(proposal.question)

    def test_mutating_model_plan_cannot_answer_count_question(self):
        proposal = Proposal(action=action_from_data("sync", {}))
        with self.assertRaisesRegex(PlanError, "will not start processing"):
            enforce_limits(proposal, "how many files are uploaded to the database?")

    def test_semantic_status_cannot_probe_or_scan(self):
        understood = understanding_from_data(
            meaning("describe", "directory", "current", information="sync_status")
        )
        for arguments in ({"offline": False}, {"recorded": True, "scan": True}):
            with self.subTest(arguments=arguments), self.assertRaises(PlanError):
                _validated(
                    Proposal(
                        action=action_from_data("status", arguments),
                        understanding=understood,
                    )
                )

    def test_scoped_meaning_cannot_lose_directory_argument(self):
        understood = understanding_from_data(
            meaning("describe", "directory", "current", information="sync_status")
        )
        with self.assertRaisesRegex(PlanError, "changed the requested folder scope"):
            _validated(
                Proposal(
                    action=action_from_data(
                        "status", {"offline": True, "scan": False, "recorded": True}
                    ),
                    understanding=understood,
                )
            )

    def test_file_specific_question_does_not_broaden_to_folder(self):
        value = meaning(
            "describe",
            "file",
            "named",
            "notes.txt",
            information="sync_status",
            scope={"kind": "directory", "reference": "named", "value": "Desktop"},
        )
        client = Mock()
        client.post.return_value = response(value)
        proposal = CommandPlanner(client).propose(
            "did notes.txt upload from Desktop?", {}
        )
        self.assertIsNone(proposal.action)
        self.assertIn("whole folder", proposal.question)

    def test_explicit_question_then_action_keeps_separate_approvals(self):
        proposal = Proposal(
            steps=(
                action_from_data("status", {"recorded": True}),
                action_from_data("sync", {}),
            )
        )
        request = (
            "show how many files are waiting to sync, then sync all registered folders"
        )
        self.assertEqual(len(enforce_limits(proposal, request).steps), 2)

    def test_explicit_sync_task_does_not_turn_into_status(self):
        value = meaning(
            "sync", "workspace", information="sync_status", request_type="task"
        )
        client = Mock()
        client.post.side_effect = [
            response(value),
            response({"action": "sync", "arguments": {}}),
        ]
        proposal = CommandPlanner(client).propose("sync my registered files now", {})
        self.assertEqual(proposal.action.name, "sync")

    def test_explicit_path_cannot_be_replaced(self):
        understood = understanding_from_data(
            meaning(
                "describe",
                "directory",
                "path",
                "/synthetic/Desktop",
                information="sync_status",
            )
        )
        with self.assertRaisesRegex(PlanError, "changed the requested path"):
            _validated(
                Proposal(
                    action=action_from_data(
                        "status",
                        {
                            "directory": "/synthetic/Other",
                            "offline": True,
                            "recorded": True,
                        },
                    ),
                    understanding=understood,
                )
            )

    def test_injected_file_filter_cannot_be_discarded(self):
        understood = understanding_from_data(
            meaning(
                "describe",
                "file",
                "named",
                "notes.txt",
                information="sync_status",
                scope={"kind": "directory", "reference": "named", "value": "Desktop"},
            )
        )
        with self.assertRaises(PlanError):
            _validated(
                Proposal(
                    action=action_from_data(
                        "status",
                        {"directory": "Desktop", "offline": True, "recorded": True},
                    ),
                    understanding=understood,
                )
            )

    def test_hyphen_paths_stay_option_values(self):
        action = action_from_data(
            "status", {"directory": "--synthetic", "recorded": True}
        )
        self.assertIn("--directory=--synthetic", action.argv)


class FolderStatusSessionTests(unittest.TestCase):
    setUp = agent_tests.SessionTests.setUp
    run_session = agent_tests.SessionTests.run_session

    def test_status_request_uses_real_local_pipeline_and_never_opens_rule_review(self):
        FileRegistry(self.db).register(self.source)
        self.run_session(["searchify index", "/exit"], ["yes"], Mock())
        small, large = Mock(), Mock()
        small.post.return_value = response(
            {
                "intent": "command",
                "action": "status",
                "arguments": {"directory": str(self.source)},
            }
        )
        before = self.db.read_bytes()
        with patch(
            "searchify.cli.sync_rules.review_rules",
            side_effect=AssertionError("Status must never edit rules"),
        ) as rules:
            _, text = self.run_session(
                [
                    "give this folder status, is it synced, registered?summarized>",
                    "/exit",
                ],
                ["yes"],
                CommandPlanner(large, router_client=small),
            )
        rules.assert_not_called()
        self.assertEqual(self.db.read_bytes(), before)
        self.assertIn("Registration: Registered", " ".join(text.split()))
        self.assertIn("Unknown — not checked", " ".join(text.split()))
        self.assertNotIn("PROPOSED FOLDER RULES", text)
        self.assertIn("RECORDED SYNC PROGRESS", text)
        self.assertNotIn("SYNTHETIC_PRIVATE_CONTENT", text)
