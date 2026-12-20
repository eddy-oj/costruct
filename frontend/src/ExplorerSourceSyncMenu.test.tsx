import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DefinitionSource } from './types'
import { ExplorerSourceSyncMenu } from './ExplorerSourceSyncMenu'

afterEach(cleanup)

const source = (id: string, name: string, overrides: Partial<DefinitionSource> = {}): DefinitionSource => ({
  id, project_id: 'project-1', name,
  endpoint_url: `https://${id}.example/api/v1/integrations/costruct/definition-library`,
  trusted_key_id: 'release-key', state: 'active', auto_sync: true,
  source_instance: `platform:${id}`, last_attempted_at: '2026-10-01T09:00:00Z',
  last_succeeded_at: '2026-10-01T09:00:00Z', last_snapshot_digest: `sha256:${'a'.repeat(64)}`,
  verification_state: 'verified', last_error: '', created_at: '', updated_at: '',
  ...overrides,
})

describe('ExplorerSourceSyncMenu', () => {
  it('keeps source actions in a compact header menu', () => {
    const onSyncSource = vi.fn()
    const onSyncAll = vi.fn()
    render(<ExplorerSourceSyncMenu
      sources={[source('one', 'Definition library'), source('two', 'Architecture catalogue')]}
      syncingSourceIds={new Set()}
      onSyncSource={onSyncSource}
      onSyncAll={onSyncAll}
      onManage={() => undefined}
    />)

    const trigger = screen.getByRole('button', { name: 'Synchronise connected sources' })
    expect(screen.queryByRole('dialog', { name: 'Connected sources' })).not.toBeInTheDocument()
    fireEvent.click(trigger)

    expect(screen.getByRole('dialog', { name: 'Connected sources' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Synchronise Definition library' }))
    expect(onSyncSource).toHaveBeenCalledWith(expect.objectContaining({ id: 'one' }))
    fireEvent.click(screen.getByRole('button', { name: 'Synchronise all' }))
    expect(onSyncAll).toHaveBeenCalledTimes(1)
  })

  it('shows source-specific progress and attention without replacing the icon with text', () => {
    render(<ExplorerSourceSyncMenu
      sources={[source('one', 'Definition library', { last_error: 'Feed unavailable' }), source('two', 'Second source')]}
      syncingSourceIds={new Set(['two'])}
      onSyncSource={() => undefined}
      onSyncAll={() => undefined}
      onManage={() => undefined}
    />)

    fireEvent.click(screen.getByRole('button', { name: 'Synchronise connected sources, attention required' }))
    expect(screen.getByText('Needs attention')).toBeVisible()
    expect(screen.getByText('Synchronising…')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Synchronise Second source' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Synchronise all' })).toBeDisabled()
  })

  it('closes on Escape and opens settings from the panel', () => {
    const onManage = vi.fn()
    render(<ExplorerSourceSyncMenu sources={[source('one', 'Definition library')]} syncingSourceIds={new Set()} onSyncSource={() => undefined} onSyncAll={() => undefined} onManage={onManage} />)

    const trigger = screen.getByRole('button', { name: 'Synchronise connected sources' })
    fireEvent.click(trigger)
    expect(screen.queryByRole('button', { name: 'Synchronise all' })).not.toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByRole('dialog', { name: 'Connected sources' })).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()

    fireEvent.click(trigger)
    fireEvent.click(screen.getByRole('button', { name: 'Manage connections' }))
    expect(onManage).toHaveBeenCalledTimes(1)
  })
})
