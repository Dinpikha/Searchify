import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import CanvasGuard from './CanvasGuard'

describe('3D graceful fallback', () => {
  it('keeps the page alive when a canvas renderer throws', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    function UnavailableCanvas(): never { throw new Error('WebGL unavailable') }
    render(<CanvasGuard fallback={<div>Static core fallback</div>}><UnavailableCanvas /></CanvasGuard>)
    expect(screen.getByText('Static core fallback')).toBeInTheDocument()
    consoleError.mockRestore()
  })
})
