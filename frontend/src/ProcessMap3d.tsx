import type { CSSProperties, ReactNode } from 'react'
import './ProcessMap3d.css'
/* P1 process map, drawn in the editor's 3D camera (75° pitch, 1200 focal, 38px token pedestals).
 * Geometry is authored on an 896×512 board and expressed as percentages so it scales with the stage. */
const BOARD = { w: 896, h: 512 }
const px = (x: number) => `${x / BOARD.w * 100}%`
const py = (y: number) => `${y / BOARD.h * 100}%`
const box = (x: number, y: number, w: number, h: number): CSSProperties => ({ left: px(x), top: py(y), width: px(w), height: py(h) })

type Segment = [kind: 'h' | 'v', x: number, y: number, length: number, head: 'r' | 'l' | 'u' | 'd' | 'none', soft?: boolean, delay?: number]
const bpmnSegments: Segment[] = [
  ['h', 92, 80, 44, 'r', false, .45], ['h', 280, 80, 48, 'r', false, .95], ['v', 400, 112, 112, 'd', false, 1.45],
  ['v', 400, 288, 112, 'd', false, 1.8], ['h', 472, 432, 48, 'r', false, 2.15], ['v', 592, 288, 112, 'u', false, 2.45],
  ['h', 640, 256, 72, 'r', false, 2.65], ['v', 784, 100, 124, 'u', false, 2.85], ['v', 784, 288, 112, 'd', true, 2.95],
  ['v', 592, 80, 144, 'none', true, 2.6], ['h', 472, 80, 120, 'l', true, 2.6],
]

/**
 * Modes:
 *  - `hero`   self-running 10s loop with short, larger labels (homepage hero plate).
 *  - `build`  guided demo "Model" beat: the process builds step by step; no case yet.
 *  - `govern` guided demo "Govern" beat: one 12s pass — the case halts at the gate, the three
 *             missing controls land on the steps they govern, then the case completes.
 */
export type ProcessMapMode = 'hero' | 'build' | 'govern'

export function ProcessMap3d({ mode = 'govern' }: { mode?: ProcessMapMode }) {
  const short = mode === 'hero'
  const L = (full: string, brief: string) => short ? brief : full
  const lane = (label: string, y: number) => <div className="bpmn3d-lane" style={box(0, y, 896, 160)}><strong>{label}</strong></div>
  const task = (label: string, x: number, y: number, delay: number, extra = '', chip?: ReactNode) =>
    <i className={`bpmn3d-token bpmn3d-task ${extra}`} style={{ ...box(x, y, 144, 64), '--d': `${delay}s` } as CSSProperties}><span>{label}{chip}</span></i>
  return <div className={`bpmn3d-fit bpmn3d--${mode}`}>
    <div className="bpmn3d" role="img" aria-label="Customer onboarding process in 3D: customer submits details and evidence, operations reviews, an AI agent screens KYC, the process owner signs off, then the account is activated and audit evidence is appended.">
      <div className="bpmn3d-world">
        {lane('Customer', 0)}{lane('Operations', 176)}{lane('Governance', 352)}
        {mode === 'govern' && <p className="bpmn3d-halt" style={box(456, 476, 236, 30)}>Case halts — no approval owner is named, so no agent may proceed.</p>}
        <div className="bpmn3d-edges">
          {bpmnSegments.map(([kind, x, y, length, head, soft, delay], index) => <b key={index} className={`bpmn3d-edge bpmn3d-edge--${kind} head-${head}${soft ? ' soft' : ''}`} style={{ ...(kind === 'h' ? box(x, y, length, 0) : box(x, y, 0, length)), '--d': `${delay}s` } as CSSProperties} />)}
          <small style={box(648, 228, 64, 18)}>approved</small>
          <small style={box(604, 140, 90, 18)}>needs more</small>
          <small style={box(796, 330, 80, 18)}>evidence</small>
        </div>
        <i className="bpmn3d-token bpmn3d-event" style={{ ...box(52, 60, 40, 40), '--d': '.25s' } as CSSProperties} />
        {task(L('Submit details', 'Submit'), 136, 48, .7)}
        {task(L('Provide evidence', 'Evidence'), 328, 48, 1.2)}
        {task(L('Review application', 'Review'), 328, 224, 1.6)}
        {task(L('KYC screening', 'KYC check'), 328, 400, 1.95, 'bpmn3d-ai', <b>{L('AI agent · scoped', 'AI agent')}</b>)}
        {task(L('Owner sign-off', 'Sign-off'), 520, 400, 2.3, 'bpmn3d-gate', <><b className="before">Human gate</b><b className="after">{L('Signed · owner', 'Signed')}</b></>)}
        <i className="bpmn3d-token bpmn3d-gateway" style={{ ...box(544, 224, 96, 64), '--d': '2.55s' } as CSSProperties}><span /></i>
        {task(L('Activate account', 'Activate'), 712, 224, 2.75)}
        <i className="bpmn3d-token bpmn3d-event bpmn3d-event--end" style={{ ...box(764, 60, 40, 40), '--d': '2.9s' } as CSSProperties} />
        {task(L('Audit evidence', 'Audit'), 712, 400, 3, 'bpmn3d-audit', <><b className="before">{L('Not defined', 'Missing')}</b><b className="after">{L('Append-only', 'Logged')}</b></>)}
        {mode !== 'build' && <span className="bpmn3d-case" />}
        {mode !== 'build' && <>
          <span className="bpmn3d-pin bpmn3d-pin--1" style={{ left: px(296), top: py(358) }}><i>✓</i>Data boundary</span>
          <span className="bpmn3d-pin bpmn3d-pin--2" style={{ left: px(500), top: py(358) }}><i>✓</i>Owner: Process owner</span>
          <span className="bpmn3d-pin bpmn3d-pin--3" style={{ left: px(704), top: py(358) }}><i>✓</i>{L('Audit evidence', 'Evidence')}</span>
        </>}
      </div>
    </div>
  </div>
}

/** Score that steps 38 → 54 → 70 → 86 as each control lands (hero loop and demo Govern beat share timings by %). */
export function ReadinessSteps({ className = '' }: { className?: string }) {
  return <span className={`readiness-steps ${className}`}><b className="s0">38%</b><b className="s1">54%</b><b className="s2">70%</b><b className="s3">86%</b></span>
}

/** Hero plate: the governed process map, looping on its own; the score only moves when a control visibly lands. */
export function HeroProcessPlate() {
  return <figure className="hero-process-plate" aria-label="Live governed process: a case halts at an ungoverned approval gate; a data boundary, an approval owner and audit evidence are added to the steps they govern, and agent-readiness rises from 38% to 86%.">
    <header><span>BPMN process · live</span><small>Plate 01 · 3D</small></header>
    <p className="hero-process-plate__prompt">Map bank account onboarding with KYC and approvals<i aria-hidden="true" /></p>
    <div className="hero-process-plate__map"><ProcessMap3d mode="hero" /></div>
    <footer aria-hidden="true">
      <ReadinessSteps />
      <div>
        <span className="hero-process-plate__caption"><span className="c0">Agent-readiness · 3 controls missing</span><span className="c1">Agent-readiness · halted at Sign-off</span><span className="c2">Agent-readiness · adding controls</span><span className="c3">Agent-readiness · 3 / 3 controls in place</span></span>
        <i><b /></i>
      </div>
    </footer>
  </figure>
}
