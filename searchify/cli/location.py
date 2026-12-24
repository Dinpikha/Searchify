"""Resolve ordinary folder references locally before asking users for absolute paths."""

import re
from pathlib import Path

from searchify.cli import output
from searchify.cli import presentation as ui
from searchify.cli.actions import PlanError, action_from_data
from searchify.core.directory_discovery import DirectoryIndex, permitted

HERE = re.compile(
    r"\b(here|current (?:working )?(?:folder|directory|path)|this (?:folder|directory))\b",
    re.IGNORECASE,
)
STOP = {
    "a",
    "the",
    "my",
    "this",
    "that",
    "current",
    "working",
    "which",
    "what",
    "your",
    "some",
    "all",
    "new",
    "same",
    "first",
    "registered",
    "show",
    "add",
    "register",
    "configure",
    "remove",
    "inspect",
    "list",
    "find",
}


def folder_name(request):
    quoted = re.search(
        r'["\']([^"\']+)["\']\s+(?:folder|directory)\b', request, re.IGNORECASE
    )
    if quoted:
        return quoted.group(1)
    named = re.search(
        r'\b(?:folder|directory)\s+(?:named|called)\s+["\']?([\w.-]+)',
        request,
        re.IGNORECASE,
    )
    if named:
        return named.group(1)
    words = re.findall(r"\b([\w.-]+)\s+(?:folder|directory)\b", request, re.IGNORECASE)
    return next((word for word in words if word.casefold() not in STOP), None)


def overview_request(request, history):
    text = request
    if HERE.search(request):
        text = " ".join([*(item["request"] for item in history), request])
    return bool(
        re.search(
            r"most important|important file|entry ?point|where.*start|overview",
            text,
            re.IGNORECASE,
        )
    ) and not re.search(
        r"\b(delete|remove|move|rename|overwrite)\b", request, re.IGNORECASE
    )


def importance_request(request, history=()):
    text = request
    if HERE.search(request):
        text = " ".join([*(item["request"] for item in history), request])
    return bool(
        re.search(
            r"most important|important files?|rank.*files?|files?.*matter|central modules?",
            text,
            re.IGNORECASE,
        )
    ) and not re.search(
        r"\b(delete|remove|move|rename|overwrite)\b", request, re.IGNORECASE
    )


class DirectoryContext:
    def __init__(self, index=None):
        self.index = index or DirectoryIndex()
        self.selected = None
        self.last_search = None

    def _choose(self, matches, approximate=False):
        if not matches:
            return None
        if len(matches) == 1 and not approximate:
            output.line("Found folder: " + str(matches[0]))
            return matches[0]
        shown = matches[:8]
        output.line(
            "I found similar folder names. Please confirm which folder you mean."
            if approximate
            else "I found multiple matching folders. Which one do you mean?"
        )
        for number, path in enumerate(shown, 1):
            output.line(f"  {number}. {path}")
        if len(matches) > len(shown):
            output.line(
                f"  {len(matches) - len(shown)} more matches; narrow the name or location if needed."
            )
        while True:
            answer = output.prompt(
                f"Choose 1–{len(shown)}, or Enter to cancel: "
            ).strip()
            if not answer:
                raise PlanError("Folder selection cancelled. No command was run.")
            if answer.isdecimal() and 1 <= int(answer) <= len(shown):
                return shown[int(answer) - 1]
            output.line("Enter a listed number, or press Enter to cancel.")

    def prepare(self, request, folders):
        cwd = self.index.cwd
        referenced = bool(HERE.search(request) or folder_name(request))
        if HERE.search(request):
            self.selected = cwd
            output.line("Using current folder: " + str(cwd))
        else:
            name = folder_name(request)
            if name:
                with ui.activity(f"Finding folders named {name}"):
                    found = self.index.find(
                        name, known=[folder.path for folder in folders]
                    )
                self.last_search = {
                    "name": name,
                    "visited": found.visited,
                    "limited": found.limited,
                    "matches": [str(path) for path in found.matches[:8]],
                }
                output.line(
                    f"Checked {found.visited} directories; this search is bounded, so other matches may exist."
                )
                self.selected = self._choose(found.matches, found.approximate)
                if self.selected is None:
                    output.line(
                        "No match in this bounded search. Ask to locate the folder under a broader location, or use “here”."
                    )
        context = self.context()
        context["reference_resolved"] = referenced and self.selected is not None
        return context

    def prepare_target(self, target, folders, shallow=False, historical=False):
        """Ground a typed directory subject; natural-language prefixes are irrelevant."""
        if historical and target.reference == "named":
            # Missing registrations still identify historical records. Filtering
            # them out would silently make another same-name folder the winner.
            candidates = [self.index.cwd, *(Path(folder.path) for folder in folders)]
            if self.selected:
                candidates.append(self.selected)
            choices, identities = [], set()
            for path in candidates:
                if path.name.casefold() != target.value.casefold() or not permitted(
                    path
                ):
                    continue
                try:
                    stat = path.stat()
                    identity = (stat.st_dev, stat.st_ino)
                except OSError:
                    identity = ("unavailable", str(path.absolute()))
                if identity not in identities:
                    identities.add(identity)
                    choices.append(path.absolute())
            if choices:
                selected = self._choose(tuple(choices))
                context = self.context()
                self.selected = selected
                context.update(
                    reference_resolved=True, resolved_directory=str(selected)
                )
                return context
        if target.reference == "current":
            self.selected = self.index.cwd
        elif target.reference == "selected":
            if self.selected is None:
                raise PlanError(
                    "No folder has been selected. Give a folder name/path or say here."
                )
        elif target.reference == "path":
            path = Path(target.value).expanduser()
            if not path.is_absolute():
                path = self.index.cwd / path
            if not permitted(path):
                raise PlanError("This is a protected or excluded location.")
            self.selected = path
        elif target.reference == "named":
            with ui.activity("Locating the discussed folder"):
                known = [folder.path for folder in folders]
                if self.selected:
                    known.append(self.selected)
                selected_matches = (
                    self.selected
                    and self.selected.name.casefold() == target.value.casefold()
                )
                found = (
                    self.index.find_immediate(target.value, known=known)
                    if shallow or selected_matches
                    else self.index.find(target.value, known=known)
                )
            self.last_search = {
                "name": target.value,
                "visited": found.visited,
                "limited": found.limited,
                "matches": [str(path) for path in found.matches[:8]],
            }
            self.selected = self._choose(found.matches, found.approximate)
            if self.selected is None:
                raise PlanError(
                    "I could not find that folder without searching inside other folders. Give its full path so I can respect your request."
                    if shallow
                    else "No matching folder was found in the bounded search. Give its full path or another search location."
                )
        selected = self.selected
        context = self.context()
        if historical and selected is not None:
            self.selected = selected
            context["resolved_directory"] = str(selected)
        context["reference_resolved"] = self.selected is not None
        return context

    def context(self, include_nearby=False):
        if self.selected is not None and not self.selected.is_dir():
            self.selected = None
        return {
            "reference_resolved": False,
            "working_directory": str(self.index.cwd),
            "working_directory_permitted": permitted(self.index.cwd),
            "working_directory_available": self.index.cwd.is_dir(),
            "current_folder_name": self.index.cwd.name,
            "nearby_directories": self.index.nearby() if include_nearby else [],
            "resolved_directory": str(self.selected) if self.selected else None,
            "last_directory_search": self.last_search,
            "note": "Directories can be located/inspected without registration. Discovery is bounded, not exhaustive.",
        }

    def resolve_action(self, action, folders):
        root = action.get("root")
        if root is not None:
            root_path = Path(root).expanduser()
            if not root_path.is_absolute():
                root_path = self.index.cwd / root_path
            if not permitted(root_path) or not root_path.is_dir():
                raise PlanError("The search root is unavailable or protected.")
            values = dict(action.arguments)
            values["root"] = str(root_path.absolute())
            action = action_from_data(action.name, values)
        raw = action.get("directory")
        if raw is None:
            return action
        path = Path(raw).expanduser()
        if raw.casefold() in (
            "here",
            "this folder",
            "current directory",
            "current folder",
            ".",
        ):
            path = self.index.cwd
        elif not path.is_absolute():
            candidate = self.index.cwd / path
            if candidate.is_dir() and not candidate.is_symlink():
                path = candidate
            else:
                with ui.activity("Finding the target folder"):
                    found = self.index.find(
                        raw, known=[folder.path for folder in folders]
                    )
                selected = self._choose(found.matches, found.approximate)
                if selected is None:
                    raise PlanError(
                        "I could not locate that folder in the bounded search. Try “here” or search under a different root."
                    )
                path = selected
        if not permitted(path):
            raise PlanError(
                "This is a protected or excluded location. No inspection or command was started."
            )
        if path.is_symlink():
            raise PlanError(
                "Folder discovery does not follow symbolic links. Choose its original folder."
            )
        self.selected = path.resolve()
        values = dict(action.arguments)
        values["directory"] = str(self.selected)
        return action_from_data(action.name, values)
