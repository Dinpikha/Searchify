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
Existing folder-scoped search limitations remain; a folder-specific request must
not silently become an all-root search. Search errors retain existing failure
reporting rather than pretending there are no matches.
