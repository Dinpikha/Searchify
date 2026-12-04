"""Compact terminal reports and truthful transient progress; no backend behavior."""

import os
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
    text = item.paragraph or " ".join(f"{key}: {value}." for key, value in item.summary)
    if not item.paragraph:
        if item.rows:
            evidence = [
                " · ".join(short(value, 90) for value in row) for row in item.rows[:5]
            ]
            text += " Results: " + "; ".join(evidence) + "."
            if len(item.rows) > 5:
                text += f" These are the first 5 of {len(item.rows)} displayed results; use /details for more."
        text += " " + " ".join(item.notes[:3])
    output.line(text.strip() or "This result has no descriptive information available.")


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
):
    """Render already-computed facts. Rich text never interprets user markup."""
    from searchify.cli.conversation import FileReference

    clean = output.literal
    item = Report(
        clean(title),
        tuple((clean(k), clean(v)) for k, v in summary),
        tuple(clean(c) for c in columns),
        tuple(tuple(clean(v) for v in row) for row in rows),
        tuple(tuple(clean(v) for v in group) for group in details),
        tuple(clean(note) for note in notes),
        tuple(clean(value) for value in extra_details),
        clean(next_step) if next_step else None,
        tuple(
            FileReference(
                clean(ref.path),
                clean(ref.kind),
                tuple(clean(value)[:1000] for value in ref.evidence[:6]),
            )
            for ref in references[:50]
        ),
        clean(paragraph) if paragraph else None,
        tuple((clean(key), clean(value)) for key, value in coverage[:12]),
    )
    if remember and output.is_interactive():
        _recent.set(item)
    style = _response_format.get()
    if style == "conversation" and item.title in (
        "SEARCH RESULTS",
        "SEARCH · SETUP NEEDED",
    ):
        from searchify.cli.search_answers import show

        show(item)
        return
    if style == "paragraph":
        show_paragraph(item)
        return
    if style == "bullets":
        for key, value in item.summary:
            output.line(f"- {key}: {value}")
        for row in item.rows:
            output.line("- " + " · ".join(row))
        for note in item.notes:
            output.line("- " + note)
        return
    console = output._console()
    if console is None:
        output.heading(item.title)
        for key, value in item.summary:
            output.line(f"{key}: {value}")
        if item.columns:
            output.line(" | ".join(item.columns))
        for row in item.rows:
            output.line(" | ".join(row))
        for note in item.notes:
            output.line(note)
        if item.next_step:
            output.line("Next: " + item.next_step)
        return
    from rich import box
    from rich.console import Group
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text

    parts = [Text.assemble((key + ": ", "dim"), value) for key, value in item.summary]
    if item.rows:
        if console.width < 60:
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
    parts.extend(Text(note, style="dim", overflow="fold") for note in item.notes)
    if item.next_step:
        parts.append(Text.assemble(("Next: ", "bold cyan"), item.next_step))
    console.print(
        Panel(
            Group(*parts),
            title=Text(item.title, style="bold"),
            title_align="left",
            border_style="magenta",
            padding=(0, 1),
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
    output.heading(item.title + " · DETAILS")
    if not item.details:
        output.line("All available information is already shown in the report.")
    for index in indexes:
        for value in item.details[index]:
            output.line(value)
    for value in (*item.notes, *item.extra_details):
        output.line(value)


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
    from rich.progress import Progress, SpinnerColumn, TextColumn, TimeElapsedColumn

    with Progress(
        SpinnerColumn(style="magenta"),
        TextColumn("{task.description}", markup=False),
        TimeElapsedColumn(),
        console=console,
        transient=True,
        refresh_per_second=6,
    ) as progress:
        task = progress.add_task(output.literal(label), total=None)
        yield Activity(label, progress, task)
