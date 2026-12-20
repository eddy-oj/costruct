import type {
  BpmnControlInstance,
  ControlInstanceParameterOverride,
  ControlInstanceScope,
  ControlParameterRule,
  GenericControlDefinitionRelease,
} from '../types'
import { controlDefinitionErrors, validateControlDefinition } from './controlDefinitions'
import { CONTROL_DEFINITION_CONTRACT } from './controlDefinitionDefaults'

export const CONTROL_INSTANCE_CONTRACT = 'costruct.control-instance.v1' as const
export type ControlInstanceErrors = Record<string, string>

const datePattern = /^\d{4}-\d{2}-\d{2}$/

function validDate(value: string) {
  if (!datePattern.test(value) || value.startsWith('0000')) return false
  const date = new Date(`${value}T00:00:00Z`)
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value
}

function onlyKeys(value: object, allowed: string[], field: string) {
  const unknown = Object.keys(value).filter((key) => !allowed.includes(key))
  if (unknown.length) throw new Error(`${field} contains unsupported fields: ${unknown.join(', ')}`)
}

function normalize(value: string | null) {
  return value?.trim().toLocaleLowerCase() || null
}

export function normalizedScopeKey(scope: ControlInstanceScope): string {
  return JSON.stringify({
    geographyMode: scope.geographyMode,
    regions: scope.geographyMode === 'regions'
      ? [...new Set(scope.regions.map((region) => region.trim().toLocaleLowerCase()).filter(Boolean))].sort()
      : [],
    client: normalize(scope.client),
    engagement: normalize(scope.engagement),
  })
}

export function controlInstanceScopeSummary(scope: ControlInstanceScope): string {
  const parts: string[] = []
  if (scope.geographyMode === 'global') parts.push('Global')
  if (scope.geographyMode === 'regions') parts.push(scope.regions.join(', '))
  if (scope.client) parts.push(`Client: ${scope.client}`)
  if (scope.engagement) parts.push(`Engagement: ${scope.engagement}`)
  return parts.join(' · ') || 'Unscoped'
}

export function resolvedInstanceParameters(instance: BpmnControlInstance): ControlParameterRule[] {
  const overrides = new Map(instance.overrides.map((override) => [override.parameterId, override]))
  return instance.baseParameters.map((parameter) => {
    const override = overrides.get(parameter.id)
    return override ? {
      ...structuredClone(parameter),
      value: structuredClone(override.value),
      unitCode: override.unitCode,
      currencyCode: override.currencyCode,
    } : structuredClone(parameter)
  })
}

function definitionForParameters(instance: BpmnControlInstance, parameters: ControlParameterRule[]): GenericControlDefinitionRelease {
  return {
    contract: CONTROL_DEFINITION_CONTRACT,
    controlKey: instance.controlKey,
    version: instance.controlVersion,
    bpmn: { processId: 'Instance_Process', processVersion: '1.0.0', elementId: 'Instance_Element' },
    controlType: 'parameter_rules',
    name: 'Control instance',
    purpose: '',
    match: 'all',
    parameters,
    evidenceRequirements: [],
    ownershipRequirements: [],
    definitionDigest: null,
    publicationState: 'draft',
    publishedAt: null,
  }
}

export function controlInstanceErrors(instance: BpmnControlInstance, siblings: BpmnControlInstance[] = []): ControlInstanceErrors {
  const errors: ControlInstanceErrors = {}
  const regions = instance.scope.regions.map((region) => region.trim()).filter(Boolean)
  const normalizedRegions = regions.map((region) => region.toLocaleLowerCase())
  if (instance.scope.geographyMode === 'regions' && !regions.length) errors.regions = 'Add at least one region or choose Global.'
  if (instance.scope.geographyMode !== 'regions' && instance.scope.regions.length) errors.regions = 'Named regions are only available for Selected regions.'
  if (new Set(normalizedRegions).size !== normalizedRegions.length) errors.regions = 'Each region can only be added once.'
  if (instance.scope.geographyMode === 'none' && !normalize(instance.scope.client) && !normalize(instance.scope.engagement)) errors.scope = 'Add a geography, client, or engagement scope.'
  if (!instance.overrides.length) errors.overrides = 'Override at least one default parameter.'
  if (instance.effectiveFrom && !validDate(instance.effectiveFrom)) errors.effectiveFrom = 'Enter a valid effective-from date.'
  if (instance.effectiveTo && !validDate(instance.effectiveTo)) errors.effectiveTo = 'Enter a valid effective-to date.'
  if (instance.effectiveFrom && instance.effectiveTo && instance.effectiveFrom > instance.effectiveTo) errors.effectiveTo = 'Effective-to must be on or after effective-from.'
  if (siblings.some((candidate) => candidate.id !== instance.id && normalizedScopeKey(candidate.scope) === normalizedScopeKey(instance.scope))) errors.scope = 'Another instance already uses this exact scope.'

  const parameterIds = new Set(instance.baseParameters.map((parameter) => parameter.id))
  const overrideIds = new Set<string>()
  for (const override of instance.overrides) {
    if (!parameterIds.has(override.parameterId)) errors[`overrides.${override.parameterId}`] = 'This parameter is not present in the pinned control version.'
    if (overrideIds.has(override.parameterId)) errors[`overrides.${override.parameterId}`] = 'A parameter can only be overridden once.'
    overrideIds.add(override.parameterId)
  }
  try {
    const resolved = definitionForParameters(instance, resolvedInstanceParameters(instance))
    validateControlDefinition(resolved, true)
    const parameterErrors = controlDefinitionErrors(resolved)
    for (const [key, message] of Object.entries(parameterErrors)) if (key.startsWith('parameters.')) errors[key] = message
  } catch (error) {
    errors.parameters = error instanceof Error ? error.message : 'The instance parameters are invalid.'
  }
  return errors
}

export function makeControlInstance(definition: GenericControlDefinitionRelease, now = new Date().toISOString()): BpmnControlInstance {
  if (definition.publicationState !== 'published' || !definition.definitionDigest) throw new Error('Publish the default control before adding an instance.')
  return {
    contract: CONTROL_INSTANCE_CONTRACT,
    id: crypto.randomUUID(),
    revision: 1,
    controlKey: definition.controlKey,
    controlVersion: definition.version,
    definitionDigest: definition.definitionDigest,
    baseParameters: structuredClone(definition.parameters),
    scope: { geographyMode: 'none', regions: [], client: null, engagement: null },
    overrides: [],
    effectiveFrom: null,
    effectiveTo: null,
    createdAt: now,
    updatedAt: now,
  }
}

export function instanceNeedsUpdate(instance: BpmnControlInstance, definition: GenericControlDefinitionRelease): boolean {
  return definition.publicationState === 'published' && (
    instance.controlKey !== definition.controlKey
    || instance.controlVersion !== definition.version
    || instance.definitionDigest !== definition.definitionDigest
  )
}

export function incompatibleInstanceOverrides(instance: BpmnControlInstance, definition: GenericControlDefinitionRelease): ControlInstanceParameterOverride[] {
  const current = new Map(definition.parameters.map((parameter) => [parameter.id, parameter]))
  const previous = new Map(instance.baseParameters.map((parameter) => [parameter.id, parameter]))
  return instance.overrides.filter((override) => {
    const before = previous.get(override.parameterId)
    const after = current.get(override.parameterId)
    return !before || !after || before.valueType !== after.valueType
  })
}

export function rebaseControlInstance(instance: BpmnControlInstance, definition: GenericControlDefinitionRelease, now = new Date().toISOString()): BpmnControlInstance {
  if (definition.publicationState !== 'published' || !definition.definitionDigest) throw new Error('Instances can only be updated to a published control definition.')
  if (incompatibleInstanceOverrides(instance, definition).length) throw new Error('Remove incompatible overrides before updating this instance.')
  const currentIds = new Set(definition.parameters.map((parameter) => parameter.id))
  return {
    ...structuredClone(instance),
    revision: instance.revision + 1,
    controlKey: definition.controlKey,
    controlVersion: definition.version,
    definitionDigest: definition.definitionDigest,
    baseParameters: structuredClone(definition.parameters),
    overrides: instance.overrides.filter((override) => currentIds.has(override.parameterId)),
    updatedAt: now,
  }
}

export function validateControlInstance(instance: BpmnControlInstance, siblings: BpmnControlInstance[] = []): void {
  onlyKeys(instance, ['contract', 'id', 'revision', 'controlKey', 'controlVersion', 'definitionDigest', 'baseParameters', 'scope', 'overrides', 'effectiveFrom', 'effectiveTo', 'createdAt', 'updatedAt'], 'Control instance')
  if (instance.contract !== CONTROL_INSTANCE_CONTRACT) throw new Error('Unsupported control-instance contract.')
  if (typeof instance.id !== 'string' || !instance.id || !Number.isInteger(instance.revision) || instance.revision < 1) throw new Error('Invalid control-instance identity.')
  if (typeof instance.controlKey !== 'string' || !instance.controlKey || !Number.isInteger(instance.controlVersion) || instance.controlVersion < 1 || !/^sha256:[0-9a-f]{64}$/.test(instance.definitionDigest)) throw new Error('Invalid pinned control definition.')
  if (!Array.isArray(instance.baseParameters) || !Array.isArray(instance.overrides) || !instance.scope || typeof instance.scope !== 'object') throw new Error('Invalid control-instance fields.')
  onlyKeys(instance.scope, ['geographyMode', 'regions', 'client', 'engagement'], 'Control instance scope')
  if (!['none', 'regions', 'global'].includes(instance.scope.geographyMode) || !Array.isArray(instance.scope.regions) || !instance.scope.regions.every((region) => typeof region === 'string') || ![instance.scope.client, instance.scope.engagement].every((value) => value === null || typeof value === 'string')) throw new Error('Invalid control-instance scope.')
  if (![instance.effectiveFrom, instance.effectiveTo].every((value) => value === null || typeof value === 'string') || ![instance.createdAt, instance.updatedAt].every((value) => typeof value === 'string' && Number.isFinite(Date.parse(value)))) throw new Error('Invalid control-instance dates.')
  for (const override of instance.overrides) {
    onlyKeys(override, ['parameterId', 'value', 'unitCode', 'currencyCode'], 'Control instance override')
    if (typeof override.parameterId !== 'string' || !override.parameterId || !(override.value === null || typeof override.value === 'string' || typeof override.value === 'boolean' || (Array.isArray(override.value) && override.value.every((value) => typeof value === 'string'))) || ![override.unitCode, override.currencyCode].every((value) => value === null || typeof value === 'string')) throw new Error('Invalid control-instance override.')
  }
  const errors = controlInstanceErrors(instance, siblings)
  if (Object.keys(errors).length) throw new Error(Object.values(errors)[0])
}

function canonicalize(value: unknown): string {
  if (value === null || typeof value !== 'object') return JSON.stringify(value)
  if (Array.isArray(value)) return `[${value.map(canonicalize).join(',')}]`
  const record = value as Record<string, unknown>
  return `{${Object.keys(record).sort().map((key) => `${JSON.stringify(key)}:${canonicalize(record[key])}`).join(',')}}`
}

export function exportControlInstance(instance: BpmnControlInstance): string {
  validateControlInstance(instance)
  return `${canonicalize(instance)}\n`
}

export function importControlInstance(source: string): BpmnControlInstance {
  const instance = JSON.parse(source)
  if (!instance || typeof instance !== 'object' || Array.isArray(instance)) throw new Error('Control instance must be a JSON object.')
  validateControlInstance(instance)
  return structuredClone(instance)
}
