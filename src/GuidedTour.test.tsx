import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { GuidedTour } from './GuidedTour'

describe('Guided product tours', () => {
  it('navigates between real product pages and exits with Escape', async () => {
    const navigate = vi.fn()
    const onClose = vi.fn()
    render(<GuidedTour id="search" onNavigate={navigate} onClose={onClose} />)
    await waitFor(() => expect(navigate).toHaveBeenCalledWith('Explore'))
    expect(screen.getByRole('heading', { name: 'Start with what you know' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Next/ }))
    await waitFor(() => expect(navigate).toHaveBeenCalledTimes(2))
    expect(navigate).toHaveBeenLastCalledWith('Explore')
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(onClose).toHaveBeenCalled()
  })
})
