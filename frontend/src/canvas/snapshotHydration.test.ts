import { describe, expect, it, vi } from 'vitest'
import type { BoardSnapshotDetails } from '../types'
import type { CanvasStore } from './engine/store'
import {
  BACKGROUND_DETAIL_BATCH_SIZE,
  BACKGROUND_DETAIL_RETRY_DELAYS_MS,
  applySnapshotDetails,
  backgroundDetailBatches,
  fetchBackgroundSnapshotDetailsWithRetry,
  hydrateSelectedSnapshotDetails,
  refreshStalePaintSnapshot,
  shouldHydrateSnapshotNodeInBackground,
} from './snapshotHydration'

describe('selected snapshot hydration', () => {
  it('loads selected editor data first and then restores complete background state', async () => {
    const fetchDetails = vi.fn(async (_boardId: string, boardRevision: number, nodeIds: string[], includeAncestors?: boolean, detailLevel?: 'essential' | 'complete'): Promise<BoardSnapshotDetails> => ({
      boardRevision,
      hydration: detailLevel,
      nodes: [],
      bpmnDefinitions: [],
    }))
    const store = {
      data: { snapshot: { detailsDeferred: ['root', 'child'] } },
      doc: { board: {
        revision: 7,
        nodes: {
          root: { id: 'root', parent_node_id: null },
          child: { id: 'child', parent_node_id: 'root' },
        },
      } },
    } as unknown as CanvasStore
    const apply = vi.fn()
    const fetchCompleteDetails = vi.fn(async (_boardId: string, boardRevision: number): Promise<BoardSnapshotDetails> => ({
      boardRevision,
      hydration: 'complete',
      nodes: [],
      bpmnDefinitions: [],
    }))

    await hydrateSelectedSnapshotDetails({
      store,
      boardId: 'board-1',
      selectedIds: ['child'],
      inFlight: new Set(),
      hydrated: new Set(),
      fetchDetails,
      fetchCompleteDetails,
      apply,
    })

    expect(fetchDetails).toHaveBeenCalledOnce()
    expect(fetchDetails).toHaveBeenCalledWith('board-1', 7, ['child'], true, 'essential')
    expect(fetchCompleteDetails).toHaveBeenCalledWith('board-1', 7, ['child'])
    expect(apply.mock.calls.map(([details]) => details.hydration)).toEqual(['essential', 'complete'])
  })

  it('keeps essential nodes deferred until complete background hydration arrives', () => {
    const loadSnapshot = vi.fn()
    const store = {
      data: { snapshot: {
        nodes: [{ id: 'root', payload: {} }],
        bpmnDefinitions: [],
        detailsDeferred: ['root'],
        contentLinksDeferred: ['root'],
      } },
      actions: { reconcileCanonicalNodes: vi.fn(), loadSnapshot },
    } as unknown as CanvasStore

    applySnapshotDetails(store, {
      boardRevision: 7,
      hydration: 'essential',
      nodes: [{ id: 'root', payload: { dbmlAppliedContent: 'Table users {}' } } as never],
      bpmnDefinitions: [],
    })
    expect(loadSnapshot.mock.calls[0][0].detailsDeferred).toEqual(['root'])
    expect(loadSnapshot.mock.calls[0][0].contentLinksDeferred).toEqual(['root'])

    applySnapshotDetails(store, {
      boardRevision: 7,
      hydration: 'complete',
      nodes: [{ id: 'root', payload: { dbmlVersions: [] } } as never],
      bpmnDefinitions: [],
    })
    expect(loadSnapshot.mock.calls[1][0].detailsDeferred).toEqual([])
    expect(loadSnapshot.mock.calls[1][0].contentLinksDeferred).toEqual([])
  })

  it('merges essential editor data without dropping paint styles', () => {
    const loadSnapshot = vi.fn()
    const reconcileCanonicalNodes = vi.fn()
    const store = {
      data: { snapshot: {
        nodes: [{ id: 'root', style: { fill: '#123456' }, label: { text: 'Database' }, payload: { dbmlDatabase: true } }],
        bpmnDefinitions: [],
        detailsDeferred: ['root'],
      } },
      actions: { reconcileCanonicalNodes, loadSnapshot },
    } as unknown as CanvasStore

    applySnapshotDetails(store, {
      boardRevision: 7,
      hydration: 'essential',
      nodes: [{ id: 'root', style: {}, label: { text: 'Database' }, payload: { dbmlAppliedContent: 'Table users {}' } } as never],
      bpmnDefinitions: [],
    })

    expect(reconcileCanonicalNodes.mock.calls[0][0][0].style).toEqual({ fill: '#123456' })
    expect(loadSnapshot.mock.calls[0][0].nodes[0].payload).toEqual({ dbmlDatabase: true, dbmlAppliedContent: 'Table users {}' })
  })

  it('keeps editor-only database roots out of the background queue', () => {
    expect(shouldHydrateSnapshotNodeInBackground({ node_type: 'dbmlDatabase' } as never)).toBe(false)
    expect(shouldHydrateSnapshotNodeInBackground({ node_type: 'dbmlTable' } as never)).toBe(true)
    expect(shouldHydrateSnapshotNodeInBackground({ node_type: 'rectangle' } as never)).toBe(true)
  })

  it('restores a deferred image source through complete background hydration', () => {
    const loadSnapshot = vi.fn()
    const store = {
      data: { snapshot: {
        nodes: [{ id: 'image-1', node_type: 'image', payload: {} }],
        bpmnDefinitions: [],
        detailsDeferred: ['image-1'],
      } },
      actions: { reconcileCanonicalNodes: vi.fn(), loadSnapshot },
    } as unknown as CanvasStore

    applySnapshotDetails(store, {
      boardRevision: 7,
      hydration: 'complete',
      nodes: [{ id: 'image-1', node_type: 'image', payload: { src: 'data:image/png;base64,pixels' } } as never],
      bpmnDefinitions: [],
    })

    expect(loadSnapshot.mock.calls[0][0].nodes[0].payload.src).toBe('data:image/png;base64,pixels')
    expect(loadSnapshot.mock.calls[0][0].detailsDeferred).toEqual([])
  })
})

describe('background snapshot hydration', () => {
  it('replaces a stale paint revision through the isolated background endpoint', async () => {
    const refreshed = { board: { revision: 8 } } as CanvasStore['data']['snapshot']
    const fetchSnapshot = vi.fn(async () => refreshed)
    const onSnapshot = vi.fn()
    const store = {
      data: { snapshot: {
        paintStale: true,
        currentBoardRevision: 8,
        board: { revision: 7 },
      } },
    } as unknown as CanvasStore

    await expect(refreshStalePaintSnapshot({
      store,
      boardId: 'board-1',
      cancelled: () => false,
      onSnapshot,
      fetchSnapshot,
    })).resolves.toBe(true)

    expect(fetchSnapshot).toHaveBeenCalledWith('board-1', undefined)
    expect(onSnapshot).toHaveBeenCalledWith(refreshed)
  })

  it('uses the endpoint maximum without producing request floods', () => {
    const nodeIds = Array.from({ length: 205 }, (_, index) => `node-${index}`)
    const batches = backgroundDetailBatches(nodeIds)

    expect(BACKGROUND_DETAIL_BATCH_SIZE).toBe(100)
    expect(batches.map((batch) => batch.length)).toEqual([100, 100, 5])
    expect(batches.flat()).toEqual(nodeIds)
  })

  it('backs off and retries transient rate-limit responses', async () => {
    const result: BoardSnapshotDetails = { boardRevision: 7, nodes: [], bpmnDefinitions: [] }
    const fetchDetails = vi.fn()
      .mockRejectedValueOnce(Object.assign(new Error('rate limited'), { status: 503 }))
      .mockRejectedValueOnce(Object.assign(new Error('too many requests'), { status: 429 }))
      .mockResolvedValue(result)
    const wait = vi.fn(async () => undefined)

    await expect(fetchBackgroundSnapshotDetailsWithRetry({
      boardId: 'board-1', boardRevision: 7, nodeIds: ['node-1'], cancelled: () => false,
      fetchDetails, wait,
    })).resolves.toBe(result)

    expect(fetchDetails).toHaveBeenCalledTimes(3)
    expect(wait.mock.calls.map(([delay]) => delay)).toEqual(BACKGROUND_DETAIL_RETRY_DELAYS_MS.slice(0, 2))
  })

  it('does not retry non-rate-limit failures', async () => {
    const error = Object.assign(new Error('server failed'), { status: 500 })
    const fetchDetails = vi.fn().mockRejectedValue(error)
    const wait = vi.fn(async () => undefined)

    await expect(fetchBackgroundSnapshotDetailsWithRetry({
      boardId: 'board-1', boardRevision: 7, nodeIds: ['node-1'], cancelled: () => false,
      fetchDetails, wait,
    })).rejects.toBe(error)
    expect(fetchDetails).toHaveBeenCalledOnce()
    expect(wait).not.toHaveBeenCalled()
  })
})
