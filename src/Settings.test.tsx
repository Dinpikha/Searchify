import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import Settings from './Settings'
import { api, type AIControlRoom, type SyncOverview } from './api'
import { readAppPreferences } from './appPreferences'

const control = {
  checked_at: new Date().toISOString(), local_database: 'available', ai_policy: 'local-only',
  runtime: { provider: 'Ollama', state: 'online', base_url: 'http://127.0.0.1:11434', available_models: ['summary-x'], status_note: 'Health verified.' },
  models: [
    { role: 'summarization', label: 'Summarization', model: 'summary-x', provider: 'Ollama', state: 'online', purpose: 'Summaries.', detail: 'Test fixture.' },
    { role: 'embeddings', label: 'Embeddings', model: 'embed-x', provider: 'Ollama', state: 'offline', purpose: 'Vectors.', detail: 'Test fixture.', dimensions: 768 },
    { role: 'routing', label: 'Router', model: 'route-x', provider: 'Ollama', state: 'missing', purpose: 'Routes.', detail: 'Test fixture.' },
  ],
  vector_store: { provider: 'Supabase', state: 'not_configured', api_status: 'unknown', dimensions: 768, similarity: 'cosine', index: 'HNSW', schema_source: 'migration', schema_live_verified: false, extension_live_verified: false, last_successful_sync: null, vector_count: null, status_note: 'Not configured.' },
  pipeline: [], activity: [], activity_note: 'No saved activity.', invalid_report_count: 0,
  workspace: { indexed_files: 0, processing_now: 0, last_sync: null },
} as AIControlRoom
const sync = { checked_at: new Date().toISOString(), local_status: 'available', local_records: 12, directories: 2, eligible_records: 10, last_indexed_at: null, recorded_completed: 0, pending: 0, failed: 0, active_jobs: 0, supabase_status: 'available', remote_records: null, remote_records_note: 'Unavailable', last_successful_sync: null, optional_local_first: true } as SyncOverview

describe('Settings & Preferences', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.spyOn(api, 'aiControlRoom').mockResolvedValue(control)
    vi.spyOn(api, 'syncOverview').mockResolvedValue(sync)
  })

  it('persists search and appearance preferences and can cancel staged changes', async () => {
    const user = userEvent.setup()
    render(<Settings onNavigate={vi.fn()} />)
    await user.selectOptions(screen.getByLabelText(/Default search mode/), 'semantic')
    await user.selectOptions(screen.getByLabelText(/Results per page/), '50')
    await user.click(screen.getByRole('button', { name: /Save preferences/ }))
    expect(readAppPreferences()).toMatchObject({ searchMode: 'semantic', resultsPerPage: 50 })
    await user.selectOptions(screen.getByLabelText(/Default landing page/), 'Explore')
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.getByLabelText(/Default landing page/)).toHaveValue('Overview')
  })

  it('shows live model and cloud diagnostics as read-only values', async () => {
    render(<Settings onNavigate={vi.fn()} />)
    expect(await screen.findByText('embed-x')).toBeInTheDocument()
    expect(screen.getByText('Model missing')).toBeInTheDocument()
    expect(screen.getByText('Available', { selector: 'b' })).toBeInTheDocument()
    expect(screen.getByText(/Model edits are not exposed/)).toBeInTheDocument()
  })

  it('validates extension defaults and links to live application sections', async () => {
    const user = userEvent.setup()
    const onNavigate = vi.fn()
    render(<Settings onNavigate={onNavigate} />)
    const extensions = screen.getByLabelText(/Extensions to include by default/)
    await user.clear(extensions)
    await user.type(extensions, 'not-an-extension')
    await user.click(screen.getByRole('button', { name: /Save preferences/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/Use file extensions/)
    fireEvent.click(screen.getByRole('button', { name: /Open AI Control Room/ }))
    expect(onNavigate).toHaveBeenCalledWith('AI Control Room')
  })
})
