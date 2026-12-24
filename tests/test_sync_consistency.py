"""Read-only reconciliation and interrupted-write regressions; synthetic data only."""

import copy
import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, patch

from searchify.ai.command_planner import CommandPlanner
from searchify.cli import presentation
from searchify.cli.actions import PlanError, action_from_data
from searchify.cli.status_report import render_live
from searchify.core.file_registry import FileRegistry
from searchify.repositories.cloud_status import CloudReadError
from searchify.services.cloud_status import verify_cloud
from searchify.services.sync_status import snapshot


class RootNormalizationTests(unittest.TestCase):
    from test_live_cloud_status import CloudRepositoryTests as _Fixture

    setUp = _Fixture.setUp
    read = _Fixture.read

    def test_home_alias_is_expanded_before_absolute_path_validation(self):
        self.tables["directories"][0]["path"] = "~/Project"

        def expand(value):
            return "/synthetic/" + value[2:] if value.startswith("~/") else value

        with (
            patch(
                "searchify.services.sync_status.os.path.expanduser", side_effect=expand
            ),
            patch(
                "searchify.repositories.cloud_status.read_metadata",
                side_effect=self.read,
            ),
        ):
            result = self.repo.read("/synthetic/Project")
        self.assertEqual(result["scope"]["matched_roots"], 1)
        self.assertEqual(len(result["files"]), 1)
        self.assertEqual(result["files"][0]["path"], "/synthetic/Project/notes.md")
        self.assertTrue(any("directory_id" in query for query in self.requests))

    def test_unsupported_relative_or_other_user_root_is_not_guessed(self):
        for root in ("Project", "~someone/Project"):
            with self.subTest(root=root):
                self.tables["directories"][0]["path"] = root
                with patch(
                    "searchify.repositories.cloud_status.read_metadata",
                    side_effect=self.read,
                ):
                    result = self.repo.read("/synthetic/Project")
                self.assertEqual(result["scope"]["matched_roots"], 0)
                self.assertEqual(result["files"], [])

    def test_owner_filter_cannot_be_overridden(self):
        with self.assertRaises(CloudReadError):
            self.repo._pages("files", "id", {"owner_id": "eq.other-owner"})

    def test_recorded_id_lookup_diagnoses_path_mismatch_without_verifying_it(self):
        self.tables["directories"][0]["path"] = "/synthetic/OtherProject"
        self.repo.recorded_ids = (self.file,)
        with patch(
            "searchify.repositories.cloud_status.read_metadata", side_effect=self.read
        ):
            result = self.repo.read("/synthetic/Project")
        self.assertEqual(result["files"], [])
        self.assertEqual(result["recorded_id_matches"][0]["id"], self.file)
        self.assertIn("id", self.requests[-1])
        self.assertEqual(self.requests[-1]["owner_id"], ["eq." + self.owner])


class FileReconciliationTests(unittest.TestCase):
    from test_live_cloud_status import CloudEvidenceTests as _Fixture

    setUp = _Fixture.setUp
    verify = _Fixture.verify

    def completed(self):
        registry = FileRegistry(self.db)
        metadata = registry.metadata()[self.path]
        registry.save_state(
            {
                "path": self.path,
                "root_id": metadata["root_id"],
                "content_hash": "synthetic-hash",
            },
            "completed",
            remote_id="file-1",
        )

    def test_local_completed_and_live_verified_are_independent(self):
        self.completed()
        result = self.verify()
        self.assertEqual(result["reconciliation"]["local_completed"], 1)
        self.assertEqual(result["reconciliation"]["remote_verified"], 1)
        self.assertEqual(result["files"][0]["verification"], "Cloud verified")
        self.assertIsNone(result["files"][0]["remote_write_acknowledged"])

    def test_stale_local_completion_never_proves_remote_persistence(self):
        self.completed()
        result = self.verify(
            {"files": [], "files_after": [], "summaries": [], "embeddings": []}
        )
        self.assertEqual(result["reconciliation"]["local_completed"], 1)
        self.assertEqual(result["verified_files"], 0)
        self.assertIn("Not visible remotely", result["files"][0]["verification"])
        self.assertEqual(result["missing"], 1)

    def test_hash_mismatch_is_named_per_file(self):
        self.completed()
        data = copy.deepcopy(self.data)
        data["files"][0]["content_hash"] = "synthetic-other-hash"
        data["files_after"] = copy.deepcopy(data["files"])
        result = self.verify(data)
        self.assertEqual(result["files"][0]["verification"], "Hash mismatch")
        self.assertEqual(result["reconciliation"]["hash_mismatches"], 1)

    def test_summary_source_hash_mismatch_is_not_hidden_in_generic_metadata_failure(self):
        data = copy.deepcopy(self.data)
        data["summaries"][0]["source_content_hash"] = "synthetic-older-source"
        result = self.verify(data)
        self.assertEqual(result["verified_files"], 0)
        self.assertEqual(result["reconciliation"]["hash_mismatches"], 1)
        self.assertEqual(result["files"][0]["verification"], "Hash mismatch")

    def test_rls_hidden_root_is_unavailable_not_proof_of_deletion(self):
        self.completed()
        result = self.verify(
            {
                "files": [],
                "files_after": [],
                "summaries": [],
                "embeddings": [],
                "scope": {"visible_roots": 0, "matched_roots": 0},
            }
        )
        self.assertIn(
            "no visible matching cloud root", result["files"][0]["verification"]
        )
        self.assertTrue(any("RLS" in issue for issue in result["issues"]))
        self.assertEqual(result["verified_files"], 0)

    def test_known_id_outside_scope_is_diagnostic_not_cloud_verified(self):
        self.completed()
        result = self.verify(
            {
                "files": [],
                "files_after": [],
                "summaries": [],
                "embeddings": [],
                "scope": {"visible_roots": 1, "matched_roots": 0},
                "recorded_id_matches": [self.data["files"][0]],
            }
        )
        self.assertIn("scope mismatch", result["files"][0]["verification"])
        self.assertEqual(result["verified_files"], 0)

    def test_permission_error_keeps_counts_unknown_and_names_available(self):
        from test_live_cloud_status import SETTINGS

        self.completed()
        repository = Mock()
        repository.read.side_effect = CloudReadError("Cloud permission denied.")
        result = verify_cloud(self.db, self.root, repository, SETTINGS)
        self.assertIsNone(result["cloud_records"])
        self.assertIsNone(result["verified_files"])
        self.assertEqual(result["files"][0]["verification"], "Verification unavailable")
        self.assertEqual(result["reconciliation"]["local_completed"], 1)

    def test_filename_report_retains_read_only_evidence_for_details(self):
        self.completed()
        result = self.verify()
        before = self.db.read_bytes()
        with (
            patch("searchify.cli.output.is_interactive", return_value=True),
            redirect_stdout(io.StringIO()) as stream,
        ):
            render_live(result, show_files=True)
        self.assertIn("notes.md", stream.getvalue())
        self.assertIn("Cloud verified", stream.getvalue())
        self.assertEqual(self.db.read_bytes(), before)
        self.assertIn("notes.md", presentation.latest_report().details[0][0])


class InterruptedSyncTests(unittest.TestCase):
    from test_sync_workflow import AgentSyncApprovalTests as _Fixture

    setUp = _Fixture.setUp
    prepare = _Fixture.prepare

    def test_interrupt_is_cancelled_after_one_remote_completion_and_releases_claim(
        self,
    ):
        from searchify.cli.sync import run

        _, service, summarizer = self.prepare()
        (self.source / "second.txt").write_text("SYNTHETIC_SECOND_FILE_ONLY")
        summarizer.summarize.side_effect = [
            "Synthetic derived description.",
            KeyboardInterrupt(),
        ]
        args = SimpleNamespace(
            verbose=False,
            retry_permanent=False,
            retry_failed=False,
            dry_run=False,
            directory=str(self.source),
            batch_size=5,
        )
        with (
            patch("searchify.services.sync_service.SyncService", return_value=service),
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()) as err,
        ):
            code = run(args)
        self.assertEqual(code, 130)
        self.assertIn("SYNC INTERRUPTED", out.getvalue())
        self.assertIn("Recorded completed: 1", " ".join(out.getvalue().split()))
        self.assertIn("Cloud verification: Pending", " ".join(out.getvalue().split()))
        self.assertNotIn("active workers retain", out.getvalue() + err.getvalue())
        self.assertNotIn("SYNC NEEDS ATTENTION", out.getvalue())
        self.assertTrue(service.last_result["report"]["interrupted"])
        self.assertFalse(service.last_result["report"]["run_errors"])
        facts = snapshot(self.db, self.source)
        self.assertEqual(facts["statuses"]["completed"], 1)
        self.assertEqual(facts["statuses"]["pending"], 1)
        self.assertFalse(
            any(
                row.get("summary_status") == "processing"
                for row in service.files.rows.values()
            )
        )
        # Existing recovery is idempotent and does not regenerate the successful file.
        summarizer.summarize.side_effect = None
        summarizer.summarize.return_value = "Synthetic recovered description."
        result = service.sync(directory=str(self.source))
        self.assertEqual(result["failed"], 0)
        self.assertEqual(snapshot(self.db, self.source)["statuses"]["completed"], 2)
        self.assertEqual(summarizer.summarize.call_count, 3)

    def test_failed_vector_write_never_records_local_completion(self):
        _, service, _ = self.prepare()
        service.summaries.save_embedding = Mock(return_value=None)
        result = service.sync(directory=str(self.source))
        self.assertEqual(result["failed"], 1)
        self.assertEqual(snapshot(self.db, self.source)["statuses"]["completed"], 0)
        self.assertEqual(result["report"]["processing"]["summary_saved"], 1)
        self.assertEqual(result["report"]["processing"]["embedding_saved"], 0)

    def test_exit_130_is_not_an_ordinary_failure_after_check(self):
        from searchify.cli.action_review import verify

        action = action_from_data("sync", {"directory": str(self.source)})
        verified, checks = verify(action, None, None, 130)
        self.assertFalse(verified)
        self.assertIn("interrupted", checks[0])
        self.assertNotIn("Some progress may have been saved", " ".join(checks))


class SyncedFilenameIntentTests(unittest.TestCase):
    def test_actual_question_selects_approved_read_only_cloud_reconciliation(self):
        small, large = Mock(), Mock()
        planner = CommandPlanner(large, router_client=small)
        decision = planner.propose(
            "Tell me about the files you synced. Were they saved on cloud? If yes, name those files.",
            {"location": {"working_directory": "/synthetic/Project"}},
        )
        self.assertEqual(decision.action.name, "status")
        self.assertTrue(decision.action.get("live"))
        self.assertTrue(decision.action.get("files"))
        self.assertFalse(decision.action.get("scan"))
        small.post.assert_not_called()
        large.post.assert_not_called()

    def test_synced_filename_question_needs_live_evidence_without_magic_word_live(self):
        planner = CommandPlanner(Mock(), router_client=Mock())
        decision = planner.propose(
            "Which files were synced? Name those files.",
            {"location": {"working_directory": "/synthetic/Project"}},
        )
        self.assertTrue(decision.action.get("live"))
        self.assertTrue(decision.action.get("files"))

    def test_offline_filename_request_does_not_silently_connect(self):
        planner = CommandPlanner(Mock(), router_client=Mock())
        decision = planner.propose(
            "Name the files synced on cloud, but stay offline", {}
        )
        self.assertIsNone(decision.action)
        self.assertIsNotNone(decision.question)

    def test_filename_flag_cannot_silently_use_recorded_history(self):
        with self.assertRaises(PlanError):
            action_from_data(
                "status", {"directory": "/synthetic/Project", "files": True}
            )
