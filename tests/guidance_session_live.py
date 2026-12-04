"""Opt-in full follow-up regression with local Ollama and synthetic directories."""

import os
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
        project = base / "Searchify"
        project.mkdir()
        (project / "searchify").mkdir()
        (project / "README.md").write_text("SYNTHETIC_PRIVATE_BODY_MUST_NOT_BE_READ")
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
        turns = iter(
            (
                "Great! Can you tell me what is inside my Searchify folder? Give me a summary",
                "how do i include the subfolders for the summarization ?",
                "Okay, include the subfolders now",
                "/exit",
            )
        )
        phase = [-1]
        approvals = []
        scans = []

        def read_request():
            phase[0] += 1
            return next(turns)

        def approve(prompt):
            if phase[0] != 0:
                raise AssertionError(
                    "A guidance turn asked for execution/path approval"
                )
            if prompt.startswith("Choose"):
                return "1"
            approvals.append(prompt)
            return "y"

        original_scan = os.scandir

        def scan(path):
            candidate = Path(path)
            if (
                phase[0] >= 1
                and (candidate == base or base in candidate.parents)
                and candidate
                not in (base / "reports", base / "reviews", base / "plans")
            ):
                scans.append(candidate)
                raise AssertionError("Guidance scanned source directories")
            return original_scan(path)

        for target, value in (
            ("searchify.config.settings.settings", config),
            ("searchify.cli.workspace.local_paths", lambda: (db, base / "reports")),
            ("searchify.cli.directories.local_paths", lambda: (db, base / "reports")),
            ("searchify.cli.output.is_interactive", lambda: True),
            ("searchify.cli.chat_history._read_exit_choice", lambda: ""),
            ("searchify.cli.output._console", lambda: None),
            (
                "searchify.cli.session.DirectoryContext",
                lambda: DirectoryContext(
                    DirectoryIndex(cwd=project, home=base, roots=[base])
                ),
            ),
            ("searchify.cli.session._read_request", read_request),
            ("builtins.input", approve),
            ("os.scandir", scan),
        ):
            stack.enter_context(patch(target, value))
        stack.enter_context(patch.object(indexer, "DB_PATH", db))
        original = session.execute
        dispatch = stack.enter_context(
            patch("searchify.cli.session.execute", wraps=original)
        )
        output = StringIO()
        with redirect_stdout(output):
            code = session.run(SimpleNamespace())
        text = " ".join(output.getvalue().split())
        checks = {
            "exit_zero": code == 0,
            "one_execution_only": dispatch.call_count == 1,
            "one_approval_only": len(approvals) == 1,
            "one_plan_only": text.count("Command:") == 1,
            "no_generic_failure": "I could not complete that request" not in text,
            "no_followup_scan": not scans,
            "coverage_explained": "recursive overview is not currently available"
            in text,
            "no_invented_flags": "--recursive" not in text
            and "--include-subfolders" not in text,
            "no_source_content_disclosed": "SYNTHETIC_PRIVATE_BODY" not in text,
        }
        print(checks)
        print("TRANSCRIPT: " + text)
        if not all(checks.values()):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
