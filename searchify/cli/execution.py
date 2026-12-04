"""Trusted command execution. This component has no model or interpretation role."""

from dataclasses import replace

from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.cli.action_review import approval_stamp, capture, review, verify
from searchify.cli.actions import action_from_data


def show_review(action, inspection, understanding=None):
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
        ui.report(
            "PLAN",
            summary=(
                ("I’ll", "Read Searchify’s saved processing counts for this folder."),
                ("Folder", action.get("directory") or "All folders added to Searchify"),
                ("Access", "Local index only; no source files or online database."),
                ("Changes", "None. No sync will be started."),
                ("Command", action.command),
            ),
            remember=False,
        )
        return
    if action.name == "inspect_folder":
        folders_only = action.get("directories_only")
        purpose = (
            "List only the folders directly inside this folder."
            if folders_only
            else "Show the names and sizes directly inside this folder."
        )
        ui.report(
            "PLAN",
            summary=(
                ("I’ll", purpose),
                ("Folder", action.get("directory")),
                (
                    "Access",
                    "One level only. I won’t open subfolders or read file contents.",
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
        + (("Command", action.command), ("Why", action.description)),
        columns=("Check", "Details"),
        rows=[("Before:", value) for value in inspection.before]
        + [
            ("Expected:", value)
            for value in inspection.expected
            if value != action.description
        ],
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
    def __init__(self, capture_state=capture, dispatch=execute):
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
    ):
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
            and action.name
            in ("index", "sync", "summarize", "search", "review", "organize")
        ):
            target = requested_location["resolved_directory"]
            if len(before.folders) != 1 or before.folders[0].path != target:
                inspection = replace(
                    inspection,
                    blocked="You asked about one folder, but this plan would check every folder you have added to Searchify. I cannot safely use it for this request. Try “list the immediate folders in PATH” instead.",
                )
        stamp = approval_stamp(action, before)
        show_review(action, inspection, understanding)
        if inspection.blocked:
            return False, None
        try:
            approved = input("Run this command? [y/N] ").strip().lower() in ("y", "yes")
        except KeyboardInterrupt:
            approved = False
        if not approved:
            output.line("Cancelled. Nothing was run.")
            return False, None
        if approval_stamp(action, self.capture()) != stamp:
            output.line(
                "Workspace settings or the target folder changed while approval was pending. Nothing was run; please ask again."
            )
            return False, None
        previous_report = ui.latest_report()
        style = understanding.response_format if understanding else "auto"
        if action.name == "search" and style == "auto" and understanding is not None:
            style = "conversation"
        with ui.response_format(style):
            code = self.dispatch(action)
        try:
            after = self.capture()
            verified, checks = verify(action, before, after, code)
        except Exception:  # noqa: BLE001 - Boundary failure must be redacted and fail closed.
            verified = False
            checks = (
                "The command returned, but after-checks could not finish. Run searchify status or searchify report --verbose.",
            )
        report = ui.latest_report()
        produced = report if report is not previous_report else None
        memory.finished(action, code, verified, checks, produced)
        if verified and style in ("paragraph", "conversation") and produced is not None:
            return code == 0, produced
        output.heading("RESULT" if verified else "NEEDS ATTENTION")
        if action.name == "inspect_folder" and verified:
            output.line(
                "Done. Only the immediate entries were listed; no subfolders were opened and no file contents were read."
            )
        else:
            for check in checks:
                output.line("After: " + check)
        return code == 0 and verified, produced
