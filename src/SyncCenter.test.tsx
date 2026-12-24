import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import SyncCenter from './SyncCenter'
import { api, type RegisteredDirectory, type SyncJob, type SyncOverview } from './api'

vi.mock('./api', () => ({ api: { syncOverview: vi.fn(), syncJobs: vi.fn(), directories: vi.fn(), startSync: vi.fn(), retrySync: vi.fn() } }))

const overview: SyncOverview = { checked_at: '2026-12-21T10:00:00Z', local_status: 'available', local_records: 24, directories: 2, eligible_records: null, last_indexed_at: null, recorded_completed: 14, pending: 5, failed: 2, active_jobs: 0, supabase_status: 'available', remote_records: null, remote_records_note: 'Remote count unavailable.', last_successful_sync: null, optional_local_first: true }
const directory: RegisteredDirectory = { id: 3, path: '/workspace/notes', name: 'notes', files: 24, rules: { include: ['*'], exclude: [], extensions: ['.md'], max_size: 1000, sync_enabled: true, profile: 'documents', ai: 'inherit' }, last_scan: null, scan_status: 'idle', available: true }
const job: SyncJob = { id: 'abc123456789ef', root_id: 3, directory: '/workspace/notes', status: 'failed', dry_run: false, retry_failed: false, retry_of: null, created_at: '2026-12-20T10:00:00Z', started_at: '2026-12-20T10:00:01Z', finished_at: '2026-12-20T10:00:05Z', heartbeat_at: null, discovered: 3, processed: 3, failed: 1, report_id: null, recovery_state: null, error: 'Sync needs attention.' }

describe('Sync Center', () => {
  beforeEach(() => {
    vi.mocked(api.syncOverview).mockResolvedValue(overview)
    vi.mocked(api.syncJobs).mockResolvedValue({ jobs: [job], total: 1 })
    vi.mocked(api.directories).mockResolvedValue([directory])
    vi.mocked(api.startSync).mockResolvedValue({ ...job, status: 'queued', dry_run: true })
  })

  it('shows honest local, remote and eligibility counts with actual jobs', async () => {
    render(<SyncCenter />)
    expect(await screen.findByRole('heading', { name: /Your data, in sync/i })).toBeInTheDocument()
    expect(screen.getByText('Eligible records')).toBeInTheDocument()
    expect(screen.getAllByText('Unavailable').length).toBeGreaterThan(0)
    expect(screen.getByText('/workspace/notes')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'abc123456789' }))
    expect(screen.getByRole('dialog')).toHaveTextContent('Sync needs attention.')
  })

  it('explains and confirms an explicit sync before starting it', async () => {
    const user = userEvent.setup()
    render(<SyncCenter />)
    await user.click(await screen.findByRole('button', { name: /Sync now/i }))
    expect(screen.getByRole('dialog')).toHaveTextContent('Original file bodies are not stored in Supabase')
    await user.click(screen.getByRole('button', { name: 'Start sync' }))
    await waitFor(() => expect(api.startSync).toHaveBeenCalledWith(null, false))
  })

  it('runs preview through dry-run and never labels it as a remote sync', async () => {
    const user = userEvent.setup()
    render(<SyncCenter />)
    await user.click(await screen.findByRole('button', { name: /Preview first/i }))
    expect(screen.getByRole('dialog')).toHaveTextContent('remote writes')
    await user.click(screen.getByRole('button', { name: 'Run preview' }))
    await waitFor(() => expect(api.startSync).toHaveBeenCalledWith(null, true))
  })
})
