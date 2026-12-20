import { useEffect, useRef, useState } from 'react'

export type BpmnPlacementMode = 'entire' | 'reference'

export function BpmnPlacementChoiceModal({ processName, onChoose, onClose }: {
  processName: string
  onChoose: (mode: BpmnPlacementMode) => void | Promise<void>
  onClose: () => void
}) {
  const [busy, setBusy] = useState<BpmnPlacementMode | null>(null)
  const [error, setError] = useState('')
  const firstChoiceRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    firstChoiceRef.current?.focus()
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [busy, onClose])

  const choose = async (mode: BpmnPlacementMode) => {
    setBusy(mode)
    setError('')
    try {
      await onChoose(mode)
    } catch (reason) {
      setError((reason as Error).message)
      setBusy(null)
    }
  }

  return <div className="dialog-backdrop" onMouseDown={(event) => event.target === event.currentTarget && !busy && onClose()}>
    <section className="bpmn-placement-choice" role="dialog" aria-modal="true" aria-labelledby="bpmn-placement-choice-title" aria-describedby="bpmn-placement-choice-description">
      <header>
        <div><span>BPMN process</span><h2 id="bpmn-placement-choice-title">How should this process be added?</h2><p id="bpmn-placement-choice-description">Choose whether to place the complete editable diagram or a compact reusable reference to <strong>{processName}</strong>.</p></div>
        <button type="button" aria-label="Close BPMN placement options" disabled={Boolean(busy)} onClick={onClose}>×</button>
      </header>
      <div className="bpmn-placement-choice__options">
        <button ref={firstChoiceRef} type="button" disabled={Boolean(busy)} onClick={() => void choose('entire')}>
          <span className="bpmn-placement-choice__mark" aria-hidden="true">▦</span>
          <span><strong>Add entire diagram</strong><small>Place the process container, lanes, elements, and flows on this canvas.</small></span>
          <i aria-hidden="true">{busy === 'entire' ? '…' : '→'}</i>
        </button>
        <button type="button" disabled={Boolean(busy)} onClick={() => void choose('reference')}>
          <span className="bpmn-placement-choice__mark" aria-hidden="true">◇</span>
          <span><strong>Add as reference</strong><small>Place one compact node linked to the reusable BPMN process item.</small></span>
          <i aria-hidden="true">{busy === 'reference' ? '…' : '→'}</i>
        </button>
        {error && <p role="alert">{error}</p>}
      </div>
      <footer><button type="button" disabled={Boolean(busy)} onClick={onClose}>Cancel</button></footer>
    </section>
  </div>
}
