"""Sanitized, evidence-based AI Control Room snapshot."""

from __future__ import annotations

import math
import re

from searchify.ai.request_router import ROUTES
from searchify.config.settings import settings
from searchify.reporting.history import load_reports


def _model_name(value):
    if (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9._:/-]{1,128}", value)
        and ".." not in value
        and not any(
            marker in value.casefold()
            for marker in ("token", "secret", "password", "bearer", "sk-")
        )
    ):
        return value
    return "Configured model (name withheld)"


def _provider_state(provider_status, installed=None):
    if provider_status == "not configured":
        return "not_configured"
    if provider_status != "available":
        return "offline"
    if installed is True:
        return "online"
    if installed is False:
        return "missing"
    return "unknown"


def _count(value):
    return value if type(value) is int and value >= 0 else 0


def _reports(reports_dir, limit=8):
    reports, invalid = load_reports(reports_dir)
    result = []
    for index, (_, report) in enumerate(reports[:limit], start=1):
        counts = report.get("counts") if isinstance(report.get("counts"), dict) else {}
        processing = (
            report.get("processing")
            if isinstance(report.get("processing"), dict)
            else {}
        )
        failed = _count(counts.get("failed")) + _count(counts.get("stale"))
        result.append(
            {
                "id": f"saved-run-{index}",
                "operation": "Sync processing run",
                "started_at": report.get("started_at")
                if isinstance(report.get("started_at"), str)
                else None,
                "finished_at": report.get("finished_at")
                if isinstance(report.get("finished_at"), str)
                else None,
                "duration_seconds": report.get("duration_seconds")
                if isinstance(report.get("duration_seconds"), (int, float))
                and math.isfinite(report["duration_seconds"])
                and report["duration_seconds"] >= 0
                else None,
                "status": "failed"
                if failed or report.get("run_errors")
                else "dry_run"
                if report.get("dry_run")
                else "completed",
                "completed_files": _count(counts.get("completed")),
                "failed_files": failed,
                "summaries_generated": _count(processing.get("summary_generated")),
                "summaries_reused": _count(processing.get("summary_reused")),
                "embeddings_generated": _count(processing.get("embedding_generated")),
                "embeddings_reused": _count(processing.get("embedding_reused")),
            }
        )
    return result, invalid


def build_control_room(snapshot, configured=settings, reports_dir=None):
    """Project existing diagnostics/reports into a secret-free UI contract.

    Provider connectivity and model installation come from HealthService's live
    read-only probes. Repository migrations describe intended vector schema but
    do not establish that a remote project currently has that schema installed.
    """
    providers = snapshot.get("providers") or {}
    ollama = providers.get("ollama") or {}
    supabase = providers.get("supabase") or {}
    ollama_state = ollama.get("status", "unknown")
    supabase_state = supabase.get("status", "unknown")
    policy = snapshot.get("ai_policy") or {}
    role_rows = policy.get("roles", [])
    roles = {
        row[0].casefold(): row
        for row in role_rows
        if isinstance(row, list) and len(row) >= 4 and isinstance(row[0], str)
    }
    summary_config = roles.get("summarization", [])
    summary_provider = summary_config[1] if len(summary_config) > 1 else "Ollama"
    summary_model = (
        configured.CLOUD_SUMMARY_MODEL
        if summary_provider == "OpenAI"
        else configured.SUMMARY_MODEL
    )
    summary_available = (
        _provider_state(ollama_state, ollama.get("summary_model_installed"))
        if summary_provider == "Ollama"
        else "unknown"
    )
    model_rows = [
        {
            "role": "summarization",
            "label": "Summarization",
            "model": _model_name(summary_model),
            "provider": summary_provider,
            "state": summary_available,
            "purpose": "Creates a concise, search-focused description of eligible files.",
            "detail": "Cloud summaries require explicit workspace opt-in and directory permission. Local-only folders use the configured local summary model.",
        },
        {
            "role": "embeddings",
            "label": "Embeddings",
            "model": _model_name(configured.EMBEDDING_MODEL),
            "provider": "Ollama",
            "state": _provider_state(
                ollama_state, ollama.get("embedding_model_installed")
            ),
            "dimensions": configured.EMBEDDING_DIMENSIONS,
            "purpose": "Maps summaries and search queries to vectors for semantic matching.",
            "detail": "The embedding model runs locally. Searchify validates vector length before storage or retrieval.",
        },
        {
            "role": "routing",
            "label": "Request router",
            "model": _model_name(configured.ROUTER_MODEL),
            "provider": "Ollama",
            "state": _provider_state(
                ollama_state, ollama.get("router_model_installed")
            ),
            "purpose": "Classifies conversational requests into supported Searchify workflows.",
            "detail": "The router selects a workflow only; it does not approve actions or fill command arguments.",
            "routes": list(ROUTES),
        },
        {
            "role": "command-planning",
            "label": "Command planning",
            "model": _model_name(configured.COMMAND_MODEL),
            "provider": "Ollama",
            "state": _provider_state(
                ollama_state, ollama.get("command_model_installed")
            ),
            "purpose": "Supports the separate constrained command-planning flow.",
            "detail": "Command planning is separate from the request router and remains local.",
        },
    ]
    local_database = snapshot.get("local_database", "unknown")
    discovery_state = (
        "online"
        if local_database == "available"
        else "offline"
        if local_database == "unavailable"
        else "unknown"
    )
    summary_state = summary_available
    embedding_state = _provider_state(
        ollama_state, ollama.get("embedding_model_installed")
    )
    storage_state = (
        "unknown"
        if supabase_state == "available"
        else "not_configured"
        if supabase_state == "not configured"
        else "offline"
    )
    reports, invalid_reports = _reports(reports_dir or configured.REPORTS_DIR)
    stages = [
        {
            "id": "discovery",
            "label": "File discovery",
            "kind": "local",
            "module": "searchify.core.scanner.Scanner",
            "purpose": "Finds eligible files under registered roots using saved directory rules.",
            "health": discovery_state,
            "activity": snapshot.get("workspace", {}).get("total_discovered"),
            "detail": "Runs during explicit indexing or synchronization; lexical search does not run this stage.",
        },
        {
            "id": "extraction",
            "label": "Content extraction",
            "kind": "local",
            "module": "searchify.core.extractor.extract_content",
            "purpose": "Extracts supported text from eligible files before summarization.",
            "health": discovery_state,
            "activity": None,
            "detail": "Extraction is limited by each directory’s extension and file-size rules.",
        },
        {
            "id": "summarization",
            "label": "AI summarization",
            "kind": "local_or_opt_in_cloud",
            "module": "searchify.services.summary_service.SummaryService",
            "purpose": "Builds a short derived description for semantic search.",
            "health": summary_state,
            "model": _model_name(summary_model),
            "activity": None,
            "detail": "Cloud use requires explicit global opt-in and an eligible directory; policy does not silently fall back after provider errors.",
        },
        {
            "id": "embedding",
            "label": "Embedding generation",
            "kind": "local",
            "module": "searchify.ai.embeddings.Embeddings",
            "purpose": "Converts summaries and semantic queries into 768-dimensional vectors.",
            "health": embedding_state,
            "model": _model_name(configured.EMBEDDING_MODEL),
            "activity": None,
            "detail": "Query embeddings are generated locally before semantic retrieval.",
        },
        {
            "id": "storage",
            "label": "Vector storage",
            "kind": "remote_optional",
            "module": "searchify.repositories.summaries.SummaryRepository",
            "purpose": "Stores derived summaries and vectors in the separately configured Supabase project.",
            "health": storage_state,
            "activity": snapshot.get("last_successful_sync"),
            "detail": "Supabase API reachability is checked; remote vector writes and schema are not probed by this health endpoint.",
        },
        {
            "id": "retrieval",
            "label": "Semantic retrieval",
            "kind": "remote_optional",
            "module": "searchify.services.search_service.SearchService → SemanticSearch",
            "purpose": "Embeds a query locally and calls the owner-scoped pgvector RPC.",
            "health": "unknown" if supabase_state == "available" else storage_state,
            "activity": None,
            "detail": "The live health check does not call the authenticated retrieval RPC. Lexical search uses the local SQLite index and skips vector retrieval.",
        },
    ]
    for stage in stages:
        if stage["id"] == "summarization":
            stage["activity"] = (
                sum(item["summaries_generated"] for item in reports) or None
            )
        elif stage["id"] == "embedding":
            stage["activity"] = (
                sum(item["embeddings_generated"] for item in reports) or None
            )
    try:
        from searchify.ai.ollama_client import OllamaClient

        ollama_url = OllamaClient(
            host=configured.OLLAMA_HOST, timeout=5, retries=0
        ).host
    except ValueError:
        ollama_url = None
    return {
        "checked_at": snapshot.get("timestamp"),
        "local_database": local_database,
        "ai_policy": policy.get("global_policy", "unknown"),
        "runtime": {
            "provider": "Ollama",
            "state": "online"
            if ollama_state == "available"
            else "not_configured"
            if ollama_state == "not configured"
            else "offline",
            "base_url": ollama_url,
            "available_models": [
                _model_name(name)
                for name in ollama.get("available_models", [])
                if isinstance(name, str)
            ],
            "status_note": "Model list came from Ollama /api/tags."
            if ollama_state == "available"
            else "Ollama did not respond to the health probe; installed models are unverified.",
        },
        "models": model_rows,
        "vector_store": {
            "provider": "Supabase PostgreSQL + pgvector",
            "state": "degraded"
            if supabase_state == "available"
            else "not_configured"
            if supabase_state == "not configured"
            else "offline",
            "api_status": supabase_state,
            "dimensions": configured.EMBEDDING_DIMENSIONS,
            "similarity": "Cosine similarity",
            "index": "HNSW",
            "schema_source": "Repository migration definitions",
            "schema_live_verified": False,
            "extension_live_verified": False,
            "last_successful_sync": snapshot.get("last_successful_sync"),
            "vector_count": None,
            "status_note": "Supabase API reachability does not verify pgvector, HNSW, RLS, or the semantic-search RPC.",
        },
        "pipeline": stages,
        "activity": reports,
        "activity_note": "Activity is aggregated from saved local sync reports. Per-request model latency and token counts are not recorded.",
        "invalid_report_count": invalid_reports,
        "workspace": {
            "indexed_files": snapshot.get("indexed_files"),
            "processing_now": (snapshot.get("statuses") or {}).get("processing"),
            "last_sync": snapshot.get("last_sync"),
        },
    }
