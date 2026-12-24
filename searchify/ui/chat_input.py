"""A small wrapping Rich input field; native input remains the portable fallback.

The editor only returns text. It cannot plan, approve or execute anything. History
is in-memory/session-only, and credential prompts always use their separate secure
input path. POSIX terminal attributes are restored on submit, EOF and interruption.
"""

import codecs
import os
import re
import select
import sys
import time
import unicodedata
from contextvars import ContextVar
from dataclasses import dataclass

from searchify.ui import layout, theme

_history = ContextVar("searchify_input_history", default=())


def clear_history():
    _history.set(())


@dataclass
class Editor:
    text: str = ""
    cursor: int = 0
    history: tuple = ()
    history_index: int | None = None
    draft: str = ""
    pasting: bool = False

    def insert(self, text):
        self.text = self.text[: self.cursor] + text + self.text[self.cursor :]
        self.cursor += len(text)

    def key(self, key):
        """Apply editing only; Enter submits, Ctrl-D/EOF and Ctrl-C retain their meaning."""
        if key == "\x1b[201~":
            self.pasting = False
            return False
        if self.pasting:
            self.insert(
                " "
                if key in ("\r", "\n", "\t")
                else key
                if len(key) == 1 and key.isprintable()
                else ""
            )
        elif key == "\x1b[200~":
            self.pasting = True
        elif key in ("\r", "\n"):
            return True
        elif key == "\x03":
            raise KeyboardInterrupt
        elif key == "\x04":
            if not self.text:
                raise EOFError
            self.text = self.text[: self.cursor] + self.text[self.cursor + 1 :]
        elif key in ("\x7f", "\b"):
            start = max(0, self.cursor - 1)
            while start > 0 and unicodedata.combining(self.text[start]):
                start -= 1
            self.text = self.text[:start] + self.text[self.cursor :]
            self.cursor = start
        elif key in ("\x01", "\x1b[H", "\x1bOH", "\x1b[1~", "\x1b[7~"):
            self.cursor = 0
        elif key in ("\x05", "\x1b[F", "\x1bOF", "\x1b[4~", "\x1b[8~"):
            self.cursor = len(self.text)
        elif key in ("\x1b[D", "\x1bOD"):
            self.cursor = max(0, self.cursor - 1)
            while self.cursor > 0 and unicodedata.combining(self.text[self.cursor]):
                self.cursor -= 1
        elif key in ("\x1b[C", "\x1bOC"):
            self.cursor = min(len(self.text), self.cursor + 1)
            while self.cursor < len(self.text) and unicodedata.combining(
                self.text[self.cursor]
            ):
                self.cursor += 1
        elif key == "\x1b[3~":
            self.text = self.text[: self.cursor] + self.text[self.cursor + 1 :]
        elif key == "\x15":
            self.text, self.cursor = self.text[self.cursor :], 0
        elif key == "\x0b":
            self.text = self.text[: self.cursor]
        elif key in ("\x17", "\x1bb", "\x1b[1;5D"):
            word = re.search(r"\S+\s*$", self.text[: self.cursor])
            start = word.start() if word else 0
            if key == "\x17":
                self.text = self.text[:start] + self.text[self.cursor :]
            self.cursor = start
        elif key in ("\x1bf", "\x1b[1;5C"):
            word = re.match(r"\s*\S+", self.text[self.cursor :])
            self.cursor += len(word[0]) if word else 0
        elif key in ("\x1b[A", "\x1b[B", "\x10", "\x0e") and self.history:
            if self.history_index is None:
                self.draft = self.text
                self.history_index = len(self.history)
            delta = -1 if key in ("\x1b[A", "\x10") else 1
            self.history_index = min(
                len(self.history), max(0, self.history_index + delta)
            )
            self.text = (
                self.draft
                if self.history_index == len(self.history)
                else self.history[self.history_index]
            )
            self.cursor = len(self.text)
        elif len(key) == 1 and key.isprintable():
            self.insert(key)
        return False


def keys(data):
    """Keep partial escape sequences buffered across OS reads and pasted packets."""
    tokens = []
    while data:
        if data[0] != "\x1b":
            tokens.append(data[0])
            data = data[1:]
            continue
        if len(data) == 1:
            break
        if data[1] == "[":
            match = re.match(r"\x1b\[[0-9;?]*[A-Za-z~]", data)
            if match is None and len(data) < 32:
                break
            token = match[0] if match else data[:2]
        elif data[1] == "O" and len(data) < 3:
            break
        else:
            token = data[:3] if data[1] == "O" else data[:2]
        tokens.append(token)
        data = data[len(token) :]
    return tokens, data


def field(editor, console, *, editing=True):
    """Wrap by visible cells, retain hanging indentation and keep the caret visible."""
    from rich.console import Group
    from rich.text import Text

    from searchify.cli.output import literal

    width = layout.viewport(console).width if layout.active.get() else console.width
    display = literal(editor.text)
    text = Text(display, overflow="fold")
    if editing:
        cursor = min(len(display), len(literal(editor.text[: editor.cursor])))
        if cursor == len(display):
            text.append(" ")
        text.stylize("reverse", cursor, cursor + 1)
    lines = list(text.wrap(console, max(1, width - 2))) or [Text()]
    parts = []
    if editing:
        caret = next(
            (
                i
                for i, line in enumerate(lines)
                if any(span.style == "reverse" for span in line.spans)
            ),
            len(lines) - 1,
        )
        visible = max(1, min(8, console.height - 2))
        start = max(0, caret - visible + 1)
        if start:
            parts.append(Text("  … earlier text", style=theme.MUTED))
        lines = lines[start : start + visible]
    for index, line in enumerate(lines):
        parts.append(Text.assemble(("› " if index == 0 else "  ", theme.BRAND), line))
    return Group(*parts)


def read_line():
    """Read a responsive field on POSIX TTYs, retaining native editing elsewhere."""
    from searchify.cli import output

    console = output._console()
    if (
        os.name != "posix"
        or not output.is_interactive()
        or console is None
        or not console.is_terminal
        or "NO_COLOR" in os.environ
        or os.getenv("TERM") == "dumb"
    ):
        return output.prompt("searchify> " if os.getenv("TERM") == "dumb" else "› ")
    import termios

    from rich.live import Live

    try:
        descriptor = sys.stdin.fileno()
        original = termios.tcgetattr(descriptor)
        raw = copy_attributes(original)
        raw[3] &= ~(termios.ICANON | termios.ECHO | termios.ISIG)
        raw[6][termios.VMIN], raw[6][termios.VTIME] = 1, 0
        termios.tcsetattr(descriptor, termios.TCSANOW, raw)
    except (AttributeError, OSError, ValueError, termios.error):
        return output.prompt("› ")

    editor = Editor(history=_history.get())
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    pending, pending_since = "", 0.0
    try:
        console.file.write("\x1b[?2004h")
        console.file.flush()
        with Live(
            layout.column(field(editor, console), console),
            console=console,
            transient=True,
            auto_refresh=False,
        ) as live:
            previous_width = console.width
            done = False
            while not done:
                if console.width != previous_width:
                    previous_width = console.width
                    live.update(
                        layout.column(field(editor, console), console), refresh=True
                    )
                try:
                    ready, _, _ = select.select([descriptor], [], [], 0.1)
                except InterruptedError:
                    continue
                if not ready:
                    if pending == "\x1b" and time.monotonic() - pending_since > 0.1:
                        raise KeyboardInterrupt
                    continue
                data = os.read(descriptor, 4096)
                if not data:
                    raise EOFError
                tokens, pending = keys(pending + decoder.decode(data))
                pending_since = time.monotonic()
                for token in tokens:
                    if editor.key(token):
                        done = True
                        break
                if done:
                    # Commit the existing input in place instead of clearing it
                    # and printing the submitted message a second time.
                    live.update(
                        layout.column(field(editor, console, editing=False), console)
                    )
                    live.transient = False
                else:
                    live.update(
                        layout.column(field(editor, console), console), refresh=True
                    )
    finally:
        try:
            termios.tcsetattr(descriptor, termios.TCSANOW, original)
        finally:
            console.file.write("\x1b[?2004l")
            console.file.flush()
    if (
        editor.text.strip()
        and len(editor.text) <= 4000
        and output.literal(editor.text) == editor.text
    ):
        history = _history.get()
        if not history or editor.text != history[-1]:
            _history.set((*history, editor.text)[-20:])
    return editor.text


def copy_attributes(attributes):
    """The termios control-character array is mutable; preserve it for restoration."""
    return [*attributes[:6], list(attributes[6])]
