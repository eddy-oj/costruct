import { useEffect, useId, useRef, useState, type Dispatch, type SetStateAction } from 'react'

function ShieldCheck({ size, strokeWidth = 2 }: { 'aria-hidden'?: boolean | string; size: number; strokeWidth?: number }) {
  return <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={strokeWidth} strokeLinecap="round" strokeLinejoin="round"><path d="M20 13c0 5-3.5 7.5-8 8.8C7.5 20.5 4 18 4 13V5l8-3 8 3v8Z" /><path d="m9 12 2 2 4-4" /></svg>
}

type PlateNode = { id: string; title: string; subtitle: string; x: number; y: number }
type PlateLane = { label: string; y: number; height: number }
type PlateReadiness = { score: string; status: string; shortStatus?: string; rows: Array<[string, string]> }
type PlateScene = {
  key: string
  label: string
  prompt: string
  status: string
  readiness: PlateReadiness
  after: PlateReadiness
  fixAction: string
  recommendations: string[]
  lanes: PlateLane[]
  nodes: PlateNode[]
  fixNodes: PlateNode[]
  edges: Array<[string, string]>
  fixEdges: Array<[string, string]>
}

const NODE_WIDTH = 118
const NODE_HEIGHT = 60
const FIX_CURSOR_DELAY_MS = 1380
const FIX_APPLY_DELAY_MS = 1960
const APPLIED_FIXES_VISIBLE_MS = 6800

const scenes: PlateScene[] = [
  {
    key: 'bpmn-process', label: 'BPMN process', prompt: 'Map bank account onboarding with KYC and approvals', status: 'KYC, approvals and audit ready',
    readiness: { score: '42%', status: 'Not autonomous yet', rows: [['Approval', 'missing gate'], ['KYC', 'needs boundary'], ['Audit', 'evidence ready']] },
    after: { score: '74%', status: 'Ready for bounded assist', shortStatus: 'Bounded assist', rows: [['Approval', 'owner gate added'], ['KYC', 'boundary signed'], ['Audit', 'evidence ready']] },
    fixAction: 'Suggest readiness fixes',
    recommendations: ['Add approval owner', 'Define KYC data boundary', 'Bind audit evidence to the handoff'], lanes: [{ label: 'Customer', y: 40, height: 90 }, { label: 'Operations', y: 130, height: 90 }, { label: 'Governance', y: 220, height: 100 }],
    nodes: [['customer', 'Customer', 'intent', 54, 58], ['application', 'Application', 'onboarding', 224, 58], ['kyc_check', 'KYC Check', 'compliance', 224, 154], ['risk_review', 'Risk Review', 'approval', 384, 154], ['ai_assist', 'AI Assist', 'assist only', 224, 250], ['audit_trail', 'Audit Trail', 'evidence', 54, 250]].map(node),
    fixNodes: [['data_boundary', 'Data Scope', 'KYC boundary', 54, 154], ['approval_gate', 'Owner Gate', 'human signoff', 384, 250]].map(node),
    edges: [['customer', 'application'], ['application', 'kyc_check'], ['kyc_check', 'risk_review'], ['risk_review', 'ai_assist'], ['ai_assist', 'audit_trail']],
    fixEdges: [['application', 'data_boundary'], ['data_boundary', 'kyc_check'], ['ai_assist', 'approval_gate'], ['approval_gate', 'audit_trail']],
  },
  {
    key: 'health-care', label: 'Health care intake', prompt: 'Onboard a health care patient with consent and triage', status: 'Consent, triage and audit ready',
    readiness: { score: '48%', status: 'Clinician gate required', rows: [['Consent', 'needs boundary'], ['Triage', 'human review'], ['Audit', 'evidence ready']] },
    after: { score: '78%', status: 'Ready for assisted triage', shortStatus: 'Assisted triage', rows: [['Consent', 'boundary signed'], ['Triage', 'clinician gate'], ['Audit', 'evidence ready']] },
    fixAction: 'Suggest readiness fixes',
    recommendations: ['Confirm consent boundary', 'Add clinician review gate', 'Attach triage evidence'], lanes: [{ label: 'Patient', y: 40, height: 90 }, { label: 'Clinical', y: 130, height: 90 }, { label: 'Governance', y: 220, height: 100 }],
    nodes: [['patient', 'Patient', 'intent', 54, 58], ['intake', 'Intake Form', 'details', 224, 58], ['consent', 'Consent', 'permission', 224, 154], ['triage', 'Triage', 'human review', 384, 154], ['packet', 'Agent Packet', 'bounded scope', 224, 250], ['audit', 'Audit Trail', 'evidence', 54, 250]].map(node),
    fixNodes: [['owner', 'Consent Owner', 'accountable', 384, 58], ['gate', 'Review Gate', 'clinician signoff', 54, 154]].map(node),
    edges: [['patient', 'intake'], ['intake', 'consent'], ['consent', 'triage'], ['triage', 'packet'], ['packet', 'audit']],
    fixEdges: [['intake', 'owner'], ['owner', 'consent'], ['consent', 'gate'], ['gate', 'triage']],
  },
  {
    key: 'software-change', label: 'Software change', prompt: 'Let an AI coding agent implement a payment workflow change', status: 'Implementation risk mapped for human signoff',
    readiness: { score: '42%', status: 'Not ready to build', rows: [['Architecture', 'impact missing'], ['Data', 'boundary unclear'], ['Rollback', 'draft']] },
    after: { score: '76%', status: 'Ready for bounded agent work', shortStatus: 'Bounded agent work', rows: [['Architecture', 'impact linked'], ['Data', 'boundary signed'], ['Rollback', 'ready']] },
    fixAction: 'Add governed implementation brief',
    recommendations: ['Link architecture impact', 'Define payment data boundary', 'Attach rollback and acceptance criteria'], lanes: [{ label: 'Product', y: 40, height: 90 }, { label: 'Engineering', y: 130, height: 90 }, { label: 'Governance', y: 220, height: 100 }],
    nodes: [['owner', 'Product Owner', 'intent', 54, 58], ['payment', 'Payment Flow', 'change', 224, 58], ['arch', 'Arch Impact', 'system scope', 224, 154], ['coder', 'AI Coder', 'bounded work', 384, 154], ['release', 'Release Notes', 'draft', 224, 250], ['audit', 'Audit Trail', 'evidence', 54, 250]].map(node),
    fixNodes: [['gate', 'Owner Gate', 'approval', 384, 58], ['rollback', 'Rollback', 'signed path', 384, 250]].map(node),
    edges: [['owner', 'payment'], ['payment', 'arch'], ['arch', 'coder'], ['coder', 'release'], ['release', 'audit']],
    fixEdges: [['payment', 'gate'], ['gate', 'arch'], ['coder', 'rollback'], ['rollback', 'audit']],
  },
  {
    key: 'defence', label: 'Defence maintenance', prompt: 'Use AI to assess recurring equipment faults and propose a maintenance process change', status: 'AI recommendation bounded by safety gates',
    readiness: { score: '46%', status: 'Human gate required', rows: [['Safety', 'authority missing'], ['Classified data', 'scope missing'], ['Ops constraint', 'unclear']] },
    after: { score: '81%', status: 'Ready for AI-assisted recommendation', shortStatus: 'AI-assisted rec', rows: [['Safety', 'authority added'], ['Classified data', 'AI-use scope set'], ['Ops constraint', 'release gated']] },
    fixAction: 'Add safety and release gates',
    recommendations: ['Assign safety authority', 'Define which classified data AI may use', 'Link operational constraint and release gate'], lanes: [{ label: 'Operations', y: 40, height: 90 }, { label: 'Engineering', y: 130, height: 90 }, { label: 'Assurance', y: 220, height: 100 }],
    nodes: [['faults', 'Fault Reports', 'evidence', 54, 58], ['pattern', 'Pattern Review', 'AI summary', 224, 58], ['change', 'Maint Change', 'process draft', 224, 154], ['agent', 'AI Recommend', 'assist only', 384, 154], ['work', 'Work Instr.', 'controlled', 224, 250], ['evidence', 'Evidence Pack', 'audit', 54, 250]].map(node),
    fixNodes: [['scope', 'Data Scope', 'classified use', 54, 154], ['gate', 'Safety Gate', 'authority', 384, 250]].map(node),
    edges: [['faults', 'pattern'], ['pattern', 'change'], ['change', 'agent'], ['agent', 'work'], ['work', 'evidence']],
    fixEdges: [['pattern', 'scope'], ['scope', 'change'], ['agent', 'gate'], ['gate', 'evidence']],
  },
]

function node(value: (string | number)[]): PlateNode {
  return { id: String(value[0]), title: String(value[1]), subtitle: String(value[2]), x: Number(value[3]), y: Number(value[4]) }
}

function port(nodeItem: PlateNode, side: 'top' | 'right' | 'bottom' | 'left', role: 'source' | 'target' = 'source') {
  const gap = role === 'target' ? 10 : 0
  if (side === 'top') return { x: nodeItem.x + NODE_WIDTH / 2, y: nodeItem.y - gap }
  if (side === 'right') return { x: nodeItem.x + NODE_WIDTH + gap, y: nodeItem.y + NODE_HEIGHT / 2 }
  if (side === 'bottom') return { x: nodeItem.x + NODE_WIDTH / 2, y: nodeItem.y + NODE_HEIGHT + gap }
  return { x: nodeItem.x - gap, y: nodeItem.y + NODE_HEIGHT / 2 }
}

function edgePorts(source: PlateNode, target: PlateNode) {
  const dx = target.x - source.x
  const dy = target.y - source.y
  if (dx < -24 && dy > 18) return { sourceSide: 'bottom' as const, targetSide: 'top' as const }
  if (dx < -24) return { sourceSide: 'left' as const, targetSide: 'right' as const }
  if (Math.abs(dx) < 12 && dy > 0) return { sourceSide: 'bottom' as const, targetSide: 'top' as const }
  return { sourceSide: 'right' as const, targetSide: 'left' as const }
}

function roundedPath(points: Array<{ x: number; y: number }>, radius = 9) {
  const route = points.filter((point, index) => index === 0 || Math.abs(point.x - points[index - 1].x) > .5 || Math.abs(point.y - points[index - 1].y) > .5)
  if (route.length < 2) return ''
  const path = [`M${route[0].x} ${route[0].y}`]
  for (let index = 1; index < route.length - 1; index += 1) {
    const previous = route[index - 1]; const current = route[index]; const next = route[index + 1]
    const previousDistance = Math.hypot(current.x - previous.x, current.y - previous.y)
    const nextDistance = Math.hypot(next.x - current.x, next.y - current.y)
    const corner = Math.min(radius, previousDistance / 2, nextDistance / 2)
    if (corner < 1) { path.push(`L${current.x} ${current.y}`); continue }
    const before = { x: current.x - Math.sign(current.x - previous.x) * corner, y: current.y - Math.sign(current.y - previous.y) * corner }
    const after = { x: current.x + Math.sign(next.x - current.x) * corner, y: current.y + Math.sign(next.y - current.y) * corner }
    path.push(`L${before.x} ${before.y}`, `Q${current.x} ${current.y} ${after.x} ${after.y}`)
  }
  const last = route[route.length - 1]
  path.push(`L${last.x} ${last.y}`)
  return path.join(' ')
}

function pathBetween(source: PlateNode, target: PlateNode) {
  const { sourceSide, targetSide } = edgePorts(source, target)
  const start = port(source, sourceSide)
  const end = port(target, targetSide, 'target')
  if (sourceSide === 'bottom' && targetSide === 'top') {
    const gap = Math.max(12, Math.min(24, Math.abs(end.y - start.y) / 2))
    const midY = start.y <= end.y ? Math.min(end.y - 10, start.y + gap) : start.y + 18
    return roundedPath(Math.abs(start.x - end.x) < 2 ? [start, end] : [start, { x: start.x, y: midY }, { x: end.x, y: midY }, end])
  }
  if (sourceSide === 'left' && targetSide === 'right') {
    if (Math.abs(start.y - end.y) < 2) return roundedPath([start, end])
    const midX = Math.max(end.x + 14, start.x - Math.max(16, (start.x - end.x) / 2))
    return roundedPath([start, { x: midX, y: start.y }, { x: midX, y: end.y }, end])
  }
  if (Math.abs(start.y - end.y) < 2) return roundedPath([start, end])
  const midX = start.x + Math.max(18, (end.x - start.x) / 2)
  return roundedPath([start, { x: midX, y: start.y }, { x: midX, y: end.y }, end])
}

function useSequence(sceneIndex: number, setSceneIndex: Dispatch<SetStateAction<number>>) {
  const [state, setState] = useState({ typed: '', phase: 'typing', placed: 0, fixed: false, cursor: false })
  const interacted = useRef(false)
  useEffect(() => {
    const scene = scenes[sceneIndex]
    const timers: number[] = []
    const schedule = (action: () => void, delay: number) => timers.push(window.setTimeout(action, delay))
    interacted.current = false
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      setState({ typed: scene.prompt, phase: 'done', placed: scene.nodes.length, fixed: true, cursor: false })
      return
    }
    setState({ typed: '', phase: 'typing', placed: 0, fixed: false, cursor: false })
    Array.from(scene.prompt).forEach((_, index) => schedule(() => setState((current) => ({ ...current, typed: scene.prompt.slice(0, index + 1) })), 24 * (index + 1)))
    const thinkingAt = scene.prompt.length * 24 + 320
    const drawingAt = thinkingAt + 720
    schedule(() => setState((current) => ({ ...current, phase: 'thinking' })), thinkingAt)
    schedule(() => setState((current) => ({ ...current, phase: 'assembling' })), drawingAt)
    scene.nodes.forEach((_, index) => schedule(() => setState((current) => ({ ...current, placed: index + 1 })), drawingAt + 340 + index * 360))
    const doneAt = drawingAt + 340 + scene.nodes.length * 360 + 360
    schedule(() => setState((current) => ({ ...current, phase: 'done' })), doneAt)
    schedule(() => { if (!interacted.current) setState((current) => ({ ...current, cursor: true })) }, doneAt + FIX_CURSOR_DELAY_MS)
    schedule(() => { if (!interacted.current) setState((current) => ({ ...current, fixed: true, cursor: false })) }, doneAt + FIX_APPLY_DELAY_MS)
    schedule(() => setSceneIndex((index) => (index + 1) % scenes.length), doneAt + FIX_APPLY_DELAY_MS + APPLIED_FIXES_VISIBLE_MS)
    return () => timers.forEach(window.clearTimeout)
  }, [sceneIndex, setSceneIndex])
  return { state, interact: () => { interacted.current = true }, setState }
}

export function MiniModelPlate({ compact = false, emphasis = false }: { compact?: boolean; emphasis?: boolean }) {
  const [sceneIndex, setSceneIndex] = useState(0)
  const scene = scenes[sceneIndex]
  const { state, interact, setState } = useSequence(sceneIndex, setSceneIndex)
  const fixed = state.fixed
  const readiness = fixed ? scene.after : scene.readiness
  const readinessStatus = readiness.shortStatus || readiness.status
  const currentStatus = fixed ? scene.after.status : scene.status
  const graphNodes = [...scene.nodes, ...scene.fixNodes]
  const graphEdges = [...scene.edges.map((edge) => ({ edge, fix: false })), ...scene.fixEdges.map((edge) => ({ edge, fix: true }))]
  const visibleNodes = new Set([...scene.nodes.slice(0, state.placed).map((item) => item.id), ...(fixed ? scene.fixNodes.map((item) => item.id) : [])])
  const nodeById = new Map(graphNodes.map((item) => [item.id, item]))
  const id = useId().replaceAll(':', '')
  const cursorNode = scene.nodes[Math.max(0, Math.min(state.placed - 1, scene.nodes.length - 1))]
  const cursorVisible = state.phase === 'assembling' && cursorNode
  const showScene = (index: number) => { interact(); setSceneIndex(index) }
  const applyFix = () => { interact(); setState((current) => ({ ...current, fixed: true, cursor: false })) }
  return <div className={`mini-model-plate${compact ? ' compact' : ''}${emphasis ? ' emphasis' : ''}`} data-testid={emphasis ? 'home-hero-animation-pane' : compact ? 'home-mobile-animation-pane' : 'home-proof-animation-pane'}>
    <div className="mini-model-plate__glow" />
    {state.phase === 'thinking' && <div className="mini-model-plate__scan" />}
    <i className="mini-model-plate__corner mini-model-plate__corner--start" aria-hidden="true" />
    <i className="mini-model-plate__corner mini-model-plate__corner--end" aria-hidden="true" />
    <header><div><strong>{scene.label}</strong><span>{scenes.map((item, index) => <button key={item.key} type="button" data-testid="home-plate-example-button" aria-label={`Show ${item.label} plate example`} className={index === sceneIndex ? 'active' : ''} onClick={() => showScene(index)} />)}</span></div><p>{state.typed}{state.phase === 'typing' && <i />}</p><small className={state.phase === 'done' ? 'complete' : ''}><b />{state.phase === 'done' ? currentStatus : state.phase === 'assembling' ? 'Drawing nodes and relationships' : 'Resolving the model'}</small></header>
    <svg viewBox="0 0 540 370" aria-label={`${scene.label} governed model`}>
      <defs><linearGradient id={`${id}-line`} x1="0" x2="1"><stop stopColor="#d6dcff" stopOpacity=".96" /><stop offset=".62" stopColor="#6b7dff" /><stop offset="1" stopColor="#2647ff" /></linearGradient><filter id={`${id}-glow`} x="-30%" y="-50%" width="160%" height="200%"><feGaussianBlur stdDeviation="4" result="blur" /><feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge></filter><marker id={`${id}-arrow`} viewBox="0 0 10 10" markerWidth="6.2" markerHeight="6.2" refX="8.5" refY="5" orient="auto" markerUnits="strokeWidth"><path d="M1 1L9 5 1 9Z" fill="#2647ff" /></marker></defs>
      <rect x="16" y="40" width="506" height="280" className="plate-frame" />
      {scene.lanes.map((lane, index) => <g key={lane.label}><rect x="16" y={lane.y} width="506" height={lane.height} className={`plate-lane plate-lane--${index % 2 === 0 ? 'even' : 'odd'}`} /><rect x="16" y={lane.y} width="34" height={lane.height} className="plate-lane-label" /><text className={`plate-lane-text${index === 1 ? ' plate-lane-text--active' : ''}`} x={-(lane.y + lane.height / 2)} y="37" transform="rotate(-90)" textAnchor="middle" fontSize={emphasis ? 10.5 : 8.5} letterSpacing={emphasis ? '.14em' : '.18em'}>{lane.label.toUpperCase()}</text></g>)}
      {graphEdges.map(({ edge: [from, to], fix }) => {
        const source = nodeById.get(from); const target = nodeById.get(to)
        if (!source || !target) return null
        const visible = (!fix || fixed) && visibleNodes.has(from) && visibleNodes.has(to)
        const path = pathBetween(source, target)
        return <g key={`${scene.key}-${from}-${to}${fix ? '-fix' : ''}`} opacity={visible ? 1 : 0} filter={visible ? `url(#${id}-glow)` : undefined}><path d={path} pathLength="1" fill="none" stroke="rgba(38,71,255,.42)" strokeDasharray="1" strokeDashoffset={visible ? 0 : 1} strokeLinecap="round" strokeLinejoin="round" strokeWidth="11" /><path className="plate-edge" d={path} pathLength="1" fill="none" stroke={`url(#${id}-line)`} strokeDasharray="1" strokeDashoffset={visible ? 0 : 1} markerEnd={`url(#${id}-arrow)`} /></g>
      })}
      {graphNodes.map((item, index) => { const visible = visibleNodes.has(item.id); const focus = (fixed && scene.fixNodes.some((candidate) => candidate.id === item.id)) || (!fixed && state.phase === 'done' && item.title === 'Audit Trail'); const active = state.phase === 'assembling' && index === state.placed - 1; return <g key={`${scene.key}-${item.id}`} className={`plate-node${focus ? ' focus' : ''}${active ? ' active' : ''}`} opacity={visible ? 1 : .22} filter={focus || active ? `url(#${id}-glow)` : undefined} style={{ filter: focus || active ? `url(#${id}-glow)` : undefined }}><rect x={item.x} y={item.y} width="118" height="60" rx="3" /><circle cx={item.x + 18} cy={item.y + 20} r={emphasis ? 7.6 : 7} /><text x={item.x + 34} y={item.y + 23} className="plate-node-title" fontSize={item.title.length > 11 ? (emphasis ? 12.8 : 12) : (emphasis ? 14.8 : 14)} textLength={item.title.length > 11 ? 76 : undefined} lengthAdjust={item.title.length > 11 ? 'spacingAndGlyphs' : undefined}>{item.title}</text><text x={item.x + 16} y={item.y + 43} className={`plate-node-subtitle${focus ? ' focus' : ''}`} fontSize={emphasis ? 12 : 11}>{item.subtitle}</text></g> })}
      {graphEdges.map(({ edge: [from, to], fix }) => { const source = nodeById.get(from); const target = nodeById.get(to); if (!source || !target) return null; const visible = (!fix || fixed) && visibleNodes.has(from) && visibleNodes.has(to); return <path key={`${scene.key}-${from}-${to}${fix ? '-fix' : ''}-foreground`} d={pathBetween(source, target)} pathLength="1" fill="none" stroke="#d6dcff" strokeDasharray="1" strokeDashoffset={visible ? 0 : 1} strokeLinecap="round" strokeLinejoin="round" strokeWidth="2.8" markerEnd={`url(#${id}-arrow)`} opacity={visible ? .92 : 0} /> })}
      {cursorVisible && <g className="plate-build-cursor" aria-hidden="true" transform={`translate(${cursorNode.x + 20} ${cursorNode.y + 20})`}><path d="M0 0L5.4 16 8.3 9.5 15 7.1Z" /><g transform="translate(13 15)"><rect width="86" height="17" rx="2" /><text x="7" y="12">AI co-architect</text></g></g>}
    </svg>
    <section className={`mini-model-plate__readiness${state.phase === 'done' ? ' visible' : ''}`} aria-label="Agentic AI Readiness assessment">
      <strong>Agentic AI Readiness</strong>
      <div className="mini-model-plate__readiness-score"><b data-testid="home-plate-readiness-score">{readiness.score}</b><span>{readinessStatus}</span></div>
      <div className="mini-model-plate__readiness-rows">{readiness.rows.map(([label, status]) => <p key={label}><b>{label}</b><span className={fixed || status.includes('ready') || status.includes('signed') || status.includes('added') || status.includes('linked') ? 'positive' : ''}>{status}</span></p>)}</div>
      <button type="button" data-testid="home-readiness-fix-button" aria-pressed={fixed} disabled={state.phase !== 'done'} onClick={applyFix}><ShieldCheck aria-hidden="true" size={emphasis ? 14 : 12} strokeWidth={2.4} />Suggest readiness fixes{state.cursor && !fixed && <i className="plate-fix-cursor" aria-hidden="true"><svg width="21" height="27" viewBox="0 0 21 27" fill="none"><path d="M2 2L8.6 23.3 12.1 14.2 20 11.2Z" fill="#f1ece0" stroke="#2647ff" strokeWidth="1.6" strokeLinejoin="round" /></svg></i>}</button>
      <aside><b>{fixed ? 'Suggested readiness fixes' : scene.fixAction}</b>{scene.recommendations.slice(0, compact ? 2 : 3).map((item) => <span key={item}>{item}</span>)}</aside>
    </section>
    <footer>Plate 01 - governed model<br /><span>intent to agent handoff</span></footer>
  </div>
}
