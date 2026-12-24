# Conversational outcomes, storage evidence and sync progress

This change addresses the supplied conversation failures through trusted workflow
and evidence handling, not just changes to model prompts. No cloud chat archive,
new provider, framework, database migration or shell executor is introduced.

## Root causes and changes

| Problem | Cause | Change |
| --- | --- | --- |
| Summarize/store became `dirs` | Complexity dispatch and command selection could lose the requested outcome | `ai/sync_request.py` recognizes explicit folder-processing goals and maps them to the existing scoped sync workflow before model command selection |
| A stray `y` became unrelated conversation | The outer loop lacked ownership checks for short replies | `cli/interaction.py` separates idle acknowledgements, clarification choices, yes/no clarification and name-recall consent; command approval remains synchronous in the executor |
| Constraints disappeared during clarification | The original request was truncated to 400 characters and the reply was classified alone | Keep the bounded original request, give it to classification and preserve it through rule review/execution; never cache a path-only clarification as a new independent goal |
| Globs or paths chose the wrong folder | Slashes in exclusion patterns looked like absolute paths; unquoted space-containing path replies were split | Ignore glob tokens for scope; accept complete path answers as data, retaining hidden/symlink checks |
| Sync flooded scrollback | Its event callback printed every processing/completion in addition to a live display | Interactive callbacks update locked display state; one Rich live region redraws it |
| ETA fluctuated and repeated disclaimers | Two samples and an arithmetic average were treated as adequate | Five samples, bounded window, smoothed throughput, human-readable approximate units, explicit uncertainty |
| “Completed” hid generation versus upload | Only terminal file outcomes were counted | Observe real generation/write stages separately; final reports distinguish generated, reused, acknowledged writes, failed/stale and completion checks |
| Status was accurate but difficult to read | Detailed evidence sections and technical prose were always shown | Compact overview by default; detailed evidence remains cached for `/details` |

The deterministic processing fast path is deliberately narrow. Explanations,
status questions, negations and conditional/multiple unrelated goals remain with
the existing interpretation/planning path. This does not claim perfect recognition
of arbitrary natural language. Every resulting action still passes the existing
schema, scope, policy, approval and before/after verification boundaries.

## Expected workflow

For an already registered folder:

1. Resolve the current/selected/explicit directory without broadening scope.
2. Review existing rules and propose additive standard exclusions and explicit
   relative glob tokens. Existing includes, types, size and AI policy remain intact.
3. Show a readable rule summary. `d` shows the full rules; `e` adds exclusions.
4. Save changed rules only after consent. Already identical rules need no save.
5. Refresh the approval snapshot and request separate consent for processing.
6. Scan, reconcile cloud metadata, then process each eligible file through local
   summarization, embeddings, permitted derived writes and completion checks.
7. Show one final evidence-based result. A failed/cancelled step does not continue.

Explicit offline/no-transmission instructions are checked before processing or semantic-query transmission, including at the trusted executor boundary. A conflicting request asks for clarification instead of silently uploading.

The real implementation processes stages **per file**, not as five global passes.
Metadata reconciliation can access Supabase before AI generation starts. Chat dispatch forces local AI; standalone commands retain the existing explicit provider opt-in and directory policies. Progress labels therefore do not falsely claim local inference for a standalone cloud-enabled configuration. The display
reflects this instead of pretending all network activity begins after embedding.

An unregistered or disabled root remains a prerequisite error with guidance; it is
not silently registered, enabled, or expanded to a registered parent. Nested roots
remain separate owners and require separate scoped sync operations. Arbitrary
plain-language exclusion descriptions are not guaranteed to become new glob rules;
the standard exclusions and explicit globs are shown for review and editable before
approval. Existing protected-file checks remain independent of editable rules.

## Where data lives

| Data | Location / meaning |
| --- | --- |
| Original source files | Original filesystem paths; sync does not upload original-file backups |
| Registration, file identity/hash, processing journal | Local SQLite; metadata/history, not generated file-summary text |
| Extracted source and generated summary during processing | Memory; privacy validation precedes derived writes |
| File summaries | Supabase `file_summaries` after an acknowledged successful write |
| Summary vectors | Supabase `file_summary_embeddings` after an acknowledged successful write |
| Sync report | Local JSON; sanitized metadata, outcomes and counters, not source contents or summary bodies |
| Opt-in saved chat summary | Existing local SQLite sidecar; unchanged by this work, no cloud chat upload |

“Generated now” means a newly generated summary passed validation in this run.
“Reused” means a compatible remote summary was reused. Neither is automatically
a successful write. “Cloud writes” counts acknowledgements from the existing
repository calls. File completion additionally requires existing source/claim checks
and completion transition. These are recoverable staged writes, not one distributed
transaction or a full independent cloud audit. A summary can be saved while its
embedding write fails. A generated summary can have no successful cloud write and
no local text backup; the final result says so.

Optional processing counters and skip-reason counts are additive JSON report fields.
Older reports remain readable. New generation counters cannot reconstruct generation
history from old reports or SQLite journal rows.

## Status meanings

- **Registered:** exact configured root, or explicitly labelled parent coverage.
- **Indexed:** local SQLite file records in scope, not a fresh count of disk files.
- **Eligible:** known only after applying rules to a source scan. Read-only status
  does not perform that scan and does not invent a current eligible total.
- **Recorded completed/pending/failed:** historical local journal states.
- **Live verified:** current visible owner-scoped metadata matches indexed identity,
  hash, required summary provenance and embedding metadata under existing checks.
- **Skipped:** recorded terminal outcomes grouped by actual reason, once per entry.
  Failed/stale files are separate. Pruned directories do not reveal how many files
  are inside; no fictional skipped-file totals are inferred from directory counts.

Status shows the registered root, index count/time where known, historical freshness,
summary storage, cloud state/counts/gaps, recorded pending/failure counts and original
file handling. “All indexed files verified” never becomes “all eligible files synced”
without a fresh eligibility scan. Failed authentication/timeouts mean **unknown**,
not zero. Zero visible rows remain subject to ownership, access and scope filters.
An empty index cannot prove complete synchronization. Local pending counts can differ
from cloud observations because local history and live metadata are separate evidence.

Existing read-only cloud recovery is reused: refresh/sign-in only with the existing
consent design, hidden credentials, bounded retry, same selected scope, no source
scan/upload/sync. Noninteractive calls do not prompt.

## Interaction state and approval

An idle `y`/`yes` explains that no approval is pending. It does not run a previous
command. `no`/`cancel` clears a pending clarification. A choice question needs a
choice/path; a yes/no question can be interpreted as such, without treating that
reply as processing approval. Name-recall consent has separate ownership and is
cleared when a new clarification or execution takes over. Harmless conversation
continues without an approval prompt. Every modifying/processing command still uses
fresh executor consent and existing approval-stamp checks.

## Rendering and ETA

`ui/sync_progress.py` uses the shared theme and layout. Counts, current filename,
stage, approximate remaining time and progress bar occupy one transient region.
The refresh worker captures the layout choice and recomputes width on every frame.
A lock protects counter/timing snapshots. NO_COLOR/dumb/plain interactive terminals
get a static start message and final result. Noninteractive and verbose modes retain
per-file diagnostic output.

ETA is based on successful-file wall times, not guessed token/byte throughput.
Fewer than five samples: `Calculating…`. High variability: `Time remaining uncertain`.
Stable samples: rounded approximate minutes/hours. The last 20 samples feed an EWMA.
Different document sizes/model behavior can make estimates unavailable; no false
precision or speedup claims are made. Metadata-only stage observations are
context-scoped, isolated between concurrent callers and nonfatal on display errors.

## Files in this change

- Intent and context: `ai/sync_request.py`, `ai/task_dispatch.py`,
  `ai/status_request.py`, `ai/request_limits.py`, `ai/workflows.py`.
- Interaction/execution: `cli/interaction.py`, `cli/session.py`,
  `cli/conversation.py`, `cli/personal_memory.py`, `cli/execution.py`,
  `cli/sync_rules.py`.
- Evidence and reporting: `services/sync_status.py`, `services/cloud_status.py`,
  `cli/status_report.py`, `cli/workspace.py`, `cli/presentation.py`.
- Processing/progress: `services/processing_progress.py`,
  `services/summary_service.py`, `services/sync_service.py`, `ui/sync_progress.py`,
  `cli/sync.py`, `cli/summarize.py`, `reporting/sync_report.py`,
  `reporting/skip_reasons.py`, `cli/reports.py`.
- Regression coverage: new `tests/test_conversational_outcomes.py`; existing
  `test_sync_workflow.py`, `test_recorded_status.py`, `test_live_cloud_status.py`
  and `test_cli_ux.py` update display expectations while retaining safety assertions.
- README and developer guide link/explain the new behavior.

Paths above are relative to `searchify/` unless prefixed with `tests/`.
Pre-existing uncommitted changes remain separate from this work; nothing is staged.

## Before / after and tests

Before, the supplied conversation selected `searchify dirs` for a summarization goal,
then lost that goal on a short reply. Sync repeatedly printed processing/completion
lines and unstable second-based estimates. Status prose mixed technical detail into
the main answer.

The [rendered examples](conversational-outcomes-example.txt) use real renderers,
synthetic fixtures and mocked cloud/provider data. They are demonstration records,
not actual user workspace statistics. They show a compact storage answer, one
progress frame and a final result that separates generation from persistence.

Offline verification uses synthetic files only. It includes the actual scoped sync
pipeline with fake repositories/providers; short replies; clarification preserving
exclusions beyond 400 characters; unquoted paths with spaces; two approvals and
cancellation; generation followed by embedding/cloud/vector-write failure; exact
stage order; callback failure and concurrent observer isolation; ETA; disjoint skip
groups; separate recorded/live counts; rendering at 60, 80, 100, 120 and 153 columns.
Existing suites retain expired sessions, reauthentication, timeouts, missing records,
parent registration, stale/deleted files, nested roots and no-outbound/privacy tests.

## Local validation record

- Baseline before this change: **646 tests passed**.
- Final offline suite: **674 tests passed**; 28 new transcript/outcome tests.
- Source Ruff lint and formatting: passed (122 source files formatted).
- Focused new/updated regression test lint: passed.
- CLI smoke commands in a disposable empty workspace: `help`, `doctor --offline`,
  `status --no-scan --offline`, and `sync --dry-run` all returned exit code 0.
- Wheel build: passed using the existing isolated virtual environment and
  `--no-isolation`; no new dependencies were installed.
- Source changes in this pass pass scoped `git diff --check`. The full worktree
  still has the pre-existing SQL-literal trailing space at `searchify/indexer.py:94`.

Validation ran on local macOS/Python 3.15, not the full CI Python/platform matrix.
Cloud and AI integration tests used synthetic fixtures and mocked providers only;
no production Supabase data, credentials or live model acceptance was tested.
Expected synthetic failure diagnostics in test output are covered failure paths,
not failures of the suite. No files were staged, committed or pushed.
