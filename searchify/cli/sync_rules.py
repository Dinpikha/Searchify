"""Review additive per-root exclusions before an interactive scoped sync."""

import json
import re
from pathlib import Path

from searchify.cli import output
from searchify.cli.actions import PlanError
from searchify.cli.workspace import local_paths
from searchify.core.file_registry import FileRegistry
from searchify.core.scanner import DirectoryRules

SAFE_EXCLUDES = (
    ".env",
    ".env.*",
    "**/.env",
    "**/.env.*",
    "**/.git/**",
    "**/__pycache__/**",
    "**/.cache/**",
    "**/cache/**",
    "**/Caches/**",
    "**/.pytest_cache/**",
    "**/.mypy_cache/**",
    "**/.ruff_cache/**",
    "**/node_modules/**",
    "**/.venv/**",
    "**/venv/**",
    "**/build/**",
    "**/dist/**",
    "**/.DS_Store",
    "**/Thumbs.db",
    "**/Desktop.ini",
)


def review_rules(directory, request=""):
    """Save only the approved additive rules; return False for cancellation.

    Existing include, size, extension, sync and AI settings are preserved. This
    step does not authorize sync. The executor refreshes its approval snapshot
    afterward and asks again before source processing or remote writes.
    """
    database, _ = local_paths()
    registry = FileRegistry(database)
    target = Path(directory).expanduser().resolve()
    row = next((r for r in registry.directories() if Path(r["path"]) == target), None)
    if row is None:
        raise PlanError("Add this folder to Searchify before reviewing sync rules.")
    original = registry.rules(row["id"]).to_dict()
    # Only explicit glob tokens become extra exclusions. Plain-language rules
    # are shown for review; no generated rule can remove an existing restriction.
    requested = re.findall(r"(?<![\w/])(?:[\w.*/-]*\*[\w.*/-]*)", request)
    if any(
        pattern.startswith("/") or ".." in pattern.split("/") for pattern in requested
    ):
        raise PlanError(
            "Use relative exclusion patterns inside this folder; no rules were saved."
        )
    proposed = {
        **original,
        "exclude": list(
            dict.fromkeys([*original["exclude"], *SAFE_EXCLUDES, *requested])
        ),
    }
    DirectoryRules.from_dict(proposed)
    if not original["sync_enabled"]:
        raise PlanError(
            "Sync is disabled for this folder. Use searchify dirs configure PATH --sync on before trying again."
        )
    if proposed == original:
        output.heading("FOLDER RULES · unchanged")
        output.line(
            "Existing rules already include the required exclusions. No settings need saving; processing still needs approval."
        )
        return True
    while True:
        output.heading("PROPOSED FOLDER RULES · not saved")
        output.line(str(target))
        output.line("Include: " + ", ".join(proposed["include"]))
        output.line("File types: " + ", ".join(proposed["extensions"]))
        output.line(
            "Maximum size: "
            + str(proposed["max_size"])
            + " bytes · AI policy: "
            + proposed["ai"]
        )
        output.line(
            "Exclude: environment/secret files, caches, virtual environments, dependencies, build output and system metadata."
        )
        additional = [
            pattern for pattern in proposed["exclude"] if pattern not in SAFE_EXCLUDES
        ]
        if additional:
            output.line("Other exclusions: " + ", ".join(additional))
        output.line(
            "Secret/key files, protected directories and symlinks remain excluded independently of these rules. Only this registered root will sync; nested registered roots remain separate."
        )
        from searchify.services.conversation_context import (
            Confirmation,
            current_context,
        )

        context = current_context()
        if context:
            context.pending_confirmation = Confirmation("folder_rules", str(target))
        try:
            choice = (
                output.prompt("Save these rules? [y/N/e = edit/d = details]: ")
                .strip()
                .lower()
            )
        except (EOFError, KeyboardInterrupt):
            return False
        finally:
            if context:
                context.pending_confirmation = None
        if choice in ("", "n", "no", "cancel"):
            return False
        if choice in ("d", "details"):
            output.line(json.dumps(proposed, indent=2))
            continue
        if choice in ("e", "edit"):
            try:
                additions = output.prompt(
                    "Add exclusion globs separated by commas (existing rules stay): "
                ).strip()
                patterns = [p.strip() for p in additions.split(",") if p.strip()]
                if len(patterns) > 50:
                    raise ValueError
                updated = {
                    **proposed,
                    "exclude": list(dict.fromkeys([*proposed["exclude"], *patterns])),
                }
                DirectoryRules.from_dict(updated)
                proposed = updated
            except (EOFError, KeyboardInterrupt):
                return False
            except ValueError:
                output.line(
                    "Use up to 50 nonempty patterns, each at most 256 characters. Nothing was saved."
                )
            continue
        if choice not in ("y", "yes"):
            output.line("Choose y, n, e to add exclusions, or d for all rules.")
            continue
        with registry.lock():
            current = next(
                (r for r in registry.directories() if Path(r["path"]) == target), None
            )
            if (
                current is None
                or current["id"] != row["id"]
                or registry.rules(row["id"]).to_dict() != original
            ):
                raise PlanError(
                    "Folder rules changed while you reviewed them. Nothing was saved; please review again."
                )
            registry.save_rules(row["id"], DirectoryRules.from_dict(proposed))
        output.line(
            "Updated folder rules saved. No files have been processed. Review and approve the sync command next."
        )
        return True
