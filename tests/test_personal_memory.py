"""Synthetic personal-name consent and recall regressions."""

import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from uuid import uuid4

from searchify.cli.conversation import SessionMemory
from searchify.cli.personal_memory import handle
from searchify.services.chat_history import ChatSummaryStore


class PersonalMemoryTests(unittest.TestCase):
    def setUp(self):
        self.memory = SessionMemory()
        self.store = Mock()

    def ask(self, text, store=None):
        capture = StringIO()
        with redirect_stdout(capture):
            handled = handle(text, self.memory, store or self.store)
        return handled, capture.getvalue()

    def test_unknown_name_offers_consent_not_recap(self):
        for text in ("Whats my name?", "What's my name?", "Do you remember my name?"):
            handled, result = self.ask(text)
            self.assertTrue(handled)
            self.assertIn("haven’t shared", result)
            self.assertNotIn("CHAT SO FAR", result)
        self.store.list.assert_not_called()
        self.store.load.assert_not_called()

    def test_explicit_introduction_is_known_without_lookup(self):
        self.ask("My name is Alex Example")
        self.assertIn("Alex Example", self.ask("Whats my name?")[1])
        self.store.list.assert_not_called()

    def test_no_and_topic_change_cancel_lookup(self):
        self.ask("Whats my name?")
        self.ask("no")
        self.ask("yes")
        self.ask("Whats my name?")
        self.assertFalse(self.ask("inspect this folder")[0])
        self.assertFalse(self.ask("yes")[0])
        self.store.list.assert_not_called()

    def test_approved_lookup_uses_topics_only(self):
        self.store.list.return_value = [("synthetic", "timestamp")]
        self.store.load.return_value = {
            "summary": {"topics": ["My name is Alex Example"]}
        }
        self.ask("Whats my name?")
        self.assertIn("saved chat", self.ask("yes")[1])
        self.assertEqual(self.memory.personal_name, "Alex Example")
        self.store.save.assert_not_called()

    def test_no_introduction_or_ambiguous_names_do_not_guess(self):
        self.store.list.return_value = [("synthetic", "timestamp")]
        for topics in (
            ["Read /Users/Alex", "The document says my name is Alex"],
            ["Call me Alex", "Call me Sam"],
        ):
            self.store.load.return_value = {"summary": {"topics": topics}}
            self.ask("Whats my name?")
            self.ask("yes")
            self.assertIsNone(self.memory.personal_name)

    def test_failure_does_not_expose_error(self):
        self.store.list.side_effect = ValueError("synthetic sensitive error")
        self.ask("Whats my name?")
        result = self.ask("yes")[1]
        self.assertIn("couldn’t read", result)
        self.assertNotIn("sensitive", result)

    def test_real_summary_database_lookup_is_read_only(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "synthetic.sqlite"
            store = ChatSummaryStore(path)
            previous = SessionMemory()
            previous.remember("Call me Alex Example", "Nice to meet you.")
            store.save(
                str(uuid4()), None, previous.digest.snapshot(previous, 6000), 6000
            )
            before = path.read_bytes()
            self.ask("Whats my name?", store)
            self.assertIn("Alex Example", self.ask("yes", store)[1])
            self.assertEqual(before, path.read_bytes())

    def test_semantic_name_question_is_answer_only(self):
        from intent_support import meaning, response

        from searchify.ai.command_planner import CommandPlanner
        from searchify.ai.intent_planning import allowed_actions
        from searchify.cli.session import _validated

        client = Mock()
        client.post.return_value = response(
            meaning("describe", "unknown", information="user_name")
        )
        proposal = CommandPlanner(client).propose(
            "Can you recall what I am called?", {}
        )
        self.assertEqual(proposal.topic, "personal-name")
        self.assertIsNone(_validated(proposal).action)
        self.assertEqual(allowed_actions(proposal.understanding, []), set())
        self.assertEqual(client.post.call_count, 1)
