"""Opt-in real local-Ollama carryover test, with synthetic local data only."""

from contextlib import ExitStack, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from searchify import indexer
from searchify.cli import session
from searchify.cli.location import DirectoryContext
from searchify.config.settings import settings
from searchify.core.directory_discovery import DirectoryIndex
from searchify.services.chat_history import ChatSummaryStore, database_path


def main():
    with TemporaryDirectory() as root, ExitStack() as stack:
        base = Path(root).resolve()
        source = base / "SyntheticProject"
        source.mkdir()
        (source / "README.md").write_text("SYNTHETIC_SOURCE_BODY_DO_NOT_READ")
        db = base / "index.sqlite"
        config = replace(
            settings,
            LOCAL_DB_PATH=db,
            REPORTS_DIR=base / "reports",
            REVIEWS_DIR=base / "reviews",
            PLANS_DIR=base / "plans",
            SUPABASE_URL="",
            SUPABASE_KEY="",
            CLOUD_AI_ENABLED="false",
            SUMMARY_PROVIDER="ollama",
        )
        for target, value in (
            ("searchify.config.settings.settings", config),
            ("searchify.cli.workspace.local_paths", lambda: (db, base / "reports")),
            ("searchify.cli.directories.local_paths", lambda: (db, base / "reports")),
            ("searchify.cli.output.is_interactive", lambda: True),
            ("searchify.cli.output._console", lambda: None),
            (
                "searchify.cli.session.DirectoryContext",
                lambda: DirectoryContext(
                    DirectoryIndex(cwd=source, home=base, roots=[base])
                ),
            ),
        ):
            stack.enter_context(patch(target, value))
        stack.enter_context(patch.object(indexer, "DB_PATH", db))
        output = StringIO()
        with (
            patch(
                "searchify.cli.session._read_request",
                side_effect=["searchify inspect .", "/exit"],
            ),
            patch("builtins.input", return_value="y"),
            patch("searchify.cli.chat_history._read_exit_choice", return_value="s"),
            redirect_stdout(output),
        ):
            first = session.run(SimpleNamespace())
        store = ChatSummaryStore(database_path(db))
        saved = store.load()
        before = store.path.read_bytes()
        with (
            patch(
                "searchify.cli.session._read_request",
                side_effect=["What were we discussing in the previous chat?", "/exit"],
            ),
            patch("searchify.cli.chat_history._read_exit_choice", return_value=""),
            patch(
                "builtins.input",
                side_effect=AssertionError("No operation approval should be needed"),
            ),
            patch(
                "searchify.cli.session.execute",
                side_effect=AssertionError("Historical notes must not execute"),
            ) as dispatch,
            redirect_stdout(output),
        ):
            second = session.run(SimpleNamespace())
        text = output.getvalue()
        checks = {
            "both_sessions_exit_zero": first == second == 0,
            "summary_saved": saved is not None,
            "historical_summary_recalled": "SAVED CHAT SUMMARY" in text,
            "prior_operation_remembered": "Recorded work: inspect_folder" in text,
            "no_reexecution": dispatch.call_count == 0,
            "declined_session_did_not_write": store.path.read_bytes() == before
            and len(store.list()) == 1,
            "source_body_not_saved_or_disclosed": "SYNTHETIC_SOURCE_BODY_DO_NOT_READ"
            not in text + str(saved),
        }
        print(checks)
        if not all(checks.values()):
            print(text)
            raise SystemExit(1)


if __name__ == "__main__":
    main()
