import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { api, type ProjectInvitation, type ProjectSummary } from './api'
import type { ProjectUser } from './types'
import './ProjectAccessDrawer.css'

type ProjectRole = 'viewer' | 'editor' | 'administrator'

const ROLE_SUMMARIES: Record<ProjectUser['role'], string> = {
  viewer: 'View and export project content, with personal timeline views.',
  editor: 'Create and edit project content, timelines and versions.',
  administrator: 'Edit project content and manage project access.',
  owner: 'Full project control and immutable ownership.',
}

interface ProjectAccessDrawerProps {
  project: ProjectSummary
  currentUserId: string
  organizationRole: 'owner' | 'administrator' | 'member'
  onChanged: () => void
  onClose: () => void
}

export function ProjectAccessDrawer({ project, currentUserId, organizationRole, onChanged, onClose }: ProjectAccessDrawerProps) {
  const drawerRef = useRef<HTMLElement>(null)
  const [members, setMembers] = useState<ProjectUser[]>([])
  const [invitations, setInvitations] = useState<ProjectInvitation[]>([])
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [liveCursorsEnabled, setLiveCursorsEnabled] = useState(false)
  const canManageCollaboration = project.project_role === 'administrator' || project.project_role === 'owner'

  const load = async () => {
    setLoading(true)
    setError('')
    try {
      const [nextMembers, nextInvitations, preferences] = await Promise.all([
        api.projectUsers(project.id),
        project.can_manage_access ? api.projectInvitations(project.id) : Promise.resolve([]),
        project.can_open ? api.projectPreferences(project.id) : Promise.resolve(null),
      ])
      setMembers(nextMembers)
      setInvitations(nextInvitations)
      setLiveCursorsEnabled(preferences?.project_collaboration.live_cursors_enabled || false)
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void load() }, [project.id])
  useEffect(() => {
    const close = (event: KeyboardEvent) => event.key === 'Escape' && !busy && onClose()
    window.addEventListener('keydown', close)
    window.requestAnimationFrame(() => drawerRef.current?.querySelector<HTMLButtonElement>('[data-autofocus]')?.focus())
    return () => window.removeEventListener('keydown', close)
  }, [busy, onClose])

  const trapFocus = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.key !== 'Tab') return
    const controls = [...(drawerRef.current?.querySelectorAll<HTMLElement>('button:not(:disabled), select:not(:disabled), input:not(:disabled), [href]') || [])]
    if (!controls.length) return
    const first = controls[0]
    const last = controls[controls.length - 1]
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
  }

  const updateRole = async (member: ProjectUser, role: ProjectRole) => {
    if (!member.id) return
    setBusy(true)
    setError('')
    try {
      const updated = await api.patchProjectUser(project.id, member.id, { role })
      setMembers((current) => current.map((item) => item.id === member.id ? updated : item))
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const removeMember = async (member: ProjectUser) => {
    if (!member.id || !window.confirm(`Remove ${member.display_name} from ${project.name}?`)) return
    setBusy(true)
    setError('')
    try {
      await api.deleteProjectUser(project.id, member.id)
      setMembers((current) => current.filter((item) => item.id !== member.id))
      onChanged()
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const invite = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    setBusy(true)
    setError('')
    try {
      const payload = {
        email: String(data.get('email') || ''),
        role: String(data.get('role') || 'viewer') as ProjectRole,
      }
      try {
        const member = await api.addProjectUser(project.id, payload)
        setMembers((current) => [...current, member])
        onChanged()
      } catch (caught) {
        const requestError = caught as Error & { status?: number; body?: { detail?: { code?: string } } }
        if (requestError.status !== 422 || requestError.body?.detail?.code !== 'unknown_user') throw caught
        const invitation = await api.inviteProjectUser(project.id, payload)
        setInvitations((current) => [invitation, ...current])
      }
      form.reset()
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const revoke = async (invitation: ProjectInvitation) => {
    setBusy(true)
    setError('')
    try {
      await api.revokeProjectInvitation(project.id, invitation.id)
      setInvitations((current) => current.filter((item) => item.id !== invitation.id))
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const pendingInvitations = invitations.filter((invitation) => invitation.status === 'pending')
  const accessLabel = project.project_role ? project.project_role : 'No content access'

  const updateLiveCursors = async (enabled: boolean) => {
    setBusy(true)
    setError('')
    try {
      const preferences = await api.updateProjectCollaboration(project.id, enabled)
      setLiveCursorsEnabled(preferences.project_collaboration.live_cursors_enabled)
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return <div className="project-access" role="presentation" onMouseDown={(event) => event.target === event.currentTarget && !busy && onClose()}>
    <aside ref={drawerRef} className="project-access__drawer" role="dialog" aria-modal="true" aria-labelledby="project-access-title" onKeyDown={trapFocus}>
      <header className="project-access__header">
        <div><span>Project access</span><h2 id="project-access-title">{project.name}</h2><p>Project roles control content. Organisation roles control workspace and access administration.</p></div>
        <button type="button" data-autofocus aria-label="Close project members" disabled={busy} onClick={onClose}>×</button>
      </header>

      <section className="project-access__identity" aria-label="Your access">
        <div><span>Organisation role</span><strong>{organizationRole}</strong></div>
        <div><span>Project role</span><strong>{accessLabel}</strong></div>
      </section>

      {!project.can_open && <p className="project-access__notice">You can manage this project’s access because you administer the organisation. Project content remains closed until you assign yourself an explicit project role.</p>}
      {!project.can_manage_access && <p className="project-access__notice">Your project role is read-only for access management. An Administrator or Owner can change membership.</p>}
      {error && <p className="project-access__error" role="alert">{error}</p>}

      {project.can_manage_access && <form className="project-access__invite" onSubmit={invite}>
        <div><span>Invite a project user</span><small>Invitations use the project role selected here.</small></div>
        <label>Email<input name="email" type="email" required placeholder="colleague@company.com" /></label>
        <label>Project role<select name="role" defaultValue="viewer"><option value="viewer">Viewer</option><option value="editor">Editor</option><option value="administrator">Administrator</option></select></label>
        <button type="submit" disabled={busy}>Add or invite</button>
      </form>}

      {canManageCollaboration && <section className="project-access__collaboration" aria-labelledby="project-live-cursors">
        <div><span>Live collaboration</span><h3 id="project-live-cursors">Shared pointers</h3><p>Allow members to opt in to sharing their pointer on the board. Selections and viewport positions are never shared.</p></div>
        <label className="project-access__switch"><input type="checkbox" checked={liveCursorsEnabled} disabled={busy} onChange={(event) => void updateLiveCursors(event.target.checked)} /><span>{liveCursorsEnabled ? 'Allowed' : 'Off'}</span></label>
      </section>}

      <section className="project-access__members" aria-labelledby="active-project-users">
        <header><div><span>Project members</span><h3 id="active-project-users">Members · {members.length}</h3></div>{loading && <small>Loading…</small>}</header>
        {!loading && members.map((member) => <article key={member.user_id}>
          <div className="project-access__member-copy"><strong>{member.display_name}{member.user_id === currentUserId && <em>You</em>}</strong><small>{member.email}</small><p>{ROLE_SUMMARIES[member.role]}</p></div>
          {member.role === 'owner' ? <div className="project-access__owner"><span>Project role</span><strong>Owner</strong><small>Cannot be changed</small></div>
            : project.can_manage_access ? <div className="project-access__member-actions">
              <label>Project role<select aria-label={`${member.display_name} project role`} value={member.role} disabled={busy} onChange={(event) => void updateRole(member, event.target.value as ProjectRole)}><option value="viewer">Viewer</option><option value="editor">Editor</option><option value="administrator">Administrator</option></select></label>
              <button type="button" disabled={busy} onClick={() => void removeMember(member)}>Remove</button>
            </div> : <div className="project-access__owner"><span>Project role</span><strong>{member.role}</strong></div>}
        </article>)}
      </section>

      {project.can_manage_access && <section className="project-access__pending" aria-labelledby="pending-project-invitations">
        <header><span>Pending invitations</span><h3 id="pending-project-invitations">Awaiting response · {pendingInvitations.length}</h3></header>
        {pendingInvitations.length ? pendingInvitations.map((invitation) => <article key={invitation.id}><div><strong>{invitation.email}</strong><small>{invitation.role} · expires {new Date(invitation.expires_at).toLocaleDateString()}</small></div><button type="button" disabled={busy} onClick={() => void revoke(invitation)}>Revoke</button></article>) : <p>No pending invitations.</p>}
      </section>}
    </aside>
  </div>
}
