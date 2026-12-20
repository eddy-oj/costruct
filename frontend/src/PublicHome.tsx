import { Suspense, useEffect, useState, type MouseEvent } from 'react'
import { trackProductEvent } from './api'
import { DeferredPublicProductDemo } from './DeferredPublicProductDemo'
import { lazyWithPreload } from './lazyWithPreload'
import { SourceCodeLink, SourceCodeText } from './SourceCodeLink'

const ReworkRiskCalculator = lazyWithPreload(() => import('./ReworkRiskCalculator').then((module) => module.ReworkRiskCalculator))
const HeroProcessPlate = lazyWithPreload(() => import('./ProcessMap3d').then((module) => module.HeroProcessPlate))
const OpenByDesign = lazyWithPreload(() => import('./OpenByDesign').then((module) => module.OpenByDesign))
const WhatYouCanSpec = lazyWithPreload(() => import('./WhatYouCanSpec').then((module) => module.WhatYouCanSpec))

export const preloadPublicHome = () => Promise.all([ReworkRiskCalculator.preload(), HeroProcessPlate.preload(), OpenByDesign.preload(), WhatYouCanSpec.preload()])

interface Props {
  onSignIn: () => void
  onRegister: () => void
  onNavigate: (path: string) => void
}

const modelLayers = [
  ['01', 'Intent', 'Capture what is changing, why it matters, who owns it, and what outcome the work is meant to create.'],
  ['02', 'Systems', 'Map the apps, data, teams, integrations, and operational terrain the work has to move across.'],
  ['03', 'Controls', 'Turn approval paths, data boundaries, rollback plans, and audit requirements into rules agents can read.'],
  ['04', 'Decisions', 'Keep the rationale, diffs, signoff, and rejection history with the model instead of losing it in chat.'],
  ['05', 'Delivery', 'Hand agents a structured plan with context, permissions, and lineage back to the original operating intent.'],
] as const

const trustItems = [
  ['Standard', 'Canonical BPMN 2.0'],
  ['Default', 'Human gates on every change'],
  ['Works with', 'Codex, Claude & co:struct AI via MCP'],
  ['Posture', 'SOC2-compatible by design'],
] as const

const ownershipItems = [
  ['Own the model.', 'Processes, rules and decisions stay in BPMN 2.0, on our cloud or your own servers.'],
  ['Rent the AI.', 'Claude, Codex or your own agent over MCP, on your own Anthropic, OpenAI or Gemini key.'],
  ['Without the lock-in.', 'Source-available code that becomes open source four years after each release.'],
] as const

const reworkRiskRows = [
  ['No signed-off architecture', 'Agent builds against the wrong shape', 'Approved implementation brief'],
  ['No data boundary', 'Unsafe data flow or access assumption', 'Data scope and owner gate'],
  ['No rollback plan', 'Bad change is hard to unwind', 'Rollback path before execution'],
  ['No approval trail', 'No clear risk owner', 'Named signoff and audit record'],
  ['No acceptance criteria', 'AI finishes the wrong thing', 'Testable change criteria'],
] as const

function Wordmark() {
  return <span className="editorial-wordmark">co<i>:</i>struct</span>
}

export function PublicHome({ onSignIn, onRegister, onNavigate }: Props) {
  const [menuOpen, setMenuOpen] = useState(false)
  useEffect(() => { void trackProductEvent('page_view', 'home') }, [])
  useEffect(() => {
    if (!menuOpen) return
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape') setMenuOpen(false) }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [menuOpen])
  const tracked = (eventName: 'register_cta' | 'sign_in_cta' | 'pricing_cta', surface: 'home' | 'pricing', action: () => void) => () => {
    void trackProductEvent(eventName, surface)
    action()
  }
  const publicLink = (path: string) => (event: MouseEvent) => { event.preventDefault(); onNavigate(path) }

  return <main className="public-home index-v4" data-testid="index-v4-page">
    <nav className="editorial-nav" aria-label="Public navigation"><a href="/" aria-label="co:struct home" onClick={publicLink('/')}><Wordmark /></a><div><a href="#demo">Demo</a><a href="#model">Model</a><a href="#specs">Specs</a><a href="#open">No lock-in</a><a href="/technical" onClick={publicLink('/technical')}>Technical</a><a href="/pricing" onClick={publicLink('/pricing')}>Pricing</a><SourceCodeLink /><button className="editorial-menu-button" type="button" aria-expanded={menuOpen} onClick={() => setMenuOpen((open) => !open)}>Menu</button><button className="editorial-login" type="button" onClick={tracked('sign_in_cta', 'home', onSignIn)}>Log in</button><button className="editorial-start" type="button" onClick={tracked('register_cta', 'home', onRegister)}>Start your model</button></div></nav>
    {menuOpen && <aside className="editorial-menu" aria-label="Site menu"><button aria-label="Close menu" onClick={() => setMenuOpen(false)}>×</button><a href="#demo" onClick={() => setMenuOpen(false)}>Guided demo</a><a href="#model" onClick={() => setMenuOpen(false)}>The model</a><a href="#specs" onClick={() => setMenuOpen(false)}>What you can spec</a><a href="#open" onClick={() => setMenuOpen(false)}>Open by design</a><a href="#rework-risk" onClick={() => setMenuOpen(false)}>Rework risk</a><a href="#manifesto" onClick={() => setMenuOpen(false)}>Manifesto</a><a href="/technical" onClick={(event) => { setMenuOpen(false); publicLink('/technical')(event) }}>Technical spec</a><a href="/pricing" onClick={(event) => { setMenuOpen(false); publicLink('/pricing')(event) }}>Pricing</a><SourceCodeText onClick={() => setMenuOpen(false)}>Source code on GitHub</SourceCodeText></aside>}

    <section id="hero" className="editorial-hero">
      <div className="editorial-hero__light" aria-hidden="true" />
      <div className="editorial-mobile-hero-screen">
        <header className="editorial-hero__kicker"><p>Open Ontology OS</p></header>
        <div className="editorial-hero__grid">
          <div className="editorial-hero__copy"><h1>Let agents move.<br />Govern the work.</h1><p className="editorial-hero__tagline">The ontology layer for people, systems, data &amp; AI agents.</p><p className="editorial-hero__spec">The living spec your AI agents build from: processes, data, systems and controls, signed off and in one place.</p><div className="editorial-hero__actions"><a className="editorial-action editorial-action--primary" href="#demo">Watch the 60-second demo <span aria-hidden="true">▶</span></a><button className="editorial-action" type="button" onClick={tracked('register_cta', 'home', onRegister)}>Start your model <span aria-hidden="true">→</span></button></div></div>
          <div className="editorial-hero__plate"><Suspense fallback={<div role="status">Loading governed process map…</div>}><HeroProcessPlate /></Suspense></div>
        </div>
        <footer className="editorial-hero__footer">
          <ul className="editorial-ownership" aria-label="Own the model, rent the AI, without the lock-in">{ownershipItems.map(([title, body]) => <li key={title}><strong>{title}</strong><p>{body}</p></li>)}</ul>
        </footer>
      </div>
    </section>

    <section className="index-trust" aria-label="What co:struct guarantees">{trustItems.map(([label, value]) => <div key={label}><small>{label}</small><strong>{value}</strong></div>)}</section>

    <Suspense fallback={<div role="status">Loading what you can spec…</div>}><WhatYouCanSpec /></Suspense>
    <Suspense fallback={<div role="status">Loading open-by-design section…</div>}><OpenByDesign /></Suspense>

    <DeferredPublicProductDemo onStartProject={tracked('register_cta', 'home', onRegister)} />

    <section id="model" className="index-model index-model--stack"><header><div><small>III — The Model</small><h2>Five layers.<br />One governed model.</h2></div></header><ol aria-label="Operating model layers">{modelLayers.map(([number, title, body]) => <li key={number}><i>{number}</i><h3>{title}</h3><p>{body}</p></li>)}</ol></section>

    <section id="rework-risk" className="index-readiness index-readiness--risk-only"><div className="index-risk"><header><div><small>IV — Rework risk</small><h3>The cost of skipping the spec.</h3></div><p>co:struct reduces the expensive failure mode: agents building from incomplete context, then teams spending time, money, and AI runs undoing the wrong work.</p></header><Suspense fallback={<div role="status">Loading rework risk calculator…</div>}><ReworkRiskCalculator /></Suspense><div>{reworkRiskRows.map(([missing, failure, fix]) => <article key={missing}><div><small>{missing}</small><strong>{failure}</strong></div><span>{fix}</span></article>)}</div><ol className="index-risk__sources"><li><a href="https://www.pmi.org/learning/library/requirements-management-survey-13449" target="_blank" rel="noreferrer">PMI, Pulse of the Profession: Requirements Management (2014)</a> — 5.1% of project spend is wasted through poor requirements.</li><li><a href="https://www.sonarsource.com/resources/library/economics-of-agentic-development/" target="_blank" rel="noreferrer">Sonar, The economics of agentic development (2026)</a> — tokens are a small share of cost per accepted change; retries and rework dominate.</li></ol></div></section>

    <div className="index-section-rule"><i>V</i><b>The Manifesto</b><span /></div>
    <section id="manifesto" className="index-manifesto"><div><p>co:struct turns intent into models, controls into guarantees, and plans into work your agents can run in complex or regulated industries — to spec, on the record, inside the lines.</p><aside><small>co:struct os</small><strong>Governed</strong><span>to spec · on record</span></aside></div></section>
    <section className="index-band" aria-label="Get started"><h2>Ready when you are.</h2><div><button type="button" className="index-band__primary" onClick={tracked('register_cta', 'home', onRegister)}>Log in and start →</button><a className="index-band__secondary" href="/pricing" onClick={(event) => { event.preventDefault(); tracked('pricing_cta', 'home', () => onNavigate('/pricing'))() }}>See pricing</a><a className="index-band__link" href="/technical" onClick={publicLink('/technical')}>Technical spec list →</a></div></section>
    <footer className="index-footer"><div><a href="/" onClick={publicLink('/')}><Wordmark /></a><nav><span>Product</span><a href="#demo">Guided demo</a><a href="#model">Operating model</a><a href="#rework-risk">Rework risk</a><a href="/technical" onClick={publicLink('/technical')}>Technical spec</a><a href="/pricing" onClick={publicLink('/pricing')}>Pricing</a><SourceCodeText>Source code</SourceCodeText></nav><nav><span>Company</span><a href="/legal/terms" onClick={publicLink('/legal/terms')}>Terms</a><a href="/legal/privacy" onClick={publicLink('/legal/privacy')}>Privacy</a><a href="/legal/cookies" onClick={publicLink('/legal/cookies')}>Cookies</a></nav></div><p><span>© 2026 co:struct</span><span>SOC2-compatible by design</span><span>Source available · open source after four years</span><span>co-struct.ai</span></p></footer>
  </main>
}
