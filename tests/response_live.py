"""Opt-in response-format local-Ollama session smoke test; temporary synthetic workspace only.

Run with PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1 .venv/bin/python tests/response_live.py
"""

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


def main():
    with TemporaryDirectory() as root, ExitStack() as stack:
        base = Path(root).resolve()
        cwd = base / "Project"
        cwd.mkdir()
        desktop = base / "Desktop"
        desktop.mkdir()
        (desktop / "sample.py").write_text("# Synthetic fixture only\n")
        (desktop / "Visible").mkdir()
        (desktop / "Visible" / "PRIVATE_NESTED.txt").write_text(
            "SYNTHETIC_ONLY_DO_NOT_READ"
        )
        db = base / "test.sqlite"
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
            ("searchify.cli.chat_history._read_exit_choice", lambda: ""),
            (
                "searchify.cli.session.DirectoryContext",
                lambda: DirectoryContext(
                    DirectoryIndex(cwd=cwd, home=base, roots=[base])
                ),
            ),
            ("searchify.cli.session._read_request", lambda: next(requests)),
            ("builtins.input", lambda prompt: "y"),
        ):
            stack.enter_context(patch(target, value))
        stack.enter_context(patch.object(indexer, "DB_PATH", db))
        requests = iter(
            (
                "can you inspect just the outer directories of the Desktop folder? do not peek inside",
                "give me a summary about my desktop folder in a paragraph",
                "summarize that in a paragraph",
                "/exit",
            )
        )
        import os

        real_scan = os.scandir
        opened = []

        def guarded_scan(path):
            candidate = Path(path)
            if (candidate == base or base in candidate.parents) and candidate not in (
                base / "reports",
                base / "reviews",
                base / "plans",
            ):
                if candidate != desktop:
                    raise AssertionError("Shallow request opened another directory")
                opened.append(candidate)
            return real_scan(path)

        stack.enter_context(patch("os.scandir", side_effect=guarded_scan))
        output = StringIO()
        with redirect_stdout(output):
            code = session.run(SimpleNamespace())
        text = output.getvalue()
        checks = {
            "only_target_enumerated": opened == [desktop, desktop],
            "exit_zero": code == 0,
            "actual_synthetic_folder_reported": "Visible/" in text,
            "fresh_summary_includes_files": "sample.py" in text
            and "PRIVATE_NESTED" not in text,
            "real_path_present": str(desktop) in text,
            "before_after_review": "One level only" in text and "Done." in text,
            "paragraph_and_cached_summary": text.count("1 folder and 1 file") == 2
            and "nothing was read again" in text,
            "only_one_table": text.count("Kind / size") == 1,
            "no_old_classification_error": "That command explanation is not supported"
            not in text,
        }
        print(checks)
        if not all(checks.values()):
            print(text)
            raise SystemExit(1)


if __name__ == "__main__":
    main()
