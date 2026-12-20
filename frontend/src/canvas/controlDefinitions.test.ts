import codes from './data/controlCodes.json'
import { CONTROL_CURRENCIES, CONTROL_UNITS } from './controlCatalogues'
import { describe, expect, it } from 'vitest'
import type { ControlParameterRule, ControlRuleOperator, GenericControlDefinitionRelease } from '../types'
import { controlDefinitionErrors, editableControlDefinition, exportControlDefinition, importControlDefinition, makeControlParameter, makeGenericControlDefinition, matchesControl, publishControlDefinition, validateControlDefinition, verifyControlDefinitionDigest } from './controlDefinitions'
import { makePurchaseApprovalDefinition, publishControlDefinition as publishLegacy } from './legacyControlDefinitions'
import { makeBpmnControl } from './bpmn'

const target = { processId: 'Process_1', elementId: 'Task_1' }
const valid = (patch: Partial<ControlParameterRule> = {}): GenericControlDefinitionRelease => {
  const definition = makeGenericControlDefinition(target)
  definition.name = 'Quality check'
  definition.parameters = [{ ...makeControlParameter(), id: 'quality', name: 'Defect rate', value: '10', unitCode: 'P1', ...patch }]
  return definition
}
const measurement = (value: string, unitCode = 'P1') => ({ value, unitCode })

describe('generic control definitions', () => {
  it('starts blank with independent identities and permits incomplete draft round trips', async () => {
    const control = makeBpmnControl(0, target)
    const definition = control._costruct_control_definition!
    expect(definition).toMatchObject({ contract: 'costruct.control-definition.v2', name: '', match: 'all', parameters: [{ name: '', value: '', unitCode: null, currencyCode: null }], evidenceRequirements: [], ownershipRequirements: [] })
    expect(control).toMatchObject({ name: '', frequency: '', execution_type: 'manual', assertions: [] })
    expect(makeBpmnControl(1, target)._costruct_control_definition?.controlKey).not.toBe(definition.controlKey)
    expect(importControlDefinition(exportControlDefinition(definition))).toEqual(definition)
    await expect(publishControlDefinition(definition)).rejects.toThrow('control name')
  })

  it.each<[ControlRuleOperator, boolean[]]>([
    ['lt', [true, false, false]], ['gt', [false, false, true]], ['eq', [false, true, false]],
    ['ne', [true, false, true]], ['lte', [true, true, false]], ['gte', [false, true, true]],
  ])('compares numeric boundaries for %s', (operator, expected) => {
    const definition = valid({ operator })
    expect(['9', '10', '11'].map(value => matchesControl(definition, { quality: measurement(value) }))).toEqual(expected)
    expect(matchesControl(definition, {})).toBe(false)
    expect(matchesControl(definition, { quality: measurement('10', 'KGM') })).toBe(false)
    expect(matchesControl(definition, { quality: '10' })).toBe(false)
  })

  it.each(['-0.00000000000000000001', '0', '9007199254740993.01234567890123456789'])('preserves decimal %s exactly', value => {
    const definition = valid({ value })
    expect(matchesControl(definition, { quality: measurement(value) })).toBe(true)
    expect(importControlDefinition(exportControlDefinition(definition))).toEqual(definition)
  })
  it('distinguishes decimals beyond floating-point precision', () => {
    expect(matchesControl(valid({ operator: 'gt', value: '9007199254740993.01234567890123456789' }), { quality: measurement('9007199254740993.01234567890123456790') })).toBe(true)
    expect(matchesControl(valid({ value: '-.5' }), { quality: measurement('-0.50') })).toBe(true)
  })

  it.each<[ControlRuleOperator, boolean[]]>([
    ['lt', [true, false, false]], ['gt', [false, false, true]], ['eq', [false, true, false]],
    ['ne', [true, false, true]], ['lte', [true, true, false]], ['gte', [false, true, true]],
  ])('compares calendar dates for %s', (operator, expected) => {
    const definition = valid({ valueType: 'date', value: '2024-02-29', unitCode: null, operator })
    expect(['2024-02-28', '2024-02-29', '2024-03-01'].map(value => matchesControl(definition, { quality: value }))).toEqual(expected)
    expect(matchesControl(definition, { quality: '2025-02-29' })).toBe(false)
    expect(matchesControl(definition, { quality: '2024-02-29T00:00:00Z' })).toBe(false)
    expect(matchesControl(definition, {})).toBe(false)
  })

  it.each(['eq', 'ne'] as const)('supports exact text and boolean %s without coercion', operator => {
    const text = valid({ valueType: 'text', value: 'Ready', unitCode: null, operator })
    expect(matchesControl(text, { quality: 'Ready' })).toBe(operator === 'eq')
    expect(matchesControl(text, { quality: 'ready' })).toBe(operator === 'ne')
    expect(matchesControl(text, { quality: false })).toBe(false)
    const boolean = valid({ valueType: 'boolean', value: false, unitCode: null, operator })
    expect(matchesControl(boolean, { quality: false })).toBe(operator === 'eq')
    expect(matchesControl(boolean, { quality: true })).toBe(operator === 'ne')
    expect(matchesControl(boolean, { quality: 'false' })).toBe(false)
    expect(matchesControl(boolean, {})).toBe(false)
  })

  it.each(['in', 'not_in'] as const)('supports case-sensitive list %s', operator => {
    const definition = valid({ valueType: 'list', value: ['Ready', 'Done'], unitCode: null, operator })
    expect(matchesControl(definition, { quality: 'Ready' })).toBe(operator === 'in')
    expect(matchesControl(definition, { quality: 'ready' })).toBe(operator === 'not_in')
    expect(matchesControl(definition, {})).toBe(false)
    expect(matchesControl(definition, { quality: true })).toBe(false)
  })

  it('combines independent parameter results with All and Any', () => {
    const definition = valid()
    definition.parameters.push({ ...makeControlParameter(), id: 'ready', name: 'Ready', valueType: 'boolean', value: true })
    expect(matchesControl(definition, { quality: measurement('10'), ready: false })).toBe(false)
    expect(matchesControl(definition, { quality: measurement('10'), ready: true })).toBe(true)
    definition.match = 'any'
    expect(matchesControl(definition, { ready: true })).toBe(true)
    expect(matchesControl(definition, {})).toBe(false)
  })

  it('validates field-specific errors without preventing incomplete draft storage', () => {
    for (const patch of [{ value: '' }, { value: 'Infinity' }, { value: 'NaN' }, { unitCode: 'INVALID' }, { unitCode: 'currency', currencyCode: 'ZZZ' }, { valueType: 'date' as const, value: '2025-02-29', unitCode: null }, { valueType: 'boolean' as const, value: null, unitCode: null }, { valueType: 'list' as const, value: ['x', 'x'], operator: 'in' as const, unitCode: null }]) {
      const definition = valid(patch)
      expect(Object.keys(controlDefinitionErrors(definition)).length).toBeGreaterThan(0)
      expect(() => validateControlDefinition(definition)).not.toThrow()
      expect(() => validateControlDefinition(definition, true)).toThrow()
    }
    const empty = valid(); empty.parameters = []
    expect(controlDefinitionErrors(empty).parameters).toBeTruthy()
    const duplicate = valid(); duplicate.parameters.push({ ...duplicate.parameters[0] })
    expect(() => validateControlDefinition(duplicate)).toThrow('identity')
    expect(() => importControlDefinition(JSON.stringify({ ...valid(), script: 'run()' }))).toThrow('Unsupported')
  })

  it('bundles standards units and currencies beyond the old three choices', () => {
    expect(CONTROL_UNITS.length).toBeGreaterThan(1800)
    expect([...codes.units].sort()).toEqual(CONTROL_UNITS.map(unit => unit.code).sort())
    expect([...codes.currencies].sort()).toEqual(CONTROL_CURRENCIES.map(currency => currency.code).sort())
    expect(CONTROL_UNITS).toEqual(expect.arrayContaining([expect.objectContaining({ code: 'KGM' }), expect.objectContaining({ code: 'HUR' }), expect.objectContaining({ code: 'P1' })]))
    expect(CONTROL_CURRENCIES).toEqual(expect.arrayContaining([expect.objectContaining({ code: 'JPY', minorUnits: '0' }), expect.objectContaining({ code: 'KWD', minorUnits: '3' })]))
    const definition = valid({ unitCode: 'currency', currencyCode: 'JPY', value: '123.45' })
    expect(matchesControl(definition, { quality: { value: '123.45', unitCode: 'currency', currencyCode: 'JPY' } })).toBe(true)
    expect(matchesControl(definition, { quality: { value: '123.45', unitCode: 'currency', currencyCode: 'GBP' } })).toBe(false)
  })

  it('preserves v1 data in an editable projection and exports v1 unchanged', async () => {
    const original = makePurchaseApprovalDefinition(target)
    original.nonOperationalExamples.values.legal_entity = 'Original scope'
    original.nonOperationalExamples.values.threshold_amount_minor_units = 1234567
    const control = { ...makeBpmnControl(), name: 'Existing control', _costruct_control_definition: original }
    const before = structuredClone(control)
    const converted = editableControlDefinition(control, target)
    expect(converted).toMatchObject({ name: 'Existing control', parameters: [{ value: '12345.67', operator: 'gte', unitCode: 'currency', currencyCode: 'GBP' }], legacyDefinition: original })
    expect(control).toEqual(before)
    expect(importControlDefinition(exportControlDefinition(original))).toEqual(original)
    expect(importControlDefinition(exportControlDefinition(converted))).toEqual(converted)
    const published = await publishLegacy(original)
    expect(await verifyControlDefinitionDigest(published)).toBe(true)
  })

  it('publishes immutable releases with deterministic digests and detects tampering', async () => {
    const draft = valid()
    const first = await publishControlDefinition(draft, '2026-09-14T12:00:00.000Z')
    const second = await publishControlDefinition(draft, '2026-09-15T12:00:00.000Z')
    expect(first.definitionDigest).toBe(second.definitionDigest)
    expect(Object.isFrozen(first.parameters[0])).toBe(true)
    expect(await verifyControlDefinitionDigest(first)).toBe(true)
    expect(importControlDefinition(exportControlDefinition(first))).toEqual(first)
    const changed = structuredClone(first); changed.parameters[0].value = '11'
    expect(await verifyControlDefinitionDigest(changed)).toBe(false)
    await expect(publishControlDefinition(changed)).rejects.toThrow('digest')
  })
})
