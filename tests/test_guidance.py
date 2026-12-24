"""Explanatory follow-ups stay conversational and never repeat reads implicitly."""

import re
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import test_cli_agent as agent_tests
from intent_support import meaning, response

from searchify.ai.command_planner import CommandPlanner
from searchify.ai.guidance import validate
from searchify.ai.intent import understanding_from_data
from searchify.cli import presentation as ui
from searchify.cli.actions import PlanError, Proposal, action_from_data
from searchify.cli.capabilities import planner_capabilities
from searchify.cli.conversation import SessionMemory, local_intent
from searchify.cli.session import _validated
from searchify.core.directory_discovery import DirectoryIndex, unique_directories

ADVICE = {
    "facts": [
        "inspect_folder.overview",
        "inspect_folder.subfolder",
        "sync.content_summaries",
    ],
    "question": "summary_kind",
}


def guidance_meaning():
    value = meaning("explain", "directory", "selected", information="capability_docs")
    value.update(response_mode="guidance", requested_depth="recursive")
    return value


class GuidanceTests(unittest.TestCase):
    def test_how_why_options_questions_do_not_select_commands(self):
        for request in (
            "how do i include the subfolders for the summarization?",
            "Why were the subfolders not included?",
            "What can I do to see deeper?",
            "Does this read file contents?",
            "What would happen if I synced?",
            "How do I check failed files?",
        ):
            with self.subTest(request=request):
                client = Mock()
                client.post.side_effect = [
                    response(guidance_meaning()),
                    response(ADVICE),
                ]
                proposal = CommandPlanner(client).propose(
                    request,
                    {"conversation": {"discussed_directory": "/synthetic/Searchify"}},
                )
                checked = _validated(proposal)
                self.assertIsNone(checked.action)
                self.assertEqual(
                    checked.guidance.answer,
                    validate(ADVICE, planner_capabilities()).answer,
                )
                self.assertEqual(client.post.call_count, 2)
                self.assertNotIn(
                    "prior_planned_steps", client.post.call_args[0][1]["prompt"]
                )

    def test_guidance_cannot_be_combined_with_execution(self):
        understood = understanding_from_data(guidance_meaning())
        with self.assertRaisesRegex(PlanError, "cannot execute"):
            _validated(
                Proposal(action=action_from_data("index", {}), understanding=understood)
            )

    def test_unknown_capability_and_inline_flags_are_rejected(self):
        for value in (
            {"facts": ["invented.recursive"]},
            dict(ADVICE, answer="Use inspect --recursive to include everything."),
            dict(ADVICE, answer="Run rm -rf /synthetic"),
            dict(ADVICE, answer="I uploaded all your files successfully."),
            dict(ADVICE, approved=True),
            {"facts": []},
        ):
            with self.subTest(value=value), self.assertRaises(PlanError):
                validate(value, planner_capabilities())

    def test_unsupported_recursive_action_is_explained_not_downgraded(self):
        value = meaning(
            "summarize",
            "directory",
            "current",
            information="directory_metadata",
            request_type="task",
        )
        value.update(response_mode="action", requested_depth="recursive")
        client = Mock()
        client.post.side_effect = [response(value), response(ADVICE)]
        proposal = CommandPlanner(client).propose("okay include them now", {})
        self.assertIsNone(proposal.action)
        self.assertEqual(proposal.understanding.response_mode, "guidance")

    def test_new_supported_action_still_needs_existing_executor(self):
        value = meaning(
            "list",
            "directory",
            "path",
            "/synthetic/child",
            information="directory_metadata",
            request_type="task",
        )
        value.update(response_mode="action", requested_depth="immediate")
        client = Mock()
        client.post.return_value = response(value)
        proposal = CommandPlanner(client).propose(
            "inspect that selected subfolder now", {}
        )
        self.assertEqual(proposal.action.name, "inspect_folder")
        self.assertIsNone(proposal.guidance)

    def test_coverage_snapshot_excludes_source_evidence(self):
        memory = SessionMemory()
        with (
            patch("searchify.cli.output.is_interactive", return_value=True),
            redirect_stdout(StringIO()),
        ):
            ui.report(
                "OVERVIEW",
                coverage=(
                    ("depth", "immediate"),
                    ("content_access", "names and sizes only"),
                ),
                paragraph="SYNTHETIC_PARAGRAPH_NOT_FOR_MODEL",
                extra_details=("SYNTHETIC_SOURCE_EVIDENCE_NOT_FOR_MODEL",),
            )
        memory.finished(
            action_from_data("inspect_folder", {}), 0, True, (), ui.latest_report()
        )
        context = memory.context()
        self.assertEqual(
            context["previous_result_coverage"]["coverage"]["depth"], "immediate"
        )
        self.assertNotIn("SYNTHETIC_SOURCE", str(context))
        self.assertNotIn("SYNTHETIC_PARAGRAPH", str(context))
        ui.clear_report()

    def test_folder_and_access_questions_reach_model_not_file_keyword_route(self):
        memory = SessionMemory()
        memory.subject = "results"
        for request in (
            "why did it omit subfolders?",
            "how do i include subfolders?",
            "does it read file contents?",
        ):
            self.assertIsNone(local_intent(request, memory))

    def test_forged_guidance_text_is_rebuilt_from_verified_facts(self):
        from searchify.ai.guidance import Guidance

        forged = Guidance(
            ("inspect_folder.overview",),
            ("I uploaded all your files.",),
            ("inspect_folder",),
        )
        meaning_value = understanding_from_data(guidance_meaning())
        checked = _validated(
            Proposal(
                intent="conversation",
                topic="guidance",
                guidance=forged,
                understanding=meaning_value,
            )
        )
        self.assertNotIn("uploaded", checked.guidance.answer)
        self.assertIn("one level", checked.guidance.answer)

    def test_completed_guidance_clears_obsolete_clarification(self):
        from searchify.cli.conversation import respond

        memory = SessionMemory()
        memory.pending = {
            "request": "old task",
            "question": "which folder?",
            "kind": "model",
        }
        advice = validate(
            {"facts": ["inspect_folder.overview"]}, planner_capabilities()
        )
        proposal = Proposal(intent="conversation", topic="guidance", guidance=advice)
        with redirect_stdout(StringIO()):
            respond(proposal, "does it recurse?", memory, Path("/synthetic"))
        self.assertIsNone(memory.pending)

    def test_recursive_inspection_cannot_bypass_planner_coverage_check(self):
        value = meaning(
            "list", "directory", "current", information="directory_metadata"
        )
        value.update(response_mode="action", requested_depth="recursive")
        with self.assertRaisesRegex(PlanError, "cannot include descendants"):
            _validated(
                Proposal(
                    action=action_from_data("inspect_folder", {}),
                    understanding=understanding_from_data(value),
                )
            )

    def test_complex_single_file_result_followup_still_reaches_interpreter(self):
        from searchify.cli.conversation import FileReference

        memory = SessionMemory()
        memory.subject = "results"
        memory.files = (FileReference("/synthetic/README.md", "metadata"),)
        self.assertIsNone(local_intent("why isn't it recursive?", memory))

    def test_identity_aliases_deduplicate_without_casefolding(self):
        with TemporaryDirectory() as root:
            base = Path(root).resolve()
            one = base / "first"
            one.mkdir()
            two = base / "second"
            two.mkdir()
            self.assertEqual(len(unique_directories((one, two))), 2)
            with patch(
                "searchify.core.directory_discovery.directory_identity",
                return_value=(1, 10),
            ):
                self.assertEqual(unique_directories((one, two)), (one,))

    def test_immediate_lookup_deduplicates_case_alias_on_host_filesystem(self):
        with TemporaryDirectory() as root:
            base = Path(root).resolve()
            upper = base / "Searchify"
            upper.mkdir()
            lower = base / "searchify"
            if not lower.exists():
                lower.mkdir()
            index = DirectoryIndex(cwd=upper, home=base, roots=[base])
            found = index.find_immediate("searchify", known=[upper, lower])
            expected = 1 if upper.samefile(lower) else 2
            self.assertEqual(len(found.matches), expected)


class GuidanceSessionTests(unittest.TestCase):
    def setUp(self):
        agent_tests.SessionTests.setUp(self)

    def test_exact_sequence_inspect_then_how_question_does_not_inspect_again(self):
        value = meaning(
            "describe", "directory", "current", information="directory_metadata"
        )
        value.update(response_mode="action", requested_depth="immediate")
        client = Mock()
        client.post.side_effect = [
            response(value),
            response(guidance_meaning()),
            response(ADVICE),
        ]
        from searchify.cli import session

        original = session.execute
        with (
            patch("searchify.cli.session.execute", wraps=original) as dispatch,
            patch(
                "searchify.cli.location.DirectoryContext.prepare_target",
                autospec=True,
                side_effect=lambda self, target, folders, shallow=False: {
                    **self.context(),
                    "reference_resolved": False,
                },
            ) as resolve,
        ):
            # Real command still resolves '.', then emits the trusted coverage snapshot.
            _, text = agent_tests.SessionTests.run_session(
                self,
                [
                    "Great! What is inside this folder? Give me a summary",
                    "how do i include the subfolders for the summarization ?",
                    "/exit",
                ],
                ["y"],
                CommandPlanner(client),
            )
        self.assertEqual(dispatch.call_count, 1)
        self.assertEqual(resolve.call_count, 1)
        self.assertIn(
            "recursive overview is not currently available", " ".join(text.split())
        )
        self.assertEqual(len(re.findall(r"Command:\s+searchify inspect", text)), 1)
        context = client.post.call_args_list[1][0][1]["prompt"]
        self.assertIn("previous_result_coverage", context)
        self.assertIn("immediate", context)

    def test_guidance_requires_no_directory_discovery_or_approval(self):
        client = Mock()
        client.post.side_effect = [response(guidance_meaning()), response(ADVICE)]
        with patch(
            "searchify.cli.location.DirectoryContext.prepare_target",
            side_effect=AssertionError("No path resolution"),
        ):
            _, text = agent_tests.SessionTests.run_session(
                self,
                ["how do I include subfolders?", "/exit"],
                [],
                CommandPlanner(client),
            )
        self.assertIn(
            validate(ADVICE, planner_capabilities()).question, " ".join(text.split())
        )
        self.assertNotIn("Command:", text)
