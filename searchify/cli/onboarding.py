"""Small, explicit setup workflows using the existing folder registration handler."""

import shlex
import sys
from pathlib import Path
from types import SimpleNamespace

from searchify.cli.output import heading, is_interactive, line
from searchify.cli.output import prompt as read_prompt

GUIDES = {
    "setup": (
        "GET STARTED",
        "Searchify helps you find files by name or by what they describe.",
        "",
        "1. Add a folder (or run searchify getting-started --interactive):",
        "   searchify dirs add ~/Documents --ai local-only",
        "2. Build a local file list — no AI or database connection needed:",
        "   searchify index",
        '   searchify search "invoice"',
        "3. For sync and search by meaning, check your connections:",
        "   searchify getting-started --topic providers",
        "   searchify doctor",
        "4. Preview, then run your first sync:",
        "   searchify sync --dry-run",
        "   searchify sync",
        "5. Check progress and try a search:",
        "   searchify status",
        '   searchify search "billing calculations" --semantic',
        "",
        "Need help? searchify help COMMAND  |  Privacy: searchify getting-started --topic privacy",
    ),
    "privacy": (
        "YOUR PRIVACY",
        "AI runs locally with Ollama by default. Cloud AI needs explicit opt-in.",
        "A folder marked local-only keeps its AI processing local, even when cloud AI is enabled.",
        "This restriction also applies to nested registered folders.",
        "Sync separately sends file metadata, descriptions and search vectors to your configured database service.",
        "Local-only does not disable that synchronization.",
        "",
        "Inspect:   searchify dirs show ~/Documents",
        "Protect:   searchify dirs configure ~/Documents --ai local-only",
        "Pause sync: searchify dirs configure ~/Documents --sync off",
        "Check:     searchify doctor --offline",
    ),
    "providers": (
        "PREPARE YOUR CONNECTIONS",
        "Filename search works locally: add a folder, then run searchify index.",
        "Sync and search by meaning also need these existing connections:",
        "",
        "1. Local AI: start Ollama and install your configured models.",
        "   Defaults: qwen2.5-coder:7b and embeddinggemma-2:270m",
        "   Existing settings: OLLAMA_HOST, SUMMARY_MODEL, EMBEDDING_MODEL",
        "2. Database service: configure SUPABASE_URL and SUPABASE_KEY using the README setup guide.",
        "   The first sync may ask you to sign in; sessions use the secure keyring.",
        "3. Check readiness: searchify doctor",
        "",
        "Optional cloud summaries: explicitly set SEARCHIFY_CLOUD_AI_ENABLED=true and",
        "SEARCHIFY_SUMMARY_PROVIDER=openai. Supply SEARCHIFY_OPENAI_API_KEY through your secret manager.",
        "Do not paste credentials into commands or share their values. No settings are changed by this guide.",
        "",
        "Next: searchify sync --dry-run",
    ),
}


def _confirm(prompt, default=False):
    while True:
        answer = read_prompt(prompt).strip().lower()
        if not answer:
            return default
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        line("Please enter y or n, or press Enter for the default.")


def run(args):
    if not args.interactive:
        rows = GUIDES[args.topic]
        heading(rows[0])
        for row in rows[1:]:
            line(row)
        return 0
    if getattr(args, "topic", "setup") != "setup":
        print(
            "Use --interactive for folder setup, or --topic privacy/providers for a read-only guide.",
            file=sys.stderr,
        )
        return 2
    if not is_interactive():
        print(
            "Guided setup needs an interactive terminal. Run searchify getting-started for copyable commands.",
            file=sys.stderr,
        )
        return 2
    heading("LET’S ADD A FOLDER")
    line("You choose the folder. No indexing or sync starts during this walkthrough.")
    try:
        raw = read_prompt("Folder path (Enter to cancel): ").strip()
        if not raw:
            line("Cancelled. You can return with searchify getting-started.")
            return 0
        path = Path(raw).expanduser()
        if not path.is_dir():
            # Accept a quoted or drag-and-drop shell path without executing it.
            try:
                parts = shlex.split(raw)
            except ValueError:
                parts = []
            if len(parts) == 1:
                path = Path(parts[0]).expanduser()
        if not path.is_dir():
            line(
                "That folder could not be found. Check the path and try searchify getting-started --interactive again."
            )
            return 1
        local = _confirm("Keep this folder’s AI processing local? [Y/n] ", default=True)
        ai = "local-only" if local else "inherit"
        line("Command: searchify dirs add " + shlex.quote(str(path)) + " --ai " + ai)
        if not local:
            line(
                "Inherit uses your existing global AI policy, including cloud AI if enabled."
            )
        if not _confirm("Add this folder? [y/N] "):
            line("Cancelled. No folder was added.")
            return 0
    except EOFError:
        line("Cancelled. No folder was added.")
        return 0
    from searchify.cli.directories import add

    return add(SimpleNamespace(directory=str(path), profile="source", ai=ai))
