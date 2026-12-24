"""Loopback HTTP adapter for read-only Searchify workspace data."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from searchify.config.settings import settings
from searchify.core.file_registry import RegistryBusy
from searchify.reporting.history import load_reports
from searchify.services.control_room import build_control_room
from searchify.services.directory_manager import DirectoryManager
from searchify.services.health_service import HealthService
from searchify.services.sync_jobs import SyncJobManager
from searchify.services.sync_status import snapshot as sync_snapshot
from searchify.services.web_search import search_workspace

app = FastAPI(title="Searchify Local API", version="1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Accept", "Content-Type"],
)


class DirectorySummary(BaseModel):
    id: int
    path: str
    files: int
    name: str
    rules: dict
    last_scan: str | None = None
    scan_status: str = "idle"
    available: bool = True


class DirectorySelection(BaseModel):
    selection_id: str = Field(min_length=32, max_length=64)
    path: str = Field(min_length=1, max_length=4096)


class DirectoryRegistration(BaseModel):
    selection_id: str = Field(min_length=32, max_length=64)
    rules: dict
    start_scan: bool = False


class DirectoryRulesRequest(BaseModel):
    include: list[str]
    exclude: list[str]
    extensions: list[str]
    max_size: int = Field(ge=1)
    sync_enabled: bool
    profile: str = Field(min_length=1, max_length=80)
    ai: str


class DirectoryJobDto(BaseModel):
    id: str
    root_id: int
    directory: str
    status: str
    discovered: int
    processed: int
    failed: int
    started_at: str
    finished_at: str | None = None
    error: str | None = None


class DirectoryFileDto(BaseModel):
    path: str
    name: str
    extension: str
    size: int
    indexed_at: str
    modified_at: str
    status: str


class DirectoryFilesDto(BaseModel):
    files: list[DirectoryFileDto]
    total: int


class AIRuntimeDto(BaseModel):
    provider: str
    state: str
    base_url: str | None = None
    available_models: list[str]
    status_note: str


class AIModelDto(BaseModel):
    role: str
    label: str
    model: str
    provider: str
    state: str
    purpose: str
    detail: str
    dimensions: int | None = None
    routes: list[str] | None = None


class AIPipelineStageDto(BaseModel):
    id: str
    label: str
    kind: str
    module: str
    purpose: str
    health: str
    activity: int | str | None = None
    detail: str
    model: str | None = None


class AIVectorStoreDto(BaseModel):
    provider: str
    state: str
    api_status: str
    dimensions: int
    similarity: str
    index: str
    schema_source: str
    schema_live_verified: bool
    extension_live_verified: bool
    last_successful_sync: str | None = None
    vector_count: int | None = None
    status_note: str


class AIActivityDto(BaseModel):
    id: str
    operation: str
    started_at: str | None = None
    finished_at: str | None = None
    duration_seconds: float | None = None
    status: str
    completed_files: int
    failed_files: int
    summaries_generated: int
    summaries_reused: int
    embeddings_generated: int
    embeddings_reused: int


class AIWorkspaceDto(BaseModel):
    indexed_files: int | None = None
    processing_now: int | None = None
    last_sync: str | None = None


class AIControlRoomDto(BaseModel):
    checked_at: str | None = None
    local_database: str
    ai_policy: str
    runtime: AIRuntimeDto
    models: list[AIModelDto]
    vector_store: AIVectorStoreDto
    pipeline: list[AIPipelineStageDto]
    activity: list[AIActivityDto]
    activity_note: str
    invalid_report_count: int
    workspace: AIWorkspaceDto


class SyncJobDto(BaseModel):
    id: str
    root_id: int | None = None
    directory: str
    status: str
    dry_run: bool
    retry_failed: bool
    retry_of: str | None = None
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    heartbeat_at: str | None = None
    discovered: int
    processed: int
    failed: int
    report_id: str | None = None
    recovery_state: str | None = None
    error: str | None = None


class SyncJobsDto(BaseModel):
    jobs: list[SyncJobDto]
    total: int


class SyncJobRequest(BaseModel):
    root_id: int | None = Field(default=None, ge=1)
    dry_run: bool = False


class SyncOverviewDto(BaseModel):
    checked_at: str
    local_status: str
    local_records: int | None = None
    directories: int | None = None
    eligible_records: int | None = None
    last_indexed_at: str | None = None
    recorded_completed: int | None = None
    pending: int | None = None
    failed: int | None = None
    active_jobs: int
    supabase_status: str
    remote_records: int | None = None
    remote_records_note: str
    last_successful_sync: str | None = None
    optional_local_first: bool


class ActivityEventDto(BaseModel):
    id: str
    operation: str
    category: str
    occurred_at: str
    directory: str | None = None
    root_id: int | None = None
    job_id: str | None = None
    status: str
    detail: str
    source: str


class ActivityPageDto(BaseModel):
    events: list[ActivityEventDto]
    total: int
    limit: int
    offset: int


_managers: dict[str, DirectoryManager] = {}
_manager_guard = threading.Lock()
_selections: dict[str, tuple[str, float]] = {}
_selection_guard = threading.Lock()
_sync_managers: dict[str, SyncJobManager] = {}


def _sync_manager():
    key = str(settings.LOCAL_DB_PATH)
    with _manager_guard:
        if key not in _sync_managers:
            _sync_managers[key] = SyncJobManager(settings.LOCAL_DB_PATH)
        return _sync_managers[key]


def _public_sync_job(row):
    return {
        key: row.get(key)
        for key in (
            "id",
            "root_id",
            "directory",
            "status",
            "dry_run",
            "retry_failed",
            "retry_of",
            "created_at",
            "started_at",
            "finished_at",
            "heartbeat_at",
            "discovered",
            "processed",
            "failed",
            "report_id",
            "recovery_state",
            "error",
        )
    }


def _manager():
    key = str(settings.LOCAL_DB_PATH)
    with _manager_guard:
        if key not in _managers:
            _managers[key] = DirectoryManager(settings.LOCAL_DB_PATH)
        return _managers[key]


def _rules(payload):
    from searchify.core.scanner import DirectoryRules

    try:
        return DirectoryRules.from_dict(payload)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=422, detail="One or more directory rules are invalid."
        ) from None


class SearchResultDto(BaseModel):
    name: str
    path: str
    directory: str
    root_id: int
    extension: str
    size: int
    modified_at: str
    summary: str | None
    relevance: float | None
    evidence: str


class SearchResponseDto(BaseModel):
    mode: str
    query: str
    total: int
    results: list[SearchResultDto]


class OpenFileRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


@app.get("/api/v1/workspace")
def workspace():
    """Return local SQLite facts; cloud state is deliberately not inferred."""
    return sync_snapshot(settings.LOCAL_DB_PATH)


@app.get("/api/v1/health")
def health():
    """Return read-only, non-authenticated provider diagnostics."""
    return HealthService().snapshot(scan=False, offline=False, auth=False)


@app.get("/api/v1/ai/control-room", response_model=AIControlRoomDto)
def ai_control_room():
    """Return verified provider/model status and sanitized saved run history."""
    try:
        diagnostic = HealthService().snapshot(scan=False, offline=False, auth=False)
        return build_control_room(diagnostic)
    except Exception:  # noqa: BLE001 - sanitize diagnostics failures at the HTTP boundary.
        raise HTTPException(
            status_code=503, detail="AI diagnostics are temporarily unavailable."
        ) from None


@app.get("/api/v1/sync/overview", response_model=SyncOverviewDto)
def sync_overview():
    """Combine local journal facts with provider reachability, without cloud row claims."""
    try:
        local = sync_snapshot(settings.LOCAL_DB_PATH)
        manager = _sync_manager()
        active = manager.list(limit=100, offset=0)["jobs"]
        diagnostics = HealthService().snapshot(scan=False, offline=False, auth=False)
        supabase = (diagnostics.get("providers") or {}).get("supabase") or {}
        states = local.get("statuses") or {}
        reports, _ = load_reports(settings.REPORTS_DIR)
        successful = next(
            (
                report
                for _, report in reports
                if not report.get("dry_run")
                and not report.get("run_errors")
                and (report.get("counts") or {}).get("failed", 0) == 0
            ),
            None,
        )
        return {
            "checked_at": datetime.now().astimezone().isoformat(),
            "local_status": local.get("database", "unknown"),
            "local_records": local.get("indexed"),
            "directories": local.get("registered_roots"),
            "eligible_records": None,
            "last_indexed_at": local.get("last_indexed_at"),
            "recorded_completed": states.get("completed"),
            "pending": states.get("pending") if states else None,
            "failed": states.get("failed") if states else None,
            "active_jobs": sum(
                row.get("status") in {"queued", "processing"} for row in active
            ),
            "supabase_status": supabase.get("status", "unknown"),
            "remote_records": None,
            "remote_records_note": "Remote row totals are unavailable; this view does not run a cloud count query.",
            "last_successful_sync": successful.get("finished_at")
            if successful
            else None,
            "optional_local_first": True,
        }
    except Exception:  # noqa: BLE001 - sanitize provider and local database failures.
        raise HTTPException(
            status_code=503, detail="Sync status is temporarily unavailable."
        ) from None


@app.get("/api/v1/sync/jobs", response_model=SyncJobsDto)
def sync_jobs(
    status: str | None = Query(
        default=None, pattern="^(queued|processing|completed|failed|dry_run)$"
    ),
    q: str | None = Query(default=None, max_length=160),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
):
    try:
        result = _sync_manager().list(status, q.strip() if q else None, limit, offset)
        return {
            "jobs": [_public_sync_job(row) for row in result["jobs"]],
            "total": result["total"],
        }
    except Exception:  # noqa: BLE001 - return a stable, non-sensitive response for job query failures.
        raise HTTPException(
            status_code=503, detail="Sync jobs are temporarily unavailable."
        ) from None


@app.post("/api/v1/sync/jobs", response_model=SyncJobDto, status_code=202)
def start_sync_job(payload: SyncJobRequest):
    try:
        return _public_sync_job(_sync_manager().start(payload.root_id, payload.dry_run))
    except KeyError:
        raise HTTPException(
            status_code=404, detail="Registered directory was not found."
        ) from None
    except RegistryBusy:
        raise HTTPException(
            status_code=409, detail="Another sync or indexing operation is active."
        ) from None
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    except Exception:  # noqa: BLE001 - sanitize unexpected worker startup failures.
        raise HTTPException(
            status_code=503, detail="The sync job could not be started."
        ) from None


@app.get("/api/v1/sync/jobs/{job_id}", response_model=SyncJobDto)
def sync_job(job_id: str):
    if len(job_id) > 64 or not job_id.isalnum():
        raise HTTPException(status_code=404, detail="Sync job was not found.")
    row = _sync_manager().get(job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Sync job was not found.")
    return _public_sync_job(row)


@app.post(
    "/api/v1/sync/jobs/{job_id}/retry", response_model=SyncJobDto, status_code=202
)
def retry_sync_job(job_id: str):
    if len(job_id) > 64 or not job_id.isalnum():
        raise HTTPException(status_code=404, detail="Sync job was not found.")
    try:
        return _public_sync_job(_sync_manager().retry(job_id))
    except KeyError:
        raise HTTPException(status_code=404, detail="Sync job was not found.") from None
    except RegistryBusy:
        raise HTTPException(
            status_code=409, detail="Another sync or indexing operation is active."
        ) from None
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    except Exception:  # noqa: BLE001 - sanitize failures without exposing job or provider details.
        raise HTTPException(
            status_code=503, detail="The failed job could not be retried."
        ) from None


@app.get("/api/v1/activity", response_model=ActivityPageDto)
def activity(
    q: str | None = Query(default=None, max_length=160),
    status: str | None = Query(default=None, max_length=30),
    operation: str | None = Query(default=None, max_length=60),
    after: datetime | None = None,
    before: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
):
    """Return recorded web events, scan jobs, and validated saved sync reports."""
    try:
        sync_manager = _sync_manager()
        registered = {
            row["id"]: row["path"] for row in sync_manager.registry.directories()
        }
        events = []
        for row in sync_manager.events():
            events.append(
                {
                    "id": row["id"],
                    "operation": row["event_type"].replace("_", " ").title(),
                    "category": row["event_type"],
                    "occurred_at": row["occurred_at"],
                    "directory": registered.get(row["root_id"])
                    if row.get("root_id")
                    else None,
                    "root_id": row.get("root_id"),
                    "job_id": row.get("job_id"),
                    "status": row["status"],
                    "detail": row["detail"],
                    "source": "Browser activity journal",
                }
            )
        scan_rows = []
        if sync_manager.registry.path.is_file():
            with sync_manager.registry.connection() as conn:
                has_scan_jobs = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='web_scan_jobs'"
                ).fetchone()
                if has_scan_jobs:
                    scan_rows = [
                        dict(row)
                        for row in conn.execute(
                            "SELECT * FROM web_scan_jobs ORDER BY started_at DESC LIMIT 500"
                        )
                    ]
        for row in scan_rows:
            stamp = row.get("finished_at") or row.get("started_at")
            if not stamp:
                continue
            events.append(
                {
                    "id": f"scan-{row['id']}",
                    "operation": "Directory scan",
                    "category": "directory_scan",
                    "occurred_at": stamp,
                    "directory": row.get("directory"),
                    "root_id": row.get("root_id"),
                    "job_id": row.get("id"),
                    "status": row.get("status", "unknown"),
                    "detail": f"{row.get('processed', 0)} files processed · {row.get('failed', 0)} failed.",
                    "source": "Saved directory scan job",
                }
            )
        known_reports = {
            row.get("report_id")
            for row in sync_manager.list(limit=500, offset=0)["jobs"]
        }
        reports, _ = load_reports(settings.REPORTS_DIR)
        for report_index, (_, report) in enumerate(reports[:500], start=1):
            report_id = report.get("run_id")
            if report_id in known_reports:
                continue
            counts = report.get("counts")
            if not isinstance(counts, dict):
                continue
            processing = (
                report.get("processing")
                if isinstance(report.get("processing"), dict)
                else {}
            )
            finished = report.get("finished_at") or report.get("started_at")
            if not isinstance(finished, str):
                continue
            run_status = (
                "failed"
                if report.get("run_errors") or counts.get("failed", 0)
                else "dry_run"
                if report.get("dry_run")
                else "completed"
            )
            events.append(
                {
                    "id": f"saved-report-{report_index}",
                    "operation": "Synchronization run",
                    "category": "sync_run",
                    "occurred_at": finished,
                    "directory": None,
                    "root_id": None,
                    "job_id": None,
                    "status": run_status,
                    "detail": f"{counts.get('completed', 0)} files completed · {counts.get('failed', 0)} failed.",
                    "source": "Saved local sync report",
                }
            )
            for key, event_type, label in (
                ("summary_generated", "summary_generation", "Summaries generated"),
                ("embedding_generated", "embedding_generation", "Embeddings generated"),
            ):
                count = processing.get(key)
                if type(count) is int and count > 0:
                    events.append(
                        {
                            "id": f"saved-report-{report_index}-{event_type}",
                            "operation": label,
                            "category": event_type,
                            "occurred_at": finished,
                            "directory": None,
                            "root_id": None,
                            "job_id": None,
                            "status": "completed",
                            "detail": f"{count} generated during the recorded sync run.",
                            "source": "Saved local sync report",
                        }
                    )
        events.sort(key=lambda item: item["occurred_at"], reverse=True)
        query = (q or "").strip().casefold()
        start = (
            after.astimezone(timezone.utc)
            if after and after.tzinfo
            else after.replace(tzinfo=timezone.utc)
            if after
            else None
        )
        end = (
            before.astimezone(timezone.utc)
            if before and before.tzinfo
            else before.replace(tzinfo=timezone.utc)
            if before
            else None
        )
        filtered = []
        for item in events:
            if status and item["status"] != status:
                continue
            if operation and item["category"] != operation:
                continue
            searchable = " ".join(
                str(item.get(key) or "")
                for key in ("id", "job_id", "directory", "operation", "detail")
            ).casefold()
            if query and query not in searchable:
                continue
            try:
                stamp = datetime.fromisoformat(
                    item["occurred_at"].replace("Z", "+00:00")
                ).astimezone(timezone.utc)
            except (ValueError, AttributeError):
                continue
            if start and stamp < start or end and stamp > end:
                continue
            filtered.append(item)
        return {
            "events": filtered[offset : offset + limit],
            "total": len(filtered),
            "limit": limit,
            "offset": offset,
        }
    except Exception:  # noqa: BLE001 - sanitize event-store and database errors.
        raise HTTPException(
            status_code=503, detail="Activity history is temporarily unavailable."
        ) from None


@app.get("/api/v1/directories", response_model=list[DirectorySummary])
def directories():
    """List registered roots and their real inventory/configuration facts."""
    return _manager().snapshot()["directories"]


@app.get("/api/v1/directories/summary")
def directory_summary():
    return _manager().snapshot()


@app.get("/api/v1/directories/jobs", response_model=list[DirectoryJobDto])
def all_directory_jobs(limit: int = Query(default=100, ge=1, le=500)):
    return _manager().jobs(limit)


@app.get("/api/v1/directories/profiles")
def directory_profiles():
    from searchify.core.scanner import DirectoryRules

    return {
        name: DirectoryRules.preset(name).to_dict()
        for name in ("source", "android", "documents")
    }


@app.post("/api/v1/directories/pick")
def pick_directory():
    """Open the OS folder chooser and mint a short-lived one-use selection."""
    import os
    from pathlib import Path

    from searchify.core.directory_discovery import permitted
    from searchify.core.scanner import root_is_unredirected

    if sys.platform == "darwin":
        command = [
            "osascript",
            "-e",
            'POSIX path of (choose folder with prompt "Choose a folder for Searchify")',
        ]
    elif os.name == "nt":
        command = [
            sys.executable,
            "-c",
            "import tkinter as t; from tkinter import filedialog; r=t.Tk(); r.withdraw(); print(filedialog.askdirectory(mustexist=True))",
        ]
    else:
        raise HTTPException(
            status_code=501,
            detail="The native folder picker is not available on this system.",
        )
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=180, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        raise HTTPException(
            status_code=503, detail="The system folder picker could not be opened."
        ) from None
    if result.returncode != 0 or not result.stdout.strip():
        raise HTTPException(status_code=400, detail="Folder selection was cancelled.")
    path = Path(result.stdout.strip()).expanduser().resolve()
    if not path.is_dir() or not permitted(path) or not root_is_unredirected(path):
        raise HTTPException(
            status_code=422,
            detail="That folder is unavailable or protected by Searchify.",
        )
    selection_id = uuid.uuid4().hex
    with _selection_guard:
        _selections[selection_id] = (str(path), time.monotonic() + 300)
    return {"selection_id": selection_id, "path": str(path), "name": path.name}


@app.post("/api/v1/directories", status_code=201)
def register_directory(payload: DirectoryRegistration):
    """Register only a folder selected by the native picker; scanning is opt-in."""
    from pathlib import Path

    from searchify.core.directory_discovery import permitted
    from searchify.core.scanner import root_is_unredirected

    with _selection_guard:
        selection = _selections.pop(payload.selection_id, None)
    if (
        selection is None
        or selection[1] < time.monotonic()
        or selection[0] != str(Path(selection[0]).resolve())
    ):
        raise HTTPException(
            status_code=403, detail="Choose the folder again before registering it."
        )
    target = Path(selection[0])
    if not target.is_dir() or not permitted(target) or not root_is_unredirected(target):
        raise HTTPException(
            status_code=422,
            detail="The selected folder is no longer available or safe to register.",
        )
    manager = _manager()
    if any(row["path"] == str(target) for row in manager.registry.directories()):
        raise HTTPException(
            status_code=409, detail="This folder is already registered."
        )
    rules = _rules(payload.rules)
    try:
        with manager.registry.lock():
            root_id = manager.registry.register(target, rules)
    except Exception as error:  # noqa: BLE001 - fail closed and hide filesystem/provider exception details.
        from searchify.core.file_registry import RegistryBusy

        if isinstance(error, RegistryBusy):
            raise HTTPException(
                status_code=409, detail="Searchify is busy with another operation."
            ) from None
        raise HTTPException(
            status_code=422, detail="The selected folder could not be registered."
        ) from None
    _sync_manager().record_event(
        "directory_registered",
        "completed",
        "A directory was registered in the browser workspace.",
        root_id=root_id,
    )
    result = next(
        row for row in manager.snapshot()["directories"] if row["id"] == root_id
    )
    if payload.start_scan:
        result["scan_job"] = manager.start_scan(root_id)
    return result


@app.put("/api/v1/directories/{root_id}/rules")
def update_directory_rules(root_id: int, payload: DirectoryRulesRequest):
    from searchify.core.file_registry import RegistryBusy

    manager = _manager()
    try:
        manager.configure(root_id, _rules(payload.model_dump()))
    except KeyError:
        raise HTTPException(
            status_code=404, detail="Registered directory was not found."
        ) from None
    except RegistryBusy:
        raise HTTPException(
            status_code=409, detail="Searchify is busy with another operation."
        ) from None
    _sync_manager().record_event(
        "directory_rules_updated",
        "completed",
        "Directory indexing and sync rules were updated.",
        root_id=root_id,
    )
    return next(
        row for row in manager.snapshot()["directories"] if row["id"] == root_id
    )


@app.post(
    "/api/v1/directories/{root_id}/scan",
    status_code=202,
    response_model=DirectoryJobDto,
)
def start_directory_scan(root_id: int):
    from searchify.core.file_registry import RegistryBusy

    try:
        return _manager().start_scan(root_id)
    except KeyError:
        raise HTTPException(
            status_code=404, detail="Registered directory was not found."
        ) from None
    except RegistryBusy:
        raise HTTPException(
            status_code=409, detail="Another Searchify processing operation is active."
        ) from None


@app.get("/api/v1/directories/{root_id}/files", response_model=DirectoryFilesDto)
def directory_files(
    root_id: int,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=100000),
    sort: str = Query(default="name", pattern="^(name|modified|indexed)$"),
    extension: str | None = Query(default=None, max_length=13),
):
    manager = _manager()
    try:
        files = manager.files(root_id, limit, offset, sort, extension)
    except KeyError:
        raise HTTPException(
            status_code=404, detail="Registered directory was not found."
        ) from None
    with manager.registry.connection() as conn:
        if extension:
            total = conn.execute(
                "SELECT count(*) FROM files WHERE root_id=? AND extension=?",
                (root_id, extension),
            ).fetchone()[0]
        else:
            total = conn.execute(
                "SELECT count(*) FROM files WHERE root_id=?", (root_id,)
            ).fetchone()[0]
    return {"files": files, "total": total}


@app.get("/api/v1/directories/{root_id}/jobs", response_model=list[DirectoryJobDto])
def directory_jobs(root_id: int, limit: int = Query(default=30, ge=1, le=100)):
    try:
        _manager()._directory(root_id)
    except KeyError:
        raise HTTPException(
            status_code=404, detail="Registered directory was not found."
        ) from None
    return _manager().jobs(limit, root_id)


@app.delete("/api/v1/directories/{root_id}", status_code=204)
def remove_directory(root_id: int):
    from searchify.core.file_registry import RegistryBusy

    try:
        _manager().remove(root_id)
    except KeyError:
        raise HTTPException(
            status_code=404, detail="Registered directory was not found."
        ) from None
    except RegistryBusy:
        raise HTTPException(
            status_code=409, detail="Searchify is busy with another operation."
        ) from None
    _sync_manager().record_event(
        "directory_removed",
        "completed",
        "A directory registration was removed; source files remain on disk.",
        root_id=root_id,
    )


@app.get("/api/v1/search", response_model=SearchResponseDto)
def search(
    q: str = Query(min_length=1, max_length=500),
    mode: str = Query(default="lexical", pattern="^(lexical|semantic)$"),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    directory: int | None = Query(default=None, ge=1),
    extension: str | None = Query(default=None, max_length=13),
    modified_after: datetime | None = None,
    max_size: int | None = Query(default=None, ge=0),
    sort: str = Query(default="relevance", pattern="^(relevance|name|modified)$"),
):
    """Search existing local or semantic services; never opens source contents."""
    try:
        return search_workspace(
            q,
            mode=mode,
            limit=limit,
            offset=offset,
            root_id=directory,
            extension=extension,
            modified_after=modified_after.isoformat() if modified_after else None,
            max_size=max_size,
            sort=sort,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    except Exception:  # noqa: BLE001 - sanitize provider and index errors at the HTTP boundary.
        raise HTTPException(
            status_code=503, detail="Search is temporarily unavailable."
        ) from None


@app.post("/api/v1/open")
def open_file(payload: OpenFileRequest):
    """Ask the local OS to open an indexed file after rechecking its scope."""
    raw_path = payload.path
    from searchify.core.directory_discovery import permitted
    from searchify.core.file_registry import FileRegistry
    from searchify.core.scanner import PROTECTED, PROTECTED_DIRS, matches

    registry = FileRegistry(settings.LOCAL_DB_PATH)
    target = Path(raw_path).expanduser()
    indexed = registry.metadata().get(str(target.absolute()))
    if (
        indexed is None
        or not permitted(target)
        or target.is_symlink()
        or not target.is_file()
    ):
        raise HTTPException(status_code=404, detail="Indexed file is unavailable.")
    root = next(
        (row for row in registry.directories() if row["id"] == indexed["root_id"]), None
    )
    if root is None:
        raise HTTPException(status_code=404, detail="Indexed file is unavailable.")
    root_path = Path(root["path"]).expanduser().resolve()
    try:
        resolved = target.resolve()
        relative = resolved.relative_to(root_path)
        rule = registry.rules(root["id"])
        stat = target.stat()
        if (
            stat.st_size != indexed.get("size")
            or stat.st_mtime_ns != indexed.get("mtime_ns")
            or not matches(relative.as_posix(), rule.include)
            or matches(relative.as_posix(), rule.exclude)
            or matches(target.name, PROTECTED)
            or any(part in PROTECTED_DIRS for part in relative.parts)
        ):
            raise ValueError
    except (OSError, ValueError):
        raise HTTPException(
            status_code=409, detail="File changed or no longer matches directory rules."
        ) from None
    try:
        if sys.platform == "darwin":
            subprocess.Popen(
                ["open", "--", str(resolved)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif os.name == "nt":
            os.startfile(str(resolved))
        else:
            subprocess.Popen(
                ["xdg-open", str(resolved)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    except OSError:
        raise HTTPException(
            status_code=503, detail="The local file could not be opened."
        ) from None
    return {"opened": True}


def main():
    """Run the local API on loopback only."""
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8765, access_log=False)


if __name__ == "__main__":
    main()
