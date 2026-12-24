# Sync consistency investigation

## Confirmed cause

The cloud stored the registered root as `~/Desktop/Searchify`. Synchronization
expands that home alias when relating source paths to the remote directory ID.
The read-only verifier previously called `Path(raw_root).is_absolute()` **before**
expanding the alias. It discarded this legitimate root, selected no scoped file
rows, and reported zero visible records plus 297 missing indexed paths.

The fix accepts the current-user `~`/`~/` alias and normalizes it **before** scope
comparison, retaining the rejection of arbitrary relative roots and `~otheruser`.
This changes the actual directory/file queries; it does not substitute displayed
counts or change any local completion flags.

## Observed results

A read-only investigation on 2026-12-07 independently looked up the ten UUIDs
recorded in local SQLite, using the existing target-bound authenticated session.
All ten IDs were visible under the authenticated owner, with matching recorded
hashes, completed remote file state, ten summary rows and ten embedding rows.
No service-role credentials, authentication refresh, source-content reads or writes
were used. The metadata read uses the same configured target as sync and explicitly
selects the public PostgREST schema. Account/project fingerprints are available in
cached details; credentials, tokens and email addresses are never displayed.

The fixed full scoped read observed at **2026-12-07 02:23:01 UTC**:

| Evidence | Observed count |
| --- | ---: |
| Indexed SQLite records | 297 |
| Locally recorded completed | 10 |
| Visible cloud file rows | 35 |
| Visible summary rows | 11 |
| Verified matching indexed files | 10 |
| Indexed paths not visible in cloud results | 262 |
| Indexed paths with incomplete/mismatched metadata | 25 |

These are timestamped observations, not permanent workspace statistics. The
remaining gaps are not automatically failed uploads: this index includes 266
locally skipped and 20 unrecorded entries. Excluded/protected files must not be
uploaded just to make totals match. Current disk contents were not rescanned.
Verification matches the indexed versions, not necessarily today's edited files.

The user-specific, credential-free evidence is saved locally at
`/tmp/searchify-consistency-confirmed.json` rather than committing account/record
identities or raw responses to the repository. This file may disappear when the
OS clears temporary storage.

## Completion lifecycle and interruption

1. Verify eligible source identity/content under directory policy.
2. Claim the remote file with a conditional processing transition; heartbeat renews
   its lease under the existing claim mutex.
3. Generate/reuse and validate a summary; generate/reuse a valid vector.
4. Upsert the summary and save the vector; missing acknowledgements are failures.
5. Recheck source/remote identity and the current claim.
6. Conditionally transition the remote file to completed.
7. Only then journal local completion in SQLite. Compatible already-persisted
   remote summaries/vectors may also refresh local completion during reconciliation.

SQLite and Supabase do not participate in one distributed transaction. Partial
remote writes may exist before a later failure. Remote success can precede a
failed/interrupted journal update. A later deletion, changed account/project or
access policy can invalidate historical local evidence. Local completion is
therefore not continuous cloud verification. Legacy SQLite rows do not store an
independent write acknowledgement or historical project/account receipt; those
fields remain unknown rather than being inferred from `completed`. Current run
JSON outcomes separately record observed write acknowledgements.

On Ctrl-C, the processing service attempts a guarded return of its own claim to
pending, closes heartbeat ownership, and propagates interruption. Recovery retains
existing eligibility, interrupted/expired-lease and compare-and-set checks. The
CLI returns 130 with `Sync interrupted. N files recorded as completed. Cloud
verification pending.` It does not assert unobserved active workers. New saved
reports mark `interrupted: true` rather than recording KeyboardInterrupt as an
ordinary persistence failure. Existing report files are never rewritten.

## Read-only reconciliation and filenames

```sh
searchify status --live --directory PATH --no-scan --files
```

This reuses existing cloud verification/authentication boundaries. It never scans
source contents, resyncs, deletes, changes rules or rewrites completion states.
The per-file result separates:

- Local recorded state.
- Independent write-acknowledgement history (unknown for legacy SQLite rows).
- Live verified metadata.
- Hash mismatch/incomplete metadata.
- Not visible to the current authenticated account/scope.
- Verification unavailable because of authentication, permissions or concurrent changes.

An explicit recorded-ID lookup can diagnose a moved or mismatched cloud root
without dropping owner filtering or RLS. Finding an ID outside the requested path
is diagnostic evidence, not verification of that path. Empty visible roots are
reported explicitly; RLS-hidden data is not proof of deletion. Pagination remains
exact-count checked and bounded to 20 seconds/10,000 metadata rows. Caller filters
cannot override the authenticated owner or paging controls.

Ask Searchify requests such as “Tell me about the files you synced. Were they saved
on cloud? If yes, name those files” select live filename reconciliation and require
approval of a concise network/read-only plan. The chat shows completed/pending and
other relevant files first; `/details` retains all indexed paths. Standalone
`--files` lists the full scoped reconciliation. No local flag alone becomes
`Cloud verified`.

Recovery remains a recommendation: check identity, root paths and visibility;
inspect recorded exclusion/failure reasons; only then consider an independently
approved scoped sync for eligible files. Nothing is automatically uploaded or deleted.

## Changed modules and tests

- `repositories/cloud_status.py`: home alias normalization, public schema, scope
  diagnostics, authenticated context fingerprints and owner-scoped ID diagnostics.
- `services/sync_status.py`, `services/cloud_status.py`: optional legacy-compatible
  metadata reads, file-level evidence and reconciliation counters.
- `cli/status_report.py`, `cli/presentation.py`, `cli/workspace.py`: compact status
  plus requested filenames and cached detailed evidence.
- `cli/app.py`, `cli/actions.py`, `ai/status_request.py`, generated command handbook:
  validated `--files` and cloud-evidence routing.
- `cli/sync.py`, `cli/action_review.py`, `cli/execution.py`,
  `services/sync_service.py`, `reporting/sync_report.py`, `reporting/skip_reasons.py`,
  `cli/reports.py`: interruption/cancellation reporting and recoverable report state.
- `tests/test_sync_consistency.py`: synthetic root-alias, owner/RLS, stale local
  flags, ID diagnostics, per-file visibility/hash/permission, intent, failed-write
  and interruption/recovery regressions.

No database migration or new dependency is needed. No production rows, source
files, rules, credentials or local completion flags were modified by the audit.

## Validation record

- Baseline: **674 offline tests passed** before the investigation changes.
- Final: **693 tests passed**, including 19 new consistency regressions.
- Source Ruff lint and formatting passed; focused regression tests passed lint.
- Disposable-workspace CI smoke commands (`help`, `doctor --offline`,
  `status --offline --no-scan`, `sync --dry-run`) returned 0.
- Wheel build succeeded without installing dependencies.
- Live investigation used only metadata GETs with the existing authenticated
  user session. Automated tests used synthetic data and mocked cloud providers.
- No database schema, existing migration, production row, source file, session
  credential or local completion flag was changed. No resync was performed.
- This pass's scoped diff check passed. The full worktree retains the pre-existing
  SQL-literal whitespace warning at `searchify/indexer.py:94`.
- Local checks ran under macOS/Python 3.15; the full CI platform/interpreter matrix
  was not executed here. Nothing was staged, committed or pushed.
