import type { BpmnFinancialControl, ControlDefinitionRelease, ControlParameterRule, ControlRuleOperator, ControlValueType, GenericControlDefinitionRelease } from '../types'
import { validateControlDefinition as validateLegacy } from './legacyControlDefinitions'
import codes from './data/controlCodes.json'
import { CONTROL_DEFINITION_CONTRACT, makeGenericControlDefinition } from './controlDefinitionDefaults'
export { CONTROL_DEFINITION_CONTRACT, makeControlParameter, makeGenericControlDefinition } from './controlDefinitionDefaults'

const unitCodes = /* @__PURE__ */ new Set(codes.units)
const currencyCodes = /* @__PURE__ */ new Set(codes.currencies)
export const CONTROL_OPERATORS: Record<ControlRuleOperator, string> = { lt: '<', gt: '>', eq: '=', ne: '<>', lte: '≤', gte: '≥', in: 'In list', not_in: 'Not in list' }
export const operatorsFor = (type: ControlValueType): ControlRuleOperator[] => type === 'list' ? ['in', 'not_in'] : type === 'number' || type === 'date' ? ['lt', 'gt', 'eq', 'ne', 'lte', 'gte'] : ['eq', 'ne']
/** An editor projection only: callers explicitly save it or create a new version. */
export function editableControlDefinition(control: BpmnFinancialControl, target: { processId: string; processVersion?: string; elementId: string }): GenericControlDefinitionRelease {
  const original = control._costruct_control_definition
  if (original?.contract === CONTROL_DEFINITION_CONTRACT) return structuredClone(original)
  const next = makeGenericControlDefinition({ ...target, controlId: control.id })
  next.name = control.name
  next.purpose = control.description
  if (!original) return next
  const values = original.nonOperationalExamples.values
  return { ...next, controlKey: original.controlKey, version: original.version, bpmn: structuredClone(original.bpmn),
    evidenceRequirements: [...original.evidenceRequirements], ownershipRequirements: [...original.ownershipRequirements],
    publicationState: original.publicationState, publishedAt: original.publishedAt,
    parameters: [{ id: `${control.id}-threshold`, name: 'Threshold', valueType: 'number', operator: values.threshold_boundary === 'above' ? 'gt' : 'gte', value: legacyDecimal(values.threshold_amount_minor_units), unitCode: 'currency', currencyCode: String(values.currency || '') }],
    legacyDefinition: structuredClone(original) }
}

function legacyDecimal(value: unknown): string {
  if (typeof value !== 'number' || !Number.isSafeInteger(value)) return ''
  const n = BigInt(value); const a = n < 0n ? -n : n
  return `${n < 0n ? '-' : ''}${a / 100n}.${String(a % 100n).padStart(2, '0')}`
}

function decimal(value: unknown): { coefficient: bigint; scale: number } | null {
  if (typeof value !== 'string' || value.length > 1000 || !/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(value)) return null
  const [whole, fraction = ''] = value.replace(/^[+-]/, '').split('.')
  return { coefficient: BigInt((whole || '0') + fraction) * (value.startsWith('-') ? -1n : 1n), scale: fraction.length }
}
function isDate(value: unknown): value is string {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000')) return false
  const date = new Date(`${value}T00:00:00Z`)
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value
}
export type ControlErrors = Record<string, string>
export function controlDefinitionErrors(definition: GenericControlDefinitionRelease): ControlErrors {
  const errors: ControlErrors = {}
  if (!definition.name.trim()) errors.name = 'Enter a control name.'
  if (!definition.parameters.length) errors.parameters = 'Add at least one parameter.'
  for (const row of definition.parameters) {
    const key = (field: string) => `parameters.${row.id}.${field}`
    if (!row.name.trim()) errors[key('name')] = 'Enter a parameter name.'
    if (!operatorsFor(row.valueType).includes(row.operator)) errors[key('operator')] = 'Choose a rule for this value type.'
    if (row.valueType === 'number' && !decimal(row.value)) errors[key('value')] = 'Enter a decimal number.'
    if (row.valueType === 'date' && !isDate(row.value)) errors[key('value')] = 'Enter a valid calendar date.'
    if (row.valueType === 'text' && (typeof row.value !== 'string' || !row.value.length)) errors[key('value')] = 'Enter a text value.'
    if (row.valueType === 'boolean' && typeof row.value !== 'boolean') errors[key('value')] = 'Choose Yes or No.'
    if (row.valueType === 'list' && (!Array.isArray(row.value) || !row.value.length || row.value.some(v => typeof v !== 'string' || !v.trim()) || new Set(row.value).size !== row.value.length)) errors[key('value')] = 'Enter unique, non-empty values, one per line.'
    if (row.valueType === 'number') {
      if (!unitCodes.has(row.unitCode || '')) errors[key('unitCode')] = 'Choose a unit of measure.'
      if (row.unitCode === 'currency' && !currencyCodes.has(row.currencyCode || '')) errors[key('currencyCode')] = 'Choose a currency.'
      if (row.unitCode !== 'currency' && row.currencyCode !== null) errors[key('currencyCode')] = 'Currency only applies to currency measurements.'
    } else if (row.unitCode !== null || row.currencyCode !== null) errors[key('unitCode')] = 'Measurements only apply to numbers.'
  }
  return errors
}

function onlyKeys(value: object, allowed: string[]) {
  const unknown = Object.keys(value).filter(key => !allowed.includes(key))
  if (unknown.length) throw new Error(`Unsupported control-definition fields: ${unknown.join(', ')}`)
}
export function validateControlDefinition(release: ControlDefinitionRelease, complete = release.publicationState === 'published'): void {
  if (release.contract === 'costruct.control-definition.v1') { validateLegacy(release); return }
  if (release.contract !== CONTROL_DEFINITION_CONTRACT) throw new Error('Unsupported control-definition contract.')
  onlyKeys(release, ['contract', 'controlKey', 'version', 'bpmn', 'controlType', 'name', 'purpose', 'match', 'parameters', 'evidenceRequirements', 'ownershipRequirements', 'definitionDigest', 'publicationState', 'publishedAt', 'legacyDefinition'])
  if (release.controlType !== 'parameter_rules' || !['all', 'any'].includes(release.match) || !['draft', 'published'].includes(release.publicationState)) throw new Error('Invalid control type, matching mode, or publication state.')
  if (!Number.isInteger(release.version) || release.version < 1 || !/^[a-z][a-z0-9-]{1,39}(?:\.[a-z][a-z0-9-]{1,79}){2,4}$/.test(release.controlKey)) throw new Error('Invalid control identity.')
  if (!release.bpmn || typeof release.bpmn.processId !== 'string' || !release.bpmn.processId || typeof release.bpmn.elementId !== 'string' || !release.bpmn.elementId || !/^\d+\.\d+\.\d+$/.test(release.bpmn.processVersion)) throw new Error('Invalid process identity.')
  onlyKeys(release.bpmn, ['processId', 'processVersion', 'elementId'])
  if (typeof release.name !== 'string' || typeof release.purpose !== 'string' || !Array.isArray(release.parameters) || ![release.evidenceRequirements, release.ownershipRequirements].every(a => Array.isArray(a) && a.every(v => typeof v === 'string'))) throw new Error('Invalid control fields.')
  if (release.definitionDigest !== null && (typeof release.definitionDigest !== 'string' || !/^sha256:[0-9a-f]{64}$/.test(release.definitionDigest))) throw new Error('Invalid definition digest.')
  if (release.publishedAt !== null && (typeof release.publishedAt !== 'string' || !Number.isFinite(Date.parse(release.publishedAt)))) throw new Error('Invalid publication date.')
  if (release.publicationState === 'published' && (!release.definitionDigest || !release.publishedAt)) throw new Error('Published definitions require a digest and publication date.')
  const ids = new Set<string>()
  for (const row of release.parameters) {
    if (!row || typeof row !== 'object') throw new Error('Invalid parameter.')
    onlyKeys(row, ['id', 'name', 'valueType', 'operator', 'value', 'unitCode', 'currencyCode'])
    if (typeof row.id !== 'string' || !row.id || ids.has(row.id) || typeof row.name !== 'string' || !['number', 'text', 'date', 'boolean', 'list'].includes(row.valueType) || !Object.hasOwn(CONTROL_OPERATORS, row.operator)) throw new Error('Invalid parameter identity or type.')
    if (!(row.value === null || typeof row.value === 'string' || typeof row.value === 'boolean' || (Array.isArray(row.value) && row.value.every(v => typeof v === 'string'))) || ![row.unitCode, row.currencyCode].every(v => v === null || typeof v === 'string')) throw new Error('Invalid parameter value shape.')
    ids.add(row.id)
  }
  if (release.legacyDefinition) validateLegacy(release.legacyDefinition)
  if (complete) {
    const errors = controlDefinitionErrors(release)
    if (Object.keys(errors).length) throw new Error(Object.values(errors)[0])
  }
}

function canonicalize(value: unknown): string {
  if (value === null || typeof value !== 'object') return JSON.stringify(value)
  if (Array.isArray(value)) return `[${value.map(canonicalize).join(',')}]`
  const record = value as Record<string, unknown>
  return `{${Object.keys(record).sort().map(key => `${JSON.stringify(key)}:${canonicalize(record[key])}`).join(',')}}`
}
function deepFreeze<T>(value: T): T {
  if (value && typeof value === 'object') { Object.values(value).forEach(deepFreeze); Object.freeze(value) }
  return value
}
export async function definitionDigest(definition: ControlDefinitionRelease): Promise<string> {
  const bytes = new TextEncoder().encode(canonicalize({ ...definition, definitionDigest: null, publicationState: 'published', publishedAt: null }))
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  return `sha256:${Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')}`
}
export async function verifyControlDefinitionDigest(definition: ControlDefinitionRelease): Promise<boolean> {
  return definition.publicationState === 'published' && definition.definitionDigest === await definitionDigest(definition)
}
export async function publishControlDefinition<T extends ControlDefinitionRelease>(definition: T, publishedAt = new Date().toISOString()): Promise<T> {
  validateControlDefinition(definition, true)
  if (definition.publicationState === 'published') {
    if (!await verifyControlDefinitionDigest(definition)) throw new Error('Published control-definition digest does not match its content.')
    return deepFreeze(structuredClone(definition))
  }
  const released = { ...structuredClone(definition), publicationState: 'published' as const, publishedAt }
  released.definitionDigest = await definitionDigest(released)
  validateControlDefinition(released, true)
  return deepFreeze(released)
}
export function exportControlDefinition(definition: ControlDefinitionRelease): string { validateControlDefinition(definition); return `${canonicalize(definition)}\n` }
export function importControlDefinition(source: string): ControlDefinitionRelease {
  const release = JSON.parse(source)
  if (!release || typeof release !== 'object' || Array.isArray(release)) throw new Error('Control definition must be a JSON object.')
  validateControlDefinition(release)
  return structuredClone(release)
}

export type ControlInput = string | boolean | { value: string; unitCode: string; currencyCode?: string | null }
/** Inputs are keyed by stable parameter ID. Numeric inputs must use the configured unit. No conversion is implied. */
export function matchesControl(definition: GenericControlDefinitionRelease, inputs: Record<string, ControlInput | undefined>): boolean {
  validateControlDefinition(definition, true)
  const results = definition.parameters.map(row => {
    const input = Object.hasOwn(inputs, row.id) ? inputs[row.id] : undefined
    let comparison: number
    if (row.valueType === 'number') {
      if (!input || typeof input !== 'object' || input.unitCode !== row.unitCode || (input.currencyCode ?? null) !== row.currencyCode) return false
      const a = decimal(input.value), b = decimal(row.value)
      if (!a || !b) return false
      const scale = Math.max(a.scale, b.scale)
      const left = a.coefficient * 10n ** BigInt(scale - a.scale), right = b.coefficient * 10n ** BigInt(scale - b.scale)
      comparison = left < right ? -1 : left > right ? 1 : 0
    } else if (row.valueType === 'list') {
      if (typeof input !== 'string' || !Array.isArray(row.value)) return false
      return row.operator === 'in' ? row.value.includes(input) : !row.value.includes(input)
    } else {
      if (row.valueType === 'date' ? !isDate(input) : typeof input !== (row.valueType === 'boolean' ? 'boolean' : 'string')) return false
      const value = row.value as string | boolean
      comparison = input === value ? 0 : (input as string) < value ? -1 : 1
    }
    return row.operator === 'eq' ? comparison === 0 : row.operator === 'ne' ? comparison !== 0 : row.operator === 'lt' ? comparison < 0 : row.operator === 'lte' ? comparison <= 0 : row.operator === 'gt' ? comparison > 0 : comparison >= 0
  })
  return definition.match === 'all' ? results.every(Boolean) : results.some(Boolean)
}
