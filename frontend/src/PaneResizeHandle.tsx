import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent } from 'react'

interface ResizeProps {
  edge: 'left' | 'right'
  label: string
  width: number
  defaultWidth: number
  minWidth: number
  maxWidth: number
  onResize: (width: number) => void
  onResizeEnd: (width: number) => void
}

const clamp = (value: number, minimum: number, maximum: number) => Math.min(maximum, Math.max(minimum, Math.round(value)))

export function PaneResizeHandle({ edge, label, width, defaultWidth, minWidth, maxWidth, onResize, onResizeEnd }: ResizeProps) {
  const widthRef = useRef(width)
  const [resizing, setResizing] = useState(false)
  useEffect(() => { widthRef.current = width }, [width])

  const commit = (next: number) => {
    const clamped = clamp(next, minWidth, maxWidth)
    widthRef.current = clamped
    onResize(clamped)
    onResizeEnd(clamped)
  }

  const start = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return
    event.preventDefault()
    const startX = event.clientX
    const startWidth = widthRef.current
    setResizing(true)
    document.body.classList.add('is-resizing-pane')
    const move = (moveEvent: PointerEvent) => {
      const delta = moveEvent.clientX - startX
      const next = clamp(startWidth + (edge === 'right' ? delta : -delta), minWidth, maxWidth)
      widthRef.current = next
      onResize(next)
    }
    const finish = () => {
      setResizing(false)
      document.body.classList.remove('is-resizing-pane')
      document.removeEventListener('pointermove', move)
      document.removeEventListener('pointerup', finish)
      document.removeEventListener('pointercancel', finish)
      onResizeEnd(widthRef.current)
    }
    document.addEventListener('pointermove', move)
    document.addEventListener('pointerup', finish)
    document.addEventListener('pointercancel', finish)
  }

  const keyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
    event.preventDefault()
    const separatorDelta = event.key === 'ArrowRight' ? 16 : -16
    commit(widthRef.current + (edge === 'right' ? separatorDelta : -separatorDelta))
  }

  return <div
    className={`pane-resize-handle pane-resize-handle--${edge} ${resizing ? 'is-resizing' : ''}`}
    role="separator"
    aria-label={label}
    aria-orientation="vertical"
    aria-valuemin={minWidth}
    aria-valuemax={maxWidth}
    aria-valuenow={width}
    tabIndex={0}
    title={`Drag to resize (${minWidth}–${maxWidth}px). Double-click to reset.`}
    data-testid={`${label.toLowerCase().replace(/\s+/g, '-')}-resize-handle`}
    onPointerDown={start}
    onDoubleClick={() => commit(defaultWidth)}
    onKeyDown={keyDown}
  ><i /></div>
}

export function PanePinButton({ pinned, label, onChange }: { pinned: boolean; label: string; onChange: (pinned: boolean) => void }) {
  return <button
    type="button"
    className={`pane-pin-button ${pinned ? 'is-pinned' : ''}`}
    aria-label={`${pinned ? 'Unpin' : 'Pin'} ${label}`}
    aria-pressed={pinned}
    data-tooltip={pinned ? 'Unpin pane' : 'Pin pane open'}
    onClick={() => onChange(!pinned)}
  ><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 17v5M5 17l3-3V8L6 5V3h12v2l-2 3v6l3 3z" /></svg></button>
}
