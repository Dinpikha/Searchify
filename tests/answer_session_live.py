"""Opt-in recorded-progress local-Ollama session smoke test; temporary synthetic workspace only.

Run with PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1 .venv/bin/python tests/answer_session_live.py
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
        from searchify.core.file_registry import FileRegistry

        registry = FileRegistry(db)
        root_id = registry.register(desktop)
        for number, status in enumerate(("completed", "completed", "failed")):
            source = desktop / f"synthetic-{number}.txt"
            source.write_text("SYNTHETIC_SOURCE_MUST_NOT_BE_READ")
            with registry.connection(True) as conn:
                conn.execute(
                    "INSERT INTO files(path,root_id,name,size,mtime_ns,sha256) VALUES(?,?,?,?,?,?)",
                    (str(source), root_id, source.name, 1, 1, "synthetic-hash"),
                )
            registry.save_state(
                {
                    "path": str(source),
                    "root_id": root_id,
                    "signature": "synthetic",
                    "content_hash": "synthetic-hash",
                },
                status,
            )
        requests = iter(
            (
                "tell me about the sync, through my desktop, how many files are summarized amd uploaded on the database?",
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
                opened.append(candidate)
                raise AssertionError("Recorded status must not scan source directories")
            return real_scan(path)

        stack.enter_context(patch("os.scandir", side_effect=guarded_scan))
        output = StringIO()
        with redirect_stdout(output):
            code = session.run(SimpleNamespace())
        text = output.getvalue()
        text = " ".join(text.split())
        checks = {
            "exit_zero": code == 0,
            "no_source_directory_scans": not opened,
            "scoped_records": text.count("2 are marked completed") == 2,
            "scope_path_shown": str(desktop) in text,
            "live_counts_not_claimed": "current online database count is unverified"
            in text,
            "no_sync_started": "No sync was started" in text,
            "cached_followup": "nothing was read again" in text,
            "no_source_contents": "SYNTHETIC_SOURCE_MUST_NOT_BE_READ" not in text,
        }
        print(checks)
        if not all(checks.values()):
            print(text)
            raise SystemExit(1)


if __name__ == "__main__":
    main()
