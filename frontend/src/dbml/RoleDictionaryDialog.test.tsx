import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { DatabaseInstance, DatabaseTable } from '../types'
import { RoleDictionaryDialog } from './RoleDictionaryDialog'

const instance: DatabaseInstance = {
  id: 'instance-1', project_id: 'project-1', database_model_object_id: 'database-1', name: 'People database',
  environment: 'production', engine: 'postgresql', status: 'connected', last_error: '', last_checked_at: null,
  schema_summary: {}, role_table_mappings: [], location: 'server', database_name: 'people', created_at: '', updated_at: '',
}
const table: DatabaseTable = {
  schema_name: 'public', table_name: 'business_roles', qualified_name: 'public.business_roles', primary_key: ['id'],
  columns: [
    { name: 'id', data_type: 'integer', nullable: false, primary_key: true },
    { name: 'title', data_type: 'text', nullable: false, primary_key: false },
  ],
}

describe('RoleDictionaryDialog', () => {
  it('connects a deliberately selected table without exposing actions on every table', async () => {
    const onUpdate = vi.fn(async (_instance, mappings) => ({ ...instance, role_table_mappings: mappings }))
    render(<RoleDictionaryDialog
      instances={[instance]}
      instanceTables={{ 'instance-1': { loading: false, tables: [table], error: '' } }}
      onLoadTables={vi.fn()}
      onUpdate={onUpdate}
      onClose={vi.fn()}
    />)

    fireEvent.change(screen.getByLabelText('Table'), { target: { value: 'public.business_roles' } })
    fireEvent.change(screen.getByLabelText('Role display name'), { target: { value: 'title' } })
    fireEvent.click(screen.getByRole('button', { name: 'Connect table' }))

    await waitFor(() => expect(onUpdate).toHaveBeenCalledWith(instance, [{
      schema_name: 'public', table_name: 'business_roles', role_kind: 'business_role', display_name_column: 'title',
    }]))
  })
})
