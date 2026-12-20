import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import type { DefinitionSource } from './types'
import { ThemeController } from './theme/ThemeController'
import type { FlowAnimationPreferences } from './canvas/flowAnimationPreferences'
import type { TimelineAppearancePreferences } from './timeline/appearancePreferences'
import type { ConnectorSnappingPreferences } from './canvas/connectorSnapping'
import './ProjectSettingsDialog.css'

export interface DefinitionLibraryConnectionValues {
  name: string
  endpoint_url: string
  bearer_token: string
  trusted_key_id: string
  trusted_public_key: string
  auto_sync: boolean
}

interface Props {
  initialTab?: 'appearance' | 'extensions'
  sources: DefinitionSource[]
  loadingSources: boolean
  canManageExtensions: boolean
  canSyncExtensions: boolean
  syncingSourceIds: ReadonlySet<string>
  flowAnimation: FlowAnimationPreferences
  onFlowAnimationChange: (preferences: FlowAnimationPreferences) => void
  timelineAppearance: TimelineAppearancePreferences
  onTimelineAppearanceChange: (preferences: TimelineAppearancePreferences) => void
  connectorSnapping: ConnectorSnappingPreferences
  onConnectorSnappingChange: (preferences: ConnectorSnappingPreferences) => void
  onOpenProjectColourDefaults?: () => void
  onConnectDefinitionLibrary: (values: DefinitionLibraryConnectionValues, retiredSourceId?: string) => Promise<void>
  onSyncSource: (source: DefinitionSource) => Promise<void>
  onDisconnectDefinitionLibrary: (source: DefinitionSource) => Promise<void>
  onClose: () => void
}

const formatTime = (value: string | null) => {
  if (!value) return 'Not yet verified'
  const date = new Date(value)
  return Number.isNaN(date.valueOf()) ? 'Not yet verified' : date.toLocaleString()
}

export function ProjectSettingsDialog({
  initialTab = 'appearance', sources, loadingSources, canManageExtensions, canSyncExtensions, syncingSourceIds,
  flowAnimation, onFlowAnimationChange, timelineAppearance, onTimelineAppearanceChange,
  connectorSnapping, onConnectorSnappingChange, onOpenProjectColourDefaults, onConnectDefinitionLibrary, onSyncSource,
  onDisconnectDefinitionLibrary, onClose,
}: Props) {
  const [tab, setTab] = useState<'appearance' | 'extensions'>(initialTab)
  const [configuringSourceId, setConfiguringSourceId] = useState<'new' | string | null>(null)
  const [saving, setSaving] = useState(false)
  const [disconnectingSourceId, setDisconnectingSourceId] = useState<string | null>(null)
  const [confirmingDisconnectSourceId, setConfirmingDisconnectSourceId] = useState<string | null>(null)
  const [disconnectFocusTarget, setDisconnectFocusTarget] = useState<{ kind: 'disconnect' | 'reconnect'; sourceId: string } | null>(null)
  const [error, setError] = useState('')
  const dialogRef = useRef<HTMLElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)
  const disconnectButtonRefs = useRef(new Map<string, HTMLButtonElement>())
  const reconnectButtonRefs = useRef(new Map<string, HTMLButtonElement>())
  const cancelDisconnectRefs = useRef(new Map<string, HTMLButtonElement>())
  const setupFirstFieldRef = useRef<HTMLInputElement>(null)
  const activeSources = sources.filter((source) => source.state === 'active')
  const retiredSources = sources.filter((source) => source.state === 'retired')
  const configuringSource = configuringSourceId && configuringSourceId !== 'new'
    ? retiredSources.find((source) => source.id === configuringSourceId)
    : undefined

  useEffect(() => { closeRef.current?.focus() }, [])
  useEffect(() => { if (configuringSourceId) setupFirstFieldRef.current?.focus() }, [configuringSourceId])
  useEffect(() => { if (confirmingDisconnectSourceId) cancelDisconnectRefs.current.get(confirmingDisconnectSourceId)?.focus() }, [confirmingDisconnectSourceId])
  useEffect(() => {
    if (!disconnectFocusTarget || confirmingDisconnectSourceId || disconnectingSourceId) return
    const target = disconnectFocusTarget.kind === 'reconnect'
      ? reconnectButtonRefs.current.get(disconnectFocusTarget.sourceId)
      : disconnectButtonRefs.current.get(disconnectFocusTarget.sourceId)
    if (!target) return
    window.requestAnimationFrame(() => target.focus())
    setDisconnectFocusTarget(null)
  }, [confirmingDisconnectSourceId, disconnectFocusTarget, disconnectingSourceId, sources])
  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && confirmingDisconnectSourceId) {
        event.preventDefault()
        const sourceId = confirmingDisconnectSourceId
        setConfirmingDisconnectSourceId(null)
        window.requestAnimationFrame(() => disconnectButtonRefs.current.get(sourceId)?.focus())
        return
      }
      if (event.key === 'Escape' && !saving && !disconnectingSourceId && !document.querySelector('.react-dialog[aria-modal="true"]')) onClose()
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [confirmingDisconnectSourceId, disconnectingSourceId, onClose, saving])

  const trapFocus = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.key !== 'Tab') return
    const controls = [...(dialogRef.current?.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), textarea:not(:disabled), select:not(:disabled), [href], [tabindex]:not([tabindex="-1"])') || [])]
      .filter((control) => control.getClientRects().length > 0)
    if (!controls.length) return
    const first = controls[0]
    const last = controls[controls.length - 1]
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
  }

  const connect = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    setSaving(true)
    setError('')
    try {
      await onConnectDefinitionLibrary({
        name: configuringSource?.name || String(data.get('name') || '').trim(),
        endpoint_url: String(data.get('endpoint_url') || '').trim(),
        bearer_token: String(data.get('bearer_token') || ''),
        trusted_key_id: String(data.get('trusted_key_id') || '').trim(),
        trusted_public_key: String(data.get('trusted_public_key') || '').trim(),
        auto_sync: data.get('auto_sync') === 'on',
      }, configuringSource?.id)
      setConfiguringSourceId(null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Costruct could not connect to the definition library.')
    } finally { setSaving(false) }
  }

  const disconnect = async (source: DefinitionSource) => {
    setDisconnectingSourceId(source.id)
    setError('')
    let focusTarget: 'disconnect' | 'reconnect' = 'reconnect'
    try { await onDisconnectDefinitionLibrary(source) }
    catch (reason) {
      focusTarget = 'disconnect'
      setError(reason instanceof Error ? reason.message : 'Costruct could not disconnect the definition library.')
    } finally {
      setDisconnectingSourceId(null)
      setConfirmingDisconnectSourceId(null)
      setDisconnectFocusTarget({ kind: focusTarget, sourceId: source.id })
    }
  }

  return <div className="project-settings-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !saving && !disconnectingSourceId && !confirmingDisconnectSourceId) onClose() }}>
    <section ref={dialogRef} className="project-settings-dialog" role="dialog" aria-modal="true" aria-labelledby="project-settings-title" aria-describedby="project-settings-description" onKeyDown={trapFocus}>
      <header>
        <div><span>Project editor</span><h2 id="project-settings-title">Settings</h2><p id="project-settings-description">Choose how this project looks and which specialist catalogues it can use.</p></div>
        <button ref={closeRef} type="button" aria-label="Close settings" onClick={onClose}>×</button>
      </header>
      <div className="project-settings-dialog__layout">
        <nav aria-label="Settings sections">
          <button type="button" aria-current={tab === 'appearance' ? 'page' : undefined} onClick={() => setTab('appearance')}><span aria-hidden="true">◐</span><span><strong>Appearance</strong><small>Theme and canvas display</small></span></button>
          <button type="button" aria-current={tab === 'extensions' ? 'page' : undefined} onClick={() => setTab('extensions')}><span aria-hidden="true">◇</span><span><strong>Extensions</strong><small>Project-specific connections</small></span></button>
        </nav>
        <main>
          {tab === 'appearance' && <div className="project-settings-dialog__appearance">
            <ThemeController
              placement="settings"
              flowAnimation={flowAnimation}
              onFlowAnimationChange={onFlowAnimationChange}
              timelineAppearance={timelineAppearance}
              onTimelineAppearanceChange={onTimelineAppearanceChange}
              connectorSnapping={connectorSnapping}
              onConnectorSnappingChange={onConnectorSnappingChange}
              onOpenProjectColourDefaults={onOpenProjectColourDefaults}
            />
          </div>}
          {tab === 'extensions' && <section className="project-settings-extensions" aria-labelledby="project-settings-extensions-title">
            <header><span>Optional project tools</span><h3 id="project-settings-extensions-title">Extensions</h3><p>Extensions are off by default. Enable only the connections this project needs.</p></header>
            <article className={`project-extension-card${activeSources.length ? ' is-connected' : ''}`}>
              <div className="project-extension-card__mark" aria-hidden="true">E</div>
              <div className="project-extension-card__body">
                <header><div><h4>Definition library catalogues</h4><p>Connect one or more definition-library feeds and make their Service Catalogue, business roles and application roles available as reusable Model Explorer items.</p></div><span className={`project-extension-status project-extension-status--${activeSources.some((source) => source.verification_state !== 'verified') ? 'cannot_verify' : activeSources.length ? 'verified' : 'off'}`}>{activeSources.length ? `${activeSources.length} connected` : 'Off'}</span></header>
                {loadingSources && <p role="status">Checking this project’s definition-library connections…</p>}
                {!loadingSources && activeSources.length > 0 && <div className="project-extension-source-list">
                  {activeSources.map((source) => {
                    const syncing = syncingSourceIds.has(source.id)
                    const disconnecting = disconnectingSourceId === source.id
                    const confirmingDisconnect = confirmingDisconnectSourceId === source.id
                    return <section className="project-extension-source" aria-labelledby={`project-extension-source-${source.id}`} key={source.id}>
                      <header><div><h5 id={`project-extension-source-${source.id}`}>{source.name}</h5><small>{source.endpoint_url}</small></div><span className={`project-extension-status project-extension-status--${source.verification_state}`}>{source.verification_state === 'verified' ? 'Connected' : 'Needs verification'}</span></header>
                      <div className="project-extension-details">
                        <dl><div><dt>Last attempt</dt><dd>{formatTime(source.last_attempted_at)}</dd></div><div><dt>Last verified</dt><dd>{formatTime(source.last_succeeded_at)}</dd></div><div><dt>Model Explorer</dt><dd>{source.last_succeeded_at ? 'Service Catalogue and role folders are available' : 'Available after the first verified definition-library snapshot'}</dd></div></dl>
                        {source.last_error && <div className="project-extension-warning" role="status"><strong>{source.name} could not be verified</strong><p>{source.last_error}</p><small>Check this connection, then synchronise it again. Existing linked nodes keep their last verified snapshot.</small></div>}
                        {!confirmingDisconnect && <div className="project-extension-actions">{canSyncExtensions && <button className="primary" type="button" disabled={syncing} onClick={() => void onSyncSource(source)}>{syncing ? `Synchronising ${source.name}…` : `Synchronise ${source.name}`}</button>}{canManageExtensions && <button ref={(element) => { if (element) disconnectButtonRefs.current.set(source.id, element); else disconnectButtonRefs.current.delete(source.id) }} type="button" disabled={disconnecting} onClick={() => setConfirmingDisconnectSourceId(source.id)}>Disconnect {source.name}</button>}</div>}
                        {confirmingDisconnect && <section className="project-extension-disconnect" role="group" aria-labelledby={`project-extension-disconnect-title-${source.id}`}><h5 id={`project-extension-disconnect-title-${source.id}`}>Disconnect {source.name}?</h5><p>Existing canvas nodes and their last verified snapshots will remain. Items from this source will not be available for new placement until it reconnects.</p><div className="project-extension-actions"><button ref={(element) => { if (element) cancelDisconnectRefs.current.set(source.id, element); else cancelDisconnectRefs.current.delete(source.id) }} type="button" onClick={() => { setConfirmingDisconnectSourceId(null); window.requestAnimationFrame(() => disconnectButtonRefs.current.get(source.id)?.focus()) }}>Keep connected</button><button className="danger" type="button" disabled={disconnecting} onClick={() => void disconnect(source)}>{disconnecting ? 'Disconnecting…' : `Disconnect ${source.name}`}</button></div></section>}
                        {!canSyncExtensions && <small>A project editor can synchronise this source.</small>}
                      </div>
                    </section>
                  })}
                </div>}
                {!loadingSources && !activeSources.length && !configuringSourceId && <div className="project-extension-off"><p>No definition-library items are shown in this project’s Model Explorer.</p>{!canManageExtensions && <small>A project administrator can enable this extension.</small>}</div>}
                {!loadingSources && retiredSources.length > 0 && !configuringSourceId && <section className="project-extension-retired"><strong>Disconnected sources</strong>{retiredSources.map((source) => <div key={source.id}><span>{source.name}</span>{canManageExtensions && <button ref={(element) => { if (element) reconnectButtonRefs.current.set(source.id, element); else reconnectButtonRefs.current.delete(source.id) }} type="button" aria-label={`Reconnect ${source.name}`} onClick={() => { setError(''); setConfiguringSourceId(source.id) }}>Reconnect</button>}</div>)}</section>}
                {!loadingSources && canManageExtensions && !configuringSourceId && <div className="project-extension-add-source"><button className="primary" type="button" onClick={() => { setError(''); setConfiguringSourceId('new') }}>{activeSources.length || retiredSources.length ? 'Add definition library' : 'Set up a definition library'}</button></div>}
                {!loadingSources && configuringSourceId && <form className="project-extension-form" onSubmit={connect}>
                  {configuringSource ? <p>Reconnect <strong>{configuringSource.name}</strong> with its current or updated connection details.</p> : <label><span>Connection name</span><input name="name" required maxLength={200} defaultValue={activeSources.length || retiredSources.length ? '' : 'Definition library'} placeholder="For example, Enterprise catalogue" /></label>}
                  <label><span>Definition feed URL</span><input ref={setupFirstFieldRef} name="endpoint_url" type="url" required defaultValue={configuringSource?.endpoint_url || ''} placeholder="https://library.example/api/v1/integrations/costruct/definition-library" /><small>Use the definition-library URL provided by your definition-library administrator.</small></label>
                  <div className="project-extension-form__pair"><label><span>Trusted key ID</span><input name="trusted_key_id" required defaultValue={configuringSource?.trusted_key_id || ''} /></label><label><span>Access token <i>optional</i></span><input name="bearer_token" type="password" autoComplete="new-password" /></label></div>
                  <label><span>Signing public key</span><textarea name="trusted_public_key" required rows={3} spellCheck={false} /><small>Costruct verifies every complete snapshot before changing the projected catalogue.</small></label>
                  <label className="project-extension-checkbox"><input name="auto_sync" type="checkbox" defaultChecked={configuringSource?.auto_sync ?? true} /><span><strong>Check this source when the Model Explorer opens</strong><small>You can still synchronise it manually at any time.</small></span></label>
                  {error && <p className="project-extension-error" role="alert">{error}</p>}
                  <div className="project-extension-actions"><button type="button" onClick={() => { setConfiguringSourceId(null); setError('') }}>Cancel</button><button className="primary" type="submit" disabled={saving}>{saving ? 'Connecting…' : configuringSource ? `Reconnect and synchronise ${configuringSource.name}` : 'Connect and synchronise source'}</button></div>
                </form>}
                {error && !configuringSourceId && <p className="project-extension-error" role="alert">{error}</p>}
              </div>
            </article>
            <p className="project-settings-extensions__note">Disconnecting keeps existing canvas nodes and their last verified snapshots. It removes definition-library catalogue items from new placement until you reconnect.</p>
          </section>}
        </main>
      </div>
    </section>
  </div>
}
