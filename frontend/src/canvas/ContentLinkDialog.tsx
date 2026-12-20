import { FormEvent, useState } from 'react'
import type { BoardSummary, CanvasNode, ContentLink } from '../types'
import { CONTENT_LINKS_KEY, MAX_CONTENT_LINKS, contentLinks } from '../contentLinks'
import { nodeLinkDisplay, type NodeLinkDisplay } from './nodeCardFeatures'

type Draft = ContentLink & { error?: string }

function newLink(kind: ContentLink['kind'], boardId = ''): Draft {
  return { id: crypto.randomUUID(), label: '', kind, ...(kind === 'url' ? { url: '' } : { boardId }) }
}

export function ContentLinkDialog({ node, boards, onClose, onSave }: {
  node: CanvasNode
  boards: BoardSummary[]
  onClose: () => void
  onSave: (payload: Record<string, unknown>) => void
}) {
  const [drafts, setDrafts] = useState<Draft[]>(() => contentLinks(node).map((item) => ({ ...item })))
  const [display, setDisplay] = useState<NodeLinkDisplay>(() => nodeLinkDisplay(node))
  const update = (index: number, patch: Partial<Draft>) => setDrafts((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, ...patch, error: undefined } : item))
  const submit = (event: FormEvent) => {
    event.preventDefault()
    let invalid = false
    const next = drafts.map((item) => {
      const label = item.label.trim()
      if (item.kind === 'url') {
        try {
          const parsed = new URL(String(item.url || ''))
          if (!['http:', 'https:'].includes(parsed.protocol) || parsed.username || parsed.password) throw new Error()
          return { id: item.id, label: label || parsed.hostname, kind: item.kind, url: parsed.toString() } satisfies ContentLink
        } catch {
          invalid = true
          return { ...item, error: 'Enter a valid HTTP or HTTPS address without embedded credentials.' }
        }
      }
      if (!item.boardId) {
        invalid = true
        return { ...item, error: 'Choose a destination board.' }
      }
      return { id: item.id, label: label || boards.find((board) => board.id === item.boardId)?.name || 'Linked board', kind: item.kind, boardId: item.boardId, ...(item.nodeId ? { nodeId: item.nodeId } : {}) } satisfies ContentLink
    })
    if (invalid) {
      setDrafts(next as Draft[])
      return
    }
    const payload = { ...node.payload }
    if (next.length) payload[CONTENT_LINKS_KEY] = next
    else delete payload[CONTENT_LINKS_KEY]
    if (display === 'list' && next.length) payload.linkDisplay = 'list'
    else delete payload.linkDisplay
    onSave(payload)
  }

  return <div className="dialog-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
    <form className="insert-dialog content-link-dialog" role="dialog" aria-modal="true" aria-labelledby="content-link-title" onSubmit={submit}>
      <header className="bpmn-dialog__header"><div><span>Canvas navigation</span><h2 id="content-link-title">Links for {node.label.text || 'selected element'}</h2></div><button type="button" aria-label="Close" onClick={onClose}>×</button></header>
      <p>Link this element—including BPMN steps—to another board or to a web page.</p>
      <div className="content-link-dialog__list">
        {drafts.map((item, index) => <fieldset key={item.id}>
          <legend>{item.kind === 'url' ? 'Web link' : item.kind === 'process' ? 'Process link' : 'Board link'}</legend>
          <label>Link label<input value={item.label} placeholder="Optional label" onChange={(event) => update(index, { label: event.target.value })} /></label>
          {item.kind === 'url'
            ? <label>Web address<input type="url" value={item.url || ''} placeholder="https://…" onChange={(event) => update(index, { url: event.target.value })} /></label>
            : <label>Destination board<select value={item.boardId || ''} onChange={(event) => update(index, { boardId: event.target.value })}><option value="">Choose a board…</option>{boards.map((board) => <option key={board.id} value={board.id}>{board.name}</option>)}</select></label>}
          {item.error && <small className="form-error" role="alert">{item.error}</small>}
          <button type="button" className="danger" onClick={() => setDrafts((current) => current.filter((_, itemIndex) => itemIndex !== index))}>Remove link</button>
        </fieldset>)}
        {!drafts.length && <p>No links are attached to this element.</p>}
      </div>
      {node.node_type !== 'icon' && <fieldset className="content-link-dialog__display">
        <legend>Show links as</legend>
        <label><input type="radio" name="content-link-display" value="button" checked={display === 'button'} onChange={() => setDisplay('button')} /><span><strong>Button</strong><small>A compact “Links” button in the corner of the item.</small></span></label>
        <label><input type="radio" name="content-link-display" value="list" checked={display === 'list'} onChange={() => setDisplay('list')} /><span><strong>List on card</strong><small>Each link as its own row along the bottom. Falls back to the button if the item is too small.</small></span></label>
      </fieldset>}
      <div className="content-link-dialog__add">
        <button type="button" disabled={drafts.length >= MAX_CONTENT_LINKS} onClick={() => setDrafts((current) => [...current, newLink('board', boards[0]?.id)])}>Add board link</button>
        <button type="button" disabled={drafts.length >= MAX_CONTENT_LINKS} onClick={() => setDrafts((current) => [...current, newLink('process', boards[0]?.id)])}>Add process link</button>
        <button type="button" disabled={drafts.length >= MAX_CONTENT_LINKS} onClick={() => setDrafts((current) => [...current, newLink('url')])}>Add web link</button>
      </div>
      <footer><button type="button" onClick={onClose}>Cancel</button><button className="primary-button">Save links</button></footer>
    </form>
  </div>
}
