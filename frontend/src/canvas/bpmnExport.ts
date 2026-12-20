import type { BoardDocument, CanvasNode, ID } from '../types'
import { BPMN_EVENT_LABEL_WIDTH, bpmnControls, bpmnEventMarker, bpmnLaneForNode, bpmnParticipantBoundaryLabel, bpmnPoolForNode, bpmnProcessForNode, isBpmnFlow, isBpmnFlowNode, isBpmnNode, nodeDescendants } from './bpmn'
import { bpmnDrawioEdgeStyle, bpmnFlowKind } from './bpmnNotation'

const escapeXml = (value: unknown) => String(value ?? '')
  .replaceAll('&', '&amp;')
  .replaceAll('<', '&lt;')
  .replaceAll('>', '&gt;')
  .replaceAll('"', '&quot;')
  .replaceAll("'", '&apos;')

const xmlId = (prefix: string, id: ID) => `${prefix}_${String(id).replace(/[^A-Za-z0-9_.-]/g, '_')}`

function bpmnDrawioStyle(node: CanvasNode) {
  if (node.node_type === 'bpmnContainer') return 'swimlane;html=1;rounded=0;horizontal=1;startSize=34;'
  if (node.node_type === 'bpmnPool') return 'swimlane;html=1;rounded=0;horizontal=1;startSize=30;'
  if (node.node_type === 'bpmnLane') return 'swimlane;html=1;rounded=0;horizontal=0;startSize=26;'
  if (node.node_type === 'bpmnGateway') return 'rhombus;html=1;whiteSpace=wrap;'
  const externalEventLabel = `labelPosition=center;verticalLabelPosition=bottom;align=center;verticalAlign=top;spacingTop=8;whiteSpace=wrap;labelWidth=${BPMN_EVENT_LABEL_WIDTH};`
  const eventSymbol = bpmnEventMarker(node) === 'none' ? '' : `symbol=${bpmnEventMarker(node)};`
  if (node.node_type === 'bpmnStartEvent') return `ellipse;html=1;aspect=fixed;bpmnShape=startEvent;${eventSymbol}${externalEventLabel}`
  if (node.node_type === 'bpmnBoundaryEvent') {
    const dashed = node.payload.bpmn_cancel_activity === false ? 'dashed=1;dashPattern=4 3;' : ''
    return `ellipse;html=1;aspect=fixed;bpmnShape=boundaryEvent;double=1;${dashed}${eventSymbol}${externalEventLabel}`
  }
  if (node.node_type === 'bpmnIntermediateEvent') return `ellipse;html=1;aspect=fixed;bpmnShape=intermediateEvent;double=1;${eventSymbol}${externalEventLabel}`
  if (node.node_type === 'bpmnEndEvent') return `ellipse;html=1;aspect=fixed;strokeWidth=3;bpmnShape=endEvent;${eventSymbol}${externalEventLabel}`
  if (node.node_type === 'bpmnDataObject') return 'shape=mxgraph.bpmn.data2;labelPosition=center;verticalLabelPosition=bottom;align=center;verticalAlign=top;size=15;html=1;bpmnTransferType=none;'
  if (node.node_type === 'bpmnDataInput') return 'shape=mxgraph.bpmn.data2;labelPosition=center;verticalLabelPosition=bottom;align=center;verticalAlign=top;size=15;html=1;bpmnTransferType=input;'
  if (node.node_type === 'bpmnDataOutput') return 'shape=mxgraph.bpmn.data2;labelPosition=center;verticalLabelPosition=bottom;align=center;verticalAlign=top;size=15;html=1;bpmnTransferType=output;'
  if (node.node_type === 'bpmnAnnotation') return 'shape=note;html=1;whiteSpace=wrap;'
  return 'rounded=1;html=1;whiteSpace=wrap;arcSize=12;bpmnShape=task;'
}

function bpmnTag(node: CanvasNode) {
  if (node.node_type === 'bpmnTask') {
    const taskType = String(node.payload.bpmn_task_type || 'task')
    const supported = new Set(['userTask', 'serviceTask', 'manualTask', 'scriptTask', 'businessRuleTask', 'sendTask', 'receiveTask'])
    return supported.has(taskType) ? taskType : 'task'
  }
  if (node.node_type === 'bpmnStartEvent') return 'startEvent'
  if (node.node_type === 'bpmnBoundaryEvent') return 'boundaryEvent'
  if (node.node_type === 'bpmnIntermediateEvent') return 'intermediateCatchEvent'
  if (node.node_type === 'bpmnEndEvent') return 'endEvent'
  if (node.node_type === 'bpmnGateway') {
    const gateway = String(node.payload.bpmn_gateway_type || 'exclusive')
    if (gateway === 'parallel') return 'parallelGateway'
    if (gateway === 'inclusive') return 'inclusiveGateway'
    if (gateway === 'event_based') return 'eventBasedGateway'
    return 'exclusiveGateway'
  }
  if (node.node_type === 'bpmnDataObject') return 'dataObjectReference'
  if (node.node_type === 'bpmnAnnotation') return 'textAnnotation'
  if (node.node_type === 'bpmnPool') return 'participant'
  return 'task'
}

function eventDefinition(node: CanvasNode) {
  const kind = String(node.payload.bpmn_event_definition || '')
  const supported: Record<string, string> = {
    message: 'messageEventDefinition', timer: 'timerEventDefinition', signal: 'signalEventDefinition',
    error: 'errorEventDefinition', escalation: 'escalationEventDefinition', conditional: 'conditionalEventDefinition',
    compensation: 'compensateEventDefinition', link: 'linkEventDefinition', terminate: 'terminateEventDefinition',
    cancel: 'cancelEventDefinition',
  }
  const tag = supported[kind]
  return tag ? `<bpmn:${tag} id="${xmlId('Definition', node.id)}" />` : ''
}

function financialControlExtension(node: CanvasNode) {
  const controls = bpmnControls(node)
  if (!controls.length) return ''
  const definitions = controls.map((control) => control._costruct_control_definition).filter(Boolean)
  const contracts = [...new Set(definitions.map(definition => definition!.contract))]
  const definitionXml = contracts.map(contract => `<costruct:controlDefinitions contract="${contract}">${escapeXml(JSON.stringify(definitions.filter(definition => definition!.contract === contract)))}</costruct:controlDefinitions>`).join('')
  const instanceGroups = controls.filter((control) => control.control_instances?.length).map((control) => ({ controlKey: control._costruct_control_definition?.controlKey || control.control_id, instances: control.control_instances }))
  const instanceXml = instanceGroups.length ? `<costruct:controlInstances contract="costruct.control-instance.v1">${escapeXml(JSON.stringify(instanceGroups))}</costruct:controlInstances>` : ''
  return `<bpmn:extensionElements><costruct:financialControls>${escapeXml(JSON.stringify(controls))}</costruct:financialControls>${definitionXml}${instanceXml}</bpmn:extensionElements>`
}

/** @deprecated Standard BPMN export is the server's stored canonical XML. */
export function buildBpmnXml(board: BoardDocument, processId: ID) {
  const process = board.nodes[processId]
  if (!process || process.node_type !== 'bpmnContainer') throw new Error('BPMN process map not found.')
  const descendants = nodeDescendants(board, process.id).filter(isBpmnNode)
  if (descendants.some((node) => node.node_type === 'bpmnDataInput' || node.node_type === 'bpmnDataOutput')) {
    throw new Error('Activity Data Inputs and Data Outputs must be exported from the stored canonical BPMN definition.')
  }
  const lanes = descendants.filter((node) => node.node_type === 'bpmnLane')
  const pools = descendants.filter((node) => node.node_type === 'bpmnPool')
  const elements = descendants.filter((node) => !['bpmnLane', 'bpmnPool'].includes(node.node_type))
  const nodeIds = new Set([process.id, ...descendants.map((node) => node.id)])
  const flows = Object.values(board.edges).filter((edge) => (
    isBpmnFlow(edge) && edge.source_node_id && edge.target_node_id
    && nodeIds.has(edge.source_node_id) && nodeIds.has(edge.target_node_id)
    && isBpmnFlowNode(board.nodes[edge.source_node_id]) && isBpmnFlowNode(board.nodes[edge.target_node_id])
  ))
  const processXmlId = xmlId('Process', process.id)
  const planeId = xmlId('Plane', process.id)
  const collaborationId = xmlId('Collaboration', process.id)
  const label = escapeXml(bpmnParticipantBoundaryLabel(process))
  const bucketId = (node: CanvasNode) => bpmnPoolForNode(board, node)?.id || process.id
  const processIdForBucket = (id: ID) => id === process.id ? processXmlId : xmlId('PoolProcess', id)
  const flowBucket = (edge: (typeof flows)[number]) => {
    if (edge.style.bpmnFlowKind === 'message') return null
    const sourceBucket = bucketId(board.nodes[edge.source_node_id!]!)
    const targetBucket = bucketId(board.nodes[edge.target_node_id!]!)
    return sourceBucket === targetBucket ? sourceBucket : null
  }

  const laneXml = (ownerId: ID) => {
    const ownedLanes = lanes.filter((lane) => bucketId(lane) === ownerId)
    return ownedLanes.length ? `    <bpmn:laneSet id="${xmlId('LaneSet', ownerId)}">
${ownedLanes.map((lane) => {
    const members = elements.filter((node) => isBpmnFlowNode(node) && bpmnLaneForNode(board, node)?.id === lane.id)
    return `      <bpmn:lane id="${xmlId('Lane', lane.id)}" name="${escapeXml(lane.label.text || 'Lane')}">${members.map((node) => `<bpmn:flowNodeRef>${xmlId('Node', node.id)}</bpmn:flowNodeRef>`).join('')}</bpmn:lane>`
  }).join('\n')}
    </bpmn:laneSet>` : ''
  }

  const elementXml = (node: CanvasNode) => {
    const tag = bpmnTag(node)
    const id = xmlId('Node', node.id)
    const name = escapeXml(node.label.text || '')
    if (tag === 'textAnnotation') return `    <bpmn:textAnnotation id="${id}"><bpmn:text>${name}</bpmn:text></bpmn:textAnnotation>`
    if (['startEvent', 'boundaryEvent', 'intermediateCatchEvent', 'endEvent'].includes(tag)) {
      const attachedKey = String(node.payload.bpmn_attached_to_key || '')
      const attachedNode = elements.find((candidate) => (
        candidate.id === node.parent_node_id
        || String(candidate.payload.bpmn_semantic_key || '') === attachedKey
      ))
      const boundaryAttributes = tag === 'boundaryEvent'
        ? ` attachedToRef="${xmlId('Node', attachedNode?.id || node.parent_node_id || attachedKey)}" cancelActivity="${node.payload.bpmn_cancel_activity !== false}"`
        : ''
      return `    <bpmn:${tag} id="${id}" name="${name}"${boundaryAttributes}>${eventDefinition(node)}</bpmn:${tag}>`
    }
    const extension = financialControlExtension(node)
    return extension ? `    <bpmn:${tag} id="${id}" name="${name}">${extension}</bpmn:${tag}>` : `    <bpmn:${tag} id="${id}" name="${name}" />`
  }
  const processXml = (ownerId: ID, ownerLabel: string) => {
    const ownedElements = elements.filter((node) => bucketId(node) === ownerId)
    const ownedFlows = flows.filter((edge) => flowBucket(edge) === ownerId)
    return `  <bpmn:process id="${processIdForBucket(ownerId)}" name="${escapeXml(ownerLabel)}" isExecutable="false">
${laneXml(ownerId)}
${ownedElements.map(elementXml).join('\n')}
${ownedFlows.map((edge) => `    <bpmn:sequenceFlow id="${xmlId('Flow', edge.id)}" name="${escapeXml(edge.label)}" sourceRef="${xmlId('Node', edge.source_node_id!)}" targetRef="${xmlId('Node', edge.target_node_id!)}" />`).join('\n')}
  </bpmn:process>`
  }
  const crossPoolFlows = flows.filter((edge) => flowBucket(edge) === null)
  const shapesXml = [process, ...descendants].map((node) => {
    const elementId = node.id === process.id ? xmlId('Participant', process.id)
      : xmlId(node.node_type === 'bpmnLane' ? 'Lane' : 'Node', node.id)
    return `      <bpmndi:BPMNShape id="${xmlId('Shape', node.id)}" bpmnElement="${elementId}"><dc:Bounds x="${node.x}" y="${node.y}" width="${node.width}" height="${node.height}" /></bpmndi:BPMNShape>`
  }).join('\n')
  const edgesXml = flows.map((edge) => {
    const source = board.nodes[edge.source_node_id!]
    const target = board.nodes[edge.target_node_id!]
    if (!source || !target) return ''
    const flowPrefix = flowBucket(edge) === null ? 'MessageFlow' : 'Flow'
    const points = [
      { x: source.x + source.width, y: source.y + source.height / 2 },
      ...edge.waypoints,
      { x: target.x, y: target.y + target.height / 2 },
    ]
    return `      <bpmndi:BPMNEdge id="${xmlId('Edge', edge.id)}" bpmnElement="${xmlId(flowPrefix, edge.id)}">${points.map((point) => `<di:waypoint x="${point.x}" y="${point.y}" />`).join('')}</bpmndi:BPMNEdge>`
  }).join('\n')

  return `<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" xmlns:di="http://www.omg.org/spec/DD/20100524/DI" xmlns:costruct="https://costruct.app/bpmn/extensions" id="${xmlId('Definitions', process.id)}" targetNamespace="https://costruct.app/bpmn">
  <bpmn:collaboration id="${collaborationId}">
    <bpmn:participant id="${xmlId('Participant', process.id)}" name="${label}" processRef="${processXmlId}" />
${pools.map((pool) => `    <bpmn:participant id="${xmlId('Node', pool.id)}" name="${escapeXml(pool.label.text || 'Pool')}" processRef="${processIdForBucket(pool.id)}" />`).join('\n')}
${crossPoolFlows.map((edge) => `    <bpmn:messageFlow id="${xmlId('MessageFlow', edge.id)}" name="${escapeXml(edge.label)}" sourceRef="${xmlId('Node', edge.source_node_id!)}" targetRef="${xmlId('Node', edge.target_node_id!)}" />`).join('\n')}
  </bpmn:collaboration>
${processXml(process.id, process.label.text || 'BPMN Process Map')}
${pools.map((pool) => processXml(pool.id, pool.label.text || 'Pool')).join('\n')}
  <bpmndi:BPMNDiagram id="${xmlId('Diagram', process.id)}"><bpmndi:BPMNPlane id="${planeId}" bpmnElement="${collaborationId}">
${shapesXml}
${edgesXml}
  </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</bpmn:definitions>`
}

export function buildBpmnDrawioXml(board: BoardDocument, processId: ID) {
  const process = bpmnProcessForNode(board, board.nodes[processId])
  if (!process) throw new Error('BPMN process map not found.')
  const nodes = [process, ...nodeDescendants(board, process.id).filter(isBpmnNode)]
  const ids = new Set(nodes.map((node) => node.id))
  const edges = Object.values(board.edges).filter((edge) => isBpmnFlow(edge)
    && edge.source_node_id && edge.target_node_id && ids.has(edge.source_node_id) && ids.has(edge.target_node_id))
  const cellId = (id: ID) => xmlId('Node', id)
  const nodeCells = nodes.map((node) => {
    const parent = node.parent_node_id && ids.has(node.parent_node_id) ? board.nodes[node.parent_node_id] : null
    const parentId = parent ? cellId(parent.id) : '1'
    const x = parent ? node.x - parent.x : node.x
    const y = parent ? node.y - parent.y : node.y
    const actorBinding = node.node_type === 'bpmnLane' && node.payload.bpmn_actor_binding && typeof node.payload.bpmn_actor_binding === 'object'
      ? ` data-costruct-lane-actor-binding="${escapeXml(JSON.stringify(node.payload.bpmn_actor_binding))}"`
      : ''
    const sourceModelObject = node.node_type === 'bpmnLane' && node.source_model_object_id
      ? ` data-costruct-source-model-object-id="${escapeXml(node.source_model_object_id)}"`
      : ''
    return `        <mxCell id="${cellId(node.id)}" value="${escapeXml(node.label.text || '')}" data-node-type="${node.node_type}"${actorBinding}${sourceModelObject} vertex="1" parent="${parentId}" style="${bpmnDrawioStyle(node)}"><mxGeometry x="${x}" y="${y}" width="${node.width}" height="${node.height}" as="geometry" /></mxCell>`
  }).join('\n')
  const edgeCells = edges.map((edge) => {
    const flowKind = bpmnFlowKind(edge) || 'sequence'
    const associationDirection = flowKind === 'association' ? String(edge.style.bpmnAssociationDirection || 'none') : ''
    return `        <mxCell id="${xmlId('Edge', edge.id)}" value="${escapeXml(edge.label)}" data-bpmn-flow-kind="${escapeXml(flowKind)}"${associationDirection ? ` data-bpmn-association-direction="${escapeXml(associationDirection)}"` : ''} edge="1" parent="1" source="${cellId(edge.source_node_id!)}" target="${cellId(edge.target_node_id!)}" style="${bpmnDrawioEdgeStyle(edge)}"><mxGeometry relative="1" as="geometry">${edge.waypoints.length ? `<Array as="points">${edge.waypoints.map((point) => `<mxPoint x="${point.x}" y="${point.y}" />`).join('')}</Array>` : ''}</mxGeometry></mxCell>`
  }).join('\n')
  return `<?xml version="1.0" encoding="UTF-8"?>
<mxfile host="Costruct2" version="1">
  <diagram id="${xmlId('Diagram', process.id)}" name="${escapeXml(process.label.text || 'BPMN Process')}">
    <mxGraphModel grid="1" gridSize="10" guides="1" connect="1" arrows="1" fold="1" page="1" pageScale="1">
      <root>
        <mxCell id="0" />
        <mxCell id="1" parent="0" />
${nodeCells}
${edgeCells}
      </root>
    </mxGraphModel>
  </diagram>
</mxfile>`
}

export function safeBpmnProcessName(process: CanvasNode) {
  return (process.label.text || 'process-map').trim().replace(/[^A-Za-z0-9_-]+/g, '-').replace(/^-|-$/g, '') || 'process-map'
}

/** @deprecated Use the canonical definition export endpoint and downloadCanonicalBpmnXml. */
export function downloadBpmnXml(board: BoardDocument, processId: ID) {
  const process = bpmnProcessForNode(board, board.nodes[processId])
  if (!process) throw new Error('BPMN process map not found.')
  const xml = buildBpmnXml(board, process.id)
  const blob = new Blob([xml], { type: 'application/xml;charset=utf-8' })
  const link = document.createElement('a')
  const name = safeBpmnProcessName(process)
  link.href = URL.createObjectURL(blob)
  link.download = `${name}.bpmn`
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

/**
 * Download XML returned by the canonical BPMN definition endpoint verbatim.
 * The visible BPMN export workflow uses this function; it must not rebuild
 * semantics or DI from the generic canvas projection.
 */
export function downloadCanonicalBpmnXml(blob: Blob, fileName: string) {
  const safeName = fileName.trim().replace(/[\\/:*?"<>|\u0000-\u001f]+/g, '-') || 'process.bpmn'
  const resolvedName = /\.bpmn$/i.test(safeName) ? safeName : `${safeName}.bpmn`
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = resolvedName
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

export function downloadBpmnDrawioXml(board: BoardDocument, processId: ID) {
  const process = bpmnProcessForNode(board, board.nodes[processId])
  if (!process) throw new Error('BPMN process map not found.')
  const xml = buildBpmnDrawioXml(board, process.id)
  const blob = new Blob([xml], { type: 'application/vnd.jgraph.mxfile;charset=utf-8' })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = `${safeBpmnProcessName(process)}.drawio`
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}
