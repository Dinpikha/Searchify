"""Transcript regressions: outcome ownership, storage evidence and quiet progress."""

import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from rich.cells import cell_len
from rich.console import Console

from searchify.ai.command_planner import CommandPlanner
from searchify.ai.sync_request import sync_proposal
from searchify.cli import output, presentation
from searchify.cli.conversation import SessionMemory
from searchify.cli.interaction import resolve_reply
from searchify.cli.status_report import compact_summary
from searchify.cli.sync import ProgressDisplay
from searchify.reporting.skip_reasons import groups
from searchify.ui.sync_progress import estimate, render


class OutcomeContractTests(unittest.TestCase):
    def test_processing_goal_never_becomes_directory_listing(self):
        for request in (
            "Summarize this folder, but exclude caches and environment files.",
            "Generate and store summaries for this repository, excluding .env and virtual environments.",
            "Summarize this folder, exclude caches and environment files, and sync the results.",
        ):
            with self.subTest(request=request):
                small, large = Mock(), Mock()
                planner = CommandPlanner(large, router_client=small)
                decision = planner.propose(
                    request, {"location": {"working_directory": "/synthetic/Project"}}
                )
                self.assertEqual(decision.action.name, "sync")
                self.assertEqual(decision.action.get("directory"), "/synthetic/Project")
                small.post.assert_not_called()
                large.post.assert_not_called()

    def test_explanations_status_negation_and_conditional_goals_are_not_fast_actions(
        self,
    ):
        for request in (
            "How do I summarize this folder?",
            "Is this folder summarized?",
            "Do not sync this folder.",
            "I do not want you to summarize this folder.",
            "Do not generate summaries for this folder.",
            "Find notes; if missing, sync this folder.",
            "Sync this folder then remove another folder.",
        ):
            with self.subTest(request=request):
                self.assertIsNone(sync_proposal(request, {}))

    def test_offline_processing_conflict_is_not_silently_uploaded(self):
        from searchify.ai.request_limits import enforce_limits
        from searchify.cli.actions import PlanError, Proposal, action_from_data

        result = sync_proposal("Summarize this folder but stay offline", {})
        self.assertIsNotNone(result.question)
        for name, arguments in (
            ("sync", {"directory": "/synthetic/Project"}),
            ("summarize", {}),
            ("search", {"query": "notes", "semantic": True}),
        ):
            with self.subTest(action=name), self.assertRaises(PlanError):
                enforce_limits(
                    Proposal(action=action_from_data(name, arguments)),
                    "Find or summarize notes while offline",
                )
        preview = Proposal(action=action_from_data("sync", {"dry_run": True}))
        self.assertEqual(enforce_limits(preview, "Preview work offline"), preview)

    def test_declared_live_check_is_not_replaced_by_processing(self):
        planner = CommandPlanner(Mock(), router_client=Mock())
        result = planner.propose(
            "Now check the live cloud for this folder",
            {
                "location": {"working_directory": "/synthetic/Project"},
            },
        )
        self.assertEqual(result.action.name, "status")
        self.assertTrue(result.action.get("live"))

    def test_clarification_retains_original_processing_goal(self):
        context = {
            "location": {"working_directory": "/synthetic/Project"},
            "conversation": {
                "pending_clarification": {
                    "request": "Summarize this folder and exclude caches.",
                    "question": "Which folder?",
                }
            },
        }
        result = sync_proposal("/synthetic/Other", context)
        # An ambiguous pair of paths must not silently broaden the workflow.
        self.assertTrue(
            result.question or result.action.get("directory") == "/synthetic/Other"
        )


class InteractionStateTests(unittest.TestCase):
    def test_idle_short_replies_do_not_plan_or_recall_a_name(self):
        for text in ("y", "yes", "okay", "no", "cancel"):
            with self.subTest(text=text):
                memory = SessionMemory()
                reply = resolve_reply(text, memory)
                self.assertTrue(reply.consumed)
                self.assertFalse(memory.pending_name_recall)
                self.assertIsNone(memory.pending)

    def test_choice_question_and_cancellation_have_explicit_ownership(self):
        memory = SessionMemory()
        with redirect_stdout(io.StringIO()):
            memory.clarify("summarize this folder", "Which folder should I use?")
        self.assertTrue(resolve_reply("y", memory).consumed)
        self.assertIsNotNone(memory.pending)
        self.assertTrue(resolve_reply("cancel", memory).cancelled)
        self.assertIsNone(memory.pending)

    def test_yes_no_clarification_goes_to_planning_without_granting_approval(self):
        memory = SessionMemory()
        with redirect_stdout(io.StringIO()):
            memory.clarify("find notes", "Would you like to search saved descriptions?")
        self.assertEqual(memory.pending["reply_kind"], "yes-no")
        self.assertFalse(resolve_reply("yes", memory).consumed)
        self.assertIsNone(memory.last_command)

    def test_clarification_preserves_constraints_beyond_old_400_character_cutoff(self):
        memory = SessionMemory()
        request = (
            "Summarize this folder. "
            + "Synthetic context. " * 30
            + "Exclude **/private/**."
        )
        with redirect_stdout(io.StringIO()):
            memory.clarify(request, "Which folder?")
        self.assertEqual(memory.pending["request"], request)

    def test_name_recall_consent_stays_separate(self):
        memory = SessionMemory()
        memory.pending_name_recall = True
        self.assertFalse(resolve_reply("yes", memory).consumed)
        self.assertTrue(resolve_reply("cancel", memory).cancelled)
        self.assertFalse(memory.pending_name_recall)
        with redirect_stdout(io.StringIO()):
            memory.clarify("summarize this folder", "Which folder?")
        self.assertFalse(memory.pending_name_recall)
        self.assertTrue(resolve_reply("yes", memory).consumed)


class ProgressEvidenceTests(unittest.TestCase):
    def test_live_updates_never_append_per_file_messages(self):
        with (
            patch.object(output, "is_interactive", return_value=True),
            redirect_stdout(io.StringIO()) as stream,
        ):
            display = ProgressDisplay(detailed=True)
            display(6, "queued")
            for index in range(6):
                display(f"synthetic-{index}.txt", "processing")
                display(
                    {"stage": "summarization", "event": "started"}, "processing_stage"
                )
                display(f"synthetic-{index}.txt", "completed")
        self.assertEqual(stream.getvalue(), "")
        self.assertEqual(display.queue_done, 6)
        self.assertEqual(display.completed, 6)

    def test_verbose_diagnostics_do_not_start_a_concurrent_live_renderer(self):
        from searchify.ui.sync_progress import live

        console = Console(file=io.StringIO(), force_terminal=True)
        with (
            patch.object(output, "is_interactive", return_value=True),
            patch.object(output, "_console", return_value=console),
            patch("rich.live.Live") as renderer,
        ):
            display = ProgressDisplay(verbose=True)
            with live(display), redirect_stdout(io.StringIO()):
                display("synthetic.txt", "processing")
        renderer.assert_not_called()

    def test_eta_waits_smooths_and_declines_unreliable_estimates(self):
        self.assertEqual(estimate([10, 10], 10), "Calculating…")
        self.assertEqual(estimate([10] * 5, 12), "About 2 minutes")
        self.assertEqual(estimate([10] * 5 + [20], 12), "About 2 minutes")
        self.assertEqual(estimate([1, 1, 1, 1, 200], 12), "Time remaining uncertain")
        self.assertEqual(estimate([], 0), "No work remaining")
        self.assertEqual(estimate([10] * 5, None), "Calculating…")

    def test_progress_fits_requested_widths_and_keeps_observed_counts(self):
        with patch.object(output, "is_interactive", return_value=True):
            display = ProgressDisplay()
        display(31, "queued")
        display("very-long-文件名-" * 20 + ".md", "processing")
        display.completed, display.failed, display.skipped = 10, 2, 266
        for width in (60, 80, 100, 120, 153):
            stream = io.StringIO()
            console = Console(file=stream, width=width, color_system=None)
            console.print(render(display, console))
            self.assertTrue(
                all(cell_len(line) <= width for line in stream.getvalue().splitlines())
            )
            self.assertIn("266", stream.getvalue())
            self.assertNotIn("\x1b", stream.getvalue())

    def test_skip_groups_are_disjoint_and_ignore_non_skipped_outcomes(self):
        rows = [
            {"outcome": "skipped", "reason": "excluded_pattern"},
            {"outcome": "skipped", "reason": "already_synchronized"},
            {"outcome": "skipped", "reason": "unsupported_file_type"},
            {"outcome": "failed", "reason": "excluded_pattern"},
        ]
        result = groups(rows)
        self.assertEqual(sum(result.values()), 3)
        self.assertEqual(result["Already up to date"], 1)
        self.assertNotIn("Nested registered root", result)


class StorageEvidenceTests(unittest.TestCase):
    def local(self):
        return {
            "directory": "/synthetic/Project",
            "registered": True,
            "registration_path": "/synthetic/Project",
            "indexed": 4,
            "statuses": {"completed": 2, "pending": 1, "processing": 0, "failed": 1},
        }

    def test_offline_counts_do_not_become_generated_or_cloud_verified_counts(self):
        rows = dict(compact_summary(self.local()))
        self.assertIn("Unknown", rows["Cloud"])
        self.assertEqual(
            rows["Summaries"], "2 recorded completed; not stored in SQLite"
        )
        self.assertNotIn("2 generated", rows["Summaries"])

    def test_partial_remote_counts_remain_distinct_from_local_history(self):
        cloud = {
            "state": "live observation",
            "cloud_records": 5,
            "summary_records": 3,
            "verified_files": 2,
            "missing": 1,
            "mismatched": 1,
        }
        rows = dict(compact_summary(self.local(), cloud))
        self.assertIn("Partially synced", rows["Cloud"])
        self.assertIn("5 visible", rows["Cloud records"])
        self.assertIn("3 visible in Supabase", rows["Summaries"])
        self.assertEqual(rows["Cloud gaps"], "1 missing; 1 mismatched")

    def test_unverified_and_stale_inventories_are_not_called_fully_synced(self):
        local = self.local()
        unknown = dict(compact_summary(local, {"cloud_records": None}))
        self.assertIn("Unknown", unknown["Cloud"])
        cloud = {
            "state": "live observation",
            "cloud_records": 4,
            "verified_files": 4,
            "missing": 0,
            "mismatched": 0,
        }
        verified = dict(compact_summary(local, cloud))
        self.assertIn("current eligibility not scanned", verified["Cloud"])
        self.assertNotIn("All eligible", verified["Cloud"])


class ApprovedWorkflowTests(unittest.TestCase):
    from test_sync_workflow import AgentSyncApprovalTests as _Fixture

    setUp = _Fixture.setUp
    run_session = _Fixture.run_session
    prepare = _Fixture.prepare

    def test_natural_goal_reaches_real_sync_with_rules_and_two_approvals(self):
        _, service, summarizer = self.prepare()
        planner = CommandPlanner(Mock(), router_client=Mock())
        with patch("searchify.services.sync_service.SyncService", return_value=service):
            _, text = self.run_session(
                [
                    "Summarize this folder, exclude caches and environment files and **/extra/**, and sync the results.",
                    "y",
                    "/exit",
                ],
                ["y", "y"],
                planner,
            )
        summarizer.summarize.assert_called_once()
        self.assertIn("Generated now", text)
        self.assertNotIn("PROPOSED FOLDER RULES · not saved\n{", text)
        self.assertIn("nothing waiting for approval", text)
        self.assertNotIn("What should I call you", text)
        from searchify.core.file_registry import FileRegistry

        registry = FileRegistry(self.db)
        self.assertIn(
            "**/extra/**", registry.rules(registry.directories()[0]["id"]).exclude
        )
        self.assertEqual(
            service.last_result["report"]["processing"]["summary_generated"], 1
        )
        self.assertEqual(
            service.last_result["report"]["processing"]["summary_saved"], 1
        )

    def test_cloud_failure_after_generation_is_reported_as_unsaved(self):
        _, service, summarizer = self.prepare()
        service.summaries.upsert_summary = Mock(
            side_effect=ConnectionError("synthetic failure")
        )
        with patch("searchify.services.sync_service.SyncService", return_value=service):
            _, text = self.run_session(
                ["Summarize this folder and sync the results.", "/exit"],
                ["y", "y"],
                CommandPlanner(Mock(), router_client=Mock()),
            )
        summarizer.summarize.assert_called_once()
        report = service.last_result["report"]
        self.assertEqual(report["processing"]["summary_generated"], 1)
        self.assertEqual(report["processing"]["summary_saved"], 0)
        self.assertEqual(report["counts"]["completed"], 0)
        self.assertIn("no confirmed summary write", " ".join(text.split()))
        self.assertIn("no local summary backup", " ".join(text.split()))

    def test_declining_processing_after_rule_save_never_generates_summaries(self):
        _, service, summarizer = self.prepare()
        with patch(
            "searchify.services.sync_service.SyncService", return_value=service
        ) as constructor:
            self.run_session(
                ["Summarize this folder and sync it.", "/exit"],
                ["y", "n"],
                CommandPlanner(Mock(), router_client=Mock()),
            )
        constructor.assert_not_called()
        summarizer.summarize.assert_not_called()

    def test_embedding_failure_distinguishes_generated_from_saved_summary(self):
        _, service, summarizer = self.prepare()
        service.embeddings.embed.side_effect = ConnectionError(
            "synthetic embedding failure"
        )
        with patch("searchify.services.sync_service.SyncService", return_value=service):
            self.run_session(
                ["Summarize this folder and sync it.", "/exit"],
                ["y", "y"],
                CommandPlanner(Mock(), router_client=Mock()),
            )
        summarizer.summarize.assert_called_once()
        processing = service.last_result["report"]["processing"]
        self.assertEqual(processing["summary_generated"], 1)
        self.assertEqual(processing["embedding_generated"], 0)
        self.assertEqual(processing["summary_saved"], 0)

    def test_vector_write_failure_reports_partial_persistence(self):
        _, service, _ = self.prepare()
        service.summaries.save_embedding = Mock(
            side_effect=ConnectionError("synthetic vector write failure")
        )
        with patch("searchify.services.sync_service.SyncService", return_value=service):
            self.run_session(
                ["Summarize this folder and sync it.", "/exit"],
                ["y", "y"],
                CommandPlanner(Mock(), router_client=Mock()),
            )
        report = service.last_result["report"]
        self.assertEqual(report["processing"]["summary_saved"], 1)
        self.assertEqual(report["processing"]["embedding_saved"], 0)
        self.assertEqual(report["counts"]["completed"], 0)

    def test_stage_events_reflect_processing_order_and_do_not_expose_contents(self):
        _, service, _ = self.prepare()
        events = []
        result = service.sync(
            progress_callback=lambda value, event: events.append((value, event)),
            directory=str(self.source),
        )
        stages = [
            value["stage"]
            for value, event in events
            if event == "processing_stage" and value["event"] == "started"
        ]
        self.assertEqual(
            stages,
            [
                "reconciliation",
                "summarization",
                "embedding",
                "persistence",
                "verification",
            ],
        )
        self.assertEqual(result["report"]["counts"]["completed"], 1)
        self.assertNotIn("SOURCE_CANARY", str(events))
        self.assertNotIn("Synthetic derived description", str(events))

    def test_clarification_keeps_user_exclusions_through_approval(self):
        from searchify.cli.actions import Proposal
        from searchify.core.file_registry import FileRegistry

        _, service, summarizer = self.prepare()
        actual = CommandPlanner(Mock(), router_client=Mock())
        calls = []

        def propose(request, context):
            calls.append(request)
            if len(calls) == 1:
                return Proposal(
                    intent="clarification", question="Which folder should I use?"
                )
            return actual.propose(request, context)

        planner = Mock()
        planner.propose.side_effect = propose
        with patch("searchify.services.sync_service.SyncService", return_value=service):
            self.run_session(
                [
                    "Summarize a folder, excluding **/requested-extra/**, and sync it.",
                    str(self.source),
                    "/exit",
                ],
                ["y", "y"],
                planner,
            )
        summarizer.summarize.assert_called_once()
        registry = FileRegistry(self.db)
        self.assertIn(
            "**/requested-extra/**",
            registry.rules(registry.directories()[0]["id"]).exclude,
        )

    def test_standalone_summary_uses_real_stage_observations_and_reports_reuse(self):
        from types import SimpleNamespace

        from searchify.cli.summarize import run

        _, service, _ = self.prepare()
        service.sync(directory=str(self.source))
        remote = next(iter(service.files.rows.values()))
        remote["summary_status"] = "pending"
        with (
            patch.object(
                service.files,
                "get_pending_summaries",
                return_value=[dict(remote)],
                create=True,
            ),
            patch(
                "searchify.services.summary_service.SummaryService",
                return_value=service.summary_service,
            ),
            redirect_stdout(io.StringIO()),
        ):
            code = run(
                SimpleNamespace(
                    limit=5,
                    retry_failed=False,
                    recover_processing=False,
                    retry_permanent=False,
                    verbose=False,
                )
            )
        self.assertEqual(code, 0)
        report = presentation.latest_report()
        self.assertEqual(report.title, "SUMMARY RESULTS")
        counts = {key: value for _, rows in report.sections for key, value in rows}
        self.assertEqual(counts["Generated now"], "0")
        self.assertEqual(counts["Reused summaries"], "1")
        self.assertEqual(counts["Cloud completion"], "1")


class ObservationIsolationTests(unittest.TestCase):
    def test_observer_failure_is_nonfatal_and_context_is_restored(self):
        from searchify.services.processing_progress import notify, observe

        first, second = [], []
        with observe(first.append):
            with observe(Mock(side_effect=RuntimeError("synthetic UI failure"))):
                notify("embedding")
            notify("verification")
        with observe(second.append):
            notify("summarization")
        notify("persistence")
        self.assertEqual([row["stage"] for row in first], ["verification"])
        self.assertEqual([row["stage"] for row in second], ["summarization"])

    def test_concurrent_observers_never_share_events(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from searchify.services.processing_progress import notify, observe

        barrier = Barrier(2)

        def worker(label):
            events = []
            with observe(events.append):
                barrier.wait(timeout=2)
                notify(label)
            return events

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(worker, "summarization")
            second = pool.submit(worker, "embedding")
            self.assertEqual(
                first.result(), [{"stage": "summarization", "event": "started"}]
            )
            self.assertEqual(
                second.result(), [{"stage": "embedding", "event": "started"}]
            )
