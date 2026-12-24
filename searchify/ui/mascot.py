# Rich terminal branding used by sync and summarize before progress output.
# Artwork is loaded relative to this package so installed CLI entry points do
# not depend on the current working directory. This module has no input controls.

import os
import shutil
from pathlib import Path

from searchify.cli.output import heading, is_interactive, line

ASSET_DIR = Path(__file__).parent
MASCOT_FILE = ASSET_DIR / "searchify_mascot.ansi"


def render_mascot():
    """Show the packaged mascot at chat startup, with a compact plain fallback."""
    if not is_interactive():
        return
    if (
        "NO_COLOR" in os.environ
        or os.getenv("TERM") == "dumb"
        or shutil.get_terminal_size((80, 24)).columns < 42
    ):
        line("(=^.^=)")
        return
    try:
        from rich.text import Text

        from searchify.cli.output import _console

        console = _console()
        if console is not None:
            # Only the bundled, trusted artwork may supply terminal styling.
            from rich.align import Align

            art = Text.from_ansi(MASCOT_FILE.read_text(encoding="utf-8"))
            console.print(Align.center(art), highlight=False)
            return
    except (ImportError, OSError, UnicodeError):
        pass
    line("(=^.^=)")


def show_banner():
    """Routine commands must preserve scrollback and stay quiet in pipes."""
    if is_interactive():
        heading("SEARCHIFY")


if __name__ == "__main__":
    show_banner()
