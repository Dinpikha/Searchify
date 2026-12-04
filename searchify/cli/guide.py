"""Static command guidance; safe without AI, SDK, configuration or Rich imports."""

import argparse
import difflib
import shutil
import textwrap

GROUPS = (
    (
        "START HERE",
        (
            ("chat", "Open the local assistant; approve each command"),
            ("getting-started", "Setup guide; add --interactive for a walkthrough"),
        ),
    ),
    (
        "SEARCH",
        (("search QUERY", "Find filenames; add --semantic to search by meaning"),),
    ),
    (
        "WORKSPACE",
        (
            (
                "importance [PATH]",
                "Approve a source review; see ranked files and evidence",
            ),
            ("inspect [PATH]", "See folder entries; defaults to your current folder"),
            (
                "locate NAME",
                "Find folders locally; use --root PATH to narrow the search",
            ),
            ("dirs", "List folders; use dirs add PATH to register one"),
            ("status", "Check indexing and workspace details"),
            ("index", "Refresh the local file list without AI"),
            ("add PATH", "Compatibility alias for folder registration"),
        ),
    ),
    (
        "MAINTENANCE",
        (
            ("sync", "Process folders; use --dry-run to preview"),
            ("report", "Inspect results; use --history for past runs"),
            ("summarize", "Process pending file descriptions"),
            ("review", "Review clutter and duplicate candidates"),
            ("organize", "Propose an organization plan; never move files"),
        ),
    ),
    (
        "PRIVACY & HELP",
        (
            ("doctor", "Check providers and configuration; --offline skips probes"),
            ("help COMMAND", "Options and examples; try help dirs configure"),
        ),
    ),
)

EXAMPLES = {
    (
        "importance",
    ): "searchify importance\nsearchify importance ~/Projects/example --limit 5\nsearchify importance --details\n\nReading source files requires approval. Static, local review; no files are changed.",
    ("inspect",): "searchify inspect\nsearchify inspect ~/Documents --limit 20",
    (
        "locate",
    ): "searchify locate Searchify\nsearchify locate projects --root ~/Documents --depth 3",
    (
        "chat",
    ): "searchify\nsearchify chat\nsearchify chat --list\nsearchify chat --resume CHAT_ID\nsearchify chat --fresh\n\nAsk a question or describe a task. Review each plan, then approve or cancel.\nUse /details for previous results; explicit sequences allow up to three approved commands.",
    ("status",): "searchify status\nsearchify status --no-scan --offline",
    (
        "doctor",
    ): "searchify doctor\nsearchify doctor --offline\nsearchify doctor --auth",
    (
        "sync",
    ): "searchify sync --dry-run\nsearchify sync\nsearchify sync --retry-failed",
    ("summarize",): "searchify summarize\nsearchify summarize --retry-failed",
    (
        "report",
    ): "searchify report\nsearchify report --verbose\nsearchify report --history",
    (
        "dirs",
    ): "searchify dirs\nsearchify dirs add ~/Documents --ai local-only\nsearchify help dirs configure",
    (
        "dirs",
        "add",
    ): 'searchify dirs add ~/Documents --ai local-only\nsearchify dirs add "/path/with spaces" --profile documents\n\nNext: searchify sync --dry-run',
    (
        "dirs",
        "configure",
    ): "searchify dirs configure ~/Documents --ai local-only\nsearchify dirs configure ~/Documents --sync off\n\nLocal-only controls AI processing; --sync off controls database synchronization.",
    ("dirs", "show"): "searchify dirs show ~/Documents",
    (
        "dirs",
        "remove",
    ): "searchify dirs remove ~/Documents\n\nRemoves registration and cached metadata only; keeps your original files.",
    (
        "search",
    ): 'searchify search "invoice"\nsearchify search "billing calculations" --semantic --limit 5\nsearchify search "invoice" --details\n\nFilename search needs an index. Search by meaning also needs synced descriptions.',
    (
        "review",
    ): "searchify review\nsearchify review --save\n\nRecommendations only; no cleanup is performed.",
    (
        "organize",
    ): "searchify organize\nsearchify organize --save\n\nPlans only; files are never moved or deleted.",
    ("index",): 'searchify index\n\nNext: searchify search "invoice"',
    (
        "add",
    ): "searchify add ~/Documents\n\nFor privacy options: searchify help dirs add",
    (
        "getting-started",
    ): "searchify getting-started\nsearchify getting-started --interactive\nsearchify getting-started --topic privacy\nsearchify getting-started --topic providers",
}


class CommandParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("formatter_class", argparse.RawDescriptionHelpFormatter)
        super().__init__(*args, **kwargs)

    def format_help(self):
        if self.prog != "searchify":
            return super().format_help()
        rows = [
            "usage: searchify [-h] COMMAND ...",
            "",
            "Searchify — find files without remembering where you saved them.",
        ]
        width = max(40, shutil.get_terminal_size(fallback=(80, 24)).columns - 2)
        for title, commands in GROUPS:
            rows.extend(("", title))
            for command, description in commands:
                if width < 65:
                    rows.append("  " + command)
                    rows.append(
                        textwrap.fill(
                            description,
                            width=width,
                            initial_indent="    ",
                            subsequent_indent="    ",
                        )
                    )
                else:
                    rows.append(
                        textwrap.fill(
                            description,
                            width=width,
                            initial_indent=f"  {command:<18} ",
                            subsequent_indent=" " * 21,
                        )
                    )
        rows.extend(
            (
                "",
                "Options: -h, --help  Show this guide",
                "",
                "First time? Run searchify getting-started",
                "",
            )
        )
        return "\n".join(rows)

    def error(self, message):
        from searchify.cli.output import literal

        tip = "searchify help" + (
            " " + " ".join(self.prog.split()[1:]) if self.prog != "searchify" else ""
        )
        # Suggest only a real command name, never an interpolated shell command.
        if "invalid choice:" in message:
            import re

            match = re.search(r"invalid choice: '([^']+)'", message)
            choices = next(
                (
                    action.choices
                    for action in self._actions
                    if isinstance(action, argparse._SubParsersAction)
                ),
                {},
            )
            close = (
                difflib.get_close_matches(match.group(1), choices, n=1) if match else []
            )
            if close:
                tip = self.prog + " " + close[0] + " --help"
        super().error(literal(message) + "\nTry: " + tip)
