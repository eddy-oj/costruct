import { FormEvent, useEffect, useState } from 'react'
import { api } from './api'
import type { ModelObject, ProjectDocument, ProjectDocumentSummary } from './types'
import './ProjectDocumentsDialog.css'

function MarkdownPreview({ content }: { content: string }) {
  const lines = content.split('\n')
  let inCode = false
  return <article className="project-document-preview" aria-label="Document preview">
    {lines.map((line, index) => {
      if (line.trim().startsWith('```')) {
        inCode = !inCode
        return null
      }
      if (inCode) return <pre key={index}><code>{line || ' '}</code></pre>
      if (line.startsWith('### ')) return <h3 key={index}>{line.slice(4)}</h3>
      if (line.startsWith('## ')) return <h2 key={index}>{line.slice(3)}</h2>
      if (line.startsWith('# ')) return <h1 key={index}>{line.slice(2)}</h1>
      if (/^[-*] /.test(line)) return <div className="project-document-preview__list-item" key={index}>• <span>{line.slice(2)}</span></div>
      if (/^\d+\. /.test(line)) return <div className="project-document-preview__list-item" key={index}><span>{line.match(/^\d+\./)?.[0]}</span> <span>{line.replace(/^\d+\. /, '')}</span></div>
      return line ? <p key={index}>{line}</p> : <br key={index} />
    })}
  </article>
}

export function ProjectDocumentsDialog({
  projectId,
  modelObjects,
  canWrite,
  initialModelObjectId = null,
  initialDocumentId = null,
  realtimeRevision = 0,
  onClose,
}: {
  projectId: string
  modelObjects: ModelObject[]
  canWrite: boolean
  initialModelObjectId?: string | null
  initialDocumentId?: string | null
  realtimeRevision?: number
  onClose: () => void
}) {
  const [documents, setDocuments] = useState<ProjectDocumentSummary[]>([])
  const [query, setQuery] = useState('')
  const [selectedId, setSelectedId] = useState<string | null>(initialDocumentId)
  const [loadedDocument, setLoadedDocument] = useState<ProjectDocument | null>(null)
  const [creating, setCreating] = useState(false)
  const [title, setTitle] = useState('')
  const [content, setContent] = useState('')
  const [modelObjectId, setModelObjectId] = useState<string | null>(initialModelObjectId)
  const [mode, setMode] = useState<'edit' | 'preview'>('edit')
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const loadList = async (search = query) => {
    const next = await api.documents(projectId, search)
    setDocuments(next)
    return next
  }

  useEffect(() => {
    let current = true
    const timer = window.setTimeout(() => {
      setLoading(true)
      void api.documents(projectId, query).then((next) => {
        if (!current) return
        setDocuments(next)
        if (!creating && selectedId && !next.some((document) => document.id === selectedId)) setSelectedId(null)
      }).catch((caught) => current && setError((caught as Error).message)).finally(() => current && setLoading(false))
    }, query ? 220 : 0)
    return () => { current = false; window.clearTimeout(timer) }
  }, [projectId, query])

  useEffect(() => {
    if (creating || !selectedId) {
      if (!creating) setLoadedDocument(null)
      return
    }
    let current = true
    setLoading(true)
    void api.document(projectId, selectedId).then((document) => {
      if (!current) return
      setLoadedDocument(document)
      setTitle(document.title)
      setContent(document.content)
      setModelObjectId(document.model_object_id)
    }).catch((caught) => current && setError((caught as Error).message)).finally(() => current && setLoading(false))
    return () => { current = false }
  }, [projectId, selectedId, creating])

  useEffect(() => {
    if (!realtimeRevision) return
    let current = true
    const dirty = Boolean(loadedDocument) && (
      title !== loadedDocument!.title
      || content !== loadedDocument!.content
      || modelObjectId !== loadedDocument!.model_object_id
    )
    void loadList().then((next) => {
      if (!current || creating || busy || dirty || !selectedId) return
      if (!next.some((document) => document.id === selectedId)) {
        setSelectedId(null)
        setLoadedDocument(null)
        return
      }
      void api.document(projectId, selectedId).then((document) => {
        if (!current) return
        setLoadedDocument(document)
        setTitle(document.title)
        setContent(document.content)
        setModelObjectId(document.model_object_id)
      }).catch(() => undefined)
    }).catch(() => undefined)
    return () => { current = false }
    // This effect is intentionally keyed only by the server revision. Local
    // form edits must not trigger a remote refresh that overwrites the draft.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [realtimeRevision])

  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => event.key === 'Escape' && !busy && onClose()
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [busy, onClose])

  const beginDocument = () => {
    setCreating(true)
    setSelectedId(null)
    setLoadedDocument(null)
    setTitle('Untitled document')
    setContent('# Untitled document\n\n')
    setModelObjectId(initialModelObjectId)
    setMode('edit')
    setError('')
  }

  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (!title.trim()) return
    setBusy(true)
    setError('')
    try {
      const saved = creating
        ? await api.createDocument(projectId, { title: title.trim(), content, model_object_id: modelObjectId })
        : await api.updateDocument(projectId, selectedId!, { title: title.trim(), content, model_object_id: modelObjectId })
      setCreating(false)
      setLoadedDocument(saved)
      setSelectedId(saved.id)
      await loadList()
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (!selectedId || !window.confirm(`Delete “${title}”? It can still be recovered through a saved project version.`)) return
    setBusy(true)
    setError('')
    try {
      await api.deleteDocument(projectId, selectedId)
      setSelectedId(null)
      setLoadedDocument(null)
      setTitle('')
      setContent('')
      await loadList()
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const hasEditor = creating || Boolean(loadedDocument)
  return <div className="dialog-backdrop project-documents-backdrop" onMouseDown={(event) => event.target === event.currentTarget && !busy && onClose()}>
    <section className="project-documents-dialog" role="dialog" aria-modal="true" aria-labelledby="project-documents-title">
      <header>
        <div><span>Project knowledge</span><h2 id="project-documents-title">Documentation</h2><p>Search project guidance and documentation attached to reusable model items.</p></div>
        <button type="button" aria-label="Close documentation" onClick={onClose}>×</button>
      </header>
      <div className="project-documents-layout">
        <aside>
          <div className="project-documents-search">
            <input aria-label="Search documentation" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search title or content" />
            {canWrite && <button className="primary-button" type="button" onClick={beginDocument}>＋ New</button>}
          </div>
          {loading && !documents.length && <p className="project-documents-empty">Loading documentation…</p>}
          {!loading && !documents.length && <p className="project-documents-empty">{query ? 'No documents match this search.' : 'No documentation yet.'}</p>}
          <nav aria-label="Project documents">
            {documents.map((document) => <button key={document.id} type="button" className={selectedId === document.id ? 'active' : ''} onClick={() => { setCreating(false); setSelectedId(document.id); setMode('preview') }}>
              <strong>{document.title}</strong>
              <span>{document.linked_object_name || 'Project document'}</span>
              <small>{document.content_preview || 'Empty document'}</small>
            </button>)}
          </nav>
        </aside>
        <section className="project-documents-editor" aria-label="Document editor">
          {!hasEditor && <div className="project-documents-welcome"><i>¶</i><h3>Select a document</h3><p>Choose documentation from the list{canWrite ? ' or create a new project or element document' : ''}.</p></div>}
          {hasEditor && <form onSubmit={save}>
            <div className="project-document-toolbar">
              <div role="tablist" aria-label="Document mode"><button type="button" role="tab" aria-selected={mode === 'edit'} className={mode === 'edit' ? 'active' : ''} onClick={() => setMode('edit')}>Edit</button><button type="button" role="tab" aria-selected={mode === 'preview'} className={mode === 'preview' ? 'active' : ''} onClick={() => setMode('preview')}>Preview</button></div>
              <span>{content.length.toLocaleString()} characters</span>
            </div>
            <label>Title<input aria-label="Document title" value={title} maxLength={200} disabled={!canWrite} onChange={(event) => setTitle(event.target.value)} /></label>
            <label>Attached item<select aria-label="Attached item" value={modelObjectId || ''} disabled={!canWrite} onChange={(event) => setModelObjectId(event.target.value || null)}><option value="">Project-level document</option>{modelObjects.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.object_type}</option>)}</select></label>
            {mode === 'edit'
              ? <label className="project-document-content">Markdown content<textarea aria-label="Document content" value={content} maxLength={200000} disabled={!canWrite} onChange={(event) => setContent(event.target.value)} /></label>
              : <MarkdownPreview content={content} />}
            {error && <p className="project-documents-error" role="alert">{error}</p>}
            {canWrite && <footer>{!creating && <button className="danger" type="button" disabled={busy} onClick={() => void remove()}>Delete</button>}<span /><button type="submit" className="primary-button" disabled={busy || !title.trim()}>{busy ? 'Saving…' : creating ? 'Create document' : 'Save changes'}</button></footer>}
          </form>}
        </section>
      </div>
    </section>
  </div>
}
