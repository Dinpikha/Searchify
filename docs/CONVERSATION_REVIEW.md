# Conversation review: intent, access and presentation

A dedicated read-only review agent inspected the actual planner, session memory,
renderer and tests, then reviewed the implementation changes. All filesystem and
live-model validation used synthetic data; the user's Desktop was not inspected.

## Findings addressed

| Finding | Resolution |
| --- | --- |
| Paragraph requests had no representation and always rendered tables. | Validated response-format field, separate current-request preferences and scoped rendering. |
| Earlier folder-only filters could be repeated by the model and cemented into a fresh plan. | Folder-only selection must match the current request; stale model-only selection is removed. Conservative model content/depth restrictions remain. |
| Directory summaries could select global pending-description processing. | Directory description/list/summary goals use metadata inspection; workspace processing retains the real summarize command. |
| Any restriction rewrote every directory task to listing. | Preserve non-listing goals; incompatible restricted actions are refused instead of silently substituted. Only a clearly requested restricted inspection misclassified as sync is corrected. |
| Aggregate summaries had no approved snapshot. | Keep the last successful report in session memory; reformat it without another read or model call. Preserve folder-only/partial coverage disclosures. |
| Words in literal paths/search terms and “immediate answer” were treated as read restrictions. | Mask literals and paths; match depth phrases rather than an unrelated adjective. |
| “Only a paragraph” triggered unnecessary option planning. | Presentation-only “only” no longer requests CLI option extraction. |
| New aggregate follow-up routing could swallow selected-file references. | Selected-file and explicit-file references take precedence over aggregate reformatting. |
| Generic paragraph fallback omitted actual matched paths/rankings. | Include bounded actual result rows when a producer has no dedicated narrative. |
| Subfolder synonyms lost filtering; common format negations were reversed. | Current-request synonym/negation checks and explicit regression cases. |

## Behavior

A paragraph folder overview reports observed top-level counts and a few observed
names. It does not infer project purpose, content or importance from folder names.
It states that contents were not read, and discloses filtered or partial coverage.
The approval plan remains visible. Paragraph output replaces the result table;
normal standalone command output is unchanged. Tables and bullet lists are also
supported for report-producing operations. Cached summaries state that they reuse
an earlier approved snapshot.

A previously selected matching directory can be reused without recursive discovery.
Initial unrestricted ambiguous-name discovery still asks the user to choose. A
restricted lookup never falls back to deeper traversal. Nothing is automatically
executed, and no cloud model or arbitrary file reader has been added.

## Validation and limits

See [response-validation.json](response-validation.json) for current results.
`tests/test_response_requests.py` includes deterministic mocked-model, presentation,
and actual-dispatch integration tests. Mocked language cases test how validated
meaning is handled; they do not establish the local model's accuracy on all prose.
Seven real local-model planning cases exercise varied phrasings against synthetic
history containing a prior folder-only restriction. `tests/response_live.py` checks
actual approved folder-only inspection followed by a fresh paragraph and a cached
follow-up, while guarding against child-directory enumeration.

Natural-language understanding remains model-dependent. Unsupported requests may
need clarification; this is not a general arbitrary-task agent. Explicit language
recognition is conservative, finite and not a proof that every paraphrase is handled.
Paragraph summaries describe observed metadata, not unseen file contents. Report
memory is temporary and can become stale if files change outside Searchify.
