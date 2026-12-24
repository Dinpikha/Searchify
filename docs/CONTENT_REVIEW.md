# Choosing content-review scope

A filename listing is not a content recommendation. Documentation requests with
source-evidence needs now use `inspect --documentation --read-contents PATH`.
When a model recognizes documentation discovery but drops an explicit current
“read the contents” request, trusted planning code offers the scope menu rather
than repeat metadata lookup. This guard only proposes a workflow: it grants no
read permission. Current explicit no-content and immediate-only limits still win.

In chat, `/scan` opens this same trusted CLI path for the discussed folder (or cwd
if none is selected). After a documentation lookup it uses documentation candidates;
otherwise it uses a bounded inventory of supported text files. Search results and
documentation listings advertise this optional next step. It never scans other
registered folders implicitly or registers/syncs anything.

The ordinary plan approval precedes candidate selection:

1. All eligible candidates in this bounded review.
2. Candidates in particular folders (choose numbered candidate-parent folders).
3. Particular candidate files (choose numbered files).
4. Do not read contents (default).

After selection, Searchify lists the exact selected paths and byte limits and asks
for a separate read approval. Metadata enumeration can occur before this approval;
source-content reading cannot. Cancel, EOF or invalid choices read nothing.
Noninteractive content review refuses rather than prompting or silently reading.

The reader reuses the existing `core.importance.read_source` boundary: each path
component is opened without following links, regular files must have one hard
link, and protected/hidden paths are excluded. Local reading is capped at 80 files,
32 KiB per file and 512 KiB total. Documentation inventory checks the root and
conventional documentation folders to depth 3 / 2000 entries. General text inventory
reuses the existing depth-6 / 4000-entry source inventory with explicitly supplied
supported extensions. Markdown, RST, TXT, Python and TOML are supported. PDFs,
HTML and binary/non-UTF-8 contents are not handled by this review; unsupported
candidates and partial coverage are disclosed. This is not an unlimited content
scan or a replacement for the existing indexing pipeline.

Recommendations use fixed heading signals for project orientation, architecture,
setup and execution flow, plus a small README prior. They are suggested starting
points, not LLM semantic understanding of every sentence or universal importance
scores. If no strong signals exist, Searchify says it cannot identify a clear
starting point. Only paths and fixed evidence labels are retained in session
reports; raw text, document instructions and excerpts are not forwarded to AI,
executed, uploaded or persisted. A later user-approved chat-summary save retains
the normal bounded outcome notes, not the source contents.

## Verification

Baseline: 470 offline tests passed before this update. Final: 484 passed.
Command: `PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1 .venv/bin/python -m unittest discover -s tests`.
Evidence: `content-review-tests.log`. Fourteen added tests cover recommendation
signals, scope choices, declining selection/approval, EOF, individual files/folders,
symlink replacement after approval, no-network execution, document injection,
noninteractive refusal, byte truncation, explicit read/no-read interpretation,
`/scan` and real approved CLI dispatch. Ruff source/new-test checks, source
formatting and `git diff --check` passed. Tests use synthetic files exclusively.

The initial live Ollama run still dropped the explicit read request (3/4 passed).
After the trusted offer-menu guard was added, all four scenarios in
`tests/documentation_planning_live.py` passed against local Ollama, including the
reported follow-up. These planning checks used synthetic paths and executed no
commands or database operations. No production Supabase data or credentials were
used. No database migration, provider adapter, commit or push is part of this update.
