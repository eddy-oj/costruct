import type {
  BoardDocument,
  BpmnFinancialControl,
  BpmnNodeKind,
  CanvasEdge,
  CanvasNode,
  ID,
} from '../types'
import { bpmnFlowKind } from './bpmnNotation'
import { makeGenericControlDefinition } from './controlDefinitionDefaults'
import { bpmnContentBounds, bpmnSpacingFindings } from './bpmnSpacing'
import { BPMN_LANE_HEADER_MIN_WIDTH, bpmnLaneHeaderLayout } from './bpmnLaneHeaderLayout'
import { bpmnGroupStageName } from './bpmnGroup'

export const BPMN_CONTROLS_ATTR = 'bpmn_financial_controls'
export const BPMN_CONTROLS_ACCESS_ATTR = 'bpmn_financial_controls_access'
export const BPMN_PROCESS_DEFAULT_WIDTH = 720
export const BPMN_PROCESS_DEFAULT_HEIGHT = 360
export const BPMN_LANE_HEIGHT = 150
export const BPMN_LANE_GAP = 16
export const BPMN_LANE_INSET_X = 16
export const BPMN_LANE_START_Y = 48
/** Space reserved for the sticky horizontal lane label before flow content begins. */
export const BPMN_LANE_CONTENT_LEFT_INSET = 224
export const BPMN_EXTERNAL_LABEL_GAP = 8
export const BPMN_EVENT_LABEL_WIDTH = 180
export const BPMN_CONTAINER_TITLE_DEFAULT_FONT_SIZE = 50

export function bpmnContainerTitleFontSize(configuredFontSize: number | undefined) {
  const configured = Number(configuredFontSize)
  if (!Number.isFinite(configured) || configured <= 0 || configured === 16 || configured === 18) {
    return BPMN_CONTAINER_TITLE_DEFAULT_FONT_SIZE
  }
  return configured
}

export const BPMN_NODE_OPTIONS: Array<{
  kind: Exclude<BpmnNodeKind, 'bpmnContainer' | 'bpmnDataInput' | 'bpmnDataOutput'>
  label: string
  description: string
  defaultLabel: string
}> = [
  { kind: 'bpmnTask', label: 'Task', description: 'A unit of work in the process.', defaultLabel: 'Task' },
  { kind: 'bpmnSubProcess', label: 'Subprocess', description: 'A group of steps within the process.', defaultLabel: 'Subprocess' },
  { kind: 'bpmnStartEvent', label: 'Start event', description: 'Where a process flow begins.', defaultLabel: 'Start' },
  { kind: 'bpmnIntermediateEvent', label: 'Intermediate event', description: 'Something that happens during the process.', defaultLabel: 'Event' },
  { kind: 'bpmnEndEvent', label: 'End event', description: 'Where a process flow finishes.', defaultLabel: 'End' },
  { kind: 'bpmnGateway', label: 'Gateway', description: 'A decision, merge, or parallel split.', defaultLabel: 'Gateway' },
  { kind: 'bpmnDataObject', label: 'Data object', description: 'Information created or used by the flow.', defaultLabel: 'Data' },
  { kind: 'bpmnAnnotation', label: 'Annotation', description: 'Supporting process documentation.', defaultLabel: 'Annotation' },
  { kind: 'bpmnGroup', label: 'Group', description: 'A named step box drawn around related tasks, across lanes.', defaultLabel: 'Step' },
  { kind: 'bpmnLane', label: 'Lane', description: 'A role or responsibility partition.', defaultLabel: 'Lane' },
  { kind: 'bpmnPool', label: 'Pool', description: 'A participant boundary that may contain lanes.', defaultLabel: 'Pool' },
]

const BPMN_NODE_TYPE_FLAGS = {
  bpmnContainer: true,
  bpmnPool: true,
  bpmnLane: true,
  bpmnTask: true,
  bpmnSubProcess: true,
  bpmnCallActivity: true,
  bpmnStartEvent: true,
  bpmnBoundaryEvent: true,
  bpmnIntermediateEvent: true,
  bpmnEndEvent: true,
  bpmnGateway: true,
  bpmnDataObject: true,
  bpmnDataStore: true,
  bpmnDataInput: true,
  bpmnDataOutput: true,
  bpmnAnnotation: true,
  bpmnGroup: true,
  bpmnConversation: true,
  bpmnSubConversation: true,
  bpmnCallConversation: true,
} as const satisfies Record<BpmnNodeKind, true>
const BPMN_NODE_TYPES = new Set<BpmnNodeKind>(Object.keys(BPMN_NODE_TYPE_FLAGS) as BpmnNodeKind[])
const BPMN_EVENT_NODE_TYPES = new Set<BpmnNodeKind>([
  'bpmnStartEvent', 'bpmnBoundaryEvent', 'bpmnIntermediateEvent', 'bpmnEndEvent',
])
const BPMN_STRUCTURAL_TYPES = new Set<BpmnNodeKind>(['bpmnContainer', 'bpmnPool', 'bpmnLane'])

export function isBpmnNodeKind(value: unknown): value is BpmnNodeKind {
  return BPMN_NODE_TYPES.has(value as BpmnNodeKind)
}

export function isBpmnNode(node: CanvasNode | undefined | null): node is CanvasNode & { node_type: BpmnNodeKind } {
  return Boolean(node && isBpmnNodeKind(node.node_type))
}

export function isBpmnStructuralNode(node: CanvasNode | undefined | null) {
  return isBpmnNode(node) && BPMN_STRUCTURAL_TYPES.has(node.node_type)
}

export function bpmnLaneHeaderWidth(node: CanvasNode | undefined | null) {
  if (!node || node.node_type !== 'bpmnLane') return BPMN_LANE_HEADER_MIN_WIDTH
  return Math.min(node.width, bpmnLaneHeaderLayout(node.label.text || 'Lane', node.height).width)
}

export interface BpmnLaneHeaderBand {
  x: number
  width: number
  right: number
}

/**
 * Reserve one complete, non-overlapping rail for every lane in a nested lane
 * chain. Older BPMN imports commonly inset child lanes by only 24 diagram
 * units, which is smaller than the adaptive 74 to 120 unit title rail.
 */
export function bpmnLaneHeaderBand(
  board: BoardDocument,
  node: CanvasNode | undefined | null,
  geometry?: Partial<Pick<CanvasNode, 'x' | 'width' | 'height'>>,
): BpmnLaneHeaderBand {
  if (!node || node.node_type !== 'bpmnLane') {
    return { x: Number(node?.x || 0), width: BPMN_LANE_HEADER_MIN_WIDTH, right: Number(node?.x || 0) + BPMN_LANE_HEADER_MIN_WIDTH }
  }
  const chain: CanvasNode[] = []
  const seen = new Set<ID>()
  let current: CanvasNode | undefined = node
  while (current?.node_type === 'bpmnLane' && !seen.has(current.id)) {
    seen.add(current.id)
    chain.push(current)
    current = current.parent_node_id ? board.nodes[current.parent_node_id] : undefined
  }
  let previousRight = Number.NEGATIVE_INFINITY
  let result: BpmnLaneHeaderBand = { x: node.x, width: bpmnLaneHeaderWidth(node), right: node.x + bpmnLaneHeaderWidth(node) }
  for (const lane of chain.reverse()) {
    const isTarget = lane.id === node.id
    const x = isTarget && Number.isFinite(geometry?.x) ? Number(geometry?.x) : lane.x
    const width = isTarget && Number.isFinite(geometry?.width) ? Number(geometry?.width) : lane.width
    const height = isTarget && Number.isFinite(geometry?.height) ? Number(geometry?.height) : lane.height
    const desiredWidth = Math.min(width, bpmnLaneHeaderLayout(lane.label.text || 'Lane', height).width)
    const left = Math.max(x, previousRight)
    const available = Math.max(1, x + width - left)
    const bandWidth = Math.min(desiredWidth, available)
    result = { x: left, width: bandWidth, right: left + bandWidth }
    previousRight = result.right
  }
  return result
}

/** Screen-space sticky rails use this to keep child titles beside ancestors. */
export function bpmnLaneAncestorHeaderWidth(board: BoardDocument, node: CanvasNode | undefined | null) {
  let total = 0
  const seen = new Set<ID>()
  let current = node?.parent_node_id ? board.nodes[node.parent_node_id] : undefined
  while (current?.node_type === 'bpmnLane' && !seen.has(current.id)) {
    seen.add(current.id)
    total += bpmnLaneHeaderWidth(current)
    current = current.parent_node_id ? board.nodes[current.parent_node_id] : undefined
  }
  return total
}

export function isBpmnEventNode(node: CanvasNode | undefined | null): node is CanvasNode & { node_type: 'bpmnStartEvent' | 'bpmnBoundaryEvent' | 'bpmnIntermediateEvent' | 'bpmnEndEvent' } {
  return isBpmnNode(node) && BPMN_EVENT_NODE_TYPES.has(node.node_type)
}

export function isBpmnFlowNode(node: CanvasNode | undefined | null) {
  return isBpmnNode(node) && ['bpmnTask', 'bpmnSubProcess', 'bpmnCallActivity', 'bpmnStartEvent', 'bpmnBoundaryEvent', 'bpmnIntermediateEvent', 'bpmnEndEvent', 'bpmnGateway'].includes(node.node_type)
}

export function isBpmnDataItemNode(node: CanvasNode | undefined | null) {
  return isBpmnNode(node) && ['bpmnDataObject', 'bpmnDataStore', 'bpmnDataInput', 'bpmnDataOutput'].includes(node.node_type)
}

/** Keeps BPMN structural backgrounds below every other object on their layer. */
/** Pools and lanes paint first, then BPMN Groups, then everything else. */
export function bpmnCanvasPaintOrder(board: BoardDocument, leftId: ID, rightId: ID) {
  const rank = (id: ID) => {
    const node = board.nodes[id]
    return isBpmnStructuralNode(node) ? 0 : node?.node_type === 'bpmnGroup' ? 1 : 2
  }
  return rank(leftId) - rank(rightId)
}

export function bpmnNodeUsesExternalLabel(node: CanvasNode | undefined | null) {
  return isBpmnNode(node) && (
    isBpmnEventNode(node)
    || node.node_type === 'bpmnGateway'
    || isBpmnDataItemNode(node)
  )
}

export type BpmnEventMarker =
  | 'none' | 'message' | 'timer' | 'signal' | 'error' | 'conditional'
  | 'escalation' | 'compensation' | 'terminate' | 'cancel' | 'link'
  | 'multiple' | 'parallel_multiple'

export type BpmnEditTarget = 'element' | 'process' | 'pool'

export function bpmnEventMarker(node: CanvasNode | undefined | null): BpmnEventMarker {
  if (!isBpmnEventNode(node)) return 'none'
  const value = String(node.payload.bpmn_event_definition || 'none')
  return [
    'message', 'timer', 'signal', 'error', 'conditional', 'escalation',
    'compensation', 'terminate', 'cancel', 'link', 'multiple', 'parallel_multiple',
  ].includes(value) ? value as BpmnEventMarker : 'none'
}

export function bpmnEventIsCatching(node: CanvasNode | undefined | null) {
  if (!isBpmnEventNode(node)) return false
  if (node.node_type === 'bpmnEndEvent') return false
  if (node.node_type === 'bpmnStartEvent' || node.node_type === 'bpmnBoundaryEvent') return true
  return String(node.payload.bpmn_event_behavior || 'catch') !== 'throw'
}

export function bpmnExternalLabelTop(
  node: Pick<CanvasNode, 'y' | 'height'>,
  gap = BPMN_EXTERNAL_LABEL_GAP,
) {
  return node.y + node.height + gap
}

export function bpmnNodeRenderedLabel(
  node: Pick<CanvasNode, 'node_type' | 'label'>,
) {
  if (node.node_type === 'bpmnGroup') return bpmnGroupStageName(node as Pick<CanvasNode, 'label' | 'payload'>)
  return node.label.text || (node.node_type === 'bpmnAnnotation' ? '' : node.node_type)
}

/** A process title and its primary participant are different BPMN labels. */
export function bpmnParticipantBoundaryLabel(
  node: Pick<CanvasNode, 'node_type' | 'label' | 'payload'>,
) {
  if (node.node_type === 'bpmnContainer') {
    const participantName = node.payload.bpmn_participant_name
    if (typeof participantName === 'string' && participantName.trim()) return participantName.trim()
    const binding = node.payload.bpmn_participant_binding
    const participantFamily = binding && typeof binding === 'object'
      ? String((binding as Record<string, unknown>).participant_family || '').trim()
      : ''
    if (participantFamily) return participantFamily.replace(/[_-]+/g, ' ').replace(/^./, (value) => value.toUpperCase())
    return 'Participant'
  }
  return bpmnNodeRenderedLabel(node)
}

export function isBpmnFlow(edge: CanvasEdge | undefined | null) {
  return Boolean(edge?.style?.bpmnFlow === true)
}

export function bpmnNodeSize(kind: BpmnNodeKind) {
  if (kind === 'bpmnContainer') return { width: BPMN_PROCESS_DEFAULT_WIDTH, height: BPMN_PROCESS_DEFAULT_HEIGHT }
  if (kind === 'bpmnPool') return { width: 680, height: 260 }
  if (kind === 'bpmnLane') return { width: 688, height: BPMN_LANE_HEIGHT }
  if (kind === 'bpmnTask') return { width: 160, height: 90 }
  if (kind === 'bpmnSubProcess') return { width: 600, height: 320 }
  if (BPMN_EVENT_NODE_TYPES.has(kind)) return { width: 64, height: 64 }
  if (kind === 'bpmnGateway') return { width: 80, height: 80 }
  if (kind === 'bpmnDataObject') return { width: 100, height: 120 }
  if (kind === 'bpmnDataInput' || kind === 'bpmnDataOutput') return { width: 120, height: 90 }
  if (kind === 'bpmnGroup') return { width: 420, height: 300 }
  return { width: 180, height: 100 }
}

export type BpmnBoundarySide = 'top' | 'right' | 'bottom' | 'left'

function closestBoundarySide(
  activity: Pick<CanvasNode, 'x' | 'y' | 'width' | 'height'>,
  center: { x: number; y: number },
): BpmnBoundarySide {
  const right = activity.x + activity.width
  const bottom = activity.y + activity.height
  const ranked: Array<{ side: BpmnBoundarySide; distance: number }> = [
    { side: 'top', distance: Math.abs(center.y - activity.y) },
    { side: 'right', distance: Math.abs(center.x - right) },
    { side: 'bottom', distance: Math.abs(center.y - bottom) },
    { side: 'left', distance: Math.abs(center.x - activity.x) },
  ]
  return ranked.sort((left, rightItem) => left.distance - rightItem.distance)[0].side
}

/** Project an attached boundary event onto its Activity perimeter. */
export function projectBoundaryEventToActivityPerimeter(
  activity: Pick<CanvasNode, 'x' | 'y' | 'width' | 'height'>,
  event: Pick<CanvasNode, 'x' | 'y' | 'width' | 'height'>,
  requested: { x: number; y: number },
): { x: number; y: number; side: BpmnBoundarySide } {
  if (activity.width <= 0 || activity.height <= 0 || event.width <= 0 || event.height <= 0) {
    return { ...requested, side: 'bottom' }
  }
  const activityRight = activity.x + activity.width
  const activityBottom = activity.y + activity.height
  const requestedCenter = { x: requested.x + event.width / 2, y: requested.y + event.height / 2 }
  const currentCenter = { x: event.x + event.width / 2, y: event.y + event.height / 2 }
  const currentSide = closestBoundarySide(activity, currentCenter)
  const clamp = (value: number, minimum: number, maximum: number) => Math.min(maximum, Math.max(minimum, value))
  const candidates: Array<{ side: BpmnBoundarySide; x: number; y: number; distance: number; order: number }> = [
    { side: 'top', x: clamp(requestedCenter.x, activity.x, activityRight), y: activity.y, distance: 0, order: 0 },
    { side: 'right', x: activityRight, y: clamp(requestedCenter.y, activity.y, activityBottom), distance: 0, order: 1 },
    { side: 'bottom', x: clamp(requestedCenter.x, activity.x, activityRight), y: activityBottom, distance: 0, order: 2 },
    { side: 'left', x: activity.x, y: clamp(requestedCenter.y, activity.y, activityBottom), distance: 0, order: 3 },
  ]
  for (const candidate of candidates) {
    candidate.distance = Math.hypot(candidate.x - requestedCenter.x, candidate.y - requestedCenter.y)
  }
  candidates.sort((left, rightItem) => {
    const delta = left.distance - rightItem.distance
    if (Math.abs(delta) > 1e-9) return delta
    if (left.side === currentSide && rightItem.side !== currentSide) return -1
    if (rightItem.side === currentSide && left.side !== currentSide) return 1
    return left.order - rightItem.order
  })
  const chosen = candidates[0]
  return {
    x: chosen.x - event.width / 2,
    y: chosen.y - event.height / 2,
    side: chosen.side,
  }
}

export function bpmnNodeDefaults(kind: BpmnNodeKind) {
  const structural = BPMN_STRUCTURAL_TYPES.has(kind)
  const border = kind === 'bpmnStartEvent' ? '#28c76f'
    : kind === 'bpmnGateway' ? '#f59e0b'
      : kind === 'bpmnGroup' ? '#6366f1'
        : '#2647ff'
  return {
    style: {
      fill: structural ? '#09111f' : kind === 'bpmnAnnotation' ? '#15130e' : '#ffffff',
      stroke: border,
      textColor: structural || kind === 'bpmnAnnotation' ? '#e9e3d6' : '#15130e',
      headerFill: '#15130e',
    },
    label: { anchor: structural ? 'header' : 'inside', fontSize: kind === 'bpmnContainer' ? BPMN_CONTAINER_TITLE_DEFAULT_FONT_SIZE : kind === 'bpmnLane' ? 18 : 16 },
  }
}

export function makeBpmnNode({
  id = crypto.randomUUID(), boardId, kind, label, x, y, parentId = null,
  processId = null, laneId = null, sortOrder = 0, payload = {}, layerIndex = 0,
}: {
  id?: ID
  boardId: ID
  kind: BpmnNodeKind
  label: string
  x: number
  y: number
  parentId?: ID | null
  processId?: ID | null
  laneId?: ID | null
  sortOrder?: number
  payload?: Record<string, unknown>
  layerIndex?: number
}): CanvasNode {
  const size = bpmnNodeSize(kind)
  const defaults = bpmnNodeDefaults(kind)
  const resolvedProcessId = kind === 'bpmnContainer' ? id : processId
  return {
    id,
    board_id: boardId,
    node_type: kind,
    x,
    y,
    ...size,
    style: defaults.style,
    label: { ...defaults.label, text: label },
    layer_index: layerIndex,
    lift: structuralLift(kind),
    parent_node_id: parentId,
    locked: false,
    hidden: false,
    payload: {
      ...payload,
      bpmn_kind: kind.replace(/^bpmn/, '').replace(/^[A-Z]/, (value) => value.toLowerCase()),
      ...(resolvedProcessId ? { bpmn_process_container_id: resolvedProcessId } : {}),
      ...(laneId ? { bpmn_lane_id: laneId } : {}),
    },
    sort_order: sortOrder,
    revision: 0,
  }
}

function structuralLift(kind: BpmnNodeKind) {
  if (kind === 'bpmnContainer') return -3
  if (kind === 'bpmnPool') return -2
  if (kind === 'bpmnLane') return -1
  return 0
}

export function buildStarterBpmnProcess({
  boardId, label, participantName, centerX, centerY, sortOrder = 0, layerIndex = 0,
}: {
  boardId: ID
  label: string
  participantName: string
  centerX: number
  centerY: number
  sortOrder?: number
  layerIndex?: number
}) {
  const processId = crypto.randomUUID()
  const process = makeBpmnNode({
    id: processId,
    boardId,
    kind: 'bpmnContainer',
    label: label || 'BPMN Process Map',
    x: centerX - BPMN_PROCESS_DEFAULT_WIDTH / 2,
    y: centerY - BPMN_PROCESS_DEFAULT_HEIGHT / 2,
    sortOrder,
    layerIndex,
    payload: {
      [BPMN_CONTROLS_ACCESS_ATTR]: { enabled: false, authorized_user_ids: [] },
      bpmn_participant_name: participantName.trim(),
    },
  })
  const laneWidth = process.width - BPMN_LANE_INSET_X * 2
  const laneOne = makeBpmnNode({
    boardId,
    kind: 'bpmnLane',
    label: 'Lane 1',
    x: process.x + BPMN_LANE_INSET_X,
    y: process.y + BPMN_LANE_START_Y,
    parentId: process.id,
    processId: process.id,
    sortOrder: sortOrder + 1,
    layerIndex,
  })
  laneOne.width = laneWidth
  const laneTwo = makeBpmnNode({
    boardId,
    kind: 'bpmnLane',
    label: 'Lane 2',
    x: process.x + BPMN_LANE_INSET_X,
    y: laneOne.y + laneOne.height + BPMN_LANE_GAP,
    parentId: process.id,
    processId: process.id,
    sortOrder: sortOrder + 2,
    layerIndex,
  })
  laneTwo.width = laneWidth
  process.height = laneTwo.y + laneTwo.height + BPMN_LANE_GAP - process.y
  return { process, lanes: [laneOne, laneTwo] }
}

export function nodeDescendants(board: BoardDocument, parentId: ID) {
  const result: CanvasNode[] = []
  const queue = [parentId]
  const seen = new Set<ID>()
  while (queue.length) {
    const current = queue.shift()!
    if (seen.has(current)) continue
    seen.add(current)
    const children = Object.values(board.nodes).filter((node) => node.parent_node_id === current)
    result.push(...children)
    queue.push(...children.map((node) => node.id))
  }
  return result
}

export function bpmnProcessForNode(board: BoardDocument, node: CanvasNode | undefined | null): CanvasNode | null {
  if (!node || !isBpmnNode(node)) return null
  if (node.node_type === 'bpmnContainer') return node
  const explicitId = String(node.payload.bpmn_process_container_id || '')
  if (explicitId && board.nodes[explicitId]?.node_type === 'bpmnContainer') return board.nodes[explicitId]
  let current: CanvasNode = node
  const seen = new Set<ID>()
  while (current.parent_node_id && !seen.has(current.parent_node_id)) {
    seen.add(current.parent_node_id)
    const parent = board.nodes[current.parent_node_id]
    if (!parent) break
    if (parent.node_type === 'bpmnContainer') return parent
    current = parent
  }
  return null
}

export function bpmnLaneForNode(board: BoardDocument, node: CanvasNode | undefined | null): CanvasNode | null {
  if (!node || !isBpmnNode(node)) return null
  if (node.node_type === 'bpmnLane') return node
  const explicitId = String(node.payload.bpmn_lane_id || '')
  if (explicitId && board.nodes[explicitId]?.node_type === 'bpmnLane') return board.nodes[explicitId]
  let current: CanvasNode = node
  const seen = new Set<ID>()
  while (current.parent_node_id && !seen.has(current.parent_node_id)) {
    seen.add(current.parent_node_id)
    const parent = board.nodes[current.parent_node_id]
    if (!parent) break
    if (parent.node_type === 'bpmnLane') return parent
    current = parent
  }
  return null
}

export function bpmnPoolForNode(board: BoardDocument, node: CanvasNode | undefined | null): CanvasNode | null {
  if (!node || !isBpmnNode(node)) return null
  if (node.node_type === 'bpmnPool') return node
  let current: CanvasNode = node
  const seen = new Set<ID>()
  while (current.parent_node_id && !seen.has(current.parent_node_id)) {
    seen.add(current.parent_node_id)
    const parent = board.nodes[current.parent_node_id]
    if (!parent) break
    if (parent.node_type === 'bpmnPool') return parent
    if (parent.node_type === 'bpmnContainer') break
    current = parent
  }
  return null
}

export function bpmnParentAt(board: BoardDocument, moving: CanvasNode, center: { x: number; y: number }) {
  if (!isBpmnNode(moving) || BPMN_STRUCTURAL_TYPES.has(moving.node_type)) return null
  const process = bpmnProcessForNode(board, moving)
  if (!process) return null
  const descendants = nodeDescendants(board, process.id)
  // A Group frames work across lanes: it belongs to its process or pool.
  const targetTypes = moving.node_type === 'bpmnGroup' ? ['bpmnPool'] : ['bpmnLane', 'bpmnPool']
  const candidates = descendants
    .filter((node) => node.id !== moving.id && targetTypes.includes(node.node_type))
    .filter((node) => center.x >= node.x && center.x <= node.x + node.width && center.y >= node.y && center.y <= node.y + node.height)
    .sort((a, b) => (a.node_type === 'bpmnLane' ? -1 : 1) - (b.node_type === 'bpmnLane' ? -1 : 1))
  if (candidates[0]) return candidates[0]

  // A lane is still the semantic drop target when content is dragged beyond
  // its right edge. The store grows the lane and every structural ancestor to
  // contain the node instead of snapping it back into the old bounds.
  const verticallyMatchingLane = moving.node_type === 'bpmnGroup' ? undefined : descendants
    .filter((node) => node.id !== moving.id && node.node_type === 'bpmnLane')
    .filter((node) => center.y >= node.y && center.y <= node.y + node.height && center.x >= node.x + BPMN_LANE_CONTENT_LEFT_INSET)
    .sort((left, right) => Math.abs(center.x - (left.x + left.width / 2)) - Math.abs(center.x - (right.x + right.width / 2)))[0]
  if (verticallyMatchingLane) return verticallyMatchingLane

  return center.x >= process.x && center.x <= process.x + process.width && center.y >= process.y && center.y <= process.y + process.height ? process : null
}

export function constrainNodeToParent(board: BoardDocument, node: CanvasNode, parentId = node.parent_node_id) {
  const parent = parentId ? board.nodes[parentId] : null
  if (!parent) return { x: node.x, y: node.y }
  const headerInset = parent.node_type === 'bpmnLane' ? BPMN_LANE_CONTENT_LEFT_INSET + node.x - bpmnContentBounds(node).x : 12
  const topInset = parent.node_type === 'bpmnLane' ? 12 : BPMN_LANE_START_Y
  return {
    x: Math.min(parent.x + parent.width - node.width - 12, Math.max(parent.x + headerInset, node.x)),
    y: Math.min(parent.y + parent.height - node.height - 12, Math.max(parent.y + topInset, node.y)),
  }
}

export function directBpmnLanes(board: BoardDocument, containerId: ID) {
  return Object.values(board.nodes)
    .filter((node) => node.node_type === 'bpmnLane' && node.parent_node_id === containerId)
    .sort((a, b) => a.y - b.y || a.sort_order - b.sort_order)
}

export type BpmnLaneReorderNodePatch = Readonly<Pick<CanvasNode, 'x' | 'y' | 'width' | 'height' | 'sort_order'>>

export interface BpmnLaneReorderPlan {
  readonly laneId: ID
  readonly parentId: ID
  readonly sourceIndex: number
  readonly targetIndex: number
  /** All sibling lanes in their final visual order. */
  readonly orderedLaneIds: readonly ID[]
  /** Every sibling lane is laid out again to keep the structural rows exact. */
  readonly affectedLaneIds: readonly ID[]
  /** Descendants whose world position changes with a reordered lane. */
  readonly affectedDescendantIds: readonly ID[]
  readonly affectedNodeIds: readonly ID[]
  /** The direct lane container followed by any resized structural ancestors. */
  readonly resizedContainerIds: readonly ID[]
  /** Exact provisional positions for every lane and shifted descendant. */
  readonly positions: ReadonlyMap<ID, Readonly<{ x: number; y: number }>>
  /** Complete final geometry/sort-order patches consumed by the canonical store action. */
  readonly patches: ReadonlyMap<ID, BpmnLaneReorderNodePatch>
  /** Edges incident to affected lanes or shifted descendants, with duplicates removed. */
  readonly incidentEdgeIds: readonly ID[]
}

export interface BpmnLaneReorderSession {
  readonly laneId: ID
  readonly parentId: ID
  readonly sourceIndex: number
  readonly laneIds: readonly ID[]
  /** Gesture-wide node envelope across every valid insertion target. */
  readonly affectedNodeIds: readonly ID[]
  /** Gesture-wide incident-edge envelope used to lock preview mode once. */
  readonly incidentEdgeIds: readonly ID[]
  plan(targetIndex: number): BpmnLaneReorderPlan | null
}

export interface BpmnPoolParticipantSnapshot {
  readonly id: ID
  readonly y: number
  readonly height: number
}

export interface BpmnPoolReorderPlan {
  readonly participantId: ID
  readonly processId: ID
  readonly sourceIndex: number
  readonly targetIndex: number
  readonly orderedParticipantIds: readonly ID[]
  readonly movingNodeIds: readonly ID[]
  readonly affectedNodeIds: readonly ID[]
  readonly positions: ReadonlyMap<ID, Readonly<{ x: number; y: number }>>
  readonly patches: ReadonlyMap<ID, BpmnLaneReorderNodePatch>
  readonly incidentEdgeIds: readonly ID[]
}

export interface BpmnPoolReorderSession {
  readonly participantId: ID
  readonly processId: ID
  readonly sourceIndex: number
  readonly participants: readonly BpmnPoolParticipantSnapshot[]
  readonly movingNodeIds: readonly ID[]
  readonly affectedNodeIds: readonly ID[]
  readonly incidentEdgeIds: readonly ID[]
  plan(targetIndex: number): BpmnPoolReorderPlan | null
}

interface BpmnLaneReorderNodeSnapshot extends BpmnLaneReorderNodePatch {
  readonly id: ID
  readonly parentNodeId: ID | null
}

const bpmnLaneReorderNodeSnapshot = (node: CanvasNode): BpmnLaneReorderNodeSnapshot => Object.freeze({
  id: node.id,
  parentNodeId: node.parent_node_id,
  x: node.x,
  y: node.y,
  width: node.width,
  height: node.height,
  sort_order: node.sort_order,
})

const bpmnLaneReorderPatch = (
  node: BpmnLaneReorderNodeSnapshot,
  patch: Partial<BpmnLaneReorderNodePatch> = {},
): BpmnLaneReorderNodePatch => Object.freeze({
  x: patch.x ?? node.x,
  y: patch.y ?? node.y,
  width: patch.width ?? node.width,
  height: patch.height ?? node.height,
  sort_order: patch.sort_order ?? node.sort_order,
})

/**
 * Capture all hierarchy, geometry and edge topology needed by one provisional
 * BPMN lane reorder. Repeated plans are pure and remain rooted in pointer-down
 * geometry even if the live board is subsequently replaced or mutated.
 */
export function createBpmnLaneReorderSession(board: BoardDocument, laneId: ID): BpmnLaneReorderSession | null {
  const lane = board.nodes[laneId]
  const parent = lane?.parent_node_id ? board.nodes[lane.parent_node_id] : null
  if (!lane || lane.locked || lane.node_type !== 'bpmnLane' || !parent || !['bpmnContainer', 'bpmnPool'].includes(parent.node_type)) return null

  const nodeSnapshots = new Map(Object.values(board.nodes).map((node) => [node.id, bpmnLaneReorderNodeSnapshot(node)]))
  const laneSnapshots = directBpmnLanes(board, parent.id).map((candidate) => nodeSnapshots.get(candidate.id)!)
  const sourceIndex = laneSnapshots.findIndex((candidate) => candidate.id === laneId)
  if (sourceIndex < 0) return null

  const childIdsByParentId = new Map<ID, ID[]>()
  for (const node of nodeSnapshots.values()) {
    if (!node.parentNodeId) continue
    const childIds = childIdsByParentId.get(node.parentNodeId)
    if (childIds) childIds.push(node.id)
    else childIdsByParentId.set(node.parentNodeId, [node.id])
  }
  const descendantIdsByLaneId = new Map<ID, readonly ID[]>()
  for (const sibling of laneSnapshots) {
    const descendants: ID[] = []
    const seen = new Set<ID>([sibling.id])
    const visit = (parentId: ID) => {
      for (const childId of childIdsByParentId.get(parentId) || []) {
        if (seen.has(childId)) continue
        seen.add(childId)
        descendants.push(childId)
        visit(childId)
      }
    }
    visit(sibling.id)
    descendantIdsByLaneId.set(sibling.id, Object.freeze(descendants))
  }

  const containerSnapshots: BpmnLaneReorderNodeSnapshot[] = []
  const seenContainers = new Set<ID>()
  let container: BpmnLaneReorderNodeSnapshot | undefined = nodeSnapshots.get(parent.id)
  while (container && !seenContainers.has(container.id)) {
    seenContainers.add(container.id)
    containerSnapshots.push(container)
    container = container.parentNodeId ? nodeSnapshots.get(container.parentNodeId) : undefined
  }

  const incidentEdgeIdsByNodeId = new Map<ID, ID[]>()
  for (const edge of Object.values(board.edges)) {
    for (const nodeId of new Set([edge.source_node_id, edge.target_node_id])) {
      if (!nodeId) continue
      const edgeIds = incidentEdgeIdsByNodeId.get(nodeId)
      if (edgeIds) edgeIds.push(edge.id)
      else incidentEdgeIdsByNodeId.set(nodeId, [edge.id])
    }
  }

  const frozenLaneIds = Object.freeze(laneSnapshots.map((candidate) => candidate.id))
  const affectedNodeIds = Object.freeze([...new Set([
    ...frozenLaneIds,
    ...frozenLaneIds.flatMap((id) => descendantIdsByLaneId.get(id) || []),
    ...containerSnapshots.map((candidate) => candidate.id),
  ])])
  const sessionIncidentEdgeIds = Object.freeze([...new Set(
    affectedNodeIds.flatMap((id) => incidentEdgeIdsByNodeId.get(id) || []),
  )])
  return Object.freeze({
    laneId,
    parentId: parent.id,
    sourceIndex,
    laneIds: frozenLaneIds,
    affectedNodeIds,
    incidentEdgeIds: sessionIncidentEdgeIds,
    plan(targetIndex: number): BpmnLaneReorderPlan | null {
      const orderedLanes = [...laneSnapshots]
      const [moving] = orderedLanes.splice(sourceIndex, 1)
      const boundedTargetIndex = Math.max(0, Math.min(orderedLanes.length, Math.round(targetIndex)))
      const insertionIndex = Number.isFinite(boundedTargetIndex) ? boundedTargetIndex : 0
      orderedLanes.splice(insertionIndex, 0, moving)
      if (sourceIndex === insertionIndex) return null

      const positions = new Map<ID, Readonly<{ x: number; y: number }>>()
      const patches = new Map<ID, BpmnLaneReorderNodePatch>()
      const affectedDescendantIds: ID[] = []
      const affectedDescendantIdSet = new Set<ID>()
      const directParent = containerSnapshots[0]
      let nextY = directParent.y + BPMN_LANE_START_Y
      const firstSortOrder = Math.min(...orderedLanes.map((candidate) => candidate.sort_order))

      for (const [index, candidate] of orderedLanes.entries()) {
        const deltaY = nextY - candidate.y
        const lanePatch = bpmnLaneReorderPatch(candidate, {
          x: directParent.x + BPMN_LANE_INSET_X,
          y: nextY,
          width: Math.max(1, directParent.width - BPMN_LANE_INSET_X * 2),
          sort_order: firstSortOrder + index,
        })
        patches.set(candidate.id, lanePatch)
        positions.set(candidate.id, Object.freeze({ x: lanePatch.x, y: lanePatch.y }))
        if (deltaY) {
          for (const descendantId of descendantIdsByLaneId.get(candidate.id) || []) {
            if (affectedDescendantIdSet.has(descendantId)) continue
            const descendant = nodeSnapshots.get(descendantId)
            if (!descendant) continue
            affectedDescendantIdSet.add(descendantId)
            affectedDescendantIds.push(descendantId)
            const descendantPatch = bpmnLaneReorderPatch(descendant, { y: descendant.y + deltaY })
            patches.set(descendant.id, descendantPatch)
            positions.set(descendant.id, Object.freeze({ x: descendantPatch.x, y: descendantPatch.y }))
          }
        }
        nextY += candidate.height + BPMN_LANE_GAP
      }

      let childPatch = bpmnLaneReorderPatch(directParent, {
        height: Math.max(directParent.height, nextY - directParent.y),
      })
      patches.set(directParent.id, childPatch)
      const resizedContainerIds = [directParent.id]
      for (const ancestor of containerSnapshots.slice(1)) {
        const ancestorPatch = bpmnLaneReorderPatch(ancestor, {
          height: Math.max(ancestor.height, childPatch.y + childPatch.height + BPMN_LANE_GAP - ancestor.y),
        })
        patches.set(ancestor.id, ancestorPatch)
        resizedContainerIds.push(ancestor.id)
        childPatch = ancestorPatch
      }

      const affectedLaneIds = orderedLanes.map((candidate) => candidate.id)
      const affectedNodeIds = [...affectedLaneIds, ...affectedDescendantIds, ...resizedContainerIds]
      const incidentEdgeIds: ID[] = []
      const incidentEdgeIdSet = new Set<ID>()
      for (const affectedId of affectedNodeIds) {
        for (const edgeId of incidentEdgeIdsByNodeId.get(affectedId) || []) {
          if (incidentEdgeIdSet.has(edgeId)) continue
          incidentEdgeIdSet.add(edgeId)
          incidentEdgeIds.push(edgeId)
        }
      }

      return Object.freeze({
        laneId,
        parentId: directParent.id,
        sourceIndex,
        targetIndex: insertionIndex,
        orderedLaneIds: Object.freeze([...affectedLaneIds]),
        affectedLaneIds: Object.freeze(affectedLaneIds),
        affectedDescendantIds: Object.freeze(affectedDescendantIds),
        affectedNodeIds: Object.freeze(affectedNodeIds),
        resizedContainerIds: Object.freeze(resizedContainerIds),
        positions,
        patches,
        incidentEdgeIds: Object.freeze(incidentEdgeIds),
      })
    },
  })
}

/**
 * Treat the process's direct lanes as its primary participant and each direct
 * pool as another participant. Reordering a participant always carries its
 * complete subtree while retaining the internal layout chosen by the author.
 */
export function createBpmnPoolReorderSession(board: BoardDocument, participantId: ID): BpmnPoolReorderSession | null {
  const participant = board.nodes[participantId]
  const process = participant?.node_type === 'bpmnContainer'
    ? participant
    : participant?.node_type === 'bpmnPool'
      ? bpmnProcessForNode(board, participant)
      : null
  if (!participant || !process || process.node_type !== 'bpmnContainer' || participant.locked) return null
  if (participant.node_type === 'bpmnPool' && participant.parent_node_id !== process.id) return null

  const nodeSnapshots = new Map(Object.values(board.nodes).map((node) => [node.id, bpmnLaneReorderNodeSnapshot(node)]))
  const childIdsByParentId = new Map<ID, ID[]>()
  for (const node of nodeSnapshots.values()) {
    if (!node.parentNodeId) continue
    const childIds = childIdsByParentId.get(node.parentNodeId)
    if (childIds) childIds.push(node.id)
    else childIdsByParentId.set(node.parentNodeId, [node.id])
  }
  const descendants = (rootIds: readonly ID[]) => {
    const ids: ID[] = []
    const seen = new Set<ID>()
    const visit = (id: ID) => {
      if (seen.has(id)) return
      seen.add(id)
      ids.push(id)
      for (const childId of childIdsByParentId.get(id) || []) visit(childId)
    }
    for (const rootId of rootIds) visit(rootId)
    return ids
  }

  const primaryLanes = directBpmnLanes(board, process.id)
  const explicitPools = Object.values(board.nodes)
    .filter((node) => node.node_type === 'bpmnPool' && node.parent_node_id === process.id)
    .sort((left, right) => left.y - right.y || left.sort_order - right.sort_order || left.id.localeCompare(right.id))
  type ParticipantGroup = {
    id: ID
    rootIds: readonly ID[]
    nodeIds: readonly ID[]
    y: number
    height: number
    sortOrder: number
  }
  const groups: ParticipantGroup[] = []
  if (primaryLanes.length) {
    const y = Math.min(...primaryLanes.map((lane) => lane.y))
    groups.push({
      id: process.id,
      rootIds: Object.freeze(primaryLanes.map((lane) => lane.id)),
      nodeIds: Object.freeze(descendants(primaryLanes.map((lane) => lane.id))),
      y,
      height: Math.max(...primaryLanes.map((lane) => lane.y + lane.height)) - y,
      sortOrder: Math.min(...primaryLanes.map((lane) => lane.sort_order)),
    })
  }
  for (const pool of explicitPools) {
    groups.push({
      id: pool.id,
      rootIds: Object.freeze([pool.id]),
      nodeIds: Object.freeze(descendants([pool.id])),
      y: pool.y,
      height: pool.height,
      sortOrder: pool.sort_order,
    })
  }
  groups.sort((left, right) => left.y - right.y || left.sortOrder - right.sortOrder || left.id.localeCompare(right.id))
  const sourceIndex = groups.findIndex((group) => group.id === participantId)
  if (sourceIndex < 0) return null

  const incidentEdgeIdsByNodeId = new Map<ID, ID[]>()
  for (const edge of Object.values(board.edges)) {
    for (const nodeId of new Set([edge.source_node_id, edge.target_node_id])) {
      if (!nodeId) continue
      const edgeIds = incidentEdgeIdsByNodeId.get(nodeId)
      if (edgeIds) edgeIds.push(edge.id)
      else incidentEdgeIdsByNodeId.set(nodeId, [edge.id])
    }
  }
  const movingNodeIds = Object.freeze([...groups[sourceIndex].nodeIds])
  const affectedNodeIds = Object.freeze([...new Set([...groups.flatMap((group) => group.nodeIds), process.id])])
  const incidentEdgeIds = Object.freeze([...new Set(affectedNodeIds.flatMap((id) => incidentEdgeIdsByNodeId.get(id) || []))])
  const participants = Object.freeze(groups.map((group) => Object.freeze({ id: group.id, y: group.y, height: group.height })))

  return Object.freeze({
    participantId,
    processId: process.id,
    sourceIndex,
    participants,
    movingNodeIds,
    affectedNodeIds,
    incidentEdgeIds,
    plan(targetIndex: number): BpmnPoolReorderPlan | null {
      const orderedGroups = [...groups]
      const [moving] = orderedGroups.splice(sourceIndex, 1)
      const boundedTargetIndex = Math.max(0, Math.min(orderedGroups.length, Math.round(targetIndex)))
      const insertionIndex = Number.isFinite(boundedTargetIndex) ? boundedTargetIndex : 0
      orderedGroups.splice(insertionIndex, 0, moving)
      if (sourceIndex === insertionIndex) return null

      const positions = new Map<ID, Readonly<{ x: number; y: number }>>()
      const patches = new Map<ID, BpmnLaneReorderNodePatch>()
      const firstSortOrder = Math.min(...groups.map((group) => group.sortOrder))
      let sortOrder = firstSortOrder
      let nextY = process.y + BPMN_LANE_START_Y
      for (const group of orderedGroups) {
        const deltaY = nextY - group.y
        for (const nodeId of group.nodeIds) {
          const node = nodeSnapshots.get(nodeId)
          if (!node) continue
          const patch = bpmnLaneReorderPatch(node, { y: node.y + deltaY })
          patches.set(node.id, patch)
          positions.set(node.id, Object.freeze({ x: patch.x, y: patch.y }))
        }
        for (const rootId of group.rootIds) {
          const root = nodeSnapshots.get(rootId)
          const patch = root ? patches.get(rootId) : null
          if (root && patch) patches.set(rootId, bpmnLaneReorderPatch(root, { ...patch, sort_order: sortOrder++ }))
        }
        nextY += group.height + BPMN_LANE_GAP
      }
      const processSnapshot = nodeSnapshots.get(process.id)!
      const processPatch = bpmnLaneReorderPatch(processSnapshot, {
        height: Math.max(process.height, nextY - process.y),
      })
      patches.set(process.id, processPatch)
      positions.set(process.id, Object.freeze({ x: processPatch.x, y: processPatch.y }))

      return Object.freeze({
        participantId,
        processId: process.id,
        sourceIndex,
        targetIndex: insertionIndex,
        orderedParticipantIds: Object.freeze(orderedGroups.map((group) => group.id)),
        movingNodeIds,
        affectedNodeIds,
        positions,
        patches,
        incidentEdgeIds,
      })
    },
  })
}

export function nextBpmnLane(board: BoardDocument, container: CanvasNode, label: string): CanvasNode {
  const process = bpmnProcessForNode(board, container) || container
  const lanes = directBpmnLanes(board, container.id)
  const y = lanes.length
    ? Math.max(...lanes.map((lane) => lane.y + lane.height)) + BPMN_LANE_GAP
    : container.y + BPMN_LANE_START_Y
  const lane = makeBpmnNode({
    boardId: board.id,
    kind: 'bpmnLane',
    label: label || `Lane ${lanes.length + 1}`,
    x: container.x + BPMN_LANE_INSET_X,
    y,
    parentId: container.id,
    processId: process.id,
    sortOrder: board.order.length,
    layerIndex: container.layer_index,
  })
  lane.width = Math.max(1, container.width - BPMN_LANE_INSET_X * 2)
  return lane
}

/**
 * Pack the structural rows of one BPMN process without re-ranking the flow
 * nodes inside those rows. Moving a structural node always carries its whole
 * subtree, so tasks and events retain the arrangement chosen by the author.
 */
export function calculateBpmnStructuralLayout(board: BoardDocument, processId: ID, preserveSize = false, laneGap = BPMN_LANE_GAP) {
  const process = board.nodes[processId]
  if (!process || process.node_type !== 'bpmnContainer') return null
  const patches = new Map<ID, Partial<CanvasNode>>()
  const value = <K extends keyof CanvasNode>(node: CanvasNode, key: K): CanvasNode[K] => (
    patches.get(node.id)?.[key] as CanvasNode[K] | undefined
  ) ?? node[key]
  const children = (parentId: ID) => Object.values(board.nodes).filter((node) => node.parent_node_id === parentId)
  const structuralChildren = (parentId: ID) => children(parentId)
    .filter((node) => node.node_type === 'bpmnLane' || node.node_type === 'bpmnPool')
    .sort((left, right) => left.sort_order - right.sort_order || left.y - right.y || left.id.localeCompare(right.id))

  const translateSubtree = (root: CanvasNode, targetX: number, targetY: number) => {
    const dx = targetX - Number(value(root, 'x'))
    const dy = targetY - Number(value(root, 'y'))
    if (!dx && !dy) return
    for (const node of [root, ...nodeDescendants(board, root.id)]) {
      patches.set(node.id, {
        ...patches.get(node.id),
        x: Number(value(node, 'x')) + dx,
        y: Number(value(node, 'y')) + dy,
      })
    }
  }

  const fitLane = (lane: CanvasNode, parent: CanvasNode, y: number) => {
    translateSubtree(lane, Number(value(parent, 'x')) + BPMN_LANE_INSET_X, y)
    const laneY = Number(value(lane, 'y'))
    const contentBottom = nodeDescendants(board, lane.id)
      .filter((node) => !isBpmnStructuralNode(node))
      .reduce((bottom, node) => Math.max(bottom, Number(value(node, 'y')) + node.height + 12), laneY + BPMN_LANE_HEIGHT)
    const height = Math.max(preserveSize ? lane.height : 0, BPMN_LANE_HEIGHT, contentBottom - laneY)
    patches.set(lane.id, {
      ...patches.get(lane.id),
      width: Math.max(1, Number(value(parent, 'width')) - BPMN_LANE_INSET_X * 2),
      height,
    })
    return laneY + height
  }

  const fitPool = (pool: CanvasNode, parent: CanvasNode, y: number) => {
    translateSubtree(pool, Number(value(parent, 'x')) + 24, y)
    patches.set(pool.id, {
      ...patches.get(pool.id),
      width: Math.max(400, Number(value(parent, 'width')) - 48),
    })
    let nextY = Number(value(pool, 'y')) + BPMN_LANE_START_Y
    for (const lane of structuralChildren(pool.id).filter((node) => node.node_type === 'bpmnLane')) {
      if (lane.locked) {
        nextY = Math.max(nextY, lane.y + lane.height + laneGap)
        continue
      }
      nextY = fitLane(lane, pool, nextY) + laneGap
    }
    const looseBottom = children(pool.id)
      .filter((node) => node.node_type !== 'bpmnLane')
      .reduce((bottom, node) => Math.max(bottom, Number(value(node, 'y')) + node.height + 16), Number(value(pool, 'y')) + 180)
    const height = Math.max(preserveSize ? pool.height : 0, 180, nextY - Number(value(pool, 'y')), looseBottom - Number(value(pool, 'y')))
    patches.set(pool.id, { ...patches.get(pool.id), height })
    return Number(value(pool, 'y')) + height
  }

  let nextY = process.y + BPMN_LANE_START_Y
  const fixed = [...structuralChildren(process.id).filter((node) => node.locked), ...(preserveSize ? children(process.id).filter(node => !['bpmnPool', 'bpmnLane'].includes(node.node_type)) : [])]
  for (const child of structuralChildren(process.id)) {
    if (child.locked) {
      nextY = Math.max(nextY, child.y + child.height + laneGap)
      continue
    }
    const width = child.node_type === 'bpmnPool' ? Math.max(400, process.width - 48) : Math.max(1, process.width - BPMN_LANE_INSET_X * 2)
    let targetY = nextY
    while (fixed.some((obstacle) => targetY < obstacle.y + obstacle.height + laneGap && targetY + child.height + laneGap > obstacle.y)) {
      targetY = Math.max(...fixed.filter((obstacle) => targetY < obstacle.y + obstacle.height + laneGap && targetY + child.height + laneGap > obstacle.y).map((obstacle) => obstacle.y + obstacle.height + laneGap))
    }
    patches.set(child.id, { ...patches.get(child.id), width })
    nextY = (child.node_type === 'bpmnPool' ? fitPool(child, process, targetY) : fitLane(child, process, targetY)) + laneGap
  }
  const looseBottom = children(process.id)
    .filter((node) => node.node_type !== 'bpmnLane' && node.node_type !== 'bpmnPool')
    .reduce((bottom, node) => Math.max(bottom, node.y + node.height + 24), process.y + BPMN_PROCESS_DEFAULT_HEIGHT)
  patches.set(process.id, {
    ...patches.get(process.id),
    height: Math.max(BPMN_PROCESS_DEFAULT_HEIGHT, nextY - process.y, looseBottom - process.y),
  })
  return patches
}

export interface BpmnLanePlacementPlan {
  laneId: ID
  parentId: ID
  targetIndex: number
  patches: ReadonlyMap<ID, Partial<CanvasNode>>
  positions: ReadonlyMap<ID, Readonly<{ x: number; y: number }>>
  affectedNodeIds: readonly ID[]
  incidentEdgeIds: readonly ID[]
}

/** Build the canonical preview/commit patch for moving lanes between structures. */
export function calculateBpmnLanePlacement(
  board: BoardDocument,
  ids: readonly ID[],
  parentId: ID,
  targetIndex?: number,
  preserveSize = false,
  laneGap = BPMN_LANE_GAP,
): BpmnLanePlacementPlan | null {
  const parent = board.nodes[parentId]
  if (!parent || !['bpmnContainer', 'bpmnPool'].includes(parent.node_type)) return null
  const process = bpmnProcessForNode(board, parent)
  if (!process) return null
  const lanes = [...new Set(ids)].map((id) => board.nodes[id]).filter((node): node is CanvasNode => Boolean(
    node && node.node_type === 'bpmnLane' && !node.locked && bpmnProcessForNode(board, node)?.id === process.id,
  ))
  if (!lanes.length) return null

  const working: BoardDocument = {
    ...board,
    nodes: Object.fromEntries(Object.values(board.nodes).map((node) => [node.id, {
      ...node,
      payload: { ...node.payload },
      style: { ...node.style },
      label: { ...node.label },
    }])),
  }
  const movingIds = new Set(lanes.map((lane) => lane.id))
  const targetSiblings = Object.values(working.nodes)
    .filter((node) => node.parent_node_id === parent.id && !movingIds.has(node.id) && (node.node_type === 'bpmnLane' || (parent.node_type === 'bpmnContainer' && node.node_type === 'bpmnPool')))
    .sort((left, right) => left.sort_order - right.sort_order || left.y - right.y)
  const orderedMoving = lanes.map((lane) => working.nodes[lane.id]).sort((left, right) => left.sort_order - right.sort_order || left.y - right.y)
  const insertionIndex = targetIndex == null ? targetSiblings.length : Math.max(0, Math.min(targetSiblings.length, Math.round(targetIndex)))
  const orderedTarget = [...targetSiblings]
  orderedTarget.splice(insertionIndex, 0, ...orderedMoving)
  const firstSortOrder = Math.min(...orderedTarget.map((node) => node.sort_order), 0)
  for (const lane of orderedMoving) {
    lane.parent_node_id = parent.id
    lane.payload = { ...lane.payload, bpmn_process_container_id: process.id }
  }
  orderedTarget.forEach((node, index) => { node.sort_order = firstSortOrder + index })
  const structuralPatches = calculateBpmnStructuralLayout(working, process.id, preserveSize, laneGap)
  for (const [nodeId, patch] of structuralPatches || []) Object.assign(working.nodes[nodeId], patch)

  const patches = new Map<ID, Partial<CanvasNode>>()
  const comparableFields: Array<keyof CanvasNode> = ['x', 'y', 'width', 'height', 'sort_order', 'parent_node_id']
  for (const next of Object.values(working.nodes)) {
    const current = board.nodes[next.id]
    if (!current) continue
    const patch: Partial<CanvasNode> = {}
    for (const field of comparableFields) {
      if (current[field] !== next[field]) (patch as Record<string, unknown>)[field] = next[field]
    }
    if (movingIds.has(next.id) && JSON.stringify(current.payload) !== JSON.stringify(next.payload)) patch.payload = next.payload
    if (Object.keys(patch).length) patches.set(next.id, patch)
  }
  const affectedNodeIds = [...patches.keys()]
  const affectedSet = new Set(affectedNodeIds)
  const incidentEdgeIds = Object.values(board.edges)
    .filter((edge) => (edge.source_node_id && affectedSet.has(edge.source_node_id)) || (edge.target_node_id && affectedSet.has(edge.target_node_id)))
    .map((edge) => edge.id)
  const positions = new Map(affectedNodeIds.map((id) => [id, Object.freeze({ x: working.nodes[id].x, y: working.nodes[id].y })]))
  return Object.freeze({
    laneId: lanes[0].id,
    parentId,
    targetIndex: insertionIndex,
    patches,
    positions,
    affectedNodeIds: Object.freeze(affectedNodeIds),
    incidentEdgeIds: Object.freeze(incidentEdgeIds),
  })
}

export function bpmnControls(node: CanvasNode | undefined | null): BpmnFinancialControl[] {
  const value = node?.payload?.[BPMN_CONTROLS_ATTR]
  return Array.isArray(value) ? value as BpmnFinancialControl[] : []
}

export function bpmnControlsAccess(node: CanvasNode | undefined | null) {
  const value = node?.payload?.[BPMN_CONTROLS_ACCESS_ATTR]
  if (!value || typeof value !== 'object' || Array.isArray(value)) return { enabled: false, authorized_user_ids: [] as ID[] }
  const access = value as Record<string, unknown>
  return {
    enabled: access.enabled === true,
    authorized_user_ids: Array.isArray(access.authorized_user_ids) ? access.authorized_user_ids.map(String) : [],
  }
}

export function makeBpmnControl(index = 0, target?: { processId: string; processVersion?: string; elementId: string }): BpmnFinancialControl {
  const control: BpmnFinancialControl = {
    id: crypto.randomUUID(),
    control_id: `CTRL-${String(index + 1).padStart(3, '0')}`,
    name: '',
    description: '',
    owner_user_id: null,
    owner_label: '',
    frequency: '',
    risk_level: 'medium',
    evidence_url: '',
    status: 'draft',
    key_control: false,
    control_type: 'preventive',
    execution_type: 'manual',
    assertions: [],
    testing_status: 'not_tested',
    last_tested_date: '',
  }
  if (target) {
    control._costruct_control_definition = makeGenericControlDefinition({ ...target, controlId: control.id })
  }
  return control
}

export function bpmnControlTone(controls: BpmnFinancialControl[]) {
  if (controls.some((control) => ['deficient', 'remediating'].includes(control.status) || control.testing_status === 'failed')) return 'danger'
  if (controls.some((control) => ['draft', 'inactive'].includes(control.status) || ['not_tested', 'in_progress'].includes(control.testing_status))) return 'warning'
  return controls.length ? 'success' : 'neutral'
}

export interface BpmnValidationIssue {
  code: string
  severity: 'error' | 'warning'
  message: string
  nodeId?: ID
  edgeId?: ID
  relatedNodeIds?: ID[]
}

export function validateBpmnProcess(board: BoardDocument, processId: ID) {
  const process = board.nodes[processId]
  if (!process || process.node_type !== 'bpmnContainer') {
    return [{ code: 'missing_process', severity: 'error', message: 'The BPMN process container no longer exists.' }] satisfies BpmnValidationIssue[]
  }
  const descendants = nodeDescendants(board, process.id)
  const descendantIds = new Set(descendants.map((node) => node.id))
  const flowNodes = descendants.filter(isBpmnFlowNode)
  const flowNodeIds = new Set(flowNodes.map((node) => node.id))
  const flows = Object.values(board.edges).filter(isBpmnFlow).filter((edge) =>
    bpmnFlowKind(edge) === 'sequence'
    && Boolean((edge.source_node_id && descendantIds.has(edge.source_node_id)) || (edge.target_node_id && descendantIds.has(edge.target_node_id))))
  const issues: BpmnValidationIssue[] = [...bpmnSpacingFindings(board, processId)]
  const layoutItems = descendants.filter(node => !BPMN_STRUCTURAL_TYPES.has(node.node_type as BpmnNodeKind)
    && node.node_type !== 'bpmnBoundaryEvent' && node.node_type !== 'bpmnGroup')
  for (let i = 0; i < layoutItems.length; i++) for (let j = i + 1; j < layoutItems.length; j++) {
    const a = layoutItems[i], b = layoutItems[j]
    if (a.x < b.x + b.width && a.x + a.width > b.x && a.y < b.y + b.height && a.y + a.height > b.y) {
      issues.push({ code: 'node_overlap', severity: 'warning', nodeId: a.id, relatedNodeIds: [b.id], message: `${a.label.text || a.node_type} overlaps ${b.label.text || b.node_type}.` })
    }
  }
  for (const node of descendants) {
    const parent = node.parent_node_id ? board.nodes[node.parent_node_id] : undefined
    if (parent && (node.x < parent.x || node.y < parent.y || node.x + node.width > parent.x + parent.width || node.y + node.height > parent.y + parent.height)) {
      issues.push({ code: 'node_outside_parent', severity: 'warning', nodeId: node.id, message: `${node.label.text || node.node_type} extends outside its container. Move it inside or repair the layout.` })
    }
  }
  const incoming = new Map(flowNodes.map((node) => [node.id, [] as CanvasEdge[]]))
  const outgoing = new Map(flowNodes.map((node) => [node.id, [] as CanvasEdge[]]))

  for (const edge of flows) {
    if (!edge.source_node_id || !edge.target_node_id || !flowNodeIds.has(edge.source_node_id) || !flowNodeIds.has(edge.target_node_id)) {
      issues.push({ code: 'invalid_flow_endpoint', severity: 'error', edgeId: edge.id, message: 'A BPMN flow has a missing or non-flow endpoint.' })
      continue
    }
    const sourcePoolId = bpmnPoolForNode(board, board.nodes[edge.source_node_id])?.id || '__process__'
    const targetPoolId = bpmnPoolForNode(board, board.nodes[edge.target_node_id])?.id || '__process__'
    if (sourcePoolId !== targetPoolId) continue
    outgoing.get(edge.source_node_id)!.push(edge)
    incoming.get(edge.target_node_id)!.push(edge)
  }

  const starts = flowNodes.filter((node) => node.node_type === 'bpmnStartEvent')
  const ends = flowNodes.filter((node) => node.node_type === 'bpmnEndEvent')
  if (starts.length !== 1) issues.push({
    code: 'start_event_count', severity: 'warning', nodeId: process.id,
    message: `BPMN processes should have exactly one start event; found ${starts.length}.`,
  })
  if (!ends.length) issues.push({ code: 'missing_end_event', severity: 'warning', nodeId: process.id, message: 'BPMN processes should have at least one end event.' })

  for (const node of flowNodes) {
    const nodeIncoming = incoming.get(node.id) || []
    const nodeOutgoing = outgoing.get(node.id) || []
    const label = node.label.text || node.node_type
    if (node.node_type === 'bpmnStartEvent' && nodeIncoming.length) issues.push({ code: 'start_has_incoming', severity: 'warning', nodeId: node.id, message: `Start event ${label} should not have incoming flows.` })
    if (node.node_type !== 'bpmnStartEvent' && !nodeIncoming.length) issues.push({ code: 'missing_incoming', severity: 'warning', nodeId: node.id, message: `${label} has no incoming flow.` })
    if (node.node_type !== 'bpmnEndEvent' && !nodeOutgoing.length) issues.push({ code: 'missing_outgoing', severity: 'warning', nodeId: node.id, message: `${label} has no outgoing flow.` })
    if (node.node_type === 'bpmnEndEvent' && nodeOutgoing.length) issues.push({ code: 'end_has_outgoing', severity: 'warning', nodeId: node.id, message: `End event ${label} should not have outgoing flows.` })
    if (node.node_type === 'bpmnGateway') {
      if (nodeOutgoing.length < 2) issues.push({ code: 'gateway_branch_count', severity: 'warning', nodeId: node.id, message: `${label} should branch to at least two outgoing flows.` })
      for (const edge of nodeOutgoing.filter((candidate) => !candidate.label.trim())) {
        issues.push({ code: 'gateway_missing_condition', severity: 'warning', nodeId: node.id, edgeId: edge.id, message: `Gateway flow from ${label} should have a label or condition.` })
      }
    }
  }

  if (starts.length) {
    const reachable = new Set<ID>()
    const queue = starts.map((node) => node.id)
    while (queue.length) {
      const current = queue.shift()!
      if (reachable.has(current)) continue
      reachable.add(current)
      for (const edge of outgoing.get(current) || []) if (edge.target_node_id && flowNodeIds.has(edge.target_node_id)) queue.push(edge.target_node_id)
    }
    for (const node of flowNodes.filter((candidate) => !reachable.has(candidate.id))) {
      issues.push({ code: 'unreachable_node', severity: 'warning', nodeId: node.id, message: `${node.label.text || node.node_type} is not reachable from the start event.` })
    }
  }

  const controlIds = new Map<string, ID>()
  for (const node of flowNodes.filter((candidate) => ['bpmnTask', 'bpmnGateway'].includes(candidate.node_type))) {
    for (const control of bpmnControls(node)) {
      const identifier = control.control_id.trim()
      if (!identifier || !control.name.trim()) issues.push({ code: 'incomplete_control', severity: 'warning', nodeId: node.id, message: `${node.label.text || node.node_type} has a control without both an ID and name.` })
      if (identifier && controlIds.has(identifier)) issues.push({ code: 'duplicate_control_id', severity: 'warning', nodeId: node.id, message: `Control ID ${identifier} is used more than once in this process.` })
      else if (identifier) controlIds.set(identifier, node.id)
    }
  }
  const access = bpmnControlsAccess(process)
  if (access.enabled && !access.authorized_user_ids.length) issues.push({ code: 'empty_control_access', severity: 'error', nodeId: process.id, message: 'Restricted BPMN editing is enabled without an authorised editor.' })
  return issues
}

function owningLaneId(board: BoardDocument, node: CanvasNode) {
  return bpmnLaneForNode(board, node)?.id || '__process__'
}

function owningLayoutContainerId(board: BoardDocument, node: CanvasNode) {
  let current = node
  const seen = new Set<ID>()
  while (current.parent_node_id && !seen.has(current.parent_node_id)) {
    seen.add(current.parent_node_id)
    const parent = board.nodes[current.parent_node_id]
    if (!parent) break
    if (['bpmnContainer', 'bpmnPool'].includes(parent.node_type)) return parent.id
    current = parent
  }
  return null
}

function ranksForNodes(nodes: CanvasNode[], edges: CanvasEdge[]) {
  const ids = new Set(nodes.map((node) => node.id))
  const incoming = new Map(nodes.map((node) => [node.id, 0]))
  const outgoing = new Map(nodes.map((node) => [node.id, [] as ID[]]))
  for (const edge of edges) {
    if (bpmnFlowKind(edge) !== 'sequence' || !edge.source_node_id || !edge.target_node_id || !ids.has(edge.source_node_id) || !ids.has(edge.target_node_id)) continue
    outgoing.get(edge.source_node_id)!.push(edge.target_node_id)
    incoming.set(edge.target_node_id, (incoming.get(edge.target_node_id) || 0) + 1)
  }
  const rank = new Map(nodes.map((node) => [node.id, 0]))
  const queue = nodes.filter((node) => incoming.get(node.id) === 0).sort((a, b) => a.sort_order - b.sort_order)
  const visited = new Set<ID>()
  while (queue.length) {
    const current = queue.shift()!
    if (visited.has(current.id)) continue
    visited.add(current.id)
    for (const target of outgoing.get(current.id) || []) {
      rank.set(target, Math.max(rank.get(target) || 0, (rank.get(current.id) || 0) + 1))
      incoming.set(target, (incoming.get(target) || 1) - 1)
      if (incoming.get(target) === 0) queue.push(nodes.find((node) => node.id === target)!)
    }
  }
  for (const node of nodes.filter((candidate) => !visited.has(candidate.id)).sort((a, b) => a.sort_order - b.sort_order)) {
    rank.set(node.id, Math.max(...rank.values(), -1) + 1)
  }
  return rank
}

function hasDirectedBpmnCycle(nodes: CanvasNode[], edges: CanvasEdge[]) {
  const ids = new Set(nodes.map((node) => node.id))
  const indegree = new Map(nodes.map((node) => [node.id, 0]))
  const outgoing = new Map(nodes.map((node) => [node.id, [] as ID[]]))
  for (const edge of edges) {
    if (bpmnFlowKind(edge) !== 'sequence' || !edge.source_node_id || !edge.target_node_id || !ids.has(edge.source_node_id) || !ids.has(edge.target_node_id)) continue
    outgoing.get(edge.source_node_id)!.push(edge.target_node_id)
    indegree.set(edge.target_node_id, (indegree.get(edge.target_node_id) || 0) + 1)
  }
  const queue = nodes.filter((node) => indegree.get(node.id) === 0).map((node) => node.id)
  let visited = 0
  while (queue.length) {
    const current = queue.shift()!
    visited += 1
    for (const target of outgoing.get(current) || []) {
      indegree.set(target, (indegree.get(target) || 1) - 1)
      if (indegree.get(target) === 0) queue.push(target)
    }
  }
  return visited !== nodes.length
}

function hasAuthoredBpmnRouting(edges: CanvasEdge[]) {
  return edges.some((edge) => bpmnFlowKind(edge) === 'sequence' && edge.waypoints.length > 2)
}

export function calculateBpmnAutoLayout(board: BoardDocument, containerId: ID) {
  const container = board.nodes[containerId]
  if (!container || !['bpmnContainer', 'bpmnPool'].includes(container.node_type)) return null
  const descendants = nodeDescendants(board, container.id).filter(isBpmnNode)
  const lanes = descendants.filter((node) => node.node_type === 'bpmnLane' && node.parent_node_id === container.id)
    .sort((a, b) => a.y - b.y || a.sort_order - b.sort_order)
  const pools = descendants.filter((node) => node.node_type === 'bpmnPool' && node.parent_node_id === container.id)
  const elements = descendants.filter((node) => !BPMN_STRUCTURAL_TYPES.has(node.node_type as BpmnNodeKind) && node.node_type !== 'bpmnBoundaryEvent' && owningLayoutContainerId(board, node) === container.id)
  const process = bpmnProcessForNode(board, container) || container
  const processIds = new Set([process.id, ...nodeDescendants(board, process.id).map((node) => node.id)])
  const edges = Object.values(board.edges).filter((edge) => edge.source_node_id && edge.target_node_id && processIds.has(edge.source_node_id) && processIds.has(edge.target_node_id))
  // The compact rank layout is intentionally simple. Preserve a diagram whose
  // cycles or routed connector corridors encode a more
  // complex layout instead of replacing it with unsafe straight-through paths.
  const preserveAuthoredLayout = hasDirectedBpmnCycle(elements, edges)
    || hasAuthoredBpmnRouting(edges)
  const ranks = ranksForNodes(elements, edges)
  const maxRank = Math.max(0, ...ranks.values())
  const rankWidths = new Map<number, number>()
  for (const node of elements) {
    const rank = ranks.get(node.id) || 0
    rankWidths.set(rank, Math.max(rankWidths.get(rank) || 0, bpmnContentBounds(node).width))
  }
  const rankOffsets = new Map<number, number>()
  let rankedContentWidth = 0
  for (let rank = 0; rank <= maxRank; rank += 1) {
    rankOffsets.set(rank, rankedContentWidth)
    rankedContentWidth += (rankWidths.get(rank) || 0) + (rank < maxRank ? 50 : 0)
  }
  const requiredWidth = Math.max(
    container.width,
    BPMN_LANE_INSET_X + BPMN_LANE_CONTENT_LEFT_INSET + rankedContentWidth + 24,
    ...pools.map((pool) => pool.x + pool.width + 24 - container.x),
  )
  const patches = new Map<ID, Partial<CanvasNode>>()
  const hasUnlanedElements = elements.some((node) => owningLaneId(board, node) === '__process__')
  const groups = lanes.length ? [...lanes.map((lane) => lane.id), ...(hasUnlanedElements ? ['__process__'] : [])] : ['__process__']
  let nextLaneY = container.y + BPMN_LANE_START_Y

  for (const groupId of groups) {
    const grouped = elements.filter((node) => owningLaneId(board, node) === groupId || (!lanes.length && groupId === '__process__'))
    const laneY = groupId === '__process__' ? (lanes.length ? nextLaneY : container.y) : nextLaneY
    const baseY = groupId === '__process__' ? laneY + (lanes.length ? 12 : BPMN_LANE_START_Y) : laneY + 32
    const byRank = new Map<number, CanvasNode[]>()
    for (const node of grouped) {
      const rank = ranks.get(node.id) || 0
      if (!byRank.has(rank)) byRank.set(rank, [])
      byRank.get(rank)!.push(node)
    }
    let bottom = baseY
    for (const [rank, rankNodes] of byRank) {
      let y = baseY
      for (const node of rankNodes.sort((a, b) => a.sort_order - b.sort_order || a.id.localeCompare(b.id))) {
        const x = container.x + BPMN_LANE_INSET_X + BPMN_LANE_CONTENT_LEFT_INSET + (rankOffsets.get(rank) || 0)
        patches.set(node.id, { x, y })
        for (const attached of descendants.filter((child) => child.node_type === 'bpmnBoundaryEvent' && child.parent_node_id === node.id)) {
          patches.set(attached.id, { x: attached.x + x - node.x, y: attached.y + y - node.y })
        }
        y += bpmnContentBounds(node).height + 28
        bottom = Math.max(bottom, y)
      }
    }
    if (groupId !== '__process__') {
      const lane = board.nodes[groupId]
      const height = Math.max(BPMN_LANE_HEIGHT, bottom - laneY + 4)
      patches.set(lane.id, {
        x: container.x + BPMN_LANE_INSET_X,
        y: laneY,
        width: requiredWidth - BPMN_LANE_INSET_X * 2,
        height,
      })
      const dy = laneY - lane.y
      for (const descendant of nodeDescendants(board, lane.id)) {
        const existing = patches.get(descendant.id)
        if (!existing) patches.set(descendant.id, { y: descendant.y + dy })
      }
      nextLaneY += height + BPMN_LANE_GAP
    } else if (lanes.length) {
      nextLaneY = Math.max(nextLaneY, bottom + BPMN_LANE_GAP)
    }
  }
  const requiredHeight = Math.max(
    container.height,
    nextLaneY - container.y,
    ...elements.map((node) => (patches.get(node.id)?.y as number || node.y) + node.height - container.y + 24),
    ...pools.map((pool) => pool.y + pool.height - container.y + 24),
    container.node_type === 'bpmnContainer' ? BPMN_PROCESS_DEFAULT_HEIGHT : 180,
  )
  patches.set(container.id, { width: requiredWidth, height: requiredHeight })
  return { patches, edges, preserveAuthoredLayout }
}
