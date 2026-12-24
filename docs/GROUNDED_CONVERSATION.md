# Grounded conversation and review follow-ups

## Verified causes

The existing CLI separates local intent shortcuts, a small router, the command
planner, allowlisted actions, scope review, approval and trusted dispatch. It also
has bounded session notes, optional local saved chat summaries and cached reports.
The failure was not simply missing command knowledge in a prompt:

1. Content review retained generic reasons but discarded heading-to-line matches,
   byte-prefix identity, read budget and review time.
2. Each successful command replaced the current reference collection. Intermediate
   results could displace a documentation recommendation.
3. Generic proof questions missed local follow-up resolution and reached planning,
   where a nearest command could fail to answer the requested question.
4. A multiline recommendation went through the single-line sanitizer: newline
   control characters became question marks. Structured fields avoid that path.
5. Reports save whole-run duration, but not reusable per-file timing samples with
   complete model/batch provenance. Generic status cannot supply a reliable ETA.

## Changes and boundaries

`core/review_evidence.py` collects immutable citations from approved text reads:
root, prefix SHA-256, reviewed timestamp, byte limit, truncation, goal, score,
matched criterion terms and line numbers. It stores neither arbitrary headings nor
body excerpts. Line numbers refer to the reviewed prefix. This reduces sensitive
text retention and prevents file instructions becoming workflow instructions.
The safe reader still rejects protected paths, traversal and link substitution.

`cli/content_review.py` uses the same reader and existing scope/read approvals.
It displays the recommended file, observed reasons, line references, two alternatives
and limits. Ranking is a transparent heading heuristic, not a model judgment or
proof of an objectively best document. Goal profiles cover developer onboarding,
beginner introductions, architecture, CLI usage, cloud synchronization and
troubleshooting. Explicit wording selects the profile; developer onboarding remains
the default. No unrestricted body-based understanding is claimed.

`cli/conversation.py` keeps a separate bounded review collection so intermediate
reports cannot erase it. It tracks CWD, active registered root, selected references,
pending evidence requests, validation state and workflow stage. Session context is
budgeted; old additional review metadata may be omitted, without truncating paths.

`cli/review_followups.py` answers why/proof/comparison/location requests from that
state. Cached citations are historical, not current verification. A request to
validate asks for consent to reread only the selected previously reviewed prefix.
A changed hash makes old citations explicitly stale; missing/protected/replaced
files remain unverified. Unread portions are not verified. Revalidation never
expands the reviewed candidate set. A missing-evidence follow-up grounded in “right
where I am” proposes the existing approved content review at CWD, not `dirs`.

`ai/answer_requirements.py`, called through the existing limit checks at planning
and trusted execution boundaries, rejects evidence questions routed to directory
listing/location/status, timing questions routed to execution/status, and cloud
filename questions answered with aggregate-only status. Explicit cloud requests
continue through the existing scoped, read-only verification and auth flow.
These guards cover answer requirements; they are not a universal language parser.

`cli/workload_estimate.py` handles timing questions without scanning or starting
sync. It distinguishes actual dry-run candidate outcomes from index totals and
retry/attention counts. Cached previews are historical; active claims and retry
permissions can prevent processing those candidates. If measurements are missing,
it explains why timing is unknown and offers an approved scoped preview or
separately approved processing sample. A dry run cannot benchmark inference or
cloud latency. The existing approved-run live ETA remains unchanged.

Workflow state records the original goal, steps, stage, status and unexecuted steps.
Cancellation/blocking stops continuation. It does not turn an old `yes` into new
approval. Existing rule-editing and sync sequencing remain responsible for their
own authorization. No automatic resume or new agent framework was introduced.

## Optional saved history

With existing explicit save consent, up to five body-free review references can
be saved in the local chat-summary SQLite sidecar. The optional JSON field is
backward compatible with older saved summaries; no database migration is needed.
The summary budget may omit references and reports omissions. Strict validation
rejects arbitrary citation vocabulary, unsafe scopes, invalid hashes and excessive
read limits. Restored references are historical; approvals, pending execution and
claims are never restored. Without save consent, no new evidence is persisted.
Old versions of Searchify may reject summaries containing the new optional field.

## Clickable paths and rendering

Shared Rich cells link absolute and home-relative local paths using OSC 8 file URIs.
`PathText` associates compact evidence filenames with their full destination.
Spaces are percent-encoded; links do not execute shell commands or open files.
Redirected output remains plain text. Click support depends on the terminal;
visible paths remain available for copying. Commands themselves are never rewritten.

## Validation and reproduction

The pre-change baseline was **711 passing tests**. New tests use synthetic temporary
files, mocked models/network boundaries and the real content-review/execution path.
They cover the supplied multi-turn scenario, current-folder recovery, goal ranking,
line evidence, intermediate reports, stale/truncated/deleted files, link substitution,
approval/cancellation, restored summaries, workload evidence, invalid command
substitution, cloud filename requirements, responsive output and clickable paths.
Existing cloud/auth/interruption/privacy regression tests remain in the full suite.

Run:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1 .venv/bin/python -m unittest discover -s tests -q
.venv/bin/python -m ruff check searchify/
.venv/bin/python -m ruff format --check searchify/
```

Manual test in a synthetic folder containing a README and developer guide:

1. Ask “Which documentation should I read as a developer?” and approve a bounded
   content review. A filename-only inventory is not evidence of contents.
2. Ask “Why that one?”, “Show me proof”, “What about the second-best option?” and
   “Where are those files stored?” No repeated review/model call is required.
3. Edit the synthetic guide, then ask “Verify that evidence” and approve the
   displayed prefix reread. Expect a changed-evidence warning, not current proof.
4. Ask “How long would syncing the remaining eligible files take?” Expect explicit
   uncertainty under the current persisted timing format, never automatic sync.
5. Save the chat if desired; resume it and ask for proof. References are historical
   and any new content validation still requires consent.

## Before and after

- **Before:** “Show me evidence” could lose the folder and select `dirs`.
  **After:** cached recommendation → matched heading terms + exact observed lines,
  review time, prefix identity and scope; no new read for a cached answer.
- **Before:** `DEVELOPER_GUIDE.md?Why: ...`.
  **After:** separate recommended-file, why, evidence, alternatives and limits fields.
- **Before:** “How long would syncing take?” produced a generic status report.
  **After:** a timing-specific answer identifies missing samples and eligibility
  evidence, with a safe next step and no processing.

See [synthetic rendered examples](grounded-conversation-examples.txt). They are
presentation fixtures, not observations about the user's repository or Supabase.

## Changed files and validation record

This change builds on an already modified working tree; the list below describes
this task, not every outstanding Git change. Nothing was staged or committed.

| Area | Files |
| --- | --- |
| Evidence model | `core/review_evidence.py` (new) |
| Grounded answers | `cli/review_followups.py`, `cli/workload_estimate.py`, `ai/answer_requirements.py` (new) |
| Collection/rendering | `cli/content_review.py`, `cli/presentation.py`, `ui/reporting.py`, `cli/result_reports.py` |
| State/execution | `cli/conversation.py`, `cli/session.py`, `cli/execution.py`, `cli/interaction.py`, `ai/request_limits.py` |
| Optional restoration | `cli/chat_history.py`, `services/chat_history.py` |
| Regression tests | `tests/test_grounded_followups.py` (new), `tests/test_conversation.py` |
| Documentation | README, developer guide, structured reports guide, this guide and synthetic examples |

Validation: **744 tests passed**, compared with the unchanged **711-test baseline**.
The 33 additional regressions include 31 focused checks and two full conversation
integration tests. Source Ruff lint and formatting passed; a wheel built without
installing dependencies. No live Supabase verification, credentials inspection or
real user-file security fixtures were used. Only the current isolated Python
environment was executed locally; the repository CI version matrix was not run.

Logs are preserved in `/tmp/searchify-grounding-baseline.log`,
`/tmp/searchify-grounding-final4.log` and `/tmp/searchify-grounding-build.log`.
Temporary logs are local evidence and are not committed project artifacts.
