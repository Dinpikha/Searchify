import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import Explore from './Explore'
import { api } from './api'

vi.mock('./api', () => ({
  api: {
    directories: vi.fn(),
    search: vi.fn(),
    openFile: vi.fn(),
  },
}))

const sample = {
  name: 'face_model.py', path: '/registered/project/face_model.py', directory: '/registered/project',
  root_id: 1, extension: '.py', size: 1200, modified_at: '2026-02-01T10:00:00+00:00',
  summary: 'Face recognition model utilities.', relevance: 0.83, evidence: 'semantic' as const,
}

describe('Explore file discovery', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.mocked(api.directories).mockResolvedValue([{ id: 1, path: '/registered/project', name: 'project', files: 4, rules: { include: ['*'], exclude: [], extensions: ['.py'], max_size: 2097152, sync_enabled: true, profile: 'source', ai: 'inherit' }, last_scan: null, scan_status: 'idle', available: true }])
    vi.mocked(api.search).mockResolvedValue({ mode: 'lexical', query: 'face model', total: 1, results: [sample] })
    vi.mocked(api.openFile).mockResolvedValue()
  })

  it('runs lexical search and displays returned indexed metadata', async () => {
    const user = userEvent.setup()
    render(<Explore />)
    await user.type(screen.getByRole('textbox', { name: /search indexed files/i }), 'face model')
    await user.click(screen.getByRole('button', { name: 'Search files' }))
    expect(await screen.findByText('face_model.py')).toBeInTheDocument()
    expect(screen.getByText('Face recognition model utilities.')).toBeInTheDocument()
    expect(api.search).toHaveBeenCalledOnce()
    expect(vi.mocked(api.search).mock.calls[0][0].get('mode')).toBe('lexical')
  })

  it('sends selected semantic mode and combined directory and extension filters', async () => {
    const user = userEvent.setup()
    render(<Explore />)
    await user.click(screen.getByRole('button', { name: /ai semantic search find files based on their meaning and context/i }))
    await user.selectOptions(screen.getByLabelText('Filter by directory'), '1')
    await user.selectOptions(screen.getByLabelText('Filter by file type'), '.py')
    await user.click(screen.getByRole('button', { name: /more filters/i }))
    await user.selectOptions(screen.getByLabelText('Maximum file size'), '1048576')
    await user.type(screen.getByRole('textbox', { name: /search indexed files/i }), 'face recognition')
    await user.click(screen.getByRole('button', { name: 'Search files' }))
    await screen.findByText('face_model.py')
    const params = vi.mocked(api.search).mock.calls[0][0]
    expect(params.get('mode')).toBe('semantic')
    expect(params.get('directory')).toBe('1')
    expect(params.get('extension')).toBe('.py')
    expect(params.get('max_size')).toBe('1048576')
  })

  it('shows an honest empty state for no matches', async () => {
    vi.mocked(api.search).mockResolvedValue({ mode: 'lexical', query: 'unknown', total: 0, results: [] })
    render(<Explore initialQuery="unknown" />)
    fireEvent.submit(screen.getByRole('textbox', { name: /search indexed files/i }).closest('form')!)
    expect(await screen.findByText('No matching files found.')).toBeInTheDocument()
  })

  it('persists private browser history and can replay a query', async () => {
    const user = userEvent.setup()
    render(<Explore />)
    await user.type(screen.getByRole('textbox', { name: /search indexed files/i }), 'face model')
    await user.click(screen.getByRole('button', { name: 'Search files' }))
    await screen.findByText('face_model.py')
    expect(JSON.parse(localStorage.getItem('searchify.explore.history.v1')!)[0].query).toBe('face model')
    await user.click(screen.getByRole('button', { name: /face model/i }))
    await waitFor(() => expect(api.search).toHaveBeenCalledTimes(2))
  })

  it('selects a result, opens details and reports a safe preview-open failure', async () => {
    const user = userEvent.setup()
    vi.mocked(api.openFile).mockRejectedValue(new Error('File changed or no longer matches directory rules.'))
    render(<Explore />)
    await user.type(screen.getByRole('textbox', { name: /search indexed files/i }), 'face model')
    await user.click(screen.getByRole('button', { name: 'Search files' }))
    await user.click(await screen.findByRole('button', { name: /face_model.py/i }))
    expect(await screen.findByText('File details')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /open file/i }))
    expect(await screen.findByText(/file changed or no longer matches/i)).toBeInTheDocument()
  })

  it('reports backend disconnection and rejects blank query submission', async () => {
    const user = userEvent.setup()
    vi.mocked(api.search).mockRejectedValue(new Error('Failed to fetch'))
    render(<Explore />)
    await user.click(screen.getByRole('button', { name: 'Search files' }))
    expect(await screen.findByText(/enter a filename or describe/i)).toBeInTheDocument()
    await user.type(screen.getByRole('textbox', { name: /search indexed files/i }), 'face model')
    await user.click(screen.getByRole('button', { name: 'Search files' }))
    expect(await screen.findByText('Search is unavailable')).toBeInTheDocument()
  })
})
