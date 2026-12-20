import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import './OverflowNameTooltip.css'

/** Delegate hover/focus to marked names without adding wrappers to clipped labels. */
export function OverflowNameTooltip({ children }: { children: ReactNode }) {
  const root = useRef<HTMLDivElement>(null)
  const bubble = useRef<HTMLDivElement>(null)
  const active = useRef<HTMLElement | null>(null)
  const id = useId()
  const [tooltip, setTooltip] = useState<{ target: HTMLElement; name: string } | null>(null)
  const hide = useCallback(() => { active.current = null; setTooltip(null) }, [])
  const refresh = useCallback(() => {
    const target = active.current
    const name = target?.dataset.overflowName || target?.textContent || ''
    if (!target || !root.current?.contains(target) || !target.isConnected || target.scrollWidth <= target.clientWidth || !target.getClientRects().length) {
      setTooltip(null)
      return
    }
    setTooltip((current) => current?.target === target && current.name === name ? current : { target, name })
  }, [])
  const findName = (target: EventTarget | null) => {
    if (!(target instanceof Element)) return null
    const label = target.closest<HTMLElement>('[data-overflow-name]')
      || target.closest('button, [role="menuitem"]')?.querySelector<HTMLElement>('[data-overflow-name]')
    return label && root.current?.contains(label) ? label : null
  }
  const show = (target: HTMLElement | null) => { active.current = target; refresh() }

  useEffect(() => {
    const resize = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(refresh)
    const observeNames = () => {
      resize?.disconnect()
      root.current?.querySelectorAll<HTMLElement>('[data-overflow-name]').forEach((element) => resize?.observe(element))
      refresh()
    }
    observeNames()
    const changes = new MutationObserver(observeNames)
    if (root.current) changes.observe(root.current, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['data-overflow-name'] })
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      const target = active.current
      if (target && target.scrollWidth > target.clientWidth && target.getClientRects().length) {
        event.preventDefault()
        event.stopImmediatePropagation()
      }
      hide()
    }
    window.addEventListener('scroll', hide, true)
    window.addEventListener('resize', hide)
    window.addEventListener('keydown', escape, true)
    document.addEventListener('pointerdown', hide, true)
    return () => {
      resize?.disconnect()
      changes.disconnect()
      window.removeEventListener('scroll', hide, true)
      window.removeEventListener('resize', hide)
      window.removeEventListener('keydown', escape, true)
      document.removeEventListener('pointerdown', hide, true)
    }
  }, [hide, refresh])

  useLayoutEffect(() => {
    if (!tooltip || !bubble.current) return
    const bounds = tooltip.target.getBoundingClientRect()
    const size = bubble.current.getBoundingClientRect()
    bubble.current.style.left = `${Math.max(8, Math.min(bounds.left, window.innerWidth - size.width - 8))}px`
    bubble.current.style.top = `${Math.max(8, Math.min(bounds.bottom + 6, window.innerHeight - size.height - 8))}px`
    const control = tooltip.target.closest('button, [role="menuitem"]') || tooltip.target
    const previous = control.getAttribute('aria-describedby')
    control.setAttribute('aria-describedby', [previous, id].filter(Boolean).join(' '))
    return () => {
      if (previous) control.setAttribute('aria-describedby', previous)
      else control.removeAttribute('aria-describedby')
    }
  }, [tooltip, id])

  return <div ref={root} style={{ display: 'contents' }}
    onPointerOver={(event) => show(findName(event.target))}
    onPointerOut={(event) => { if (findName(event.relatedTarget) !== active.current) hide() }}
    onFocusCapture={(event) => show(findName(event.target))}
    onBlurCapture={hide}
    onDragStartCapture={hide}
    onContextMenuCapture={hide}
    onClickCapture={hide}
  >
    {children}
    {tooltip && createPortal(<div ref={bubble} id={id} role="tooltip" className="overflow-name-tooltip">{tooltip.name}</div>, root.current?.closest('main') || document.body)}
  </div>
}
