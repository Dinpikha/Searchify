"""Shared report components; semantic styles come from trusted producers only.

Rendering consumes already-redacted report data. It never discovers files, queries
storage or interprets retrieved strings as Rich markup or application instructions.
"""

from searchify.ui import layout, theme

COLORS = theme.REPORT_COLORS


class PathText(str):
    """A display label associated with a sanitized local path, not an executable URI."""

    def __new__(cls, value, target):
        result = super().__new__(cls, str(value))
        result.target = str(target)
        return result


class StatusText(str):
    """A string-compatible, explicitly classified display value, never persisted."""

    def __new__(cls, value, state="info"):
        if value is None:
            value, state = "Unknown", "unknown"
        result = super().__new__(cls, str(value))
        result.state = state if state in COLORS else "info"
        return result


def clean(value, sanitize):
    text = sanitize(value)
    if isinstance(value, PathText):
        return PathText(text, sanitize(value.target))
    return StatusText(text, value.state) if isinstance(value, StatusText) else text


def cell(value):
    """Link absolute/home paths using terminal-native OSC 8, never shell commands.

    Path.as_uri percent-encodes controls/spaces. Rich omits terminal links when
    redirected; visible text and executable command strings stay unchanged.
    """
    import re
    from pathlib import Path

    from rich.text import Text

    text = Text(
        str(value), style=COLORS.get(getattr(value, "state", ""), ""), overflow="fold"
    )
    raw = getattr(value, "target", str(value))
    if raw.startswith(("/", "~/")):
        candidate = raw.split(" · ", 1)[0]
        candidate = re.sub(r":\d+(?:-\d+)?$", "", candidate)
        if not any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in candidate):
            try:
                uri = Path(candidate).expanduser().as_uri()
                text.stylize(
                    "link " + uri,
                    0,
                    len(str(value)) if isinstance(value, PathText) else len(candidate),
                )
            except (ValueError, RuntimeError):
                pass
    return text


def heading(title):
    from rich.text import Text

    return Text(title.upper(), style="bold cyan")


def fields(rows, width):
    """One label width across report sections, with a stacked narrow fallback."""
    from rich.console import Group
    from rich.padding import Padding
    from rich.table import Table
    from rich.text import Text

    if width < 44:
        return Group(
            *(
                Group(
                    Text(key + ":", style=theme.MUTED),
                    Padding(cell(layout.display_value(key, value)), (0, 0, 0, 2)),
                )
                for key, value in rows
            )
        )
    grid = Table.grid(padding=(0, 2), expand=True)
    grid.add_column(width=theme.REPORT_LABEL_WIDTH, style=theme.MUTED, overflow="fold")
    grid.add_column(ratio=1, overflow="fold")
    for key, value in rows:
        shortened = layout.display_value(key, str(value))
        if isinstance(value, StatusText):
            shortened = StatusText(shortened, value.state)
        elif isinstance(value, PathText):
            shortened = PathText(shortened, value.target)
        grid.add_row(Text(key + ":"), cell(shortened))
    return grid


def file_table(
    columns, rows, width, empty_message="No matching files in the returned results."
):
    """Wrap measured cells; preserve column labels in stacked narrow listings."""
    from rich.console import Group
    from rich.table import Table
    from rich.text import Text

    if not rows:
        return Text(empty_message, style="yellow")
    if width < 48:
        parts = []
        for index, row in enumerate(rows):
            if index:
                parts.append(Text(""))
            parts.append(fields(tuple(zip(columns, row)), width))
        return Group(*parts)
    table = Table(
        box=None, expand=True, padding=(0, 1), pad_edge=False, header_style="bold cyan"
    )
    for name in columns:
        if name == "Line":
            table.add_column(Text(name), width=5, no_wrap=True, justify="right")
        elif name == "#":
            table.add_column(Text(name), width=3, no_wrap=True)
        elif "Saved description" in columns and name in ("Filename", "Location"):
            table.add_column(Text(name), overflow="fold", width=max(12, width // 5))
        else:
            table.add_column(
                Text(name),
                overflow="fold",
                ratio=4
                if name in ("Saved description", "Match", "Why it matters")
                else 3
                if name in ("Location", "Folder")
                else 2,
            )
    for row in rows:
        table.add_row(*(cell(value) for value in row))
    return table


def unique_notes(item):
    """Share duplicate prevention between styled and redirected reports."""
    seen = {str(value) for _, values in item.sections for _, value in values}
    notes = []
    for note in item.notes:
        if note and note not in seen:
            seen.add(note)
            notes.append(note)
    return notes


def render(item, console):
    """One structured report, without repeating an already displayed paragraph."""
    from rich.console import Group
    from rich.text import Text

    width = layout.viewport(console).width
    parts = [Text(item.title, style=theme.BRAND)]
    if item.summary:
        parts.append(fields(item.summary, width))
    for title, values in item.sections:
        parts.extend((Text(""), heading(title), fields(values, width)))
    if item.columns:
        parts.extend(
            (
                Text(""),
                heading(item.table_title),
                file_table(
                    item.columns,
                    item.rows[: item.display_limit]
                    if item.display_limit
                    else item.rows,
                    width,
                    empty_message="No matching files in the returned results."
                    if item.table_title == "Files"
                    else "No entries available.",
                ),
            )
        )
        if item.display_limit and len(item.rows) > item.display_limit:
            parts.append(
                Text(
                    f"Showing {item.display_limit} of {len(item.rows)} returned results; /details shows all cached evidence.",
                    style=theme.MUTED,
                )
            )
    if item.paragraph and (
        item.title == "CONTENT REVIEW"
        or not (item.summary or item.sections or item.columns)
    ):
        parts.extend(
            (Text(""), heading("Explanation"), Text(item.paragraph, overflow="fold"))
        )
    notes = unique_notes(item)
    if notes:
        parts.extend((Text(""), heading("What this means")))
        for note in notes:
            parts.append(Text(note, style=theme.MUTED, overflow="fold"))
    if item.next_step:
        parts.extend((Text(""), Text.assemble(("Next: ", "bold cyan"), item.next_step)))
    body = Group(*parts)
    # Chat's render hook supplies this same column. Standalone reports constrain
    # width explicitly, without centering or double-padding live/ordinary output.
    console.print(layout.constrain(body, console))


def plain(item, line):
    """Redirect-friendly structured text: no ANSI, borders or fabricated values."""
    line(item.title)
    for key, value in item.summary:
        line(f"{key}: {value}")
    for title, values in item.sections:
        line("")
        line(title.upper())
        for key, value in values:
            line(f"  {key}: {value}")
    if item.columns:
        line("")
        line(item.table_title.upper())
        line(" | ".join(item.columns))
        for row in item.rows:
            line(" | ".join(row))
        if not item.rows:
            line(
                "No matching files in the returned results."
                if item.table_title == "Files"
                else "No entries available."
            )
    if item.paragraph and (
        item.title == "CONTENT REVIEW"
        or not (item.summary or item.sections or item.columns)
    ):
        line("EXPLANATION")
        line(item.paragraph)
    for note in unique_notes(item):
        line(note)
    if item.next_step:
        line("Next: " + item.next_step)
