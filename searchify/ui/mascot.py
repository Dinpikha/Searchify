# Rich terminal branding used by sync and summarize before progress output.
# Artwork is loaded relative to this package so installed CLI entry points do
# not depend on the current working directory. This module has no input controls.

from pathlib import Path

from searchify.cli.output import heading, is_interactive, line

ASSET_DIR = Path(__file__).parent
MASCOT_FILE = ASSET_DIR / "searchify_mascot.ansi"


def render_mascot():
    """Compact companion mark; keep the original artwork as a packaged asset."""
    line("(=^.^=)  SEARCHIFY")


# Routine commands must preserve scrollback and stay quiet in pipes.
def show_banner():
    if is_interactive():
        heading("SEARCHIFY")


if __name__ == "__main__":
    show_banner()
