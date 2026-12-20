import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api } from './api'
import type { BoardGuide, BoardGuideReference, ModelObject } from './types'
import './BoardGuidePanel.css'

const TEMPLATE = `## Purpose

Explain what this board helps a reader understand and what outcome it supports.

## How to read this board

Describe the main paths, roles, and control points in plain language.

## Example

Give one short, synthetic example that does not expose real project or customer data.

## Current limitations

State what remains unresolved, needs review, or should not yet be treated as authoritative.`

type Draft = {
  title: string
  summary: string
  content: string
  references: Array<Omit<BoardGuideReference, 'available' | 'label' | 'status'>>
}

type DraftReference = Draft['references'][number]
type ReferenceCandidate = { key: string; label: string; reference: DraftReference }

function referenceKey(reference: DraftReference): string {
  return JSON.stringify(reference, Object.keys(reference).sort())
}

function draftFromGuide(guide: BoardGuide | null, boardName: string): Draft {
  return guide ? {
    title: guide.title,
    summary: guide.summary,
    content: guide.content,
    references: guide.references.map(({ available: _available, label: _label, status: _status, ...reference }) => reference),
  } : {
    title: boardName,
    summary: '',
    content: TEMPLATE,
    references: [],
  }
}

function referenceHref(reference: BoardGuideReference, projectId: string): string | null {
  if (!reference.available) return null
  if (reference.type === 'url') return reference.url || null
  if (reference.type === 'board' || reference.type === 'board_node') {
    const board = reference.board_id
    if (!board) return null
    const base = `/projects/${projectId}/boards/${board}`
    return reference.node_id ? `${base}?node=${reference.node_id}` : base
  }
  return null
}

export function BoardGuidePanel({ projectId, boardId, boardName, boardRevision, canWrite, onClose, onSaved }: {
  projectId: string
  boardId: string
  boardName: string
  boardRevision: number
  canWrite: boolean
  onClose: () => void
  onSaved?: () => void
}) {
  const [guide, setGuide] = useState<BoardGuide | null>(null)
  const [loading, setLoading] = useState(true)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState<Draft>(() => draftFromGuide(null, boardName))
  const [savedDraft, setSavedDraft] = useState<Draft>(() => draftFromGuide(null, boardName))
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [referenceCandidates, setReferenceCandidates] = useState<ReferenceCandidate[]>([])
  const [selectedReference, setSelectedReference] = useState('')
  const [referenceUrl, setReferenceUrl] = useState('')
  const [referencesLoading, setReferencesLoading] = useState(false)
  const closeButtonRef = useRef<HTMLButtonElement>(null)
  const panelRef = useRef<HTMLElement>(null)
  const [mobileModal, setMobileModal] = useState(
    () => typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 700px)').matches,
  )
  const dirty = useMemo(() => JSON.stringify(draft) !== JSON.stringify(savedDraft), [draft, savedDraft])
  const close = useCallback(() => {
    if (editing && dirty && !window.confirm('Close the guide and discard your unsaved changes?')) return
    onClose()
  }, [dirty, editing, onClose])

  const load = async () => {
    setLoading(true)
    setError('')
    try {
      const next = await api.boardGuide(projectId, boardId)
      setGuide(next)
      const nextDraft = draftFromGuide(next, boardName)
      setDraft(nextDraft)
      setSavedDraft(nextDraft)
    } catch (caught) {
      if ((caught as Error & { status?: number }).status === 404) {
        setGuide(null)
        const nextDraft = draftFromGuide(null, boardName)
        setDraft(nextDraft)
        setSavedDraft(nextDraft)
      } else setError((caught as Error).message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void load() }, [projectId, boardId])
  useEffect(() => { closeButtonRef.current?.focus() }, [])
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const media = window.matchMedia('(max-width: 700px)')
    const changed = () => setMobileModal(media.matches)
    media.addEventListener('change', changed)
    return () => media.removeEventListener('change', changed)
  }, [])
  useEffect(() => {
    const keydown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        close()
        return
      }
      if (!mobileModal || event.key !== 'Tab' || !panelRef.current) return
      const focusable = [...panelRef.current.querySelectorAll<HTMLElement>('button:not(:disabled),a[href],input:not(:disabled),textarea:not(:disabled),select:not(:disabled),[tabindex]:not([tabindex="-1"])')]
      if (!focusable.length) return
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
    }
    document.addEventListener('keydown', keydown)
    return () => document.removeEventListener('keydown', keydown)
  }, [close, mobileModal])
  useEffect(() => {
    const beforeUnload = (event: BeforeUnloadEvent) => {
      if (!editing || !dirty) return
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', beforeUnload)
    return () => window.removeEventListener('beforeunload', beforeUnload)
  }, [dirty, editing])

  const beginEditing = async () => {
    setEditing(true)
    setReferencesLoading(true)
    try {
      const [boards, definitions, versions, objects] = await Promise.all([
        api.boards(projectId),
        api.bpmnDefinitions(projectId),
        api.projectVersions(projectId),
        api.modelObjects(projectId, { limit: 200 }),
      ])
      const candidates: ReferenceCandidate[] = [
        ...boards.map((item) => ({
          key: `board:${item.id}`,
          label: `Board: ${item.name}`,
          reference: { type: 'board' as const, board_id: item.id },
        })),
        ...definitions.map((item) => ({
          key: `definition:${item.id}:${item.revision}`,
          label: `Process: ${item.name}, revision ${item.revision}`,
          reference: { type: 'definition_revision' as const, definition_id: item.id, revision: item.revision },
        })),
        ...versions.map((item) => ({
          key: `version:${item.id}`,
          label: `Saved version ${item.sequence}: ${item.label}`,
          reference: { type: 'project_version' as const, project_version_id: item.id },
        })),
        ...(objects as ModelObject[]).map((item) => ({
          key: `object:${item.id}`,
          label: `Project item: ${item.name}`,
          reference: { type: 'model_object' as const, model_object_id: item.id },
        })),
      ]
      setReferenceCandidates(candidates)
      setSelectedReference(candidates[0]?.key || '')
    } catch {
      setReferenceCandidates([])
    } finally {
      setReferencesLoading(false)
    }
  }

  const referenceLabel = (reference: DraftReference): string => {
    const existing = guide?.references.find((item) => referenceKey((({ available: _available, label: _label, status: _status, ...target }) => target)(item)) === referenceKey(reference))
    if (existing) return `${existing.label}${existing.status ? ` - ${existing.status}` : ''}`
    return referenceCandidates.find((item) => referenceKey(item.reference) === referenceKey(reference))?.label || `${reference.type.replaceAll('_', ' ')} reference`
  }

  const addReference = (reference: DraftReference) => {
    if (draft.references.length >= 20 || draft.references.some((item) => referenceKey(item) === referenceKey(reference))) return
    setDraft({ ...draft, references: [...draft.references, reference] })
  }

  const save = async () => {
    setError('')
    setSaving(true)
    try {
      const next = await api.putBoardGuide(projectId, boardId, {
        ...draft,
        expected_guide_revision: guide?.revision ?? null,
        expected_board_revision: guide?.current_board_revision ?? boardRevision,
      })
      setGuide(next)
      const nextDraft = draftFromGuide(next, boardName)
      setDraft(nextDraft)
      setSavedDraft(nextDraft)
      setEditing(false)
      onSaved?.()
    } catch (caught) {
      const requestError = caught as Error & { status?: number }
      setError(requestError.status === 409
        ? `${requestError.message} Your local draft is still here. Reload after copying any text you want to keep.`
        : requestError.message)
    } finally {
      setSaving(false)
    }
  }

  return <aside ref={panelRef} className="board-guide-panel" role={mobileModal ? 'dialog' : 'complementary'} aria-modal={mobileModal || undefined} aria-label={`Guide for ${boardName}`}>
    <header className="board-guide-panel__header">
      <div><small>Board guide</small><h2>{guide?.title || boardName}</h2></div>
      <div>{canWrite && !editing && <button type="button" className="board-guide-panel__edit" onClick={() => void beginEditing()}>{guide ? 'Edit' : 'Create guide'}</button>}<button ref={closeButtonRef} type="button" className="board-guide-panel__close" aria-label="Close board guide" onClick={close}>×</button></div>
    </header>
    {loading ? <div className="board-guide-panel__state" role="status">Loading guide…</div>
      : error && !editing && !guide ? <div className="board-guide-panel__state is-error" role="alert"><strong>Guide unavailable</strong><p>{error}</p><button type="button" onClick={() => void load()}>Retry</button></div>
      : editing ? <form className="board-guide-editor" onSubmit={(event) => { event.preventDefault(); void save() }}>
        <label>Title<input value={draft.title} maxLength={200} required onChange={(event) => setDraft({ ...draft, title: event.target.value })} /></label>
        <label>Summary <small>{draft.summary.length}/600</small><textarea value={draft.summary} maxLength={600} required rows={4} onChange={(event) => setDraft({ ...draft, summary: event.target.value })} /></label>
        <label>Guide content <small>{draft.content.length}/30,000</small><textarea className="board-guide-editor__content" value={draft.content} maxLength={30000} rows={18} onChange={(event) => setDraft({ ...draft, content: event.target.value })} /></label>
        <fieldset className="board-guide-reference-editor"><legend>Exact references <small>{draft.references.length}/20</small></legend>
          {draft.references.length ? <ol>{draft.references.map((reference, index) => <li key={referenceKey(reference)}><span>{referenceLabel(reference)}</span><div><button type="button" aria-label={`Move reference ${index + 1} up`} disabled={index === 0} onClick={() => { const next = [...draft.references]; [next[index - 1], next[index]] = [next[index], next[index - 1]]; setDraft({ ...draft, references: next }) }}>↑</button><button type="button" aria-label={`Move reference ${index + 1} down`} disabled={index === draft.references.length - 1} onClick={() => { const next = [...draft.references]; [next[index], next[index + 1]] = [next[index + 1], next[index]]; setDraft({ ...draft, references: next }) }}>↓</button><button type="button" onClick={() => setDraft({ ...draft, references: draft.references.filter((_, itemIndex) => itemIndex !== index) })}>Remove</button></div></li>)}</ol> : <p>No exact references added.</p>}
          <div className="board-guide-reference-editor__add"><label>Add project reference<select value={selectedReference} disabled={referencesLoading || !referenceCandidates.length || draft.references.length >= 20} onChange={(event) => setSelectedReference(event.target.value)}><option value="">{referencesLoading ? 'Loading available references…' : 'Choose a reference'}</option>{referenceCandidates.map((item) => <option key={item.key} value={item.key}>{item.label}</option>)}</select></label><button type="button" disabled={!selectedReference || draft.references.length >= 20} onClick={() => { const candidate = referenceCandidates.find((item) => item.key === selectedReference); if (candidate) addReference(candidate.reference) }}>Add</button></div>
          <div className="board-guide-reference-editor__add"><label>Add safe web link<input type="url" value={referenceUrl} placeholder="https://…" onChange={(event) => setReferenceUrl(event.target.value)} /></label><button type="button" disabled={!referenceUrl.startsWith('https://') || draft.references.length >= 20} onClick={() => { addReference({ type: 'url', url: referenceUrl.trim() }); setReferenceUrl('') }}>Add</button></div>
          <p className="board-guide-reference-editor__help">Labels and status are resolved from current project records when the guide is read. Historical process revisions remain tied to saved project versions.</p>
        </fieldset>
        <p className="board-guide-editor__notice">Saving applies this project change immediately and includes it in the next saved project version.</p>
        {error && <p className="board-guide-panel__error" role="alert">{error}</p>}
        <footer><button type="button" disabled={saving} onClick={() => { setDraft(savedDraft); setEditing(false); setError('') }}>Cancel</button><button type="submit" className="primary-button" disabled={saving || !draft.title.trim() || !draft.summary.trim() || !dirty}>{saving ? 'Saving…' : 'Save guide'}</button></footer>
      </form>
      : guide ? <div className="board-guide-panel__body">
        <section className="board-guide-summary" aria-labelledby="board-guide-summary-heading"><h3 id="board-guide-summary-heading">Summary</h3><p>{guide.summary}</p></section>
        <dl className="board-guide-meta"><div><dt>Status</dt><dd><span className={`board-guide-status is-${guide.freshness}`}>{guide.freshness === 'fresh' ? `Saved against board revision ${guide.source_board_revision}` : `Board is revision ${guide.current_board_revision}; guide saved at ${guide.source_board_revision}`}</span></dd></div><div><dt>Guide revision</dt><dd>{guide.revision}</dd></div><div><dt>Updated</dt><dd>{new Date(guide.updated_at).toLocaleString()}</dd></div></dl>
        <section className="board-guide-references" aria-labelledby="board-guide-references-heading"><h3 id="board-guide-references-heading">References</h3>{guide.references.length ? <ul>{guide.references.map((reference, index) => { const href = referenceHref(reference, projectId); return <li key={`${reference.type}:${index}`} className={reference.available ? '' : 'is-unavailable'}>{href ? <a href={href}>{reference.label}</a> : <span>{reference.label}</span>}<small>{reference.status || 'Not available'}</small></li> })}</ul> : <p>No references have been added.</p>}</section>
        <article className="board-guide-markdown"><Markdown remarkPlugins={[remarkGfm]} components={{ a: ({ href, children }) => <a href={href} target={href?.startsWith('http') ? '_blank' : undefined} rel={href?.startsWith('http') ? 'noreferrer' : undefined}>{children}</a> }}>{guide.content}</Markdown></article>
      </div>
      : <div className="board-guide-panel__state"><strong>No guide yet</strong><p>Create a short guide so new readers can understand this board and AI can retrieve the right explanation quickly.</p>{canWrite && <button type="button" className="primary-button" onClick={() => void beginEditing()}>Create from template</button>}</div>}
  </aside>
}
