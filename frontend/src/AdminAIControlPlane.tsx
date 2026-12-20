import { useRef, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type AdminAIModel, type AIOrchestrationOverride, type AIProviderConfiguration, type OrganizationAIProviderType } from './api'
import { AdminQueryState, useAdminDraft, useAdminViewState } from './admin/AdminShell'
import { AdminAIUsageDashboard } from './AdminAIUsageDashboard'

const PROVIDERS: Array<AIProviderConfiguration['provider']> = ['openai', 'anthropic']
const PROVIDER_NAMES: Record<AIProviderConfiguration['provider'], string> = { openai: 'OpenAI', anthropic: 'Anthropic' }
const INITIAL_MODEL_COUNT = 6
const ORGANIZATION_PROVIDERS: Array<{ id: OrganizationAIProviderType; label: string }> = [
  { id: 'openai', label: 'OpenAI' }, { id: 'anthropic', label: 'Anthropic' },
  { id: 'google_gemini', label: 'Google Gemini' }, { id: 'azure_openai', label: 'Azure OpenAI' },
  { id: 'custom_openai_compatible', label: 'Custom OpenAI-compatible' },
]

const ORCHESTRATION_ROLE_COPY: Record<AIOrchestrationOverride['role_key'], { label: string; description: string }> = {
  intent_router: { label: 'Intent router', description: 'Classifies the request and selects only the specialists it needs.' },
  advisor: { label: 'Advisor', description: 'Explains and analyses without proposing project writes.' },
  bpmn: { label: 'BPMN', description: 'Creates and validates BPMN processes, pools, lanes and flows.' },
  org_chart: { label: 'Organisation chart', description: 'Builds reporting structures and role layouts.' },
  dbml: { label: 'DBML', description: 'Creates and updates managed database schemas.' },
  timeline: { label: 'Timeline', description: 'Plans milestones, tasks, dependencies and delivery lanes.' },
  docs: { label: 'Documentation', description: 'Creates and updates project documents.' },
  generic_canvas: { label: 'Generic canvas', description: 'Handles visual content outside the specialist domains.' },
}

type AdmissionFilter = 'active' | AdminAIModel['status'] | 'not-approved' | 'all'

const MODEL_STATUS_LABELS: Record<AdminAIModel['status'], string> = {
  discovered: 'Pending approval',
  approved: 'Approved',
  disabled: 'Disabled',
}

const providerPlaceholder = (provider: AIProviderConfiguration['provider']): AIProviderConfiguration => ({
  provider,
  provider_name: PROVIDER_NAMES[provider],
  is_active: false,
  is_default: false,
  default_model_name: '',
  support_model_name: '',
  credential_configured: false,
  last_test_status: 'untested',
  last_tested_at: null,
  last_refresh_at: null,
  updated_at: '',
})

function ProviderCard({ configuration, models }: { configuration: AIProviderConfiguration; models: AdminAIModel[] }) {
  const credentialRef = useRef<HTMLInputElement>(null)
  const queryClient = useQueryClient()
  const [result, setResult] = useState('')
  const draft = useAdminDraft()
  const refresh = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['admin-ai-providers'] }),
      queryClient.invalidateQueries({ queryKey: ['admin-ai-models'] }),
      queryClient.invalidateQueries({ queryKey: ['admin-ai-configuration'] }),
    ])
  }
  const saveMutation = useMutation({
    mutationFn: (payload: Parameters<typeof api.upsertAdminAIProvider>[1]) => api.upsertAdminAIProvider(configuration.provider, payload),
    onSuccess: async () => { draft.markClean(); if (credentialRef.current) credentialRef.current.value = ''; setResult('Provider configuration saved.'); await refresh() },
  })
  const testMutation = useMutation({
    mutationFn: () => api.testAdminAIProvider(configuration.provider),
    onSuccess: async (response) => { setResult(`Healthy · ${response.model_name} · ${Math.round(response.latency_ms)} ms`); await refresh() },
  })
  const refreshMutation = useMutation({
    mutationFn: () => api.refreshAdminAIModels(configuration.provider),
    onSuccess: async (response) => { setResult(`${response.discovered} discovered · ${response.updated} updated · ${response.unavailable} unavailable`); await refresh() },
  })
  const approvedModels = models.filter((model) => model.status === 'approved' && model.is_available && model.has_active_pricing)
  const busy = saveMutation.isPending || testMutation.isPending || refreshMutation.isPending
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const apiKey = String(data.get('api_key') || '').trim()
    saveMutation.mutate({
      is_active: data.get('is_active') === 'on',
      is_default: data.get('is_default') === 'on',
      default_model_name: String(data.get('default_model_name') || ''),
      support_model_name: String(data.get('support_model_name') || ''),
      ...(apiKey ? { api_key: apiKey } : {}),
    })
  }

  return <form className="admin-ai-provider" {...draft.draftProps} onSubmit={submit} aria-label={`${PROVIDER_NAMES[configuration.provider]} provider configuration`}>
    <header><span><strong>{PROVIDER_NAMES[configuration.provider]}</strong><small>{configuration.credential_configured ? 'Credential configured' : 'Credential required'}</small></span><b className={configuration.last_test_status === 'healthy' ? 'is-healthy' : configuration.last_test_status === 'failed' ? 'is-warning' : ''}>{configuration.last_test_status}</b></header>
    <details className="admin-editor"><summary>Configure {PROVIDER_NAMES[configuration.provider]}</summary><div className="admin-editor__fields">
    <div className="admin-ai-provider__toggles"><label><input name="is_active" type="checkbox" defaultChecked={configuration.is_active} /> Active</label><label><input name="is_default" type="checkbox" defaultChecked={configuration.is_default} /> Default provider</label></div>
    <label>API key<input ref={credentialRef} name="api_key" type="password" autoComplete="new-password" placeholder={configuration.credential_configured ? 'Leave blank to keep current key' : 'Paste provider API key'} /></label>
    <label>Default project model<select name="default_model_name" defaultValue={configuration.default_model_name}><option value="">Choose an approved model</option>{approvedModels.map((model) => <option key={model.id} value={model.model_name}>{model.short_name}</option>)}</select></label>
    <label>Support model<select name="support_model_name" defaultValue={configuration.support_model_name}><option value="">Choose an approved model</option>{approvedModels.map((model) => <option key={model.id} value={model.model_name}>{model.short_name}</option>)}</select></label>
    <div className="admin-ai-provider__actions"><button className="primary-button" disabled={busy}>{saveMutation.isPending ? 'Saving…' : 'Save provider'}</button><button type="button" disabled={busy || !configuration.credential_configured} onClick={() => testMutation.mutate()}>{testMutation.isPending ? 'Testing…' : 'Test connection'}</button><button type="button" disabled={busy || !configuration.credential_configured} onClick={() => refreshMutation.mutate()}>{refreshMutation.isPending ? 'Fetching…' : 'Fetch latest models'}</button></div>
    </div></details>
    {result && <p className="admin-ai__connection-result" role="status">{result}</p>}
    {(saveMutation.isError || testMutation.isError || refreshMutation.isError) && <p role="alert">{((saveMutation.error || testMutation.error || refreshMutation.error) as Error).message}</p>}
  </form>
}

function ModelRow({ model }: { model: AdminAIModel }) {
  const queryClient = useQueryClient()
  const mutation = useMutation({
    mutationFn: (status: 'approved' | 'disabled') => api.patchAdminAIModel(model.id, status),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['admin-ai-models'] }),
        queryClient.invalidateQueries({ queryKey: ['admin-ai-providers'] }),
      ])
    },
  })
  const canApprove = model.is_available && model.has_active_pricing && model.blocking_reasons.length === 0
  return <article className={`admin-ai-model admin-ai-model--${model.status}`}>
    <span className="admin-ai-model__identity"><strong>{model.name}</strong><small>{model.provider_name} · {model.model_name}</small></span>
    <span className="admin-ai-model__status"><b>{MODEL_STATUS_LABELS[model.status]}</b><small>{model.is_available ? 'Seen in latest refresh' : 'Unavailable'}</small></span>
    <span><strong>{model.supported_reasoning_efforts.length ? model.supported_reasoning_efforts.join(' · ') : 'Provider default'}</strong><small>{model.capability_source || 'Capabilities not verified'}</small></span>
    <span><strong>{model.has_active_pricing ? 'Pricing ready' : 'Pricing required'}</strong><small>{model.has_active_pricing ? 'Exact active USD row' : 'Wildcard prices do not qualify'}</small></span>
    <div className="admin-ai-model__actions">{model.status !== 'approved' && <button type="button" disabled={mutation.isPending || !canApprove} title={!canApprove ? model.blocking_reasons.join('; ') || 'Availability and exact pricing are required' : undefined} onClick={() => mutation.mutate('approved')}>Approve</button>}{model.status !== 'disabled' && <button type="button" disabled={mutation.isPending} onClick={() => mutation.mutate('disabled')}>Disable</button>}</div>
    {model.blocking_reasons.length > 0 && <p>{model.blocking_reasons.join(' · ')}{!model.has_active_pricing && <> · <a href="#admin-data">Add exact pricing row</a></>}</p>}
    {mutation.isError && <p role="alert">{mutation.error.message}</p>}
  </article>
}

function OrchestrationOverrideRow({ override, models }: { override: AIOrchestrationOverride; models: AdminAIModel[] }) {
  const queryClient = useQueryClient()
  const draft = useAdminDraft()
  const [enabled, setEnabled] = useState(override.is_enabled)
  const [selectionId, setSelectionId] = useState(override.selection_id)
  const [depth, setDepth] = useState(override.reasoning_effort || '')
  const copy = ORCHESTRATION_ROLE_COPY[override.role_key]
  const availableModels = models.filter((model) => model.status === 'approved' && model.is_available && model.has_active_pricing && !model.blocking_reasons.length)
  const selectedModel = availableModels.find((model) => model.selection_id === selectionId)
  const depthOptions = selectedModel?.supported_reasoning_efforts || []
  const mutation = useMutation({
    mutationFn: () => api.putAdminAIOrchestrationOverride(override.role_key, {
      is_enabled: enabled,
      selection_id: enabled ? selectionId : '',
      reasoning_effort: enabled && depthOptions.length ? depth || selectedModel?.default_reasoning_effort || depthOptions[0] : null,
    }),
    onSuccess: async () => { draft.markClean(); await queryClient.invalidateQueries({ queryKey: ['admin-ai-orchestration-overrides'] }) },
  })
  const changeModel = (nextSelectionId: string) => {
    setSelectionId(nextSelectionId)
    const nextModel = availableModels.find((model) => model.selection_id === nextSelectionId)
    setDepth(nextModel?.default_reasoning_effort || nextModel?.supported_reasoning_efforts[0] || '')
  }

  return <article {...draft.draftProps} className={`admin-ai-orchestration__role${enabled ? ' is-overridden' : ''}`}>
    <header><span><strong>{copy.label}</strong><small>{copy.description}</small></span></header><p>{override.is_enabled ? "Dedicated model configured" : "Inherits the model and depth selected in chat"}</p><details className="admin-editor"><summary>Edit {copy.label}</summary><label className="admin-ai-orchestration__toggle"><input type="checkbox" aria-label={`Use a dedicated model for ${copy.label}`} checked={enabled} disabled={mutation.isPending} onChange={(event) => setEnabled(event.target.checked)} />Dedicated model</label>
    <p>{enabled ? 'This specialist overrides the chat selection for its own bounded step.' : 'Uses the Model and Depth selected in the chat.'}</p>
    <div className="admin-ai-orchestration__controls">
      <label>Model<select aria-label={`${copy.label} model`} value={selectionId} disabled={!enabled || mutation.isPending} onChange={(event) => changeModel(event.target.value)}><option value="">Choose an approved model</option>{availableModels.map((model) => <option key={model.selection_id} value={model.selection_id}>{model.provider_name} · {model.short_name}</option>)}</select></label>
      <label>Depth<select aria-label={`${copy.label} Depth`} value={depth} disabled={!enabled || mutation.isPending || !depthOptions.length} onChange={(event) => setDepth(event.target.value)}>{depthOptions.length ? depthOptions.map((value) => <option key={value} value={value}>{value}</option>) : <option value="">Fixed</option>}</select></label>
      <button type="button" className="primary-button" disabled={mutation.isPending || (enabled && !selectedModel)} onClick={() => mutation.mutate()}>{mutation.isPending ? 'Saving…' : `Save ${copy.label}`}</button>
    </div>
    </details>
    {mutation.isSuccess && <small className="admin-ai-orchestration__saved" role="status">Override saved.</small>}
    {mutation.isError && <small className="admin-ai-orchestration__error" role="alert">{mutation.error.message}</small>}
  </article>
}

export function AdminAIControlPlane({ page = 'all', onNavigate }: { page?: 'all' | 'providers' | 'models' | 'policy' | 'specialists' | 'usage' | 'runtime'; onNavigate?: (page: string) => void } = {}) {
  const draft = useAdminDraft()
  const show = (name: string) => page === 'all' || page === name
  const queryClient = useQueryClient()
  const [modelFilter, setModelFilter] = useAdminViewState('ai-model-filter', '')
  const [providerFilter, setProviderFilter] = useAdminViewState('ai-provider-filter', 'all')
  const [admissionFilter, setAdmissionFilter] = useAdminViewState<AdmissionFilter>('ai-admission-filter', 'active')
  const [showAllModels, setShowAllModels] = useAdminViewState('ai-model-expanded', false)
  const [usageDashboardOpen, setUsageDashboardOpen] = useState(false)
  const overview = useQuery({ queryKey: ['admin-ai-configuration'], queryFn: api.adminAIConfiguration, enabled: show('policy') || show('runtime'), refetchInterval: show('runtime') ? 30_000 : false })
  const providers = useQuery({ queryKey: ['admin-ai-providers'], queryFn: api.adminAIProviders, enabled: show('providers') })
  const models = useQuery({ queryKey: ['admin-ai-models'], queryFn: () => api.adminAIModels(), enabled: show('providers') || show('models') || show('specialists') })
  const overrides = useQuery({ queryKey: ['admin-ai-orchestration-overrides'], queryFn: api.adminAIOrchestrationOverrides, enabled: show('specialists') })
  const patchPolicy = useMutation({
    mutationFn: api.patchAdminAIConfiguration,
    onSuccess: async () => { draft.markClean(); await queryClient.invalidateQueries({ queryKey: ['admin-ai-configuration'] }) },
  })
  const providerRows = PROVIDERS.map((provider) => providers.data?.find((item) => item.provider === provider) || providerPlaceholder(provider))
  const catalogueModels = models.data || []
  const catalogueProviders = Array.from(new Map(catalogueModels.map((model) => [model.provider, model.provider_name])).entries())
    .sort(([, firstName], [, secondName]) => firstName.localeCompare(secondName))
  const normalizedModelFilter = modelFilter.trim().toLocaleLowerCase()
  const modelRows = catalogueModels.filter((model) => {
    const matchesModel = !normalizedModelFilter || [model.name, model.short_name, model.model_name]
      .some((value) => value.toLocaleLowerCase().includes(normalizedModelFilter))
    const matchesProvider = providerFilter === 'all' || model.provider === providerFilter
    const matchesAdmission = admissionFilter === 'all'
      || (admissionFilter === 'active' && (model.status === 'approved' || model.status === 'discovered'))
      || (admissionFilter === 'not-approved' && model.status !== 'approved')
      || model.status === admissionFilter
    return matchesModel && matchesProvider && matchesAdmission
  })
  const visibleModelRows = showAllModels ? modelRows : modelRows.slice(0, INITIAL_MODEL_COUNT)
  const hiddenModelCount = modelRows.length - visibleModelRows.length
  const resetModelExpansion = () => setShowAllModels(false)
  const costBudget = overview.data?.monitoring?.cost_budget
  const costWarning = costBudget && (costBudget.drift_detected || ['at_risk', 'warning', 'exceeded'].includes(costBudget.status))
  const costWarningLabel = costBudget?.drift_detected
    ? `Cost drift detected for ${costBudget.drift_providers?.join(', ') || 'an AI provider'}`
    : `${costBudget?.status.replace('_', ' ')}: ${costBudget?.percent_used?.toFixed(0) || 0}% of monthly budget`

  if (page === 'usage') return <AdminAIUsageDashboard embedded onClose={() => onNavigate?.('admin-ai/providers')} />
  return <section id="admin-ai-content" className="admin-ai" aria-label="Platform AI administration">
    {page === 'all' && <header><div><span>AI control plane</span><h2>Providers and approved models</h2></div><div className="admin-ai__header-actions"><small>Credentials are encrypted and write-only. Every model needs a current provider refresh, exact active pricing, and individual approval.</small><button className={costWarning ? 'has-warning' : ''} type="button" onClick={() => setUsageDashboardOpen(true)}>Usage &amp; costs{costWarning && <b aria-label={costWarningLabel}>{costBudget.drift_detected ? 'Cost drift' : costBudget.status === 'exceeded' ? 'Over budget' : `${costBudget.percent_used?.toFixed(0) || 0}%`}</b>}</button></div></header>}
    {(show('policy') || show('runtime')) && <AdminQueryState query={overview} label="AI configuration" />}
    {show('providers') && <AdminQueryState query={providers} label="Providers" />}
    {(show('models') || show('providers') || show('specialists')) && <AdminQueryState query={models} label="Models" />}
    {show('specialists') && <AdminQueryState query={overrides} label="Specialists" />}
    {show('policy') && overview.data && <form className="admin-ai-policy" {...draft.draftProps} onSubmit={(event) => {
      event.preventDefault()
      const data = new FormData(event.currentTarget)
      patchPolicy.mutate({
        is_enabled: data.get('is_enabled') === 'on',
        max_credit_budget: Number(data.get('max_credit_budget')),
        allow_file_uploads: data.get('allow_file_uploads') === 'on',
        system_instructions: String(data.get('system_instructions') || ''),
        organization_byok_enabled: data.get('organization_byok_enabled') === 'on',
        organization_byok_provider_types: ORGANIZATION_PROVIDERS.filter((provider) => data.get(`organization_provider_${provider.id}`) === 'on').map((provider) => provider.id),
        custom_ai_endpoints_enabled: data.get('custom_ai_endpoints_enabled') === 'on',
        organization_ai_allowed_hosts: String(data.get('organization_ai_allowed_hosts') || '').split(/[\n,]/).map((value) => value.trim()).filter(Boolean),
        organization_ai_allowed_cidrs: String(data.get('organization_ai_allowed_cidrs') || '').split(/[\n,]/).map((value) => value.trim()).filter(Boolean),
      })
    }}>
      <label className="admin-ai__toggle"><input name="is_enabled" type="checkbox" defaultChecked={overview.data.configuration.is_enabled} /> AI enabled platform-wide</label>
      <label>Maximum credits per run<input name="max_credit_budget" type="number" min={1} max={250} defaultValue={overview.data.configuration.max_credit_budget} /></label>
      <label className="admin-ai__toggle"><input name="allow_file_uploads" type="checkbox" defaultChecked={overview.data.configuration.allow_file_uploads} /> Allow AI context uploads</label>
      <label className="admin-ai__toggle"><input name="organization_byok_enabled" type="checkbox" defaultChecked={overview.data.configuration.organization_byok_enabled} /> Allow organisation-owned AI credentials</label>
      <fieldset><legend>Organisation BYOK providers</legend>{ORGANIZATION_PROVIDERS.map((provider) => <label key={provider.id}><input name={`organization_provider_${provider.id}`} type="checkbox" defaultChecked={overview.data.configuration.organization_byok_provider_types?.includes(provider.id)} />{provider.label}</label>)}</fieldset>
      <details className="admin-editor"><summary>Advanced endpoint policy</summary><div className="admin-editor__fields"><label className="admin-ai__toggle"><input name="custom_ai_endpoints_enabled" type="checkbox" defaultChecked={overview.data.configuration.custom_ai_endpoints_enabled} /> Allow custom endpoint URLs</label>
      <label>Private endpoint host allowlist<textarea name="organization_ai_allowed_hosts" rows={2} placeholder="One hostname per line" defaultValue={(overview.data.configuration.organization_ai_allowed_hosts || []).join('\n')} /></label>
      <label>Private endpoint CIDR allowlist<textarea name="organization_ai_allowed_cidrs" rows={2} placeholder="One CIDR per line" defaultValue={(overview.data.configuration.organization_ai_allowed_cidrs || []).join('\n')} /></label>
      </div></details>
      <label>Platform instructions<textarea name="system_instructions" rows={3} maxLength={20_000} defaultValue={overview.data.configuration.system_instructions} /></label>
      {patchPolicy.isSuccess && <p role="status">AI policy saved.</p>}{patchPolicy.isError && <p role="alert">{patchPolicy.error.message}</p>}
      <button className="primary-button" disabled={patchPolicy.isPending}>{patchPolicy.isPending ? 'Saving…' : 'Save AI policy'}</button>
    </form>}
    {show('providers') && providers.data && models.data && <section className="admin-ai-providers" aria-label="AI providers"><header><div><span>Provider credentials</span><h3>OpenAI and Anthropic</h3></div><small>Changing a credential never reveals or clears the existing key unless a replacement is supplied.</small></header><div>{providerRows.map((provider) => {
      const providerModels = (models.data || []).filter((model) => model.provider === provider.provider)
      return <ProviderCard key={provider.provider} configuration={provider} models={providerModels} />
    })}</div></section>}
    {show('models') && <section className="admin-ai-catalogue" aria-label="AI model catalogue">
      <header><div><span>Model admission</span><h3>Discovered model catalogue</h3></div></header>
      <p>Fetching discovers models but never makes them selectable. Resolve every blocker, then approve models individually.</p>
      <div className="admin-ai-catalogue__filters">
        <label>Model<input type="search" aria-label="Filter models" value={modelFilter} placeholder="Search model name or ID" onChange={(event) => { setModelFilter(event.target.value); resetModelExpansion() }} /></label>
        <label>Provider<select aria-label="Filter model provider" value={providerFilter} onChange={(event) => { setProviderFilter(event.target.value); resetModelExpansion() }}><option value="all">All providers</option>{catalogueProviders.map(([provider, providerName]) => <option key={provider} value={provider}>{providerName}</option>)}</select></label>
        <label>Admission status<select aria-label="Filter model admission status" value={admissionFilter} onChange={(event) => { setAdmissionFilter(event.target.value as AdmissionFilter); resetModelExpansion() }}><option value="active">Approved &amp; pending</option><option value="approved">Approved only</option><option value="discovered">Pending approval</option><option value="not-approved">Not approved</option><option value="disabled">Disabled only</option><option value="all">All statuses</option></select></label>
      </div>
      <div className="admin-ai-catalogue__summary" aria-live="polite"><span>Showing {visibleModelRows.length} of {modelRows.length} matching models</span>{admissionFilter === 'active' && <small>Disabled models are hidden by default</small>}</div>
      <div className="admin-ai-catalogue__models">{visibleModelRows.map((model) => <ModelRow key={model.id} model={model} />)}{!models.isLoading && !modelRows.length && <p>No models match these filters.</p>}</div>
      {modelRows.length > INITIAL_MODEL_COUNT && <div className="admin-ai-catalogue__expander"><button type="button" aria-expanded={showAllModels} onClick={() => setShowAllModels((current) => !current)}>{showAllModels ? 'Show less' : `Show ${hiddenModelCount} more`}</button></div>}
    </section>}
    {show('specialists') && <section className="admin-ai-orchestration" aria-label="AI orchestration model overrides">
      <header><div><span>Specialist orchestration</span><h3>Optional per-role Model and Depth</h3></div><small>Overrides are off by default. Without one, each step inherits the Model and single model-supported Depth selected in the chat.</small></header>
      <div>{(overrides.data || []).map((override) => <OrchestrationOverrideRow key={override.role_key} override={override} models={catalogueModels} />)}</div>
      {!overrides.isLoading && !overrides.data?.length && !overrides.isError && <p>No orchestration roles are available.</p>}
    </section>}
    {show('runtime') && overview.data && <section className="admin-ai-runtime" aria-label="AI runtime status"><article><small>Pending proposals</small><strong>{overview.data.pending_proposals}</strong></article><article><small>Active runs</small><strong>{(overview.data.runs.queued || 0) + (overview.data.runs.leased || 0) + (overview.data.runs.running || 0)}</strong></article><article><small>Workers online</small><strong>{overview.data.workers.length}</strong></article><article><small>Failed runs</small><strong>{overview.data.runs.failed || 0}</strong></article></section>}
    {usageDashboardOpen && <AdminAIUsageDashboard onClose={() => setUsageDashboardOpen(false)} />}
  </section>
}
