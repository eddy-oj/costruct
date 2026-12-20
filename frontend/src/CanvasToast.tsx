import { useEffect, useRef, useState, type AnimationEvent } from 'react'

const DISPLAY_TIME_MS = 4_000
const EXIT_TIME_MS = 240

interface Props {
  message: string
  onDismiss: () => void
}

export function CanvasToast({ message, onDismiss }: Props) {
  const [closing, setClosing] = useState(false)
  const onDismissRef = useRef(onDismiss)
  onDismissRef.current = onDismiss

  useEffect(() => {
    const timer = window.setTimeout(() => setClosing(true), DISPLAY_TIME_MS)
    return () => window.clearTimeout(timer)
  }, [])

  useEffect(() => {
    if (!closing) return
    const fallback = window.setTimeout(() => onDismissRef.current(), EXIT_TIME_MS)
    return () => window.clearTimeout(fallback)
  }, [closing])

  const finishClosing = (event: AnimationEvent<HTMLDivElement>) => {
    if (closing && event.currentTarget === event.target) onDismissRef.current()
  }

  return <div className={`canvas-toast${closing ? ' is-closing' : ''}`} role="status" aria-live="polite" aria-atomic="true" onAnimationEnd={finishClosing}>
    <span>{message}</span>
    <button type="button" aria-label="Dismiss notification" onClick={() => setClosing(true)}>×</button>
  </div>
}
