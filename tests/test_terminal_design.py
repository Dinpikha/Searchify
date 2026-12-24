"""Shared geometry, safe rendering and actual POSIX editing regressions."""

import io
import os
import select
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from rich.cells import cell_len
from rich.console import Console
from rich.text import Text

from searchify.cli import output, presentation
from searchify.ui import chat_input, theme


class TerminalDesignTests(unittest.TestCase):
    def test_reports_input_and_fields_fit_requested_widths(self):
        for width in (60, 80, 100, 120, 153):
            with self.subTest(width=width):
                stream = io.StringIO()
                console = Console(
                    file=stream, width=width, force_terminal=True, color_system=None
                )
                with (
                    patch.object(output, "_console", return_value=console),
                    patch.object(output, "is_interactive", return_value=True),
                    output.centered_workspace(),
                ):
                    presentation.report(
                        "PLAN · LIVE CLOUD",
                        summary=(
                            ("Operation", "Verify cloud synchronization"),
                            ("Folder", "/synthetic/" + "長いフォルダ/" * 12),
                            ("Sources", "Local SQLite + Supabase"),
                            ("Access", "Read-only; source files are not read"),
                            ("Network", "Required"),
                            ("Changes", "None"),
                            (
                                "Command",
                                "searchify status --live --no-scan --directory="
                                + "/synthetic/project/" * 8,
                            ),
                        ),
                        remember=False,
                    )
                    console.print(
                        chat_input.field(
                            chat_input.Editor("find 我的 notes " * 30),
                            console,
                            editing=False,
                        )
                    )
                    output.notice(
                        "auth", "Cloud counts not verified. Sign in to continue."
                    )
                lines = stream.getvalue().splitlines()
                self.assertTrue(all(cell_len(line) <= width for line in lines))
                self.assertNotIn("\x1b", stream.getvalue())
                border = next(line for line in lines if "╭" in line)
                self.assertEqual(border.index("╭"), theme.Viewport(width).left)
                self.assertEqual(cell_len(border.strip()), theme.Viewport(width).width)
                self.assertIn("Cloud counts not verified", stream.getvalue())

    def test_field_resize_and_redaction(self):
        editor = chat_input.Editor(
            "long message " * 12 + "sk-INVALID_SYNTHETIC_SECRET_12345"
        )
        for width in (153, 60, 80):
            stream = io.StringIO()
            console = Console(
                file=stream, width=width, force_terminal=True, color_system=None
            )
            with (
                patch.object(output, "_console", return_value=console),
                patch.object(output, "is_interactive", return_value=True),
                output.centered_workspace(),
            ):
                console.print(chat_input.field(editor, console, editing=False))
            self.assertNotIn("INVALID_SYNTHETIC", stream.getvalue())
            self.assertTrue(
                all(cell_len(line) <= width for line in stream.getvalue().splitlines())
            )
        self.assertIn(
            "INVALID_SYNTHETIC", editor.text
        )  # Display must not alter submitted data.

    def test_editor_history_paste_and_navigation(self):
        editor = chat_input.Editor(history=("first", "second"))
        editor.insert("draft")
        editor.key("\x1b[A")
        self.assertEqual(editor.text, "second")
        editor.key("\x1b[B")
        self.assertEqual(editor.text, "draft")
        editor.key("\x01")
        editor.key("X")
        editor.key("\x05")
        editor.key("\x7f")
        self.assertEqual(editor.text, "Xdraf")
        editor.key("\x1b[200~")
        self.assertFalse(editor.key("\n"))
        editor.key("\x1b[31m")
        editor.key("\x1b[201~")
        self.assertEqual(editor.text, "Xdraf ")
        self.assertTrue(editor.key("\r"))
        tokens, pending = chat_input.keys("\x1b[")
        self.assertEqual(tokens, [])
        self.assertEqual(chat_input.keys(pending + "Dhi"), (["\x1b[D", "h", "i"], ""))

    def test_progress_refresh_thread_preserves_column_after_resize(self):
        console = Console(
            file=io.StringIO(), width=120, force_terminal=True, color_system=None
        )
        environment = {
            key: value for key, value in os.environ.items() if key != "NO_COLOR"
        }
        environment["TERM"] = "xterm"
        with (
            patch.dict(os.environ, environment, clear=True),
            patch.object(output, "_console", return_value=console),
            patch.object(output, "is_interactive", return_value=True),
            output.centered_workspace(),
            patch("rich.live.Live") as live,
            presentation.activity("Checking metadata"),
            ThreadPoolExecutor(max_workers=1) as worker,
        ):
            callback = live.call_args.kwargs["get_renderable"]
            self.assertEqual(worker.submit(callback).result().left, 8)
            console.width = 60
            self.assertEqual(worker.submit(callback).result().left, 2)

    def test_native_input_fallback(self):
        with (
            patch.object(output, "is_interactive", return_value=False),
            patch.object(output, "prompt", return_value="hello") as prompt,
        ):
            self.assertEqual(chat_input.read_line(), "hello")
        prompt.assert_called_once()

    def test_no_color_input_keeps_native_confirmation_and_history_is_resettable(self):
        console = Console(file=io.StringIO(), force_terminal=True, color_system=None)
        with (
            patch.dict(os.environ, {"NO_COLOR": "1", "TERM": "xterm"}),
            patch.object(output, "_console", return_value=console),
            patch.object(output, "is_interactive", return_value=True),
            patch.object(output, "prompt", return_value="n") as prompt,
        ):
            self.assertEqual(chat_input.read_line(), "n")
        prompt.assert_called_once_with("› ")
        chat_input._history.set(("synthetic previous request",))
        chat_input.clear_history()
        self.assertEqual(chat_input._history.get(), ())

    def test_many_turns_keep_one_column_without_input_borders(self):
        stream = io.StringIO()
        console = Console(
            file=stream, force_terminal=True, width=100, color_system=None
        )
        with (
            patch.object(output, "_console", return_value=console),
            patch.object(output, "is_interactive", return_value=True),
            output.centered_workspace(),
        ):
            for index in range(30):
                console.print(
                    chat_input.field(
                        chat_input.Editor(f"Question {index}"), console, editing=False
                    )
                )
                output.line(f"Answer {index}")
        lines = stream.getvalue().splitlines()
        self.assertEqual(len(lines), 60)
        self.assertTrue(all(line.startswith("  ") for line in lines))
        self.assertNotIn("╭", stream.getvalue())

    def test_live_frames_share_margin_and_leave_no_persistent_status(self):
        stream = io.StringIO()
        console = Console(
            file=stream, width=120, force_terminal=True, color_system=None
        )
        environment = {
            key: value for key, value in os.environ.items() if key != "NO_COLOR"
        }
        environment["TERM"] = "xterm"
        with (
            patch.dict(os.environ, environment, clear=True),
            patch.object(output, "_console", return_value=console),
            patch.object(output, "is_interactive", return_value=True),
            output.centered_workspace(),
            presentation.activity("Checking cloud metadata") as active,
        ):
            active.update(2, 9)
        plain = Text.from_ansi(stream.getvalue()).plain
        self.assertIn(" " * 8, plain)
        self.assertIn("Checking cloud metadata", plain)
        self.assertIn("\x1b[?25h", stream.getvalue())  # Cursor restored on exit.


@unittest.skipUnless(os.name == "posix", "POSIX terminal editor")
class TerminalKeyboardTests(unittest.TestCase):
    def exercise(self, data):
        import termios

        master, slave = os.openpty()
        environment = dict(
            os.environ,
            TERM="xterm",
            PYTHON_DOTENV_DISABLED="1",
            PYTHONDONTWRITEBYTECODE="1",
        )
        environment.pop("NO_COLOR", None)
        script = """
from searchify.ui.chat_input import read_line
import termios, sys
original = termios.tcgetattr(sys.stdin.fileno())
try:
    print("RETURN:" + repr(read_line()), flush=True)
except (EOFError, KeyboardInterrupt) as error:
    print("STOP:" + type(error).__name__, flush=True)
finally:
    restored = termios.tcgetattr(sys.stdin.fileno())
    # macOS may set PENDIN while replaying queued input; it is kernel status,
    # not an editing mode. All other flags and control characters must match.
    restored[3] &= ~getattr(termios, "PENDIN", 0)
    original[3] &= ~getattr(termios, "PENDIN", 0)
    print("RESTORED:" + str(restored == original), flush=True)
"""
        process = subprocess.Popen(
            [sys.executable, "-c", script],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env=environment,
        )
        captured = b""
        try:
            deadline = time.monotonic() + 5
            while b"\x1b[?2004h" not in captured and time.monotonic() < deadline:
                if select.select([master], [], [], 0.1)[0]:
                    captured += os.read(master, 65536)
            self.assertIn(b"\x1b[?2004h", captured)
            os.write(master, data)
            while process.poll() is None and time.monotonic() < deadline:
                if select.select([master], [], [], 0.1)[0]:
                    captured += os.read(master, 65536)
            process.wait(timeout=1)
            while select.select([master], [], [], 0)[0]:
                captured += os.read(master, 65536)
            self.assertIn(b"RESTORED:True", captured)
            self.assertTrue(termios.tcgetattr(slave)[3] & termios.ICANON)
            self.assertIn(b"\x1b[?2004l", captured)
            self.assertEqual(process.returncode, 0, captured.decode(errors="replace"))
            return captured.decode(errors="replace")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            os.close(master)
            os.close(slave)

    def test_typing_arrows_backspace_and_submit(self):
        self.assertIn("RETURN:'hel!o'", self.exercise(b"hello\x1b[D\x7f!\r"))

    def test_submit_keeps_message_in_place_without_printing_it_again(self):
        text = self.exercise(b"synthetic message\r")
        # One displayed message plus the test harness's RETURN value. There
        # must be no separate submitted-message print after the live editor.
        self.assertEqual(text.count("synthetic message"), 2)

    def test_paste_does_not_submit_embedded_newlines(self):
        self.assertIn(
            "RETURN:'hello world'", self.exercise(b"\x1b[200~hello\nworld\x1b[201~\r")
        )

    def test_interrupt_and_eof_restore_terminal(self):
        self.assertIn("STOP:KeyboardInterrupt", self.exercise(b"\x03"))
        self.assertIn("STOP:EOFError", self.exercise(b"\x04"))
