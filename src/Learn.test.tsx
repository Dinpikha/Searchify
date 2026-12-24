import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import Learn from './Learn'
import { readLearningProgress, setTutorialStep } from './learningProgress'

describe('Learn Searchify', () => {
  beforeEach(() => { localStorage.clear() })

  it('lists the learning paths and opens a resumable tutorial', async () => {
    const user = userEvent.setup()
    render(<Learn onNavigate={vi.fn()} onStartTour={vi.fn()} />)
    expect(screen.getByRole('heading', { name: /Learn Searchify/ })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Privacy and data protection' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Welcome to Searchify/ }))
    expect(screen.getByRole('region', { name: 'Welcome to Searchify tutorial' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Next/ }))
    expect(readLearningProgress().steps.welcome).toBe(1)
  })

  it('does not advance an action lesson until the matching confirmed event arrives', async () => {
    const user = userEvent.setup()
    setTutorialStep('register-directory', 2)
    render(<Learn onNavigate={vi.fn()} onStartTour={vi.fn()} />)
    await user.click(screen.getByRole('button', { name: /Registering your first directory/ }))
    expect(screen.getByRole('heading', { name: 'Try it yourself' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Next/ })).toBeDisabled()
    fireEvent(window, new CustomEvent('searchify:learning-event', { detail: { type: 'search_completed' } }))
    expect(screen.getByRole('heading', { name: 'Try it yourself' })).toBeInTheDocument()
    fireEvent(window, new CustomEvent('searchify:learning-event', { detail: { type: 'directory_registered' } }))
    await waitFor(() => expect(screen.getByRole('heading', { name: 'You did it' })).toBeInTheDocument())
  })

  it('searches structured documentation and opens the related tutorial', async () => {
    const user = userEvent.setup()
    render(<Learn onNavigate={vi.fn()} onStartTour={vi.fn()} />)
    await user.type(screen.getByRole('textbox', { name: 'Search learning documentation' }), 'Ollama')
    const result = screen.getByRole('button', { name: /Ollama is unavailable/ })
    expect(result).toBeInTheDocument()
    await user.click(result)
    expect(screen.getByRole('region', { name: 'Understanding the AI engine tutorial' })).toBeInTheDocument()
  })

  it('launches a guided tour and exposes contextual help', async () => {
    const user = userEvent.setup()
    const startTour = vi.fn()
    render(<Learn onNavigate={vi.fn()} onStartTour={startTour} />)
    await user.click(screen.getByRole('button', { name: /Start workspace tour/ }))
    expect(startTour).toHaveBeenCalledWith('first-visit')
    await user.click(screen.getByRole('button', { name: 'Help: Learning centre' }))
    expect(screen.getByRole('dialog', { name: 'Learning centre help' })).toBeInTheDocument()
  })
})
