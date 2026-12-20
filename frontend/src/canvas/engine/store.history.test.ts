import { describe, expect, it, vi } from 'vitest'
import type { BoardDocument, BoardSnapshot, CanvasEdge } from '../../types'
import { BPMN_LANE_CONTENT_LEFT_INSET, createBpmnLaneReorderSession, makeBpmnNode } from '../bpmn'
import { createCanvasStore } from './store'

const board: BoardDocument = {
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: {}, edges: {}, order: [],
}

const snapshot: BoardSnapshot = {
  board: { id: 'board', project_id: 'project', name: 'Board', camera: board.camera, layers: [], revision: 0 },
  nodes: [], edges: [], timelinePlacements: [], assignments: [], timelineDependencies: [],
  timelines: [{ id: 'timeline', project_id: 'project', name: 'Plan', range_start: null, range_end: null, display_config: {}, revision: 1 }],
  lanes: [{ id: 'lane', timeline_id: 'timeline', label: 'Work', sort_order: 0, collapsed: false, base_height: 56 }],
  tasks: [{ id: 'task', project_id: 'project', title: 'Task', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} }],
  timelineTasks: [{ id: 'item', timeline_id: 'timeline', task_id: 'task', parent_id: null, sibling_order: 0, lane_id: 'lane', stack_index: 0, start_date: '2026-09-01', finish_date: '2026-09-10', revision: 1 }],
}

describe('canvas store timeline history', () => {
  it('reconciles a server-normalised connector route without creating local undo history', () => {
    const localEdge: CanvasEdge = {
      id: 'flow', board_id: 'board', source_node_id: null, target_node_id: null,
      source: { x: 0, y: 0 }, target: { x: 200, y: 100 }, waypoints: [{ x: 80, y: 60 }],
      routing: 'smoothstep', style: { bpmnFlow: true, manualRoute: true }, label: '', directed: true,
      rewirable: true, sort_order: 0, revision: 1,
    }
    const store = createCanvasStore({ ...board, edges: { flow: localEdge }, order: ['flow'] })
    const canonicalEdge: CanvasEdge = {
      ...localEdge,
      waypoints: [{ x: 80, y: 0 }, { x: 80, y: 60 }, { x: 200, y: 60 }],
      style: { bpmnFlow: true },
      revision: 2,
    }
    let revisions = 0
    const stop = store.$revision.listen(() => { revisions += 1 })

    store.actions.reconcileCanonicalEdges([canonicalEdge], 9)

    expect(store.doc.board.edges.flow).toEqual(canonicalEdge)
    expect(store.doc.board.revision).toBe(9)
    expect(revisions).toBe(1)
    expect(store.actions.canUndo()).toBe(false)

    store.actions.reconcileCanonicalEdges([canonicalEdge], 9)
    expect(revisions).toBe(1)
    stop()
  })

  it('keeps camera motion transient until one committed camera revision', () => {
    const store = createCanvasStore(board, snapshot)
    let contentRevisions = 0
    let cameraRevisions = 0
    const stopContent = store.$revision.listen(() => { contentRevisions += 1 })
    const stopCamera = store.$cameraRevision.listen(() => { cameraRevisions += 1 })

    store.actions.updateCamera({ panX: 42, panY: -18 })

    expect(store.$camera.get()).toMatchObject({ panX: 42, panY: -18 })
    expect(store.doc.board.camera).toMatchObject({ panX: 0, panY: 0 })
    expect(contentRevisions).toBe(0)
    expect(cameraRevisions).toBe(0)

    store.actions.commitCamera()

    expect(store.doc.board.camera).toMatchObject({ panX: 42, panY: -18 })
    expect(contentRevisions).toBe(0)
    expect(cameraRevisions).toBe(1)
    stopContent()
    stopCamera()
  })

  it('keeps a presentation camera out of board commits until presentation mode ends', () => {
    const node = {
      id: 'node', board_id: 'board', node_type: 'rect' as const, x: 10, y: 20, width: 80, height: 50,
      style: {}, label: { text: 'Original' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { node }, order: ['node'] }, snapshot)

    store.actions.setCameraTransient(true)
    store.actions.updateCamera({ focusX: 900, focusY: 700, zoom: 2 })
    store.actions.commitCamera()
    store.actions.updateNode('node', { label: { text: 'Edited during presentation' } })

    expect(store.$camera.get()).toMatchObject({ focusX: 900, focusY: 700, zoom: 2 })
    expect(store.doc.board.camera).toEqual(board.camera)

    store.actions.updateCamera(board.camera)
    store.actions.setCameraTransient(false)
    expect(store.doc.board.camera).toEqual(board.camera)
  })

  it('lets direct camera input interrupt an in-flight angle transition', () => {
    const frames = new Map<number, FrameRequestCallback>()
    let nextFrame = 1
    const requestFrame = vi.spyOn(window, 'requestAnimationFrame').mockImplementation((callback) => {
      const id = nextFrame++
      frames.set(id, callback)
      return id
    })
    const cancelFrame = vi.spyOn(window, 'cancelAnimationFrame').mockImplementation((id) => {
      frames.delete(id)
    })

    try {
      const store = createCanvasStore(board, snapshot)
      store.actions.transitionCamera({ pitch: 75 * Math.PI / 180 }, 420)
      const first = frames.get(1)
      expect(first).toBeDefined()
      frames.delete(1)
      first!(performance.now() + 100)
      expect(store.$camera.get().pitch).toBeLessThan(Math.PI / 2)
      expect(frames.has(2)).toBe(true)

      store.actions.updateCamera(store.$camera.get())
      expect(frames.has(2)).toBe(true)
      expect(cancelFrame).not.toHaveBeenCalled()

      store.actions.updateCamera({ focusX: 123, focusY: 45 })

      expect(cancelFrame).toHaveBeenCalledWith(2)
      expect(frames.has(2)).toBe(false)
      expect(store.$camera.get()).toMatchObject({ focusX: 123, focusY: 45 })
    } finally {
      requestFrame.mockRestore()
      cancelFrame.mockRestore()
    }
  })

  it('does not notify selection listeners when clearing an empty task selection', () => {
    const store = createCanvasStore(board, snapshot)
    let selectionChanges = 0
    const stop = store.$timelineTaskSelections.listen(() => { selectionChanges += 1 })

    store.actions.setTimelineTaskSelection([])

    expect(selectionChanges).toBe(0)
    stop()
  })

  it('preserves valid canvas selection during remote reconciliation only when requested', () => {
    const node = {
      id: 'selected', board_id: 'board', node_type: 'rect' as const, x: 10, y: 20, width: 80, height: 50,
      style: {}, label: { text: 'Selected' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { selected: node }, order: ['selected'] })
    store.actions.setSelection(['selected'])

    store.actions.loadBoard({ ...board, revision: 1, nodes: { selected: { ...node, revision: 1 } }, order: ['selected'] }, { preserveSelection: true })
    expect([...store.$selection.get().nodes]).toEqual(['selected'])

    store.actions.loadBoard({ ...board, revision: 2 })
    expect(store.$selection.get().nodes.size).toBe(0)
  })

  it('distinguishes board hydration from ordinary content edits', () => {
    const node = {
      id: 'node', board_id: 'board', node_type: 'rect' as const, x: 10, y: 20, width: 80, height: 50,
      style: {}, label: { text: 'Node' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { node }, order: ['node'] })
    let contentRevisions = 0
    let boardLoads = 0
    const stopContent = store.$revision.listen(() => { contentRevisions += 1 })
    const stopLoads = store.$boardLoadRevision.listen(() => { boardLoads += 1 })

    store.actions.moveNode('node', 40, 60)
    expect(contentRevisions).toBe(1)
    expect(boardLoads).toBe(0)

    store.actions.loadBoard({ ...store.doc.board, revision: 2 })
    expect(contentRevisions).toBe(2)
    expect(boardLoads).toBe(1)
    stopContent()
    stopLoads()
  })

  it('moves multiple nodes atomically without double-moving selected descendants', () => {
    const parent = {
      id: 'parent', board_id: 'board', node_type: 'container' as const, x: 10, y: 20, width: 300, height: 200,
      style: {}, label: { text: 'Parent' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const child = {
      ...parent, id: 'child', node_type: 'rect' as const, x: 40, y: 50, width: 80, height: 50,
      parent_node_id: 'parent', label: { text: 'Child' }, sort_order: 1,
    }
    const peer = {
      ...child, id: 'peer', x: 400, y: 70, parent_node_id: null, label: { text: 'Peer' }, sort_order: 2,
    }
    const store = createCanvasStore({ ...board, nodes: { parent, child, peer }, order: ['parent', 'child', 'peer'] })

    store.actions.moveNodes([
      { id: 'parent', x: 35, y: 50 },
      { id: 'child', x: 65, y: 80 },
      { id: 'peer', x: 425, y: 100 },
    ])

    expect(store.doc.board.nodes.parent).toMatchObject({ x: 35, y: 50 })
    expect(store.doc.board.nodes.child).toMatchObject({ x: 65, y: 80 })
    expect(store.doc.board.nodes.peer).toMatchObject({ x: 425, y: 100 })
    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.doc.board.nodes.parent).toMatchObject({ x: 10, y: 20 })
    expect(store.doc.board.nodes.child).toMatchObject({ x: 40, y: 50 })
    expect(store.doc.board.nodes.peer).toMatchObject({ x: 400, y: 70 })
  })

  it('moves routed edge bendpoints with a multi-node move and restores them with undo', () => {
    const first = {
      id: 'first', board_id: 'board', node_type: 'rect' as const, x: 20, y: 30, width: 100, height: 60,
      style: {}, label: { text: 'First' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const second = { ...first, id: 'second', x: 240, y: 150, label: { text: 'Second' }, sort_order: 1 }
    const routed = {
      id: 'routed', board_id: 'board', source_node_id: first.id, target_node_id: second.id,
      source: { port: 'right' }, target: { port: 'left' }, waypoints: [{ x: 140, y: 40 }, { x: 180, y: 130 }],
      routing: 'smoothstep' as const, style: { manualRoute: true }, label: '', directed: true, rewirable: true,
      sort_order: 2, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { first, second }, edges: { routed }, order: ['first', 'second', 'routed'] })

    store.actions.moveNodes([{ id: first.id, x: 70, y: 65 }, { id: second.id, x: 290, y: 185 }])

    expect(store.doc.board.edges.routed.waypoints).toEqual([{ x: 190, y: 75 }, { x: 230, y: 165 }])
    expect(store.doc.board.edges.routed.revision).toBe(1)
    store.actions.undo()
    expect(store.doc.board.edges.routed.waypoints).toEqual([{ x: 140, y: 40 }, { x: 180, y: 130 }])
  })

  it('keeps an attached visual inside its parent until explicitly detached', () => {
    const parent = {
      id: 'parent', model_object_id: 'item', board_id: 'board', node_type: 'rect' as const,
      x: 100, y: 100, width: 240, height: 140, style: {}, label: { text: 'Item' },
      layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
      payload: { canvasStockItem: true }, sort_order: 0, revision: 0,
    }
    const note = {
      ...parent, id: 'note', model_object_id: null, node_type: 'text' as const,
      x: 310, y: 205, width: 120, height: 50, label: { text: 'Context' },
      payload: {}, sort_order: 1,
    }
    const store = createCanvasStore({ ...board, nodes: { parent, note }, order: ['parent', 'note'] })

    expect(store.actions.attachCanvasNode(note.id, parent.id)).toBe(true)
    expect(store.doc.board.nodes.note).toMatchObject({
      x: 310, y: 205, parent_node_id: parent.id, payload: { parentRelation: 'visual_attachment' },
    })

    store.actions.moveNode(parent.id, 140, 125)
    expect(store.doc.board.nodes.note).toMatchObject({ x: 350, y: 230, parent_node_id: parent.id })

    store.actions.moveNode(note.id, 520, 40)
    expect(store.doc.board.nodes.note).toMatchObject({
      x: 260, y: 125, parent_node_id: parent.id, payload: { parentRelation: 'visual_attachment' },
    })

    store.actions.setSelection([note.id])
    expect(store.actions.ungroupSelection()).toBe(true)
    expect(store.doc.board.nodes.note.parent_node_id).toBeNull()
    expect(store.doc.board.nodes.note.payload.parentRelation).toBeUndefined()

    store.actions.moveNode(note.id, 520, 40)
    expect(store.doc.board.nodes.note).toMatchObject({ x: 520, y: 40, parent_node_id: null })
  })

  it('creates a generic badge on a domain node as one undoable action', () => {
    const task = {
      id: 'task', board_id: 'board', node_type: 'bpmnTask' as const, x: 100, y: 100, width: 240, height: 140,
      style: {}, label: { text: 'Approve request' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { task }, order: ['task'] })

    const badgeId = store.actions.createBadge(task.id, 'AT RISK')

    expect(badgeId).toBeTruthy()
    expect(store.doc.board.nodes[badgeId!]).toMatchObject({
      node_type: 'rect', parent_node_id: task.id, label: { text: 'AT RISK' },
      payload: {
        parentRelation: 'visual_attachment', attachmentRole: 'badge',
        badge: { version: 1, source: 'manual', anchor: 'bottom-left' },
      },
    })
    const originalBadgeY = store.doc.board.nodes[badgeId!].y
    store.actions.updateNode(task.id, { height: 200 })
    expect(store.doc.board.nodes[badgeId!].y).toBe(originalBadgeY + 60)
    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.doc.board.nodes[badgeId!].y).toBe(originalBadgeY)
    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.doc.board.nodes[badgeId!]).toBeUndefined()
  })

  it('places multiple badges in separate slots on the same node', () => {
    const task = {
      id: 'task', board_id: 'board', node_type: 'bpmnTask' as const, x: 100, y: 100, width: 240, height: 140,
      style: {}, label: { text: 'Approve request' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { task }, order: ['task'] })

    const firstBadgeId = store.actions.createBadge(task.id, 'AT RISK')!
    const secondBadgeId = store.actions.createBadge(task.id, 'READY')!

    expect(store.doc.board.nodes[secondBadgeId]).toMatchObject({
      x: store.doc.board.nodes[firstBadgeId].x + store.doc.board.nodes[firstBadgeId].width + 6,
      y: store.doc.board.nodes[firstBadgeId].y,
    })
  })

  it('keeps manual badges clear of a built-in status badge', () => {
    const task = {
      id: 'task', board_id: 'board', node_type: 'bpmnTask' as const, x: 100, y: 100, width: 360, height: 140,
      style: {}, label: { text: 'Approve request' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false,
      payload: { presentationStatus: { label: 'MAPPED AND BOUND', placement: 'bottom-left', fontSize: 14 } },
      sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { task }, order: ['task'] })

    const badgeId = store.actions.createBadge(task.id, 'READY')!

    expect(store.doc.board.nodes[badgeId].x).toBeGreaterThan(task.x + 100)
  })

  it('turns a rectangle into a movable badge and clears badge metadata when detached', () => {
    const database = {
      id: 'database', board_id: 'board', node_type: 'dbmlDatabase' as const, x: 100, y: 100, width: 300, height: 200,
      style: {}, label: { text: 'Accounts' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const badge = {
      ...database, id: 'badge', node_type: 'rect' as const, x: 120, y: 250, width: 90, height: 24,
      label: { text: 'VERIFIED' }, sort_order: 1,
    }
    const store = createCanvasStore({ ...board, nodes: { database, badge }, order: ['database', 'badge'] })

    expect(store.actions.attachCanvasNodeAsBadge(badge.id, database.id)).toBe(true)
    expect(store.doc.board.nodes.badge).toMatchObject({
      parent_node_id: database.id,
      payload: { parentRelation: 'visual_attachment', attachmentRole: 'badge', badge: { anchor: 'free' } },
    })

    store.actions.moveNode(database.id, 150, 130)
    expect(store.doc.board.nodes.badge).toMatchObject({ x: 170, y: 280 })
    expect(store.actions.detachCanvasNode(badge.id)).toBe(true)
    expect(store.doc.board.nodes.badge.parent_node_id).toBeNull()
    expect(store.doc.board.nodes.badge.payload).not.toHaveProperty('badge')
    expect(store.doc.board.nodes.badge.payload).not.toHaveProperty('attachmentRole')
  })

  it('attaches multiple visuals as one undoable action', () => {
    const parent = {
      id: 'parent', board_id: 'board', node_type: 'rect' as const, x: 100, y: 100, width: 240, height: 140,
      style: {}, label: { text: 'Parent' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const first = { ...parent, id: 'first', node_type: 'text' as const, x: 380, width: 100, height: 40, label: { text: 'First' }, sort_order: 1 }
    const second = { ...parent, id: 'second', node_type: 'circle' as const, x: 500, width: 80, height: 80, label: { text: 'Second' }, sort_order: 2 }
    const store = createCanvasStore({ ...board, nodes: { parent, first, second }, order: ['parent', 'first', 'second'] })

    expect(store.actions.attachCanvasNodes(['first', 'second'], 'parent')).toBe(true)
    expect(store.doc.board.nodes.first).toMatchObject({ parent_node_id: 'parent', payload: { parentRelation: 'visual_attachment' } })
    expect(store.doc.board.nodes.second).toMatchObject({ parent_node_id: 'parent', payload: { parentRelation: 'visual_attachment' } })
    expect([...store.$selection.get().nodes]).toEqual(['first', 'second'])

    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.doc.board.nodes.first.parent_node_id).toBeNull()
    expect(store.doc.board.nodes.second.parent_node_id).toBeNull()
    expect(store.actions.canUndo()).toBe(false)
  })

  it('cascades parent deletion to attached documentation visuals', () => {
    const parent = {
      id: 'parent', board_id: 'board', node_type: 'rect' as const, x: 0, y: 0, width: 200, height: 100,
      style: {}, label: { text: 'Parent' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { canvasStockItem: true }, sort_order: 0, revision: 0,
    }
    const note = {
      ...parent, id: 'note', node_type: 'text' as const, parent_node_id: parent.id,
      payload: { parentRelation: 'visual_attachment' }, label: { text: 'Note' }, sort_order: 1,
    }
    const store = createCanvasStore({ ...board, nodes: { parent, note }, order: ['parent', 'note'] })
    store.actions.setSelection([parent.id])

    store.actions.deleteSelection()

    expect(store.doc.board.nodes).toEqual({})
  })

  it('replaces a local deletion checkpoint with canonical BPMN restore history', async () => {
    const lane = {
      id: 'lane', board_id: 'board', node_type: 'bpmnLane' as const, x: 0, y: 0, width: 500, height: 180,
      style: {}, label: { text: 'Configuration' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const task = {
      ...lane, id: 'task', node_type: 'bpmnTask' as const, x: 140, y: 50, width: 120, height: 80,
      parent_node_id: lane.id, label: { text: 'Configure template' }, sort_order: 1,
    }
    const flow: CanvasEdge = {
      id: 'flow', board_id: 'board', source_node_id: task.id, target_node_id: task.id,
      source: { port: 'right' }, target: { port: 'left' }, waypoints: [], routing: 'smoothstep',
      style: { bpmnFlow: true }, label: '', directed: true, rewirable: false, sort_order: 2, revision: 0,
    }
    const original = { ...board, nodes: { lane, task }, edges: { flow }, order: ['lane', 'task', 'flow'] }
    const store = createCanvasStore(original)
    store.actions.setSelection([lane.id])
    store.actions.deleteSelection()
    const deleted = structuredClone(store.doc.board)
    const undo = vi.fn(async () => { store.actions.loadBoard(original) })
    const redo = vi.fn(async () => { store.actions.loadBoard(deleted) })

    expect(store.actions.replaceDeletionHistory(
      lane.id,
      undo,
      redo,
    )).toBe(true)

    expect(await store.actions.applyCanonicalHistory('undo')).toBe(true)
    expect(undo).toHaveBeenCalledOnce()
    expect(Object.keys(store.doc.board.nodes)).toEqual(['lane', 'task'])
    expect(await store.actions.applyCanonicalHistory('redo')).toBe(true)
    expect(redo).toHaveBeenCalledOnce()
    expect(store.doc.board.nodes).toEqual({})
  })

  it('undoes a committed BPMN drag and reparent as one history checkpoint', () => {
    const process = makeBpmnNode({
      id: 'process', boardId: 'board', kind: 'bpmnContainer', label: 'Process', x: 0, y: 0,
    })
    const firstLane = makeBpmnNode({
      id: 'lane-a', boardId: 'board', kind: 'bpmnLane', label: 'Lane A', x: 20, y: 60,
      parentId: process.id, processId: process.id, laneId: 'lane-a', sortOrder: 1,
    })
    const secondLane = makeBpmnNode({
      id: 'lane-b', boardId: 'board', kind: 'bpmnLane', label: 'Lane B', x: 20, y: 280,
      parentId: process.id, processId: process.id, laneId: 'lane-b', sortOrder: 2,
    })
    const task = makeBpmnNode({
      id: 'bpmn-task', boardId: 'board', kind: 'bpmnTask', label: 'Review', x: 180, y: 110,
      parentId: firstLane.id, processId: process.id, laneId: firstLane.id, sortOrder: 3,
    })
    const original = { x: task.x, y: task.y, parentId: task.parent_node_id, laneId: task.payload.bpmn_lane_id }
    const store = createCanvasStore({
      ...board,
      nodes: Object.fromEntries([process, firstLane, secondLane, task].map((node) => [node.id, node])),
      order: [process.id, firstLane.id, secondLane.id, task.id],
    })
    const now = vi.spyOn(performance, 'now')
      .mockReturnValueOnce(100)
      .mockReturnValueOnce(1_100)

    store.actions.moveNodes([{ id: task.id, x: 190, y: 320 }])
    expect(store.actions.reparentBpmnNode(task.id, secondLane.id, true)).toBe(true)
    now.mockRestore()
    expect(store.doc.board.nodes[task.id]).toMatchObject({
      x: secondLane.x + BPMN_LANE_CONTENT_LEFT_INSET,
      y: 320,
      parent_node_id: secondLane.id,
      payload: { bpmn_lane_id: secondLane.id },
    })

    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.doc.board.nodes[task.id]).toMatchObject({
      x: original.x,
      y: original.y,
      parent_node_id: original.parentId,
      payload: { bpmn_lane_id: original.laneId },
    })
    expect(store.actions.undo()).toBeNull()
  })

  it('applies the pure BPMN lane reorder plan in one commit and undo restores rows, descendants, sort order and ancestors', () => {
    const process = makeBpmnNode({
      id: 'process', boardId: 'board', kind: 'bpmnContainer', label: 'Process', x: 0, y: 0,
    })
    process.height = 200
    const pool = makeBpmnNode({
      id: 'pool', boardId: 'board', kind: 'bpmnPool', label: 'Pool', x: 20, y: 40,
      parentId: process.id, processId: process.id, sortOrder: 1,
    })
    pool.width = 680
    pool.height = 150
    const firstLane = makeBpmnNode({
      id: 'lane-a', boardId: 'board', kind: 'bpmnLane', label: 'A', x: 36, y: 88,
      parentId: pool.id, processId: process.id, laneId: 'lane-a', sortOrder: 10,
    })
    firstLane.width = 648
    firstLane.height = 100
    const secondLane = makeBpmnNode({
      id: 'lane-b', boardId: 'board', kind: 'bpmnLane', label: 'B', x: 36, y: 204,
      parentId: pool.id, processId: process.id, laneId: 'lane-b', sortOrder: 20,
    })
    secondLane.width = 648
    secondLane.height = 120
    const task = makeBpmnNode({
      id: 'task', boardId: 'board', kind: 'bpmnTask', label: 'Task', x: 160, y: 112,
      parentId: firstLane.id, processId: process.id, laneId: firstLane.id, sortOrder: 30,
    })
    const nested = makeBpmnNode({
      id: 'nested', boardId: 'board', kind: 'bpmnAnnotation', label: 'Nested', x: 340, y: 120,
      parentId: task.id, processId: process.id, laneId: firstLane.id, sortOrder: 31,
    })
    const peer = makeBpmnNode({
      id: 'peer', boardId: 'board', kind: 'bpmnTask', label: 'Peer', x: 160, y: 232,
      parentId: secondLane.id, processId: process.id, laneId: secondLane.id, sortOrder: 32,
    })
    const laneBoard: BoardDocument = {
      ...board,
      nodes: Object.fromEntries([process, pool, firstLane, secondLane, task, nested, peer].map((node) => [node.id, node])),
      order: [process.id, pool.id, firstLane.id, secondLane.id, task.id, nested.id, peer.id],
    }
    const original = structuredClone(laneBoard)
    const expected = createBpmnLaneReorderSession(laneBoard, firstLane.id)?.plan(1)
    expect(expected).not.toBeNull()
    const store = createCanvasStore(laneBoard, snapshot)
    let revisions = 0
    const stop = store.$revision.listen(() => { revisions += 1 })

    expect(store.actions.reorderBpmnLane(firstLane.id, 1)).toBe(true)

    expect(revisions).toBe(1)
    for (const [nodeId, patch] of expected!.patches) {
      expect(store.doc.board.nodes[nodeId]).toMatchObject(patch)
      expect(store.doc.board.nodes[nodeId].revision).toBe(original.nodes[nodeId].revision + 1)
    }
    expect(store.doc.board.nodes[pool.id].height).toBeGreaterThan(original.nodes[pool.id].height)
    expect(store.doc.board.nodes[process.id].height).toBeGreaterThan(original.nodes[process.id].height)

    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.doc.board.nodes).toEqual(original.nodes)
    expect(store.actions.undo()).toBeNull()
    stop()
  })

  it('does not commit history for a no-op BPMN lane reorder', () => {
    const process = makeBpmnNode({
      id: 'process', boardId: 'board', kind: 'bpmnContainer', label: 'Process', x: 0, y: 0,
    })
    const firstLane = makeBpmnNode({
      id: 'lane-a', boardId: 'board', kind: 'bpmnLane', label: 'A', x: 16, y: 48,
      parentId: process.id, processId: process.id, laneId: 'lane-a', sortOrder: 1,
    })
    const secondLane = makeBpmnNode({
      id: 'lane-b', boardId: 'board', kind: 'bpmnLane', label: 'B', x: 16, y: 214,
      parentId: process.id, processId: process.id, laneId: 'lane-b', sortOrder: 2,
    })
    const laneBoard: BoardDocument = {
      ...board,
      nodes: Object.fromEntries([process, firstLane, secondLane].map((node) => [node.id, node])),
      order: [process.id, firstLane.id, secondLane.id],
    }
    const original = structuredClone(laneBoard)
    const store = createCanvasStore(laneBoard, snapshot)
    let revisions = 0
    const stop = store.$revision.listen(() => { revisions += 1 })

    expect(store.actions.reorderBpmnLane(secondLane.id, 1)).toBe(false)
    expect(store.doc.board).toEqual(original)
    expect(revisions).toBe(0)
    expect(store.actions.canUndo()).toBe(false)
    stop()
  })

  it('applies and undoes one edge-aware generic layout transaction', () => {
    const first = {
      id: 'first', board_id: 'board', node_type: 'rect' as const, x: 40, y: 70, width: 100, height: 60,
      style: {}, label: { text: 'First' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const second = { ...first, id: 'second', x: 10, y: 20, label: { text: 'Second' }, sort_order: 1 }
    const third = { ...first, id: 'third', x: 25, y: 35, label: { text: 'Third' }, sort_order: 2 }
    const connect = (id: string, source: string, target: string) => ({
      id, board_id: 'board', source_node_id: source, target_node_id: target, source: {}, target: {}, waypoints: [],
      routing: 'straight' as const, style: {}, label: '', directed: true, rewirable: true, sort_order: 0, revision: 0,
    })
    const firstSecond = connect('first-second', 'first', 'second')
    const secondThird = connect('second-third', 'second', 'third')
    const store = createCanvasStore({
      ...board,
      nodes: { first, second, third }, edges: { [firstSecond.id]: firstSecond, [secondThird.id]: secondThird },
      order: ['first-second', 'second-third', 'first', 'second', 'third'],
    })
    store.actions.setSelection(['first', 'second', 'third'])

    expect(store.actions.autoLayoutSelection()).toBe(true)
    expect(store.doc.board.nodes.first.x).toBeLessThan(store.doc.board.nodes.second.x)
    expect(store.doc.board.nodes.second.x).toBeLessThan(store.doc.board.nodes.third.x)
    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.doc.board.nodes.first).toMatchObject({ x: 40, y: 70 })
    expect(store.doc.board.nodes.second).toMatchObject({ x: 10, y: 20 })
    expect(store.doc.board.nodes.third).toMatchObject({ x: 25, y: 35 })
  })

  it('detaches a nested container without deleting it or moving its subtree', () => {
    const parent = {
      id: 'parent', board_id: 'board', node_type: 'container' as const, x: 20, y: 30, width: 500, height: 400,
      style: {}, label: { text: 'Service group', anchor: 'top' as const }, layer_index: 2, lift: -1, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const child = {
      ...parent, id: 'child', x: 70, y: 90, width: 360, height: 240, parent_node_id: parent.id,
      label: { text: 'Child service', anchor: 'top' as const }, sort_order: 1,
    }
    const grandchild = {
      ...parent, id: 'grandchild', node_type: 'rect' as const, x: 110, y: 150, width: 120, height: 70,
      lift: 0, parent_node_id: child.id, label: { text: 'Work item', anchor: 'inside' as const }, sort_order: 2,
    }
    const store = createCanvasStore({ ...board, nodes: { parent, child, grandchild }, order: ['parent', 'child', 'grandchild'] })
    store.actions.setSelection([child.id])

    expect(store.actions.ungroupSelection()).toBe(true)
    expect(store.doc.board.nodes.child).toMatchObject({
      x: 70, y: 90, layer_index: 2, parent_node_id: null,
    })
    expect(store.doc.board.nodes.child.lift).toBeGreaterThan(parent.lift)
    expect(store.doc.board.nodes.grandchild).toMatchObject({
      x: 110, y: 150, layer_index: 2, parent_node_id: child.id,
    })
    expect([...store.$selection.get().nodes]).toEqual([child.id])
  })

  it('detaches a BPMN boundary event as a freely movable intermediate catch event', () => {
    const process = makeBpmnNode({ id: 'process', boardId: 'board', kind: 'bpmnContainer', label: 'Process', x: 0, y: 0 })
    const lane = makeBpmnNode({ id: 'bpmn-lane', boardId: 'board', kind: 'bpmnLane', label: 'Lane', x: 0, y: 50, parentId: process.id, processId: process.id })
    const activity = makeBpmnNode({ id: 'activity', boardId: 'board', kind: 'bpmnTask', label: 'Verify receipts', x: 100, y: 100, parentId: lane.id, processId: process.id, laneId: lane.id })
    const boundary = makeBpmnNode({
      id: 'boundary', boardId: 'board', kind: 'bpmnBoundaryEvent', label: 'Error', x: 220, y: 160,
      parentId: activity.id, processId: process.id, laneId: lane.id,
      payload: { bpmn_attached_to_key: 'Activity', bpmn_cancel_activity: true, bpmn_event_definition: 'error' },
    })
    const store = createCanvasStore({
      ...board,
      nodes: { process, [lane.id]: lane, activity, boundary },
      order: [process.id, lane.id, activity.id, boundary.id],
    })
    store.actions.setSelection([boundary.id])

    expect(store.actions.ungroupSelection()).toBe(true)
    expect(store.doc.board.nodes.boundary).toMatchObject({
      node_type: 'bpmnIntermediateEvent',
      parent_node_id: lane.id,
      x: 280,
      y: 124,
      payload: {
        bpmn_kind: 'intermediateCatchEvent',
        bpmn_event_behavior: 'catch',
        bpmn_lane_id: lane.id,
        bpmn_event_definition: 'error',
      },
    })
    expect(store.doc.board.nodes.boundary.payload.bpmn_attached_to_key).toBeUndefined()
    expect(store.doc.board.nodes.boundary.payload.bpmn_cancel_activity).toBeUndefined()
    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.doc.board.nodes.boundary).toMatchObject({ node_type: 'bpmnBoundaryEvent', parent_node_id: activity.id })
  })

  it('keeps a visual-group member inside until it is explicitly ungrouped', () => {
    const group = {
      id: 'group', board_id: 'board', node_type: 'container' as const, x: 0, y: 0, width: 320, height: 180,
      style: {}, label: { text: '', anchor: 'header' as const }, layer_index: 0, lift: -1, parent_node_id: null,
      locked: false, hidden: false, payload: { visualGroup: true, visualGroupVersion: 1 }, sort_order: 0, revision: 0,
    }
    const first = {
      ...group, id: 'first', node_type: 'rect' as const, x: 30, y: 50, width: 80, height: 50,
      label: { text: 'First' }, lift: 0, parent_node_id: group.id, payload: {}, sort_order: 1,
    }
    const second = { ...first, id: 'second', x: 180, label: { text: 'Second' }, sort_order: 2 }
    const store = createCanvasStore({ ...board, nodes: { group, first, second }, order: ['group', 'first', 'second'] })

    expect(store.actions.moveNodes([{ id: first.id, x: 420, y: 50 }])).toBe(0)
    expect(store.doc.board.nodes.first).toMatchObject({ x: 240, y: 50, parent_node_id: group.id })

    store.actions.setSelection([first.id])
    expect(store.actions.ungroupSelection()).toBe(true)
    expect(store.doc.board.nodes.first.parent_node_id).toBeNull()

    store.actions.moveNodes([{ id: first.id, x: 420, y: 50 }])
    expect(store.doc.board.nodes.first).toMatchObject({ x: 420, y: 50, parent_node_id: null })
  })

  it('undoes and redoes an atomic timeline snapshot separately from board history', () => {
    const store = createCanvasStore(board, snapshot)
    const previous = store.actions.captureDataHistory()
    store.actions.updateTimelineTask('item', { start_date: '2026-09-03', finish_date: '2026-09-12' })
    store.actions.updateTimeline('timeline', { revision: 2 })
    store.actions.recordDataHistory(previous, ['timeline'])

    expect(store.actions.canUndo()).toBe(true)
    expect(store.actions.undo()).toEqual({ kind: 'data', timelineIds: ['timeline'] })
    expect(store.data.snapshot.timelineTasks[0]).toMatchObject({ start_date: '2026-09-01', finish_date: '2026-09-10' })
    expect(store.actions.canRedo()).toBe(true)

    expect(store.actions.redo()).toEqual({ kind: 'data', timelineIds: ['timeline'] })
    expect(store.data.snapshot.timelineTasks[0]).toMatchObject({ start_date: '2026-09-03', finish_date: '2026-09-12' })

    store.actions.createNode({
      id: 'note', board_id: 'board', node_type: 'text', x: 0, y: 0, width: 120, height: 80,
      style: {}, label: { text: 'Note', anchor: 'inside', fontSize: 14 }, layer_index: 0, lift: 0,
      parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    })
    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(store.data.snapshot.timelineTasks[0]).toMatchObject({ start_date: '2026-09-03', finish_date: '2026-09-12' })
    expect(store.actions.undo()).toEqual({ kind: 'data', timelineIds: ['timeline'] })
    expect(store.data.snapshot.timelineTasks[0]).toMatchObject({ start_date: '2026-09-01', finish_date: '2026-09-10' })
  })

  it('restores a parent cascade as one entry without replacing unrelated later data', () => {
    const cascadeSnapshot = structuredClone(snapshot)
    cascadeSnapshot.tasks.push({ id: 'child-task', project_id: 'project', title: 'Child', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} })
    cascadeSnapshot.timelineTasks.push({ id: 'child', timeline_id: 'timeline', task_id: 'child-task', parent_id: 'item', sibling_order: 0, lane_id: 'lane', stack_index: 0, start_date: '2026-09-03', finish_date: '2026-09-05', revision: 1 })
    cascadeSnapshot.timelines.push({ id: 'other-timeline', project_id: 'project', name: 'Other', range_start: null, range_end: null, display_config: {}, revision: 1 })

    const store = createCanvasStore(board, cascadeSnapshot)
    const previous = store.actions.captureDataHistory()
    store.actions.updateTimelineTask('item', { start_date: '2026-09-08', finish_date: '2026-09-17' })
    store.actions.updateTimelineTask('child', { start_date: '2026-09-10', finish_date: '2026-09-12' })
    // A concurrent reconciliation may bring in unrelated records before the
    // timeline action is committed to history; those records are not part of it.
    store.actions.updateTimeline('other-timeline', { name: 'Changed remotely', revision: 2 })
    store.actions.recordDataHistory(previous, ['timeline'])

    expect(store.actions.undo()).toEqual({ kind: 'data', timelineIds: ['timeline'] })
    expect(store.data.snapshot.timelineTasks.find((item) => item.id === 'item')).toMatchObject({ start_date: '2026-09-01', finish_date: '2026-09-10' })
    expect(store.data.snapshot.timelineTasks.find((item) => item.id === 'child')).toMatchObject({ start_date: '2026-09-03', finish_date: '2026-09-05' })
    expect(store.data.snapshot.timelines.find((item) => item.id === 'other-timeline')).toMatchObject({ name: 'Changed remotely', revision: 2 })

    expect(store.actions.redo()).toEqual({ kind: 'data', timelineIds: ['timeline'] })
    expect(store.data.snapshot.timelineTasks.find((item) => item.id === 'item')).toMatchObject({ start_date: '2026-09-08', finish_date: '2026-09-17' })
    expect(store.data.snapshot.timelineTasks.find((item) => item.id === 'child')).toMatchObject({ start_date: '2026-09-10', finish_date: '2026-09-12' })
  })

  it('hydrates missing task details when undo restores an unscheduled row', () => {
    const store = createCanvasStore(board, structuredClone(snapshot))
    const previous = store.actions.captureDataHistory()
    store.data.snapshot.timelineTasks = []
    store.data.snapshot.tasks = []
    store.actions.recordDataHistory(previous, ['timeline'])
    store.actions.undo()
    expect(store.data.snapshot.timelineTasks).toHaveLength(1)
    expect(store.data.snapshot.tasks).toEqual(snapshot.tasks)
    store.actions.redo()
    expect(store.data.snapshot.timelineTasks).toHaveLength(0)
    // History never deletes the underlying project task.
    expect(store.data.snapshot.tasks).toHaveLength(1)
    store.data.snapshot.tasks[0].title = 'Updated elsewhere'
    store.actions.undo()
    expect(store.data.snapshot.tasks[0].title).toBe('Updated elsewhere')
  })

  it('does not add a no-op timeline checkpoint to history', () => {
    const store = createCanvasStore(board, snapshot)
    const previous = store.actions.captureDataHistory()
    store.actions.recordDataHistory(previous, ['timeline'])

    expect(store.actions.canUndo()).toBe(false)
  })
})
