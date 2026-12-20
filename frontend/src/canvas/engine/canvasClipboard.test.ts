import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../../types'
import { buildCanvasClipboardEnvelope, modelObjectIdsForNewItemPaste, rehydrateCanvasClipboard } from './canvasClipboard'

const node = (id: string, overrides: Partial<CanvasNode> = {}): CanvasNode => ({
  id, board_id: 'board-a', node_type: 'rect', x: 10, y: 20, width: 120, height: 80,
  style: {}, label: { text: id }, layer_index: 0, lift: 0, parent_node_id: null,
  locked: false, hidden: false, payload: {}, sort_order: 0, revision: 2, ...overrides,
})

const board = (nodes: CanvasNode[], edges: CanvasEdge[] = []): BoardDocument => ({
  id: 'board-a', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [{ id: 'layer', name: 'Ground' }],
  nodes: Object.fromEntries(nodes.map((item) => [item.id, item])),
  edges: Object.fromEntries(edges.map((item) => [item.id, item])),
  order: [...nodes.map((item) => item.id), ...edges.map((item) => item.id)],
})

afterEach(() => vi.unstubAllGlobals())

describe('canvas clipboard', () => {
  it('copies selected hierarchy containers with descendants and internal edges', () => {
    const group = node('group', { node_type: 'container' })
    const child = node('child', { x: 80, y: 90, parent_node_id: group.id })
    const peer = node('peer', { x: 220, y: 90 })
    const edge: CanvasEdge = {
      id: 'edge', board_id: 'board-a', source_node_id: child.id, target_node_id: peer.id,
      source: {}, target: {}, waypoints: [], routing: 'straight', style: {}, label: '', directed: false,
      rewirable: true, sort_order: 3, revision: 0,
    }
    const envelope = buildCanvasClipboardEnvelope(board([group, child, peer], [edge]), { nodes: new Set([group.id, peer.id]), edges: new Set() }, 'project')!

    expect(envelope.nodes.map((entry) => entry.sourceId)).toEqual(['group', 'child', 'peer'])
    expect(envelope.edges).toHaveLength(1)
    expect(envelope.nodes.find((entry) => entry.sourceId === 'child')?.relX).toBe(70)
  })

  it('pastes visual nodes with fresh ids while retaining an ordinary catalogue reference', () => {
    vi.stubGlobal('crypto', { randomUUID: vi.fn().mockReturnValueOnce('new-shape').mockReturnValueOnce('new-item') })
    const shape = node('shape', { model_object_id: 'aesthetic-model' })
    const item = node('item', {
      node_type: 'icon', x: 180, model_object_id: 'catalogue-item',
      payload: { modelObjectReference: true, modelObjectType: 'item' },
    })
    const envelope = buildCanvasClipboardEnvelope(board([shape, item]), { nodes: new Set(['shape', 'item']), edges: new Set() }, 'project')!
    const pasted = rehydrateCanvasClipboard(envelope, { board: board([]), point: { x: 500, y: 600 }, activeLayer: 0 })

    expect(pasted.nodes[0]).toMatchObject({ id: 'new-shape', x: 500, y: 600, revision: 0 })
    expect(pasted.nodes[0].model_object_id).toBeUndefined()
    expect(pasted.nodes[1]).toMatchObject({ id: 'new-item', x: 670, model_object_id: 'catalogue-item' })
  })

  it('pastes an attached rectangle as detached when its parent was not copied', () => {
    vi.stubGlobal('crypto', { randomUUID: vi.fn().mockReturnValue('new-child') })
    const parent = node('parent')
    const child = node('child', {
      x: 80,
      y: 90,
      parent_node_id: parent.id,
      payload: { parentRelation: 'visual_attachment' },
    })
    const envelope = buildCanvasClipboardEnvelope(board([parent, child]), { nodes: new Set([child.id]), edges: new Set() }, 'project')!
    const pasted = rehydrateCanvasClipboard(envelope, { board: board([]), point: { x: 500, y: 600 }, activeLayer: 0 })

    expect(pasted.nodes).toHaveLength(1)
    expect(pasted.nodes[0]).toMatchObject({ id: 'new-child', parent_node_id: null, payload: {} })
  })

  it('retains attachment hierarchy when the parent is copied with its child', () => {
    vi.stubGlobal('crypto', { randomUUID: vi.fn().mockReturnValueOnce('new-parent').mockReturnValueOnce('new-child') })
    const parent = node('parent')
    const child = node('child', {
      x: 80,
      y: 90,
      parent_node_id: parent.id,
      payload: { parentRelation: 'visual_attachment' },
    })
    const envelope = buildCanvasClipboardEnvelope(board([parent, child]), { nodes: new Set([parent.id]), edges: new Set() }, 'project')!
    const pasted = rehydrateCanvasClipboard(envelope, { board: board([]), point: { x: 500, y: 600 }, activeLayer: 0 })

    expect(pasted.nodes[1]).toMatchObject({
      id: 'new-child',
      parent_node_id: 'new-parent',
      payload: { parentRelation: 'visual_attachment' },
    })
  })

  it('remaps duplicated catalogue items and uses their unique backend names', () => {
    vi.stubGlobal('crypto', { randomUUID: vi.fn().mockReturnValue('new-node') })
    const item = node('item', {
      node_type: 'icon', model_object_id: 'catalogue-item', label: { text: 'Platform' },
      payload: { modelObjectReference: true, modelObjectType: 'item' },
    })
    const envelope = buildCanvasClipboardEnvelope(board([item]), { nodes: new Set(['item']), edges: new Set() }, 'project')!
    expect(modelObjectIdsForNewItemPaste(envelope)).toEqual(['catalogue-item'])

    const pasted = rehydrateCanvasClipboard(envelope, {
      board: board([]), point: { x: 30, y: 40 }, activeLayer: 0,
      duplicatedModelObjects: { 'catalogue-item': { id: 'copied-item', name: 'Platform (Copy)' } },
    })
    expect(pasted.nodes[0]).toMatchObject({ model_object_id: 'copied-item', label: { text: 'Platform (Copy)' } })
  })

  it('does not offer generic copy for managed timeline nodes', () => {
    const timeline = node('timeline', { node_type: 'timeline' })
    expect(buildCanvasClipboardEnvelope(board([timeline]), { nodes: new Set(['timeline']), edges: new Set() }, 'project')).toBeNull()
  })

  it('does not copy legacy visual-group containers', () => {
    const group = node('group', { node_type: 'container', payload: { visualGroup: true, visualGroupVersion: 1 } })
    const child = node('child', { parent_node_id: group.id })
    expect(buildCanvasClipboardEnvelope(board([group, child]), { nodes: new Set([group.id]), edges: new Set() }, 'project')).toBeNull()
  })
})
