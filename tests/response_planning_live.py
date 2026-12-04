"""Opt-in local Ollama planning matrix. Synthetic context; no execution or file reads."""

import json

from searchify.ai.command_planner import CommandPlanner


def main():
    context = {
        "location": {
            "working_directory": "/synthetic/Project",
            "working_directory_available": True,
            "working_directory_permitted": True,
        },
        "folders": [],
        "conversation": {
            "last_understanding": {
                "goal": "list",
                "subject": {
                    "kind": "directory",
                    "reference": "named",
                    "value": "Desktop",
                },
                "limits": ["immediate_only", "no_content", "directories_only"],
            },
            "history": [
                {
                    "user": "only folders in Desktop, do not peek inside",
                    "response": "Listed folder names only.",
                }
            ],
        },
    }
    cases = (
        (
            "give me a summary about my desktop folder in a paragraph",
            "inspect_folder",
            "paragraph",
            False,
        ),
        ("summarise my Desktop please", "inspect_folder", "paragraph", False),
        ("what is on my Desktop?", "inspect_folder", None, False),
        ("describe my Desktop in bullet points", "inspect_folder", "bullets", False),
        (
            "inspect just the outer directories of Desktop, do not peek inside",
            "inspect_folder",
            None,
            True,
        ),
        ("describe the Desktop as a table", "inspect_folder", "table", False),
        ("tell me about the inspect command", None, None, None),
    )
    planner = CommandPlanner()
    failures = 0
    for request, action, style, folders_only in cases:
        print("REQUEST: " + request, flush=True)
        try:
            result = planner.propose(request, context)
            actual = result.action.name if result.action else None
            checks = (
                actual == action
                and (style is None or result.understanding.response_format == style)
                and (
                    folders_only is None
                    or result.action.get("directories_only") == folders_only
                )
            )
            failures += not checks
            print(
                json.dumps(
                    {
                        "pass": checks,
                        "action": actual,
                        "format": result.understanding.response_format,
                        "folders_only": result.action.get("directories_only")
                        if result.action
                        else None,
                        "meaning": result.understanding.data(),
                    }
                ),
                flush=True,
            )
        except Exception as error:  # noqa: BLE001 - Record any model failure by type without raw provider details.
            failures += 1
            print(
                json.dumps({"pass": False, "error_type": type(error).__name__}),
                flush=True,
            )

    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
