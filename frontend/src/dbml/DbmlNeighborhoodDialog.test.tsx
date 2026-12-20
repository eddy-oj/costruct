import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../types'
import type { DbmlColumn } from './domain'
import { DbmlNeighborhoodDialog } from './DbmlNeighborhoodDialog'

afterEach(cleanup)

const column = (name: string, dataType: string, patch: Partial<DbmlColumn> = {}): DbmlColumn => ({
  name, dataType, primaryKey: false, notNull: false, unique: false, increment: false,
  defaultValue: '', note: '', checks: [], sourcePartialName: '', ...patch,
})

const database: CanvasNode = {
  id: 'database', board_id: 'board', node_type: 'dbmlDatabase', x: 0, y: 0, width: 800, height: 600,
  style: {}, label: { text: 'Commerce' }, layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
  payload: { dbmlDatabase: true, dbmlDatabaseId: 'database' }, sort_order: 0, revision: 0,
}

const table = (id: string, columns: DbmlColumn[]): CanvasNode => ({
  id, board_id: 'board', node_type: 'dbmlTable', x: 0, y: 0, width: 286, height: 150,
  style: {}, label: { text: `public.${id}` }, layer_index: 0, lift: 1, parent_node_id: database.id, locked: false, hidden: false,
  payload: {
    dbmlDatabaseId: database.id, dbmlSchemaName: 'public', dbmlTableName: id,
    dbmlQualifiedName: `public.${id}`, dbmlColumns: columns, dbmlExampleRows: [],
  },
  sort_order: 1, revision: 0,
})

const relationship = (id: string, source: string, target: string, label: string, sortOrder: number): CanvasEdge => ({
  id, board_id: 'board', source_node_id: source, target_node_id: target,
  source: { port: 'right' }, target: { port: 'left' }, waypoints: [], routing: 'smoothstep',
  style: { dbmlRelationship: true, dbmlDatabaseId: database.id }, label, directed: true, rewirable: false,
  sort_order: sortOrder, revision: 0,
})

const exampleBoard = (): BoardDocument => {
  const orders = table('orders', [
    column('id', 'bigint', { primaryKey: true, notNull: true, increment: true, defaultValue: 'nextval(orders_id_seq)' }),
    column('buyer_id', 'bigint', { notNull: true, note: 'Customer owner' }),
  ])
  const customers = table('customers', [column('id', 'bigint', { primaryKey: true })])
  const shipments = table('shipments', [column('order_id', 'bigint', { notNull: true })])
  const warehouses = table('warehouses', [column('id', 'bigint')])
  const edges = [
    relationship('customer-orders', customers.id, orders.id, 'customer orders', 1),
    relationship('order-shipment', orders.id, shipments.id, 'order shipment', 2),
    relationship('order-parent', orders.id, orders.id, 'parent order', 3),
    relationship('shipment-warehouse', shipments.id, warehouses.id, 'shipment warehouse', 4),
  ]
  return {
    id: 'board', name: 'Commerce', revision: 0,
    camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
    layers: [],
    nodes: Object.fromEntries([database, orders, customers, shipments, warehouses].map((node) => [node.id, node])),
    edges: Object.fromEntries(edges.map((edge) => [edge.id, edge])),
    order: [],
  }
}

describe('DbmlNeighborhoodDialog', () => {
  it('shows the central table, full columns, one-hop tables, and self-reference labels', () => {
    render(<DbmlNeighborhoodDialog board={exampleBoard()} tableId="orders" onClose={vi.fn()} />)

    expect(screen.getByRole('dialog', { name: 'public.orders' })).toHaveAttribute('aria-modal', 'true')
    expect(screen.getByText('2 directly related tables · 3 relationships · Read-only view')).toBeInTheDocument()
    expect(screen.getByText('buyer_id')).toBeInTheDocument()
    expect(screen.getByText('nextval(orders_id_seq)')).toBeInTheDocument()
    expect(screen.getByText('Customer owner')).toBeInTheDocument()
    expect(screen.getByRole('article', { name: 'Table public.customers' })).toBeInTheDocument()
    expect(screen.getByRole('article', { name: 'Table public.shipments' })).toBeInTheDocument()
    expect(screen.queryByRole('article', { name: 'Table public.warehouses' })).not.toBeInTheDocument()
    expect(screen.queryByText('customer orders')).not.toBeInTheDocument()
    expect(screen.queryByText('order shipment')).not.toBeInTheDocument()
    expect(screen.queryByText(/Foreign key → referenced key/i)).not.toBeInTheDocument()
    expect(screen.getByText('parent order')).toBeInTheDocument()
  })

  it('keeps table descriptions behind a clearly labelled disclosure', () => {
    const board = exampleBoard()
    const note = 'Business Explanation: Pins a managed-role standard to one exact local Application Resource version.'
    board.nodes.orders.payload.dbmlNote = note
    render(<DbmlNeighborhoodDialog board={board} tableId="orders" onClose={vi.fn()} />)

    const selected = screen.getByRole('article', { name: 'Table public.orders' })
    const docs = selected.querySelector<HTMLDetailsElement>('.dbml-neighborhood-table__docs')!
    expect(docs).not.toHaveAttribute('open')
    expect(docs).toHaveTextContent(note)
    fireEvent.click(screen.getByText('Table docs'))
    expect(docs).toHaveAttribute('open')
  })

  it('starts with unrelated columns hidden and reveals them from the plus control', () => {
    const board = exampleBoard()
    board.edges['customer-orders'].style.dbmlFromColumns = ['id']
    board.edges['customer-orders'].style.dbmlToColumns = ['buyer_id']
    board.edges['order-shipment'].style.dbmlFromColumns = ['id']
    board.edges['order-shipment'].style.dbmlToColumns = ['order_id']
    ;(board.nodes.orders.payload.dbmlColumns as DbmlColumn[]).push(column('status', 'varchar', { defaultValue: 'pending' }))
    render(<DbmlNeighborhoodDialog board={board} tableId="orders" onClose={vi.fn()} />)

    const selected = screen.getByRole('article', { name: 'Table public.orders' })
    expect(selected).toHaveTextContent('buyer_id')
    expect(selected).not.toHaveTextContent('status')
    const reveal = screen.getByRole('button', { name: 'Show 1 more column in public.orders' })
    expect(reveal).toHaveTextContent('+')
    expect(reveal).toHaveAttribute('aria-expanded', 'false')

    fireEvent.click(reveal)

    expect(selected).toHaveTextContent('status')
    expect(selected).toHaveTextContent('pending')
    expect(screen.getByRole('button', { name: 'Hide unrelated columns in public.orders' })).toHaveAttribute('aria-expanded', 'true')
  })

  it('focuses close and closes from its button, Escape, and the backdrop', () => {
    const onClose = vi.fn()
    render(<DbmlNeighborhoodDialog board={exampleBoard()} tableId="orders" onClose={onClose} />)

    const close = screen.getByRole('button', { name: 'Close table neighborhood' })
    expect(close).toHaveFocus()
    fireEvent.click(close)
    fireEvent.keyDown(document, { key: 'Escape' })
    fireEvent.mouseDown(screen.getByTestId('dbml-neighborhood-backdrop'))

    expect(onClose).toHaveBeenCalledTimes(3)
  })

  it('pans from a middle-button drag begun over a table card', () => {
    render(<DbmlNeighborhoodDialog board={exampleBoard()} tableId="orders" onClose={vi.fn()} />)
    const viewport = screen.getByRole('region', { name: 'Scrollable table neighborhood' })
    Object.defineProperty(viewport, 'setPointerCapture', { value: vi.fn() })
    Object.defineProperty(viewport, 'hasPointerCapture', { value: vi.fn(() => true) })
    Object.defineProperty(viewport, 'releasePointerCapture', { value: vi.fn() })
    viewport.scrollLeft = 100
    viewport.scrollTop = 100

    const pointer = (target: Element, type: string, values: { button?: number; pointerId: number; clientX: number; clientY: number }) => {
      const event = new MouseEvent(type, { bubbles: true, cancelable: true, button: values.button || 0, clientX: values.clientX, clientY: values.clientY })
      Object.defineProperty(event, 'pointerId', { value: values.pointerId })
      fireEvent(target, event)
    }
    pointer(screen.getByRole('article', { name: 'Table public.orders' }), 'pointerdown', { button: 1, pointerId: 7, clientX: 120, clientY: 90 })
    pointer(viewport, 'pointermove', { pointerId: 7, clientX: 75, clientY: 120 })
    pointer(viewport, 'pointerup', { pointerId: 7, clientX: 75, clientY: 120 })

    expect(viewport.scrollLeft).toBe(145)
    expect(viewport.scrollTop).toBe(70)
    expect(viewport.setPointerCapture).toHaveBeenCalledWith(7)
  })

  it('highlights a relationship from either linked column by pointer and keyboard', () => {
    const board = exampleBoard()
    board.edges['customer-orders'].style.dbmlFromColumns = ['id']
    board.edges['customer-orders'].style.dbmlToColumns = ['buyer_id']
    board.edges['customer-orders'].style.dbmlCardinality = 'one_to_many'
    render(<DbmlNeighborhoodDialog board={board} tableId="orders" onClose={vi.fn()} />)
    expect(screen.getByRole('heading', { name: /References this table/ })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /This table references/ })).toBeInTheDocument()
    expect(screen.queryByText('public.customers.id → public.orders.buyer_id')).not.toBeInTheDocument()
    const customerColumn = document.querySelector<HTMLElement>('tr[data-dbml-table-id="customers"][data-dbml-column-name="id"]')!
    const orderColumn = document.querySelector<HTMLElement>('tr[data-dbml-table-id="orders"][data-dbml-column-name="buyer_id"]')!

    fireEvent.mouseEnter(customerColumn)
    expect(customerColumn).toHaveClass('is-active-link')
    expect(orderColumn).toHaveClass('is-active-link')
    expect(document.querySelector('path[data-edge-id="customer-orders"]')).toHaveClass('is-active')

    fireEvent.mouseLeave(customerColumn)
    expect(customerColumn).toHaveClass('is-linked')
    expect(orderColumn).toHaveClass('is-linked')

    fireEvent.focus(orderColumn)
    expect(customerColumn).toHaveClass('is-active-link')
    expect(orderColumn).toHaveClass('is-active-link')
    fireEvent.blur(orderColumn)
  })

  it('routes field connectors again after scroll, resize, and metadata expansion', () => {
    const board = exampleBoard()
    board.edges['customer-orders'].style.dbmlFromColumns = ['id']
    board.edges['customer-orders'].style.dbmlToColumns = ['buyer_id']
    render(<DbmlNeighborhoodDialog board={board} tableId="orders" onClose={vi.fn()} />)
    const viewport = screen.getByRole('region', { name: 'Scrollable table neighborhood' })
    const layout = viewport.querySelector<HTMLElement>('.dbml-neighborhood-dialog__layout')!
    const from = layout.querySelector<HTMLElement>('tr[data-dbml-table-id="customers"][data-dbml-column-name="id"]')!
    const to = layout.querySelector<HTMLElement>('tr[data-dbml-table-id="orders"][data-dbml-column-name="buyer_id"]')!
    const rect = (left: number, top: number, width = 100, height = 24) => ({ left, top, right: left + width, bottom: top + height, width, height, x: left, y: top, toJSON: () => ({}) })
    vi.spyOn(layout, 'getBoundingClientRect').mockImplementation(() => rect(0, 0, 800, 600))
    vi.spyOn(from, 'getBoundingClientRect').mockImplementation(() => rect(20, 100))
    let targetTop = 180
    vi.spyOn(to, 'getBoundingClientRect').mockImplementation(() => rect(400, targetTop))
    fireEvent.scroll(viewport)
    const path = layout.querySelector<SVGPathElement>('path[data-edge-id="customer-orders"]')!
    expect(path.getAttribute('d')).toContain('V 192')
    targetTop = 240
    fireEvent(window, new Event('resize'))
    expect(path.getAttribute('d')).toContain('V 252')
    fireEvent(layout, new Event('toggle', { bubbles: true }))
    expect(path.getAttribute('d')).toContain('V 252')
  })

  it('keeps composite mappings readable when a field is absent and separates symmetric links', () => {
    const board = exampleBoard()
    board.edges['order-shipment'].style.dbmlFromColumns = ['id', 'buyer_id']
    board.edges['order-shipment'].style.dbmlToColumns = ['order_id', 'missing_field']
    board.edges['order-shipment'].style.dbmlCardinality = 'many_to_many'
    render(<DbmlNeighborhoodDialog board={board} tableId="orders" onClose={vi.fn()} />)
    expect(screen.getByRole('region', { name: 'Other linked tables' })).toBeInTheDocument()
    expect(screen.queryByText(/public.orders.id → public.shipments.order_id/)).not.toBeInTheDocument()
    expect(document.querySelectorAll('path[data-edge-id="order-shipment"]')).toHaveLength(1)
  })
})
