import { useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import './FirstRunWelcome.css'

const FOCUSABLE = 'button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'

export function FirstRunWelcome({
  displayName,
  createFirstProject,
  busy = false,
  error = '',
  onStart,
  onDismiss,
}: {
  displayName: string
  createFirstProject: boolean
  busy?: boolean
  error?: string
  onStart: () => void
  onDismiss: () => void
}) {
  const dialogRef = useRef<HTMLElement>(null)
  const primaryRef = useRef<HTMLButtonElement>(null)
  const busyRef = useRef(busy)
  const dismissRef = useRef(onDismiss)
  busyRef.current = busy
  dismissRef.current = onDismiss

  useEffect(() => {
    const previousFocus = document.activeElement as HTMLElement | null
    const background = document.querySelector<HTMLElement>('.projects-home')
    background?.setAttribute('inert', '')
    const frame = window.requestAnimationFrame(() => primaryRef.current?.focus())
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busyRef.current) {
        event.preventDefault()
        event.stopPropagation()
        dismissRef.current()
        return
      }
      if (event.key !== 'Tab') return
      const controls = [...(dialogRef.current?.querySelectorAll<HTMLElement>(FOCUSABLE) || [])]
      if (!controls.length) return
      const first = controls[0]
      const last = controls[controls.length - 1]
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
    }
    window.addEventListener('keydown', onKeyDown, true)
    return () => {
      window.cancelAnimationFrame(frame)
      window.removeEventListener('keydown', onKeyDown, true)
      background?.removeAttribute('inert')
      previousFocus?.focus?.()
    }
  }, [])

  const firstName = displayName.trim().split(/\s+/)[0] || 'there'
  return createPortal(<div className="first-run-welcome" data-testid="first-run-welcome-backdrop" onMouseDown={(event) => {
    if (event.target === event.currentTarget && !busy) onDismiss()
  }}>
    <section ref={dialogRef} className="first-run-welcome__dialog" role="dialog" aria-modal="true" aria-labelledby="first-run-welcome-title" aria-describedby="first-run-welcome-description" data-testid="first-run-welcome-modal">
      <div className="first-run-welcome__rule" />
      <button className="first-run-welcome__close" type="button" aria-label="Close welcome" disabled={busy} onClick={onDismiss}>×</button>
      <span className="first-run-welcome__eyebrow">Your first workspace</span>
      <h1 id="first-run-welcome-title">Welcome to co:struct, {firstName}.</h1>
      <p id="first-run-welcome-description">Start with one project. When you open its canvas, a short five-step tour will show you how to move around, draw, create pages and work with AI.</p>
      <div className="first-run-welcome__outcomes" aria-label="What happens next">
        <span><i>1</i><strong>Create or open a project</strong></span>
        <span><i>2</i><strong>Learn the canvas in about a minute</strong></span>
        <span><i>3</i><strong>Replay the tour whenever you need it</strong></span>
      </div>
      {error && <p className="first-run-welcome__error" role="alert">{error}</p>}
      <button ref={primaryRef} className="first-run-welcome__primary" type="button" disabled={busy} onClick={onStart}>{busy ? 'Saving…' : createFirstProject ? 'Create my first project' : 'Show me my projects'} <span aria-hidden="true">→</span></button>
      <button className="first-run-welcome__skip" type="button" disabled={busy} onClick={onDismiss}>Skip welcome</button>
    </section>
  </div>, document.body)
}
