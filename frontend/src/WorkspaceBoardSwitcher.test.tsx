import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { WorkspaceBoardSwitcher } from './WorkspaceBoardSwitcher'

afterEach(() => {
  cleanup()
  delete (HTMLElement.prototype as Partial<HTMLElement>).scrollIntoView
})

const boards = [
  { id: 'delivery', name: 'Delivery board' },
  { id: 'roadmap', name: 'Roadmap' },
]

const folderBoards = [
  { id: 'delivery', name: 'Delivery board', folder_id: 'strategy' },
  { id: 'roadmap', name: 'Roadmap', folder_id: 'platform' },
  { id: 'notes', name: 'Loose notes', folder_id: null },
]

const folders = [
  { id: 'strategy', name: 'Strategy', parent_folder_id: null },
  { id: 'platform', name: 'Platform', parent_folder_id: 'strategy' },
]

const foldersWithUnrelated = [
  ...folders,
  { id: 'archive', name: 'Archive', parent_folder_id: null },
]

describe('WorkspaceBoardSwitcher', () => {
  it('requests boards when first opened and shows loading instead of an empty result', () => {
    const onOpen = vi.fn()
    render(<WorkspaceBoardSwitcher boards={[]} activeBoardId="delivery" activeBoardName="Delivery board" loading onOpen={onOpen} onBoardSelect={() => undefined} onCreateBoard={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Current page: Delivery board. Choose a board' }))

    expect(onOpen).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('status')).toHaveTextContent('Loading boards…')
    expect(screen.getByLabelText('Loading board count')).toBeVisible()
    expect(screen.queryByText('No boards yet.')).not.toBeInTheDocument()
  })

  it('only reports an empty project after loading has completed', () => {
    render(<WorkspaceBoardSwitcher boards={[]} activeBoardId="delivery" activeBoardName="Delivery board" onBoardSelect={() => undefined} onCreateBoard={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Current page: Delivery board. Choose a board' }))

    expect(screen.getByText('No boards yet.')).toBeVisible()
  })

  it('opens from the current board title and identifies the active board', () => {
    render(<WorkspaceBoardSwitcher boards={boards} activeBoardId="delivery" activeBoardName="Delivery board" onBoardSelect={() => undefined} onCreateBoard={() => undefined} />)

    const trigger = screen.getByRole('button', { name: 'Current page: Delivery board. Choose a board' })
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(trigger)

    expect(trigger).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('menu', { name: 'Boards' })).toBeVisible()
    expect(screen.getByRole('menuitem', { name: /Delivery board/ })).toHaveAttribute('aria-current', 'page')
  })

  it('navigates to another board and closes the menu', () => {
    const onBoardSelect = vi.fn()
    render(<WorkspaceBoardSwitcher boards={boards} activeBoardId="delivery" activeBoardName="Delivery board" onBoardSelect={onBoardSelect} onCreateBoard={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Current page: Delivery board. Choose a board' }))
    fireEvent.click(screen.getByRole('menuitem', { name: /Roadmap/ }))

    expect(onBoardSelect).toHaveBeenCalledWith('roadmap')
    expect(screen.queryByRole('menu', { name: 'Boards' })).not.toBeInTheDocument()
  })

  it('reveals and scrolls to a board nested inside folders', async () => {
    const scrollIntoView = vi.fn()
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: scrollIntoView })
    render(<WorkspaceBoardSwitcher boards={folderBoards} folders={foldersWithUnrelated} activeBoardId="roadmap" activeBoardName="Roadmap" onBoardSelect={() => undefined} onCreateBoard={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Current page: Roadmap. Choose a board' }))

    await waitFor(() => expect(screen.getByRole('menuitem', { name: 'Strategy, 2 boards, collapse folder' })).toHaveAttribute('aria-expanded', 'true'))
    expect(screen.getByRole('menuitem', { name: 'Platform, 1 board, collapse folder' })).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('menuitem', { name: /Roadmap/ })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('menuitem', { name: 'Archive, 0 boards, expand folder' })).toHaveAttribute('aria-expanded', 'false')
    expect(scrollIntoView).toHaveBeenCalledWith({ block: 'nearest' })
  })

  it('allows the current path to be collapsed, then restores it when reopened', async () => {
    render(<WorkspaceBoardSwitcher boards={folderBoards} folders={folders} activeBoardId="roadmap" activeBoardName="Roadmap" onBoardSelect={() => undefined} onCreateBoard={() => undefined} />)

    const trigger = screen.getByRole('button', { name: 'Current page: Roadmap. Choose a board' })
    fireEvent.click(trigger)
    const platform = await screen.findByRole('menuitem', { name: 'Platform, 1 board, collapse folder' })
    fireEvent.click(platform)
    expect(screen.queryByRole('menuitem', { name: /Roadmap/ })).not.toBeInTheDocument()

    fireEvent.click(trigger)
    fireEvent.click(trigger)

    await waitFor(() => expect(screen.getByRole('menuitem', { name: 'Platform, 1 board, collapse folder' })).toHaveAttribute('aria-expanded', 'true'))
    expect(screen.getByRole('menuitem', { name: /Roadmap/ })).toHaveAttribute('aria-current', 'page')
  })

  it('preserves unrelated folders that the user opened', async () => {
    render(<WorkspaceBoardSwitcher boards={folderBoards} folders={foldersWithUnrelated} activeBoardId="roadmap" activeBoardName="Roadmap" onBoardSelect={() => undefined} onCreateBoard={() => undefined} />)

    const trigger = screen.getByRole('button', { name: 'Current page: Roadmap. Choose a board' })
    fireEvent.click(trigger)
    const archive = await screen.findByRole('menuitem', { name: 'Archive, 0 boards, expand folder' })
    fireEvent.click(archive)
    expect(archive).toHaveAttribute('aria-expanded', 'true')

    fireEvent.click(trigger)
    fireEvent.click(trigger)

    expect(screen.getByRole('menuitem', { name: 'Archive, 0 boards, collapse folder' })).toHaveAttribute('aria-expanded', 'true')
  })

  it('reveals the current board when folder data arrives after the menu opens', async () => {
    const { rerender } = render(<WorkspaceBoardSwitcher boards={[]} folders={[]} activeBoardId="roadmap" activeBoardName="Roadmap" loading onBoardSelect={() => undefined} onCreateBoard={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Current page: Roadmap. Choose a board' }))
    expect(screen.getByRole('status')).toHaveTextContent('Loading boards…')

    rerender(<WorkspaceBoardSwitcher boards={folderBoards} folders={folders} activeBoardId="roadmap" activeBoardName="Roadmap" onBoardSelect={() => undefined} onCreateBoard={() => undefined} />)

    await waitFor(() => expect(screen.getByRole('menuitem', { name: /Roadmap/ })).toHaveAttribute('aria-current', 'page'))
    expect(screen.getByRole('menuitem', { name: 'Strategy, 2 boards, collapse folder' })).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('menuitem', { name: 'Platform, 1 board, collapse folder' })).toHaveAttribute('aria-expanded', 'true')
  })

  it('reveals a newly selected board the next time the menu opens', async () => {
    const { rerender } = render(<WorkspaceBoardSwitcher boards={folderBoards} folders={folders} activeBoardId="delivery" activeBoardName="Delivery board" onBoardSelect={() => undefined} onCreateBoard={() => undefined} />)

    const trigger = screen.getByRole('button', { name: 'Current page: Delivery board. Choose a board' })
    fireEvent.click(trigger)
    await screen.findByRole('menuitem', { name: /Delivery board/ })
    fireEvent.click(trigger)

    rerender(<WorkspaceBoardSwitcher boards={folderBoards} folders={folders} activeBoardId="roadmap" activeBoardName="Roadmap" onBoardSelect={() => undefined} onCreateBoard={() => undefined} />)
    fireEvent.click(screen.getByRole('button', { name: 'Current page: Roadmap. Choose a board' }))

    await waitFor(() => expect(screen.getByRole('menuitem', { name: /Roadmap/ })).toHaveAttribute('aria-current', 'page'))
    expect(screen.getByRole('menuitem', { name: 'Platform, 1 board, collapse folder' })).toHaveAttribute('aria-expanded', 'true')
  })

  it('starts unrelated board folders collapsed and expands each level from its folder row', () => {
    render(<WorkspaceBoardSwitcher boards={folderBoards} folders={folders} activeBoardId="notes" activeBoardName="Loose notes" onBoardSelect={() => undefined} onCreateBoard={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Current page: Loose notes. Choose a board' }))

    const strategy = screen.getByRole('menuitem', { name: 'Strategy, 2 boards, expand folder' })
    expect(strategy).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('menuitem', { name: /Platform/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: /Roadmap/ })).not.toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /Loose notes/ })).toBeVisible()

    fireEvent.click(strategy)
    expect(strategy).toHaveAttribute('aria-expanded', 'true')
    const platform = screen.getByRole('menuitem', { name: 'Platform, 1 board, expand folder' })
    expect(platform).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(platform)
    expect(screen.getByRole('menuitem', { name: /Roadmap/ })).toBeVisible()
    expect(screen.getByRole('menuitem', { name: /Loose notes/ })).toBeVisible()
  })

  it('alphabetizes folders and boards at every level', () => {
    render(<WorkspaceBoardSwitcher
      boards={[
        { id: 'z-root', name: 'Zebra', folder_id: null },
        { id: 'z-child', name: 'Zebra', folder_id: 'parent' },
        { id: 'a-child', name: 'Alpha', folder_id: 'parent' },
        { id: 'a-root', name: 'Alpha', folder_id: null },
      ]}
      folders={[
        { id: 'parent', name: 'Parent', parent_folder_id: null },
        { id: 'z-folder', name: 'Zeta', parent_folder_id: 'parent' },
        { id: 'a-folder', name: 'Archive', parent_folder_id: 'parent' },
        { id: 'a-root-folder', name: 'Archive', parent_folder_id: null },
      ]}
      activeBoardId="a-root" activeBoardName="Alpha"
      onBoardSelect={() => undefined} onCreateBoard={() => undefined}
    />)

    fireEvent.click(screen.getByRole('button', { name: 'Current page: Alpha. Choose a board' }))
    const menu = screen.getByRole('menu', { name: 'Boards' })
    expect(within(menu).getAllByRole('menuitem').map((item) => item.textContent)).toEqual([
      expect.stringContaining('Archive'), expect.stringContaining('Parent'),
      expect.stringContaining('Alpha'), expect.stringContaining('Zebra'),
      expect.stringContaining('New page'),
    ])
    fireEvent.click(screen.getByRole('menuitem', { name: 'Parent, 2 boards, expand folder' }))
    const group = screen.getByRole('group', { name: 'Parent boards' })
    expect(within(group).getAllByRole('menuitem').map((item) => item.textContent)).toEqual([
      expect.stringContaining('Archive'), expect.stringContaining('Zeta'),
      expect.stringContaining('Alpha'), expect.stringContaining('Zebra'),
    ])
  })

  it('offers page creation and closes on Escape or outside pointer input', () => {
    const onCreateBoard = vi.fn()
    render(<WorkspaceBoardSwitcher boards={boards} activeBoardId="delivery" activeBoardName="Delivery board" onBoardSelect={() => undefined} onCreateBoard={onCreateBoard} />)

    const trigger = screen.getByRole('button', { name: 'Current page: Delivery board. Choose a board' })
    fireEvent.click(trigger)
    fireEvent.click(screen.getByRole('menuitem', { name: /New page/ }))
    expect(onCreateBoard).toHaveBeenCalledTimes(1)

    fireEvent.click(trigger)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('menu', { name: 'Boards' })).not.toBeInTheDocument()

    fireEvent.click(trigger)
    fireEvent.pointerDown(document.body)
    expect(screen.queryByRole('menu', { name: 'Boards' })).not.toBeInTheDocument()
  })
})
