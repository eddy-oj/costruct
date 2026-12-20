import { describe, expect, it } from 'vitest'
import type { BoardDocument } from '../types'
import { BPMN_CONTROLS_ATTR, bpmnControls, makeBpmnControl, makeBpmnNode } from './bpmn'
import { buildBpmnXml } from './bpmnExport'
import { parseBpmnXml } from './bpmnImport'
import { makePurchaseApprovalDefinition } from './legacyControlDefinitions'
import { makeGenericControlDefinition } from './controlDefinitions'
import { makeControlInstance } from './controlInstances'

function fixture() {
  const board: BoardDocument = { id: 'board', name: 'Board', revision: 0, camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }, layers: [], nodes: {}, edges: {}, order: [] }
  const process = makeBpmnNode({ id: 'process', boardId: board.id, kind: 'bpmnContainer', label: 'Quality', x: 0, y: 0 })
  const task = makeBpmnNode({ id: 'task', boardId: board.id, kind: 'bpmnTask', label: 'Check', x: 100, y: 100, parentId: process.id, processId: process.id })
  const target = { processId: 'Process_1', elementId: 'Task_1' }
  const generic = makeGenericControlDefinition(target)
  generic.name = 'Quality threshold'
  generic.parameters[0] = { ...generic.parameters[0], name: 'Duration', value: '0.0000000000001', operator: 'lte', unitCode: 'HUR' }
  generic.publicationState = 'published'; generic.publishedAt = '2026-10-01T10:00:00.000Z'; generic.definitionDigest = `sha256:${'a'.repeat(64)}`
  const legacy = makePurchaseApprovalDefinition(target)
  legacy.nonOperationalExamples.values.legal_entity = 'Keep this scope'
  const instance = makeControlInstance(generic, '2026-10-01T10:00:00.000Z')
  instance.scope = { geographyMode: 'regions', regions: ['UK', 'Ireland'], client: 'Client A', engagement: null }
  instance.overrides = [{ parameterId: generic.parameters[0].id, value: '0.25', unitCode: 'HUR', currencyCode: null }]
  const controls = [{ ...makeBpmnControl(), name: 'Quality threshold', control_instances: [instance], _costruct_control_definition: generic }, { ...makeBpmnControl(1), name: 'Old definition', _costruct_control_definition: legacy }]
  task.payload[BPMN_CONTROLS_ATTR] = controls
  board.nodes = { [process.id]: process, [task.id]: task }; board.order = [process.id, task.id]
  return { board, process, controls }
}
const read = (xml: string, board: BoardDocument) => parseBpmnXml(xml, { board: { ...board, nodes: {}, edges: {}, order: [] }, centerX: 1000, centerY: 800 })

describe('versioned control serialization', () => {
  it('round trips mixed legacy and generic definitions with correctly labelled BPMN extensions', () => {
    const { board, process, controls } = fixture()
    const xml = buildBpmnXml(board, process.id)
    expect(xml).toContain('controlDefinitions contract="costruct.control-definition.v1"')
    expect(xml).toContain('controlDefinitions contract="costruct.control-definition.v2"')
    expect(xml).toContain('controlInstances contract="costruct.control-instance.v1"')
    const imported = read(xml, board)
    expect(bpmnControls(imported.nodes.find(node => node.node_type === 'bpmnTask'))).toEqual(controls)
  })
  it('reads definition-only extensions and keeps the configured precision and legacy data', () => {
    const { board, process, controls } = fixture()
    const document = new DOMParser().parseFromString(buildBpmnXml(board, process.id), 'application/xml')
    Array.from(document.querySelectorAll('*')).filter(element => element.localName === 'financialControls').forEach(element => element.remove())
    const imported = read(new XMLSerializer().serializeToString(document), board)
    const importedControls = bpmnControls(imported.nodes.find(node => node.node_type === 'bpmnTask'))
    expect(importedControls.map(control => control._costruct_control_definition)).toEqual(controls.map(control => control._costruct_control_definition))
    expect(importedControls.find(control => control._costruct_control_definition?.contract === 'costruct.control-definition.v2')?.control_instances).toEqual(controls[0].control_instances)
  })
})
