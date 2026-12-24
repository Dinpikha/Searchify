import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import Directories from './Directories'
import { api, type DirectoryRules, type RegisteredDirectory } from './api'

vi.mock('./api', () => ({ api: {
  directories: vi.fn(), directoryJobsAll: vi.fn(), directoryProfiles: vi.fn(), pickDirectory: vi.fn(),
  registerDirectory: vi.fn(), updateDirectoryRules: vi.fn(), scanDirectory: vi.fn(), directoryJobs: vi.fn(),
  directoryFiles: vi.fn(), removeDirectory: vi.fn(),
} }))

const rules: DirectoryRules = { include: ['*'], exclude: ['.git/**'], extensions: ['.md', '.txt'], max_size: 2097152, sync_enabled: true, profile: 'documents', ai: 'inherit' }
const root: RegisteredDirectory = { id: 7, path: '/Users/test/Notes', name: 'Notes', files: 3, rules, last_scan: '2026-12-18T10:00:00Z', scan_status: 'completed', available: true }
const file = { path: `${root.path}/ideas.md`, name: 'ideas.md', extension: '.md', size: 820, indexed_at: '2026-12-18T10:00:00Z', modified_at: '2026-12-17T10:00:00Z', status: 'pending' }

describe('Directory Manager', () => {
  beforeEach(() => {
    vi.mocked(api.directories).mockResolvedValue([root])
    vi.mocked(api.directoryJobsAll).mockResolvedValue([])
    vi.mocked(api.directoryProfiles).mockResolvedValue({ source: rules, android: { ...rules, profile: 'android' }, documents: rules })
    vi.mocked(api.pickDirectory).mockResolvedValue({ selection_id: 'a'.repeat(32), path: root.path, name: root.name })
    vi.mocked(api.registerDirectory).mockResolvedValue(root)
    vi.mocked(api.updateDirectoryRules).mockResolvedValue(root)
    vi.mocked(api.scanDirectory).mockResolvedValue({ id: 'job-1', root_id: root.id, directory: root.path, status: 'pending', discovered: 0, processed: 0, failed: 0, started_at: new Date().toISOString(), finished_at: null, error: null })
    vi.mocked(api.directoryJobs).mockResolvedValue([])
    vi.mocked(api.directoryFiles).mockResolvedValue({ files: [file], total: 3 })
    vi.mocked(api.removeDirectory).mockResolvedValue()
  })

  it('shows registered folders and opens indexed file details', async () => {
    const user = userEvent.setup()
    render(<Directories />)
    expect(await screen.findByText('Your directories')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Open directory Notes' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Open directory Notes' }))
    expect(await screen.findByText('ideas.md')).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: /Indexed files/ })).toBeInTheDocument()
    expect(api.directoryFiles).toHaveBeenCalledWith(7, expect.any(URLSearchParams))
  })

  it('registers a selected folder without starting a scan by default', async () => {
    const user = userEvent.setup()
    render(<Directories />)
    await user.click(await screen.findByRole('button', { name: 'Add directory' }))
    expect(await screen.findByText('Review your folder')).toBeInTheDocument()
    expect(within(screen.getByRole('dialog')).getByText(root.path)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Register directory' }))
    await waitFor(() => expect(api.registerDirectory).toHaveBeenCalledWith('a'.repeat(32), rules, false))
  })

  it('starts a scan only after the explicit scan action', async () => {
    const user = userEvent.setup()
    render(<Directories />)
    await user.click(await screen.findByRole('button', { name: 'Scan Notes' }))
    expect(api.scanDirectory).toHaveBeenCalledWith(7)
  })

  it('requires a second explicit action before removing a registration', async () => {
    const user = userEvent.setup()
    render(<Directories />)
    await user.click(await screen.findByRole('button', { name: 'Open directory Notes' }))
    await user.click(screen.getByRole('button', { name: 'Remove directory registration' }))
    expect(await screen.findByText('Remove this directory?')).toBeInTheDocument()
    expect(screen.getByText(/original files on disk are preserved/i)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Remove registration' }))
    expect(api.removeDirectory).toHaveBeenCalledWith(7)
  })

  it('reports native folder picker failures without pretending registration succeeded', async () => {
    vi.mocked(api.pickDirectory).mockRejectedValue(new Error('The native folder picker is not available on this system.'))
    render(<Directories />)
    fireEvent.click(await screen.findByRole('button', { name: 'Add directory' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The native folder picker is not available on this system.')
    expect(api.registerDirectory).not.toHaveBeenCalled()
  })
})
