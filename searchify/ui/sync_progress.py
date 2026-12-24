"""One responsive sync area and cautious estimates from observed file timings."""

import math
from contextlib import contextmanager
from statistics import mean, pstdev

from searchify.ui import layout, theme

STAGES = {
    "scanning": "Scanning · finding eligible files",
    "reconciliation": "Comparing and updating cloud metadata",
    "extraction": "Reading approved local files",
    "summarization": "Generating summaries",
    "embedding": "Generating search vectors",
    "persistence": "Saving derived records · Supabase",
    "verification": "Checking source identity and completion",
}


def estimate(durations, remaining):
    """Wait for five samples; suppress unstable/heterogeneous estimates.

    An EWMA reduces short-term swings. This estimates file throughput, not model
    tokens or bytes: extraction size is not a reliable predictor of inference time.
    """
    if remaining is None:
        return "Calculating…"
    if remaining == 0:
        return "No work remaining"
    samples = [value for value in durations if math.isfinite(value) and value > 0]
    if len(samples) < 5:
        return "Calculating…"
    if pstdev(samples) / mean(samples) > 0.8:
        return "Time remaining uncertain"
    smoothed = samples[0]
    for value in samples[1:]:
        smoothed = 0.25 * value + 0.75 * smoothed
    seconds = smoothed * remaining
    if seconds < 60:
        return "About a minute or less"
    minutes = max(1, round(seconds / 60))
    if minutes < 60:
        return f"About {minutes} minute{'s' if minutes != 1 else ''}"
    hours = max(1, round(minutes / 60))
    return f"About {hours} hour{'s' if hours != 1 else ''}"


def render(display, console):
    # Rich's refresh thread must observe one counter/timing snapshot.
    with display.lock:
        return _render(display, console)


def _render(display, console):
    from rich.console import Group
    from rich.progress_bar import ProgressBar
    from rich.text import Text

    from searchify.cli.output import literal

    width = layout.viewport(console).width if display.centered else console.width
    rows = (
        ("Stage", STAGES.get(display.stage, "Preparing synchronization")),
        (
            "Progress",
            f"{display.queue_done} / {display.queue_total} files"
            if display.queue_total is not None
            else "Discovering work…",
        ),
        ("Current", literal(display.current_file or "—")),
        ("Completed", str(display.completed)),
        ("Failed", str(display.failed)),
        ("Skipped", str(display.skipped)),
        ("Approx. remaining", display._eta()),
    )
    items = [Text("SYNCING", style=theme.BRAND)]
    if display.queue_total:
        items.append(
            ProgressBar(
                total=display.queue_total,
                completed=display.queue_done,
                complete_style=theme.ACCENT,
                finished_style=theme.ACCENT,
            )
        )
    items.append(layout.fields(rows, width))
    return layout.column(Group(*items), console, centered=display.centered)


@contextmanager
def live(display):
    """Keep terminal progress transient; plain output uses start/final summaries."""
    from searchify.cli import output

    console = output._console() if display.interactive else None
    if (
        display.verbose
        or console is None
        or not console.is_terminal
        or console.is_dumb_terminal
        or console.no_color
    ):
        if display.interactive and not display.verbose:
            output.line("Working on approved files…")
        yield
        return
    from rich.live import Live

    display.centered = layout.active.get()
    with Live(
        console=console,
        get_renderable=lambda: render(display, console),
        transient=True,
        refresh_per_second=4,
    ):
        yield
