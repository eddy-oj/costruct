import { describe, expect, it } from 'vitest'
import type { ModelObject } from '../types'
import { applicationRoleBinding, businessRoleActorBinding, linkedRoleMetadata } from './databaseRoleBindings'

const role = (kind: 'business_role' | 'application_role'): ModelObject => ({
  id: `${kind}-id`, project_id: 'project-1', folder_id: null, object_type: 'linkedRecord',
  name: kind === 'business_role' ? 'Invoice Approver' : 'AP Reviewer',
  metadata_values: { linked_record: {
    instance_id: 'instance-1', schema_name: 'main', table_name: `${kind}s`, primary_key: { id: 7 },
    snapshot_digest: `sha256:${'a'.repeat(64)}`, role_kind: kind, role_key: `${kind}-key`,
    role_release_key: kind === 'business_role' ? 'business-release' : null,
    application_key: kind === 'application_role' ? 'finance-app' : null,
  } },
  created_at: '', updated_at: '',
})

describe('database role BPMN bindings', () => {
  it('pins a business-role lane to its linked model object and snapshot', () => {
    const item = role('business_role')
    expect(linkedRoleMetadata(item)?.role_kind).toBe('business_role')
    expect(businessRoleActorBinding(item)).toEqual(expect.objectContaining({
      actor_kind: 'human', mapping_state: 'verified',
      source_reference: expect.objectContaining({ kind: 'linked_record', model_object_id: item.id, digest: `sha256:${'a'.repeat(64)}` }),
      primary_business_role: expect.objectContaining({ name: 'Invoice Approver' }),
    }))
  })

  it('creates a supporting application role with its own source reference', () => {
    const item = role('application_role')
    expect(applicationRoleBinding(item, 2)).toEqual(expect.objectContaining({
      application_key: 'finance-app', name: 'AP Reviewer', usage_kind: 'supporting', display_order: 2,
      source_reference: expect.objectContaining({ kind: 'linked_record', model_object_id: item.id }),
    }))
  })
})
