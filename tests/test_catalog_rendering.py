"""Capability text stays machine-readable under terminal colour settings."""

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from searchify.cli.app import build_parser
from searchify.cli.capabilities import _parser_pages, catalog, render_handbook


class CatalogRenderingTests(unittest.TestCase):
    def test_forced_colour_does_not_change_catalog_or_versioned_handbook(self):
        expected = (
            Path(__file__).resolve().parents[1] / "docs" / "COMMAND_HANDBOOK.md"
        ).read_text()
        for environment in (
            {"FORCE_COLOR": "1", "TERM": "xterm-256color"},
            {"PYTHON_COLORS": "1", "TERM": "xterm-256color"},
            {"NO_COLOR": "1", "TERM": "dumb"},
        ):
            with (
                self.subTest(environment=environment),
                patch.dict(os.environ, environment),
            ):
                self.assertEqual(render_handbook(), expected)
                entries = catalog()
                self.assertNotIn("\x1b", json.dumps(entries, ensure_ascii=False))
                self.assertTrue(
                    all(row["syntax"].startswith("searchify") for row in entries)
                )

    def test_private_catalog_parsers_do_not_change_interactive_parser_defaults(self):
        interactive, _ = build_parser()
        original = getattr(interactive, "color", None)
        _, pages = _parser_pages()
        for page in pages.values():
            if hasattr(page, "color"):
                self.assertIs(page.color, False)
        fresh, _ = build_parser()
        self.assertEqual(getattr(fresh, "color", None), original)
