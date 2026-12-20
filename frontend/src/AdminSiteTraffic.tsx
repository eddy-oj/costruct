import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api, type PageViewConsent, type SiteVisitSummary, type SiteVisitor } from './api'
import './AdminSiteTraffic.css'

const RANGES = [7, 30, 90] as const
const PAGE_LABELS: Record<string, string> = {
  '/': 'Home',
  '/pricing': 'Pricing',
  '/technical': 'Technical spec',
  '/legal/terms': 'Terms',
  '/legal/privacy': 'Privacy',
  '/legal/cookies': 'Cookies',
  '/login': 'Log in',
  '/register': 'Create account',
  '/projects': 'Projects (signed in)',
  '/projects/board': 'Board (signed in)',
  '/admin': 'Admin console',
  '/invitation': 'Invitation',
}

const CONSENT_LABELS: Record<PageViewConsent | 'unrecorded', string> = {
  granted: 'Allowed analytics',
  declined: 'Essential only',
  unset: 'Not chosen yet',
  unrecorded: 'Not recorded',
}
const dateTime = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone: 'UTC' })

const number = new Intl.NumberFormat('en-GB')
const shortDate = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' })
const formatDay = (isoDate: string) => shortDate.format(new Date(`${isoDate}T00:00:00Z`))
const plural = (count: number, one: string, many = `${one}s`) => `${number.format(count)} ${count === 1 ? one : many}`

export function AdminSiteTraffic() {
  const [days, setDays] = useState<(typeof RANGES)[number]>(30)
  const summary = useQuery({ queryKey: ['admin-site-visits', days], queryFn: () => api.adminVisitSummary(days) })

  return <section className="admin-operations admin-traffic" aria-label="Site traffic">
    <header>
      <div>
        <span>All visitors · no cookies</span>
        <h2>Site traffic</h2>
      </div>
      <div className="admin-traffic__ranges" role="group" aria-label="Time range">
        {RANGES.map((range) => <button key={range} type="button" aria-pressed={range === days} onClick={() => setDays(range)}>{range} days</button>)}
      </div>
    </header>
    {summary.isError && <p role="alert">Site traffic could not be loaded. <button type="button" onClick={() => void summary.refetch()}>Try again</button></p>}
    {summary.isPending && <p className="admin-traffic__note" role="status">Loading site traffic…</p>}
    {summary.data && <TrafficReport summary={summary.data} />}
    <RecentVisitors days={days} />
  </section>
}

function RecentVisitors({ days }: { days: number }) {
  const [consent, setConsent] = useState('')
  const [includeBots, setIncludeBots] = useState(false)
  const [ip, setIp] = useState('')
  const [offset, setOffset] = useState(0)
  const limit = 50
  const visitors = useQuery({
    queryKey: ['admin-site-visitors', days, consent, includeBots, ip, offset],
    queryFn: () => api.adminRecentVisitors({ days, consent, includeBots, ip, offset, limit }),
  })
  const page = visitors.data
  return <section className="admin-traffic__visitors" aria-labelledby="admin-visitors-title">
    <header>
      <div>
        <h3 id="admin-visitors-title">Recent visitors</h3>
        <p>{page ? `${plural(page.total, 'page view')} from ${plural(page.unique_ips, 'IP address', 'IP addresses')} · last ${days} days` : 'Every page view, newest first, with IP address and privacy choice.'}</p>
      </div>
      <div className="admin-traffic__filters">
        <label>Privacy choice<select value={consent} onChange={(event) => { setConsent(event.target.value); setOffset(0) }}>
          <option value="">Any</option>
          {(Object.keys(CONSENT_LABELS) as Array<keyof typeof CONSENT_LABELS>).map((key) => <option key={key} value={key}>{CONSENT_LABELS[key]}</option>)}
        </select></label>
        <label>IP address<input type="search" placeholder="e.g. 81.2." value={ip} onChange={(event) => { setIp(event.target.value); setOffset(0) }} /></label>
        <label className="admin-traffic__check"><input type="checkbox" checked={includeBots} onChange={(event) => { setIncludeBots(event.target.checked); setOffset(0) }} />Include bots</label>
      </div>
    </header>
    {visitors.isError && <p role="alert">Visitors could not be loaded. <button type="button" onClick={() => void visitors.refetch()}>Try again</button></p>}
    {visitors.isPending && <p className="admin-traffic__note" role="status">Loading visitors…</p>}
    {page && <div className="admin-traffic__log">
      <table className="admin-traffic__table">
        <caption className="sr-only">Recent page views</caption>
        <thead><tr><th scope="col">Time (UTC)</th><th scope="col">IP address</th><th scope="col">Privacy choice</th><th scope="col">Account</th><th scope="col">Page</th><th scope="col">Came from</th><th scope="col">Device</th></tr></thead>
        <tbody>
          {page.items.length
            ? page.items.map((visit) => <VisitorRow key={visit.id} visit={visit} />)
            : <tr><td colSpan={7}>No page views match these filters.</td></tr>}
        </tbody>
      </table>
    </div>}
    {page && page.total > limit && <div className="admin-traffic__pager">
      <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>Newer</button>
      <span>{number.format(offset + 1)}–{number.format(Math.min(offset + limit, page.total))} of {number.format(page.total)}</span>
      <button type="button" disabled={offset + limit >= page.total} onClick={() => setOffset(offset + limit)}>Older</button>
    </div>}
  </section>
}

function VisitorRow({ visit }: { visit: SiteVisitor }) {
  const consent = visit.consent ?? 'unrecorded'
  return <tr>
    <td>{dateTime.format(new Date(visit.created_at))}</td>
    <th scope="row"><code>{visit.ip_address ?? '—'}</code></th>
    <td><span className={`admin-traffic__consent is-${consent}`}>{CONSENT_LABELS[consent]}</span></td>
    <td>{visit.user ? <span title={visit.user.email}>{visit.user.display_name || visit.user.email}<small>{visit.user.email}</small></span> : 'Not signed in'}</td>
    <td>{PAGE_LABELS[visit.path] ?? visit.path}{visit.entrance && <small>Arrival</small>}</td>
    <td>{visit.entrance ? visit.source ?? 'Direct' : '—'}</td>
    <td title={visit.user_agent ?? undefined}>{visit.is_bot ? 'Bot' : visit.device === 'mobile' ? 'Phone' : 'Computer'}</td>
  </tr>
}

function TrafficReport({ summary }: { summary: SiteVisitSummary }) {
  const { totals } = summary
  const conversion = totals.visits ? `${((totals.signups / totals.visits) * 100).toFixed(1)}% of visits` : 'No visits yet'
  return <>
    <div className="admin-traffic__tiles">
      <article><small>Visits</small><strong>{number.format(totals.visits)}</strong><span>Arrivals from outside the site</span></article>
      <article><small>Page views</small><strong>{number.format(totals.page_views)}</strong><span>{totals.visits ? `${(totals.page_views / totals.visits).toFixed(1)} per visit` : 'Public pages only'}</span></article>
      <article><small>Sign-ups</small><strong>{number.format(totals.signups)}</strong><span>{conversion}</span></article>
      <article><small>Unique IP addresses</small><strong>{number.format(totals.unique_ips)}</strong><span>People and networks, bots excluded</span></article>
      <article><small>Bot views filtered</small><strong>{number.format(totals.bot_page_views)}</strong><span>Not counted above</span></article>
    </div>
    <dl className="admin-traffic__consent-summary" aria-label="Page views by privacy choice">
      {(Object.keys(CONSENT_LABELS) as Array<keyof typeof CONSENT_LABELS>).map((key) => <div key={key}><dt>{CONSENT_LABELS[key]}</dt><dd>{number.format(summary.consent?.[key] ?? 0)}</dd></div>)}
    </dl>
    <DailyVisitsChart daily={summary.daily} />
    <div className="admin-traffic__tables">
      <BreakdownTable caption="Top pages" headers={['Page', 'Views', 'Landings']} rows={summary.pages.map((row) => [PAGE_LABELS[row.path] ?? row.path, row.page_views, row.visits])} empty="No page views yet." />
      <BreakdownTable caption="Where visits came from" headers={['Source', 'Visits']} rows={summary.sources.map((row) => [row.source ?? 'Direct or unknown', row.visits])} empty="No visits yet." />
      <BreakdownTable caption="Devices" headers={['Device', 'Views']} rows={summary.devices.map((row) => [row.device === 'mobile' ? 'Mobile' : 'Desktop', row.page_views])} empty="No page views yet." />
    </div>
    <p className="admin-traffic__note">Logged on every page without cookies, whatever the visitor chose in the privacy banner. Each entry keeps the IP address, browser and account (if signed in) and is deleted after 90 days. A visit is an arrival from another site, a link or a typed address; moving between pages is not a new visit.</p>
  </>
}

function DailyVisitsChart({ daily }: { daily: SiteVisitSummary['daily'] }) {
  const [hovered, setHovered] = useState<number | null>(null)
  const peak = Math.max(1, ...daily.map((day) => day.visits))
  const active = hovered === null ? null : daily[hovered]
  const labelIndexes = new Set([0, Math.floor((daily.length - 1) / 2), daily.length - 1])
  return <figure className="admin-traffic__chart">
    <figcaption>
      <strong>Visits per day</strong>
      <span aria-live="polite">{active
        ? `${formatDay(active.date)}: ${plural(active.visits, 'visit')} · ${plural(active.page_views, 'page view')} · ${plural(active.signups, 'sign-up')}`
        : 'Hover a day for details'}</span>
    </figcaption>
    <div className="admin-traffic__plot">
      <div className="admin-traffic__axis" aria-hidden="true"><span>{number.format(peak)}</span><span>0</span></div>
      <ol className="admin-traffic__bars" aria-label="Visits per day" onMouseLeave={() => setHovered(null)}>
        {daily.map((day, index) => <li
          key={day.date}
          tabIndex={0}
          aria-label={`${formatDay(day.date)}: ${plural(day.visits, 'visit')}, ${plural(day.page_views, 'page view')}, ${plural(day.signups, 'sign-up')}`}
          className={index === hovered ? 'is-active' : undefined}
          onMouseEnter={() => setHovered(index)}
          onFocus={() => setHovered(index)}
          onBlur={() => setHovered(null)}
        >
          <i style={{ height: `${(day.visits / peak) * 100}%` }} />
        </li>)}
      </ol>
    </div>
    <div className="admin-traffic__dates" aria-hidden="true">
      {daily.map((day, index) => <span key={day.date}>{labelIndexes.has(index) ? formatDay(day.date) : ''}</span>)}
    </div>
    <details>
      <summary>Show as a table</summary>
      <table>
        <thead><tr><th scope="col">Day</th><th scope="col">Visits</th><th scope="col">Page views</th><th scope="col">Sign-ups</th></tr></thead>
        <tbody>{[...daily].reverse().map((day) => <tr key={day.date}><th scope="row">{formatDay(day.date)}</th><td>{day.visits}</td><td>{day.page_views}</td><td>{day.signups}</td></tr>)}</tbody>
      </table>
    </details>
  </figure>
}

function BreakdownTable({ caption, headers, rows, empty }: { caption: string; headers: string[]; rows: Array<Array<string | number>>; empty: string }) {
  return <table className="admin-traffic__table">
    <caption>{caption}</caption>
    <thead><tr>{headers.map((header) => <th key={header} scope="col">{header}</th>)}</tr></thead>
    <tbody>
      {rows.length
        ? rows.map((row) => <tr key={String(row[0])}>{row.map((cell, index) => index === 0 ? <th key={index} scope="row">{cell}</th> : <td key={index}>{typeof cell === 'number' ? number.format(cell) : cell}</td>)}</tr>)
        : <tr><td colSpan={headers.length}>{empty}</td></tr>}
    </tbody>
  </table>
}
