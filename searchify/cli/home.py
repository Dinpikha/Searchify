"""Compact home view from existing, read-only workspace evidence."""

from searchify.cli.output import heading, line


def render(snapshot):
    heading("SEARCHIFY")
    line("Find your files without remembering where you saved them.")
    line()
    database = snapshot["local_database"]
    directories = snapshot["directories"]
    count = len(directories) if database != "unavailable" else "unknown"
    line(f"Registered directories: {count}")
    files = snapshot["indexed_files"]
    indexed = (
        "not created yet"
        if database == "not created"
        else files
        if files is not None
        else "unknown"
    )
    line(f"Indexed file records: {indexed}")
    policy = snapshot.get("ai_policy", {})
    summary = next(
        (row for row in policy.get("roles", []) if row[0] == "Summarization"), None
    )
    if summary:
        # Only known labels from the policy snapshot, never raw provider settings.
        provider = (
            summary[1]
            if summary[1] in ("Ollama", "OpenAI")
            else "configuration needs attention"
        )
        mode = (
            "local"
            if provider == "Ollama"
            else "cloud; folder restrictions apply"
            if provider == "OpenAI"
            else "blocked"
        )
        line(f"AI configured: {provider} ({mode})")
    else:
        line("AI configured: not checked")
    line("Cloud AI: " + policy.get("cloud_access", "not checked"))
    restricted = sum(d["rules"].get("ai") == "local-only" for d in directories)
    if restricted:
        line(f"Folder privacy: {restricted} local-only override(s)")
    failed = snapshot["statuses"].get("failed")
    remaining = snapshot["remaining"]
    if database == "unavailable":
        health = "Could not read the index"
    elif not directories:
        health = "Not started — add your first folder"
    elif failed:
        health = f"{failed} file(s) need attention"
    elif remaining:
        health = f"{remaining} file(s) waiting to be processed"
    elif snapshot["last_successful_sync"]:
        health = "Previous successful sync recorded; check status for current details"
    else:
        health = "No successful sync recorded yet"
    line("Indexing: " + health)
    recent = snapshot["last_sync"]
    line(
        "Last sync: "
        + (
            recent
            if isinstance(recent, str) and recent
            else "unavailable"
            if recent
            else "no local history"
        )
    )
    line("Provider readiness: not checked — searchify doctor")
    errors = snapshot["errors"]
    setup_missing = any("Supabase configuration" in error for error in errors)
    if setup_missing:
        line(
            "Sync connection: setup needed — searchify getting-started --topic providers"
        )
    line()
    if database == "unavailable" or policy.get("cloud_access") == "blocked":
        next_command, reason = (
            "searchify doctor --offline",
            "Check workspace configuration.",
        )
    elif not directories:
        next_command, reason = (
            "searchify getting-started --interactive",
            "Add your first folder.",
        )
    elif failed:
        next_command, reason = "searchify report --verbose", "See what needs attention."
    elif setup_missing:
        next_command, reason = (
            "searchify getting-started --topic providers",
            "Prepare your first sync.",
        )
    elif not files or remaining:
        next_command, reason = "searchify sync --dry-run", "Preview the next sync."
    else:
        next_command, reason = 'searchify search "invoice"', "Find a file by name."
    line("Next: " + next_command)
    line("      " + reason)
    line("More: searchify help  |  Details: searchify status")
