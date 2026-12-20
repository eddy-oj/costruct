import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { DatabaseInstance, DatabaseTable, ModelObject } from '../types'
import { DatabaseRecordBrowser } from './DatabaseRecordBrowser'

const apiMock = vi.hoisted(() => ({
  databaseRecords: vi.fn(),
  createLinkedRecord: vi.fn(),
}))

vi.mock('../api', () => ({ api: apiMock }))

const instance: DatabaseInstance = {
  id: 'instance-1', project_id: 'project-1', database_model_object_id: 'database-1', name: 'Local database',
  environment: 'local', engine: 'sqlite', status: 'connected', last_error: '', last_checked_at: null,
  schema_summary: {}, location: 'local', database_name: 'example.sqlite', created_at: '', updated_at: '',
}
const table: DatabaseTable = {
  schema_name: 'main', table_name: 'boards', qualified_name: 'main.boards', primary_key: ['id'],
  columns: [{ name: 'id', data_type: 'TEXT', nullable: false, primary_key: true }],
}

describe('DatabaseRecordBrowser', () => {
  beforeEach(() => vi.clearAllMocks())
  afterEach(cleanup)
  it('creates multiple canvas records without offering to add them to Items', async () => {
    apiMock.databaseRecords.mockResolvedValue({
      columns: [{ name: 'id', data_type: 'TEXT', primary_key: true }], primary_key: ['id'],
      rows: [{ id: 'one' }, { id: 'two' }], offset: 0, limit: 50, total: 2,
    })
    apiMock.createLinkedRecord.mockImplementation(async (_projectId: string, _instanceId: string, payload: { display_name: string }) => ({
      id: payload.display_name, project_id: 'project-1', folder_id: null, object_type: 'linkedRecord', name: payload.display_name,
      metadata_values: {}, created_at: '', updated_at: '',
    } satisfies ModelObject))
    const onCreated = vi.fn()
    render(<DatabaseRecordBrowser projectId="project-1" instance={instance} table={table} onClose={vi.fn()} onCreated={onCreated} />)

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select record 1' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select record 2' }))
    expect(screen.queryByRole('button', { name: 'Add to Items' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Add 2 to canvas' }))

    await waitFor(() => expect(apiMock.createLinkedRecord).toHaveBeenCalledTimes(2))
    expect(onCreated).toHaveBeenCalledWith([
      expect.objectContaining({ object_type: 'linkedRecord', name: 'boards one' }),
      expect.objectContaining({ object_type: 'linkedRecord', name: 'boards two' }),
    ])
  })

  it('uses a single-choice replacement flow', async () => {
    apiMock.databaseRecords.mockResolvedValue({
      columns: [{ name: 'id', data_type: 'TEXT', primary_key: true }], primary_key: ['id'],
      rows: [{ id: 'one' }, { id: 'two' }], offset: 0, limit: 50, total: 2,
    })
    render(<DatabaseRecordBrowser projectId="project-1" instance={instance} table={table} mode="replace" onClose={vi.fn()} onCreated={vi.fn()} />)

    const first = await screen.findByRole('radio', { name: 'Select record 1' })
    const second = screen.getByRole('radio', { name: 'Select record 2' })
    fireEvent.click(first)
    fireEvent.click(second)

    expect(first).not.toBeChecked()
    expect(second).toBeChecked()
    expect(screen.getByRole('button', { name: 'Change record' })).toBeEnabled()
  })

  it('saves rows from a configured role table as named reusable roles', async () => {
    apiMock.databaseRecords.mockResolvedValue({
      columns: [
        { name: 'id', data_type: 'TEXT', primary_key: true },
        { name: 'title', data_type: 'TEXT', primary_key: false },
      ],
      primary_key: ['id'], rows: [{ id: 'role-1', title: 'Invoice Approver' }], offset: 0, limit: 50, total: 1,
    })
    apiMock.createLinkedRecord.mockResolvedValue({
      id: 'linked-role-1', project_id: 'project-1', folder_id: null, object_type: 'linkedRecord', name: 'Invoice Approver',
      metadata_values: {}, created_at: '', updated_at: '',
    } satisfies ModelObject)
    const onCreated = vi.fn()
    render(<DatabaseRecordBrowser
      projectId="project-1"
      instance={{ ...instance, role_table_mappings: [{ schema_name: 'main', table_name: 'boards', role_kind: 'business_role', display_name_column: 'title' }] }}
      table={{ ...table, columns: [...table.columns, { name: 'title', data_type: 'TEXT', nullable: false, primary_key: false }] }}
      onClose={vi.fn()}
      onCreated={onCreated}
    />)

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select record 1' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save role' }))

    await waitFor(() => expect(apiMock.createLinkedRecord).toHaveBeenCalledWith('project-1', 'instance-1', expect.objectContaining({
      display_name: 'Invoice Approver', role_kind: 'business_role',
    })))
    expect(onCreated).toHaveBeenCalledWith([expect.objectContaining({ id: 'linked-role-1' })])
  })
})
