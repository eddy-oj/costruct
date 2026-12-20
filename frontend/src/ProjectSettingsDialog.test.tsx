import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DefinitionSource } from './types'
import { ProjectSettingsDialog } from './ProjectSettingsDialog'

afterEach(cleanup)

const sharedProps = {
  initialTab: 'extensions' as const,
  loadingSources: false,
  canManageExtensions: true,
  canSyncExtensions: true,
  syncingSourceIds: new Set<string>(),
  flowAnimation: { speed: 'normal', style: 'dots', dotSpacing: 20 } as const,
  onFlowAnimationChange: vi.fn(),
  timelineAppearance: { showOutlineNumbers: true },
  onTimelineAppearanceChange: vi.fn(),
  connectorSnapping: { orthogonal: true },
  onConnectorSnappingChange: vi.fn(),
  onSyncSource: vi.fn(async () => {}),
  onDisconnectDefinitionLibrary: vi.fn(async () => {}),
  onClose: vi.fn(),
}

const source: DefinitionSource = {
  id: 'source-1', project_id: 'project-1', name: 'Definition library',
  endpoint_url: 'https://library.example/api/v1/integrations/costruct/definition-library',
  trusted_key_id: 'release-key', state: 'active', auto_sync: true,
  source_instance: 'platform:library', last_attempted_at: '2026-10-01T09:00:00Z',
  last_succeeded_at: '2026-10-01T09:00:00Z', last_snapshot_digest: `sha256:${'a'.repeat(64)}`,
  verification_state: 'verified', last_error: '', created_at: '', updated_at: '',
}

describe('ProjectSettingsDialog definition library extension', () => {
  it('keeps the definition library off by default and collects the signed feed settings explicitly', async () => {
    const onConnectDefinitionLibrary = vi.fn(async () => {})
    render(<ProjectSettingsDialog {...sharedProps} sources={[]} onConnectDefinitionLibrary={onConnectDefinitionLibrary} />)

    expect(screen.getByText('Off')).toBeVisible()
    expect(screen.getByText(/No definition-library items are shown/)).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Set up a definition library' }))
    fireEvent.change(screen.getByRole('textbox', { name: /Definition feed URL/ }), { target: { value: source.endpoint_url } })
    fireEvent.change(screen.getByLabelText('Trusted key ID'), { target: { value: 'release-key' } })
    fireEvent.change(screen.getByRole('textbox', { name: /Signing public key/ }), { target: { value: 'A'.repeat(43) } })
    fireEvent.click(screen.getByRole('button', { name: 'Connect and synchronise source' }))

    await waitFor(() => expect(onConnectDefinitionLibrary).toHaveBeenCalledWith(expect.objectContaining({
      name: 'Definition library',
      endpoint_url: source.endpoint_url,
      trusted_key_id: 'release-key',
      trusted_public_key: 'A'.repeat(43),
      auto_sync: true,
    }), undefined))
  })

  it('shows clearly named sync and disconnect controls only for a connected project', () => {
    render(<ProjectSettingsDialog {...sharedProps} sources={[source]} onConnectDefinitionLibrary={vi.fn(async () => {})} />)

    expect(screen.getByText('Connected')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Synchronise Definition library' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Disconnect Definition library' })).toBeVisible()
    expect(screen.getByText('Service Catalogue and role folders are available')).toBeVisible()
  })

  it('does not claim Model Explorer availability before the first verified snapshot', () => {
    render(<ProjectSettingsDialog {...sharedProps} sources={[{
      ...source,
      last_succeeded_at: null,
      last_snapshot_digest: null,
      verification_state: 'cannot_verify',
    }]} onConnectDefinitionLibrary={vi.fn(async () => {})} />)

    expect(screen.getByText('Needs verification')).toBeVisible()
    expect(screen.getByText('Available after the first verified definition-library snapshot')).toBeVisible()
    expect(screen.queryByText('Service Catalogue and role folders are available')).not.toBeInTheDocument()
  })

  it('explains editor authority instead of offering sync to a viewer', () => {
    render(<ProjectSettingsDialog {...sharedProps} canManageExtensions={false} canSyncExtensions={false} sources={[source]} onConnectDefinitionLibrary={vi.fn(async () => {})} />)

    expect(screen.queryByRole('button', { name: 'Synchronise Definition library' })).not.toBeInTheDocument()
    expect(screen.getByText('A project editor can synchronise this source.')).toBeVisible()
  })

  it('renders independent controls for multiple active sources', () => {
    const onSyncSource = vi.fn(async () => {})
    const second = { ...source, id: 'source-2', name: 'Architecture catalogue', endpoint_url: 'https://architecture.example/api/v1/integrations/costruct/definition-library' }
    render(<ProjectSettingsDialog {...sharedProps} sources={[source, second]} onConnectDefinitionLibrary={vi.fn(async () => {})} onSyncSource={onSyncSource} syncingSourceIds={new Set(['source-2'])} />)

    expect(screen.getByText('2 connected')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Synchronise Definition library' }))
    expect(onSyncSource).toHaveBeenCalledWith(source)
    expect(screen.getByRole('button', { name: 'Synchronising Architecture catalogue…' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Add definition library' })).toBeVisible()
  })

  it('reconnects the selected retired source without changing its name', async () => {
    const onConnectDefinitionLibrary = vi.fn(async () => {})
    const retired = { ...source, state: 'retired' as const }
    render(<ProjectSettingsDialog {...sharedProps} sources={[retired]} onConnectDefinitionLibrary={onConnectDefinitionLibrary} />)

    fireEvent.click(screen.getByRole('button', { name: 'Reconnect Definition library' }))
    fireEvent.change(screen.getByRole('textbox', { name: /Signing public key/ }), { target: { value: 'B'.repeat(43) } })
    fireEvent.click(screen.getByRole('button', { name: 'Reconnect and synchronise Definition library' }))

    await waitFor(() => expect(onConnectDefinitionLibrary).toHaveBeenCalledWith(expect.objectContaining({ name: 'Definition library' }), 'source-1'))
  })

  it('returns focus to Disconnect Definition library when disconnection fails', async () => {
    const onDisconnectDefinitionLibrary = vi.fn(async () => { throw new Error('The connection could not be removed.') })
    render(<ProjectSettingsDialog {...sharedProps} sources={[source]} onConnectDefinitionLibrary={vi.fn(async () => {})} onDisconnectDefinitionLibrary={onDisconnectDefinitionLibrary} />)

    fireEvent.click(screen.getByRole('button', { name: 'Disconnect Definition library' }))
    fireEvent.click(screen.getByRole('group', { name: 'Disconnect Definition library?' }).getElementsByTagName('button')[1])

    await waitFor(() => expect(screen.getByRole('button', { name: 'Disconnect Definition library' })).toHaveFocus())
    expect(screen.getByRole('alert')).toHaveTextContent('The connection could not be removed.')
  })
})
