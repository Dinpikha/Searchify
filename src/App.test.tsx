import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { api, type AIControlRoom, type SyncOverview } from './api'
import { defaultPreferences, saveAppPreferences } from './appPreferences'

vi.mock('./CoreVisual', () => ({ default: () => null }))
vi.mock('./AICoreVisual', () => ({ default: () => null }))

const control = {
  checked_at: null, local_database: 'available', ai_policy: 'local-only',
  runtime: { provider: 'Ollama', state: 'offline', base_url: null, available_models: [], status_note: 'Unavailable.' },
  models: [], vector_store: { provider: 'Supabase', state: 'not_configured', api_status: 'unknown', dimensions: 768, similarity: 'cosine', index: 'HNSW', schema_source: 'migration', schema_live_verified: false, extension_live_verified: false, last_successful_sync: null, vector_count: null, status_note: 'Not configured.' },
  pipeline: [], activity: [], activity_note: 'No activity.', invalid_report_count: 0,
  workspace: { indexed_files: 0, processing_now: 0, last_sync: null },
} as AIControlRoom
const sync = { checked_at: new Date().toISOString(), local_status: 'available', local_records: 0, directories: 0, eligible_records: 0, last_indexed_at: null, recorded_completed: 0, pending: 0, failed: 0, active_jobs: 0, supabase_status: 'not configured', remote_records: null, remote_records_note: 'Unavailable', last_successful_sync: null, optional_local_first: true } as SyncOverview

describe('Searchify app navigation', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.spyOn(api, 'workspace').mockResolvedValue({ indexed: 0, registered_roots: 0, statuses: {} })
    vi.spyOn(api, 'health').mockResolvedValue({})
    vi.spyOn(api, 'directories').mockResolvedValue([])
    vi.spyOn(api, 'directoryJobsAll').mockResolvedValue([])
    vi.spyOn(api, 'aiControlRoom').mockResolvedValue(control)
    vi.spyOn(api, 'syncOverview').mockResolvedValue(sync)
    vi.spyOn(api, 'syncJobs').mockResolvedValue({ jobs: [], total: 0 })
    vi.spyOn(api, 'activity').mockResolvedValue({ events: [], total: 0, limit: 30, offset: 0 })
  })

  it('opens the configured landing page and navigates between workspace sections', async () => {
    const user = userEvent.setup()
    saveAppPreferences({ ...defaultPreferences, landingPage: 'Learn' })
    render(<App />)
    expect(await screen.findByRole('heading', { name: /Learn Searchify/ })).toBeInTheDocument()
    const sections = ['Overview', 'Explore', 'Directories', 'AI Control Room', 'Sync center', 'Activity', 'Settings', 'Learn']
    for (const section of sections) {
      await user.click(within(document.querySelector('.sidebar nav')!).getByRole('button', { name: section }))
      await waitFor(() => expect(document.querySelector('.breadcrumb strong')).toHaveTextContent(section))
    }
  })

  it('routes the global help control to the learning centre', async () => {
    const user = userEvent.setup()
    render(<App />)
    await user.click(screen.getByRole('button', { name: 'Help and tutorials' }))
    expect(await screen.findByRole('heading', { name: /Learn Searchify/ })).toBeInTheDocument()
  })
})
