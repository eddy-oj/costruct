import { useEffect, useState, type FormEvent } from 'react'
import {
  api,
  type Organization,
  type OrganizationAIPolicy,
  type OrganizationAIProviderCatalogue,
  type OrganizationAIProviderConnection,
  type OrganizationAIProviderType,
} from './api'
import './OrganizationAIProvidersDialog.css'

const PROVIDERS: OrganizationAIProviderType[] = ['openai', 'anthropic', 'google_gemini', 'azure_openai', 'custom_openai_compatible']
const PROVIDER_COPY: Record<OrganizationAIProviderType, { name: string; description: string; endpoint: boolean; discovery: boolean }> = {
  openai: { name: 'OpenAI', description: 'Use your organisation OpenAI key through the Responses API.', endpoint: false, discovery: true },
  anthropic: { name: 'Anthropic', description: 'Use Claude through your organisation Anthropic account.', endpoint: false, discovery: true },
  google_gemini: { name: 'Google Gemini', description: 'Use Gemini Generate Content with structured JSON output.', endpoint: false, discovery: true },
  azure_openai: { name: 'Azure OpenAI', description: 'Use a deployment from your Azure OpenAI resource.', endpoint: true, discovery: false },
  custom_openai_compatible: { name: 'Custom endpoint', description: 'Use a strict OpenAI-compatible Chat Completions endpoint.', endpoint: true, discovery: true },
}

interface Props {
  organization: Organization
  aiPolicy: OrganizationAIPolicy
  onPolicyUpdated: (policy: OrganizationAIPolicy) => void
  onClose: () => void
}

function Help({ label, children }: { label: string; children: string }) {
  return <span className="organization-ai-providers__help"><button type="button" aria-label={`About ${label}`}>?</button><span role="tooltip"><strong>{label}</strong>{children}</span></span>
}

function ProviderCard({ organizationId, provider, connection, allowed, customAllowed, busy, setBusy, reload, reportError }: {
  organizationId: string
  provider: OrganizationAIProviderType
  connection?: OrganizationAIProviderConnection
  allowed: boolean
  customAllowed: boolean
  busy: boolean
  setBusy: (value: boolean) => void
  reload: (message?: string) => Promise<void>
  reportError: (message: string) => void
}) {
  const copy = PROVIDER_COPY[provider]
  const available = allowed && (provider !== 'custom_openai_compatible' || customAllowed)
  const run = async (action: () => Promise<unknown>, message: string) => {
    setBusy(true)
    reportError('')
    try { await action(); await reload(message) }
    catch (caught) { reportError((caught as Error).message) }
    finally { setBusy(false) }
  }
  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const apiKey = String(data.get('api_key') || '').trim()
    void run(() => api.putOrganizationAIProvider(organizationId, provider, {
      is_active: connection?.is_active || false,
      endpoint_url: String(data.get('endpoint_url') || ''),
      ...(apiKey ? { api_key: apiKey } : {}),
    }), `${copy.name} connection saved. Add or test a model before using it.`)
  }
  const addModel = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    void run(async () => {
      await api.createOrganizationAIModel(organizationId, provider, {
        model_id: String(data.get('model_id') || ''),
        display_name: String(data.get('display_name') || ''),
      })
      form.reset()
    }, 'Model added. Test it before enabling it.')
  }
  return <article className={`organization-ai-provider${connection?.is_active ? ' is-active' : ''}${!available ? ' is-disabled' : ''}`}>
    <header><span><strong>{copy.name}</strong><small>{copy.description}</small></span><b>{!available ? 'Blocked by platform' : connection?.last_test_status || 'Not connected'}</b></header>
    <form onSubmit={save}>
      <label><span>API key <Help label={`${copy.name} API key`}>{provider === 'custom_openai_compatible' ? 'Optional bearer key. It is encrypted and never shown again.' : 'Encrypted at rest and write-only. Leave blank later to keep the current key.'}</Help></span><input name="api_key" type="password" autoComplete="new-password" disabled={busy || !available} placeholder={connection?.credential_configured ? 'Leave blank to keep current key' : provider === 'custom_openai_compatible' ? 'Optional bearer key' : 'Paste API key'} /></label>
      {copy.endpoint && <label><span>Endpoint URL <Help label="Endpoint URL">Only public HTTP(S) endpoints allowed by the platform network policy can be contacted. Hosted production requires HTTPS.</Help></span><input name="endpoint_url" type="url" required defaultValue={connection?.endpoint_url || ''} disabled={busy || !available} placeholder={provider === 'azure_openai' ? 'https://resource.openai.azure.com' : 'https://llm.example.com'} /></label>}
      <button className="primary-button" disabled={busy || !available}>{connection ? 'Save connection' : 'Connect provider'}</button>
    </form>
    {connection && <>
      <div className="organization-ai-provider__actions">
        {copy.discovery && <button type="button" disabled={busy || !available || !connection.credential_configured && provider !== 'custom_openai_compatible'} onClick={() => void run(() => api.refreshOrganizationAIModels(organizationId, provider), 'Provider model list refreshed.')}>Discover models</button>}
        <button type="button" disabled={busy || !available || !connection.models.length} onClick={() => void run(() => api.testOrganizationAIProvider(organizationId, provider, connection.models.find((model) => model.is_default)?.model_name || connection.models[0]?.model_name), 'Structured-output connection test passed.')}>Test connection</button>
        <button type="button" className="danger" disabled={busy} onClick={() => { if (window.confirm(`Disconnect ${copy.name}? Existing conversations will require another model.`)) void run(() => api.deleteOrganizationAIProvider(organizationId, provider), `${copy.name} disconnected.`) }}>Disconnect</button>
      </div>
      <form className="organization-ai-provider__add-model" onSubmit={addModel}>
        <label>Model or deployment ID<input name="model_id" required maxLength={120} disabled={busy || !available} placeholder={provider === 'azure_openai' ? 'Your Azure deployment name' : 'Model ID'} /></label>
        <label>Display name<input name="display_name" maxLength={200} disabled={busy || !available} placeholder="Optional label" /></label>
        <button type="submit" disabled={busy || !available}>Add model</button>
      </form>
      <div className="organization-ai-provider__models">
        {connection.models.map((model) => <div key={model.id}><span><strong>{model.short_name}</strong><small>{model.model_name} · {model.last_test_status}</small></span><div><button type="button" disabled={busy || !available} onClick={() => void run(() => api.testOrganizationAIProvider(organizationId, provider, model.model_name), `${model.short_name} passed the structured-output test.`)}>Test</button><label><input type="checkbox" checked={model.is_enabled} disabled={busy || !available} onChange={(event) => void run(() => api.patchOrganizationAIModel(organizationId, provider, model.id, { is_enabled: event.target.checked }), event.target.checked ? `${model.short_name} enabled.` : `${model.short_name} disabled.`)} />Enabled</label><label><input type="radio" name={`${provider}-default`} checked={model.is_default} disabled={busy || !available || !model.is_enabled} onChange={() => void run(() => api.patchOrganizationAIModel(organizationId, provider, model.id, { is_default: true }), `${model.short_name} is now the organisation default.`)} />Default</label></div></div>)}
        {!connection.models.length && <p>No models yet. Discover models or add an exact model/deployment ID.</p>}
      </div>
    </>}
  </article>
}

export function OrganizationAIProvidersDialog({ organization, aiPolicy, onPolicyUpdated, onClose }: Props) {
  const [catalogue, setCatalogue] = useState<OrganizationAIProviderCatalogue | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const load = async (nextMessage = '') => {
    setError('')
    try {
      const value = await api.organizationAIProviders(organization.id)
      setCatalogue(value)
      onPolicyUpdated(value.organization_policy)
      if (nextMessage) setMessage(nextMessage)
    } catch (caught) { setError((caught as Error).message) }
  }
  useEffect(() => { void load() }, [organization.id])
  useEffect(() => {
    const close = (event: KeyboardEvent) => event.key === 'Escape' && !busy && onClose()
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [busy, onClose])
  const policy = catalogue?.organization_policy || aiPolicy
  const enabledModels = catalogue?.connections.flatMap((connection) => connection.is_active && connection.last_test_status === 'healthy'
    ? connection.models.filter((model) => model.is_enabled && model.last_test_status === 'healthy')
    : []) || []
  const saveSourcePolicy = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    setBusy(true); setError('')
    try {
      const updated = await api.patchOrganizationAIPolicy(organization.id, {
        ...policy,
        model_source_policy: String(data.get('model_source_policy')) as OrganizationAIPolicy['model_source_policy'],
        default_model_selection_id: String(data.get('default_model_selection_id') || ''),
      })
      onPolicyUpdated(updated)
      await load('AI model source policy saved.')
    } catch (caught) { setError((caught as Error).message) } finally { setBusy(false) }
  }
  return <div className="dialog-backdrop organization-ai-providers-backdrop" onMouseDown={(event) => event.target === event.currentTarget && !busy && onClose()}>
    <section className="organization-ai-providers" role="dialog" aria-modal="true" aria-labelledby="organization-ai-providers-title" aria-busy={busy}>
      <header><div><span>Organisation AI</span><h2 id="organization-ai-providers-title">AI provider connections</h2><p>Use organisation-owned credentials in every project, including your personal organisation.</p></div><button type="button" aria-label="Close AI provider connections" disabled={busy} onClick={onClose}>×</button></header>
      {error && <p className="organization-ai-providers__error" role="alert">{error}</p>}
      {message && !error && <p className="organization-ai-providers__message" role="status">{message}</p>}
      <div className="organization-ai-providers__body">
        {!catalogue?.policy.organization_byok_enabled && <p className="organization-ai-providers__notice">Organisation-provided AI is currently disabled by the platform administrator. Saved connections remain unavailable until the rollout gate is enabled.</p>}
        <form className="organization-ai-providers__source" onSubmit={saveSourcePolicy}>
          <header><span><strong>Model source</strong><small>Organisation keys are selected by default after the first model passes its test. Mixed mode must be enabled explicitly.</small></span><Help label="Billing source">Organisation-key usage is billed by the provider directly and does not deduct Costruct AI balance. A paid Costruct plan is still required.</Help></header>
          <label>Available models<select name="model_source_policy" defaultValue={policy.model_source_policy} disabled={busy || !enabledModels.length}><option value="platform_only">Costruct credit only</option><option value="organization_only">Organisation keys only</option><option value="mixed">Both sources</option></select></label>
          <label>Organisation default<select name="default_model_selection_id" defaultValue={policy.default_model_selection_id} disabled={busy || !enabledModels.length}><option value="">Choose a tested model</option>{enabledModels.map((model) => <option key={model.selection_id} value={model.selection_id}>{model.provider_name} · {model.short_name}</option>)}</select></label>
          <button className="primary-button" disabled={busy || !enabledModels.length}>Save model source</button>
        </form>
        <p className="organization-ai-providers__disclosure">Project prompts, selected context, and permitted uploads are sent directly to the chosen provider under your organisation account. Provider charges and data terms apply.</p>
        <div className="organization-ai-providers__grid">
          {PROVIDERS.map((provider) => <ProviderCard key={`${provider}:${catalogue?.connections.find((item) => item.provider === provider)?.updated_at || 'new'}`} organizationId={organization.id} provider={provider} connection={catalogue?.connections.find((item) => item.provider === provider)} allowed={Boolean(catalogue?.policy.organization_byok_enabled && catalogue.policy.allowed_provider_types.includes(provider))} customAllowed={Boolean(catalogue?.policy.custom_ai_endpoints_enabled)} busy={busy} setBusy={setBusy} reload={load} reportError={setError} />)}
        </div>
      </div>
    </section>
  </div>
}
