import type { CanvasNode } from '../types'

/**
 * Project colour defaults: one shared colour scheme per node kind, edited by
 * project editors and applied to every member's canvas.
 *
 * BPMN defaults are live: they replace automatic colours at render time and
 * never rewrite node rows, so governed BPMN XML and drafts stay untouched.
 * Rectangle, circle and text defaults only seed shapes created afterwards.
 *
 * Precedence, highest first: a colour picked on the node, the project default,
 * then the theme default.
 */
export type NodeColourKind =
  | 'bpmnGroup'
  | 'bpmnLane'
  | 'bpmnProcess'
  | 'bpmnTask'
  | 'bpmnEvent'
  | 'bpmnGateway'
  | 'bpmnData'
  | 'canvasShape'
  | 'canvasText'

export type NodeColourAttribute = 'fill' | 'stroke' | 'textColor'
export type NodeColourField = NodeColourAttribute | 'fillOpacity'

export interface NodeColourDefault {
  fill?: string
  fillOpacity?: number
  stroke?: string
  textColor?: string
}

export type NodeColourDefaults = Partial<Record<NodeColourKind, NodeColourDefault>>

export interface NodeColourKindInfo {
  kind: NodeColourKind
  label: string
  description: string
  attributes: readonly NodeColourField[]
  /** True when the default restyles existing shapes, not only new ones. */
  live: boolean
}

export const NODE_COLOUR_KINDS: readonly NodeColourKindInfo[] = [
  { kind: 'bpmnGroup', label: 'BPMN group', description: 'Stage boxes drawn around tasks.', attributes: ['fill', 'fillOpacity', 'stroke', 'textColor'], live: true },
  { kind: 'bpmnLane', label: 'BPMN lane', description: 'Swimlanes inside a process.', attributes: ['fill', 'fillOpacity', 'stroke'], live: true },
  { kind: 'bpmnProcess', label: 'BPMN process', description: 'Process and pool frames.', attributes: ['fill', 'fillOpacity', 'stroke'], live: true },
  { kind: 'bpmnTask', label: 'BPMN task', description: 'Tasks, sub-processes and call activities.', attributes: ['fill', 'stroke', 'textColor'], live: true },
  { kind: 'bpmnEvent', label: 'BPMN event', description: 'Start, end and intermediate events.', attributes: ['fill', 'stroke'], live: true },
  { kind: 'bpmnGateway', label: 'BPMN gateway', description: 'Decision and merge points.', attributes: ['fill', 'stroke'], live: true },
  { kind: 'bpmnData', label: 'BPMN data', description: 'Data objects, stores, inputs and outputs.', attributes: ['fill', 'stroke'], live: true },
  { kind: 'canvasShape', label: 'Shape', description: 'New rectangles and circles.', attributes: ['fill', 'fillOpacity', 'stroke', 'textColor'], live: false },
  { kind: 'canvasText', label: 'Text', description: 'New text boxes.', attributes: ['textColor'], live: false },
]

/** A group is a translucent neutral panel so lanes and edges show through. */
export const DEFAULT_BPMN_GROUP_FILL = '#c2c2c2'
export const DEFAULT_BPMN_GROUP_FILL_OPACITY = 0.35

const KIND_ATTRIBUTES = new Map(NODE_COLOUR_KINDS.map((info) => [info.kind, info.attributes]))

const NODE_TYPE_KINDS: Record<string, NodeColourKind> = {
  bpmnGroup: 'bpmnGroup',
  bpmnLane: 'bpmnLane',
  bpmnContainer: 'bpmnProcess',
  bpmnPool: 'bpmnProcess',
  bpmnTask: 'bpmnTask',
  bpmnSubProcess: 'bpmnTask',
  bpmnCallActivity: 'bpmnTask',
  bpmnStartEvent: 'bpmnEvent',
  bpmnEndEvent: 'bpmnEvent',
  bpmnIntermediateEvent: 'bpmnEvent',
  bpmnBoundaryEvent: 'bpmnEvent',
  bpmnGateway: 'bpmnGateway',
  bpmnDataObject: 'bpmnData',
  bpmnDataStore: 'bpmnData',
  bpmnDataInput: 'bpmnData',
  bpmnDataOutput: 'bpmnData',
  rect: 'canvasShape',
  circle: 'canvasShape',
  text: 'canvasText',
}

/**
 * Colours written when a BPMN shape is created (backend
 * app/bpmn/service.py::_node_style and bpmn.ts::bpmnNodeDefaults). Unless the
 * user marked them explicit, these mean "automatic". Keep the sets in sync.
 */
const AUTOMATIC_COLOURS: Record<NodeColourAttribute, ReadonlySet<string>> = {
  fill: new Set(['#ffffff', '#09111f']),
  stroke: new Set(['#2647ff', '#6366f1', '#27abaa', '#00c864', '#28c76f', '#ff7f1e', '#f59e0b', '#94a3b8']),
  textColor: new Set(['#15130e', '#e9e3d6']),
}

const HEX = /^#[0-9a-f]{6}$/

function hexColour(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined
  const lower = value.trim().toLowerCase()
  return HEX.test(lower) ? lower : undefined
}

function opacity(value: unknown): number | undefined {
  if (typeof value !== 'number' || !Number.isFinite(value)) return undefined
  return Math.round(Math.min(1, Math.max(0, value)) * 100) / 100
}

/** Keep known kinds, allowed attributes and valid values; drop the rest. */
export function normalizeNodeColourDefaults(value: unknown): NodeColourDefaults {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
  const source = 'kinds' in value ? (value as { kinds?: unknown }).kinds : value
  if (!source || typeof source !== 'object' || Array.isArray(source)) return {}
  const result: NodeColourDefaults = {}
  for (const [kind, entry] of Object.entries(source as Record<string, unknown>)) {
    const attributes = KIND_ATTRIBUTES.get(kind as NodeColourKind)
    if (!attributes || !entry || typeof entry !== 'object' || Array.isArray(entry)) continue
    const raw = entry as Record<string, unknown>
    const clean: NodeColourDefault = {}
    for (const attribute of attributes) {
      if (attribute === 'fillOpacity') {
        const parsed = opacity(raw.fillOpacity)
        if (parsed !== undefined) clean.fillOpacity = parsed
      } else {
        const parsed = hexColour(raw[attribute])
        if (parsed) clean[attribute] = parsed
      }
    }
    if (Object.keys(clean).length) result[kind as NodeColourKind] = clean
  }
  return result
}

export function serializeNodeColourDefaults(defaults: NodeColourDefaults) {
  return { version: 1, kinds: normalizeNodeColourDefaults(defaults) }
}

export function nodeColourKind(node: Pick<CanvasNode, 'node_type'>): NodeColourKind | null {
  return NODE_TYPE_KINDS[node.node_type] ?? null
}

export function explicitColourFlag(attribute: NodeColourAttribute): 'fillExplicit' | 'strokeExplicit' | 'textColorExplicit' {
  return attribute === 'fill' ? 'fillExplicit' : attribute === 'stroke' ? 'strokeExplicit' : 'textColorExplicit'
}

/** True when the node shows its creation-time colour rather than a chosen one. */
export function bpmnColourIsAutomatic(node: Pick<CanvasNode, 'style'>, attribute: NodeColourAttribute): boolean {
  if (node.style?.[explicitColourFlag(attribute)] === true) return false
  const value = hexColour(node.style?.[attribute])
  return !value || AUTOMATIC_COLOURS[attribute].has(value)
}

/** The project default replacing an automatic BPMN colour, else null. */
export function projectBpmnColour(node: Pick<CanvasNode, 'node_type' | 'style'>, attribute: NodeColourAttribute, defaults: NodeColourDefaults | null | undefined): string | null {
  const kind = nodeColourKind(node)
  if (!kind || !kind.startsWith('bpmn') || !KIND_ATTRIBUTES.get(kind)?.includes(attribute)) return null
  const value = defaults?.[kind]?.[attribute]
  return value && bpmnColourIsAutomatic(node, attribute) ? value : null
}

/** The node's own fill opacity, then the project default, then the fallback. */
export function projectFillOpacity(node: Pick<CanvasNode, 'node_type' | 'style'>, defaults: NodeColourDefaults | null | undefined, fallback: number): number {
  const own = typeof node.style?.fillOpacity === 'number' ? node.style.fillOpacity : Number.parseFloat(String(node.style?.fillOpacity))
  if (Number.isFinite(own)) return Math.min(1, Math.max(0, own))
  const kind = nodeColourKind(node)
  const configured = kind ? defaults?.[kind]?.fillOpacity : undefined
  return configured ?? fallback
}

/** Seed a new rectangle, circle or text box with the project defaults. */
export function canvasShapeStyle<T extends Record<string, unknown>>(shape: 'rect' | 'circle' | 'text', base: T, defaults: NodeColourDefaults | null | undefined): T & Record<string, unknown> {
  const configured = defaults?.[shape === 'text' ? 'canvasText' : 'canvasShape']
  if (!configured) return base
  const style: Record<string, unknown> = { ...base }
  if (configured.fill) style.fill = configured.fill
  if (configured.fillOpacity !== undefined) style.fillOpacity = configured.fillOpacity
  if (configured.stroke) style.stroke = configured.stroke
  if (configured.textColor) {
    style.textColor = configured.textColor
    style.textColorExplicit = true
  }
  return style as T & Record<string, unknown>
}
