import { jsonEqual } from './canvas/jsonEqual'
import type { BoardDocument } from './types'
import { applyCanvasObjectPatch, diffBoards, type CanvasObjectPatch, type CanvasOperation } from './canvas/engine/diff'

export interface BoardSyncChanges {
  operations: CanvasOperation[]
  cameraChanged: boolean
  nameChanged: boolean
  layersChanged: boolean
  hasContentChanges: boolean
  hasAnyChanges: boolean
  cameraOnly: boolean
}

export interface SavedConnectionNotice {
  sourceLabel: string
  targetLabel: string
}

const nodeDisplayLabel = (board: BoardDocument, nodeId: string) => {
  const value = board.nodes[nodeId]?.label?.text
  return typeof value === 'string' && value.trim() ? value.trim() : 'Item'
}

/** Describe the most recent local edge attachment after its save succeeds. */
export function savedConnectionNotice(
  baseline: BoardDocument,
  current: BoardDocument,
  operations: readonly CanvasOperation[],
): SavedConnectionNotice | null {
  for (const operation of [...operations].reverse()) {
    if (operation.entity !== 'edge' || operation.action === 'delete') continue
    const edge = current.edges[operation.id]
    if (!edge?.source_node_id || !edge.target_node_id) continue
    // Branches made by the tree tools (Add child, Add items) are part of the card being added, not a connection someone drew.
    if (edge.style?.treeBranch === true) continue
    const previous = baseline.edges[operation.id]
    if (previous?.source_node_id === edge.source_node_id && previous.target_node_id === edge.target_node_id) continue
    return {
      sourceLabel: nodeDisplayLabel(current, edge.source_node_id),
      targetLabel: nodeDisplayLabel(current, edge.target_node_id),
    }
  }
  return null
}

export interface RemoteBoardRefreshState {
  localEditAt: number
  localDataEditAt: number
  pendingDataMutations: number
  saving: boolean
  syncStatus: string
}

/**
 * A snapshot fetched for realtime reconciliation is stale if any local board
 * or catalogue edit started while the request was in flight. Checking only
 * pending mutations is insufficient because a fast local save can finish
 * before the older snapshot response arrives.
 */
export function remoteBoardRefreshCanApply(
  started: RemoteBoardRefreshState,
  current: RemoteBoardRefreshState,
): boolean {
  return current.pendingDataMutations === 0
    && !current.saving
    && current.syncStatus === 'saved'
    && current.localEditAt === started.localEditAt
    && current.localDataEditAt === started.localDataEditAt
}

/**
 * Camera position is local interaction state. Realtime board reconciliation
 * must not move this tab to a collaborator's (or another tab's) viewport.
 */
export function preserveLocalBoardCamera(
  remoteBoard: BoardDocument,
  localCamera: BoardDocument['camera'],
): BoardDocument {
  return { ...remoteBoard, camera: { ...localCamera } }
}

export function collaborationSocketConfig(
  projectId: string,
  accessToken: string,
  browserLocation: Pick<Location, 'protocol' | 'host'>,
) {
  const protocol = browserLocation.protocol === 'https:' ? 'wss:' : 'ws:'
  return {
    url: `${protocol}//${browserLocation.host}/api/v1/ws/projects/${projectId}`,
    protocols: ['costruct', `costruct.jwt.${accessToken}`],
  }
}

export function classifyBoardSyncChanges(baseline: BoardDocument, current: BoardDocument): BoardSyncChanges {
  const operations = diffBoards(baseline, current)
  const cameraChanged = !jsonEqual(baseline.camera, current.camera)
  const nameChanged = baseline.name !== current.name
  const layersChanged = !jsonEqual(baseline.layers, current.layers)
  const hasContentChanges = operations.length > 0 || nameChanged || layersChanged
  const hasAnyChanges = hasContentChanges || cameraChanged

  return {
    operations,
    cameraChanged,
    nameChanged,
    layersChanged,
    hasContentChanges,
    hasAnyChanges,
    cameraOnly: cameraChanged && !hasContentChanges,
  }
}

/**
 * Reapply only edits made after an in-flight save captured `captured` onto a
 * fresh authoritative board. Changes already present in `captured` are
 * intentionally discarded: they belong to the conflicted request. Field-level
 * rebasing keeps unrelated remote edits on an entity intact.
 */
export function rebaseBoardChanges(
  authoritative: BoardDocument,
  captured: BoardDocument,
  current: BoardDocument,
): BoardDocument {
  if (authoritative.id !== captured.id || captured.id !== current.id) {
    return structuredClone(authoritative)
  }
  const rebased = structuredClone(authoritative)
  const same = jsonEqual
  const operations = diffBoards(captured, current)

  for (const operation of operations) {
    const target = operation.entity === 'node' ? rebased.nodes : rebased.edges
    const before = operation.entity === 'node' ? captured.nodes[operation.id] : captured.edges[operation.id]
    const after = operation.entity === 'node' ? current.nodes[operation.id] : current.edges[operation.id]
    if (operation.action === 'delete') {
      delete target[operation.id]
      continue
    }
    if (!after) continue
    if (operation.action === 'create' || !target[operation.id] || !before) {
      target[operation.id] = structuredClone(after) as never
      continue
    }
    const authoritativeEntity = target[operation.id] as unknown as Record<string, unknown>
    const beforeEntity = before as unknown as Record<string, unknown>
    const afterEntity = after as unknown as Record<string, unknown>
    for (const field of Object.keys(operation.data || {})) {
      if (field === 'payload_patch' || field === 'style_patch') {
        const objectField = field === 'payload_patch' ? 'payload' : 'style'
        authoritativeEntity[objectField] = applyCanvasObjectPatch(authoritativeEntity[objectField], operation.data?.[field] as CanvasObjectPatch)
        continue
      }
      if (!same(beforeEntity[field], afterEntity[field])) {
        if (['style', 'label', 'payload', 'source', 'target'].includes(field) && beforeEntity[field] && afterEntity[field]
          && typeof beforeEntity[field] === 'object' && typeof afterEntity[field] === 'object') {
          const previous = beforeEntity[field] as Record<string, unknown>
          const next = afterEntity[field] as Record<string, unknown>
          const merged = { ...(authoritativeEntity[field] as Record<string, unknown>) }
          for (const key of new Set([...Object.keys(previous), ...Object.keys(next)])) {
            if (same(previous[key], next[key])) continue
            if (key in next) merged[key] = structuredClone(next[key])
            else delete merged[key]
          }
          authoritativeEntity[field] = merged
        } else authoritativeEntity[field] = structuredClone(afterEntity[field])
      }
    }
  }

  if (!same(captured.name, current.name)) rebased.name = current.name
  if (!same(captured.camera, current.camera)) rebased.camera = structuredClone(current.camera)
  if (!same(captured.layers, current.layers)) rebased.layers = structuredClone(current.layers)
  rebased.order = [...Object.values(rebased.nodes), ...Object.values(rebased.edges)]
    .sort((left, right) => left.sort_order - right.sort_order)
    .map((item) => item.id)
  return rebased
}
