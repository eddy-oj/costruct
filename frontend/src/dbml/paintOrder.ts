import type { BoardDocument, ID } from '../types'
import { canvasEdgeLayer } from '../canvas/layers'

/** Stable ordering constraints, rather than pairwise exceptions that can form sort cycles. */
export function dbmlPaintOrder(board: BoardDocument, baseline: readonly ID[]): ID[] {
  const layers = new Map<number, ID[]>()
  for (const id of baseline) {
    const node = board.nodes[id], edge = board.edges[id]
    const layer = node?.layer_index ?? (edge ? canvasEdgeLayer(board, edge) : 0)
    const ids = layers.get(layer) || []
    ids.push(id)
    layers.set(layer, ids)
  }
  return [...layers.entries()].sort(([a], [b]) => a - b).flatMap(([, ids]) => {
    const phase = (id: ID) => {
      const kind = board.nodes[id]?.node_type
      return kind === 'dbmlDatabase' ? 0 : kind === 'dbmlTableGroup' ? 1
        : board.edges[id]?.style.dbmlRelationship === true ? 2 : kind === 'dbmlTable' ? 3 : -1
    }
    if (!ids.some((id) => phase(id) >= 0)) return ids
    const ranks = new Map(ids.map((id, index) => [id, index]))
    // Three virtual barriers connect phases in linear space, even for large schemas.
    const count = ids.length + 3
    const next: number[][] = Array.from({ length: count }, () => [])
    const degree = Array<number>(count).fill(0)
    const connect = (from: number, to: number) => { next[from].push(to); degree[to]++ }
    connect(ids.length, ids.length + 1)
    connect(ids.length + 1, ids.length + 2)
    ids.forEach((id, index) => {
      const category = phase(id)
      if (category >= 0) {
        if (category > 0) connect(ids.length + category - 1, index)
        if (category < 3) connect(index, ids.length + category)
      }
      const parent = board.nodes[id]?.parent_node_id
      if (parent && ranks.has(parent)) connect(ranks.get(parent)!, index)
    })
    // Earliest available baseline item wins; barriers have no visual footprint.
    const heap: number[] = []
    const priority = (index: number) => index >= ids.length ? -1 : index
    const push = (value: number) => {
      heap.push(value)
      let index = heap.length - 1
      while (index > 0) {
        const parent = (index - 1) >> 1
        if (priority(heap[parent]) <= priority(value)) break
        heap[index] = heap[parent]; index = parent
      }
      heap[index] = value
    }
    const pop = () => {
      const result = heap[0], last = heap.pop()!
      if (heap.length) {
        let index = 0
        while (index * 2 + 1 < heap.length) {
          let child = index * 2 + 1
          if (child + 1 < heap.length && priority(heap[child + 1]) < priority(heap[child])) child++
          if (priority(last) <= priority(heap[child])) break
          heap[index] = heap[child]; index = child
        }
        heap[index] = last
      }
      return result
    }
    degree.forEach((value, index) => { if (!value) push(index) })
    const result: ID[] = []
    while (heap.length) {
      const index = pop()
      if (index < ids.length) result.push(ids[index])
      for (const target of next[index]) if (--degree[target] === 0) push(target)
    }
    // Malformed cyclic containment must never make objects disappear.
    return result.length === ids.length ? result : ids
  })
}
