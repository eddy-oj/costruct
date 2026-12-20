import { useEffect, useState } from 'react'
import { api, type ProjectInvitation } from './api'
import './ProjectInvitationsDialog.css'

export function ProjectInvitationsDialog({ projectId, onClose }: { projectId: string; onClose: () => void }) {
  const [invitations, setInvitations] = useState<ProjectInvitation[]>([])
  const [busyId, setBusyId] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = async () => {
    setLoading(true)
    try { setInvitations(await api.projectInvitations(projectId)) }
    catch (failure) { setError((failure as Error).message) }
    finally { setLoading(false) }
  }
  useEffect(() => { void load() }, [projectId])
  useEffect(() => {
    const escape = (event: KeyboardEvent) => event.key === 'Escape' && !busyId && onClose()
    window.addEventListener('keydown', escape)
    return () => window.removeEventListener('keydown', escape)
  }, [busyId, onClose])

  const revoke = async (invitation: ProjectInvitation) => {
    if (!window.confirm(`Revoke the invitation for ${invitation.email}?`)) return
    setBusyId(invitation.id); setError('')
    try { await api.revokeProjectInvitation(projectId, invitation.id); await load() }
    catch (failure) { setError((failure as Error).message) }
    finally { setBusyId('') }
  }

  return <div className="dialog-backdrop project-invitations-backdrop" onMouseDown={(event) => event.target === event.currentTarget && !busyId && onClose()}>
    <section className="project-invitations-dialog" role="dialog" aria-modal="true" aria-labelledby="project-invitations-title">
      <header><div><span>Project access</span><h2 id="project-invitations-title">Invitations</h2><p>Review recent access offers and revoke links that should no longer be used.</p></div><button type="button" aria-label="Close invitations" onClick={onClose}>×</button></header>
      <div className="project-invitations-list">
        {loading && <p>Loading invitations…</p>}
        {!loading && !invitations.length && <p>No project invitations have been sent.</p>}
        {invitations.map((invitation) => <article key={invitation.id}>
          <div><strong>{invitation.email}</strong><span>{invitation.role} · {invitation.status}</span></div>
          <time dateTime={invitation.expires_at}>Expires {new Date(invitation.expires_at).toLocaleDateString()}</time>
          {invitation.status === 'pending' && <button type="button" disabled={busyId === invitation.id} onClick={() => void revoke(invitation)}>{busyId === invitation.id ? 'Revoking…' : 'Revoke'}</button>}
        </article>)}
        {error && <div className="form-error" role="alert">{error}</div>}
      </div>
      <footer><span>Accepted invitations become ordinary project memberships.</span><button type="button" onClick={onClose}>Done</button></footer>
    </section>
  </div>
}
