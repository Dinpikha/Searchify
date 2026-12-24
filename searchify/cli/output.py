"""
CLI Output Module - Safe Rich Rendering with Redaction

This module provides console output utilities with automatic secret redaction.
It uses Rich for pretty formatting when available, with a plain-text fallback.

Key safety features:
- Automatic redaction of environment variable secrets (TOKEN, PASSWORD, SECRET, KEY, etc.)
- Redaction of common token patterns (JWT, API keys, Supabase secrets)
- Control character sanitization
- Cached Rich console for performance

Used by: All CLI commands for safe output
"""

import os
import re
import sys
from contextlib import contextmanager
from functools import lru_cache

from searchify.ui import layout, theme

_centered = layout.active
WORKSPACE_WIDTH = theme.MAX_WIDTH


def content_width(columns):
    """Keep the chat readable on wide terminals without overflowing narrow ones."""
    return theme.Viewport(columns).width


def prompt_label(value):
    """Align ordinary and hidden prompts using the same active viewport."""
    console = _console() if _centered.get() else None
    margin = layout.viewport(console).left if console else 0
    return " " * margin + value


def prompt(value):
    """Preserve a new request entered at a confirmation instead of swallowing it."""
    answer = input(prompt_label(value))
    from searchify.services.conversation_context import (
        current_context,
        explicit_request,
    )

    context = current_context()
    if (
        context
        and context.pending_confirmation
        and (
            explicit_request(answer)
            or re.match(
                r"^(?:where|what|why|how|show|save|remember)\b",
                answer.strip(),
                re.IGNORECASE,
            )
            or answer.strip().casefold() in ("/exit", "/quit", "exit", "quit")
        )
    ):
        if len(answer) <= 4000:
            context.deferred_request = answer
        return "n"  # Cancel this approval only; the outer loop processes the request.
    return answer


@contextmanager
def centered_workspace():
    """Scope Rich layout to interactive chat, restoring it even on interruption.

    A render hook aligns ordinary reports; live frames use the same layout
    explicitly. Pipes and standalone command output keep their prior margins.
    """
    console = _console() if is_interactive() else None
    if console is None or not console.is_terminal or os.getenv("TERM") == "dumb":
        yield
        return
    from rich.console import Group

    class ColumnHook:
        def process_renderables(self, renderables):
            return [layout.column(Group(*renderables), console)]

    token = _centered.set(True)
    console.push_render_hook(ColumnHook())
    try:
        yield
    finally:
        console.pop_render_hook()
        _centered.reset(token)


def literal(value):
    """
    Sanitize a value for safe display by redacting secrets.

    Redaction rules:
    1. Environment variables matching secret patterns (TOKEN, PASSWORD, SECRET, CREDENTIAL, KEY)
    2. JWT tokens (eyJ...)
    3. API keys (sk-...)
    4. Supabase secrets (sb_secret_)
    5. Control characters replaced with ?

    Args:
        value: Any value to sanitize

    Returns:
        Sanitized string safe for console output
    """
    text = str(value)
    # Redact environment variable values that look like secrets
    for key, secret in os.environ.items():
        if len(secret) >= 4 and re.search(
            r"(TOKEN|PASSWORD|SECRET|CREDENTIAL|(?:^|_)KEY(?:_|$))", key, re.IGNORECASE
        ):
            text = text.replace(secret, "[redacted]")
    # Redact common token patterns
    text = re.sub(
        r"(?:eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)?|sk-[A-Za-z0-9_-]{8,}|sb_secret_[A-Za-z0-9_-]+)",
        "[redacted]",
        text,
    )
    # Replace control characters
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", "?", text)


@lru_cache(maxsize=1)
def _console():
    """
    Get cached Rich console instance.

    Returns:
        Rich Console instance, or None if Rich not available
    """
    try:
        from rich.console import Console
    except ImportError:
        return None
    plain = "NO_COLOR" in os.environ or os.getenv("TERM") == "dumb"
    return Console(no_color=plain, color_system=None if plain else "auto")


def is_interactive():
    """Presentation only; never infer permission to run an operation from a TTY."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def heading(value):
    """A small brand accent, with the same redaction and plain-text fallback."""
    console = _console()
    if console is None:
        line(value)
    else:
        console.print(literal(value), style=theme.BRAND, markup=False, highlight=False)


def notice(kind, value, *, title=None):
    """One compact, labelled state line; plain/piped output keeps its original text."""
    console = _console()
    if console is None or not is_interactive():
        line(value)
        return
    from rich.text import Text

    label = title or theme.LABELS.get(kind, "Info")
    console.print(
        Text.assemble(
            (literal(label) + " · ", "bold " + theme.TONES.get(kind, theme.ACCENT)),
            literal(value),
        ),
        highlight=False,
    )


def line(value=""):
    """
    Print a line with automatic secret redaction.

    Args:
        value: String to print (newlines supported)
    """
    text = "\n".join(literal(part) for part in str(value).split("\n"))
    console = _console()
    if console is None:
        print(text)
    else:
        console.print(
            text, markup=False, highlight=False, soft_wrap=not is_interactive()
        )


def table(title, columns, rows):
    """
    Print a table with automatic secret redaction.

    Falls back to plain text if Rich is unavailable.

    Args:
        title: Table title
        columns: List of column headers
        rows: List of row tuples/lists
    """
    console = _console()
    if console is None:
        line(title)
        line(" | ".join(columns))
        for row in rows:
            line(" | ".join(str(value) for value in row))
        return
    from rich.console import Group
    from rich.text import Text

    from searchify.ui import layout
    from searchify.ui.reporting import file_table

    width = layout.viewport(console).width
    data = tuple(tuple(literal(value) for value in row) for row in rows)
    console.print(
        layout.constrain(
            Group(
                Text(literal(title), style=theme.BRAND),
                file_table(tuple(literal(value) for value in columns), data, width),
            ),
            console,
        )
    )
