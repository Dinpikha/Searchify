"""Consented session recovery around the existing read-only cloud verifier."""

import copy
import warnings
from getpass import GetPassWarning, getpass

from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.services.cloud_status import verify_cloud
from searchify.services.sync_status import normalized


def hidden_input(prompt):
    """Refuse getpass's visible fallback; neither email nor password enters history."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        return getpass(output.prompt_label(prompt))


def _stage(session, action=None, *, verification=None, tone="info"):
    from searchify.ui.reporting import StatusText

    with ui.response_format("auto"):
        ui.report(
            "CLOUD CONNECTION · SIGN-IN REQUIRED"
            if action and "required" in action.casefold()
            else "CLOUD CONNECTION",
            summary=(
                (
                    "Session",
                    StatusText(
                        session, "info" if session == "Authenticated" else "unknown"
                    ),
                ),
                ("Provider", "Supabase"),
                ("Verification", verification)
                if verification is not None
                else ("Action", StatusText(action, "pending")),
                *(
                    (("Result", StatusText("Cloud counts not verified", "unknown")),)
                    if verification is None
                    else ()
                ),
            ),
            tone=tone,
            remember=False,
        )


def check_live(db_path, directory, settings=None):
    """Check once, optionally recover after consent, then retry exactly once.

    Freeze connection configuration and preserve the original scope across
    authentication. Only the auth stage may update the target's keyring session;
    both verification attempts remain source-free, read-only metadata operations.
    """
    if settings is None:
        from searchify.config.settings import settings
    bound_settings = copy.copy(settings)
    db_path, directory = str(normalized(db_path)), str(normalized(directory))
    with ui.activity("Reading cloud metadata — no source files or uploads"):
        result = verify_cloud(db_path, directory, settings=bound_settings)
    reason = result.get("authentication_required")
    if not reason:
        return result
    session = {
        "expired": "Expired",
        "missing": "Missing",
        "invalid": "Invalid or unavailable",
        "rejected": "Rejected",
    }.get(reason, "Sign-in required")
    result["connection"] = {
        "Session": session,
        "Provider": "Supabase",
        "Verification": "Not completed",
    }
    if not output.is_interactive():
        result["issues"].append(
            "Authentication required. Non-interactive runs never prompt or refresh sessions. Retry in an interactive terminal, or sign in separately with python -m searchify.supabase_client."
        )
        return result
    _stage(session, "Sign in required — awaiting your permission", tone="warning")
    output.line(
        "With your permission, I’ll try session refresh first, then secure sign-in if needed. Only the cached login may change; no files will be synced."
    )
    prompt = (
        "Your cloud session has expired. Would you like to sign in again? [Y/n] "
        if reason == "expired"
        else "Cloud sign-in is required. Would you like to sign in? [Y/n] "
    )
    from searchify.services.conversation_context import Confirmation, current_context

    context = current_context()
    if context:
        context.pending_confirmation = Confirmation(
            "authenticate", directory, kind="authentication"
        )
    try:
        for _ in range(3):
            answer = output.prompt(prompt).strip().lower()
            if answer in ("", "y", "yes", "n", "no"):
                break
            output.line("Choose y to continue or n to cancel.")
        else:
            answer = "n"
    except (EOFError, KeyboardInterrupt):
        answer = "n"
    finally:
        if context:
            context.pending_confirmation = None
    if answer in ("n", "no"):
        result["issues"].append(
            "Sign-in cancelled. Cloud counts remain unknown; no files were processed or uploaded."
        )
        _stage(session, "Cancelled — no authentication attempted", tone="warning")
        return result
    try:
        from searchify.supabase_client import reauthenticate

        output.line(
            "Restoring the cloud session; credentials stay hidden if sign-in is needed."
        )
        reauthenticate(
            bound_settings.SUPABASE_URL,
            bound_settings.SUPABASE_KEY,
            read_input=lambda _: hidden_input("Supabase email (hidden): "),
            read_secret=hidden_input,
            notify=lambda _: None,
        )
    except (EOFError, KeyboardInterrupt):
        result["issues"].append(
            "Sign-in cancelled. Cloud counts remain unknown; no files were processed or uploaded."
        )
        _stage(session, "Sign-in cancelled", tone="warning")
        return result
    except Exception as error:  # noqa: BLE001 - SDK and terminal exceptions may contain credentials.
        # Display controlled reason labels, never str(error) or provider bodies.
        explanation = {
            "credentials": "Sign-in was rejected. Check your email and password.",
            "permission": "Sign-in is not permitted for this account or project. Check account access.",
            "network": "Sign-in or session refresh could not complete. Check the connection and provider availability.",
            "storage": "The login could not be saved securely. Check Keychain access before retrying.",
            "configuration": "Check the configured Supabase target. Sign-in requires HTTPS, except for a local development server.",
            "cancelled": "Sign-in was cancelled; credentials were not provided.",
        }.get(
            getattr(error, "reason", None),
            "Sign-in did not complete. Check credentials, network and Keychain access. Hidden terminal input is required.",
        )
        result["issues"].append(
            explanation + " Cloud counts remain unknown. No automatic retry will run."
        )
        _stage(session, "Sign-in failed — verification not completed", tone="error")
        return result
    output.line("Signed in. Resuming the original read-only verification.")
    with ui.activity("Verifying cloud records for the selected folder"):
        result = verify_cloud(db_path, directory, settings=bound_settings)
    result["connection"] = {
        "Session": "Rejected"
        if result.get("authentication_required")
        else "Authenticated",
        "Provider": "Supabase",
        "Verification": "Completed"
        if result.get("state") == "live observation"
        else "Partial observation"
        if result.get("cloud_records") is not None
        else "Not completed",
    }
    if result.get("authentication_required"):
        result["issues"].append(
            "The cloud still requires authentication after sign-in. No further retry will run; check the configured project and account access."
        )
    _stage(
        result["connection"]["Session"],
        verification=result["connection"]["Verification"],
        tone="success"
        if result["connection"]["Verification"] == "Completed" and not result["issues"]
        else "warning",
    )
    return result
