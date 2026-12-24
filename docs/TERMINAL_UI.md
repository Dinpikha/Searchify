# Terminal UI

Searchify uses Rich, with no additional UI dependency. The original static mascot
is unchanged. This redesign changes presentation, not routing, synchronization,
authentication policy, command validation, or approval requirements.

## What caused the inconsistent layout

- The input manually drew borders using a separate terminal-size calculation.
  Native input could wrap beyond that border.
- Reports used different label proportions for summaries and section grids.
- A centering hook covered ordinary output, but Rich appends live progress after
  that hook. Spinner messages consequently started in a different column.
- Plans mixed field lists and large before/expected tables, adding separators.
- Result headings and per-line print statements looked disconnected from reports.

## Shared design

`searchify/ui/theme.py` defines the palette, padding, and viewport geometry.
`searchify/ui/layout.py` supplies the column and label/value layout.
`cli/output.py` applies the column within interactive chat and provides labelled
state notices. `cli/presentation.py` reuses the fields for summaries and report
sections, while keeping the report data/cache independent from rendering.

| Terminal width | Chat column | Left margin |
| --- | --- | --- |
| 60 | 56 | 2 |
| 80 | 76 | 2 |
| 100 | 96 | 2 |
| 120 | 104 | 8 |
| 153 | 104 | 24 |

Plans retain rounded approval borders. Operational reports use borderless section
headings, shared label/value grids and file tables to avoid repeated boxes.
Conversation text and the `›` input stay unboxed. Labels align in a fixed column;
very narrow views stack labels above values. Paths may display a home prefix as
`~`, but stored paths and displayed executable commands retain their full values.

Purple identifies the brand/headings; cyan indicates activity/information; green
indicates successful checks; amber indicates warnings/authentication; red indicates
errors. Gray is secondary metadata. Text labels retain meaning without color.
The existing `NO_COLOR` and dumb-terminal fallbacks remain supported.

Live progress uses Rich's public render callback, with geometry recalculated per
frame. The centered-layout flag is captured before the refresh thread starts,
since context variables are not automatically inherited by that thread.

## Input and keyboard behavior

On supported POSIX terminals, `ui/chat_input.py` wraps by terminal cells and keeps
up to eight editing rows visible. Submitted text remains fully visible in scrollback.
Supported editing includes arrows, Home/End, Backspace/Delete, Ctrl-A/E/K/U/W,
Alt-B/F, Ctrl-left/right, and session history through up/down or Ctrl-P/N.
Ctrl-C cancels and Ctrl-D on an empty field exits as before. Bracketed paste turns
embedded newlines into spaces rather than submitting a request. Resizing redraws
the active field; existing scrollback is not rewritten.

Input history is memory-only, limited to 20 entries, reset at session start, and
excludes entries changed by secret redaction. Output is always redacted independently.
The editor returns input to the existing trusted session loop; it cannot execute it.
Approval still uses the existing confirmation path. Credentials still use hidden
`getpass`, including refusal of its visible fallback. Terminal editing settings and
bracketed-paste state are restored on submit, cancellation, and EOF.

Windows, non-TTY input, `NO_COLOR`, and dumb terminals use native input instead.
That fallback retains the terminal's own editing/wrapping behavior. The small editor
is not a complete readline replacement (for example, search bindings and IME-specific
behavior are not implemented). Wide characters and combining marks are supported;
complex emoji grapheme navigation may vary with the terminal.

## Before and after

Previous layout pattern (excerpt):

```text
╭─ Ask Searchify ────────────────────────────────────────────────
│ › check the cloud
╰───────────────────────────────────────────────────────────────
⠋ Reading cloud metadata...
                CLOUD CONNECTION
                Session: Expired
                ...
```

The current [rendered example](terminal-ui-example.txt) is produced with the real
rendering components at 80 columns and synthetic paths. It includes the compact
input, aligned plan, sign-in-required state and labelled cancellation. Example
values are fixtures, not observed workspace statistics.

## Verification

`tests/test_terminal_design.py` covers all five widths, Unicode cell widths,
long paths/commands, redaction, resize geometry, progress refresh-thread alignment,
native fallback, keyboard editing, and actual POSIX pseudo-terminal typing, paste,
Ctrl-C and EOF. Terminal restoration is checked after each pseudo-terminal operation
(with macOS's kernel-managed PENDIN status bit excluded).

Existing presentation tests verify actual progress counts and display cleanup on
failure. Existing session/authentication tests retain approval, cancellation,
read-only recovery, and secret-handling coverage. UI-specific expectations now
allow aligned whitespace rather than depending on a single space after a label.

Run the offline suite and source checks:

```sh
PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests -q
.venv/bin/ruff check searchify/
.venv/bin/ruff format --check searchify/
```

No live cloud verification or real credential prompts are needed for these checks.

## Files changed in this UI pass

- Shared primitives: `ui/theme.py`, `ui/layout.py`, `ui/chat_input.py`.
- CLI integration: `cli/output.py`, `cli/presentation.py`, `cli/session.py`,
  `cli/execution.py`, `cli/cloud_connection.py`.
- Tests: `test_terminal_design.py`, `test_centered_workspace.py`,
  `test_cli_presentation.py`, `test_cli_agent.py`, `test_guidance.py`,
  `test_sync_failures.py`. Existing rendering assertions were adjusted for aligned
  labels and labelled result notices; operation/security assertions remain.
- Documentation: README, developer guide, this design note, and the rendered example.

Paths above are relative to `searchify/` or `tests/` as appropriate. Other existing
uncommitted changes predate this UI pass and were preserved.

## Local validation result

On macOS with the isolated virtual environment (Python 3.15):

- Baseline: **634 tests passed** before UI edits.
- Final offline suite: **645 tests passed**, including 11 new terminal-design tests.
- Source Ruff lint and format checks passed (117 source files checked for formatting).
- Changed/new focused test files passed Ruff lint.
- Isolated smoke commands `help`, `doctor --offline`, `status --no-scan --offline`,
  and `sync --dry-run` all returned exit code 0 using a disposable empty workspace.
- Wheel build succeeded with `--no-isolation`; no dependency installation was required.

Full-worktree `git diff --check` still reports an existing trailing space in the SQL
literal at `searchify/indexer.py:94`, outside this UI change. No real cloud session,
source synchronization, or production credentials were used for verification.
The CI Python 3.10–3.12/platform matrix was not run locally. Windows native-input
behavior is a documented fallback, not a claim of tested interactive Windows editing.
