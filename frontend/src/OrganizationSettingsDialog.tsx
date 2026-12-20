import { FormEvent, useEffect, useState } from 'react'
import { api, type Organization, type OrganizationAIPolicy, type OrganizationMember } from './api'
import { OrganizationAIProvidersDialog } from './OrganizationAIProvidersDialog'
import './OrganizationSettingsDialog.css'

interface OrganizationSettingsDialogProps {
  organization: Organization
  onUpdated: (organization: Organization) => void
  onBilling: () => void
  onClose: () => void
}

const AI_MODES = ['advisor', 'plan', 'agent', 'goal'] as const

type MemberAIAccessField = 'ai_access' | 'goal_access'
type MemberAIAccessValue = 'allowed' | 'blocked'

const MEMBER_AI_ACCESS_CONTROLS: Record<MemberAIAccessField, { label: string; description: string }> = {
  ai_access: {
    label: 'AI access',
    description: 'Sets this member\'s organisation-level AI access. Blocking it disables AI in every organisation project and also blocks AI Goal.',
  },
  goal_access: {
    label: 'AI Goal',
    description: 'Sets this member\'s organisation-level permission to create and run AI Goals. AI access must also be allowed.',
  },
}

interface MemberAIAccessControlProps {
  member: OrganizationMember
  field: MemberAIAccessField
  value: MemberAIAccessValue
  disabled: boolean
  onChange: (value: MemberAIAccessValue) => void
}

function MemberAIAccessControl({ member, field, value, disabled, onChange }: MemberAIAccessControlProps) {
  const control = MEMBER_AI_ACCESS_CONTROLS[field]
  const controlId = `organization-member-${member.id}-${field.replace('_', '-')}`
  const tooltipId = `${controlId}-tooltip`

  return (
    <div className={`organization-settings__member-control organization-settings__member-control--${field === 'goal_access' ? 'goal' : 'ai'}`} data-state={value}>
      <span className="organization-settings__member-control-label">
        <label htmlFor={controlId}>{control.label}</label>
        <button
          type="button"
          className="organization-settings__member-control-help"
          aria-label={`About ${control.label} for ${member.display_name}`}
          aria-describedby={tooltipId}
        >
          ?
        </button>
      </span>
      <select
        id={controlId}
        aria-label={`${member.display_name} organisation ${control.label}`}
        aria-describedby={tooltipId}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value as MemberAIAccessValue)}
      >
        <option value="allowed">Allowed</option>
        <option value="blocked">Blocked</option>
      </select>
      <span id={tooltipId} className="organization-settings__member-control-tooltip" role="tooltip">
        <strong>{control.label}</strong>
        <span>{control.description}</span>
      </span>
    </div>
  )
}

export function OrganizationSettingsDialog({ organization, onUpdated, onBilling, onClose }: OrganizationSettingsDialogProps) {
  const [members, setMembers] = useState<OrganizationMember[]>([])
  const [aiPolicy, setAIPolicy] = useState<OrganizationAIPolicy | null>(organization.ai_policy || null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [providersOpen, setProvidersOpen] = useState(false)

  const load = async () => {
    setError('')
    try {
      const [nextMembers, nextPolicy] = await Promise.all([
        api.organizationMembers(organization.id),
        api.organizationAIPolicy(organization.id),
      ])
      setMembers(nextMembers)
      setAIPolicy(nextPolicy)
    } catch (caught) {
      setError((caught as Error).message)
    }
  }

  useEffect(() => { void load() }, [organization.id])
  useEffect(() => {
    const close = (event: KeyboardEvent) => event.key === 'Escape' && !busy && onClose()
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [busy, onClose])

  const rename = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try {
      onUpdated(await api.patchOrganization(organization.id, String(data.get('name') || '')))
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const add = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    setBusy(true)
    setError('')
    try {
      await api.addOrganizationMember(organization.id, {
        email: String(data.get('email') || ''),
        role: String(data.get('role')) as 'administrator' | 'member',
      })
      form.reset()
      await load()
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const updateMemberRole = async (member: OrganizationMember, role: 'administrator' | 'member') => {
    setBusy(true)
    setError('')
    try {
      await api.patchOrganizationMember(organization.id, member.id, role)
      await load()
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const removeMember = async (member: OrganizationMember) => {
    setBusy(true)
    setError('')
    try {
      await api.removeOrganizationMember(organization.id, member.id)
      await load()
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const updateMemberAIAccess = async (member: OrganizationMember, field: MemberAIAccessField, value: MemberAIAccessValue) => {
    setBusy(true)
    setError('')
    try {
      await api.patchOrganizationMemberAIAccess(organization.id, member.id, {
        ai_access: field === 'ai_access' ? value : member.ai_access || 'allowed',
        goal_access: field === 'goal_access' ? value : member.goal_access || 'allowed',
      })
      await load()
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const saveAIPolicy = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try {
      setAIPolicy(await api.patchOrganizationAIPolicy(organization.id, {
        is_enabled: data.get('is_enabled') === 'on',
        allowed_modes: AI_MODES.filter((mode) => data.get(`mode-${mode}`) === 'on'),
        max_credit_budget: Number(data.get('max_credit_budget')),
        allow_file_uploads: data.get('allow_file_uploads') === 'on',
        model_source_policy: aiPolicy?.model_source_policy || 'platform_only',
        default_model_selection_id: aiPolicy?.default_model_selection_id || '',
      }))
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      className="dialog-backdrop organization-settings-backdrop"
      onMouseDown={(event) => event.target === event.currentTarget && !busy && onClose()}
    >
      <section
        className="organization-settings"
        role="dialog"
        aria-modal="true"
        aria-labelledby="organization-settings-title"
        aria-describedby="organization-settings-description"
        aria-busy={busy}
      >
        <header className="organization-settings__masthead">
          <div>
            <span>Organisation control</span>
            <h2 id="organization-settings-title">Settings &amp; members</h2>
            <p id="organization-settings-description">Manage organisation-wide identity, access, billing and AI guardrails.</p>
          </div>
          <button type="button" aria-label="Close organisation settings" disabled={busy} onClick={onClose}>×</button>
        </header>

        {error && <p className="organization-settings__error" role="alert">{error}</p>}

        <div className="organization-settings__body">
          <section className="organization-settings__panel organization-settings__profile" aria-labelledby="organization-profile-title">
            <header>
              <div>
                <span>Profile</span>
                <h3 id="organization-profile-title">Organisation details</h3>
                <p>Workspace identity, billing and plan usage.</p>
              </div>
              <b className="organization-settings__badge">{organization.role}</b>
            </header>

            <form className="organization-settings__profile-form" onSubmit={rename}>
              <label>
                Organisation name
                <input name="name" defaultValue={organization.name} required maxLength={200} />
              </label>
              <button className="primary-button" disabled={busy}>Save name</button>
            </form>

            <div className="organization-settings__usage" aria-label="Plan usage">
              <p><span>Plan</span><strong>{organization.plan_name}</strong></p>
              <p><span>Projects</span><strong>{organization.usage.projects}{organization.limits.projects === null ? '' : ` / ${organization.limits.projects}`}</strong></p>
              <p><span>AI balance</span><strong>${Math.max(0, organization.usage.credit_balance_usd - organization.usage.credit_reserved_usd).toFixed(2)}</strong></p>
            </div>

            <button className="organization-settings__secondary-action" type="button" disabled={busy} onClick={onBilling}>Manage billing</button>
          </section>

          <section className="organization-settings__panel organization-settings__access" aria-labelledby="organization-members-title">
            <header>
              <div>
                <span>Access</span>
                <h3 id="organization-members-title">Organisation members</h3>
                <p>Organisation roles govern workspace and access administration. Content access is separate: Viewer, Editor and Administrator roles are assigned per project from its Members panel.</p>
              </div>
              <b className="organization-settings__badge">{members.length} {members.length === 1 ? 'member' : 'members'}</b>
            </header>

            <form className="organization-settings__invite" onSubmit={add}>
              <label>
                Email address
                <input name="email" type="email" required placeholder="colleague@company.com" />
              </label>
              <label>
                Role
                <select name="role" defaultValue="member">
                  <option value="member">Member</option>
                  <option value="administrator">Administrator</option>
                </select>
              </label>
              <button className="primary-button" disabled={busy}>Add user</button>
            </form>

            <div className="organization-settings__members" aria-label="Current organisation members">
              {members.map((member) => (
                <article key={member.id}>
                  <span className="organization-settings__member-identity">
                    <strong>{member.display_name}</strong>
                    <small>{member.email}</small>
                  </span>
                  <div className="organization-settings__member-actions">
                    <MemberAIAccessControl
                      member={member}
                      field="ai_access"
                      value={member.ai_access || 'allowed'}
                      disabled={busy}
                      onChange={(value) => void updateMemberAIAccess(member, 'ai_access', value)}
                    />
                    <MemberAIAccessControl
                      member={member}
                      field="goal_access"
                      value={member.goal_access || 'allowed'}
                      disabled={busy}
                      onChange={(value) => void updateMemberAIAccess(member, 'goal_access', value)}
                    />
                    {member.role === 'owner' ? (
                      <span className="organization-settings__member-role organization-settings__member-role--owner">
                        <span>Role</span>
                        <b className="organization-settings__owner">Owner</b>
                      </span>
                    ) : (
                      <>
                        <span className="organization-settings__member-role">
                          <label htmlFor={`organization-member-${member.id}-role`}>Role</label>
                          <select
                            id={`organization-member-${member.id}-role`}
                            aria-label={`${member.display_name} organisation role`}
                            value={member.role}
                            disabled={busy}
                            onChange={(event) => void updateMemberRole(member, event.target.value as 'administrator' | 'member')}
                          >
                            <option value="member">Member</option>
                            <option value="administrator">Administrator</option>
                          </select>
                        </span>
                        <button
                          type="button"
                          className="organization-settings__remove-member"
                          aria-label={`Remove ${member.display_name} from organisation`}
                          disabled={busy}
                          onClick={() => void removeMember(member)}
                        >
                          Remove
                        </button>
                      </>
                    )}
                  </div>
                </article>
              ))}
            </div>
          </section>

          {aiPolicy && (
            <section className="organization-settings__panel organization-settings__ai" aria-labelledby="organization-ai-title">
              <header>
                <div>
                  <span>AI governance</span>
                  <h3 id="organization-ai-title">Organisation AI policy</h3>
                  <p>Set the safeguards inherited by every project in this organisation.</p>
                </div>
                <b className={`organization-settings__badge ${aiPolicy.is_enabled ? 'is-enabled' : ''}`}>{aiPolicy.is_enabled ? 'Enabled' : 'Disabled'}</b>
              </header>

              <form className="organization-settings__ai-form" key={JSON.stringify(aiPolicy)} onSubmit={saveAIPolicy}>
                <div className="organization-settings__providers-card">
                  <span><strong>AI provider connections</strong><small>{aiPolicy.model_source_policy === 'platform_only' ? 'Projects use Costruct credit.' : aiPolicy.model_source_policy === 'organization_only' ? 'Projects use organisation-owned provider keys.' : 'Projects may use organisation keys or Costruct credit.'}</small></span>
                  <button type="button" className="organization-settings__secondary-action" disabled={busy} onClick={() => setProvidersOpen(true)}>Manage AI providers</button>
                </div>
                <label className="organization-settings__toggle-card">
                  <input name="is_enabled" type="checkbox" defaultChecked={aiPolicy.is_enabled} />
                  <span><strong>Allow organisation AI</strong><small>Make approved AI modes available in organisation projects.</small></span>
                </label>

                <fieldset className="organization-settings__modes">
                  <legend>Allowed modes</legend>
                  {AI_MODES.map((mode) => (
                    <label key={mode}>
                      <input name={`mode-${mode}`} type="checkbox" defaultChecked={aiPolicy.allowed_modes.includes(mode)} />
                      <span>{mode}</span>
                    </label>
                  ))}
                </fieldset>

                <label className="organization-settings__budget">
                  Maximum AI credits
                  <small>Caps each run and the default total ceiling offered when a Goal starts.</small>
                  <input name="max_credit_budget" type="number" min={1} max={250} defaultValue={aiPolicy.max_credit_budget} />
                </label>

                <label className="organization-settings__toggle-card">
                  <input name="allow_file_uploads" type="checkbox" defaultChecked={aiPolicy.allow_file_uploads} />
                  <span><strong>Allow context uploads</strong><small>Let project members add files to an AI conversation.</small></span>
                </label>

                <div className="organization-settings__ai-actions">
                  <button className="primary-button" disabled={busy}>Save AI policy</button>
                </div>
              </form>
            </section>
          )}
        </div>
      </section>
      {providersOpen && aiPolicy && <OrganizationAIProvidersDialog organization={organization} aiPolicy={aiPolicy} onPolicyUpdated={setAIPolicy} onClose={() => setProvidersOpen(false)} />}
    </div>
  )
}
