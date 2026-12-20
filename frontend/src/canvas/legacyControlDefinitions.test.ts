import { describe, expect, it } from 'vitest'
import {
  exportControlDefinition,
  importControlDefinition,
  makePurchaseApprovalDefinition,
  publishControlDefinition,
  simulatePurchaseApproval,
  validateControlDefinition,
  verifyControlDefinitionDigest,
} from './legacyControlDefinitions'

describe('typed control definitions', () => {
  it('declares every supported safe parameter kind without executable expressions', () => {
    const definition = makePurchaseApprovalDefinition({ processId: 'Process_1', elementId: 'Task_Approve' })
    expect(definition.parameterDefinitions.map((parameter) => parameter.type)).toEqual([
      'money', 'closed_list', 'closed_list', 'string', 'string', 'closed_list',
    ])
    expect(JSON.stringify(definition)).not.toMatch(/"(?:script|expression|executable)"\s*:/i)
    expect(() => validateControlDefinition(definition)).not.toThrow()
  })

  it('distinguishes both boundary operators and both below-threshold routes', () => {
    const atOrAbove = makePurchaseApprovalDefinition({ processId: 'Process_1', elementId: 'Gateway_1' })
    expect(simulatePurchaseApproval(atOrAbove, 9999)).toBe('straight_through')
    expect(simulatePurchaseApproval(atOrAbove, 10000)).toBe('client_approval')
    expect(simulatePurchaseApproval(atOrAbove, 10001)).toBe('client_approval')

    const above = structuredClone(atOrAbove)
    above.nonOperationalExamples.values.threshold_boundary = 'above'
    above.nonOperationalExamples.values.below_threshold_route = 'msp_approval'
    expect(simulatePurchaseApproval(above, 9999)).toBe('msp_approval')
    expect(simulatePurchaseApproval(above, 10000)).toBe('msp_approval')
    expect(simulatePurchaseApproval(above, 10001)).toBe('client_approval')
  })

  it('publishes an immutable deterministic release and round-trips its versioned JSON contract', async () => {
    const draft = makePurchaseApprovalDefinition({ processId: 'Process_1', elementId: 'Task_Approve' })
    const first = await publishControlDefinition(draft, '2026-09-08T10:00:00.000Z')
    const second = await publishControlDefinition(draft, '2027-01-01T00:00:00.000Z')
    expect(first.definitionDigest).toBe(second.definitionDigest)
    expect(first.definitionDigest).toMatch(/^sha256:[0-9a-f]{64}$/)
    expect(Object.isFrozen(first)).toBe(true)
    expect(Object.isFrozen(first.parameterDefinitions)).toBe(true)
    expect(importControlDefinition(exportControlDefinition(first))).toEqual(first)
    expect(await verifyControlDefinitionDigest(first)).toBe(true)
    const tampered = structuredClone(first)
    tampered.purpose = 'Changed after publication'
    expect(await verifyControlDefinitionDigest(tampered)).toBe(false)
  })

  it('rejects open or tampered contracts', () => {
    const definition = makePurchaseApprovalDefinition({ processId: 'Process_1', elementId: 'Task_Approve' })
    Object.assign(definition, { arbitraryExpression: 'run()' })
    expect(() => validateControlDefinition(definition)).toThrow(/Unsupported control-definition fields/)
  })
})
