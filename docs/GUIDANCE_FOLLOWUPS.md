# Explanatory follow-ups without repeated inspection

The reported sequence was reproduced with a synthetic Searchify project and nested
package directory. The follow-up “how do I include the subfolders for the
summarization?” now answers a guidance question instead of repeating inspection.

## Root causes

Directory explanation goals previously shared the inspection route. There was no
semantic distinction between asking how to use a capability and asking for fresh
filesystem information. The model also lacked the previous report's explicit
access/coverage facts. A broad pronoun fast path could consume complex follow-ups
as individual-file explanations. Directory candidates were deduplicated by strings,
which could show spelling aliases as separate choices on case-insensitive hosts.

## Current behavior

The interpreter identifies response mode (guidance, answer, action) and requested
depth. Guidance bypasses command selection, directory resolution and execution.
Session context includes a bounded, verified prior-result coverage snapshot, without
source evidence, paragraph bodies or detailed file contents. The chosen folder stays
in memory. Complex follow-ups reach semantic interpretation; narrow known-state and
selected-result answers remain deterministic.

The local model selects relevant fact IDs from the real command capability registry
and the verified prior coverage. Trusted code assembles the selected wording and a
validated optional follow-up question. It revalidates those facts against actual
session context before display. The model cannot submit free-form command advice,
flags, arbitrary success claims or action objects through this path. Raw prose was
tried during development; live Ollama invented flags despite prompt instructions.
That approach was removed, and fabricated prose/facts now have rejection tests.

This is semantic selection over known product capabilities, not a table of user
phrases. It does not provide arbitrary general-purpose chat. The model can still
choose irrelevant facts; accurate relevance for every phrasing is not guaranteed.
Facts themselves must be maintained with the explicit capability metadata, and the
generated command handbook exposes them for review.

Recursive paragraph overviews are not currently supported. An immediate overview
can inspect a selected subfolder with approval. File-content summaries through sync
are a separate workflow: eligible descendants follow registration rules, the command
covers all registered roots, and descriptions/search data are saved to the database.
Those effects require a new reviewed plan and approval. Requesting recursive overview
cannot silently downgrade to another immediate inspection.

Folder aliases are deduplicated by filesystem identity. A project directory and its
nested package remain distinct choices, including on case-insensitive filesystems.
Distinct case-sensitive directories are preserved. No real user directories were
scanned for this change.

## Evidence

See [guidance-validation.json](guidance-validation.json).
`tests/test_guidance.py` covers advice/action separation, provenance, forged text,
raw shell/success claims, unavailable facts, pending-state cleanup, recursive
coverage enforcement, real dispatch, and filesystem aliases.

Run the opt-in real-model three-turn regression with:

```sh
PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1 .venv/bin/python tests/guidance_session_live.py
```

It uses only temporary synthetic files and SQLite, empties Supabase configuration,
and guards source-directory enumeration and approvals after the initial inspection.
The three requests are the initial overview, the reported how-to question, and an
explicit request to include subfolders. Only the initial inspection may execute.
The test does not establish universal conversational accuracy or exercise production
data. Historical evidence files remain historical snapshots.
