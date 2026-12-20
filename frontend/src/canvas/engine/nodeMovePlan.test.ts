import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge, CanvasNode, NodeKind } from '../../types'
import { CANVAS_LIVE_DRAG_BUDGET, liveDragFallbackReason } from './liveDragBudget'
import { createNodeMoveSession, edgeWaypointsForNodePositions, eligibleLiveDragNodeIds, planNodeMoves } from './nodeMovePlan'

const node = (id: string, patch: Partial<CanvasNode> = {}): CanvasNode => ({
  id, board_id: 'board', node_type: 'rect', x: 0, y: 0, width: 100, height: 60,
  style: {}, label: { text: id }, layer_index: 0, lift: 0, parent_node_id: null,
  locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0, ...patch,
})

const board = (...nodes: CanvasNode[]): BoardDocument => ({
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: Object.fromEntries(nodes.map((item) => [item.id, item])), edges: {}, order: nodes.map((item) => item.id),
})

const edge = (id: string, source: string, target: string): CanvasEdge => ({
  id, board_id: 'board', source_node_id: source, target_node_id: target,
  source: {}, target: {}, waypoints: [], routing: 'straight', style: {}, label: '',
  directed: false, rewirable: true, sort_order: 0, revision: 0,
})

describe('node move planning', () => {
  it('translates routed edge bendpoints only when both endpoints share the move delta', () => {
    const value = board(node('source', { x: 20, y: 30 }), node('target', { x: 240, y: 150 }))
    const routed = { ...edge('routed', 'source', 'target'), waypoints: [{ x: 140, y: 40 }, { x: 180, y: 130 }] }
    value.edges[routed.id] = routed

    const together = planNodeMoves(value, [
      { id: 'source', x: 70, y: 65 },
      { id: 'target', x: 290, y: 185 },
    ])
    expect(edgeWaypointsForNodePositions(value, routed, together.positions)).toEqual([
      { x: 190, y: 75 },
      { x: 230, y: 165 },
    ])

    const oneEndpoint = planNodeMoves(value, [{ id: 'source', x: 70, y: 65 }])
    expect(edgeWaypointsForNodePositions(value, routed, oneEndpoint.positions)).toBe(routed.waypoints)
  })

  it('moves a selected hierarchy once when both an ancestor and descendant were requested', () => {
    const value = board(node('parent', { x: 10, y: 20 }), node('child', { x: 30, y: 50, parent_node_id: 'parent' }))
    const plan = planNodeMoves(value, [{ id: 'parent', x: 50, y: 60 }, { id: 'child', x: 70, y: 90 }])

    expect(plan.roots).toEqual([{ id: 'parent', x: 50, y: 60 }])
    expect(plan.positions.get('parent')).toEqual({ x: 50, y: 60 })
    expect(plan.positions.get('child')).toEqual({ x: 70, y: 90 })
  })

  it('clamps managed children to their parent bounds before translating descendants', () => {
    const value = board(
      node('database', { x: 100, y: 100, width: 400, height: 300, node_type: 'dbmlDatabase' }),
      node('table', { x: 140, y: 140, width: 120, height: 100, node_type: 'dbmlTable', parent_node_id: 'database' }),
      node('nested', { x: 150, y: 160, parent_node_id: 'table' }),
    )
    const plan = planNodeMoves(value, [{ id: 'table', x: 900, y: -200 }])

    expect(plan.roots).toEqual([{ id: 'table', x: 356, y: 172 }])
    expect(plan.positions.get('nested')).toEqual({ x: 366, y: 192 })
  })

  it('keeps semantic children below the parent header and inside padded bounds', () => {
    const value = board(
      node('parent', { x: 100, y: 100, width: 400, height: 300, node_type: 'icon', payload: { hierarchyContainer: true } }),
      node('child', { x: 160, y: 180, width: 120, height: 80, node_type: 'icon', parent_node_id: 'parent' }),
    )

    const plan = planNodeMoves(value, [{ id: 'child', x: 20, y: 10 }])

    expect(plan.roots).toEqual([{ id: 'child', x: 124, y: 158 }])
  })

  it('keeps visual-group members inside their group until explicitly ungrouped', () => {
    const value = board(
      node('group', { x: 100, y: 100, width: 300, height: 220, node_type: 'container', payload: { visualGroup: true } }),
      node('member', { x: 140, y: 150, width: 120, height: 80, parent_node_id: 'group' }),
    )

    const plan = planNodeMoves(value, [{ id: 'member', x: 520, y: 40 }])

    expect(plan.roots).toEqual([{ id: 'member', x: 280, y: 100 }])
  })

  it('keeps attached non-item visuals inside their parent until explicitly detached', () => {
    const value = board(
      node('parent', { x: 100, y: 100, width: 400, height: 300, node_type: 'icon' }),
      node('child', { x: 160, y: 180, width: 120, height: 80, node_type: 'rect', parent_node_id: 'parent', payload: { parentRelation: 'visual_attachment' } }),
    )

    const plan = planNodeMoves(value, [{ id: 'child', x: 620, y: 440 }])

    expect(plan.roots).toEqual([{ id: 'child', x: 380, y: 320 }])
  })

  it('ignores locked roots and structural BPMN lanes', () => {
    const value = board(node('locked', { locked: true }), node('lane', { node_type: 'bpmnLane' }))
    expect(planNodeMoves(value, [{ id: 'locked', x: 20, y: 20 }, { id: 'lane', x: 20, y: 20 }]).moves).toEqual([])
  })

  it('translates a wide sibling set through one parent delta', () => {
    const children = Array.from({ length: 250 }, (_, index) => node(`child-${index}`, {
      x: 20 + index,
      y: 40 + index,
      parent_node_id: 'parent',
    }))
    const value = board(node('parent', { x: 10, y: 20, width: 500, height: 500 }), ...children)

    const plan = planNodeMoves(value, [{ id: 'parent', x: 45, y: 75 }])

    expect(plan.moves).toHaveLength(251)
    expect(plan.positions.get('child-249')).toEqual({ x: 304, y: 344 })
  })

  it('caches hierarchy and incident-edge indexes for a gesture', () => {
    const value = board(
      node('parent', { x: 10, y: 20 }),
      node('child', { x: 30, y: 50, parent_node_id: 'parent' }),
      node('outside', { x: 400, y: 300 }),
    )
    value.edges.connected = edge('connected', 'child', 'outside')
    const session = createNodeMoveSession(value, ['parent', 'child'])

    expect(session.selectedNodeIds).toEqual(['parent', 'child'])
    expect([...session.movingNodeIds]).toEqual(['parent', 'child'])
    expect(session.incidentEdgeIds).toEqual(['connected'])
    expect(session.plan([{ id: 'parent', x: 50, y: 60 }, { id: 'child', x: 70, y: 90 }]).moves).toHaveLength(2)

    value.nodes.late = node('late', { x: 25, y: 30, parent_node_id: 'parent' })
    expect(session.plan([{ id: 'parent', x: 60, y: 70 }]).positions.has('late')).toBe(false)
    expect(createNodeMoveSession(value, ['parent']).plan([{ id: 'parent', x: 60, y: 70 }]).positions.get('late')).toEqual({ x: 75, y: 80 })
  })

  it('applies the incident-edge budget to counts derived from a move session', () => {
    expect(CANVAS_LIVE_DRAG_BUDGET.maximumIncidentEdges).toBe(120)

    const fallbackReasonForEdgeCount = (edgeCount: number) => {
      const value = board(
        node('moving', { node_type: 'container' }),
        node('child', { parent_node_id: 'moving' }),
      )
      value.edges = Object.fromEntries(Array.from({ length: edgeCount }, (_, index) => {
        const item = edge(`edge-${index}`, 'moving', 'child')
        return [item.id, item]
      }))
      const session = createNodeMoveSession(value, ['moving'])

      expect(session.incidentEdgeIds).toHaveLength(edgeCount)
      expect(new Set(session.incidentEdgeIds).size).toBe(edgeCount)
      return liveDragFallbackReason({
        eligibilityFailure: session.liveEligibilityFailure,
        candidateNodeCount: session.movingNodeIds.size,
        requiredDisplayCount: session.liveNodeIds.length,
        availableNodeCount: session.liveNodeIds.length,
        displayPartCount: session.liveNodeIds.length,
        incidentEdgeCount: session.incidentEdgeIds.length,
      })
    }

    expect(fallbackReasonForEdgeCount(120)).toBe('none')
    expect(fallbackReasonForEdgeCount(121)).toBe('edge-budget')
  })

  it('allows live dragging for eligible Pixi nodes with no selected edges', () => {
    const eligibleKinds: NodeKind[] = [
      'rect', 'circle', 'text', 'code', 'icon', 'image', 'container', 'dbmlTable',
      'bpmnTask', 'bpmnStartEvent', 'bpmnIntermediateEvent', 'bpmnEndEvent',
      'bpmnGateway', 'bpmnDataObject', 'bpmnAnnotation',
    ]
    for (const kind of eligibleKinds) {
      const value = board(node(kind, { node_type: kind }))
      expect(eligibleLiveDragNodeIds(value, [kind]), kind).toEqual([kind])
      expect(createNodeMoveSession(value, [kind]).liveNodeIds, kind).toEqual([kind])
    }

    const value = board(node('shape'), node('second'), node('locked', { locked: true }))
    expect(eligibleLiveDragNodeIds(value, ['shape', 'second'])).toEqual(['shape', 'second'])
    expect(eligibleLiveDragNodeIds(value, ['locked'])).toEqual([])
    expect(eligibleLiveDragNodeIds(value, ['shape'], ['edge'])).toEqual([])
    expect(createNodeMoveSession(value, ['shape'], ['edge']).liveEligibilityFailure).toBe('selected-edge')
  })

  it('keeps unsupported and directly selected lane roots on the outline path', () => {
    const excludedKinds: NodeKind[] = [
      'dbmlDatabase', 'dbmlTableGroup', 'bpmnLane', 'timeline', 'combinedTimelineView',
    ]
    for (const kind of excludedKinds) {
      const value = board(node(kind, { node_type: kind }))
      expect(eligibleLiveDragNodeIds(value, [kind]), kind).toEqual([])
      expect(createNodeMoveSession(value, [kind]).liveEligibilityFailure, kind).toBe('unsupported-node')
    }

    const parentKinds: NodeKind[] = ['rect', 'container', 'dbmlTable', 'bpmnTask']
    for (const kind of parentKinds) {
      const value = board(node('parent', { node_type: kind }), node('child', { parent_node_id: 'parent' }))
      expect(eligibleLiveDragNodeIds(value, ['parent']), kind).toEqual(['parent', 'child'])
    }

    const hiddenStructuralChild = board(
      node('group', { node_type: 'container' }),
      node('hidden-timeline', { node_type: 'timeline', parent_node_id: 'group', hidden: true }),
      node('layer-hidden-timeline', { node_type: 'timeline', parent_node_id: 'group', layer_index: 1 }),
    )
    hiddenStructuralChild.layers = [{ id: 'ground', name: 'Ground' }, { id: 'hidden', name: 'Hidden', hidden: true }]
    const session = createNodeMoveSession(hiddenStructuralChild, ['group'])
    expect(session.movingNodeIds.size).toBe(3)
    expect(session.liveNodeIds).toEqual(['group'])
    expect(session.liveEligibilityFailure).toBeNull()
  })

  it('exposes a selected BPMN process with nested pools, lanes, and supported leaves', () => {
    const value = board(
      node('process', { node_type: 'bpmnContainer', x: 10, y: 20, width: 500, height: 400 }),
      node('pool', { node_type: 'bpmnPool', x: 30, y: 50, parent_node_id: 'process' }),
      node('lane', { node_type: 'bpmnLane', x: 40, y: 70, parent_node_id: 'pool' }),
      node('task', { node_type: 'bpmnTask', x: 80, y: 100, parent_node_id: 'lane' }),
      node('nested-process', { node_type: 'bpmnContainer', x: 300, y: 80, parent_node_id: 'process' }),
      node('nested-lane', { node_type: 'bpmnLane', x: 320, y: 120, parent_node_id: 'nested-process' }),
      node('event', { node_type: 'bpmnEndEvent', x: 500, y: 140, parent_node_id: 'nested-lane' }),
    )

    const session = createNodeMoveSession(value, ['process'])
    expect([...session.movingNodeIds]).toEqual([
      'process', 'pool', 'lane', 'task', 'nested-process', 'nested-lane', 'event',
    ])
    expect(session.liveNodeIds).toEqual([
      'process', 'pool', 'lane', 'task', 'nested-process', 'nested-lane', 'event',
    ])
    expect(session.liveEligibilityFailure).toBeNull()

    const plan = session.plan([{ id: 'process', x: 60, y: 90 }])
    expect(plan.moves).toHaveLength(7)
    expect(plan.positions.get('lane')).toEqual({ x: 90, y: 140 })
    expect(plan.positions.get('task')).toEqual({ x: 130, y: 170 })
    expect(plan.positions.get('event')).toEqual({ x: 550, y: 210 })
  })

  it('exposes a directly selected BPMN pool subtree without moving its process parent', () => {
    const value = board(
      node('process', { node_type: 'bpmnContainer', x: 10, y: 20, width: 500, height: 400 }),
      node('pool', { node_type: 'bpmnPool', x: 30, y: 50, parent_node_id: 'process' }),
      node('lane', { node_type: 'bpmnLane', x: 40, y: 70, parent_node_id: 'pool' }),
      node('task', { node_type: 'bpmnTask', x: 80, y: 100, parent_node_id: 'lane' }),
    )

    const session = createNodeMoveSession(value, ['pool'])
    expect([...session.movingNodeIds]).toEqual(['pool', 'lane', 'task'])
    expect(session.liveNodeIds).toEqual(['pool', 'lane', 'task'])
    expect(session.liveEligibilityFailure).toBeNull()

    const plan = session.plan([{ id: 'pool', x: 90, y: 110 }])
    expect(plan.positions.has('process')).toBe(false)
    expect(plan.positions.get('lane')).toEqual({ x: 100, y: 130 })
    expect(plan.positions.get('task')).toEqual({ x: 140, y: 160 })
  })

  it('rejects mixed BPMN subtrees with visible unsupported descendants or selected edges', () => {
    const value = board(
      node('process', { node_type: 'bpmnContainer' }),
      node('lane', { node_type: 'bpmnLane', parent_node_id: 'process' }),
      node('task', { node_type: 'bpmnTask', parent_node_id: 'lane' }),
      node('timeline', { node_type: 'timeline', parent_node_id: 'process' }),
    )

    const session = createNodeMoveSession(value, ['process'])
    expect([...session.movingNodeIds]).toEqual(['process', 'lane', 'task', 'timeline'])
    expect(session.liveNodeIds).toEqual([])
    expect(session.liveEligibilityFailure).toBe('unsupported-node')

    const selectedEdgeSession = createNodeMoveSession(value, ['process'], ['selected-edge'])
    expect(selectedEdgeSession.liveNodeIds).toEqual([])
    expect(selectedEdgeSession.liveEligibilityFailure).toBe('selected-edge')
  })

  it('does not admit BPMN structural descendants beneath a non-BPMN selected root', () => {
    const value = board(
      node('group', { node_type: 'container' }),
      node('pool', { node_type: 'bpmnPool', parent_node_id: 'group' }),
      node('lane', { node_type: 'bpmnLane', parent_node_id: 'pool' }),
      node('task', { node_type: 'bpmnTask', parent_node_id: 'lane' }),
    )

    const session = createNodeMoveSession(value, ['group'])
    expect([...session.movingNodeIds]).toEqual(['group', 'pool', 'lane', 'task'])
    expect(session.liveNodeIds).toEqual([])
    expect(session.liveEligibilityFailure).toBe('unsupported-node')
  })

  it('keeps direct BPMN lane movement reserved for lane reordering', () => {
    const value = board(
      node('pool', { node_type: 'bpmnPool' }),
      node('lane', { node_type: 'bpmnLane', parent_node_id: 'pool' }),
      node('task', { node_type: 'bpmnTask', parent_node_id: 'lane' }),
    )

    const session = createNodeMoveSession(value, ['lane'])
    expect([...session.movingNodeIds]).toEqual([])
    expect(session.liveNodeIds).toEqual([])
    expect(session.liveEligibilityFailure).toBe('unsupported-node')
    expect(session.plan([{ id: 'lane', x: 30, y: 40 }]).moves).toEqual([])
  })

  it('applies the shared inclusive live-drag budgets to structural subtrees', () => {
    expect(CANVAS_LIVE_DRAG_BUDGET).toEqual({
      maximumNodes: 100,
      maximumDisplayParts: 300,
      maximumIncidentEdges: 120,
    })

    const subtreeSession = (totalNodeCount: number) => {
      const value = board(
        node('process', { node_type: 'bpmnContainer' }),
        ...Array.from({ length: totalNodeCount - 1 }, (_, index) => node(`task-${index}`, {
          node_type: 'bpmnTask',
          parent_node_id: 'process',
        })),
      )
      return createNodeMoveSession(value, ['process'])
    }
    const fallbackReason = (session: ReturnType<typeof createNodeMoveSession>, displayPartCount: number) => liveDragFallbackReason({
      eligibilityFailure: session.liveEligibilityFailure,
      candidateNodeCount: session.movingNodeIds.size,
      requiredDisplayCount: session.liveNodeIds.length,
      availableNodeCount: session.liveNodeIds.length,
      displayPartCount,
      incidentEdgeCount: session.incidentEdgeIds.length,
    })

    const atLimit = subtreeSession(100)
    expect(atLimit.liveNodeIds).toHaveLength(100)
    expect(fallbackReason(atLimit, 300)).toBe('none')

    const overLimit = subtreeSession(101)
    expect(overLimit.liveNodeIds).toHaveLength(101)
    expect(fallbackReason(overLimit, 300)).toBe('node-budget')
  })
})
