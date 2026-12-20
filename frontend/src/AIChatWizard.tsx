import { useState, type ReactNode } from 'react'
import type { AIChatMode } from './types'

export type AIChatWizardKind = 'grill' | 'planning'

type SubmitWizard = (prompt: string, preferredMode: AIChatMode) => void | Promise<void>

const READINESS_FOCUS = [
  ['all', 'Full readiness assessment'],
  ['ownership', 'Owners and accountable roles'],
  ['rules', 'Rules, controls and permissions'],
  ['data', 'Data sources and quality'],
  ['approvals', 'Approvals and exceptions'],
  ['rollback', 'Rollback and audit trail'],
  ['acceptance', 'Acceptance criteria and evidence'],
] as const

const ANGLES = [
  ['consistency', 'Consistency and naming'],
  ['completeness', 'Completeness and gaps'],
  ['risks', 'Risks and concerns'],
  ['all', 'All angles'],
] as const

function WizardHeader({ title, hint, canBack, onBack, onCancel }: { title: string; hint: string; canBack: boolean; onBack: () => void; onCancel: () => void }) {
  return <header className="ai-chat-wizard__header">
    {canBack && <button type="button" aria-label="Previous wizard step" onClick={onBack}>←</button>}
    <span><strong>{title}</strong><small>{hint}</small></span>
    <button type="button" aria-label="Close wizard" onClick={onCancel}>×</button>
  </header>
}

function WizardOptions({ children }: { children: ReactNode }) {
  return <div className="ai-chat-wizard__options">{children}</div>
}

function Option({ children, onClick, disabled = false }: { children: ReactNode; onClick: () => void; disabled?: boolean }) {
  return <button type="button" disabled={disabled} onClick={onClick}>{children}<span aria-hidden="true">›</span></button>
}

export function AIChatWizard({ kind, selectedObjectCount, disabled, onCancel, onSubmit }: {
  kind: AIChatWizardKind
  selectedObjectCount: number
  disabled: boolean
  onCancel: () => void
  onSubmit: SubmitWizard
}) {
  return kind === 'grill'
    ? <GrillWizard selectedObjectCount={selectedObjectCount} disabled={disabled} onCancel={onCancel} onSubmit={onSubmit} />
    : <PlanningWizard disabled={disabled} onCancel={onCancel} onSubmit={onSubmit} />
}

type GrillStep = 'scope' | 'readiness' | 'readiness-focus' | 'angle' | 'area' | 'intensity'

function GrillWizard({ selectedObjectCount, disabled, onCancel, onSubmit }: { selectedObjectCount: number; disabled: boolean; onCancel: () => void; onSubmit: SubmitWizard }) {
  const [step, setStep] = useState<GrillStep>('scope')
  const [history, setHistory] = useState<GrillStep[]>([])
  const [scope, setScope] = useState('page')
  const [readiness, setReadiness] = useState(true)
  const [focus, setFocus] = useState<string[]>(['all'])
  const [angle, setAngle] = useState('all')
  const [customAngle, setCustomAngle] = useState('')
  const [area, setArea] = useState('')

  const go = (next: GrillStep) => { setHistory((current) => [...current, step]); setStep(next) }
  const back = () => setHistory((current) => {
    const next = [...current]
    const previous = next.pop()
    if (previous) setStep(previous)
    return next
  })
  const afterReadiness = (includeReadiness: boolean) => {
    setReadiness(includeReadiness)
    go(includeReadiness ? 'readiness-focus' : 'angle')
  }
  const afterAngle = (nextAngle: string) => {
    setAngle(nextAngle)
    go(scope === 'area' ? 'area' : 'intensity')
  }
  const submit = (intensity: 'medium' | 'relentless') => {
    const prompt = [
      '[GRILL_ME_SESSION]',
      `scope=${scope}`,
      `readiness=${readiness}`,
      `readiness_focus=[${readiness ? focus.join(',') : ''}]`,
      `angles=[${angle}]`,
      area.trim() ? `area="${area.trim().replaceAll('"', '\\"')}"` : '',
      `intensity=${intensity}`,
      '',
      intensity === 'relentless'
        ? 'Begin with a concise assessment, then question me one decision at a time until the scope, evidence, risks and assumptions are defensible.'
        : 'Give me a structured, candid critique with evidence-linked gaps, risks, and the most useful questions to answer next.',
    ].filter(Boolean).join(' ')
    void onSubmit(prompt, readiness ? 'plan' : 'advisor')
  }
  const shell = (title: string, hint: string, content: ReactNode) => <section className="ai-chat-wizard" aria-label="Grill me wizard">
    <WizardHeader title={title} hint={hint} canBack={history.length > 0} onBack={back} onCancel={onCancel} />
    {content}
  </section>

  if (step === 'scope') return shell('What should I review?', 'A tighter scope produces a more useful critique.', <WizardOptions>
    <Option disabled={disabled} onClick={() => { setScope('page'); go('readiness') }}>This page</Option>
    <Option disabled={disabled} onClick={() => { setScope('project'); go('readiness') }}>Whole project</Option>
    {selectedObjectCount > 0 && <Option disabled={disabled} onClick={() => { setScope('selection'); go('readiness') }}>Selected objects <small>{selectedObjectCount} selected</small></Option>}
    <Option disabled={disabled} onClick={() => { setScope('area'); go('readiness') }}>A specific area</Option>
  </WizardOptions>)

  if (step === 'readiness') return shell('Include an Agentic AI readiness assessment?', 'Score what is safe to delegate before the critique.', <WizardOptions>
    <Option disabled={disabled} onClick={() => afterReadiness(true)}><strong>Yes, assess readiness</strong><small>Owners, rules, data, permissions, approvals, rollback and evidence</small></Option>
    <Option disabled={disabled} onClick={() => afterReadiness(false)}>No, classic critique</Option>
  </WizardOptions>)

  if (step === 'readiness-focus') {
    const toggle = (key: string) => setFocus((current) => {
      if (key === 'all') return ['all']
      const withoutAll = current.filter((item) => item !== 'all')
      const next = withoutAll.includes(key) ? withoutAll.filter((item) => item !== key) : [...withoutAll, key]
      return next.length ? next : ['all']
    })
    return shell('Which readiness areas should I assess?', 'Choose several, or retain the full assessment.', <>
      <div className="ai-chat-wizard__checks">{READINESS_FOCUS.map(([key, label]) => <label key={key}><input type="checkbox" checked={focus.includes(key)} disabled={disabled} onChange={() => toggle(key)} />{label}</label>)}</div>
      <button className="ai-chat-wizard__continue" type="button" disabled={disabled} onClick={() => go('angle')}>Continue</button>
    </>)
  }

  if (step === 'angle') return shell('What angle should I focus on?', 'Pick one, or describe your own focus.', <>
    <WizardOptions>{ANGLES.map(([key, label]) => <Option key={key} disabled={disabled} onClick={() => afterAngle(key)}>{label}</Option>)}</WizardOptions>
    <form className="ai-chat-wizard__inline" onSubmit={(event) => { event.preventDefault(); if (customAngle.trim()) afterAngle(customAngle.trim()) }}>
      <input aria-label="Custom grilling focus" value={customAngle} disabled={disabled} placeholder="Or type your own focus…" onChange={(event) => setCustomAngle(event.target.value)} />
      <button type="submit" aria-label="Use custom grilling focus" disabled={disabled || !customAngle.trim()}>→</button>
    </form>
  </>)

  if (step === 'area') return shell('Describe the area to review', 'Be specific about the flow, system or delivery concern.', <form className="ai-chat-wizard__detail" onSubmit={(event) => { event.preventDefault(); if (area.trim()) go('intensity') }}>
    <textarea aria-label="Area to grill" rows={2} value={area} disabled={disabled} autoFocus placeholder="e.g. the authentication flow across the API gateway" onChange={(event) => setArea(event.target.value)} />
    <button type="submit" disabled={disabled || !area.trim()}>Continue</button>
  </form>)

  return shell(readiness ? 'How deep should the assessment go?' : 'How hard should I grill you?', 'Choose a compact review or an interactive deep dive.', <WizardOptions>
    <Option disabled={disabled} onClick={() => submit('medium')}><strong>{readiness ? 'Standard assessment' : 'Medium'}</strong><small>Structured scorecard, key gaps and next questions</small></Option>
    <Option disabled={disabled} onClick={() => submit('relentless')}><strong>{readiness ? 'Deep-dive assessment' : 'Relentless'}</strong><small>One question at a time until the decisions are defensible</small></Option>
  </WizardOptions>)
}

type PlanningStep = 'options' | 'describe' | 'update'

function PlanningWizard({ disabled, onCancel, onSubmit }: { disabled: boolean; onCancel: () => void; onSubmit: SubmitWizard }) {
  const [step, setStep] = useState<PlanningStep>('options')
  const [detail, setDetail] = useState('')
  const send = (action: string, value: string, mode: AIChatMode) => void onSubmit(`[PROJECT_PLANNING] action=${action} detail="${value.trim().replaceAll('"', '\\"')}"\n\nUse the current project and board as source context. Make assumptions explicit and keep proposed changes reviewable.`, mode)
  const shell = (title: string, hint: string, content: ReactNode) => <section className="ai-chat-wizard" aria-label="Project planning wizard">
    <WizardHeader title={title} hint={hint} canBack={step !== 'options'} onBack={() => { setDetail(''); setStep('options') }} onCancel={onCancel} />
    {content}
  </section>

  if (step === 'options') return shell('What would you like to do?', 'Choose a project-planning action.', <WizardOptions>
    <Option disabled={disabled} onClick={() => setStep('describe')}><strong>Create or describe a project plan</strong><small>Outcomes, milestones, dependencies and acceptance checks</small></Option>
    <Option disabled={disabled} onClick={() => send('review_recent_activity', 'Summarise material changes, decisions, blockers and emerging delivery risks.', 'plan')}>Review recent project activity</Option>
    <Option disabled={disabled} onClick={() => setStep('update')}><strong>Update the project plan</strong><small>Prepare governed, reviewable changes to the current plan</small></Option>
  </WizardOptions>)

  if (step === 'describe') return shell('What do you want described?', 'Use the quick option or specify the planning outcome.', <>
    <WizardOptions><Option disabled={disabled} onClick={() => send('create_or_describe', 'Describe the project plan at a high level.', 'plan')}>Describe high level</Option></WizardOptions>
    <DetailForm label="Planning detail" value={detail} disabled={disabled} placeholder="Or type what you want planned…" submitLabel="Create plan" onChange={setDetail} onSubmit={() => send('create_or_describe', detail, 'plan')} />
  </>)

  return shell('What do you want to update?', 'Describe the change; the agent will prepare it for review.', <DetailForm label="Plan update" value={detail} disabled={disabled} placeholder="e.g. move the API milestone back two weeks" submitLabel="Prepare update" onChange={setDetail} onSubmit={() => send('update_project_plan', detail, 'agent')} />)
}

function DetailForm({ label, value, disabled, placeholder, submitLabel, onChange, onSubmit }: { label: string; value: string; disabled: boolean; placeholder: string; submitLabel: string; onChange: (value: string) => void; onSubmit: () => void }) {
  return <form className="ai-chat-wizard__detail" onSubmit={(event) => { event.preventDefault(); if (value.trim()) onSubmit() }}>
    <textarea aria-label={label} rows={2} value={value} disabled={disabled} autoFocus placeholder={placeholder} onChange={(event) => onChange(event.target.value)} />
    <button type="submit" disabled={disabled || !value.trim()}>{submitLabel}</button>
  </form>
}
