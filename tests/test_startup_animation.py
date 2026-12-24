"""Startup branding is static and uses the original packaged artwork."""

import unittest
from unittest.mock import Mock, patch

from rich.text import Text

from searchify.ui.mascot import MASCOT_FILE, render_mascot


class StaticStartupTests(unittest.TestCase):
    def test_original_art_is_unchanged_centered_and_never_animated(self):
        console = Mock()
        with (
            patch("searchify.ui.mascot.is_interactive", return_value=True),
            patch.dict("os.environ", {"TERM": "xterm"}, clear=True),
            patch(
                "searchify.ui.mascot.shutil.get_terminal_size",
                return_value=Mock(columns=100),
            ),
            patch("searchify.cli.output._console", return_value=console),
            patch("rich.live.Live") as live,
        ):
            render_mascot()
        live.assert_not_called()
        console.print.assert_called_once()
        art = console.print.call_args.args[0].renderable
        expected = Text.from_ansi(MASCOT_FILE.read_text(encoding="utf-8"))
        self.assertEqual(art.plain, expected.plain)
        self.assertEqual(art.spans, expected.spans)
        self.assertIn("▀", art.plain)
        self.assertTrue(art.spans)

    def test_redirected_output_has_no_mascot(self):
        with (
            patch("searchify.ui.mascot.is_interactive", return_value=False),
            patch("searchify.cli.output._console") as console,
        ):
            render_mascot()
        console.assert_not_called()

    def test_plain_terminal_uses_the_small_text_mark(self):
        with (
            patch("searchify.ui.mascot.is_interactive", return_value=True),
            patch.dict("os.environ", {"TERM": "dumb"}),
            patch("searchify.ui.mascot.line") as line,
        ):
            render_mascot()
        line.assert_called_once_with("(=^.^=)")

    def test_missing_art_keeps_startup_usable(self):
        with (
            patch("searchify.ui.mascot.is_interactive", return_value=True),
            patch.dict("os.environ", {"TERM": "xterm"}, clear=True),
            patch(
                "searchify.ui.mascot.shutil.get_terminal_size",
                return_value=Mock(columns=100),
            ),
            patch("searchify.cli.output._console", return_value=Mock()),
            patch("searchify.ui.mascot.Path.read_text", side_effect=OSError),
            patch("searchify.ui.mascot.line") as line,
        ):
            render_mascot()
        line.assert_called_once_with("(=^.^=)")
