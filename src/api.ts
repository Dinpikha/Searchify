export type WorkspaceSnapshot = {
  database?: string
  indexed?: number | null
  registered_roots?: number | null
  statuses?: Record<string, number> | null
  last_indexed_at?: string | null
  failure_categories?: Record<string, number>
  records?: Array<Record<string, unknown>> | null
}

export type HealthSnapshot = Record<string, unknown>
export type SearchMode = 'lexical' | 'semantic'
export type SearchResult = {
  name: string
  path: string
  directory: string
  root_id: number
  extension: string
  size: number
  modified_at: string
  summary: string | null
  relevance: number | null
  evidence: SearchMode
}
export type SearchResponse = { mode: SearchMode; query: string; total: number; results: SearchResult[] }
export type DirectoryRules = { include: string[]; exclude: string[]; extensions: string[]; max_size: number; sync_enabled: boolean; profile: string; ai: 'inherit' | 'local-only' }
export type RegisteredDirectory = { id: number; path: string; name: string; files: number; rules: DirectoryRules; last_scan: string | null; scan_status: string; available: boolean }
export type DirectoryJob = { id: string; root_id: number; directory: string; status: 'pending' | 'processing' | 'completed' | 'failed'; discovered: number; processed: number; failed: number; started_at: string; finished_at: string | null; error: string | null }
export type DirectoryFile = { path: string; name: string; extension: string; size: number; indexed_at: string; modified_at: string; status: string }
export type AIModelStatus = { role: string; label: string; model: string; provider: string; state: 'online' | 'offline' | 'missing' | 'not_configured' | 'unknown'; purpose: string; detail: string; dimensions?: number; routes?: string[] }
export type AIPipelineStage = { id: string; label: string; kind: string; module: string; purpose: string; health: string; model?: string; activity?: number | string | null; detail: string }
export type AIActivity = { id: string; operation: string; started_at: string | null; finished_at: string | null; duration_seconds: number | null; status: 'completed' | 'failed' | 'dry_run'; completed_files: number; failed_files: number; summaries_generated: number; summaries_reused: number; embeddings_generated: number; embeddings_reused: number }
export type AIControlRoom = { checked_at: string | null; local_database: string; ai_policy: string; runtime: { provider: string; state: string; base_url: string | null; available_models: string[]; status_note: string }; models: AIModelStatus[]; vector_store: { provider: string; state: string; api_status: string; dimensions: number; similarity: string; index: string; schema_source: string; schema_live_verified: boolean; extension_live_verified: boolean; last_successful_sync: string | null; vector_count: number | null; status_note: string }; pipeline: AIPipelineStage[]; activity: AIActivity[]; activity_note: string; invalid_report_count: number; workspace: { indexed_files: number | null; processing_now: number | null; last_sync: string | null } }
export type SyncJob = { id: string; root_id: number | null; directory: string; status: 'queued' | 'processing' | 'completed' | 'failed' | 'dry_run'; dry_run: boolean; retry_failed: boolean; retry_of: string | null; created_at: string; started_at: string | null; finished_at: string | null; heartbeat_at: string | null; discovered: number; processed: number; failed: number; report_id: string | null; recovery_state: string | null; error: string | null }
export type SyncOverview = { checked_at: string; local_status: string; local_records: number | null; directories: number | null; eligible_records: number | null; last_indexed_at: string | null; recorded_completed: number | null; pending: number | null; failed: number | null; active_jobs: number; supabase_status: string; remote_records: number | null; remote_records_note: string; last_successful_sync: string | null; optional_local_first: boolean }
export type ActivityEvent = { id: string; operation: string; category: string; occurred_at: string; directory: string | null; root_id: number | null; job_id: string | null; status: string; detail: string; source: string }
export type ActivityPage = { events: ActivityEvent[]; total: number; limit: number; offset: number }

const base = import.meta.env.VITE_SEARCHIFY_API ?? 'http://127.0.0.1:8765'

async function get<T>(path: string): Promise<T> {
  const response = await fetch(`${base}${path}`, { headers: { Accept: 'application/json' } })
  if (!response.ok) {
    const payload = await response.json().catch(() => ({})) as { detail?: string }
    throw new Error(payload.detail ?? `Searchify API returned ${response.status}`)
  }
  return response.json() as Promise<T>
}

async function send<T>(path: string, method: string, body?: unknown): Promise<T> {
  const response = await fetch(`${base}${path}`, { method, headers: { Accept: 'application/json', ...(body ? { 'Content-Type': 'application/json' } : {}) }, ...(body ? { body: JSON.stringify(body) } : {}) })
  if (!response.ok) {
    const payload = await response.json().catch(() => ({})) as { detail?: string }
    throw new Error(payload.detail ?? `Searchify API returned ${response.status}`)
  }
  return response.status === 204 ? undefined as T : response.json() as Promise<T>
}

export const api = {
  workspace: () => get<WorkspaceSnapshot>('/api/v1/workspace'),
  health: () => get<HealthSnapshot>('/api/v1/health'),
  aiControlRoom: () => get<AIControlRoom>('/api/v1/ai/control-room'),
  syncOverview: () => get<SyncOverview>('/api/v1/sync/overview'),
  syncJobs: (params = new URLSearchParams()) => get<{ jobs: SyncJob[]; total: number }>(`/api/v1/sync/jobs?${params.toString()}`),
  startSync: (root_id: number | null, dry_run: boolean) => send<SyncJob>('/api/v1/sync/jobs', 'POST', { root_id, dry_run }),
  retrySync: (job_id: string) => send<SyncJob>(`/api/v1/sync/jobs/${encodeURIComponent(job_id)}/retry`, 'POST'),
  activity: (params = new URLSearchParams()) => get<ActivityPage>(`/api/v1/activity?${params.toString()}`),
  directories: () => get<RegisteredDirectory[]>('/api/v1/directories'),
  directoryProfiles: () => get<Record<string, DirectoryRules>>('/api/v1/directories/profiles'),
  pickDirectory: () => send<{ selection_id: string; path: string; name: string }>('/api/v1/directories/pick', 'POST'),
  registerDirectory: (selection_id: string, rules: DirectoryRules, start_scan: boolean) => send<RegisteredDirectory & { scan_job?: DirectoryJob }>('/api/v1/directories', 'POST', { selection_id, rules, start_scan }),
  updateDirectoryRules: (id: number, rules: DirectoryRules) => send<RegisteredDirectory>(`/api/v1/directories/${id}/rules`, 'PUT', rules),
  scanDirectory: (id: number) => send<DirectoryJob>(`/api/v1/directories/${id}/scan`, 'POST'),
  directoryJobs: (id: number) => get<DirectoryJob[]>(`/api/v1/directories/${id}/jobs`),
  directoryJobsAll: () => get<DirectoryJob[]>('/api/v1/directories/jobs'),
  directoryFiles: (id: number, params = new URLSearchParams()) => get<{ files: DirectoryFile[]; total: number }>(`/api/v1/directories/${id}/files?${params}`),
  removeDirectory: (id: number) => send<void>(`/api/v1/directories/${id}`, 'DELETE'),
  search: (params: URLSearchParams) => get<SearchResponse>(`/api/v1/search?${params.toString()}`),
  openFile: async (path: string) => {
    const response = await fetch(`${base}/api/v1/open`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path }) })
    const payload = await response.json().catch(() => ({})) as { detail?: string }
    if (!response.ok) throw new Error(payload.detail ?? `Unable to open file (${response.status})`)
  },
}
