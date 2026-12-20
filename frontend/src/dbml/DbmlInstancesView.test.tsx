import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import type { BoardDocument, DatabaseInstance } from '../types'
import { createCanvasStore } from '../canvas/engine/store'
import { DbmlInstancesView } from './DbmlInstancesView'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

const board: BoardDocument = {
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: {}, edges: {}, order: [],
}

const instance = (id: string, modelId: string): DatabaseInstance => ({
  id, project_id: 'project', database_model_object_id: modelId, name: id,
  environment: 'development', engine: 'postgresql', status: 'connected', last_error: '',
  last_checked_at: null, schema_summary: {}, location: 'db.example.com', database_name: id,
  created_at: '', updated_at: '',
})

describe('DbmlInstancesView data-source mode', () => {
  it('defaults to asynchronously loaded live data, keeps a manual override, and resets it for another database', async () => {
    vi.spyOn(api, 'databaseInstances').mockResolvedValue([instance('live-a', 'model-a'), instance('live-b', 'model-b')])
    vi.spyOn(api, 'databaseInstanceTables').mockResolvedValue({ tables: [], schema_summary: {}, status: 'connected' })
    const store = createCanvasStore(board)
    const props = {
      store, projectId: 'project', databaseId: 'database-a', databaseModelObjectId: 'model-a',
      schema: null, canEdit: true, onImportLiveDbml: vi.fn(),
    }
    const view = render(<DbmlInstancesView {...props} />)

    await waitFor(() => expect(screen.getByRole('button', { name: 'Live database 1' })).toHaveClass('active'))
    fireEvent.click(screen.getByRole('button', { name: 'Example data' }))
    expect(screen.getByRole('button', { name: 'Example data' })).toHaveClass('active')

    view.rerender(<DbmlInstancesView {...props} databaseId="database-b" databaseModelObjectId="model-b" />)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Live database 1' })).toHaveClass('active'))
  })
})
