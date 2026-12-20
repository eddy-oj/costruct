import { FormEvent, useCallback, useEffect, useId, useMemo, useRef, useState, type CSSProperties } from 'react'
import './AIChatPanel.css'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api, type AIModelOption, type ProjectAIConfiguration } from './api'
import { CostructMark } from './CostructBrand'
import { AIChatWizard, type AIChatWizardKind } from './AIChatWizard'
import { ChangeProposalCard } from './ChangeProposalCard'
import type { AgentRun, AIChatMessage, AIChatMode, AIClarification, AIContextUpload, AIConversation, AIGoal, AISkill, AIStructuredPlan, BoardGuide, ProjectDocumentSummary } from './types'
import { PaneResizeHandle } from './PaneResizeHandle'

export const AI_CHAT_MOBILE_HISTORY_KEY = '__costructAiChatMobileSheet'
const AI_CHAT_MOBILE_QUERY = '(max-width: 700px)'

function isMobileAIChat(): boolean {
  if (typeof window.matchMedia === 'function') return window.matchMedia(AI_CHAT_MOBILE_QUERY).matches
  return window.innerWidth <= 700
}

const MODES: Array<{ id: AIChatMode; label: string; hint: string }> = [
  { id: 'advisor', label: 'Advisor', hint: 'Analyse and explain without changing the project.' },
  { id: 'plan', label: 'Plan', hint: 'Ask focused questions, then shape a read-only plan.' },
  { id: 'agent', label: 'Agent', hint: 'Apply governed project changes automatically, with versioned undo.' },
  { id: 'goal', label: 'Goal', hint: 'Work autonomously toward an outcome within a total run limit.' },
]

const REASONING_DEPTH_HINTS: Record<string, string> = {
  none: 'Use no deliberate reasoning. Best for the fastest, simplest requests.',
  low: 'Use light reasoning for straightforward work with lower latency and cost.',
  medium: 'Balance reasoning quality, latency and cost for typical project work.',
  high: 'Use deeper reasoning for complex analysis and multi-step project decisions.',
  xhigh: 'Use very deep reasoning when quality matters more than latency or cost.',
  max: 'Use the model’s greatest available reasoning depth for the hardest work.',
  ultra: 'Use the provider’s ultra reasoning depth when this model explicitly supports it.',
}

type AIControlOption = { id: string; label: string; hint: string }

function AIControlSelect({ label, ariaLabel, value, options, disabled, className = '', onChange }: {
  label: string
  ariaLabel: string
  value: string
  options: AIControlOption[]
  disabled: boolean
  className?: string
  onChange: (value: string) => void
}) {
  const [expanded, setExpanded] = useState(false)
  const [hoveredOption, setHoveredOption] = useState<string | null>(null)
  const rootRef = useRef<HTMLDivElement>(null)
  const popupId = useId()
  const descriptionId = `${popupId}-description`
  const tooltipId = `${popupId}-tooltip`
  const selected = options.find((option) => option.id === value) || options[0]
  const hovered = options.find((option) => option.id === hoveredOption)

  useEffect(() => {
    if (!expanded) return
    const closeOutside = (event: MouseEvent) => {
      if (rootRef.current && !event.composedPath().includes(rootRef.current)) setExpanded(false)
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setExpanded(false)
    }
    document.addEventListener('click', closeOutside)
    document.addEventListener('keydown', closeOnEscape)
    return () => {
      document.removeEventListener('click', closeOutside)
      document.removeEventListener('keydown', closeOnEscape)
    }
  }, [expanded])

  return <div ref={rootRef} className={`ai-chat-control-select ${className}${expanded ? ' is-open' : ''}`}>
    <span>{label}</span>
    <button
      type="button"
      className="ai-chat-control-select__trigger"
      aria-label={ariaLabel}
      aria-haspopup="listbox"
      aria-expanded={expanded}
      aria-controls={popupId}
      aria-describedby={selected ? descriptionId : undefined}
      disabled={disabled || !options.length}
      onClick={() => setExpanded((current) => !current)}
    >
      <strong>{selected?.label || 'Unavailable'}</strong><i aria-hidden="true">⌄</i>
    </button>
    {selected && <span id={descriptionId} className="sr-only">{selected.label} {selected.hint}</span>}
    {expanded && <div id={popupId} className="ai-chat-control-select__menu" role="listbox" aria-label={`${ariaLabel} options`}>
      {options.map((option) => <button
        key={option.id}
        type="button"
        role="option"
        aria-label={option.label}
        aria-selected={option.id === selected?.id}
        aria-describedby={tooltipId}
        onPointerEnter={() => setHoveredOption(option.id)}
        onPointerMove={() => setHoveredOption(option.id)}
        onMouseEnter={() => setHoveredOption(option.id)}
        onMouseLeave={() => setHoveredOption(null)}
        onFocus={() => setHoveredOption(option.id)}
        onBlur={() => setHoveredOption(null)}
        onClick={() => {
          setExpanded(false)
          setHoveredOption(null)
          if (option.id !== selected?.id) onChange(option.id)
        }}
      ><strong>{option.label}</strong>{option.id === selected?.id && <span aria-hidden="true">✓</span>}</button>)}
      {hovered && <p id={tooltipId} className="ai-chat-control-option-tooltip" role="tooltip"><strong>{hovered.label}</strong>{hovered.hint}</p>}
    </div>}
  </div>
}

const HISTORY_PAGE_SIZE = 30
export const GOAL_WARNING_STORAGE_KEY = 'costruct-ai-goal-warning-v1'
const GOAL_WARNING_VERSION = '2026-08-23'

export interface AIDraftRequest {
  id: number
  value: string
  canvasPosition?: { x: number; y: number; layer_index: number }
  canvasSelection?: { nodeIds: string[]; edgeIds: string[] }
  preferredMode?: AIChatMode
  confirmSend?: boolean
}

type AIBillingIssue = {
  kind: 'upgrade' | 'credits'
  planKey: string
}

function billingIssueFor(error: Error | null): AIBillingIssue | null {
  if (!error) return null
  const detail = (error as Error & { body?: { detail?: Record<string, unknown> } }).body?.detail
  const code = typeof detail?.code === 'string' ? detail.code : ''
  const planKey = typeof detail?.plan_key === 'string' ? detail.plan_key : ''
  if (code === 'insufficient_credits' || code === 'ai_credits_limit_reached') {
    return { kind: planKey === 'free' ? 'upgrade' : 'credits', planKey }
  }
  if (code === 'subscription_required' || /subscription required/i.test(error.message)) {
    return { kind: 'upgrade', planKey }
  }
  return null
}

function configuredBillingIssue(configuration: ProjectAIConfiguration | null): AIBillingIssue | null {
  const billing = configuration?.billing
  if (!billing) return null
  if (billing.plan_key === 'free') return { kind: 'upgrade', planKey: billing.plan_key }
  if (billing.credits_remaining !== null && billing.credits_remaining <= 0) return { kind: 'credits', planKey: billing.plan_key }
  return null
}

type AIJourneyId = 'readiness'
const AI_JOURNEYS: Record<AIJourneyId, { title: string; description: string; mode: AIChatMode; steps: Array<{ label: string; prompt: string }> }> = {
  readiness: {
    title: 'Readiness review',
    description: 'Assess evidence, controls and gaps before committing to delivery.',
    mode: 'advisor',
    steps: [
      { label: 'Scope', prompt: 'Define the intended outcome and assess whether the current project scope is clear enough to review.' },
      { label: 'Evidence', prompt: 'Review this project for missing evidence, ownership, BPMN controls and contextual quality. Cite the project objects behind each finding.' },
      { label: 'Actions', prompt: 'Turn the readiness findings into a prioritised, read-only action list with owners and acceptance evidence.' },
    ],
  },
}

const statusLabel = (status: string) => ({
  queued: 'Queued for the AI worker', leased: 'Worker connected', running: 'Working', waiting_review: 'Proposal ready for review',
  active: 'Working toward goal', paused: 'Paused', budget_limited: 'Credit limit reached', awaiting_review: 'Awaiting lead review',
  complete: 'Complete', completed: 'Complete', failed: 'Failed', cancelled: 'Cancelled', rejected: 'Rejected', undone: 'Undone',
}[status] || status.replaceAll('_', ' '))

const LIVE_RUN_STATUSES = new Set(['queued', 'leased', 'running'])

function formatElapsedTime(milliseconds: number) {
  const totalSeconds = Math.max(0, Math.floor(milliseconds / 1_000))
  const hours = Math.floor(totalSeconds / 3_600)
  const minutes = Math.floor((totalSeconds % 3_600) / 60)
  const seconds = totalSeconds % 60
  if (hours) return `${hours}h ${minutes}m ${seconds}s`
  if (minutes) return `${minutes}m ${seconds}s`
  return `${seconds}s`
}

function elapsedMilliseconds(run: NonNullable<AIChatMessage['agent_run']>, live: boolean) {
  const startedAt = Date.parse(run.created_at)
  const stoppedAt = live ? Date.now() : Date.parse(run.finished_at || run.updated_at)
  return Number.isFinite(startedAt) && Number.isFinite(stoppedAt)
    ? Math.max(0, stoppedAt - startedAt)
    : 0
}

function AIRunElapsedTime({ run }: { run: NonNullable<AIChatMessage['agent_run']> }) {
  const live = LIVE_RUN_STATUSES.has(run.status)
  // Capture the server-derived starting value only once. Conversation polling
  // replaces `run` every two seconds and must never recalibrate a clock the
  // user is already watching.
  const [elapsedSeconds, setElapsedSeconds] = useState(() => Math.floor(elapsedMilliseconds(run, live) / 1_000))

  useEffect(() => {
    if (!live) return
    const anchoredSeconds = elapsedSeconds
    const anchoredAt = performance.now()
    const interval = window.setInterval(() => {
      setElapsedSeconds(anchoredSeconds + Math.floor((performance.now() - anchoredAt) / 1_000))
    }, 250)
    return () => window.clearInterval(interval)
    // The anchor intentionally survives refreshed run objects from polling.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live, run.id])

  const elapsed = formatElapsedTime(elapsedSeconds * 1_000)

  return <span
    className={`ai-chat-run-timer${live ? ' is-live' : ''}`}
    role="timer"
    aria-label={live ? `AI response running for ${elapsed}` : `AI response time ${elapsed}`}
    aria-live="off"
  >
    <Icon path="M12 7v5l3 2M12 3a9 9 0 1 1-9 9 9 9 0 0 1 9-9Z" />
    <span>Elapsed</span><strong>{elapsed}</strong>
  </span>
}

async function fileAsBase64(file: File) {
  const bytes = new Uint8Array(await file.arrayBuffer())
  let binary = ''
  for (let index = 0; index < bytes.length; index += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(index, index + 0x8000))
  }
  return btoa(binary)
}

function Icon({ path }: { path: string }) {
  return <svg viewBox="0 0 24 24" aria-hidden="true"><path d={path} /></svg>
}

function AIMessageContent({ content, role }: { content: string; role: 'user' | 'assistant' }) {
  if (role === 'user') return <p>{content}</p>
  return <div className="ai-chat-markdown">
    <Markdown
      remarkPlugins={[remarkGfm]}
      components={{
        a: ({ children, href, title }) => <a href={href} title={title} target="_blank" rel="noreferrer">{children}</a>,
      }}
    >{content}</Markdown>
  </div>
}

function runUsageLabel(run: NonNullable<AIChatMessage['agent_run']>) {
  return run.credential_source === 'organization'
    ? `${run.execution_units || 0} of ${run.credit_budget} execution units`
    : `${run.credits_consumed} of ${run.credit_budget} credits`
}

function isTechnicalRouterFailure(message: AIChatMessage) {
  const orchestration = message.agent_run?.result?.orchestration
  if (!orchestration || typeof orchestration !== 'object') return false
  const routing = (orchestration as Record<string, unknown>).routing
  if (!routing || typeof routing !== 'object') return false
  const decision = (routing as Record<string, unknown>).decision
  if (!decision || typeof decision !== 'object') return false
  const reason = (decision as Record<string, unknown>).reason_code
  return reason === 'MODEL_MALFORMED' || reason === 'ROUTER_UNAVAILABLE'
}

function compactProposalIntro(content: string, fallback: string) {
  const genericState = /^(applied|complete|completed|failed|changes? applied|change could not be applied)$/i
  const paragraph = content
    .split(/\n\s*\n/)
    .map((block) => block.trim())
    .find((block) => {
      const plain = block.replace(/^#{1,6}\s*/, '').trim()
      return plain && !genericState.test(plain) && !/^(?:[-*+]\s|\d+[.)]\s|```|\|)/.test(block)
    })
  const plain = (paragraph || fallback)
    .replace(/^#{1,6}\s*/, '')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/[*_~`]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
  if (plain.length <= 220) return plain
  const shortened = plain.slice(0, 220)
  return `${shortened.slice(0, Math.max(shortened.lastIndexOf(' '), 180)).trimEnd()}…`
}

function AIRunDetailsButton({ run, status }: { run: NonNullable<AIChatMessage['agent_run']>; status?: string }) {
  return <details className="ai-chat-run-details-menu">
    <summary>Run details</summary>
    <dl className="ai-chat-run-details">
      <div><dt>Status</dt><dd>{status || statusLabel(run.status)}</dd></div>
      <div><dt>Elapsed</dt><dd>{formatElapsedTime(elapsedMilliseconds(run, false))}</dd></div>
      <div><dt>Usage</dt><dd>{runUsageLabel(run)}</dd></div>
      {run.error && <div><dt>Reason</dt><dd>{run.error}</dd></div>}
    </dl>
  </details>
}

function clarificationOptionResponse(clarification: AIClarification, option: AIClarification['options'][number]) {
  return `Clarification response\n\nQuestion: ${clarification.question}\n\nSelected response: ${option.label}\n${option.description}`
}

function AIClarificationPrompt({ clarification, disabled, answered, onSubmit }: {
  clarification: AIClarification
  disabled: boolean
  answered: boolean
  onSubmit: (response: string) => void
}) {
  const [customResponse, setCustomResponse] = useState('')
  const customResponseRef = useRef<HTMLTextAreaElement>(null)
  const questionId = useId()

  useEffect(() => {
    const textarea = customResponseRef.current
    if (!textarea) return
    textarea.style.height = 'auto'
    textarea.style.height = `${Math.min(Math.max(textarea.scrollHeight, 28), 120)}px`
    textarea.style.overflowY = textarea.scrollHeight > 120 ? 'auto' : 'hidden'
  }, [customResponse])

  const submitCustomResponse = () => {
    if (disabled || answered || !customResponse.trim()) return
    onSubmit(`Clarification response\n\nQuestion: ${clarification.question}\n\nMy response: ${customResponse.trim()}`)
  }

  return <section className="ai-chat-clarification" aria-labelledby={questionId}>
    <header><h3 id={questionId}>{clarification.question}</h3></header>
    {clarification.options.length > 0 && <div className="ai-chat-clarification__options" role="group" aria-label="Suggested responses">
      {clarification.options.map((option, index) => <button
        key={`${option.label}:${index}`}
        type="button"
        className={index === clarification.recommended_option ? 'recommended' : ''}
        disabled={disabled || answered}
        onClick={() => onSubmit(clarificationOptionResponse(clarification, option))}
      >
        <span><strong>{option.label}</strong>{index === clarification.recommended_option && <b>Recommended</b>}</span>
        <small>{option.description}</small>
      </button>)}
    </div>}
    <form onSubmit={(event) => { event.preventDefault(); submitCustomResponse() }}>
      <textarea ref={customResponseRef} aria-label="Different clarification response" rows={1} value={customResponse} placeholder="Something different…" disabled={disabled || answered} onChange={(event) => setCustomResponse(event.target.value)} onKeyDown={(event) => {
        if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
        event.preventDefault()
        submitCustomResponse()
      }} />
      <button type="submit" aria-label="Send different response" disabled={disabled || answered || !customResponse.trim()}><Icon path="m4 4 16 8-16 8 3-8zm3 8h13" /></button>
    </form>
  </section>
}

function AIPlanSupportingSection({ title, items, tone, icon, defaultExpanded = false }: {
  title: string
  items: string[]
  tone: 'dependencies' | 'risks' | 'completion'
  icon: string
  defaultExpanded?: boolean
}) {
  const [expanded, setExpanded] = useState(defaultExpanded)
  const contentId = useId()
  const countLabel = `${items.length} ${items.length === 1 ? 'item' : 'items'}`

  return <section className={`ai-chat-plan-support ai-chat-plan-support--${tone}${expanded ? ' is-expanded' : ''}`} aria-label={title}>
    <button type="button" className="ai-chat-plan-support__toggle" aria-expanded={expanded} aria-controls={contentId} onClick={() => setExpanded((current) => !current)}>
      <i className="ai-chat-plan-support__icon" aria-hidden="true">{icon}</i>
      <span><strong>{title}</strong><small>{countLabel}</small></span>
      <i className="ai-chat-plan-support__chevron" aria-hidden="true">⌄</i>
    </button>
    <div id={contentId} className="ai-chat-plan-support__content" hidden={!expanded}>
      <ul>{items.map((item) => <li key={item}>{item}</li>)}</ul>
    </div>
  </section>
}

function AIStructuredPlanCard({ plan, disabled, accepted, decided, canImplement, onImplement, onKeepPlanning }: {
  plan: AIStructuredPlan
  disabled: boolean
  accepted: boolean
  decided: boolean
  canImplement: boolean
  onImplement: () => void
  onKeepPlanning: () => void
}) {
  return <section className="ai-chat-plan" aria-label="Implementation plan">
    <header><small>Plan review</small><h3>{plan.title}</h3><p>{plan.objective}</p></header>
    <ol className="ai-chat-plan__steps">
      {plan.steps.map((step, index) => <li key={`${step.title}:${index}`}>
        <i aria-hidden="true">{index + 1}</i>
        <div><strong>{step.title}</strong><p>{step.description}</p>{step.acceptance_checks.length > 0 && <details><summary>Checks for this step</summary><ul>{step.acceptance_checks.map((check) => <li key={check}>{check}</li>)}</ul></details>}</div>
      </li>)}
    </ol>
    <div className="ai-chat-plan__supporting">
      {plan.dependencies.length > 0 && <AIPlanSupportingSection title="Dependencies" items={plan.dependencies} tone="dependencies" icon="→" />}
      {plan.risks.length > 0 && <AIPlanSupportingSection title="Risks" items={plan.risks} tone="risks" icon="!" />}
      <AIPlanSupportingSection title="Done when" items={plan.acceptance_criteria} tone="completion" icon="✓" defaultExpanded />
    </div>
    <footer aria-label="Plan decision">
      {accepted ? <span><b>✓</b> Plan accepted · switched to Agent mode</span> : decided ? <span>Plan kept in planning</span> : <>
        <button type="button" className="ai-chat-plan__decline" disabled={disabled} onClick={onKeepPlanning}>Keep planning</button>
        <button type="button" className="ai-chat-plan__accept" disabled={disabled || !canImplement} title={canImplement ? 'Switch to Agent mode and implement this plan' : 'Agent mode is unavailable for this project'} onClick={onImplement}>Implement plan <b aria-hidden="true">→</b></button>
      </>}
    </footer>
  </section>
}

function sourceCitations(content: string, uploads: AIContextUpload[], documents: ProjectDocumentSummary[]) {
  const refs = [...content.matchAll(/\[((?:upload|document):[0-9a-f-]{8,}|guide:[^\]]+)\]/gi)]
  return [...new Map(refs.map((match) => {
    const key = match[1].toLowerCase()
    const [kind, id] = key.split(':')
    const label = kind === 'upload'
      ? uploads.find((item) => item.id.toLowerCase() === id)?.filename || 'Uploaded source'
      : kind === 'document'
        ? documents.find((item) => item.id.toLowerCase() === id)?.title || 'Project document'
        : (() => {
          const title = key.match(/:title:([a-z0-9-]+)$/)?.[1]
          if (!title) return 'Board guide section'
          return title.split('-').filter(Boolean).map((part) => part[0]?.toUpperCase() + part.slice(1)).join(' ')
        })()
    return [key, { key, label }]
  })).values()]
}

export function AIChatPanel({ projectId, boardId, boardName, selectedNodeIds, selectedEdgeIds = [], openRequest = 0, closeRequest = 0, suspended = false, draftRequest = null, canWrite, canDirectWrite, canManageProject = false, onManageAI = () => undefined, onSupport = () => undefined, onProjectChanged = () => undefined, onLayoutChange = () => undefined }: {
  projectId: string
  boardId: string
  boardName: string
  selectedNodeIds: string[]
  selectedEdgeIds?: string[]
  openRequest?: number
  closeRequest?: number
  suspended?: boolean
  draftRequest?: AIDraftRequest | null
  canWrite: boolean
  canDirectWrite: boolean
  canManageProject?: boolean
  onManageAI?: () => void
  onSupport?: () => void
  onProjectChanged?: () => void | Promise<void>
  onLayoutChange?: (layout: { open: boolean; pinned: boolean; width: number }) => void
}) {
  const [open, setOpen] = useState(false)
  const [closing, setClosing] = useState(false)
  const [pinned, setPinned] = useState(() => localStorage.getItem('costruct-ai-chat-pinned') === 'true')
  const [width, setWidth] = useState(() => Math.max(360, Math.min(720, Number(localStorage.getItem('costruct-ai-chat-width')) || 430)))
  const [historyOpen, setHistoryOpen] = useState(false)
  const [historyHasMore, setHistoryHasMore] = useState(false)
  const [skillsOpen, setSkillsOpen] = useState(false)
  const [sessions, setSessions] = useState<AIConversation[]>([])
  const [skills, setSkills] = useState<AISkill[]>([])
  const [documents, setDocuments] = useState<ProjectDocumentSummary[]>([])
  const [boardGuide, setBoardGuide] = useState<BoardGuide | null>(null)
  const [boardGuideState, setBoardGuideState] = useState<'loading' | 'ready' | 'missing' | 'unavailable'>('loading')
  const [models, setModels] = useState<AIModelOption[]>([])
  const [configuration, setConfiguration] = useState<ProjectAIConfiguration | null>(null)
  const [conversation, setConversation] = useState<AIConversation | null>(null)
  const [input, setInput] = useState('')
  const [canvasPosition, setCanvasPosition] = useState<AIDraftRequest['canvasPosition']>()
  const [canvasSelection, setCanvasSelection] = useState<AIDraftRequest['canvasSelection']>()
  const [sendConfirmationCue, setSendConfirmationCue] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [pendingSubmission, setPendingSubmission] = useState<{ conversationId: string; content: string } | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const [dragOver, setDragOver] = useState(false)
  const [wizard, setWizard] = useState<AIChatWizardKind | null>(null)
  const [goalWarningOpen, setGoalWarningOpen] = useState(false)
  const [goalCreditCap, setGoalCreditCap] = useState('')
  const [goalUndoConfirm, setGoalUndoConfirm] = useState(false)
  const [dismissedPlanRuns, setDismissedPlanRuns] = useState<Set<string>>(() => new Set())
  const [planUndoConfirm, setPlanUndoConfirm] = useState<{ runId: string; interveningChanges: boolean } | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const panelRef = useRef<HTMLElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const messagesRef = useRef<HTMLDivElement>(null)
  const preserveScrollRef = useRef<{ height: number; top: number } | null>(null)
  const promptHistoryIndex = useRef<number | null>(null)
  const promptHistoryDraft = useRef('')
  const observedConversationIdRef = useRef<string | null>(null)
  const observedAppliedRunIdsRef = useRef<Set<string>>(new Set())
  const mobileHistoryEntryRef = useRef(false)

  const closePanel = useCallback(() => {
    setClosing(true)
    if (!mobileHistoryEntryRef.current || window.history.state?.[AI_CHAT_MOBILE_HISTORY_KEY] !== true) return
    mobileHistoryEntryRef.current = false
    window.history.back()
  }, [])

  useEffect(() => {
    setDismissedPlanRuns(new Set())
    setPlanUndoConfirm(null)
  }, [conversation?.id])

  const loadConversation = async (conversationId: string, options: { messageOffset?: number; preserveLoaded?: boolean } = {}) => {
    const detail = await api.aiConversation(projectId, conversationId, { messageLimit: 100, messageOffset: options.messageOffset || 0 })
    const appliedRunIds = new Set((detail.messages || [])
      .map((message) => message.agent_run)
      .filter((run): run is AgentRun => Boolean(run && run.status === 'completed' && run.result?.applied_version_id))
      .map((run) => run.id))
    if (observedConversationIdRef.current !== detail.id) {
      observedConversationIdRef.current = detail.id
      observedAppliedRunIdsRef.current = appliedRunIds
    } else {
      const newlyAppliedRunIds = [...appliedRunIds].filter((runId) => !observedAppliedRunIdsRef.current.has(runId))
      observedAppliedRunIdsRef.current = appliedRunIds
      if (newlyAppliedRunIds.length) void Promise.resolve(onProjectChanged()).catch(() => undefined)
    }
    setConversation((current) => {
      // A poll for the previously selected conversation may finish after the
      // user creates or selects another one. Never let that stale response
      // switch the panel back and strand the user behind a pending proposal.
      if (options.preserveLoaded && current && current.id !== detail.id) return current
      if (!current || current.id !== detail.id || (!options.messageOffset && !options.preserveLoaded)) return detail
      const messages = [...(options.messageOffset ? detail.messages || [] : []), ...(current.messages || []), ...(options.preserveLoaded ? detail.messages || [] : [])]
      const uniqueMessages = [...new Map(messages.map((message) => [message.id, message])).values()]
        .sort((left, right) => left.created_at.localeCompare(right.created_at) || left.id.localeCompare(right.id))
      return {
        ...detail,
        messages: uniqueMessages,
        messages_has_more: options.messageOffset ? detail.messages_has_more : current.messages_has_more,
      }
    })
    return detail
  }

  const load = async (preferredId?: string) => {
    setError(null)
    try {
      const [nextSessions, nextSkills, nextConfiguration, modelCatalogue, nextDocuments] = await Promise.all([api.aiConversations(projectId, { limit: HISTORY_PAGE_SIZE }), api.aiSkills(projectId), api.projectAIConfiguration(projectId), api.aiModels(projectId), api.documents(projectId)])
      setSessions(nextSessions)
      setHistoryHasMore(nextSessions.length === HISTORY_PAGE_SIZE)
      setSkills(nextSkills)
      setModels(modelCatalogue.available_models)
      setDocuments(nextDocuments)
      setConfiguration(nextConfiguration)
      const targetId = preferredId || conversation?.id || nextSessions[0]?.id
      if (targetId) await loadConversation(targetId)
      else {
        const created = await api.createAIConversation(projectId, {
          mode: nextConfiguration.default_mode,
          model_selection_id: modelCatalogue.default_model.selection_id,
          reasoning_effort: modelCatalogue.default_model.reasoning_effort ?? modelCatalogue.available_models.find((model) => model.is_default)?.default_reasoning_effort,
          active_board_id: boardId,
          context: { board_id: boardId, board_name: boardName, selected_node_ids: selectedNodeIds },
        })
        setConversation(created)
        setSessions([created])
      }
    } catch (caught) {
      setError(caught as Error)
    }
  }

  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if (event.altKey && event.key.toLowerCase() === 'a') {
        event.preventDefault()
        if (open && !closing) closePanel()
        else {
          setClosing(false)
          setOpen(true)
        }
      }
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  }, [closePanel, closing, open])

  useEffect(() => {
    if (!open || closing || !isMobileAIChat() || mobileHistoryEntryRef.current) return
    window.history.pushState({ ...window.history.state, [AI_CHAT_MOBILE_HISTORY_KEY]: true }, '', window.location.href)
    mobileHistoryEntryRef.current = true
  }, [closing, open])

  useEffect(() => {
    const closeOnBack = () => {
      if (!mobileHistoryEntryRef.current) return
      mobileHistoryEntryRef.current = false
      setClosing(true)
    }
    window.addEventListener('popstate', closeOnBack)
    return () => window.removeEventListener('popstate', closeOnBack)
  }, [])

  useEffect(() => {
    if (!open || pinned || closing) return
    const closeOnClickAway = (event: PointerEvent) => {
      if (event.target instanceof Node && !panelRef.current?.contains(event.target)) closePanel()
    }
    document.addEventListener('pointerdown', closeOnClickAway)
    return () => document.removeEventListener('pointerdown', closeOnClickAway)
  }, [closePanel, closing, open, pinned])

  useEffect(() => {
    if (!closing) return
    const timeout = window.setTimeout(() => {
      setOpen(false)
      setClosing(false)
    }, 240)
    return () => window.clearTimeout(timeout)
  }, [closing])

  useEffect(() => {
    if (!openRequest) return
    setClosing(false)
    setOpen(true)
    setInput('')
    setCanvasPosition(undefined)
    setCanvasSelection(undefined)
    setSendConfirmationCue(null)
    window.setTimeout(() => textareaRef.current?.focus(), 0)
  }, [openRequest])

  useEffect(() => {
    if (!closeRequest || !open) return
    setOpen(false)
    setClosing(false)
  }, [closeRequest])

  useEffect(() => {
    if (!draftRequest) return
    setClosing(false)
    setOpen(true)
    setInput(draftRequest.value)
    setCanvasPosition(draftRequest.canvasPosition)
    setCanvasSelection(draftRequest.canvasSelection)
    setSendConfirmationCue(draftRequest.confirmSend ? draftRequest.id : null)
    window.setTimeout(() => {
      const textarea = textareaRef.current
      textarea?.focus()
      textarea?.setSelectionRange(textarea.value.length, textarea.value.length)
    }, 0)
  }, [draftRequest?.id])

  useEffect(() => { onLayoutChange({ open, pinned, width }) }, [open, pinned, width, onLayoutChange])

  useEffect(() => {
    if (open) void load()
  }, [open, projectId])

  useEffect(() => {
    if (!open) return
    setBoardGuideState('loading')
    void api.boardGuide(projectId, boardId, false).then((guide) => {
      setBoardGuide(guide)
      setBoardGuideState('ready')
    }).catch((caught: Error & { status?: number }) => {
      setBoardGuide(null)
      setBoardGuideState(caught.status === 404 ? 'missing' : 'unavailable')
    })
  }, [open, projectId, boardId])

  useEffect(() => {
    if (!open || !conversation?.id) return
    const interval = window.setInterval(() => {
      void Promise.all([
        loadConversation(conversation.id, { preserveLoaded: true }),
        api.aiConversations(projectId, { limit: HISTORY_PAGE_SIZE }).then((items) => { setSessions(items); setHistoryHasMore(items.length === HISTORY_PAGE_SIZE) }),
      ]).catch(() => undefined)
    }, conversation.has_active_run || conversation.goal?.status === 'active' ? 2_000 : 8_000)
    return () => window.clearInterval(interval)
  }, [open, conversation?.id, conversation?.has_active_run, conversation?.goal?.status, projectId])

  useEffect(() => {
    if (!messagesRef.current) return
    if (preserveScrollRef.current) {
      const previous = preserveScrollRef.current
      messagesRef.current.scrollTop = previous.top + messagesRef.current.scrollHeight - previous.height
      preserveScrollRef.current = null
      return
    }
    messagesRef.current.scrollTop = messagesRef.current.scrollHeight
  }, [conversation?.messages?.length, conversation?.messages?.at(-1)?.content, pendingSubmission])

  useEffect(() => {
    if (!textareaRef.current) return
    textareaRef.current.style.height = 'auto'
    textareaRef.current.style.height = `${Math.min(textareaRef.current.scrollHeight, 120)}px`
  }, [input])

  const createSession = async () => {
    setBusy(true); setError(null)
    try {
      const selectedDefault = models.find((model) => model.model_name === conversation?.model_name && model.provider === conversation?.provider) || models.find((model) => model.is_default) || models[0]
      const created = await api.createAIConversation(projectId, { mode: configuration?.default_mode, model_selection_id: selectedDefault?.selection_id, reasoning_effort: selectedDefault?.default_reasoning_effort, active_board_id: boardId, context: { board_id: boardId, board_name: boardName, selected_node_ids: selectedNodeIds } })
      setConversation(created)
      setSessions((current) => [created, ...current])
      setHistoryOpen(false)
      setSkillsOpen(false)
      setInput('')
      setCanvasPosition(undefined)
      setCanvasSelection(undefined)
      setSendConfirmationCue(null)
      setWizard(null)
      setGoalWarningOpen(false)
      setGoalCreditCap('')
      setGoalUndoConfirm(false)
      promptHistoryIndex.current = null
      promptHistoryDraft.current = ''
      window.setTimeout(() => textareaRef.current?.focus(), 0)
    } catch (caught) { setError(caught as Error) } finally { setBusy(false) }
  }

  const patchConversation = async (patch: Parameters<typeof api.patchAIConversation>[2]) => {
    if (!conversation) return null
    setBusy(true); setError(null)
    try {
      const updated = await api.patchAIConversation(projectId, conversation.id, patch)
      setConversation(updated)
      setSessions((current) => current.map((item) => item.id === updated.id ? { ...item, ...updated } : item))
      return updated
    } catch (caught) { setError(caught as Error); return null } finally { setBusy(false) }
  }

  useEffect(() => {
    const preferredMode = draftRequest?.preferredMode
    if (!preferredMode || !conversation || !configuration?.allowed_modes.includes(preferredMode) || conversation.mode === preferredMode) return
    void patchConversation({ mode: preferredMode }).then(() => window.setTimeout(() => textareaRef.current?.focus(), 0))
  }, [draftRequest?.id, conversation?.id, configuration?.id])

  const chatCreditBudget = () => Math.max(1, Math.floor(Math.min(
    25,
    configuration?.max_credit_budget || 25,
    selectedModel?.source === 'organization' ? 25 : configuration?.billing?.credits_remaining ?? 25,
  )))

  const contextNodeIds = canvasSelection?.nodeIds || selectedNodeIds
  const contextEdgeIds = canvasSelection?.edgeIds || selectedEdgeIds
  const boundedChatContext = (extra: Record<string, unknown> = {}) => ({
    selected_node_ids: contextNodeIds.slice(0, 30),
    selected_edge_ids: contextEdgeIds.slice(0, 30),
    board_id: boardId,
    board_name: boardName,
    ...(canvasPosition ? { canvas_position: canvasPosition } : {}),
    ...extra,
  })

  const sendContent = async (rawContent: string, targetConversation = conversation) => {
    if (!targetConversation || !rawContent.trim() || !canWrite || busy) return
    const content = rawContent.trim()
    if (
      targetConversation.mode === 'goal'
      && !targetConversation.goal
      && localStorage.getItem(GOAL_WARNING_STORAGE_KEY) !== GOAL_WARNING_VERSION
    ) {
      setInput(content)
      setGoalWarningOpen(true)
      return
    }
    if (content.toLowerCase() === '/skills') {
      setInput('')
      setSkillsOpen(true)
      return
    }
    setInput(''); setBusy(true); setError(null)
    setPendingSubmission({ conversationId: targetConversation.id, content })
    try {
      if (targetConversation.mode === 'goal' && !targetConversation.goal) {
        const requestedCap = Number(goalCreditCap)
        await api.createAIGoal(projectId, targetConversation.id, {
          objective: content,
          ...(Number.isInteger(requestedCap) && requestedCap > 0 ? { user_credit_cap: requestedCap } : {}),
          reasoning_effort: targetConversation.reasoning_effort,
          active_board_id: boardId,
        })
        await loadConversation(targetConversation.id)
        setCanvasPosition(undefined)
        setCanvasSelection(undefined)
        const nextSessions = await api.aiConversations(projectId, { limit: HISTORY_PAGE_SIZE })
        setSessions(nextSessions)
        setHistoryHasMore(nextSessions.length === HISTORY_PAGE_SIZE)
        return
      }
      const updated = await api.sendAIMessage(projectId, targetConversation.id, {
        content,
        attachment_ids: targetConversation.uploads?.map((upload) => upload.id) || [],
        context: boundedChatContext(),
        credit_budget: chatCreditBudget(),
        active_board_id: boardId,
      })
      setConversation(updated)
      setCanvasPosition(undefined)
      setCanvasSelection(undefined)
      const nextSessions = await api.aiConversations(projectId, { limit: HISTORY_PAGE_SIZE })
      setSessions(nextSessions)
      setHistoryHasMore(nextSessions.length === HISTORY_PAGE_SIZE)
    } catch (caught) { const failure = caught as Error; if (!billingIssueFor(failure)) setInput(content); setError(failure) } finally {
      setPendingSubmission((current) => current?.conversationId === targetConversation.id ? null : current)
      setBusy(false)
    }
  }

  const implementPlan = async (message: AIChatMessage) => {
    if (!conversation || !message.plan || !message.agent_run || busy || !canWrite) return
    const acceptedPlanRunId = message.agent_run.id
    const acceptedContext = { ...conversation.context, accepted_plan_run_id: acceptedPlanRunId }
    let switchedToAgent = false
    setBusy(true); setError(null)
    try {
      await api.patchAIConversation(projectId, conversation.id, { mode: 'agent', context: acceptedContext })
      switchedToAgent = true
      const updated = await api.sendAIMessage(projectId, conversation.id, {
        content: 'Implement the accepted plan.',
        attachment_ids: conversation.uploads?.map((upload) => upload.id) || [],
        context: boundedChatContext({ accepted_plan_run_id: acceptedPlanRunId }),
        credit_budget: chatCreditBudget(),
        active_board_id: boardId,
      })
      setConversation(updated)
      setCanvasPosition(undefined)
      const nextSessions = await api.aiConversations(projectId, { limit: HISTORY_PAGE_SIZE })
      setSessions(nextSessions)
      setHistoryHasMore(nextSessions.length === HISTORY_PAGE_SIZE)
    } catch (caught) {
      if (switchedToAgent) {
        const rollbackContext = { ...conversation.context }
        delete rollbackContext.accepted_plan_run_id
        try {
          const rolledBack = await api.patchAIConversation(projectId, conversation.id, { mode: 'plan', context: rollbackContext })
          setConversation(rolledBack)
        } catch { /* Preserve the original implementation error. */ }
      }
      setError(caught as Error)
    } finally {
      setBusy(false)
    }
  }

  const keepPlanning = (runId: string) => {
    setDismissedPlanRuns((current) => new Set(current).add(runId))
    window.setTimeout(() => textareaRef.current?.focus(), 0)
  }

  const undoPlanImplementation = async (runId: string, acknowledgeInterveningChanges = false) => {
    if (!conversation || busy) return
    setBusy(true); setError(null)
    try {
      await api.undoPlanAgentRun(projectId, runId, acknowledgeInterveningChanges)
      setPlanUndoConfirm(null)
      await loadConversation(conversation.id)
    } catch (caught) {
      const failure = caught as Error & { body?: { detail?: { code?: string } } }
      if (failure.body?.detail?.code === 'agent_plan_undo_requires_confirmation') {
        setPlanUndoConfirm({ runId, interveningChanges: true })
      } else {
        setError(failure)
      }
    } finally {
      setBusy(false)
    }
  }

  const send = async (event?: FormEvent) => {
    event?.preventDefault()
    setSendConfirmationCue(null)
    await sendContent(input)
  }

  const upload = async (file: File) => {
    if (!conversation || busy) return
    setBusy(true); setError(null)
    try {
      await api.uploadAIContext(projectId, conversation.id, {
        filename: file.name, mime_type: file.type || 'text/plain', content_base64: await fileAsBase64(file),
      })
      await loadConversation(conversation.id)
    } catch (caught) { setError(caught as Error) } finally { setBusy(false) }
  }

  const removeUpload = async (uploadId: string) => {
    if (!conversation) return
    setBusy(true)
    try { await api.deleteAIContext(projectId, conversation.id, uploadId); await loadConversation(conversation.id) }
    catch (caught) { setError(caught as Error) } finally { setBusy(false) }
  }

  const decideProposal = async (proposalId: string, decision: 'approve' | 'reject') => {
    if (!conversation || busy) return
    setBusy(true); setError(null)
    try {
      await api.decideChangeProposal(projectId, proposalId, decision)
      await loadConversation(conversation.id)
    } catch (caught) {
      setError(caught as Error)
    } finally {
      setBusy(false)
    }
  }

  const updateGoal = (goal: AIGoal) => {
    setConversation((current) => current ? { ...current, goal, has_active_run: goal.status === 'active' } : current)
  }

  const runGoalAction = async (action: 'pause' | 'resume' | 'cancel' | 'undo', acknowledgeInterveningChanges = false) => {
    const goal = conversation?.goal
    if (!goal || busy) return
    setBusy(true); setError(null)
    try {
      const requestedCap = Number(goalCreditCap)
      const updated = action === 'pause'
        ? await api.pauseAIGoal(projectId, goal.id)
        : action === 'resume'
          ? await api.resumeAIGoal(projectId, goal.id, Number.isInteger(requestedCap) && requestedCap > 0 ? requestedCap : undefined)
          : action === 'cancel'
            ? await api.cancelAIGoal(projectId, goal.id)
            : await api.undoAIGoal(projectId, goal.id, acknowledgeInterveningChanges)
      updateGoal(updated)
      setGoalUndoConfirm(false)
    } catch (caught) { setError(caught as Error) } finally { setBusy(false) }
  }

  const archiveSession = async (conversationId: string) => {
    setBusy(true); setError(null)
    try {
      await api.archiveAIConversation(projectId, conversationId)
      let nextSessions = await api.aiConversations(projectId, { limit: HISTORY_PAGE_SIZE })
      if (!nextSessions.length) {
        const created = await api.createAIConversation(projectId, {
          mode: configuration?.default_mode,
          model_selection_id: models.find((model) => model.is_default)?.selection_id,
          reasoning_effort: models.find((model) => model.is_default)?.default_reasoning_effort,
          active_board_id: boardId,
          context: { board_id: boardId, board_name: boardName, selected_node_ids: selectedNodeIds.slice(0, 30), selected_edge_ids: selectedEdgeIds.slice(0, 30) },
        })
        nextSessions = [created]
      }
      setSessions(nextSessions)
      setHistoryHasMore(nextSessions.length === HISTORY_PAGE_SIZE)
      if (conversation?.id === conversationId) await loadConversation(nextSessions[0].id)
    } catch (caught) { setError(caught as Error) } finally { setBusy(false) }
  }

  const loadMoreSessions = async () => {
    setBusy(true); setError(null)
    try {
      const page = await api.aiConversations(projectId, { limit: HISTORY_PAGE_SIZE, offset: sessions.length })
      setSessions((current) => [...new Map([...current, ...page].map((item) => [item.id, item])).values()])
      setHistoryHasMore(page.length === HISTORY_PAGE_SIZE)
    } catch (caught) { setError(caught as Error) } finally { setBusy(false) }
  }

  const loadEarlierMessages = async () => {
    if (!conversation || busy || !conversation.messages_has_more) return
    if (messagesRef.current) preserveScrollRef.current = { height: messagesRef.current.scrollHeight, top: messagesRef.current.scrollTop }
    setBusy(true); setError(null)
    try { await loadConversation(conversation.id, { messageOffset: conversation.messages?.length || 0 }) }
    catch (caught) { preserveScrollRef.current = null; setError(caught as Error) } finally { setBusy(false) }
  }

  const activeRun = useMemo(() => [...(conversation?.messages || [])].reverse().map((message) => message.agent_run).find((run) => run && ['queued', 'leased', 'running', 'waiting_review'].includes(run.status)) || null, [conversation])
  const pendingSubmissionForConversation = pendingSubmission?.conversationId === conversation?.id ? pendingSubmission : null
  const goalConfigurationLocked = Boolean(conversation?.goal && ['active', 'paused', 'budget_limited', 'awaiting_review'].includes(conversation.goal.status))
  const goalComposerLocked = Boolean(conversation?.goal && ['active', 'awaiting_review'].includes(conversation.goal.status))
  const promptHistory = useMemo(() => (conversation?.messages || []).filter((message) => message.role === 'user').map((message) => message.content).filter(Boolean), [conversation?.messages])
  const availableModes = MODES.filter((mode) => !configuration || configuration.allowed_modes.includes(mode.id))
  const selectedModel = models.find((model) => model.selection_id === conversation?.model_selection_id)
    || models.find((model) => model.model_name === conversation?.model_name && (!conversation?.provider || model.provider === conversation.provider))
    || models.find((model) => model.is_default) || models[0]
  const usingOrganizationKey = selectedModel?.source === 'organization' || conversation?.credential_source === 'organization'
  const reasoningEfforts = selectedModel?.supported_reasoning_efforts || []
  const selectedReasoningEffort = reasoningEfforts.includes(conversation?.reasoning_effort || '')
    ? conversation!.reasoning_effort
    : selectedModel?.default_reasoning_effort
  const modeOptions = availableModes.map((mode) => ({ id: mode.id, label: mode.label, hint: mode.hint }))
  const modelOptions = models.map((model) => ({
    id: model.selection_id,
    label: `${model.provider_name} · ${model.short_name}${model.provider === 'custom_openai_compatible' ? ' · Custom endpoint' : ''}`,
    hint: model.description || `Use ${model.name} for this conversation. ${model.source === 'organization' ? 'Your organisation pays the provider directly; Costruct AI credit is not deducted.' : 'Usage is charged to the organisation Costruct AI balance.'}${model.is_default ? ` This is the ${model.source === 'organization' ? 'organisation' : 'platform'} default.` : ''}`,
  }))
  const reasoningOptions = reasoningEfforts.length
    ? reasoningEfforts.map((effort) => ({
      id: effort,
      label: effort,
      hint: REASONING_DEPTH_HINTS[effort] || `Use the ${effort} reasoning depth supported by ${selectedModel?.short_name || 'this model'}.`,
    }))
    : [{
      id: 'fixed',
      label: 'Fixed',
      hint: `${selectedModel?.short_name || 'This model'} does not expose a configurable reasoning depth.`,
    }]
  const selectedDocumentIds = Array.isArray(conversation?.context?.selected_document_ids)
    ? conversation.context.selected_document_ids.map(String)
    : []
  const includeBoardGuide = conversation?.context?.include_board_guide !== false
  const includeFullBoardGuide = conversation?.context?.include_full_board_guide === true
  const boardGuideBadge = boardGuideState === 'loading' ? 'Guide checking…'
    : boardGuideState === 'missing' ? 'Guide missing'
      : boardGuideState === 'unavailable' ? 'Guide unavailable'
        : !includeBoardGuide ? 'Guide excluded'
          : boardGuide?.freshness === 'stale' ? `Guide r${boardGuide.revision} · stale`
            : `Guide r${boardGuide?.revision} · included`
  const journeyId = typeof conversation?.context?.ai_journey === 'string' && conversation.context.ai_journey in AI_JOURNEYS
    ? conversation.context.ai_journey as AIJourneyId
    : null
  const activeJourney = journeyId ? AI_JOURNEYS[journeyId] : null
  const activeJourneyStep = Math.max(0, Math.min(2, Number(conversation?.context?.ai_journey_step) || 0))
  const configuredIssue = configuredBillingIssue(configuration)
  const billingIssue = (configuredIssue?.kind === 'credits' && selectedModel?.source === 'organization' ? null : configuredIssue) || billingIssueFor(error)
  const billingBlocked = Boolean(billingIssue)
  const goalAdministrativeCap = Math.max(1, configuration?.max_credit_budget || 25)
  const canManageBilling = configuration?.billing?.can_manage_billing !== false
  const billingHref = (() => {
    if (!billingIssue) return '/pricing'
    const parameters = new URLSearchParams({
      intent: billingIssue.kind === 'upgrade' ? 'ai-upgrade' : 'ai-credits',
      return_to: `/projects/${encodeURIComponent(projectId)}/boards/${encodeURIComponent(boardId)}`,
    })
    if (configuration?.billing?.organization_id) parameters.set('organization_id', configuration.billing.organization_id)
    return `/pricing?${parameters.toString()}${billingIssue.kind === 'credits' ? '#credits' : ''}`
  })()

  const selectJourneyStep = async (id: AIJourneyId, step: number) => {
    if (!conversation) return
    const journey = AI_JOURNEYS[id]
    await patchConversation({
      mode: journey.mode,
      context: { ...conversation.context, ai_journey: id, ai_journey_step: step },
    })
    setInput(journey.steps[step].prompt)
    window.setTimeout(() => textareaRef.current?.focus(), 0)
  }

  const submitWizard = async (prompt: string, preferredMode: AIChatMode) => {
    if (!conversation) return
    const fallbackMode = availableModes.some((mode) => mode.id === 'plan') ? 'plan' : availableModes[0]?.id || 'advisor'
    const targetMode = availableModes.some((mode) => mode.id === preferredMode) ? preferredMode : fallbackMode
    let targetConversation = conversation
    if (conversation.mode !== targetMode) {
      const updated = await patchConversation({ mode: targetMode })
      if (!updated) return
      targetConversation = updated
    }
    setWizard(null)
    await sendContent(prompt, targetConversation)
  }

  const changeMode = (nextMode: AIChatMode) => {
    if (nextMode === 'goal' && localStorage.getItem(GOAL_WARNING_STORAGE_KEY) !== GOAL_WARNING_VERSION) {
      setGoalWarningOpen(true)
      return
    }
    void patchConversation({ mode: nextMode })
  }

  const confirmGoalMode = async () => {
    const requestedCap = Number(goalCreditCap)
    if (goalCreditCap && (!Number.isInteger(requestedCap) || requestedCap < 1 || requestedCap > goalAdministrativeCap)) return
    const updated = await patchConversation({ mode: 'goal' })
    if (!updated) return
    localStorage.setItem(GOAL_WARNING_STORAGE_KEY, GOAL_WARNING_VERSION)
    setGoalWarningOpen(false)
    window.setTimeout(() => textareaRef.current?.focus(), 0)
  }

  const changeModel = (selectionId: string) => {
    const model = models.find((item) => item.selection_id === selectionId)
    if (!model) return
    void patchConversation({ model_selection_id: model.selection_id, reasoning_effort: model.default_reasoning_effort })
  }

  const navigatePromptHistory = (direction: 'up' | 'down') => {
    if (!promptHistory.length) return
    if (direction === 'up') {
      if (promptHistoryIndex.current === null) promptHistoryDraft.current = input
      promptHistoryIndex.current = promptHistoryIndex.current === null ? promptHistory.length - 1 : Math.max(0, promptHistoryIndex.current - 1)
      setInput(promptHistory[promptHistoryIndex.current])
      return
    }
    if (promptHistoryIndex.current === null) return
    if (promptHistoryIndex.current >= promptHistory.length - 1) {
      promptHistoryIndex.current = null
      setInput(promptHistoryDraft.current)
    } else {
      promptHistoryIndex.current += 1
      setInput(promptHistory[promptHistoryIndex.current])
    }
  }

  if (suspended) return null
  if (!open) return <button className="ai-chat-fab" type="button" aria-label="Open AI assistant" title="AI assistant (Alt+A)" data-tour="ai-assistant" onClick={() => setOpen(true)}>
    <CostructMark size={48} /><i aria-hidden="true" />
  </button>

  return <aside ref={panelRef} className={`ai-chat-panel${pinned ? ' ai-chat-panel--pinned' : ''}${closing ? ' ai-chat-panel--closing' : ''}`} aria-label="AI assistant" data-tour="ai-assistant" style={{ '--ai-chat-width': `${width}px` } as CSSProperties} onAnimationEnd={(event) => {
    if (event.target !== event.currentTarget || !closing) return
    setOpen(false)
    setClosing(false)
  }}>
    <PaneResizeHandle edge="left" label="AI assistant" width={width} defaultWidth={430} minWidth={360} maxWidth={720} onResize={setWidth} onResizeEnd={(nextWidth) => { setWidth(nextWidth); localStorage.setItem('costruct-ai-chat-width', String(nextWidth)) }} />
    {goalWarningOpen && <div className="ai-goal-warning-backdrop">
      <section className="ai-goal-warning" role="dialog" aria-modal="true" aria-labelledby="ai-goal-warning-title" aria-describedby="ai-goal-warning-description">
        <span className="ai-goal-warning__icon" aria-hidden="true">!</span>
        <h2 id="ai-goal-warning-title">{usingOrganizationKey ? 'Goal can make multiple provider requests' : 'Goal can use credits quickly'}</h2>
        <p id="ai-goal-warning-description">Goal may make multiple LLM requests while it works autonomously. You can pause it at any time, and your administrator-defined total {usingOrganizationKey ? 'run limit' : 'credit ceiling'} always applies.{usingOrganizationKey ? ' Your AI provider may charge your organisation directly.' : ''}</p>
        <label>Optional total {usingOrganizationKey ? 'run limit' : 'credit cap'}<small>Leave blank to use the administrative ceiling of {goalAdministrativeCap} {usingOrganizationKey ? 'execution units' : 'credits'}.</small><input aria-label={usingOrganizationKey ? 'Optional Goal run limit' : 'Optional Goal credit cap'} type="number" min={1} max={goalAdministrativeCap} value={goalCreditCap} placeholder={String(goalAdministrativeCap)} onChange={(event) => setGoalCreditCap(event.target.value)} /></label>
        {goalCreditCap && (Number(goalCreditCap) < 1 || Number(goalCreditCap) > goalAdministrativeCap || !Number.isInteger(Number(goalCreditCap))) && <p className="ai-goal-warning__validation" role="alert">Enter a whole number from 1 to {goalAdministrativeCap}.</p>}
        <footer><button type="button" disabled={busy} onClick={() => setGoalWarningOpen(false)}>Keep current mode</button><button type="button" className="primary-button" disabled={busy || Boolean(goalCreditCap && (Number(goalCreditCap) < 1 || Number(goalCreditCap) > goalAdministrativeCap || !Number.isInteger(Number(goalCreditCap))))} onClick={() => void confirmGoalMode()}>I understand, use Goal</button></footer>
      </section>
    </div>}
    <header className="ai-chat-panel__header">
      <CostructMark size={34} />
      <div><strong>Costruct AI</strong><small><i className={configuration?.is_enabled === false ? 'disabled' : ''} />{configuration?.is_enabled === false ? 'Disabled by project policy' : 'Ready'}</small></div>
      <button className="ai-chat-panel__new" type="button" aria-label="Start new chat" title="New chat" disabled={busy} onClick={() => void createSession()}><Icon path="M12 5v14M5 12h14" /></button>
      {canManageProject && <button type="button" aria-label="Open project AI administration" title="Project AI administration" onClick={onManageAI}><Icon path="M12 15.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7ZM19.4 15a8.2 8.2 0 0 0 .1-6l2-1.5-2-3.4-2.4 1A8 8 0 0 0 12 3L11.7.5H8l-.4 2.6a8 8 0 0 0-5 2L.3 4.1l-2 3.4L.5 9a8.2 8.2 0 0 0 .1 6l-2 1.5 2 3.4 2.4-1A8 8 0 0 0 8 21l.3 2.5H12l.4-2.6a8 8 0 0 0 5-2l2.3 1 2-3.4z" /></button>}
      <button className="ai-chat-panel__support" type="button" aria-label="Open support assistant" title="Product support" onClick={onSupport}><Icon path="M5 5.5h14v10H9l-4 3v-13Zm4 4h6M9 12h4" /></button>
      <button type="button" className={historyOpen ? 'active' : ''} aria-label="Conversation history" title="Conversation history" aria-expanded={historyOpen} onClick={() => setHistoryOpen((value) => !value)}><Icon path="M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 2" /></button>
      <button type="button" aria-label={pinned ? 'Unpin AI assistant' : 'Pin AI assistant'} title={pinned ? 'Unpin AI assistant' : 'Pin AI assistant'} className={`ai-chat-panel__pin${pinned ? ' active' : ''}`} aria-pressed={pinned} onClick={() => { const next = !pinned; setPinned(next); localStorage.setItem('costruct-ai-chat-pinned', String(next)) }}><Icon path="m9 4 6 0-1 5 3 3v1h-4v7l-1 1-1-1v-7H7v-1l3-3z" /></button>
      <button type="button" className="ai-chat-panel__close" aria-label="Close AI assistant" title="Close AI assistant" onClick={closePanel}><Icon path="m6 6 12 12M6 18 18 6" /></button>
    </header>

    {historyOpen && <section className="ai-chat-history" aria-label="AI conversation history">
      <header><strong>Conversations</strong><button type="button" onClick={() => void createSession()} disabled={busy}>+ New</button></header>
      <div>{sessions.map((session) => <article key={session.id} className={session.id === conversation?.id ? 'active' : ''}><button type="button" onClick={() => { void loadConversation(session.id); setHistoryOpen(false) }}><strong>{session.title}</strong><small>{MODES.find((mode) => mode.id === session.mode)?.label || session.mode} · {session.message_count} messages{session.has_active_run ? ' · running' : ''}</small></button><button type="button" className="ai-chat-history__archive" aria-label={`Archive ${session.title}`} title="Archive conversation" disabled={busy || session.has_active_run} onClick={() => void archiveSession(session.id)}><Icon path="M4 7h16v13H4zM3 3h18v4H3zm6 8h6" /></button></article>)}{historyHasMore && <button type="button" className="ai-chat-history__more" disabled={busy} onClick={() => void loadMoreSessions()}>Load more conversations</button>}</div>
    </section>}

    {skillsOpen && <section className="ai-chat-skills" aria-label="AI skills">
      <header><strong>Chat context</strong><small>Skills and project evidence</small>{canManageProject && <button type="button" onClick={onManageAI}>Manage</button>}</header>
      <div className="ai-chat-documents"><header><strong>Project documents</strong><small>Select up to 5</small></header>{documents.length ? documents.map((document) => <label key={document.id}><input type="checkbox" aria-label={document.title} checked={selectedDocumentIds.includes(document.id)} disabled={busy || (!selectedDocumentIds.includes(document.id) && selectedDocumentIds.length >= 5)} onChange={(event) => {
        const nextIds = event.target.checked ? [...selectedDocumentIds, document.id] : selectedDocumentIds.filter((id) => id !== document.id)
        void patchConversation({ context: { ...conversation?.context, selected_document_ids: nextIds } })
      }} /><span><strong>{document.title}</strong><small>{document.content_preview || 'No content preview'}</small></span></label>) : <p>No project documents yet.</p>}</div>
      {skills.map((skill) => <label key={skill.id}><input type="checkbox" checked={conversation?.selected_skill_ids.includes(skill.id) || false} disabled={busy || (!conversation?.selected_skill_ids.includes(skill.id) && (conversation?.selected_skill_ids.length || 0) >= 8)} onChange={(event) => {
        const current = conversation?.selected_skill_ids || []
        void patchConversation({ selected_skill_ids: event.target.checked ? [...current, skill.id] : current.filter((id) => id !== skill.id) })
      }} /><span><strong>{skill.name}</strong><small>{skill.description}</small></span></label>)}
    </section>}

    <div ref={messagesRef} className="ai-chat-messages" aria-live="polite">
      {conversation?.messages_has_more && <button type="button" className="ai-chat-messages__earlier" disabled={busy} onClick={() => void loadEarlierMessages()}>Load earlier messages</button>}
      {configuration && billingIssue?.kind !== 'upgrade' && !conversation?.messages?.length && !pendingSubmissionForConversation && <section className="ai-chat-welcome"><CostructMark size={42} /><p>Ask about this board, shape a plan, or select canvas objects first for tighter context.</p><small>{conversation?.mode === 'goal'
        ? `Describe the outcome; Goal will work within its total ${usingOrganizationKey ? 'run limit' : 'credit limit'}.`
        : conversation?.mode === 'agent'
          ? 'Agent applies validated changes automatically and keeps them undoable.'
          : conversation?.mode === 'plan'
            ? 'Plan stays read-only until you choose Implement plan.'
            : 'Advisor answers from project context without changing the project.'}</small></section>}
      {conversation?.messages?.map((message, messageIndex) => {
        const laterMessages = (conversation.messages || []).slice(messageIndex + 1)
        const planRunId = message.plan && message.agent_run ? message.agent_run.id : ''
        const planAccepted = Boolean(planRunId && conversation.context.accepted_plan_run_id === planRunId)
        const planDecided = Boolean(planAccepted || dismissedPlanRuns.has(planRunId) || laterMessages.some((laterMessage) => laterMessage.role === 'user'))
        const runContext = message.agent_run?.checkpoint?.context
        const implementationContext = runContext && typeof runContext === 'object' ? runContext as Record<string, unknown> : {}
        const isAgentExecution = message.agent_run?.checkpoint?.chat_mode === 'agent' || Boolean(implementationContext.accepted_plan_run_id)
        const implementationApplied = typeof message.agent_run?.result?.applied_version_id === 'string'
        const implementationUndone = typeof message.agent_run?.result?.undone_at === 'string'
        const runUndoConfirm = planUndoConfirm?.runId === message.agent_run?.id ? planUndoConfirm : null
        const proposal = message.agent_run?.proposal
        const runLive = Boolean(message.agent_run && LIVE_RUN_STATUSES.has(message.agent_run.status))
        const hideInternalRoutingPrompt = isTechnicalRouterFailure(message)
        const citations = sourceCitations(message.content, conversation.uploads || [], documents)
        const runDetails = message.agent_run ? {
          status: implementationUndone ? 'Agent changes undone' : statusLabel(message.agent_run.status),
          elapsed: formatElapsedTime(elapsedMilliseconds(message.agent_run, false)),
          usage: runUsageLabel(message.agent_run),
          error: message.agent_run.error || undefined,
        } : undefined
        const proposalActions = proposal && message.agent_run ? <>
          {message.agent_run.status === 'waiting_review' && !isAgentExecution && (canDirectWrite ? <>
            <button className="ai-chat-proposal-reject" type="button" disabled={busy} onClick={() => void decideProposal(message.agent_run!.proposal_id!, 'reject')}>Reject</button>
            <button className="ai-chat-proposal-approve" type="button" disabled={busy} onClick={() => void decideProposal(message.agent_run!.proposal_id!, 'approve')}>Approve and apply</button>
          </> : <span className="ai-chat-proposal__waiting">Awaiting a project administrator</span>)}
          {['failed', 'cancelled', 'rejected'].includes(message.agent_run.status) && <button className="ai-chat-proposal-retry" type="button" disabled={busy} onClick={async () => { await api.retryAgentRun(projectId, message.agent_run!.id, 'Retried from AI chat'); await loadConversation(conversation.id) }}>Try again</button>}
          {isAgentExecution && implementationApplied && !implementationUndone && canDirectWrite && <button type="button" className="ai-chat-plan-undo-button" disabled={busy} onClick={() => setPlanUndoConfirm({ runId: message.agent_run!.id, interveningChanges: false })}>Undo</button>}
        </> : null
        return <article key={message.id} className={`ai-chat-message ai-chat-message--${message.role}`}>
          <header>{message.role === 'user' && <strong>You</strong>}<small>{new Date(message.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</small>{message.agent_run && !proposal && !runLive && <AIRunDetailsButton run={message.agent_run} status={runDetails?.status} />}</header>
          {message.content ? proposal
            ? <p className="ai-chat-message__proposal-intro">{compactProposalIntro(message.content, proposal.summary)}</p>
            : <><AIMessageContent content={message.content} role={message.role} />{citations.length > 0 && <div className="ai-chat-citations" aria-label="Response sources">{citations.map((citation) => <span key={citation.key}><Icon path="M5 4h11l3 3v13H5zm10 0v4h4M8 12h8M8 16h6" />{citation.label}</span>)}</div>}</>
            : <p className="ai-chat-message__working"><i /><span>{statusLabel(message.status)}</span></p>}
          {message.clarification && !hideInternalRoutingPrompt && <AIClarificationPrompt
            clarification={message.clarification}
            disabled={busy || !canWrite || billingBlocked || Boolean(activeRun)}
            answered={laterMessages.some((laterMessage) => laterMessage.role === 'user')}
            onSubmit={(response) => void sendContent(response)}
          />}
          {message.plan && <AIStructuredPlanCard
            plan={message.plan}
            disabled={busy || !canWrite || billingBlocked || Boolean(activeRun)}
            accepted={planAccepted}
            decided={planDecided}
            canImplement={availableModes.some((mode) => mode.id === 'agent')}
            onImplement={() => void implementPlan(message)}
            onKeepPlanning={() => keepPlanning(planRunId)}
          />}
          {proposal && <ChangeProposalCard
            proposal={proposal}
            activeBoardId={boardId}
            activeBoardName={boardName}
            automatic={isAgentExecution}
            undone={implementationUndone}
            ariaLabel="Agent project change"
            detailsLabel="Agent change details"
            explanation={message.content ? <><AIMessageContent content={message.content} role="assistant" />{citations.length > 0 && <div className="ai-chat-citations" aria-label="Response sources">{citations.map((citation) => <span key={citation.key}><Icon path="M5 4h11l3 3v13H5zm10 0v4h4M8 12h8M8 16h6" />{citation.label}</span>)}</div>}</> : undefined}
            runDetails={runDetails}
            actions={proposalActions}
          />}
          {message.agent_run && (runLive || (!proposal && (['failed', 'cancelled', 'rejected'].includes(message.agent_run.status) || (isAgentExecution && implementationApplied && !implementationUndone && canDirectWrite)))) && <footer className={runLive ? 'ai-chat-run-live' : 'ai-chat-run-recovery'}>
            {runLive && <><span>{statusLabel(message.agent_run.status)}</span><AIRunElapsedTime run={message.agent_run} /><progress max={100} value={message.agent_run.progress} aria-label="AI run progress" /></>}
            {!proposal && ['failed', 'cancelled', 'rejected'].includes(message.agent_run.status) && <button type="button" disabled={busy} onClick={async () => { await api.retryAgentRun(projectId, message.agent_run!.id, 'Retried from AI chat'); await loadConversation(conversation.id) }}>Try again</button>}
            {!proposal && isAgentExecution && implementationApplied && !implementationUndone && canDirectWrite && <button type="button" className="ai-chat-plan-undo-button" disabled={busy} onClick={() => setPlanUndoConfirm({ runId: message.agent_run!.id, interveningChanges: false })}>Undo</button>}
          </footer>}
          {runUndoConfirm && <div className={`ai-chat-plan-undo${runUndoConfirm.interveningChanges ? ' danger' : ''}`} role="alertdialog" aria-label="Undo Agent changes">
            <strong>{runUndoConfirm.interveningChanges ? 'Later project changes will also be overwritten' : 'Undo every change from this Agent implementation?'}</strong>
            <p>{runUndoConfirm.interveningChanges ? 'The project changed after this Agent run. Continuing restores the pre-Agent baseline, including over those later edits.' : 'Costruct will first save a safety version, then restore the immutable version from immediately before this Agent run.'}</p>
            <div><button type="button" disabled={busy} onClick={() => setPlanUndoConfirm(null)}>Keep changes</button><button type="button" className="danger" disabled={busy} onClick={() => void undoPlanImplementation(message.agent_run!.id, runUndoConfirm.interveningChanges)}>Undo all agent changes</button></div>
          </div>}
        </article>
      })}
      {pendingSubmissionForConversation && <>
        <article className="ai-chat-message ai-chat-message--user ai-chat-message--pending">
          <header><strong>You</strong><small>Sending…</small></header>
          <AIMessageContent content={pendingSubmissionForConversation.content} role="user" />
        </article>
        <article className="ai-chat-message ai-chat-message--assistant ai-chat-message--pending-response" role="status" aria-live="polite" aria-busy="true" aria-label="Waiting for Costruct AI">
          <header><small>Waiting</small></header>
          <p className="ai-chat-message__working"><i /><span>Waiting for the server to start the AI response…</span></p>
          <small className="ai-chat-message__pending-note">Your message is still being sent. This can take a moment.</small>
        </article>
      </>}
    </div>

    {conversation?.goal && <section className={`ai-goal-card ai-goal-card--${conversation.goal.status}`} aria-label="Goal progress">
      <header><span><small>Goal · {conversation.goal.id.slice(0, 8)}</small><strong>{statusLabel(conversation.goal.status)}</strong></span><b>{conversation.goal.step_count} {conversation.goal.step_count === 1 ? 'step' : 'steps'}</b></header>
      <p>{conversation.goal.objective}</p>
      <div className="ai-goal-card__budget"><span><strong>{conversation.goal.credits_consumed}</strong> of {conversation.goal.effective_credit_cap} {conversation.goal.credential_source === 'organization' ? 'execution units' : 'credits'} used</span><progress aria-label={conversation.goal.credential_source === 'organization' ? 'Goal run-limit usage' : 'Goal credit usage'} max={Math.max(1, conversation.goal.effective_credit_cap)} value={conversation.goal.credits_consumed} /></div>
      {(conversation.goal.latest_evidence.length > 0 || conversation.goal.pause_reason) && <aside>{conversation.goal.pause_reason && <><strong>Paused</strong><span>{conversation.goal.pause_reason}</span></>}{conversation.goal.latest_evidence.length > 0 && <><strong>Latest evidence</strong><ul className="ai-goal-evidence">{conversation.goal.latest_evidence.map((evidence, index) => <li key={`${evidence.project_state_ref}:${index}`}><span>{evidence.claim}</span><code>{evidence.project_state_ref}</code></li>)}</ul></>}</aside>}
      <small className="ai-goal-card__provenance">{conversation.goal.provider} · {conversation.goal.model_name}{conversation.goal.reasoning_effort ? ` · ${conversation.goal.reasoning_effort} reasoning` : ''}{conversation.goal.final_version_id ? ` · final version ${conversation.goal.final_version_id}` : ''}</small>
      {conversation.goal.status === 'awaiting_review' && <p className="ai-goal-card__review">Execution is finished. A project administrator must assign the lead approver from the final version in Versions &amp; dossier.</p>}
      {(conversation.goal.can_resume || conversation.goal.status === 'budget_limited') && <label className="ai-goal-card__cap">Total {conversation.goal.credential_source === 'organization' ? 'run limit' : 'credit cap'}<input aria-label={conversation.goal.credential_source === 'organization' ? 'Updated Goal run limit' : 'Updated Goal credit cap'} type="number" min={Math.max(1, conversation.goal.user_credit_cap || 1)} max={goalAdministrativeCap} value={goalCreditCap || conversation.goal.user_credit_cap || ''} placeholder={String(conversation.goal.effective_credit_cap)} onChange={(event) => setGoalCreditCap(event.target.value)} /></label>}
      <footer>
        {conversation.goal.can_pause && <button type="button" disabled={busy} onClick={() => void runGoalAction('pause')}>Pause</button>}
        {conversation.goal.can_resume && <button type="button" className="primary-button" disabled={busy} onClick={() => void runGoalAction('resume')}>Resume</button>}
        {conversation.goal.can_cancel && <button type="button" className="danger" disabled={busy} onClick={() => void runGoalAction('cancel')}>Cancel Goal</button>}
        {conversation.goal.can_undo && <button type="button" className="danger" disabled={busy} onClick={() => conversation.goal!.undo_requires_confirmation ? setGoalUndoConfirm(true) : void runGoalAction('undo')}>Undo Goal</button>}
      </footer>
      {goalUndoConfirm && <div className="ai-goal-card__undo" role="alertdialog" aria-labelledby="ai-goal-undo-title"><strong id="ai-goal-undo-title">Later project changes will be overwritten</strong><p>Undo restores the immutable pre-Goal snapshot and keeps the full version history. Review the version comparison before continuing.</p><div><button type="button" disabled={busy} onClick={() => setGoalUndoConfirm(false)}>Keep changes</button><button type="button" className="danger" disabled={busy} onClick={() => void runGoalAction('undo', true)}>Undo and restore</button></div></div>}
    </section>}

    {activeJourney && <section className="ai-chat-journey" aria-label={`${activeJourney.title} steps`}>
      <header><span>Readiness journey</span><strong>{activeJourney.title}</strong><small>Step {activeJourneyStep + 1} of {activeJourney.steps.length}</small></header>
      <ol>{activeJourney.steps.map((step, index) => <li key={step.label} className={index === activeJourneyStep ? 'active' : index < activeJourneyStep ? 'complete' : ''}><button type="button" disabled={busy || Boolean(activeRun)} onClick={() => void selectJourneyStep(journeyId!, index)}><i>{index < activeJourneyStep ? '✓' : index + 1}</i><span><strong>{step.label}</strong><small>{step.prompt}</small></span></button></li>)}</ol>
    </section>}

    {conversation?.uploads?.length ? <div className="ai-chat-uploads">{conversation.uploads.map((uploadItem) => <span key={uploadItem.id} title={`${uploadItem.extraction_status === 'vision' ? 'Validated vision input' : 'Extracted text'} · expires ${new Date(uploadItem.expires_at).toLocaleString()}`}><b>{uploadItem.filename.split('.').pop()?.toUpperCase()}</b>{uploadItem.filename}<i>{uploadItem.extraction_status === 'vision' ? 'Vision' : 'Text'}</i><button type="button" aria-label={`Remove ${uploadItem.filename}`} disabled={busy} onClick={() => void removeUpload(uploadItem.id)}>×</button></span>)}</div> : null}
    {billingIssue ? <section className={`ai-chat-billing-callout ai-chat-billing-callout--${billingIssue.kind}`} role="alert" aria-label={billingIssue.kind === 'upgrade' ? 'AI plan upgrade required' : 'AI credits required'}>
      <span className="ai-chat-billing-callout__icon" aria-hidden="true">{billingIssue.kind === 'upgrade' ? '◇' : '◌'}</span>
      <div><small>{billingIssue.kind === 'upgrade' ? 'Paid feature' : 'AI credit'}</small><strong>{billingIssue.kind === 'upgrade' ? 'Unlock co:struct AI' : 'This workspace is out of credit'}</strong><p>{billingIssue.kind === 'upgrade' ? canManageBilling ? 'AI chat, planning, and agent workflows are available on Pro and Team. Upgrade this workspace to continue.' : 'AI is available on Pro and Team. Ask an organisation owner or administrator to upgrade this workspace.' : canManageBilling ? 'Your subscription supports AI, but there is no available prepaid balance. Open billing to add a credit pack.' : 'This workspace has no available AI balance. Ask an organisation owner or administrator to add credit.'}</p></div>
      <a href={billingHref}>{billingIssue.kind === 'upgrade' ? canManageBilling ? 'View Pro' : 'Compare plans' : canManageBilling ? 'Manage AI credits' : 'View credit options'}<span aria-hidden="true">→</span></a>
    </section> : error && <p className="ai-chat-error" role="alert">{error.message}</p>}
    {!wizard && !activeRun && !goalConfigurationLocked && <nav className="ai-chat-quick-actions" aria-label="AI quick actions">
      <button type="button" disabled={busy || !canWrite || billingBlocked} onClick={() => setWizard('grill')}><span aria-hidden="true">♨</span>Grill me</button>
      {availableModes.some((mode) => mode.id === 'plan') && <button type="button" disabled={busy || !canWrite || billingBlocked} onClick={() => setWizard('planning')}><span aria-hidden="true">◇</span>Project planning</button>}
      {availableModes.some((mode) => mode.id === AI_JOURNEYS.readiness.mode) && <button type="button" disabled={busy || !canWrite || billingBlocked} onClick={() => void selectJourneyStep('readiness', 0)}><span aria-hidden="true">✓</span>Readiness review</button>}
    </nav>}
    {wizard && <AIChatWizard key={wizard} kind={wizard} selectedObjectCount={selectedNodeIds.length + selectedEdgeIds.length} disabled={busy || Boolean(activeRun) || !canWrite} onCancel={() => setWizard(null)} onSubmit={submitWizard} />}
    {!wizard && <><div className="ai-chat-composer-controls has-reasoning" aria-label="AI chat controls">
      <AIControlSelect label="Mode" ariaLabel="AI chat mode" value={conversation?.mode || configuration?.default_mode || availableModes[0]?.id || 'advisor'} options={modeOptions} disabled={!conversation || busy || Boolean(activeRun) || goalConfigurationLocked || configuration?.is_enabled === false || billingBlocked} onChange={(value) => changeMode(value as AIChatMode)} />
      <AIControlSelect className="ai-chat-model-control" label="Model" ariaLabel="AI model" value={selectedModel?.selection_id || ''} options={modelOptions} disabled={!conversation || busy || Boolean(activeRun) || goalConfigurationLocked || !models.length || configuration?.is_enabled === false || billingBlocked} onChange={changeModel} />
      <AIControlSelect className="ai-chat-reasoning-control" label="Depth" ariaLabel="Depth" value={selectedReasoningEffort || 'fixed'} options={reasoningOptions} disabled={!reasoningEfforts.length || !conversation || busy || Boolean(activeRun) || goalConfigurationLocked || configuration?.is_enabled === false || billingBlocked} onChange={(value) => void patchConversation({ reasoning_effort: value })} />
      {conversation?.mode === 'goal' && !conversation.goal && <label className="ai-chat-goal-cap"><span>Goal {usingOrganizationKey ? 'run limit' : 'cap'}</span><input aria-label={usingOrganizationKey ? 'Goal total run limit' : 'Goal total credit cap'} type="number" min={1} max={goalAdministrativeCap} value={goalCreditCap} placeholder={String(goalAdministrativeCap)} disabled={busy || Boolean(activeRun)} onChange={(event) => setGoalCreditCap(event.target.value)} /></label>}
      <button type="button" className={skillsOpen ? 'active' : ''} aria-label="Chat settings" aria-expanded={skillsOpen} disabled={!conversation || busy || Boolean(activeRun) || billingBlocked} onClick={() => setSkillsOpen((value) => !value)}><Icon path="M12 15.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7ZM19.4 15a8.2 8.2 0 0 0 .1-6l2-1.5-2-3.4-2.4 1A8 8 0 0 0 12 3L11.7.5H8l-.4 2.6a8 8 0 0 0-5 2L.3 4.1l-2 3.4L.5 9a8.2 8.2 0 0 0 .1 6l-2 1.5 2 3.4 2.4-1A8 8 0 0 0 8 21l.3 2.5H12l.4-2.6a8 8 0 0 0 5-2l2.3 1 2-3.4z" /><span>Skills {conversation?.selected_skill_ids.length || 0} · Docs {selectedDocumentIds.length}</span></button>
      <span className={`ai-chat-context-chip${conversation?.active_board_id && conversation.active_board_id !== boardId ? ' is-switched' : ''}`} title={conversation?.active_board_id && conversation.active_board_id !== boardId ? `Viewing ${boardName}; this conversation was previously used on ${typeof conversation.context?.board_name === 'string' ? conversation.context.board_name : 'another board'}. The agent will resolve the intended target.` : `Viewing ${boardName}; the agent will resolve whether this request belongs here, on an existing board, or on a new board.`}><Icon path="M12 3 20 7 12 11 4 7zm8 8-8 4-8-4m16 4-8 4-8-4" />Viewing: {boardName}{conversation?.active_board_id && conversation.active_board_id !== boardId ? ` · Switched from ${typeof conversation.context?.board_name === 'string' ? conversation.context.board_name : 'previous board'}` : ''}{contextNodeIds.length + contextEdgeIds.length ? ` · ${contextNodeIds.length + contextEdgeIds.length} selected` : ''}</span>
      <button type="button" className={`ai-chat-guide-badge is-${boardGuideState}${!includeBoardGuide ? ' is-excluded' : ''}${boardGuide?.freshness === 'stale' ? ' is-stale' : ''}`} aria-pressed={includeBoardGuide} disabled={!conversation || busy || boardGuideState !== 'ready'} title={boardGuideState === 'ready' ? `${includeBoardGuide ? 'Summary, resolved references, and up to three matched sections will be sent.' : 'This conversation will not send the board guide.'} Select to ${includeBoardGuide ? 'exclude' : 'include'} it.` : boardGuideBadge} onClick={() => void patchConversation({ context: { ...conversation?.context, include_board_guide: !includeBoardGuide } })}><Icon path="M6 3.5h9l3 3v14H6zm8.5 0v4h3.5M9 11h6M9 15h6" />{boardGuideBadge}</button>
      {boardGuideState === 'ready' && includeBoardGuide && <button type="button" className={`ai-chat-guide-badge${includeFullBoardGuide ? ' is-full' : ''}`} aria-pressed={includeFullBoardGuide} disabled={!conversation || busy} title={includeFullBoardGuide ? 'The full guide will be sent for this conversation. Select to return to matched sections.' : 'Select to send the full guide for this conversation instead of matched sections.'} onClick={() => void patchConversation({ context: { ...conversation?.context, include_full_board_guide: !includeFullBoardGuide } })}>{includeFullBoardGuide ? 'Full guide selected' : 'Use full guide'}</button>}
    </div>
    <form className={`ai-chat-input${dragOver ? ' is-drag-over' : ''}`} onSubmit={(event) => void send(event)} onDragOver={(event) => { event.preventDefault(); if (canWrite && !busy) setDragOver(true) }} onDragLeave={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragOver(false) }} onDrop={(event) => { event.preventDefault(); setDragOver(false); const file = event.dataTransfer.files[0]; if (file) void upload(file) }}>
      <input ref={fileRef} hidden type="file" accept=".md,.txt,.csv,.xml,.json,.pdf,.png,.jpg,.jpeg,.gif,.webp" onChange={(event) => { const file = event.target.files?.[0]; if (file) void upload(file); event.currentTarget.value = '' }} />
      <textarea ref={textareaRef} aria-label="Message Costruct AI" value={input} rows={1} placeholder={billingIssue?.kind === 'upgrade' ? 'Choose a paid plan to use AI' : billingIssue?.kind === 'credits' ? 'Add AI credits to continue' : configuration?.is_enabled === false ? 'AI is disabled for this project' : conversation?.mode === 'goal' && !conversation.goal ? 'Describe the outcome for Goal…' : conversation?.goal && ['paused', 'budget_limited'].includes(conversation.goal.status) ? 'Add feedback before resuming Goal…' : canWrite ? 'Ask about this project…' : 'Project editors can use AI chat'} disabled={!canWrite || busy || goalComposerLocked || configuration?.is_enabled === false || billingBlocked} onChange={(event) => { promptHistoryIndex.current = null; setInput(event.target.value) }} onKeyDown={(event) => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); void send(); return } if (event.key === 'ArrowUp' && event.currentTarget.selectionStart === 0) { event.preventDefault(); navigatePromptHistory('up') } else if (event.key === 'ArrowDown' && event.currentTarget.selectionStart === event.currentTarget.value.length) { event.preventDefault(); navigatePromptHistory('down') } }} />
      <div><button type="button" aria-label="Attach context file" disabled={!conversation || busy || !canWrite || goalComposerLocked || billingBlocked} onClick={() => fileRef.current?.click()}><Icon path="M8 12.5 14.5 6a3 3 0 0 1 4.2 4.2l-8.3 8.3a5 5 0 0 1-7.1-7.1l8-8" /></button><small>{billingBlocked ? 'Billing access is required to continue' : pendingSubmissionForConversation ? 'Sending message…' : sendConfirmationCue ? 'Review the draft, then press send to confirm' : conversation?.goal && ['paused', 'budget_limited'].includes(conversation.goal.status) ? 'Feedback is saved for the next Goal step' : 'Enter to send · Shift+Enter for a new line'}</small>{activeRun ? <button type="button" className="ai-chat-stop" disabled={busy} onClick={async () => { await api.cancelAgentRun(projectId, activeRun.id); await loadConversation(conversation!.id) }}>Stop</button> : <button className={`ai-chat-send${sendConfirmationCue ? ' needs-confirmation' : ''}`} type="submit" aria-label="Send message" disabled={!input.trim() || busy || !canWrite || goalComposerLocked || billingBlocked} onAnimationEnd={() => setSendConfirmationCue(null)}><Icon path="m4 4 16 8-16 8 3-8zm3 8h13" /></button>}</div>
    </form></>}
  </aside>
}
