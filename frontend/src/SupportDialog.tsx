import { FormEvent, useEffect, useRef, useState } from 'react'
import { api, type SupportAssistantMessage, type SupportTicket, type SupportTicketDraft } from './api'
import { shouldAutoFocusModalInput } from './modalInputFocus'
import './SupportDialog.css'

const FOCUSABLE = 'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

export type SupportSurface = 'public_home' | 'mission_control' | 'project_editor' | 'pricing' | 'application'

const SURFACE_PLACEHOLDER: Record<SupportSurface, string> = {
  public_home: 'Ask about co:struct, plans, or getting started…',
  mission_control: 'Ask about projects, milestones, access, or billing…',
  project_editor: 'Ask about this project, canvas, versions, or AI…',
  pricing: 'Ask about plans, billing, or AI credit…',
  application: 'Ask a co:struct product question…',
}

interface SupportDialogProps {
  organizationId?: string
  projectId?: string
  projectName?: string
  publicMode?: boolean
  floating?: boolean
  open?: boolean
  surface?: SupportSurface
  onClose: () => void
}

export function SupportDialog({ organizationId, projectId, projectName, publicMode = false, floating = false, open = true, surface, onClose }: SupportDialogProps) {
  const resolvedSurface: SupportSurface = surface || (publicMode
    ? 'public_home'
    : projectId || window.location.pathname.includes('/boards/')
      ? 'project_editor'
      : window.location.pathname === '/projects'
        ? 'mission_control'
        : window.location.pathname === '/pricing'
          ? 'pricing'
          : 'application')
  const [view, setView] = useState<'assistant' | 'cases'>('assistant')
  const [messages, setMessages] = useState<SupportAssistantMessage[]>([])
  const [question, setQuestion] = useState('')
  const [suggestTicket, setSuggestTicket] = useState(false)
  const [ticketIntake, setTicketIntake] = useState(false)
  const [ticketDraft, setTicketDraft] = useState<SupportTicketDraft | null>(null)
  const [tickets, setTickets] = useState<SupportTicket[]>([])
  const [manualTicketOpen, setManualTicketOpen] = useState(false)
  const [subject, setSubject] = useState('')
  const [description, setDescription] = useState('')
  const [replyingTo, setReplyingTo] = useState('')
  const [reply, setReply] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [caseNotice, setCaseNotice] = useState('')
  const [compactLayout, setCompactLayout] = useState(() => typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 720px)').matches)
  const dialogRef = useRef<HTMLElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)
  const messagesRef = useRef<HTMLOListElement>(null)
  const questionRef = useRef<HTMLTextAreaElement>(null)
  const subjectRef = useRef<HTMLInputElement>(null)
  const caseWriteVersionRef = useRef(0)
  const busyRef = useRef(busy)
  const onCloseRef = useRef(onClose)
  busyRef.current = busy
  onCloseRef.current = onClose

  const pageContext = () => ({
    path: window.location.pathname,
    surface: resolvedSurface,
    ...(organizationId ? { organization_id: organizationId } : {}),
    ...(projectId ? { project_id: projectId } : {}),
    ...(projectName ? { project_name: projectName } : {}),
  })

  const loadTickets = async () => {
    if (publicMode) return
    const writeVersion = caseWriteVersionRef.current
    try {
      const loaded = await api.supportTickets()
      setTickets((current) => {
        if (writeVersion === caseWriteVersionRef.current) return loaded
        const currentIds = new Set(current.map((ticket) => ticket.id))
        return [...current, ...loaded.filter((ticket) => !currentIds.has(ticket.id))]
      })
    }
    catch (failure) { setError((failure as Error).message) }
  }

  useEffect(() => { if (open) void loadTickets() }, [open, publicMode])
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const media = window.matchMedia('(max-width: 720px)')
    const updateLayout = () => setCompactLayout(media.matches)
    updateLayout()
    if (typeof media.addEventListener === 'function') {
      media.addEventListener('change', updateLayout)
      return () => media.removeEventListener('change', updateLayout)
    }
    media.addListener(updateLayout)
    return () => media.removeListener(updateLayout)
  }, [])
  useEffect(() => {
    if (!open) return
    const modal = !floating || compactLayout
    const previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const frame = window.requestAnimationFrame(() => {
      if (compactLayout || !shouldAutoFocusModalInput()) closeRef.current?.focus()
      else questionRef.current?.focus()
    })
    const handleKeyboard = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        if (!busyRef.current) onCloseRef.current()
        return
      }
      if (event.key !== 'Tab' || !modal || !dialogRef.current) return
      const controls = [...dialogRef.current.querySelectorAll<HTMLElement>(FOCUSABLE)]
      if (!controls.length) {
        event.preventDefault()
        dialogRef.current.focus()
        return
      }
      const first = controls[0]
      const last = controls.at(-1)!
      const active = document.activeElement
      if (event.shiftKey && (active === first || !dialogRef.current.contains(active))) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && (active === last || !dialogRef.current.contains(active))) {
        event.preventDefault()
        first.focus()
      }
    }
    document.addEventListener('keydown', handleKeyboard, true)
    return () => {
      window.cancelAnimationFrame(frame)
      document.removeEventListener('keydown', handleKeyboard, true)
      previouslyFocused?.focus()
    }
  }, [compactLayout, floating, open])
  useEffect(() => {
    if (!open || view !== 'assistant' || !messagesRef.current) return
    messagesRef.current.scrollTop = messagesRef.current.scrollHeight
  }, [busy, messages, open, view])

  const sendMessage = async (message: string, mode: 'assistant' | 'ticket' = ticketIntake ? 'ticket' : 'assistant') => {
    const trimmed = message.trim()
    if (!trimmed || busy) return
    const history = messages.slice(-10)
    setMessages((current) => [...current, { role: 'user', content: trimmed }])
    setQuestion('')
    setBusy(true)
    setError('')
    setCaseNotice('')
    try {
      if (mode === 'ticket') {
        setTicketIntake(true)
        const result = await api.refineSupportTicket(trimmed, history, pageContext())
        setMessages((current) => [...current, { role: 'assistant', content: result.response }])
        if (result.cancelled) {
          setTicketIntake(false)
          setTicketDraft(null)
          setSuggestTicket(false)
        } else {
          setTicketDraft(result.ready ? result.ticket_data : null)
        }
      } else {
        const result = await api.askSupportAssistant(trimmed, history, pageContext())
        setMessages((current) => [...current, { role: 'assistant', content: result.response }])
        setSuggestTicket(result.suggest_ticket)
      }
    } catch (failure) { setError((failure as Error).message) }
    finally { setBusy(false) }
  }

  const ask = (event: FormEvent) => {
    event.preventDefault()
    void sendMessage(question)
  }

  const startTicketIntake = () => {
    setTicketDraft(null)
    setSuggestTicket(false)
    void sendMessage('Help me raise a ticket', 'ticket')
  }

  const openManualTicket = () => {
    setManualTicketOpen(true)
    window.requestAnimationFrame(() => {
      if (shouldAutoFocusModalInput()) subjectRef.current?.focus()
      else closeRef.current?.focus()
    })
  }

  const openAiTicketIntake = () => {
    setManualTicketOpen(false)
    setView('assistant')
    if (!ticketIntake) startTicketIntake()
  }

  const raiseTicket = async () => {
    if (!ticketDraft) return
    setBusy(true)
    setError('')
    try {
      const created = await api.createSupportTicket({
        ...(organizationId ? { organization_id: organizationId } : {}),
        subject: ticketDraft.subject,
        description: ticketDraft.description,
        priority: ticketDraft.priority,
      })
      caseWriteVersionRef.current += 1
      setTickets((current) => [created, ...current.filter((ticket) => ticket.id !== created.id)])
      setTicketDraft(null)
      setTicketIntake(false)
      setSuggestTicket(false)
      setCaseNotice('Your case was raised and is now in My cases.')
      setView('cases')
    } catch (failure) { setError((failure as Error).message) }
    finally { setBusy(false) }
  }

  const create = async (event: FormEvent) => {
    event.preventDefault()
    if (subject.trim().length < 3 || description.trim().length < 10) return
    setBusy(true)
    setError('')
    try {
      const created = await api.createSupportTicket({
        ...(organizationId ? { organization_id: organizationId } : {}),
        subject: subject.trim(),
        description: description.trim(),
      })
      caseWriteVersionRef.current += 1
      setTickets((current) => [created, ...current.filter((ticket) => ticket.id !== created.id)])
      setSubject('')
      setDescription('')
      setManualTicketOpen(false)
      setCaseNotice('Your case was raised and is now in My cases.')
    } catch (failure) { setError((failure as Error).message) }
    finally { setBusy(false) }
  }

  const sendReply = async (ticket: SupportTicket) => {
    if (!reply.trim()) return
    setBusy(true)
    setError('')
    try {
      const updated = await api.commentSupportTicket(ticket.id, reply.trim())
      caseWriteVersionRef.current += 1
      setTickets((current) => current.map((item) => item.id === updated.id ? updated : item))
      setReply('')
      setReplyingTo('')
    } catch (failure) { setError((failure as Error).message) }
    finally { setBusy(false) }
  }

  const modal = !floating || compactLayout
  return <div hidden={!open} className={`support-backdrop${floating ? ' support-backdrop--floating' : ''}`} onMouseDown={(event) => event.target === event.currentTarget && !busy && onClose()}>
    <section ref={dialogRef} tabIndex={-1} className={`support-dialog${floating ? ' support-dialog--floating' : ''}`} data-testid={floating ? 'support-chat-panel' : undefined} role="dialog" aria-modal={modal ? true : undefined} aria-labelledby="support-title">
      <header><h2 id="support-title">Support chat</h2><button ref={closeRef} type="button" aria-label="Close support" onClick={onClose}>×</button></header>
      {!publicMode && <nav className="support-tabs" aria-label="Support views">
        <button type="button" aria-current={view === 'assistant' ? 'page' : undefined} onClick={() => setView('assistant')}>Chat</button>
        <button type="button" aria-current={view === 'cases' ? 'page' : undefined} onClick={() => { setView('cases'); void loadTickets() }}>My cases <span>{tickets.length}</span></button>
      </nav>}
      {view === 'assistant' && <section className="support-assistant" aria-label="Support conversation">
        <div className="support-suggestions" aria-label="Suggested prompts">
          {!publicMode && <button type="button" disabled={busy || ticketIntake} onClick={startTicketIntake}>{ticketIntake ? 'Ticket intake active' : 'Help me raise a ticket'}</button>}
          <button type="button" disabled={busy || ticketIntake} onClick={() => void sendMessage('What can I do on this page?', 'assistant')}>What can I do on this page?</button>
        </div>
        <ol ref={messagesRef} className="support-messages" aria-live="polite">
          {!messages.length && <li className="support-empty">Choose a prompt or ask a product question below.</li>}
          {messages.map((item, index) => <li key={`${item.role}-${index}`} className={`support-message support-message--${item.role}`}><span>{item.role === 'user' ? 'You' : 'co:struct'}</span><p>{item.content}</p></li>)}
          {busy && <li className="support-message support-message--assistant"><span>co:struct</span><p>Thinking…</p></li>}
        </ol>
        {ticketDraft && <section className="support-ticket-preview" aria-label="Support case draft">
          <div><small>Ready to raise · {ticketDraft.priority} priority</small><strong>{ticketDraft.subject}</strong><p>{ticketDraft.description}</p></div>
          <button type="button" disabled={busy} onClick={() => void raiseTicket()}>{busy ? 'Raising…' : 'Raise ticket'}</button>
        </section>}
        {!publicMode && suggestTicket && !ticketIntake && <button className="support-escalate" type="button" disabled={busy} onClick={startTicketIntake}>Turn this chat into a case</button>}
        <form className="support-ask" onSubmit={ask}><label><span className="sr-only">Message support chat</span><textarea ref={questionRef} aria-label="Message support chat" value={question} rows={2} maxLength={4000} placeholder={ticketIntake ? 'Describe the issue or answer the question…' : SURFACE_PLACEHOLDER[resolvedSurface]} onChange={(event) => setQuestion(event.target.value)} onKeyDown={(event) => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit() } }} /></label><button type="submit" disabled={busy || !question.trim()}>Send</button></form>
      </section>}
      {view === 'cases' && <section className="support-cases" aria-label="Support cases">
        {caseNotice && <p className="support-notice" role="status">{caseNotice}</p>}
        <section className="support-case-actions" aria-labelledby="support-case-actions-title">
          <div className="support-case-actions__copy">
            <span>Private support</span>
            <h3 id="support-case-actions-title">How would you like to raise your ticket?</h3>
            <p>Write it yourself, or let the support assistant ask focused questions and prepare a draft for your review.</p>
          </div>
          <div className="support-case-actions__buttons" role="group" aria-label="Ticket creation options">
            <button type="button" aria-label="Raise ticket (no AI)" aria-expanded={manualTicketOpen} onClick={openManualTicket}>
              <i aria-hidden="true">↗</i>
              <span><strong>Raise ticket (no AI)</strong><small>Write and send the details yourself</small></span>
            </button>
            <button className="support-case-action--ai" type="button" aria-label="Raise ticket with AI" disabled={busy} onClick={openAiTicketIntake}>
              <i aria-hidden="true">✦</i>
              <span><strong>Raise ticket with AI</strong><small>{ticketIntake ? 'Continue your guided ticket chat' : 'Answer a few questions in chat'}</small></span>
            </button>
          </div>
        </section>
        {manualTicketOpen && <form className="support-create" aria-label="Manual support ticket" onSubmit={create}>
          <header>
            <div><span>Manual ticket</span><h3>Tell us what happened</h3><p>Your words go directly to the support team without AI review or rewriting.</p></div>
            <button type="button" aria-label="Close manual ticket form" onClick={() => setManualTicketOpen(false)}>×</button>
          </header>
          <div className="support-create__fields">
            <label><span>Subject</span><input ref={subjectRef} aria-label="Support subject" value={subject} maxLength={200} placeholder="A short summary of the issue" onChange={(event) => setSubject(event.target.value)} /></label>
            <label><span>What happened?</span><small>Include what you were doing, what happened, and what you expected.</small><textarea aria-label="Support description" value={description} rows={5} maxLength={20000} placeholder="Describe the issue and its impact…" onChange={(event) => setDescription(event.target.value)} /></label>
          </div>
          <footer><span><i aria-hidden="true" />Private to your workspace and the support team</span><button className="primary-button" disabled={busy || subject.trim().length < 3 || description.trim().length < 10}>{busy ? 'Sending…' : 'Raise ticket (no AI)'}</button></footer>
        </form>}
        <div className="support-list">
          {!tickets.length && <p>No support requests yet.</p>}
          {tickets.map((ticket) => <article key={ticket.id}>
            <header><div className="support-case-heading"><strong>{ticket.subject}</strong><div className="support-case-meta"><span className={`support-case-status support-case-status--${ticket.status}`}>{ticket.status.replaceAll('_', ' ')}</span><span className={`support-case-priority support-case-priority--${ticket.priority}`}>{ticket.priority} priority</span><time dateTime={ticket.updated_at}>Updated {new Date(ticket.updated_at).toLocaleDateString()}</time></div></div>{!['closed', 'resolved'].includes(ticket.status) && <button type="button" onClick={() => setReplyingTo(replyingTo === ticket.id ? '' : ticket.id)}>Reply</button>}</header>
            <p className="support-case-description">{ticket.description}</p>
            <ol className="support-case-events">{ticket.events.map((item) => <li key={item.id}><i aria-hidden="true" /><div><span>{item.actor_name} · {new Date(item.created_at).toLocaleString()}</span><p>{item.message}</p></div></li>)}</ol>
            {replyingTo === ticket.id && <div className="support-reply"><textarea aria-label={`Reply to ${ticket.subject}`} value={reply} maxLength={8000} rows={3} onChange={(event) => setReply(event.target.value)} /><button type="button" disabled={busy || !reply.trim()} onClick={() => void sendReply(ticket)}>Send reply</button></div>}
          </article>)}
        </div>
      </section>}
      {error && <p className="support-error" role="alert">{error}</p>}
    </section>
  </div>
}
