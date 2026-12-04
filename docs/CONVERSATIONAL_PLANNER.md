# Conversational planner: design and validation

The existing CLI and approval mechanism remain the execution boundary. This change
adds intent routing, parser-derived capabilities and bounded session references.
It does not implement retrieval query planning, deep source explanation, file
editing, shell execution or runtime autonomous agents.

## Architecture inspected

`pyproject.toml` → `searchify.__main__.main` → `cli.app.main` owns dispatch.
`app.build_parser()` defines the commands and lazy handler paths. Terminal root
startup delegates to `cli.session.run`; standalone commands retain their handlers.
`ai.command_planner.CommandPlanner` uses the strictly local `RoleClient` and existing
Ollama JSON generation transport. `cli.actions` validates decisions and constructs
immutable argv. `cli.action_review` supplies prerequisite, scope, stale-approval and
actual outcome checks. `session.execute` calls the existing dispatcher, never a shell.

Inspection covered the repository tree, README/developer guide, packaging/settings
interfaces, command argument builders, tests, source eligibility rules, indexing,
retrieval and provider boundaries. Source inspection confirmed that filename search
is SQLite substring matching; retrieval query understanding/deep search remain
placeholders. No master-plan file was found or changed. Restricted credential files
were excluded; tests use synthetic/disposable paths and disabled dotenv loading.

## Why conversations failed

- The old response schema forced every message into one action or one question.
- The action vocabulary lacked actual CLI syntax, effects and prerequisites.
- Directory discovery happened before the model knew whether a command was needed.
- Clarification-only memory did not represent selected files or successful results.
- Broad combined schemas encouraged extra commands or misclassified file requests
  as cwd questions. Live checks also exposed rejection of valid informal requests.

## Command catalog and synchronization

`cli.capabilities.catalog()` reads every real parser page, including aliases,
positionals, optional flags, defaults, choices, repeatability, help and exact usage.
It currently discovers 22 pages including the root. `planner_capabilities()` exposes
18 existing action IDs through `actions.FIELDS`, the explicit assistant permission
subset. Metadata adds natural-language examples, effects, prerequisites and limits.
It does not maintain a second hand-written native command/flag inventory.

Discovery walks the actual argparse subparser tree, including commands not yet
added to the help-page mapping. Compatibility aliases point to canonical actions.
A newly added CLI option appears in discovery but is not automatically authorized.
Standalone-only options are labeled and refused inside the assistant instead of
being dropped. Generated argv must parse through the current parser, resolve to
the registered handler and round-trip each intended argument. Registry drift,
wrong types, unavailable commands and unsupported flags fail before execution.

## Intent, context and memory

The local interpreter (`ai/intent.py`, instructions in `ai/prompts/intent.md`)
returns user meaning: request type, goal, subject, reference, information needs,
and optional directory scope. It cannot return commands, flags, approval or steps.
The user request types are conversation, question, task, clarification and unsupported.
A question may require inspection; that does not make its subject a CLI command.
“Tell me about Desktop” describes a directory. “Tell me about inspect” explains a
capability. Named directory subjects take precedence over extraneous model scope.

Python directly handles known greetings, cwd and cached references. Other requests
use one local interpretation call. `ai/intent_planning.py` maps known information
needs to existing capabilities or trusted answers; `ai/command_planner.py` fills
supported arguments when needed using `ai/prompts/planner.md` and the live registry.
A semantic compatibility check rejects operations inconsistent with the understood
goal before execution. These checks cannot prove the model understood every request.

`cli/execution.py` owns the existing review/approval/dispatch/verification lifecycle.
It has no inference role. Session memory retains the last understanding alongside
bounded references. Explicit sequences still permit at most three actions and four
model calls; there is no autonomous replanning. Spelling hints are non-authoritative;
model name corrections can still occur, so the resolved path is shown before approval.
A fuzzy directory match requires an explicit numbered choice even for one candidate.

Context contains cwd, bounded registered-directory/policy facts and counts, selected
paths, previous plan/outcome and recent conversation. Source/evidence bodies are not
sent. Prompt size is capped at 60,000 characters and responses at 16,384.

The generated [command handbook](COMMAND_HANDBOOK.md) is checked against the runtime
registry in tests. The model receives the live registry, not a stale Markdown copy.

Memory holds six exchanges capped at 400 characters per side, three unresolved
clarification exchanges, and up to 50 result references; at most 20 references are
sent to the model. Source/evidence bodies are excluded from model memory. Results
come from successful report producers with canonical paths and cached evidence.
The discussed subject distinguishes application, command, directory and file.
A numbered follow-up selects a file; subsequent “it” uses that selection. Multiple
unselected results require a focused choice. Filtered Python results retain their
own numbering. A new session clears live report/reference state. Chat summaries can be saved only by explicit choice; see [CHAT_MEMORY.md](CHAT_MEMORY.md). Raw transcripts are not persisted.

## Planning and execution

Single requests have a single-command schema. Explicit sequences can contain at
most three validated actions. Each action gets a fresh review, approval and stale
policy/target check; cancellation, failure, blocked prerequisites or failed
verification stops the rest. Previously approved steps do not authorize later ones.
Folder-limited requests cannot silently invoke a global operation on other roots.

After a successful command, bounded postprocessing can explain the first reported
file/Python file or filter Python paths from an approved immediate listing. It uses
existing results only. No new source reader or hidden follow-up action is introduced.
Any additional command still needs its own approval.

## Privacy and security

The planner remains local Ollama. `providers.local_ai_only()` also encloses approved
assistant commands, so inherited global cloud opt-in cannot send source data to
cloud AI. Provider pins and policy scopes are restored even on failure. Local
summaries use the local model identity. Standalone opt-in behavior is preserved.
Supabase synchronization is distinct from AI and remains explicitly disclosed.

Every action follows existing eligibility/protection and path checks. There is no
shell, original-file deletion/editing, hidden approval, model-supplied approval or
execution of instructions from source/evidence. All decisions, including injected
planners, are revalidated. Duplicate JSON keys, malformed/truncated output and
unknown fields are rejected. Raw provider errors are withheld. No credential,
migration, database schema or saved-report-format change was made.

## Validation

Preserved baseline: **291 offline tests passed**. New deterministic coverage is in
`tests/test_conversation.py`, alongside existing command, policy and UI tests.
The full command is:

```sh
PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests
```

Coverage includes all six intent types, greetings/cwd without inference/discovery,
actual registry drift, malformed/duplicate output, unsupported flags, mock-model
misspellings, ambiguity, multi-turn references, filtered numbering, actual indexing
and retrieval dispatch, approvals/cancellation, sequential failure/stale checks,
source prompt injection, session isolation, timeouts and assistant local-AI pinning
under global cloud opt-in. Initial live checks informed the routing refinements;
final measured results are reported separately from deterministic unit coverage in
[conversation-validation.json](conversation-validation.json).

The final offline run passed **330 tests** (291 preserved baseline tests plus 39
new tests). The synthetic live conversation passed all ten checks, including actual
importance/inspection, numbered follow-up evidence and filtered-result location.
A separate real Ollama planning check selected registration → indexing → search;
that check did not execute its generated plan. Execution/approval integration uses
the existing dispatcher with deterministic mocked model responses. Early live
failures (over-planning, unsupported responses and repeated search steps) drove
the final schema/routing/registry-verb constraints and were rechecked.

## Limits

- Model intent accuracy still depends on the installed local model. Literal CLI
  commands and deterministic known-state answers remain available on model failure.
- Explanations reuse static Python evidence or stored descriptions. They do not
  establish full runtime behavior or arbitrary business importance.
- “Python files here” filters the bounded immediate listing; it is not recursive
  extension search. Native search still has no directory/date/extension filter flags.
- Sequences require an explicit multi-operation request. Intermediate evidence
  explanations require a separate request; only the final result view is automatic. There is no autonomous
  replanning, result-dependent arbitrary tool loop or automatic original-file edits.
- Memory is a snapshot of previous operations; external file changes are not read
  again merely to answer a follow-up. New reads require an approved capability.
- Advanced native options remain standalone-only until explicitly permitted.

## Named-directory overview regression

The previous phrase-specific workaround has been removed. Directory descriptions
now flow through semantic understanding and typed directory resolution, while
capability explanations resolve only real registry IDs. Synthetic tests cover the
same question prefix with different subjects, ambiguity and cancellation. Current
validation is recorded in [intent-separation-validation.json](intent-separation-validation.json).
The earlier `conversation-validation.json` and its 330-test result above remain
historical evidence, not the result of this update.
