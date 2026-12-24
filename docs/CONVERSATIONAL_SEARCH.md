# Conversational file discovery

Natural-language search plans still use the existing command planner, schema,
review, approval and trusted CLI dispatch. Default chat search answers now show
up to five possible matches with paths, short saved descriptions when available,
and plain-language coverage limits. `/details` retains the complete returned list.
Standalone commands, explicit table/bullet/paragraph preferences and noninteractive
output keep their existing rendering. No database schema or retrieval change is made.

Examples:

- “I saved some notes. Where are they?” → plan a filename search for meaningful
  clues, rather than demand an exact name.
- “Find the PDF about cell biology; I don't remember its name.” → the planner can
  choose existing semantic search over saved descriptions, subject to its existing
  configured-database prerequisites. There is no new extension-filter flag.
- “Tell me about the first file.” → use that result's saved description, explicitly
  marked as historical; filename-only results cannot provide a content summary.

Search reports record whether they used filenames or descriptions, and the number
of registered roots governing eligibility. This does not claim every registered
folder has been fully indexed or synced. Original file contents are not read by
search. Candidate paths are checked against existing availability and directory
rules before display. Similarity is not treated as certainty.

Unregistered folders are not searched, counted or invented. The reply suggests
asking for an approved immediate-folder inspection at a user-selected location.
It does not automatically scan the computer, register folders, sync, or treat a
bare yes as approval for unspecified filesystem access. This iteration does not
implement a new missing-folder discovery flow or a new raw-file summarizer.

## Verification

Baseline: 448 offline tests passed before this change. Final: 457 passed using
`PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1 .venv/bin/python -m unittest discover -s tests`.
Nine added tests cover concise rendering, empty results, bounded results, explicit
tables, cached-description and metadata-only follow-ups, actual approved SQLite
index search, and the existing semantic CLI path with real directory filtering
and mocked retrieval. Synthetic fixtures only; network guards remain active.
Ruff source checks, source formatting and `git diff --check` pass.

Ollama/retrieval responses are mocked for deterministic tests. Live-model language
understanding and live Supabase retrieval are not verified by this test run.
Search now accepts `--directory PATH`; natural-language searches retain the selected
folder unless all registered folders are explicitly requested. Filename filtering
happens before the display limit. Semantic filtering applies to the returned
candidate set, so relevant in-scope results may still be missed. Search errors retain existing failure
reporting rather than pretending there are no matches.


## Documentation requests and startup

`searchify inspect --documentation PATH` finds documentation filenames in the root
and within conventional `docs`, `doc`, and `documentation` directories. The metadata
scan is capped at 2000 entries and 3 levels below the project root; it skips hidden,
protected and linked paths, reports partial coverage and never reads contents.
No registration, index, database connection or model is needed for this command.
The conversational planner has a separate `documentation_files` information need
so “is there documentation to understand this directory?” leads to that lookup,
rather than command help or an unrelated global semantic search. Approvals remain
mandatory. Immediate-only requests cannot expand into documentation subfolders.

Chat search matches use numbered names, indented full paths and short stored
descriptions, with wrapped lines aligned under each match. A current explicit
paragraph request is respected; a paragraph preference inherited from a folder
overview does not flatten a later search. Table and bullet requests remain supported.
The bundled mascot is displayed above chat startup information in interactive
colour terminals; narrow, no-colour and dumb terminals use a compact text mascot.
Piped startup is quiet. Existing routine sync/summarize banners remain compact.

Verification for this update: baseline 457 tests; final 470 offline tests passed.
Ruff source and new-test checks, formatting and `git diff --check` passed. The 13
new tests cover documentation planning/approval, real filename suggestions,
protected/link exclusion, missing documentation, scope filtering for both search
paths, local filtering before limit, pre-transmission validation, mascot rendering
and wrapped indentation. See `documentation-discovery-tests.log`.

`tests/documentation_planning_live.py` additionally passed 3/3 real local Ollama
planning checks, including the reported original question and its correction.
It used synthetic paths only, executed no commands and accessed no database.
This does not assert successful retrieval from a live remote database or verify
that documentation contents actually explain a project. No production data was used.

Content-based follow-ups and the optional `/scan` scope menu are documented in
[CONTENT_REVIEW.md](CONTENT_REVIEW.md). This adds a bounded local text reader and
fixed documentation-orientation recommendations; it does not add arbitrary PDF
reading or unrestricted computer scans. The filename-only flow remains available.

Startup is now concise: a short welcome, local-AI/help shortcuts, chat ID and
current folder. Setup and failure notices appear only when needed; detailed
workspace/provider counts remain available through status and doctor. The mascot
has a 30-frame pixel-assembly greeting (about 2.3 seconds plus rendering) in interactive colour terminals,
leaving one static image without repeated frames in scrollback. Pipes, plain/narrow
terminals and reduced-motion settings stay static. Set
`SEARCHIFY_NO_ANIMATION=1` or `REDUCE_MOTION=1` to disable animation.
Startup verification: 486 offline tests passed; Ruff and formatting checks passed.

The mascot’s coloured pixels start scattered and ease into their final positions.
Ctrl-C skips the animation and continues startup. Animation tests verify deterministic
movement, final reconstruction, reduced motion and interruption cleanup; the updated
offline suite passes 488 tests.

Operational reports now retain structured sections and tables even when a prior
conversation requested paragraphs. This keeps storage evidence distinguishable;
see [Structured reports](STRUCTURED_REPORTS.md).
