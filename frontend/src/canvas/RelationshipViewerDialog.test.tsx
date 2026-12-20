import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import type { CanvasNode, RelationshipNeighborhood } from '../types'
import { RelationshipViewerDialog } from './RelationshipViewerDialog'

const selected: CanvasNode = {
  id: 'selected', model_object_id: 'model-selected', board_id: 'board', node_type: 'icon',
  x: 0, y: 0, width: 120, height: 80, style: {}, label: { text: 'Platform' }, layer_index: 0,
  lift: 0, parent_node_id: null, locked: false, hidden: false, payload: { modelObjectReference: true }, sort_order: 0, revision: 0,
}

const neighborhood: RelationshipNeighborhood = {
  scope: 'board', depth: 1, startingNodeIds: ['selected'],
  truncated: false,
  counts: { totalNodes: 3, totalRelationships: 2, returnedNodes: 3, returnedRelationships: 2 },
  nodes: [
    { id: 'selected', boardId: 'board', boardName: 'Architecture', modelObjectId: 'model-selected', label: 'Platform', nodeType: 'icon', parentNodeId: null, hop: 0 },
    { id: 'application', boardId: 'board', boardName: 'Architecture', modelObjectId: 'model-app', label: 'Application', nodeType: 'icon', parentNodeId: 'selected', hop: 1 },
    { id: 'gateway', boardId: 'board', boardName: 'Architecture', modelObjectId: 'model-gateway', label: 'Gateway', nodeType: 'icon', parentNodeId: null, hop: 1 },
  ],
  relationships: [
    { id: 'contains', boardId: 'board', boardName: 'Architecture', source: 'selected', target: 'application', sourceModelObjectId: 'model-selected', targetModelObjectId: 'model-app', direction: 'source-to-target', label: 'Contains', hierarchical: true, kind: 'hierarchy', semanticType: 'catalogue-containment', bpmnType: null },
    { id: 'calls', boardId: 'board', boardName: 'Architecture', source: 'gateway', target: 'selected', sourceModelObjectId: 'model-gateway', targetModelObjectId: 'model-selected', direction: 'source-to-target', label: 'Calls', hierarchical: false, kind: 'ordinary', semanticType: 'connection', bpmnType: null },
  ],
}

afterEach(() => vi.restoreAllMocks())

describe('RelationshipViewerDialog', () => {
  it('loads a read-only neighborhood and supports scope, depth, direction, and text filters', async () => {
    const load = vi.spyOn(api, 'projectRelationships').mockImplementation(async (_projectId, options) => {
      const relationships = neighborhood.relationships.filter((item) => {
        if (options.direction === 'outgoing' && item.source !== 'selected') return false
        if (options.direction === 'incoming' && item.target !== 'selected') return false
        if (options.query && !`${item.label} ${neighborhood.nodes.find((node) => node.id === item.source)?.label || ''} ${neighborhood.nodes.find((node) => node.id === item.target)?.label || ''}`.toLowerCase().includes(options.query.toLowerCase())) return false
        return true
      })
      const included = new Set(['selected', ...relationships.flatMap((item) => [item.source, item.target]).filter((item): item is string => item !== null)])
      return { ...neighborhood, nodes: neighborhood.nodes.filter((item) => included.has(item.id)), relationships }
    })
    const navigate = vi.fn()
    render(<RelationshipViewerDialog projectId="project" boardId="board" node={selected} onClose={() => undefined} onNavigate={navigate} />)

    expect(await screen.findByRole('group', { name: 'Relationship diagram with 3 placements' })).toBeVisible()
    expect(load).toHaveBeenCalledWith('project', expect.objectContaining({ scope: 'board', depth: 1, nodeId: 'selected' }))

    fireEvent.click(screen.getByRole('button', { name: 'List' }))
    expect(screen.getByText('Contains')).toBeVisible()
    expect(screen.getByText('Calls')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: /Filters/ }))
    fireEvent.change(screen.getByLabelText('Direction'), { target: { value: 'outgoing' } })
    expect(await screen.findByText('Contains')).toBeVisible()
    await waitFor(() => expect(screen.queryByText('Calls')).not.toBeInTheDocument())

    fireEvent.change(screen.getByLabelText('Direction'), { target: { value: 'all' } })
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'gateway' } })
    expect(await screen.findByText('Calls')).toBeVisible()
    await waitFor(() => expect(screen.queryByText('Contains')).not.toBeInTheDocument())

    fireEvent.click(screen.getByRole('button', { name: 'Whole project' }))
    fireEvent.change(screen.getByLabelText('Neighbourhood'), { target: { value: '3' } })
    await waitFor(() => expect(load).toHaveBeenLastCalledWith('project', expect.objectContaining({ scope: 'project', depth: 3 })))

    fireEvent.click(screen.getByRole('button', { name: 'Open Gateway on Architecture' }))
    expect(navigate).toHaveBeenCalledWith('board', 'gateway')
  })
})
