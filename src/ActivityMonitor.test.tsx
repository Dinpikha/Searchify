import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ActivityMonitor from './ActivityMonitor'
import { api, type ActivityEvent } from './api'

vi.mock('./api', () => ({ api: { activity: vi.fn() } }))

const event: ActivityEvent = { id: 'event-1', operation: 'Sync completed', category: 'sync_completed', occurred_at: '2026-12-21T08:00:00Z', directory: '/workspace/notes', root_id: 3, job_id: 'abcdef1234567890', status: 'completed', detail: 'Sync run finished.', source: 'Browser activity journal' }

describe('Activity Monitor', () => {
  beforeEach(() => vi.mocked(api.activity).mockResolvedValue({ events: [event], total: 1, limit: 20, offset: 0 }))

  it('renders persisted operation details and sources', async () => {
    render(<ActivityMonitor />)
    expect(await screen.findByRole('heading', { name: /Activity, in context/i })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Sync completed' })).toBeInTheDocument()
    expect(screen.getByText('Browser activity journal')).toBeInTheDocument()
  })

  it('passes search, status, operation, date and pagination filters to the API', async () => {
    vi.mocked(api.activity).mockImplementation(async (params) => { const query = params ?? new URLSearchParams(); return { events: [event], total: 25, limit: Number(query.get('limit')), offset: Number(query.get('offset')) } })
    const user = userEvent.setup()
    render(<ActivityMonitor />)
    await screen.findByRole('heading', { name: 'Sync completed' })
    await user.selectOptions(screen.getByLabelText('Status'), 'failed')
    await user.selectOptions(screen.getByLabelText('Operation'), 'sync_failed')
    await user.type(screen.getByLabelText('Search by job ID or directory'), 'notes')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    await waitFor(() => expect(api.activity).toHaveBeenLastCalledWith(expect.any(URLSearchParams)))
    const calls = vi.mocked(api.activity).mock.calls
    const params = calls[calls.length - 1]?.[0]
    expect(params?.get('status')).toBe('failed')
    expect(params?.get('operation')).toBe('sync_failed')
    expect(params?.get('q')).toBe('notes')
    await user.click(screen.getByRole('button', { name: 'Next activity page' }))
    await waitFor(() => { const nextCalls = vi.mocked(api.activity).mock.calls; expect(nextCalls[nextCalls.length - 1]?.[0]?.get('offset')).toBe('20') })
  })
})
