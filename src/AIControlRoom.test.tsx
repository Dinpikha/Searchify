import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import AIControlRoom from './AIControlRoom'
import { api, type AIControlRoom as Snapshot } from './api'

vi.mock('./api', () => ({ api: { aiControlRoom: vi.fn() } }))
vi.mock('./AICoreVisual', () => ({ default: ({ state }: { state: string }) => <div data-testid="ai-core" data-state={state} /> }))

const data: Snapshot = {
  checked_at: '2026-12-21T10:00:00Z', local_database: 'available', ai_policy: 'local-only / fail closed',
  runtime: { provider: 'Ollama', state: 'offline', base_url: 'http://localhost:11434', available_models: [], status_note: 'Ollama did not respond.' },
  models: [
    { role: 'summarization', label: 'Summarization', model: 'qwen2.5-coder:7b', provider: 'Ollama', state: 'offline', purpose: 'Creates a concise summary.', detail: 'Local-only by default.' },
    { role: 'embeddings', label: 'Embeddings', model: 'embeddinggemma-2:270m', provider: 'Ollama', state: 'offline', dimensions: 768, purpose: 'Creates vectors.', detail: 'Local query embeddings.' },
    { role: 'routing', label: 'Request router', model: 'qwen2.5:0.5b', provider: 'Ollama', state: 'offline', purpose: 'Selects workflows.', detail: 'The router selects a workflow only; it does not approve actions or fill command arguments.', routes: ['search', 'sync'] },
  ],
  vector_store: { provider: 'Supabase PostgreSQL + pgvector', state: 'online', api_status: 'available', dimensions: 768, similarity: 'Cosine similarity', index: 'HNSW', schema_source: 'Repository migration definitions', schema_live_verified: false, extension_live_verified: false, last_successful_sync: null, vector_count: null, status_note: 'API reachable; RPC not probed.' },
  pipeline: [
    { id: 'discovery', label: 'File discovery', kind: 'local', module: 'searchify.core.scanner.Scanner', purpose: 'Finds eligible files.', health: 'online', activity: null, detail: 'Explicit indexing only.' },
    { id: 'retrieval', label: 'Semantic retrieval', kind: 'remote_optional', module: 'SearchService → SemanticSearch', purpose: 'Finds related meaning.', health: 'unknown', activity: null, detail: 'RPC is not probed.' },
  ],
  activity: [{ id: 'run1', operation: 'Sync processing run', started_at: '2026-12-20T08:00:00Z', finished_at: '2026-12-20T08:00:03Z', duration_seconds: 3, status: 'completed', completed_files: 1, failed_files: 0, summaries_generated: 1, summaries_reused: 0, embeddings_generated: 1, embeddings_reused: 0 }],
  activity_note: 'Saved local reports only.', invalid_report_count: 0,
  workspace: { indexed_files: 8, processing_now: 0, last_sync: '2026-12-20T08:00:03Z' },
}

describe('AI Control Room', () => {
  beforeEach(() => vi.mocked(api.aiControlRoom).mockResolvedValue(data))

  it('renders actual runtime and configured model status without treating Supabase API as verified retrieval', async () => {
    render(<AIControlRoom />)
    expect(await screen.findByRole('heading', { name: 'Inside the AI core.' })).toBeInTheDocument()
    expect(await screen.findByTestId('ai-core')).toHaveAttribute('data-state', 'error')
    expect(screen.getByText('qwen2.5-coder:7b')).toBeInTheDocument()
    expect(screen.getAllByText('embeddinggemma-2:270m').length).toBeGreaterThan(0)
    await userEvent.click(screen.getByRole('button', { name: /Semantic retrieval/i }))
    expect(await screen.findByText('RPC is not probed.')).toBeInTheDocument()
    expect(screen.getByText(/live schema introspection is not performed/i)).toBeInTheDocument()
  })

  it('expands model configuration and shows report-backed activity only', async () => {
    const user = userEvent.setup()
    render(<AIControlRoom />)
    await screen.findByText('qwen2.5:0.5b')
    await user.click(screen.getAllByRole('button', { name: 'Model details' })[2])
    expect(await screen.findByText(/router selects a workflow only/i)).toBeInTheDocument()
    expect(screen.getByText(/1 summaries · 1 embeddings generated in recent reports/i)).toBeInTheDocument()
  })

  it('shows the real processing state when journal work is active', async () => {
    vi.mocked(api.aiControlRoom).mockResolvedValue({ ...data, runtime: { ...data.runtime, state: 'online' }, workspace: { ...data.workspace, processing_now: 2 } })
    render(<AIControlRoom />)
    expect(await screen.findByTestId('ai-core')).toHaveAttribute('data-state', 'processing')
    expect(screen.getByText(/2 file operations are currently processing/i)).toBeInTheDocument()
  })
})
