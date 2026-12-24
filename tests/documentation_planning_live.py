"""Opt-in local Ollama documentation routing; synthetic context, no execution."""

from searchify.ai.command_planner import CommandPlanner


def main():
    context = {
        "folder_count": 0,
        "folders": [],
        "location": {
            "working_directory": "/synthetic/Searchify",
            "working_directory_available": True,
            "working_directory_permitted": True,
            "resolved_directory": "/synthetic/Searchify",
        },
        "conversation": {"discussed_directory": "/synthetic/Searchify", "history": []},
    }
    planner = CommandPlanner()
    failures = 0
    for request in (
        "Tell me where can is there a way i can understand the complete searchify directory? is there some documentation to help ?",
        "i dont want that , i want you to help me find a file which has the explanation of the directory , i dont remember where the file is stored",
        "Find the documentation that explains this project, without reading any file contents",
        "i just want you to suggest a file , you can read the contents , as much as you want , but help me find the documentation ! which is the most important",
    ):
        print("REQUEST: " + request, flush=True)
        try:
            proposal = planner.propose(request, context)
            action = proposal.action
            passed = (
                action is not None
                and action.name == "inspect_folder"
                and action.get("documentation")
                and bool(action.get("read_contents")) == request.startswith("i just")
            )
            if not passed:
                print(
                    proposal.understanding.data(),
                    dict(action.arguments) if action else {},
                    flush=True,
                )
            print(
                "PASS" if passed else "FAIL",
                action.name if action else proposal.intent,
                flush=True,
            )
            failures += not passed
        except Exception as error:  # noqa: BLE001 - Log only failure type, never provider data.
            print("FAIL " + type(error).__name__, flush=True)
            failures += 1
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
