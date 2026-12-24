"""Search conversation rendering uses synthetic cached evidence only."""

import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

from searchify.cli import presentation as ui
from searchify.cli.actions import Proposal
from searchify.cli.conversation import FileReference, SessionMemory


class SearchAnswerTests(unittest.TestCase):
    def render(self, references=(), mode="filenames", style="conversation"):
        stream = StringIO()
        with (
            redirect_stdout(stream),
            patch("searchify.cli.output.is_interactive", return_value=True),
            ui.response_format(style),
        ):
            ui.report(
                "SEARCH RESULTS",
                references=references,
                coverage=(("search_mode", mode), ("registered_roots", "2")),
            )
        return " ".join(stream.getvalue().split())

    def test_filename_matches_are_candidates_with_honest_scope(self):
        text = self.render([FileReference("/synthetic/notes.pdf", "metadata")])
        self.assertIn("possible matches", text)
        self.assertIn("/synthetic/notes.pdf", text)
        self.assertIn("indexed filenames across 2 registered folders", text)
        self.assertIn("not the contents", text)
        self.assertIn("SEARCH RESULTS", text)
        self.assertIn("Filename", text)

    def test_semantic_matches_use_saved_evidence_not_instructions(self):
        text = self.render(
            [
                FileReference(
                    "/synthetic/lecture.pdf",
                    "semantic",
                    ("Synthetic lecture about cell biology.",),
                )
            ],
            "descriptions",
        )
        self.assertIn("Saved description", text)
        self.assertIn("Synthetic lecture", text)
        self.assertIn("saved descriptions", text)
        self.assertIn("rather than a confirmed identification", text)

    def test_empty_results_do_not_claim_computer_was_scanned(self):
        text = self.render()
        self.assertIn("doesn’t mean the file isn’t on your computer", text)
        self.assertIn("Folders you haven’t added aren’t covered", text)
        self.assertNotIn("I inspected", text)

    def test_results_are_bounded_and_details_remain_available(self):
        text = self.render(
            [FileReference(f"/synthetic/note{n}.pdf", "metadata") for n in range(8)]
        )
        self.assertIn("Showing 5 of 8", text)
        self.assertNotIn("/synthetic/note5.pdf", text)
        self.assertIn("/details", text)

    def test_explicit_table_rendering_stays_available(self):
        self.assertIn("SEARCH RESULTS", self.render(style="table"))

    def test_summary_followup_uses_saved_description_without_model_or_source_read(self):
        memory = SessionMemory()
        memory.files = (
            FileReference(
                "/synthetic/lecture.pdf", "semantic", ("Cell biology notes.",)
            ),
        )
        stream = StringIO()
        with redirect_stdout(stream):
            memory.follow_up(
                Proposal(intent="follow-up", topic="explain", result=1),
                "tell me about the first file",
            )
        self.assertIn(
            "Its saved description says: Cell biology notes.", stream.getvalue()
        )
        self.assertIn("haven’t reopened", stream.getvalue())

    def test_metadata_does_not_pretend_to_be_content_summary(self):
        memory = SessionMemory()
        memory.files = (
            FileReference("/synthetic/lecture.pdf", "metadata", ("Size: 100",)),
        )
        stream = StringIO()
        with redirect_stdout(stream):
            memory.follow_up(
                Proposal(intent="follow-up", topic="explain", result=1),
                "tell me about the first file",
            )
        self.assertIn("can’t describe its contents yet", stream.getvalue())
