"""Consented authentication, secret-free prompts and one read-only retry."""

import copy
import io
import json
import unittest
import warnings
from contextlib import redirect_stdout
from getpass import GetPassWarning
from types import SimpleNamespace
from unittest.mock import Mock, patch

import test_cli_agent as agent_tests
import test_live_cloud_status as cloud_tests
import test_supabase_sessions as auth_tests

from searchify.ai.command_planner import CommandPlanner
from searchify.cli import cloud_connection, output
from searchify.cli.action_review import verify
from searchify.cli.actions import action_from_data
from searchify.core.file_registry import FileRegistry
from searchify.repositories.cloud_status import (
    CloudAuthenticationRequired,
)


class ConsentedAuthenticatorTests(unittest.TestCase):
    setUp = auth_tests.SessionTests.setUp
    session = auth_tests.SessionTests.session
    seed = auth_tests.SessionTests.seed
    slot = auth_tests.SessionTests.slot

    def prepare(self, *, stored=True):
        if stored:
            self.seed(auth_tests.A)
        sdk = Mock()
        reply = SimpleNamespace(
            session=self.session("recovered"), user=SimpleNamespace(id="synthetic-user")
        )
        sdk.auth.refresh_session.return_value = reply
        sdk.auth.sign_in_with_password.return_value = reply
        self.client.create_supabase_client = Mock(return_value=sdk)
        return (
            sdk,
            Mock(return_value="synthetic@example.invalid"),
            Mock(return_value="SYNTHETIC_PASSWORD"),
        )

    def test_refresh_recovers_without_asking_for_credentials(self):
        sdk, email, password = self.prepare()
        self.client._clients[auth_tests.A] = (Mock(), "old-owner", b"synthetic")
        self.client._clients[auth_tests.B] = (Mock(), "other-owner", b"synthetic")
        self.client.reauthenticate(read_input=email, read_secret=password)
        sdk.auth.refresh_session.assert_called_once_with("refresh-" + auth_tests.A)
        sdk.auth.sign_in_with_password.assert_not_called()
        email.assert_not_called()
        password.assert_not_called()
        self.assertEqual(
            json.loads(self.storage[self.slot(auth_tests.A)])["refresh_token"],
            "refresh-recovered",
        )
        self.assertNotIn(auth_tests.A, self.client._clients)
        self.assertIn(auth_tests.B, self.client._clients)

    def test_expired_refresh_token_falls_back_to_one_secure_login(self):
        sdk, email, password = self.prepare()
        error = RuntimeError("SYNTHETIC_PRIVATE_PROVIDER_BODY")
        error.status = 400
        sdk.auth.refresh_session.side_effect = error
        self.client.reauthenticate(read_input=email, read_secret=password)
        sdk.auth.refresh_session.assert_called_once()
        sdk.auth.sign_in_with_password.assert_called_once_with(
            {"email": "synthetic@example.invalid", "password": "SYNTHETIC_PASSWORD"}
        )
        password.assert_called_once()
        self.assertNotIn("SYNTHETIC_PASSWORD", self.output.getvalue())
        self.assertNotIn("SYNTHETIC_PRIVATE_PROVIDER_BODY", self.output.getvalue())

    def test_missing_session_goes_to_login_without_refresh(self):
        sdk, email, password = self.prepare(stored=False)
        self.client.reauthenticate(read_input=email, read_secret=password)
        sdk.auth.refresh_session.assert_not_called()
        sdk.auth.sign_in_with_password.assert_called_once()
        self.assertIn(self.slot(auth_tests.A), self.storage)
        self.assertNotIn("SYNTHETIC_PASSWORD", str(self.storage))
        self.assertNotIn("synthetic@example.invalid", str(self.storage))

    def test_keychain_failure_after_refresh_does_not_request_password(self):
        _sdk, email, password = self.prepare()
        self.keyring.set_password.side_effect = RuntimeError("SYNTHETIC_PRIVATE_TOKEN")
        with self.assertRaises(self.client.AuthenticationError) as error:
            self.client.reauthenticate(read_input=email, read_secret=password)
        self.assertEqual(error.exception.reason, "storage")
        password.assert_not_called()
        self.assertNotIn("SYNTHETIC_PRIVATE_TOKEN", str(error.exception))

    def test_empty_email_cancels_before_password_input(self):
        sdk, email, password = self.prepare(stored=False)
        email.return_value = ""
        with self.assertRaises(self.client.AuthenticationError):
            self.client.reauthenticate(read_input=email, read_secret=password)
        password.assert_not_called()
        sdk.auth.sign_in_with_password.assert_not_called()

    def test_network_refresh_failure_does_not_request_credentials_or_erase_cache(self):
        sdk, email, password = self.prepare()
        original = self.storage[self.slot(auth_tests.A)]
        sdk.auth.refresh_session.side_effect = TimeoutError("SYNTHETIC_PRIVATE_DETAILS")
        with self.assertRaises(self.client.AuthenticationError) as error:
            self.client.reauthenticate(read_input=email, read_secret=password)
        email.assert_not_called()
        password.assert_not_called()
        sdk.auth.sign_in_with_password.assert_not_called()
        self.assertEqual(self.storage[self.slot(auth_tests.A)], original)
        self.assertNotIn("SYNTHETIC_PRIVATE_DETAILS", str(error.exception))

    def test_invalid_password_is_not_retried_or_saved_or_echoed(self):
        sdk, email, password = self.prepare(stored=False)
        error = RuntimeError("SYNTHETIC_PASSWORD synthetic@example.invalid")
        error.status = 401
        sdk.auth.sign_in_with_password.side_effect = error
        with self.assertRaises(self.client.AuthenticationError) as error:
            self.client.reauthenticate(read_input=email, read_secret=password)
        self.assertEqual(error.exception.reason, "credentials")
        sdk.auth.sign_in_with_password.assert_called_once()
        self.assertNotIn(self.slot(auth_tests.A), self.storage)
        self.assertNotIn(
            "SYNTHETIC_PASSWORD", str(error.exception) + self.output.getvalue()
        )

    def test_credential_cancellation_stops_without_login(self):
        sdk, email, password = self.prepare(stored=False)
        password.side_effect = EOFError
        with self.assertRaises(EOFError):
            self.client.reauthenticate(read_input=email, read_secret=password)
        sdk.auth.sign_in_with_password.assert_not_called()
        self.assertFalse(self.storage)

    def test_mismatched_target_token_never_reaches_refresh(self):
        sdk, email, password = self.prepare(stored=False)
        self.storage[self.slot(auth_tests.A)] = json.dumps(
            {
                "target": auth_tests.B,
                "access_token": "SYNTHETIC_ACCESS",
                "refresh_token": "SYNTHETIC_REFRESH",
            }
        )
        self.client.reauthenticate(read_input=email, read_secret=password)
        sdk.auth.refresh_session.assert_not_called()
        sdk.auth.sign_in_with_password.assert_called_once()

    def test_configuration_change_during_login_does_not_redirect_session(self):
        sdk, email, password = self.prepare(stored=False)
        response = sdk.auth.sign_in_with_password.return_value

        def login(_):
            self.client.settings.SUPABASE_URL = auth_tests.B
            return response

        sdk.auth.sign_in_with_password.side_effect = login
        self.client.reauthenticate(read_input=email, read_secret=password)
        self.assertIn(self.slot(auth_tests.A), self.storage)
        self.assertNotIn(self.slot(auth_tests.B), self.storage)

    def test_recovery_client_disables_background_refresh_and_alternate_storage(self):
        with patch.object(self.client, "create_client", return_value=Mock()) as create:
            self.client.create_supabase_client(
                auth_tests.A, "SYNTHETIC_KEY", session_recovery=True
            )
        options = create.call_args.kwargs["options"]
        self.assertFalse(options.auto_refresh_token)
        self.assertFalse(options.persist_session)


class RecoveryWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.settings = copy.copy(cloud_tests.SETTINGS)
        self.failed = {
            "authentication_required": "expired",
            "issues": ["Your cloud session has expired."],
            "cloud_records": None,
            "verified_files": None,
            "state": "not verified",
        }
        self.success = {
            "authentication_required": None,
            "issues": [],
            "cloud_records": 7,
            "verified_files": 6,
            "state": "live observation",
        }
        self.stdout = io.StringIO()
        guard = redirect_stdout(self.stdout)
        guard.__enter__()
        self.addCleanup(guard.__exit__, None, None, None)
        for name, value in (("is_interactive", True), ("_console", None)):
            guard = patch.object(output, name, return_value=value)
            guard.start()
            self.addCleanup(guard.stop)

    def test_successful_recovery_retries_identical_scope_once(self):
        with (
            patch(
                "searchify.cli.cloud_connection.verify_cloud",
                side_effect=[self.failed, self.success],
            ) as check,
            patch("searchify.supabase_client.reauthenticate") as auth,
            patch("builtins.input", return_value="y"),
        ):
            result = cloud_connection.check_live(
                "/synthetic/index.db", "/synthetic/Selected", self.settings
            )
        self.assertIs(result, self.success)
        self.assertEqual(check.call_count, 2)
        self.assertEqual(check.call_args_list[0], check.call_args_list[1])
        self.assertEqual(
            check.call_args.args, ("/synthetic/index.db", "/synthetic/Selected")
        )
        auth.assert_called_once()
        self.assertEqual(result["connection"]["Verification"], "Completed")
        self.assertIn("Provider: Supabase", self.stdout.getvalue())

    def test_relative_scope_is_bound_before_authentication_changes_context(self):
        with (
            patch("os.getcwd", return_value="/synthetic/start") as cwd,
            patch(
                "searchify.cli.cloud_connection.verify_cloud",
                side_effect=[self.failed, self.success],
            ) as check,
            patch(
                "searchify.supabase_client.reauthenticate",
                side_effect=lambda *args, **kwargs: setattr(
                    cwd, "return_value", "/synthetic/other"
                ),
            ),
            patch("builtins.input", return_value="y"),
        ):
            cloud_connection.check_live("index.db", "Project", self.settings)
        self.assertEqual(check.call_args_list[0], check.call_args_list[1])
        self.assertEqual(
            check.call_args.args,
            ("/synthetic/start/index.db", "/synthetic/start/Project"),
        )

    def test_enter_accepts_only_after_actual_input_and_no_declines(self):
        for answer, attempts in (("", 1), ("n", 0), ("maybe", 0)):
            with (
                self.subTest(answer=answer),
                patch(
                    "searchify.cli.cloud_connection.verify_cloud",
                    side_effect=[
                        copy.deepcopy(self.failed),
                        copy.deepcopy(self.success),
                    ],
                ) as check,
                patch("searchify.supabase_client.reauthenticate") as auth,
                patch("builtins.input", return_value=answer),
            ):
                result = cloud_connection.check_live(
                    "/synthetic/db", "/synthetic/Folder", self.settings
                )
            self.assertEqual(auth.call_count, attempts)
            self.assertEqual(check.call_count, 1 + attempts)
            if not attempts:
                self.assertIsNone(result["cloud_records"])

    def test_noninteractive_never_prompts_refreshes_or_signs_in(self):
        with (
            patch.object(output, "is_interactive", return_value=False),
            patch(
                "searchify.cli.cloud_connection.verify_cloud", return_value=self.failed
            ),
            patch("builtins.input") as prompt,
            patch("searchify.supabase_client.reauthenticate") as auth,
        ):
            result = cloud_connection.check_live(
                "/synthetic/db", "/synthetic/Folder", self.settings
            )
        prompt.assert_not_called()
        auth.assert_not_called()
        self.assertIsNone(result["cloud_records"])
        self.assertIn("Non-interactive", " ".join(result["issues"]))

    def test_consent_eof_or_interrupt_cancels_without_auth(self):
        for exception in (EOFError, KeyboardInterrupt):
            with (
                patch(
                    "searchify.cli.cloud_connection.verify_cloud",
                    return_value=copy.deepcopy(self.failed),
                ),
                patch("builtins.input", side_effect=exception),
                patch("searchify.supabase_client.reauthenticate") as auth,
            ):
                result = cloud_connection.check_live(
                    "/synthetic/db", "/synthetic/Folder", self.settings
                )
            auth.assert_not_called()
            self.assertIn("cancelled", " ".join(result["issues"]).lower())

    def test_auth_failure_or_credential_cancellation_never_retries_verification(self):
        for error in (
            RuntimeError("SYNTHETIC_PASSWORD"),
            EOFError(),
            KeyboardInterrupt(),
        ):
            with (
                patch(
                    "searchify.cli.cloud_connection.verify_cloud",
                    return_value=copy.deepcopy(self.failed),
                ) as check,
                patch("builtins.input", return_value="y"),
                patch("searchify.supabase_client.reauthenticate", side_effect=error),
            ):
                result = cloud_connection.check_live(
                    "/synthetic/db", "/synthetic/Folder", self.settings
                )
            check.assert_called_once()
            self.assertIsNone(result["cloud_records"])
            self.assertNotIn("SYNTHETIC_PASSWORD", str(result) + self.stdout.getvalue())

    def test_repeated_auth_failure_is_bounded_to_one_recovery(self):
        with (
            patch(
                "searchify.cli.cloud_connection.verify_cloud",
                side_effect=[self.failed, copy.deepcopy(self.failed)],
            ) as check,
            patch("builtins.input", return_value="y"),
            patch("searchify.supabase_client.reauthenticate") as auth,
        ):
            result = cloud_connection.check_live(
                "/synthetic/db", "/synthetic/Folder", self.settings
            )
        self.assertEqual(check.call_count, 2)
        auth.assert_called_once()
        self.assertEqual(result["connection"]["Session"], "Rejected")
        self.assertIsNone(result["cloud_records"])

    def test_permission_or_network_failure_is_not_a_login_loop(self):
        failed = {**self.failed, "authentication_required": None}
        with (
            patch("searchify.cli.cloud_connection.verify_cloud", return_value=failed),
            patch("builtins.input") as prompt,
            patch("searchify.supabase_client.reauthenticate") as auth,
        ):
            cloud_connection.check_live(
                "/synthetic/db", "/synthetic/Folder", self.settings
            )
        prompt.assert_not_called()
        auth.assert_not_called()

    def test_hidden_input_refuses_visible_getpass_fallback(self):
        def visible_fallback(_):
            warnings.warn("No hidden terminal", GetPassWarning, stacklevel=1)
            self.fail("Must stop before visible input")

        with (
            patch(
                "searchify.cli.cloud_connection.getpass", side_effect=visible_fallback
            ),
            self.assertRaises(GetPassWarning),
        ):
            cloud_connection.hidden_input("Password: ")

    def test_credentials_use_hidden_input_and_never_ordinary_input(self):
        def sign_in(*args, **kwargs):
            self.assertEqual(kwargs["read_input"]("email"), "synthetic@example.invalid")
            self.assertEqual(kwargs["read_secret"]("password"), "SYNTHETIC_PASSWORD")

        with (
            patch(
                "searchify.cli.cloud_connection.verify_cloud",
                side_effect=[self.failed, self.success],
            ),
            patch("searchify.supabase_client.reauthenticate", side_effect=sign_in),
            patch("builtins.input", return_value="y") as ordinary,
            patch(
                "searchify.cli.cloud_connection.getpass",
                side_effect=["synthetic@example.invalid", "SYNTHETIC_PASSWORD"],
            ) as hidden,
        ):
            result = cloud_connection.check_live(
                "/synthetic/db", "/synthetic/Folder", self.settings
            )
        ordinary.assert_called_once()
        self.assertEqual(hidden.call_count, 2)
        self.assertNotIn("SYNTHETIC_PASSWORD", self.stdout.getvalue() + str(result))
        self.assertNotIn(
            "synthetic@example.invalid", self.stdout.getvalue() + str(result)
        )


class ReadOnlyRetryIntegrationTests(unittest.TestCase):
    setUp = cloud_tests.CloudEvidenceTests.setUp

    def test_auth_signal_then_success_uses_real_comparison_without_source_reads(self):
        before = self.db.read_bytes()
        with (
            patch(
                "searchify.repositories.cloud_status.CloudStatusRepository.read",
                side_effect=[CloudAuthenticationRequired("expired"), self.data],
            ) as read,
            patch(
                "searchify.cli.cloud_connection.output.is_interactive",
                return_value=True,
            ),
            patch("builtins.input", return_value="y"),
            patch("searchify.supabase_client.reauthenticate") as auth,
            patch.object(output, "_console", return_value=None),
            redirect_stdout(io.StringIO()),
        ):
            result = cloud_connection.check_live(
                self.db, self.root, cloud_tests.SETTINGS
            )
        self.assertEqual(result["verified_files"], 1)
        self.assertEqual(result["cloud_records"], 1)
        self.assertEqual(read.call_count, 2)
        self.assertEqual(read.call_args_list[0], read.call_args_list[1])
        auth.assert_called_once()
        self.assertEqual(self.db.read_bytes(), before)


class ExpiredSessionUXTests(unittest.TestCase):
    setUp = agent_tests.SessionTests.setUp
    run_session = agent_tests.SessionTests.run_session

    def test_declined_reauthentication_has_no_sync_failure_footer(self):
        FileRegistry(self.db).register(self.source)
        with (
            patch(
                "searchify.repositories.cloud_status.CloudStatusRepository.read",
                side_effect=CloudAuthenticationRequired("expired"),
            ),
            patch("searchify.supabase_client.reauthenticate") as auth,
        ):
            _, text = self.run_session(
                ["Now check the live cloud database for this folder", "/exit"],
                ["yes", "n"],
                CommandPlanner(Mock(), router_client=Mock()),
            )
        auth.assert_not_called()
        self.assertIn("CLOUD CONNECTION", text)
        self.assertIn("unknown", text.lower())
        self.assertNotIn("Some progress may have been saved", text)
        self.assertNotIn("sync failures", text)

    def test_status_failure_checks_never_claim_sync_progress(self):
        good, checks = verify(
            action_from_data("status", {"directory": ".", "live": True}), None, None, 1
        )
        self.assertFalse(good)
        self.assertNotIn("progress may", " ".join(checks))
        self.assertNotIn("report --verbose", " ".join(checks))

    def test_noninteractive_native_command_returns_auth_required_without_prompts(self):
        from searchify.cli.app import main

        FileRegistry(self.db).register(self.source)
        with (
            patch.object(output, "is_interactive", return_value=False),
            patch(
                "searchify.repositories.cloud_status.CloudStatusRepository.read",
                side_effect=CloudAuthenticationRequired("expired"),
            ),
            patch("searchify.supabase_client.reauthenticate") as auth,
            patch("builtins.input") as ordinary,
            patch("searchify.cli.cloud_connection.getpass") as hidden,
            redirect_stdout(io.StringIO()) as stream,
        ):
            code = main(
                ["status", "--live", "--directory", str(self.source), "--no-scan"]
            )
        self.assertEqual(code, 1)
        auth.assert_not_called()
        ordinary.assert_not_called()
        hidden.assert_not_called()
        self.assertIn("Non-interactive", " ".join(stream.getvalue().split()))
