import type { CanvasNode } from '../types'

export type AgentMappingState = 'draft' | 'verified' | 'needs_review' | 'retired'
export type AgentParticipationMode = 'inline_assistant' | 'delegated_executor' | 'agentic_subprocess'

export interface AgentReleaseContract {
  key: string
  version: string
  digest: string
}

export interface AgentToolPolicy {
  mode: 'unresolved' | 'bounded' | 'no-tools'
  tool_keys: string[]
}

interface AgentControlFields {
  mapping_state: AgentMappingState
  accountable_business_role: { role_key: string; role_version: number; name: string }
  agent_classification: 'deterministic' | 'non-deterministic'
  authority_level: 'R0' | 'R1' | 'R2'
  permitted_action_keys: string[]
  permitted_tool_keys: string[]
  human_review_activity_id: string
  manual_takeover_activity_id: string
  failure_boundary_event_id: string
  input_references: string[]
  citation_classes: string[]
  output_reference: string
  evidence_required: true
  unresolved_reasons: string[]
}

export interface BpmnAgentActivityBindingV1 extends AgentControlFields {
  schema_version: 1
  executor_kind: 'agent'
  agent_definition: { agent_key: string; name: string; version?: number | null; digest?: string | null }
}

export interface BpmnAgentActivityBindingV2 extends AgentControlFields {
  schema_version: 2
  participation_mode: AgentParticipationMode
  executor_kind: 'human' | 'agent'
  agent_capability: { capability_key: string; name: string }
  agent_release?: { agent_key: string; version: number; digest: string } | null
  business_role_relationship: 'assists'
  business_role_assumption: {
    mode: 'delegated-assistance'
    may_act_as_role: false
    authority_inherited_from_role: false
  }
  application_role?: {
    role_key: string
    name: string
    role_version: number
    release_digest: string
  } | null
  input_definition_releases?: AgentReleaseContract[]
  output_contract?: AgentReleaseContract | null
  evaluation_release?: AgentReleaseContract | null
  tool_policy?: AgentToolPolicy
  takeover_procedure?: AgentReleaseContract | null
}

export interface BpmnAgentActivityBindingV3 {
  schema_version: 3
  agent_classification: 'deterministic' | 'non-deterministic'
}

export type BpmnAgentActivityBinding = BpmnAgentActivityBindingV1 | BpmnAgentActivityBindingV2 | BpmnAgentActivityBindingV3

const isRecord = (value: unknown): value is Record<string, unknown> => Boolean(value && typeof value === 'object' && !Array.isArray(value))

export function agentActivityBinding(node: CanvasNode | null | undefined): BpmnAgentActivityBinding | null {
  const value = node?.payload?.bpmn_agent_activity_binding
  if (!isRecord(value) || ![1, 2, 3].includes(Number(value.schema_version))) return null
  if (value.schema_version === 3) {
    if (!['deterministic', 'non-deterministic'].includes(String(value.agent_classification))) return null
    return {
      schema_version: 3,
      agent_classification: value.agent_classification as BpmnAgentActivityBindingV3['agent_classification'],
    }
  }
  if (!['draft', 'verified', 'needs_review', 'retired'].includes(String(value.mapping_state))) return null
  if (!isRecord(value.accountable_business_role)) return null
  if (value.schema_version === 1 && !isRecord(value.agent_definition)) return null
  if (value.schema_version === 2 && !isRecord(value.agent_capability)) return null
  return value as unknown as BpmnAgentActivityBinding
}

export function agentCapabilityName(binding: BpmnAgentActivityBinding): string {
  if (binding.schema_version === 1) return binding.agent_definition.name
  if (binding.schema_version === 2) return binding.agent_capability.name
  return agentClassificationLabel(binding)
}

export function agentClassificationLabel(binding: Pick<BpmnAgentActivityBinding, 'agent_classification'>): 'Deterministic' | 'Non-deterministic AI' {
  return binding.agent_classification === 'deterministic' ? 'Deterministic' : 'Non-deterministic AI'
}

export function agentParticipationBadge(binding: BpmnAgentActivityBinding): 'Deterministic' | 'Non-deterministic AI' {
  return agentClassificationLabel(binding)
}

export function agentActivityAccessibleDescription(node: CanvasNode): string {
  const binding = agentActivityBinding(node)
  if (!binding) return ''
  return `Execution classification: ${agentClassificationLabel(binding)}.`
}
