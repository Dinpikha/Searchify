# Local request dispatch

For current evidence-specific status routing, safe scope resolution and the
explicit read-only `status --live` capability, see
[CLOUD_AUTHENTICATION.md](CLOUD_AUTHENTICATION.md). Status resolution now precedes
model command selection and does not use an LLM to choose a path or evidence source.
Historical smoke results below refer to the earlier dispatch revision.

The default interactive planner uses `searchify/ai/task_dispatch.py`. Exact known
state and greeting shortcuts in `cli/conversation.py` still run before inference.
An explicitly typed CLI command also retains its existing parsing path.

The small local model (`SEARCHIFY_ROUTER_MODEL`, default `qwen2.5:0.5b`) selects:

| Route | Handler |
| --- | --- |
| conversation | Response-only topic/fact selection; no executable data |
| explain | Select a real command ID and display its existing documentation |
| single | Select a registry command, then fill only that command's arguments |
| plan | Delegate to the existing larger local command planner |

The complexity classifier receives the current utterance rather than a full
registry or stale results. Command selection receives registry-derived purposes.
Argument filling and response handling receive bounded session context. This is
prompt/schema integration, not model training or persistent user profiling.

Recognized saved-state questions (for example, "folder status—is it synced,
registered, summarized?") bypass free-form command selection and receive a closed
recorded/offline proposal. Explicit live cloud questions receive a separate
read-only live-status proposal; a model cannot downgrade it to history. The existing progress-question safety
check is also enforced before execution, so a cached or injected sync proposal
cannot edit folder rules for those questions. Explicit action requests retain
their normal planning and approval path.

Chat status defaults to a paragraph derived from local SQLite facts: exact
registration, indexed/completed/failed/waiting counts, and incomplete nested
registrations. `/details` includes nested registration counts. Parent coverage
does not imply separate registration, and zero indexed files never means fully
synced. Counts concern indexed historical records; this does not scan for new
files, retrieve a stored folder description, or verify current cloud contents.
Nested registrations require separate scoped syncs. Native status tables and
explicit table requests remain available.

After an approved sync, the compact result describes the actual completed,
skipped, failed and stale counts. It distinguishes uploaded summaries/search
information from original files and reports remaining work when available.

`CommandPlanner._complex_plan` reuses the existing interpreter, capability mapping
and bounded sequence handling. Delegation permits planning, never execution.
Conditional execution is not a new autonomous search/sync loop: an empty search
does not automatically trigger synchronization. Each later operation still needs
a supported proposal and the existing approval checks.

Every command goes through session validation, privacy and scope checks, review,
approval, trusted execution and verification. Single-command schemas cannot return
steps. Unknown routes, invented command IDs, invalid arguments, malformed output
and incomplete inference fail closed. There is no cloud or error-triggered model
fallback. A classifier choosing `plan` is explicit delegation, not error fallback.
Use `/route` to inspect the most recent path; trace labels contain no file contents.

The fine-grained `RequestRouter` and workflow handler APIs remain internal helpers
with focused regression tests. Legacy single-client test injection retains the
original detailed interpreter path. Default production construction and explicit
two-client injection use complexity dispatch.

## Verification and limits

The complete offline suite passed 553 tests after this change (542 before this
dispatch revision). Ruff checks passed for the application and changed test files.
The working tree also contains earlier changes; whole-tree diff statistics are
not the size of this dispatch revision. An existing trailing-space warning in
`searchify/indexer.py` remains outside this change.

`tests/test_task_dispatch.py` checks production dispatch with deterministic mocked
responses. The routed-session tests exercise the actual CLI search and approval
path on temporary synthetic files. Handler tests separately check scope, prohibited
reads, explicit sequences and command boundaries.

Manual local-only smoke checks used synthetic questions and paths, with larger
planning mocked and no command execution or database access. The final compact
prompt routed notes search, sync explanation and conditional planning correctly.
It still delegated a simple sync-count question, selected generic help for an app
purpose question, and produced a folder-listing content-read proposal that the
handler rejected. These are model-quality limitations, not evidence of reliable
general-language classification. Prompt changes can change these results.

The checked examples do not establish broad accuracy, latency, production Supabase
connectivity, or a complete conditional workflow engine. LangChain and LangGraph
are not used. All tests must remain independent of real user documents and credentials.
