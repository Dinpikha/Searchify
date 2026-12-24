"""Synthetic documentation discovery, without source contents or external AI."""

import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from searchify.cli import documentation, presentation


class DocumentationTests(unittest.TestCase):
    def test_real_filenames_only_and_protected_links_skipped(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "docs").mkdir()
            (root / "docs" / "documentation.md").write_text("SOURCE_SYNTHETIC_CANARY")
            (root / "README.md").write_text("SOURCE_SYNTHETIC_CANARY")
            (root / ".private").mkdir()
            (root / ".private" / "documentation.md").write_text(
                "SOURCE_SYNTHETIC_CANARY"
            )
            (root / "docs" / "linked.md").symlink_to(root / "README.md")
            (root / "other").mkdir()
            (root / "other" / "documentation.md").write_text("SOURCE_SYNTHETIC_CANARY")
            with (
                redirect_stdout(StringIO()) as stream,
                presentation.response_format("conversation"),
                patch(
                    "pathlib.Path.read_text", side_effect=AssertionError("Content read")
                ),
            ):
                self.assertEqual(
                    documentation.run(SimpleNamespace(directory=str(root), limit=30)), 0
                )
            text = stream.getvalue()
            self.assertIn("documentation.md", text)
            self.assertIn("README.md", text)
            self.assertNotIn(".private", text)
            self.assertNotIn("linked.md", text)
            self.assertNotIn(str(root / "other"), text)
            self.assertNotIn("SOURCE_SYNTHETIC_CANARY", text)
            self.assertIn("haven’t read", text)

    def test_documentation_intent_is_one_local_plan_not_capability_help(self):
        from intent_support import meaning, response

        from searchify.ai.command_planner import CommandPlanner
        from searchify.cli.session import _validated

        client = Mock()
        value = meaning(
            "find",
            "file",
            information="documentation_files",
            scope={"kind": "directory", "reference": "selected"},
        )
        client.post.return_value = response(value)
        plan = CommandPlanner(client).propose(
            "Help me find documentation for that folder",
            {"conversation": {"discussed_directory": "/synthetic/Searchify"}},
        )
        self.assertEqual(plan.action.name, "inspect_folder")
        self.assertTrue(plan.action.get("documentation"))
        self.assertEqual(plan.action.get("directory"), "/synthetic/Searchify")
        _validated(plan)
        self.assertEqual(client.post.call_count, 1)

    def test_missing_documentation_does_not_invent_path(self):
        with (
            TemporaryDirectory() as temporary,
            redirect_stdout(StringIO()) as stream,
            presentation.response_format("conversation"),
        ):
            documentation.run(
                SimpleNamespace(directory=str(Path(temporary).resolve()), limit=30)
            )
            self.assertIn("didn’t find documentation", stream.getvalue())
            self.assertNotIn("documentation.md", stream.getvalue())

    def test_names_only_request_cannot_expand_to_documentation_subfolders(self):
        from intent_support import meaning

        from searchify.ai.intent import understanding_from_data
        from searchify.ai.intent_planning import answer_or_plan

        value = meaning("find", "file", information="documentation_files")
        value["limits"] = ["immediate_only"]
        plan = answer_or_plan(understanding_from_data(value), {}, [])
        self.assertIsNone(plan.action)
        self.assertIn("top level", plan.question)

    def test_parser_round_trip_keeps_search_directory_separate_from_query(self):
        from searchify.cli.actions import action_from_data

        action = action_from_data(
            "search", {"query": "docs", "directory": "/synthetic/project"}
        )
        self.assertIn("--directory=/synthetic/project", action.argv)
        self.assertEqual(action.argv[-1], "docs")

    def test_mascot_uses_bundled_art_above_intro(self):
        from searchify.cli.output import _console
        from searchify.cli.session import _intro

        state = SimpleNamespace(
            database="not created",
            folders=[],
            indexed=0,
            summary_provider="Ollama",
            cloud_access="disabled",
            failed=0,
        )
        with (
            patch("searchify.ui.mascot.is_interactive", return_value=True),
            patch.dict("os.environ", {"TERM": "dumb"}),
            redirect_stdout(StringIO()) as stream,
        ):
            _console.cache_clear()
            _intro(state)
        _console.cache_clear()
        text = stream.getvalue()
        self.assertLess(text.index("(=^.^=)"), text.index("Find files."))
        self.assertNotIn("\x1b", text)

    def test_mascot_is_quiet_in_pipes_and_asset_is_rendered_in_colour_terminal(self):
        from searchify.ui.mascot import render_mascot

        with (
            patch("searchify.ui.mascot.is_interactive", return_value=False),
            redirect_stdout(StringIO()) as stream,
        ):
            render_mascot()
        self.assertEqual(stream.getvalue(), "")
        console = Mock()
        with (
            patch("searchify.ui.mascot.is_interactive", return_value=True),
            patch.dict("os.environ", {"TERM": "xterm"}),
            patch(
                "searchify.ui.mascot.shutil.get_terminal_size",
                return_value=SimpleNamespace(columns=80),
            ),
            patch("searchify.cli.output._console", return_value=console),
            patch("searchify.ui.mascot.os.environ", {}),
        ):
            render_mascot()
        console.print.assert_called_once()
        self.assertIn("▀", console.print.call_args.args[0].renderable.plain)

    def test_search_scope_filters_other_registered_directory_before_local_limit(self):
        from searchify import indexer
        from searchify.core.file_registry import FileRegistry
        from searchify.core.scanner import Scanner

        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            wanted, other = root / "wanted", root / "other"
            wanted.mkdir()
            other.mkdir()
            (wanted / "notes-z.txt").write_text("SYNTHETIC_SAFE")
            (other / "notes-a.txt").write_text("SYNTHETIC_SAFE")
            db = root / "index.sqlite"
            registry = FileRegistry(db)
            registry.register(wanted)
            registry.register(other)
            entries, _, _ = Scanner(registry).scan()
            registry.refresh(entries)
            with (
                patch.object(indexer, "DB_PATH", db),
                patch("searchify.cli.output.is_interactive", return_value=True),
                redirect_stdout(StringIO()) as stream,
                presentation.response_format("conversation"),
            ):
                indexer.search_files("notes", 1, directory=str(wanted))
            self.assertIn("notes-z.txt", stream.getvalue())
            self.assertNotIn("notes-a.txt", stream.getvalue())

    def test_semantic_directory_filter_excludes_other_registered_folder(self):
        from searchify.cli import legacy
        from searchify.core.file_registry import FileRegistry

        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            wanted, other = root / "wanted", root / "other"
            wanted.mkdir()
            other.mkdir()
            one, two = wanted / "README.md", other / "README.md"
            one.write_text("SYNTHETIC_SOURCE")
            two.write_text("SYNTHETIC_SOURCE")
            db = root / "index.sqlite"
            registry = FileRegistry(db)
            wanted_id = registry.register(wanted)
            other_id = registry.register(other)
            registry.refresh([{'path':str(path),'root_id':root_id,'filename':path.name,'extension':path.suffix,'size_bytes':path.stat().st_size,'modified_ns':path.stat().st_mtime_ns,'change':'new','content_hash':'synthetic'} for path,root_id in ((one,wanted_id),(two,other_id))])
            with (
                patch(
                    "searchify.cli.workspace.local_paths",
                    return_value=(db, root / "reports"),
                ),
                patch("searchify.services.search_service.SearchService") as service,
                patch("searchify.cli.output.is_interactive", return_value=True),
                redirect_stdout(StringIO()) as stream,
                presentation.response_format("conversation"),
            ):
                service.return_value.search.return_value = [
                    {
                        "path": str(two),
                        "summary": "WRONG_PROJECT_DESCRIPTION",
                        "similarity": 0.9,
                    },
                    {
                        "path": str(one),
                        "summary": "RIGHT_PROJECT_DESCRIPTION",
                        "similarity": 0.8,
                    },
                ]
                code = legacy.search(
                    SimpleNamespace(
                        query="documentation",
                        limit=10,
                        semantic=True,
                        directory=str(wanted),
                    )
                )
            self.assertEqual(code, 0)
            self.assertIn("RIGHT_PROJECT_DESCRIPTION", stream.getvalue())
            self.assertNotIn("WRONG_PROJECT_DESCRIPTION", stream.getvalue())
            self.assertIn("limited set", stream.getvalue())

    def test_protected_scope_is_rejected_before_semantic_transmission(self):
        from searchify.cli import legacy
        from searchify.core.file_registry import FileRegistry

        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            db = root / "index.sqlite"
            FileRegistry(db)
            with (
                patch(
                    "searchify.cli.workspace.local_paths",
                    return_value=(db, root / "reports"),
                ),
                patch("searchify.services.search_service.SearchService") as service,
                redirect_stdout(StringIO()),
            ):
                code = legacy.search(
                    SimpleNamespace(
                        query="docs",
                        limit=10,
                        semantic=True,
                        directory=str(root / ".private"),
                    )
                )
            self.assertEqual(code, 1)
            service.assert_not_called()

    def test_wrapped_search_paths_keep_their_indentation(self):
        from rich.console import Console

        from searchify.cli.search_answers import indented

        stream = StringIO()
        console = Console(file=stream, width=30, no_color=True)
        with patch("searchify.cli.output._console", return_value=console):
            indented(
                "/synthetic/a-long-folder-name/another-long-name/documentation.md", 5
            )
        lines = [line for line in stream.getvalue().splitlines() if line.strip()]
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(line.startswith("     ") for line in lines))
