"""Bounded session memory and deterministic answers to known-state questions.

File references come only from successful trusted command reports. Evidence is
untrusted display data, never instructions, command arguments or planner policy.
"""

import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.cli.actions import Proposal


@dataclass(frozen=True)
class FileReference:
    path: str
    kind: str
    evidence: tuple[str, ...] = ()


NEW_TASK = re.compile(
    r"\b(find|search|index|sync|register|add|inspect|analyze|analyse)\b", re.IGNORECASE
)

ORDINALS = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
}


def result_number(request):
    text = request.casefold()
    for word, number in ORDINALS.items():
        if re.search(r"\b" + word + r"\b", text):
            return number
    match = re.search(
        r"(?:\b(?:result|file|number)\s*|#)(\d+)\b|\b(\d+)(?:st|nd|rd|th)\b", text
    )
    if match:
        return int(match[1] or match[2])
    return int(text) if text.isdecimal() else None


def local_intent(request, memory):
    """Narrow fast paths; varied/unknown language is still interpreted by Ollama."""
    text = re.sub(r"[^\w\s]", "", request.casefold()).strip()
    text = " ".join(text.split())
    if re.fullmatch(
        r"(hi+|hello|hey|hiya|yo|good morning|good evening|thanks|thank you)", text
    ):
        return Proposal(intent="conversation", topic="greeting")
    if text in (
        "where am i",
        "wher am i",
        "where are we",
        "where r we",
        "pwd",
        "what directory are we in",
        "which directory are we in",
        "what folder am i in",
        "what is my current directory",
        "whats my current directory",
        "current working directory",
    ):
        return Proposal(intent="environment", topic="cwd")
    if re.search(r"\b(where|location|path)\b", text) and re.search(
        r"\b(this|that|selected|discussed) (folder|directory)\b", text
    ):
        return Proposal(intent="environment", topic="discussed-directory")
    if text in (
        "what can you do",
        "what commands are available",
        "show commands",
        "help me",
    ):
        return Proposal(intent="conversation", topic="help")
    if text in ("what is searchify", "what does searchify do"):
        return Proposal(intent="conversation", topic="about")
    if text in (
        "which ai provider is active",
        "which provider is active",
        "is ai local",
        "is cloud enabled",
        "what are my privacy settings",
    ):
        return Proposal(intent="environment", topic="privacy")
    if text in (
        "how is indexing",
        "is indexing healthy",
        "what is indexing status",
        "how many files are indexed",
    ):
        return Proposal(intent="environment", topic="status")
    if text in (
        "which folders are registered",
        "show registered folders",
        "what folders have i registered",
    ):
        return Proposal(intent="environment", topic="directories")
    if re.search(r"\b(delete|erase|wipe|rm)\b", text) and not re.search(
        r"\b(registration|unregister|cache|metadata)\b", text
    ):
        return Proposal(intent="unsupported")
    if re.search(r"\b(previous|last) command\b", text):
        return Proposal(intent="follow-up", topic="previous-command")
    if (
        re.search(r"\b(previous|last) (result|operation|outcome)\b", text)
        and result_number(text) is None
    ):
        return Proposal(intent="follow-up", topic="previous-result")
    if re.search(r"\b(folder|directory)\b", text):
        return None  # Explicit filesystem subjects need semantic interpretation.
    number = result_number(text)
    if (
        memory.pending
        and memory.pending.get("kind") == "result"
        and not NEW_TASK.search(text)
        and (number is not None or text in ("it", "that one", "the previous one"))
    ):
        return Proposal(
            intent="follow-up", topic=memory.pending["topic"], result=number
        )
    # Explicit new requests such as finding files are not follow-up answers.
    if (
        re.search(r"\b(it|that|this|one|file|result)\b", text)
        and re.search(r"\b(why|explain|where|located|location|does|about)\b", text)
        and not NEW_TASK.search(text)
    ):
        return Proposal(
            intent="follow-up",
            topic="location"
            if re.search(r"\b(where|located|location|path)\b", text)
            else "explain",
            result=number,
        )
    return None


class SessionMemory:
    def __init__(self):
        self.history = deque(maxlen=6)
        self.pending = None
        self.last_plan = None
        self.last_command = None
        self.last_result = None
        self.files = ()
        self.selected_file = None
        self.previous_file = None
        self.directory = None
        self.subject = None
        self.subject_action = None
        self.understanding = None

    def remember(self, request, response):
        self.history.append(
            {
                "user": output.literal(request)[:400],
                "response": output.literal(response)[:400],
            }
        )

    def context(self):
        return {
            "history": list(self.history),
            "last_understanding": self.understanding,
            "discussed_directory": self.directory,
            "selected_file": self.selected_file.path if self.selected_file else None,
            "previous_file": self.previous_file.path if self.previous_file else None,
            "results": [
                {"number": n, "path": ref.path, "kind": ref.kind}
                for n, ref in enumerate(self.files[:20], 1)
            ],
            "last_plan": list(self.last_plan.argv) if self.last_plan else None,
            "last_command": list(self.last_command.argv) if self.last_command else None,
            "last_result": self.last_result,
            "pending_clarification": self.pending,
            "discussed_subject": self.subject,
            "explained_capability": self.subject_action,
            "interaction_state": "awaiting_clarification"
            if self.pending
            else "awaiting_request",
        }

    def planned(self, action):
        self.last_plan = action
        self.subject = "command"
        self.subject_action = action.name

    def finished(self, action, code, verified, checks, report):
        self.last_command = action
        self.last_result = {
            "action": action.name,
            "exit_code": code,
            "verified": verified,
            "checks": [output.literal(value)[:200] for value in checks[:3]],
        }
        self.pending = None
        if code == 0 and report is not None:
            self.subject = "results"
            self.files = tuple(report.references[:50])
            self.selected_file = None
            self.previous_file = None

    def clarify(self, request, question, kind="model", topic=None):
        repeated = (
            self.pending and self.pending["question"].casefold() == question.casefold()
        )
        self.pending = {
            "request": request[:400],
            "question": question[:400],
            "kind": kind,
            "topic": topic,
        }
        answer = (
            "I could not resolve that answer. Try a listed result number, a full folder path, or a literal searchify command."
            if repeated
            else "Question: " + question
        )
        output.line(answer)
        self.remember(request, answer)

    def _choose_file(self, number, request, topic):
        if number is not None:
            if not 1 <= number <= len(self.files):
                self.clarify(
                    request,
                    f"Choose a result from 1–{len(self.files)} in the last successful report.",
                    "result",
                    topic,
                )
                return None
            selected = self.files[number - 1]
        elif (
            re.search(r"\bprevious one\b", request, re.IGNORECASE)
            and self.previous_file
        ):
            selected = self.previous_file
        elif self.selected_file:
            selected = self.selected_file
        elif len(self.files) == 1:
            selected = self.files[0]
        else:
            choices = "; ".join(
                f"{n}. {Path(ref.path).name}" for n, ref in enumerate(self.files[:5], 1)
            )
            self.clarify(
                request, "Which result do you mean? " + choices, "result", topic
            )
            return None
        if selected != self.selected_file:
            self.previous_file = self.selected_file
        self.selected_file = selected
        self.subject = "file"
        self.pending = None
        return selected

    def follow_up(self, proposal, request):
        if proposal.topic == "previous-command":
            output.line(
                "Last executed command: " + self.last_command.command
                if self.last_command
                else "No command has run in this session."
            )
            return
        if proposal.topic == "previous-result":
            if self.last_result:
                output.line(
                    f"Last command: {self.last_result['action']} · exit {self.last_result['exit_code']} · verification {'passed' if self.last_result['verified'] else 'needs attention'}"
                )
                for check in self.last_result["checks"]:
                    output.line(check)
            else:
                output.line("No command result is available yet.")
            return
        explicit_file = proposal.result is not None or bool(
            re.search(r"\b(file|result|first|second|third)\b", request, re.IGNORECASE)
        )
        if (
            not explicit_file
            and self.subject == "application"
            and proposal.topic == "explain"
        ):
            output.line(
                "Searchify helps you find and understand local files. I plan locally and ask before running commands."
            )
            return
        if not explicit_file and self.subject == "directory" and self.directory:
            output.line("Discussed folder: " + self.directory)
            if proposal.topic == "explain":
                output.line(
                    "I know its location; an approved inspection or importance review can explain its files."
                )
            return
        if (
            not explicit_file
            and self.subject == "command"
            and self.subject_action
            and proposal.topic == "explain"
        ):
            from searchify.cli.actions import DESCRIPTIONS

            output.line(self.subject_action + ": " + DESCRIPTIONS[self.subject_action])
            output.line(
                "This describes the capability, not an assertion that it succeeded."
            )
            return
        if not self.files:
            if proposal.topic == "location" and self.directory:
                output.line("Discussed folder: " + self.directory)
                return
            if self.last_plan and proposal.topic == "explain":
                output.line(self.last_plan.command + ": " + self.last_plan.description)
                output.line(
                    "This explains the command’s capability; it does not claim that it succeeded."
                )
            else:
                output.line(
                    "No file result is available yet. Ask to inspect this folder or run an importance review."
                )
            return
        ref = self._choose_file(proposal.result, request, proposal.topic)
        if ref is None:
            return
        if proposal.topic == "location":
            output.line("Location: " + ref.path)
        else:
            ui.report(
                "FILE EVIDENCE",
                summary=(("File", ref.path),),
                columns=("Evidence",),
                rows=[(value,) for value in ref.evidence[:6]],
                notes=(
                    "From the previous approved result; no new file reads or AI calls.",
                    "Static importance evidence explains architectural relevance, not complete runtime behavior."
                    if ref.kind == "importance"
                    else "Only previously observed metadata or stored descriptions are available.",
                ),
                remember=False,
            )
        self.remember(request, "Discussed " + ref.path)

    def after_steps(self, operation):
        if operation == "show-python-files":
            files = [
                ref
                for ref in self.files
                if Path(ref.path).suffix.casefold() == ".py" and ref.kind != "folder"
            ]
            ui.report(
                "PYTHON FILES OBSERVED",
                summary=(("Shown", str(len(files))),),
                columns=("#", "File"),
                rows=[(str(n), ref.path) for n, ref in enumerate(files, 1)],
                details=[(ref.path, *ref.evidence) for ref in files],
                references=files,
                notes=(
                    "Filtered from the approved listing only; unlisted entries/subfolders were not searched.",
                ),
            )
            self.subject = "results"
            self.files = tuple(files)
            self.selected_file = None
            self.previous_file = None
            return
        files = [
            ref
            for ref in self.files
            if ref.kind != "folder"
            and (
                operation != "explain-first-python"
                or Path(ref.path).suffix.casefold() == ".py"
            )
        ]
        if not files:
            output.line(
                "No matching file was reported by the approved operation. There is no supported evidence to explain."
            )
            return
        chosen = files[0]
        self.selected_file = chosen
        self.subject = "file"
        self.follow_up(
            Proposal(intent="follow-up", topic="explain"), "Explain the selected result"
        )


def respond(proposal, request, memory, cwd, state=None):
    """Answers are derived from trusted metadata, never model-supplied prose."""
    if proposal.intent == "follow-up":
        memory.follow_up(proposal, request)
        return
    if proposal.intent == "unsupported":
        output.line(
            "That operation is not available here. I can search, inspect, review and manage registrations; I cannot edit/delete originals, run shell scripts or use cloud AI. Type /help for supported tasks."
        )
        memory.remember(request, "Unsupported operation; nothing ran.")
        return
    if proposal.intent == "conversation":
        if proposal.topic != "greeting" or memory.subject is None:
            memory.subject = "application"
        if proposal.topic == "greeting":
            answer = (
                "You’re welcome. Ask another question whenever you’re ready."
                if re.fullmatch(r"(thanks|thank you)[.! ]*", request, re.IGNORECASE)
                else "Hi! Ask me to find a file, inspect this folder, or explain which files matter most."
            )
        elif proposal.topic == "about":
            answer = "Searchify helps you find and understand local files. I plan locally and ask before running commands."
        elif proposal.topic == "capability" and proposal.target:
            from searchify.cli.capabilities import planner_capabilities

            item = next(
                item for item in planner_capabilities() if item["id"] == proposal.target
            )
            memory.subject = "command"
            memory.subject_action = proposal.target
            answer = (
                item["command"] + ": " + item["purpose"] + " " + item["limitations"]
            )
        else:
            answer = "Try: inspect this folder; which files matter most?; find invoice files; register ~/Documents; preview a sync. Use searchify help for all real CLI commands. /details expands the last report; /exit leaves."
    elif proposal.topic == "cwd":
        memory.directory = str(cwd)
        memory.subject = "directory"
        answer = "You're currently in " + str(cwd)
    elif proposal.topic == "discussed-directory":
        memory.subject = "directory"
        answer = "Discussed folder: " + (memory.directory or str(cwd))
    elif proposal.topic == "directories":
        answer = (
            (
                "Registered directories: "
                + str(len(state.folders))
                + "\n"
                + "\n".join(folder.path for folder in state.folders[:20])
            )
            if state.database != "unavailable"
            else "Registered directories could not be read. Try searchify doctor --offline."
        )
    elif proposal.topic == "privacy":
        answer = f"Assistant AI: Ollama, local only. Global summary provider: {state.summary_provider}; cloud policy: {state.cloud_access}. Folder restrictions remain enforced."
    else:
        answer = f"Indexed records: {state.indexed if state.indexed is not None else 'unknown'}; failed files: {state.failed if state.failed is not None else 'unknown'}. Use searchify status for full checks."
    output.line(answer)
    memory.remember(request, answer)
