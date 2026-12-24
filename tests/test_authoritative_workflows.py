"""Exercise bounded workflow handlers and the production session approval path."""

import unittest
from unittest.mock import Mock, patch

from intent_support import response

from searchify.ai.command_planner import CommandPlanner
from searchify.ai.request_limits import enforce_limits
from searchify.cli.actions import PlanError
from searchify.cli.session import _validated


class AuthoritativeWorkflowTests(unittest.TestCase):
    def planner(self, route, decision):
        router, arguments = (
            Mock(model_name="qwen2.5:0.5b"),
            Mock(model_name="test-planner"),
        )
        router.post.return_value = response({"route": route})
        arguments.post.return_value = response(decision)
        planner = CommandPlanner(arguments, router_client=router)
        # Handler-level regression tests retain the fine-grained workflow API.
        # Production complexity dispatch is covered in test_task_dispatch.py.
        from searchify.ai.workflows import WorkflowPlanner
        from searchify.cli.capabilities import planner_capabilities

        def propose(request, context):
            selected = planner._route(request, context)
            return WorkflowPlanner(planner, context, planner_capabilities()).plan(
                selected, request
            )

        planner.propose = propose
        return planner, router, arguments

    def plan(self, route, decision, request, context=None):
        planner, router, arguments = self.planner(route, decision)
        with patch(
            "searchify.ai.command_planner.IntentInterpreter.interpret",
            side_effect=AssertionError("Generic reclassification is forbidden"),
        ):
            proposal = planner.propose(request, context or {})
        return (
            _validated(enforce_limits(proposal, request), context or {}),
            planner,
            router,
            arguments,
        )

    def test_application_explanations_are_responses_not_commands(self):
        for request in (
            "can you tell me what searchify does?",
            "What is this app meant to help me accomplish?",
            "Explain Searchify to a beginner",
        ):
            with self.subTest(request=request):
                plan, planner, router, arguments = self.plan(
                    "conversation", {"topic": "about"}, request
                )
                self.assertEqual(plan.topic, "about")
                self.assertIsNone(plan.action)
                self.assertEqual(router.post.call_count, 1)
                self.assertEqual(arguments.post.call_count, 1)
                self.assertEqual(
                    planner.last_trace,
                    ("router: conversation", "conversation response: about"),
                )

    def test_conversation_cannot_become_a_sync_even_with_valid_command_json(self):
        planner, _, _ = self.planner(
            "conversation", {"intent": "command", "action": "sync", "arguments": {}}
        )
        with self.assertRaises(PlanError):
            planner.propose("Tell me what this app does", {})

    def test_search_cannot_leave_its_workflow(self):
        planner, _, _ = self.planner(
            "search",
            {"intent": "command", "action": "sync", "arguments": {"directory": "."}},
        )
        with self.assertRaises(PlanError):
            planner.propose("Find lecture notes", {})

    def test_search_fills_arguments_once_and_keeps_scope(self):
        plan, _, _, arguments = self.plan(
            "search",
            {
                "intent": "command",
                "action": "search",
                "arguments": {
                    "query": "biology notes",
                    "directory": "/synthetic/Project",
                },
            },
            "Find biology notes in Project",
        )
        self.assertEqual(plan.action.get("directory"), "/synthetic/Project")
        self.assertEqual(arguments.post.call_count, 1)
        self.assertIn("selected", arguments.post.call_args.args[1]["system"].lower())

    def test_status_is_recorded_offline_and_cannot_start_processing(self):
        plan, _, _, _ = self.plan(
            "status",
            {
                "intent": "command",
                "action": "status",
                "arguments": {
                    "directory": "/synthetic/Project",
                    "scan": True,
                    "offline": False,
                },
            },
            "How many files synced in Project?",
        )
        self.assertTrue(plan.action.get("offline"))
        self.assertTrue(plan.action.get("recorded"))
        self.assertFalse(plan.action.get("scan"))
        self.assertEqual(plan.action.get("directory"), "/synthetic/Project")

    def test_metadata_workflow_cannot_gain_content_reading(self):
        planner, _, _ = self.planner(
            "inspect",
            {
                "intent": "command",
                "action": "inspect_folder",
                "arguments": {"directory": ".", "read_contents": True},
            },
        )
        with self.assertRaises(PlanError):
            planner.propose("Show folder entries", {})

    def test_current_no_read_restriction_still_blocks_document_reading(self):
        planner, _, _ = self.planner(
            "documentation",
            {
                "intent": "command",
                "action": "inspect_folder",
                "arguments": {"directory": ".", "read_contents": True},
            },
        )
        proposal = planner.propose("Find documentation without reading contents", {})
        with self.assertRaises(PlanError):
            enforce_limits(proposal, "Find documentation without reading contents")

    def test_documentation_followup_can_select_existing_read_workflow(self):
        plan, _, _, _ = self.plan(
            "documentation",
            {
                "intent": "command",
                "action": "inspect_folder",
                "arguments": {"directory": ".", "read_contents": True},
            },
            "Read the documentation and recommend where to start",
        )
        self.assertTrue(plan.action.get("documentation"))
        self.assertTrue(plan.action.get("read_contents"))

    def test_recursive_metadata_request_does_not_silently_repeat_shallow_listing(self):
        plan, _, _, _ = self.plan(
            "inspect",
            {
                "intent": "command",
                "action": "inspect_folder",
                "arguments": {"directory": "."},
            },
            "Include all subfolders",
        )
        self.assertIsNone(plan.action)
        self.assertIn("one level", plan.question)

    def test_sync_needs_a_folder_or_explicit_global_request(self):
        decision = {"intent": "command", "action": "sync", "arguments": {}}
        plan, _, _, _ = self.plan("sync", decision, "Sync the repository")
        self.assertIsNone(plan.action)
        self.assertIn("Which registered folder", plan.question)
        plan, _, _, _ = self.plan("sync", decision, "Sync all registered folders")
        self.assertEqual(plan.action.name, "sync")

    def test_other_workflow_cannot_silently_become_search(self):
        planner, _, _ = self.planner(
            "other",
            {"intent": "command", "action": "search", "arguments": {"query": "notes"}},
        )
        with self.assertRaises(PlanError):
            planner.propose("Refresh my index", {})

    def test_guidance_selects_verified_facts_without_an_execution_plan(self):
        plan, _, _, _ = self.plan(
            "conversation",
            {"topic": "guidance", "facts": ["inspect_folder.overview"]},
            "How do I include subfolders?",
        )
        self.assertEqual(plan.topic, "guidance")
        self.assertIsNone(plan.action)
        self.assertTrue(plan.guidance.fact_ids)

    def test_followup_keeps_a_result_number_without_new_file_reads(self):
        plan, _, _, _ = self.plan(
            "conversation",
            {"topic": "file-explain", "result": 2},
            "Why does the second one matter?",
        )
        self.assertEqual(plan.intent, "follow-up")
        self.assertEqual(plan.result, 2)

    def test_empty_clarification_and_unknown_routes_are_rejected(self):
        for route, decision in [
            ("conversation", {"topic": "clarify", "question": ""}),
            ("invented", {"topic": "about"}),
        ]:
            with self.subTest(route=route), self.assertRaises(PlanError):
                self.planner(route, decision)[0].propose("Something unclear", {})

    def test_explicit_sequence_routes_clauses_with_existing_step_limit(self):
        planner, router, arguments = self.planner("workflow", {})
        router.post.side_effect = [
            response({"route": r}) for r in ("workflow", "other", "other", "search")
        ]
        arguments.post.side_effect = [
            response({"intent": "command", "action": a, "arguments": args})
            for a, args in (
                ("add_folder", {"directory": "."}),
                ("index", {}),
                ("search", {"query": "notes"}),
            )
        ]
        with patch(
            "searchify.ai.command_planner.IntentInterpreter.interpret",
            side_effect=AssertionError("No reclassification"),
        ):
            plan = planner.propose("register here then index then search notes", {})
        self.assertEqual(
            [action.name for action in plan.steps], ["add_folder", "index", "search"]
        )
        self.assertEqual(arguments.post.call_count, 3)

    def test_sequences_cannot_loop_or_exceed_three_commands(self):
        planner, _, arguments = self.planner("workflow", {})
        with self.assertRaises(PlanError):
            planner.propose("register here then index then search notes then sync", {})
        arguments.post.assert_not_called()


class RoutedSessionTests(unittest.TestCase):
    from test_cli_agent import SessionTests as _SessionTests

    setUp = _SessionTests.setUp
    run_session = _SessionTests.run_session

    def test_unfamiliar_app_question_uses_router_response_and_trace_without_execution(
        self,
    ):
        router, arguments = Mock(), Mock()
        router.post.side_effect = [
            response({"route": "conversation"}),
            response({"topic": "about"}),
        ]
        arguments.post.return_value = response({"topic": "about"})
        planner = CommandPlanner(arguments, router_client=router)
        with (
            patch("searchify.cli.session.execute") as execute,
            patch(
                "searchify.ai.command_planner.IntentInterpreter.interpret",
                side_effect=AssertionError("No generic classifier"),
            ),
        ):
            _, text = self.run_session(
                ["Please explain what this application is for", "/route", "/exit"],
                planner=planner,
            )
        execute.assert_not_called()
        self.assertIn("Searchify helps you find", text)
        self.assertIn("dispatcher: conversation", text)
        self.assertIn("conversation response: about", text)
        self.assertNotIn("Clarification requires", text)
        arguments.post.assert_not_called()

    def test_routed_search_uses_real_cli_and_still_requires_approval(self):
        from searchify.cli import session
        from searchify.core.file_registry import FileRegistry

        FileRegistry(self.db).register(self.source)
        self.run_session(["searchify index", "/exit"], ["yes"], Mock())
        for approval, expected_calls in [("no", 0), ("yes", 1)]:
            with self.subTest(approval=approval):
                router, arguments = Mock(), Mock()
                router.post.side_effect = [
                    response({"route": "single"}),
                    response({"command_id": "search"}),
                    response(
                        {
                            "intent": "command",
                            "action": "search",
                            "arguments": {
                                "query": "synthetic",
                                "directory": str(self.source),
                            },
                        }
                    ),
                ]
                arguments.post.return_value = response(
                    {
                        "intent": "command",
                        "action": "search",
                        "arguments": {
                            "query": "synthetic",
                            "directory": str(self.source),
                        },
                    }
                )
                planner = CommandPlanner(arguments, router_client=router)
                with (
                    patch(
                        "searchify.cli.session.execute", wraps=session.execute
                    ) as execute,
                    patch(
                        "searchify.ai.command_planner.IntentInterpreter.interpret",
                        side_effect=AssertionError("No reclassification"),
                    ),
                ):
                    _, text = self.run_session(
                        ["Locate synthetic notes for me", "/route", "/exit"],
                        [approval],
                        planner,
                    )
                self.assertEqual(execute.call_count, expected_calls)
                self.assertIn("dispatcher: single", text)
                self.assertNotIn("SOURCE_CANARY_SYNTHETIC_PRIVATE_CONTENT", text)
