import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import './ToolbarMenu.css'

export type ToolbarIconName = 'more' | 'tools' | 'add' | 'relationships' | 'link' | 'layout' | 'table' | 'badge' | 'connector' | 'edit' | 'crop' | 'group' | 'view'

export function ToolbarIcon({ name }: { name: ToolbarIconName }) {
  const paths: Record<Exclude<ToolbarIconName, 'more'>, ReactNode> = {
    tools: <path d="M14.7 6.3a5 5 0 0 0-6.4 6.4L3 18a2.1 2.1 0 0 0 3 3l5.3-5.3a5 5 0 0 0 6.4-6.4l-3 3-3-3 3-3Z" />,
    add: <path d="M12 5v14M5 12h14" />,
    relationships: <><rect x="9" y="2" width="6" height="5" rx="1" /><rect x="2" y="17" width="6" height="5" rx="1" /><rect x="16" y="17" width="6" height="5" rx="1" /><path d="M12 7v5M5 17v-5h14v5" /></>,
    link: <><path d="m10 13 4-4m-5-2 2-2a4.2 4.2 0 0 1 6 6l-2 2m-6-2-2 2a4.2 4.2 0 0 0 6 6l2-2" /></>,
    layout: <><rect x="3" y="3" width="7" height="7" rx="1" /><rect x="14" y="3" width="7" height="7" rx="1" /><rect x="3" y="14" width="7" height="7" rx="1" /><rect x="14" y="14" width="7" height="7" rx="1" /></>,
    table: <><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M3 10h18M9 10v10m6-10v10" /></>,
    badge: <><rect x="3" y="5" width="18" height="14" rx="3" /><path d="m7 12 3 3 6-6" /></>,
    connector: <><path d="M4 5h7v14h9m-4-4 4 4-4 4" /><circle cx="4" cy="5" r="2" /></>,
    edit: <><path d="m4 16 12-12 4 4L8 20l-5 1 1-5ZM14 6l4 4" /></>,
    crop: <><path d="M6 2v16h16M2 6h16v16" /></>,
    group: <><rect x="3" y="3" width="18" height="18" rx="2" strokeDasharray="3 3" /><path d="M8 8h8v8H8z" /></>,
    view: <><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z" /><circle cx="12" cy="12" r="3" /></>,
  }
  return <svg className="selection-toolbar__tool-icon" aria-hidden="true" viewBox="0 0 24 24">{name === 'more' ? <><circle cx="5" cy="12" r="1" /><circle cx="12" cy="12" r="1" /><circle cx="19" cy="12" r="1" /></> : paths[name]}</svg>
}

/** Keep panels inside the viewport even when their toolbar is narrow. */
export function useToolbarPanelPosition(open: boolean, anchor: RefObject<HTMLElement>, panel: RefObject<HTMLElement>) {
  const [position, setPosition] = useState<CSSProperties>({})
  useLayoutEffect(() => {
    if (!open) return
    const place = () => {
      const rect = anchor.current?.getBoundingClientRect()
      if (!rect) return
      const width = Math.min(280, window.innerWidth - 16)
      const above = Math.max(40, rect.top - 16)
      const below = Math.max(40, window.innerHeight - rect.bottom - 16)
      const useAbove = above >= Math.min(panel.current?.scrollHeight || 300, 300) || above > below
      setPosition({ width, left: Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)),
        ...(useAbove ? { bottom: window.innerHeight - rect.top + 8, top: 'auto', maxHeight: above }
          : { top: rect.bottom + 8, bottom: 'auto', maxHeight: below }) })
    }
    place()
    window.addEventListener('resize', place)
    window.addEventListener('scroll', place, true)
    return () => { window.removeEventListener('resize', place); window.removeEventListener('scroll', place, true) }
  }, [open, anchor, panel])
  return position
}

/** Shared behaviour for compact menus and settings panels, including on narrow screens. */
export function ToolbarMenu({ label, icon = 'more', children, role = 'menu', text, tooltip, disabled, closeOnSelect = true, panelLabel, iconContent, anchorRef, indicator, description }: {
  label: string; icon?: ToolbarIconName; children: ReactNode | ((close: () => void) => ReactNode)
  role?: 'menu' | 'dialog'; text?: string; tooltip?: string; disabled?: boolean
  closeOnSelect?: boolean; panelLabel?: string; iconContent?: ReactNode; anchorRef?: RefObject<HTMLButtonElement>; indicator?: ReactNode; description?: string
}) {
  const [open, setOpen] = useState(false)
  const ownTrigger = useRef<HTMLButtonElement>(null)
  const trigger = anchorRef || ownTrigger
  const panel = useRef<HTMLDivElement>(null)
  const position = useToolbarPanelPosition(open, trigger, panel)
  const lastItemOnOpen = useRef(false)
  const close = () => { setOpen(false); trigger.current?.focus() }

  useLayoutEffect(() => {
    if (!open) return
    const items = panel.current?.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), select:not(:disabled)')
    if (items?.length) items[lastItemOnOpen.current ? items.length - 1 : 0]?.focus()
  }, [open])

  useEffect(() => {
    if (!open) return
    const outside = (event: PointerEvent) => {
      if (!trigger.current?.contains(event.target as Node) && !panel.current?.contains(event.target as Node)) setOpen(false)
    }
    const keyboard = (event: KeyboardEvent) => {
      if (!panel.current?.contains(event.target as Node) && event.target !== trigger.current) return
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); return }
      if (role === 'menu' && event.key === 'Tab') {
        const controls = [...(trigger.current?.closest('[role="toolbar"]')?.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), select:not(:disabled)') || [])]
        const index = controls.indexOf(trigger.current!)
        const next = controls[index + (event.shiftKey ? -1 : 1)]
        close()
        if (next) { event.preventDefault(); next.focus() }
        return
      }
      if (role !== 'menu' || !['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
      const items = [...panel.current!.querySelectorAll<HTMLButtonElement>('[role^="menuitem"]:not(:disabled)')]
      if (!items.length) return
      event.preventDefault()
      const index = items.indexOf(document.activeElement as HTMLButtonElement)
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1
        : event.key === 'ArrowDown' ? (index + 1) % items.length : (index - 1 + items.length) % items.length
      items[next]?.focus()
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', keyboard, true)
    return () => { document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', keyboard, true) }
  }, [open, role])

  return <div className="selection-toolbar__export-menu">
    <button ref={trigger} type="button" className={text ? undefined : 'selection-toolbar__icon-button'} disabled={disabled} aria-label={label} aria-description={description} aria-haspopup={role} aria-expanded={open} data-tooltip={tooltip || label} onClick={() => { lastItemOnOpen.current = false; setOpen(!open) }} onKeyDown={(event) => {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); lastItemOnOpen.current = event.key === 'ArrowUp'; setOpen(true) }
    }}>{text || iconContent || <ToolbarIcon name={icon} />}{indicator}</button>
    {open && createPortal(<div ref={panel} className="selection-toolbar selection-toolbar--popover" role={role} aria-label={panelLabel || label} style={position} onClick={(event) => {
      if (role === 'menu' && closeOnSelect && (event.target as Element).closest('button[role^="menuitem"]:not(:disabled)')) close()
    }} onBlur={(event) => {
      if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget as Node) && event.relatedTarget !== trigger.current) setOpen(false)
    }}>{typeof children === 'function' ? children(close) : children}</div>, document.body)}
  </div>
}
