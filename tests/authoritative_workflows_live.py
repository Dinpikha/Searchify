"""Opt-in real local router/workflow checks; synthetic context, no execution."""

from searchify.ai.command_planner import CommandPlanner
from searchify.ai.request_limits import enforce_limits
from searchify.cli.session import _validated


def main():
    planner = CommandPlanner()
    context = {
        "location": {
            "working_directory": "/synthetic/Searchify",
            "resolved_directory": "/synthetic/Searchify",
        },
        "conversation": {
            "discussed_directory": "/synthetic/Searchify",
            "history": [],
            "previous_result_coverage": {
                "verified": True,
                "capability": "inspect_folder",
                "coverage": {"depth": "immediate", "operation": "inspect_folder"},
            },
        },
        "folders": [{"path": "/synthetic/Searchify", "ai": "local-only", "sync": True}],
        "folder_count": 1,
    }
    failures = 0
    for request, expected_action, expected_topic in (
        ("can you tell me what searchify does?", None, "about"),
        ("What is this app meant to help me accomplish?", None, "about"),
        ("Where are my biology notes in this folder?", "search", None),
        ("Find documentation explaining the Searchify project", "inspect_folder", None),
        (
            "Sync Searchify, exclude env/cache/system files and review the rules first",
            "sync",
            None,
        ),
        ("How many files have synced in Searchify?", "status", None),
        ("How do I include subfolders in that summary?", None, "guidance"),
    ):
        print("REQUEST: " + request, flush=True)
        try:
            proposal = _validated(
                enforce_limits(planner.propose(request, context), request), context
            )
            passed = (
                proposal.action.name if proposal.action else None
            ) == expected_action
            if expected_topic:
                passed = passed and proposal.topic == expected_topic
            if expected_action in ("sync", "status"):
                passed = passed and bool(proposal.action.get("directory"))
            if expected_action == "inspect_folder":
                passed = passed and proposal.action.get("documentation")
            print("PASS" if passed else "FAIL", planner.last_trace, flush=True)
            failures += not passed
        except Exception as error:  # noqa: BLE001 - Synthetic checks log only exception type.
            failures += 1
            print("FAIL", type(error).__name__, planner.last_trace, flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
