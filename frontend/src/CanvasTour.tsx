import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import './CanvasTour.css'

const FOCUSABLE = 'button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'

export interface CanvasTourStep {
  key: 'canvas' | 'tools' | 'explorer' | 'pages' | 'ai'
  target?: string
  title: string
  content: string
  centered?: boolean
}

interface CanvasTourCapabilities {
  canEditCanvas?: boolean
  canCreatePages?: boolean
}

export function buildCanvasTourSteps(compact: boolean, { canEditCanvas = true, canCreatePages = true }: CanvasTourCapabilities = {}): CanvasTourStep[] {
  return [
    {
      key: 'canvas',
      target: '[data-tour="canvas-workspace"]',
      centered: true,
      title: 'Move, select and edit',
      content: !canEditCanvas
        ? compact
          ? 'Drag blank space with one finger to pan and pinch to zoom. Tap an object to inspect it; long-press to see the actions available with your access.'
          : 'Use the Hand tool, middle-drag or two fingers on a trackpad to pan. Use the zoom controls or a physical mouse wheel to zoom. Select objects to inspect them; double-click or right-click for available actions.'
        : compact
        ? 'Drag blank space with one finger to pan and pinch to zoom. Tap and drag an object to move it; long-press it for edit, AI and other actions.'
        : 'Use the Hand tool, middle-drag or two fingers on a trackpad to pan. Use the zoom controls or a physical mouse wheel to zoom. Select and drag objects; double-click or right-click for more actions.',
    },
    {
      key: 'tools',
      target: '[data-tour="canvas-tools"]',
      title: canEditCanvas ? 'Draw and add objects' : 'Find the canvas tools',
      content: !canEditCanvas
        ? 'This rail holds Select, Hand and the drawing tools available to project editors. With view-only access, use it to navigate and inspect the canvas.'
        : compact
        ? 'Tap a shape or text tool, then tap the canvas to place it. Use + for reusable project items and structured models; swipe the rail sideways for every tool.'
        : 'Choose Rectangle, Circle or Text, then click the canvas to place it. Line and Arrow connect ideas; + adds reusable project items and structured models.',
    },
    {
      key: 'explorer',
      target: '[data-tour="project-explorer"]',
      title: 'Navigate the project',
      content: canEditCanvas
        ? 'Open Explorer to browse pages, project items, database models and people. Reusable items can be dragged from Explorer onto the canvas.'
        : 'Open Explorer to browse pages, project items, database models and people in one place.',
    },
    {
      key: 'pages',
      target: compact ? '[data-tour="project-explorer"]' : '[data-tour="page-switcher"]',
      title: 'Switch or create a page',
      content: compact
        ? canCreatePages
          ? 'Open Explorer, then use Boards to switch pages with one tap or create a new canvas page.'
          : 'Open Explorer, then use Boards to switch pages with one tap. Project administrators can create new canvas pages there.'
        : canCreatePages
          ? 'Open the current page name to move between pages. Choose New page at the bottom of this menu to add another canvas.'
          : 'Open the current page name to move between pages. Project administrators can choose New page here to add another canvas.',
    },
    {
      key: 'ai',
      target: '[data-tour="ai-assistant"]',
      title: 'Work with Costruct AI',
      content: canEditCanvas
        ? 'Select canvas objects first for tighter context, then open the assistant to ask questions, plan changes or request governed edits. Proposed changes stay reviewable.'
        : 'Select canvas objects first for tighter context, then open the assistant to ask questions about the project. Editing requests stay unavailable with view-only access.',
    },
  ]
}

function useModalLifecycle(dialogRef: RefObject<HTMLElement>, initialFocusRef: RefObject<HTMLElement>, onDismiss: () => void) {
  const dismissRef = useRef(onDismiss)
  dismissRef.current = onDismiss
  useEffect(() => {
    const previousFocus = document.activeElement as HTMLElement | null
    const background = document.querySelector<HTMLElement>('.workspace')
    background?.setAttribute('inert', '')
    const frame = window.requestAnimationFrame(() => initialFocusRef.current?.focus())
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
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
  }, [dialogRef, initialFocusRef])
}

export function CanvasTourOffer({ compact, canEditCanvas = true, canCreatePages = true, onStart, onDismiss }: { compact: boolean; canEditCanvas?: boolean; canCreatePages?: boolean; onStart: () => void; onDismiss: () => void }) {
  const dialogRef = useRef<HTMLElement>(null)
  const startRef = useRef<HTMLButtonElement>(null)
  useModalLifecycle(dialogRef, startRef, onDismiss)
  return createPortal(<div className={`canvas-tour-offer${compact ? ' is-compact' : ''}`} data-testid="canvas-tour-offer-backdrop">
    <section ref={dialogRef} className="canvas-tour-offer__dialog" role="dialog" aria-modal="true" aria-labelledby="canvas-tour-offer-title" aria-describedby="canvas-tour-offer-description" data-testid="canvas-tour-offer">
      <div className="canvas-tour-offer__rule" />
      <span className="canvas-tour-offer__eyebrow">Five quick steps · about one minute</span>
      <h2 id="canvas-tour-offer-title">Welcome to your first project</h2>
      <p id="canvas-tour-offer-description">{canEditCanvas && canCreatePages
        ? 'See how to move around the canvas, draw and edit objects, find project content, create pages and use Costruct AI.'
        : 'See how to move around the canvas, inspect objects, find project content, switch pages and use Costruct AI within your access.'}</p>
      <div className="canvas-tour-offer__actions">
        <button ref={startRef} type="button" className="canvas-tour-offer__primary" data-testid="start-canvas-tour" onClick={onStart}>Start canvas tour <span aria-hidden="true">→</span></button>
        <button type="button" onClick={onDismiss}>Maybe later</button>
      </div>
    </section>
  </div>, document.body)
}

interface TargetBounds { left: number; top: number; right: number; bottom: number; width: number; height: number }
const clamp = (value: number, minimum: number, maximum: number) => Math.max(minimum, Math.min(maximum, value))

export function CanvasTour({ compact, canEditCanvas = true, canCreatePages = true, onComplete, onDismiss }: { compact: boolean; canEditCanvas?: boolean; canCreatePages?: boolean; onComplete: () => void; onDismiss: () => void }) {
  const steps = useMemo(() => buildCanvasTourSteps(compact, { canEditCanvas, canCreatePages }), [canCreatePages, canEditCanvas, compact])
  const [index, setIndex] = useState(0)
  const [targetBounds, setTargetBounds] = useState<TargetBounds | null>(null)
  const [cardSize, setCardSize] = useState({ width: compact ? 360 : 380, height: 210 })
  const dialogRef = useRef<HTMLElement>(null)
  const nextRef = useRef<HTMLButtonElement>(null)
  const step = steps[index]
  useModalLifecycle(dialogRef, nextRef, onDismiss)

  const measureTarget = useCallback(() => {
    const target = step.target ? document.querySelector<HTMLElement>(step.target) : null
    const rect = target?.getBoundingClientRect()
    if (!rect || rect.width <= 0 || rect.height <= 0) { setTargetBounds(null); return }
    setTargetBounds({ left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom, width: rect.width, height: rect.height })
  }, [step.target])

  useLayoutEffect(() => {
    measureTarget()
    const frame = window.requestAnimationFrame(measureTarget)
    const target = step.target ? document.querySelector<HTMLElement>(step.target) : null
    const observer = target && typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measureTarget) : null
    if (target && observer) observer.observe(target)
    window.addEventListener('resize', measureTarget)
    window.addEventListener('scroll', measureTarget, true)
    return () => {
      window.cancelAnimationFrame(frame)
      observer?.disconnect()
      window.removeEventListener('resize', measureTarget)
      window.removeEventListener('scroll', measureTarget, true)
    }
  }, [measureTarget, step.target])

  useLayoutEffect(() => {
    const measureCard = () => {
      const rect = dialogRef.current?.getBoundingClientRect()
      if (rect?.width && rect.height) setCardSize((current) => (
        Math.abs(current.width - rect.width) < .5 && Math.abs(current.height - rect.height) < .5
          ? current
          : { width: rect.width, height: rect.height }
      ))
    }
    measureCard()
    const frame = window.requestAnimationFrame(measureCard)
    const observer = dialogRef.current && typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measureCard) : null
    if (dialogRef.current && observer) observer.observe(dialogRef.current)
    return () => { window.cancelAnimationFrame(frame); observer?.disconnect() }
  }, [compact, index])

  useEffect(() => { nextRef.current?.focus() }, [index])

  const position = useMemo(() => {
    const viewportWidth = window.innerWidth
    const viewportHeight = window.innerHeight
    const margin = compact ? 12 : 16
    const gap = compact ? 14 : 18
    const maximumLeft = Math.max(margin, viewportWidth - cardSize.width - margin)
    const maximumTop = Math.max(margin, viewportHeight - cardSize.height - margin)
    if (!targetBounds || step.centered) return {
      side: 'center',
      style: {
        left: clamp((viewportWidth - cardSize.width) / 2, margin, maximumLeft),
        top: clamp((viewportHeight - cardSize.height) / 2, margin, maximumTop),
      } as CSSProperties,
    }
    if (compact) {
      const spaceAbove = targetBounds.top - margin
      const spaceBelow = viewportHeight - targetBounds.bottom - margin
      const above = spaceAbove >= cardSize.height + gap || spaceAbove > spaceBelow
      return {
        side: above ? 'above' : 'below',
        style: {
          left: clamp((viewportWidth - cardSize.width) / 2, margin, maximumLeft),
          top: clamp(above ? targetBounds.top - cardSize.height - gap : targetBounds.bottom + gap, margin, maximumTop),
        } as CSSProperties,
      }
    }
    const rightSpace = viewportWidth - targetBounds.right - margin
    const leftSpace = targetBounds.left - margin
    if (rightSpace >= cardSize.width + gap || rightSpace >= leftSpace) return {
      side: 'right',
      style: {
        left: clamp(targetBounds.right + gap, margin, maximumLeft),
        top: clamp(targetBounds.top + targetBounds.height / 2 - cardSize.height / 2, margin, maximumTop),
      } as CSSProperties,
    }
    return {
      side: 'left',
      style: {
        left: clamp(targetBounds.left - cardSize.width - gap, margin, maximumLeft),
        top: clamp(targetBounds.top + targetBounds.height / 2 - cardSize.height / 2, margin, maximumTop),
      } as CSSProperties,
    }
  }, [cardSize.height, cardSize.width, compact, step.centered, targetBounds])

  const isLast = index === steps.length - 1
  const hasSpotlight = Boolean(targetBounds && !step.centered)
  const spotlightStyle = useMemo(() => {
    if (!targetBounds) return undefined
    const left = clamp(targetBounds.left - 6, 4, window.innerWidth - 4)
    const top = clamp(targetBounds.top - 6, 4, window.innerHeight - 4)
    const right = clamp(targetBounds.right + 6, 4, window.innerWidth - 4)
    const bottom = clamp(targetBounds.bottom + 6, 4, window.innerHeight - 4)
    return { left, top, width: Math.max(0, right - left), height: Math.max(0, bottom - top) } as CSSProperties
  }, [targetBounds])
  return createPortal(<div className={`canvas-tour${compact ? ' is-compact' : ''}${hasSpotlight ? ' has-spotlight' : ''}`} data-testid="canvas-tour" data-step={step.key}>
    <div className="canvas-tour__backdrop" />
    {targetBounds && !step.centered && <div className="canvas-tour__spotlight" data-testid="canvas-tour-spotlight" style={spotlightStyle} />}
    <section ref={dialogRef} className="canvas-tour__card" style={position.style} data-side={position.side} role="dialog" aria-modal="true" aria-labelledby="canvas-tour-title" aria-describedby="canvas-tour-content">
      <header>
        <span>Canvas tour · {index + 1} of {steps.length}</span>
        <button type="button" aria-label="Close canvas tour" onClick={onDismiss}>×</button>
      </header>
      <div className="canvas-tour__progress" aria-hidden="true"><i style={{ width: `${((index + 1) / steps.length) * 100}%` }} /></div>
      <h2 id="canvas-tour-title">{step.title}</h2>
      <p id="canvas-tour-content">{step.content}</p>
      <footer>
        <button className="canvas-tour__skip" type="button" onClick={onDismiss}>Skip tour</button>
        <div>
          {index > 0 && <button type="button" onClick={() => setIndex((current) => current - 1)}>Back</button>}
          <button ref={nextRef} className="canvas-tour__next" type="button" onClick={() => isLast ? onComplete() : setIndex((current) => current + 1)}>{isLast ? 'Finish' : 'Next'} <span aria-hidden="true">{isLast ? '✓' : '→'}</span></button>
        </div>
      </footer>
    </section>
  </div>, document.body)
}
