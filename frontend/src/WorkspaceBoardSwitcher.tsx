import { OverflowNameTooltip } from './OverflowNameTooltip'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { compareExplorerEntries } from './explorerSort'

export interface WorkspaceBoardSummary {
  id: string
  name: string
  folder_id?: string | null
}

export interface WorkspaceBoardFolderSummary {
  id: string
  name: string
  parent_folder_id: string | null
}

interface Props {
  boards: WorkspaceBoardSummary[]
  folders?: WorkspaceBoardFolderSummary[]
  activeBoardId: string
  activeBoardName: string
  loading?: boolean
  loadError?: boolean
  onOpen?: () => void
  onRetry?: () => void
  onBoardSelect: (boardId: string) => void
  onCreateBoard: () => void | Promise<void>
}

const BoardIcon = () => <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 4.5h12A1.5 1.5 0 0 1 19.5 6v12a1.5 1.5 0 0 1-1.5 1.5H6A1.5 1.5 0 0 1 4.5 18V6A1.5 1.5 0 0 1 6 4.5ZM8.5 4.5v15" /></svg>
const FolderIcon = () => <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3.5 7.5h6l1.6 2H20.5v8.5A1.5 1.5 0 0 1 19 19.5H5A1.5 1.5 0 0 1 3.5 18V6A1.5 1.5 0 0 1 5 4.5h4l1.5 2" /></svg>
const ChevronIcon = () => <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m7 9.5 5 5 5-5" /></svg>
const LoadingSpinner = () => <span className="workspace-board-switcher__spinner" aria-hidden="true" />

const boardFolderPath = (boards: WorkspaceBoardSummary[], folders: WorkspaceBoardFolderSummary[], activeBoardId: string) => {
  const folderById = new Map(folders.map((folder) => [folder.id, folder]))
  const path: string[] = []
  const visited = new Set<string>()
  let folderId = boards.find((board) => board.id === activeBoardId)?.folder_id || null
  while (folderId && !visited.has(folderId)) {
    const folder = folderById.get(folderId)
    if (!folder) break
    visited.add(folderId)
    path.push(folderId)
    folderId = folder.parent_folder_id
  }
  return path
}

export function WorkspaceBoardSwitcher({ boards, folders = [], activeBoardId, activeBoardName, loading = false, loadError = false, onOpen, onRetry, onBoardSelect, onCreateBoard }: Props) {
  const [open, setOpen] = useState(false)
  const [expandedFolderIds, setExpandedFolderIds] = useState<Set<string>>(() => new Set())
  const [revealedTargetKey, setRevealedTargetKey] = useState<string | null>(null)
  const rootRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const activeBoardRef = useRef<HTMLButtonElement>(null)
  const activeFolderPath = useMemo(() => boardFolderPath(boards, folders, activeBoardId), [activeBoardId, boards, folders])
  const activeBoardAvailable = boards.some((board) => board.id === activeBoardId)
  const activeRevealKey = activeBoardAvailable ? `${activeBoardId}:${activeFolderPath.join('/')}` : null

  useEffect(() => {
    if (!open) return
    const closeOnPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false)
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      setOpen(false)
      triggerRef.current?.focus()
    }
    document.addEventListener('pointerdown', closeOnPointerDown)
    document.addEventListener('keydown', closeOnEscape)
    return () => {
      document.removeEventListener('pointerdown', closeOnPointerDown)
      document.removeEventListener('keydown', closeOnEscape)
    }
  }, [open])

  useEffect(() => {
    if (!open || !activeFolderPath.length) return
    setExpandedFolderIds((current) => {
      if (activeFolderPath.every((folderId) => current.has(folderId))) return current
      return new Set([...current, ...activeFolderPath])
    })
  }, [activeFolderPath, open])

  useEffect(() => {
    if (!open) {
      setRevealedTargetKey(null)
      return
    }
    if (!activeRevealKey || revealedTargetKey === activeRevealKey || !activeBoardRef.current) return
    activeBoardRef.current.scrollIntoView?.({ block: 'nearest' })
    setRevealedTargetKey(activeRevealKey)
  }, [activeRevealKey, expandedFolderIds, open, revealedTargetKey])

  const folderIds = new Set(folders.map((folder) => folder.id))
  const childFolders = (folderId: string) => folders.filter((folder) => folder.parent_folder_id === folderId).sort(compareExplorerEntries)
  const folderBoardCount = (folderId: string, visited = new Set<string>()): number => {
    if (visited.has(folderId)) return 0
    const nextVisited = new Set(visited).add(folderId)
    return boards.filter((board) => board.folder_id === folderId).length
      + childFolders(folderId).reduce((total, folder) => total + folderBoardCount(folder.id, nextVisited), 0)
  }
  const selectBoard = (board: WorkspaceBoardSummary): ReactNode => {
    const active = board.id === activeBoardId
    return <button
      key={board.id}
      ref={active ? activeBoardRef : undefined}
      className={`workspace-board-switcher__board ${active ? 'is-active' : ''}`.trim()}
      type="button"
      role="menuitem"
      aria-current={active ? 'page' : undefined}
      onClick={() => {
        setOpen(false)
        if (!active) onBoardSelect(board.id)
      }}
    >
      <span className="workspace-board-switcher__icon"><BoardIcon /></span>
      <span><strong data-overflow-name={board.name}>{board.name}</strong><small>{active ? 'Current board' : 'Open board'}</small></span>
      {active && <i aria-hidden="true">✓</i>}
    </button>
  }
  const renderFolder = (folder: WorkspaceBoardFolderSummary): ReactNode => {
    const expanded = expandedFolderIds.has(folder.id)
    const contentsId = `workspace-board-switcher-folder-${folder.id}`
    const count = folderBoardCount(folder.id)
    return <section className="workspace-board-switcher__folder" key={folder.id}>
      <button
        className="workspace-board-switcher__folder-toggle"
        type="button"
        role="menuitem"
        aria-expanded={expanded}
        aria-controls={contentsId}
        aria-label={`${folder.name}, ${count} ${count === 1 ? 'board' : 'boards'}, ${expanded ? 'collapse' : 'expand'} folder`}
        onClick={() => setExpandedFolderIds((current) => {
          const next = new Set(current)
          if (next.has(folder.id)) next.delete(folder.id)
          else next.add(folder.id)
          return next
        })}
      >
        <span className="workspace-board-switcher__folder-icon"><FolderIcon /></span>
        <strong data-overflow-name={folder.name}>{folder.name}</strong>
        <small>{count}</small>
        <span className="workspace-board-switcher__folder-chevron"><ChevronIcon /></span>
      </button>
      {expanded && <div id={contentsId} className="workspace-board-switcher__folder-children" role="group" aria-label={`${folder.name} boards`}>
        {childFolders(folder.id).map(renderFolder)}
        {boards.filter((board) => board.folder_id === folder.id).sort(compareExplorerEntries).map(selectBoard)}
      </div>}
    </section>
  }
  const rootFolders = folders.filter((folder) => !folder.parent_folder_id || !folderIds.has(folder.parent_folder_id)).sort(compareExplorerEntries)
  const unfiledBoards = boards.filter((board) => !board.folder_id || !folderIds.has(board.folder_id)).sort(compareExplorerEntries)

  return <OverflowNameTooltip><div ref={rootRef} className={`workspace-board-switcher ${open ? 'is-open' : ''}`.trim()}>
    <button
      ref={triggerRef}
      className="workspace-current-board"
      type="button"
      aria-label={`Current page: ${activeBoardName}. Choose a board`}
      aria-haspopup="menu"
      aria-expanded={open}
      aria-controls="workspace-board-switcher-menu"
      data-tour="page-switcher"
      onClick={() => {
        if (!open) onOpen?.()
        setOpen((current) => !current)
      }}
    >
      <span>Board</span>
      <strong data-overflow-name={activeBoardName}>{activeBoardName}</strong>
      <i className="workspace-current-board__chevron"><ChevronIcon /></i>
    </button>
    {open && <section id="workspace-board-switcher-menu" className="workspace-board-switcher__menu" role="menu" aria-label="Boards">
      <header><span>Boards</span><small aria-label={loading ? 'Loading board count' : `${boards.length} boards`}>{loading ? <LoadingSpinner /> : boards.length}</small></header>
      <div className="workspace-board-switcher__list">
        {loading && <p className="workspace-board-switcher__loading" role="status"><LoadingSpinner /> Loading boards…</p>}
        {!loading && loadError && <p role="alert">Could not load boards.{onRetry && <> <button type="button" onClick={onRetry}>Try again</button></>}</p>}
        {!loading && !loadError && !boards.length && <p>No boards yet.</p>}
        {rootFolders.map(renderFolder)}
        {unfiledBoards.map(selectBoard)}
      </div>
      <footer><button type="button" role="menuitem" onClick={() => { setOpen(false); void onCreateBoard() }}><span>＋</span> New page</button></footer>
    </section>}
  </div></OverflowNameTooltip>
}
