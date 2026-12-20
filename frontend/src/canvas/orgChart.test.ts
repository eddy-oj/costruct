import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasNode, ModelObject } from '../types'
import { edgePathLength, edgePathPoints, sampleEdgePath } from './engine/edgePath'
import { createCanvasStore } from './engine/store'
import { buildStarterOrgChart, calculateOrgChartLayout, isOrgChartReportingEdge, makeOrgChartReportingEdge, makeOrgChartRoleNode, orgChartReportingPaintOrder, orgChartReportingPolicy } from './orgChart'

const camera = { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }
const board = (): BoardDocument => ({ id: 'board', name: 'Board', revision: 0, camera, layers: [], nodes: {}, edges: {}, order: [] })
const role = (id: string, name: string): ModelObject => ({
  id, project_id: 'project', folder_id: null, object_type: 'role', name,
  metadata_values: { glyph: name.split(/\s+/).map((part) => part[0]).join('') }, created_at: '', updated_at: '',
})

describe('organisation chart projection', () => {
  it('requires reusable role identities rather than inventing chart-only objects', () => {
    expect(() => buildStarterOrgChart({ board: board(), name: 'Empty', center: { x: 0, y: 0 }, roles: [], layerIndex: 0 })).toThrow(/reusable role/)
    expect(() => buildStarterOrgChart({
      board: board(), name: 'Item', center: { x: 0, y: 0 }, roles: [{ ...role('item', 'Item'), object_type: 'item' }], layerIndex: 0,
    })).toThrow(/reusable role/)
  })

  it('builds reusable role placements and reporting edges without a second model', () => {
    const source = board()
    const roles = [role('chief', 'Chief Executive'), role('ops', 'Operations Lead'), role('tech', 'Technology Lead')]
    const graph = buildStarterOrgChart({ board: source, name: 'Leadership', center: { x: 600, y: 400 }, roles, layerIndex: 0 })

    expect(graph.container).toMatchObject({ node_type: 'container', payload: { orgChart: true } })
    expect(graph.nodes.map((node) => node.model_object_id)).toEqual(['chief', 'ops', 'tech'])
    expect(graph.nodes.every((node) => node.parent_node_id === graph.container.id && node.payload.orgChartRole === true)).toBe(true)
    expect(graph.edges.every(isOrgChartReportingEdge)).toBe(true)
    expect(graph.nodes[0].y).toBeLessThan(graph.nodes[1].y)
    expect(graph.nodes[1].y).toBe(graph.nodes[2].y)
  })

  it('routes reporting arrows vertically into laid-out sibling roles', () => {
    const source = board()
    const roles = [
      role('chief', 'Chief Executive'),
      role('ops', 'Operations Lead'),
      role('tech', 'Technology Lead'),
      role('finance', 'Finance Lead'),
    ]
    const graph = buildStarterOrgChart({ board: source, name: 'Leadership', center: { x: 600, y: 400 }, roles, layerIndex: 0 })
    const nodes = new Map(graph.nodes.map((node) => [node.id, node]))

    for (const edge of graph.edges) {
      const manager = nodes.get(edge.source_node_id!)!
      const report = nodes.get(edge.target_node_id!)!
      const from = { x: manager.x + manager.width / 2, y: manager.y + manager.height }
      const to = { x: report.x + report.width / 2, y: report.y }
      const points = edgePathPoints(edge, from, to)

      expect(points[1].x).toBe(from.x)
      expect(points.at(-2)!.x).toBe(to.x)
      expect(sampleEdgePath(points, 0).angle).toBeCloseTo(Math.PI / 2)
      expect(sampleEdgePath(points, edgePathLength(points)).angle).toBeCloseTo(Math.PI / 2)
    }
  })

  it('paints reporting lines above their chart background and validates safe rewiring', () => {
    const source = board()
    const roles = [
      role('chief', 'Chief Executive'),
      role('ops', 'Operations Lead'),
      role('tech', 'Technology Lead'),
      role('finance', 'Finance Lead'),
    ]
    const graph = buildStarterOrgChart({ board: source, name: 'Leadership', center: { x: 600, y: 400 }, roles, layerIndex: 0 })
    source.nodes = { [graph.container.id]: graph.container, ...Object.fromEntries(graph.nodes.map((node) => [node.id, node])) }
    source.edges = Object.fromEntries(graph.edges.map((edge) => [edge.id, edge]))
    source.order = [graph.container.id, ...graph.nodes.map((node) => node.id), ...graph.edges.map((edge) => edge.id)]

    expect(orgChartReportingPaintOrder(source, graph.container.id, graph.edges[0].id)).toBeLessThan(0)
    expect(orgChartReportingPaintOrder(source, graph.edges[0].id, graph.container.id)).toBeGreaterThan(0)
    expect(orgChartReportingPolicy(source, graph.nodes[2].id, graph.nodes[1].id, graph.edges[0].id)).toEqual({ allowed: true })
    expect(orgChartReportingPolicy(source, null, graph.nodes[1].id, graph.edges[0].id).reason).toMatch(/connect two roles/i)
    expect(orgChartReportingPolicy(source, graph.nodes[1].id, graph.nodes[1].id, graph.edges[0].id).reason).toMatch(/itself/i)
    expect(orgChartReportingPolicy(source, graph.nodes[0].id, graph.nodes[2].id, graph.edges[0].id).reason).toMatch(/already exists/i)
    expect(orgChartReportingPolicy(source, graph.nodes[3].id, graph.nodes[2].id, graph.edges[0].id).reason).toMatch(/one direct manager/i)

    graph.edges[1].source_node_id = graph.nodes[1].id
    graph.edges[1].target_node_id = graph.nodes[2].id
    expect(orgChartReportingPolicy(source, graph.nodes[2].id, graph.nodes[0].id, graph.edges[2].id).reason).toMatch(/cycle/i)

    const second = buildStarterOrgChart({ board: source, name: 'Second', center: { x: 1600, y: 400 }, roles: [role('other', 'Other')], layerIndex: 0 })
    source.nodes[second.container.id] = second.container
    source.nodes[second.nodes[0].id] = second.nodes[0]
    expect(orgChartReportingPolicy(source, graph.nodes[0].id, second.nodes[0].id, graph.edges[0].id).reason).toMatch(/same organisation chart/i)
  })

  it('commits valid reporting rewires once and rejects invalid endpoint changes', () => {
    const source = board()
    const graph = buildStarterOrgChart({
      board: source,
      name: 'Leadership',
      center: { x: 600, y: 400 },
      roles: [role('chief', 'Chief Executive'), role('ops', 'Operations Lead'), role('tech', 'Technology Lead')],
      layerIndex: 0,
    })
    source.nodes = { [graph.container.id]: graph.container, ...Object.fromEntries(graph.nodes.map((node) => [node.id, node])) }
    source.edges = Object.fromEntries(graph.edges.map((edge) => [edge.id, edge]))
    source.order = [graph.container.id, ...graph.nodes.map((node) => node.id), ...graph.edges.map((edge) => edge.id)]
    const store = createCanvasStore(source)
    const edge = graph.edges[0]

    expect(store.actions.updateEdge(edge.id, { source_node_id: graph.nodes[2].id, directed: false })).toBe(true)
    expect(store.doc.board.edges[edge.id]).toMatchObject({
      source_node_id: graph.nodes[2].id,
      target_node_id: graph.nodes[1].id,
      directed: true,
      style: { orgChartReporting: true },
    })
    expect(store.actions.updateEdge(edge.id, { target_node_id: null })).toBe(false)
    expect(store.doc.board.edges[edge.id].target_node_id).toBe(graph.nodes[1].id)
    expect(store.actions.undo()).not.toBeNull()
    expect(store.doc.board.edges[edge.id].source_node_id).toBe(graph.nodes[0].id)
    expect(store.actions.undo()).toBeNull()
  })

  it('keeps attached aesthetic labels with roles during auto-layout and role insertion', () => {
    const source = board()
    const graph = buildStarterOrgChart({
      board: source,
      name: 'Leadership',
      center: { x: 600, y: 400 },
      roles: [role('chief', 'Chief Executive'), role('ops', 'Operations Lead')],
      layerIndex: 0,
    })
    const report = graph.nodes[1]
    const original = { x: report.x, y: report.y }
    report.x += 240
    report.y += 30
    const badge: CanvasNode = {
      id: 'badge', board_id: source.id, node_type: 'text', x: report.x + report.width - 20, y: report.y - 12,
      width: 48, height: 28, style: { cornerRadius: 'pill' }, label: { text: 'x2' }, layer_index: 0, lift: 0,
      parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 20, revision: 0,
    }
    source.nodes = { [graph.container.id]: graph.container, ...Object.fromEntries(graph.nodes.map((node) => [node.id, node])), [badge.id]: badge }
    source.edges = Object.fromEntries(graph.edges.map((edge) => [edge.id, edge]))
    source.order = [graph.container.id, ...graph.nodes.map((node) => node.id), badge.id, ...graph.edges.map((edge) => edge.id)]
    const store = createCanvasStore(source)
    expect(store.actions.attachCanvasNode(badge.id, report.id)).toBe(true)
    expect(store.doc.board.nodes[badge.id]).toMatchObject({
      parent_node_id: report.id, payload: { parentRelation: 'visual_attachment' },
    })
    store.actions.setSelectionLocked(true)
    const badgeOffset = { x: badge.x - report.x, y: badge.y - report.y }

    expect(store.actions.autoLayoutOrgChart(graph.container.id)).toBe(true)
    expect(store.doc.board.nodes[report.id]).toMatchObject(original)
    expect(store.doc.board.nodes[badge.id]).toMatchObject({ x: original.x + badgeOffset.x, y: original.y + badgeOffset.y })
    expect(store.doc.board.nodes[badge.id].payload.orgChartRole).toBeUndefined()

    const badgeBeforeInsert = { x: store.doc.board.nodes[badge.id].x, y: store.doc.board.nodes[badge.id].y }
    const reportBeforeInsert = { x: store.doc.board.nodes[report.id].x, y: store.doc.board.nodes[report.id].y }
    const added = makeOrgChartRoleNode(role('tech', 'Technology Lead'), {
      boardId: source.id, containerId: graph.container.id, point: { x: 600, y: 400 }, layerIndex: 0, sortOrder: 30,
    })
    const edge = makeOrgChartReportingEdge(source.id, graph.nodes[0].id, added.id, 31)

    expect(store.actions.createOrgChartRole(added, edge, graph.container.id)).toBe(true)
    const movedReport = store.doc.board.nodes[report.id]
    expect(store.doc.board.nodes[badge.id]).toMatchObject({
      x: badgeBeforeInsert.x + movedReport.x - reportBeforeInsert.x,
      y: badgeBeforeInsert.y + movedReport.y - reportBeforeInsert.y,
    })
  })

  it('lays out a large hierarchy deterministically and records one undo step', () => {
    const source = board()
    const roles = Array.from({ length: 1_001 }, (_, index) => role(`role-${index}`, `Role ${index}`))
    const graph = buildStarterOrgChart({ board: source, name: 'Large organisation', center: { x: 0, y: 0 }, roles, layerIndex: 0 })
    source.nodes = { [graph.container.id]: graph.container, ...Object.fromEntries(graph.nodes.map((node) => [node.id, node])) }
    source.edges = Object.fromEntries(graph.edges.map((edge) => [edge.id, edge]))
    source.order = [...Object.keys(source.nodes), ...Object.keys(source.edges)]
    const changed = graph.nodes[1]
    const originalX = changed.x
    changed.x += 500
    graph.edges[0].source = { port: 'right', offset: 0.25 }
    graph.edges[0].target = { port: 'left', offset: 0.75 }
    graph.edges[0].waypoints = [{ x: 12, y: 34 }]
    graph.edges[0].style = { ...graph.edges[0].style, manualRoute: true }
    const layout = calculateOrgChartLayout(source, graph.container.id)!
    expect(layout).toMatchObject({ roleCount: 1_001, rankCount: 2 })

    const store = createCanvasStore(source)
    expect(store.actions.autoLayoutOrgChart(graph.container.id)).toBe(true)
    expect(store.doc.board.nodes[changed.id].x).toBe(originalX)
    expect(store.doc.board.edges[graph.edges[0].id]).toMatchObject({
      source: { port: 'right', offset: 0.5 }, target: { port: 'left', offset: 0.5 }, waypoints: [],
    })
    expect(store.doc.board.edges[graph.edges[0].id].style.manualRoute).toBeUndefined()
    expect(store.actions.undo()).not.toBeNull()
    expect(store.doc.board.nodes[changed.id].x).toBe(originalX + 500)
  })
})
