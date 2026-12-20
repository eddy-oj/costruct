import { describe, expect, it } from 'vitest'
import type { BpmnControlInstance, ControlParameterRule, GenericControlDefinitionRelease } from '../types'
import { makeControlParameter, makeGenericControlDefinition, publishControlDefinition } from './controlDefinitions'
import {
  controlInstanceErrors,
  exportControlInstance,
  importControlInstance,
  incompatibleInstanceOverrides,
  instanceNeedsUpdate,
  makeControlInstance,
  rebaseControlInstance,
  resolvedInstanceParameters,
  validateControlInstance,
} from './controlInstances'

const target = { processId: 'Process_1', elementId: 'Task_1' }

async function published(parameters?: ControlParameterRule[]): Promise<GenericControlDefinitionRelease> {
  const definition = makeGenericControlDefinition(target)
  definition.name = 'Accounts payable approval'
  definition.parameters = parameters || [{ ...makeControlParameter(), id: 'amount', name: 'Amount', operator: 'gte', value: '10000.00', unitCode: 'currency', currencyCode: 'GBP' }]
  return publishControlDefinition(definition, '2026-10-01T10:00:00.000Z')
}

function configured(instance: BpmnControlInstance): BpmnControlInstance {
  return {
    ...instance,
    scope: { geographyMode: 'regions', regions: ['UK', 'Ireland'], client: 'Client A', engagement: 'AP transformation' },
    overrides: [{ parameterId: 'amount', value: '7500.125', unitCode: 'currency', currencyCode: 'EUR' }],
    effectiveFrom: '2026-10-01',
  }
}

describe('control instances', () => {
  it('requires a published default and round trips a combined named scope', async () => {
    const draft = makeGenericControlDefinition(target)
    expect(() => makeControlInstance(draft)).toThrow('Publish the default')
    const instance = configured(makeControlInstance(await published(), '2026-10-01T10:00:00.000Z'))
    expect(() => validateControlInstance(instance)).not.toThrow()
    expect(importControlInstance(exportControlInstance(instance))).toEqual(instance)
    expect(resolvedInstanceParameters(instance)[0]).toMatchObject({ value: '7500.125', unitCode: 'currency', currencyCode: 'EUR' })
  })

  it('supports exact overrides for every parameter value type', async () => {
    const parameters: ControlParameterRule[] = [
      { ...makeControlParameter(), id: 'amount', name: 'Amount', value: '9007199254740993.01234567890123456789', unitCode: 'P1' },
      { ...makeControlParameter(), id: 'label', name: 'Label', valueType: 'text', operator: 'eq', value: 'Default' },
      { ...makeControlParameter(), id: 'date', name: 'Date', valueType: 'date', operator: 'gte', value: '2026-10-01' },
      { ...makeControlParameter(), id: 'enabled', name: 'Enabled', valueType: 'boolean', operator: 'eq', value: true },
      { ...makeControlParameter(), id: 'states', name: 'States', valueType: 'list', operator: 'in', value: ['Ready'] },
    ]
    const instance = makeControlInstance(await published(parameters))
    instance.scope = { geographyMode: 'global', regions: [], client: null, engagement: null }
    instance.overrides = [
      { parameterId: 'amount', value: '9007199254740993.01234567890123456790', unitCode: 'P1', currencyCode: null },
      { parameterId: 'label', value: 'Client value', unitCode: null, currencyCode: null },
      { parameterId: 'date', value: '2027-01-01', unitCode: null, currencyCode: null },
      { parameterId: 'enabled', value: false, unitCode: null, currencyCode: null },
      { parameterId: 'states', value: ['Ready', 'Approved'], unitCode: null, currencyCode: null },
    ]
    expect(() => validateControlInstance(instance)).not.toThrow()
    expect(resolvedInstanceParameters(instance).map((parameter) => parameter.value)).toEqual(['9007199254740993.01234567890123456790', 'Client value', '2027-01-01', false, ['Ready', 'Approved']])
  })

  it('rejects ambiguous geography, missing overrides, reversed dates and duplicate scopes', async () => {
    const instance = configured(makeControlInstance(await published()))
    instance.scope = { ...instance.scope, geographyMode: 'global', regions: ['UK'] }
    instance.effectiveTo = '2026-09-01'
    instance.overrides = []
    expect(controlInstanceErrors(instance)).toMatchObject({ regions: expect.any(String), overrides: expect.any(String), effectiveTo: expect.any(String) })
    const valid = configured(makeControlInstance(await published()))
    const duplicate = { ...structuredClone(valid), id: 'another', scope: { ...valid.scope, regions: ['ireland', 'uk'], client: ' client a ' } }
    expect(controlInstanceErrors(duplicate, [valid]).scope).toContain('exact scope')
  })

  it('keeps instances pinned and requires incompatible overrides to be resolved before rebasing', async () => {
    const first = await published()
    const instance = configured(makeControlInstance(first))
    const nextDraft = structuredClone(first)
    nextDraft.version = 2
    nextDraft.publicationState = 'draft'
    nextDraft.definitionDigest = null
    nextDraft.publishedAt = null
    nextDraft.parameters = [{ ...nextDraft.parameters[0], valueType: 'text', operator: 'eq', value: 'Manager review', unitCode: null, currencyCode: null }]
    const second = await publishControlDefinition(nextDraft, '2026-10-02T10:00:00.000Z')
    expect(instanceNeedsUpdate(instance, second)).toBe(true)
    expect(incompatibleInstanceOverrides(instance, second)).toHaveLength(1)
    expect(() => rebaseControlInstance(instance, second)).toThrow('incompatible')
    instance.overrides = []
    instance.overrides.push({ parameterId: 'amount', value: 'Director review', unitCode: null, currencyCode: null })
    // Type changes remain incompatible until the old override is explicitly removed.
    expect(incompatibleInstanceOverrides(instance, second)).toHaveLength(1)
    instance.overrides = []
    // Rebasing without an override is allowed by the rebase helper; save validation still requires one.
    const rebased = rebaseControlInstance(instance, second, '2026-10-03T10:00:00.000Z')
    expect(rebased).toMatchObject({ controlVersion: 2, revision: 2, baseParameters: [{ valueType: 'text' }] })
  })
})
