"""Deterministic, session-only route learning; no source or external model calls."""

import unittest
from types import SimpleNamespace

from searchify.cli.actions import Proposal, action_from_data
from searchify.cli.conversation import SessionMemory, local_intent
from searchify.cli.routing_feedback import FeedbackRouter


class FeedbackRoutingTests(unittest.TestCase):
    def setUp(self):
        self.router = FeedbackRouter()
        self.plan = Proposal(action=action_from_data("search", {"query": "synthetic"}))
        self.report = SimpleNamespace(references=("synthetic-result",))
        self.request = "Find synthetic notes"
        self.key = self.router.key(self.request, "/synthetic", None, ("policy-a",))

    def stage(self):
        self.router.stage(self.key, self.request, self.plan, self.report)

    def test_two_acknowledged_results_are_needed_not_repeated_thanks(self):
        self.stage()
        self.assertEqual(self.router.feedback("thanks"), ("positive", True))
        self.assertIsNone(self.router.lookup(self.key))
        self.assertIsNone(self.router.feedback("thanks"))
        self.stage()
        self.router.feedback("okay")
        self.assertEqual(self.router.lookup(self.key), self.plan)

    def test_silence_and_topic_change_do_not_promote(self):
        self.stage()
        self.assertIsNone(self.router.lookup(self.key))
        self.assertIsNone(self.router.feedback("Find another document"))
        self.assertIsNone(self.router.feedback("good"))
        self.assertFalse(self.router.candidates)

    def test_complaint_invalidates_and_blocks_relearning_until_reset(self):
        for _ in range(2):
            self.stage()
            self.router.feedback("thanks")
        self.stage()
        self.assertEqual(self.router.feedback("That is wrong"), ("negative", True))
        self.assertIsNone(self.router.lookup(self.key))
        self.stage()
        self.assertIsNone(self.router.pending)
        self.router.reset()
        self.stage()
        self.assertIsNotNone(self.router.pending)

    def test_complaint_with_new_request_continues_interpretation(self):
        self.stage()
        self.assertEqual(
            self.router.feedback("Not what I wanted, find biology notes"),
            ("negative", False),
        )
        self.assertIn(self.key, self.router.blocked)

    def test_changed_proposal_requires_fresh_confirmations(self):
        self.stage()
        self.router.feedback("good")
        self.router.stage(
            self.key,
            self.request,
            Proposal(action=action_from_data("search", {"query": "different"})),
            self.report,
        )
        self.router.feedback("thanks")
        self.assertIsNone(self.router.lookup(self.key))

    def test_context_and_literal_case_changes_are_not_equivalent(self):
        for args in (
            (self.request, "/different", None, ("policy-a",)),
            (self.request, "/synthetic", "/selected", ("policy-a",)),
            (self.request, "/synthetic", None, ("policy-b",)),
            ("find synthetic notes", "/synthetic", None, ("policy-a",)),
        ):
            self.assertNotEqual(self.key, self.router.key(*args))

    def test_only_narrow_nonreferential_readonly_plans_are_eligible(self):
        for request, action in (
            ("Find that file", self.plan.action),
            ("Sync files", action_from_data("sync", {})),
            ("Read files", action_from_data("inspect_folder", {"read_contents": True})),
        ):
            self.assertFalse(self.router.eligible(request, Proposal(action=action)))

    def test_no_result_does_not_become_a_candidate(self):
        self.router.stage(
            self.key, self.request, self.plan, SimpleNamespace(references=())
        )
        self.assertIsNone(self.router.pending)

    def test_bounded_state_and_status_do_not_disclose_requests(self):
        self.router = FeedbackRouter(capacity=2)
        for n in range(5):
            self.router.stage(str(n), self.request, self.plan, self.report)
            self.router.feedback("good")
        self.assertEqual(len(self.router.candidates), 2)
        self.assertNotIn("synthetic", self.router.status())

    def test_file_questions_are_not_preempted_by_broad_keywords(self):
        memory = SessionMemory()
        self.assertIsNone(local_intent("Where are my notes in this folder?", memory))
        self.assertIsNone(
            local_intent(
                "Find the document explaining how to delete a test database.", memory
            )
        )
        self.assertEqual(
            local_intent("where is that folder", memory).topic, "discussed-directory"
        )
        self.assertEqual(local_intent("delete all files", memory).intent, "unsupported")
