import { useId, useMemo, useState, type PointerEvent } from 'react'
import './ReworkRiskCalculator.css'

/**
 * Rework-risk scenario calculator (homepage "IV — Rework risk").
 * A transparent, editable estimate — not a quote. Sources are listed under the section:
 *  [3] PMI Pulse of the Profession: Requirements Management (2014): 5.1% of project spend wasted through poor requirements.
 *  [5] Sonar, "The economics of agentic development" (2026): ~$4 tokens per agent attempt, 1h rework (illustrative);
 *      tokens are a small share of cost per accepted change — retries and rework dominate.
 * Assumptions we chose (shown in the UI): £3 tokens per redo, 15 min human rework per redo at £75/h, 48 working weeks.
 */
const SIZES = [100, 250, 500, 1_000, 2_000, 5_000, 10_000, 20_000, 50_000] as const
const REQUIREMENTS_WASTE = 0.051
const TOKENS_PER_REDO_GBP = 3
const REWORK_HOURS_PER_REDO = 0.25
const LOADED_RATE_GBP = 75
const WORKING_WEEKS = 48

export interface ReworkInputs { sizeIndex: number; spend: number; agentShare: number; runs: number; redoRate: number; catchRate: number }
export const DEFAULT_REWORK_INPUTS: ReworkInputs = { sizeIndex: 4, spend: 6_000, agentShare: 20, runs: 10, redoRate: 15, catchRate: 60 }

export function reworkModel(input: ReworkInputs) {
  const people = SIZES[input.sizeIndex]
  const requirements = people * input.spend * REQUIREMENTS_WASTE
  const redos = people * (input.agentShare / 100) * input.runs * WORKING_WEEKS * (input.redoRate / 100)
  const tokens = redos * TOKENS_PER_REDO_GBP
  const agentRework = redos * REWORK_HOURS_PER_REDO * LOADED_RATE_GBP
  const without = requirements + tokens + agentRework
  const withCostruct = without * (1 - input.catchRate / 100)
  const hoursAvoided = ((agentRework + requirements) / LOADED_RATE_GBP) * (input.catchRate / 100)
  return { people, requirements, redos, tokens, agentRework, without, withCostruct, saved: without - withCostruct, hoursAvoided }
}

export const formatGbp = (value: number) => value >= 1e6
  ? `£${(value / 1e6).toFixed(value >= 1e7 ? 0 : 1)}m`
  : value >= 1e3 ? `£${Math.round(value / 1e3)}k` : `£${Math.round(value)}`

const controls: { key: keyof ReworkInputs; label: string; unit: string; min: number; max: number; step: number; show: (input: ReworkInputs) => string }[] = [
  { key: 'sizeIndex', label: 'Organisation size', unit: 'employees', min: 0, max: SIZES.length - 1, step: 1, show: (i) => SIZES[i.sizeIndex].toLocaleString('en-GB') },
  { key: 'spend', label: 'Change & IT project spend', unit: '£ per employee / year', min: 2_000, max: 20_000, step: 1_000, show: (i) => `£${i.spend.toLocaleString('en-GB')}` },
  { key: 'agentShare', label: 'People using AI agents', unit: '% of employees', min: 0, max: 80, step: 5, show: (i) => `${i.agentShare}%` },
  { key: 'runs', label: 'Agent runs per user', unit: 'per week', min: 1, max: 40, step: 1, show: (i) => String(i.runs) },
  { key: 'redoRate', label: 'Runs redone because the spec was incomplete', unit: '%', min: 5, max: 40, step: 1, show: (i) => `${i.redoRate}%` },
  { key: 'catchRate', label: 'Gaps co:struct catches before build', unit: '%', min: 30, max: 90, step: 5, show: (i) => `${i.catchRate}%` },
]

const VIEW = { w: 640, h: 300, x0: 70, x1: 568, y0: 262, y1: 20 }

export function ReworkRiskCalculator() {
  const id = useId()
  const [input, setInput] = useState<ReworkInputs>(DEFAULT_REWORK_INPUTS)
  const [month, setMonth] = useState<number | null>(null)
  const m = useMemo(() => reworkModel(input), [input])

  const top = useMemo(() => {
    const p = Math.pow(10, Math.floor(Math.log10(Math.max(m.without, 1))))
    return Math.ceil(m.without / (p / 2)) * (p / 2)
  }, [m.without])
  const x = (i: number) => VIEW.x0 + (VIEW.x1 - VIEW.x0) * i / 12
  const y = (v: number) => VIEW.y0 - (VIEW.y0 - VIEW.y1) * v / top
  const path = (annual: number) => 'M ' + Array.from({ length: 13 }, (_, i) => `${x(i).toFixed(1)} ${y(annual * i / 12).toFixed(1)}`).join(' L ')
  const labelWithY = Math.max(y(m.withCostruct), y(m.without) + 16)

  const pick = (event: PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect()
    const vx = (event.clientX - box.left) / box.width * VIEW.w
    const next = Math.round((vx - VIEW.x0) / (VIEW.x1 - VIEW.x0) * 12)
    setMonth(next >= 1 && next <= 12 ? next : null)
  }

  return <section className="rework-calc" aria-label="Rework cost calculator">
    <form className="rework-calc__inputs" aria-labelledby={`${id}-title`} onSubmit={(event) => event.preventDefault()}>
      <small id={`${id}-title`}>Your organisation</small>
      {controls.map((control) => <label key={control.key} htmlFor={`${id}-${control.key}`}>
        <span><span>{control.label} <em>· {control.unit}</em></span><b>{control.show(input)}</b></span>
        <input id={`${id}-${control.key}`} type="range" min={control.min} max={control.max} step={control.step} value={input[control.key]}
          aria-valuetext={control.show(input)}
          onChange={(event) => setInput((current) => ({ ...current, [control.key]: Number(event.target.value) }))} />
      </label>)}
      <button type="button" className="rework-calc__reset" onClick={() => setInput(DEFAULT_REWORK_INPUTS)}>Reset to typical</button>
    </form>

    <div className="rework-calc__results">
      <dl className="rework-calc__tiles" aria-live="polite">
        <div><dt>Waste / year · no spec</dt><dd className="is-nospec">{formatGbp(m.without)}</dd></div>
        <div><dt>Waste / year · with co:struct</dt><dd className="is-costruct">{formatGbp(m.withCostruct)}</dd></div>
        <div><dt>Saved / year</dt><dd>{formatGbp(m.saved)}</dd></div>
        <div><dt>Rework hours avoided</dt><dd>{Math.round(m.hoursAvoided).toLocaleString('en-GB')}</dd></div>
        <div><dt>Tokens burned on redos</dt><dd>{formatGbp(m.tokens)}</dd></div>
      </dl>

      <figure className="rework-calc__chart">
        <figcaption><span>Cumulative waste over 12 months</span><span className="rework-calc__legend"><span><i className="is-nospec" /> No spec</span><span><i className="is-costruct" /> With co:struct</span></span></figcaption>
        <div className="rework-calc__plot">
          <svg viewBox={`0 0 ${VIEW.w} ${VIEW.h}`} role="img"
            aria-label={`Over 12 months, waste without a spec reaches ${formatGbp(m.without)}; with co:struct it reaches ${formatGbp(m.withCostruct)}.`}
            onPointerMove={pick} onPointerLeave={() => setMonth(null)}>
            {[0, .25, .5, .75, 1].map((f) => <g key={f}><line x1={VIEW.x0} x2={VIEW.x1} y1={y(top * f)} y2={y(top * f)} className="grid" /><text x={VIEW.x0 - 8} y={y(top * f) + 4} textAnchor="end">{formatGbp(top * f)}</text></g>)}
            {[0, 3, 6, 9, 12].map((i) => <text key={i} x={x(i)} y={VIEW.h - 10} textAnchor="middle">{i === 0 ? 'Start' : `Month ${i}`}</text>)}
            <path d={path(m.without)} className="line is-nospec" />
            <path d={path(m.withCostruct)} className="line is-costruct" />
            <text x={VIEW.x1 + 6} y={y(m.without) + 4} className="end-label">No spec</text>
            <text x={VIEW.x1 + 6} y={labelWithY + 4} className="end-label">co:struct</text>
            {month !== null && <g aria-hidden="true">
              <line x1={x(month)} x2={x(month)} y1={VIEW.y1} y2={VIEW.y0} className="crosshair" />
              <circle cx={x(month)} cy={y(m.without * month / 12)} r="5" className="dot is-nospec" />
              <circle cx={x(month)} cy={y(m.withCostruct * month / 12)} r="5" className="dot is-costruct" />
            </g>}
          </svg>
          {month !== null && <div className="rework-calc__tip" style={{ left: `${x(month) / VIEW.w * 100}%` }} aria-hidden="true">
            <b>Month {month}</b><span><i className="is-nospec" />No spec {formatGbp(m.without * month / 12)}</span><span><i className="is-costruct" />co:struct {formatGbp(m.withCostruct * month / 12)}</span>
          </div>}
        </div>
        <details className="rework-calc__table">
          <summary>View as table</summary>
          <table><thead><tr><th scope="col">Month</th><th scope="col">No spec</th><th scope="col">With co:struct</th></tr></thead>
            <tbody>{[3, 6, 9, 12].map((i) => <tr key={i}><th scope="row">{i}</th><td>{formatGbp(m.without * i / 12)}</td><td>{formatGbp(m.withCostruct * i / 12)}</td></tr>)}</tbody></table>
        </details>
      </figure>

      <p className="rework-calc__method">How this is worked out: requirements waste = 5.1% of change spend <sup>[1]</sup>; plus agent redos = people using agents × runs × 48 weeks × redo rate, each costing about £3 of tokens and 15 minutes of human rework at £75/h <sup>[2]</sup>. co:struct removes the share of gaps it catches before build. It’s an estimate you can adjust — not a quote.</p>
    </div>
  </section>
}
