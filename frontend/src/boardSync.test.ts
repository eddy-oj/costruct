import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge, CanvasNode } from './types'
import { classifyBoardSyncChanges, collaborationSocketConfig, preserveLocalBoardCamera, rebaseBoardChanges, remoteBoardRefreshCanApply, savedConnectionNotice } from './boardSync'

const board: BoardDocument = {
  id: 'board', name: 'Delivery board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: {}, edges: {}, order: [],
}

describe('board sync change classification', () => {
  it('classifies panning as a camera-only persistence change', () => {
    const current = structuredClone(board)
    current.camera.panX = 180
    current.camera.panY = -64

    expect(classifyBoardSyncChanges(board, current)).toMatchObject({
      cameraChanged: true,
      hasContentChanges: false,
      hasAnyChanges: true,
      cameraOnly: true,
      operations: [],
    })
  })

  it('keeps document edits on the visible content-sync path', () => {
    const current = structuredClone(board)
    current.name = 'Renamed board'
    current.camera.zoom = 1.5

    expect(classifyBoardSyncChanges(board, current)).toMatchObject({
      cameraChanged: true,
      nameChanged: true,
      hasContentChanges: true,
      hasAnyChanges: true,
      cameraOnly: false,
    })
  })
})

describe('saved connection notices', () => {
  it('describes a newly attached edge but ignores a free line', () => {
    const makeEdge = (id: string): CanvasEdge => ({
      id, board_id: board.id, source_node_id: null, target_node_id: null,
      source: { x: 10, y: 20 }, target: { x: 180, y: 20 }, waypoints: [],
      routing: 'straight', style: { stroke: '#38bdf8' }, label: '', directed: false,
      rewirable: true, sort_order: 0, revision: 0,
    })
    const baseline = structuredClone(board)
    baseline.nodes = {
      source: { id: 'source', board_id: 'board', model_object_id: null, source_model_object_id: null, node_type: 'rect', x: 0, y: 0, width: 100, height: 60, style: {}, label: { text: 'Source item' }, layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0 },
      target: { id: 'target', board_id: 'board', model_object_id: null, source_model_object_id: null, node_type: 'rect', x: 200, y: 0, width: 100, height: 60, style: {}, label: { text: 'Target item' }, layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 1, revision: 0 },
    }
    const current = structuredClone(baseline)
    current.edges.free = makeEdge('free')
    current.edges.connected = makeEdge('connected')
    current.edges.connected.source_node_id = 'source'
    current.edges.connected.target_node_id = 'target'

    expect(savedConnectionNotice(baseline, current, [
      { entity: 'edge', action: 'create', id: 'free', data: {} },
      { entity: 'edge', action: 'create', id: 'connected', data: {} },
    ])).toEqual({ sourceLabel: 'Source item', targetLabel: 'Target item' })
    expect(savedConnectionNotice(baseline, current, [
      { entity: 'edge', action: 'create', id: 'free', data: {} },
    ])).toBeNull()
    current.edges.connected.style = { ...current.edges.connected.style, treeBranch: true }
    expect(savedConnectionNotice(baseline, current, [
      { entity: 'edge', action: 'create', id: 'connected', data: {} },
    ])).toBeNull()
  })
})

describe('collaboration socket authentication', () => {
  it('keeps the access token out of the WebSocket URL', () => {
    const config = collaborationSocketConfig(
      'project-1', 'header.payload.signature',
      { protocol: 'https:', host: 'costruct.example.com' },
    )

    expect(config.url).toBe('wss://costruct.example.com/api/v1/ws/projects/project-1')
    expect(config.url).not.toContain('header.payload.signature')
    expect(config.protocols).toEqual(['costruct', 'costruct.jwt.header.payload.signature'])
  })
})

describe('realtime camera reconciliation', () => {
  it('keeps the active tab camera while accepting the remote board revision and content', () => {
    const localCamera = { ...board.camera, zoom: 4, focusX: 720, focusY: 380 }
    const remoteBoard: BoardDocument = {
      ...board,
      revision: 9,
      name: 'Renamed elsewhere',
      camera: { ...board.camera, zoom: 0.25, focusX: 0, focusY: 0 },
    }

    const reconciled = preserveLocalBoardCamera(remoteBoard, localCamera)

    expect(reconciled.revision).toBe(9)
    expect(reconciled.name).toBe('Renamed elsewhere')
    expect(reconciled.camera).toEqual(localCamera)
    expect(reconciled.camera).not.toBe(localCamera)
  })
})

describe('in-flight realtime refreshes', () => {
  it('does not apply a snapshot that started before an immediate item placement', () => {
    const refreshStarted = {
      localEditAt: 100,
      localDataEditAt: 90,
      pendingDataMutations: 0,
      saving: false,
      syncStatus: 'saved',
    }
    const placementSaving = {
      ...refreshStarted,
      localEditAt: 101,
      saving: true,
      syncStatus: 'saving',
    }
    const placementSaved = {
      ...placementSaving,
      saving: false,
      syncStatus: 'saved',
    }

    expect(remoteBoardRefreshCanApply(refreshStarted, placementSaving)).toBe(false)
    expect(remoteBoardRefreshCanApply(refreshStarted, placementSaved)).toBe(false)
    expect(remoteBoardRefreshCanApply(placementSaved, placementSaved)).toBe(true)
  })
})

describe('in-flight board change rebasing', () => {
  const node = (id: string, label: string): CanvasNode => ({
    id, board_id: board.id, node_type: 'rect', x: 0, y: 0, width: 120, height: 60,
    style: { fill: '#111827', stroke: '#64748b', textColor: '#f8fafc' },
    label: { text: label }, layer_index: 0, lift: 0, parent_node_id: null,
    locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
  })
  const edge = (id: string, waypoints: Array<{ x: number; y: number }>): CanvasEdge => ({
    id, board_id: board.id, source_node_id: 'node-1', target_node_id: 'node-2',
    source: { port: 'right', offset: .5 }, target: { port: 'left', offset: .5 },
    waypoints, routing: 'smoothstep', style: { stroke: '#38bdf8', manualRoute: true },
    label: '', directed: true, rewirable: true, sort_order: 2, revision: 0,
  })

  it('keeps post-capture edits without replaying the conflicted captured route', () => {
    const captured = structuredClone(board)
    captured.revision = 4
    captured.nodes = {
      'node-1': node('node-1', 'Before'),
      'node-2': { ...node('node-2', 'Target'), x: 300, sort_order: 1 },
    }
    captured.edges = { 'edge-1': edge('edge-1', [{ x: 180, y: 30 }]) }
    captured.order = ['node-1', 'node-2', 'edge-1']

    const current = structuredClone(captured)
    current.nodes['node-1'].x = 48
    current.camera.panX = 90

    const authoritative = structuredClone(captured)
    authoritative.revision = 6
    authoritative.nodes['node-1'].label.text = 'Remote label'
    authoritative.edges['edge-1'].waypoints = [{ x: 150, y: 30 }, { x: 150, y: 80 }]
    authoritative.edges['edge-1'].style = { stroke: '#38bdf8' }
    authoritative.nodes['remote-node'] = { ...node('remote-node', 'Remote'), x: 600, sort_order: 3 }
    authoritative.order.push('remote-node')

    const rebased = rebaseBoardChanges(authoritative, captured, current)

    expect(rebased.revision).toBe(6)
    expect(rebased.nodes['node-1'].x).toBe(48)
    expect(rebased.nodes['node-1'].label.text).toBe('Remote label')
    expect(rebased.camera.panX).toBe(90)
    expect(rebased.edges['edge-1']).toEqual(authoritative.edges['edge-1'])
    expect(rebased.nodes['remote-node']).toEqual(authoritative.nodes['remote-node'])
  })

  it('preserves post-capture creates and deletes alongside remote additions', () => {
    const captured = structuredClone(board)
    captured.nodes = { 'old-node': node('old-node', 'Delete me') }
    captured.order = ['old-node']
    const current = structuredClone(captured)
    delete current.nodes['old-node']
    current.nodes['local-node'] = node('local-node', 'Local')
    current.order = ['local-node']
    const authoritative = structuredClone(captured)
    authoritative.revision = 2
    authoritative.nodes['remote-node'] = { ...node('remote-node', 'Remote'), sort_order: 1 }
    authoritative.order.push('remote-node')

    const rebased = rebaseBoardChanges(authoritative, captured, current)

    expect(rebased.nodes['old-node']).toBeUndefined()
    expect(rebased.nodes['local-node']?.label.text).toBe('Local')
    expect(rebased.nodes['remote-node']?.label.text).toBe('Remote')
  })

  it('shows the authoritative partial save when a later canvas batch fails', () => {
    const captured = structuredClone(board)
    captured.nodes = {
      database: node('database', 'Client Cell'),
      first: { ...node('first', 'First table'), parent_node_id: 'database', x: 20 },
      second: { ...node('second', 'Second table'), parent_node_id: 'database', x: 40 },
    }
    for (const item of Object.values(captured.nodes)) item.x += 100
    const authoritative = structuredClone(captured)
    authoritative.revision = 2
    authoritative.nodes.second.x = 40 // This node was in the rejected batch.

    const visible = rebaseBoardChanges(authoritative, captured, structuredClone(captured))

    expect(visible.revision).toBe(2)
    expect(visible.nodes.database.x).toBe(100)
    expect(visible.nodes.first.x).toBe(120)
    expect(visible.nodes.second.x).toBe(40)
    expect(classifyBoardSyncChanges(authoritative, visible).hasAnyChanges).toBe(false)
  })
  it('keeps new saved endpoint coordinates when only the local port changed', () => {
    const captured = structuredClone(board)
    captured.edges.flow = edge('flow', [])
    captured.edges.flow.target = { port: 'left', offset: .5 }
    const current = structuredClone(captured)
    current.edges.flow.target = { port: 'top', offset: .25 }
    const remote = structuredClone(captured)
    remote.edges.flow.target = { port: 'right', offset: .75, x: 500, y: 300 }
    expect(rebaseBoardChanges(remote, captured, current).edges.flow.target).toEqual({ port: 'top', offset: .25, x: 500, y: 300 })
  })

  it('still respects an explicit local removal of stored endpoint coordinates', () => {
    const captured = structuredClone(board)
    captured.edges.flow = edge('flow', [])
    captured.edges.flow.target = { port: 'left', offset: .5, x: 200, y: 100 }
    const current = structuredClone(captured)
    current.edges.flow.target = { port: 'top', offset: .25 }
    const remote = structuredClone(captured)
    remote.edges.flow.target.x = 500
    expect(rebaseBoardChanges(remote, captured, current).edges.flow.target).toEqual({ port: 'top', offset: .25 })
  })

})
