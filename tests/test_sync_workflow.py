"""Synthetic scoped-sync, editable-rule approval and observed progress contracts."""

import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import test_integration as integration
from intent_support import meaning, response

from searchify.ai.command_planner import CommandPlanner
from searchify.ai.providers import RoleClient
from searchify.cli.actions import PlanError
from searchify.cli.sync import ProgressDisplay
from searchify.cli.sync_rules import review_rules
from searchify.config.ai_policy import AIConfig
from searchify.config.settings import settings
from searchify.core.file_registry import FileRegistry
from searchify.core.scanner import DirectoryRules, matches


class RouterModelTests(unittest.TestCase):
    def test_default_router_is_requested_tiny_model(self):
        self.assertEqual(settings.ROUTER_MODEL, "qwen2.5:0.5b")
        self.assertEqual(RoleClient("routing").model_name, "qwen2.5:0.5b")

    def test_routing_and_command_selection_have_separate_transports(self):
        router, planner = (
            Mock(model_name="qwen2.5:0.5b"),
            Mock(model_name="synthetic-planner"),
        )
        router.post.side_effect = [
            response({"route": "single"}),
            response({"command_id": "search"}),
            response(
                {
                    "intent": "command",
                    "action": "search",
                    "arguments": {"query": "notes"},
                }
            ),
        ]
        planner.post.return_value = response(
            {"intent": "command", "action": "search", "arguments": {"query": "notes"}}
        )
        proposal = CommandPlanner(planner, router_client=router).propose(
            "Find notes", {}
        )
        self.assertEqual(proposal.action.name, "search")
        self.assertEqual(router.post.call_args.args[1]["model"], "qwen2.5:0.5b")
        planner.post.assert_not_called()
        self.assertEqual(router.post.call_count, 3)

    def test_malformed_router_output_never_invokes_planner(self):
        router, planner = Mock(), Mock()
        router.post.return_value = {"done": True, "response": "invalid json"}
        with self.assertRaises(PlanError):
            CommandPlanner(planner, router_client=router).propose("Find notes", {})
        planner.post.assert_not_called()

    def test_cloud_opt_in_never_changes_router_or_adds_fallback(self):
        client = RoleClient(
            "routing", AIConfig(cloud_enabled=True, summary_provider="openai")
        )
        with (
            patch.object(
                client.local, "post", side_effect=RuntimeError("synthetic failure")
            ),
            patch("searchify.ai.openai_client.OpenAIClient") as cloud,
            self.assertRaises(RuntimeError),
        ):
            client.post("/api/generate", {})
        cloud.assert_not_called()

    def test_rule_review_is_one_scoped_workflow(self):
        router, planner = Mock(), Mock()
        router.post.side_effect = [
            response({"route": "single"}),
            response({"command_id": "sync"}),
            response(
                {
                    "intent": "command",
                    "action": "sync",
                    "arguments": {"directory": "Searchify"},
                }
            ),
        ]
        planner.post.return_value = response(
            {
                "intent": "command",
                "action": "sync",
                "arguments": {"directory": "Searchify"},
            }
        )
        proposal = CommandPlanner(planner, router_client=router).propose(
            "Review exclusions then sync Searchify", {}
        )
        self.assertEqual(proposal.action.name, "sync")
        self.assertEqual(proposal.action.get("directory"), "Searchify")
        planner.post.assert_not_called()


class ScopedSyncTests(unittest.TestCase):
    setUp = integration.IntegrationTests.setUp

    def test_only_selected_root_is_processed_and_nested_roots_keep_ownership(self):
        other = self.base / "other"
        other.mkdir()
        (other / "other.kt").write_text("fun other() = 1")
        child = self.root / "nested"
        child.mkdir()
        (child / "child.kt").write_text("fun child() = 1")
        self.registry.register(other)
        self.registry.register(child)
        self.service.sync()
        before = self.registry.states()
        self.summarizer.summarize.reset_mock()
        self.source.write_text("fun changed() = 22")
        (other / "other.kt").write_text("fun other_changed() = 2")
        (child / "child.kt").write_text("fun child_changed() = 2")
        result = self.service.sync(directory=str(self.root))
        self.assertEqual(result["completed"], 1)
        self.assertEqual(self.summarizer.summarize.call_count, 1)
        after = self.registry.states()
        for path in (other / "other.kt", child / "child.kt"):
            self.assertEqual(before[str(path)], after[str(path)])
        self.assertEqual(self.service.sync()["completed"], 2)

    def test_scoped_dry_run_has_no_remote_or_persisted_effects(self):
        before = self.registry.states()
        with patch.object(
            self.files, "list_directories", side_effect=AssertionError("Remote request")
        ):
            result = self.service.sync(directory=str(self.root), dry_run=True)
        self.assertTrue(result["report"]["dry_run"])
        self.assertEqual(before, self.registry.states())
        self.summarizer.summarize.assert_not_called()
        self.assertFalse((self.base / "reports").exists())

    def test_unknown_scope_never_starts_remote_work(self):
        with (
            patch.object(self.files, "list_directories") as remote,
            self.assertRaises(ValueError),
        ):
            self.service.sync(directory=str(self.base / "unknown"))
        remote.assert_not_called()

    def test_sync_reports_each_candidate_and_preserves_outcomes(self):
        self.service.sync()
        self.source.write_text("fun second() = 3")
        events = []
        self.service.sync(
            progress_callback=lambda value, event: events.append((value, event))
        )
        self.assertIn((1, "queued"), events)
        self.assertTrue(any(event == "processing" for _, event in events))
        self.assertTrue(any(event == "completed" for _, event in events))

    def test_standalone_summary_emits_safe_progress_and_ignores_ui_failure(self):
        self.service.sync()
        remote = next(iter(self.files.rows.values()))
        remote["summary_status"] = "pending"
        events = []

        def progress(value, event):
            events.append((value, event))
            if event == "processing":
                raise RuntimeError("SYNTHETIC_UI_FAILURE")

        with patch.object(
            self.files,
            "get_pending_summaries",
            return_value=[dict(remote)],
            create=True,
        ):
            result = self.service.summary_service.process_pending(
                progress_callback=progress
            )
        self.assertEqual(result["completed"], 1)
        self.assertIn((1, "queued"), events)
        self.assertTrue(any(event == "processing" for _, event in events))
        self.assertTrue(any(event == "completed" for _, event in events))

    def test_sync_review_cannot_be_a_global_action(self):
        from searchify.ai.intent import understanding_from_data
        from searchify.cli.actions import Proposal, action_from_data
        from searchify.cli.session import _validated

        typed = understanding_from_data(
            meaning("sync", "directory", "current", information="sync_rule_review")
        )
        with self.assertRaises(PlanError):
            _validated(
                Proposal(action=action_from_data("sync", {}), understanding=typed)
            )

    def test_approved_cache_exclusions_prevent_content_processing(self):
        cache = self.root / "cache"
        cache.mkdir()
        (cache / "ignored.kt").write_text("SYNTHETIC_CACHE_BODY")
        with (
            patch(
                "searchify.cli.sync_rules.local_paths",
                return_value=(self.registry.path, self.base / "reports"),
            ),
            patch("builtins.input", return_value="y"),
            redirect_stdout(StringIO()),
        ):
            review_rules(str(self.root))
        self.assertEqual(self.service.sync(directory=str(self.root))["completed"], 1)
        self.assertFalse(
            any(
                row.get("relative_path") == "cache/ignored.kt"
                for row in self.files.rows.values()
            )
        )
        self.assertNotIn(
            "SYNTHETIC_CACHE_BODY", str(self.summarizer.summarize.call_args_list)
        )


class RuleReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.folder = self.root / "project"
        self.folder.mkdir()
        self.db = self.root / "index.sqlite"
        self.registry = FileRegistry(self.db)
        rules = DirectoryRules(ai="local-only", exclude=["**/custom/**"])
        self.id = self.registry.register(self.folder, rules)
        patcher = patch(
            "searchify.cli.sync_rules.local_paths",
            return_value=(self.db, self.root / "reports"),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_declining_does_not_write_or_process(self):
        before = self.db.read_bytes()
        with patch("builtins.input", return_value="n"), redirect_stdout(StringIO()):
            self.assertFalse(review_rules(str(self.folder)))
        self.assertEqual(before, self.db.read_bytes())

    def test_edit_and_approve_preserves_existing_rules_and_privacy(self):
        with (
            patch("builtins.input", side_effect=["e", "**/extra/**", "y"]),
            redirect_stdout(StringIO()),
        ):
            self.assertTrue(review_rules(str(self.folder)))
        rules = self.registry.rules(self.id)
        self.assertEqual(rules.ai, "local-only")
        self.assertIn("**/custom/**", rules.exclude)
        self.assertIn("**/extra/**", rules.exclude)
        for filename in (
            ".env",
            ".env.local",
            "nested/.env",
            "nested/__pycache__/file.py",
            "cache/item.txt",
        ):
            self.assertTrue(matches(filename, rules.exclude))

    def test_concurrent_rule_change_is_not_overwritten(self):
        def approve(prompt):
            changed = self.registry.rules(self.id)
            changed.exclude.append("**/concurrent/**")
            self.registry.save_rules(self.id, changed)
            return "y"

        with (
            patch("builtins.input", side_effect=approve),
            redirect_stdout(StringIO()),
            self.assertRaises(PlanError),
        ):
            review_rules(str(self.folder))
        self.assertIn("**/concurrent/**", self.registry.rules(self.id).exclude)


class ObservedProgressTests(unittest.TestCase):
    def test_filename_remaining_and_estimate_are_based_on_real_completions(self):
        with (
            patch("searchify.cli.output.is_interactive", return_value=True),
            patch("searchify.cli.sync.time.monotonic", side_effect=[0, 10, 10, 30]),
            redirect_stdout(StringIO()) as stream,
        ):
            display = ProgressDisplay(detailed=True)
            display(4, "queued")
            display("first.txt", "processing")
            display("first.txt", "completed")
            display("second.txt", "processing")
            display("second.txt", "completed")
        text = " ".join(stream.getvalue().split())
        self.assertEqual(text, "")
        self.assertEqual(display.queue_done, 2)
        self.assertEqual(display.queue_total, 4)
        self.assertEqual(list(display.durations), [10, 20])
        self.assertEqual(display._eta(), "Calculating…")

    def test_failed_files_do_not_create_a_fabricated_estimate(self):
        with (
            patch("searchify.cli.output.is_interactive", return_value=True),
            redirect_stdout(StringIO()),
        ):
            display = ProgressDisplay(detailed=True)
            display(2, "queued")
            display("one", "processing")
            display("one", "failed")
        self.assertEqual(display._eta(), "Calculating…")


class AgentSyncApprovalTests(unittest.TestCase):
    from test_cli_agent import SessionTests as _SessionTests

    setUp = _SessionTests.setUp
    run_session = _SessionTests.run_session

    def prepare(self):
        import shlex
        from dataclasses import replace

        from fakes import Files, Summaries

        from searchify.cli import session
        from searchify.services.sync_service import SyncService

        FileRegistry(self.db).register(self.source, DirectoryRules(ai="local-only"))
        summarizer = Mock(model_name=settings.SUMMARY_MODEL)
        summarizer.summarize.return_value = "Synthetic derived description."
        embeddings = Mock(model_name=settings.EMBEDDING_MODEL)
        embeddings.embed.return_value = [0.1] * 768
        service = SyncService(
            db_path=self.db,
            files=Files(),
            summaries=Summaries(),
            summarizer=summarizer,
            embeddings=embeddings,
            reports_dir=self.base / "reports",
        )
        original_capture = session.capture
        patcher = patch(
            "searchify.cli.session.capture",
            side_effect=lambda: replace(original_capture(), sync_configured=True),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return (
            "searchify sync --directory " + shlex.quote(str(self.source)),
            service,
            summarizer,
        )

    def test_rule_save_and_processing_require_separate_approvals(self):
        request, service, summarizer = self.prepare()
        with patch("searchify.services.sync_service.SyncService", return_value=service):
            code, text = self.run_session([request, "/exit"], ["y", "y"], Mock())
        self.assertEqual(code, 0)
        summarizer.summarize.assert_called_once()
        self.assertIn("PROPOSED FOLDER RULES", text)
        self.assertIn("Updated folder rules saved", text)
        self.assertNotIn("Processing synthetic.txt", text)
        self.assertIn("Generated now", text)
        self.assertEqual(
            service.last_result["report"]["processing"]["summary_generated"], 1
        )
        self.assertNotIn("SOURCE_CANARY_SYNTHETIC_PRIVATE_CONTENT", text)

    def test_declining_rule_save_never_starts_processing(self):
        request, service, summarizer = self.prepare()
        registry = FileRegistry(self.db)
        root_id = registry.directories()[0]["id"]
        before = registry.rules(root_id).to_dict()
        with patch(
            "searchify.services.sync_service.SyncService", return_value=service
        ) as constructor:
            _, text = self.run_session([request, "/exit"], ["n"], Mock())
        constructor.assert_not_called()
        summarizer.summarize.assert_not_called()
        self.assertEqual(before, registry.rules(root_id).to_dict())
        self.assertIn("sync did not start", text)

    def test_saving_edited_rules_does_not_authorize_sync(self):
        request, service, summarizer = self.prepare()
        with patch(
            "searchify.services.sync_service.SyncService", return_value=service
        ) as constructor:
            _, text = self.run_session(
                [request, "/exit"], ["e", "**/extra/**", "y", "n"], Mock()
            )
        constructor.assert_not_called()
        summarizer.summarize.assert_not_called()
        registry = FileRegistry(self.db)
        self.assertIn(
            "**/extra/**", registry.rules(registry.directories()[0]["id"]).exclude
        )
        self.assertIn("Cancelled", text)
