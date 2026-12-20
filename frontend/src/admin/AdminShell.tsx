import { createContext, useCallback, useContext, useEffect, useRef, useState, type Dispatch, type ReactNode, type SetStateAction } from 'react'
import { useTheme } from '../theme/ThemeProvider'
import './AdminShell.css'

export interface AdminPage { id: string; label: string; description: string }
export interface AdminGroup { label: string; pages: AdminPage[] }
const ViewState = createContext<Map<string, unknown> | null>(null)
export function AdminViewStateProvider({ children }: { children: ReactNode }) {
  const [values] = useState(() => new Map<string, unknown>())
  return <ViewState.Provider value={values}>{children}</ViewState.Provider>
}
export function useAdminViewState<T>(key: string, initial: T): [T, Dispatch<SetStateAction<T>>] {
  const values = useContext(ViewState)
  const [value, setValue] = useState<T>(() => values?.has(key) ? values.get(key) as T : initial)
  const update: Dispatch<SetStateAction<T>> = useCallback((next) => setValue(current => {
    const result = typeof next === 'function' ? (next as (value: T) => T)(current) : next
    values?.set(key, result)
    return result
  }), [key, values])
  return [value, update]
}
export function confirmAdminLeave(root: ParentNode = document) {
  return !root.querySelector('[data-admin-dirty="true"]') || window.confirm('Discard unsaved changes and leave this view?')
}
export function useAdminDraft() {
  const [dirty, setDirty] = useState(false)
  useEffect(() => {
    if (!dirty) return
    const beforeUnload = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', beforeUnload)
    return () => window.removeEventListener('beforeunload', beforeUnload)
  }, [dirty])
  return { dirty, markClean: () => setDirty(false), draftProps: { 'data-admin-dirty': dirty, onChangeCapture: () => setDirty(true) } }
}
export function useAdminLocation(groups: AdminGroup[], aliases: Record<string, string> = {}) {
  const pages = groups.flatMap(group => group.pages)
  const resolve = (hash: string) => { const id = hash.replace(/^#/, ''); return pages.find(page => page.id === (aliases[id] || id))?.id || pages[0].id }
  const [page, setPage] = useState(() => resolve(window.location.hash))
  const current = useRef(page)
  const navigate = useCallback((next: string) => {
    if (next === current.current) return
    if (!confirmAdminLeave()) return
    window.history.pushState({}, '', `${window.location.pathname}${window.location.search}#${next}`)
    current.current = next
    setPage(next)
  }, [])
  useEffect(() => {
    const change = () => {
      const next = resolve(window.location.hash)
      if (next === current.current) return
      if (!confirmAdminLeave()) { window.history.pushState({}, '', `#${current.current}`); return }
      current.current = next
      setPage(next)
    }
    window.addEventListener('popstate', change)
    window.addEventListener('hashchange', change)
    return () => { window.removeEventListener('popstate', change); window.removeEventListener('hashchange', change) }
  })
  return { page, navigate }
}
export function AdminShell({ brand, groups, page, navigate, onBack, children }: { brand: string; groups: AdminGroup[]; page: string; navigate: (page: string) => void; onBack: () => void; children: ReactNode }) {
  const { mode, setMode } = useTheme()
  const [menuOpen, setMenuOpen] = useState(false)
  const menu = useRef<HTMLElement>(null)
  const menuButton = useRef<HTMLButtonElement>(null)
  const content = useRef<HTMLDivElement>(null)
  const title = useRef<HTMLHeadingElement>(null)
  const activeGroup = groups.find(group => group.pages.some(item => item.id === page))!
  const active = activeGroup.pages.find(item => item.id === page)!
  useEffect(() => { content.current?.scrollTo?.(0, 0); if (!menuOpen) title.current?.focus({ preventScroll: true }); }, [page, menuOpen])
  useEffect(() => {
    if (!menuOpen) return
    const controls = () => Array.from(menu.current?.querySelectorAll<HTMLElement>('a,button') || []).filter(node => !node.hasAttribute('disabled'))
    controls()[0]?.focus()
    const keydown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { event.preventDefault(); setMenuOpen(false); requestAnimationFrame(() => menuButton.current?.focus()) }
      if (event.key === 'Tab') {
        const items = controls(), first = items[0], last = items.at(-1)
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus() }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
      }
    }
    const media = window.matchMedia('(min-width: 960px)')
    const resize = () => { if (media.matches) setMenuOpen(false) }
    media.addEventListener('change', resize)
    window.addEventListener('keydown', keydown)
    return () => { media.removeEventListener('change', resize); window.removeEventListener('keydown', keydown) }
  }, [menuOpen])
  const closeMenu = () => { setMenuOpen(false); requestAnimationFrame(() => menuButton.current?.focus()) }
  return <div className="admin-workspace" data-admin-theme={mode}>
    {menuOpen && <div className="admin-workspace__scrim" onClick={closeMenu} />}
    <aside ref={menu} id="admin-sections" className={`admin-workspace__sidebar${menuOpen ? ' is-open' : ''}`} role={menuOpen ? 'dialog' : undefined} aria-modal={menuOpen || undefined} aria-label="Administration navigation">
      <div className="admin-workspace__brand"><span aria-hidden="true" className="admin-workspace__brand-mark">co:</span><span>{brand}<small>Administration</small></span><button type="button" className="admin-workspace__close" aria-label="Close sections" onClick={closeMenu}>×</button></div>
      <nav aria-label="Administration sections">{groups.map(group => <section key={group.label}>
        {group.pages.length === 1 ? <a href={`#${group.pages[0].id}`} aria-current={page === group.pages[0].id ? 'page' : undefined} onClick={event => { event.preventDefault(); navigate(group.pages[0].id); setMenuOpen(false) }}>{group.label}</a> : <><button className="admin-workspace__group" aria-expanded={activeGroup === group} onClick={() => navigate(group.pages[0].id)}>{group.label}<span aria-hidden="true">{activeGroup === group ? '−' : '+'}</span></button>{activeGroup === group && <div className="admin-workspace__subnav">{group.pages.map(item => <a key={item.id} href={`#${item.id}`} aria-current={page === item.id ? 'page' : undefined} onClick={event => { event.preventDefault(); navigate(item.id); setMenuOpen(false) }}>{item.label}</a>)}</div>}</>}
      </section>)}</nav>
      <button className="admin-workspace__back" onClick={() => { if (confirmAdminLeave()) onBack() }}>← Back to projects</button>
    </aside>
    <div className="admin-workspace__main" {...{ inert: menuOpen ? '' : undefined }}>
      <header className="admin-workspace__topbar"><button ref={menuButton} className="admin-workspace__menu" aria-expanded={menuOpen} aria-controls="admin-sections" onClick={() => setMenuOpen(true)}>☰ Sections</button><span className="admin-workspace__breadcrumb">Administration <span aria-hidden="true">/</span> {activeGroup.label}</span><label>Theme<select aria-label="Admin theme" value={mode} onChange={event => setMode(event.target.value as 'light' | 'dark')}><option value="light">Light</option><option value="dark">Dark</option></select></label></header>
      <div ref={content} className="admin-workspace__scroll"><main className="admin-console admin-workspace__content"><header className="admin-workspace__title"><p>{activeGroup.label}</p><h1 ref={title} tabIndex={-1}>{active.label}</h1><p>{active.description}</p></header>{children}</main></div>
    </div>
  </div>
}
export function AdminQueryState({ query, label }: { query: { isLoading: boolean; isError: boolean; refetch: () => unknown }; label: string }) {
  if (query.isLoading) return <p className="admin-state" role="status">Loading {label}…</p>
  if (query.isError) return <div className="admin-state" role="alert"><p>{label} could not be loaded.</p><button onClick={() => void query.refetch()}>Try again</button></div>
  return null
}
