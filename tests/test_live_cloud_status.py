"""Synthetic evidence, routing, cloud-read boundaries and responsive report regressions."""

import copy
import io
import json
import unittest
import uuid
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import parse_qs, urlsplit

import test_cli_agent as agent_tests
from rich.console import Console

from searchify.ai.command_planner import CommandPlanner
from searchify.ai.request_limits import enforce_limits
from searchify.ai.status_request import evidence_mode, resolve_scope, status_proposal
from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.cli.actions import PlanError, Proposal, action_from_data
from searchify.cli.session import _validated
from searchify.cli.status_report import render_live
from searchify.core.file_registry import FileRegistry
from searchify.repositories.cloud_status import (
    CloudReadError,
    CloudStatusRepository,
    read_metadata,
)
from searchify.services.cloud_status import verify_cloud

SETTINGS = SimpleNamespace(
    SUPABASE_URL="https://synthetic.invalid",
    SUPABASE_KEY="SYNTHETIC_ONLY",
    SUMMARY_VERSION=1,
    EMBEDDING_MODEL="synthetic-model",
)


class StatusResolutionTests(unittest.TestCase):
    def setUp(self):
        self.context = {
            "location": {"working_directory": "/synthetic/Desktop/Searchify"},
            "conversation": {
                "discussed_directory": "/synthetic/AndroidStudioProjects/Searchify"
            },
            "folders": [{"path": "/synthetic/AndroidStudioProjects/Searchify"}],
        }

    def test_explicit_live_request_never_becomes_recorded_status(self):
        request = "Can you check the live cloud database for Searchify and tell me how many files are synced on the cloud?"
        small, large = Mock(), Mock()
        plan = CommandPlanner(large, router_client=small).propose(request, self.context)
        plan = _validated(enforce_limits(plan, request), self.context)
        self.assertTrue(plan.action.get("live"))
        self.assertFalse(plan.action.get("offline"))
        self.assertFalse(plan.action.get("recorded"))
        # Same basename is genuinely ambiguous; a stale registered path cannot
        # win because a model copied it. DirectoryContext must resolve the name.
        self.assertEqual(plan.understanding.subject.reference, "named")
        self.assertEqual(plan.action.get("directory"), "Searchify")
        small.post.assert_not_called()
        large.post.assert_not_called()

    def test_cloud_storage_question_requires_live_evidence(self):
        plan = status_proposal(
            "Can you tell me whether my Searchify folder is saved on the cloud, registered, etc.?",
            self.context,
        )
        self.assertFalse(plan.action.get("recorded"))
        self.assertTrue(plan.action.get("live"))

    def test_here_beats_old_selection_and_registration(self):
        plan = status_proposal("check live cloud status for this folder", self.context)
        self.assertEqual(plan.action.get("directory"), "/synthetic/Desktop/Searchify")

    def test_explicit_path_is_normalized_without_following_another_target(self):
        subject, question = resolve_scope(
            'check live cloud for "/synthetic/Desktop/Searchify/../Notes"', self.context
        )
        self.assertIsNone(question)
        self.assertEqual(subject.value, "/synthetic/Desktop/Notes")

    def test_live_followup_uses_selected_folder(self):
        plan = status_proposal("Now check the cloud", self.context)
        self.assertTrue(plan.action.get("live"))
        self.assertEqual(
            plan.action.get("directory"), "/synthetic/AndroidStudioProjects/Searchify"
        )
        recorded = status_proposal("Did everything upload?", self.context)
        self.assertTrue(recorded.action.get("recorded"))
        self.assertEqual(
            recorded.action.get("directory"),
            "/synthetic/AndroidStudioProjects/Searchify",
        )

    def test_unknown_other_folder_asks_instead_of_reusing_previous(self):
        for request in (
            "what about the other folder's cloud status?",
            "What about the other folder?",
        ):
            plan = status_proposal(request, self.context)
            self.assertIsNone(plan.action)
            self.assertIn("Which other folder", plan.question)

    def test_offline_live_contradiction_never_runs(self):
        request = "Check the live database, but stay completely offline"
        self.assertEqual(evidence_mode(request), "conflict")
        self.assertIsNone(status_proposal(request, self.context).action)
        with self.assertRaises(PlanError):
            enforce_limits(
                Proposal(
                    action=action_from_data("status", {"directory": ".", "live": True})
                ),
                request,
            )

    def test_no_cloud_connection_request_stays_recorded(self):
        plan = status_proposal(
            "Tell me what's synced without connecting to the cloud", self.context
        )
        self.assertTrue(plan.action.get("offline"))
        self.assertFalse(plan.action.get("live"))

    def test_injected_offline_plan_cannot_answer_live_request(self):
        plan = Proposal(
            action=action_from_data("status", {"recorded": True, "directory": "."})
        )
        with self.assertRaisesRegex(PlanError, "live cloud verification"):
            enforce_limits(plan, "Now check the live cloud database")

    def test_live_flags_are_validated_before_execution(self):
        for values in ({"offline": True}, {"recorded": True}, {"scan": True}):
            with self.subTest(values=values), self.assertRaises(PlanError):
                action_from_data("status", {"live": True, "directory": ".", **values})

    def test_local_database_check_and_cloud_howto_do_not_contact_cloud(self):
        self.assertEqual(
            evidence_mode("Check the current local SQLite database status"), "recorded"
        )
        self.assertIsNone(evidence_mode("How do I check the live cloud database?"))
        self.assertIsNone(evidence_mode("Can you explain the live status command?"))

    def test_ambiguous_saved_request_clarifies_the_evidence_needed(self):
        for request in (
            "Is my folder saved?",
            "Check my files.",
            "What's happening with Searchify?",
        ):
            with self.subTest(request=request):
                plan = status_proposal(request, self.context)
                self.assertIsNone(plan.action)
                self.assertTrue(plan.question)

    def test_a_scope_reply_preserves_the_live_question(self):
        context = copy.deepcopy(self.context)
        context["conversation"]["pending_clarification"] = {
            "request": "Now check the other folder in the live cloud database",
            "question": "Which folder?",
        }
        plan = status_proposal("/synthetic/Another", context)
        self.assertTrue(plan.action.get("live"))
        self.assertEqual(plan.action.get("directory"), "/synthetic/Another")
        context["conversation"]["pending_clarification"]["request"] = (
            "What about the other folder?"
        )
        context["conversation"]["status_evidence"] = [
            {"source": "live cloud observation"}
        ]
        plan = status_proposal("/synthetic/Another", context)
        self.assertTrue(plan.action.get("live"))

    def test_contradiction_reply_resolves_only_the_missing_permission(self):
        context = copy.deepcopy(self.context)
        context["conversation"]["pending_clarification"] = {
            "request": "Check live cloud for this folder but stay offline",
            "question": "Live or offline?",
        }
        plan = status_proposal("offline", context)
        self.assertTrue(plan.action.get("recorded"))
        self.assertEqual(plan.action.get("directory"), "/synthetic/Desktop/Searchify")

    def test_no_read_content_summary_conflict_does_not_call_models(self):
        small, large = Mock(), Mock()
        plan = CommandPlanner(large, router_client=small).propose(
            "Don't read my files, but summarize their contents", self.context
        )
        self.assertIsNone(plan.action)
        self.assertIn("reading content", plan.question)
        small.post.assert_not_called()
        large.post.assert_not_called()

    def test_unknown_named_folder_is_not_replaced_with_current_folder(self):
        plan = status_proposal("check the live cloud for UnknownProject", self.context)
        self.assertEqual(plan.understanding.subject.reference, "named")
        self.assertEqual(plan.action.get("directory"), "UnknownProject")

    def test_symlink_target_is_rejected_even_before_parent_normalization(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "real").mkdir()
            (root / "alias").symlink_to(root / "real", target_is_directory=True)
            with self.assertRaises(PlanError):
                status_proposal(
                    f'check live cloud for "{root}/alias/../other"', self.context
                )

    def test_same_name_choice_uses_current_folder_only_after_user_selects_it(self):
        from searchify.ai.intent import Subject
        from searchify.cli.location import DirectoryContext
        from searchify.core.directory_discovery import DirectoryIndex

        with TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            current, previous = (
                base / "Desktop" / "Searchify",
                base / "AndroidStudioProjects" / "Searchify",
            )
            current.mkdir(parents=True)
            previous.mkdir(parents=True)
            location = DirectoryContext(
                DirectoryIndex(cwd=current, home=base, roots=[base])
            )
            with (
                patch("builtins.input", return_value="1") as choice,
                redirect_stdout(io.StringIO()),
                patch("os.scandir", side_effect=AssertionError("No subtree scan")),
            ):
                result = location.prepare_target(
                    Subject("directory", "named", "Searchify"),
                    [SimpleNamespace(path=str(previous))],
                    shallow=True,
                )
            choice.assert_called_once()
            self.assertEqual(result["resolved_directory"], str(current))

    def test_unavailable_same_name_registration_is_not_silently_dropped(self):
        from searchify.ai.intent import Subject
        from searchify.cli.location import DirectoryContext
        from searchify.core.directory_discovery import DirectoryIndex

        with TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            current = base / "Searchify"
            current.mkdir()
            missing = base / "old" / "Searchify"
            context = DirectoryContext(
                DirectoryIndex(cwd=current, home=base, roots=[base])
            )
            with (
                patch("builtins.input", return_value="2") as choice,
                redirect_stdout(io.StringIO()),
            ):
                result = context.prepare_target(
                    Subject("directory", "named", "Searchify"),
                    [SimpleNamespace(path=str(missing))],
                    shallow=True,
                    historical=True,
                )
            choice.assert_called_once()
            self.assertEqual(result["resolved_directory"], str(missing))
            self.assertEqual(
                context.resolve_action(
                    action_from_data(
                        "status", {"directory": str(missing), "recorded": True}
                    ),
                    (),
                ).get("directory"),
                str(missing),
            )

    def test_saved_notes_still_go_to_file_search_not_registration_clarification(self):
        self.assertIsNone(
            status_proposal("Where are my notes saved in this folder?", self.context)
        )


class CloudEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "Project"
        self.root.mkdir()
        self.db = self.root.parent / "index.sqlite"
        registry = FileRegistry(self.db)
        root_id = registry.register(self.root)
        self.path = str(
            self.root / "notes.md"
        )  # Intentionally no source file: a stale disk inventory is possible.
        with registry.connection(True) as conn:
            conn.execute(
                "INSERT INTO files(path,root_id,name,sha256) VALUES (?,?,?,?)",
                (self.path, root_id, "notes.md", "synthetic-hash"),
            )
        row = {
            "id": "file-1",
            "path": self.path,
            "content_hash": "synthetic-hash",
            "status": "indexed",
            "summary_status": "completed",
            "directory_enabled": True,
        }
        self.data = {
            "files": [row],
            "files_after": [copy.deepcopy(row)],
            "summaries": [
                {
                    "id": "summary-1",
                    "file_id": "file-1",
                    "source_content_hash": "synthetic-hash",
                    "summary_version": 1,
                }
            ],
            "embeddings": [
                {"summary_id": "summary-1", "model_name": "synthetic-model"}
            ],
        }
        for target in (
            "socket.create_connection",
            "socket.socket.connect",
            "socket.socket.connect_ex",
        ):
            guard = patch(
                target, side_effect=AssertionError("No live network in tests")
            )
            boundary = guard.start()
            self.addCleanup(guard.stop)
            self.addCleanup(boundary.assert_not_called)

    def verify(self, data=None):
        repo = Mock()
        repo.read.return_value = self.data if data is None else data
        return verify_cloud(self.db, self.root, repo, SETTINGS)

    def test_matching_metadata_verifies_one_file_without_reading_sources(self):
        before = self.db.read_bytes()
        with (
            patch.object(
                Path, "read_text", side_effect=AssertionError("No source reads")
            ),
            patch("os.scandir", side_effect=AssertionError("No scans")),
        ):
            result = self.verify()
        self.assertEqual(result["verified_files"], 1)
        self.assertEqual(result["cloud_records"], 1)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse(Path(self.path).exists())

    def test_missing_summary_or_vector_is_not_success(self):
        for table in ("summaries", "embeddings"):
            data = copy.deepcopy(self.data)
            data[table] = []
            with self.subTest(table=table):
                result = self.verify(data)
                self.assertEqual(result["verified_files"], 0)
                self.assertEqual(result["mismatched"], 1)

    def test_stale_hash_or_model_is_not_success(self):
        for table, field in (
            ("summaries", "source_content_hash"),
            ("embeddings", "model_name"),
        ):
            data = copy.deepcopy(self.data)
            data[table][0][field] = "outdated"
            self.assertEqual(self.verify(data)["verified_files"], 0)

    def test_cloud_missing_records_are_distinct_from_failure_to_check(self):
        result = self.verify(
            {"files": [], "files_after": [], "summaries": [], "embeddings": []}
        )
        self.assertEqual(result["missing"], 1)
        self.assertEqual(result["cloud_records"], 0)
        self.assertIsNotNone(result["verified_at"])

    def test_permission_timeout_and_invalid_responses_remain_unknown(self):
        for error in (
            CloudReadError("Cloud permission denied."),
            CloudReadError("Cloud verification timed out."),
            RuntimeError("SYNTHETIC_SECRET_NEVER_DISPLAY"),
        ):
            repo = Mock()
            repo.read.side_effect = error
            result = verify_cloud(self.db, self.root, repo, SETTINGS)
            self.assertIsNone(result["cloud_records"])
            self.assertIsNone(result["verified_files"])
            self.assertIsNone(result["verified_at"])
            self.assertNotIn("SYNTHETIC_SECRET_NEVER_DISPLAY", str(result))

    def test_duplicates_do_not_inflate_verified_counts(self):
        data = copy.deepcopy(self.data)
        data["files"].append({**data["files"][0], "id": "duplicate-file"})
        data["files_after"] = copy.deepcopy(data["files"])
        result = self.verify(data)
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(result["verified_files"], 0)

    def test_concurrent_processing_is_not_a_verified_snapshot(self):
        data = copy.deepcopy(self.data)
        data["files_after"][0]["summary_status"] = "processing"
        result = self.verify(data)
        self.assertEqual(result["state"], "partial observation")
        self.assertEqual(result["verified_files"], 0)

    def test_local_writer_during_cloud_read_invalidates_comparison(self):
        def change_inventory(directory):
            with FileRegistry(self.db).connection(True) as conn:
                conn.execute("UPDATE files SET sha256='synthetic-new-hash'")
            return self.data

        repo = Mock()
        repo.read.side_effect = change_inventory
        result = verify_cloud(self.db, self.root, repo, SETTINGS)
        self.assertEqual(result["verified_files"], 0)
        self.assertEqual(result["state"], "partial observation")

    def test_cloud_only_rows_are_distinct_from_local_indexed_files(self):
        data = copy.deepcopy(self.data)
        row = {**data["files"][0], "id": "other", "path": str(self.root / "old.md")}
        data["files"].append(row)
        data["files_after"].append(row)
        result = self.verify(data)
        self.assertEqual(result["remote_only"], 1)
        self.assertEqual(result["verified_files"], 1)

    def test_empty_inventory_does_not_mean_everything_is_synced(self):
        from searchify.core.file_registry import FileRegistry

        with FileRegistry(self.db).connection(True) as conn:
            conn.execute("DELETE FROM files")
        result = self.verify()
        self.assertEqual(result["verified_files"], 0)
        self.assertIn("empty inventory", " ".join(result["issues"]))

    def test_reports_fit_wide_narrow_and_no_color_terminals(self):
        result = self.verify()
        for width in (40, 80, 120):
            stream = io.StringIO()
            console = Console(
                file=stream, width=width, color_system=None, force_terminal=True
            )
            with (
                patch.object(output, "_console", return_value=console),
                patch.object(output, "is_interactive", return_value=True),
            ):
                render_live(result)
            text = stream.getvalue()
            self.assertTrue(all(len(line) <= width for line in text.splitlines()))
            for label in ("Registration:", "Local index:", "Verified synced files:", "Original files:"):
                self.assertIn(label, text)
            from searchify.cli import presentation

            evidence = dict(presentation.latest_report().sections)
            self.assertIn("Cloud storage", evidence)
            self.assertIn("Local storage", evidence)
            self.assertNotIn("\x1b[", text)

    def test_followup_facts_keep_recorded_and_cloud_counts_separate(self):
        from searchify.ai.guidance import available_facts
        from searchify.cli.capabilities import planner_capabilities
        from searchify.cli.conversation import SessionMemory

        memory = SessionMemory()
        with (
            patch.object(output, "is_interactive", return_value=True),
            patch.object(output, "_console", return_value=None),
            redirect_stdout(io.StringIO()),
        ):
            ui.report(
                "RECORDED SYNC PROGRESS",
                sections=(
                    (
                        "Local Index",
                        (("Indexed files", 200), ("Recorded completed", 200)),
                    ),
                ),
            )
            memory.finished(
                action_from_data(
                    "status", {"directory": str(self.root), "recorded": True}
                ),
                0,
                True,
                (),
                ui.latest_report(),
            )
            render_live(self.verify())
            memory.finished(
                action_from_data("status", {"directory": str(self.root), "live": True}),
                0,
                True,
                (),
                ui.latest_report(),
            )
        context = {"conversation": memory.context()}
        facts = available_facts(planner_capabilities(), context)
        self.assertIn("recorded local history", facts["status.observation_0"][0])
        self.assertIn("recorded completed: 200", facts["status.observation_0"][0])
        self.assertIn("cloud records: 1", facts["status.observation_1"][0])
        self.assertIn("prior observation", facts["status.observation_1"][0])


class CloudRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.owner, self.directory, self.file, self.summary = [
            str(uuid.UUID(int=n)) for n in (1, 2, 3, 4)
        ]
        self.repo = CloudStatusRepository(SETTINGS)
        guard = patch.object(
            self.repo,
            "_authenticate",
            return_value=(
                SETTINGS.SUPABASE_URL,
                self.owner,
                {"apikey": "SYNTHETIC_ONLY"},
            ),
        )
        guard.start()
        self.addCleanup(guard.stop)
        self.tables = {
            "directories": [
                {"id": self.directory, "path": "/synthetic/Project", "enabled": True}
            ],
            "files": [
                {
                    "id": self.file,
                    "directory_id": self.directory,
                    "relative_path": "notes.md",
                    "content_hash": "synthetic-hash",
                }
            ],
            "file_summaries": [
                {
                    "id": self.summary,
                    "file_id": self.file,
                    "source_content_hash": "synthetic-hash",
                }
            ],
            "file_summary_embeddings": [
                {"summary_id": self.summary, "model_name": "synthetic-model"}
            ],
        }
        self.requests = []

    def read(self, url, headers, timeout):
        self.assertLessEqual(timeout, 3)
        self.assertEqual(headers, {"apikey": "SYNTHETIC_ONLY"})
        parsed = urlsplit(url)
        query = parse_qs(parsed.query)
        self.requests.append(query)
        self.assertEqual(query["owner_id"], ["eq." + self.owner])
        columns = query["select"][0].split(",")
        self.assertFalse(
            {"summary", "summary_data", "embedding", "content", "*"}.intersection(
                columns
            )
        )
        rows = self.tables[parsed.path.rsplit("/", 1)[1]]
        return {"status": "available", "data": rows, "total": len(rows)}

    def test_reads_are_owner_scoped_minimal_and_never_use_mutating_sdk(self):
        with (
            patch(
                "searchify.repositories.cloud_status.read_metadata",
                side_effect=self.read,
            ),
            patch(
                "searchify.supabase_client.get_client",
                side_effect=AssertionError("No login or SDK"),
            ),
        ):
            result = self.repo.read("/synthetic/Project")
        self.assertEqual(len(result["files"]), 1)
        self.assertEqual(len(self.requests), 5)

    def test_inherited_scope_uses_registered_cloud_parent_without_broadening_files(
        self,
    ):
        with patch(
            "searchify.repositories.cloud_status.read_metadata", side_effect=self.read
        ):
            result = self.repo.read("/synthetic/Project/Subfolder")
        self.assertEqual(result["files"], [])

    def test_malformed_remote_relative_path_fails_closed(self):
        self.tables["files"][0]["relative_path"] = "../outside.md"
        with (
            patch(
                "searchify.repositories.cloud_status.read_metadata",
                side_effect=self.read,
            ),
            self.assertRaises(CloudReadError),
        ):
            self.repo.read("/synthetic/Project")

    def test_permission_denied_and_timeout_are_sanitized(self):
        for code in (401, 403, None):
            with (
                patch(
                    "searchify.repositories.cloud_status.read_metadata",
                    return_value={"status": "unavailable", "http_status": code},
                ),
                self.assertRaises(CloudReadError),
            ):
                self.repo.read("/synthetic/Project")

    def test_truncated_page_is_not_complete_count(self):
        with (
            patch(
                "searchify.repositories.cloud_status.read_metadata",
                return_value={"status": "available", "data": [], "total": 50},
            ),
            self.assertRaises(CloudReadError),
        ):
            self.repo.read("/synthetic/Project")

    def test_changing_exact_totals_do_not_become_verified_counts(self):
        responses = [
            {"status": "available", "data": [{} for _ in range(200)], "total": 201},
            {"status": "available", "data": [{}, {}], "total": 202},
        ]
        with (
            patch(
                "searchify.repositories.cloud_status.read_metadata",
                side_effect=responses,
            ),
            self.assertRaises(CloudReadError),
        ):
            self.repo.read("/synthetic/Project")

    def test_missing_configuration_does_not_touch_keyring_or_network(self):
        repo = CloudStatusRepository(SimpleNamespace(SUPABASE_URL="", SUPABASE_KEY=""))
        with (
            patch("keyring.get_password", side_effect=AssertionError("No keyring")),
            patch(
                "searchify.repositories.cloud_status.read_metadata",
                side_effect=AssertionError("No network"),
            ),
            self.assertRaises(CloudReadError),
        ):
            repo.read("/synthetic/Project")

    def test_expired_or_missing_cached_session_never_refreshes(self):
        owner = str(uuid.UUID(int=1))
        import base64

        claims = (
            base64.urlsafe_b64encode(json.dumps({"sub": owner, "exp": 1}).encode())
            .decode()
            .rstrip("=")
        )
        token = "synthetic." + claims + ".synthetic"
        stored = json.dumps(
            {
                "target": SETTINGS.SUPABASE_URL,
                "access_token": token,
                "refresh_token": "SYNTHETIC_REFRESH",
            }
        )
        for saved in (None, stored):
            with (
                patch("keyring.get_password", return_value=saved),
                patch(
                    "searchify.repositories.cloud_status.read_metadata",
                    side_effect=AssertionError("No network"),
                ),
                self.assertRaises(CloudReadError),
            ):
                CloudStatusRepository(SETTINGS).read("/synthetic/Project")

    def test_transport_uses_get_exact_counts_and_no_unbounded_body(self):
        response = Mock()
        response.headers = {"Content-Range": "0-0/1"}
        response.read.return_value = b'[{"id":"synthetic"}]'
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        with patch(
            "searchify.repositories.cloud_status.build_opener", return_value=opener
        ):
            result = read_metadata("https://synthetic.invalid/rest/v1/files", {}, 1)
        self.assertEqual(opener.open.call_args.args[0].get_method(), "GET")
        self.assertEqual(result["total"], 1)
        response.read.assert_called_once_with(1024 * 1024 + 1)

    def test_transport_timeout_does_not_expose_exception_details(self):
        opener = Mock()
        opener.open.side_effect = TimeoutError("SYNTHETIC_PRIVATE_PROVIDER_DETAILS")
        with patch(
            "searchify.repositories.cloud_status.build_opener", return_value=opener
        ):
            result = read_metadata("https://synthetic.invalid/rest/v1/files", {}, 1)
        self.assertEqual(result["status"], "unavailable")
        self.assertNotIn("SYNTHETIC_PRIVATE_PROVIDER_DETAILS", str(result))


class LiveStatusSessionTests(unittest.TestCase):
    setUp = agent_tests.SessionTests.setUp
    run_session = agent_tests.SessionTests.run_session

    def test_approved_live_status_uses_the_real_pipeline_and_cancellation_does_not_connect(
        self,
    ):
        from searchify.config.settings import settings
        from searchify.services.sync_status import snapshot

        FileRegistry(self.db).register(self.source)
        self.run_session(["searchify index", "/exit"], ["yes"], Mock())
        local = snapshot(self.db, self.source, include_files=True)
        file = local["records"][0]
        row = {
            "id": "file",
            "path": file["path"],
            "content_hash": file["hash"],
            "status": "indexed",
            "summary_status": "completed",
            "directory_enabled": True,
        }
        data = {
            "files": [row],
            "files_after": [row],
            "summaries": [
                {
                    "id": "summary",
                    "file_id": "file",
                    "source_content_hash": file["hash"],
                    "summary_version": settings.SUMMARY_VERSION,
                }
            ],
            "embeddings": [
                {"summary_id": "summary", "model_name": settings.EMBEDDING_MODEL}
            ],
        }
        before = self.db.read_bytes()
        for approval in ("no", "yes"):
            with (
                patch(
                    "searchify.repositories.cloud_status.CloudStatusRepository.read",
                    return_value=data,
                ) as read,
                patch(
                    "searchify.cli.sync_rules.review_rules",
                    side_effect=AssertionError("No rule editing"),
                ),
                patch(
                    "searchify.supabase_client.get_client",
                    side_effect=AssertionError("No mutating client"),
                ),
            ):
                _, text = self.run_session(
                    ["Now check the live cloud database for this folder", "/exit"],
                    [approval],
                    CommandPlanner(Mock(), router_client=Mock()),
                )
            if approval == "no":
                read.assert_not_called()
                self.assertIn("Cancelled", text)
            else:
                read.assert_called_once_with(str(self.source))
                self.assertIn("Visible cloud records: 1", " ".join(text.split()))
                self.assertIn("Verified synced files: 1", " ".join(text.split()))
                self.assertIn(
                    "Required: read-only Supabase GETs", " ".join(text.split())
                )
            self.assertEqual(self.db.read_bytes(), before)
