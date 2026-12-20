import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import type { ModelObject } from '../types'
import { DatabaseInstanceDialog } from './DatabaseInstanceDialog'

const database: ModelObject = {
  id: 'database-model-1', project_id: 'project-1', folder_id: null,
  object_type: 'dbmlDatabase', name: 'Orders', metadata_values: {}, created_at: '', updated_at: '',
}

describe('DatabaseInstanceDialog', () => {
  afterEach(() => { cleanup(); vi.restoreAllMocks() })
  beforeEach(() => {
    vi.spyOn(api, 'databaseInstanceCapabilities').mockResolvedValue({
      allowed_engines: ['postgresql', 'mysql', 'sqlserver', 'sqlite'], sqlite_read_only: true,
    })
  })

  it('offers SQL Server with encrypted ODBC connection settings', async () => {
    const testConnection = vi.spyOn(api, 'testDatabaseInstance').mockResolvedValue({ ok: true, message: 'Connected successfully.' })
    render(<DatabaseInstanceDialog projectId="project-1" databases={[database]} onClose={vi.fn()} onCreated={vi.fn()} />)

    fireEvent.change(screen.getByLabelText('Database type'), { target: { value: 'sqlserver' } })
    expect(screen.getByLabelText(/ODBC driver/)).toHaveValue('ODBC Driver 18 for SQL Server')
    expect(screen.getByLabelText('Port')).toHaveValue(1433)
    expect(screen.getByLabelText('Encrypt connection')).toBeChecked()
    fireEvent.change(screen.getByLabelText('Database name'), { target: { value: 'Orders' } })
    fireEvent.click(screen.getByRole('button', { name: 'Test connection' }))

    await waitFor(() => expect(testConnection).toHaveBeenCalledWith('project-1', expect.objectContaining({
      engine: 'sqlserver', config: expect.objectContaining({ database: 'Orders', port: 1433 }),
    })))
    expect(await screen.findByText('Connected successfully.')).toBeInTheDocument()
  })

  it('inspects a live database before a model exists and returns a reviewed placement request', async () => {
    const previewDatabaseImport = vi.spyOn(api, 'previewDatabaseImport').mockResolvedValue({
      content: "Project imported_orders {\n}\n\nTable main.orders {\n  id integer [pk]\n}\n",
      table_count: 1,
      available_tables: ['orders'],
      selected_tables: ['orders'],
      capabilities: ['tables', 'primary_keys'],
      limitations: ['Views are not imported.'],
      source: { name: 'Imported orders', engine: 'postgresql' },
    })
    const onImport = vi.fn()
    render(<DatabaseInstanceDialog projectId="project-1" databases={[]} onClose={vi.fn()} onCreated={vi.fn()} onImport={onImport} />)

    expect(screen.getByLabelText('Model name')).toHaveValue('Imported database')
    fireEvent.change(screen.getByLabelText('Model name'), { target: { value: 'Imported orders' } })
    fireEvent.change(screen.getByLabelText('Database name'), { target: { value: 'orders' } })
    fireEvent.click(screen.getByRole('button', { name: 'Inspect schema' }))

    await waitFor(() => expect(previewDatabaseImport).toHaveBeenCalledWith('project-1', expect.objectContaining({
      engine: 'postgresql', model_name: 'Imported orders', config: expect.objectContaining({ database: 'orders' }),
    })))
    expect((await screen.findByLabelText('Generated DBML preview') as HTMLTextAreaElement).value).toContain('Table main.orders')
    fireEvent.click(screen.getByRole('button', { name: 'Choose placement' }))

    await waitFor(() => expect(onImport).toHaveBeenCalledWith(expect.objectContaining({
      name: 'Imported orders', dialect: 'postgres',
      instance: expect.objectContaining({ name: 'Local development', engine: 'postgresql', config: expect.objectContaining({ database: 'orders' }) }),
    })))
  })

  it('removes deployment-disabled engines and applies a reviewed table selection', async () => {
    vi.mocked(api.databaseInstanceCapabilities).mockResolvedValue({
      allowed_engines: ['postgresql', 'mysql', 'sqlserver'], sqlite_read_only: true,
    })
    const previewDatabaseImport = vi.spyOn(api, 'previewDatabaseImport')
      .mockResolvedValueOnce({
        content: 'Table public.customers { id int [pk] }\nTable public.orders { id int [pk] }\n',
        table_count: 2, available_tables: ['public.customers', 'public.orders'],
        selected_tables: ['public.customers', 'public.orders'], capabilities: ['tables'], limitations: [],
        source: { name: 'Imported database', engine: 'postgresql' },
      })
      .mockResolvedValueOnce({
        content: 'Table public.orders { id int [pk] }\n',
        table_count: 1, available_tables: ['public.customers', 'public.orders'],
        selected_tables: ['public.orders'], capabilities: ['tables'], limitations: [],
        source: { name: 'Imported database', engine: 'postgresql' },
      })
    render(<DatabaseInstanceDialog projectId="project-1" databases={[]} onClose={vi.fn()} onCreated={vi.fn()} onImport={vi.fn()} />)

    await waitFor(() => expect(screen.getByLabelText('Database type')).not.toHaveTextContent('SQLite'))
    fireEvent.change(screen.getByLabelText('Database name'), { target: { value: 'orders' } })
    fireEvent.click(screen.getByRole('button', { name: 'Inspect schema' }))
    await screen.findByLabelText('Generated DBML preview')
    fireEvent.click(screen.getByLabelText('public.customers'))
    expect(screen.getByRole('button', { name: 'Choose placement' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Update selected model' }))

    await waitFor(() => expect(previewDatabaseImport).toHaveBeenLastCalledWith('project-1', expect.objectContaining({
      selected_tables: ['public.orders'],
    })))
    expect(screen.getByRole('button', { name: 'Choose placement' })).toBeEnabled()
  })

  it('loads an existing config with a blank password and patches the same instance', async () => {
    const instance = {
      id: 'instance-1', project_id: 'project-1', database_model_object_id: database.id,
      name: 'Production', environment: 'production' as const, engine: 'postgresql' as const,
      status: 'connected' as const, last_error: '', last_checked_at: null, schema_summary: {},
      location: 'db.example.com', database_name: 'orders', created_at: '', updated_at: '',
    }
    vi.spyOn(api, 'databaseInstanceConfig').mockResolvedValue({
      engine: 'postgresql', config: { ...initialConnection, host: 'db.example.com', database: 'orders', username: 'reader', password: '' },
    })
    const patch = vi.spyOn(api, 'patchDatabaseInstance').mockResolvedValue(instance)
    const onUpdated = vi.fn()
    render(<DatabaseInstanceDialog projectId="project-1" databases={[]} editingInstance={instance} onClose={vi.fn()} onCreated={vi.fn()} onUpdated={onUpdated} />)

    expect(await screen.findByLabelText('Database name')).toHaveValue('orders')
    expect(screen.getByLabelText('Password')).toHaveValue('')
    fireEvent.change(screen.getByLabelText('Instance name'), { target: { value: 'Production reader' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save connection' }))
    await waitFor(() => expect(patch).toHaveBeenCalledWith('project-1', 'instance-1', expect.objectContaining({
      name: 'Production reader', config: expect.objectContaining({ password: '' }),
    })))
    expect(onUpdated).toHaveBeenCalledWith(instance)
  })
})

const initialConnection = {
  host: 'localhost', port: 5432, database: '', username: '', password: '', ssl: false,
  file_path: '', driver: 'ODBC Driver 18 for SQL Server', trust_server_certificate: false,
}
