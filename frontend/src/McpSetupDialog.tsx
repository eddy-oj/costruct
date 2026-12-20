import { FormEvent, useEffect, useMemo, useState } from 'react'
import { api } from './api'
import { ChangeProposalCard } from './ChangeProposalCard'
import type { ChangeProposal, CreatedMCPToken, MCPToken } from './types'

const TOKEN_ENV = 'PROJECT_CANVAS_MCP_TOKEN'
const MCP_USER_AGENT = 'Mozilla/5.0 (compatible; Costruct MCP Client)'
const READ_CAPABILITIES = ['project.read', 'boards.read', 'objects.read', 'documents.read', 'proposals.read', 'roadmaps.read', 'architecture.read', 'bpmn.read', 'dbml.read', 'versions.read']
const PROPOSAL_CAPABILITIES = ['objects.propose', 'canvas.propose', 'boards.propose', 'documents.propose', 'roadmaps.propose', 'architecture.propose', 'bpmn.propose', 'dbml.propose', 'versions.propose']
const WRITE_CAPABILITIES = ['objects.write', 'canvas.write', 'boards.write']
const EXPLICIT_WRITE_CAPABILITIES = ['boards.presentation.write', 'documents.write', 'roadmaps.write', 'architecture.write', 'bpmn.write', 'dbml.write', 'versions.write']
const CAPABILITY_LABELS: Record<string, string> = {
  'project.read': 'Project context', 'boards.read': 'Board snapshots', 'objects.read': 'Model objects',
  'documents.read': 'Documentation', 'proposals.read': 'Proposal status', 'roadmaps.read': 'Managed roadmaps',
  'architecture.read': 'Managed architecture boards',
  'bpmn.read': 'Validate canonical BPMN', 'dbml.read': 'Read and validate canonical DBML', 'versions.read': 'Read version candidates',
  'objects.propose': 'Propose model objects', 'canvas.propose': 'Propose canvas changes', 'boards.propose': 'Propose boards',
  'documents.propose': 'Propose document publishing', 'roadmaps.propose': 'Propose roadmap sync',
  'architecture.propose': 'Propose architecture board sync',
  'bpmn.propose': 'Propose canonical BPMN imports', 'dbml.propose': 'Propose canonical DBML changes', 'versions.propose': 'Propose version candidates',
  'objects.write': 'Write model objects', 'canvas.write': 'Write canvas changes', 'boards.write': 'Create boards',
  'boards.presentation.write': 'Edit board name and layout',
  'documents.write': 'Publish documents directly', 'roadmaps.write': 'Sync roadmaps directly',
  'architecture.write': 'Sync architecture boards directly',
  'bpmn.write': 'Import canonical BPMN directly', 'dbml.write': 'Create and update canonical DBML directly', 'versions.write': 'Create version candidates directly',
}
const defaultsForAccess = (access: 'read' | 'propose' | 'write') => access === 'read'
  ? READ_CAPABILITIES
  : access === 'propose'
    ? [...READ_CAPABILITIES, ...PROPOSAL_CAPABILITIES]
    : [...READ_CAPABILITIES, ...WRITE_CAPABILITIES, 'documents.propose', 'roadmaps.propose', 'architecture.propose', 'bpmn.propose', 'dbml.propose', 'versions.propose']
const optionsForAccess = (access: 'read' | 'propose' | 'write') => access === 'read'
  ? READ_CAPABILITIES
  : access === 'propose'
    ? [...READ_CAPABILITIES, ...PROPOSAL_CAPABILITIES]
    : [...READ_CAPABILITIES, ...PROPOSAL_CAPABILITIES, ...WRITE_CAPABILITIES, ...EXPLICIT_WRITE_CAPABILITIES]

function localMcpOrigin() {
  if ((location.hostname === 'localhost' || location.hostname === '127.0.0.1') && location.port === '5173') {
    return `${location.protocol}//${location.hostname}:8010`
  }
  return location.origin
}

function CopyButton({ value, label = 'Copy' }: { value: string; label?: string }) {
  const [copied, setCopied] = useState(false)
  return <button type="button" onClick={async () => {
    await navigator.clipboard.writeText(value)
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1_500)
  }}>{copied ? 'Copied' : label}</button>
}

export function McpSetupDialog({ projectId, activeBoardId = '', activeBoardName = '', canWrite, canDirectWrite, onClose }: { projectId: string; activeBoardId?: string; activeBoardName?: string; canWrite: boolean; canDirectWrite: boolean; onClose: () => void }) {
  const [tokens, setTokens] = useState<MCPToken[]>([])
  const [proposals, setProposals] = useState<ChangeProposal[]>([])
  const [created, setCreated] = useState<CreatedMCPToken | null>(null)
  const [name, setName] = useState('Local AI assistant')
  const [accessLevel, setAccessLevel] = useState<'read' | 'propose' | 'write'>(canWrite ? 'propose' : 'read')
  const [expiryValue, setExpiryValue] = useState(24)
  const [expiryUnit, setExpiryUnit] = useState<'hours' | 'days'>('hours')
  const [capabilities, setCapabilities] = useState<string[]>(() => defaultsForAccess(canWrite ? 'propose' : 'read'))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [activeConfig, setActiveConfig] = useState<'vscode' | 'codex' | 'claude'>('vscode')
  const endpoint = `${localMcpOrigin()}/mcp/${projectId}/mcp`

  const configs = useMemo(() => ({
    vscode: JSON.stringify({
      inputs: [{ id: 'project-mcp-token', type: 'promptString', description: 'Project Canvas MCP token', password: true }],
      servers: { 'project-canvas': { type: 'http', url: endpoint, headers: { Authorization: 'Bearer ${input:project-mcp-token}', 'User-Agent': MCP_USER_AGENT } } },
    }, null, 2),
    codex: `[mcp_servers.project_canvas]\nurl = "${endpoint}"\nbearer_token_env_var = "${TOKEN_ENV}"\nhttp_headers = { "User-Agent" = "${MCP_USER_AGENT}" }\ndefault_tools_approval_mode = "writes"`,
    claude: JSON.stringify({
      mcpServers: { 'project-canvas': { type: 'http', url: endpoint, headers: { Authorization: `Bearer \${${TOKEN_ENV}}`, 'User-Agent': MCP_USER_AGENT } } },
    }, null, 2),
  }), [endpoint])

  const load = async () => {
    try {
      const [nextTokens, nextProposals] = await Promise.all([
        api.mcpTokens(projectId),
        canWrite ? api.changeProposals(projectId) : Promise.resolve([]),
      ])
      setTokens(nextTokens)
      setProposals(nextProposals)
    } catch (caught) {
      setError((caught as Error).message)
    }
  }

  useEffect(() => {
    void load()
    const timer = window.setInterval(() => void load(), 10_000)
    return () => window.clearInterval(timer)
  }, [projectId, canWrite])
  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => event.key === 'Escape' && !busy && onClose()
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [busy, onClose])

  const create = async (event: FormEvent) => {
    event.preventDefault()
    if (!name.trim()) return
    setBusy(true)
    setError('')
    try {
      const token = await api.createMcpToken(projectId, {
        name: name.trim(), access_level: accessLevel, capabilities,
        ...(expiryUnit === 'hours' ? { expires_in_hours: expiryValue } : { expires_in_days: expiryValue }),
      })
      setCreated(token)
      await load()
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const revoke = async (token: MCPToken) => {
    setBusy(true)
    setError('')
    try {
      await api.revokeMcpToken(projectId, token.id)
      if (created?.id === token.id) setCreated(null)
      await load()
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const decideProposal = async (proposal: ChangeProposal, decision: 'approve' | 'reject') => {
    setBusy(true)
    setError('')
    try {
      await api.decideChangeProposal(projectId, proposal.id, decision)
      await load()
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return <div className="dialog-backdrop mcp-setup-backdrop" onMouseDown={(event) => event.target === event.currentTarget && !busy && onClose()}>
    <section className="mcp-setup" role="dialog" aria-modal="true" aria-labelledby="mcp-setup-title">
      <header>
        <div><span>External AI access</span><h2 id="mcp-setup-title">Connect an MCP client</h2><p>Create a project-scoped credential, then connect VS Code, Codex, or Claude Code.</p></div>
        <button type="button" aria-label="Close MCP setup" onClick={onClose}>×</button>
      </header>

      <div className="mcp-setup__body">
        <section className="mcp-setup__create">
          <div><h3>1. Create a token</h3><p>The token is stored as a one-way hash and the secret is only shown once.</p></div>
          <form onSubmit={create}>
            <label>Token name<input aria-label="Token name" value={name} maxLength={100} onChange={(event) => setName(event.target.value)} /></label>
            <label>Access<select aria-label="Token access" value={accessLevel} onChange={(event) => { const access = event.target.value as 'read' | 'propose' | 'write'; setAccessLevel(access); setCapabilities(defaultsForAccess(access)) }}>
              <option value="read">Read only</option>
              <option value="propose" disabled={!canWrite}>Propose changes (review required)</option>
              <option value="write" disabled={!canDirectWrite}>Direct write (administrators only)</option>
            </select></label>
            <label className="mcp-expiry-field">Expires after<span>
              <input aria-label="Token expiry duration" type="number" min={1} max={expiryUnit === 'hours' ? 8760 : 365} value={expiryValue} onChange={(event) => setExpiryValue(Math.max(1, Math.min(expiryUnit === 'hours' ? 8760 : 365, Number(event.target.value) || 1)))} />
              <select aria-label="Token expiry unit" value={expiryUnit} onChange={(event) => {
                const unit = event.target.value as 'hours' | 'days'
                setExpiryUnit(unit)
                setExpiryValue((current) => Math.min(current, unit === 'hours' ? 8760 : 365))
              }}><option value="hours">Hours</option><option value="days">Days</option></select>
            </span></label>
            <fieldset className="mcp-capabilities"><legend>Capabilities</legend>{optionsForAccess(accessLevel).map((capability) => <label key={capability}><input type="checkbox" checked={capabilities.includes(capability)} onChange={(event) => setCapabilities((current) => event.target.checked ? [...current, capability] : current.filter((item) => item !== capability))} />{CAPABILITY_LABELS[capability]}</label>)}</fieldset>
            <button className="primary-button" disabled={busy || !name.trim()}>{busy ? 'Working…' : 'Create token'}</button>
          </form>
          {created && <div className="mcp-token-secret" role="status">
            <strong>Copy this token now — it cannot be shown again.</strong>
            <code>{created.raw_token}</code>
            <CopyButton value={created.raw_token} label="Copy token" />
          </div>}
          {error && <p className="mcp-setup__error" role="alert">{error}</p>}
        </section>

        <section className="mcp-setup__config">
          <div><h3>2. Configure your client</h3><p>These snippets contain no credential. VS Code prompts securely; Codex and Claude read <code>{TOKEN_ENV}</code>.</p></div>
          <div className="mcp-config-tabs" role="tablist" aria-label="MCP client configuration">
            {(['vscode', 'codex', 'claude'] as const).map((client) => <button key={client} type="button" role="tab" aria-selected={activeConfig === client} className={activeConfig === client ? 'active' : ''} onClick={() => setActiveConfig(client)}>{client === 'vscode' ? 'VS Code' : client === 'codex' ? 'Codex' : 'Claude Code'}</button>)}
          </div>
          <div className="mcp-config-path">{activeConfig === 'vscode' ? '.vscode/mcp.json' : activeConfig === 'codex' ? '~/.codex/config.toml' : '.mcp.json'}<CopyButton value={configs[activeConfig]} label="Copy config" /></div>
          <pre><code>{configs[activeConfig]}</code></pre>
          {activeConfig !== 'vscode' && <p className="mcp-env-hint">Before launching the client: <code>export {TOKEN_ENV}=&lt;the token copied above&gt;</code></p>}
          <div className="mcp-endpoint"><span>Server URL</span><code>{endpoint}</code><CopyButton value={endpoint} /></div>
        </section>

        <section className="mcp-setup__tokens">
          <div><h3>Active and previous tokens</h3><p>Revoke a credential immediately if a device or config is no longer trusted.</p></div>
          {!tokens.length && <p className="mcp-token-empty">No tokens created yet.</p>}
          {tokens.map((token) => <article key={token.id} className={!token.is_active ? 'revoked' : ''}>
            <span><strong>{token.name}</strong><small>{token.access_level === 'write' ? 'Direct write' : token.access_level === 'propose' ? 'Review required' : 'Read only'} · {token.capabilities.length} capabilities · {token.is_active ? `Expires ${token.expires_at ? new Date(token.expires_at).toLocaleString() : 'never'}` : 'Revoked'}</small></span>
            {token.is_active && <button type="button" disabled={busy} onClick={() => void revoke(token)}>Revoke</button>}
          </article>)}
        </section>

        {canWrite && <section className="mcp-setup__proposals">
          <div><h3>Change proposals</h3><p>Proposal tokens cannot alter the project until an administrator approves a request.</p></div>
          {!proposals.length && <p className="mcp-token-empty">No change proposals yet.</p>}
          {proposals.map((proposal) => <article key={proposal.id} className={`mcp-proposal mcp-proposal--${proposal.status}`}>
            <ChangeProposalCard proposal={proposal} activeBoardId={activeBoardId} activeBoardName={activeBoardName} ariaLabel={`Review ${proposal.summary}`} detailsLabel="Reviewable change details" />
            {proposal.status === 'pending' && canDirectWrite && <footer><button className="mcp-proposal__reject" type="button" disabled={busy} onClick={() => void decideProposal(proposal, 'reject')}>Reject</button><button className="mcp-proposal__approve" type="button" disabled={busy} onClick={() => void decideProposal(proposal, 'approve')}>Approve and apply</button></footer>}
          </article>)}
        </section>}

      </div>
    </section>
  </div>
}
