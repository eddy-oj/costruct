import type { CanvasOperation } from './diff'
import type { BoardDocument } from '../../types'

export const MAX_CANVAS_OPERATIONS_PER_BATCH = 900
export const MAX_CANVAS_OPERATION_REQUEST_BYTES = 8 * 1024 * 1024

// The request also contains a UUID, a board revision, and JSON punctuation.
// Reserve more than their maximum encoded size so the wire body stays below
// the byte budget even when an operation contains non-ASCII text.
const REQUEST_ENVELOPE_BYTES = 256
const encoder = new TextEncoder()

export class CanvasOperationTooLargeError extends Error {
  readonly status = 413

  constructor() {
    super('A single canvas change is too large to save. Reduce its content and try again.')
    this.name = 'CanvasOperationTooLargeError'
  }
}

const LAYOUT_ONLY_NODE_FIELDS = new Set([
  'x', 'y', 'width', 'height', 'layer_index', 'lift', 'sort_order',
])
const LAYOUT_ONLY_EDGE_FIELDS = new Set(['waypoints', 'routing', 'sort_order'])

export function canvasOperationsAffectModelObjectCatalogue(operations: readonly CanvasOperation[]): boolean {
  return operations.some((operation) => {
    if (operation.action !== 'update') return true
    const keys = Object.keys(operation.data || {})
    const layoutFields = operation.entity === 'node' ? LAYOUT_ONLY_NODE_FIELDS : LAYOUT_ONLY_EDGE_FIELDS
    return !keys.length || keys.some((key) => !layoutFields.has(key))
  })
}

export function partitionCanvasOperationBatches(operations: readonly CanvasOperation[]): CanvasOperation[][] {
  const batches: CanvasOperation[][] = []
  let batch: CanvasOperation[] = []
  let bytes = REQUEST_ENVELOPE_BYTES
  for (const operation of operations) {
    const operationBytes = encoder.encode(JSON.stringify(operation)).byteLength
    if (REQUEST_ENVELOPE_BYTES + operationBytes > MAX_CANVAS_OPERATION_REQUEST_BYTES) {
      throw new CanvasOperationTooLargeError()
    }
    if (batch.length && (
      batch.length >= MAX_CANVAS_OPERATIONS_PER_BATCH
      || bytes + 1 + operationBytes > MAX_CANVAS_OPERATION_REQUEST_BYTES
    )) {
      batches.push(batch)
      batch = []
      bytes = REQUEST_ENVELOPE_BYTES
    }
    bytes += (batch.length ? 1 : 0) + operationBytes
    batch.push(operation)
  }
  if (batch.length) batches.push(batch)
  return batches
}

export interface CanvasOperationBatchResult {
  revision: number
  nodes: Array<{ id: string; model_object_id?: string | null }>
  edges: Array<{ id: string; model_object_id?: string | null }>
  deletedIds: string[]
}

export function applyCommittedCanvasBatch(
  baseline: BoardDocument | null,
  local: BoardDocument,
  sent: BoardDocument,
  operations: readonly CanvasOperation[],
  result: CanvasOperationBatchResult,
): void {
  local.revision = result.revision
  for (const canonical of result.nodes) {
    if (local.nodes[canonical.id]) local.nodes[canonical.id].model_object_id = canonical.model_object_id
    if (sent.nodes[canonical.id]) sent.nodes[canonical.id].model_object_id = canonical.model_object_id
  }
  for (const canonical of result.edges) {
    if (local.edges[canonical.id]) local.edges[canonical.id].model_object_id = canonical.model_object_id
    if (sent.edges[canonical.id]) sent.edges[canonical.id].model_object_id = canonical.model_object_id
  }
  if (!baseline) return
  for (const operation of operations) {
    if (operation.entity === 'node') {
      if (operation.action === 'delete') delete baseline.nodes[operation.id]
      else if (sent.nodes[operation.id]) baseline.nodes[operation.id] = structuredClone(sent.nodes[operation.id])
    } else if (operation.action === 'delete') delete baseline.edges[operation.id]
    else if (sent.edges[operation.id]) baseline.edges[operation.id] = structuredClone(sent.edges[operation.id])
  }
  baseline.revision = result.revision
}

export async function commitCanvasOperationBatches(
  boardId: string,
  operations: readonly CanvasOperation[],
  baseRevision: number,
  send: (boardId: string, payload: { clientRequestId: string; baseRevision: number; operations: CanvasOperation[] }) => Promise<CanvasOperationBatchResult>,
  onCommitted: (operations: readonly CanvasOperation[], result: CanvasOperationBatchResult) => void,
): Promise<CanvasOperationBatchResult> {
  const batches = partitionCanvasOperationBatches(operations)
  const combined: CanvasOperationBatchResult = { revision: baseRevision, nodes: [], edges: [], deletedIds: [] }
  for (const batch of batches) {
    const result = await send(boardId, {
      clientRequestId: crypto.randomUUID(),
      baseRevision: combined.revision,
      operations: batch,
    })
    combined.revision = result.revision
    combined.nodes.push(...result.nodes)
    combined.edges.push(...result.edges)
    combined.deletedIds.push(...result.deletedIds)
    onCommitted(batch, result)
  }
  return combined
}
