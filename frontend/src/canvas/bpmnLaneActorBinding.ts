import type { CanvasNode } from '../types'

export type LaneActorKind = 'human' | 'system' | 'agent' | 'external'
export type LaneActorMappingState = 'draft' | 'verified' | 'needs_review' | 'retired'

export interface LaneApplicationRoleBinding {
  application_key: string
  application_version_reference: string
  role_key: string
  name: string
  usage_kind: 'required' | 'supporting'
  mapping_state: LaneActorMappingState
  display_order: number
  source_reference?: BpmnLaneActorBindingV1['source_reference']
}

export interface LaneSecondaryResponsibility {
  role_key: string
  role_version: number
  name: string
  responsibility_kind: 'approver' | 'consulted' | 'informed'
  mapping_state: LaneActorMappingState
  display_order: number
}

export interface BpmnLaneActorBindingV1 {
  schema_version: 1
  actor_kind: LaneActorKind
  mapping_state: LaneActorMappingState
  source_reference?: {
    // linked_record, package, manual, or the definition-library kind
    // (`<platform key>_definition`, see definitionPlatform.ts).
    kind: string
    locator?: string | null
    digest?: string | null
    source_id?: string | null
    identity_id?: string | null
    revision_id?: string | null
    model_object_id?: string | null
    semantic_key?: string | null
    source_version?: string | null
    digest_contract_version?: number | null
  } | null
  role_release?: { release_key: string; version: number; content_digest: string } | null
  primary_business_role?: {
    role_key: string
    role_version: number
    name: string
    // The platform key, msp, client or third_party, each optionally ending in _agent.
    kind?: string
  } | null
  supported_business_role_key?: string | null
  application_roles: LaneApplicationRoleBinding[]
  secondary_responsibilities: LaneSecondaryResponsibility[]
  non_human_actor?: { actor_key: string; name: string } | null
  participant_affiliation?: {
    participant_key: string
    participant_family: string
    party_reference?: { party_key: string; party_version_reference: string; name: string } | null
  } | null
}

const isRecord = (value: unknown): value is Record<string, unknown> => Boolean(value && typeof value === 'object' && !Array.isArray(value))

export function laneActorBinding(node: CanvasNode | null | undefined): BpmnLaneActorBindingV1 | null {
  const value = node?.payload?.bpmn_actor_binding
  if (!isRecord(value) || value.schema_version !== 1) return null
  if (!['human', 'system', 'agent', 'external'].includes(String(value.actor_kind))) return null
  if (!['draft', 'verified', 'needs_review', 'retired'].includes(String(value.mapping_state))) return null
  return value as unknown as BpmnLaneActorBindingV1
}

export function laneActorHeading(node: CanvasNode): string {
  const binding = laneActorBinding(node)
  if (binding?.primary_business_role?.name && ['human', 'agent'].includes(binding.actor_kind)) return binding.primary_business_role.name
  if (binding?.non_human_actor?.name) return binding.non_human_actor.name
  return node.label.text || 'Lane'
}

export function laneActorApplicationRoleLabel(count: number) {
  return `Application roles (${count})`
}

export function laneApplicationRoleName(role: Pick<LaneApplicationRoleBinding, 'name'>) {
  return String(role.name || '').trim() || 'Application role name unavailable'
}

export function laneApplicationRoleUsageLabel(role: Pick<LaneApplicationRoleBinding, 'usage_kind'>) {
  return role.usage_kind === 'required' ? 'Required' : 'Supporting'
}

export function sortedLaneApplicationRoles(roles: LaneApplicationRoleBinding[]) {
  return [...roles].sort((left, right) => (
    left.display_order - right.display_order
    || laneApplicationRoleName(left).localeCompare(laneApplicationRoleName(right))
  ))
}

export function laneActorAccessibleDescription(node: CanvasNode): string {
  const binding = laneActorBinding(node)
  if (!binding) return `${node.label.text || 'Lane'}. No verified role mapping.`
  const heading = laneActorHeading(node)
  const purpose = node.label.text && node.label.text !== heading ? ` Lane purpose: ${node.label.text}.` : ''
  if (!['human', 'agent'].includes(binding.actor_kind)) return `${heading}. ${binding.actor_kind} actor. Mapping ${binding.mapping_state}.${purpose}`
  const roles = sortedLaneApplicationRoles(binding.application_roles)
    .map((item) => `${laneApplicationRoleName(item)}, ${laneApplicationRoleUsageLabel(item)}`)
    .join('; ')
  const roleDescription = roles || 'No application roles assigned'
  const actorDescription = binding.actor_kind === 'agent'
    ? `AI business role supporting ${binding.supported_business_role_key || 'an unrecorded human role'}`
    : 'Human business role'
  return `${heading}.${purpose} ${actorDescription}. ${laneActorApplicationRoleLabel(binding.application_roles.length)}. ${roleDescription}. Mapping ${binding.mapping_state.replace('_', ' ')}.`
}
