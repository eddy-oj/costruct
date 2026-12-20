import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasNode } from '../types'
import { createCanvasStore } from '../canvas/engine/store'
import { DbmlInstanceDesigner } from './DbmlInstanceDesigner'
import type { DbmlSchema } from './domain'

afterEach(cleanup)

const database: CanvasNode = {
  id: 'database', board_id: 'board', node_type: 'dbmlDatabase', x: 0, y: 0, width: 780, height: 480,
  style: {}, label: { text: 'Orders' }, layer_index: 0, lift: -2, parent_node_id: null, locked: false, hidden: false,
  payload: { dbmlDatabase: true }, sort_order: 0, revision: 0,
}

const table: CanvasNode = {
  id: 'customers', board_id: 'board', node_type: 'dbmlTable', x: 24, y: 72, width: 286, height: 140,
  style: {}, label: { text: 'public.customers' }, layer_index: 0, lift: 1, parent_node_id: database.id, locked: false, hidden: false,
  payload: {
    dbmlDatabaseId: database.id, dbmlSchemaName: 'public', dbmlTableName: 'customers', dbmlQualifiedName: 'public.customers',
    dbmlColumns: [
      { name: 'id', dataType: 'bigint', primaryKey: true, notNull: true, unique: false, increment: true, defaultValue: '', note: '' },
      { name: 'email', dataType: 'varchar', primaryKey: false, notNull: true, unique: true, increment: false, defaultValue: '', note: '' },
    ],
    dbmlExampleRows: [],
  },
  sort_order: 1, revision: 0,
}

const board: BoardDocument = {
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: { database, customers: table }, edges: {}, order: ['database', 'customers'],
}

describe('DbmlInstanceDesigner', () => {
  it('keeps long table documentation behind a closed Details disclosure', () => {
    const store = createCanvasStore(board)
    const schema = {
      tables: [{
        schemaName: 'public', name: 'customers', qualifiedName: 'public.customers',
        note: 'Business Explanation: Customer identity across releases. Technical Detail: Names and memberships are versioned.',
        headerColor: '', columns: [], indexes: [], checks: [], partialNames: [],
      }],
      relationships: [], enums: [], tablePartials: [], tableGroups: [],
    } as DbmlSchema

    render(<DbmlInstanceDesigner store={store} databaseId={database.id} schema={schema} canEdit />)

    const disclosure = screen.getByText('Details').closest('details')
    expect(disclosure).not.toHaveAttribute('open')
    expect(disclosure).toHaveTextContent('Business Explanation: Customer identity across releases.')
    fireEvent.click(screen.getByText('Details'))
    expect(disclosure).toHaveAttribute('open')
  })

  it('adds, edits, duplicates, and deletes example table instances through canvas history', () => {
    const store = createCanvasStore(board)
    render(<DbmlInstanceDesigner store={store} databaseId={database.id} schema={null} canEdit />)

    const heading = screen.getByText('Table instances').closest('.dbml-instance-designer__title-actions')
    expect(heading).toContainElement(screen.getByRole('button', { name: '＋ Blank row' }))
    expect(heading).toContainElement(screen.getByRole('button', { name: '＋ Example row' }))
    fireEvent.click(screen.getByTestId('dbml-add-example-row'))
    expect(store.doc.board.nodes.customers.payload.dbmlExampleRows).toEqual([
      expect.objectContaining({ values: { id: '1', email: 'person1@example.com' } }),
    ])

    fireEvent.change(screen.getByLabelText('email, example row 1'), { target: { value: 'customer@example.com' } })
    expect((store.doc.board.nodes.customers.payload.dbmlExampleRows as Array<{ values: Record<string, string> }>)[0].values.email).toBe('customer@example.com')

    fireEvent.click(screen.getByRole('button', { name: 'Duplicate example row 1' }))
    expect(store.doc.board.nodes.customers.payload.dbmlExampleRows).toHaveLength(2)
    fireEvent.click(screen.getByRole('button', { name: 'Delete example row 1' }))
    expect(store.doc.board.nodes.customers.payload.dbmlExampleRows).toHaveLength(1)
    expect(store.actions.canUndo()).toBe(true)
  })

  it('is read-only when the project role cannot edit', () => {
    const store = createCanvasStore(board)
    render(<DbmlInstanceDesigner store={store} databaseId={database.id} schema={null} canEdit={false} />)
    expect(screen.getByTestId('dbml-add-example-row')).toBeDisabled()
  })
})
