import { expect, it, vi } from 'vitest'
import type { CanvasOperation } from './diff'
import type { BoardDocument, CanvasNode } from '../../types'
import {
  applyCommittedCanvasBatch,
  canvasOperationsAffectModelObjectCatalogue,
  CanvasOperationTooLargeError,
  MAX_CANVAS_OPERATION_REQUEST_BYTES,
  MAX_CANVAS_OPERATIONS_PER_BATCH,
  commitCanvasOperationBatches,
  partitionCanvasOperationBatches,
} from './operationBatches'

const move = (index: number): CanvasOperation => ({
  entity: 'node', action: 'update', id: `node-${index}`, data: { x: index, y: index + 1 },
})

it('does not reload the project catalogue for layout-only saves', () => {
  expect(canvasOperationsAffectModelObjectCatalogue([move(1)])).toBe(false)
  expect(canvasOperationsAffectModelObjectCatalogue([{
    entity: 'edge', action: 'update', id: 'edge-1', data: { waypoints: [{ x: 1, y: 2 }] },
  }])).toBe(false)
  expect(canvasOperationsAffectModelObjectCatalogue([{
    entity: 'node', action: 'update', id: 'node-1', data: { label: { text: 'Renamed' } },
  }])).toBe(true)
  expect(canvasOperationsAffectModelObjectCatalogue([{
    entity: 'node', action: 'update', id: 'node-1', data: { parent_node_id: 'parent-1' },
  }])).toBe(true)
  expect(canvasOperationsAffectModelObjectCatalogue([{
    entity: 'node', action: 'create', id: 'node-2', data: { node_type: 'rect' },
  }])).toBe(true)
})

it('keeps ordered requests below both limits and chains revisions', async () => {
  const operations = Array.from({ length: 2_005 }, (_, index) => move(index))
  const batches = partitionCanvasOperationBatches(operations)
  expect(batches.map((batch) => batch.length)).toEqual([900, 900, 205])
  expect(batches.flat()).toEqual(operations)
  const send = vi.fn(async (_boardId: string, payload: { baseRevision: number; operations: CanvasOperation[] }) => ({
    revision: payload.baseRevision + 1, nodes: [], edges: [], deletedIds: [],
  }))
  const committed: number[] = []
  const result = await commitCanvasOperationBatches('board', operations, 7, send, (batch) => committed.push(batch.length))
  expect(send.mock.calls.map(([, payload]) => payload.baseRevision)).toEqual([7, 8, 9])
  expect(committed).toEqual([900, 900, 205])
  expect(result.revision).toBe(10)
  expect(batches.every((batch) => batch.length <= MAX_CANVAS_OPERATIONS_PER_BATCH)).toBe(true)
})

it('splits on encoded bytes and rejects an oversized single operation before sending', () => {
  const operations = Array.from({ length: 4 }, (_, index) => ({
    ...move(index), data: { payload: 'é'.repeat(1_500_000) },
  }))
  const batches = partitionCanvasOperationBatches(operations)
  expect(batches.map((batch) => batch.length)).toEqual([2, 2])
  for (const batch of batches) {
    const body = JSON.stringify({ clientRequestId: crypto.randomUUID(), baseRevision: 123, operations: batch })
    expect(new TextEncoder().encode(body).byteLength).toBeLessThan(MAX_CANVAS_OPERATION_REQUEST_BYTES)
  }
  expect(() => partitionCanvasOperationBatches([{ ...move(1), data: { payload: 'x'.repeat(9_000_000) } }]))
    .toThrow(CanvasOperationTooLargeError)
})

it('reports only successfully committed prefixes when a later batch fails', async () => {
  const operations = Array.from({ length: 1_100 }, (_, index) => move(index))
  const committed: CanvasOperation[] = []
  let attempts = 0
  await expect(commitCanvasOperationBatches('board', operations, 4, async (_boardId, payload) => {
    attempts += 1
    if (attempts === 2) throw new Error('request rejected')
    return { revision: payload.baseRevision + 1, nodes: [], edges: [], deletedIds: [] }
  }, (batch) => committed.push(...batch))).rejects.toThrow('request rejected')
  expect(attempts).toBe(2)
  expect(committed).toEqual(operations.slice(0, 900))
})

it('advances the local baseline only for a committed batch', () => {
  const node = (id: string, x: number): CanvasNode => ({
    id, board_id: 'board', node_type: 'rect', x, y: 0, width: 100, height: 60,
    style: {}, label: { text: id }, layer_index: 0, lift: 0, parent_node_id: null,
    locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
  })
  const baseline: BoardDocument = {
    id: 'board', name: 'Board', revision: 4,
    camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
    layers: [], nodes: { first: node('first', 0), second: node('second', 50) }, edges: {}, order: ['first', 'second'],
  }
  const local = structuredClone(baseline)
  local.nodes.first.x = 100
  local.nodes.second.x = 150
  const sent = structuredClone(local)
  applyCommittedCanvasBatch(baseline, local, sent, [{ ...move(0), id: 'first' }], {
    revision: 5, nodes: [{ id: 'first', model_object_id: 'canonical-first' }], edges: [], deletedIds: [],
  })
  expect(baseline.revision).toBe(5)
  expect(baseline.nodes.first.x).toBe(100)
  expect(baseline.nodes.first.model_object_id).toBe('canonical-first')
  expect(local.nodes.first.model_object_id).toBe('canonical-first')
  expect(baseline.nodes.second.x).toBe(50)
})
