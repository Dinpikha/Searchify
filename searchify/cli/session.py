"""A local command assistant: propose -> inspect -> approve -> dispatch -> verify.

No shell execution, unattended replanning or raw-transcript persistence. Each of at most three steps needs approval.
"""

import re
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
    "/feedback shows session routing counts; /feedback reset forgets learned routes.",
    "/route shows the last workflow path without queries, file contents or credentials.",
    "/scan opens numbered choices for a bounded local content review of the discussed folder.",
    "Examples: which files here matter most?; inspect this folder; locate Searchify.",
    "I can register/configure folders, refresh the index, search, inspect status,",
    "preview/run sync, read reports, and produce review/organization proposals.",
    "I cannot delete original files, run shell scripts, or change global credentials.",
    "Plans use local Ollama. Commands run only after you approve the displayed plan.",
    "/help shows this guide. /exit offers continue/save/exit. Ctrl-D exits without saving.",
    "Saved summaries: searchify chat --list; resume with searchify chat --resume CHAT_ID.",
)


def exit_help(request):
    """Answer requests for exit instructions without asking the planner to choose a command."""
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
    """Read a wrapped, borderless turn using the shared workspace column."""
    from searchify.ui.chat_input import read_line

    output.line("")
    return read_line()


def _intro(state):
    """Show concise startup guidance and conditional problems, leaving detailed counts to status."""
    from searchify.ui.mascot import render_mascot

    render_mascot()
    output.heading("SEARCHIFY")
    output.line("Find files. Understand your folders. You approve every action.")
    output.line("Ollama · local only    /help · examples    /exit · leave")
    if state.database == "unavailable":
        output.line("Workspace unavailable — try searchify doctor --offline.")
    elif not state.folders:
        output.line("No folders added yet — ask me to add a folder.")
    if state.failed:
        output.line(f"{state.failed} files need attention — ask to check status.")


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


def _validated(proposal, context=None):
    """Recheck semantic compatibility and reconstruct any guidance from trusted capability facts."""
    checked = _validated_plan(proposal)
    if proposal.understanding is not None:
        from searchify.ai.intent import Understanding, understanding_from_data

        if not isinstance(proposal.understanding, Understanding):
            raise PlanError("The plan has an invalid user-understanding record.")
        meaning = understanding_from_data(proposal.understanding.data())
        if meaning.response_mode == "guidance" and (checked.action or checked.steps):
            raise PlanError(
                "A guidance question cannot execute an action. Nothing was run."
            )
        from searchify.ai.intent_planning import allowed_actions
        from searchify.cli.capabilities import planner_capabilities

        allowed = allowed_actions(meaning, planner_capabilities())
        actions = checked.steps or ((checked.action,) if checked.action else ())
        if (
            "sync_status" in meaning.information_needed
            and meaning.goal != "workflow"
            and any(
                action.name != "status"
                or not action.get("recorded")
                or not action.get("offline")
                or action.get("scan")
                for action in actions
            )
        ):
            raise PlanError(
                "A progress question must use recorded local status without scanning or contacting services. Nothing was run."
            )
        if "live_cloud_status" in meaning.information_needed and any(
            action.name != "status"
            or not action.get("live")
            or action.get("offline")
            or action.get("recorded")
            or action.get("scan")
            for action in actions
        ):
            raise PlanError(
                "Live cloud questions require an explicit read-only live status operation."
            )
        if {"sync_status", "live_cloud_status"}.intersection(
            meaning.information_needed
        ) and meaning.goal != "workflow":
            from searchify.ai.intent_planning import directory_subject

            requested_directory = directory_subject(meaning)
            scoped = requested_directory is not None
            if requested_directory and requested_directory.reference == "path":
                expected_path = Path(requested_directory.value).expanduser().absolute()
                if any(
                    Path(action.get("directory") or ".").expanduser().absolute()
                    != expected_path
                    for action in actions
                ):
                    raise PlanError(
                        "The progress plan changed the requested path. Nothing was run."
                    )
            if any(
                scoped != (action.get("directory") is not None) for action in actions
            ):
                raise PlanError(
                    "The progress plan changed the requested folder scope. Nothing was run."
                )
        if "sync_rule_review" in meaning.information_needed and any(
            action.name != "sync" or not action.get("directory") for action in actions
        ):
            raise PlanError(
                "A folder-rule sync workflow requires an explicit registered root. Nothing was run."
            )
        if "documentation_files" in meaning.information_needed and any(
            action.name != "inspect_folder" or not action.get("documentation")
            for action in actions
        ):
            raise PlanError(
                "Documentation requests must use the documentation filename lookup. Nothing was run."
            )
        if "immediate_only" in meaning.limits and any(
            action.get("documentation") or action.get("read_contents")
            for action in actions
        ):
            raise PlanError(
                "Documentation lookup opens documentation folders; this request permits top-level entries only. Nothing was run."
            )
        if meaning.requested_depth == "recursive" and any(
            action.name == "inspect_folder"
            and not action.get("documentation")
            and not action.get("read_contents")
            for action in actions
        ):
            raise PlanError(
                "The folder overview cannot include descendants recursively. Nothing was run; choose a particular subfolder or ask about content-summary processing."
            )
        if any(action.name not in allowed for action in actions):
            raise PlanError(
                "The proposed operation does not match the understood goal and subject. Nothing was run."
            )
        checked = replace(checked, understanding=meaning)
    if proposal.guidance is not None:
        from searchify.ai.guidance import Guidance, validate
        from searchify.cli.capabilities import planner_capabilities

        if (
            checked.intent != "conversation"
            or checked.topic != "guidance"
            or not checked.understanding
            or checked.understanding.response_mode != "guidance"
            or not isinstance(proposal.guidance, Guidance)
        ):
            raise PlanError(
                "Guidance cannot be combined with execution. Nothing was run."
            )
        checked = replace(
            checked,
            guidance=validate(
                proposal.guidance.data(), planner_capabilities(), context
            ),
        )
    elif checked.topic == "guidance":
        raise PlanError("No validated explanation was returned. Nothing was run.")
    return checked


def _run_step(
    action,
    locations,
    memory,
    location=None,
    requested_location=None,
    understanding=None,
    request="",
):
    """Delegate to the existing executor while preserving injectable capture and dispatch boundaries."""
    from searchify.cli.execution import CommandExecutor
    from searchify.services.conversation_context import bind_context

    with bind_context(memory.conversation_context):
        return CommandExecutor(capture_state=capture, dispatch=execute).run_step(
            action,
            locations,
            memory,
            location,
            requested_location,
            understanding,
            request,
        )


@output.centered_workspace()
def run(args, planner=None):
    """Run the interactive request/review/approval loop and optional summary lifecycle.

    Args:
        args: Parsed chat options, including fresh/resume/list controls.
        planner: Optional injected planner; the local implementation is created
            lazily for turns that cannot be answered from known state.

    Returns:
        CLI exit code. EOF exits without saving a summary; explicit exit offers
        continue/save/no-save choices. Listing history bypasses the input loop.

    Known-state replies and slash commands avoid unnecessary inference. Proposed
    commands are reconstructed and semantically checked before trusted execution.
    Each bounded step requires new approval; failures stop the remaining plan.
    No raw transcript or approval is automatically persisted.
    """
    import sqlite3

    from searchify.ui.chat_input import clear_history

    clear_history()
    from searchify.cli.chat_history import finish, list_saved, resources, start

    try:
        chat_store, chat_policy = resources()
        if getattr(args, "list_chats", False):
            list_saved(chat_store)
            return 0
    except (ValueError, OSError, sqlite3.Error):
        output.line(
            "Chat storage or context settings are unavailable. Check the chat budgets and local database permissions."
        )
        return 2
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
    memory.cwd = str(locations.index.cwd)
    from searchify.cli.routing_feedback import FeedbackRouter

    routing = FeedbackRouter()
    route_trace = ()
    try:
        start(args, memory, chat_store, chat_policy)
    except (ValueError, OSError, sqlite3.Error):
        if getattr(args, "resume", None):
            output.line(
                "That saved chat could not be loaded. Use searchify chat --list, or start with --fresh."
            )
            return 2
        output.line("Saved context could not be read. Starting a fresh chat.")
        start(type("FreshChat", (), {"fresh": True})(), memory, chat_store, chat_policy)
    memory.conversation_context.reconcile_roots(
        [folder.path for folder in state.folders]
    )
    output.line("Current folder: " + str(locations.index.cwd))
    clarifications = []
    while True:
        try:
            if memory.conversation_context.deferred_request is not None:
                request = memory.conversation_context.deferred_request
                memory.conversation_context.deferred_request = None
            else:
                request = _read_request().strip()
        except EOFError:
            output.line("Goodbye. No new chat summary was saved.")
            return 0
        except KeyboardInterrupt:
            routing.pending = None
            output.notice("cancelled", "Input cancelled. Type /exit to leave.")
            continue
        if not request:
            continue
        from searchify.cli.chat_history import summary_request

        summary_handled, summary_exit = summary_request(request, memory, chat_store)
        if summary_handled:
            if summary_exit:
                return 0
            continue
        if request.lower() in ("exit", "quit", "/exit", "/quit"):
            routing.pending = None
            if finish(memory, chat_store):
                return 0
            continue
        if request.lower() in ("help", "/help", "searchify help", "searchify --help"):
            routing.pending = None
            for value in HELP:
                output.line(value)
            continue
        phase = "preparing the request"
        resuming_steps = None
        resuming_goal = None
        try:
            request = checked_text(request)
            resolution = memory.conversation_context.begin_turn(
                request, locations.index.cwd
            )
            if resolution.kind == "folder" and resolution.folder:
                locations.selected = Path(resolution.folder)
            if resolution.kind == "workflow" and memory.workflow:
                if memory.workflow.state in ("completed", "cancelled"):
                    output.line(
                        "There is no unfinished workflow to resume. Tell me your next task."
                    )
                    continue
                if memory.workflow.goal_truncated:
                    memory.clarify(
                        request,
                        "The saved goal was shortened. Please restate the task and privacy limits before I resume.",
                    )
                    continue
                resuming_goal = memory.workflow.goal
                resuming_steps = tuple(
                    memory.workflow.remaining or memory.workflow.steps
                )
                output.line(
                    "I’ll replan the unfinished task. Previous approvals will not be reused."
                )
                request = (
                    memory.workflow.goal
                    + " Resume only remaining operations: "
                    + ", ".join(memory.workflow.remaining or memory.workflow.steps)
                )
                if memory.workflow.directory:
                    memory.directory = memory.workflow.directory
                memory.pending = None
            if request.lower() == "/route":
                routing.pending = None
                output.line(
                    " → ".join(route_trace)
                    if route_trace
                    else "No workflow has been planned yet."
                )
                continue
            if request.lower() in ("/feedback", "/feedback reset"):
                routing.pending = None
                if request.lower().endswith(" reset"):
                    routing.reset()
                output.line(routing.status())
                continue
            from searchify.cli.interaction import resolve_reply

            reply = resolve_reply(request, memory)
            if reply.consumed:
                # Acknowledging a read-only result may train the existing exact
                # route cache, but never approves a command or cloud access.
                feedback = (
                    routing.feedback(request)
                    if not memory.pending and request.casefold() in ("ok", "okay")
                    else None
                )
                output.line(
                    "Glad that helped."
                    if feedback and feedback[0] == "positive"
                    else reply.message
                )
                if reply.cancelled:
                    clarifications = []
                    routing.pending = None
                continue
            feedback = routing.feedback(request)
            if feedback:
                kind, consumed = feedback
                output.line(
                    "Glad that helped."
                    if kind == "positive"
                    else "I won’t reuse that route. Tell me what you wanted instead."
                )
                if consumed:
                    continue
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
                    leave = output.prompt(
                        "Would you like me to exit now? [y/N] "
                    ).strip().lower() in ("y", "yes")
                except KeyboardInterrupt:
                    leave = False
                if leave:
                    if finish(memory, chat_store):
                        return 0
                    continue
                output.line(
                    "You’re still in Searchify. What would you like to do next?"
                )
                continue
            from searchify.cli.personal_memory import handle as personal_request

            if not literal and personal_request(request, memory, chat_store):
                route_trace = ("known-state: personal memory",)
                continue
            from searchify.cli.context_followups import handle as context_followup
            from searchify.cli.review_followups import handle as review_followup
            from searchify.cli.review_followups import recover_current_folder
            from searchify.cli.search_diagnostics import followup as search_followup
            from searchify.cli.workload_estimate import handle as estimate_followup

            recovery = (
                None
                if literal
                else recover_current_folder(request, memory, locations.index.cwd)
            )
            if (
                not literal
                and recovery is None
                and (
                    context_followup(request, memory)
                    or estimate_followup(request, memory)
                    or search_followup(request, memory)
                    or review_followup(request, memory)
                )
            ):
                route_trace = ("known-state: grounded answer",)
                continue
            decision = None if literal or recovery else local_intent(request, memory)
            if decision is not None:
                route_trace = (
                    "known-state: "
                    + decision.intent
                    + "/"
                    + (decision.topic or "answer"),
                )
                if decision.intent == "environment" and decision.topic != "cwd":
                    state = capture()
                memory.requested(decision, request)
                respond(decision, request, memory, locations.index.cwd, state)
                continue
            before = capture()
            memory.conversation_context.reconcile_roots(
                [folder.path for folder in before.folders]
            )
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
            proposal = recovery or explicit_command(request)
            route_trace = (
                ("explicit CLI: " + proposal.action.name,)
                if proposal and proposal.action
                else ()
            )
            context = None
            if request.lower() == "/scan":
                docs = (
                    memory.last_report is not None
                    and dict(memory.last_report.coverage).get("operation")
                    == "documentation"
                )
                proposal = Proposal(
                    action=action_from_data(
                        "inspect_folder",
                        {
                            "directory": memory.directory or str(locations.index.cwd),
                            "documentation": docs,
                            "read_contents": True,
                        },
                    )
                )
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
                route_key = routing.key(
                    request, locations.index.cwd, memory.directory, before.fingerprint
                )
                from searchify.ai.search_request import mode_for
                from searchify.ai.status_components import (
                    requirements as status_requirements,
                )

                proposal = (
                    routing.lookup(route_key)
                    if not memory.pending
                    and not clarifications
                    and status_requirements(request) is None
                    and mode_for(request) is None
                    else None
                )
                if proposal is not None:
                    route_trace = ("acknowledged route cache: " + proposal.action.name,)
                    output.line(
                        "Using your previously acknowledged route; approval is still required."
                    )
                else:
                    with ui.activity("Understanding your request locally"):
                        try:
                            proposal = planner.propose(request, context)
                        finally:
                            observed_trace = getattr(planner, "last_trace", ())
                            if isinstance(observed_trace, tuple):
                                route_trace = observed_trace
            if not literal:
                from searchify.ai.request_limits import enforce_limits

                proposal = enforce_limits(proposal, request)
            proposal = _validated(proposal, context if not literal else None)
            memory.requested(proposal, request)
            if resuming_steps is not None:
                proposed = tuple(
                    step.name
                    for step in (
                        proposal.steps
                        or ((proposal.action,) if proposal.action else ())
                    )
                )
                if proposed and proposed != resuming_steps:
                    raise PlanError(
                        "The new plan does not match the unfinished operations. Restate the remaining task; no completed steps will be replayed."
                    )

            if proposal.steps:
                from searchify.ai.command_planner import requested_step_count

                expected = (
                    len(resuming_steps)
                    if resuming_steps is not None
                    else requested_step_count(
                        request, {"conversation": memory.context()}
                    )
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
                        status_question = bool(
                            {"sync_status", "live_cloud_status"}.intersection(
                                meaning.information_needed
                            )
                        )
                        target_options = {
                            "shallow": bool(meaning.limits) or status_question
                        }
                        if status_question:
                            target_options["historical"] = True
                        location = locations.prepare_target(
                            target, before.folders, **target_options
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
            continuing_goal = memory.pending is not None and not literal
            execution_request = (
                memory.pending["request"] + "\nClarification answer: " + request
                if continuing_goal
                else request
            )
            clarifications = []
            memory.pending = None
            memory.pending_name_recall = False
            success = False
            produced = None
            if proposal.after:
                output.line(
                    "Then: present "
                    + proposal.after.replace("-", " ")
                    + " using reported evidence only; no additional reads or AI calls."
                )
            memory.workflow = {
                "goal": output.literal(resuming_goal or execution_request)[:600],
                "goal_truncated": len(output.literal(execution_request)) > 600,
                "steps": [step.name for step in steps],
                "stage": 0,
                "directory": memory.directory,
                "state": "awaiting approval",
                "remaining": [step.name for step in steps],
            }
            for number, action in enumerate(steps, 1):
                memory.workflow.update(
                    stage=number, state="awaiting approval or running"
                )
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
                phase = "preparing or running " + action.name
                success, produced = _run_step(
                    action,
                    locations,
                    memory,
                    location if number == 1 else None,
                    scope,
                    proposal.understanding,
                    execution_request,
                )
                if not success:
                    memory.workflow.update(
                        state="interrupted"
                        if memory.last_result
                        and memory.last_result.get("exit_code") == 130
                        else "stopped",
                        remaining=[step.name for step in steps[number - 1 :]],
                    )
                    memory.remember(
                        request,
                        "Plan stopped; cancelled, blocked or verification failed.",
                    )
                    if len(steps) > 1:
                        output.line(
                            "Remaining steps cancelled. Nothing else will run automatically."
                        )
                    break
                memory.workflow.update(remaining=[step.name for step in steps[number:]])
            if success:
                memory.workflow.update(state="completed", remaining=[])
                if not literal and not continuing_goal:
                    route_key = routing.key(
                        request,
                        locations.index.cwd,
                        memory.directory,
                        before.fingerprint,
                    )
                    routing.stage(route_key, request, proposal, produced)
                memory.remember(
                    execution_request,
                    "Completed " + ", ".join(action.name for action in steps),
                )
                if proposal.after:
                    if produced is not None:
                        memory.after_steps(proposal.after)
                    else:
                        output.line(
                            "The last command produced no new file evidence to explain."
                        )
        except EOFError:
            output.notice("cancelled", "Cancelled. No unapproved command was run.")
            return 0
        except KeyboardInterrupt:
            if memory.workflow and memory.workflow.get("state") in (
                "awaiting approval or running",
                "running",
                "awaiting approval",
            ):
                memory.workflow["state"] = "interrupted"
            output.notice(
                "cancelled",
                "Cancelled. Check searchify status if a command was already running.",
            )
        except PlanError as error:
            if memory.workflow and memory.workflow.get("state") in (
                "awaiting approval or running",
                "running",
                "awaiting approval",
            ):
                memory.workflow["state"] = "blocked"
            output.notice("warning", str(error))
            memory.remember(request, "Validation stopped; no further command was run.")
        except Exception as error:  # noqa: BLE001 - Boundary failure must be redacted and fail closed.
            if memory.workflow and memory.workflow.get("state") in (
                "awaiting approval or running",
                "running",
                "awaiting approval",
            ):
                memory.workflow["state"] = "failed"
            output.notice(
                "error",
                "I could not complete this request: stopped while "
                + phase
                + ". Nothing else will run automatically.",
            )
            output.line(
                "Diagnostic: "
                + type(error).__name__
                + ". Use searchify doctor --offline to check configuration."
            )
            memory.remember(request, "Request failed; no automatic continuation.")
