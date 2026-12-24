"""Interactive layout must not leak into piped output or later commands."""

import io
import unittest
from unittest.mock import patch

from rich.console import Console
from rich.panel import Panel

from searchify.cli import output


class CenteredWorkspaceTests(unittest.TestCase):
    def test_reports_and_prompts_share_a_column_and_restore_after_error(self):
        stream = io.StringIO()
        console = Console(
            file=stream, force_terminal=True, width=120, color_system=None
        )
        with (
            patch.object(output, "_console", return_value=console),
            patch.object(output, "is_interactive", return_value=True),
            patch.dict("os.environ", {"TERM": "xterm"}),
        ):
            with self.assertRaises(RuntimeError), output.centered_workspace():
                output.line("A readable result")
                console.print(Panel("Details"))
                with patch("builtins.input", return_value="n") as prompt:
                    self.assertEqual(output.prompt("Approve? "), "n")
                prompt.assert_called_once_with(" " * 8 + "Approve? ")
                raise RuntimeError("synthetic interruption")
            output.line("Outside chat")
        lines = stream.getvalue().splitlines()
        self.assertTrue(lines[0].startswith(" " * 8 + "A readable result"))
        self.assertTrue(lines[1].startswith(" " * 8 + "╭"))
        self.assertEqual(lines[-1], "Outside chat")

    def test_pipes_are_not_centered(self):
        stream = io.StringIO()
        console = Console(file=stream, width=120, color_system=None)
        with (
            patch.object(output, "_console", return_value=console),
            patch.object(output, "is_interactive", return_value=False),
            output.centered_workspace(),
        ):
            output.line("Stable output")
        self.assertEqual(stream.getvalue(), "Stable output\n")

    def test_narrow_terminal_does_not_overflow(self):
        stream = io.StringIO()
        console = Console(file=stream, force_terminal=True, width=24, color_system=None)
        with (
            patch.object(output, "_console", return_value=console),
            patch.object(output, "is_interactive", return_value=True),
            patch.dict("os.environ", {"TERM": "xterm"}),
            output.centered_workspace(),
        ):
            console.print(Panel("A long sentence that must wrap inside the screen."))
        self.assertTrue(all(len(line) <= 24 for line in stream.getvalue().splitlines()))
