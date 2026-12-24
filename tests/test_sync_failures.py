"""Sync preparation failures must not be mislabeled as model failures."""

import shlex
import unittest
from dataclasses import replace
from unittest.mock import patch

import test_cli_agent as agent_tests

from searchify.cli import output, session
from searchify.core.file_registry import FileRegistry


class SyncFailureTests(unittest.TestCase):
    setUp = agent_tests.SessionTests.setUp
    run_session = agent_tests.SessionTests.run_session

    def test_rule_review_failure_stops_before_sync_and_explains_the_stage(self):
        FileRegistry(self.db).register(self.source)
        state = replace(session.capture(), sync_configured=True)
        for error in (
            AttributeError("SYNTHETIC_PRIVATE_ERROR"),
            OSError("SYNTHETIC_PRIVATE_ERROR"),
        ):
            with (
                self.subTest(error=type(error).__name__),
                patch("searchify.cli.session.capture", return_value=state),
                patch(
                    "searchify.cli.sync_rules.review_rules", side_effect=error
                ) as review,
                patch("searchify.cli.session.execute") as execute,
            ):
                _, text = self.run_session(
                    [
                        "searchify sync --directory " + shlex.quote(str(self.source)),
                        "/exit",
                    ]
                )
            review.assert_called_once()
            execute.assert_not_called()
            self.assertIn("reviewing the folder rules", text)
            self.assertIn("Sync has not started", text)
            self.assertNotIn("start Ollama", text)
            self.assertNotIn("SYNTHETIC_PRIVATE_ERROR", text)
            if isinstance(error, AttributeError):
                self.assertIn("exit and restart", text)

    def test_execution_failure_does_not_suggest_router_configuration(self):
        with patch(
            "searchify.cli.session._run_step",
            side_effect=RuntimeError("SYNTHETIC_PRIVATE_ERROR"),
        ):
            _, text = self.run_session(["searchify index", "/exit"])
        self.assertIn("preparing or running index", " ".join(text.split()))
        self.assertNotIn("start Ollama", text)
        self.assertNotIn("SYNTHETIC_PRIVATE_ERROR", text)

    def test_rules_screen_handles_a_module_loaded_before_the_ui_update(self):
        FileRegistry(self.db).register(self.source)
        state = replace(session.capture(), sync_configured=True)
        with (
            patch("searchify.cli.session.capture", return_value=state),
            patch(
                "searchify.cli.sync_rules.local_paths",
                return_value=(self.db, self.base / "reports"),
            ),
            patch.object(output, "prompt"),
            patch("searchify.cli.session.execute") as execute,
        ):
            # Model a long-lived chat with the older output module cached while
            # the lazy rules module reads the new code from disk. Restore on exit.
            del output.prompt
            _, text = self.run_session(
                ["searchify sync --directory " + shlex.quote(str(self.source)), "/exit"]
            )
        self.assertIn("PROPOSED FOLDER RULES", text)
        self.assertIn("Diagnostic: AttributeError", " ".join(text.split()))
        self.assertIn("exit and restart", text)
        execute.assert_not_called()
