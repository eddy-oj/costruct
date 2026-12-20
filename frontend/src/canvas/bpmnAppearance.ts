import type { BoardDocument, CanvasNode } from '../types'
import type { CanvasThemeColors } from '../theme/costructTheme'
import { defaultNodeFillOpacity } from './nodeAppearance'
import { projectFillOpacity, type NodeColourDefaults } from './nodeColourDefaults'

export const LEGACY_BPMN_AUTO_FILL = '#09111f'
export const LEGACY_BPMN_AUTO_TEXT = '#15130e'
export const LEGACY_BPMN_AUTO_HEADER = '#15130e'
export const LEGACY_BPMN_AUTO_HEADER_TEXT = '#e9e3d6'
export const LEGACY_BPMN_LANE_AUTO_STROKE = '#94a3b8'
export const BPMN_LANE_DEFAULT_STROKE = '#2647ff'
export const BPMN_LANE_STROKE_WIDTH = 1.5

const validHex = (value: unknown) => typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value)
const colorNumber = (value: string) => Number.parseInt(value.slice(1), 16)

export function bpmnExternalLabelColor(node: Pick<CanvasNode, 'style'>, theme: CanvasThemeColors) {
  const configured = validHex(node.style.textColor) ? String(node.style.textColor).toLowerCase() : ''
  return !configured || (configured === LEGACY_BPMN_AUTO_TEXT && node.style.textColorExplicit !== true)
    ? theme.foreground
    : colorNumber(configured)
}

// Annotations draw only a bracket, so their text sits on the canvas itself.
// The legacy default (same colour as the dark fill) and the current default
// both follow the theme unless the user picked the colour explicitly.
export function bpmnAnnotationTextColor(node: Pick<CanvasNode, 'style'>, theme: CanvasThemeColors) {
  const configured = validHex(node.style.textColor) ? String(node.style.textColor).toLowerCase() : ''
  const automatic = configured === LEGACY_BPMN_AUTO_TEXT || configured === LEGACY_BPMN_AUTO_HEADER_TEXT
  return !configured || (automatic && node.style.textColorExplicit !== true)
    ? theme.foreground
    : colorNumber(configured)
}

export function bpmnHeaderFillColor(node: Pick<CanvasNode, 'style'>, theme: CanvasThemeColors) {
  const configured = validHex(node.style.headerFill) ? String(node.style.headerFill).toLowerCase() : ''
  return !configured || configured === LEGACY_BPMN_AUTO_HEADER
    ? theme.timelineHeader
    : colorNumber(configured)
}

export function bpmnHeaderTextColor(node: Pick<CanvasNode, 'style'>, theme: CanvasThemeColors) {
  const configured = validHex(node.style.textColor) ? String(node.style.textColor).toLowerCase() : ''
  return !configured || configured === LEGACY_BPMN_AUTO_HEADER_TEXT
    ? theme.foreground
    : colorNumber(configured)
}

export function bpmnLaneStrokeColor(node: Pick<CanvasNode, 'style'>, defaults?: NodeColourDefaults | null) {
  const configured = validHex(node.style.stroke) ? String(node.style.stroke).toLowerCase() : ''
  const automatic = !configured || configured === LEGACY_BPMN_LANE_AUTO_STROKE
    || (configured === BPMN_LANE_DEFAULT_STROKE && node.style.strokeExplicit !== true)
  const projectStroke = defaults?.bpmnLane?.stroke
  if (automatic && projectStroke) return colorNumber(projectStroke)
  return !configured || configured === LEGACY_BPMN_LANE_AUTO_STROKE
    ? colorNumber(BPMN_LANE_DEFAULT_STROKE)
    : colorNumber(configured)
}

export interface BpmnLanePaint {
  color: number
  alpha: number
  themed: boolean
}

export function bpmnLanePaintIndexes(board: BoardDocument) {
  const lanesByParent = new Map<string, CanvasNode[]>()
  for (const node of Object.values(board.nodes)) {
    if (node.node_type !== 'bpmnLane') continue
    const parent = node.parent_node_id || ''
    lanesByParent.set(parent, [...(lanesByParent.get(parent) || []), node])
  }
  const indexes = new Map<string, number>()
  for (const lanes of lanesByParent.values()) {
    lanes.sort((left, right) => left.y - right.y || left.sort_order - right.sort_order)
      .forEach((lane, index) => indexes.set(lane.id, index))
  }
  return indexes
}

export function bpmnLanePaint(node: CanvasNode, theme: CanvasThemeColors, siblingIndex: number, defaults?: NodeColourDefaults | null): BpmnLanePaint {
  const configured = validHex(node.style.fill) ? String(node.style.fill).toLowerCase() : ''
  const alpha = projectFillOpacity(node, defaults, defaultNodeFillOpacity(node))
  if (configured && (configured !== LEGACY_BPMN_AUTO_FILL || node.style.fillExplicit === true)) {
    return { color: colorNumber(configured), alpha, themed: false }
  }
  const projectFill = defaults?.bpmnLane?.fill
  if (projectFill) return { color: colorNumber(projectFill), alpha, themed: false }
  // Automatic lane surfaces are opaque theme colours unless the project sets an opacity.
  return { color: siblingIndex % 2 ? theme.bpmnLaneAlt : theme.bpmnLane, alpha: defaults?.bpmnLane?.fillOpacity ?? 1, themed: true }
}
