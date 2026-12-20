import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { DatabaseStartDialog } from './DatabaseStartDialog'

describe('DatabaseStartDialog', () => {
  it('allows live model import when there are no canonical database models yet', () => {
    render(<DatabaseStartDialog databases={[]} onClose={vi.fn()} onDesign={vi.fn()} onConnect={vi.fn()} />)
    expect(screen.getByRole('button', { name: /Import from a live database/ })).toBeEnabled()
  })
})
