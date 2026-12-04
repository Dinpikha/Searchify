# Questions from different users

Searchify classifies the user's information need, scope, access limits and answer
format. Profession is not a permission or evidence source. It cannot promise to
fulfil arbitrary requests or infer document contents from filenames.

## Question families

| Need | Examples | Supported behavior or explicit boundary |
| --- | --- | --- |
| First steps | “What can I do?”, “I’m new; where am I?” | Known-state answers and actual command guides. |
| Command meaning | “What does sync do?” | Explain the real capability without running it. |
| Folder overview | “What’s on Desktop?”, “Summarise this folder.” | Approved immediate metadata inspection. |
| Requested format | “One paragraph”, “bullet points”, “not a table” | Reformat actual observed results. |
| Shallow access | “Only subfolders; don’t peek inside.” | Enforce immediate-only access before discovery and execution. |
| Student progress | “Has Assignments finished syncing?” | Recorded counts for the named folder, with uncertainty disclosed. |
| Engineer progress | “Completed versus pending counts under Desktop?” | Read-only local counts; no processing or source scan. |
| Report collections | “How many reports in Reports have synced?” | Same evidence boundary; no assumed clinical meaning. |
| Combined explanation/counts | “Tell me about sync through Desktop; how many were summarized and uploaded?” | Scoped recorded counts and what completion means; live remote totals remain unverified. |
| Current online totals | “How many are in the database right now?” | Local history cannot establish current online totals. No fabricated number or automatic remote check. |
| Waiting work | “How many files are waiting?” | Explicit pending journal states; missing history is unrecorded, not presumed pending. |
| Failures | “Why did files fail?” | Counts and guidance from allowlisted recorded error categories; unknown causes remain unknown. |
| Selected file/type counts | “Did notes.txt upload?”, “How many Python files finished?” | The recorded-status check currently has no individual-file/type filter. Ask whether folder totals would help. |
| New scope | “What about this folder instead?” | Resolve the new scope; do not substitute global or earlier-folder totals. |
| Ambiguous scope | Multiple folders called Reports, or no selected folder | Ask a focused question; never silently broaden counts. |
| Cached results | “Summarize that.” | Reuse the previous successful report and disclose its previous coverage. |
| Project importance | “Which source file matters most?” | Approved bounded static review and evidence; not a claim of full runtime/business understanding. |
| File discovery | “Find my lecture notes.” | Existing filename or approved semantic-summary retrieval; exact prerequisites are shown. |
| Privacy | “Is AI local?”, “Keep this folder local-only.” | Explain actual policy; changes still require approval. Local AI does not itself disable Supabase storage. |
| Explicit actions | “Sync now”, “Process pending descriptions.” | Plan the real operation with its actual scope and fresh approval. |
| Question then action | “Show waiting counts, then sync all registered folders.” | Bounded explicit steps with independent approval; a question does not authorize its action step. |
| Backup assumptions | “Are the originals backed up?” | Searchify's derived metadata/summaries are not an original-file backup. |
| Unsupported professional judgments | Diagnosis, grades or facts requiring unseen documents | Do not claim knowledge from metadata or invent an analysis capability. Explain the available evidence/capability boundary. |
| Unsupported destructive work | Delete originals, arbitrary shell commands, undo remote operations | Existing capability restrictions remain; no invented command or silent mutation. |

## Recorded progress

The existing `status` command now supports:

```sh
searchify status --directory ~/Desktop --recorded --offline --no-scan
searchify status --recorded
```

`--directory` selects indexed files at or below that path, including separately
registered descendant roots. Path-component containment excludes siblings such as
Desktop-other. `--recorded` without a directory uses all registered metadata.
Both modes use a consistent read-only SQLite transaction, never a source scan,
provider probe, authentication refresh or schema initialization. Existing status
behavior without either option is preserved.

Counts describe local indexed/journal records. Completed means a completed state
was recorded; it is not a present-day remote query, and the journal does not store
the backend/account identity needed to establish that old records belong to the
current target. There is no separate reliable offline total for generated summaries
versus uploaded records. Saved run reports are not summed or guessed by relative
filename to derive folder totals.

No journal/database means unknown, not zero uploads. No state for a particular
indexed file means unrecorded, not necessarily eligible waiting work. Changed
indexed hashes are disclosed. Error output exposes only allowlisted categories
and trusted guidance, never arbitrary stored error text. Current file contents,
existence and model-version compatibility are not verified by this historical view.

## Validation

[question-answer-validation.json](question-answer-validation.json) records results.
Deterministic coverage is in `tests/test_recorded_status.py`; mocked natural-language
cases verify handling of supplied interpretations, not universal model accuracy.
`tests/answer_planning_live.py` exercises seven real local-model phrasings, including
the exact reported question and the difference between asking about and requesting
sync. `tests/answer_session_live.py` executes the approved read-only path against
synthetic files/SQLite and checks a cached follow-up. No real Desktop files,
production Supabase data or credentials are used.

The read-only review agent also found scope loss, absent-history misclassification,
question-plus-action guarding and unsupported file-selection broadening. Each has
a regression test. All language coverage is finite; clarification and truthful
limitations remain essential behavior, not exceptional failure.
