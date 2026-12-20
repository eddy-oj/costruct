import type { LegacyControlDefinitionRelease, ControlParameterDefinition } from '../types'

export const CONTROL_DEFINITION_CONTRACT = 'costruct.control-definition.v1' as const
export const PURCHASE_APPROVAL_CONTROL_KEY = 'procurement.purchase.client-approval-threshold'

const PARAMETER_DEFINITIONS: ControlParameterDefinition[] = [
  { key: 'threshold_amount_minor_units', label: 'Threshold amount', type: 'money', required: true, description: 'Stored as integer minor units and displayed in normal currency units.', currencyParameterKey: 'currency' },
  { key: 'currency', label: 'Currency', type: 'closed_list', required: true, description: 'ISO 4217 currency code.', allowedValues: ['GBP', 'EUR', 'USD'] },
  { key: 'threshold_boundary', label: 'Boundary', type: 'closed_list', required: true, description: 'Whether the exact threshold triggers approval.', allowedValues: ['above', 'at_or_above'] },
  { key: 'legal_entity', label: 'Legal entity scope', type: 'string', required: false, description: 'Optional client-local legal entity selector.' },
  { key: 'purchase_category', label: 'Purchase category scope', type: 'string', required: false, description: 'Optional client-local purchase category selector.' },
  { key: 'below_threshold_route', label: 'Below-threshold route', type: 'closed_list', required: true, description: 'Permitted route below the threshold.', allowedValues: ['straight_through', 'msp_approval'] },
]

export function makePurchaseApprovalDefinition(input: {
  processId: string
  processVersion?: string
  elementId: string
  version?: number
}): LegacyControlDefinitionRelease {
  return {
    contract: CONTROL_DEFINITION_CONTRACT,
    controlKey: PURCHASE_APPROVAL_CONTROL_KEY,
    version: input.version || 1,
    bpmn: { processId: input.processId, processVersion: input.processVersion || '1.0.0', elementId: input.elementId },
    controlType: 'purchase_approval_threshold',
    purpose: 'Require client approval when a purchase order crosses the configured threshold.',
    parameterDefinitions: structuredClone(PARAMETER_DEFINITIONS),
    routingTemplate: {
      kind: 'threshold', amountParameter: 'threshold_amount_minor_units', currencyParameter: 'currency',
      boundaryParameter: 'threshold_boundary', belowThresholdRouteParameter: 'below_threshold_route',
      thresholdRoute: 'client_approval',
    },
    evidenceRequirements: ['purchase_amount', 'currency', 'matched_scope', 'evaluated_boundary', 'selected_route'],
    ownershipRequirements: ['control_owner', 'independent_client_approver'],
    nonOperationalExamples: {
      label: 'Non-operational designer example',
      values: { threshold_amount_minor_units: 1000000, currency: 'GBP', threshold_boundary: 'at_or_above', legal_entity: null, purchase_category: null, below_threshold_route: 'straight_through' },
    },
    definitionDigest: null,
    publicationState: 'draft',
    publishedAt: null,
  }
}

function canonicalize(value: unknown): string {
  if (value === null || typeof value !== 'object') return JSON.stringify(value)
  if (Array.isArray(value)) return `[${value.map(canonicalize).join(',')}]`
  const record = value as Record<string, unknown>
  return `{${Object.keys(record).sort().map((key) => `${JSON.stringify(key)}:${canonicalize(record[key])}`).join(',')}}`
}

const PARAMETER_TYPES = /* @__PURE__ */ new Set(['string', 'boolean', 'integer', 'decimal', 'money', 'date', 'closed_list'])

export function validateControlDefinition(release: LegacyControlDefinitionRelease): void {
  const expected = ['bpmn', 'contract', 'controlKey', 'controlType', 'definitionDigest', 'evidenceRequirements', 'nonOperationalExamples', 'ownershipRequirements', 'parameterDefinitions', 'publicationState', 'publishedAt', 'purpose', 'routingTemplate', 'version']
  const unknown = Object.keys(release).filter((key) => !expected.includes(key))
  if (unknown.length) throw new Error(`Unsupported control-definition fields: ${unknown.join(', ')}`)
  if (release.contract !== CONTROL_DEFINITION_CONTRACT) throw new Error(`Unsupported control-definition contract: ${String(release.contract)}`)
  if (release.controlType !== 'purchase_approval_threshold' || release.routingTemplate?.thresholdRoute !== 'client_approval') throw new Error('Unsupported or unsafe routing template.')
  if (!Number.isInteger(release.version) || release.version < 1 || !release.bpmn?.processId || !release.bpmn?.elementId) throw new Error('Control definition has invalid identity fields.')
  if (!/^[a-z][a-z0-9-]{1,39}(?:\.[a-z][a-z0-9-]{1,79}){2,4}$/.test(release.controlKey) || !/^\d+\.\d+\.\d+$/.test(release.bpmn.processVersion)) throw new Error('Control definition has an invalid stable key or process version.')
  if (!['draft', 'published'].includes(release.publicationState)) throw new Error('Control definition has an invalid publication state.')
  if (!Array.isArray(release.parameterDefinitions) || !release.parameterDefinitions.length) throw new Error('Control definition has no parameter definitions.')
  const bpmnUnknown = Object.keys(release.bpmn || {}).filter((key) => !['elementId', 'processId', 'processVersion'].includes(key))
  const routingUnknown = Object.keys(release.routingTemplate || {}).filter((key) => !['amountParameter', 'belowThresholdRouteParameter', 'boundaryParameter', 'currencyParameter', 'kind', 'thresholdRoute'].includes(key))
  if (bpmnUnknown.length || routingUnknown.length) throw new Error('Control definition contains unsupported nested identity or routing fields.')
  const keys = new Set<string>()
  for (const parameter of release.parameterDefinitions) {
    const parameterUnknown = Object.keys(parameter).filter((key) => !['allowedValues', 'currencyParameterKey', 'description', 'key', 'label', 'required', 'type'].includes(key))
    if (parameterUnknown.length) throw new Error(`Parameter ${parameter.key} contains unsupported fields.`)
    if (!/^[a-z][a-z0-9_]{0,79}$/.test(parameter.key) || keys.has(parameter.key) || !PARAMETER_TYPES.has(parameter.type) || typeof parameter.required !== 'boolean' || !parameter.label || !parameter.description) throw new Error(`Invalid parameter definition: ${parameter.key}`)
    if (parameter.type === 'closed_list' && (!parameter.allowedValues?.length || new Set(parameter.allowedValues).size !== parameter.allowedValues.length)) throw new Error(`Closed-list parameter ${parameter.key} needs unique allowed values.`)
    keys.add(parameter.key)
  }
  const amount = release.nonOperationalExamples?.values?.threshold_amount_minor_units
  const currency = release.nonOperationalExamples?.values?.currency
  if (typeof amount !== 'number' || !Number.isSafeInteger(amount) || amount <= 0) throw new Error('Example threshold must be a positive finite amount in minor units.')
  if (typeof currency !== 'string' || !/^[A-Z]{3}$/.test(currency)) throw new Error('Example currency must be an ISO three-letter code.')
  if (!['above', 'at_or_above'].includes(String(release.nonOperationalExamples.values.threshold_boundary)) || !['straight_through', 'msp_approval'].includes(String(release.nonOperationalExamples.values.below_threshold_route))) throw new Error('Example routing values are invalid.')
}

function deepFreeze<T>(value: T): T {
  if (value && typeof value === 'object') {
    Object.values(value as Record<string, unknown>).forEach(deepFreeze)
    Object.freeze(value)
  }
  return value
}

export async function definitionDigest(definition: LegacyControlDefinitionRelease): Promise<string> {
  const material = { ...definition, definitionDigest: null, publicationState: 'published', publishedAt: null }
  const bytes = new TextEncoder().encode(canonicalize(material))
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  return `sha256:${Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('')}`
}

export async function verifyControlDefinitionDigest(definition: LegacyControlDefinitionRelease): Promise<boolean> {
  return definition.publicationState === 'published'
    && /^sha256:[0-9a-f]{64}$/.test(definition.definitionDigest || '')
    && definition.definitionDigest === await definitionDigest(definition)
}

export async function publishControlDefinition(definition: LegacyControlDefinitionRelease, publishedAt = new Date().toISOString()): Promise<LegacyControlDefinitionRelease> {
  validateControlDefinition(definition)
  if (definition.publicationState === 'published') {
    if (!await verifyControlDefinitionDigest(definition)) throw new Error('Published control-definition digest does not match its content.')
    return deepFreeze(structuredClone(definition))
  }
  const released = { ...structuredClone(definition), publicationState: 'published' as const, publishedAt }
  released.definitionDigest = await definitionDigest(released)
  return deepFreeze(released)
}

export function exportControlDefinition(definition: LegacyControlDefinitionRelease): string {
  return `${canonicalize(definition)}\n`
}

export function importControlDefinition(source: string): LegacyControlDefinitionRelease {
  const value: unknown = JSON.parse(source)
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Control definition must be a JSON object.')
  const release = value as LegacyControlDefinitionRelease
  validateControlDefinition(release)
  return structuredClone(release)
}

export function purchaseApprovalSentence(definition: LegacyControlDefinitionRelease): string {
  const values = definition.nonOperationalExamples.values
  const amount = Number(values.threshold_amount_minor_units || 0) / 100
  const currency = String(values.currency || 'GBP')
  const boundary = values.threshold_boundary === 'above' ? 'above' : 'at or above'
  const formatted = new Intl.NumberFormat(undefined, { style: 'currency', currency, minimumFractionDigits: 0, maximumFractionDigits: 2 }).format(amount)
  return `Purchase orders ${boundary} ${formatted} require client approval.`
}

export function simulatePurchaseApproval(definition: LegacyControlDefinitionRelease, amount: number): 'straight_through' | 'msp_approval' | 'client_approval' {
  const values = definition.nonOperationalExamples.values
  const threshold = Number(values.threshold_amount_minor_units) / 100
  const triggered = values.threshold_boundary === 'above' ? amount > threshold : amount >= threshold
  return triggered ? 'client_approval' : values.below_threshold_route === 'msp_approval' ? 'msp_approval' : 'straight_through'
}
