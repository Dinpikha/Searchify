"""Reusable Rich layout shared by static output, live progress and chat input."""

from contextvars import ContextVar
from pathlib import Path

from searchify.ui import theme

active = ContextVar("searchify_centered_workspace", default=False)


def viewport(console):
    return theme.Viewport(console.width, centered=active.get())


def column(renderable, console, *, centered=None):
    """Constrain live content explicitly: Rich appends live output after print hooks."""
    from rich.padding import Padding

    enabled = active.get() if centered is None else centered
    size = theme.Viewport(console.width, centered=enabled)
    return Padding(renderable, (0, size.right, 0, size.left)) if enabled else renderable


def display_value(label, value):
    """Shorten only a displayed home prefix, retaining full report/argv values."""
    if label.casefold() in {
        "folder",
        "directory",
        "location",
        "current folder",
        "registered root",
    }:
        home = str(Path.home())
        if value.startswith(home + "/"):
            return "~" + value[len(home) :]
    return value


def fields(rows, width):
    """Use consistent label columns, stacking values on genuinely narrow displays."""
    from rich.console import Group
    from rich.padding import Padding
    from rich.table import Table
    from rich.text import Text

    if width < 44:
        parts = []
        for key, value in rows:
            parts.extend(
                (
                    Text(key + ":", style="bold"),
                    Padding(
                        Text(display_value(key, value), overflow="fold"), (0, 0, 0, 2)
                    ),
                )
            )
        return Group(*parts)
    label_width = min(
        18, max(10, max((Text(key + ":").cell_len for key, _ in rows), default=10))
    )
    grid = Table.grid(padding=(0, 2), expand=True)
    grid.add_column(width=label_width, style=theme.MUTED, overflow="fold")
    grid.add_column(ratio=1, overflow="fold")
    for key, value in rows:
        grid.add_row(
            Text(key + ":"),
            Text(
                display_value(key, value),
                overflow="fold",
                style=theme.MUTED if key.casefold() == "command" else "",
            ),
        )
    return grid


def constrain(renderable, console):
    """Use the shared width outside chat; the chat hook already owns its margins."""
    if active.get():
        return renderable
    from rich.padding import Padding

    return Padding(
        renderable, (0, max(0, console.width - viewport(console).width), 0, 0)
    )
