import { useEffect, useRef, useState, type CSSProperties, type KeyboardEvent } from 'react'
import './PublicProductDemo.css'
import { ProcessMap3d, ReadinessSteps } from './ProcessMap3d'

interface Props {
  onStartProject: () => void
}

interface DemoStage {
  id: string
  number: string
  label: string
  eyebrow: string
  title: string
  description: string
  header: string
  footer: string
  durationMs: number
}

/* One case, end to end: a single bank-account onboarding case is the thread through seven beats (60s).
 * Banking is only the example — the copy says plainly that the same approach applies in any sector. */
const stages: DemoStage[] = [
  {
    id: 'hook',
    number: '01',
    label: 'The problem',
    eyebrow: 'Why agents stall',
    title: 'Agents need a governed model.',
    description: 'Agents act on prompts — not on who owns what, which systems they may touch, or which controls apply. Follow one case to see the difference.',
    header: 'Bank account onboarding · not started',
    footer: '01 / 07 · Most companies see no gains from agentic AI. Here’s why — and what changes.',
    durationMs: 6_000,
  },
  {
    id: 'ask-agent',
    number: '02',
    label: 'Ask your AI',
    eyebrow: 'Your AI assistant',
    title: 'Ask your AI.',
    description: 'Use the AI assistant you already have, or ours. It checks your organisation’s rules first, then drafts the work for you to approve.',
    header: 'Bank account onboarding · requested',
    footer: '02 / 07 · Ask for an onboarding process. The assistant checks your rules before it drafts anything.',
    durationMs: 8_000,
  },
  {
    id: 'model',
    number: '03',
    label: 'Model the process',
    eyebrow: 'BPMN on the 3D canvas',
    title: 'The process appears.',
    description: 'co:struct turns the agent’s answer into canonical BPMN on your canvas — then assesses it before anything runs.',
    header: 'Bank account onboarding · modelled',
    footer: '03 / 07 · co:struct turns the answer into a real process — and finds 3 missing controls.',
    durationMs: 10_000,
  },
  {
    id: 'govern-bpmn',
    number: '04',
    label: 'Govern',
    eyebrow: 'Controls & readiness',
    title: 'Find the gaps. Fix them.',
    description: 'The case halts at the approval gate. Add the three missing controls — each lands on the step it governs — and readiness climbs from 38% to 86%.',
    header: 'Bank account onboarding · governed',
    footer: '04 / 07 · The case halts at the gate. Three controls land — readiness climbs from 38% to 86%.',
    durationMs: 12_000,
  },
  {
    id: 'design-org',
    number: '05',
    label: 'Own',
    eyebrow: 'People & ownership',
    title: 'Put names on every gate.',
    description: 'Accountable owners are part of the same model, linked to the steps and decisions they sign.',
    header: 'Bank account onboarding · owned',
    footer: '05 / 07 · Every gate gets a named, accountable owner.',
    durationMs: 8_000,
  },
  {
    id: 'connect-data',
    number: '06',
    label: 'Systems & data',
    eyebrow: 'Systems · DBML',
    title: 'Give agents the terrain.',
    description: 'Show agents exactly which systems and data they may touch. The data owner approves the boundary before any change is applied.',
    header: 'Bank account onboarding · bounded',
    footer: '06 / 07 · Agents see exactly which systems and data they may touch — approved by the data owner.',
    durationMs: 8_000,
  },
  {
    id: 'prove',
    number: '07',
    label: 'Prove it',
    eyebrow: 'Run · record · any sector',
    title: 'Delegated safely. On the record.',
    description: 'The case runs end to end, every decision recorded. Banking was the example — the same approach works in any sector.',
    header: 'Bank account onboarding · complete',
    footer: '07 / 07 · Delegated safely, recorded forever — and the same approach works in any sector.',
    durationMs: 8_000,
  },
]

export default function PublicProductDemo({ onStartProject }: Props) {
  const playerRef = useRef<HTMLDivElement | null>(null)
  const visualRef = useRef<HTMLDivElement | null>(null)
  const stageScale = useStageScale(visualRef)
  const [stageIndex, setStageIndex] = useState(0)
  const [started, setStarted] = useState(false)
  const [playing, setPlaying] = useState(false)
  const [completed, setCompleted] = useState(false)
  const [reducedMotion, setReducedMotion] = useState(false)
  const remainingMsRef = useRef(stages[0].durationMs)
  const stage = stages[stageIndex]

  useEffect(() => {
    const query = window.matchMedia?.('(prefers-reduced-motion: reduce)')
    if (!query) return
    const update = () => setReducedMotion(query.matches)
    update()
    query.addEventListener?.('change', update)
    return () => query.removeEventListener?.('change', update)
  }, [])

  useEffect(() => { remainingMsRef.current = stage.durationMs }, [stage.durationMs, stageIndex])

  useEffect(() => {
    if (!playing || reducedMotion) return
    const startedAt = Date.now()
    let advanced = false
    const timeout = window.setTimeout(() => {
      advanced = true
      if (stageIndex === stages.length - 1) {
        setPlaying(false)
        setCompleted(true)
        return
      }
      setStageIndex((current) => current + 1)
    }, remainingMsRef.current)
    return () => {
      window.clearTimeout(timeout)
      if (!advanced) remainingMsRef.current = Math.max(100, remainingMsRef.current - (Date.now() - startedAt))
    }
  }, [playing, reducedMotion, stageIndex])

  useEffect(() => {
    const pauseWhenHidden = () => { if (document.hidden) setPlaying(false) }
    document.addEventListener('visibilitychange', pauseWhenHidden)
    return () => document.removeEventListener('visibilitychange', pauseWhenHidden)
  }, [])

  useEffect(() => {
    if (!('IntersectionObserver' in window) || !playerRef.current) return
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) setPlaying(false)
    }, { threshold: .12 })
    observer.observe(playerRef.current)
    return () => observer.disconnect()
  }, [])

  const selectStage = (nextIndex: number) => {
    setStarted(true)
    setPlaying(false)
    setCompleted(nextIndex === stages.length - 1)
    setStageIndex(nextIndex)
  }
  const handleChapterKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    let nextIndex: number | undefined
    if (event.key === 'ArrowDown' || event.key === 'ArrowRight') nextIndex = (index + 1) % stages.length
    if (event.key === 'ArrowUp' || event.key === 'ArrowLeft') nextIndex = (index - 1 + stages.length) % stages.length
    if (event.key === 'Home') nextIndex = 0
    if (event.key === 'End') nextIndex = stages.length - 1
    if (nextIndex === undefined) return
    event.preventDefault()
    selectStage(nextIndex)
    window.requestAnimationFrame(() => document.getElementById(`demo-tab-${stages[nextIndex!].id}`)?.focus())
  }
  const start = () => {
    setStarted(true)
    setCompleted(false)
    if (!reducedMotion) setPlaying(true)
  }
  const togglePlayback = () => {
    if (!started) return start()
    if (completed && stageIndex === stages.length - 1) {
      setStageIndex(0)
      setCompleted(false)
    }
    setPlaying((current) => reducedMotion ? false : !current)
  }
  const replay = () => {
    remainingMsRef.current = stages[0].durationMs
    setStarted(true)
    setStageIndex(0)
    setCompleted(false)
    setPlaying(!reducedMotion)
  }

  const playerStyle = { '--demo-duration': `${stage.durationMs}ms` } as CSSProperties

  return <section className="public-demo" aria-labelledby="public-demo-title">
    <header className="public-demo__intro">
      <div><small>II — See it work</small><span>One case · end to end · any sector</span></div>
      <h2 id="public-demo-title">Follow one case,<br />end to end.</h2>
      <p>One bank-account onboarding case goes from a single prompt to governed, delegated work in 60 seconds. Banking is just the example: the same approach works for insurance, healthcare, energy, defence, the public sector — any regulated or complex operation.</p>
    </header>

    <div ref={playerRef} className={`public-demo__player${playing ? ' is-playing' : ''}${started ? ' has-started' : ''}`} style={playerStyle}>
      <nav className="public-demo__chapters" role="tablist" aria-label="Guided demo chapters" aria-orientation="vertical">
        {stages.map((item, index) => <button
          id={`demo-tab-${item.id}`}
          key={item.id}
          type="button"
          role="tab"
          aria-selected={stageIndex === index}
          aria-controls="public-demo-panel"
          tabIndex={stageIndex === index ? 0 : -1}
          className={stageIndex === index ? 'active' : stageIndex > index ? 'complete' : ''}
          onClick={() => selectStage(index)}
          onKeyDown={(event) => handleChapterKeyDown(event, index)}
        ><i>{item.number}</i><span><strong>{item.label}</strong><small>{item.eyebrow}</small></span><b aria-hidden="true" /></button>)}
      </nav>

      <div className="public-demo__screen">
        <header className="public-demo__screen-bar">
          <span className="public-demo__screen-wordmark">co<i>:</i>struct</span>
          <span>{stage.header}</span>
          <span><i /> Governed workspace</span>
        </header>
        <div
          id="public-demo-panel"
          className={`public-demo__stage public-demo__stage--${stage.id}`}
          role="tabpanel"
          aria-labelledby={`demo-tab-${stage.id}`}
          tabIndex={0}
        >
          <header className="public-demo__stage-copy">
            <small>{stage.eyebrow}</small><h3>{stage.title}</h3><p>{stage.description}</p>
          </header>
          <div ref={visualRef} className="public-demo__stage-visual" aria-hidden="true"><div key={stage.id} className="public-demo__stage-scale" style={{ '--stage-scale': stageScale } as CSSProperties}><StageVisual stageIndex={stageIndex} completed={completed} /></div></div>
          {!started && <button className="public-demo__start" type="button" onClick={start}><span>Play guided demo</span><small>Seven beats · 60 seconds</small><i aria-hidden="true">▶</i></button>}
        </div>
        <footer className="public-demo__screen-footer">
          <p role="status" aria-live="polite" aria-atomic="true">{stage.footer}</p>
          <div className="public-demo__controls">
            <button className="public-demo__chapter-arrow" type="button" aria-label="Previous demo chapter" disabled={stageIndex === 0} onClick={() => selectStage(stageIndex - 1)}>‹</button>
            <button type="button" disabled={reducedMotion && started} aria-label={reducedMotion && started ? 'Reduced-motion demo uses manual chapter controls' : playing ? 'Pause guided demo' : completed ? 'Replay guided demo' : 'Play guided demo'} onClick={completed ? replay : togglePlayback}>{reducedMotion && started ? 'Manual' : playing ? 'Pause' : completed ? 'Replay' : 'Play'}</button>
            <button className="public-demo__chapter-arrow" type="button" aria-label="Next demo chapter" disabled={stageIndex === stages.length - 1} onClick={() => selectStage(stageIndex + 1)}>›</button>
          </div>
        </footer>
        <div className="public-demo__progress" aria-hidden="true">{stages.map((item, index) => <i key={item.id} className={index < stageIndex ? 'complete' : index === stageIndex ? 'active' : ''}><span /></i>)}</div>
      </div>
    </div>

    <div className="public-demo__afterword"><p><strong>One governed model.</strong> Every process, decision, role, dependency, system and table stays connected to the reason the work exists.</p><button type="button" onClick={onStartProject}>Start with your own model →</button></div>
  </section>
}

/* The stage screens are authored at a fixed design width and scaled up to fill the player,
 * so their (deliberately dense) UI text grows with the screen instead of staying 6–9px. */
const STAGE_DESIGN_WIDTH = 700
const STAGE_MAX_SCALE = 2.2
function useStageScale(ref: { current: HTMLDivElement | null }) {
  const [scale, setScale] = useState(1)
  useEffect(() => {
    const element = ref.current
    if (!element || typeof ResizeObserver === 'undefined') return
    const update = () => {
      const width = element.clientWidth
      const next = window.innerWidth > 820 ? Math.min(STAGE_MAX_SCALE, Math.max(1, width / STAGE_DESIGN_WIDTH)) : 1
      setScale((current) => Math.abs(current - next) < .005 ? current : Math.round(next * 1000) / 1000)
    }
    update()
    const observer = new ResizeObserver(update)
    observer.observe(element)
    return () => observer.disconnect()
  }, [ref])
  return scale
}

function StageVisual({ stageIndex, completed }: { stageIndex: number; completed: boolean }) {
  const id = stages[stageIndex].id
  if (id === 'hook') return <HookStage />
  if (id === 'ask-agent') return <AskStage />
  if (id === 'model') return <ModelStage />
  if (id === 'govern-bpmn') return <BpmnStage />
  if (id === 'design-org') return <OrganisationStage />
  if (id === 'connect-data') return <DatabaseStage completed={completed} />
  return <ProveStage />
}

const sectors = ['Banking', 'Insurance', 'Healthcare', 'Energy', 'Defence', 'Public sector', 'Manufacturing']

function HookStage() {
  return <div className="demo-hook">
    <p className="demo-hook__stat"><b>90%</b> of CEOs aren’t seeing productivity gains from agentic AI.</p>
    <p className="demo-hook__why">Agents act on prompts — not on a governed model.</p>
    <div className="demo-hook__case"><small>Follow one case</small><strong>Bank account onboarding</strong><span>Banking is the example. The same approach works in any sector.</span></div>
  </div>
}

function BpmnWorkspace({ mode }: { mode: 'build' | 'govern' }) {
  return <section className="demo-bpmn-workspace"><header><span>Customer onboarding.bpmn</span><small>Canonical BPMN 2.0</small><button className="demo-assess-target">Assess readiness</button></header><nav className="demo-bpmn-tools"><b>↖</b><b className="active">▣ Task</b><b>◇ Gateway</b><b>○ Event</b><b>↗ Connect</b><b className="demo-bpmn-camera" aria-label="Camera: 3D">2D <em>3D</em></b></nav><div className="demo-bpmn-lanes"><ProcessMap3d mode={mode} /></div></section>
}

function ModelStage() {
  return <div className="demo-bpmn-v2 demo-model">
    <BpmnWorkspace mode="build" />
    <div className="demo-model__gaps"><small>Readiness assessment</small><strong><b>38%</b> · 3 controls missing</strong><span>No approval owner · no data boundary · no audit evidence</span></div>
    <Cursor variant="bpmn-create" label="Add task" />
    <Cursor variant="bpmn-assess" label="Assess" />
  </div>
}

function ProveStage() {
  return <div className="demo-prove">
    <section className="demo-prove__run"><small>Onboarding · run</small>{[['Submit · Evidence', 'Customer'], ['KYC screening', 'AI agent · read-only'], ['Owner sign-off', 'Process owner'], ['Activate account', 'Agent'], ['Audit evidence', 'Append-only']].map(([step, who]) => <p key={step}><i>✓</i><strong>{step}</strong><span>{who}</span></p>)}</section>
    <section className="demo-prove__dossier"><small>Change dossier</small><strong>Customer onboarding</strong><span>Reason · owner · controls · sign-off · lineage — all on record.</span><b className="demo-prove__stamp"><em>Approved</em>on record</b></section>
    <section className="demo-prove__sectors"><small>Same approach · any regulated sector</small><div>{sectors.map((sector) => <span key={sector} className={sector === 'Banking' ? 'is-example' : ''}>{sector}</span>)}</div></section>
  </div>
}

const askRequest = 'Design a compliant process for opening new bank accounts. A person must approve before any account goes live.'
const askChecks = [
  ['What it’s for', 'Opening accounts, run by Operations'],
  ['Who signs off', 'The process owner approves before go-live'],
  ['Systems it may use', 'Customer platform, look but don’t change'],
  ['Past decisions', 'Earlier reviews of this process'],
] as const

function Tick() {
  return <svg className="demo-ask__tick" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>
}

/* 02 Ask your AI: one plain chat. The request is sent, four rule checks tick off, then a draft waits for approval. */
function AskStage() {
  return <div className="demo-ask">
    <section className="demo-ask__chat">
      <header><i><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z" /></svg></i><span><strong>Your AI assistant</strong><small>Connected to your organisation’s model in co:struct</small></span></header>
      <p className="demo-ask__request">{askRequest}</p>
      <p className="demo-ask__reply">Before I draft anything, I’m checking your organisation’s rules.</p>
      <div className="demo-ask__work">
        <section className="demo-ask__checks"><header>Checking your rules</header>{askChecks.map(([label, detail], index) => <p key={label} className={`demo-ask__check demo-ask__check--${index + 1}`}><i><b className="demo-ask__spin" /><Tick /></i><strong>{label}</strong><span>{detail}</span></p>)}</section>
        <div className="demo-ask__result">
          <p className="demo-ask__checked"><Tick /> Checked 4 of your rules</p>
          <section className="demo-ask__draft">
            <header><strong>Draft: opening a bank account</strong><small>Not live</small></header>
            <div className="demo-ask__lanes"><p><small>Customer</small><span>Apply</span><span>Send ID</span></p><p><small>Operations</small><span>Check identity</span><span className="is-gate">Person approves</span><span>Open account</span></p></div>
            <p className="demo-ask__summary">12 steps across 3 teams · a person approves before any account goes live</p>
            <footer><b className="demo-ask__open">Open on the canvas</b><b>Change something</b><span>Nothing changes until you approve it.</span><Cursor variant="ask-open" label="Open on the canvas" /></footer>
          </section>
        </div>
      </div>
      <div className="demo-ask__composer"><span><em className="demo-ask__typed">{askRequest}</em><em className="demo-ask__placeholder">Ask about your processes…</em></span><b><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round"><path d="M12 19V5" /><path d="M5 12l7-7 7 7" /></svg></b><Cursor variant="ask-send" label="Send" /></div>
    </section>
  </div>
}

function BpmnStage() {
  return <div className="demo-bpmn-v2 demo-govern">
    <BpmnWorkspace mode="govern" />
    <aside className="demo-bpmn-readiness demo-govern-readiness"><header><span>AGENT-READINESS</span><ReadinessSteps /></header><div className="demo-readiness-meter"><i /></div><p className="demo-readiness-state"><b className="before">Controls missing</b><b className="after">Governed &amp; ready</b></p><div className="demo-control-checks">{[['Data boundary', 'Missing', 'Customer records ✓'], ['Approval owner', 'Missing', 'Process owner ✓'], ['Audit evidence', 'Not defined', 'Append-only ✓']].map(([label, before, after], index) => <p key={label} className={`gov-check gov-check--${index + 1}`}><span>{label}</span><b className="before">{before}</b><b className="after">{after}</b></p>)}</div><section className="demo-controls-add"><small>RECOMMENDED CONTROLS</small><strong>3 gaps can be resolved</strong><button>Add controls &amp; reassess</button></section></aside>
    <Cursor variant="bpmn-controls" label="Add controls" />
  </div>
}



function OrganisationStage() {
  return <div className="demo-org"><section className="demo-org__chart"><article className="demo-role role-top"><i>EO</i><span><strong>Executive owner</strong><small>Accountable</small></span></article><div className="demo-org__reports"><article className="demo-role"><i>PO</i><span><strong>Process owner</strong><small>Operations</small></span></article><article className="demo-role"><i>DO</i><span><strong>Data owner</strong><small>Customer data</small></span></article><article className="demo-role"><i>SO</i><span><strong>System owner</strong><small>Platform</small></span></article></div><div className="demo-org__team"><span>Onboarding analyst</span><span>Risk reviewer</span><span>Integration lead</span></div></section><aside><header>OWNERSHIP COVERAGE <b>3 / 3</b></header>{[['Human approval', 'Process owner'], ['Customer records', 'Data owner'], ['Account activation', 'System owner']].map(([item, owner]) => <p key={item}><span><strong>{item}</strong><small>{owner}</small></span><i>✓</i></p>)}<footer>Reusable roles stay linked to the work.</footer></aside><Cursor variant="org-owner" label="Assign owner" /></div>
}


function DatabaseStage({ completed }: { completed: boolean }) {
  return <div className="demo-database"><aside><header><span>DATABASES</span><b>＋</b></header><p className="active"><i /><span><strong>Customer platform</strong><small>PostgreSQL · Staging</small></span><b>READ-ONLY ACCOUNT</b></p>{['public.customers', 'public.applications', 'public.approvals', 'audit.events'].map((table) => <p key={table}><i className="table" /><span><strong>{table}</strong><small>schema discovered</small></span></p>)}<button className="demo-db-inspect">Inspect schema</button><footer>Credentials remain encrypted and outside the model.</footer></aside><section className="demo-dbml"><header><span>Customer platform.dbml</span><b>3 tables · 2 governed relationships</b></header><div className="demo-dbml__tables"><article className="table-customers"><strong>customers</strong><p><b>id</b><span>uuid · pk</span></p><p><b>email</b><span>varchar</span></p><p><b>status</b><span>enum</span></p></article><span className="db-edge db-edge-customer"><i /><em>customer_id</em></span><article className="table-applications"><strong>applications</strong><p><b>id</b><span>uuid · pk</span></p><p className="linked-field"><b>customer_id</b><span>uuid · fk</span></p><p><b>risk_score</b><span>integer</span></p></article><span className="db-edge db-edge-approval"><i /><em>application_id</em></span><article className="table-approvals"><strong>approvals</strong><p className="linked-field"><b>application_id</b><span>uuid · fk</span></p><p><b>owner_id</b><span>uuid</span></p><p><b>decision</b><span>enum</span></p></article></div><div className={`demo-db-governance${completed ? ' is-approved' : ''}`}><i>NO</i><span><small>DATA OWNER REVIEW</small><strong className="approval-pending">Waiting for Nadia Okafor</strong><strong className="approval-approved">Approved by Nadia Okafor</strong><em className="approval-pending">Approval required before this DBML change can be applied</em><em className="approval-approved">Database change recorded in the governed model</em></span><b className="approval-pending">Pending</b><b className="approval-approved">Approved ✓</b></div><footer><span>DBML validates</span><b>{completed ? 'Owner-approved model' : 'Editable proposal'}</b></footer></section><Cursor variant="database-inspect" label="Inspect schema" /><Cursor variant="database-approval" label="Request approval" /></div>
}

function Cursor({ label, variant }: { label: string; variant: string }) {
  return <span className={`demo-cursor demo-cursor--${variant}`}><i /><b>{label}</b></span>
}
