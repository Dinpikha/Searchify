# Searchify developer guide

This is a guided tour of the implementation. Read [the recommended path](#3-the-recommended-reading-order) from top to bottom, then use the execution traces and navigation tables when changing a feature. Paths are relative to this document and open the source on GitHub.

## 1. Start here: understanding the project

Searchify is a Python CLI for discovering local files. It registers explicit directory roots, inventories their metadata, detects content changes, generates descriptions using local Ollama models by default (or explicitly opted-in cloud summarization), and stores derived summaries and vectors in Supabase for semantic retrieval. It also offers local filename search, diagnostics, saved synchronization reports, and conservative review/organization proposals.

The application has three different kinds of operations:

- **Local metadata operations:** registration, indexing, filename search, workspace inspection, and recommendation generation.
- **Processing operations:** sync and standalone summarization read eligible local text, produce summaries, embed those summaries, and persist derived artifacts remotely.
- **Semantic queries:** embed the query locally, rank remote summary vectors, then filter results against local registrations and availability in the CLI.

There is no application HTTP server or API router. Python services are the application boundary; Supabase exposes database operations through its SDK/PostgREST interface and a SQL RPC (a remotely callable database function).

```mermaid
flowchart TD
    User[Terminal user] --> CLI[cli/app.py and command adapters]
    CLI --> Registry[core/file_registry.py: SQLite metadata and journal]
    CLI --> Sync[services/sync_service.py]
    Sync --> Scanner[core/scanner.py]
    Scanner --> Files[Local filesystem]
    Scanner --> Registry
    Sync --> Summary[services/summary_service.py]
    Summary --> Files
    Summary --> AI[ai/summarizer.py and ai/embeddings.py]
    AI --> Ollama[Local Ollama HTTP runtime]
    Summary --> Repos[repositories and database/repositories]
    Sync --> Repos
    Repos --> Auth[supabase_client.py and target-bound keyring session]
    Repos --> DB[Supabase PostgreSQL and pgvector]
    CLI --> Search[services/search_service.py]
    Search --> Query[intelligence/embeddings.py]
    Query --> Ollama
    Search --> Retrieval[retrieval/semantic_search.py]
    Retrieval --> Repos
    Sync --> Reports[reporting: local JSON artifacts]
    CLI --> Advice[ReviewService and OrganizationService]
    Advice --> Files
    Advice --> Registry
```

A typical processing lifecycle is: **register → scan → classify → reconcile remote metadata → claim a file → extract and verify → summarize → embed summary → save derived records → mark completed → publish report**. Later syncs reuse compatible completed artifacts. Search is a separate read path; it does not regenerate summaries.

### Boundaries to understand before reading

The executable implementation is more specific than some older descriptions and placeholder docstrings:

- Filename search is parameterized SQLite substring matching, not FTS5. The historical source-text search cache is removed by the indexer.
- Large inputs already use 12,000-character chunks and hierarchical merging in the active AI summarizer. Chunks remain in memory; there is no persisted chunk retrieval pipeline.
- Hybrid fusion, reranking, deep search, and query understanding are placeholders. Their presence in the tree does not mean they run.
- Review may read candidate bytes to verify duplicates; it is not an AI indexing operation. Organize produces proposals and has no execution mode.
- The current search service does not record query history automatically, although the schema and a repository support it.

## 2. Repository structure

```text
Searchify/
├── pyproject.toml                 Python package, dependencies, console entry point
├── package.json                  Supabase CLI development dependency
├── Modelfile                     Ollama model configuration asset
├── .github/workflows/tests.yml    Regression, smoke, build, advisory lint jobs
├── searchify/
│   ├── __main__.py                Public Python/console entry
│   ├── cli/                       Argument parsing and command presentation
│   ├── config/                    Settings and environment loading
│   ├── core/                      Registry, scanner, extraction, rules
│   ├── indexer.py                  SQLite base schema and compatibility helpers
│   ├── repositories/              Application-facing remote repositories
│   ├── database/
│   │   ├── supabase_client.py      Shared client re-export
│   │   └── repositories/          Base remote CRUD and query-history access
│   ├── services/                  Processing, search, diagnostics, recommendations
│   ├── ai/                        Local model transport and generation
│   ├── intelligence/              Query embeddings plus reserved components
│   ├── retrieval/                 Semantic adapter plus reserved components
│   ├── reporting/                 Sanitized JSON reports, history, artifacts
│   ├── ui/                        Terminal mascot and artwork
│   ├── supabase_client.py         Authentication and client cache
│   ├── migrate_directories.py     Standalone metadata migration helper
│   └── migrate_files.py           Standalone metadata migration helper
├── supabase/
│   ├── config.toml                Local Supabase configuration
│   ├── migrations/                Ordered remote schema and RPC definitions
│   └── tests/                     PostgreSQL acceptance SQL
├── tests/                         unittest regression suite and live harness
└── docs/                          Developer documentation
```

The directory boundaries describe responsibilities, not separate deployable applications:

| Directory | What belongs here and why | Main interactions |
|---|---|---|
| [cli](../searchify/cli) | Argument contracts, exit codes, progress and terminal rendering; keep orchestration in services. | Calls services, registry/indexer, reporting and UI. |
| [config](../searchify/config) | Runtime settings and filesystem destinations; no database records. | Read by providers, repositories, services and CLI. |
| [core](../searchify/core) | Local file eligibility, traversal, extraction and SQLite registry/journal access. | Scanner reads registry and extractor; indexing and processing use all three. |
| [repositories](../searchify/repositories) | Application-facing Supabase operations, local eligibility checks, conditional updates and persistence validation. | Extends base database repositories; called by services and retrieval. |
| [database/repositories](../searchify/database/repositories) | Base owner-scoped table operations and optional history operations. | Uses the shared authenticated database client; extended by application repositories. |
| [services](../searchify/services) | Business workflows and policy: sync, shared per-file processing, search, health and proposals. | Coordinates core, repositories, AI and reporting. |
| [ai](../searchify/ai) | Ollama transport, summarization, embedding and summary privacy checks. | Settings configure providers; SummaryService supplies text and consumes results. |
| [intelligence](../searchify/intelligence) | Active query-specific embedding validation; other files reserve future capabilities. | QueryEmbeddings extends the AI embedding provider for SearchService. |
| [retrieval](../searchify/retrieval) | Active semantic repository adapter; other files are placeholders. | SearchService → SemanticSearch → SummaryRepository → SQL RPC. |
| [reporting](../searchify/reporting) | Safe outcome structures, error classification, append-only JSON publication and reading. | Sync produces reports; CLI renders them; recommendation commands optionally save artifacts. |
| [ui](../searchify/ui) | Compact terminal wordmark and retained artwork assets. | Routine banners preserve scrollback and stay quiet in redirected output. |
| [supabase](../supabase) | Remote database contract and local stack configuration. | Python repositories must agree with migrations; SQL tests exercise actual database behavior. |
| [tests](../tests) | Behavior verification with temporary files, fake remote state/HTTP, and an explicit live runner. | Exercises production modules without requiring normal tests to access providers. |

## 3. The recommended reading order

Follow the numbered steps. Each **Next** link is the next file to open; it either follows a caller into its dependency or introduces a prerequisite before returning to orchestration. This is a learning order, not a claim that every module executes sequentially in one command. Remote schema reading comes before the repositories that consume it; AI providers come before the full sync walkthrough.

### Stage 1: application entry points and CLI

**1. [pyproject.toml](../pyproject.toml) — The packaging contract.**

- **Inspect:** `[project.scripts]`, runtime dependencies and package data.
- **Learn:** Python ≥3.10, the installed console entry, and why Node tooling is not the application runtime.
- **Next:** [searchify/__main__.py](../searchify/__main__.py). Follow the declared console entry.

**2. [searchify/__main__.py](../searchify/__main__.py) — The public executable shim.**

- **Inspect:** imported `main` and the module execution guard.
- **Learn:** Both the installed command and Python module converge on the same parser.
- **Next:** [searchify/cli/app.py](../searchify/cli/app.py). Open the actual command dispatcher.

**3. [searchify/cli/app.py](../searchify/cli/app.py) — The command map and error boundary.**

- **Inspect:** `build_parser`, `main`, `positive_int`, `result_limit`.
- **Learn:** Handlers are lazy `module:function` strings; help does not initialize operational providers. Observe parser errors and sanitized exit handling.
- **Next:** [searchify/cli/sync.py](../searchify/cli/sync.py). Inspect a concrete handler before its service.

**4. [searchify/cli/sync.py](../searchify/cli/sync.py) — Sync arguments and terminal progress.**

- **Inspect:** `add_arguments`, `run`, `ProgressDisplay`.
- **Learn:** The CLI translates flags and callbacks; SyncService owns the work. Keep that service tab for Stage 7.
- **Next:** [searchify/core/extractor.py](../searchify/core/extractor.py). Learn what source text can enter processing.


### Stage 2: core utilities and foundational abstractions

**5. [searchify/core/extractor.py](../searchify/core/extractor.py) — The bounded UTF-8 reader.**

- **Inspect:** `extract_content`, `TEXT_EXTENSIONS`, `MAX_CONTENT_SIZE`.
- **Learn:** Extension, byte limit, binary and decoding checks; strict mode propagates OS read failures.
- **Next:** [searchify/indexer.py](../searchify/indexer.py). See how extracted text becomes an identity hash and metadata.

**6. [searchify/indexer.py](../searchify/indexer.py) — Base local schema and compatibility operations.**

- **Inspect:** `connect`, `initialize`, `calculate_hash`, `resolve_indexed_file`, `index_all`, `search_files`, `purge_legacy_content`.
- **Learn:** Hashes represent extracted UTF-8 text. Resolution checks registration and rules; filename search reads metadata. Prefer current index_all over the older index_directory helper.
- **Next:** [searchify/core/file_registry.py](../searchify/core/file_registry.py). Move from base tables to the current registry interface.

**7. [searchify/core/file_registry.py](../searchify/core/file_registry.py) — Local registrations and durable per-file progress.**

- **Inspect:** `FileRegistry.connection`, `initialize_journal`, `lock`, `register`, `refresh`, `save_state`.
- **Learn:** Read-only connections, local transactions, directory rules and the separate sync journal; the lock is a filesystem advisory lock.
- **Next:** [searchify/config/settings.py](../searchify/config/settings.py). Identify shared configuration before studying file eligibility.


### Stage 3: configuration and data contracts

**8. [searchify/config/settings.py](../searchify/config/settings.py) — Shared immutable configuration.**

- **Inspect:** `Settings`, `Settings.validate`, module-level `settings`.
- **Learn:** Environment/.env loading, model provenance and output paths. Importing settings alone does not invoke validate. Some constants are Python defaults rather than environment knobs.
- **Next:** [searchify/core/scanner.py](../searchify/core/scanner.py). Settings and extraction limits constrain scanning rules.

**9. [searchify/core/scanner.py](../searchify/core/scanner.py) — Rule and scan-entry contracts.**

- **Inspect:** `DirectoryRules`, `from_dict`, `to_dict`, `preset`, `Scanner.scan`, `signature`, `root_is_unredirected`.
- **Learn:** Per-root rules, protected paths, nested-root ownership, signature/hash reuse and incomplete-scan handling. Scan entries are dictionaries, not ORM entities.
- **Next:** [supabase/migrations/20261111132250_remote_schema.sql](../supabase/migrations/20261111132250_remote_schema.sql). Compare local metadata identities with remote UUID identities.

**10. [supabase/migrations/20261111132250_remote_schema.sql](../supabase/migrations/20261111132250_remote_schema.sql) — Initial remote table contract.**

- **Inspect:** directories/files definitions, composite foreign keys, RLS policies.
- **Learn:** Read the later [summary schema](../supabase/migrations/20261111143825_remote_schema.sql) in the same step: one summary per file, one embedding per summary, plus query tables. Historical chunk/job tables are not the current pipeline.
- **Next:** [searchify/database/repositories/files.py](../searchify/database/repositories/files.py). See the Python access layer for these tables.


### Stage 4: repositories and database interactions

**11. [searchify/database/repositories/files.py](../searchify/database/repositories/files.py) — Base file metadata access.**

- **Inspect:** `FileRepository`, `get_file`, `get_pending_summaries`, `update_summary_status`, `get_file_count`.
- **Learn:** Owner filters and Supabase query-builder operations. This base interface is extended for current sync behavior.
- **Next:** [searchify/database/repositories/summaries.py](../searchify/database/repositories/summaries.py). Read the paired summary storage contract.

**12. [searchify/database/repositories/summaries.py](../searchify/database/repositories/summaries.py) — Base summary and vector CRUD.**

- **Inspect:** `SummaryRepository.get_summary`, `upsert_summary`, `save_embedding`, `get_summary_embedding`.
- **Learn:** Conflict keys file_id and summary_id replace derived records in place; summary and vector writes are separate calls.
- **Next:** [searchify/repositories/files.py](../searchify/repositories/files.py). Add the concurrency and sync-specific behavior.

**13. [searchify/repositories/files.py](../searchify/repositories/files.py) — Current file repository.**

- **Inspect:** `FileRepository`, `get_pending_summaries`, `local_entry`, `update_summary_status`, `_pages`, `ensure_directory`, `upsert_metadata`, `mark_unavailable`, `move_metadata`.
- **Learn:** Pagination, locally eligible queue selection, expected-value update predicates and remote availability reconciliation.
- **Next:** [searchify/repositories/summaries.py](../searchify/repositories/summaries.py). Inspect validation on derived artifacts and the RPC boundary.

**14. [searchify/repositories/summaries.py](../searchify/repositories/summaries.py) — Current summary repository.**

- **Inspect:** `SummaryRepository.upsert_summary`, `save_embedding`, `semantic_search`.
- **Learn:** Reject nonempty summary_data, validate vectors, and send only vector/limit/model to the RPC. The caller never chooses the owner ID.
- **Next:** [searchify/supabase_client.py](../searchify/supabase_client.py). Understand where repository credentials and owner identities originate.

**15. [searchify/supabase_client.py](../searchify/supabase_client.py) — Authentication and target-specific client reuse.**

- **Inspect:** `authenticate`, `get_client`, `get_owner_id`, `save_session`, `logout`.
- **Learn:** Read [session_service.py](../searchify/services/session_service.py): canonical_target, session_account and decode_session bind keyring tokens to the target. [database/supabase_client.py](../searchify/database/supabase_client.py) only re-exports the shared accessors.
- **Next:** [searchify/services/processing_claim.py](../searchify/services/processing_claim.py). With remote updates understood, study processing ownership.


### Stage 5: backend services and business logic

**16. [searchify/services/processing_claim.py](../searchify/services/processing_claim.py) — Per-file leases and recovery.**

- **Inspect:** `ProcessingClaim.acquire`, `transition`, `_heartbeat`, `close`, `eligible_entry`, `recoverable`, `recover_claim`.
- **Learn:** Compare-and-swap updates, lease renewal, journal evidence and conservative recovery. A workspace lock and a remote claim solve different concurrency problems.
- **Next:** [searchify/services/summary_service.py](../searchify/services/summary_service.py). See the claim protecting actual processing.

**17. [searchify/services/summary_service.py](../searchify/services/summary_service.py) — Shared single-file business workflow.**

- **Inspect:** `SummaryService.process_file`, `_read_content`, `_check_current`, `_journal`, `_save_failure`, `process_pending`, `StaleContentError`.
- **Learn:** Content verification, artifact reuse, claimed persistence, stale versus failed outcomes and standalone queue processing. Read the call order now; inspect the provider implementations next.
- **Next:** [searchify/services/health_service.py](../searchify/services/health_service.py). Compare processing with diagnostics that must avoid authentication side effects.

**18. [searchify/services/health_service.py](../searchify/services/health_service.py) — Read-only diagnostics.**

- **Inspect:** `HealthService.snapshot`, `authentication`, `_providers`.
- **Learn:** Local metadata inspection, optional metadata-only scanning and provider probes. Also inspect [ReviewService.review](../searchify/services/review_service.py) and [OrganizationService.propose](../searchify/services/organization_service.py) for the independent recommendation branch.
- **Next:** [searchify/ai/ollama_client.py](../searchify/ai/ollama_client.py). Now enter the active AI implementation.


### Stage 6: intelligence, generation and retrieval

**19. [searchify/ai/ollama_client.py](../searchify/ai/ollama_client.py) — Local HTTP transport and provider errors.**

- **Inspect:** `OllamaClient`, `check_available`, `post`, `check_processing_runtime`, `format_processing_error`.
- **Learn:** Loopback-only HTTP, disabled proxy/redirect behavior, bounded retries and sanitized diagnostics.
- **Next:** [searchify/ai/summarizer.py](../searchify/ai/summarizer.py). Follow generation requests through this transport.

**20. [searchify/ai/summarizer.py](../searchify/ai/summarizer.py) — The active hierarchical summarizer.**

- **Inspect:** `Summarizer.summarize`, `_generate`.
- **Learn:** 12,000-character slices, groups-of-four recursive reduction, prompt policy and rejection of incomplete output. No chunk persistence or overlap is implemented.
- **Next:** [searchify/ai/summary_validation.py](../searchify/ai/summary_validation.py). See the independent check before any derived text is stored.

**21. [searchify/ai/summary_validation.py](../searchify/ai/summary_validation.py) — Final summary privacy checks.**

- **Inspect:** `validate_summary`.
- **Learn:** Heuristics reject obvious source and credential echoes; prompts alone do not enforce the persistence boundary. This is not a proof that all sensitive information is removed.
- **Next:** [searchify/ai/embeddings.py](../searchify/ai/embeddings.py). Follow the validated summary into vector generation.

**22. [searchify/ai/embeddings.py](../searchify/ai/embeddings.py) — Summary vector generation.**

- **Inspect:** `Embeddings.embed`, `validate_embedding`.
- **Learn:** Single-text /api/embed calls request 768 dimensions and disable truncation; vectors must satisfy numeric/shape checks.
- **Next:** [searchify/intelligence/embeddings.py](../searchify/intelligence/embeddings.py). See how query vectors share the same embedding space.

**23. [searchify/intelligence/embeddings.py](../searchify/intelligence/embeddings.py) — Query-specific embedding wrapper.**

- **Inspect:** `QueryEmbeddings.embed`.
- **Learn:** Adds nonempty-query and nonzero-vector requirements while reusing the summary embedding provider/model.
- **Next:** [searchify/services/search_service.py](../searchify/services/search_service.py). Follow query validation into retrieval orchestration.

**24. [searchify/services/search_service.py](../searchify/services/search_service.py) — Semantic search orchestration.**

- **Inspect:** `SearchService.search`.
- **Learn:** Query → QueryEmbeddings → SemanticSearch.search in [retrieval/semantic_search.py](../searchify/retrieval/semantic_search.py) → SummaryRepository.semantic_search. Read that adapter and validate_limit here.
- **Next:** [supabase/migrations/20261114120000_filter_unavailable_summary_search.sql](../supabase/migrations/20261114120000_filter_unavailable_summary_search.sql). Inspect the database function that actually ranks results.


### Stage 7: indexing and processing workflows

**25. [supabase/migrations/20261114120000_filter_unavailable_summary_search.sql](../supabase/migrations/20261114120000_filter_unavailable_summary_search.sql) — Current semantic RPC definition.**

- **Inspect:** `match_file_summaries`.
- **Learn:** Owner joins, enabled roots, eligible/completed files, fresh hashes, compatible nonzero vectors, cosine ranking and deterministic ties. It replaces the [initial RPC](../supabase/migrations/20261112160000_summary_semantic_search.sql).
- **Next:** [searchify/services/sync_service.py](../searchify/services/sync_service.py). Return to the orchestration layer with all dependencies understood.

**26. [searchify/services/sync_service.py](../searchify/services/sync_service.py) — Full incremental sync orchestration.**

- **Inspect:** `SyncService.sync`, `_classify_local`, `_prepare`, `_valid_remote_summary`, `_process_batch`, `_record`.
- **Learn:** Scan → metadata refresh → remote reconciliation → sequential batches → per-file processing → report. Inspect rename detection, reuse fast/slow paths, dry-run and retry policy. Batch size does not introduce parallel processing.
- **Next:** [searchify/cli/summarize.py](../searchify/cli/summarize.py). Compare sync with the second caller of the shared processing service.

**27. [searchify/cli/summarize.py](../searchify/cli/summarize.py) — Standalone pending-summary command.**

- **Inspect:** `add_arguments`, `run`.
- **Learn:** It invokes SummaryService.process_pending on existing metadata rather than running the full scan/reconciliation workflow. Safe claim recovery is automatic in the service.
- **Next:** [searchify/cli/legacy.py](../searchify/cli/legacy.py). Complete the read-side journey with both search modes.


### Stage 8: output, reporting and user interaction

**28. [searchify/cli/legacy.py](../searchify/cli/legacy.py) — Compatibility commands and search presentation.**

- **Inspect:** `add`, `index`, `search`.
- **Learn:** Default search delegates to indexer.search_files; semantic search filters ranked remote paths through local registrations, existence and rules without reading source contents.
- **Next:** [searchify/reporting/sync_report.py](../searchify/reporting/sync_report.py). Learn how processing outcomes become durable diagnostics.

**29. [searchify/reporting/sync_report.py](../searchify/reporting/sync_report.py) — Outcome and report data contracts.**

- **Inspect:** `describe_error`, `make_outcome`, `SyncReport.record`, `snapshot`, `save`, `safe_error_message`.
- **Learn:** Allowlisted diagnostics, per-file counts, error stages and atomic publication without replacing history.
- **Next:** [searchify/cli/reports.py](../searchify/cli/reports.py). See how those contracts reach the terminal.

**30. [searchify/cli/reports.py](../searchify/cli/reports.py) — Saved report renderer.**

- **Inspect:** `render_report`, `run`.
- **Learn:** Read-only report viewing and verbose diagnostics; [reporting/history.py](../searchify/reporting/history.py) supplies load_reports and [reporting/artifacts.py](../searchify/reporting/artifacts.py) supplies save_artifact for explicit recommendation saves.
- **Next:** [searchify/cli/workspace.py](../searchify/cli/workspace.py). Finish the user-facing overview and status path.


### Stage 9: tests and verification

**31. [searchify/cli/workspace.py](../searchify/cli/workspace.py) — Welcome, status and directory inventory.**

- **Inspect:** `local_paths`, `read_workspace`, `welcome`, `status`, `directories`.
- **Learn:** Startup inspects existing state. Read [output.py](../searchify/cli/output.py) for literal/line/table, [directories.py](../searchify/cli/directories.py) for registration handlers, and [ui/mascot.py](../searchify/ui/mascot.py) for show_banner/render_mascot.
- **Next:** [tests/test_cli.py](../tests/test_cli.py). Verify the public command and read-only startup contracts.

**32. [tests/test_cli.py](../tests/test_cli.py) — CLI behavior and workspace contracts.**

- **Inspect:** `CommandTests`, `WorkspaceTests`.
- **Learn:** Parser/help coverage, lazy imports, routing, exit codes and no processing on startup.
- **Next:** [tests/test_pipeline_e2e.py](../tests/test_pipeline_e2e.py). Then verify the connected processing and search system.

**33. [tests/test_pipeline_e2e.py](../tests/test_pipeline_e2e.py) — Offline production-path integration.**

- **Inspect:** `OfflinePipelineTests`.
- **Learn:** Real scanner/repository/HTTP-client paths with fake boundaries. Read [pipeline_support.py](../tests/pipeline_support.py) for PipelineWorkspace, MemorySupabase, FakeOllama and exercise_lifecycle; compare [fakes.py](../tests/fakes.py) for simpler unit-test boundaries.
- **Next:** [tests/live_pipeline.py](../tests/live_pipeline.py). Understand what offline simulation cannot establish.

**34. [tests/live_pipeline.py](../tests/live_pipeline.py) — Explicit live acceptance harness.**

- **Inspect:** `live_configuration`, `run_live`, `main`.
- **Learn:** Both opt-ins, literal loopback targets, isolated credentials and disposable user cleanup. End with [summary_semantic_search.sql](../supabase/tests/summary_semantic_search.sql) to inspect transactional real-database ranking/RLS checks.
- **Next:** [.github/workflows/tests.yml](../.github/workflows/tests.yml). Finish at the authoritative automated development checks.

**35. [.github/workflows/tests.yml](../.github/workflows/tests.yml) — CI verification contract.**

- **Inspect:** test matrix, smoke commands, wheel build and advisory lint job.
- **Learn:** Normal regression is offline; live acceptance is separate. The reading tour ends here.
- **Next:** [docs/DEVELOPER_GUIDE.md](DEVELOPER_GUIDE.md). Return to the execution traces below, then choose a modification scenario.

## 4. Trace real execution flows

### Register and index a root

Entry: [cli/app.py](../searchify/cli/app.py). The `dirs add` handler is [cli/directories.py](../searchify/cli/directories.py) `add`, which constructs rules through `DirectoryRules.preset` and calls `FileRegistry.register`. Registration creates local metadata/rules but does not run AI or upload files. `configure` changes one root's rules; `remove` unregisters metadata after confirmation and leaves original files and remote records intact.

The separate `index` command goes through [cli/legacy.py](../searchify/cli/legacy.py) `index` → [indexer.py](../searchify/indexer.py) `index_all` → workspace lock → registry initialization → `Scanner.scan` → `FileRegistry.refresh` and `save_state`. Text is extracted only when needed for hashing, then discarded. Outputs are local file metadata, journal state and terminal counts; this path does not generate remote summaries.

### Incremental synchronization and one file's processing

Entry: [cli/sync.py](../searchify/cli/sync.py) `run` → [SyncService.sync](../searchify/services/sync_service.py).

1. Acquire the local workspace lock and initialize the metadata/journal schema. `Scanner.scan` returns entry dictionaries, metrics and scan information; entries carry identity, eligibility, change classification and reasons.
2. `FileRegistry.refresh` writes scanned metadata; `_classify_local` journals local exclusions/failures. `_prepare` fetches remote directories/files, ensures missing directory records, reconciles removals/nested roots, handles unique-hash renames and builds the processing queue through the current file repository.
3. `_valid_remote_summary` checks completion/hash and can trust matching local completion/model/version evidence as a fast path. Otherwise it verifies the stored summary and vector. Reuse is conditional, not simply “same filename.”
4. `_process_batch` checks the providers and calls [SummaryService.process_file](../searchify/services/summary_service.py) sequentially. `_read_content` resolves locally registered identity, applies rules, extracts text and verifies signatures/hash.
5. `ProcessingClaim.acquire` conditionally changes remote summary status to processing and starts heartbeat renewal. The service reuses a compatible stored summary/vector when possible; otherwise it calls `Summarizer.summarize`, `validate_summary` and `Embeddings.embed` on the summary.
6. Under the claim mutex, `_check_current` revalidates local and remote state. `SummaryRepository.upsert_summary` and `save_embedding` persist derived artifacts. A second check precedes `ProcessingClaim.transition("completed")`; local `_journal` records the outcome.
7. The sync `finally` block finalizes counts and attempts `SyncReport.save`, including on interrupted or failed runs. Failure to save the report is represented separately. The CLI renders progress and completion information.

```mermaid
sequenceDiagram
    participant CLI as cli/sync.py
    participant Sync as SyncService
    participant Local as Scanner and FileRegistry
    participant Repo as FileRepository
    participant Work as SummaryService
    participant Claim as ProcessingClaim
    participant AI as Summarizer and Embeddings
    participant Store as SummaryRepository
    CLI->>Sync: sync(options)
    Sync->>Local: lock, initialize, scan, refresh
    Sync->>Repo: list_directories, list_files, upsert_metadata
    Repo-->>Sync: eligible remote records
    loop Each queued file
        Sync->>Work: process_file(file)
        Work->>Local: resolve identity and extract verified text
        Work->>Claim: acquire()
        Claim->>Repo: update_summary_status with expected values
        Work->>Store: get_summary, get_summary_embedding if reusable
        opt Missing or incompatible artifacts
            Work->>AI: summarize(content), embed(summary)
            AI-->>Work: derived summary and vector
        end
        Work->>Repo: get_file for current-state check
        Work->>Store: upsert_summary if needed, save_embedding
        Work->>Claim: transition(completed)
        Claim->>Repo: conditional status update
        Work->>Local: save_state via journal
        Work-->>Sync: sanitized outcome
    end
    Sync->>Sync: SyncReport.save
    Sync-->>CLI: counts, report, report_path
```

The diagram shows the successful path. The heartbeat renews the claim in the background. Claim loss, file changes or uncertain persistence prevent successful completion; the error paths in `process_file` record failed/stale outcomes or return a claim to pending where possible.

**Dry-run fork:** `sync(dry_run=True)` scans and builds an in-memory preview against local state. It skips locking, initialization, remote repositories, model providers and report publication. It can read source text to compute hashes; it is not a metadata-only scan. It cannot establish current remote consistency.

### Standalone summarization and recovery

Entry: [cli/summarize.py](../searchify/cli/summarize.py) `run` → `SummaryService.process_pending`. This path locks the workspace, purges any historical source cache, initializes the journal if the database exists, then calls `FileRepository.get_pending_summaries`. Selection is paginated and filtered for local eligibility before applying the requested processing limit. It checks runtime availability, attempts safe `recover_claim` for eligible processing rows, applies retry policy and calls the same `process_file` workflow above. Output is outcome counts and command diagnostics; it does not run the full sync reconciliation or publish a `SyncReport` through `SyncService`.

### Semantic query

Entry: [cli/legacy.py](../searchify/cli/legacy.py) `search` when `--semantic` is set.

```mermaid
sequenceDiagram
    participant CLI as cli/legacy.py
    participant Service as SearchService
    participant Embed as QueryEmbeddings
    participant Ollama as Local Ollama
    participant Retrieve as SemanticSearch
    participant Repo as SummaryRepository
    participant SQL as match_file_summaries
    CLI->>Service: search(query, limit)
    Service->>Embed: embed(trimmed query)
    Embed->>Ollama: POST /api/embed
    Ollama-->>Embed: 768-dimensional vector
    Service->>Retrieve: search(vector, limit, model_name)
    Retrieve->>Repo: semantic_search(vector, limit, model_name)
    Repo->>SQL: RPC with vector, count and model
    SQL-->>Repo: owner-scoped ranked summaries and paths
    Repo-->>CLI: results through retrieval and service
    CLI->>CLI: filter local registration, rules and availability
    CLI-->>CLI: render path, similarity and summary
```

The [current SQL RPC](../supabase/migrations/20261114120000_filter_unavailable_summary_search.sql) joins vectors → summaries → files → directories. The query text becomes a vector locally; only that vector, result count and model name are RPC arguments. Ranking reads stored derived data. The CLI performs filesystem existence/path checks after ranking, so filtering may leave fewer than the requested limit; it does not refill candidates. Neither the service nor this presentation path reads original file contents.

Without `--semantic`, the same handler calls `indexer.search_files`: tokenize query → bind SQLite filename substring parameters → sort names → validate candidate availability/rules → print paths. It uses no Ollama or remote repository.

### Diagnostics, review and organization

[cli/workspace.py](../searchify/cli/workspace.py) `welcome`/`status` and [cli/doctor.py](../searchify/cli/doctor.py) `run` use existing workspace data and `HealthService.snapshot`. Optional scans use metadata rather than content extraction. Offline mode skips connectivity probes; explicit auth inspection checks the target-bound cached session without running the normal login/refresh flow.

[cli/review.py](../searchify/cli/review.py) `run` → `ReviewService.review` → `inventory`, `git_metadata`, `backup_metadata` and bounded `byte_hash` verification of duplicate candidates. The result contains coverage evidence and recommendations. Partial coverage cannot support a confident project inactivity claim.

[cli/organize.py](../searchify/cli/organize.py) `run` → `OrganizationService.propose` → nonrecursive root inventory and Git/backup checks → proposed operations with blockers, verification requirements and rollback descriptions. Neither branch writes to Supabase or changes source files. Terminal text is the default output; `--save` calls [save_artifact](../searchify/reporting/artifacts.py) for a local JSON artifact.

## 5. Component responsibility reference

Dependencies below name implementation layers rather than every imported standard-library module. Read application-facing repositories before changing their base classes.

| Component/File | Responsibility | Depends On | Used By |
|---|---|---|---|
| [__main__.py](../searchify/__main__.py) | Executable shim | CLI app | Console script, module invocation |
| [cli/app.py](../searchify/cli/app.py) | Parser, lazy dispatch, exit/error boundary | Command argument builders | Public entry |
| [cli/sync.py](../searchify/cli/sync.py), [summarize.py](../searchify/cli/summarize.py) | Processing flags and presentation | SyncService, SummaryService | Dispatcher |
| [cli/directories.py](../searchify/cli/directories.py) | Root/rule management | Registry, DirectoryRules | dirs commands |
| [cli/legacy.py](../searchify/cli/legacy.py) | Compatibility and search adapter | Indexer, SearchService, registry/rules | add/index/search |
| [cli/workspace.py](../searchify/cli/workspace.py), [doctor.py](../searchify/cli/doctor.py) | Workspace and diagnostic presentation | HealthService, registry, UI/output | Welcome/status/doctor/dirs |
| [cli/review.py](../searchify/cli/review.py), [organize.py](../searchify/cli/organize.py) | Recommendation presentation and optional saves | Recommendation services, artifacts | review/organize |
| [cli/reports.py](../searchify/cli/reports.py), [output.py](../searchify/cli/output.py) | Report display and safe terminal primitives | History, safe error helpers, optional Rich | CLI commands |
| [config/settings.py](../searchify/config/settings.py) | Environment and shared defaults | Extractor extension contract, optional dotenv | Application layers |
| [core/extractor.py](../searchify/core/extractor.py) | Bounded text decoding | Local filesystem | Scanner, indexer, SummaryService |
| [core/scanner.py](../searchify/core/scanner.py) | Rules, safe traversal, change classification | Registry, extractor, hash helper | Sync, indexer, health |
| [core/file_registry.py](../searchify/core/file_registry.py) | SQLite metadata, rules, journal and workspace lock | SQLite, indexer base schema | Core/services/CLI |
| [indexer.py](../searchify/indexer.py) | Local base schema, hash/identity helpers, filename search, compatibility indexing | SQLite, core | CLI, registry, scanner, processing |
| [repositories/files.py](../searchify/repositories/files.py) | Remote reconciliation, local queue eligibility, conditional updates | Base file repository, registry/claim helpers | Sync, summary and recovery |
| [repositories/summaries.py](../searchify/repositories/summaries.py) | Derived-payload validation and semantic RPC | Base summary repository, vector/limit validators | SummaryService, SemanticSearch |
| [database/repositories/files.py](../searchify/database/repositories/files.py), [summaries.py](../searchify/database/repositories/summaries.py) | Owner-scoped CRUD | Shared authenticated client | Extended repositories |
| [database/repositories/queries.py](../searchify/database/repositories/queries.py) | Query history, matches, selection and expiry operations | Shared client, settings | Explicit callers; not current SearchService |
| [supabase_client.py](../searchify/supabase_client.py) | Authentication, keyring writes, client cache, logout | SDK, keyring, session helpers | Repositories and migration helpers |
| [database/supabase_client.py](../searchify/database/supabase_client.py) | Re-export shared accessors | Top-level client | Base repositories |
| [services/session_service.py](../searchify/services/session_service.py) | Canonical target and cached-session validation | URL/hash/JSON utilities | Authentication, health |
| [services/sync_service.py](../searchify/services/sync_service.py) | Incremental orchestration and run reporting | Core, repositories, SummaryService, reporting | Sync command |
| [services/summary_service.py](../searchify/services/summary_service.py) | Shared verified per-file processing and pending queue | Core, AI, claims, repositories | Sync and summarize |
| [services/processing_claim.py](../searchify/services/processing_claim.py) | Lease acquisition, heartbeat, transitions, recovery | Conditional file updates, registry | SummaryService, sync, file repository |
| [services/search_service.py](../searchify/services/search_service.py) | Validate, embed and retrieve query | QueryEmbeddings, SemanticSearch | Semantic CLI search |
| [services/health_service.py](../searchify/services/health_service.py) | Read-only health/credential diagnostics | Settings, local metadata, provider probes | Workspace and doctor |
| [services/review_service.py](../searchify/services/review_service.py) | Evidence inventory and bounded duplicate verification | Registry, filesystem, Git subprocess | Review, organization helpers |
| [services/organization_service.py](../searchify/services/organization_service.py) | Conservative root-level organization proposals | Review helpers and rules | Organize command |
| [ai/ollama_client.py](../searchify/ai/ollama_client.py) | Local HTTP transport/retries and safe processing errors | Settings, urllib | AI providers, runtime checks |
| [ai/summarizer.py](../searchify/ai/summarizer.py), [summary_validation.py](../searchify/ai/summary_validation.py) | Generate/reduce descriptions and reject obvious echoes | Ollama, settings; local validation | SummaryService |
| [ai/embeddings.py](../searchify/ai/embeddings.py) | Summary vectors and vector validation | Ollama, settings | Processing, query wrapper, repositories |
| [intelligence/embeddings.py](../searchify/intelligence/embeddings.py) | Query embedding validation | Base Embeddings | SearchService |
| [retrieval/semantic_search.py](../searchify/retrieval/semantic_search.py) | Semantic repository adapter and limit contract | SummaryRepository, settings | SearchService |
| [reporting/sync_report.py](../searchify/reporting/sync_report.py) | Safe errors/outcomes/counts and report publication | Filesystem, diagnostic allowlists | Services and CLI |
| [reporting/history.py](../searchify/reporting/history.py), [artifacts.py](../searchify/reporting/artifacts.py) | Existing report reads and atomic artifact publication | Local JSON/filesystem | Reports, health, explicit recommendation saves |
| [ui/mascot.py](../searchify/ui/mascot.py) | Pixel-assembly startup mascot, static fallbacks, compact routine banners | CLI output helpers | Interactive chat, sync and summarize |
| [migrate_directories.py](../searchify/migrate_directories.py), [migrate_files.py](../searchify/migrate_files.py) | Standalone local-to-remote metadata migration | Local metadata, authenticated Supabase client | Manual module execution; not the normal sync entry |

Reserved modules have no active business implementation: [core/hasher.py](../searchify/core/hasher.py), [services/indexing_service.py](../searchify/services/indexing_service.py), [intelligence/query_understanding.py](../searchify/intelligence/query_understanding.py), [intelligence/reranker.py](../searchify/intelligence/reranker.py), [intelligence/summarizer.py](../searchify/intelligence/summarizer.py), [retrieval/pipeline.py](../searchify/retrieval/pipeline.py), [retrieval/lexical_search.py](../searchify/retrieval/lexical_search.py), [retrieval/fusion.py](../searchify/retrieval/fusion.py), and [retrieval/deep_search.py](../searchify/retrieval/deep_search.py). Do not start a current-behavior fix in these files.

## 6. Database and data flow

### Local SQLite: identities and processing evidence

The base schema is embedded in [indexer.initialize](../searchify/indexer.py); journal schema and incremental column additions are in [FileRegistry.initialize_journal](../searchify/core/file_registry.py).

| Table | Identity and contents | Relationship |
|---|---|---|
| directories | Integer id, unique absolute root path, registration time | Parent of local files, rules and journal |
| files | Absolute path primary key, root_id, name, extension, size, mtime_ns, sha256, scan timestamps | root_id → directories.id, cascading deletion |
| directory_rules | root_id primary key, JSON rules | One rule document per root, cascading deletion |
| sync_state | Path primary key, root_id, signature, content_hash, status, remote_id, model/version evidence, error JSON, claim timestamp/owner, reason, updated_at | root_id → directories.id; not a foreign key to files |

Local paths and integer root IDs are not remote UUIDs. `remote_id` links journal evidence to the remote file. The signature captures stat information including inode, size and high-resolution modification/change times; a valid unchanged signature/hash can avoid re-extraction. `refresh` does not simply delete all absent rows: scan outcomes and journal availability let the workflow distinguish disappearance from incomplete inspection.

SQLite stores no new extracted text, chunks, summaries or vectors in the current pipeline. `purge_legacy_content` drops the old `file_search` table and reclaims its pages/WAL. The local metadata schema is managed in Python rather than the Supabase migration directory.

### Remote PostgreSQL: derived searchable records

Read migrations in filename order:

1. [20261111132250_remote_schema.sql](../supabase/migrations/20261111132250_remote_schema.sql): directories, files, historical chunks/vectors, index_jobs, indexes and owner policies.
2. [20261111143825_remote_schema.sql](../supabase/migrations/20261111143825_remote_schema.sql): file_summaries, file_summary_embeddings, query_history, query_file_matches and file summary status fields.
3. [20261112160000_summary_semantic_search.sql](../supabase/migrations/20261112160000_summary_semantic_search.sql): initial summary-search RPC.
4. [20261114120000_filter_unavailable_summary_search.sql](../supabase/migrations/20261114120000_filter_unavailable_summary_search.sql): current replacement RPC with availability filtering.

| Entity | Important data and relationships | Current use |
|---|---|---|
| directories | UUID, owner_id, owner/path uniqueness, enabled/read_only flags | Remote root metadata and retrieval eligibility |
| files | UUID, directory_id, relative_path, content_hash, filesystem metadata, availability status; directory/path uniqueness | Reconciliation and processing queue |
| file_summaries | Unique file_id, source_content_hash, summary, model_name, summary_version, timestamps, summary_data | One replaceable description per file; application wrapper requires empty summary_data |
| file_summary_embeddings | summary_id primary key, owner_id, model_name, vector(768) | One vector per summary; HNSW cosine index |
| query_history | Owner-scoped query, embedding and expiry metadata | Supported by QueryRepository, not automatically populated by search |
| query_file_matches | Query/file relationship, ranking/selection information | Optional query repository operations |
| file_chunks / file_embeddings | Historical chunk text and per-chunk vectors | Schema exists; current processing must not populate it |
| index_jobs | Historical remote job status/counters | Not the current SyncReport persistence mechanism |

Composite foreign keys bind child records to the same owner as their parents, and relevant parent deletions cascade. Row-level security (RLS) uses `auth.uid()` to constrain access. Repository owner filters add explicit scoping; they do not replace the database policies.

`files.status` describes file availability/eligibility; `files.summary_status` independently tracks pending/processing/completed/failed. A local journal status such as unavailable or stale is not a remote availability enum. For example, `FileRepository.mark_unavailable` writes remote status `error`, retaining derived artifacts while excluding them from current retrieval.

The current `match_file_summaries` RPC is `STABLE`, `SECURITY INVOKER`, with an empty search path and qualified references. It requires authentication, a nonzero 768-dimensional query vector, count 1–1000 and a nonempty model. Owner-matched joins must find an enabled directory, an indexed/metadata_only file with completed summary status, a matching source hash and a compatible nonzero embedding. Cosine distance orders candidates; file ID breaks ties. The RPC does not require a particular summary generation model/version: that provenance/reuse policy lives in processing. Anonymous/public execution is revoked and authenticated execution granted.

### Transformations and consistency

```text
Local bytes → bounded UTF-8 text → SHA-256 identity → metadata + sync journal
                          ↓
             in-memory chunks → reduced description → privacy validation
                                                     ↓
                                      summary → 768-value embedding
                                                     ↓
                               remote summary + vector + completed status
Query text → local query vector → remote summary similarity → local path filtering
```

`FileRegistry.connection(write=True)` scopes individual SQLite commits, with foreign keys and secure deletion; base index initialization enables WAL. `FileRegistry.lock` uses nonblocking `fcntl.flock`, so supported processing commands serialize per workspace and crashed processes release their lock through file descriptor closure. This is a Unix-specific dependency to consider for platform changes.

There is **no distributed transaction** joining local SQLite and remote PostgreSQL, nor a single transaction for summary upsert, embedding upsert and completion. Remote claims use expected hash/status/timestamp predicates; a heartbeat renews the timestamp and stops trusted persistence when ownership becomes uncertain. The mutex serializes heartbeat/completion operations within the worker. Content is checked again around persistence.

A failure may leave a valid summary without a completed embedding/status. Retry can reuse that summary instead of generating it again. Retrieval excludes incomplete or hash-stale records. Recovery requires current local eligibility plus matching interrupted-journal evidence or lease expiry; unknown or unexpired foreign ownership is not simply adopted. These mechanisms support recovery and visibility rules; they do not make all local/remote writes atomic.

## 7. Where should I go if I want to…?

Read each row left to right. The last column points to existing verification patterns to extend.

| Change | Recommended inspection order | Relevant tests |
|---|---|---|
| Add a CLI command | [app.py](../searchify/cli/app.py) `build_parser` → analogous [cli/review.py](../searchify/cli/review.py) handler → appropriate service → [output.py](../searchify/cli/output.py) | [test_cli.py](../tests/test_cli.py) |
| Add a service operation or API endpoint | [summary_service.py](../searchify/services/summary_service.py) for service boundaries → relevant [repositories](../searchify/repositories) → [app.py](../searchify/cli/app.py) for current exposure. An HTTP endpoint requires a new server/router layer; none exists to extend. | [test_integration.py](../tests/test_integration.py), feature-specific tests |
| Change document parsing | [extractor.py](../searchify/core/extractor.py) → [scanner.py](../searchify/core/scanner.py) rules → [indexer.py](../searchify/indexer.py) hash/identity checks → [summary_service.py](../searchify/services/summary_service.py) | [test_directory_rules.py](../tests/test_directory_rules.py), [test_summarization.py](../tests/test_summarization.py) |
| Modify chunking | [ai/summarizer.py](../searchify/ai/summarizer.py) `summarize`/`_generate` → [summary_validation.py](../searchify/ai/summary_validation.py) → [settings.py](../searchify/config/settings.py) version/output limits | [test_summarization.py](../tests/test_summarization.py), [test_pipeline_e2e.py](../tests/test_pipeline_e2e.py) |
| Change embedding generation | [ai/embeddings.py](../searchify/ai/embeddings.py) → [intelligence/embeddings.py](../searchify/intelligence/embeddings.py) → [settings.py](../searchify/config/settings.py) → [summary repository](../searchify/repositories/summaries.py) → [summary schema](../supabase/migrations/20261111143825_remote_schema.sql) and [RPC](../supabase/migrations/20261114120000_filter_unavailable_summary_search.sql). Dimension changes need coordinated schema/validation changes. | [test_semantic_search.py](../tests/test_semantic_search.py), [test_pipeline_e2e.py](../tests/test_pipeline_e2e.py) |
| Modify search/retrieval | [cli/legacy.py](../searchify/cli/legacy.py) → [search_service.py](../searchify/services/search_service.py) → [semantic_search.py](../searchify/retrieval/semantic_search.py) → [summary repository](../searchify/repositories/summaries.py) → [RPC](../supabase/migrations/20261114120000_filter_unavailable_summary_search.sql); filename search instead goes to [indexer.search_files](../searchify/indexer.py) | [test_semantic_search.py](../tests/test_semantic_search.py), [test_root_scoping.py](../tests/test_root_scoping.py), [SQL acceptance](../supabase/tests/summary_semantic_search.sql) |
| Change summarization behavior | [summary_service.py](../searchify/services/summary_service.py) → [ai/summarizer.py](../searchify/ai/summarizer.py) → [summary_validation.py](../searchify/ai/summary_validation.py) → [settings.py](../searchify/config/settings.py) SUMMARY_VERSION and model compatibility | [test_summarization.py](../tests/test_summarization.py), [test_recovery.py](../tests/test_recovery.py) |
| Modify database queries | [application file repository](../searchify/repositories/files.py) or [summary repository](../searchify/repositories/summaries.py) → corresponding [base repositories](../searchify/database/repositories) → [migrations](../supabase/migrations). For local SQL: [file_registry.py](../searchify/core/file_registry.py) → [indexer.py](../searchify/indexer.py). | [test_repository_sync.py](../tests/test_repository_sync.py), SQL acceptance |
| Add a repository operation | Relevant calling service → application repository → base repository if reusable CRUD → schema/RLS contract → fake query boundary in [pipeline_support.py](../tests/pipeline_support.py) | [test_repository_sync.py](../tests/test_repository_sync.py), [test_pipeline_e2e.py](../tests/test_pipeline_e2e.py) |
| Change output formatting | [output.py](../searchify/cli/output.py) → relevant command ([reports.py](../searchify/cli/reports.py), [workspace.py](../searchify/cli/workspace.py), [sync.py](../searchify/cli/sync.py)) → [sync_report.py](../searchify/reporting/sync_report.py) only if changing safe persisted contracts | [test_cli.py](../tests/test_cli.py), [test_reports.py](../tests/test_reports.py), [test_sync_diagnostics.py](../tests/test_sync_diagnostics.py) |
| Change scanning or retry/recovery | [scanner.py](../searchify/core/scanner.py) → [sync_service.py](../searchify/services/sync_service.py) → [processing_claim.py](../searchify/services/processing_claim.py) → [repositories/files.py](../searchify/repositories/files.py) → [file_registry.py](../searchify/core/file_registry.py) | [test_sync.py](../tests/test_sync.py), [test_recovery.py](../tests/test_recovery.py), [test_root_scoping.py](../tests/test_root_scoping.py) |
| Change recommendations | [review_service.py](../searchify/services/review_service.py) → [organization_service.py](../searchify/services/organization_service.py) → respective CLI handlers → [artifacts.py](../searchify/reporting/artifacts.py) | [test_recommendations.py](../tests/test_recommendations.py) |
| Add or modify tests | Closest subsystem test below → [fakes.py](../tests/fakes.py) or [pipeline_support.py](../tests/pipeline_support.py) → [CI workflow](../.github/workflows/tests.yml) | Keep normal discovery offline; live guards have their own tests. |

## 8. Testing and development workflow

The project uses standard-library `unittest`; there is no pytest requirement, npm application build, configured type-check command or dedicated Python test extra in [pyproject.toml](../pyproject.toml). [package.json](../package.json) supplies a Supabase CLI development dependency and no npm scripts. Python packaging includes the terminal ANSI asset.

### Test map

| Files | Scope |
|---|---|
| [test_cli.py](../tests/test_cli.py) | CLI dispatch, help, imports, errors, workspace startup |
| [test_directory_rules.py](../tests/test_directory_rules.py), [test_root_scoping.py](../tests/test_root_scoping.py) | Profiles, extraction eligibility, nested roots and local/remote scoping |
| [test_sync.py](../tests/test_sync.py), [test_sync_diagnostics.py](../tests/test_sync_diagnostics.py) | Incremental lifecycle, dry-run, retries, locks, progress and safe errors |
| [test_summarization.py](../tests/test_summarization.py), [test_recovery.py](../tests/test_recovery.py) | Generation, vectors, stale content, claims and resumable processing |
| [test_repository_sync.py](../tests/test_repository_sync.py) | Repository pagination, payloads and conditional updates |
| [test_semantic_search.py](../tests/test_semantic_search.py) | Query validation, vectors, RPC arguments and retrieval errors |
| [test_reports.py](../tests/test_reports.py) | History, diagnostics, privacy and atomic publication |
| [test_health.py](../tests/test_health.py), [test_supabase_sessions.py](../tests/test_supabase_sessions.py) | Read-only probes, target isolation, keyring and session lifecycle |
| [test_recommendations.py](../tests/test_recommendations.py) | Inventory evidence, duplicate verification and proposal-only behavior |
| [test_integration.py](../tests/test_integration.py) | Cross-component race/failure/incremental cases |
| [test_pipeline_e2e.py](../tests/test_pipeline_e2e.py) | Production orchestration/repositories/model HTTP adapter against fake boundaries, privacy canaries and recovery |
| [test_live_pipeline_guards.py](../tests/test_live_pipeline_guards.py) | Explicit opt-in, target and credential guard behavior without running live acceptance |
| [supabase/tests/summary_semantic_search.sql](../supabase/tests/summary_semantic_search.sql) | Real PostgreSQL RPC, ranking, invalid input and owner isolation |

### Commands from the existing project contracts

Run from the repository root. The following install, suite, smoke, build and lint commands correspond to [CI](../.github/workflows/tests.yml); discovery by filename follows the existing unittest layout and the targeted commands documented in the repository.

```bash
python -m pip install -e .

# Focused regression tests; change the filename for the subsystem you touched.
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_cli.py -v
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_pipeline_e2e.py -v
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_live_pipeline_guards.py -v

# Full offline suite.
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v

# Existing CI smoke commands.
searchify help
searchify doctor --offline
searchify status --no-scan --offline
searchify sync --dry-run

# Package verification, after installing the CI build tools.
python -m pip install build setuptools wheel
python -m build --wheel

# CI treats lint/format checks as advisory.
python -m pip install ruff
ruff check searchify/ --output-format=github
ruff format --check searchify/
```

A dry-run can scan real registered roots and read eligible text for hashing; unlike `status --no-scan --offline`, it is not restricted to existing metadata. Use a disposable workspace for behavior changes involving registration or processing. Tests provide temporary workspace examples rather than relying on your personal index. CI runs Python 3.10, 3.11 and 3.12; it does not run live Ollama/Supabase acceptance.

### Explicit live verification

[tests/live_pipeline.py](../tests/live_pipeline.py) is deliberately outside `test_*.py` discovery. It requires both `--live` and `SEARCHIFY_RUN_LIVE_E2E=1`, a disposable migrated Supabase stack at an explicit literal-loopback HTTP address/port, distinct local anonymous/service-role keys, and the configured local Ollama models. The runner creates disposable users and attempts cleanup; do not point it at application data. Supply test credentials through the runner's variables, not the application's regular Supabase/keyring session.

```bash
# Set SEARCHIFY_LIVE_SUPABASE_ANON_KEY and SEARCHIFY_LIVE_SUPABASE_SERVICE_KEY
# to the distinct keys from your disposable local stack first.
export SEARCHIFY_RUN_LIVE_E2E=1
export SEARCHIFY_LIVE_SUPABASE_URL=http://127.0.0.1:54321
PYTHONDONTWRITEBYTECODE=1 python3 tests/live_pipeline.py --live
```

The SQL test itself documents this independent command against a disposable migrated database; its fixtures run inside a transaction and roll back:

```bash
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f supabase/tests/summary_semantic_search.sql
```

Offline fake RPC behavior is useful for application contracts but cannot prove PostgreSQL RLS, grants or actual vector ranking. Use the real SQL test and guarded live harness when those boundaries change. The commands above are established by configuration/source; their inclusion does not claim that live infrastructure is available or that live acceptance has been run.

## 9. Important architectural decisions

These are observable implementation choices. Where a motivation is inferred, it is labeled.

- **CLI adapters are thin and lazily dispatched.** The parser stores handler strings and imports the selected operation at execution time. CLI tests assert that command discovery does not import operational dependencies. This supports help/startup even before AI/database dependencies are initialized.
- **Local and remote persistence serve different jobs.** SQLite records local identities, rules and progress; Supabase stores owner-scoped metadata and searchable descriptions/vectors. Inferred benefit: source discovery and local progress do not require turning source contents into a remote text index. Semantic search still requires the remote database and local query embedding runtime.
- **Services coordinate; repositories express database operations.** Sync decides which work is required, SummaryService decides how to process a file, and repositories implement scoped reads/upserts/conditional transitions. The application-facing subclasses add current validation and concurrency behavior to older base CRUD. Inferred benefit: tests can inject boundaries without reproducing orchestration.
- **Indexing and retrieval are separate paths.** Content extraction happens during indexing/processing; semantic retrieval consumes query vectors and stored summaries. Current CLI filtering makes remote rankings relevant to locally registered, available paths. The service alone does not perform that final local filtering.
- **Embeddings describe summaries, not persisted chunks.** Summary and query vectors use the same configured model and fixed 768-dimensional contract. Hash/model/version checks decide reuse during processing. Changing the prompt without changing SUMMARY_VERSION can preserve old compatible summaries; consider provenance when modifying generation behavior.
- **Privacy has several explicit enforcement points.** Bounded extraction and source-chunk lifetime, loopback-only model transport, final summary validation, empty summary_data enforcement, diagnostic allowlists and persistence canary tests each cover a different boundary. Summary validation is heuristic; it is not comprehensive secret detection. Existing historical tables are not evidence that uploading chunks is allowed by the current pipeline.
- **Retries exist at two levels.** OllamaClient.post retries transient HTTP statuses (408, 429, 500, 502, 503, 504), connection errors and timeouts with bounded exponential backoff; other HTTP errors and malformed responses fail. File-level retry is opt-in for failed work; retrying known permanent failures additionally requires retry_permanent with retry_failed. Stale content requires current local metadata rather than blindly committing old results.
- **Claims and journals support recoverability rather than global atomicity.** Local locking serializes one workspace; remote expected-value predicates and heartbeat leases coordinate remote file processing. Completed earlier files survive later failure. Partial derived artifacts can be reused, but cross-store transactions are not implemented.
- **Reports are durable snapshots, separate from operational state.** Sync attempts final publication even on failure; local journal/remote rows carry resumable progress. Reports and explicit recommendation artifacts publish a fully written/fsynced temporary file through a same-filesystem hard link, then remove the temporary name, avoiding replacement of existing history. Callback display errors do not abort synchronization.
- **Recommendations remain proposals.** Review reports evidence and inspection coverage; organization proposes conservative root-level moves with blockers. There is no move/delete/upload execution engine behind those commands, and a present backup directory is not proof of recoverability.

Future retrieval fusion, reranking, HTTP endpoints, richer parsers or proposal execution would be new capabilities. The reserved modules are potential extension locations, not architectural guarantees or working dependencies of today's commands.


## 10. Phase 1 — Trust Foundation

The current privacy policy is implemented in `config/ai_policy.py` and
`ai/providers.py`. `AIConfig` validates role selections centrally; `RoleClient`
uses Ollama by default and permits only the explicitly opted-in OpenAI summary
role. Embeddings and query embeddings remain local. Query planning and dev-time
agents remain unimplemented, including in diagnostics.

`SummaryService.process_file` enters a directory authorization scope derived from
registered local metadata. Existing canonical-path, source-hash and eligibility
checks still run before generation. The role boundary reloads directory policy
before each request, checks it again at the cloud transport boundary, and pins
the selected provider for the file. Changing policy during a multi-chunk run
aborts further processing rather than mixing provider provenance. A local-only
ancestor restricts nested registrations. Unknown registrations cannot authorize
cloud processing. Injected test providers are trusted test boundaries; supported
production providers always go through `RoleClient`.

Directory policy adds `ai: inherit|local-only` to the existing validated JSON
rules. Old rules default to inherit; cloud remains globally disabled by default.
Registration and configuration CLI updates use the workspace lock and preserve
privacy overrides across profile changes. No SQL schema change is needed.
Cloud summary provenance is stored as `openai:<model>` in existing model fields;
legacy Ollama model names remain unchanged. Reuse checks resolve the effective
provider per directory. Existing database migrations were not modified.

`ai/openai_client.py` implements only the opted-in chat-completions summary
adapter with the standard library. It fixes the HTTPS destination, disables
redirects/proxies, requests `store=false`, and sanitizes failures. This flag is
not a claim about provider retention policy. Credentials are loaded only for an
authorized call and are absent from settings representations and reports. There
is no cloud fallback. The request contract follows the
[official Chat API reference](https://developers.openai.com/api/reference/resources/chat).

The deterministic corpus and its in-memory manifest are in `tests/corpus.py`.
`tests/privacy_support.py` audits actual persisted state, while existing audited
repository wrappers also reject prohibited writes before persistence. Long
opaque source-token echoes are rejected deterministically in addition to the
existing summary checks. This remains conservative pattern detection, not a
complete guarantee against paraphrased or transformed sensitive information.

`tests/phase1_live.py` is deliberately excluded from offline discovery. It reuses
the existing literal-loopback target/dual-opt-in validation and creates new test
users with nonpersisting SDK sessions. Its synthetic canary scenarios cover
success, source echo, embedding failure, persistence failure and retry, auditing
all relevant owner-scoped tables including historical chunk/vector tables.
Cleanup deletes only test-owned users/rows and is verified. The real SDK's empty
`maybe_single()` response can be `None`; repository reads now handle that absence
without losing owner predicates or swallowing provider errors.

`evaluation/benchmark.py` computes metrics from actual `SearchService` results;
it contains no alternate ranking algorithm. `evaluation/dataset.json` fixes eight
files, curated descriptions and seven query relevance sets. Stable dataset IDs
map to disposable database IDs. The saved baseline records local model/runtime
versions and the model digest. Curated descriptions intentionally isolate retrieval
quality from model summarization variance. The existing `tests/live_pipeline.py`
separately exercises actual local model summarization and generation validation.
The runner distinguishes quality failures from execution failures and exits
nonzero for both. Benchmark repeatability is checked against the same model and
database configuration; different model versions may change rankings.

See README's Phase 1 sections for exact offline/live commands and saved evidence.
The original baseline record remains unchanged; its two missing-dependency
failures are separate from subsequent regression results. No production rollout
or application-user migration was performed during Phase 1 verification.

## 11. CLI experience and onboarding

The interactive entry point is a compact approved-command session (see section
12). `cli/workspace.welcome` delegates to `cli/session.run`; startup reads existing
workspace evidence with offline health checks. The compact `cli/home.render`
helper remains available for static workspace views. Startup does not probe
providers or initialize data; unknown values never become invented counts.

Redirected startup retains the established detailed status fields. `status` and
`doctor` remain the detailed views, including their existing flags and probe
semantics. Interactive sync uses throttled static batch updates and a short final
summary; `--verbose` and redirected sync retain the detailed report rendering.
Persisted JSON report formats and exit codes are unchanged.

`cli/guide.py` formats grouped root help and contextual examples with the existing
argparse parser. Help remains independent of AI/SDK/configuration imports. Parser
errors retain exit code 2 and suggest valid commands without exposing secrets.
Add new commands to the guide alongside parser registration and examples.

`cli/onboarding.py` provides read-only setup/privacy/provider guides. Its explicit
`--interactive` option requires terminal input/output, accepts a folder path,
defaults to local-only AI, previews the command and asks before invoking the
existing folder-registration handler. Cancellation/EOF makes no registration;
no indexing, synchronization, provider reconfiguration or credential collection
is performed. Provider guidance describes existing settings rather than adding
a parallel configuration system.

`cli/output.py` owns redaction and terminal styling. Rich is reused without a new
UI dependency. `NO_COLOR` or `TERM=dumb` disables ANSI styling; terminal text wraps
to the available width. A plain-text fallback keeps navigation usable without
Rich. No routine command clears the terminal. Interactive chat startup renders the bundled
mascot with a short pixel-assembly animation; routine sync/summarize banners stay
compact. Reduced-motion/plain-terminal paths stay static.
`tests/test_cli_ux.py` covers truthful empty/failed states, real read-only startup,
help discovery, secret redaction, guided registration/cancellation, pipe safety,
plain output, narrow terminals and compact progress.


## 12. Local approved-command assistant

A bare `searchify` opens the input-box session when stdin/stdout are terminals;
`searchify chat` explicitly requests it. Redirected root startup retains the
existing status view; explicit chat refuses non-interactive input. Existing
standalone commands and machine-readable output remain compatible. New inspection
and search flags are added through argparse and the closed assistant schema;
existing workspace/Supabase migrations and sync report JSON formats are unchanged. The chat prompt uses a small Rich/POSIX wrapping editor with a native-input fallback;
confirmation still uses standard input, and credentials still use hidden `getpass`.
There is no heavy UI dependency or shell subprocess executor. The loop waits
for a new user request and approval instead of autonomously chaining tools.

`ai/command_planner.py` uses the new `command-planning` role through `RoleClient`.
That role is strictly local Ollama, including when global summary policy permits
OpenAI. `SEARCHIFY_COMMAND_PROVIDER` rejects any value other than `ollama`.
`SEARCHIFY_COMMAND_MODEL` defaults to the existing summary model. The planning
transport has a 60-second timeout and no automatic retry or cloud fallback.
Doctor includes the role and checks the configured planning model's installation.
This is command selection, not the still-unimplemented retrieval query planner.

`cli/actions.py` defines a closed typed vocabulary and constructs immutable argv.
Ollama receives a generated JSON schema using its
[structured generation API](https://docs.ollama.com/api/generate), and a separate
strict validator rejects unknown actions/options, wrong types, invalid limits,
unsolicited/overlong step sequences, approval flags, malformed/truncated output and sensitive-looking
inputs. Positional data follows `--`, so strings beginning with option prefixes
cannot change CLI flags. Display uses shell quoting only for readability;
execution calls `cli.app.main` with argv, never a shell. Literal supported
`searchify ...` commands typed in the session follow the same approval gate.
Advanced standalone flags outside the session vocabulary are refused there.

`cli/action_review.py` captures local metadata and builds trusted before/expected
checks. Global operations explicitly say they cover all registered folders.
Folder registration checks existence and defaults to local-only; re-registration
is refused to avoid inadvertently resetting existing profiles. Sync previews
explain local source hashing; actual sync/summary actions disclose the configured
local-only assistant summary provider and derived-data synchronization. Unknown prerequisites block
execution where applicable. No original file is opened for planning; credential values, report bodies and
authentication records are not added to its context. Registered paths may include
local user names. Up to 20 folder paths, counts, the last
executed command, six short exchanges, pending clarification and three unresolved
clarification exchanges stay in memory. Successful reports add up to 50 typed file
references (20 included in model context); no source/evidence bodies are included
in model context. Raw transcripts are not persisted; summary-only history can be saved by explicit choice in the local chat database. See `CHAT_MEMORY.md`.

`cli/session.py` displays the exact validated command and asks `Run this command?
[y/N]`. Only y/yes approves; cancellation, EOF, model-supplied approval and existing
command `--yes` flags cannot bypass this gate. Before dispatch it rechecks a
workspace/policy stamp and target directory identity. This is a stale-plan check,
not a cross-process transaction; existing backend locks, source verification and
per-request privacy checks remain authoritative. After dispatch it reads actual
state, verifies folder/index changes or a fresh sync report, and reports pending
work and failures without claiming that exit code zero universally proves success.
Folder unregistration passes `--yes` to the existing handler only after the
session's explicit approval; originals and remote records are retained.

Model output is never displayed as hidden reasoning or trusted success evidence.
The UI's rationale/effect descriptions come from the fixed action vocabulary.
Planning failures and provider exceptions are redacted and cannot execute an
alternative. Ctrl-C cancels input/planning; Ctrl-D or /exit leaves the session.
`tests/test_cli_agent.py` covers malicious plan data, argv/options isolation,
local-only planning with global cloud opt-in, error/fallback boundaries,
confirmation/cancellation, stale approval, multi-turn clarification, real synthetic
registration/index/search, source-content exclusion and non-interactive safety.

### Directory awareness and bounded discovery

`cli/location.py` supplies actual cwd, up to 20 immediate directory names and the
selected folder to the local planner. “Here” resolves locally; named references
use `core/directory_discovery.py` and ask for numbered selection on ambiguity.
An explicit selection overrides a conflicting model directory argument. A path
clarification for an overview request can become an approved metadata inspection
of the known folder; importance requests use the separate approved source review; it does not infer importance or read source contents.

Traversal defaults to cwd, parent and home, with depth 4 (CLI maximum 6), 2000
visited directories, 20000 entries and a best-effort one-second budget between
filesystem calls. It prunes hidden/protected/system/dependency directories and
symlinks, skips unreadable locations and does not walk filesystem roots. A
10-second, at-most-2000-listing in-memory cache avoids repeated enumeration.
There is no background scan, persisted inventory or whole-computer guarantee.
`locate --root` restricts discovery to the specified subtree. Mounted/slow
filesystems can exceed the time budget inside an OS call.

`cli/discovery.py` implements standalone `locate` and `inspect`. Inspection lists
at most 2000 immediate entries (display limit defaults to 30), using names and
stat sizes only. Protected filenames are omitted. Registration, AI, source
extraction and database configuration are not prerequisites. Assistant actions
use the same review/approval/stale-target gate as existing commands. Discovery
before planning is limited to folder metadata; source-file inspection remains
an explicitly approved action. `tests/test_directory_discovery.py` and assistant
session tests exercise synthetic trees, ambiguity, cancellation, exclusions,
symlinks, scope/scan limits, cache revalidation and repeated path questions.

### Permission-gated importance review and exit help

`importance [directory]` is a separate source-reading action; `inspect` retains
its metadata-only contract. Session importance questions promote a listing or
path clarification to this action when a folder is known. Folder discovery and
before-checks inspect names only. Approval explains selected file count and caps:
80 files, 32 KiB per file, 512 KiB total, 4000 directory entries and depth 6.
Standalone use asks for approval in a terminal; `--yes` explicitly authorizes
reading for scripts. Inside the session `--yes` never bypasses its approval gate.

`core/importance.py` reads UTF-8 Python, Markdown/reStructuredText, README.txt and
pyproject files. It excludes hidden/protected paths, tests, dependency directories,
links and special files. Each open walks path components using directory file
descriptors and O_NOFOLLOW; hardlinked files are refused. Read limits apply even
to invalid text. Unsupported safe-open platforms fail closed. Code is parsed with
Python AST, never imported or executed, and source literals are not printed.
No AI provider is called and no analysis/transcript is persisted.

The printed score is deterministic: command declarations +20, main guards +12,
unique local importing modules +2 (cap 12), local dependencies +1 (cap 3),
documentation references +1 (cap 3), README +6, and script manifest +5 per parsed
literal declaration. Relative Python imports and a src layout are supported;
entry-point declarations use literal assignments in [project.scripts]. Ranking
reasons cite observed file/line locations; definitions and import relationships
explain architectural relevance. Limits, parsing errors and truncation are shown;
there is no claim of full semantic or non-Python dependency analysis. Dynamic
imports, runtime wiring and business-specific importance remain outside this review.

Exit-help questions are deterministic session controls. They explain /exit,
/quit and Ctrl-D and ask y/N before leaving; no model or backend action runs.
Negative, empty or interrupted confirmation keeps the session open. Explicit
exit controls retain their immediate behavior.

### Compact interactive reports

`cli/presentation.py` shares terminal report panels and transient activity displays
across filename search, semantic search, directory discovery/inspection and
importance reviews. It reuses Rich, with a plain fallback, escapes user markup,
and passes all fields through output redaction. Narrow terminals stack result
rows instead of squeezing wide tables. Indeterminate operations show elapsed
activity rather than invented percentages. Importance review callbacks report
actual selected-file counts. Activity stops on success, errors and interruption.
NO_COLOR/dumb terminals use static status messages; non-interactive progress is
silent and the existing command output formats remain unchanged.

Interactive reports retain only sanitized display data in a ContextVar. Session
startup clears it; plan rendering does not overwrite the last result. `/details`
or `/details NUMBER` displays stored evidence without model calls, file reads,
execution or additional approval. `search --details` and `importance --details`
expand evidence for standalone terminal use. No report/transcript file is written.
Search filtering, ranking, provider policies and approval checks are unchanged.
Presentation tests cover compact/narrow/plain rendering, redaction, memory-only
details and progress cleanup; synthetic session tests exercise actual retrieval.

### Context-aware intent routing and bounded command sequences

See [CONVERSATIONAL_PLANNER.md](CONVERSATIONAL_PLANNER.md) for the architecture,
capability discovery contract, bounds, privacy guarantees, validation and limits.
`cli/capabilities.py` derives all 22 current parser pages and their arguments;
18 actions are exposed through the existing assistant permission subset. Explicit
metadata supplies examples, effects and prerequisites. Added native flags are
discovered but remain unavailable to the assistant until explicitly allowed.
Actions are reparsed and compared to the intended registered handler/arguments
before approval. Unsupported explicit flags are refused instead of silently dropped.

Known-state questions and cached follow-ups are answered by `cli/conversation.py`.
Other messages use one local goal/subject interpretation request with compact capability summaries, then at most one
full capability-based selection request per requested command (at most three).
A turn therefore has at most four inference requests and three execution steps.
Registry-derived spelling hints preserve known valid words and quoted literals and
are non-authoritative aids; original paths, quoted
arguments and search text remain authoritative. The interpreter identifies meaning, not command IDs;
Python supplies factual answers, not arbitrary model-generated success claims.

Step generation is enabled only for explicitly sequenced requests. Every step
uses the same trusted dispatcher, fresh prerequisite/scope review, y/N approval,
stale-target/policy check and after-verification. A plan contains at most three
commands; no autonomous replanning occurs. Cached evidence postprocessing can
explain a ranked file or filter observed Python files without extra reads. Global
commands cannot silently serve a folder-limited request when their scope differs.

`ai/providers.local_ai_only()` wraps assistant dispatch. Context-local policy and
provider pins are restored on exit/error; summaries and their recorded model
identity stay local during assistant operations. Existing standalone cloud opt-in
behavior remains unchanged. The current processing loop performs AI calls serially;
its heartbeat thread handles persistence, not inference. No configuration, schema,
migration or saved report format changes are required.

### Meaning, planning and execution boundaries

The interpreter is `ai/intent.py` with packaged `ai/prompts/intent.md`; supported
operations are selected by `ai/intent_planning.py` and `ai/command_planner.py` using
`ai/prompts/planner.md`. The executor is `cli/execution.py`. No agent framework or
second command dispatcher is involved. The generated `docs/COMMAND_HANDBOOK.md` is
tested against the live parser-derived registry. See `CONVERSATIONAL_PLANNER.md`
for the current contract and its limits.

### Checks before committing or pushing

Use the isolated `.venv` and the same Ruff version pinned in
`.github/workflows/tests.yml`:

```sh
.venv/bin/python -m pip install ruff==0.17.6
.venv/bin/ruff check searchify/
.venv/bin/ruff format --check searchify/
PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests
```

To apply safe lint fixes and formatting, run `ruff check searchify/ --fix` and
`ruff format searchify/`, then repeat the checks and tests. Ruff targets Python 3.10
to preserve compatibility with the CI matrix. CI lint covers `searchify/`; the
offline unittest suite covers `tests/`. Catch-all exceptions at the interactive,
provider and evaluation boundaries have narrow, explained lint annotations to
preserve error redaction and fail-closed behavior.

### Response preferences and cached summaries

`ai/response_style.py` extracts presentation preferences separately from access
limits. `Understanding.response_format` is schema-validated and preserved through
session validation. `cli/execution.py` scopes rendering around the existing
trusted dispatcher; the ContextVar is restored on error. The report producer
supplies a factual paragraph where supported; otherwise the renderer includes a
bounded selection of actual report rows. No model-generated success claims or
extra source reads are needed for reformatting.

`SessionMemory.last_report` retains only the most recent successful report for
aggregate follow-ups. It is never added to model context or persisted. Selected
file references take precedence over aggregate reformatting. New tests and the
independent review findings are documented in `CONVERSATION_REVIEW.md`.

### Progress questions and recorded status

The interpreter's `sync_status` information need is distinct from the `sync`
mutation goal and command explanations. It maps to the existing status capability
with `recorded=true`, `offline=true`, `scan=false` and a directory when scoped.
Session validation requires those flags and preserves folder scope; unsupported
individual-file/type selection asks for clarification. Explicit question-plus-action
sequences retain independent approvals. Original-request guards reject processing
commands for pure count questions even if a model proposes them.

`services/sync_status.py` joins local indexed metadata and journal state in a
read-only SQLite transaction. It never initializes schema, reads source content,
uses remote credentials or calls Supabase. Missing history is unknown/unrecorded.
See `USER_QUESTION_SCENARIOS.md` for exact count meanings and limitations.

### Guidance versus execution

`Understanding.response_mode` separates guidance from known answers and new
operations. `requested_depth` preserves requests for expanded coverage. The local
model selects verified facts through `ai/guidance.py`; generated prose, executable
strings and arbitrary claims are not accepted. `cli/session.py` rederives guidance
from the current registry and actual context, blocks guidance/action mixtures and
rejects silent recursive-to-immediate downgrades.

`Report.coverage` contains producer-supplied metadata about access and coverage.
Session memory sends that bounded snapshot, not report paragraphs/source evidence.
New guidance clears obsolete clarification state. Directory identity deduplication
uses device/inode values rather than case-folded path strings. See
`GUIDANCE_FOLLOWUPS.md` for rationale, tests and model relevance limitations.

### Chat IDs and opt-in summary memory

`cli/chat_history.py` owns chat lifecycle UI; `services/chat_history.py` owns validated
rolling summaries, context budgets and private SQLite storage. Each interactive
chat gets a UUID. Exit offers continue, save-summary-and-exit, or exit without
saving. EOF never implies consent. Default startup reads at most three linked saved
summaries; `--resume CHAT_ID` continues that ID and `--fresh` ignores saved context.

The summary schema keeps goals, observed outcomes, command names/scope/verification,
paths, historical access requests and unresolved questions. It excludes report
bodies, source evidence and full transcripts. Snapshots are deterministic structured
notes; no additional AI call is needed to create or save them. They are bounded
and are not a lossless record of every detail. Stored material is reference-only,
not approval, current-file evidence or a live pending action.

The sidecar database path is `<LOCAL_DB_PATH>.chats.sqlite`; creation and writes
occur only after explicit save consent. The new database has one versioned JSON
summary row per saved chat and parent IDs; resaving replaces the same chat row.
Existing workspace/Supabase migrations are unchanged. Scanner excludes this
database and its SQLite sidecars. New files use mode 0600.

`SEARCHIFY_CHAT_SUMMARY_CHARS` defaults to 6000 and
`SEARCHIFY_CHAT_CONTEXT_CHARS` defaults to 12000. Budgets measure serialized JSON
characters, not tokens; recent context, rolling notes and historical summaries are
compacted together. Current critical scope references are preserved or the request
fails safely. The existing full-prompt gate and Ollama token window remain in place.


## 13. Documentation discovery, scoped search and content-review choices

Start with these modules when debugging “find a document”, “read it”, or follow-up
requests. They share the existing trusted dispatcher; there is no second executor.

| Read next | Responsibility and key functions |
|---|---|
| [ai/intent.py](../searchify/ai/intent.py) | `IntentInterpreter.interpret` validates goal, subject, scope, information needs and current access limits. |
| [ai/command_planner.py](../searchify/ai/command_planner.py) | `CommandPlanner.propose` distinguishes names-only discovery from a requested content review and returns a validated proposal. |
| [ai/intent_planning.py](../searchify/ai/intent_planning.py) | `answer_or_plan` maps documentation/content needs to the real inspection flags; `allowed_actions` restricts compatible operations. |
| [cli/session.py](../searchify/cli/session.py) | `run` owns chat control flow, `/scan`, context, validation and dispatch. |
| [cli/execution.py](../searchify/cli/execution.py) | `CommandExecutor.run_step` resolves scope, displays access, obtains approval, checks stale state and invokes the real CLI. |
| [cli/documentation.py](../searchify/cli/documentation.py) | `discover` inventories documentation filenames; `run` publishes candidates without opening contents. |
| [cli/content_review.py](../searchify/cli/content_review.py) | `choose` selects candidate files/folders; `run` obtains a second approval and reviews bounded local text; `signals` assigns fixed heading evidence. |
| [core/importance.py](../searchify/core/importance.py) | `inventory` supplies bounded generic candidates; `read_source` safely opens each component without following links. |
| [cli/search_answers.py](../searchify/cli/search_answers.py) | `indented`, `show` and `show_documentation` render literal paths, candidates and coverage notes. |
| [cli/personal_memory.py](../searchify/cli/personal_memory.py) | `handle` separates introductions/name recall from chat recaps and gates saved-summary lookup on consent. |
| [ui/mascot.py](../searchify/ui/mascot.py) | `render_mascot` displays the original static bundled artwork; plain/narrow terminals use a text mark. |

### Names-only discovery versus a recommendation

`inspect --documentation PATH` checks the root and conventional `docs`, `doc`, and
`documentation` directories to depth 3, capped at 2000 entries. It skips hidden,
protected and linked paths. Findings are candidate filenames, not descriptions of
unread documents. A missing README or documentation file is never invented.

The interpreter uses `documentation_files` for this request. Adding `source_evidence`
changes the action to `inspect --documentation --read-contents PATH`. A current
explicit “read the contents” request also offers that menu if the model drops the
read intent; this normalization offers scope selection, not read authorization.
General `content_review` requests use the same inspection handler without the
documentation filter. Prior names-only limits do not silently override a new read
request, while current explicit no-content/immediate-only restrictions remain
mandatory through `ai/request_limits.enforce_limits` before execution.

### Exact read boundary

The outer command approval permits entering the workflow. Metadata enumeration
then supplies bounded candidates. `choose` offers all eligible candidates, numbered
candidate-parent folders, numbered files, or no reading. After selection, the UI
lists paths and limits and asks for a fresh y/N approval. Only then is `read_source`
called. Invalid choices, cancellation and EOF read nothing. Noninteractive content
review refuses rather than assuming consent. `/scan` opens this same trusted path
for the discussed folder, or cwd if none has been selected; it does not scan every
registered root or automatically register/sync anything.

Reading is capped at 80 text files, 32 KiB/file and 512 KiB total. General candidate
inventory uses the existing depth-6 / 4000-entry scan with explicitly supplied text
extensions; default importance-review inventory remains unchanged. Markdown, RST,
TXT, Python and TOML are supported here. PDFs, HTML and binary/non-UTF-8 contents
are not read by this workflow. Partial inventories, read failures and truncation
must remain visible. `read_source` rejects symlinks in any path component, nonregular
files and multiply linked files; these checks run again at open time after approval.

The recommendation is a suggested starting document based on headings about
orientation, architecture, setup and execution flow, plus a small README prior.
It is not an LLM analysis of every sentence or a universal importance ranking.
If signals are insufficient, say so. Reports retain paths and fixed evidence labels;
raw source text and document instructions are neither executed nor added to planner
context, uploaded or saved by this review. User-approved chat-summary persistence
still follows its separate opt-in lifecycle.

### Search scope and conversation presentation

`search --directory PATH` filters eligible files to that folder and descendants.
Conversational searches inherit the selected folder unless all registered folders
are explicitly requested, and the resulting scope is attached to the actual action
before review and approval. Local filename filtering precedes the display limit.
Semantic filtering applies to the bounded ranked candidate set returned by Supabase;
it can miss relevant in-scope files and must disclose this limitation. Scope
validation precedes semantic query transmission. Filename search does not require
Supabase; semantic search keeps its existing configured-database prerequisites.

Natural-language matches use numbered names and wrapped, indented full paths.
A paragraph preference from a prior folder overview must not flatten a fresh search;
current explicit format requests and standalone output remain supported. Cached
follow-ups use only previously returned metadata/descriptions. They must not imply
that a filename-only result has been read or that a saved description is current.

### Shared terminal design and concise startup

Chat startup shows the original static mascot, a short welcome, local-AI/help shortcuts,
and cwd. Setup/failure notices are conditional; detailed counts live in status.
There is no startup animation. Plain/narrow terminals use a compact text mark.

`ui/theme.py` defines semantic colors, panel padding and a 104-cell maximum column.
`ui/layout.py` owns responsive geometry and shared label/value fields. `cli/output.py`
scopes the layout to interactive chat; piped output and standalone command margins are
unchanged. `cli/presentation.py` uses these primitives for plans/reports and explicitly
aligns Rich live progress frames. Capture the layout flag before Rich's refresh thread
starts: context variables are not inherited by that thread. Width is recomputed per frame.

`ui/chat_input.py` is a presentation-only POSIX terminal editor: it returns text to the
existing session loop and never executes it. Its history is limited to 20 entries in
memory, reset at session start, and skips entries changed by secret redaction. Terminal
attributes and bracketed-paste mode are restored in `finally`, including Ctrl-C/EOF.
Windows, redirected input, `NO_COLOR` and dumb terminals use native input. Credentials
never enter this editor; `getpass` retains its visible-fallback refusal.

All untrusted text still passes through literal redaction; only bundled artwork supplies
ANSI styling. No new UI dependencies, providers or database migrations are introduced.
See [Terminal UI](TERMINAL_UI.md) for examples, keyboard behavior and rendering tests.

### Verification and follow-up reading

The last verified offline run passed 488 tests; Ruff source checks and formatting
passed. This is not a coverage percentage or proof of live database availability.
The tests in `test_content_review.py`, `test_documentation_discovery.py`,
`test_startup_animation.py`, `test_chat_history.py` and `test_cli_agent.py` exercise
consent, cancellation, scope, real trusted dispatch, symlink replacement, privacy,
bounded memory and rendering with synthetic fixtures. Mocked Ollama tests make
routing deterministic. `tests/documentation_planning_live.py` is an opt-in local
Ollama check using synthetic paths and no command/database execution; it is not
part of offline discovery and does not validate live retrieval quality.

See [content-review decisions and evidence](CONTENT_REVIEW.md),
[conversational search](CONVERSATIONAL_SEARCH.md), [chat memory](CHAT_MEMORY.md),
and the generated [command handbook](COMMAND_HANDBOOK.md). The older Phase 1
completion record is historical: command planning now exists, while the separate
retrieval query planner, fusion/reranking and deep-search orchestration remain
placeholders. Local-first AI policy does not imply local-only Supabase storage.

## 14. Core state, recovery and documentation boundaries

For an interview or a debugging session, trace one file through these components:

1. [Scanner.scan](../searchify/core/scanner.py) reads registrations/rules and
   compares current metadata with saved inventory/journal state. A device/inode/
   size/mtime/ctime signature is a cheap cache heuristic; eligible extracted text
   receives a SHA-256 hash when a valid cached hash cannot be reused. The hash
   identifies extracted text, not necessarily every original file byte.
2. [FileRegistry](../searchify/core/file_registry.py) separates `files` inventory
   from `sync_state` processing state. `refresh` upserts inventory; `save_state`
   updates the journal. Each owns a transaction, but those operations and remote
   writes do not form one transaction. Cooperating multi-step processing uses
   the explicit workspace lock.
3. [SyncService.sync](../searchify/services/sync_service.py) scans, classifies,
   reconciles remote metadata, queues work and publishes a run report. Dry-run
   takes a local-only branch after scanning: it can read eligible contents for
   hashing, but does not initialize/write the registry, call remote services or
   AI, or save report history. It is not an end-to-end health check.
4. [SummaryService._process_file](../searchify/services/summary_service.py) verifies
   local text, acquires a conditional remote claim, checks reusable summary/vector
   provenance, generates missing artifacts, validates and persists. Hash equality
   alone is not enough: model/version and vector validity matter too.
5. [ProcessingClaim](../searchify/services/processing_claim.py) coordinates remote
   ownership with compare-and-swap status/timestamp/hash checks. A mutex prevents
   heartbeat renewal from changing the claim timestamp during final checks/writes.
   Local workspace locks coordinate local callers; remote claims coordinate remote
   processing. Neither makes SQLite and Supabase one atomic system.
6. [SearchService.search](../searchify/services/search_service.py) embeds query text
   locally and retrieves stored descriptions through pgvector. CLI filtering then
   checks availability, directory rules and optional scope. It does not invoke the
   placeholder query-planning/fusion/reranking pipeline.

### What the local tables actually retain

`files` stores path, root ID, filename/extension, byte size, modification timestamp,
content digest and inventory timestamps. `last_seen_scan` exists in the schema but
is not populated by the active `refresh` path. `sync_state` stores path/root,
signature/hash, processing status, remote ID, summary/embedding model provenance,
summary version, structured error, claim owner/timestamp, reason and update time.
Neither table is a document body, summary-text or vector store.

The duplicated digest (`files.sha256`, `sync_state.content_hash`) supports separate
inventory and lifecycle paths, but introduces consistency work; do not assume the
fields always change together. Journal fingerprints survive restarts and have no
TTL eviction policy. Unregistering a root removes related local metadata via explicit
delete/foreign-key cascade; missing files can remain marked unavailable. This is
persistent working state, not a full historical audit log or a remote mirror.
The optional chat-summary sidecar has a separate consent-based lifecycle.

### Read the safety claims precisely

- Metadata signatures and approval fingerprints detect selected changes; neither
  proves an immutable file snapshot. Byte/hash checks and safe descriptor opens
  serve different purposes and must stay at their existing processing boundaries.
- `read_source` refuses links in all path components and multiply linked/nonregular
  files. It does not freeze a regular file against concurrent in-place writes.
- `extract_content` bounds byte reads and UTF-8 decoding, but does not itself grant
  path authorization. Callers own registration, protected-path and identity checks.
- `summary_validation.validate_summary` rejects recognized echoes/credential patterns.
  Passing it is not comprehensive secret removal; short/transformed disclosures
  and false positives remain possible. The summary repository rejects nonempty
  structured source payloads but cannot compare summary text with absent source.
- `directory_scope` rereads restrictions for inference requests; pinned role choices
  prevent silent provenance changes. Context-local policy is not a database lock.
  Cloud summary authorization is checked again immediately before transmission.
- `SyncReport.snapshot` is in-memory. `save` writes/fsyncs a temporary file and
  hard-links a new history name without replacement. History loading validates
  structure and bounds, not authenticity; presentation must still sanitize text.

### Documentation conventions for further changes

Use a one-line imperative summary, then Google-style `Args`, `Returns`/`Yields`
and `Raises` sections when they clarify a nontrivial contract. State side effects
and trust/locking assumptions where callers need them. Small obvious accessors do
not need a repeated explanation. Put why-comments beside cache reuse, CAS,
authorization and publication boundaries; avoid a preceding comment that repeats
the function docstring. Keep prompt literals, user-facing strings and algorithms
outside documentation-only edits.

This review normalized repetitive workflow header comments into docstrings and
expanded verified contracts at the boundaries above. Baseline and final offline
suite results (488 passed in each) and the changed-file list are recorded in
[DOCUMENTATION_REVIEW.md](DOCUMENTATION_REVIEW.md); tests use synthetic fixtures.
An executable-AST comparison excluding docstrings checks that the source edits
contain no algorithm/signature changes. Separate byte comparisons protect tests,
AI prompt files and migrations; no schemas, dependencies or CLI flags are changed.


## 15. Session feedback and conservative route reuse

[cli/routing_feedback.py](../searchify/cli/routing_feedback.py) tracks weak user
acknowledgments of verified read-only results. `FeedbackRouter.stage` enrolls a
candidate only after a successful dispatch with actual references. `feedback`
requires separate execution/acknowledgment episodes, blocks recognized complaints,
and treats topic changes/silence as unknown. `lookup` returns a proposal hint only
after two acknowledgments for the exact request/context key. No rule is restored
from saved summaries and no model is called to process these simple signals.

[cli/session.py](../searchify/cli/session.py) handles feedback before ordinary
routing, clears pending attribution for help/control turns, and still validates,
reviews and approves cached proposals. Pending clarifications skip route reuse.
Learned state is bounded and session-local; `/feedback reset` clears it. Narrow
language families are supported, not arbitrary sentiment or generalized user
phrasing. Positive feedback does not certify intent correctness. See
[ROUTING_FEEDBACK.md](ROUTING_FEEDBACK.md) for supported scope and limitations.
The updated offline suite passes 501 tests, including 13 feedback regressions;
this does not reverify production Supabase connectivity or model quality.

## 16. Small-router role and scoped sync preparation

See [SYNC_RULE_WORKFLOW.md](SYNC_RULE_WORKFLOW.md) for the full execution path,
limits and historical test evidence. The current production entry point is
`ai/task_dispatch.py`: the local qwen2.5:0.5b role selects conversation,
command explanation, a single command, or delegation to the larger local planner.
Single-command filling uses a registry-constrained schema; delegated tasks reuse
`CommandPlanner._complex_plan`. `ai/request_router.py` and fine-grained workflow
handlers remain internal compatibility helpers. Invalid responses fail closed,
without implicit model fallback. See [TASK_DISPATCH.md](TASK_DISPATCH.md).

`cli/sync_rules.py` proposes additive exclusions, validates edits, detects concurrent
rule changes and saves only after approval. `cli/execution.py` then refreshes its
snapshot and requests separate processing consent. `sync --directory PATH` now
scopes both `Scanner.scan(root_ids=...)` and remote reconciliation, retaining all
registered roots as ownership boundaries. Metadata from other owner-scoped directory
registrations can still be read; their file work is not processed by a scoped run.

Sync and standalone summarize update one shared live region through `ProgressDisplay`.
ETA waits for five successful-file durations, uses an EWMA over at most 20 samples,
and declines to estimate when timing variation is high. Progress and estimates are
observations, not throughput guarantees. Noninteractive/verbose per-file output
remains available. Metadata-only stage observers distinguish validated generation
from acknowledged persistence; they never receive source text, summaries or vectors.
Report JSON adds optional `processing` counters and recorded `skip_reasons`.
See [Conversational outcomes](CONVERSATIONAL_OUTCOMES.md) for contracts, evidence
semantics, tests and limitations. This is not production sync verification.


### Terminal-colour-independent capability generation

`cli/capabilities._parser_pages` constructs private parser instances for model data
and the versioned handbook. Their `color` property is disabled where supported
(Python 3.14+) so ANSI styles cannot contaminate syntax or defeat removal of the
`usage:` prefix. Interactive parser construction remains unchanged; do not globally
strip help colours or weaken the handbook-equality assertion to mask a mismatch.
`test_catalog_rendering.py` checks forced-colour and plain environments, every
nested parser page, and independent interactive defaults. The full offline suite
now passes 524 tests; the original intent-separation suite also passes with
FORCE_COLOR=1. A terminal-attached run of the 523-test suite passed before adding
the final application-explanation regression.

An exact, polite application question such as “can you tell me what searchify
does?” uses the existing factual about response without inference or execution.
Folder/documentation questions still need their normal interpretation. A malformed
model clarification without a question is still rejected, but the user-facing
error asks for a rephrase rather than exposing an internal schema assertion.

## 17. Recorded history versus live cloud verification

See [CLOUD_AUTHENTICATION.md](CLOUD_AUTHENTICATION.md) for count definitions,
edge-case decisions, terminal examples and the full read boundary. The older
test counts above describe their respective revisions, not the current suite.

The relevant flow is:

```text
ai/status_request.py           trusted evidence mode + current/selected/named scope
cli/actions.py + capabilities  parser-derived status --live permission contract
cli/session.py + location.py   semantic checks + explicit same-name choice
cli/execution.py               access-labelled plan -> approval -> trusted argv
cli/workspace.py               recorded or live handler; never silently substitutes
services/cloud_status.py       compare hashes/status/summary/vector metadata
repositories/cloud_status.py   cached-session, owner-scoped bounded GETs only
cli/status_report.py           evidence-labelled storage sections and file tables
```

Ordinary status checks do not need Ollama. Other tasks retain the existing small
model / larger planner split. Both paths retain approval, path/privacy checks,
stale-approval checks and no-shell execution. An unavailable registered folder
remains a historical identity rather than disappearing from a same-name choice.

Live verification does not call the normal authenticated SDK client: that client
may sign in or refresh a session. The read-only repository validates the cached
target-bound session, requires complete owner-scoped pages, excludes text/vectors,
and fails with unknown counts for missing credentials, denied access or incomplete
reads. No schema, dependency or provider defaults changed.

Local completion counts remain historical. Live matching requires a file identity,
same index/source hashes, a summary at the configured schema version and embedding
metadata for the configured model. Reads are not an atomic transaction; changing
records invalidate matches, and source files deleted/modified since indexing remain
outside this check. Current eligibility and scan time are explicitly unknown.

The last two status observations are bounded session facts, with separate units
and source labels for follow-up explanations. They are neither new live checks nor
silently persisted transcripts. Detailed terminal reports reuse Rich, adapt to narrow
widths and use text labels as well as restrained semantic colors.

`tests/test_live_cloud_status.py` covers the reported live/offline and wrong-path
regressions, cloud read/authentication boundaries, concurrency, count accuracy,
clarification, cancellation, follow-up evidence and rendering. Cloud fixtures are
synthetic; no production credentials are needed or used by ordinary tests.


## 18. Consented cloud session recovery

See [CLOUD_AUTHENTICATION.md](CLOUD_AUTHENTICATION.md). `cli/cloud_connection.py`
handles consent and hidden input around the read-only verifier. Typed
`CloudAuthenticationRequired` signals distinguish missing/expired/rejected sessions
from network failures and permission problems. Non-interactive runs never recover.

After consent, `supabase_client.reauthenticate` reuses existing target-bound keyring
storage and sign-in. It attempts one refresh and, if rejected, one secure password
request. The timer-free recovery client is not stored in the normal SDK cache;
only that target's old client is invalidated. The same scoped read is retried once
with frozen connection settings. No sync is started.

Only authentication/session storage may change after this separate approval. The
metadata repository and `doctor --auth` remain read-only. Credential inputs bypass
chat memory/history, and unavailable hidden input fails closed. Read-only failures
no longer suggest that sync progress was saved or recommend a sync report.


### Sync reconciliation and root aliases

Read-only cloud scope normalizes the same `~/` alias accepted by synchronization before checking absoluteness. `status --live --files` provides independent file-level evidence; it never infers live success from local completion. Owner filters and row-level policies stay in force, including diagnostic lookups of recorded IDs. Exit 130 is cancellation, and newly interrupted reports carry an explicit marker. See [Sync consistency](SYNC_CONSISTENCY.md) for the lifecycle, observed cause, regression tests and evidence limits.


### Structured operational reports

`cli/presentation.py` caches sanitized evidence independently of display.
`ui/reporting.py` renders shared sections, aligned fields and responsive tables;
`cli/result_reports.py` translates existing sync results without running processing.
Use explicit `StatusText` states: recorded completion is cyan, independently verified
cloud success is green, unknown/pending is amber. Plain strings never imply success.
See [Structured reports](STRUCTURED_REPORTS.md) for presentation and evidence rules.


### Grounded review follow-ups

`core/review_evidence.py` owns typed, body-free citations and their strict persisted
validation. `cli/review_followups.py` resolves recommendation references independently
of transient command reports. `ai/answer_requirements.py` checks whether planned
outputs can answer evidence, estimation and cloud filename questions before dispatch.
`cli/workload_estimate.py` explains timing uncertainty without starting work. Optional
saved references remain historical and restore no authorization. See
[Grounded conversation](GROUNDED_CONVERSATION.md) for data flow, limitations and tests.


### Compositional status and retrieval contracts

`ai/status_components.py` describes the evidence a combined report must contain.
One existing scoped live verifier supplies local records, remote visibility and
reconciliation. `ai/answer_requirements.py` prevents recorded-only substitutions.
`ai/search_request.py` selects conceptual versus exact lookup facets, while
`services/search_policy.py` validates remote candidates against current local
metadata and rules. `retrieval/fusion.py` combines exact-filename and semantic ranks
for mixed queries without inventing descriptions. Search evidence remains separate
from reviewed source citations. Explicit chat saves acknowledge persistence without
dumping content; optional saved search context contains only bounded paths/mode.
See [Composed status and search](COMPOSED_STATUS_SEARCH.md) for behavior and limits.

For conversational state ownership, persistence, reference resolution and approval boundaries, see [Persistent typed ConversationContext](CONVERSATION_CONTEXT.md). The production model lives in `searchify/services/conversation_context.py`; session execution updates it from actual results, not generated prose.
