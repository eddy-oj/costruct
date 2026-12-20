import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BoardDocument } from '../types'
import { createCanvasStore } from '../canvas/engine/store'
import { buildDbmlCanvasGraph, createDbmlDatabaseNode } from './canvas'
import { parseDbml } from './domain'
import { DbmlEditorPanel } from './DbmlEditorPanel'

vi.mock('./DbmlMonacoEditor', async () => {
  const React = await import('react')
  return { DbmlMonacoEditor: React.forwardRef(function MockDbmlMonacoEditor(props: {
    value: string
    readOnly: boolean
    onChange: (value: string) => void
    onReady?: () => void
  }, ref) {
    React.useImperativeHandle(ref, () => ({
      selection: () => ({ startLineNumber: 1, startColumn: 1, endLineNumber: 1, endColumn: Math.max(2, props.value.length + 1) }),
      position: () => ({ lineNumber: 1, column: 3 }),
      reveal: () => undefined,
      focus: () => undefined,
    }))
    React.useEffect(() => props.onReady?.(), [props.onReady])
    return <textarea aria-label="DBML source" value={props.value} readOnly={props.readOnly} onChange={(event) => props.onChange(event.target.value)} />
  }) }
})

afterEach(cleanup)

const emptyBoard = (): BoardDocument => ({
  id: 'board', name: 'Data model', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: {}, edges: {}, order: [],
})

async function editorStore(content: string) {
  const board = emptyBoard()
  const database = createDbmlDatabaseNode({ boardId: board.id, name: 'Application', dialect: 'postgres', content, center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
  board.nodes[database.id] = database
  board.order.push(database.id)
  const graph = buildDbmlCanvasGraph({ board, database, schema: await parseDbml(content), content })
  graph.nodes.forEach((node) => { board.nodes[node.id] = node; board.order.push(node.id) })
  graph.edges.forEach((edge) => { board.edges[edge.id] = edge; board.order.push(edge.id) })
  Object.assign(database, graph.databasePatch)
  return { store: createCanvasStore(board), database, graph }
}

function renderEditor(store: ReturnType<typeof createCanvasStore>, databaseId: string, canEdit = true, extra: Partial<Parameters<typeof DbmlEditorPanel>[0]> = {}) {
  return render(<DbmlEditorPanel
    store={store}
    projectId="project"
    databaseId={databaseId}
    canEdit={canEdit}
    pinned={false}
    width={700}
    onClose={() => undefined}
    onPinnedChange={() => undefined}
    onWidthChange={() => undefined}
    onWidthCommit={() => undefined}
    onRefreshBoard={async () => undefined}
    {...extra}
  />)
}

describe('DbmlEditorPanel source tabs and groups', () => {
  it('opens legacy marker tabs and creates a new named source tab without changing the compiled schema', async () => {
    const content = `// @costruct-dbml-tab {"id":"auth","name":"Auth"}\nTable users { id int }\n// @costruct-dbml-tab {"id":"sales","name":"Sales"}\nTable orders { id int }\n`
    const { store, database } = await editorStore(content)
    renderEditor(store, database.id)

    expect(await screen.findByRole('tab', { name: 'Auth' })).toBeVisible()
    expect(screen.getByRole('tab', { name: 'Sales' })).toBeVisible()
    fireEvent.click(screen.getByLabelText('New DBML source tab'))
    fireEvent.change(screen.getByLabelText('Tab name'), { target: { value: 'Shared' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create tab' }))

    expect(await screen.findByRole('tab', { name: 'Shared' })).toBeVisible()
    expect(screen.getByTestId('dbml-apply-changes-btn')).toBeEnabled()
    fireEvent.click(screen.getByTestId('dbml-apply-changes-btn'))

    await waitFor(() => expect(String(store.doc.board.nodes[database.id].payload.dbmlAppliedContent)).toContain('"name":"Shared"'))
    expect(await screen.findByRole('status')).toHaveTextContent('DBML source organization applied to the canvas.')
  })

  it('keeps Monaco read-only controls read-only and hides source mutation actions for viewers', async () => {
    const { store, database } = await editorStore('Table users { id int }\n')
    renderEditor(store, database.id, false)

    expect(await screen.findByLabelText('DBML source')).toHaveAttribute('readonly')
    expect(screen.queryByLabelText('New DBML source tab')).not.toBeInTheDocument()
    expect(screen.getByTestId('dbml-apply-changes-btn')).toBeDisabled()
  })

  it('opens the live Instances view without requiring a preselected table', async () => {
    const { store, database } = await editorStore('Table users { id int }\n')
    renderEditor(store, database.id, true, { initialView: 'instances' })

    expect(screen.getByRole('button', { name: 'Instances' })).toHaveClass('active')
  })

  it('keeps the active pane and follows canvas table context changes', async () => {
    const { store, database, graph } = await editorStore('Table table_a { id int }\nTable table_b { id int }\n')
    const tableA = graph.nodes.find((node) => node.payload.dbmlTableName === 'table_a')!
    const tableB = graph.nodes.find((node) => node.payload.dbmlTableName === 'table_b')!
    const tableAName = String(tableA.payload.dbmlQualifiedName)
    const tableBName = String(tableB.payload.dbmlQualifiedName)
    const props: Parameters<typeof DbmlEditorPanel>[0] = {
      store, projectId: 'project', databaseId: database.id, canEdit: true, pinned: false, width: 700,
      onClose: () => undefined, onPinnedChange: () => undefined, onWidthChange: () => undefined,
      onWidthCommit: () => undefined, onRefreshBoard: async () => undefined,
    }
    const view = render(<DbmlEditorPanel {...props} initialView="instances" initialTableId={tableA.id} />)
    const tabs = screen.getByRole('navigation', { name: 'DBML views' })

    expect(await screen.findByRole('heading', { name: tableAName })).toBeVisible()
    view.rerender(<DbmlEditorPanel {...props} initialView="instances" initialTableId={tableA.id} selectedCanvasNodeId={tableB.id} />)
    expect(await screen.findByRole('heading', { name: tableBName })).toBeVisible()
    expect(within(tabs).getByRole('button', { name: 'Instances' })).toHaveClass('active')

    fireEvent.click(within(tabs).getByRole('button', { name: 'Schema' }))
    const list = await screen.findByRole('region', { name: 'Database tables' })
    view.rerender(<DbmlEditorPanel {...props} initialView="instances" initialTableId={tableA.id} selectedCanvasNodeId={tableA.id} />)
    await waitFor(() => {
      expect(within(tabs).getByRole('button', { name: 'Schema' })).toHaveClass('active')
      const card = within(list).getByText(tableAName).closest('details')
      expect(card).toHaveAttribute('open')
      expect(card).toHaveClass('is-context')
    })

    fireEvent.click(within(tabs).getByRole('button', { name: 'Table metadata' }))
    view.rerender(<DbmlEditorPanel {...props} initialView="instances" initialTableId={tableA.id} selectedCanvasNodeId={tableB.id} />)
    expect(await screen.findByRole('article', { name: tableBName })).toHaveClass('is-context')
    expect(within(tabs).getByRole('button', { name: 'Table metadata' })).toHaveClass('active')
  })

  it('expands to a wider manual limit and supports maximising and restoring the editor', async () => {
    const { store, database } = await editorStore('Table users { id int }\n')
    renderEditor(store, database.id)

    const panel = screen.getByTestId('dbml-editor-panel')
    expect(screen.getByRole('separator', { name: 'DBML pane' })).toHaveAttribute('aria-valuemax', '2400')
    fireEvent.click(screen.getByRole('button', { name: 'Maximise DBML editor' }))
    expect(panel).toHaveClass('dbml-editor-panel--maximised')
    expect(screen.queryByRole('separator', { name: 'DBML pane' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Restore DBML editor' }))
    expect(panel).not.toHaveClass('dbml-editor-panel--maximised')
    fireEvent.click(screen.getByRole('button', { name: 'Maximise DBML editor' }))
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(panel).not.toHaveClass('dbml-editor-panel--maximised')
  })

  it('shows empty groups in Schema view and navigates from source to the projected canvas node', async () => {
    const content = 'Table users { id int }\nTableGroup identity { }\n'
    const { store, database, graph } = await editorStore(content)
    const reveal = vi.fn()
    renderEditor(store, database.id, true, { onRevealCanvasNode: reveal })

    await waitFor(() => expect(screen.getByRole('button', { name: 'Reveal on canvas' })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: 'Reveal on canvas' }))
    expect(reveal).toHaveBeenCalledWith(graph.nodes.find((node) => node.node_type === 'dbmlTable')!.id)

    fireEvent.click(screen.getByRole('button', { name: 'Schema' }))
    fireEvent.click(await screen.findByText('Table groups', { selector: 'strong' }))
    expect(await screen.findByText('Empty group — add tables here or drag them into the group on the canvas.')).toBeVisible()
    fireEvent.click(screen.getByText('Group actions'))
    fireEvent.click(screen.getByRole('button', { name: 'Edit group' }))
    expect(screen.getByRole('dialog', { name: 'Edit identity' })).toBeVisible()
  })
})

const metadata = {
  data_category: 'master', system_of_record: 'client_cell', cell_placement: 'client_cells_only',
  synchronization_to_others: 'none', synchronization_method: 'none', cell_write_policy: 'authoritative_local',
  local_extensions_allowed: false, upward_policy: 'none', classification: 'pii', retention_policy_key: 'client-person-policy',
}
const labelledSource = `Table party.people {\n id uuid [pk]\n Note: '@costruct.io/dbml-governance/v1 ${JSON.stringify(metadata)}'\n}\nTable public.supervisory_identity_provider_configurations { id uuid [pk] }\nTableGroup People { party.people }`

describe('DBML table browsing and label review', () => {
  it('browses grouped and ungrouped tables together with editing controls collapsed', async () => {
    const { store, database } = await editorStore(labelledSource)
    renderEditor(store, database.id, true, { initialView: 'schema' })
    const list = await screen.findByRole('region', { name: 'Database tables' })
    await waitFor(() => expect(within(list).getByText('party.people')).toBeVisible())
    expect(within(list).getByText('public.supervisory_identity_provider_configurations')).toBeVisible()
    expect(within(list).getByText('party.people').closest('details')).not.toHaveAttribute('open')
    expect(screen.queryByRole('heading', { name: 'Table metadata' })).not.toBeInTheDocument()
    fireEvent.change(screen.getByRole('searchbox', { name: 'Find a table' }), { target: { value: 'provider' } })
    expect(within(list).queryByText('party.people')).not.toBeInTheDocument()
    expect(within(list).getByText('public.supervisory_identity_provider_configurations')).toBeVisible()
  })

  it('filters labels and updates only the draft until review and apply', async () => {
    const { store, database, graph } = await editorStore(labelledSource)
    const tableNode = graph.nodes.find((node) => node.payload.dbmlQualifiedName === 'party.people')!
    renderEditor(store, database.id, true, { initialView: 'metadata' })
    const card = await screen.findByRole('article', { name: 'party.people' })
    expect(within(card).getByText('Personal data')).toBeVisible()
    expect(within(card).queryByText('client-person-policy')).not.toBeInTheDocument()
    expect(within(card).getByRole('button', { name: 'Show on canvas' })).toBeVisible()
    expect(within(card).getByRole('button', { name: 'View DBML' })).toBeVisible()
    const tooltip = within(card).getByText(/Flag for privacy and access review/)
    expect(within(card).getByText('Personal data')).toHaveAttribute('aria-describedby', tooltip.id)
    fireEvent.change(screen.getByRole('combobox', { name: 'Data category' }), { target: { value: '__missing' } })
    expect(screen.queryByRole('article', { name: 'party.people' })).not.toBeInTheDocument()
    expect(screen.getByRole('article', { name: 'public.supervisory_identity_provider_configurations' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    fireEvent.click(within(screen.getByRole('article', { name: 'party.people' })).getByRole('button', { name: 'Review labels' }))
    const dialog = screen.getByRole('dialog', { name: 'party.people' })
    expect(within(dialog).getByText('Data labels').closest('details')).toHaveAttribute('open')
    expect(within(dialog).getByText('Storage & sharing').closest('details')).not.toHaveAttribute('open')
    fireEvent.change(within(dialog).getByRole('textbox', { name: /Retention policy name/ }), { target: { value: 'revised-person-policy' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save to draft' }))
    expect(screen.getByText('Unapplied draft')).toBeVisible()
    expect(store.doc.board.nodes[tableNode.id].payload.dbmlGovernance).toMatchObject({ retention_policy_key: 'client-person-policy' })
    expect(within(await screen.findByRole('article', { name: 'party.people' })).queryByText('revised-person-policy')).not.toBeInTheDocument()
    fireEvent.click(screen.getByTestId('dbml-apply-changes-btn'))
    const apply = await screen.findByTestId('dbml-confirm-apply-btn')
    const review = screen.getByRole('region', { name: 'Label changes for party.people' })
    expect(within(review).getByText('client-person-policy')).toBeVisible()
    expect(within(review).getByText('revised-person-policy')).toBeVisible()
    expect(within(review).getByText('Retention policy name')).toBeVisible()
    fireEvent.click(apply)
    await waitFor(() => expect(store.doc.board.nodes[tableNode.id].payload.dbmlGovernance).toMatchObject({ retention_policy_key: 'revised-person-policy' }))
    expect(store.doc.board.nodes[tableNode.id].payload.dbmlEffectiveClassification).toBe('pii')
  })

  it('opens the exact table requested from the canvas and leaves unlabelled viewer data empty', async () => {
    const { store, database, graph } = await editorStore(labelledSource)
    const tableNode = graph.nodes.find((node) => node.payload.dbmlQualifiedName === 'public.supervisory_identity_provider_configurations')!
    renderEditor(store, database.id, false, { initialView: 'metadata', initialTableId: tableNode.id })
    const dialog = await screen.findByRole('dialog', { name: 'public.supervisory_identity_provider_configurations' })
    expect(within(dialog).getByText('No labels have been saved for this table.')).toBeVisible()
    expect(within(dialog).queryByRole('combobox')).not.toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: 'Save to draft' })).not.toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('keeps label controls read-only and explains stronger field-level sensitivity', async () => {
    const source = labelledSource.replace('id uuid [pk]', `id uuid [pk, note: '@costruct.io/dbml-governance/v1 {"classification_override":"secret"}']`)
    const { store, database } = await editorStore(source)
    renderEditor(store, database.id, false, { initialView: 'metadata' })
    const card = await screen.findByRole('article', { name: 'party.people' })
    expect(within(card).getByText('Secret')).toBeVisible()
    fireEvent.click(within(card).getByRole('button', { name: 'View details' }))
    const dialog = screen.getByRole('dialog', { name: 'party.people' })
    expect(within(dialog).getByText(/A field in this table needs stronger protection/)).toBeVisible()
    expect(within(dialog).getByRole('combobox', { name: /Sensitivity/ })).toBeDisabled()
    expect(within(dialog).queryByRole('button', { name: 'Save to draft' })).not.toBeInTheDocument()
  })
})
