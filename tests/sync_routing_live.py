"""Opt-in tiny-router checks; synthetic context, no execution or database access."""

from searchify.ai.command_planner import CommandPlanner


def main():
    planner = CommandPlanner()
    context = {
        "location": {
            "working_directory": "/synthetic/Searchify",
            "resolved_directory": "/synthetic/Searchify",
        },
        "conversation": {"discussed_directory": "/synthetic/Searchify", "history": []},
        "folders": [{"path": "/synthetic/Searchify", "ai": "local-only", "sync": True}],
        "folder_count": 1,
    }
    failures = 0
    for request, expected in (
        (
            "Hey sync the Searchify repository, do not track env, cache and system files. Review the rules before processing.",
            "sync",
        ),
        ("Find my biology notes", "search"),
        ("How many files have synced in Searchify?", "status"),
    ):
        print("REQUEST: " + request, flush=True)
        try:
            plan = planner.propose(request, context)
            from searchify.ai.request_limits import enforce_limits
            from searchify.cli.session import _validated

            plan = _validated(enforce_limits(plan, request), context)
            passed = plan.action is not None and plan.action.name == expected
            if expected == "sync":
                passed = (
                    passed
                    and bool(plan.action.get("directory"))
                    and "sync_rule_review" in plan.understanding.information_needed
                )
            if expected == "status":
                passed = (
                    passed
                    and bool(plan.action.get("directory"))
                    and plan.action.get("recorded")
                    and plan.action.get("offline")
                )
            print("PASS" if passed else "FAIL", plan.understanding.data(), flush=True)
            failures += not passed
        except Exception as error:  # noqa: BLE001 - Log only the exception type.
            print("FAIL " + type(error).__name__, flush=True)
            failures += 1
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
