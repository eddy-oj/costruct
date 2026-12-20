import type { ModelObject } from '../types'
import type { BpmnLaneActorBindingV1, LaneApplicationRoleBinding } from './bpmnLaneActorBinding'

type LinkedRoleKind = 'business_role' | 'application_role'

type LinkedRoleMetadata = {
  role_kind: LinkedRoleKind
  role_key: string
  role_release_key?: string | null
  application_key?: string | null
  snapshot_digest: string
  instance_id: string
  schema_name?: string | null
  table_name: string
  primary_key: Record<string, unknown>
}

const isRecord = (value: unknown): value is Record<string, unknown> => Boolean(value && typeof value === 'object' && !Array.isArray(value))

export function linkedRoleMetadata(item: ModelObject): LinkedRoleMetadata | null {
  const value = item.metadata_values.linked_record
  if (!isRecord(value)) return null
  const roleKind = String(value.role_kind || '')
  if (roleKind !== 'business_role' && roleKind !== 'application_role') return null
  const roleKey = String(value.role_key || '')
  const snapshotDigest = String(value.snapshot_digest || '')
  const instanceId = String(value.instance_id || '')
  const tableName = String(value.table_name || '')
  if (!roleKey || !snapshotDigest || !instanceId || !tableName || !isRecord(value.primary_key)) return null
  return {
    role_kind: roleKind,
    role_key: roleKey,
    role_release_key: value.role_release_key ? String(value.role_release_key) : null,
    application_key: value.application_key ? String(value.application_key) : null,
    snapshot_digest: snapshotDigest,
    instance_id: instanceId,
    schema_name: value.schema_name ? String(value.schema_name) : null,
    table_name: tableName,
    primary_key: value.primary_key,
  }
}

function sourceReference(item: ModelObject, metadata: LinkedRoleMetadata) {
  const schema = metadata.schema_name && metadata.schema_name !== 'main' ? `${metadata.schema_name}.` : ''
  return {
    kind: 'linked_record' as const,
    locator: `${metadata.instance_id}/${schema}${metadata.table_name}/${metadata.role_key}`,
    digest: metadata.snapshot_digest,
    model_object_id: item.id,
  }
}

export function businessRoleActorBinding(item: ModelObject, applicationRoles: LaneApplicationRoleBinding[] = []): BpmnLaneActorBindingV1 | null {
  const metadata = linkedRoleMetadata(item)
  if (!metadata || metadata.role_kind !== 'business_role') return null
  return {
    schema_version: 1,
    actor_kind: 'human',
    mapping_state: 'verified',
    source_reference: sourceReference(item, metadata),
    role_release: {
      release_key: metadata.role_release_key || metadata.role_key,
      version: 1,
      content_digest: metadata.snapshot_digest,
    },
    primary_business_role: { role_key: metadata.role_key, role_version: 1, name: item.name },
    application_roles: applicationRoles.map((role, index) => ({ ...role, display_order: index })),
    secondary_responsibilities: [],
  }
}

export function applicationRoleBinding(item: ModelObject, displayOrder: number): LaneApplicationRoleBinding | null {
  const metadata = linkedRoleMetadata(item)
  if (!metadata || metadata.role_kind !== 'application_role') return null
  return {
    application_key: metadata.application_key || metadata.role_key,
    application_version_reference: metadata.snapshot_digest,
    role_key: metadata.role_key,
    name: item.name,
    usage_kind: 'supporting',
    mapping_state: 'verified',
    display_order: displayOrder,
    source_reference: sourceReference(item, metadata),
  }
}
