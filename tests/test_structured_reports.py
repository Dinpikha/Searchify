"""Render real report producers with synthetic evidence, including actual ANSI styles."""

import io
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from rich.cells import cell_len
from rich.console import Console
from rich.text import Text

from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.cli.result_reports import sync_result
from searchify.cli.status_report import report_sections
from searchify.ui.reporting import StatusText, cell


class StructuredReportTests(unittest.TestCase):
    def setUp(self):
        ui.clear_report()
        self.addCleanup(ui.clear_report)

    def local(self):
        return {
            "directory": "/synthetic/Desktop/Searchify",
            "registration_path": "/synthetic/Desktop/Searchify",
            "registered": True,
            "indexed": 297,
            "statuses": {
                "completed": 10,
                "pending": 1,
                "processing": 0,
                "failed": 0,
                "skipped": 266,
            },
        }

    def cloud(self):
        return {
            "state": "live observation",
            "cloud_records": 0,
            "verified_files": 0,
            "missing": 297,
            "mismatched": 0,
            "summary_records": 0,
        }

    def render(self, callback, width=80, color=False):
        stream = io.StringIO()
        console = Console(
            file=stream,
            width=width,
            force_terminal=True,
            color_system="standard" if color else None,
            no_color=not color,
        )
        with (
            patch.object(output, "_console", return_value=console),
            patch.object(output, "is_interactive", return_value=True),
            output.centered_workspace(),
        ):
            callback()
        return stream.getvalue()

    def test_status_has_distinct_layers_and_supported_mismatch(self):
        text = self.render(
            lambda: ui.report(
                "SEARCHIFY · FOLDER STATUS",
                summary=(("Folder", self.local()["directory"]),),
                sections=report_sections(self.local(), self.cloud()),
            )
        )
        for label in (
            "LOCAL STORAGE",
            "CLOUD STORAGE",
            "STORAGE DETAILS",
            "Recorded completed:",
            "Verified synced files:",
            "Local/cloud mismatch:",
        ):
            self.assertIn(label, text)
        self.assertIn(
            "10 recorded completions require investigation", " ".join(text.split())
        )
        self.assertEqual(text.count("Recorded completed:"), 1)

    def test_local_completed_is_cyan_and_only_live_verification_is_green(self):
        console = Console(
            file=io.StringIO(), force_terminal=True, color_system="standard"
        )
        local_segments = list(console.render(cell(StatusText("10", "recorded"))))
        cloud_segments = list(console.render(cell(StatusText("10", "verified"))))
        self.assertEqual(
            next(
                segment.style.color.name
                for segment in local_segments
                if segment.text == "10"
            ),
            "cyan",
        )
        self.assertEqual(
            next(
                segment.style.color.name
                for segment in cloud_segments
                if segment.text == "10"
            ),
            "green",
        )
        self.assertNotIn(
            "green",
            [
                segment.style.color.name
                for segment in console.render(cell("Cloud verified"))
                if segment.style and segment.style.color
            ],
        )

    def test_status_style_survives_redaction_and_report_construction(self):
        self.render(
            lambda: ui.report(
                "STATUS",
                sections=(
                    (
                        "Local storage",
                        (("Recorded completed", StatusText(10, "recorded")),),
                    ),
                ),
            )
        )
        value = dict(ui.latest_report().sections[0][1])["Recorded completed"]
        self.assertEqual(value, "10")
        self.assertEqual(value.state, "recorded")

    def test_wide_unicode_ansi_and_long_paths_fit_all_requested_widths(self):
        for width in (40, 60, 80, 100, 120, 153):
            for color in (False, True):
                with self.subTest(width=width, color=color):
                    text = self.render(
                        lambda: ui.report(
                            "FILES",
                            summary=(("Folder", "/synthetic/" + "長い名前/" * 30),),
                            columns=("Filename", "Local status", "Cloud status"),
                            rows=[
                                (
                                    "long-文件名-" * 30 + ".md",
                                    StatusText("Completed", "recorded"),
                                    StatusText("Unknown", "unknown"),
                                )
                            ],
                        ),
                        width,
                        color,
                    )
                    plain = Text.from_ansi(text).plain
                    self.assertTrue(
                        all(cell_len(line) <= width for line in plain.splitlines())
                    )
                    self.assertNotIn("╭", plain)
                    if not color:
                        self.assertNotIn("\x1b", text)

    def test_label_value_columns_and_continuation_lines_align(self):
        text = self.render(
            lambda: ui.report(
                "STATUS",
                sections=(
                    (
                        "Local storage",
                        (
                            ("Recorded completed", "10"),
                            ("Indexed files", "297"),
                            ("Details", "long observation " * 20),
                        ),
                    ),
                    (
                        "Cloud storage",
                        (
                            ("Visible cloud records", "35"),
                            ("Verified synced files", "10"),
                        ),
                    ),
                ),
            ),
            100,
        )
        rows = text.splitlines()
        positions = [
            next(row for row in rows if key + ":" in row).index(value)
            for key, value in [
                ("Recorded completed", "10"),
                ("Indexed files", "297"),
                ("Visible cloud records", "35"),
                ("Verified synced files", "10"),
            ]
        ]
        self.assertEqual(len(set(positions)), 1)
        continuation = [
            row for row in rows if "observation" in row and "Details:" not in row
        ]
        self.assertTrue(continuation)
        self.assertTrue(all(row.startswith(" " * positions[0]) for row in continuation))

    def test_empty_file_results_have_headers_and_one_empty_message(self):
        text = self.render(
            lambda: ui.report(
                "FILES", columns=("Filename", "Local status", "Cloud status")
            )
        )
        self.assertEqual(text.count("No matching files"), 1)
        self.assertNotIn("completed successfully", text)

    def test_large_results_are_bounded_and_details_keep_full_evidence(self):
        rows = [(f"file-{index}.md", "Completed", "Unknown") for index in range(1000)]
        text = self.render(
            lambda: ui.report(
                "FILES", columns=("Filename", "Local status", "Cloud status"), rows=rows
            )
        )
        self.assertIn("Showing 20 of 1000", text)
        self.assertNotIn("file-999.md", text)
        self.assertEqual(len(ui.latest_report().details), 1000)
        with (
            patch("builtins.open", side_effect=AssertionError("No new file reads")),
            patch("socket.socket.connect", side_effect=AssertionError("No network")),
        ):
            detailed = self.render(lambda: ui.show_details("1000"))
        self.assertIn("file-999.md", detailed)

    def test_sync_separates_writes_and_unchecked_cloud_state(self):
        report = {
            "counts": {"completed": 10, "failed": 0, "skipped": 266, "stale": 0},
            "processing": {
                "summary_generated": 10,
                "summary_reused": 0,
                "summary_saved": 10,
                "embedding_saved": 10,
            },
            "outcomes": [],
            "run_errors": [],
        }
        text = self.render(
            lambda: sync_result(report, local_status={"pending": 1, "processing": 0})
        )
        for heading in ("SYNC SUMMARY", "STORAGE DETAILS", "PROCESSING DETAILS"):
            self.assertIn(heading, text)
        self.assertIn("Pending: 1", " ".join(text.split()))
        self.assertIn("Cloud verified: Not checked", " ".join(text.split()))
        self.assertIn("Supabase · 10 acknowledged writes", " ".join(text.split()))
        self.assertNotIn("saved locally", text)
        self.assertEqual(text.count("Cloud verified:"), 1)
        self.assertEqual(text.count("SYNC SUMMARY"), 1)

    def test_failed_summary_write_is_not_presented_as_local_persistence(self):
        report = {
            "counts": {"completed": 0, "failed": 1, "skipped": 0, "stale": 0},
            "processing": {
                "summary_generated": 1,
                "summary_reused": 0,
                "summary_saved": 0,
                "embedding_saved": 0,
            },
            "outcomes": [],
            "run_errors": [],
        }
        text = self.render(lambda: sync_result(report))
        self.assertIn("NEEDS ATTENTION", text)
        self.assertIn("no confirmed summary write", " ".join(text.split()))
        self.assertIn("no local summary backup", " ".join(text.split()))
        self.assertNotIn("Cloud verified: 0", " ".join(text.split()))

    def test_paragraph_preference_cannot_flatten_operational_reports_or_duplicate_them(
        self,
    ):
        with ui.response_format("paragraph"):
            text = self.render(
                lambda: ui.report(
                    "STATUS",
                    sections=(("Local storage", (("Recorded completed", 10),)),),
                    paragraph="DUPLICATED_STATS_PARAGRAPH",
                    notes=("A short scope note.", "A short scope note."),
                )
            )
        self.assertIn("LOCAL STORAGE", text)
        self.assertNotIn("DUPLICATED_STATS_PARAGRAPH", text)
        self.assertEqual(text.count("A short scope note."), 1)

    def test_redirected_output_is_plain_structured_even_with_forced_color(self):
        with (
            patch.dict(os.environ, {"FORCE_COLOR": "1"}),
            patch.object(output, "is_interactive", return_value=False),
            patch.object(output, "_console", return_value=None),
            redirect_stdout(io.StringIO()) as stream,
        ):
            ui.report(
                "STATUS",
                sections=(
                    (
                        "Local storage",
                        (("Recorded completed", StatusText(10, "recorded")),),
                    ),
                    (
                        "Cloud storage",
                        (("Verified", StatusText("Unknown", "unknown")),),
                    ),
                ),
            )
        text = stream.getvalue()
        self.assertIn("LOCAL STORAGE\n  Recorded completed: 10", text)
        self.assertIn("CLOUD STORAGE", text)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("╭", text)

    def test_followup_counts_use_evidence_keys_not_display_labels(self):
        from searchify.cli.actions import action_from_data
        from searchify.cli.conversation import SessionMemory

        self.render(
            lambda: ui.report(
                "STATUS",
                sections=(
                    ("Renamed visual section", (("Human label", "not a metric"),)),
                ),
                coverage=(
                    ("indexed_files", "297"),
                    ("recorded_completed", "10"),
                    ("cloud_records", "35"),
                    ("cloud_verified", "10"),
                    ("evidence_state", "live observation"),
                ),
            )
        )
        memory = SessionMemory()
        memory.finished(
            action_from_data(
                "status", {"directory": "/synthetic/Project", "live": True}
            ),
            0,
            True,
            (),
            ui.latest_report(),
        )
        observation = memory.status_evidence[-1]
        self.assertEqual(observation["recorded_completed"], 10)
        self.assertEqual(observation["cloud_records"], 35)
        self.assertEqual(observation["cloud_matches"], 10)
        self.assertEqual(observation["indexed"], 297)

    def test_no_color_environment_has_the_same_structured_values(self):
        with patch.dict(os.environ, {"NO_COLOR": "1"}):
            text = self.render(
                lambda: ui.report(
                    "STATUS", sections=report_sections(self.local(), self.cloud())
                )
            )
        self.assertNotIn("\x1b", text)
        self.assertIn("LOCAL STORAGE", text)
        self.assertIn("Recorded completed: 10", " ".join(text.split()))

    def test_cached_search_does_not_duplicate_source_or_notes(self):
        from searchify.cli.conversation import FileReference

        self.render(
            lambda: ui.report(
                "SEARCH RESULTS",
                references=(FileReference("/synthetic/notes.md", "metadata"),),
                coverage=(("search_mode", "filenames"),),
            )
        )
        cached = ui.latest_report()
        text = self.render(lambda: ui.show_cached(cached, "paragraph"))
        self.assertEqual(text.count("Source:"), 1)
        self.assertEqual(text.count("These are possible matches"), 1)
        self.assertEqual(text.count("SEARCH RESULTS"), 1)

    def test_generator_rows_are_preserved_for_cached_details(self):
        self.render(
            lambda: ui.report(
                "FILES",
                columns=("Filename",),
                rows=((f"file-{index}.md",) for index in range(3)),
            )
        )
        self.assertEqual(len(ui.latest_report().details), 3)

    def test_rendering_does_not_mutate_backend_report_counts_or_data(self):
        from copy import deepcopy

        report = {
            "counts": {"completed": 10, "failed": 0, "skipped": 266, "stale": 0},
            "run_errors": [],
            "outcomes": [],
        }
        original = deepcopy(report)
        self.render(lambda: sync_result(report))
        self.assertEqual(report, original)

    def test_verbose_result_shows_filename_diagnostics_once(self):
        report = {
            "counts": {"completed": 0, "failed": 1, "skipped": 0, "stale": 0},
            "run_errors": [],
            "outcomes": [
                {
                    "filename": "synthetic.md",
                    "outcome": "failed",
                    "error": {
                        "category": "http_permission",
                        "message": "SYNTHETIC_UNSAFE_BODY",
                        "exception_type": "SyntheticError",
                        "stage": "persistence",
                        "retryable": False,
                        "http_status": 403,
                        "provider_request_id": "synthetic-request-1",
                    },
                }
            ],
        }
        text = self.render(lambda: sync_result(report, verbose=True), 120)
        self.assertIn("synthetic.md", text)
        self.assertIn("HTTP 403", " ".join(text.split()))
        self.assertNotIn("SYNTHETIC_UNSAFE_BODY", text)
        self.assertEqual(text.count("synthetic.md"), 1)
        self.assertEqual(text.count("SYNC SUMMARY"), 1)

    def test_error_is_single_structured_result_with_redacted_cause(self):
        text = self.render(
            lambda: ui.error(
                "CLOUD ERROR",
                "SYNTHETIC_FAILURE sk-INVALID_SYNTHETIC_SECRET_12345",
                "Sign in, then retry the same read-only check.",
            )
        )
        self.assertIn("Result:", text)
        self.assertEqual(text.count("SYNTHETIC_FAILURE"), 1)
        self.assertNotIn("sk-INVALID_SYNTHETIC_SECRET_12345", text)
        self.assertIn("[redacted]", text)
