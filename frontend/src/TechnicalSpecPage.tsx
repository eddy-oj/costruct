import { useEffect, useState, type MouseEvent } from 'react'
import { publicPageForPath } from './publicPages'
import './TechnicalSpecPage.css'
import { SourceCodeLink } from './SourceCodeLink'

export interface TechnicalSpecPageProps {
  onNavigate: (path: string) => void
  onSignIn: () => void
  onRegister: () => void
}

type Area = 'Use cases' | 'Interchange' | 'Agents' | 'Governance' | 'Security'
type SpecRow = { area: Area; capability: string; standard?: string; detail: string }

const areas: Array<'All' | Area> = ['All', 'Use cases', 'Interchange', 'Agents', 'Governance', 'Security']

export const specRows: SpecRow[] = [
  { area: 'Use cases', capability: 'Business processes', standard: 'BPMN 2.0', detail: 'Model processes with lanes, typed controls and validation, ready for people and agents to run.' },
  { area: 'Use cases', capability: 'Data and databases', standard: 'DBML', detail: 'Design schemas, keep commit history with visual migration diffs, and inspect live databases read-only for drift.' },
  { area: 'Use cases', capability: 'Organisational design', standard: 'Org charts', detail: 'Lay out reusable roles and reporting lines, and link accountable owners to the steps and decisions they sign.' },
  { area: 'Use cases', capability: 'API and integration documentation', detail: 'Document APIs and integrations next to the systems they connect, in searchable documents linked to model objects and versioned with the project.' },
  { area: 'Use cases', capability: 'Delivery planning', standard: 'Timelines', detail: 'Multiple timelines with work breakdown, lanes, dependencies, assignments and milestones.' },
  { area: 'Use cases', capability: 'Systems landscapes', detail: 'Reusable objects, containers and connectors on a shared canvas, with 2D and 3D views.' },
  { area: 'Interchange', capability: 'BPMN import and export', standard: 'BPMN 2.0 XML', detail: 'Import and export standard BPMN XML, and export fitted A4 PDFs.' },
  { area: 'Interchange', capability: 'draw.io interchange', standard: 'draw.io XML', detail: 'Bring processes in from draw.io and send them back out.' },
  { area: 'Interchange', capability: 'Database import', standard: 'SQL DDL', detail: 'Import DDL from PostgreSQL, MySQL, SQLite, SQL Server and Databricks into DBML.' },
  { area: 'Interchange', capability: 'Spreadsheet and image import', standard: 'XLSX', detail: 'Import spreadsheets and images, checked in the browser before anything is saved.' },
  { area: 'Agents', capability: 'MCP server', standard: 'Model Context Protocol', detail: 'Connect Codex, Claude or co:struct AI with project-scoped tokens that have an access level, an expiry date and can be revoked.' },
  { area: 'Agents', capability: 'Fine-grained scopes', detail: 'Each token can be narrowed to the tools and resources it needs, and follows the person’s current project role.' },
  { area: 'Agents', capability: 'Proposals, not silent edits', detail: 'Agent changes arrive as reviewable proposals by default. Approving one records a version before and after.' },
  { area: 'Agents', capability: 'Four AI modes', detail: 'Advisor and Plan are read-only, Agent is review-gated, and Goal runs in the background within set limits.' },
  { area: 'Agents', capability: 'Model providers', detail: 'Choose OpenAI or Anthropic models, with usage metered in credits.' },
  { area: 'Governance', capability: 'Immutable versions', detail: 'Compare any two versions, restore safely, and publish named releases with notes.' },
  { area: 'Governance', capability: 'Review and sign-off', detail: 'Assign reviewers, approve or request changes, and gate releases on approval.' },
  { area: 'Governance', capability: 'Change dossier and readiness', detail: 'A live dossier and readiness score built from versions, reviews, controls, documents, tasks and agent runs.' },
  { area: 'Governance', capability: 'Audit trail', detail: 'Version and review events are recorded append-only.' },
  { area: 'Security', capability: 'Sign-in', standard: 'OAuth 2.0 / OIDC', detail: 'Social and OIDC sign-in with PKCE, email verification, and password resets that sign out other sessions.' },
  { area: 'Security', capability: 'Credentials and tokens', detail: 'Database credentials are encrypted and never appear in versions or API responses. Access tokens are stored hashed.' },
  { area: 'Security', capability: 'Web security', detail: 'CSRF protection, a content security policy and security headers on every route.' },
  { area: 'Security', capability: 'Realtime collaboration', detail: 'Several people can edit the same project live.' },
  { area: 'Security', capability: 'Accessibility', standard: 'WCAG', detail: 'Automated accessibility checks run on every build, and the canvas can be navigated by keyboard and screen reader.' },
  { area: 'Security', capability: 'SOC2-compatible by design', standard: 'SOC 2', detail: 'Controls and evidence designed to fit a SOC 2 programme.' },
]

function Wordmark() {
  return <span className="tech-wordmark">co<i>:</i>struct</span>
}

export function TechnicalSpecPage({ onNavigate, onSignIn, onRegister }: TechnicalSpecPageProps) {
  const [area, setArea] = useState<'All' | Area>('All')
  useEffect(() => { document.title = publicPageForPath('/technical')?.title ?? document.title }, [])
  const link = (path: string) => (event: MouseEvent) => { event.preventDefault(); onNavigate(path) }
  const rows = specRows.filter((row) => area === 'All' || row.area === area)

  return <main className="tech-page" data-testid="technical-spec-page">
    <div className="tech-hero">
      <nav className="tech-nav" aria-label="Public navigation">
        <a href="/" aria-label="co:struct home" onClick={link('/')}><Wordmark /></a>
        <div>
          <a href="/#demo" onClick={link('/')}>Home</a>
          <a href="/technical" aria-current="page">Technical</a>
          <a href="/pricing" onClick={link('/pricing')}>Pricing</a>
          <SourceCodeLink compact />
          <button type="button" className="tech-login" onClick={onSignIn}>Log in</button>
          <button type="button" className="tech-start" onClick={onRegister}>Start your model</button>
        </div>
      </nav>
      <header>
        <small>Technical spec</small>
        <h1>What’s under<br />the model.</h1>
        <p>What you can model in co:struct, the standards it reads and writes, how agents connect to it, and how every change is governed. Written for architects and engineers.</p>
      </header>
    </div>

    <section className="tech-body" aria-label="Technical capabilities">
      <div className="tech-toolbar">
        <div className="tech-chips" role="group" aria-label="Filter by area">
          {areas.map((item) => <button key={item} type="button" aria-pressed={item === area} className={item === area ? 'is-active' : ''} onClick={() => setArea(item)}>{item}</button>)}
        </div>
        <span>{rows.length} {rows.length === 1 ? 'capability' : 'capabilities'}</span>
      </div>
      <div className="tech-table-wrap">
        <table className="tech-table">
          <thead><tr><th scope="col">Capability</th><th scope="col">Standard</th><th scope="col">What it does</th><th scope="col">Area</th></tr></thead>
          <tbody>{rows.map((row) => <tr key={row.capability}><th scope="row">{row.capability}</th><td>{row.standard && <span className="tech-std">{row.standard}</span>}</td><td>{row.detail}</td><td className="tech-area">{row.area}</td></tr>)}</tbody>
        </table>
      </div>
      <div className="tech-actions">
        <button type="button" onClick={onRegister}>Log in and start →</button>
        <a href="/pricing" onClick={link('/pricing')}>See pricing</a>
      </div>
    </section>

    <footer className="tech-footer">
      <a href="/" onClick={link('/')}><Wordmark /></a>
      <nav aria-label="Footer"><a href="/pricing" onClick={link('/pricing')}>Pricing</a><a href="/legal/terms" onClick={link('/legal/terms')}>Terms</a><a href="/legal/privacy" onClick={link('/legal/privacy')}>Privacy</a><a href="/legal/cookies" onClick={link('/legal/cookies')}>Cookies</a></nav>
      <p><span>© 2026 co:struct</span><span>SOC2-compatible by design</span></p>
    </footer>
  </main>
}
