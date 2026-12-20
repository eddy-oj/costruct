import { describe, expect, it } from 'vitest'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../types'
import { calculateGenericAutoLayout } from './genericAutoLayout'

function node(id: string, sortOrder: number, patch: Partial<CanvasNode> = {}): CanvasNode {
  return {
    id, board_id: 'board', node_type: 'rect', x: sortOrder * 17, y: sortOrder * 11, width: 100, height: 60,
    style: {}, label: { text: id }, layer_index: 0, lift: 0, parent_node_id: null,
    locked: false, hidden: false, payload: {}, sort_order: sortOrder, revision: 0,
    ...patch,
  }
}

function edge(id: string, source: string, target: string, directed = true): CanvasEdge {
  return {
    id, board_id: 'board', source_node_id: source, target_node_id: target, source: {}, target: {}, waypoints: [],
    routing: 'straight', style: {}, label: '', directed, rewirable: true, sort_order: 0, revision: 0,
  }
}

function board(nodes: CanvasNode[], edges: CanvasEdge[] = []): BoardDocument {
  return {
    id: 'board', name: 'Board', revision: 0,
    camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
    layers: [], nodes: Object.fromEntries(nodes.map((item) => [item.id, item])), edges: Object.fromEntries(edges.map((item) => [item.id, item])),
    order: [...nodes.map((item) => item.id), ...edges.map((item) => item.id)],
  }
}

describe('generic canvas auto-layout', () => {
  it('uses connector direction to produce deterministic hierarchy columns', () => {
    const nodes = [node('a', 0), node('b', 1), node('c', 2, { height: 90 }), node('d', 3)]
    const graph = board(nodes, [edge('ab', 'a', 'b'), edge('ac', 'a', 'c'), edge('bd', 'b', 'd'), edge('cd', 'c', 'd')])

    const layout = calculateGenericAutoLayout(graph, nodes.map((item) => item.id))

    expect(layout.size).toBe(4)
    expect(layout.get('a')!.x).toBeLessThan(layout.get('b')!.x)
    expect(layout.get('b')!.x).toBe(layout.get('c')!.x)
    expect(layout.get('b')!.y + nodes[1].height).toBeLessThan(layout.get('c')!.y)
    expect(layout.get('b')!.x).toBeLessThan(layout.get('d')!.x)
    expect(calculateGenericAutoLayout(graph, nodes.map((item) => item.id))).toEqual(layout)
  })

  it('packs heterogeneous unconnected shapes without collisions', () => {
    const nodes = [
      node('a', 0, { width: 220, height: 50 }), node('b', 1, { width: 70, height: 130 }),
      node('c', 2, { width: 150, height: 75 }), node('d', 3, { width: 90, height: 40 }),
      node('e', 4, { width: 120, height: 100 }),
    ]
    const layout = calculateGenericAutoLayout(board(nodes), nodes.map((item) => item.id))
    const boxes = nodes.map((item) => ({ ...layout.get(item.id)!, width: item.width, height: item.height }))

    for (let left = 0; left < boxes.length; left += 1) {
      for (let right = left + 1; right < boxes.length; right += 1) {
        const a = boxes[left]
        const b = boxes[right]
        expect(a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y).toBe(true)
      }
    }
  })

  it('leaves locked, grouped, and domain-owned nodes to their dedicated editors', () => {
    const freeA = node('free-a', 0)
    const freeB = node('free-b', 1)
    const locked = node('locked', 2, { locked: true })
    const grouped = node('grouped', 3, { parent_node_id: 'group' })
    const group = node('group', 4, { node_type: 'container', payload: { visualGroup: true } })
    const bpmn = node('bpmn', 5, { node_type: 'bpmnTask' })
    const graph = board([freeA, freeB, locked, grouped, group, bpmn])

    expect([...calculateGenericAutoLayout(graph, graph.order).keys()]).toEqual(['free-a', 'free-b'])
  })

  it('keeps directed cycles stable in one non-overlapping column', () => {
    const nodes = [node('a', 0), node('b', 1), node('c', 2)]
    const graph = board(nodes, [edge('ab', 'a', 'b'), edge('bc', 'b', 'c'), edge('ca', 'c', 'a')])
    const layout = calculateGenericAutoLayout(graph, nodes.map((item) => item.id))

    expect(new Set([...layout.values()].map((patch) => patch.x)).size).toBe(1)
    expect(new Set([...layout.values()].map((patch) => patch.y)).size).toBe(3)
  })

  it('lays out a 10,000-node directed chain without recursive graph traversal', () => {
    const nodes = Array.from({ length: 10_000 }, (_, index) => node(`node-${index}`, index))
    const edges = nodes.slice(1).map((item, index) => edge(`edge-${index}`, nodes[index].id, item.id))

    const layout = calculateGenericAutoLayout(board(nodes, edges), nodes.map((item) => item.id))

    expect(layout.size).toBe(10_000)
    expect(layout.get('node-9999')!.x).toBeGreaterThan(layout.get('node-0')!.x)
  })
})
