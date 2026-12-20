import { useEffect, useState } from 'react'
import { api, type ProjectInvitation } from './api'
import { CostructBrand } from './CostructBrand'
import './InvitationLanding.css'

export function InvitationLanding({ token, currentEmail, onAuthenticate, onAccepted, onBack }: {
  token: string
  currentEmail?: string
  onAuthenticate: (mode: 'login' | 'register') => void
  onAccepted: () => void
  onBack: () => void
}) {
  const [invitation, setInvitation] = useState<ProjectInvitation | null>(null)
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    let current = true
    if (!token) { setError('This invitation link is incomplete.'); setBusy(false); return () => { current = false } }
    if (token && (window.location.search || window.location.hash)) window.history.replaceState({}, '', window.location.pathname)
    setBusy(true)
    void api.previewInvitation(token)
      .then((result) => current && setInvitation(result))
      .catch((failure) => current && setError((failure as Error).message))
      .finally(() => current && setBusy(false))
    return () => { current = false }
  }, [token])

  const authenticate = (mode: 'login' | 'register') => {
    sessionStorage.setItem('costruct-pending-invitation', token)
    onAuthenticate(mode)
  }
  const accept = async () => {
    setBusy(true); setError('')
    try {
      await api.acceptInvitation(token)
      sessionStorage.removeItem('costruct-pending-invitation')
      setNotice(`You now have access to ${invitation?.project_name || 'the project'}.`)
    } catch (failure) {
      setError((failure as Error).message)
    } finally { setBusy(false) }
  }

  return <main className="login-screen"><button className="login-back" type="button" onClick={onBack}>← Back to Costruct</button>
    <section className="login-card invitation-card" aria-labelledby="invitation-title">
      <CostructBrand />
      <span className="invitation-eyebrow">Project invitation</span>
      <h1 id="invitation-title">{invitation?.project_name || (busy ? 'Loading invitation…' : 'Invitation unavailable')}</h1>
      {invitation && <><p>You’ve been invited to join this Costruct project as <strong>{invitation.role}</strong>.</p><dl><div><dt>Invited email</dt><dd>{invitation.email}</dd></div><div><dt>Access</dt><dd>{invitation.role}</dd></div></dl></>}
      {currentEmail && invitation && <p className="invitation-signed-in">Signed in as {currentEmail}</p>}
      {error && <div className="form-error" role="alert">{error}</div>}
      {notice && <div className="form-notice" role="status">{notice}</div>}
      {!currentEmail && invitation && <div className="invitation-actions"><button className="primary-button" type="button" onClick={() => authenticate('login')}>Sign in to accept</button><button type="button" onClick={() => authenticate('register')}>Create an account</button></div>}
      {currentEmail && invitation && !notice && <button className="primary-button" type="button" disabled={busy} onClick={() => void accept()}>{busy ? 'Accepting…' : 'Accept invitation'}</button>}
      {notice && <button className="account-action-secondary" type="button" onClick={onAccepted}>Open your projects</button>}
    </section>
  </main>
}
