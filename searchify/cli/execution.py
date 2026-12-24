"""Trusted command execution. This component has no model or interpretation role."""

import re
from dataclasses import replace

from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.cli.action_review import approval_stamp, capture, review, verify
from searchify.cli.actions import PlanError, action_from_data


def show_review(action, inspection, understanding=None, request=""):
    """Display the actual action scope and read effects before asking for command approval."""
    if inspection.blocked:
        ui.report(
            "PLAN STOPPED",
            summary=(
                ("What happened", "I stopped this plan. Nothing was run."),
                ("Why", inspection.blocked),
            ),
            notes=(
                "You can change the request or cancel. No approval is needed for a stopped plan.",
            ),
            remember=False,
        )
        return
    if action.name == "status" and (action.get("directory") or action.get("recorded")):
        live = action.get("live")
        from searchify.ai.status_components import requirements

        complete = requirements(request) is not None
        ui.report(
            "PLAN · LIVE CLOUD" if live else "PLAN · RECORDED LOCAL",
            summary=(
                (
                    "Operation",
                    "Read local registration, indexing and processing; verify cloud synchronization."
                    if complete and live
                    else "Verify cloud synchronization against indexed files."
                    if live
                    else "Read Searchify’s saved processing counts for this folder.",
                ),
                (
                    "Folder",
                    action.get("directory") or "All folders added to Searchify",
                ),
                (
                    "Sources",
                    "Local SQLite + owner-scoped Supabase metadata."
                    if live
                    else "Local SQLite only — historical records.",
                ),
                ("Access", "Read-only. Source files are not opened or scanned."),
                (
                    "Network",
                    "Required: read-only Supabase GETs. No AI requests."
                    if live
                    else "None. Cloud state will remain unverified.",
                ),
                (
                    "Changes",
                    "None to files or application data. Sign-in may update the cached session with separate consent."
                    if live
                    else "None. No sync will be started.",
                ),
                ("Command", action.command),
            ),
            remember=False,
        )
        return
    if action.name == "sync":
        preview = action.get("dry_run")
        ui.report(
            "PLAN · PREVIEW" if preview else "PLAN · SUMMARIZE & SYNC",
            summary=(
                (
                    "Operation",
                    "Preview eligible work"
                    if preview
                    else "Generate summaries and search vectors; save derived records",
                ),
                ("Folder", action.get("directory") or "All registered folders"),
                (
                    "Scope",
                    "Selected registered root only; nested registrations stay separate"
                    if action.get("directory")
                    else "All registered roots, each using its own rules",
                ),
                (
                    "Access",
                    "Read eligible local contents for hashing"
                    if preview
                    else "Read eligible local contents; exclusions remain enforced",
                ),
                (
                    "AI / network",
                    "None"
                    if preview
                    else "Local AI only; Supabase network access for derived records",
                ),
                (
                    "Changes",
                    "None"
                    if preview
                    else "SQLite tracking, permitted cloud metadata/summaries/vectors, and local JSON report. Original files are unchanged",
                ),
                ("Command", action.command),
            ),
            remember=False,
        )
        return
    if action.name == "inspect_folder":
        reading = action.get("read_contents")
        documentation = action.get("documentation")
        folders_only = action.get("directories_only")
        purpose = (
            "Choose files or folders, then read approved text to recommend a starting document."
            if reading
            else "Find documentation filenames at the root and inside docs/documentation folders."
            if documentation
            else "List only the folders directly inside this folder."
            if folders_only
            else "Show the names and sizes directly inside this folder."
        )
        ui.report(
            "PLAN",
            summary=(
                ("Operation", purpose),
                ("Folder", action.get("directory")),
                (
                    "Access",
                    "Interactive scope choices, then separate approval. Up to 80 text files, 32 KiB each / 512 KiB total. Local only; no upload."
                    if reading
                    else "Names only in documentation folders, up to 3 levels (2000 entries). No file contents."
                    if documentation or reading
                    else "One level only. I won’t open subfolders or read file contents.",
                ),
                ("Changes", "None."),
                *(
                    (("Answer", "One short paragraph."),)
                    if understanding and understanding.response_format == "paragraph"
                    else ()
                ),
                ("Command", action.command),
            ),
            remember=False,
        )
        return
    ui.report(
        "PLAN",
        summary=((("Understood", understanding.summary),) if understanding else ())
        + (("Command", action.command), ("Why", action.description))
        + tuple(("Before", value) for value in inspection.before)
        + tuple(
            ("Expected", value)
            for value in inspection.expected
            if value != action.description
        ),
        remember=False,
    )


def execute(action):
    """Only internally constructed argv reaches the existing CLI dispatcher."""
    from searchify.cli.app import main

    try:
        from searchify.ai.providers import local_ai_only

        with local_ai_only():
            return main(list(action.argv))
    except SystemExit:
        # A parser/handler disagreement must not end the entire conversation.
        return 2


class CommandExecutor:
    """Own the trusted propose/review/approve/dispatch/verify boundary.

    Dependencies are injectable for tests, but dispatch still receives a closed
    Action. Model reasoning and result text never become shell commands.
    """

    def __init__(self, capture_state=capture, dispatch=execute):
        """Inject workspace capture and trusted dispatch so execution checks can be tested independently."""
        self.capture = capture_state
        self.dispatch = dispatch

    def run_step(
        self,
        action,
        locations,
        memory,
        location=None,
        requested_location=None,
        understanding=None,
        request="",
    ):
        """Review and execute one grounded action after fresh user approval.

        Args:
            action: Action reconstructed through the existing parser-backed schema.
            locations: DirectoryContext used for current/selected path resolution.
            memory: SessionMemory updated with actual plans and observed outcomes.
            location: Current grounded location, when this step supplied one.
            requested_location: Scope constraint that global operations must respect.
            understanding: Optional typed interpretation for compatibility/rendering.
            request: Current raw user request for explicit scope/format decisions.

        Returns:
            A (success, report) tuple; cancellation, stale approval or failed
            verification stops later steps. The report is a fresh trusted producer
            result or None. Content-review handlers require additional scope/read
            consent after this command approval; this method does not grant it.
        """
        from searchify.ai.request_limits import enforce_limits
        from searchify.cli.actions import Proposal

        # Recheck at the final trusted boundary too, including injected planners
        # and cached routes. Never reach rule editing for a read-only question.
        enforce_limits(Proposal(action=action), request)
        before = self.capture()
        action = action_from_data(action.name, dict(action.arguments))
        if (
            location
            and location["reference_resolved"]
            and action.get("directory") is not None
        ):
            arguments = dict(action.arguments)
            arguments["directory"] = location["resolved_directory"]
            action = action_from_data(action.name, arguments)
        if (
            action.name == "search"
            and understanding is not None
            and not action.get("directory")
            and not re.search(
                r"\ball (?:registered )?(?:folders|directories|roots)\b",
                request,
                re.IGNORECASE,
            )
        ):
            target = (requested_location or {}).get(
                "resolved_directory"
            ) or memory.directory
            if target:
                action = action_from_data(
                    "search", {**dict(action.arguments), "directory": target}
                )
        if (
            action.name == "sync"
            and not action.get("directory")
            and location
            and location.get("reference_resolved")
        ):
            action = action_from_data(
                "sync",
                {**dict(action.arguments), "directory": location["resolved_directory"]},
            )
        action = locations.resolve_action(action, before.folders)
        memory.directory = (
            str(locations.selected) if locations.selected else memory.directory
        )
        memory.planned(action)
        reviewed = (
            replace(
                before,
                summary_provider="Ollama",
                cloud_access="disabled (assistant local-only)",
            )
            if action.name in ("sync", "summarize")
            else before
        )
        inspection = review(action, reviewed)
        if (
            requested_location
            and requested_location["reference_resolved"]
            and action.name in ("index", "summarize", "review", "organize")
        ):
            target = requested_location["resolved_directory"]
            if len(before.folders) != 1 or before.folders[0].path != target:
                inspection = replace(
                    inspection,
                    blocked="You asked about one folder, but this plan would check every folder you have added to Searchify. I cannot safely use it for this request. Try “list the immediate folders in PATH” instead.",
                )
        if (
            action.name == "sync"
            and action.get("directory")
            and not action.get("dry_run")
            and not inspection.blocked
        ):
            from searchify.cli.sync_rules import review_rules

            try:
                rules_approved = review_rules(action.get("directory"), request=request)
            except Exception as error:  # noqa: BLE001 - Do not expose paths, contents or credentials.
                # Rule review happens before processing consent and dispatch.
                # A UI/storage failure here is not an Ollama planning failure.
                recovery = (
                    "If Searchify was updated during this chat, exit and restart it before retrying."
                    if isinstance(error, (AttributeError, ImportError))
                    else "Check folder settings with searchify dirs list before retrying."
                )
                raise PlanError(
                    "I couldn't finish reviewing the folder rules. Sync has not started. "
                    "Rules may have been saved; check them before retrying. "
                    + recovery
                    + " Diagnostic: "
                    + type(error).__name__
                    + "."
                ) from None
            if not rules_approved:
                output.line(
                    "Cancelled. Folder rules were not saved and sync did not start."
                )
                return False, None
            before = self.capture()
            reviewed = replace(
                before,
                summary_provider="Ollama",
                cloud_access="disabled (assistant local-only)",
            )
            inspection = review(action, reviewed)
        if inspection.blocked and action.name == "search":
            ui.report(
                "SEARCH UNAVAILABLE",
                summary=(
                    ("Query", action.get("query")),
                    ("Reason", inspection.blocked),
                ),
                coverage=(
                    ("operation", "search"),
                    (
                        "search_mode",
                        "descriptions" if action.get("semantic") else "filenames",
                    ),
                    ("retrieval_state", "unavailable"),
                ),
                notes=(
                    "No query embedding, cloud retrieval or synchronization was started.",
                ),
                next_step="Check the stated configuration or scope issue, then retry the search.",
            )
            memory.search_report = ui.latest_report()
            return False, memory.search_report
        stamp = approval_stamp(action, before)
        show_review(action, inspection, understanding, request=request)
        if inspection.blocked:
            return False, None
        from searchify.services.conversation_context import Confirmation

        memory.conversation_context.pending_confirmation = Confirmation(
            action.name, action.get("directory")
        )
        try:
            approved = output.prompt("Run this command? [y/N] ").strip().lower() in (
                "y",
                "yes",
            )
        except KeyboardInterrupt:
            approved = False
        finally:
            memory.conversation_context.pending_confirmation = None
        if not approved:
            from searchify.ai.status_components import requirements

            if action.name == "status" and requirements(request):
                from searchify.cli.status_report import render_local_complete
                from searchify.cli.workspace import local_paths

                produced = render_local_complete(
                    local_paths()[0],
                    action.get("directory"),
                    "Cloud verification declined; cloud counts remain unverified.",
                )
                memory.last_report = produced
                memory.remember(
                    request, "Requested local status shown; live cloud access declined."
                )
                return False, produced
            output.line("Cancelled. Nothing was run.")
            return False, None
        if approval_stamp(action, self.capture()) != stamp:
            output.line(
                "Workspace settings or the target folder changed while approval was pending. Nothing was run; please ask again."
            )
            return False, None
        from pathlib import Path

        target = Path(
            action.get("directory") or memory.directory or locations.index.cwd
        )
        roots = [
            folder.path
            for folder in before.folders
            if target == Path(folder.path) or Path(folder.path) in target.parents
        ]
        memory.active_root = (
            max(roots, key=lambda value: len(Path(value).parts)) if roots else None
        )
        if action.get("directory"):
            memory.conversation_context.authorize(
                str(target),
                [],
                "cloud_read"
                if action.name == "status" and action.get("live")
                else "operation",
            )
        if memory.workflow:
            memory.workflow.update(state="running")
        previous_report = ui.latest_report()
        style = understanding.response_format if understanding else "auto"
        if (
            action.name == "search"
            and style in ("auto", "paragraph")
            and understanding is not None
            and not re.search(r"\bparagraph\b", request, re.IGNORECASE)
        ):
            style = "conversation"
        if (
            action.name == "inspect_folder"
            and (action.get("documentation") or action.get("read_contents"))
            and understanding is not None
        ):
            style = "conversation"
        from searchify.ai.status_components import report_scope
        from searchify.cli.content_review import review_goal
        from searchify.services.conversation_context import bind_context

        with (
            bind_context(memory.conversation_context),
            ui.response_format(style),
            review_goal(request),
            report_scope(
                request,
                selected_file=memory.selected_file.path
                if memory.selected_file
                else None,
                selected_files=memory.conversation_context.resolution.paths,
            ),
        ):
            code = self.dispatch(action)
        try:
            after = self.capture()
            memory.conversation_context.reconcile_roots(
                [folder.path for folder in after.folders]
            )
            verified, checks = verify(action, before, after, code)
        except Exception:  # noqa: BLE001 - Boundary failure must be redacted and fail closed.
            verified = False
            checks = (
                "The command returned, but after-checks could not finish. Run searchify status or searchify report --verbose.",
            )
        report = ui.latest_report()
        produced = report if report is not previous_report else None
        if action.name in ("sync", "summarize", "index"):
            from searchify.cli.workspace import local_paths
            from searchify.services.sync_status import snapshot

            memory.observe_local_snapshot(
                snapshot(local_paths()[0], action.get("directory"), include_files=True)
            )
        memory.finished(action, code, verified, checks, produced)
        if code == 130:
            return False, produced
        if action.name in ("status", "search") and produced is not None and code != 0:
            # Read-only producers already explain missing evidence and recovery.
            # Do not append a sync-oriented footer to a read-only failure.
            return False, produced
        if action.name in ("status", "sync", "summarize") and produced is not None:
            return code == 0 and verified, produced
        if (
            verified
            and produced is not None
            and (style in ("paragraph", "conversation") or action.get("read_contents"))
        ):
            return code == 0, produced
        if not output.is_interactive():
            output.heading("RESULT" if verified else "NEEDS ATTENTION")
        if (
            action.name == "inspect_folder"
            and action.get("documentation")
            and not action.get("read_contents")
            and verified
        ):
            output.line(
                "Documentation candidates found by filename only; no contents were read."
            )
        elif (
            action.name == "inspect_folder" and action.get("read_contents") and verified
        ):
            output.line(
                "Content review stopped without a recommendation; no content report was produced."
            )
        elif action.name == "inspect_folder" and verified:
            output.line(
                "Done. Only the immediate entries were listed; no subfolders were opened and no file contents were read."
            )
        else:
            for check in checks:
                if output.is_interactive():
                    output.notice("success" if verified else "warning", check)
                else:
                    output.line("After: " + check)
        return code == 0 and verified, produced
