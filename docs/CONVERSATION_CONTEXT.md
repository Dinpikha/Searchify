# Persistent typed ConversationContext

This is an operational component, not an example dictionary. The dataclasses in
`searchify/services/conversation_context.py` are instantiated by every
`SessionMemory`. Existing folder, root, intent, selection, pending-question,
workflow and successful-operation accessors delegate to this object. They do not
maintain a second set of independent values.

## Model and actual update events

| Typed state | Producer / update event |
| --- | --- |
| Working directory | Actual `DirectoryContext.index.cwd`, refreshed at each turn |
| Active folder | Grounded directory selection; explicit current-folder resolution |
| Registered root | Nearest current local registry root; rebound after restoration and operations |
| Last intent | Validated plan or deterministic local response, independent of command success |
| Last successful operation | Trusted dispatch completed with exit 0 and successful after-checks; cancelled content reviews do not advance it |
| Recommended / selected file | Actual ranked producer references and explicit selection |
| Recent search ranking | Successful search references, original ranks and known local index hashes |
| Reviewed count | Actual `Read N` producer coverage, not display limit or index count |
| Review evidence | Stable path + prefix-hash IDs, scope, byte budget, timestamp, matched criterion terms and lines |
| Pending question | Typed `PendingQuestion`, including reply type and historical state |
| Pending confirmation | Typed `Confirmation` while the actual command, prefix-read, rule-save or auth prompt owns input |
| Workflow | Typed `Workflow`: original bounded goal, steps, stage, outstanding operations and lifecycle state; one unfinished goal can be parked during an intermediate operation |
| Local sync observation | Actual status report / read-only journal snapshot after index, sync or summarize |
| Cloud observation | Actual scoped verifier result, timestamp, availability, verified filenames and freshness |
| Access scopes | Consent-bound operation / cloud-read / bounded-prefix scopes; never restored as authorization |

`reference_source` tracks which ranking owns follow-ups, independently of a greeting
or later status question. Selecting a result outside the retained ranking tail
preserves its original rank and version reference. Compaction does not renumber the
25th result as the second. When a requested rank or its proof was omitted, the UI
asks for a retained candidate or approved review rather than substituting a file.

Transient `Report`/`FileReference` objects still hold bounded display evidence for
existing rendering functions. Context stores identity/provenance rather than copying
full reports or provider summaries. Compatibility properties expose typed objects to
older handlers; `LegacyView` provides their existing indexing/update API while
rejecting unknown fields and invalid transitions.

## Production integration

- `cli/session.py` calls `begin_turn` before routing, updates intent, and records the
  real workflow stage. Current explicit requests supersede old questions; saved
  work resumes through replanning and fresh approvals.
- `cli/conversation.py` owns the context instance, delegates legacy accessors,
  records observed results, and supplies its bounded projection to planning.
- `ai/task_dispatch.py` and the existing planner consume the conversation payload.
  Explicit best-document requests use the existing approved content-review
  capability. Ordinary conceptual file-finding remains semantic retrieval.
- `ai/status_request.py` resolves plural references and workflow continuation scope
  from typed resolution data. Resuming an old “here” remains bound to the original
  workflow folder, not the new process's cwd.
- `cli/execution.py` tracks the real confirmation, authorizes only after existing
  fingerprint/approval checks, binds context during dispatch, and refreshes actual
  local journal metadata after processing. Existing allowlists remain authoritative.
- `cli/output.py` queues a new explicit request entered at a confirmation, cancels
  that approval, and returns the request to the ordinary loop. It never reads hidden
  credential input. `sync_rules.py` and `cloud_connection.py` expose their public
  confirmation ownership without retaining passwords or tokens.
- `cli/content_review.py` and `cli/review_followups.py` track selected read scopes.
  Prefix validation checks that the exact path and requested byte limit are covered
  before calling the existing protected descriptor-based reader.
- `cli/search_diagnostics.py`, `context_followups.py` and `workload_estimate.py` use
  current identity/reference state without an extra language-model call.
- `services/chat_history.py` validates and saves the optional versioned context
  record through the existing opt-in SQLite sidecar. `cli/chat_history.py` restores
  it and reconstructs safe historical references.

## Precedence and examples

The resolution order is current explicit request, actual pending interaction/work,
recent relevant identity, saved historical identity, then known safe defaults.

- “Why?” / “Why this one?” uses the selected or recommended observed file.
- “Show me evidence” uses the same versioned reference, not a directory listing.
- “The other document” selects the other candidate only when unambiguous.
- “What about the second-best document?” resolves original rank 2; missing ranks
  are not silently renumbered after compaction.
- “Those synced files” uses actual verified filename references. An unavailable
  check does not create zero-valued success or invented filenames.
- “Are those files synced to the cloud?” retains the discussed comparison scope,
  obtains network approval, and filters the displayed file evidence to those paths.
- “The folder I'm currently in” uses real cwd, overriding an older selected folder.
- “The remaining files” retains scope and recorded pending references. These are
  not an invented eligible-work count; a reliable historical ETA is still unavailable
  without compatible timing samples and current eligibility evidence.
- A new “Find README.md” at a yes/no prompt cancels that approval and is processed
  normally. It neither approves nor disappears into the old operation.

## Persistence, versions and security

The outer saved-summary JSON schema remains backward compatible. A new optional
`conversation_context` field has its own `schema_version = 1`. No SQL tables or
existing migrations changed. Old summaries without this field migrate from their
validated reference metadata. A bounded old subset does not become a fabricated
full reviewed-file count: that count is unknown when not recorded. The decoder
also supports a restricted flat version-0 record. Unknown future versions, fields,
types, unsafe paths, invalid hashes and invalid evidence vocabulary fail closed.

Saving is still optional. The context adds no automatic disk or cloud chat writes.
On save, raw pending requests are omitted; workflow goals are redacted and bounded.
If truncation loses goal detail, `goal_truncated` requires the user to restate task
and privacy limits before resume. Scope paths are never shortened into different
executable paths. A future plan must match the outstanding operation names and
pass all existing schema, privacy, path and approval checks.

**Restoration never restores valid confirmations or access grants.** Unfinished
work is paused. Historical questions cannot turn a bare yes into consent. Current
registry data rebinds registration; current process cwd replaces the old cwd.
Cloud observations restore as historical/unavailable and never as a new live read.
Known stale/unavailable evidence stays labelled as such.

There are no fields for API keys, passwords, access tokens, source bodies or full
transcripts. Review evidence retains only fixed matched criterion vocabulary,
line numbers, hashes and scope metadata. Search context can retain a known local
index hash, explicitly labelled `local-index`; it is not proof that a remote summary
matches that version. UI paths keep existing clickable-path rendering. User goals
and canonical paths may contain personal information, so save consent remains
important; this is not universal anonymization.

## Expiration and bounds

- At most 20 ranked references and 20 review references in the operational context;
  explicitly selected tail results replace optional tail entries.
- Saved context initially retains at most five entries per reference collection,
  preserving the selected reference when possible. The byte/character budget may
  remove more; absence is handled explicitly, not filled with invented evidence.
- Context records are limited to 16,000 serialized JSON characters. The model
  projection uses up to 6,000 characters; optional saved context gets up to 4,000
  within the existing total summary budget. Critical scope that cannot fit fails
  safely instead of truncating a path.
- Evidence/ranking references expire after seven days, independently of unrelated
  chat activity. Pending questions expire after an hour. Old waiting/running
  workflow metadata becomes paused.
- Cloud observations expire after five minutes; a later turn demotes live to cached.
  Indexing or processing invalidates the previous cloud comparison, retaining its
  historical counts rather than replacing them with zero.
- Confirmation/access metadata expires after ten minutes. Every new command still
  requires the existing approval/fingerprint checks; this window is not a reusable
  permission to execute unrelated operations or a timer cancelling running sync.
- Expiration is checked on access/turn boundaries, with no background worker.

Current-version proof is not established by silently opening files. Cached citations
identify the observed prefix hash and review time. A bounded reread needs consent.
A different prefix hash becomes stale; a deleted/protected/unreadable file becomes
unavailable. An unchanged prefix validates that prefix only, not unread portions or
an atomic comparison against every other document.

## Evidence and tests

The unchanged pre-task baseline was **780 passing tests**. Tests use synthetic
files, disposable SQLite stores and mocked cloud transport. The acceptance test
runs the existing CLI dispatcher and safe content reader over 25 actual temporary
documents, then exercises all six user turns without a routing-model call.

See `tests/test_conversation_context.py` for authority, field updates, hashes,
references, expiration, schema validation, saved-state migration, failed operations,
approval precedence, truncated goals, selected-tail retention and cloud freshness.
`tests/test_conversation.py` contains the full acceptance conversation, new-request
at-confirmation regression, and interrupted-workflow restoration/fresh-approval test.

[Execution trace](conversation-context-trace.json) is captured by executing that
acceptance test. It contains real context checkpoints from production handlers,
not manually populated example values. Its folders are temporary synthetic fixtures
and its cloud repository is mocked; it is not a live Supabase verification report.

Remaining limits: rankings use the existing deterministic review criteria; source
versions require approved validation; stored summaries are not retained in this
context; missing timing history still prevents a numerical historical ETA. One suspended workflow can survive an intermediate report or investigation; “resume
that task” promotes it for replanning and fresh approval. This is a bounded single
parked goal, not an unbounded task queue. Restoring work does not replay commands automatically. Concurrent saves retain the existing
last-successful-writer behavior of the local summary store.

## Validation record

On the isolated local Python 3.15 environment: **824 tests passed**, versus the
unchanged 780-test baseline. The 44 additional cases include 41 focused context
tests and three dispatcher/session integration regressions. Cloud transport and
Ollama are mocked; these results do not establish live service availability.

Reproduce the checks from the repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1 .venv/bin/python -m unittest discover -s tests -q
.venv/bin/ruff check searchify/ tests/test_conversation_context.py
.venv/bin/ruff format --check searchify/ tests/test_conversation_context.py
PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1 .venv/bin/python -m build --wheel --no-isolation --outdir /tmp/searchify-context-wheel
```

Ruff passed (136 files already formatted, including the focused test module).
The wheel built successfully. Scoped tracked-file whitespace checks passed;
pre-existing unrelated working-tree changes were retained. No dependencies,
SQL migrations, production cloud data, staging or commits were involved.
