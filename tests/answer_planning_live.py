"""Opt-in real local-model scenarios; synthetic context and no command execution."""

import json

from searchify.ai.command_planner import CommandPlanner

CASES = (
    (
        "tell me about the sync, through my desktop, how many files are summarized amd uploaded on the database?",
        "status",
        "Desktop",
    ),
    ("Has my Assignments folder finished syncing?", "status", "Assignments"),
    ("Show completed versus pending sync counts for Desktop", "status", "Desktop"),
    ("How many reports in my Reports folder have synced?", "status", "Reports"),
    ("How many of my registered files are still waiting to sync?", "status", None),
    ("What does the sync command do?", None, None),
    ("Sync my registered files now", "sync", None),
)


def main():
    context = {
        "location": {
            "working_directory": "/synthetic/Project",
            "working_directory_available": True,
            "working_directory_permitted": True,
        },
        "folders": [
            {"path": "/synthetic/" + name, "ai": "local-only", "sync": True}
            for name in ("Desktop", "Assignments", "Reports")
        ],
        "folder_count": 3,
        "conversation": {"history": []},
    }
    planner = CommandPlanner()
    failures = 0
    for request, expected, directory in CASES:
        print("REQUEST: " + request, flush=True)
        try:
            plan = planner.propose(request, context)
            action = plan.action
            passed = (action.name if action else None) == expected
            if expected == "status":
                passed = (
                    passed
                    and action.get("offline")
                    and not action.get("scan")
                    and action.get("recorded")
                    and action.get("directory") == directory
                )
            failures += not passed
            print(
                json.dumps(
                    {
                        "pass": bool(passed),
                        "action": action.name if action else None,
                        "arguments": dict(action.arguments) if action else {},
                        "understanding": plan.understanding.data(),
                    }
                ),
                flush=True,
            )
        except Exception as error:  # noqa: BLE001 - Only record failure type, never raw provider details.
            failures += 1
            print(
                json.dumps({"pass": False, "error_type": type(error).__name__}),
                flush=True,
            )
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
