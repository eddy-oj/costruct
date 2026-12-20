import { describe, expect, it } from 'vitest'
import { makeBpmnNode } from './bpmn'
import {
  laneActorAccessibleDescription,
  laneApplicationRoleName,
  sortedLaneApplicationRoles,
  type LaneApplicationRoleBinding,
} from './bpmnLaneActorBinding'

const role = (overrides: Partial<LaneApplicationRoleBinding>): LaneApplicationRoleBinding => ({
  application_key: 'finance', application_version_reference: '5', role_key: 'reviewer',
  name: 'Invoice reviewer', usage_kind: 'required', mapping_state: 'verified', display_order: 0,
  ...overrides,
})

describe('BPMN lane application-role presentation', () => {
  it('uses display order and names without exposing identifiers', () => {
    const roles = sortedLaneApplicationRoles([
      role({ application_key: 'secret-b', role_key: 'secret-b', name: 'Supporting analyst', usage_kind: 'supporting', display_order: 1 }),
      role({ application_key: 'secret-a', role_key: 'secret-a', name: 'Accounts Payable reviewer', display_order: 0 }),
    ])
    expect(roles.map((item) => item.name)).toEqual(['Accounts Payable reviewer', 'Supporting analyst'])
    const node = makeBpmnNode({ boardId: 'board', kind: 'bpmnLane', label: 'Review invoices', x: 0, y: 0, payload: { bpmn_actor_binding: {
      schema_version: 1, actor_kind: 'human', mapping_state: 'verified',
      primary_business_role: { role_key: 'business-secret', role_version: 2, name: 'MSP invoice reviewer' },
      application_roles: roles, secondary_responsibilities: [], non_human_actor: null,
    } } })
    const description = laneActorAccessibleDescription(node)
    expect(description).toContain('Application roles (2). Accounts Payable reviewer, Required; Supporting analyst, Supporting.')
    expect(description).not.toContain('secret-a')
    expect(description).not.toContain('business-secret')
  })

  it('describes empty and missing-name application roles plainly', () => {
    expect(laneApplicationRoleName(role({ name: '   ' }))).toBe('Application role name unavailable')
    const node = makeBpmnNode({ boardId: 'board', kind: 'bpmnLane', label: 'Review invoices', x: 0, y: 0, payload: { bpmn_actor_binding: {
      schema_version: 1, actor_kind: 'human', mapping_state: 'draft',
      primary_business_role: { role_key: 'reviewer', role_version: 1, name: 'Invoice reviewer' },
      application_roles: [], secondary_responsibilities: [], non_human_actor: null,
    } } })
    expect(laneActorAccessibleDescription(node)).toContain('Application roles (0). No application roles assigned.')
  })
})
