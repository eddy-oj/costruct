import type { BoardSnapshotDetails, CanvasNode } from '../types'
import { api } from '../api'
import type { CanvasStore } from './engine/store'

// The details endpoint accepts at most 100 node IDs. Using that full batch and
// pacing successive calls keeps large-board buffering below the public API
// request rate while the isolated hydration service does the heavy work.
export const BACKGROUND_DETAIL_BATCH_SIZE = 100
export const BACKGROUND_DETAIL_BATCH_INTERVAL_MS = 300
export const BACKGROUND_DETAIL_RETRY_DELAYS_MS = [500, 1_000, 2_000] as const

export function backgroundDetailBatches(nodeIds: string[]): string[][] {
  const batches: string[][] = []
  for (let offset = 0; offset < nodeIds.length; offset += BACKGROUND_DETAIL_BATCH_SIZE) {
    batches.push(nodeIds.slice(offset, offset + BACKGROUND_DETAIL_BATCH_SIZE))
  }
  return batches
}

type RequestError = Error & { status?: number }

export async function fetchBackgroundSnapshotDetailsWithRetry(options: {
  boardId: string
  boardRevision: number
  nodeIds: string[]
  signal?: AbortSignal
  cancelled: () => boolean
  fetchDetails?: typeof api.backgroundSnapshotDetails
  wait?: (milliseconds: number) => Promise<void>
}): Promise<BoardSnapshotDetails> {
  const {
    boardId, boardRevision, nodeIds, signal, cancelled,
    fetchDetails = api.backgroundSnapshotDetails,
    wait = (milliseconds) => new Promise<void>((resolve) => window.setTimeout(resolve, milliseconds)),
  } = options
  for (let attempt = 0; ; attempt += 1) {
    if (cancelled() || signal?.aborted) throw new DOMException('Background hydration cancelled', 'AbortError')
    try {
      return await fetchDetails(boardId, boardRevision, nodeIds, signal)
    } catch (error) {
      const status = (error as RequestError)?.status
      const delay = BACKGROUND_DETAIL_RETRY_DELAYS_MS[attempt]
      if ((status !== 429 && status !== 503) || delay === undefined) throw error
      await wait(delay)
    }
  }
}

export function shouldHydrateSnapshotNodeInBackground(node: CanvasNode | undefined): boolean {
  // Database roots contain the source schema and per-view layout. They are
  // editor-only and can be much larger than all of their visible children;
  // selected-object hydration loads them on demand instead.
  return node?.node_type !== 'dbmlDatabase'
}

export function applySnapshotDetails(store: CanvasStore, details: BoardSnapshotDetails): string[] {
  const current = store.data.snapshot
  const nodesById = new Map(current.nodes.map((node) => [node.id, node]))
  const hydratedNodes = details.nodes.map((node) => {
    const existing = nodesById.get(node.id)
    if (details.hydration !== 'essential' || !existing) return node
    return {
      ...existing,
      ...node,
      style: { ...existing.style, ...node.style },
      label: { ...existing.label, ...node.label },
      payload: { ...existing.payload, ...node.payload },
    }
  })
  hydratedNodes.forEach((node) => nodesById.set(node.id, node))
  const definitionsById = new Map((current.bpmnDefinitions || []).map((definition) => [definition.id, definition]))
  details.bpmnDefinitions.forEach((definition) => definitionsById.set(definition.id, definition))
  const hydratedIds = new Set(hydratedNodes.map((node) => node.id))
  const completedIds = details.hydration === 'essential' ? new Set<string>() : hydratedIds
  store.actions.reconcileCanonicalNodes(hydratedNodes, details.boardRevision)
  store.actions.loadSnapshot({
    ...current,
    nodes: [...nodesById.values()],
    bpmnDefinitions: [...definitionsById.values()],
    detailsDeferred: (current.detailsDeferred || []).filter((id) => !completedIds.has(id)),
    contentLinksDeferred: (current.contentLinksDeferred || []).filter((id) => !completedIds.has(id)),
  })
  return [...hydratedIds]
}

export async function refreshStalePaintSnapshot(options: {
  store: CanvasStore
  boardId: string
  signal?: AbortSignal
  cancelled: () => boolean
  onSnapshot: (snapshot: CanvasStore['data']['snapshot']) => void
  fetchSnapshot?: typeof api.backgroundPaintSnapshot
}): Promise<boolean> {
  const {
    store, boardId, signal, cancelled, onSnapshot,
    fetchSnapshot = api.backgroundPaintSnapshot,
  } = options
  const current = store.data.snapshot
  if (!current.paintStale || !current.currentBoardRevision) return false
  const snapshot = await fetchSnapshot(boardId, signal)
  if (cancelled() || signal?.aborted) return false
  if (snapshot.board.revision !== current.currentBoardRevision) return false
  onSnapshot(snapshot)
  return true
}

export async function hydrateSelectedSnapshotDetails(options: {
  store: CanvasStore
  boardId: string
  selectedIds: Iterable<string>
  inFlight: Set<string>
  hydrated: Set<string>
  fetchDetails: (boardId: string, boardRevision: number, nodeIds: string[], includeAncestors?: boolean, detailLevel?: 'essential' | 'complete') => Promise<BoardSnapshotDetails>
  fetchCompleteDetails?: (boardId: string, boardRevision: number, nodeIds: string[]) => Promise<BoardSnapshotDetails>
  apply: (details: BoardSnapshotDetails) => void
}): Promise<void> {
  const {
    store, boardId, selectedIds, inFlight, hydrated, fetchDetails,
    fetchCompleteDetails = api.backgroundSelectedSnapshotDetails,
    apply,
  } = options
  const deferred = new Set(store.data.snapshot.detailsDeferred || [])
  const requested = new Set<string>()
  for (const selectedId of selectedIds) {
    if (deferred.has(selectedId) && !hydrated.has(selectedId) && !inFlight.has(selectedId)) requested.add(selectedId)
  }
  // The endpoint adds the ancestor chain in one query sequence. Keeping only
  // selected IDs here prevents a multi-selection from redundantly expanding
  // the same multi-megabyte DBML parent many times.
  const ids = [...requested].slice(0, 20)
  if (!ids.length) return
  ids.forEach((id) => inFlight.add(id))
  try {
    const details = await fetchDetails(boardId, store.doc.board.revision, ids, true, 'essential')
    if (details.boardRevision === store.doc.board.revision) apply(details)
    const complete = await fetchCompleteDetails(boardId, store.doc.board.revision, ids)
    if (complete.boardRevision === store.doc.board.revision) apply(complete)
  } finally {
    ids.forEach((id) => inFlight.delete(id))
  }
}

export async function hydrateBoardAfterPaint(options: {
  boardId: string
  projectId: string
  store: CanvasStore
  cancelled: () => boolean
  prioritizedNodeIds: Iterable<string>
  signal?: AbortSignal
  onDetails: (details: BoardSnapshotDetails) => void
  onSnapshot: (snapshot: CanvasStore['data']['snapshot']) => void
  onComplete: () => void
}): Promise<void> {
  const { boardId, projectId, store, cancelled, prioritizedNodeIds, signal, onDetails, onSnapshot, onComplete } = options
  const waitForIdle = () => new Promise<void>((resolve) => {
    if (typeof window.requestIdleCallback === 'function') {
      window.requestIdleCallback(() => resolve(), { timeout: 500 })
    } else {
      window.setTimeout(resolve, 16)
    }
  })
  const hydrateDeferredNodes = async () => {
    if (store.data.snapshot.projection !== 'paint') return
    const deferred = new Set(store.data.snapshot.detailsDeferred || [])
    const nodeDepth = (id: string) => {
      let depth = 0
      let node: CanvasNode | undefined = store.doc.board.nodes[id]
      const seen = new Set<string>()
      while (node?.parent_node_id && depth < 12 && !seen.has(node.id)) {
        seen.add(node.id)
        depth += 1
        node = store.doc.board.nodes[node.parent_node_id]
      }
      return depth
    }
    const priorityIds = [...prioritizedNodeIds].filter((id) => deferred.has(id))
    const priorityAncestors = priorityIds.flatMap((id) => {
      const lineage: string[] = []
      let node: CanvasNode | undefined = store.doc.board.nodes[id]
      for (let depth = 0; node && depth < 12; depth += 1) {
        if (deferred.has(node.id)) lineage.unshift(node.id)
        node = node.parent_node_id ? store.doc.board.nodes[node.parent_node_id] : undefined
      }
      return lineage
    })
    const orderedIds = [
      ...new Set([
        ...priorityAncestors,
        ...[...deferred].sort((left, right) => nodeDepth(left) - nodeDepth(right)),
      ]),
    ].filter((id) => shouldHydrateSnapshotNodeInBackground(store.doc.board.nodes[id]))
    const batches = backgroundDetailBatches(orderedIds)
    for (let batchIndex = 0; batchIndex < batches.length; batchIndex += 1) {
      if (cancelled()) return
      const remaining = new Set(store.data.snapshot.detailsDeferred || [])
      const nodeIds = batches[batchIndex].filter((id) => remaining.has(id))
      if (!nodeIds.length) continue
      const details = await fetchBackgroundSnapshotDetailsWithRetry({
        boardId,
        boardRevision: store.doc.board.revision,
        nodeIds,
        signal,
        cancelled,
      })
      if (cancelled() || details.boardRevision !== store.doc.board.revision) return
      onDetails(details)
      await waitForIdle()
      if (batchIndex < batches.length - 1) {
        await new Promise<void>((resolve) => window.setTimeout(resolve, BACKGROUND_DETAIL_BATCH_INTERVAL_MS))
      }
    }
  }
  await refreshStalePaintSnapshot({
    store,
    boardId,
    signal,
    cancelled,
    onSnapshot,
  })
  if (cancelled()) return
  await Promise.all([
    hydrateDeferredNodes().then(async () => {
      // Timeline task descriptions and deliverables are not node-scoped yet.
      // Keep the complete snapshot as a compatibility fallback only for boards
      // that need those records; DBML/BPMN/editor payloads use detail batches.
      if (cancelled() || store.data.snapshot.projection !== 'paint' || !store.data.snapshot.tasks.length) return
      await waitForIdle()
      const snapshot = await api.backgroundSnapshot(boardId, signal)
      if (!cancelled() && snapshot.board.revision === store.doc.board.revision) onSnapshot(snapshot)
    }),
    Promise.all([import('../dbml/sharedStructureApi'), import('../dbml/sharedStructure')]).then(async ([{ sharedStructureApi }, { sharedStructureNodeStatuses }]) => {
      if (cancelled()) return
      const audit = await sharedStructureApi.backgroundAudit(projectId, signal)
      if (!cancelled()) store.actions.setDbmlContractStatuses(sharedStructureNodeStatuses(audit, Object.values(store.doc.board.nodes)))
    }),
  ])
  if (!cancelled()) onComplete()
}
