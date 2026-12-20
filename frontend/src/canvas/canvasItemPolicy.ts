import type { BoardDocument, BoardSnapshot, CanvasNode, ID } from '../types'
import { nodeVisualSize } from '../timeline/visualGeometry'
import { orgChartContainerForNode } from './orgChart'
import { isVisualGroup } from './visualGroups'
import { isSemanticCanvasItem } from './relationships'
import { canBecomeCanvasBadge, isCanvasBadge } from './badges'

export type CanvasNodeDropKind = 'attachment' | 'timeline-task' | 'dbml-table-group'

export interface CanvasNodeDropIntent {
  kind: CanvasNodeDropKind
  sourceId: ID
  sourceIds?: readonly ID[]
  anchorId?: ID
  relationship?: 'visual-attachment' | 'semantic-child'
  targetId: ID
  position?: { x: number; y: number }
}

export interface CanvasNodeDropSession {
  readonly draggedRootIds: readonly ID[]
  readonly candidateCount: number
  readonly lastCandidateCheckCount: number
  resolve(positionOverrides?: ReadonlyMap<ID, { x: number; y: number }>): CanvasNodeDropIntent | null
}

export interface CanvasItemPolicyDecision {
  allowed: boolean
  reason?: string
}

const MIN_OVERLAP_RATIO = 0.18
const DROP_INDEX_CELL_SIZE = 256
const MAX_INDEX_CELLS_PER_RECT = 64
const VISUAL_ATTACHMENT_SOURCE_TYPES = new Set<CanvasNode['node_type']>(['text', 'rect', 'circle', 'code', 'icon', 'image'])
const VISUAL_ATTACHMENT_TARGET_TYPES = new Set<CanvasNode['node_type']>(['rect', 'circle', 'code', 'icon', 'image', 'container'])

export const isDatabaseCanvasNode = (node: CanvasNode) => ['dbmlDatabase', 'dbmlTableGroup', 'dbmlTable'].includes(node.node_type)
export const isBpmnCanvasNode = (node: CanvasNode) => node.node_type.startsWith('bpmn')
export const isTimelineCanvasNode = (node: CanvasNode) => node.node_type === 'timeline'

export const isVisualAttachment = (node: CanvasNode | null | undefined): boolean =>
  node?.payload.parentRelation === 'visual_attachment'

/** Generic canvas grouping must not rewrite the hierarchy owned by a domain editor. */
export const isGenericCanvasItem = (node: CanvasNode) =>
  !isDatabaseCanvasNode(node)
  && !isBpmnCanvasNode(node)
  && node.node_type !== 'timeline'
  && node.node_type !== 'combinedTimelineView'

const isGenericCanvasDropSource = (node: CanvasNode) => isGenericCanvasItem(node) && node.node_type !== 'container'

/** Visual attachments are lightweight layout context, not semantic containment. */
export function canvasVisualAttachmentPolicy(board: BoardDocument, childId: ID, parentId: ID): CanvasItemPolicyDecision {
  const child = board.nodes[childId]
  const parent = board.nodes[parentId]
  if (!child || !parent || child.id === parent.id) return { allowed: false, reason: 'An item cannot be attached to itself.' }
  if (!isGenericCanvasItem(child)) return { allowed: false, reason: 'This hierarchy is managed by its domain editor.' }
  if (Boolean(isSemanticCanvasItem(child))) return { allowed: false, reason: 'Canvas items keep their semantic hierarchy; attach a text or drawing visual instead.' }
  if (!VISUAL_ATTACHMENT_SOURCE_TYPES.has(child.node_type)) return { allowed: false, reason: 'Only text and drawing visuals can be attached.' }
  if (isVisualGroup(parent) || isCanvasBadge(parent) || (
    !VISUAL_ATTACHMENT_TARGET_TYPES.has(parent.node_type)
    && !isSemanticCanvasItem(parent)
    && isGenericCanvasItem(parent)
  )) {
    return { allowed: false, reason: 'Attach visuals to a shape or canvas item.' }
  }
  if (child.locked || child.hidden || parent.locked || parent.hidden) return { allowed: false, reason: 'Locked or hidden items cannot be attached.' }
  if (child.layer_index !== parent.layer_index) return { allowed: false, reason: 'Parent and child must be on the same canvas layer.' }
  if (child.parent_node_id === parent.id) return { allowed: false, reason: 'This visual is already attached to that parent.' }
  if (isCanvasNodeAncestor(board, child.id, parent.id)) return { allowed: false, reason: 'That attachment would create a hierarchy cycle.' }
  return { allowed: true }
}

/** Badges are visual annotations and may attach to domain-managed nodes without changing domain hierarchy. */
export function canvasBadgeAttachmentPolicy(board: BoardDocument, childId: ID, parentId: ID): CanvasItemPolicyDecision {
  const child = board.nodes[childId]
  const parent = board.nodes[parentId]
  if (!child || !parent || child.id === parent.id) return { allowed: false, reason: 'An item cannot be attached to itself.' }
  if (!canBecomeCanvasBadge(child) && !isCanvasBadge(child)) return { allowed: false, reason: 'Use a text, rectangle, circle, or icon as a badge.' }
  if (isCanvasBadge(parent)) return { allowed: false, reason: 'Attach badges to the item they describe, not to another badge.' }
  if (isVisualGroup(parent)) return { allowed: false, reason: 'Attach badges to an item, not to a visual group.' }
  if (child.locked || child.hidden || parent.locked || parent.hidden) return { allowed: false, reason: 'Locked or hidden items cannot be attached.' }
  if (child.layer_index !== parent.layer_index) return { allowed: false, reason: 'Badge and parent must be on the same canvas layer.' }
  if (child.parent_node_id === parent.id) return { allowed: false, reason: 'This visual is already attached to that item.' }
  if (isCanvasNodeAncestor(board, child.id, parent.id)) return { allowed: false, reason: 'That attachment would create a hierarchy cycle.' }
  return { allowed: true }
}

function dbmlDatabaseId(board: BoardDocument, node: CanvasNode) {
  if (node.node_type === 'dbmlDatabase') return node.id
  const explicit = String(node.payload.dbmlDatabaseId || '')
  if (explicit && board.nodes[explicit]?.node_type === 'dbmlDatabase') return explicit
  const seen = new Set<ID>()
  let parentId = node.parent_node_id
  while (parentId && !seen.has(parentId)) {
    seen.add(parentId)
    const parent = board.nodes[parentId]
    if (!parent) return ''
    if (parent.node_type === 'dbmlDatabase') return parent.id
    parentId = parent.parent_node_id
  }
  return ''
}

export function isCanvasNodeAncestor(board: BoardDocument, ancestorId: ID, nodeId: ID): boolean {
  const seen = new Set<ID>()
  let parentId = board.nodes[nodeId]?.parent_node_id
  while (parentId && !seen.has(parentId)) {
    if (parentId === ancestorId) return true
    seen.add(parentId)
    parentId = board.nodes[parentId]?.parent_node_id || null
  }
  return false
}

export function canvasItemHierarchyPolicy(board: BoardDocument, childId: ID, parentId: ID): CanvasItemPolicyDecision {
  const child = board.nodes[childId]
  const parent = board.nodes[parentId]
  if (!child || !parent || child.id === parent.id) return { allowed: false, reason: 'An item cannot contain itself.' }
  if (!isSemanticCanvasItem(child) || !isSemanticCanvasItem(parent)) return { allowed: false, reason: 'Only items can form a parent-child relationship.' }
  if (!isGenericCanvasItem(child) || !isGenericCanvasItem(parent)) return { allowed: false, reason: 'This hierarchy is managed by its domain editor.' }
  if (child.locked || child.hidden || parent.locked || parent.hidden) return { allowed: false, reason: 'Locked or hidden items cannot be reparented.' }
  if (child.layer_index !== parent.layer_index) return { allowed: false, reason: 'Parent and child must be on the same canvas layer.' }
  if (child.parent_node_id === parent.id) return { allowed: false, reason: 'This item is already a child of that parent.' }
  if (isCanvasNodeAncestor(board, child.id, parent.id)) return { allowed: false, reason: 'That relationship would create a hierarchy cycle.' }
  const currentParent = child.parent_node_id ? board.nodes[child.parent_node_id] : null
  if (currentParent && isVisualGroup(currentParent)) return { allowed: false, reason: 'Remove the item from its visual group before making it a child.' }
  return { allowed: true }
}

function descendantsOf(board: BoardDocument, roots: Iterable<ID>): Set<ID> {
  const excluded = new Set(roots)
  let changed = true
  while (changed) {
    changed = false
    for (const node of Object.values(board.nodes)) {
      if (!node.parent_node_id || !excluded.has(node.parent_node_id) || excluded.has(node.id)) continue
      excluded.add(node.id)
      changed = true
    }
  }
  return excluded
}

interface CachedDropCandidate {
  intent: CanvasNodeDropIntent
  left: number
  top: number
  right: number
  bottom: number
  area: number
  centerX: number
  centerY: number
  order: number
  dbmlUngroup: boolean
  priority: number
}

function orgChartDropPriority(board: BoardDocument, target: CanvasNode): number {
  const chart = orgChartContainerForNode(board, target)
  if (!chart) return 1
  let depth = 0
  let current: CanvasNode | undefined = target
  const seen = new Set<ID>()
  while (current && current.id !== chart.id && !seen.has(current.id)) {
    seen.add(current.id)
    depth += 1
    current = current.parent_node_id ? board.nodes[current.parent_node_id] : undefined
  }
  return 1 + depth
}

/** Cache hierarchy, order and candidate geometry for one native node gesture. */
export function createCanvasNodeDropSession(
  board: BoardDocument,
  snapshot: BoardSnapshot,
  draggedRootIds: Iterable<ID>,
  anchorId?: ID,
): CanvasNodeDropSession {
  const selectedIds = [...new Set(draggedRootIds)].filter((id) => Boolean(board.nodes[id]))
  const selectedIdSet = new Set(selectedIds)
  const roots = selectedIds.filter((id) => {
    let parentId = board.nodes[id]?.parent_node_id
    const seen = new Set<ID>()
    while (parentId && !seen.has(parentId)) {
      if (selectedIdSet.has(parentId)) return false
      seen.add(parentId)
      parentId = board.nodes[parentId]?.parent_node_id || null
    }
    return true
  })
  const empty = (): CanvasNodeDropSession => ({ draggedRootIds: roots, candidateCount: 0, lastCandidateCheckCount: 0, resolve: () => null })
  if (!roots.length) return empty()
  const storedSource = board.nodes[roots[0]]
  const multiSource = roots.length > 1
  const dbmlTableSource = storedSource.node_type === 'dbmlTable'
  const storedParent = storedSource.parent_node_id ? board.nodes[storedSource.parent_node_id] : null
  if (multiSource) {
    if (roots.some((id) => {
      const source = board.nodes[id]
      const parent = source?.parent_node_id ? board.nodes[source.parent_node_id] : null
      return !source || !isGenericCanvasDropSource(source) || Boolean(parent && isVisualGroup(parent))
    })) return empty()
  } else if (!dbmlTableSource && (!isGenericCanvasDropSource(storedSource) || (storedParent && isVisualGroup(storedParent)))) return empty()
  const sourceDatabaseId = dbmlTableSource ? dbmlDatabaseId(board, storedSource) : ''
  const sourceGroup = dbmlTableSource && storedSource.parent_node_id && board.nodes[storedSource.parent_node_id]?.node_type === 'dbmlTableGroup'
    ? board.nodes[storedSource.parent_node_id]
    : undefined
  const sourceGroupSize = sourceGroup ? nodeVisualSize(sourceGroup, snapshot, board) : undefined

  const excluded = descendantsOf(board, roots)
  const storedAnchor = anchorId && excluded.has(anchorId) && board.nodes[anchorId] ? board.nodes[anchorId] : storedSource
  const sourceSize = nodeVisualSize(storedAnchor, snapshot, board)
  const orderIndex = new Map(board.order.map((id, index) => [id, index]))
  const candidates: CachedDropCandidate[] = []
  const candidateIds = new Set<ID>()
  for (const rawTarget of Object.values(board.nodes)) {
    const parent = rawTarget.parent_node_id ? board.nodes[rawTarget.parent_node_id] : null
    const target = parent && isVisualGroup(parent) ? parent : rawTarget
    if (candidateIds.has(target.id)) continue
    candidateIds.add(target.id)
    if (excluded.has(target.id) || target.id === storedSource.id || target.hidden || target.locked) continue
    if (!multiSource && storedSource.parent_node_id === target.id) continue
    if (target.layer_index !== storedSource.layer_index) continue
    let kind: CanvasNodeDropKind | null = null
    let relationship: CanvasNodeDropIntent['relationship']
    if (multiSource) {
      const allVisualAttachments = roots.every((id) => canvasVisualAttachmentPolicy(board, id, target.id).allowed)
      const allSemanticChildren = roots.every((id) => canvasItemHierarchyPolicy(board, id, target.id).allowed)
      if (allVisualAttachments) {
        kind = 'attachment'
        relationship = 'visual-attachment'
      } else if (allSemanticChildren) {
        kind = 'attachment'
        relationship = 'semantic-child'
      }
    } else if (dbmlTableSource) {
      const sameDatabase = sourceDatabaseId && dbmlDatabaseId(board, target) === sourceDatabaseId
      const isGroupTarget = target.node_type === 'dbmlTableGroup' && storedSource.parent_node_id !== target.id
      const isUngroupTarget = target.node_type === 'dbmlDatabase' && storedSource.parent_node_id !== target.id
      if (sameDatabase && (isGroupTarget || isUngroupTarget)) kind = 'dbml-table-group'
    } else {
      const visualAttachment = canvasVisualAttachmentPolicy(board, storedSource.id, target.id).allowed
      const semanticChild = canvasItemHierarchyPolicy(board, storedSource.id, target.id).allowed
      kind = isTimelineCanvasNode(target)
        ? 'timeline-task'
        : visualAttachment || semanticChild ? 'attachment' : null
      relationship = visualAttachment ? 'visual-attachment' : semanticChild ? 'semantic-child' : undefined
    }
    if (!kind) continue

    const targetSize = nodeVisualSize(target, snapshot, board)
    const targetHeight = targetSize.height
    candidates.push({
      intent: {
        kind,
        sourceId: storedSource.id,
        targetId: target.id,
        ...(multiSource ? { sourceIds: roots, anchorId: storedAnchor.id, relationship } : {}),
      },
      left: target.x,
      top: target.y,
      right: target.x + targetSize.width,
      bottom: target.y + targetHeight,
      area: Math.max(1, targetSize.width * targetHeight),
      centerX: target.x + targetSize.width / 2,
      centerY: target.y + targetHeight / 2,
      order: orderIndex.get(target.id) ?? -1,
      dbmlUngroup: kind === 'dbml-table-group' && target.node_type === 'dbmlDatabase',
      priority: kind === 'dbml-table-group' && target.node_type === 'dbmlTableGroup'
        ? 2
        : orgChartDropPriority(board, target),
    })
  }

  // A gesture may run for hundreds of frames. Build the broad phase once so
  // each resolve only evaluates candidates in cells touched by the moving
  // source instead of rescanning every generic node on the board.
  const buckets = new Map<string, number[]>()
  const oversizedCandidateIndexes: number[] = []
  const cellRange = (left: number, top: number, right: number, bottom: number) => ({
    minX: Math.floor(left / DROP_INDEX_CELL_SIZE),
    minY: Math.floor(top / DROP_INDEX_CELL_SIZE),
    maxX: Math.floor(right / DROP_INDEX_CELL_SIZE),
    maxY: Math.floor(bottom / DROP_INDEX_CELL_SIZE),
  })
  const cellCount = (range: ReturnType<typeof cellRange>) => (range.maxX - range.minX + 1) * (range.maxY - range.minY + 1)
  candidates.forEach((candidate, index) => {
    const range = cellRange(candidate.left, candidate.top, candidate.right, candidate.bottom)
    if (cellCount(range) > MAX_INDEX_CELLS_PER_RECT) {
      oversizedCandidateIndexes.push(index)
      return
    }
    for (let cellY = range.minY; cellY <= range.maxY; cellY += 1) {
      for (let cellX = range.minX; cellX <= range.maxX; cellX += 1) {
        const key = `${cellX}:${cellY}`
        const bucket = buckets.get(key)
        if (bucket) bucket.push(index)
        else buckets.set(key, [index])
      }
    }
  })

  let lastCandidateCheckCount = 0

  return {
    draggedRootIds: roots,
    candidateCount: candidates.length,
    get lastCandidateCheckCount() { return lastCandidateCheckCount },
    resolve(positionOverrides = new Map()) {
      const sourcePosition = positionOverrides.get(storedAnchor.id)
      const sourceX = sourcePosition?.x ?? storedAnchor.x
      const sourceY = sourcePosition?.y ?? storedAnchor.y
      const sourceRight = sourceX + sourceSize.width
      const sourceBottom = sourceY + sourceSize.height
      const sourceArea = Math.max(1, sourceSize.width * sourceSize.height)
      const sourceCenterX = sourceX + sourceSize.width / 2
      const sourceCenterY = sourceY + sourceSize.height / 2
      const sourceRange = cellRange(sourceX, sourceY, sourceRight, sourceBottom)
      const nearbyIndexes = new Set<number>(oversizedCandidateIndexes)
      if (cellCount(sourceRange) > MAX_INDEX_CELLS_PER_RECT) {
        candidates.forEach((_, index) => nearbyIndexes.add(index))
      } else {
        for (let cellY = sourceRange.minY; cellY <= sourceRange.maxY; cellY += 1) {
          for (let cellX = sourceRange.minX; cellX <= sourceRange.maxX; cellX += 1) {
            for (const index of buckets.get(`${cellX}:${cellY}`) || []) nearbyIndexes.add(index)
          }
        }
      }
      lastCandidateCheckCount = nearbyIndexes.size
      let best: { intent: CanvasNodeDropIntent; containsCenter: boolean; ratio: number; distance: number; order: number; priority: number } | null = null
      for (const index of nearbyIndexes) {
        const cached = candidates[index]
        if (cached.dbmlUngroup && sourceGroup && sourceGroupSize
          && sourceCenterX >= sourceGroup.x && sourceCenterX <= sourceGroup.x + sourceGroupSize.width
          && sourceCenterY >= sourceGroup.y && sourceCenterY <= sourceGroup.y + sourceGroupSize.height) continue
        const overlapWidth = Math.max(0, Math.min(sourceRight, cached.right) - Math.max(sourceX, cached.left))
        const overlapHeight = Math.max(0, Math.min(sourceBottom, cached.bottom) - Math.max(sourceY, cached.top))
        const ratio = overlapWidth * overlapHeight / Math.min(sourceArea, cached.area)
        const containsCenter = sourceCenterX >= cached.left
          && sourceCenterX <= cached.right
          && sourceCenterY >= cached.top
          && sourceCenterY <= cached.bottom
        if (!containsCenter && ratio < MIN_OVERLAP_RATIO) continue

        const candidate = {
          intent: cached.intent,
          containsCenter,
          ratio,
          distance: Math.hypot(sourceCenterX - cached.centerX, sourceCenterY - cached.centerY),
          order: cached.order,
          priority: cached.priority,
        }
        if (
          !best
          || candidate.priority > best.priority
          || (candidate.priority === best.priority && Number(candidate.containsCenter) > Number(best.containsCenter))
          || (candidate.priority === best.priority && candidate.containsCenter === best.containsCenter && candidate.ratio > best.ratio + 1e-6)
          || (candidate.priority === best.priority && candidate.containsCenter === best.containsCenter && Math.abs(candidate.ratio - best.ratio) <= 1e-6 && candidate.distance < best.distance - 1e-6)
          || (candidate.priority === best.priority && candidate.containsCenter === best.containsCenter && Math.abs(candidate.ratio - best.ratio) <= 1e-6 && Math.abs(candidate.distance - best.distance) <= 1e-6 && candidate.order > best.order)
        ) best = candidate
      }
      return best?.intent || null
    },
  }
}

/**
 * Resolve the single unambiguous action offered by a native canvas-node drag.
 * Multi-item drags offer only one shared parent relationship; domain drops and
 * visual grouping remain single-item actions.
 */
export function resolveCanvasNodeDropIntent(
  board: BoardDocument,
  snapshot: BoardSnapshot,
  draggedRootIds: Iterable<ID>,
  positionOverrides: ReadonlyMap<ID, { x: number; y: number }> = new Map(),
  anchorId?: ID,
): CanvasNodeDropIntent | null {
  return createCanvasNodeDropSession(board, snapshot, draggedRootIds, anchorId).resolve(positionOverrides)
}
