# Scoped sync preparation and local model routing

## Models and trust boundaries

The current dispatcher is documented in [TASK_DISPATCH.md](TASK_DISPATCH.md).
`SEARCHIFY_ROUTER_MODEL` defaults to local `qwen2.5:0.5b`. Its decision is no longer
an advisory workflow hint: conversation and command explanations stay non-executing,
single-command proposals use the small model, and multi-step tasks delegate to the
existing larger local planner. All commands retain validation and user approval.
Summarization keeps its separately configured model. There is no LangGraph or
LangChain dependency, weight fine-tuning, cloud routing or automatic model download.

The historical live checks below apply to their recorded version, not a claim of
broad classification accuracy for the current dispatcher.

## Approvals and rules

A chat request to sync one repository resolves to `sync --directory PATH`, not an
all-root operation. The exact root must already be registered; otherwise add it
explicitly first. The built-in rule review replaces a need to invent configure
commands or force a synthetic multi-step plan.

1. Show proposed rules without saving or source-content scanning.
2. Offer y / N / e (edit additive exclusion globs).
3. Preserve existing include/exclude, extension, size, sync and AI settings; add
   known env, cache/build/dependency and system-metadata exclusions.
4. On y, acquire the workspace lock and verify the original rules did not change
   during review. Save using the existing directory-rules JSON representation.
5. Refresh the approval snapshot, show the actual scoped command and ask a separate
   y/N before processing. Declining leaves the already-approved saved rules intact.
6. Process under the existing local-only assistant inference boundary and backend
   workspace/claim safeguards. Standalone CLI cloud opt-in behavior is unchanged.

Protected secret/key paths and symlinks remain excluded independently of editable
patterns. The list is explicit, not comprehensive secret/system-file detection.
The menu adds exclusions; it does not remove prior restrictions or provide a full
include/extension/size editor. Advanced edits remain in `dirs configure`.
Dry-run keeps its no-write preview behavior and does not save proposed rules.
Standalone shell sync uses saved rules without these chat-only prompts.

## Real folder scope

Scanner.scan accepts an optional root-ID set. All registrations still define nested
ownership boundaries, even when only one root is scanned. SyncService filters remote
reconciliation to that selected root too; it cannot mark unrelated roots unavailable
simply because their files were not scanned. Scope is reset on each service call.
Remote directory listings can still read owner-scoped registration metadata; only
the selected root's file work is processed. No migration or new database column is added.
Approval stamps are stale-state checks, not distributed transactions. Backend locks
and per-request source/policy validation remain authoritative.

## Progress and estimates

Actual CLI sync/summarize uses the existing Rich activity helper with per-candidate
callbacks: queued count, current sanitized basename, terminal outcome and remaining
count. A live elapsed-time indicator stays active while inference blocks. Plain
terminals receive static messages; noninteractive/verbose output retains its existing
path. No source text is displayed. Callback/UI errors cannot abort processing.

ETA uses recent successful file durations only (at most 20 samples) and starts after
two completions. It is explicitly rough, not a model/token benchmark; varying sizes,
reuse, failures, remote latency and cold starts can make it inaccurate. Counts refer
to queued candidates, not a promise that every one will receive a new summary.
Standalone pending-summary progress includes recovery/filter skips without changing
existing outcome accounting.

## Verification

Baseline: 501 offline tests passed. Final: 521 passed, with 20 new tests covering
separate models, malformed routing, no cloud fallback, one-root/nested-root scope,
disposable fake-repository processing, dry-run, unknown roots, edited/cancelled rules,
concurrent rule changes, both approval gates, source-cache exclusion and observed ETA.
Tests use synthetic files and fake remote repositories; they do not establish current
production Supabase state. `docs/sync-workflow-tests.log` preserves the final run.
Ruff and formatting passed. The existing indexer.py SQL trailing-space warning remains.

Initial local experiments showed the 0.5B model could not reliably fill the large
understanding schema. It now performs only coarse classification, while the command
model verifies detailed intent. An intermediate status result also lost named-folder
scope; the final check requires it explicitly. `tests/sync_routing_live.py` passed
three synthetic planning checks with real local Ollama: scoped rule-review sync,
file search, and scoped recorded status. Results pass schema/semantic/access validation
without executing commands or accessing Supabase; see `docs/sync-routing-live.log`.
This small smoke test is not a broad routing-accuracy or latency benchmark.

Changed implementation areas: settings/provider roles and health diagnostics;
RequestRouter and command/intent planning; CLI capability/parser definitions; Scanner
and SyncService scope; sync_rules and CommandExecutor approvals; shared sync display
and optional SummaryService progress callbacks. No commits or pushes were made.
