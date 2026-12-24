# Composed status, retrieval and concise saving

## Root causes

The existing read-only cloud verifier already combines a local SQLite snapshot,
owner-scoped Supabase metadata and version reconciliation. The status interpreter
could nevertheless downgrade “sync + cloud” to recorded-only status. Planning did
not explicitly require every requested evidence component.

The search service already embeds the query locally and calls the model-filtered,
RLS-protected pgvector RPC. Choosing `--semantic` was left to argument filling;
conceptual questions could instead reach filename matching. The CLI checked roots
and exclusion globs but did not consistently require current local index membership,
size/extension rules or unchanged metadata. Empty and failed retrieval also lacked
separate cached diagnostics. A later recommendation could lose its evidence source.

The exit handler printed the saved summary and resume ID after every save. That
was a presentation policy, not a persistence requirement.

## Implemented behavior

- `ai/status_components.py` expresses a closed tuple of required evidence operations.
  Complete/local+cloud questions use one existing live `status` action, not two
  redundant queries. Existing limit checks reject local-only substitutions.
- The existing executor obtains network approval. A declined complete check shows
  saved local metadata and explicitly unknown cloud counts. Offline requests stay
  offline; contradictory live/offline requests need clarification. Authentication
  recovery remains the existing consented flow.
- The shared report shows registration, local index, recorded completion, separate
  pending and processing counts, failures/skips, cloud visibility/reconciliation,
  vector-metadata availability, persistence locations and verification time.
  Eligibility remains explicitly unknown without an authorized scan. Original
  contents are never read for status. Pending-file questions list local journal
  filenames rather than inventing cloud verification.
- `ai/search_request.py` chooses semantic retrieval for conceptual file-finding
  facets and lexical lookup for exact filenames/paths. Unknown language still uses
  the local router; explicit CLI commands keep their supplied flags. Known evidence
  contracts bypass old learned single-command routes that could omit components.
- Semantic search generates one query embedding with the configured existing model,
  then uses existing indexed vectors. No file is embedded during a query.
- `services/search_policy.py` rejects remote candidates outside registered/requested
  scopes, absent from the local index, protected/linked/unavailable, excluded by
  current include/exclude/type/size rules, changed since indexing, or malformed.
  The nearest registered root supplies nested-root rules. Checks use metadata/stat,
  not original contents. Optional returned hashes are compared when available.
- For mixed exact-filename/topic queries, the existing `retrieval/fusion.py` now
  combines semantic and permitted exact-filename rankings with reciprocal-rank
  fusion (offset 60). Duplicate paths retain real evidence. Filename-only candidates
  have no fabricated description or semantic score. Exact filename lookups alone
  incur no semantic/network work.
- Retrieval distinguishes missing local inventory, scope mismatch, unavailable
  provider/authentication/model access, empty compatible RPC results, and candidates
  rejected by local scope/rules/freshness. “No results? Why?” reuses that diagnosis
  without repeating the query. No branch automatically syncs files.
- Search references retain their evidence source. Proof of a semantic suggestion is
  labelled stored-summary/ranking evidence, not source-content proof. Line/excerpt
  proof still needs the existing approved content review. New explicit requests
  take precedence over old recommendations. A selected-file cloud question uses
  its containing scope, requests filename results and highlights that file's state.
- Session state includes requested intent, last completed operation, recent search
  references, active folder/root, workflow state and historical cloud observations.
  Context compaction removes optional duplicate references before failing safely;
  paths are never truncated into different execution targets.
- Explicit save intent uses the existing local summary store and prints only
  `Conversation summary saved locally.` Save failure keeps the chat open. Explicit
  `save and exit` needs no second save prompt; plain exit keeps the established
  continue/save/discard choice. Saved summaries are shown only when requested.
  Chat IDs are not printed automatically; `searchify chat --list` remains available.
- With save consent, at most five search paths/kinds and scope/mode can be retained
  in the optional `search_context` JSON field, with a controlled historical outcome
and observation timestamp. Stored summaries, query vectors,
  credentials and access approvals are not retained there. Restored search evidence
  is explicitly historical and does not prove availability or cloud persistence.
  Older summaries remain readable; older application versions may reject new fields.

## Limits and evidence meanings

A successful empty RPC cannot distinguish absent embeddings, wrong model, RLS
visibility or incomplete remote records by itself. The report says these are possible
causes with unknown counts and offers a scoped live verification; it does not assert
“no relevant files exist.” The RPC currently has no calibrated relevance cutoff.
Similarity and fused rank scores are not confidence percentages or content proof.

Folder filtering follows the RPC's bounded candidate ranking. A valid in-scope hit
below the remote candidate limit can be missed. This change does not introduce a
new required SQL migration or change the deployed RPC contract. The existing
bounded-candidate caveat remains visible. Hybrid lexical evidence covers indexed
filenames, not raw document body search.

The RPC enforces remote summary/file hash consistency, ownership, status and embedding
model. Local size/mtime checks detect common stale files; they do not prove byte
identity against concurrent edits. Cloud verification compares indexed versions,
not an unapproved rescan of every original. Visible rows, matching indexed files,
summary rows and eligible work remain separate counts.

Historical ETA is still unknown when compatible timing evidence is missing. The
previous timing-specific response and approved-run live estimates remain intact.
No timing samples or cloud success counts were invented for this change.

## Files

New modules: `ai/status_components.py`, `ai/search_request.py`,
`services/search_policy.py`, `services/search_context.py`, `cli/search_diagnostics.py`.

Updated: `ai/status_request.py`, `ai/answer_requirements.py`, `ai/task_dispatch.py`,
`cli/action_review.py`, `cli/execution.py`, `cli/status_report.py`, `cli/workspace.py`,
`cli/legacy.py`, `cli/search_answers.py`, `cli/conversation.py`, `cli/review_followups.py`,
`cli/session.py`, `cli/chat_history.py`, `services/chat_history.py`, `retrieval/fusion.py`.

Tests: new `tests/test_composed_search_ux.py`; transcript integration in
`tests/test_conversation.py`; existing chat lifecycle, CLI, documentation scope and
cloud-status assertions updated for the explicit UX/security changes. Synthetic
semantic fixtures now have local index metadata. Privacy checks remain in place.

No dependencies, CLI flags, database migrations, sync algorithms or Supabase
security policies changed. No production cloud data was accessed or modified.
Nothing was staged or committed.

## Manual checks

In `searchify`, with a synthetic registered folder:

1. “Tell me about Searchify sync + cloud.” Review and approve the scoped live plan.
2. “Give me a complete report.” Decline network access; expect local data plus
   unknown cloud state, not zero cloud records.
3. “Which files are saved in Supabase?” Expect filename-level verification.
4. “Find a file explaining vector databases.” Approve semantic search.
5. “Find README.md.” Expect local filename lookup, no query embedding.
6. “No results? Why?” Expect cached diagnostics, not another query or sync.
7. “Show me evidence for that recommendation.” Expect the actual evidence source.
8. “Save summary and exit.” Expect one acknowledgment and successful persistence.
9. Resume a saved chat and ask “Show me the saved summary.” Only this explicit
   viewing request displays the summary.
10. “How long will the remaining files take?” Expect a qualified estimate or the
    existing explanation of missing timing data, never automatic synchronization.

Automated checks use synthetic temporary files and mocked providers. They do not
require or contact live Supabase. See the validation record below for results.


## Validation record

- Baseline: **744 tests passed** before this task.
- Final: **780 tests passed**; 33 focused regressions plus three full-conversation
  integrations were added. Existing privacy, auth recovery, interruption and
  responsive-rendering tests remain in the suite.
- Source Ruff lint and formatting passed (133 Python source files).
- Wheel built with the isolated environment and no dependency installation.
- Isolated CLI smoke checks passed: help, offline doctor, offline/no-scan status,
  sync dry-run, and semantic search with an empty disposable index (expected
  unavailable exit code 1, without cloud/embedding calls).
- Scoped Git whitespace checks passed. The pre-existing working tree contains
  changes from earlier tasks; this record does not attribute all Git changes here.

Local logs: `/tmp/searchify-composition-baseline.log`,
`/tmp/searchify-composition-final4.log`, `/tmp/searchify-composition-smoke.log`,
`/tmp/searchify-composition-build.log`. These are temporary execution evidence.
The local Python environment was tested; the CI Python-version matrix and live
Ollama/Supabase/PostgreSQL integration were not run for this task.

[Rendered synthetic examples](composed-status-search-examples.txt) illustrate the
shared layout; their counts are not observations about a real user workspace.
