import type { ControlParameterRule, GenericControlDefinitionRelease } from '../types'

export const CONTROL_DEFINITION_CONTRACT = 'costruct.control-definition.v2' as const
export const makeControlParameter = (): ControlParameterRule => ({ id: crypto.randomUUID(), name: '', valueType: 'number', operator: 'eq', value: '', unitCode: null, currencyCode: null })

export function makeGenericControlDefinition(input: { processId: string; processVersion?: string; elementId: string; controlId?: string }): GenericControlDefinitionRelease {
  return { contract: CONTROL_DEFINITION_CONTRACT, controlKey: `generic.control.c${(input.controlId || crypto.randomUUID()).replace(/[^a-zA-Z0-9-]/g, '').toLowerCase()}`, version: 1,
    bpmn: { processId: input.processId, processVersion: input.processVersion || '1.0.0', elementId: input.elementId }, controlType: 'parameter_rules', name: '', purpose: '', match: 'all', parameters: [makeControlParameter()], evidenceRequirements: [], ownershipRequirements: [], definitionDigest: null, publicationState: 'draft', publishedAt: null }
}
