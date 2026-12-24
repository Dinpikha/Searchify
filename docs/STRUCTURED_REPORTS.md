# Structured terminal reports

Operational reports use compact, borderless sections rather than paragraphs or
repeated panels. Approval plans retain their existing border and approval flow.
No new dependency, database schema, cloud request or processing algorithm is introduced.

## Shared components

- `ui/theme.py`: palette, maximum content width and common label width.
- `ui/layout.py`: shared responsive content column and display-only path shortening.
- `ui/reporting.py`: section headings, aligned fields, responsive file tables,
  empty states, plain output and duplicate-note prevention.
- `cli/presentation.py`: sanitized report cache, shared rendering and cached `/details`.
- `cli/result_reports.py`: synchronization summaries, dry-run previews and storage details.
- `cli/status_report.py`: separate local, live-cloud and storage evidence sections.
- `cli/search_answers.py`: structured search/documentation candidates and scope caveats.

Status, live verification, file discovery/search, processing results, saved sync
history, previews and structured authentication/error results reuse these components.
Conversational replies and diagnostic logging remain ordinary text. Machine-readable
JSON artifacts keep their existing schemas; redirected human reports are plain,
structured text rather than the former prose format.

## Evidence and colors

Purple identifies report headings; cyan identifies information and local recorded
completion; green is reserved for explicit verified success. Amber means pending,
partial or unknown. Red identifies failures or records absent from the visible
query. Gray is secondary information. Text labels convey the same meaning without
color. Producers explicitly attach a `StatusText` state; words in ordinary strings
cannot accidentally turn a result green.

Local completion is not live cloud verification. Unknown cloud counts remain
Unknown, never zero. A missing visible record does not prove deletion: account,
permissions, filters and stale state can affect visibility. Original files remain
local; successfully written derived summaries and embeddings reside in Supabase.
SQLite holds metadata and processing history, not copies of file-summary text.

Sync pending counts use an available local journal snapshot, otherwise Unknown
unless the result establishes no remaining work. Historical completed counts describe
the recorded operation, not current cloud presence. File-level failures can leave
successfully generated summaries only in memory; generation alone is not persistence.
Skipped groups use recorded reasons and do not count unseen descendants of pruned
folders. Rendering never scans files, verifies the cloud or authenticates.

## Responsive behavior

Shared report geometry caps the content column at 104 cells. Narrow tables become
stacked labelled entries. Interactive large results show a bounded listing; `/details`
uses cached evidence without rereading sources. Plain redirected tables retain all
supplied rows. Long values fold within the available width. Existing terminal input,
keyboard behavior, confirmation and privacy checks are retained.

## Validation

The original baseline was 693 passing tests. Rendering tests exercise widths 40,
60, 80, 100, 120 and 153, no-color and ANSI output, Unicode paths, empty and large
results, semantic colors, partial writes, redaction, cached details, duplicate
prevention and stable evidence counts. All fixtures are synthetic. These are
rendering/integration checks, not new live Supabase verification evidence.

See [rendered synthetic examples](structured-report-examples.txt). The examples
illustrate presentation only and are not the current workspace's storage state.

Final validation: **711 tests passed** (18 new rendering tests), source Ruff lint
and formatting passed (124 source files), and the wheel built successfully.
Offline CLI smoke checks used a disposable empty database and report directories;
no live cloud or source-file inspection was used for this presentation change.

Evidence follow-ups now use typed prefix-hash/line references and shared clickable
path cells. See [Grounded conversation](GROUNDED_CONVERSATION.md).
