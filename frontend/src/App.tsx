import { authSessionRevision, assertAuthSession, AuthSessionChangedError } from './authSession'
import { FormEvent, lazy, type ReactNode, Suspense, useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, AUTH_EXPIRED_EVENT, getAccessToken, setAccessToken, trackPageView, type CurrentUser, type MFASetup, type SocialProvider } from './api'
import { boardSnapshotQueryOptions } from './boardSnapshotQuery'
import { CostructBrand } from './CostructBrand'
import { lazyWithPreload } from './lazyWithPreload'
import { PublicHome, preloadPublicHome } from './PublicHome'
import { isPublicPagePath } from './publicPaths'
import {
  boardPath,
  boardRouteFromPath,
  costructHistoryEntryFromPath,
  costructHistoryTarget,
  readCostructHistoryEntry,
  withCostructHistoryEntry,
  type BoardRoute,
  type CostructHistoryEntry,
} from './routing'
import type { GovernanceDestination } from './types'

type User = CurrentUser
const initialWorkspaceModule = boardRouteFromPath(window.location.pathname) ? import('./Workspace') : null
// Board routes are the latency-critical entry point. Start both large modules
// alongside session restoration instead of waiting for the sequential
// App -> Workspace -> CanvasSurface lazy-import chain.
if (initialWorkspaceModule) void import('./canvas/CanvasSurface')
const Workspace = lazy(() => (initialWorkspaceModule || import('./Workspace')).then((module) => ({ default: module.Workspace })))
const ProjectsHome = lazy(() => import('./ProjectsHome').then((module) => ({ default: module.ProjectsHome })))
const AdminConsole = lazyWithPreload(() => import('./AdminConsole').then((module) => module.AdminConsole))
const InvitationLanding = lazy(() => import('./InvitationLanding').then((module) => ({ default: module.InvitationLanding })))
const LegalPage = lazyWithPreload(() => import('./LegalPage').then((module) => module.LegalPage))
const PricingPage = lazyWithPreload(() => import('./PricingPage').then((module) => module.PricingPage))
const TechnicalSpecPage = lazyWithPreload(() => import('./TechnicalSpecPage').then((module) => module.TechnicalSpecPage))
const PrivacyConsent = lazy(() => import('./PrivacyConsent').then((module) => ({ default: module.PrivacyConsent })))
const SupportChatLauncher = lazy(() => import('./SupportChatLauncher').then((module) => ({ default: module.SupportChatLauncher })))
const SocialProviderIcon = lazy(() => import('./SocialProviderIcon').then((module) => ({ default: module.SocialProviderIcon })))
// Loads the code a pre-rendered public page needs, so React can replace the
// static markup without flashing a loading state first.
export function preloadPublicRoute(pathname: string): Promise<unknown> {
  if (pathname === '/') return preloadPublicHome()
  if (pathname === '/pricing') return PricingPage.preload()
  if (pathname === '/technical') return TechnicalSpecPage.preload()
  if (pathname.startsWith('/legal/')) return LegalPage.preload()
  return Promise.resolve()
}
const SOCIAL_PROVIDER_CATALOGUE: SocialProvider[] = [
  { key: 'google', label: 'Google', enabled: false },
  { key: 'microsoft', label: 'Microsoft', enabled: false },
  { key: 'github', label: 'GitHub', enabled: false },
]

function actionTokenFromLocation(): string | undefined {
  const queryToken = new URLSearchParams(window.location.search).get('token')
  const fragmentToken = new URLSearchParams(window.location.hash.replace(/^#/, '')).get('token')
  return queryToken || fragmentToken || undefined
}

function safeNextPath(): string | null {
  const candidate = new URLSearchParams(window.location.search).get('next')
  return candidate && candidate.startsWith('/') && !candidate.startsWith('//') && !candidate.startsWith('/login') ? candidate : null
}

export function Login({ mode, onLogin, onBack, onNavigate }: { mode: 'login' | 'register'; onLogin: (user: User) => void; onBack: () => void; onNavigate: (path: string) => void }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState(mode === 'login' ? 'demo-password' : '')
  const [displayName, setDisplayName] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [socialProviders, setSocialProviders] = useState<SocialProvider[]>(SOCIAL_PROVIDER_CATALOGUE)
  const [socialProvidersStatus, setSocialProvidersStatus] = useState<'loading' | 'ready' | 'unavailable'>('loading')
  useEffect(() => {
    let current = true
    void api.socialProviders()
      .then((providers) => {
        if (!current) return
        setSocialProviders(providers)
        setSocialProvidersStatus('ready')
      })
      .catch(() => current && setSocialProvidersStatus('unavailable'))
    const socialError = new URLSearchParams(window.location.search).get('social_error')
    if (socialError) setError(`Social sign-in was not completed: ${socialError.replaceAll('_', ' ')}`)
    return () => { current = false }
  }, [])
  const startSocialLogin = (provider: SocialProvider) => {
    if (!provider.enabled) return
    const pending = sessionStorage.getItem('costruct-pending-invitation')
    const returnTo = pending ? '/invitation' : safeNextPath() || '/projects'
    window.location.assign(`/api/v1/auth/social/${provider.key}/start?return_to=${encodeURIComponent(returnTo)}`)
  }
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true); setError(''); setNotice('')
    try {
      const result = mode === 'register'
        ? await api.register(email, password, displayName.trim())
        : await api.login(email, password)
      if ('access_token' in result) {
        setAccessToken(result.access_token)
        onLogin(result.user)
      } else {
        setNotice(result.message)
      }
    } catch (failure) {
      setError((failure as Error).message)
    } finally { setBusy(false) }
  }
  return <main className="login-screen"><button className="login-back" type="button" onClick={onBack}>← Back to Costruct</button>
    <form className="login-card" onSubmit={(event) => void submit(event)}>
      <CostructBrand />
      <h1>{mode === 'register' ? 'Create your co:struct account' : 'Welcome back'}</h1>
      <div className="social-auth" aria-label="Social sign in">
        {socialProviders.map((provider) => <button
          key={provider.key}
          type="button"
          className={socialProvidersStatus === 'loading' ? 'social-auth__pending' : undefined}
          disabled={busy || socialProvidersStatus !== 'ready' || !provider.enabled}
          title={socialProvidersStatus === 'loading'
            ? `Checking ${provider.label} sign-in availability`
            : socialProvidersStatus === 'unavailable'
              ? `${provider.label} sign-in is temporarily unavailable`
              : provider.enabled ? `Continue with ${provider.label}` : `${provider.label} sign-in is not configured`}
          onClick={() => startSocialLogin(provider)}
        ><span className="social-auth__icon"><Suspense fallback={null}><SocialProviderIcon provider={provider.key} /></Suspense></span><span>{mode === 'register' ? 'Sign up' : 'Continue'} with {provider.label}</span>{socialProvidersStatus === 'ready' && !provider.enabled && <small>Not configured</small>}{socialProvidersStatus === 'unavailable' && <small>Unavailable</small>}</button>)}
      </div>
      <div className="login-divider"><span>or use email</span></div>
      {mode === 'register' && <label>Name<input type="text" autoComplete="name" value={displayName} onChange={(event) => setDisplayName(event.target.value)} required /></label>}
      <label>Email<input type="email" autoComplete="email" value={email} onChange={(event) => setEmail(event.target.value)} required /></label>
      <label>Password<input type="password" minLength={10} autoComplete={mode === 'register' ? 'new-password' : 'current-password'} value={password} onChange={(event) => setPassword(event.target.value)} required /></label>
      {error && <div className="form-error" role="alert">{error}</div>}
      {notice && <div className="form-notice" role="status">{notice}</div>}
      <button className="primary-button" disabled={busy || (mode === 'register' && !displayName.trim())}>{busy ? 'Working…' : mode === 'register' ? 'Create account' : 'Sign in'}</button>
      <div className="login-links">{mode === 'login' && <button type="button" onClick={() => onNavigate('/forgot-password')}>Forgot password?</button>}<button type="button" onClick={() => onNavigate(mode === 'login' ? '/register' : '/login')}>{mode === 'login' ? 'Create an account' : 'Already have an account?'}</button>{mode === 'login' && <button type="button" onClick={() => onNavigate('/verify-email')}>Resend verification</button>}</div>
    </form>
  </main>
}

function SocialAuthComplete({ onLogin, onNavigate }: { onLogin: (user: User) => void; onNavigate: (path: string) => void }) {
  const [error, setError] = useState('')
  const started = useRef(false)
  useEffect(() => {
    if (started.current) return
    started.current = true
    const candidate = new URLSearchParams(window.location.search).get('return_to') || '/projects'
    const returnTo = candidate.startsWith('/') && !candidate.startsWith('//') ? candidate : '/projects'
    window.history.replaceState({}, '', window.location.pathname)
    void api.refresh()
      .then((result) => { setAccessToken(result.access_token); onLogin(result.user); onNavigate(returnTo) })
      .catch((failure) => { setAccessToken(''); setError((failure as Error).message) })
  }, [onLogin, onNavigate])
  if (error) return <main className="login-screen"><section className="login-card"><CostructBrand /><h1>Sign-in could not be completed</h1><div className="form-error" role="alert">{error}</div><button className="primary-button" onClick={() => onNavigate('/login')}>Return to sign in</button></section></main>
  return <div className="loading-screen" role="status">Completing secure sign-in…</div>
}

export function AccountAction({ mode, token, onBack, onSignIn }: { mode: 'forgot' | 'reset' | 'verify'; token?: string; onBack: () => void; onSignIn: () => void }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [busy, setBusy] = useState(mode === 'verify' && Boolean(token))
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    if (mode !== 'verify' || !token) return
    if (window.location.search || window.location.hash) window.history.replaceState({}, '', window.location.pathname)
    let current = true
    void api.confirmEmailVerification(token)
      .then((result) => current && setNotice(result.message))
      .catch((failure) => current && setError((failure as Error).message))
      .finally(() => current && setBusy(false))
    return () => { current = false }
  }, [mode, token])

  useEffect(() => {
    if (mode === 'reset' && token && (window.location.search || window.location.hash)) window.history.replaceState({}, '', window.location.pathname)
  }, [mode, token])

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (mode === 'reset' && password !== confirmation) { setError('Passwords do not match.'); return }
    setBusy(true); setError(''); setNotice('')
    try {
      const result = mode === 'forgot'
        ? await api.requestPasswordReset(email)
        : mode === 'verify'
          ? await api.requestEmailVerification(email)
          : await api.confirmPasswordReset(token || '', password)
      setNotice(result.message)
    } catch (failure) {
      setError((failure as Error).message)
    } finally { setBusy(false) }
  }

  const title = mode === 'forgot' ? 'Reset your password' : mode === 'reset' ? 'Choose a new password' : 'Verify your email'
  const description = mode === 'forgot'
    ? 'Enter your account email and we’ll send a secure, one-hour reset link.'
    : mode === 'reset'
      ? 'Use at least ten characters. Completing this reset signs out your other sessions.'
      : token ? 'We’re checking your single-use verification link.' : 'Enter your account email to request a fresh verification link.'
  const needsForm = mode !== 'verify' || !token
  return <main className="login-screen"><button className="login-back" type="button" onClick={onBack}>← Back to Costruct</button>
    <form className="login-card" onSubmit={(event) => void submit(event)}>
      <CostructBrand /><h1>{title}</h1><p>{description}</p>
      {needsForm && mode !== 'reset' && <label>Email<input type="email" autoComplete="email" value={email} onChange={(event) => setEmail(event.target.value)} required /></label>}
      {needsForm && mode === 'reset' && <><label>New password<input type="password" minLength={10} autoComplete="new-password" value={password} onChange={(event) => setPassword(event.target.value)} required /></label><label>Confirm password<input type="password" minLength={10} autoComplete="new-password" value={confirmation} onChange={(event) => setConfirmation(event.target.value)} required /></label></>}
      {error && <div className="form-error" role="alert">{error}</div>}
      {notice && <div className="form-notice" role="status">{notice}</div>}
      {needsForm && <button className="primary-button" disabled={busy || (mode === 'reset' && (!token || password.length < 10))}>{busy ? 'Working…' : mode === 'forgot' ? 'Send reset link' : mode === 'reset' ? 'Reset password' : 'Send verification link'}</button>}
      {busy && !needsForm && <span className="account-action-progress" role="status">Checking link…</span>}
      {(notice || error) && <button className="account-action-secondary" type="button" onClick={onSignIn}>Go to sign in</button>}
    </form>
  </main>
}

export function PlatformAccessDenied({ onBack }: { onBack: () => void }) {
  return <main className="login-screen"><section className="login-card" role="alert" aria-labelledby="platform-access-denied-title">
    <CostructBrand />
    <h1 id="platform-access-denied-title">Platform admin access required</h1>
    <p>You do not have permission to open platform administration.</p>
    <button className="primary-button" type="button" onClick={onBack}>Return to projects</button>
  </section></main>
}

function PlatformMfaGate({ user, onUserChange, onBack }: { user: User; onUserChange: (user: User) => void; onBack: () => void }) {
  const [verified, setVerified] = useState(false)
  const [enabled, setEnabled] = useState(Boolean(user.mfa_enabled))
  const [setup, setSetup] = useState<MFASetup | null>(null)
  const [code, setCode] = useState('')
  const [recoveryCodes, setRecoveryCodes] = useState<string[]>([])
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    // Download the console code while the security check runs instead of after it.
    void AdminConsole.preload().catch(() => undefined)
    void api.mfaStatus()
      .then((status) => { if (active) { setEnabled(status.enabled); setVerified(!status.required || status.verified) } })
      .catch((failure) => { if (active) setError((failure as Error).message) })
      .finally(() => { if (active) setBusy(false) })
    return () => { active = false }
  }, [])

  const beginSetup = async () => {
    setBusy(true); setError('')
    try { setSetup(await api.setupMFA()) } catch (failure) { setError((failure as Error).message) }
    finally { setBusy(false) }
  }
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true); setError('')
    try {
      if (setup) {
        const result = await api.confirmMFA(setup.setup_token, code)
        setAccessToken(result.access_token)
        onUserChange(result.user)
        setEnabled(true)
        setRecoveryCodes(result.recovery_codes)
      } else {
        const result = await api.verifyMFA(code)
        setAccessToken(result.access_token)
        onUserChange(result.user)
        setVerified(true)
      }
      setCode('')
    } catch (failure) { setError((failure as Error).message) }
    finally { setBusy(false) }
  }

  if (verified && !recoveryCodes.length) return <Suspense fallback={<div className="loading-screen">Loading platform administration…</div>}><AdminConsole currentUserId={user.id} onBack={onBack} /></Suspense>
  if (busy && !setup && !recoveryCodes.length) return <div className="loading-screen" role="status">Checking administrator security…</div>
  return <main className="login-screen"><section className="login-card" aria-labelledby="platform-mfa-title">
    <CostructBrand />
    <h1 id="platform-mfa-title">Secure platform administration</h1>
    {recoveryCodes.length ? <>
      <p>Save these one-time recovery codes now. They will not be shown again.</p>
      <pre className="mfa-recovery-codes">{recoveryCodes.join('\n')}</pre>
      <button className="primary-button" type="button" onClick={() => { setRecoveryCodes([]); setVerified(true) }}>I have saved the codes</button>
    </> : !enabled && !setup ? <>
      <p>Platform administrators must use an authenticator app before administrative data or controls are available.</p>
      {error && <div className="form-error" role="alert">{error}</div>}
      <button className="primary-button" type="button" disabled={busy} onClick={() => void beginSetup()}>Set up authenticator</button>
    </> : <form onSubmit={(event) => void submit(event)}>
      {setup ? <>
        <p>Add this account to your authenticator app using the setup key, then enter the six-digit code.</p>
        <label>Authenticator setup key<input readOnly value={setup.secret} onFocus={(event) => event.currentTarget.select()} /></label>
      </> : <p>Enter a current authenticator code or an unused recovery code to continue.</p>}
      <label>Security code<input autoFocus autoComplete="one-time-code" value={code} onChange={(event) => setCode(event.target.value)} minLength={6} maxLength={32} required /></label>
      {error && <div className="form-error" role="alert">{error}</div>}
      <button className="primary-button" disabled={busy || code.length < 6}>{busy ? 'Verifying…' : setup ? 'Enable MFA' : 'Verify'}</button>
    </form>}
    <button className="account-action-secondary" type="button" onClick={onBack}>Return to projects</button>
  </section></main>
}

export function App() {
  const queryClient = useQueryClient()
  const [user, setUser] = useState<User | null>(null)
  const [checking, setChecking] = useState(() => window.location.pathname !== '/auth/social/complete')
  const [openBoard, setOpenBoard] = useState<BoardRoute | null>(() => boardRouteFromPath(window.location.pathname))
  const [governanceDestination, setGovernanceDestination] = useState<GovernanceDestination | null>(null)
  const [path, setPath] = useState(window.location.pathname)
  const [navigationEntry, setNavigationEntry] = useState<CostructHistoryEntry>(() => (
    readCostructHistoryEntry() || costructHistoryEntryFromPath(window.location.pathname)
  ))
  const commitNavigationEntry = (entry: CostructHistoryEntry, nextPath: string, replace = false) => {
    window.history[replace ? 'replaceState' : 'pushState'](
      withCostructHistoryEntry(replace ? window.history.state : {}, entry),
      '',
      nextPath,
    )
    setNavigationEntry(entry)
  }
  const navigatePublic = (nextPath: string) => {
    const target = new URL(nextPath, window.location.origin)
    commitNavigationEntry(
      { ...costructHistoryEntryFromPath(target.pathname), backTarget: costructHistoryTarget(navigationEntry) },
      `${target.pathname}${target.search}${target.hash}`,
    )
    setPath(target.pathname)
    setOpenBoard(null)
    setGovernanceDestination(null)
  }
  const navigateBoard = (route: BoardRoute, replace = false, destination?: GovernanceDestination) => {
    const entry: CostructHistoryEntry = {
      kind: 'board',
      route,
      backTarget: replace ? navigationEntry.backTarget : costructHistoryTarget(navigationEntry),
    }
    commitNavigationEntry(entry, boardPath(route), replace)
    setPath(boardPath(route))
    setOpenBoard(route)
    setGovernanceDestination(destination || null)
  }
  const navigateProjects = () => {
    commitNavigationEntry({ kind: 'projects', backTarget: costructHistoryTarget(navigationEntry) }, '/projects')
    setPath('/projects')
    setOpenBoard(null)
    setGovernanceDestination(null)
  }
  const navigateWorkspaceBack = () => {
    if (navigationEntry.kind === 'board' && navigationEntry.backTarget) {
      window.history.back()
      return
    }
    navigateProjects()
  }
  const navigateAfterAuth = (nextPath = safeNextPath() || '/projects') => {
    const target = new URL(nextPath, window.location.origin)
    const route = boardRouteFromPath(target.pathname)
    if (route) {
      navigateBoard(route, true)
      window.history.replaceState(window.history.state, '', `${target.pathname}${target.search}${target.hash}`)
    }
    else navigatePublic(`${target.pathname}${target.search}${target.hash}`)
  }
  const withPublicPrivacyControls = (view: ReactNode) => <>{view}<Suspense fallback={null}><PrivacyConsent onPrivacy={() => navigatePublic('/legal/privacy')} /></Suspense></>
  useEffect(() => { trackPageView(path) }, [path])
  useEffect(() => {
    // SocialAuthComplete consumes only the HttpOnly refresh cookie; social
    // callbacks never place bearer tokens in URLs or browser storage.
    if (window.location.pathname === '/auth/social/complete') return
    let current = true
    const prefetchOpenBoard = () => {
      const route = boardRouteFromPath(window.location.pathname)
      if (route) void queryClient.prefetchQuery(boardSnapshotQueryOptions(route.projectId, route.boardId))
    }
    const restoreSession = async () => {
      const session = authSessionRevision()
      try {
        if (getAccessToken()) {
          try {
            const currentUser = await api.me()
            if (current) {
              assertAuthSession(session)
              prefetchOpenBoard()
              setUser(currentUser)
            }
            return
          } catch (error) {
            assertAuthSession(session)
            if (error instanceof AuthSessionChangedError) throw error
            if (!current) return
            // The refresh cookie can recover an expired or invalid tab token.
          }
        }
        const result = await api.refresh()
        if (!current) return
        assertAuthSession(session)
        setAccessToken(result.access_token)
        if (current) {
          prefetchOpenBoard()
          setUser(result.user)
        }
      } catch (error) { if (current && authSessionRevision() === session && !(error instanceof AuthSessionChangedError)) setAccessToken('') }
      finally { if (current) setChecking(false) }
    }
    void restoreSession()
    return () => { current = false }
  }, [queryClient])
  useEffect(() => {
    const onAuthExpired = () => {
      const next = `${window.location.pathname}${window.location.search}${window.location.hash}`
      setUser(null)
      setGovernanceDestination(null)
      setOpenBoard(null)
      if (window.location.pathname !== '/login') {
        window.history.replaceState({}, '', `/login?next=${encodeURIComponent(next)}`)
      }
      setPath('/login')
    }
    window.addEventListener(AUTH_EXPIRED_EVENT, onAuthExpired)
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, onAuthExpired)
  }, [])
  useEffect(() => {
    const onPopState = () => {
      setPath(window.location.pathname)
      setOpenBoard(boardRouteFromPath(window.location.pathname))
      setGovernanceDestination(null)
      setNavigationEntry(readCostructHistoryEntry() || costructHistoryEntryFromPath(window.location.pathname))
    }
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])
  useEffect(() => {
    if (readCostructHistoryEntry()) return
    const entry = costructHistoryEntryFromPath(window.location.pathname)
    window.history.replaceState(withCostructHistoryEntry(window.history.state, entry), '', window.location.href)
    setNavigationEntry(entry)
  }, [])
  useEffect(() => {
    if (!openBoard) return
    const canonical = boardPath(openBoard)
    if (window.location.pathname !== canonical) window.history.replaceState(withCostructHistoryEntry(window.history.state, navigationEntry), '', canonical)
  }, [navigationEntry, openBoard])
  useEffect(() => {
    if (checking || user || !openBoard) return
    const next = `${window.location.pathname}${window.location.search}${window.location.hash}`
    window.history.replaceState({}, '', `/login?next=${encodeURIComponent(next)}`)
    setPath('/login')
    setOpenBoard(null)
  }, [checking, openBoard, user])
  useEffect(() => {
    if (!user || openBoard) return
    const supported = path === '/' || path === '/projects' || path === '/admin' || path === '/invitation' || path === '/pricing' || path === '/technical' || path === '/auth/social/complete' || path.startsWith('/legal/')
    if (supported) return
    window.history.replaceState({}, '', '/projects')
    setPath('/projects')
  }, [openBoard, path, user])
  // Public pages read the same signed out or in, so show them while the
  // session restores rather than replacing pre-rendered content with a spinner.
  if (checking && !isPublicPagePath(path)) return <div className="loading-screen">Starting Costruct…</div>
  const legalKind = path.startsWith('/legal/') ? path.slice('/legal/'.length) : ''
  if (legalKind === 'terms' || legalKind === 'privacy' || legalKind === 'cookies') return withPublicPrivacyControls(<Suspense fallback={<div className="loading-screen">Loading legal information…</div>}><LegalPage kind={legalKind} onBack={() => navigatePublic(user ? '/projects' : '/')} onNavigate={(kind) => navigatePublic(`/legal/${kind}`)} /></Suspense>)
  if (path === '/pricing') return <Suspense fallback={<div className="loading-screen">Loading pricing…</div>}><PricingPage user={user} onNavigate={navigatePublic} onSignIn={() => navigatePublic('/login')} onRegister={() => navigatePublic('/register')} onDashboard={navigateProjects} /></Suspense>
  if (path === '/technical') return <Suspense fallback={<div className="loading-screen">Loading technical spec…</div>}><TechnicalSpecPage onNavigate={navigatePublic} onSignIn={() => navigatePublic('/login')} onRegister={() => navigatePublic('/register')} /></Suspense>
  if (!user && path === '/auth/social/complete') return <SocialAuthComplete onLogin={setUser} onNavigate={navigateAfterAuth} />
  if (!user) {
    if (path === '/login' || path === '/register') return withPublicPrivacyControls(<Login mode={path === '/register' ? 'register' : 'login'} onLogin={(nextUser) => { setUser(nextUser); const pending = sessionStorage.getItem('costruct-pending-invitation'); navigateAfterAuth(pending ? '/invitation' : safeNextPath() || '/projects') }} onBack={() => navigatePublic('/')} onNavigate={navigatePublic} />)
    if (path === '/forgot-password' || path === '/reset-password' || path === '/verify-email') return withPublicPrivacyControls(<AccountAction mode={path === '/forgot-password' ? 'forgot' : path === '/reset-password' ? 'reset' : 'verify'} token={actionTokenFromLocation()} onBack={() => navigatePublic('/')} onSignIn={() => navigatePublic('/login')} />)
    if (path === '/invitation') return withPublicPrivacyControls(<Suspense fallback={<div className="loading-screen">Loading invitation…</div>}><InvitationLanding token={actionTokenFromLocation() || ''} onAuthenticate={(mode) => navigatePublic(`/${mode}`)} onAccepted={() => navigatePublic('/projects')} onBack={() => navigatePublic('/')} /></Suspense>)
    return <><PublicHome onSignIn={() => navigatePublic('/login')} onRegister={() => navigatePublic('/register')} onNavigate={navigatePublic} /><Suspense fallback={null}><SupportChatLauncher publicMode surface="public_home" /></Suspense></>
  }
  if (path === '/invitation') return <Suspense fallback={<div className="loading-screen">Loading invitation…</div>}><InvitationLanding token={actionTokenFromLocation() || sessionStorage.getItem('costruct-pending-invitation') || ''} currentEmail={user.email} onAuthenticate={(mode) => navigatePublic(`/${mode}`)} onAccepted={() => navigatePublic('/projects')} onBack={() => navigatePublic('/projects')} /></Suspense>
  if (path === '/admin' && user.is_platform_admin) return <PlatformMfaGate user={user} onUserChange={setUser} onBack={() => navigatePublic('/projects')} />
  if (path === '/admin') return <PlatformAccessDenied onBack={() => navigatePublic('/projects')} />
  if (path === '/') return <><PublicHome onSignIn={navigateProjects} onRegister={navigateProjects} onNavigate={navigatePublic} /><Suspense fallback={null}><SupportChatLauncher publicMode surface="public_home" /></Suspense></>
  if (openBoard) return <Suspense fallback={<div className="loading-screen">Loading the Costruct workspace…</div>}><Workspace key={user.id} {...openBoard} initialGovernanceDestination={governanceDestination} currentUser={user} onCurrentUserChange={setUser} onBack={navigateWorkspaceBack} backLabel={navigationEntry.backTarget?.kind === 'board' ? 'Back to previous board' : 'Back to all projects'} onSubscriptions={() => navigatePublic('/projects?subscriptions=1')} onBoardChange={(boardId) => navigateBoard({ projectId: openBoard.projectId, boardId })} /></Suspense>
  if (path !== '/projects') return <div className="loading-screen" role="status">Returning to projects…</div>
  return <Suspense fallback={<div className="loading-screen">Loading projects…</div>}><ProjectsHome user={user} onCurrentUserChange={setUser} onOpen={(projectId, boardId, destination) => navigateBoard({ projectId, boardId }, false, destination)} onAdmin={() => navigatePublic('/admin')} onLogout={() => { void api.logout(); setAccessToken(''); window.history.pushState({}, '', '/'); setPath('/'); setOpenBoard(null); setGovernanceDestination(null); setUser(null) }} /></Suspense>
}
