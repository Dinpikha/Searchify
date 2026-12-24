"""Evidence-labelled status presentation shared by recorded and live checks."""

from pathlib import Path

from searchify.cli import presentation as ui
from searchify.services.sync_status import folder_paragraph


def sections(local, cloud=None):
    """Unknown fields are explicit; do not derive eligibility or scan time from counts."""
    registration = (
        "Direct registration"
        if local["registered"]
        else "Inherited from registered parent"
        if local["covered_by_parent"]
        else "Not directly registered"
        if local["registered"] is False
        else "Unknown"
    )
    states = local["statuses"] or {}
    overview = (
        ("Directory", local["directory"] or "All registered folders"),
        ("Registration", registration),
        (
            "Folder availability",
            "Unknown"
            if local.get("folder_available") is None
            else "Present"
            if local["folder_available"]
            else "Not found at this path — records may be historical",
        ),
        ("Last scanned", "Unknown — no folder scan was performed"),
        ("Last indexed record", local.get("last_indexed_at") or "Unknown"),
    )
    inventory = (
        (
            "Indexed files",
            local["indexed"] if local["indexed"] is not None else "Unknown",
        ),
        ("Currently eligible", "Not checked — requires a separate local scan"),
        ("Recorded completed", states.get("completed", "Unknown")),
        (
            "Recorded pending / processing",
            f"{states.get('pending', 'Unknown')} / {states.get('processing', 'Unknown')}",
        ),
        (
            "Recorded failed / skipped",
            f"{states.get('failed', 'Unknown')} / {states.get('skipped', 'Unknown')}",
        ),
        (
            "Changed indexed hashes",
            local["changed_metadata"]
            if local["changed_metadata"] is not None
            else "Unknown",
        ),
    )
    if cloud is None:
        remote = (
            ("Verification", "NOT CHECKED — local history only"),
            ("Cloud records / verified files", "Unknown / unknown"),
            ("Last verified", "Not checked by this operation"),
        )
        issues = (
            (
                "Evidence",
                "Historical records do not verify current cloud contents or files deleted since indexing.",
            ),
            (
                "Next step",
                "Ask explicitly to check the live cloud database for this folder.",
            ),
        )
    else:
        value = lambda name: cloud[name] if cloud[name] is not None else "Unknown"
        remote = (
            ("Verification", cloud["state"].upper()),
            ("Visible cloud file rows", value("cloud_records")),
            ("Verified indexed files", value("verified_files")),
            ("Not visible / mismatch", f"{value('missing')} / {value('mismatched')}"),
            (
                "Cloud-only paths / duplicates",
                f"{value('remote_only')} / {value('duplicates')}",
            ),
            ("Processing", value("processing")),
            ("Observed at (UTC)", cloud["verified_at"] or "Not verified"),
        )
        issues = tuple(("Issue", issue) for issue in cloud["issues"]) or (
            ("Result", "No mismatch found against the indexed inventory."),
        )
        issues += (
            (
                "Limits",
                "Visible owner-scoped metadata, sampled across multiple reads; not an atomic database snapshot. New/deleted source files were not scanned.",
            ),
        )
    issues += (
        (
            "Stored data",
            "Summaries, embeddings and metadata — not original-file backups.",
        ),
    )
    connection = (
        (("Cloud Connection", tuple(cloud["connection"].items())),)
        if cloud and cloud.get("connection")
        else ()
    )
    return connection + (
        ("Folder Overview", overview),
        ("Local Index · RECORDED", inventory),
        ("Cloud Synchronization", remote),
        ("Issues and Recommendations", issues),
    )


def nested_notes(local):
    """Flag incomplete nested history without treating it as live cloud evidence."""
    incomplete = [
        row
        for row in local.get("nested_folders", ())
        if not row["indexed"] or row["completed"] != row["indexed"]
    ]
    if not incomplete:
        return ()
    names = ", ".join(Path(row["path"]).name for row in incomplete[:3])
    return (
        f"Nested registrations with incomplete/unknown recorded progress: {names}. Nested roots require separate scoped syncs; see /details.",
    )


def compact_summary(local, cloud=None):
    """Distinguish local history from visible live evidence without guessing totals."""
    states = local.get("statuses") or {}
    indexed = local.get("indexed")
    registered = (
        "Registered directly"
        if local.get("registered")
        else "Registered through parent"
        if local.get("covered_by_parent")
        else "Not directly registered"
        if local.get("registered") is False
        else "Unknown"
    )
    completed = states.get("completed")
    summary = (
        f"{completed} recorded completed; not stored in SQLite"
        if completed is not None
        else "Generation count unknown; no SQLite summary-text storage"
    )
    remote = "Unknown — live cloud not checked"
    if cloud is not None and cloud.get("cloud_records") is None:
        remote = "Unknown — live cloud verification failed"
    if cloud is not None and cloud.get("cloud_records") is not None:
        verified = cloud["verified_files"]
        if cloud["state"] == "partial observation":
            remote = "Changing during check — counts not confirmed current"
        elif verified == 0:
            remote = f"No matching synced files among {indexed} indexed files"
        elif cloud["missing"] or cloud["mismatched"]:
            remote = f"Partially synced — {verified} / {indexed} indexed files verified"
        else:
            remote = f"All {verified} indexed files verified; current eligibility not scanned"
        summary = (
            f"{cloud['summary_records']} visible in Supabase; not stored in SQLite"
            if cloud.get("summary_records") is not None
            else summary
        )
    pending = (
        f"{states['pending'] + states['processing']} recorded pending/in progress; {states['failed']} failed"
        if states
        else "Unknown"
    )
    return (
        ("Folder", local.get("directory") or "All registered folders"),
        ("Registration", registered),
        (
            "Registered root",
            "Same folder"
            if local.get("registered")
            else local.get("registration_path") or "See /details",
        ),
        (
            "Local index",
            f"{indexed} files recorded" if indexed is not None else "Unknown",
        ),
        *(
            (("Last indexed", local["last_indexed_at"]),)
            if local.get("last_indexed_at")
            else ()
        ),
        ("Freshness", "Historical records; source files not scanned"),
        ("Summaries", summary),
        ("Cloud", remote),
        *(
            (
                ("Cloud records", f"{cloud['cloud_records']} visible file records"),
                (
                    "Cloud gaps",
                    f"{cloud['missing']} missing; {cloud['mismatched']} mismatched",
                ),
            )
            if cloud is not None and cloud.get("cloud_records") is not None
            else ()
        ),
        ("Pending / failed", pending),
        ("Original files", "Remain local; this operation uploads no source contents"),
    )


def status_cell(value, local=False):
    """Only an explicit cloud-verification outcome is green; local completion is cyan."""
    from searchify.ui.reporting import StatusText

    if value == "Cloud verified" and not local:
        return StatusText(value, "verified")
    if value == "completed" and local:
        return StatusText("Completed", "recorded")
    if value in ("pending", "processing"):
        return StatusText(value.capitalize(), "pending")
    return StatusText(
        value,
        "missing"
        if value.startswith("Not visible") or value == "Hash mismatch"
        else "failed"
        if value == "failed"
        else "unknown",
    )


def report_sections(local, cloud=None):
    """Readable storage layers, with explicit evidence states for color decisions."""
    from searchify.ui.reporting import StatusText as S

    states = local.get("statuses") or {}
    count = lambda key: states.get(key, "Unknown")
    registration = (
        "Registered"
        if local.get("registered")
        else "Inherited registration"
        if local.get("covered_by_parent")
        else "Not registered"
        if local.get("registered") is False
        else "Unknown"
    )
    local_rows = (
        (
            "Registration",
            S(registration, "info" if registration != "Unknown" else "unknown"),
        ),
        (
            "Registered root",
            local.get("registration_path") or local.get("directory") or "Unknown",
        ),
        ("Local index", "SQLite · file metadata"),
        (
            "Indexed files",
            S(
                local.get("indexed") if local.get("indexed") is not None else "Unknown",
                "info" if local.get("indexed") is not None else "unknown",
            ),
        ),
        ("Eligible files", S("Not checked; source scan not authorized", "unknown")),
        ("Recorded completed", S(count("completed"), "recorded")),
        ("Pending", S(count("pending"), "pending")),
        (
            "In progress",
            S(
                states.get("processing", 0) if states else "Unknown",
                "pending",
            ),
        ),
        (
            "Failed",
            S(
                count("failed"),
                "failed"
                if isinstance(count("failed"), int) and count("failed") > 0
                else "info"
                if count("failed") == 0
                else "unknown",
            ),
        ),
        ("Skipped", S(count("skipped"), "detail")),
        *(
            (("Last indexed", local["last_indexed_at"]),)
            if local.get("last_indexed_at")
            else ()
        ),
    )
    available = cloud is not None and cloud.get("cloud_records") is not None
    verified = cloud.get("verified_files") if available else None
    remote_rows = (
        ("Provider", "Supabase"),
        (
            "Connection",
            (cloud.get("connection") or {}).get(
                "Session", "Read succeeded" if available else "Unverified"
            )
            if cloud
            else "Not checked",
        ),
        (
            "Last verified",
            cloud.get("verified_at") or "Not verified" if cloud else "Not verified",
        ),
        (
            "Live verification",
            S(
                cloud["state"]
                if available
                else "Unknown — not checked"
                if cloud is None
                else "Unavailable",
                "partial"
                if available and cloud["state"] != "live observation"
                else "info"
                if available
                else "unknown",
            ),
        ),
        (
            "Visible cloud records",
            S(
                cloud["cloud_records"] if available else "Unknown",
                "info" if available else "unknown",
            ),
        ),
        (
            "Verified synced files",
            S(
                verified if verified is not None else "Unknown",
                "verified" if available and verified > 0 else "unknown",
            ),
        ),
        *(
            (
                (
                    "Not visible / mismatch",
                    S(
                        f"{cloud['missing']} / {cloud['mismatched']}",
                        "missing" if cloud["missing"] else "partial",
                    ),
                ),
            )
            if available
            else ()
        ),
    )
    remote_rows += (
        (
            "Embedding availability",
            f"{verified} indexed files passed compatible vector metadata checks"
            if available
            else "Unknown",
        ),
    )
    if available and isinstance(count("completed"), int):
        evidence = cloud.get("files")
        unmatched = (
            sum(
                row["local_status"] == "completed"
                and row["verification"] != "Cloud verified"
                for row in evidence
            )
            if evidence is not None
            else max(0, count("completed") - verified)
        )
        remote_rows += (
            (
                "Local/cloud mismatch",
                S(
                    f"{unmatched} recorded completions require investigation"
                    if unmatched
                    else "No discrepancy in recorded completions",
                    "partial" if unmatched else "info",
                ),
            ),
        )
    storage = (
        ("Original files", "Local only · not cloud backups"),
        (
            "File summaries",
            f"Supabase · {cloud['summary_records']} visible rows; no SQLite text copies"
            if available and cloud.get("summary_records") is not None
            else "Supabase when written; no SQLite summary-text storage",
        ),
        ("Embeddings", "Supabase when successfully written"),
    )
    return (
        ("Local storage", local_rows),
        ("Cloud storage", remote_rows),
        ("Storage details", storage),
    )


def render_live(result, show_files=False):
    local = result["local"]
    if result["cloud_records"] is None:
        text = (
            "I could not verify the live cloud state. "
            + " ".join(result["issues"])
            + " Unknown counts do not mean zero synced files."
        )
    else:
        text = (
            f"Cloud verification completed. {result['verified_files']} of {local['indexed']} indexed files have matching synced records. "
            f"{result['missing']} missing; {result['mismatched']} mismatched. "
            "Source files were not scanned; originals remain local."
        )
        if not result["cloud_records"]:
            text += " No visible cloud file records were returned; ownership, permissions and filters can affect visibility."

    notes = list(result["issues"]) + list(nested_notes(local))
    states = local.get("statuses")
    if (
        result["cloud_records"] is not None
        and states
        and states.get("completed") != result["verified_files"]
    ):
        notes.append(
            "Recorded local completion and live cloud counts differ: local history may lag or describe older processing."
        )
    if result["cloud_records"] == 0:
        notes.append(
            "No visible cloud records were returned. Ownership, permissions and filters can affect visibility."
        )
    files = sorted(
        result.get("files", ()),
        key=lambda row: (
            row["local_status"] != "completed",
            row["local_status"] not in ("pending", "processing"),
            row["path"],
        ),
    )

    def file_name(row):
        path = Path(row["path"])
        try:
            return str(path.relative_to(local["directory"]))
        except (ValueError, TypeError):
            return str(path)

    from searchify.ui.layout import active
    from searchify.ui.reporting import PathText

    relevant = [
        row
        for row in files
        if row["local_status"]
        in ("completed", "pending", "processing", "failed", "stale")
        or row["verification"] == "Cloud verified"
    ]
    shown = (relevant or files)[:20] if active.get() else files
    from searchify.ai.status_components import active_file, active_files

    requested_files = active_files()
    requested_file = active_file()
    if requested_files:
        shown = [row for row in files if row["path"] in requested_files]
    elif requested_file:
        shown = [row for row in files if row["path"] == requested_file]

    file_details = tuple(
        (
            file_name(row),
            "Local state: " + row["local_status"],
            "Cloud state: " + row["verification"],
            "Write acknowledgement: not independently recorded in SQLite; historical completion is not live verification.",
        )
        for row in files
    )
    if show_files:
        named = [
            row
            for row in files
            if row["local_status"] in ("completed", "pending", "processing")
            or row["verification"] == "Cloud verified"
        ]
        text += " " + "; ".join(
            file_name(row)
            + ": "
            + row["verification"]
            + " (local "
            + row["local_status"]
            + ")"
            for row in named[:20]
        )
    context_details = tuple(
        f"Cloud {key}: {value}" for key, value in (result.get("context") or {}).items()
    )
    if result.get("scope"):
        context_details += tuple(
            f"Scope {key}: {value}" for key, value in result["scope"].items()
        )
    detail_next = ""
    if show_files:
        detail_next = (
            f"Showing {len(shown)} relevant paths; /details includes all {len(files)} indexed paths. "
            if active.get()
            else f"All {len(files)} indexed paths shown. "
        )
    recovery = (
        "Review account, scope and recorded reasons before choosing any recovery action."
        if result["issues"]
        else "No sync or source scan was performed."
    )
    from searchify.ai.status_components import active as complete_status

    title = (
        "SEARCHIFY · COMPLETE STATUS"
        if complete_status()
        else (
            "FOLDER STATUS · LIVE CLOUD"
            if result["cloud_records"] is not None
            else "FOLDER STATUS · CLOUD NOT VERIFIED"
        )
    )
    ui.report(
        title,
        paragraph=text,
        summary=(("Folder", local.get("directory") or "All registered folders"),)
        + (
            (
                ("Requested file", requested_file),
                (
                    "Requested file state",
                    status_cell(shown[0]["verification"])
                    if shown
                    else "Unknown; not present in this indexed scope",
                ),
            )
            if requested_file
            else ()
        ),
        compact=True,
        columns=("Filename", "Local status", "Cloud status") if show_files else (),
        rows=tuple(
            (
                PathText(file_name(row), row["path"]),
                status_cell(row["local_status"], local=True),
                status_cell(row["verification"]),
            )
            for row in shown
        )
        if show_files
        else (),
        details=file_details,
        notes=tuple(
            dict.fromkeys(
                (
                    "Local completion is historical. Cloud verification compares indexed versions; source files were not rescanned.",
                    *notes[:2],
                )
            )
        ),
        sections=report_sections(local, result),
        tone="error"
        if result["cloud_records"] is None
        else "warning"
        if result["issues"]
        else "success",
        coverage=(
            ("operation", "live-status"),
            ("evidence_state", result["state"]),
            ("directory", local["directory"] or ""),
            ("verified_at", result["verified_at"] or "not verified"),
            (
                "indexed_files",
                str(local.get("indexed"))
                if local.get("indexed") is not None
                else "unknown",
            ),
            (
                "recorded_completed",
                str((local.get("statuses") or {}).get("completed", "unknown")),
            ),
            (
                "cloud_records",
                str(result["cloud_records"])
                if result["cloud_records"] is not None
                else "unknown",
            ),
            (
                "cloud_verified",
                str(result["verified_files"])
                if result["verified_files"] is not None
                else "unknown",
            ),
        ),
        extra_details=(
            folder_paragraph(local),
            *result["issues"],
            *context_details,
            "Read-only recovery: check project/account and root path first. Review existing rules before any separately approved scoped sync; excluded/protected files must not be uploaded.",
        ),
        next_step=detail_next + recovery,
    )


def render_local_complete(db, directory, reason):
    """Render the requested local component after cloud approval is declined."""
    from searchify.services.sync_status import snapshot

    local = snapshot(db, directory)
    ui.report(
        "SEARCHIFY · COMPLETE STATUS",
        summary=(("Folder", local.get("directory") or "All registered folders"),),
        sections=report_sections(local),
        notes=(
            reason,
            "Only saved local metadata was read; no source scan, network request or synchronization.",
        ),
        coverage=(
            ("operation", "recorded-status"),
            ("cloud_verification", "unverified"),
        ),
    )
    return ui.latest_report()
