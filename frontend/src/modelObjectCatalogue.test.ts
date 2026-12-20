import { describe, expect, it } from 'vitest'
import type { ModelObject } from './types'
import { filterModelObjects, shouldPreloadAllModelObjects } from './modelObjectCatalogue'

const item = (name: string, object_type = 'item') => ({ name, object_type } as ModelObject)

describe('model object catalogue loading', () => {
  it('preloads up to the 500 item threshold', () => {
    expect(shouldPreloadAllModelObjects(500)).toBe(true)
    expect(shouldPreloadAllModelObjects(501)).toBe(false)
    expect(shouldPreloadAllModelObjects(undefined)).toBe(false)
  })

  it('matches loaded objects by name or type without case sensitivity', () => {
    const items = [item('Customer Gateway'), item('Delivery owner', 'business_role')]
    expect(filterModelObjects(items, 'gateway')).toEqual([items[0]])
    expect(filterModelObjects(items, 'BUSINESS')).toEqual([items[1]])
    expect(filterModelObjects(items, '  ')).toEqual([])
  })
})
