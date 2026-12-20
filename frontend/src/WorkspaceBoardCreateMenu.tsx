import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react'

interface Props {
  onCreateFolder: () => void
  onCreateBoard: () => void
}

export function WorkspaceBoardCreateMenu({ onCreateFolder, onCreateBoard }: Props) {
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const firstItemRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (!open) return
    firstItemRef.current?.focus()

    const closeOnOutsidePointer = (event: PointerEvent) => {
      if (event.target instanceof Node && rootRef.current?.contains(event.target)) return
      setOpen(false)
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      setOpen(false)
      triggerRef.current?.focus()
    }

    window.addEventListener('pointerdown', closeOnOutsidePointer)
    window.addEventListener('keydown', closeOnEscape)
    return () => {
      window.removeEventListener('pointerdown', closeOnOutsidePointer)
      window.removeEventListener('keydown', closeOnEscape)
    }
  }, [open])

  const run = (action: () => void) => {
    setOpen(false)
    action()
  }

  const moveMenuFocus = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    const items = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'))
    const currentIndex = items.indexOf(document.activeElement as HTMLButtonElement)
    const offset = event.key === 'ArrowDown' ? 1 : -1
    items[(currentIndex + offset + items.length) % items.length]?.focus()
    event.preventDefault()
  }

  return <div className="workspace-navigation-section-create" ref={rootRef}>
    <button
      ref={triggerRef}
      className="workspace-navigation-section-add"
      type="button"
      aria-label="Add board or folder"
      aria-haspopup="menu"
      aria-expanded={open}
      aria-controls="workspace-navigation-board-create-menu"
      title="Add board or folder"
      onClick={() => setOpen((current) => !current)}
    >＋</button>
    {open && <div
      id="workspace-navigation-board-create-menu"
      className="workspace-navigation-section-create__menu"
      role="menu"
      aria-label="Add to Boards"
      onKeyDown={moveMenuFocus}
    >
      <button ref={firstItemRef} type="button" role="menuitem" onClick={() => run(onCreateFolder)}><span aria-hidden="true">＋</span>New folder</button>
      <button type="button" role="menuitem" onClick={() => run(onCreateBoard)}><span aria-hidden="true">＋</span>New Board</button>
    </div>}
  </div>
}
