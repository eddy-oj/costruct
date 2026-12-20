import { FormEvent, useEffect, useState } from 'react'
import { api, type AIModelOption, type ProjectAIConfiguration } from './api'
import type { AgentRun, AIChatMode, AISkill, ChangeProposal, ProjectUser } from './types'

const MODES: AIChatMode[] = ['advisor', 'plan', 'agent', 'goal']
const MODE_LABELS: Record<AIChatMode, string> = { advisor: 'Advisor', plan: 'Plan', agent: 'Agent', goal: 'Goal' }

export function ProjectAIAdminDialog({ projectId, canManageProject, onClose }: { projectId: string; canManageProject: boolean; onClose: () => void }) {
  const [config, setConfig] = useState<ProjectAIConfiguration | null>(null)
  const [skills, setSkills] = useState<AISkill[]>([])
  const [catalogueSkills, setCatalogueSkills] = useState<AISkill[]>([])
  const [models, setModels] = useState<AIModelOption[]>([])
  const [members, setMembers] = useState<ProjectUser[]>([])
  const [runs, setRuns] = useState<AgentRun[]>([])
  const [proposals, setProposals] = useState<ChangeProposal[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [skillScope, setSkillScope] = useState<'project' | 'user'>(canManageProject ? 'project' : 'user')

  const load = async () => {
    setError('')
    try {
      const [nextConfig, nextSkills, nextRuns, nextProposals, modelCatalogue, nextCatalogueSkills, nextMembers] = await Promise.all([
        api.projectAIConfiguration(projectId), api.customAISkills(projectId), api.agentRuns(projectId), api.changeProposals(projectId), api.aiModels(projectId), api.aiSkills(projectId, true), api.projectUsers(projectId),
      ])
      setConfig(nextConfig); setSkills(nextSkills); setRuns(nextRuns); setProposals(nextProposals)
      setModels(modelCatalogue.available_models); setCatalogueSkills(nextCatalogueSkills); setMembers(nextMembers)
    } catch (caught) { setError((caught as Error).message) }
  }
  useEffect(() => { void load() }, [projectId])
  useEffect(() => {
    const close = (event: KeyboardEvent) => event.key === 'Escape' && !busy && onClose()
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [busy, onClose])

  const savePolicy = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!config || !canManageProject) return
    const data = new FormData(event.currentTarget)
    const allowed_modes = MODES.filter((mode) => data.get(`mode-${mode}`) === 'on')
    setBusy(true); setError('')
    try {
      setConfig(await api.patchProjectAIConfiguration(projectId, {
        is_enabled: data.get('is_enabled') === 'on', default_mode: String(data.get('default_mode')) as AIChatMode,
        allowed_modes, max_credit_budget: Number(data.get('max_credit_budget')),
        system_instructions: String(data.get('system_instructions') || ''),
        allowed_model_ids: models.filter((_model, index) => data.get(`model-${index}`) === 'on').map((model) => model.selection_id),
        allowed_skill_ids: catalogueSkills.filter((_skill, index) => data.get(`skill-${index}`) === 'on').map((skill) => skill.id),
        context_policy: String(data.get('context_policy')) as NonNullable<ProjectAIConfiguration['context_policy']>,
        write_policy: String(data.get('write_policy')) as NonNullable<ProjectAIConfiguration['write_policy']>,
      }))
    } catch (caught) { setError((caught as Error).message) } finally { setBusy(false) }
  }

  const createSkill = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    setBusy(true); setError('')
    try {
      await api.createCustomAISkill(projectId, {
        scope: skillScope, name: String(data.get('name') || ''), description: String(data.get('description') || ''),
        instructions: String(data.get('instructions') || ''),
      })
      event.currentTarget.reset(); await load()
    } catch (caught) { setError((caught as Error).message) } finally { setBusy(false) }
  }

  const updateMemberAIAccess = async (member: ProjectUser, field: 'ai_access' | 'goal_access', value: 'allowed' | 'blocked') => {
    if (!member.id || !canManageProject) return
    setBusy(true); setError('')
    try {
      await api.patchProjectUserAIAccess(projectId, member.id, {
        ai_access: field === 'ai_access' ? value : member.ai_access || 'allowed',
        goal_access: field === 'goal_access' ? value : member.goal_access || 'allowed',
      })
      await load()
    } catch (caught) { setError((caught as Error).message) } finally { setBusy(false) }
  }

  const activeRuns = runs.filter((run) => ['queued', 'leased', 'running'].includes(run.status))
  return <div className="dialog-backdrop project-ai-admin-backdrop" onMouseDown={(event) => event.target === event.currentTarget && !busy && onClose()}>
    <section className="project-ai-admin" role="dialog" aria-modal="true" aria-labelledby="project-ai-admin-title">
      <header><div><span>Project control plane</span><h2 id="project-ai-admin-title">AI administration</h2><p>Control project AI policy, shared playbooks, private skills, worker runs and governed proposals.</p></div><button type="button" aria-label="Close project AI administration" onClick={onClose}>×</button></header>
      {error && <p className="project-ai-admin__error" role="alert">{error}</p>}
      <div className="project-ai-admin__body">
        <section className="project-ai-admin__status"><article><small>Effective status</small><strong>{config?.is_enabled ? 'Enabled' : 'Disabled'}</strong><span>{config?.provider || '—'} · {config?.model_name || '—'}</span></article><article><small>Active runs</small><strong>{activeRuns.length}</strong><span>{runs.filter((run) => run.status === 'failed').length} failed</span></article><article><small>Review queue</small><strong>{proposals.filter((item) => item.status === 'pending').length}</strong><span>Governed proposals</span></article><article><small>Custom skills</small><strong>{skills.filter((skill) => skill.is_active).length}</strong><span>Project and private</span></article></section>
        {config && <form className="project-ai-policy" onSubmit={savePolicy}>
          <header><div><span>Policy</span><h3>Project AI policy</h3></div><small>{!config.platform_enabled ? 'Disabled by platform super admin' : config.organization_enabled === false ? 'Disabled by organisation policy' : 'Platform and organisation AI available'}</small></header>
          <label><input name="is_enabled" type="checkbox" defaultChecked={config.project_enabled} disabled={!canManageProject} />Enable AI for this project</label>
          <label>Default mode<select name="default_mode" defaultValue={config.default_mode} disabled={!canManageProject}>{MODES.map((mode) => <option key={mode} value={mode}>{MODE_LABELS[mode]}</option>)}</select></label>
          <fieldset disabled={!canManageProject}><legend>Allowed modes</legend>{MODES.map((mode) => <label key={mode}><input name={`mode-${mode}`} type="checkbox" defaultChecked={config.allowed_modes.includes(mode)} />{MODE_LABELS[mode]}</label>)}</fieldset>
          <fieldset disabled={!canManageProject}><legend>Allowed models</legend>{models.map((model, index) => <label key={model.selection_id}><input aria-label={`${model.provider_name} · ${model.short_name}`} name={`model-${index}`} type="checkbox" defaultChecked={config.allowed_model_ids?.length ? config.allowed_model_ids.includes(model.selection_id) : !config.allowed_model_names?.length || config.allowed_model_names.includes(model.model_name)} />{model.provider_name} · {model.short_name}{model.provider === 'custom_openai_compatible' && <span aria-hidden="true"> · Custom endpoint</span>}</label>)}</fieldset>
          <fieldset disabled={!canManageProject}><legend>Allowed skills</legend>{catalogueSkills.map((skill, index) => <label key={skill.id}><input name={`skill-${index}`} type="checkbox" defaultChecked={!config.allowed_skill_ids?.length || config.allowed_skill_ids.includes(skill.id)} />{skill.name}</label>)}</fieldset>
          <label>Context policy<select name="context_policy" defaultValue={config.context_policy || 'project_and_selection'} disabled={!canManageProject}><option value="project_and_selection">Project + current selection</option><option value="project_only">Project only</option><option value="selection_only">Current selection only</option></select></label>
          <label>Write policy<select name="write_policy" defaultValue={config.write_policy || 'governed_review'} disabled={!canManageProject}><option value="governed_review">Governed proposals</option><option value="read_only">Read only</option></select></label>
          <label>Maximum run limit<input name="max_credit_budget" type="number" min={1} max={250} defaultValue={config.project_max_credit_budget} disabled={!canManageProject} /></label>
          <label>Project instructions<textarea name="system_instructions" rows={3} defaultValue={config.system_instructions} maxLength={20_000} disabled={!canManageProject} /></label>
          {canManageProject && <button className="primary-button" disabled={busy}>Save project AI policy</button>}
        </form>}
        {canManageProject && <section className="project-ai-members"><header><div><span>Member guardrails</span><h3>AI access restrictions</h3></div><small>Project restrictions can narrow organisation access, never broaden it.</small></header><div>{members.map((member) => <article key={member.user_id}><span><strong>{member.display_name}</strong><small>{member.role}{member.restriction_source ? ` · restricted by ${member.restriction_source}` : ''}</small></span><label>AI<select aria-label={`${member.display_name} project AI access`} value={member.ai_access || 'allowed'} disabled={busy || member.restriction_source === 'organization'} onChange={(event) => void updateMemberAIAccess(member, 'ai_access', event.target.value as 'allowed' | 'blocked')}><option value="allowed">Allowed</option><option value="blocked">Blocked</option></select></label><label>Goal<select aria-label={`${member.display_name} project Goal access`} value={member.goal_access || 'allowed'} disabled={busy || member.restriction_source === 'organization'} onChange={(event) => void updateMemberAIAccess(member, 'goal_access', event.target.value as 'allowed' | 'blocked')}><option value="allowed">Allowed</option><option value="blocked">Blocked</option></select></label></article>)}</div></section>}
        <section className="project-ai-skills"><header><div><span>Playbooks</span><h3>AI skills library</h3></div><small>Project skills are shared; private skills are visible only to their owner.</small></header>
          <form onSubmit={createSkill}><label>Scope<select aria-label="AI skill scope" value={skillScope} onChange={(event) => setSkillScope(event.target.value as 'project' | 'user')}><option value="user">My private skill</option>{canManageProject && <option value="project">Shared project skill</option>}</select></label><label>Name<input name="name" required maxLength={120} /></label><label>Description<input name="description" maxLength={500} /></label><label>Instructions<textarea name="instructions" required minLength={10} maxLength={20_000} rows={3} /></label><button className="primary-button" disabled={busy}>Create skill</button></form>
          <div>{skills.map((skill) => <article key={skill.id} className={!skill.is_active ? 'archived' : ''}><span><strong>{skill.name}</strong><small>{skill.scope} · {skill.description || 'No description'}</small></span><p>{skill.instructions}</p>{skill.is_active && <button type="button" disabled={busy} onClick={async () => { setBusy(true); try { await api.archiveCustomAISkill(projectId, skill.id); await load() } finally { setBusy(false) } }}>Archive</button>}</article>)}{!skills.length && <p>No custom skills yet.</p>}</div>
        </section>
        <section className="project-ai-runs"><header><div><span>Operations</span><h3>Recent agent runs</h3></div><small>Runs are immutable execution evidence; changes route through proposals.</small></header><div>{runs.slice(0, 12).map((run) => <article key={run.id}><span><strong>{run.title}</strong><small>{run.provider || 'waiting for worker'} · {run.model_name || 'model pending'}</small></span><b>{run.status.replaceAll('_', ' ')}</b><progress max={100} value={run.progress} /><em>{run.credits_consumed}/{run.credit_budget} credits</em></article>)}</div></section>
      </div>
    </section>
  </div>
}
