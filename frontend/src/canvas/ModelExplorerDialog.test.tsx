import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { modelExplorerApi } from './modelExplorerApi'
import type { BoardSummary, ModelExplorerNeighborhood, ModelObject } from '../types'
import { ModelExplorerDialog } from './ModelExplorerDialog'

const boards: BoardSummary[] = [
  { id: 'board-a', project_id: 'project', folder_id: null, name: 'Operations model', revision: 4 },
  { id: 'board-b', project_id: 'project', folder_id: null, name: 'Reporting hierarchy', revision: 7 },
]

const objects: ModelObject[] = [
  { id: 'order', project_id: 'project', folder_id: null, object_type: 'business_record', name: 'Order', metadata_values: {}, created_at: '', updated_at: '' },
  { id: 'payment', project_id: 'project', folder_id: null, object_type: 'business_record', name: 'Payment', metadata_values: {}, created_at: '', updated_at: '' },
]

const neighborhood: ModelExplorerNeighborhood = {
  view: 'relationships',
  boardId: null,
  focusObjectId: 'order',
  depth: 1,
  objects: [
    { id: 'order', name: 'Order', objectType: 'business_record', hop: 0, placements: [{ boardId: 'board-a', boardName: 'Operations model', nodeId: 'node-order' }] },
    { id: 'payment', name: 'Payment', objectType: 'business_record', hop: 1, placements: [{ boardId: 'board-a', boardName: 'Operations model', nodeId: 'node-payment' }] },
  ],
  relationships: [{
    id: 'order-payment',
    sourceObjectId: 'order',
    targetObjectId: 'payment',
    direction: 'source-to-target',
    label: 'Requires',
    relationshipType: 'business-flow',
    occurrences: [{ id: 'edge-a', boardId: 'board-a', boardName: 'Operations model', boardRevision: 4, sourceNodeId: 'node-order', targetNodeId: 'node-payment' }],
  }],
  counts: { totalObjects: 2, totalRelationships: 1, returnedObjects: 2, returnedRelationships: 1 },
  truncated: false,
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('ModelExplorerDialog', () => {
  it('starts with an accessible object directory and explores a selected object', async () => {
    vi.spyOn(modelExplorerApi, 'neighborhood').mockResolvedValue(neighborhood)
    const openPlacement = vi.fn()
    render(<ModelExplorerDialog projectId="project" boards={boards} currentBoardId="board-a" knownObjects={objects} modelObjectCount={2} onClose={() => undefined} onOpenPlacement={openPlacement} />)

    expect(screen.getByRole('dialog', { name: 'Explore model' })).toBeVisible()
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Find a model object' })).toHaveFocus())
    fireEvent.click(screen.getByRole('button', { name: /Order/ }))

    expect(await screen.findByRole('group', { name: 'Relationship diagram for Order' })).toBeVisible()
    expect(modelExplorerApi.neighborhood).toHaveBeenCalledWith('project', expect.objectContaining({ focusObjectId: 'order', view: 'relationships', depth: 1 }))
    fireEvent.click(screen.getByRole('button', { name: 'Open on board' }))
    expect(openPlacement).toHaveBeenCalledWith('board-a', 'node-order')
  })

  it('opens a board-scoped directory with optional filters collapsed', async () => {
    vi.spyOn(modelExplorerApi, 'objects').mockResolvedValue([objects[0]])
    vi.spyOn(modelExplorerApi, 'neighborhood').mockResolvedValue({ ...neighborhood, boardId: 'board-b' })
    render(<ModelExplorerDialog projectId="project" boards={boards} currentBoardId="board-a" knownObjects={objects} modelObjectCount={200} initialBoardId="board-b" onClose={() => undefined} onOpenPlacement={() => undefined} />)

    expect(screen.getByRole('button', { name: 'Filters (1)' })).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByLabelText('Scope')).not.toBeInTheDocument()
    expect(screen.getByText(/Board scope:/)).toHaveTextContent('Reporting hierarchy')
    await waitFor(() => expect(modelExplorerApi.objects).toHaveBeenCalledWith('project', expect.objectContaining({ boardId: 'board-b', limit: 100 })))

    fireEvent.click(screen.getByRole('button', { name: 'Filters (1)' }))
    expect(screen.getByLabelText('Scope')).toHaveValue('board-b')
    fireEvent.click(await screen.findByRole('button', { name: /Order/ }))
    await waitFor(() => expect(modelExplorerApi.neighborhood).toHaveBeenCalledWith('project', expect.objectContaining({ focusObjectId: 'order', boardId: 'board-b' })))
  })

  it('provides help, a complete list view, navigation, and explicit lineage selection', async () => {
    const load = vi.spyOn(modelExplorerApi, 'neighborhood').mockImplementation(async (_projectId, options) => ({
      ...neighborhood,
      view: options.view,
      boardId: options.view === 'lineage' ? options.boardId || null : null,
      focusObjectId: options.focusObjectId,
    }))
    render(<ModelExplorerDialog projectId="project" boards={boards} currentBoardId="board-a" knownObjects={objects} modelObjectCount={2} initialObjectId="order" onClose={() => undefined} onOpenPlacement={() => undefined} />)

    expect(await screen.findByRole('group', { name: 'Relationship diagram for Order' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Help' }))
    expect(screen.getByRole('region', { name: 'How model exploration works' })).toHaveTextContent('Each object appears once')

    fireEvent.click(screen.getByRole('button', { name: 'List' }))
    expect(screen.getByText('Requires')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: /Payment/ }))
    await waitFor(() => expect(load).toHaveBeenLastCalledWith('project', expect.objectContaining({ focusObjectId: 'payment' })))

    fireEvent.click(screen.getByRole('button', { name: 'Lineage' }))
    await waitFor(() => expect(load).toHaveBeenLastCalledWith('project', expect.objectContaining({ view: 'lineage', boardId: 'board-a' })))
    fireEvent.click(screen.getByRole('button', { name: 'Filters' }))
    fireEvent.change(screen.getByLabelText('Lineage board'), { target: { value: 'board-b' } })
    await waitFor(() => expect(load).toHaveBeenLastCalledWith('project', expect.objectContaining({ view: 'lineage', boardId: 'board-b' })))
  })

  it('does not substitute a different board when a saved lineage board is unavailable', async () => {
    const load = vi.spyOn(modelExplorerApi, 'neighborhood').mockRejectedValue(new Error('Board not found'))
    render(<ModelExplorerDialog projectId="project" boards={boards} currentBoardId="board-a" knownObjects={objects} modelObjectCount={2} initialObjectId="order" initialView="lineage" initialLineageBoardId="removed-board" onClose={() => undefined} onOpenPlacement={() => undefined} />)

    expect(await screen.findByText('The saved lineage board is no longer available to you. Choose another permitted board.')).toBeVisible()
    expect(load).toHaveBeenCalledWith('project', expect.objectContaining({ view: 'lineage', boardId: 'removed-board' }))
    fireEvent.click(screen.getByRole('button', { name: 'Choose another board' }))
    expect(screen.getByLabelText('Lineage board')).toHaveValue('removed-board')
  })

  it('uses the complete list for a multi-level neighbourhood', async () => {
    vi.spyOn(modelExplorerApi, 'neighborhood').mockResolvedValue({
      ...neighborhood,
      depth: 2,
      objects: [
        ...neighborhood.objects,
        { id: 'settlement', name: 'Settlement', objectType: 'business_record', hop: 2, placements: [] },
      ],
      relationships: [
        ...neighborhood.relationships,
        { ...neighborhood.relationships[0], id: 'payment-settlement', sourceObjectId: 'payment', targetObjectId: 'settlement' },
      ],
      counts: { totalObjects: 3, totalRelationships: 2, returnedObjects: 3, returnedRelationships: 2 },
    })
    render(<ModelExplorerDialog projectId="project" boards={boards} currentBoardId="board-a" knownObjects={objects} modelObjectCount={2} initialObjectId="order" onClose={() => undefined} onOpenPlacement={() => undefined} />)

    expect(await screen.findByText('List view shows every returned relationship in this multi-level neighbourhood. Use 1 level for a diagram.')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Diagram' })).toBeDisabled()
    expect(screen.queryByRole('group', { name: /Relationship diagram/ })).not.toBeInTheDocument()
    expect(screen.getByText('Settlement')).toBeVisible()
  })

  it('clears an open search before Escape closes the explorer', async () => {
    vi.spyOn(modelExplorerApi, 'objects').mockResolvedValue(objects)
    const close = vi.fn()
    render(<ModelExplorerDialog projectId="project" boards={boards} currentBoardId="board-a" knownObjects={objects} modelObjectCount={200} onClose={close} onOpenPlacement={() => undefined} />)
    const search = screen.getByRole('combobox', { name: 'Find a model object' })
    fireEvent.change(search, { target: { value: 'or' } })
    await waitFor(() => expect(screen.getByRole('option', { name: /Order/ })).toBeVisible())

    fireEvent.keyDown(search, { key: 'Escape' })

    expect(search).toHaveValue('')
    expect(screen.getByRole('dialog', { name: 'Explore model' })).toBeVisible()
    expect(close).not.toHaveBeenCalled()
  })

  it('keeps the item filter available and ranks an exact name first', async () => {
    const exact: ModelObject = { ...objects[0], id: 'paylocity-item', object_type: 'item', name: 'Paylocity (1)' }
    const activity: ModelObject = { ...objects[0], id: 'paylocity-activity', name: 'Review Paylocity (1) setup' }
    vi.spyOn(modelExplorerApi, 'objects').mockResolvedValue([activity, exact])
    render(<ModelExplorerDialog projectId="project" boards={boards} currentBoardId="board-a" knownObjects={objects} modelObjectCount={200} onClose={() => undefined} onOpenPlacement={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Filters' }))
    expect(within(screen.getByLabelText('Starting object type')).getByRole('option', { name: 'item' })).toBeVisible()

    fireEvent.change(screen.getByRole('combobox', { name: 'Find a model object' }), { target: { value: 'Paylocity (1)' } })
    const results = await screen.findByRole('listbox', { name: 'Model object search results' })
    await waitFor(() => expect(within(results).getAllByRole('option')).toHaveLength(2))
    expect(within(results).getAllByRole('option')[0]).toHaveTextContent('Paylocity (1)item')
  })
})
