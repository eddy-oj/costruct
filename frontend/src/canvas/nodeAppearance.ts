import type { CanvasNode, CanvasNodeCornerRadius, NodeTextHorizontalAlignment, NodeTextVerticalAlignment } from '../types'
import { DEFAULT_BPMN_GROUP_FILL_OPACITY } from './nodeColourDefaults'

export const MIN_NODE_FONT_SIZE = 8
export const MAX_NODE_FONT_SIZE = 400
export const NODE_FONT_FAMILIES = ['Archivo', 'Arial', 'Georgia', 'Times New Roman', 'Courier New'] as const
export type NodeFontFamily = typeof NODE_FONT_FAMILIES[number]

export const normalizeNodeFontFamily = (value: unknown, fallback: NodeFontFamily = 'Archivo'): NodeFontFamily =>
  NODE_FONT_FAMILIES.includes(value as NodeFontFamily) ? value as NodeFontFamily : fallback

export const resolveNodeFontFamily = (value: unknown, fallback: NodeFontFamily = 'Archivo'): string => {
  const family = normalizeNodeFontFamily(value, fallback)
  if (family === 'Archivo') return 'Archivo, system-ui, sans-serif'
  if (family === 'Courier New') return '"Courier New", monospace'
  if (family === 'Times New Roman') return '"Times New Roman", serif'
  return `${family}, ${family === 'Georgia' ? 'serif' : 'sans-serif'}`
}
export const MIN_NODE_CORNER_RADIUS = 0
export const MAX_NODE_CORNER_RADIUS = 999
export const CURVED_NODE_CORNER_RADIUS = 12

export type NodeCornerRadius = CanvasNodeCornerRadius

export const validNodeColor = (value: unknown, fallback: string): string =>
  typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value) ? value : fallback

export const normalizeNodeColorInput = (value: string): string | null => {
  const compact = value.trim().replace(/^#/, '')
  if (/^[0-9a-f]{3}$/i.test(compact)) return `#${compact.split('').map((part) => `${part}${part}`).join('')}`.toLowerCase()
  if (/^[0-9a-f]{6}$/i.test(compact)) return `#${compact.toLowerCase()}`
  return null
}

export const clampNodeFontSize = (value: unknown, fallback = 16): number => {
  const parsed = typeof value === 'number' ? value : Number.parseFloat(String(value))
  if (!Number.isFinite(parsed)) return fallback
  return Math.min(MAX_NODE_FONT_SIZE, Math.max(MIN_NODE_FONT_SIZE, parsed))
}

/** The single font-size resolver used by controls and every canvas text renderer. */
export const resolveNodeFontSize = (value: unknown, fallback = 16): number =>
  clampNodeFontSize(value, fallback)

export const clampNodeOpacity = (value: unknown, fallback = 1): number => {
  const parsed = typeof value === 'number' ? value : Number.parseFloat(String(value))
  if (!Number.isFinite(parsed)) return fallback
  return Math.min(1, Math.max(0, parsed))
}

export const nodeSupportsCornerRadius = (node: Pick<CanvasNode, 'node_type' | 'payload'>): boolean => {
  if (!['rect', 'text', 'code', 'icon', 'image', 'container'].includes(node.node_type)) return false
  if (node.node_type === 'image' && node.payload.canvasCustomShape === true) return false
  const catalogueShape = String(node.payload.nodeShape || '')
  return catalogueShape !== 'circle' && catalogueShape !== 'diamond'
}

export const defaultNodeCornerRadius = (node: Pick<CanvasNode, 'node_type' | 'payload'>): NodeCornerRadius => {
  const catalogueShape = String(node.payload.nodeShape || '')
  if (catalogueShape === 'rectangle') return 0
  if (catalogueShape === 'pill') return 'pill'
  if (node.node_type === 'container') return 14
  if (node.node_type === 'text') return 2
  return 9
}

export const normalizeNodeCornerRadius = (value: unknown, fallback: NodeCornerRadius): NodeCornerRadius => {
  if (value === 'pill') return value
  const parsed = typeof value === 'number' ? value : Number.parseFloat(String(value))
  if (!Number.isFinite(parsed)) return fallback
  return Math.min(MAX_NODE_CORNER_RADIUS, Math.max(MIN_NODE_CORNER_RADIUS, parsed))
}

/** Resolve stored/custom radius values to the actual radius supported by a node's current dimensions. */
export const resolveNodeCornerRadius = (
  node: Pick<CanvasNode, 'node_type' | 'payload' | 'style' | 'width' | 'height'>,
  width = node.width,
  height = node.height,
): number => {
  const value = normalizeNodeCornerRadius(node.style.cornerRadius, defaultNodeCornerRadius(node))
  const limit = Math.max(0, Math.min(width, height) / 2)
  return value === 'pill' ? limit : Math.min(value, limit)
}

export const defaultNodeFillOpacity = (node: Pick<CanvasNode, 'node_type' | 'payload'>): number => {
  if (node.node_type === 'image' && node.payload.canvasCustomShape === true) return 0
  if (node.node_type === 'container') return 0.22
  if (node.node_type === 'bpmnLane') return 0.12
  if (node.node_type === 'bpmnGroup') return DEFAULT_BPMN_GROUP_FILL_OPACITY
  if (node.node_type === 'bpmnContainer' || node.node_type === 'bpmnPool') return 0.28
  return 1
}

export const defaultNodeStrokeOpacity = (node: Pick<CanvasNode, 'node_type'>): number =>
  node.node_type.startsWith('bpmn') ? 0.95 : 0.9

const HORIZONTAL_ALIGNMENTS = new Set<NodeTextHorizontalAlignment>(['left', 'center', 'right'])
const VERTICAL_ALIGNMENTS = new Set<NodeTextVerticalAlignment>(['top', 'middle', 'bottom'])

/** Nodes whose label is rendered inside a bounded area and can therefore be aligned on both axes. */
export const nodeSupportsTextAlignment = (node: Pick<CanvasNode, 'node_type'>): boolean =>
  !['timeline', 'image', 'bpmnStartEvent', 'bpmnIntermediateEvent', 'bpmnEndEvent', 'bpmnGateway'].includes(node.node_type)

export const resolveNodeTextHorizontalAlignment = (
  value: unknown,
  fallback: NodeTextHorizontalAlignment = 'center',
): NodeTextHorizontalAlignment => HORIZONTAL_ALIGNMENTS.has(value as NodeTextHorizontalAlignment)
  ? value as NodeTextHorizontalAlignment
  : fallback

export const resolveNodeTextVerticalAlignment = (
  value: unknown,
  fallback: NodeTextVerticalAlignment = 'middle',
): NodeTextVerticalAlignment => VERTICAL_ALIGNMENTS.has(value as NodeTextVerticalAlignment)
  ? value as NodeTextVerticalAlignment
  : fallback
