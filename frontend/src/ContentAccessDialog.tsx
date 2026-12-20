import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { api } from './api'
import type { ContentAccessPolicy, ContentPermission, ContentResourceKind } from './types'
import './ContentAccessDialog.css'

interface Props {
  projectId: string
  resourceType: ContentResourceKind
  resourceId: string
  onChanged: () => void
  onClose: () => void
}

export function ContentAccessDialog({ projectId, resourceType, resourceId, onChanged, onClose }: Props) {
  const dialogRef = useRef<HTMLElement>(null)
  const [policy, setPolicy] = useState<ContentAccessPolicy | null>(null)
  const [mode, setMode] = useState<'inherit' | 'restricted'>('inherit')
  const [permissions, setPermissions] = useState<Record<string, ContentPermission>>({})
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    setLoading(true)
    api.contentAccess(projectId, resourceType, resourceId).then((result) => {
      if (!active) return
      setPolicy(result)
      setMode(result.mode)
      setPermissions(Object.fromEntries(result.members.map((member) => [member.user_id, member.permission])))
    }).catch((caught) => active && setError((caught as Error).message)).finally(() => active && setLoading(false))
    return () => { active = false }
  }, [projectId, resourceId, resourceType])

  useEffect(() => {
    const close = (event: KeyboardEvent) => event.key === 'Escape' && !busy && onClose()
    window.addEventListener('keydown', close)
    window.requestAnimationFrame(() => dialogRef.current?.querySelector<HTMLElement>('[data-autofocus]')?.focus())
    return () => window.removeEventListener('keydown', close)
  }, [busy, onClose])

  const trapFocus = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.key !== 'Tab') return
    const controls = [...(dialogRef.current?.querySelectorAll<HTMLElement>('button:not(:disabled), select:not(:disabled), input:not(:disabled)') || [])]
    if (!controls.length) return
    const first = controls[0]
    const last = controls.at(-1)!
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
  }

  const save = async () => {
    if (!policy) return
    const payload = {
      mode,
      grants: policy.members.filter((member) => !member.fixed).map((member) => ({
        user_id: member.user_id,
        permission: permissions[member.user_id] || 'none' as ContentPermission,
      })),
    }
    setBusy(true)
    setError('')
    try {
      const impact = await api.previewContentAccess(projectId, resourceType, resourceId, payload)
      if (mode === 'restricted' && (impact.affected_user_count || impact.mixed_board_count)) {
        const parts = [
          `${impact.affected_user_count} project ${impact.affected_user_count === 1 ? 'user' : 'users'} will have different access.`,
          impact.mixed_board_count ? `${impact.mixed_board_count} ${impact.mixed_board_count === 1 ? 'board' : 'boards'} may contain missing elements for some users.` : '',
        ].filter(Boolean)
        if (!window.confirm(`${parts.join('\n\n')}\n\nApply these access settings?`)) return
      }
      await api.updateContentAccess(projectId, resourceType, resourceId, payload)
      onChanged()
      onClose()
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return <div className="content-access-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onClose() }}>
    <section ref={dialogRef} className="content-access-dialog" role="dialog" aria-modal="true" aria-labelledby="content-access-title" onKeyDown={trapFocus}>
      <header>
        <div><span>Manage access</span><h2 id="content-access-title">{policy?.resource_name || 'Loading…'}</h2><p>Control who can see or change this content.</p></div>
        <button type="button" data-autofocus aria-label="Close access settings" disabled={busy} onClick={onClose}>×</button>
      </header>
      {error && <p className="content-access-dialog__error" role="alert">{error}</p>}
      {loading ? <p className="content-access-dialog__loading">Loading project users…</p> : policy && <>
        <fieldset className="content-access-dialog__mode" disabled={busy}>
          <legend>Access mode</legend>
          <label><input type="radio" name="access-mode" checked={mode === 'inherit'} onChange={() => setMode('inherit')} /><span><strong>Inherit access</strong><small>Use the parent folder or project permissions.</small></span></label>
          <label><input type="radio" name="access-mode" checked={mode === 'restricted'} onChange={() => setMode('restricted')} /><span><strong>Restricted</strong><small>Unassigned project users have no privileges.</small></span></label>
        </fieldset>
        {mode === 'restricted' && <section className="content-access-dialog__members" aria-label="Project user permissions">
          <header><strong>Project users</strong><small>Permissions cannot exceed each user’s project role.</small></header>
          {policy.members.map((member) => <article key={member.user_id}>
            <div><strong>{member.display_name}</strong><small>{member.email} · {member.project_role}</small></div>
            {member.fixed ? <span className="content-access-dialog__fixed">Full access</span> : <select aria-label={`${member.display_name} access`} value={permissions[member.user_id] || 'none'} disabled={busy} onChange={(event) => setPermissions((current) => ({ ...current, [member.user_id]: event.target.value as ContentPermission }))}>
              <option value="none">No privileges</option>
              <option value="view">View</option>
              <option value="edit" disabled={member.project_role === 'viewer'}>Edit</option>
            </select>}
          </article>)}
        </section>}
        <footer><button type="button" disabled={busy} onClick={onClose}>Cancel</button><button type="button" className="primary" disabled={busy} onClick={() => void save()}>{busy ? 'Saving…' : 'Save access'}</button></footer>
      </>}
    </section>
  </div>
}
