"""A local command assistant: propose -> inspect -> approve -> dispatch -> verify.

No shell execution, unattended replanning or transcript persistence. Each of at most three steps needs approval.
"""

import os
import re
import shutil
from dataclasses import replace
from pathlib import Path

from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.cli.action_review import capture
from searchify.cli.actions import (
    MAX_STEPS,
    PlanError,
    Proposal,
    action_from_data,
    checked_text,
    explicit_command,
    proposal_from_data,
)
from searchify.cli.conversation import SessionMemory, local_intent, respond
from searchify.cli.location import (
    HERE,
    DirectoryContext,
    importance_request,
    overview_request,
)

HELP = (
    "Describe a task, ask a question, or paste a supported searchify command.",
    "Up to three planned commands can run in order; approve each separately.",
    "/details [number] expands the latest report without rerunning work.",
    "Examples: which files here matter most?; inspect this folder; locate Searchify.",
    "I can register/configure folders, refresh the index, search, inspect status,",
    "preview/run sync, read reports, and produce review/organization proposals.",
    "I cannot delete original files, run shell scripts, or change global credentials.",
    "Plans use local Ollama. Commands run only after you approve the displayed plan.",
    "/help shows this guide. /exit or Ctrl-D leaves. Ctrl-C cancels the current input.",
)


def exit_help(request):
    if re.search(
        r"\b(exit codes?|file|folder|directory|database|connection|loop|function)\b",
        request,
        re.IGNORECASE,
    ):
        return False
    return bool(
        re.search(
            r"\b(how|can|could|want|please|what|tell|explain)\b.*\b(exit|quit|leave|close)\b",
            request,
            re.IGNORECASE,
        )
        or re.fullmatch(
            r"(exit|quit|leave|close) (searchify|this session|the app)[.!?]?",
            request,
            re.IGNORECASE,
        )
    )


def _read_request():
    if os.getenv("TERM") == "dumb":
        return input("searchify> ")
    width = max(24, min(78, shutil.get_terminal_size(fallback=(80, 24)).columns - 2))
    output.line("╭─ Ask Searchify " + "─" * max(0, width - 16))
    try:
        return input("│ › ")
    finally:
        output.line("╰" + "─" * (width - 1))


def _intro(state):
    output.heading("SEARCHIFY")
    output.line("Tell me what you want to do. I’ll show a plan before running it.")
    folders = len(state.folders) if state.database != "unavailable" else "unknown"
    output.line(f"Registered directories: {folders}")
    indexed = (
        state.indexed
        if state.indexed is not None
        else "not created yet"
        if state.database == "not created"
        else "unknown"
    )
    output.line(f"Indexed file records: {indexed}")
    output.line("Command planning: Ollama · local only")
    output.line(
        f"Global file summaries: {state.summary_provider} · cloud AI {state.cloud_access}"
    )
    output.line("Assistant actions use local AI only, including sync and summaries.")
    if state.failed:
        output.line(
            f"Indexing: {state.failed} file(s) need attention — ask to inspect the report."
        )
    output.line("Type /help for examples, or /exit to leave.")
    output.line()


# Compatibility import: tests and custom callers can still inject session.execute.
from searchify.cli.execution import execute


def _validated_plan(proposal):
    """Also validate injected planners; never trust their argv or approval fields."""
    if not isinstance(proposal, Proposal):
        raise PlanError("The planner returned an invalid decision. Nothing was run.")
    if proposal.question and (
        proposal.action
        or proposal.steps
        or proposal.intent not in (None, "clarification")
    ):
        raise PlanError(
            "The planner mixed incompatible response types. Nothing was run."
        )
    if (proposal.action or proposal.steps) and proposal.intent not in (None, "command"):
        raise PlanError("The planner mixed a command with a conversational response.")
    if proposal.question:
        return proposal_from_data({"question": proposal.question})
    if proposal.action or proposal.steps:
        data = {"intent": "command"}
        if proposal.steps:
            data["steps"] = [
                {"action": step.name, "arguments": dict(step.arguments)}
                for step in proposal.steps
            ]
        else:
            data.update(
                action=proposal.action.name, arguments=dict(proposal.action.arguments)
            )
        if proposal.after:
            data["after"] = proposal.after
        if proposal.reason:
            data["reason"] = proposal.reason
        return proposal_from_data(data)
    data = {"intent": proposal.intent}
    for key in ("topic", "target", "result", "reason"):
        value = getattr(proposal, key)
        if value is not None:
            data[key] = value
    return proposal_from_data(data)


def _validated(proposal):
    checked = _validated_plan(proposal)
    if proposal.understanding is not None:
        from searchify.ai.intent import Understanding, understanding_from_data

        if not isinstance(proposal.understanding, Understanding):
            raise PlanError("The plan has an invalid user-understanding record.")
        meaning = understanding_from_data(proposal.understanding.data())
        from searchify.ai.intent_planning import allowed_actions
        from searchify.cli.capabilities import planner_capabilities

        allowed = allowed_actions(meaning, planner_capabilities())
        actions = checked.steps or ((checked.action,) if checked.action else ())
        if any(action.name not in allowed for action in actions):
            raise PlanError(
                "The proposed operation does not match the understood goal and subject. Nothing was run."
            )
        checked = replace(checked, understanding=meaning)
    return checked


def _run_step(
    action,
    locations,
    memory,
    location=None,
    requested_location=None,
    understanding=None,
):
    from searchify.cli.execution import CommandExecutor

    return CommandExecutor(capture_state=capture, dispatch=execute).run_step(
        action, locations, memory, location, requested_location, understanding
    )


def run(args, planner=None):
    if not output.is_interactive():
        output.line(
            "The assistant needs an interactive terminal. Existing searchify commands still work in scripts."
        )
        return 2
    try:
        import readline

        readline.set_auto_history(False)
    except (ImportError, AttributeError):
        pass
    try:
        state = capture()
    except Exception:  # noqa: BLE001 - Boundary failure must be redacted and fail closed.
        output.line(
            "The workspace could not be inspected. Try searchify doctor --offline."
        )
        return 1
    ui.clear_report()
    _intro(state)
    locations = DirectoryContext()
    memory = SessionMemory()
    output.line("Current folder: " + str(locations.index.cwd))
    clarifications = []
    while True:
        try:
            request = _read_request().strip()
        except EOFError:
            output.line("Goodbye. No further commands will run.")
            return 0
        except KeyboardInterrupt:
            output.line("Input cancelled. Type /exit to leave.")
            continue
        if not request:
            continue
        if request.lower() in ("exit", "quit", "/exit", "/quit"):
            output.line("Goodbye.")
            return 0
        if request.lower() in ("help", "/help", "searchify help", "searchify --help"):
            for value in HELP:
                output.line(value)
            continue
        try:
            request = checked_text(request)
            if request.split()[0].lower() == "/details":
                pieces = request.split()
                if len(pieces) > 2:
                    output.line("Use /details or /details NUMBER.")
                else:
                    selection = pieces[1] if len(pieces) == 2 else None
                    ui.show_details(selection)
                    if (
                        selection
                        and selection.isdecimal()
                        and 1 <= int(selection) <= len(memory.files)
                    ):
                        memory.previous_file = memory.selected_file
                        memory.selected_file = memory.files[int(selection) - 1]
                        memory.subject = "file"
                    elif (
                        selection
                        and selection.isdecimal()
                        and ui.latest_report()
                        and 1 <= int(selection) <= len(ui.latest_report().details)
                    ):
                        memory.selected_file = None
                        memory.previous_file = None
                        memory.subject = "results"
                        output.line(
                            "Follow-up memory covers the first 50 results. Narrow the query to discuss another result."
                        )
                continue
            literal = request.startswith("searchify ")
            if not literal and exit_help(request):
                output.line(
                    "Type /exit or /quit, or press Ctrl-D, to leave Searchify. Ctrl-C cancels the current input."
                )
                try:
                    leave = input(
                        "Would you like me to exit now? [y/N] "
                    ).strip().lower() in ("y", "yes")
                except KeyboardInterrupt:
                    leave = False
                if leave:
                    output.line("Goodbye.")
                    return 0
                output.line(
                    "You’re still in Searchify. What would you like to do next?"
                )
                continue
            decision = None if literal else local_intent(request, memory)
            if decision is not None:
                if decision.intent == "environment" and decision.topic != "cwd":
                    state = capture()
                respond(decision, request, memory, locations.index.cwd, state)
                continue
            before = capture()
            reply_path = None
            if memory.pending:
                candidate = Path(request.strip("\"'")).expanduser()
                from searchify.core.directory_discovery import permitted

                if (
                    candidate.is_absolute()
                    and permitted(candidate)
                    and candidate.is_dir()
                ):
                    reply_path = candidate
                    locations.selected = candidate
                    memory.directory = str(candidate)
            proposal = explicit_command(request)
            location = None
            if proposal is None:
                if HERE.search(request):
                    locations.selected = locations.index.cwd
                if planner is None:
                    from searchify.ai.command_planner import CommandPlanner

                    planner = CommandPlanner()
                context = before.context(memory.last_command)
                context["location"] = locations.context()
                memory.directory = (
                    str(locations.selected) if locations.selected else memory.directory
                )
                context["conversation"] = memory.context()
                if clarifications:
                    context["clarification_history"] = list(clarifications)
                with ui.activity("Understanding your request locally"):
                    proposal = planner.propose(request, context)
            if not literal:
                from searchify.ai.request_limits import enforce_limits

                proposal = enforce_limits(proposal, request)
            proposal = _validated(proposal)
            if proposal.steps:
                from searchify.ai.command_planner import requested_step_count

                expected = requested_step_count(
                    request, {"conversation": memory.context()}
                )
                if expected is None or expected != len(proposal.steps):
                    raise PlanError(
                        "The proposed sequence does not match explicitly requested steps. Nothing was run."
                    )
            if (
                proposal.question
                and reply_path is not None
                and memory.pending
                and re.fullmatch(
                    r"(add|register) (a )?(folder|directory)",
                    memory.pending["request"].strip(),
                    re.IGNORECASE,
                )
            ):
                proposal = Proposal(
                    action=action_from_data(
                        "add_folder", {"directory": str(reply_path)}
                    )
                )
            if proposal.understanding is not None:
                memory.understanding = proposal.understanding.data()
                if proposal.action or proposal.steps:
                    meaning = proposal.understanding
                    from searchify.ai.intent_planning import directory_subject

                    target = directory_subject(meaning)
                    if target is not None and target.reference in (
                        "current",
                        "named",
                        "path",
                        "selected",
                    ):
                        location = locations.prepare_target(
                            target, before.folders, shallow=bool(meaning.limits)
                        )
            elif not literal and (
                proposal.action
                or proposal.steps
                or (
                    proposal.question
                    and (
                        importance_request(request, clarifications)
                        or overview_request(request, clarifications)
                    )
                )
            ):
                # Compatibility for external/injected legacy proposers only.
                from searchify.ai.request_limits import explicit_limits

                if explicit_limits(request):
                    from searchify.ai.intent import Subject

                    raw = proposal.action.get("directory") if proposal.action else None
                    if raw:
                        reference = (
                            "current"
                            if raw == "."
                            else "path"
                            if "/" in raw
                            else "named"
                        )
                        location = locations.prepare_target(
                            Subject(
                                "directory",
                                reference,
                                raw if reference != "current" else None,
                            ),
                            before.folders,
                            shallow=True,
                        )
                else:
                    location = locations.prepare(request, before.folders)
            if proposal.intent in (
                "conversation",
                "environment",
                "follow-up",
                "unsupported",
            ):
                respond(proposal, request, memory, locations.index.cwd, before)
                continue
            if (
                proposal.understanding is None
                and importance_request(request, clarifications)
                and (
                    proposal.question
                    or (proposal.action and proposal.action.name == "inspect_folder")
                )
            ):
                known = locations.context()
                if known["resolved_directory"] or not known["last_directory_search"]:
                    directory = (
                        (proposal.action.get("directory") if proposal.action else None)
                        or known["resolved_directory"]
                        or known["working_directory"]
                    )
                    proposal = Proposal(
                        action=action_from_data("importance", {"directory": directory}),
                        after=proposal.after,
                    )
            if (
                proposal.understanding is None
                and proposal.question
                and overview_request(request, clarifications)
            ):
                known = locations.context()
                if known["resolved_directory"] or not known["last_directory_search"]:
                    proposal = Proposal(
                        action=action_from_data(
                            "inspect_folder",
                            {
                                "directory": known["resolved_directory"]
                                or known["working_directory"]
                            },
                        )
                    )
            if not literal:
                proposal = enforce_limits(proposal, request)
            if proposal.question:
                memory.clarify(request, proposal.question)
                clarifications = (
                    clarifications
                    + [{"request": request, "question": proposal.question}]
                )[-3:]
                continue
            steps = proposal.steps or (proposal.action,)
            if not 1 <= len(steps) <= MAX_STEPS:
                raise PlanError("A plan can contain at most three commands.")
            # Validate the entire sequence before the first approval or execution.
            steps = tuple(
                action_from_data(step.name, dict(step.arguments)) for step in steps
            )
            clarifications = []
            memory.pending = None
            success = False
            produced = None
            if proposal.after:
                output.line(
                    "Then: present "
                    + proposal.after.replace("-", " ")
                    + " using reported evidence only; no additional reads or AI calls."
                )
            for number, action in enumerate(steps, 1):
                if len(steps) > 1:
                    output.line(
                        f"Step {number}/{len(steps)} · separate approval required"
                    )
                scope = (
                    None
                    if re.search(
                        r"\ball (registered )?(folders|directories|roots)\b",
                        request,
                        re.IGNORECASE,
                    )
                    else location
                )
                success, produced = _run_step(
                    action,
                    locations,
                    memory,
                    location if number == 1 else None,
                    scope,
                    proposal.understanding,
                )
                if not success:
                    memory.remember(
                        request,
                        "Plan stopped; cancelled, blocked or verification failed.",
                    )
                    if len(steps) > 1:
                        output.line(
                            "Remaining steps cancelled. Nothing else will run automatically."
                        )
                    break
            if success:
                memory.remember(
                    request, "Completed " + ", ".join(action.name for action in steps)
                )
                if proposal.after:
                    if produced is not None:
                        memory.after_steps(proposal.after)
                    else:
                        output.line(
                            "The last command produced no new file evidence to explain."
                        )
        except EOFError:
            output.line("Cancelled. No unapproved command was run.")
            return 0
        except KeyboardInterrupt:
            output.line(
                "Cancelled. Check searchify status if a command was already running."
            )
        except PlanError as error:
            output.line(str(error))
            memory.remember(request, "Validation stopped; no further command was run.")
        except Exception:  # noqa: BLE001 - Boundary failure must be redacted and fail closed.
            output.line(
                "I could not complete that request. Nothing else will run automatically."
            )
            output.line(
                "For planning, start Ollama and check SEARCHIFY_COMMAND_MODEL. Use searchify doctor --offline for configuration help."
            )
            memory.remember(request, "Request failed; no automatic continuation.")
