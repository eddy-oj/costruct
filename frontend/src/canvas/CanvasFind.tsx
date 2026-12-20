import { useEffect, useMemo, useRef, useState } from 'react'
import type { CanvasFindResult } from './canvasFind'
import { searchCanvasFindIndex } from './canvasFind'

interface Props {
  open: boolean
  query: string
  index: CanvasFindResult[]
  onOpenChange: (open: boolean) => void
  onQueryChange: (query: string) => void
  onReveal: (result: CanvasFindResult) => void
}

const RESULT_WINDOW = 100

export function CanvasFind({ open, query, index, onOpenChange, onQueryChange, onReveal }: Props) {
  const rootRef = useRef<HTMLElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const previousFocusRef = useRef<HTMLElement | null>(null)
  const wasOpenRef = useRef(false)
  const [activeIndex, setActiveIndex] = useState(0)
  const [activatedResultId, setActivatedResultId] = useState<string | null>(null)
  const results = useMemo(() => searchCanvasFindIndex(index, query), [index, query])

  useEffect(() => {
    setActiveIndex(0)
    setActivatedResultId(null)
  }, [index, query])

  useEffect(() => {
    if (!results.length) setActiveIndex(0)
    else setActiveIndex((current) => Math.min(current, results.length - 1))
  }, [results.length])

  useEffect(() => {
    const onShortcut = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.altKey || event.key.toLocaleLowerCase() !== 'f') return
      if (document.querySelector('[aria-modal="true"]')) return
      event.preventDefault()
      if (!open) previousFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
      onOpenChange(true)
      requestAnimationFrame(() => {
        inputRef.current?.focus()
        inputRef.current?.select()
      })
    }
    window.addEventListener('keydown', onShortcut, true)
    return () => window.removeEventListener('keydown', onShortcut, true)
  }, [onOpenChange, open])

  useEffect(() => {
    if (open && !wasOpenRef.current) {
      previousFocusRef.current ||= document.activeElement instanceof HTMLElement ? document.activeElement : null
      inputRef.current?.focus()
      inputRef.current?.select()
    }
    if (!open && wasOpenRef.current) {
      const previousFocus = previousFocusRef.current
      previousFocusRef.current = null
      previousFocus?.focus()
    }
    wasOpenRef.current = open
  }, [open])

  const close = () => onOpenChange(false)
  const revealAt = (indexToReveal: number) => {
    if (!results.length) return
    const next = (indexToReveal + results.length) % results.length
    const result = results[next]
    setActiveIndex(next)
    setActivatedResultId(result.id)
    onReveal(result)
    requestAnimationFrame(() => inputRef.current?.focus())
  }
  const cycle = (direction: 1 | -1) => {
    if (!results.length) return
    const activatedIndex = activatedResultId ? results.findIndex((result) => result.id === activatedResultId) : -1
    revealAt((activatedIndex >= 0 ? activatedIndex : activeIndex) + direction)
  }
  const activeResult = results[activeIndex]
  const windowStart = results.length <= RESULT_WINDOW
    ? 0
    : Math.max(0, Math.min(activeIndex - Math.floor(RESULT_WINDOW / 2), results.length - RESULT_WINDOW))
  const visibleResults = results.slice(windowStart, windowStart + RESULT_WINDOW)

  if (!open) return null
  const resultStatus = query.trim()
    ? results.length ? `${results.length} ${results.length === 1 ? 'match' : 'matches'}` : 'No matches'
    : 'Type to search this board'

  return <section ref={rootRef} className="canvas-find" role="search" aria-label="Find on current board" onKeyDown={(event) => {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      close()
      return
    }
    if (!results.length) return
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActiveIndex((current) => (current + 1) % results.length)
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActiveIndex((current) => (current - 1 + results.length) % results.length)
    } else if (event.key === 'Enter') {
      event.preventDefault()
      if (activeResult?.id !== activatedResultId) revealAt(activeIndex)
      else cycle(event.shiftKey ? -1 : 1)
    }
  }}>
    <div className="canvas-find__bar">
      <span className="canvas-find__icon" aria-hidden="true">⌕</span>
      <input
        ref={inputRef}
        type="search"
        role="combobox"
        aria-label="Find on current board"
        aria-expanded={Boolean(query.trim())}
        aria-controls="canvas-find-results"
        aria-activedescendant={activeResult ? `canvas-find-result-${activeIndex}` : undefined}
        aria-autocomplete="list"
        autoComplete="off"
        spellCheck={false}
        placeholder="Find canvas objects, DBML, BPMN, timelines…"
        value={query}
        onChange={(event) => onQueryChange(event.target.value)}
      />
      <output aria-live="polite">{resultStatus}</output>
      <button type="button" aria-label="Previous match" title="Previous match (Shift+Enter)" disabled={!results.length} onClick={() => cycle(-1)}>↑</button>
      <button type="button" aria-label="Next match" title="Next match (Enter)" disabled={!results.length} onClick={() => cycle(1)}>↓</button>
      <button type="button" className="canvas-find__close" aria-label="Close find" onClick={close}>×</button>
    </div>
    {query.trim() && <div id="canvas-find-results" className="canvas-find__results" role="listbox" aria-label="Find results">
      {!results.length && <div className="canvas-find__empty"><strong>No matches on this board</strong><span>Hidden layers and objects are not included.</span></div>}
      {windowStart > 0 && <div className="canvas-find__window-note" role="presentation">{windowStart} earlier matches</div>}
      {visibleResults.map((result, offset) => {
        const resultIndex = windowStart + offset
        return <button
          id={`canvas-find-result-${resultIndex}`}
          key={result.id}
          type="button"
          role="option"
          aria-selected={resultIndex === activeIndex}
          className={`${resultIndex === activeIndex ? 'is-active' : ''} ${result.id === activatedResultId ? 'is-revealed' : ''}`.trim()}
          onMouseEnter={() => setActiveIndex(resultIndex)}
          onClick={() => revealAt(resultIndex)}
        >
          <span className={`canvas-find__category canvas-find__category--${result.category.toLocaleLowerCase()}`}>{result.category}</span>
          <span className="canvas-find__result-text"><strong>{result.label}</strong><small>{result.typeLabel}{result.context ? ` · ${result.context}` : ''}</small></span>
          <i aria-hidden="true">↗</i>
        </button>
      })}
      {windowStart + visibleResults.length < results.length && <div className="canvas-find__window-note" role="presentation">{results.length - windowStart - visibleResults.length} later matches</div>}
    </div>}
  </section>
}
