import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { WorkspaceBoardCreateMenu } from './WorkspaceBoardCreateMenu'

afterEach(cleanup)

describe('WorkspaceBoardCreateMenu', () => {
  it('opens a menu and runs each create action', () => {
    const onCreateFolder = vi.fn()
    const onCreateBoard = vi.fn()
    render(<WorkspaceBoardCreateMenu onCreateFolder={onCreateFolder} onCreateBoard={onCreateBoard} />)

    const trigger = screen.getByRole('button', { name: 'Add board or folder' })
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(trigger)

    expect(trigger).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('menu', { name: 'Add to Boards' })).toBeVisible()
    fireEvent.click(screen.getByRole('menuitem', { name: 'New folder' }))
    expect(onCreateFolder).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('menu', { name: 'Add to Boards' })).not.toBeInTheDocument()

    fireEvent.click(trigger)
    fireEvent.click(screen.getByRole('menuitem', { name: 'New Board' }))
    expect(onCreateBoard).toHaveBeenCalledTimes(1)
  })

  it('closes on Escape and outside pointer input', () => {
    render(<WorkspaceBoardCreateMenu onCreateFolder={() => undefined} onCreateBoard={() => undefined} />)

    const trigger = screen.getByRole('button', { name: 'Add board or folder' })
    fireEvent.click(trigger)
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByRole('menu', { name: 'Add to Boards' })).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()

    fireEvent.click(trigger)
    fireEvent.pointerDown(document.body)
    expect(screen.queryByRole('menu', { name: 'Add to Boards' })).not.toBeInTheDocument()
  })
})
