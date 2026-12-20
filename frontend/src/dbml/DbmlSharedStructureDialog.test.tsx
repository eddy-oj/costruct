import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { DbmlSharedStructureDialog } from './DbmlSharedStructureDialog'
import type { SharedStructureAudit } from './sharedStructure'

const setupPreview = vi.fn()
const setupApply = vi.fn()
vi.mock('../api', () => ({ api: { modelObjects: async () => [
  { id: 'platform', object_type: 'dbmlDatabase', name: 'Platform' },
  { id: 'msp', object_type: 'dbmlDatabase', name: 'MSP' },
  { id: 'cell', object_type: 'dbmlDatabase', name: 'Client Cell' },
  { id: 'source', object_type: 'dbmlTable', name: 'reference.party', dbml_database_model_object_id: 'platform' },
  { id: 'msp-party', object_type: 'dbmlTable', name: 'reference.party', dbml_database_model_object_id: 'msp' },
  { id: 'cell-party', object_type: 'dbmlTable', name: 'reference.party', dbml_database_model_object_id: 'cell' },
] } }))
vi.mock('./sharedStructureApi', () => ({ sharedStructureApi: {
  setupPreview: (...args: unknown[]) => setupPreview(...args),
  setupApply: (...args: unknown[]) => setupApply(...args),
} }))
afterEach(() => { cleanup(); setupPreview.mockReset(); setupApply.mockReset() })

it('shows plain-language status and keeps exact drift and revisions in a disclosure', async () => {
  const audit: SharedStructureAudit = { projectId: 'project', contracts: [{
    contractId: 'contract', revision: 3,
    source: { tableId: 'source', name: 'reference.party', databaseId: 'platform', boardRevision: 8, databaseRevision: 4 },
    sourceDataRole: 'authoritative',
    members: [{ tableId: 'target', name: 'client.party', databaseId: 'cell', mode: 'independent',
      dataRole: 'read_only_copy', status: 'drift', boardRevision: 12, databaseRevision: 5,
      differences: [{ path: 'columns.label', source: { type: 'varchar' }, target: { type: 'text' } }] }],
  }] }
  render(<DbmlSharedStructureDialog projectId="project" tableId="target" tableName="client.party" canEdit={false} audit={audit} onRefresh={async () => audit} onClose={() => undefined} />)
  expect(screen.getByText('Different')).toBeVisible()
  expect(screen.getByText('Compare only')).toBeVisible()
  expect(screen.getByText('Read-only copy')).toBeVisible()
  const details = screen.getByText('Field differences and checked revisions').closest('details')!
  expect(details.open).toBe(false)
  fireEvent.click(within(details).getByText('Field differences and checked revisions'))
  expect(details.open).toBe(true)
  expect(within(details).getByText('columns.label')).toBeVisible()
  expect(within(details).getByText(/board revision 12, database revision 5/)).toBeVisible()
})

it('selects multiple tables across models and reviews changes before any apply', async () => {
  const audit: SharedStructureAudit = { projectId: 'project', contracts: [] }
  const appliedAudit: SharedStructureAudit = { projectId: 'project', contracts: [{
    contractId: 'contract', revision: 1,
    source: { tableId: 'source', name: 'reference.party', databaseId: 'platform', boardRevision: 3, databaseRevision: 2 },
    sourceDataRole: 'unspecified', members: [],
  }] }
  const onApplied = vi.fn().mockResolvedValue(undefined)
  const onRefresh = vi.fn().mockResolvedValue(appliedAudit)
  setupPreview.mockResolvedValue({ contractId: null, contractRevision: null,
    source: { tableId: 'source', name: 'reference.party', databaseId: 'platform', boardRevision: 2, databaseRevision: 1 },
    checkedDatabases: { one: { board_revision: 2, database_revision: 1 } }, affectedDatabases: ['msp'],
    targets: [{ key: 'msp-party', tableId: 'msp-party', name: 'reference.party', databaseId: 'msp', mode: 'enforced', dataRole: 'unspecified', status: 'different', differences: [{ path: 'columns.name', source: 'varchar', target: 'text' }], willChange: true, isCopy: false, boardRevision: 2, databaseRevision: 1 },
      { key: 'cell-party', tableId: 'cell-party', name: 'reference.party', databaseId: 'cell', mode: 'independent', dataRole: 'unspecified', status: 'in_sync', differences: [], willChange: false, isCopy: false, boardRevision: 2, databaseRevision: 1 }] })
  setupApply.mockResolvedValue({ applied: true })
  render(<DbmlSharedStructureDialog projectId="project" tableId="source" tableName="reference.party" canEdit audit={audit} onRefresh={onRefresh} onApplied={onApplied} onClose={() => undefined} />)
  await screen.findByRole('heading', { name: 'MSP' })
  const boxes = screen.getAllByRole('checkbox')
  fireEvent.click(boxes[0]); fireEvent.click(boxes[1])
  fireEvent.change(screen.getByLabelText('Construction for target 1'), { target: { value: 'enforced' } })
  fireEvent.click(screen.getByRole('button', { name: 'Review changes' }))
  await waitFor(() => expect(setupPreview).toHaveBeenCalledOnce())
  expect(setupPreview.mock.calls[0][1].targets).toEqual([
    { table_id: 'msp-party', mode: 'enforced', data_role: 'unspecified' },
    { table_id: 'cell-party', mode: 'independent', data_role: 'unspecified' },
  ])
  expect(await screen.findByText('Review before applying')).toBeVisible()
  expect(screen.getByText(/Databases to save:/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Apply shared structure' }))
  await waitFor(() => expect(setupApply).toHaveBeenCalledOnce())
  expect(onApplied).toHaveBeenCalledOnce()
  expect(onRefresh).toHaveBeenCalledOnce()
  expect(onApplied.mock.invocationCallOrder[0]).toBeLessThan(onRefresh.mock.invocationCallOrder[0])
  expect(await screen.findByText('Structural source')).toBeVisible()
})

it('moves focus into the dialog, closes with Escape and restores focus', () => {
  const trigger = document.createElement('button')
  document.body.append(trigger)
  trigger.focus()
  const close = vi.fn()
  const view = render(<DbmlSharedStructureDialog projectId="project" canEdit={false} audit={{ projectId: 'project', contracts: [] }} onRefresh={async () => ({ projectId: 'project', contracts: [] })} onClose={close} />)
  const dialog = screen.getByRole('dialog')
  expect(dialog).toHaveFocus()
  fireEvent.keyDown(dialog, { key: 'Escape' })
  expect(close).toHaveBeenCalledOnce()
  view.unmount()
  expect(trigger).toHaveFocus()
  trigger.remove()
})
