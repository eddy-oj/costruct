import { Inflate, strFromU8 } from 'fflate'
import { importControlDefinition } from './controlDefinitions'
import { CONTROL_INSTANCE_CONTRACT, importControlInstance, validateControlInstance } from './controlInstances'
import { assertSafeBpmnXmlText, FILE_LIMITS } from '../fileSafety'
import type { BoardDocument, BpmnControlInstance, BpmnFinancialControl, BpmnFlowKind, BpmnNodeKind, CanvasEdge, CanvasNode, ID } from '../types'
import { BPMN_CONTROLS_ATTR, BPMN_PROCESS_DEFAULT_HEIGHT, BPMN_PROCESS_DEFAULT_WIDTH, bpmnNodeSize, calculateBpmnAutoLayout, makeBpmnControl, makeBpmnNode, nodeDescendants } from './bpmn'
import { bpmnCanvasLineStyle, bpmnAssociationDirection, isBpmnFlowKind, resolveBpmnFlowNotation } from './bpmnNotation'

const NODE_TYPE_BY_TAG: Record<string, BpmnNodeKind> = {
  task: 'bpmnTask', userTask: 'bpmnTask', serviceTask: 'bpmnTask', manualTask: 'bpmnTask',
  scriptTask: 'bpmnTask', businessRuleTask: 'bpmnTask', sendTask: 'bpmnTask', receiveTask: 'bpmnTask',
  startEvent: 'bpmnStartEvent', intermediateCatchEvent: 'bpmnIntermediateEvent', intermediateThrowEvent: 'bpmnIntermediateEvent',
  endEvent: 'bpmnEndEvent', exclusiveGateway: 'bpmnGateway', parallelGateway: 'bpmnGateway',
  inclusiveGateway: 'bpmnGateway', eventBasedGateway: 'bpmnGateway', dataObjectReference: 'bpmnDataObject',
  dataInput: 'bpmnDataInput', dataOutput: 'bpmnDataOutput',
  textAnnotation: 'bpmnAnnotation',
}
const EVENT_DEFINITION_BY_TAG: Record<string, string> = {
  messageEventDefinition: 'message', timerEventDefinition: 'timer', signalEventDefinition: 'signal',
  errorEventDefinition: 'error', escalationEventDefinition: 'escalation', conditionalEventDefinition: 'conditional',
  compensateEventDefinition: 'compensation', linkEventDefinition: 'link', terminateEventDefinition: 'terminate',
}

const children = (element: Element, localName?: string) => Array.from(element.children).filter((child) => !localName || child.localName === localName)
const descendants = (element: ParentNode, localName: string) => Array.from(element.querySelectorAll('*')).filter((child) => child.localName === localName)
const number = (value: string | null, fallback: number) => value != null && value.trim() !== '' && Number.isFinite(Number(value)) ? Number(value) : fallback

function parseXml(value: string) {
  const document = new DOMParser().parseFromString(value, 'application/xml')
  if (document.querySelector('parsererror')) throw new Error('The selected file is not valid XML.')
  return document
}

function decodeDrawioBase64(value: string) {
  const compact = value.replace(/\s+/g, '')
  if (!compact || compact.length % 4 === 1 || !/^[A-Za-z0-9+/]*={0,2}$/.test(compact)) {
    throw new Error('The compressed draw.io diagram is not valid base64 data.')
  }
  let binary = ''
  try { binary = atob(compact) } catch { throw new Error('The compressed draw.io diagram is not valid base64 data.') }
  const compressed = new Uint8Array(binary.length)
  for (let index = 0; index < binary.length; index += 1) compressed[index] = binary.charCodeAt(index)
  const chunks: Uint8Array[] = []
  let expandedBytes = 0
  const inflator = new Inflate((chunk) => {
    expandedBytes += chunk.byteLength
    if (expandedBytes > FILE_LIMITS.drawioBytes) throw new Error('Expanded draw.io content must be 10 MB or smaller.')
    chunks.push(chunk)
  })
  try {
    for (let offset = 0; offset < compressed.length; offset += 1024) {
      inflator.push(compressed.subarray(offset, Math.min(offset + 1024, compressed.length)), offset + 1024 >= compressed.length)
    }
  } catch (error) {
    if ((error as Error).message.startsWith('Expanded draw.io content')) throw error
    throw new Error('The compressed draw.io diagram could not be decompressed.')
  }
  const expanded = new Uint8Array(expandedBytes)
  let offset = 0
  for (const chunk of chunks) { expanded.set(chunk, offset); offset += chunk.byteLength }
  try { return decodeURIComponent(strFromU8(expanded)) } catch { throw new Error('The compressed draw.io diagram contains invalid encoded XML.') }
}

function expandDrawioDocument(document: XMLDocument) {
  if (document.documentElement.localName !== 'mxfile') return document
  if (Array.from(document.querySelectorAll('*')).some((element) => element.localName === 'mxGraphModel')) return document
  const diagram = Array.from(document.documentElement.children).find((element) => element.localName === 'diagram')
  const body = diagram?.textContent?.trim() || ''
  if (!body) throw new Error('The draw.io file does not contain a diagram body.')
  const xml = body.startsWith('<') ? body : decodeDrawioBase64(body)
  assertSafeBpmnXmlText(xml)
  const expanded = parseXml(xml)
  if (expanded.documentElement.localName !== 'mxGraphModel') throw new Error('The draw.io diagram body must contain an mxGraphModel.')
  return expanded
}

interface Bounds { x: number; y: number; width: number; height: number }

export type BpmnImportIssueSeverity = 'adjustment' | 'warning'
export interface BpmnImportIssue {
  code: string
  severity: BpmnImportIssueSeverity
  title: string
  message: string
  count: number
  examples: string[]
}
export interface BpmnImportReport {
  processCount: number
  elementCount: number
  flowCount: number
  issues: BpmnImportIssue[]
}
interface RawImportIssue extends Omit<BpmnImportIssue, 'count' | 'examples'> { example?: string }

function coalesceIssues(issues: RawImportIssue[]): BpmnImportIssue[] {
  const grouped = new Map<string, BpmnImportIssue>()
  for (const issue of issues) {
    const key = `${issue.severity}:${issue.code}:${issue.title}:${issue.message}`
    const current = grouped.get(key)
    if (current) {
      current.count += 1
      if (issue.example && current.examples.length < 4 && !current.examples.includes(issue.example)) current.examples.push(issue.example)
    } else {
      const { example, ...base } = issue
      grouped.set(key, { ...base, count: 1, examples: example ? [example] : [] })
    }
  }
  return [...grouped.values()]
}

const DRAWIO_BPMN_TYPES = new Set<BpmnNodeKind>([
  'bpmnContainer', 'bpmnPool', 'bpmnLane', 'bpmnTask', 'bpmnStartEvent', 'bpmnIntermediateEvent',
  'bpmnEndEvent', 'bpmnGateway', 'bpmnDataObject', 'bpmnDataInput', 'bpmnDataOutput', 'bpmnAnnotation',
])

function drawioLabel(cell: Element, fallback: string) {
  const value = cell.getAttribute('value') || ''
  if (!value) return fallback
  return new DOMParser().parseFromString(value, 'text/html').body.textContent?.trim() || fallback
}

function drawioNodeType(cell: Element): BpmnNodeKind | null {
  const explicit = cell.getAttribute('data-node-type') || cell.getAttribute('data-bpmn-node-type') || ''
  if (DRAWIO_BPMN_TYPES.has(explicit as BpmnNodeKind)) return explicit as BpmnNodeKind
  const style = (cell.getAttribute('style') || '').toLowerCase()
  const label = drawioLabel(cell, '').toLowerCase()
  if (style.includes('swimlane') && (label.includes('lane') || style.includes('horizontal=0'))) return 'bpmnLane'
  if (style.includes('swimlane') || label.includes('pool')) return 'bpmnPool'
  if (style.includes('gateway') || style.includes('rhombus') || style.includes('diamond')) return 'bpmnGateway'
  if (style.includes('startevent') || label.includes('start event') || style.includes('event;eventtype=start')) return 'bpmnStartEvent'
  if (style.includes('endevent') || label.includes('end event') || style.includes('event;eventtype=end')) return 'bpmnEndEvent'
  if (style.includes('intermediate') || style.includes('event') || style.includes('ellipse')) return 'bpmnIntermediateEvent'
  if (style.includes('bpmntransfertype=input') || label.includes('data input')) return 'bpmnDataInput'
  if (style.includes('bpmntransfertype=output') || label.includes('data output')) return 'bpmnDataOutput'
  if (style.includes('dataobject') || style.includes('document') || label.includes('data object')) return 'bpmnDataObject'
  if (style.includes('annotation') || style.includes('text')) return 'bpmnAnnotation'
  if (style.includes('bpmn') || style.includes('rounded') || cell.hasAttribute('value')) return 'bpmnTask'
  return null
}

function drawioLaneActorBinding(cell: Element): Record<string, unknown> | null {
  const serialized = cell.getAttribute('data-costruct-lane-actor-binding')
  if (!serialized) return null
  try {
    const value = JSON.parse(serialized)
    return value && typeof value === 'object' && !Array.isArray(value) && value.schema_version === 1 ? value : null
  } catch {
    return null
  }
}

function parseDrawioXml(document: XMLDocument, options: {
  board: BoardDocument
  centerX: number
  centerY: number
  layerIndex?: number
}) {
  const rawIssues: RawImportIssue[] = []
  const graph = document.documentElement.localName === 'mxGraphModel'
    ? document.documentElement
    : Array.from(document.querySelectorAll('*')).find((element) => element.localName === 'mxGraphModel')
  if (!graph) throw new Error('The draw.io file must contain an mxGraphModel.')
  const cells = Array.from(graph.querySelectorAll('*')).filter((element) => element.localName === 'mxCell')
  const vertexCells = cells.filter((cell) => cell.getAttribute('vertex') === '1' && !['0', '1'].includes(cell.id))
  const edgeCells = cells.filter((cell) => cell.getAttribute('edge') === '1' && !['0', '1'].includes(cell.id))
  if (!vertexCells.length) throw new Error('The draw.io file does not contain any importable diagram nodes.')
  const cellsById = new Map(vertexCells.filter((cell) => cell.id).map((cell) => [cell.id, cell]))
  const positionCache = new Map<string, { x: number; y: number }>()
  let missingGeometry = false
  const absolutePosition = (cell: Element, seen = new Set<string>()): { x: number; y: number } => {
    const cached = positionCache.get(cell.id)
    if (cached) return cached
    if (seen.has(cell.id)) return { x: 0, y: 0 }
    seen.add(cell.id)
    const geometry = children(cell, 'mxGeometry')[0]
    if (!geometry) missingGeometry = true
    const local = { x: number(geometry?.getAttribute('x') || null, 0), y: number(geometry?.getAttribute('y') || null, 0) }
    const parent = cellsById.get(cell.getAttribute('parent') || '')
    const parentPosition = parent ? absolutePosition(parent, seen) : { x: 0, y: 0 }
    const result = { x: parentPosition.x + local.x, y: parentPosition.y + local.y }
    positionCache.set(cell.id, result)
    return result
  }
  const descriptors = vertexCells.map((cell) => {
    const kind = drawioNodeType(cell)
    if (!kind) rawIssues.push({
      code: 'unsupported_drawio_shape', severity: 'warning', title: 'Unsupported draw.io shapes were skipped',
      message: 'Only BPMN-like draw.io shapes are imported into a process map.', example: drawioLabel(cell, cell.id || 'shape'),
    })
    const geometry = children(cell, 'mxGeometry')[0]
    const size = kind ? bpmnNodeSize(kind) : { width: 120, height: 70 }
    return {
      cell, kind, position: absolutePosition(cell),
      width: number(geometry?.getAttribute('width') || null, size.width),
      height: number(geometry?.getAttribute('height') || null, size.height),
    }
  }).filter((item): item is typeof item & { kind: BpmnNodeKind } => Boolean(item.kind))
  if (!descriptors.length) throw new Error('The draw.io file does not contain BPMN-like shapes.')
  const explicitProcess = descriptors.find((item) => item.kind === 'bpmnContainer')
  const content = descriptors.filter((item) => item !== explicitProcess && item.kind !== 'bpmnContainer')
  if (!content.length) throw new Error('The draw.io file does not contain BPMN process elements.')
  const minX = Math.min(...content.map((item) => item.position.x))
  const minY = Math.min(...content.map((item) => item.position.y))
  const maxX = Math.max(...content.map((item) => item.position.x + item.width))
  const maxY = Math.max(...content.map((item) => item.position.y + item.height))
  const sourceX = explicitProcess?.position.x ?? minX - 24
  const sourceY = explicitProcess?.position.y ?? minY - 48
  const processWidth = Math.max(BPMN_PROCESS_DEFAULT_WIDTH, explicitProcess?.width || maxX - minX + 48)
  const processHeight = Math.max(BPMN_PROCESS_DEFAULT_HEIGHT, explicitProcess?.height || maxY - minY + 72)
  const processX = options.centerX - processWidth / 2
  const processY = options.centerY - processHeight / 2
  const dx = processX - sourceX
  const dy = processY - sourceY
  const process = makeBpmnNode({
    id: crypto.randomUUID(), boardId: options.board.id, kind: 'bpmnContainer',
    label: explicitProcess ? drawioLabel(explicitProcess.cell, 'Imported BPMN Process') : 'Imported BPMN Process',
    x: processX, y: processY, sortOrder: options.board.order.length, layerIndex: options.layerIndex || 0,
    payload: { bpmn_imported: true, bpmn_source_id: explicitProcess?.cell.id || null, drawio_style: explicitProcess?.cell.getAttribute('style') || '' },
  })
  process.width = processWidth
  process.height = processHeight
  const nodeIdBySource = new Map<string, ID>()
  if (explicitProcess?.cell.id) nodeIdBySource.set(explicitProcess.cell.id, process.id)
  for (const item of content) if (item.cell.id) nodeIdBySource.set(item.cell.id, crypto.randomUUID())
  const importedNodes: CanvasNode[] = [process]
  let sortOrder = options.board.order.length + 1
  for (const item of content) {
    const parentId = nodeIdBySource.get(item.cell.getAttribute('parent') || '') || process.id
    const actorBinding = item.kind === 'bpmnLane' ? drawioLaneActorBinding(item.cell) : null
    const node = makeBpmnNode({
      id: nodeIdBySource.get(item.cell.id), boardId: options.board.id, kind: item.kind,
      label: drawioLabel(item.cell, item.kind.replace('bpmn', '')), x: item.position.x + dx, y: item.position.y + dy,
      parentId, processId: process.id, sortOrder: sortOrder++, layerIndex: options.layerIndex || 0,
      payload: { bpmn_source_id: item.cell.id, drawio_style: item.cell.getAttribute('style') || '', ...(actorBinding ? { bpmn_actor_binding: actorBinding } : {}) },
    })
    if (item.kind === 'bpmnLane') node.source_model_object_id = item.cell.getAttribute('data-costruct-source-model-object-id') || null
    node.width = item.width
    node.height = item.height
    importedNodes.push(node)
  }
  const importedIds = new Set(content.map((item) => item.cell.id))
  const importedEdges: CanvasEdge[] = []
  for (const cell of edgeCells) {
    const sourceRaw = cell.getAttribute('source') || ''
    const targetRaw = cell.getAttribute('target') || ''
    const sourceId = nodeIdBySource.get(sourceRaw)
    const targetId = nodeIdBySource.get(targetRaw)
    if (!sourceId || !targetId || !importedIds.has(sourceRaw) || !importedIds.has(targetRaw)) {
      rawIssues.push({
        code: 'drawio_edge_endpoint_skipped', severity: 'warning', title: 'Flows with missing endpoints were skipped',
        message: 'A draw.io connector referenced a shape that was missing or unsupported.', example: drawioLabel(cell, cell.id || 'connector'),
      })
      continue
    }
    const geometry = children(cell, 'mxGeometry')[0]
    const requestedFlowKind = cell.getAttribute('data-bpmn-flow-kind')
    const flowKind: BpmnFlowKind = isBpmnFlowKind(requestedFlowKind) ? requestedFlowKind : 'sequence'
    const associationDirection = bpmnAssociationDirection(cell.getAttribute('data-bpmn-association-direction'))
    const notation = resolveBpmnFlowNotation(flowKind, associationDirection)
    const waypoints = geometry ? descendants(geometry, 'mxPoint').map((point) => ({
      x: number(point.getAttribute('x'), 0) + dx,
      y: number(point.getAttribute('y'), 0) + dy,
    })) : []
    importedEdges.push({
      id: crypto.randomUUID(), board_id: options.board.id, source_node_id: sourceId, target_node_id: targetId,
      source: { port: 'right' }, target: { port: 'left' }, waypoints, routing: 'smoothstep',
      style: {
        bpmnFlow: true, bpmnFlowKind: flowKind, stroke: '#e9e3d6',
        ...bpmnCanvasLineStyle(flowKind),
        ...(flowKind === 'association' ? { bpmnAssociationDirection: associationDirection } : {}),
        bpmn_source_id: cell.id, drawio_style: cell.getAttribute('style') || '',
      },
      label: drawioLabel(cell, ''), directed: notation.targetMarker !== 'none', rewirable: true, sort_order: sortOrder++, revision: 0,
    })
  }
  if (missingGeometry) rawIssues.push({
    code: 'missing_drawio_geometry', severity: 'adjustment', title: 'Missing draw.io positions were generated',
    message: 'Shapes without mxGeometry coordinates were placed using BPMN automatic layout.',
  })
  if (missingGeometry) {
    const temporaryBoard: BoardDocument = {
      id: options.board.id, name: options.board.name, revision: options.board.revision, camera: options.board.camera, layers: options.board.layers,
      nodes: Object.fromEntries(importedNodes.map((node) => [node.id, node])), edges: Object.fromEntries(importedEdges.map((edge) => [edge.id, edge])),
      order: [...importedNodes.map((node) => node.id), ...importedEdges.map((edge) => edge.id)],
    }
    const layout = calculateBpmnAutoLayout(temporaryBoard, process.id)
    if (layout) for (const [id, patch] of layout.patches) Object.assign(temporaryBoard.nodes[id], patch)
  }
  return {
    process, nodes: importedNodes, edges: importedEdges,
    report: { processCount: 1, elementCount: content.length, flowCount: importedEdges.length, issues: coalesceIssues(rawIssues) } satisfies BpmnImportReport,
  }
}

function diagramBounds(document: XMLDocument) {
  const result = new Map<string, Bounds>()
  for (const shape of Array.from(document.querySelectorAll('*')).filter((element) => element.localName === 'BPMNShape')) {
    const bounds = children(shape, 'Bounds')[0]
    const semanticId = shape.getAttribute('bpmnElement')
    if (!bounds || !semanticId) continue
    result.set(semanticId, {
      x: number(bounds.getAttribute('x'), 0), y: number(bounds.getAttribute('y'), 0),
      width: number(bounds.getAttribute('width'), 1), height: number(bounds.getAttribute('height'), 1),
    })
  }
  return result
}

function importedPayload(element: Element, kind: BpmnNodeKind, addIssue: (issue: RawImportIssue) => void) {
  const payload: Record<string, unknown> = { bpmn_source_id: element.id }
  if (kind === 'bpmnTask') payload.bpmn_task_type = element.localName
  if (kind === 'bpmnGateway') payload.bpmn_gateway_type = element.localName === 'parallelGateway' ? 'parallel'
    : element.localName === 'inclusiveGateway' ? 'inclusive'
      : element.localName === 'eventBasedGateway' ? 'event_based' : 'exclusive'
  if (['bpmnStartEvent', 'bpmnIntermediateEvent', 'bpmnEndEvent'].includes(kind)) {
    const definition = Array.from(element.children).find((child) => EVENT_DEFINITION_BY_TAG[child.localName])
    if (definition) payload.bpmn_event_definition = EVENT_DEFINITION_BY_TAG[definition.localName]
  }
  const controlsElement = descendants(element, 'financialControls')[0]
  if (controlsElement?.textContent) {
    try {
      const controls = JSON.parse(controlsElement.textContent)
      if (Array.isArray(controls)) {
        const validControls = controls.filter((value) => value && typeof value === 'object' && !Array.isArray(value))
        if (validControls.length !== controls.length) addIssue({ code: 'invalid_control_entries', severity: 'warning', title: 'Invalid governance controls were skipped', message: 'Some governance-control records were not objects and could not be imported.', example: element.getAttribute('name') || element.id })
        payload[BPMN_CONTROLS_ATTR] = validControls.map((value, index) => {
        const imported = value as Partial<BpmnFinancialControl>
        return { ...makeBpmnControl(index), ...imported, assertions: Array.isArray(imported.assertions) ? imported.assertions.map(String) : [] }
      })
      } else addIssue({ code: 'invalid_controls_shape', severity: 'warning', title: 'Governance controls were ignored', message: 'A governance-control extension was present but did not contain a list.', example: element.getAttribute('name') || element.id })
    } catch {
      addIssue({ code: 'invalid_controls_json', severity: 'warning', title: 'Governance controls were ignored', message: 'A governance-control extension contained invalid data.', example: element.getAttribute('name') || element.id })
    }
  }
  // Definition-only exports also remain readable; the full control envelope takes precedence.
  for (const extension of descendants(element, 'controlDefinitions')) {
    try {
      const values: unknown = JSON.parse(extension.textContent || '')
      if (!Array.isArray(values)) throw new Error('Expected a list of control definitions.')
      for (const value of values) {
        const definition = importControlDefinition(JSON.stringify(value))
        if (extension.getAttribute('contract') !== definition.contract) throw new Error('Control definition contract does not match its extension.')
        const controls = (payload[BPMN_CONTROLS_ATTR] || []) as BpmnFinancialControl[]
        if (controls.some(control => control._costruct_control_definition?.controlKey === definition.controlKey && control._costruct_control_definition?.version === definition.version && control._costruct_control_definition?.contract === definition.contract)) continue
        payload[BPMN_CONTROLS_ATTR] = [...controls, { ...makeBpmnControl(controls.length), control_id: definition.controlKey,
          name: definition.contract === 'costruct.control-definition.v2' ? definition.name : '', description: definition.purpose,
          status: definition.publicationState === 'published' ? 'active' : 'draft', _costruct_control_definition: definition }]
      }
    } catch {
      addIssue({ code: 'invalid_control_definition', severity: 'warning', title: 'A control definition could not be imported', message: 'A control-definition extension contained invalid or unsupported data.', example: element.getAttribute('name') || element.id })
    }
  }
  // Keep instances readable even when an interchange strips the full control envelope.
  for (const extension of descendants(element, 'controlInstances')) {
    try {
      if (extension.getAttribute('contract') !== CONTROL_INSTANCE_CONTRACT) throw new Error('Unsupported control-instance contract.')
      const groups: unknown = JSON.parse(extension.textContent || '')
      if (!Array.isArray(groups)) throw new Error('Expected a list of control-instance groups.')
      for (const rawGroup of groups) {
        if (!rawGroup || typeof rawGroup !== 'object' || Array.isArray(rawGroup)) throw new Error('Invalid control-instance group.')
        const group = rawGroup as { controlKey?: unknown; instances?: unknown }
        if (typeof group.controlKey !== 'string' || !Array.isArray(group.instances)) throw new Error('Invalid control-instance group.')
        const controls = (payload[BPMN_CONTROLS_ATTR] || []) as BpmnFinancialControl[]
        const index = controls.findIndex((control) => control._costruct_control_definition?.controlKey === group.controlKey || control.control_id === group.controlKey)
        if (index < 0) continue
        const combined: BpmnControlInstance[] = []
        for (const value of [...(controls[index].control_instances || []), ...group.instances]) {
          const instance = importControlInstance(JSON.stringify(value))
          if (instance.controlKey !== group.controlKey) throw new Error('Control instance is attached to the wrong control.')
          if (combined.some((candidate) => candidate.id === instance.id)) continue
          validateControlInstance(instance, combined)
          combined.push(instance)
        }
        controls[index] = { ...controls[index], control_instances: combined }
        payload[BPMN_CONTROLS_ATTR] = controls
      }
    } catch {
      addIssue({ code: 'invalid_control_instances', severity: 'warning', title: 'Control instances could not be imported', message: 'A control-instance extension contained invalid or unsupported data.', example: element.getAttribute('name') || element.id })
    }
  }
  return payload
}

/**
 * @deprecated Standard BPMN import is server-owned. Keep this parser only for
 * historical tests and the explicitly labelled Draw.io visual adapter.
 */
export function parseBpmnXml(xml: string, options: {
  board: BoardDocument
  centerX: number
  centerY: number
  layerIndex?: number
}) {
  const rawIssues: RawImportIssue[] = []
  const addIssue = (issue: RawImportIssue) => rawIssues.push(issue)
  const document = expandDrawioDocument(parseXml(xml))
  if (['mxfile', 'mxGraphModel'].includes(document.documentElement.localName)) return parseDrawioXml(document, options)
  const processElements = Array.from(document.querySelectorAll('*')).filter((element) => element.localName === 'process')
  if (!processElements.length) throw new Error('No BPMN process was found in the selected file.')
  if (processElements.length > 1) addIssue({
    code: 'multiple_processes', severity: 'adjustment', title: 'Multiple processes were combined',
    message: 'The imported processes were placed together inside one process-map frame; participant pools were retained where defined.',
  })
  const shapes = diagramBounds(document)
  const collaboration = Array.from(document.querySelectorAll('*')).find((element) => element.localName === 'collaboration')
  const participants = collaboration ? children(collaboration, 'participant') : []
  const costructDocument = document.documentElement.getAttribute('targetNamespace') === 'https://costruct.app/bpmn'
  const rootParticipant = costructDocument ? participants[0] : participants.length === 1 ? participants[0] : undefined
  const rootProcessRef = rootParticipant?.getAttribute('processRef')
  const poolParticipants = rootParticipant ? participants.slice(1) : participants
  const allBounds = [...shapes.values()]
  const sourceBounds = rootParticipant ? shapes.get(rootParticipant.id) : undefined
  const unionSource = allBounds.length ? {
    x: Math.min(...allBounds.map((bounds) => bounds.x)),
    y: Math.min(...allBounds.map((bounds) => bounds.y)),
    width: Math.max(...allBounds.map((bounds) => bounds.x + bounds.width)) - Math.min(...allBounds.map((bounds) => bounds.x)),
    height: Math.max(...allBounds.map((bounds) => bounds.y + bounds.height)) - Math.min(...allBounds.map((bounds) => bounds.y)),
  } : undefined
  const original = sourceBounds || unionSource || { x: 0, y: 0, width: BPMN_PROCESS_DEFAULT_WIDTH, height: BPMN_PROCESS_DEFAULT_HEIGHT }
  const processWidth = Math.max(BPMN_PROCESS_DEFAULT_WIDTH, original.width + (sourceBounds ? 0 : 48))
  const processHeight = Math.max(BPMN_PROCESS_DEFAULT_HEIGHT, original.height + (sourceBounds ? 0 : 72))
  const processX = options.centerX - processWidth / 2
  const processY = options.centerY - processHeight / 2
  const dx = processX - original.x + (sourceBounds ? 0 : 24)
  const dy = processY - original.y + (sourceBounds ? 0 : 48)
  const processId = crypto.randomUUID()
  const rootProcess = processElements.find((element) => element.id === rootProcessRef) || processElements[0]
  const label = rootProcess?.getAttribute('name') || 'Imported BPMN Process'
  const primaryParticipantName = rootParticipant?.getAttribute('name')?.trim() || ''
  const process = makeBpmnNode({
    id: processId, boardId: options.board.id, kind: 'bpmnContainer', label,
    x: processX, y: processY, sortOrder: options.board.order.length, layerIndex: options.layerIndex || 0,
    payload: primaryParticipantName ? { bpmn_participant_name: primaryParticipantName } : {},
  })
  process.width = processWidth
  process.height = processHeight
  process.payload.bpmn_imported = true

  const importedNodes: CanvasNode[] = [process]
  const importedEdges: CanvasEdge[] = []
  const nodeIdBySource = new Map<string, ID>()
  const poolIdByProcess = new Map<string, ID>()
  const laneIdByMember = new Map<string, ID>()
  let sortOrder = options.board.order.length + 1
  let missingDiagramBounds = false

  for (const [participantIndex, participant] of poolParticipants.entries()) {
    const bounds = shapes.get(participant.id)
    if (!bounds) {
      missingDiagramBounds = true
      addIssue({ code: 'missing_di', severity: 'adjustment', title: 'Missing diagram positions were generated', message: 'BPMN elements without BPMN DI coordinates were placed using automatic layout.', example: participant.getAttribute('name') || participant.id || `Participant ${participantIndex + 1}` })
    }
    const pool = makeBpmnNode({
      boardId: options.board.id, kind: 'bpmnPool', label: participant.getAttribute('name') || 'Pool',
      x: (bounds?.x ?? original.x + 24) + dx, y: (bounds?.y ?? original.y + 48 + participantIndex * 280) + dy,
      parentId: process.id, processId: process.id, sortOrder: sortOrder++, layerIndex: options.layerIndex || 0,
      payload: { bpmn_source_id: participant.id },
    })
    if (bounds) { pool.width = bounds.width; pool.height = bounds.height }
    importedNodes.push(pool)
    const referencedProcess = participant.getAttribute('processRef')
    if (referencedProcess && !(costructDocument && referencedProcess === rootProcessRef) && !poolIdByProcess.has(referencedProcess)) poolIdByProcess.set(referencedProcess, pool.id)
  }

  for (const processElement of processElements) {
    const processParentId = poolIdByProcess.get(processElement.id) || process.id
    for (const laneElement of descendants(processElement, 'lane')) {
      const bounds = shapes.get(laneElement.id)
      if (!bounds) {
        missingDiagramBounds = true
        addIssue({ code: 'missing_di', severity: 'adjustment', title: 'Missing diagram positions were generated', message: 'BPMN elements without BPMN DI coordinates were placed using automatic layout.', example: laneElement.getAttribute('name') || laneElement.id || 'Lane' })
      }
      const parent = importedNodes.find((node) => node.id === processParentId) || process
      const lane = makeBpmnNode({
        boardId: options.board.id, kind: 'bpmnLane', label: laneElement.getAttribute('name') || 'Lane',
        x: (bounds?.x ?? parent.x + 16) + (bounds ? dx : 0), y: (bounds?.y ?? parent.y + 48) + (bounds ? dy : 0),
        parentId: parent.id, processId: process.id, sortOrder: sortOrder++, layerIndex: options.layerIndex || 0,
        payload: { bpmn_source_id: laneElement.id },
      })
      if (bounds) { lane.width = bounds.width; lane.height = bounds.height }
      importedNodes.push(lane)
      for (const member of descendants(laneElement, 'flowNodeRef')) if (member.textContent?.trim()) laneIdByMember.set(member.textContent.trim(), lane.id)
    }

    for (const element of children(processElement)) {
      const kind = NODE_TYPE_BY_TAG[element.localName]
      if (!kind) {
        if (!['laneSet', 'sequenceFlow', 'extensionElements'].includes(element.localName)) addIssue({ code: `unsupported_${element.localName}`, severity: 'warning', title: 'Unsupported BPMN elements were skipped', message: `The importer does not currently display ${element.localName} elements.`, example: element.getAttribute('name') || element.id || element.localName })
        continue
      }
      if (!element.id) {
        addIssue({ code: 'missing_element_id', severity: 'warning', title: 'Elements without identifiers were skipped', message: 'BPMN elements require an id so flows and lanes can reference them.', example: element.getAttribute('name') || element.localName })
        continue
      }
      const bounds = shapes.get(element.id)
      if (!bounds) {
        missingDiagramBounds = true
        addIssue({ code: 'missing_di', severity: 'adjustment', title: 'Missing diagram positions were generated', message: 'BPMN elements without BPMN DI coordinates were placed using automatic layout.', example: element.getAttribute('name') || element.id })
      }
      const size = bpmnNodeSize(kind)
      const laneId = laneIdByMember.get(element.id)
      const parentId = laneId || processParentId
      const parent = importedNodes.find((node) => node.id === parentId) || process
      const node = makeBpmnNode({
        boardId: options.board.id, kind,
        label: element.localName === 'textAnnotation' ? descendants(element, 'text')[0]?.textContent || 'Annotation' : element.getAttribute('name') || kind.replace('bpmn', ''),
        x: (bounds?.x ?? parent.x + 100) + (bounds ? dx : 0), y: (bounds?.y ?? parent.y + 64) + (bounds ? dy : 0),
        parentId, processId: process.id, laneId: laneId || null, sortOrder: sortOrder++,
        layerIndex: options.layerIndex || 0, payload: importedPayload(element, kind, addIssue),
      })
      node.width = bounds?.width || size.width
      node.height = bounds?.height || size.height
      importedNodes.push(node)
      nodeIdBySource.set(element.id, node.id)
    }
  }

  const appendFlow = (flow: Element, kind: 'sequence' | 'message') => {
    const sourceId = nodeIdBySource.get(flow.getAttribute('sourceRef') || '')
    const targetId = nodeIdBySource.get(flow.getAttribute('targetRef') || '')
    if (!sourceId || !targetId) {
      addIssue({ code: 'missing_flow_endpoint', severity: 'warning', title: 'Flows with missing endpoints were skipped', message: 'A flow referenced an element that was missing or unsupported.', example: flow.getAttribute('name') || flow.id || kind })
      return
    }
    const edgeElement = Array.from(document.querySelectorAll('*')).find((element) => element.localName === 'BPMNEdge' && element.getAttribute('bpmnElement') === flow.id)
    const waypoints = edgeElement ? children(edgeElement, 'waypoint').map((point) => ({ x: number(point.getAttribute('x'), 0) + dx, y: number(point.getAttribute('y'), 0) + dy })) : []
    if (waypoints.length > 1) { waypoints.shift(); waypoints.pop() }
    importedEdges.push({
      id: crypto.randomUUID(), board_id: options.board.id, source_node_id: sourceId, target_node_id: targetId,
      source: { port: 'right' }, target: { port: 'left' }, waypoints, routing: 'smoothstep',
      style: {
        bpmnFlow: true, bpmnFlowKind: kind, stroke: '#e9e3d6', bpmn_source_id: flow.id,
        ...bpmnCanvasLineStyle(kind),
      },
      label: flow.getAttribute('name') || '', directed: true, rewirable: true, sort_order: sortOrder++, revision: 0,
    })
  }
  for (const processElement of processElements) for (const flow of children(processElement, 'sequenceFlow')) appendFlow(flow, 'sequence')
  if (collaboration) for (const flow of children(collaboration, 'messageFlow')) appendFlow(flow, 'message')
  if (missingDiagramBounds) {
    const temporaryBoard: BoardDocument = {
      id: options.board.id, name: options.board.name, revision: options.board.revision,
      camera: options.board.camera, layers: options.board.layers,
      nodes: Object.fromEntries(importedNodes.map((node) => [node.id, node])),
      edges: Object.fromEntries(importedEdges.map((edge) => [edge.id, edge])),
      order: [...importedNodes.map((node) => node.id), ...importedEdges.map((edge) => edge.id)],
    }
    const poolIds = nodeDescendants(temporaryBoard, process.id).filter((node) => node.node_type === 'bpmnPool').map((node) => node.id).reverse()
    for (const containerId of [...poolIds, process.id]) {
      const layout = calculateBpmnAutoLayout(temporaryBoard, containerId)
      if (!layout) continue
      for (const [id, patch] of layout.patches) Object.assign(temporaryBoard.nodes[id], patch)
    }
  }
  return {
    process,
    nodes: importedNodes,
    edges: importedEdges,
    report: {
      processCount: processElements.length,
      elementCount: Math.max(0, importedNodes.length - 1),
      flowCount: importedEdges.length,
      issues: coalesceIssues(rawIssues),
    } satisfies BpmnImportReport,
  }
}

export function parseDrawioVisualXml(xml: string, options: Parameters<typeof parseBpmnXml>[1]) {
  const document = parseXml(xml)
  if (!['mxfile', 'mxGraphModel'].includes(document.documentElement.localName)) {
    throw new Error('The legacy visual importer accepts Draw.io XML only.')
  }
  // Keep the full BPMN definition reader out of the workspace's Draw.io-only path.
  return parseDrawioXml(expandDrawioDocument(document), options)
}
