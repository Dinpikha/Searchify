"""Compact terminal reports and truthful transient progress; no backend behavior."""

import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from searchify.cli import output


@dataclass(frozen=True)
class Report:
    title: str
    summary: tuple
    columns: tuple
    rows: tuple
    details: tuple
    notes: tuple
    extra_details: tuple
    next_step: str | None
    references: tuple = ()
    paragraph: str | None = None
    coverage: tuple = ()
    sections: tuple = ()
    tone: str = "info"
    compact: bool = False
    display_limit: int | None = 20
    table_title: str = "Files"


_response_format = ContextVar("searchify_response_format", default="auto")


@contextmanager
def response_format(style):
    token = _response_format.set(style)
    try:
        yield
    finally:
        _response_format.reset(token)


def show_paragraph(item):
    """Only facts computed by the report producer; never model prose."""
    show_cached(item, "auto")


def show_cached(item, style):
    with response_format(style):
        report(
            item.title,
            summary=item.summary,
            columns=item.columns,
            rows=item.rows,
            details=item.details,
            notes=item.notes,
            extra_details=item.extra_details,
            next_step=item.next_step,
            references=item.references,
            paragraph=item.paragraph,
            coverage=item.coverage,
            sections=item.sections,
            tone=item.tone,
            compact=item.compact,
            display_limit=item.display_limit,
            table_title=item.table_title,
            remember=False,
        )


_recent = ContextVar("searchify_recent_report", default=None)


def latest_report():
    return _recent.get()


def clear_report():
    _recent.set(None)


def short(value, limit=110):
    text = " ".join(output.literal(value).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def compact_path(value, limit=40):
    """Abbreviate display paths explicitly; full paths remain in result details."""
    text = output.literal(value)
    home = str(Path.home())
    if text.startswith(home + os.sep):
        text = "~" + text[len(home) :]
    if len(text) > limit:
        parts = Path(text).parts
        tail = parts[-1]
        for part in reversed(parts[:-1]):
            candidate = part + "/" + tail
            if len(candidate) + 2 > limit:
                break
            tail = candidate
        text = "…/" + tail if len(tail) + 2 <= limit else "…" + tail[-(limit - 1) :]
    return text


def report(
    title,
    *,
    summary=(),
    columns=(),
    rows=(),
    details=(),
    notes=(),
    extra_details=(),
    references=(),
    next_step=None,
    remember=True,
    paragraph=None,
    coverage=(),
    sections=(),
    tone="info",
    compact=False,
    display_limit=20,
    table_title="Files",
):
    """Render already-computed facts. Rich text never interprets user markup."""
    from searchify.cli.conversation import FileReference
    from searchify.ui.reporting import clean as clean_value

    rows = tuple(rows)
    details = tuple(details)

    def clean(value):
        return clean_value(value, output.literal)

    item = Report(
        clean(title),
        tuple((clean(k), clean(v)) for k, v in summary),
        tuple(clean(c) for c in columns),
        tuple(tuple(clean(v) for v in row) for row in rows),
        tuple(tuple(clean(v) for v in group) for group in (details or rows)),
        tuple(clean(note) for note in notes),
        tuple(clean(value) for value in extra_details),
        clean(next_step) if next_step else None,
        tuple(
            FileReference(
                clean(ref.path),
                clean(ref.kind),
                tuple(clean(value)[:1000] for value in ref.evidence[:6]),
                ref.review,
                ref.content_hash
                if ref.content_hash and re.fullmatch(r"[a-f0-9]{64}", ref.content_hash)
                else None,
            )
            for ref in references[:50]
        ),
        clean(paragraph) if paragraph else None,
        tuple((clean(key), clean(value)) for key, value in coverage[:12]),
        tuple(
            (clean(title), tuple((clean(key), clean(value)) for key, value in values))
            for title, values in sections
        ),
        tone if tone in ("info", "success", "warning", "error") else "info",
        compact,
        display_limit,
        clean(table_title),
    )
    if item.title in ("SEARCH RESULTS", "SEARCH · SETUP NEEDED", "DOCUMENTATION FILES"):
        from searchify.cli.search_answers import structured

        item = structured(item)
    if remember and output.is_interactive():
        _recent.set(item)
    console = output._console()
    if not item.title.startswith("PLAN"):
        from searchify.ui.reporting import plain, render

        if console is None or not output.is_interactive():
            plain(item, output.line)
        else:
            render(item, console)
        return
    if console is None:
        from searchify.ui.reporting import plain

        plain(item, output.line)
        return
    from rich import box
    from rich.console import Group
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text

    from searchify.ui import layout, theme

    width = (
        output.content_width(console.width)
        if output.is_interactive()
        else console.width
    )
    parts = (
        ([layout.fields(item.summary, max(1, width - 4))] if item.summary else [])
        if output.is_interactive()
        else [Text.assemble((key + ": ", "dim"), value) for key, value in item.summary]
    )
    if item.rows and (not item.sections or item.compact):
        if width < 60:
            for row in item.rows:
                parts.append(Text(" · ".join(row), overflow="fold"))
        else:
            table = Table(
                box=box.SIMPLE_HEAD,
                expand=True,
                padding=(0, 1),
                header_style="bold cyan",
            )
            for index, column in enumerate(item.columns):
                if column == "#":
                    table.add_column(
                        Text(column), width=3, no_wrap=True, justify="right"
                    )
                else:
                    table.add_column(
                        Text(column),
                        overflow="fold",
                        ratio=2 if column in ("File", "Name", "Check") else 3,
                    )
            for row in item.rows:
                table.add_row(*(Text(value, overflow="fold") for value in row))
            parts.append(table)
    for section_title, values in () if item.compact else item.sections:
        parts.append(Text("\n" + section_title, style="bold cyan"))
        if output.is_interactive():
            parts.append(layout.fields(values, max(1, width - 4)))
        elif width < 60:
            for key, value in values:
                parts.append(Text.assemble((key + ": ", "bold"), value))
        else:
            grid = Table.grid(padding=(0, 2), expand=True)
            grid.add_column(style="dim", ratio=1, overflow="fold")
            grid.add_column(ratio=3, overflow="fold")
            for key, value in values:
                grid.add_row(Text(key), Text(value, overflow="fold"))
            parts.append(grid)
    parts.extend(Text(note, style="dim", overflow="fold") for note in item.notes)
    if item.next_step:
        parts.append(Text.assemble(("Next: ", "bold cyan"), item.next_step))
    console.print(
        Panel(
            Group(*parts),
            title=Text(item.title, style=theme.BRAND),
            box=box.ROUNDED,
            title_align="left",
            border_style={
                "info": "cyan",
                "success": "green",
                "warning": "yellow",
                "error": "red",
            }[item.tone],
            padding=theme.PANEL_PADDING,
            expand=True,
        )
    )


def show_details(selection=None):
    item = _recent.get()
    if item is None:
        output.line(
            "No report yet. Search for files or ask which files here matter most."
        )
        return
    if selection is not None and (
        not selection.isdecimal() or not 1 <= int(selection) <= len(item.details)
    ):
        output.line(
            "Choose a result number from the latest report, or type /details for all evidence."
        )
        return
    indexes = [int(selection) - 1] if selection else range(len(item.details))
    rows = []
    for index in indexes:
        group = item.details[index]
        for number, value in enumerate(group):
            rows.append((str(index + 1) if number == 0 else "", value))
    rows.extend(("Additional", value) for value in item.extra_details)
    report(
        item.title + " · DETAILS",
        sections=item.sections if not selection else (),
        columns=("Item", "Evidence"),
        table_title="Evidence",
        rows=rows,
        notes=item.notes,
        display_limit=None,
        remember=False,
    )


def error(title, reason, recovery=None):
    """One redacted operation error, with recovery beside its cause."""
    from searchify.ui.reporting import StatusText

    report(
        title,
        summary=(("Result", StatusText("Failed", "failed")), ("Reason", reason)),
        next_step=recovery,
        tone="error",
        remember=False,
    )


class Activity:
    def __init__(self, label, progress=None, task=None):
        self.label = label
        self.progress = progress
        self.task = task

    def update(self, current=None, total=None, label=None):
        text = output.literal(label or self.label)
        if current is not None and total is not None:
            text += f" · {current}/{total} checked"
        if self.progress is not None:
            self.progress.update(self.task, description=text)


@contextmanager
def activity(label):
    """Only a real TTY animates. Never show invented percentages or clear scrollback."""
    console = output._console() if output.is_interactive() else None
    animated = (
        console is not None
        and console.is_terminal
        and "NO_COLOR" not in os.environ
        and os.getenv("TERM") != "dumb"
    )
    if not animated:
        if output.is_interactive():
            output.line(output.literal(label) + "…")
        yield Activity(label)
        return
    from rich.live import Live
    from rich.progress import Progress, SpinnerColumn, TextColumn, TimeElapsedColumn

    from searchify.ui import layout, theme

    progress = Progress(
        SpinnerColumn(style=theme.ACCENT),
        TextColumn("{task.description}", markup=False),
        TimeElapsedColumn(),
        console=console,
        auto_refresh=False,
    )
    task = progress.add_task(output.literal(label), total=None)
    # Live appends frames after ordinary print hooks. Its public callback keeps
    # progress in the same responsive column without altering cursor controls.
    # Rich refreshes on a worker thread, where ContextVar state is not inherited.
    # Capture the layout choice; calculate terminal width anew for each frame.
    centered = layout.active.get()
    with Live(
        console=console,
        get_renderable=lambda: layout.column(
            progress.get_renderable(), console, centered=centered
        ),
        transient=True,
        refresh_per_second=6,
    ):
        yield Activity(label, progress, task)
