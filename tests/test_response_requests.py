"""Varied requests preserve meaning, access boundaries and answer presentation."""

import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

import test_cli_agent as agent_tests
from intent_support import meaning, response

from searchify.ai.command_planner import CommandPlanner
from searchify.ai.intent import understanding_from_data
from searchify.ai.request_limits import explicit_limits
from searchify.ai.response_style import requested_format
from searchify.cli import presentation as ui
from searchify.cli.actions import PlanError, action_from_data
from searchify.cli.conversation import SessionMemory, local_intent
from searchify.cli.discovery import folder_paragraph
from searchify.cli.session import _validated


class ResponseRequestTests(unittest.TestCase):
    def plan(self, request, goal="summarize", kind="directory", **extra):
        value = meaning(
            goal,
            kind,
            "named" if kind == "directory" else "none",
            "Desktop" if kind == "directory" else None,
            information="directory_metadata" if kind == "directory" else "change_state",
        )
        value.update(extra)
        client = Mock()
        client.post.return_value = response(value)
        return CommandPlanner(client).propose(request, {}), client

    def test_varied_directory_summary_requests(self):
        requests = (
            "give me a summary about my desktop folder in a paragraph",
            "summarise Desktop",
            "quick overview of Desktop please",
            "can u summarize my desktop in one short paragraph?",
            "describe Desktop in a paragraph",
            "summary of Desktop, not a table",
            "only a paragraph about Desktop",
        )
        for request in requests:
            with self.subTest(request=request):
                plan, client = self.plan(request)
                self.assertEqual(plan.action.name, "inspect_folder")
                self.assertFalse(plan.action.get("directories_only"))
                self.assertEqual(plan.understanding.response_format, "paragraph")
                self.assertEqual(
                    _validated(plan).understanding.response_format, "paragraph"
                )
                self.assertEqual(client.post.call_count, 1)

    def test_stale_selection_filter_cannot_hide_files(self):
        plan, _ = self.plan(
            "give me a summary about Desktop in a paragraph",
            limits=["directories_only", "no_content", "immediate_only"],
        )
        self.assertFalse(plan.action.get("directories_only"))
        self.assertNotIn("directories_only", plan.understanding.limits)
        self.assertEqual(plan.understanding.goal, "summarize")

    def test_current_folders_only_still_enforced(self):
        plan, _ = self.plan(
            "summarize only the folders on Desktop in a paragraph; do not peek inside"
        )
        self.assertTrue(plan.action.get("directories_only"))
        self.assertIn("no_content", plan.understanding.limits)
        self.assertEqual(plan.understanding.response_format, "paragraph")

    def test_queued_summarization_keeps_real_processing_command(self):
        value = meaning(
            "summarize", "workspace", information="change_state", request_type="task"
        )
        client = Mock()
        client.post.side_effect = [
            response(value),
            response({"action": "summarize", "arguments": {}}),
        ]
        plan = CommandPlanner(client).propose("process pending file descriptions", {})
        self.assertEqual(plan.action.name, "summarize")

    def test_restriction_does_not_rewrite_registration(self):
        plan, _ = self.plan(
            "register Desktop without reading files",
            goal="register",
            limits=["no_content"],
        )
        self.assertEqual(plan.understanding.goal, "register")
        self.assertIsNone(plan.action)

    def test_literals_and_latency_are_not_read_limits(self):
        for request in (
            'search for files named "outer"',
            "inspect /synthetic/outer",
            'search "folders only"',
            "give me an immediate answer",
            "find `top-level`",
            "search 'immediate'",
            "search /synthetic/paragraph",
        ):
            with self.subTest(request=request):
                self.assertEqual(explicit_limits(request), ())
                self.assertEqual(requested_format(request), "auto")
        self.assertIn(
            "no_content", explicit_limits("don't read file contents; find 'outer'")
        )

    def test_response_style_is_independent_of_limits(self):
        for request, style in (
            ("in a paragraph", "paragraph"),
            ("in bullet points", "bullets"),
            ("as a table", "table"),
            ("not a table, use a paragraph", "paragraph"),
        ):
            self.assertEqual(requested_format(request), style)
            self.assertEqual(explicit_limits(request), ())

    def test_common_negated_formats_are_not_selected(self):
        self.assertEqual(
            requested_format("summarize Desktop, but not in a paragraph"), "bullets"
        )
        self.assertEqual(
            requested_format("show results, but don't make it a table"), "paragraph"
        )
        self.assertEqual(requested_format("not a table, use a paragraph"), "paragraph")

    def test_folder_selection_synonyms_are_current_request_limits(self):
        for text in (
            "show just the subfolders in Desktop",
            "subdirectories only",
            "folders, not files",
            "list subdirectories in Desktop",
        ):
            with self.subTest(text=text):
                self.assertIn("directories_only", explicit_limits(text))

    def test_selected_file_precedes_aggregate_reformatting(self):
        from searchify.cli.conversation import FileReference

        memory = SessionMemory()
        memory.selected_file = FileReference(
            "/synthetic/main.py", "importance", ("CLI entry point",)
        )
        memory.files = (memory.selected_file,)
        for request in (
            "explain it",
            "describe it in a paragraph",
            "explain that file in a paragraph",
        ):
            with self.subTest(request=request):
                self.assertEqual(local_intent(request, memory).topic, "explain")

    def test_generic_paragraph_keeps_actual_result_rows(self):
        with ui.response_format("paragraph"), redirect_stdout(StringIO()) as out:
            ui.report(
                "SEARCH",
                summary=(("Matches", "1"),),
                columns=("File",),
                rows=(("/synthetic/invoice.pdf",),),
                remember=False,
            )
        self.assertIn("/synthetic/invoice.pdf", out.getvalue())

    def test_invalid_presentation_cannot_become_executable(self):
        value = meaning(
            "describe", "directory", "current", information="directory_metadata"
        )
        value["response_format"] = "shell"
        with self.assertRaises(PlanError):
            understanding_from_data(value)

    def test_summary_is_observation_not_inferred_purpose(self):
        text = folder_paragraph(
            Path("/synthetic/Desktop"),
            [("college", True, None), ("notes.txt", False, 5)],
            False,
            False,
            0,
        )
        self.assertIn("1 folder and 1 file", text)
        self.assertIn("not file contents", text)
        self.assertNotIn("academic", text)
        self.assertNotIn("important", text)

    def test_empty_partial_and_folder_only_coverage(self):
        text = folder_paragraph(Path("/synthetic/Desktop"), [], True, True, 1)
        self.assertIn("no visible eligible folders", text)
        self.assertIn("files were excluded", text)
        self.assertIn("Coverage is partial", text)

    def test_presentation_context_is_restored_on_error(self):
        with self.assertRaises(RuntimeError), ui.response_format("paragraph"):
            raise RuntimeError("synthetic")
        with (
            patch("searchify.cli.output.is_interactive", return_value=False),
            redirect_stdout(StringIO()) as out,
        ):
            ui.report(
                "CHECK", summary=(("Count", "2"),), rows=(("item",),), columns=("Name",)
            )
        self.assertIn("Name", out.getvalue())

    def test_cached_summary_uses_snapshot_without_reads(self):
        memory = SessionMemory()
        with (
            patch("searchify.cli.output.is_interactive", return_value=True),
            redirect_stdout(StringIO()),
        ):
            ui.report(
                "FOLDERS",
                paragraph="I observed 2 folders; files were excluded.",
                references=(),
            )
        memory.finished(
            action_from_data("inspect_folder", {}), 0, True, (), ui.latest_report()
        )
        proposal = local_intent("summarize that in a paragraph", memory)
        with (
            patch.object(Path, "read_text", side_effect=AssertionError("No new reads")),
            redirect_stdout(StringIO()) as out,
        ):
            memory.follow_up(proposal, "summarize that in a paragraph")
        self.assertIn("files were excluded", out.getvalue())
        self.assertIn("nothing was read again", out.getvalue())

    def test_failed_result_is_not_summarized_as_success(self):
        memory = SessionMemory()
        memory.finished(action_from_data("inspect_folder", {}), 1, False, (), None)
        with redirect_stdout(StringIO()) as out:
            memory.follow_up(
                local_intent("summarize that in a paragraph", memory),
                "summarize that in a paragraph",
            )
        self.assertIn("no successful report", out.getvalue())


class ResponseSessionTests(unittest.TestCase):
    def setUp(self):
        agent_tests.SessionTests.setUp(self)

    def test_actual_dispatch_returns_structured_report_without_rereading(self):
        (self.base / "Desktop").mkdir()
        (self.base / "Desktop" / "Project").mkdir()
        (self.base / "Desktop" / "notes.txt").write_text("SYNTHETIC_NO_CONTENT_READ")
        value = meaning(
            "summarize",
            "directory",
            "named",
            "Desktop",
            information="directory_metadata",
        )
        value["limits"] = ["directories_only", "immediate_only", "no_content"]
        client = Mock()
        client.post.return_value = response(value)
        planner = CommandPlanner(client)
        requests = [
            "give me a summary about my desktop folder in a paragraph",
            "summarize that in a paragraph",
            "/exit",
        ]
        _, text = agent_tests.SessionTests.run_session(self, requests, ["y"], planner)
        self.assertIn("Folders shown: 1", " ".join(text.split()))
        self.assertIn("Files shown: 1", " ".join(text.split()))
        self.assertIn("Kind / size", text)
        self.assertIn("FOLDER OVERVIEW", text)
        self.assertIn("nothing was read again", text)
        self.assertEqual(client.post.call_count, 1)
