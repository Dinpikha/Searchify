<div align="center">

# 🔍 Searchify

![Searchify Mascot](searchify/ui/searchify_mascot.png)

**New to the codebase?** If you're a developer looking to understand the repository, start with the [Developer Guide](docs/DEVELOPER_GUIDE.md) for a guided tour of the architecture, source files, and execution flows.

For the storage, hashing and recovery decisions, read [Core state and safety boundaries](docs/DEVELOPER_GUIDE.md#14-core-state-recovery-and-documentation-boundaries). Function docstrings describe inputs, results, side effects and limits; comments explain the non-obvious safety decisions.

### **♫ Your Personal AI File Assistant ♫**
### **● LOCAL-FIRST FILE DISCOVERY**

*Local AI by default. Cloud summarization requires explicit opt-in; local-only roots stay local.*

</div>

---

## 🎯 What is Searchify?

Searchify is a **local-first AI-powered file discovery CLI** that helps you find files using natural language queries. It runs entirely on your machine — indexing, summarizing, and embedding locally — while optionally syncing only derived metadata (summaries + 768-dim embeddings) to Supabase for semantic search across devices.

**Privacy boundary**: Supabase synchronization receives metadata, validated summaries, and embeddings — never source contents or chunks. AI defaults to local Ollama. Explicitly enabling cloud summarization sends eligible source text and filenames to OpenAI; per-directory `--ai local-only` prevents that transmission. Extracted source text is never cached by Searchify.

---

## ✨ Features Implemented

### 📁 **Directory Registration & Rules**
| Feature | Command |
|---------|---------|
| Register roots with profiles | `searchify dirs add ~/Projects --profile code` |
| List registered directories | `searchify dirs` |
| Configure includes/excludes/max-size | `searchify dirs configure ~/Docs --include '*.md' --max-size 1048576` |
| Per-directory sync toggle | `searchify dirs configure ~/Docs --sync off` |
| Remove registration (metadata only) | `searchify dirs remove ~/Docs --yes` |

**Smart defaults**: Android profile excludes `build/`, `.gradle/`, `generated/`; Document profile supports text, Markdown, CSV, reStructuredText.

---

### 🔄 **Incremental Synchronization**
| Feature | Command |
|---------|---------|
| Dry-run (preview only) | `searchify sync --dry-run` |
| Normal sync (batch size 5) | `searchify sync` |
| Custom batch size | `searchify sync --batch-size 10` |
| Retry failed files | `searchify sync --retry-failed` |
| Retry permanent errors (after fix) | `searchify sync --retry-failed --retry-permanent` |

**Guarantees**:
- ✅ Content-hash based change detection (inode + size + mtime + ctime)
- ✅ Unchanged files reuse completed summaries/embeddings
- ✅ Progress persisted after **every file** — interruption safe
- ✅ Workspace locking prevents duplicate processing
- ✅ Unknown/foreign claims never stolen

---

### 🤖 **Local AI Processing**
| Component | Model | Purpose |
|-----------|-------|---------|
| **Intent routing** | `qwen2.5:0.5b` | Request dispatch and single-command proposals |
| **Summarization** | `qwen2.5-coder:7b` | Generate concise file summaries |
| **Embeddings** | `embeddinggemma-2:270m` | 768-dim vectors for semantic search |
| **Runtime** | Ollama (local default) | No cloud AI calls by default |

**Privacy**: Summaries checked for source/credential echoes before persistence. Chunks never written to SQLite or Supabase.

---

### 🔍 **Search & Discovery**
| Mode | Command | Description |
|------|---------|-------------|
| **Metadata** | `searchify search 'filename words'` | Local SQLite filename substring search |
| **Semantic** | `searchify search 'auth helpers' --semantic --limit 10` | Vector similarity via Supabase pgvector |
| **Status** | `searchify status` | Local index health + sync counts |
| **Live status** | `searchify status --live --directory ~/Projects --no-scan` | Read-only cloud metadata comparison; cached session required |
| **Reports** | `searchify report [--history] [--verbose]` | Timestamped JSON sync reports |

**No extracted text ever uploaded** — semantic search uses stored summaries only.

Folder status distinguishes **recorded local history** from **live cloud observations**.
In chat, “is this folder registered and summarized?” reads local records; “now check
the live cloud database” proposes a separate approved read. Live checks retrieve
only metadata—not summary bodies or vector values—and never scan source files or
upload anything. If a session is missing or expired, an interactive terminal offers
a **separate sign-in consent**: one refresh attempt, secure sign-in if needed, then
one retry of the same check. Non-interactive runs never start authentication or
credential prompts. Unknown counts stay unknown. See [Cloud authentication](docs/CLOUD_AUTHENTICATION.md).
See [Status verification](docs/CLOUD_AUTHENTICATION.md) for count definitions,
edge-case behavior, report examples and limits.

---

### 🩺 **Health & Diagnostics**
| Command | Purpose |
|---------|---------|
| `searchify doctor` | Interpreter, dependencies, connectivity |
| `searchify doctor --auth` | Keyring session + owner-scoped metadata read |
| `searchify doctor --offline` | Skip network/keyring checks; show AI roles and policy |

---

### 🛡️ **Privacy & Safety**
- **Source chunks never persisted** — not in SQLite, not in Supabase, not in reports
- **Summaries validated** — obvious source echoes rejected before write
- **Reports atomically published** — no history overwritten
- **Keyring for sessions** — no tokens in CLI args or `.env`
- **Explicit opt-in for live tests** — disposable local Supabase only

---

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        YOUR COMPUTER                             │
│  ┌─────────────┐    ┌─────────────┐    ┌─────────────────────┐ │
│  │  SQLite     │    │  Ollama     │    │  File System        │ │
│  │  (FTS5 +    │◄───│  (local)    │◄───│  (read-only)        │ │
│  │   metadata) │    │             │    │                     │ │
│  └──────┬──────┘    └──────┬──────┘    └─────────────────────┘ │
│         │                  │                                     │
│         ▼                  ▼                                     │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │              Searchify Pipeline                          │   │
│  │  Register → Scan → Index → Summarize → Embed → Sync     │   │
│  └────────────────────────────┬────────────────────────────┘   │
│                               │                                 │
│              ┌────────────────┴────────────────┐               │
│              ▼                                 ▼               │
│  ┌─────────────────────┐            ┌─────────────────────┐   │
│  │   Supabase          │            │   Local Reports     │   │
│  │   (metadata +       │            │   (JSON, timestamped)│  │
│  │    summaries +      │            │                     │   │
│  │    embeddings)      │            │                     │   │
│  └─────────────────────┘            └─────────────────────┘   │
└─────────────────────────────────────────────────────────────────┘
```

---

## 🚀 Quick Start

Interactive chat uses a centered column up to 104 characters wide, including plans,
results and approval prompts. The original mascot appears at its original size, without resizing or animation,
followed by a short welcome, local-AI status and current folder.
Plain/narrow terminals use a compact text mark. There is no startup animation.
Workspace details are available
through `searchify status` and `searchify doctor --offline`.

Chat uses a borderless, wrapping `›` prompt. Plans and reports share label alignment,
spacing and restrained status colors. `NO_COLOR` is supported; plain terminals retain
a native input prompt. See [Terminal UI design](docs/TERMINAL_UI.md) for examples
and keyboard/fallback details.

Ask “Summarize this folder, exclude caches and environment files, and sync the
results” to review exclusions and then approve processing separately. Sync shows
one live progress area; its final result separates generated summaries, cloud
writes, failures and recorded skips. Folder status distinguishes SQLite history
from live verified cloud metadata. File summary text is persisted in Supabase,
not SQLite; original files remain local. See [Conversational outcomes and storage](docs/CONVERSATIONAL_OUTCOMES.md).
For a read-only filename reconciliation, use `searchify status --live --directory PATH --no-scan --files`. See the [sync consistency investigation](docs/SYNC_CONSISTENCY.md) for evidence and interruption behavior.

Launch `searchify` in a terminal to open the local command assistant. Describe
a task or question in the input box: “add ~/Documents”, “refresh my file index”, “find
invoice files”, or “preview a sync”. Existing commands such as
`searchify search "invoice"` still work directly in your shell.

The assistant shows the exact proposed command, current workspace checks, scope,
expected effects, and any AI/database access. Each command runs only after you
type `y` or `yes`, then Searchify checks the actual result. Explicit multi-operation
requests can plan up to three steps, each with a fresh approval. Cancellation,
failure or failed verification stops the remaining steps. Enter cancels by default.
Use `/help` for examples, `/exit` or Ctrl-D to leave, and Ctrl-C to cancel input.
An explicit `searchify chat` also opens the assistant.

The assistant knows the folder you launched it from: say “inspect this folder”
or “which file here should I start with?”. For a named folder, it lazily searches
the current folder, its parent and your home directory; multiple matches require
a numbered choice. Discovery reads directory names only, skips hidden/protected,
system and dependency folders, and never follows symbolic links. Searches are
bounded, not a complete computer inventory; use `searchify locate NAME --root PATH`
to search another location. Nothing is registered or indexed by discovery.

For “which files here are most important?”, Searchify offers a source review:
it shows the folder, content-reading limits and ranking criteria, then asks for
approval. `searchify importance [PATH]` does the same directly. After permission,
it reads selected documentation, Python sources and `pyproject.toml` locally,
identifies declared command entry points and static local imports, and ranks
architectural starting points with file/line evidence. The result reports skipped
and truncated files. No source text is sent to AI or saved in reports. This is a
bounded static review, not a claim about business importance; dynamic imports and
non-Python dependencies are not resolved. Plain inspection still reads no contents.

Conversational searches show possible matches as numbered names with indented
paths and short saved descriptions when available. Reviews retain compact reports
with coverage notes; search candidates are not guaranteed identifications. A small live activity indicator appears
while supported terminal work runs, with actual file counters for source review;
no-colour/dumb terminals use a static message. Piped command output keeps its
existing format and contains no live progress.

Inside the assistant, `/details` expands the latest report and `/details 2` shows
one result's full evidence without reading files or rerunning the command.
Standalone search/importance commands accept `--details` for full result details.
Report details stay in memory and are cleared when a new assistant session starts.

Ask “how do I exit?” to see `/exit`, `/quit` and Ctrl-D, with an optional `y/N`
confirmation to leave immediately. Answering no keeps the session open. Direct
`/exit` offers continue, save-summary-and-exit, or exit without saving. Ctrl-D
exits without saving; neither exit path needs a model.

To find a document that explains a project, ask “find documentation for this
folder” or run `searchify inspect --documentation PATH`. This checks filenames at
the root and in conventional documentation folders without reading their contents.
It suggests only files actually found; it cannot verify their usefulness from names.

To request a content-based recommendation, say “read the documentation and suggest
where to start”, type `/scan`, or use
`searchify inspect --documentation --read-contents PATH`. After the plan approval,
choose a reading scope:

1. All eligible candidates within the displayed limits.
2. Candidates in particular folders.
3. Particular candidate files.
4. Do not read contents (default).

Searchify lists the selected paths and asks again before reading. The local review
supports Markdown, RST, TXT, Python and TOML, with a maximum of 80 files, 32 KiB per
file and 512 KiB total. PDFs and binary content are excluded. Recommendations use
fixed heading signals for orientation, architecture and execution flow, not a
complete semantic assessment. Source contents are not sent to AI or saved by this
review. See [Content review](docs/CONTENT_REVIEW.md) for scope and safety details.

For a scoped sync, ask “sync this repository and review env/cache exclusions first”.
The assistant shows proposed rules before saving them: choose `y`, `n`, or `e` to
add more exclusions. Saving rules does not start processing; a separate command
approval follows. Existing exclusions and privacy settings are preserved. Direct
`searchify sync --directory PATH` uses saved rules for that exact registered root;
nested registered roots remain separate. See [Sync rule workflow](docs/SYNC_RULE_WORKFLOW.md).
Interactive sync/summarize shows the current filename and remaining candidates.
A rough ETA appears only after two successful completions; file sizes can vary.

File searches retain the folder currently being discussed. The standalone form is
`searchify search "notes" --directory PATH`; add `--semantic` to search saved
descriptions through configured Supabase. Filename filtering happens before the
display limit; semantic filtering uses the returned candidate set and may miss
other in-scope matches. Unregistered and unindexed files are not covered by search.
See [Conversational search](docs/CONVERSATIONAL_SEARCH.md).

Each chat has an ID. Only an explicit exit-time save writes a summary to the local
chat database. Startup can load saved summary context; `searchify chat --fresh`
ignores it, `searchify chat --list` lists saved IDs, and
`searchify chat --resume CHAT_ID` resumes one. Saved notes are historical context,
never permission to rerun commands. Personal-name recall asks before looking for
explicit introductions in saved summaries. See [Chat memory](docs/CHAT_MEMORY.md).

`searchify inspect [PATH]` shows immediate entries and file sizes without reading
contents or requiring registration. It highlights conventional starting files
such as README and project manifests; it cannot determine semantic importance.
Both commands work directly without AI; assistant execution still needs approval.

First time here? Use the short guide or optional folder walkthrough:

```bash
searchify getting-started
searchify getting-started --interactive
searchify help
searchify help dirs add
```

The walkthrough defaults to local-only AI and asks before registering a folder.
It never starts indexing or sync. You can begin with local filename search using
`searchify index`, then `searchify search "invoice"`. Sync and search by meaning
also require the configured Ollama models and Supabase connection.

For focused help, use `searchify getting-started --topic privacy` or
`searchify getting-started --topic providers`. A local-only folder still follows
the separate synchronization setting for its metadata and descriptions.

Opening the assistant inspects existing metadata only; it does not index, sync,
probe providers or sign you in. Planning begins when you submit a request and
uses local Ollama. Planning receives your request, registered folder metadata,
counts, current location, bounded conversation memory and previous result references;
it never opens original file contents. Greetings and cwd questions need no model
call or directory discovery. Folder discovery begins only for actionable requests.
No transcript is saved by Searchify. Approved commands may read source contents
and use local Ollama and the configured database as shown in the plan. Assistant
execution forces AI local even if global cloud summarization is enabled; standalone
CLI provider policy remains unchanged.

The assistant supports folder inspection and permission-gated importance reviews,
existing folder registration, AI/sync folder settings,
indexing, search, status/doctor, sync/summarization, reports, and proposal-only
review/organize operations. Advanced flags remain available through the standalone
CLI. It does not execute shell scripts, delete original files, change global
provider credentials, or autonomously replan. Genuine ambiguities produce a
focused clarification; previously answered questions are not repeated verbatim. Workspace/target changes while approval is
pending require a new review. New folders default to local-only AI.

Ensure Ollama and the configured planning model are available before entering a
model-interpreted request; greetings, cwd and cached result questions work offline.
`SEARCHIFY_ROUTER_MODEL` defaults to `qwen2.5:0.5b`. Its system rules distinguish
conversation, command explanations, single-command requests and tasks needing
planning. Single-command proposals use the small model and the real command
registry. Multi-step tasks use `SEARCHIFY_COMMAND_MODEL`. Both paths require the
same validation and approval; neither model executes commands directly. `/route`
shows the last dispatch path. See [Task dispatch](docs/TASK_DISPATCH.md) for limits.
`SEARCHIFY_COMMAND_MODEL` defaults to `SUMMARY_MODEL`
(or `qwen2.5-coder:7b`). `SEARCHIFY_COMMAND_PROVIDER` accepts only `ollama`; cloud
summary opt-in never changes the planning provider. A model error or invalid plan
runs nothing and never falls back to cloud AI. Literal supported commands can
also be pasted into the input box without using a model.

The session can reuse exact, non-referential file-search or names-only routes after
two separate successful results receive positive feedback. Complaints invalidate
recognized candidates; silence does not promote a route. `/feedback` shows counts
and `/feedback reset` forgets them. Approval and privacy checks still apply to every
execution. This is session-only reuse, not persistent profiling or model training.
See [Routing feedback](docs/ROUTING_FEEDBACK.md) for bounds and limitations.

The planner derives its capability catalog from the real argparse command tree.
It knows the supported assistant arguments, actual CLI flags, effects, approval
rules, prerequisites and limitations. Advanced standalone flags are discoverable
but cannot be silently passed through or dropped inside the assistant. Generated
commands must validate and round-trip through the current CLI parser.

Within one session, you can say:

```text
hi
where am i?
which files matter most here?
why is the second one important?
where is it located?
can u find python files here?
```

References use actual successful reports; ambiguous “it” questions ask you to
choose a result. “Python files here” uses the existing immediate metadata listing,
then filters the observed results; it is not a recursive file-type search. File
explanations reuse approved static evidence or stored descriptions, without new
source reads. Full runtime behavior is not inferred from import counts.

The session retains six short exchanges, pending clarification, discussed paths,
last plan/command/outcome and up to 50 reported references (20 sent to the model).
Raw conversation transcripts are not saved. Summary-only history is opt-in; see [chat memory](docs/CHAT_MEMORY.md). See [planner design and validation](docs/CONVERSATIONAL_PLANNER.md).

Run `searchify doctor`
to check live provider readiness, or `searchify status` for detailed index health.
Redirected command output retains the existing status fields and detailed sync
output. Use `--verbose` with sync for full details in a terminal. `NO_COLOR` and
`TERM=dumb` disable ANSI styling; routine commands never clear your screen.

```bash
# 1. Install
python -m pip install -e .

# 2. Configure SUPABASE_URL and SUPABASE_KEY using your secret manager.
# This guide explains the existing connection settings without showing secrets:
searchify getting-started --topic providers

# 3. Start Ollama (if not running)
ollama serve

# 4. Pull models
ollama pull qwen2.5-coder:7b
ollama pull embeddinggemma-2:270m

# 5. Register directories
searchify dirs add ~/Projects --profile code
searchify dirs add ~/Documents --profile documents

# 6. First sync
searchify sync --dry-run   # preview
searchify sync             # run

# 7. Search!
searchify search 'authentication' --semantic --limit 5
```

---

## Searchify web workspace

The optional browser workspace uses the loopback FastAPI adapter and the existing
Searchify Python services. It does not replace the CLI. From a clean checkout,
install the web extra and JavaScript dependencies, then keep both processes
running in separate terminals:

```bash
python -m pip install -e '.[web]'
npm ci
```

Terminal 1:

```bash
searchify-web
```

Terminal 2:

```bash
npm run dev
```

Open <http://127.0.0.1:5173/>. The API binds to loopback on port 8765; Vite uses
port 5173 and fails instead of silently switching ports, because the API only
accepts the configured local browser origins. Set `VITE_SEARCHIFY_API` only if
the API is intentionally running on a different loopback address. Never put
provider credentials in frontend environment variables.

Settings such as appearance and search defaults are stored in browser-local
storage. AI model and Supabase settings are displayed from live diagnostics but
remain read-only because the backend does not expose a safe configuration-write
API. Directory rules are saved through the existing local Searchify service.

## 🧪 Testing

Run the full offline suite in the isolated environment:

```bash
PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests
.venv/bin/ruff check searchify/
.venv/bin/ruff format --check searchify/
```

The most recent verified run passed 856 tests. This is a passing-test count, not a
coverage percentage or a live-service guarantee. Offline tests mock provider and
remote database boundaries; saved live evidence and reproducible retrieval metrics
are described separately below.


The Phase 1 synthetic corpus lives in `tests/corpus.py`. It uses only generated
test data, with separate `ordinary/`, `sensitive/`, and `adversarial/` trees.
The default corpus contains 12 files per group plus three size-boundary files.
PDFs are valid synthetic documents used to verify unsupported-file handling;
PDF extraction is not implemented.

Use the isolated environment and disable project `.env` loading for offline tests:

```bash
PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests -p test_corpus.py -v
```

Tests can import the helper through the existing `tests/` discovery path:

```python
from corpus import CorpusConfig, synthetic_corpus

with synthetic_corpus(CorpusConfig(seed=42, files_per_group=12)) as corpus:
    # Register only corpus.root; the manifest is an in-memory test oracle.
    manifest = corpus.manifest()
    source_markers = corpus.canaries
    # Run the scanner/pipeline against corpus.root here.
# The owned temporary tree is removed, including when a test raises.
```

The same configuration reproduces file paths, bytes, hashes, and markers across
runs; temporary absolute paths and filesystem timestamps are excluded from the
manifest. Smaller counts generate fewer format variants. Set
`include_size_boundaries=False` to omit the roughly 6 MiB of boundary fixtures.
All credential strings are intentionally invalid and personal details are
explicitly fictional, using reserved `example.invalid` email addresses.

```bash
# Offline E2E (no Ollama, no Supabase, no keyring)
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_pipeline_e2e.py -v
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_live_pipeline_guards.py -v
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v

# Live integration (requires disposable local Supabase stack)
# See docs/integration-readiness.md for exact setup
export SEARCHIFY_RUN_LIVE_E2E=1
export SEARCHIFY_LIVE_SUPABASE_URL=http://127.0.0.1:54321
export SEARCHIFY_LIVE_SUPABASE_ANON_KEY=<local-stack-anon>
export SEARCHIFY_LIVE_SUPABASE_SERVICE_KEY=<local-stack-service>
PYTHONDONTWRITEBYTECODE=1 python3 tests/live_pipeline.py --live
```

---

## 📋 Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `SUPABASE_URL` | — | Supabase project URL |
| `SUPABASE_KEY` | — | Supabase anon/service key |
| `OLLAMA_HOST` | `http://localhost:11434` | Local Ollama endpoint |
| `SUMMARY_MODEL` | `qwen2.5-coder:7b` | Summarization model |
| `EMBEDDING_MODEL` | `embeddinggemma-2:270m` | Embedding model (768-dim) |
| `SEARCHIFY_DB_PATH` | `~/.searchify/searchify.db` | Local SQLite DB |
| `SEARCHIFY_REPORTS_DIR` | `~/.searchify/reports/` | Sync reports |
| `SEARCHIFY_REVIEWS_DIR` | `~/.searchify/reviews/` | Review artifacts |
| `SEARCHIFY_PLANS_DIR` | `~/.searchify/plans/` | Organization plans |

### Phase 1 AI policy

| Setting | Default | Meaning |
|---|---|---|
| `SEARCHIFY_CLOUD_AI_ENABLED` | `false` | Explicit cloud AI opt-in (`true` or `false`) |
| `SEARCHIFY_SUMMARY_PROVIDER` | `ollama` | `ollama` or `openai` |
| `SEARCHIFY_EMBEDDING_PROVIDER` | `ollama` | Local embeddings only; preserves 768-dimension compatibility |
| `SEARCHIFY_COMMAND_PROVIDER` | `ollama` | Local command planning only |
| `SEARCHIFY_COMMAND_MODEL` | `SUMMARY_MODEL` | Ollama model used for the input-box assistant |
| `SEARCHIFY_CLOUD_SUMMARY_MODEL` | `gpt-4.1-mini` | Model for opted-in cloud summarization |
| `SEARCHIFY_OPENAI_API_KEY` | unset | Read only for an authorized cloud request; never printed |

Existing `OLLAMA_HOST`, `SUMMARY_MODEL`, and `EMBEDDING_MODEL` remain supported.
Selecting OpenAI without enabling cloud access is an error. Provider errors do
not trigger fallback. Use your shell's secret management for credentials; never
put them in command arguments, reports, or source control.

```bash
searchify dirs add ~/PrivateNotes --ai local-only
searchify dirs configure ~/Documents --ai local-only
searchify dirs show ~/Documents
searchify doctor --offline
searchify status --no-scan --offline
```

Restrictions persist across runs, profile changes, and re-registration. A
local-only ancestor also restricts nested registered roots. `--ai inherit`
explicitly removes that root's override; ancestor restrictions still apply.
`--sync off` controls Supabase synchronization separately from AI privacy.
Directory policy is resolved before transmission and checked again for each
chunk/merge; a policy change during processing aborts the file for retry.
Retrieval query planning and dev-time agents are explicitly **not implemented**.
The command assistant selects CLI actions; it does not add retrieval query planning. Queries
use local embeddings; search never sends source contents to an AI provider.
Doctor/status report cloud availability as unverified rather than sending a
cloud probe or inferring readiness from credentials.

### Phase 1 verification and retrieval baseline

The original 189-pass/2-environment-failure baseline is preserved in
[the Step 0 record](docs/phase1-step0-baseline.json). Declared dependencies are
installed only in `.venv`; offline testing disables project `.env` loading:

```bash
PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests -v
```

Canary tests exercise real scan/sync/summarization/repository paths with synthetic
model responses and disposable persistence. They audit SQLite (including legacy
FTS cleanup and sidecars), JSON reports, attempted writes, and owner-scoped remote
tables. No-outbound-AI tests guard sockets and the cloud adapter explicitly.

The separately opted-in runner uses a **new disposable local Supabase stack**,
never application credentials or production records. Set only that stack's
`SEARCHIFY_LIVE_SUPABASE_URL`, `SEARCHIFY_LIVE_SUPABASE_ANON_KEY`, and
`SEARCHIFY_LIVE_SUPABASE_SERVICE_KEY`, then run:

```bash
PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1 SEARCHIFY_RUN_LIVE_E2E=1 .venv/bin/python tests/phase1_live.py --live --output /tmp/searchify-evaluation.json
```

The fixed [dataset](searchify/evaluation/dataset.json) has eight synthetic files
and seven natural-language queries. The runner ingests curated descriptions
through the actual summary persistence service, embeds them with local Ollama,
and queries `SearchService → SemanticSearch → match_file_summaries` on real
pgvector. This measures retrieval given fixed descriptions, not generative
summary quality. It reruns retrieval to verify identical metrics and rankings.

The saved [baseline](docs/phase1-evaluation-baseline.json) records Precision@3,
Recall@3, MRR truncated at 3, dataset version/hash, stable relevant file IDs,
model digest, runtime versions, and migration names. Precision divides hits by
K even when relevance labels contain fewer than K files. `evaluation_failed`
means valid execution below quality thresholds; `execution_failed` means the
benchmark could not run and has no valid metrics. The runner exits nonzero for
either failure and verifies cleanup of its generated users and rows.

---

## 🗺️ Roadmap — Features to Implement

### 🎯 **High Priority**

| Feature | Status | Notes |
|---------|--------|-------|
| **Interactive TUI** | 🔄 Planned | Rich-based dashboard for browse/search/review |
| **Multi-chunk summarization** | 🔄 Planned | Large files → chunked summaries with overlap |
| **Query history & analytics** | 🔄 Planned | Track search patterns, improve ranking |
| **Reranker integration** | 🔄 Planned | Cross-encoder rerank for top-k results |

### 🎯 **Medium Priority**

| Feature | Status | Notes |
|---------|--------|-------|
| **PDF/Office extraction** | 📋 Planned | `pymupdf`, `python-docx` for document profile |
| **Image OCR** | 📋 Planned | Tesseract integration for screenshots/scans |
| **Git-aware indexing** | 📋 Planned | Use `.gitignore`, track commits for freshness |
| **Web UI (read-only)** | 📋 Planned | FastAPI + HTMX for remote browsing |

### 🎯 **Future / Nice-to-Have**

| Feature | Status | Notes |
|---------|--------|-------|
| **Plugin system** | 💭 Idea | Custom extractors, summarizers, embedders |
| **Team/shared indexes** | 💭 Idea | Encrypted shared Supabase projects |
| **Mobile companion** | 💭 Idea | React Native / Tauri for phone access |
| **Code-aware search** | 💭 Idea | AST-based semantic code search |

---

## 📁 Project Structure

```
searchify/
├── __main__.py              # CLI entry point
├── config/
│   └── settings.py          # Configuration (dataclass + .env)
├── ai/
│   ├── ollama_client.py     # Local Ollama HTTP client
│   ├── summarizer.py        # Summary generation
│   └── embeddings.py        # 768-dim embedding generation
├── core/
│   └── extractor.py         # Text extraction (2MB limit)
├── database/
│   └── repositories/        # Supabase repository layer
├── services/
│   ├── summary_service.py   # Summarization pipeline
│   ├── sync_service.py      # Incremental sync orchestration
│   └── search_service.py    # Semantic search
├── retrieval/
│   └── semantic_search.py   # pgvector RPC wrapper
├── ui/
│   ├── mascot.py            # Compact terminal wordmark
│   └── searchify_mascot.ansi
├── cli/
│   ├── sync.py              # `searchify sync`
│   └── summarize.py         # `searchify summarize`
├── indexer.py               # Local SQLite + FTS5 indexer
├── migrate_directories.py   # Local → Supabase dir sync
├── migrate_files.py         # Local → Supabase file metadata sync
└── supabase_client.py       # Auth + session management
```

---

## 📜 License

MIT License — see [LICENSE](LICENSE) for details.

---

## 🤝 Contributing

1. Fork & clone
2. Create feature branch: `git checkout -b feat/amazing-feature`
3. Run tests: `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v`
4. Commit & push
5. Open PR

---

<div align="center">

**Built with ❤️ for local-first privacy**

**Searchify** — *Your files. Your computer. Your search.*

</div>

The assistant separates **understanding → planning → approved execution**. A folder
question is understood as a question about a folder; a command question explains
the actual command. Paths and effects are shown before operations run. See the
[command handbook](docs/COMMAND_HANDBOOK.md) and
[planner architecture](docs/CONVERSATIONAL_PLANNER.md). Local model interpretation
can still be wrong; verify the plan or cancel, and use explicit commands when needed.

For a shallow folder-only view, ask “list only the immediate folders in Desktop;
don’t peek inside,” or run `searchify inspect ~/Desktop --directories-only`.
The assistant shows the exact folder and access boundary before approval. See
[shallow planning](docs/SHALLOW_PLANNING.md) for guarantees and limits.

The assistant can present approved results as a paragraph, bullets or a table.
For example, “give me a summary of Desktop in a paragraph” produces a factual
metadata overview, while “summarize that in a paragraph” reformats the last
successful report without another scan. A fresh request does not inherit an old
folder-only selection. See the [conversation review](docs/CONVERSATION_REVIEW.md).

Ask “how many files finished syncing in Desktop?” for **recorded local progress**.
This checks saved records without starting a sync; it does not claim to verify
current online database totals. The standalone equivalent is
`searchify status --directory ~/Desktop --recorded --offline --no-scan`.
See [question scenarios and evidence limits](docs/USER_QUESTION_SCENARIOS.md).

Follow-ups such as “how do I include subfolders?” explain the previous result's
coverage and actual options. They do not repeat inspection or ask for another
execution approval. See [guidance follow-ups](docs/GUIDANCE_FOLLOWUPS.md) for the
current capabilities and the full conversational regression test.

Each chat now has an ID. On `/exit`, choose **c** to keep chatting, **s** to save
a local summary and exit, or press **Enter** to exit without saving. Later chats
can use linked saved summaries without loading the full conversation.

```sh
searchify chat --list
searchify chat --resume CHAT_ID
searchify chat --fresh
```

See [chat memory and context limits](docs/CHAT_MEMORY.md).

Report presentation: [structured reports and evidence labels](docs/STRUCTURED_REPORTS.md).

Conversational evidence: [grounded follow-ups, review scope and timing limits](docs/GROUNDED_CONVERSATION.md).

See [combined status, semantic retrieval and chat saving](docs/COMPOSED_STATUS_SEARCH.md) for evidence meanings, limitations and testing.

The conversational interface uses a real [typed ConversationContext](docs/CONVERSATION_CONTEXT.md) for scoped follow-ups, versioned evidence and optional local session restoration. Saved context never restores permission to read files or contact the cloud.
