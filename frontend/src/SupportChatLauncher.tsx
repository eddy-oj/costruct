import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import type { SupportSurface } from './SupportDialog'
import './SupportChatLauncher.css'

const SupportDialog = lazy(() => import('./SupportDialog').then((module) => ({ default: module.SupportDialog })))

interface SupportChatLauncherProps {
  organizationId?: string
  publicMode?: boolean
  surface?: SupportSurface
  hidden?: boolean
  open?: boolean
  onOpenChange?: (open: boolean) => void
}

export function SupportChatLauncher({ organizationId, publicMode = false, surface, hidden = false, open: controlledOpen, onOpenChange }: SupportChatLauncherProps) {
  const [internalOpen, setInternalOpen] = useState(false)
  const launcherRef = useRef<HTMLButtonElement>(null)
  const open = controlledOpen ?? internalOpen
  const hasOpenedRef = useRef(open)
  if (open) hasOpenedRef.current = true
  const wasOpenRef = useRef(open)
  useEffect(() => {
    if (wasOpenRef.current && !open) launcherRef.current?.focus()
    wasOpenRef.current = open
  }, [open])
  const setOpen = (next: boolean) => {
    if (controlledOpen === undefined) setInternalOpen(next)
    onOpenChange?.(next)
  }
  return <>
    {!open && !hidden && <button ref={launcherRef} className="support-chat-launcher" data-testid="support-chat-fab" type="button" aria-label="Open support chat" title="Open support chat" onClick={() => setOpen(true)}>
      <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M9.7 9.2a2.5 2.5 0 1 1 3.2 2.4c-.7.3-.9.8-.9 1.7M12 17h.01" /></svg>
    </button>}
    {hasOpenedRef.current && <Suspense fallback={null}><SupportDialog organizationId={organizationId} publicMode={publicMode} surface={surface} floating open={open && !hidden} onClose={() => setOpen(false)} /></Suspense>}
  </>
}
