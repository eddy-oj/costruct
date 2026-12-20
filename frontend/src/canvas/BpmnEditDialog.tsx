import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import type { BpmnNodeKind, CanvasNode, DefinitionProjection, ModelObject } from '../types'
import { BPMN_NODE_OPTIONS, bpmnParticipantBoundaryLabel, type BpmnEditTarget } from './bpmn'
import { bpmnGroupStageName } from './bpmnGroup'
import { laneActorBinding, laneApplicationRoleName, sortedLaneApplicationRoles, type BpmnLaneActorBindingV1, type LaneActorKind, type LaneActorMappingState, type LaneApplicationRoleBinding } from './bpmnLaneActorBinding'
import {
  agentActivityBinding,
  type BpmnAgentActivityBindingV3,
} from './bpmnAgentActivityBinding'
import { processViewBinding, type BpmnProcessViewBindingV1 } from './bpmnProcessView'
import { platformValues, usePlatformKey } from '../definitionPlatform'
import './BpmnContentDialog.css'

// Begin loading the save path as soon as the editor chunk opens, before the
// user can press Save, while keeping it out of the public application bundle.
void import('./bpmnElementEdit')

export interface BpmnElementEdit {
  nodeType: BpmnNodeKind
  name: string
  participantName?: string
  subtype: string
  actorBinding?: BpmnLaneActorBindingV1 | null
  actorBindingSourceRevisionId?: string | null
  agentBinding?: BpmnAgentActivityBindingV3 | null
  viewBinding?: BpmnProcessViewBindingV1 | null
  catalogueBinding?: BpmnProcessCatalogueBindingV1 | null
}

export interface BpmnProcessCatalogueBindingV1 {
  schema_version: 1
  source_id: string
  identity_id: string
  revision_id: string
  semantic_key: string
  source_version: string
  semantic_digest: string
  digest_contract_version: number
  catalogue_key: string
  service_key: string
  process_definition_key: string | null
  process_definition_version: string | null
  process_definition_digest: string | null
}

const STRUCTURAL = new Set<BpmnNodeKind>(['bpmnContainer', 'bpmnPool', 'bpmnLane'])
// A Group is a drawing-only stage frame: it is renamed, never converted.
const EDITABLE_TYPES = BPMN_NODE_OPTIONS.filter(({ kind }) => !STRUCTURAL.has(kind) && kind !== 'bpmnGroup')
const TASK_TYPES = [
  ['task', 'Task'], ['userTask', 'User task'], ['serviceTask', 'Service task'],
  ['manualTask', 'Manual task'], ['scriptTask', 'Script task'],
  ['businessRuleTask', 'Business rule task'], ['sendTask', 'Send task'],
  ['receiveTask', 'Receive task'],
]
const GATEWAY_TYPES = [
  ['exclusive', 'Exclusive'], ['parallel', 'Parallel'],
  ['inclusive', 'Inclusive'], ['event_based', 'Event based'],
]
const EVENT_TYPES = [
  ['', 'None'], ['message', 'Message'], ['timer', 'Timer'],
  ['signal', 'Signal'], ['error', 'Error'], ['conditional', 'Conditional'],
  ['escalation', 'Escalation'], ['compensation', 'Compensation'],
  ['terminate', 'Terminate'],
]

function initialSubtype(node: CanvasNode) {
  if (node.node_type === 'bpmnTask') return String(node.payload.bpmn_task_type || 'task')
  if (node.node_type === 'bpmnGateway') return String(node.payload.bpmn_gateway_type || 'exclusive')
  if (node.node_type.includes('Event')) return String(node.payload.bpmn_event_definition || '').replace(/^none$/, '')
  return ''
}

function actorContentSignature(binding: BpmnLaneActorBindingV1) {
  return JSON.stringify({
    actor_kind: binding.actor_kind,
    role_release: binding.role_release || null,
    primary_business_role: binding.primary_business_role || null,
    application_roles: binding.application_roles.map(({ mapping_state: _mappingState, ...role }) => role),
    secondary_responsibilities: binding.secondary_responsibilities.map(({ mapping_state: _mappingState, ...role }) => role),
    non_human_actor: binding.non_human_actor || null,
    participant_affiliation: binding.participant_affiliation || null,
  })
}

export function BpmnEditDialog({ node, target, modelObjects = [], definitionLibraryEnabled = false, catalogueRoleBindingRequired = false, onClose, onSave }: {
  node: CanvasNode
  target?: BpmnEditTarget
  modelObjects?: ModelObject[]
  definitionLibraryEnabled?: boolean
  catalogueRoleBindingRequired?: boolean
  onClose: () => void
  onSave: (edit: BpmnElementEdit) => Promise<void>
}) {
  const platform = platformValues(usePlatformKey())
  const editTarget: BpmnEditTarget = target || (node.node_type === 'bpmnContainer' ? 'process' : node.node_type === 'bpmnPool' ? 'pool' : 'element')
  const editingProcess = node.node_type === 'bpmnContainer' && editTarget === 'process'
  const editingPrimaryPool = node.node_type === 'bpmnContainer' && editTarget === 'pool'
  const editingPool = editTarget === 'pool'
  const formRef = useRef<HTMLFormElement>(null)
  const headingRef = useRef<HTMLHeadingElement>(null)
  const openerRef = useRef<HTMLElement | null>(
    document.activeElement instanceof HTMLElement ? document.activeElement : null,
  )
  const [nodeType, setNodeType] = useState<BpmnNodeKind>(node.node_type as BpmnNodeKind)
  const [name, setName] = useState(node.node_type === 'bpmnGroup' ? bpmnGroupStageName(node) : node.label.text || '')
  const [participantName, setParticipantName] = useState(() => typeof node.payload.bpmn_participant_name === 'string' ? node.payload.bpmn_participant_name : bpmnParticipantBoundaryLabel(node))
  const initialView = processViewBinding(node)
  const [viewKind, setViewKind] = useState(initialView?.view_kind || '')
  const [subtype, setSubtype] = useState(initialSubtype(node))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const initialActor = laneActorBinding(node)
  const isDatabaseLinkedActor = initialActor?.source_reference?.kind === 'linked_record' && Boolean(initialActor.source_reference.model_object_id)
  const initialCatalogueBinding = node.payload.bpmn_process_catalogue_binding as BpmnProcessCatalogueBindingV1 | undefined
  const projectedCatalogueProcesses = modelObjects.filter((item) => {
    const projection = item.metadata_values.definition_projection as DefinitionProjection | undefined
    return projection?.definition_kind === 'catalogue_item'
      && projection.available_for_new_placement
      && Boolean(projection.payload.process_definition_key)
      && Boolean(projection.payload.process_definition_version)
      && /^sha256:[0-9a-f]{64}$/.test(String(projection.payload.process_definition_digest || ''))
  })
  const [selectedCatalogueItemId, setSelectedCatalogueItemId] = useState(() => projectedCatalogueProcesses.find((item) => (
    (item.metadata_values.definition_projection as DefinitionProjection).identity_id === initialCatalogueBinding?.identity_id
  ))?.id || '')
  const allProjectedBusinessRoles = modelObjects.filter((item) => {
    const projection = item.metadata_values.definition_projection as DefinitionProjection | undefined
    return projection?.definition_kind === 'business_role'
  })
  const availableProjectedBusinessRoles = allProjectedBusinessRoles.filter((item) => (item.metadata_values.definition_projection as DefinitionProjection).available_for_new_placement)
  const projectedApplicationRoles = modelObjects.filter((item) => {
    const projection = item.metadata_values.definition_projection as DefinitionProjection | undefined
    return projection?.definition_kind === 'application_role' && projection.available_for_new_placement
  })
  const initialSourceIdentityId = initialActor?.source_reference?.kind === platform.definition ? initialActor.source_reference.identity_id || '' : ''
  const initialRoleProjection = allProjectedBusinessRoles.find((item) => (item.metadata_values.definition_projection as DefinitionProjection).identity_id === initialSourceIdentityId)?.metadata_values.definition_projection as DefinitionProjection | undefined
  const laneSourceWarning = initialRoleProjection?.verification_state === 'cannot_verify' ? 'The definition library cannot currently be verified. The lane retains its exact last verified role revision.'
    : initialRoleProjection?.verification_state === 'source_missing' ? 'The role is missing from the latest verified complete definition-library snapshot.'
      : initialRoleProjection?.source_lifecycle === 'withdrawn' || initialRoleProjection?.tombstone ? 'The role is withdrawn. This lane remains readable but this BPMN revision cannot be published.'
        : initialRoleProjection?.successor_identity_id ? 'A declared replacement role is available. Replacing it creates a new BPMN draft revision.'
          : initialActor?.source_reference?.kind === platform.definition && initialRoleProjection?.current_revision_id !== initialActor.source_reference.revision_id ? 'A newer role revision is available. This lane remains pinned until you explicitly upgrade it.'
            : ''
  const [selectedBusinessRoleId, setSelectedBusinessRoleId] = useState(() => availableProjectedBusinessRoles.find((item) => {
    const projection = item.metadata_values.definition_projection as DefinitionProjection
    return projection.identity_id === initialSourceIdentityId
      && projection.current_revision_id === initialActor?.source_reference?.revision_id
  })?.id || '')
  const initialAgent = agentActivityBinding(node)
  const [actorEnabled, setActorEnabled] = useState(Boolean(initialActor))
  const [actorKind, setActorKind] = useState<LaneActorKind>(initialActor?.actor_kind || 'human')
  const [roleSearch, setRoleSearch] = useState('')
  const [mappingState, setMappingState] = useState<LaneActorMappingState>(initialActor?.mapping_state || 'draft')
  const [releaseKey, setReleaseKey] = useState(initialActor?.role_release?.release_key || '')
  const [releaseVersion, setReleaseVersion] = useState(String(initialActor?.role_release?.version || 1))
  const [releaseDigest, setReleaseDigest] = useState(initialActor?.role_release?.content_digest || '')
  const [businessRoleKey, setBusinessRoleKey] = useState(initialActor?.primary_business_role?.role_key || '')
  const [businessRoleVersion, setBusinessRoleVersion] = useState(String(initialActor?.primary_business_role?.role_version || 1))
  const [businessRoleName, setBusinessRoleName] = useState(initialActor?.primary_business_role?.name || '')
  const [businessRoleKind, setBusinessRoleKind] = useState<string>(initialActor?.primary_business_role?.kind || '')
  const effectiveBusinessRoleKind = businessRoleKind || platform.agentRole
  const [supportedBusinessRoleKey, setSupportedBusinessRoleKey] = useState(initialActor?.supported_business_role_key || '')
  const [nonHumanKey, setNonHumanKey] = useState(initialActor?.non_human_actor?.actor_key || '')
  const [nonHumanName, setNonHumanName] = useState(initialActor?.non_human_actor?.name || '')
  const [applicationRoles, setApplicationRoles] = useState<LaneApplicationRoleBinding[]>(() => sortedLaneApplicationRoles(initialActor?.application_roles || []).map((role, display_order) => ({ ...role, display_order })))
  const [secondaryLines, setSecondaryLines] = useState(() => (initialActor?.secondary_responsibilities || []).sort((left, right) => left.display_order - right.display_order).map((item) => [item.role_key, item.role_version, item.name, item.responsibility_kind].join(' | ')).join('\n'))
  const [agentClassification, setAgentClassification] = useState<'' | 'deterministic' | 'non-deterministic'>(initialAgent?.agent_classification || '')
  const structural = STRUCTURAL.has(node.node_type as BpmnNodeKind) || node.node_type === 'bpmnBoundaryEvent' || !EDITABLE_TYPES.some(({ kind }) => kind === node.node_type)
  const options = nodeType === 'bpmnTask' ? TASK_TYPES
    : nodeType === 'bpmnGateway' ? GATEWAY_TYPES
      : nodeType.includes('Event') ? EVENT_TYPES : []
  const agentActivity = ['bpmnTask', 'bpmnSubProcess', 'bpmnCallActivity'].includes(nodeType)
  const participantRoleKind = ({
    client_organisation: 'client', managed_service_provider: 'msp', [platform.operations]: platform.role,
    supplier: 'third_party', bank: 'third_party', external_party: 'third_party',
  } as Record<string, string>)[initialActor?.participant_affiliation?.participant_family || '']
  const projectedBusinessRoles = availableProjectedBusinessRoles.filter((item) => {
    const projection = item.metadata_values.definition_projection as DefinitionProjection
    const kind = String(projection.payload.kind || '')
    if ((actorKind === 'agent') !== kind.endsWith('_agent')) return false
    if (participantRoleKind && kind.replace(/_agent$/, '') !== participantRoleKind) return false
    return !roleSearch.trim() || `${item.name} ${projection.payload.role_key || ''}`.toLocaleLowerCase().includes(roleSearch.trim().toLocaleLowerCase())
  })
  const selectedBusinessRole = availableProjectedBusinessRoles.find((item) => item.id === selectedBusinessRoleId)
  const selectedBusinessProjection = selectedBusinessRole?.metadata_values.definition_projection as DefinitionProjection | undefined
  const catalogueRoleLocked = Boolean(
    selectedBusinessProjection || initialActor?.source_reference?.kind === platform.definition,
  )
  const catalogueSelectionMissing = actorEnabled && catalogueRoleBindingRequired && (actorKind === 'human' || actorKind === 'agent')
    && !(selectedBusinessProjection?.current_revision_id || (initialActor?.source_reference?.kind === platform.definition && initialActor.source_reference.revision_id))
  const mappedApplicationKeys = new Set((selectedBusinessProjection?.payload.application_roles as Array<{ application_key?: string; role_key?: string }> | undefined || []).map((mapping) => `${mapping.application_key || ''}:${mapping.role_key || ''}`))
  const suggestedApplicationRoles = projectedApplicationRoles.filter((item) => {
    const projection = item.metadata_values.definition_projection as DefinitionProjection
    return projection.payload.release_key === selectedBusinessProjection?.payload.release_key
      && mappedApplicationKeys.has(`${projection.payload.application_key || ''}:${projection.payload.role_key || ''}`)
  })
  const invalidApplicationRoles = selectedBusinessProjection
    ? applicationRoles.filter((role) => !mappedApplicationKeys.has(`${role.application_key}:${role.role_key}`))
    : []
  const chooseBusinessRole = (modelObjectId: string) => {
    setSelectedBusinessRoleId(modelObjectId)
    const item = availableProjectedBusinessRoles.find((candidate) => candidate.id === modelObjectId)
    const projection = item?.metadata_values.definition_projection as DefinitionProjection | undefined
    if (!item || !projection) return
    setActorEnabled(true)
    const projectedKind = String(projection.payload.kind || '')
    setActorKind(projectedKind.endsWith('_agent') ? 'agent' : 'human')
    if (projectedKind.endsWith('_agent')) setBusinessRoleKind(projectedKind)
    setMappingState('needs_review')
    setReleaseKey(String(projection.payload.release_key || ''))
    setReleaseVersion(projection.source_version)
    setReleaseDigest(String(projection.payload.role_release_digest || ''))
    setBusinessRoleKey(String(projection.payload.role_key || ''))
    setBusinessRoleVersion(String(projection.payload.role_version || 1))
    setBusinessRoleName(item.name)
    const mappedRoles = Array.isArray(projection.payload.application_roles) ? projection.payload.application_roles : []
    setApplicationRoles(mappedRoles.map((value, display_order) => {
      const mapped = value as Record<string, unknown>
      return {
        application_key: String(mapped.application_key || ''),
        application_version_reference: String(mapped.application_version_reference || ''),
        role_key: String(mapped.role_key || ''),
        name: String(mapped.name || ''),
        usage_kind: 'required' as const,
        mapping_state: 'needs_review' as const,
        display_order,
      }
    }))
    const supportedRoles = Array.isArray(projection.payload.supported_roles) ? projection.payload.supported_roles : []
    setSupportedBusinessRoleKey(String((supportedRoles[0] as Record<string, unknown> | undefined)?.role_key || ''))
    const agentActor = projection.payload.agent_actor as Record<string, unknown> | null | undefined
    setNonHumanKey(projectedKind.endsWith('_agent') ? String(agentActor?.actor_key || '') : '')
    setNonHumanName(projectedKind.endsWith('_agent') ? String(agentActor?.name || '') : '')
  }
  const selectedApplicationRoleUsage = (item: ModelObject): 'required' | 'supporting' | null => {
    const projection = item.metadata_values.definition_projection as DefinitionProjection
    return applicationRoles.find((role) => role.application_key === projection.payload.application_key && role.role_key === projection.payload.role_key)?.usage_kind || null
  }
  const setSuggestedApplicationRole = (item: ModelObject, usage: 'required' | 'supporting' | null) => {
    const projection = item.metadata_values.definition_projection as DefinitionProjection
    const retained = applicationRoles.filter((role) => role.application_key !== projection.payload.application_key || role.role_key !== projection.payload.role_key)
    if (usage) retained.push({
      application_key: String(projection.payload.application_key || ''),
      application_version_reference: String(projection.payload.application_version_reference || ''),
      role_key: String(projection.payload.role_key || ''),
      name: item.name,
      usage_kind: usage,
      mapping_state: 'draft',
      display_order: retained.length,
    })
    setApplicationRoles(retained.map((role, display_order) => ({ ...role, display_order })))
    setMappingState('draft')
  }
  const updateApplicationRole = (index: number, update: Partial<LaneApplicationRoleBinding>) => {
    setApplicationRoles((current) => current.map((role, roleIndex) => roleIndex === index ? { ...role, ...update } : role))
    if (!isDatabaseLinkedActor) setMappingState('draft')
  }
  const removeApplicationRole = (index: number) => {
    setApplicationRoles((current) => current.filter((_, roleIndex) => roleIndex !== index).map((role, display_order) => ({ ...role, display_order })))
    if (!isDatabaseLinkedActor) setMappingState('draft')
  }
  const moveApplicationRole = (index: number, offset: -1 | 1) => {
    setApplicationRoles((current) => {
      const destination = index + offset
      if (destination < 0 || destination >= current.length) return current
      const reordered = [...current]
      const [role] = reordered.splice(index, 1)
      reordered.splice(destination, 0, role)
      return reordered.map((item, display_order) => ({ ...item, display_order }))
    })
    if (!isDatabaseLinkedActor) setMappingState('draft')
  }
  const addApplicationRole = () => {
    setApplicationRoles((current) => [...current, {
      application_key: '', application_version_reference: '', role_key: '', name: '',
      usage_kind: 'supporting', mapping_state: 'draft', display_order: current.length,
    }])
    setMappingState('draft')
  }
  const selectedCatalogueItem = projectedCatalogueProcesses.find((item) => item.id === selectedCatalogueItemId)
  const selectedCatalogueProjection = selectedCatalogueItem?.metadata_values.definition_projection as DefinitionProjection | undefined
  const catalogueBinding: BpmnProcessCatalogueBindingV1 | null = selectedCatalogueProjection ? {
    schema_version: 1,
    source_id: selectedCatalogueProjection.source_id,
    identity_id: selectedCatalogueProjection.identity_id,
    revision_id: selectedCatalogueProjection.current_revision_id,
    semantic_key: selectedCatalogueProjection.semantic_key,
    source_version: selectedCatalogueProjection.source_version,
    semantic_digest: selectedCatalogueProjection.semantic_digest,
    digest_contract_version: selectedCatalogueProjection.digest_contract_version,
    catalogue_key: String(selectedCatalogueProjection.payload.catalogue_key || ''),
    service_key: String(selectedCatalogueProjection.payload.service_key || ''),
    process_definition_key: String(selectedCatalogueProjection.payload.process_definition_key || '') || null,
    process_definition_version: String(selectedCatalogueProjection.payload.process_definition_version || '') || null,
    process_definition_digest: String(selectedCatalogueProjection.payload.process_definition_digest || '') || null,
  } : initialCatalogueBinding || null
  useEffect(() => {
    headingRef.current?.focus()
    return () => openerRef.current?.focus()
  }, [])

  const handleDialogKeyDown = (event: KeyboardEvent<HTMLFormElement>) => {
    if (event.key === 'Escape' && !saving) {
      event.preventDefault()
      onClose()
      return
    }
    if (event.key !== 'Tab') return
    const focusable = Array.from(formRef.current?.querySelectorAll<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
    ) || [])
    if (!focusable.length) return
    const first = focusable[0]
    const last = focusable[focusable.length - 1]
    if (event.shiftKey && (document.activeElement === first || document.activeElement === headingRef.current)) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault()
      first.focus()
    }
  }
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setError('')
    setSaving(true)
    try {
      let actorBinding: BpmnLaneActorBindingV1 | null = null
      let agentBinding: BpmnAgentActivityBindingV3 | null = null
      if (node.node_type === 'bpmnLane' && actorEnabled) {
        if (mappingState === 'verified' && invalidApplicationRoles.length > 0) {
          throw new Error('Remove or replace application roles that are not mapped to the selected business role before verification.')
        }
        const savedApplicationRoles = applicationRoles.map((role, index) => {
          const application_key = role.application_key.trim()
          const application_version_reference = role.application_version_reference.trim()
          const role_key = role.role_key.trim()
          const roleName = role.name.trim()
          if (!application_key || !application_version_reference || !role_key || !roleName) throw new Error(`Complete the name and technical identifiers for application role ${index + 1}.`)
          return { ...role, application_key, application_version_reference, role_key, name: roleName, mapping_state: role.source_reference?.kind === 'linked_record' ? role.mapping_state : mappingState, display_order: index }
        })
        const secondaryResponsibilities = secondaryLines.split('\n').map((line) => line.trim()).filter(Boolean).map((line, index) => {
          const [role_key, version, roleName, responsibility] = line.split('|').map((value) => value.trim())
          if (!role_key || !Number.isInteger(Number(version)) || Number(version) < 1 || !roleName || !['approver', 'consulted', 'informed'].includes(responsibility)) throw new Error(`Secondary responsibility line ${index + 1} must contain role key | version | role name | approver, consulted or informed.`)
          return { role_key, role_version: Number(version), name: roleName, responsibility_kind: responsibility as 'approver' | 'consulted' | 'informed', mapping_state: mappingState, display_order: index }
        })
        let sourceReference = selectedBusinessProjection ? {
          kind: platform.definition,
          locator: selectedBusinessProjection.semantic_key,
          digest: selectedBusinessProjection.semantic_digest,
          source_id: selectedBusinessProjection.source_id,
          identity_id: selectedBusinessProjection.identity_id,
          revision_id: selectedBusinessProjection.current_revision_id,
          semantic_key: selectedBusinessProjection.semantic_key,
          source_version: selectedBusinessProjection.source_version,
          digest_contract_version: selectedBusinessProjection.digest_contract_version,
        } : initialActor?.source_reference || { kind: 'manual' as const, locator: 'lane-editor' }
        if (actorKind === 'human' || actorKind === 'agent') {
          if (!releaseKey || !Number.isInteger(Number(releaseVersion)) || Number(releaseVersion) < 1 || !/^sha256:[0-9a-f]{64}$/.test(releaseDigest)) throw new Error('Enter an exact role release key, positive version and sha256 digest.')
          if (!businessRoleKey || !Number.isInteger(Number(businessRoleVersion)) || Number(businessRoleVersion) < 1 || !businessRoleName.trim()) throw new Error('Enter the primary business role key, version and name.')
          if (actorKind === 'agent' && (!effectiveBusinessRoleKind.endsWith('_agent') || !supportedBusinessRoleKey.trim())) throw new Error('Select an agent role kind and enter its accountable supported business role key.')
        }
        if (actorKind !== 'human' && (!nonHumanKey || !nonHumanName.trim())) throw new Error('Enter the non-human actor key and name.')
        const roleBearingActor = actorKind === 'human' || actorKind === 'agent'
        actorBinding = {
          schema_version: 1,
          actor_kind: actorKind,
          mapping_state: mappingState,
          source_reference: sourceReference,
          role_release: roleBearingActor ? { release_key: releaseKey, version: Number(releaseVersion), content_digest: releaseDigest } : null,
          primary_business_role: roleBearingActor ? { role_key: businessRoleKey, role_version: Number(businessRoleVersion), name: businessRoleName.trim(), ...(actorKind === 'agent' ? { kind: effectiveBusinessRoleKind } : {}) } : null,
          supported_business_role_key: actorKind === 'agent' ? supportedBusinessRoleKey.trim() : null,
          application_roles: roleBearingActor ? savedApplicationRoles : [],
          secondary_responsibilities: actorKind === 'human' ? secondaryResponsibilities : [],
          non_human_actor: actorKind === 'human' ? null : { actor_key: nonHumanKey, name: nonHumanName.trim() },
          participant_affiliation: initialActor?.participant_affiliation || null,
        }
        const sourceContentChanged = Boolean(!catalogueRoleLocked && initialActor && actorContentSignature(actorBinding) !== actorContentSignature(initialActor))
        if (sourceContentChanged) {
          const effectiveState = mappingState === 'verified' ? 'needs_review' : mappingState
          sourceReference = selectedBusinessProjection || isDatabaseLinkedActor
            ? sourceReference
            : { kind: 'manual', locator: 'lane-editor', digest: null }
          actorBinding = {
            ...actorBinding,
            mapping_state: effectiveState,
            source_reference: sourceReference,
            application_roles: actorBinding.application_roles.map((role) => ({
              ...role,
              mapping_state: role.source_reference?.kind === 'linked_record' ? role.mapping_state : effectiveState,
            })),
            secondary_responsibilities: actorBinding.secondary_responsibilities.map((role) => ({ ...role, mapping_state: effectiveState })),
          }
        }
        if (catalogueSelectionMissing) actorBinding.mapping_state = 'needs_review'
        if (actorBinding.mapping_state === 'verified' && (sourceReference.kind === 'manual' || !sourceReference.digest)) throw new Error('A verified mapping requires a non-manual source reference and digest.')
      }
      if (agentActivity && agentClassification) agentBinding = { schema_version: 3, agent_classification: agentClassification }
      const backdrop = formRef.current?.parentElement
      if (backdrop) backdrop.style.display = 'none'
      await onSave({
        nodeType,
        name: editingPrimaryPool ? String(node.label.text || '').trim() : name.trim(),
        ...(editingPrimaryPool ? { participantName: participantName.trim() } : {}),
        subtype,
        ...(node.node_type === 'bpmnLane' && (actorEnabled || initialActor) ? { actorBinding } : {}),
        ...(node.node_type === 'bpmnLane' && (actorEnabled || initialActor) && (actorKind === 'human' || actorKind === 'agent') ? {
          actorBindingSourceRevisionId: selectedBusinessProjection?.current_revision_id
            || (initialActor?.source_reference?.kind === platform.definition ? initialActor.source_reference.revision_id || null : null),
        } : {}),
        ...((agentActivity || initialAgent) && (agentClassification || initialAgent) ? { agentBinding } : {}),
        ...(editingProcess && (viewKind || initialView) ? { viewBinding: viewKind ? {
          schema_version: 1, view_kind: viewKind as 'business_responsibility' | 'execution_detail',
          lane_basis: viewKind === 'business_responsibility' ? 'business_responsibility' : 'execution_actor',
        } : null } : {}),
        ...(editingProcess && (selectedCatalogueItemId || initialCatalogueBinding) ? { catalogueBinding } : {}),
      })
      onClose()
    } catch (reason) {
      formRef.current?.parentElement?.style.removeProperty('display')
      setError((reason as Error).message || 'The BPMN element could not be saved.')
    } finally {
      setSaving(false)
    }
  }
  return <div className="dialog-backdrop" onMouseDown={(event) => event.target === event.currentTarget && !saving && onClose()}>
    <form ref={formRef} className="insert-dialog bpmn-content-dialog" role="dialog" aria-modal="true" aria-labelledby="bpmn-edit-title" onKeyDown={handleDialogKeyDown} onSubmit={(event) => void submit(event)}>
      <header className="bpmn-dialog__header"><div><span>BPMN process map</span><h2 ref={headingRef} tabIndex={-1} id="bpmn-edit-title">{editingProcess ? 'Edit process' : editingPool ? 'Edit pool' : 'Edit BPMN element'}</h2></div><button type="button" aria-label="Close" disabled={saving} onClick={onClose}>×</button></header>
      <div className="bpmn-dialog__fields">
        {!editingPrimaryPool && <label>{editingProcess ? 'Process title' : editingPool ? 'Participant / pool name' : node.node_type === 'bpmnGroup' ? 'Stage name' : 'Name'}<input aria-label={editingProcess ? 'Process title' : 'BPMN element name'} list={editingPool && definitionLibraryEnabled ? 'library-pool-name-suggestions' : undefined} value={name} onChange={(event) => setName(event.target.value)} maxLength={200} />{editingPool && definitionLibraryEnabled && <span className="create-item-dialog__field-help bpmn-dialog__guidance">Suggested names: Client roles, Platform roles, MSP roles, or Third-party roles. You can still enter another participant name when it is clearer.</span>}{agentActivity && <span className="create-item-dialog__field-help bpmn-dialog__guidance">Name the business action only. Put deterministic or non-deterministic AI in Classification, not in the task name.</span>}</label>}
        {editingPrimaryPool && <label>Participant / pool name<input aria-label="BPMN primary pool label" list={definitionLibraryEnabled ? 'library-pool-name-suggestions' : undefined} value={participantName} onChange={(event) => setParticipantName(event.target.value)} maxLength={200} /><span className="create-item-dialog__field-help bpmn-dialog__guidance">Name the team, organisation, system, or external party represented by this pool.</span></label>}
        {editingPrimaryPool && !participantName.trim() && <p role="status">This pool name can be saved as a draft. Enter who it represents before validating.</p>}
        {editingPool && definitionLibraryEnabled && <datalist id="library-pool-name-suggestions"><option value="Client roles" /><option value="Platform roles" /><option value="MSP roles" /><option value="Third-party roles" /></datalist>}
        {!structural && <label>Element type<select aria-label="BPMN element type" value={nodeType} onChange={(event) => {
          const nextType = event.target.value as BpmnNodeKind
          const nextSubtype = nextType === 'bpmnTask' ? 'task' : ''
          setNodeType(nextType)
          setSubtype(nextSubtype)
        }}>
          {EDITABLE_TYPES.map((item) => <option key={item.kind} value={item.kind}>{item.label}</option>)}
        </select></label>}
        {options.length > 0 && <label>{nodeType === 'bpmnTask' ? 'Task type' : nodeType === 'bpmnGateway' ? 'Gateway type' : 'Event definition'}<select aria-label="BPMN subtype" value={subtype || options[0][0]} onChange={(event) => {
          const nextSubtype = event.target.value
          setSubtype(nextSubtype)
        }}>
          {options.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>}
      </div>
      {editingProcess && <section className="bpmn-lane-context" aria-labelledby="bpmn-view-title">
        <div className="bpmn-lane-context__heading"><h3 id="bpmn-view-title">Lane meaning</h3><p>Choose whether lanes show business responsibility or execution actors.</p></div>
        <label>Process view<select aria-label="Process view" value={viewKind} onChange={(event) => setViewKind(event.target.value)}><option value="">Not specified</option><option value="business_responsibility">Business responsibility</option><option value="execution_detail">Execution actors</option></select></label>
      </section>}
      {editingProcess && projectedCatalogueProcesses.length > 0 && <section className="bpmn-lane-context" aria-labelledby="bpmn-catalogue-binding-title">
        <div className="bpmn-lane-context__heading"><h3 id="bpmn-catalogue-binding-title">Service Catalogue origin</h3><p>Bind this process to the exact service and process revision in the definition library. This traceability link does not grant access.</p></div>
        <label>Service and process<select aria-label="Service Catalogue process" value={selectedCatalogueItemId} onChange={(event) => setSelectedCatalogueItemId(event.target.value)}><option value="">Choose a published service process</option>{projectedCatalogueProcesses.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
      </section>}
      {node.node_type === 'bpmnLane' && <section className="bpmn-lane-context" aria-labelledby="bpmn-lane-actor-title">
        <div className="bpmn-lane-context__heading"><h3 id="bpmn-lane-actor-title">Lane actor</h3><p>The actor mapping explains responsibility and does not grant access.</p></div>
        {laneSourceWarning && <p className="error" role="alert">{laneSourceWarning}</p>}
        <label><input type="checkbox" checked={actorEnabled} onChange={(event) => setActorEnabled(event.target.checked)} /> Attach typed actor information</label>
        {actorEnabled && <div className="bpmn-dialog__fields">
          <label>Actor kind<select value={actorKind} onChange={(event) => { setActorKind(event.target.value as LaneActorKind); setSelectedBusinessRoleId('') }}><option value="human">Human business role</option><option value="system">System</option><option value="agent">Agent</option><option value="external">External participant</option></select></label>
          <label>Mapping state<select value={mappingState} disabled={catalogueRoleLocked} onChange={(event) => setMappingState(event.target.value as LaneActorMappingState)}><option value="draft">Draft</option><option value="needs_review">Needs review</option>{initialActor?.source_reference?.kind !== 'manual' && initialActor?.source_reference?.digest && <option value="verified">Verified</option>}<option value="retired">Retired</option></select></label>
              {catalogueSelectionMissing && <p role="status" className="create-item-dialog__field-help">This assignment can be saved as a draft. Choose a catalogue role before validating it.</p>}
          {actorKind === 'human' || actorKind === 'agent' ? <>
            {availableProjectedBusinessRoles.length > 0 && <>
              <label>Search Role Manager<input value={roleSearch} onChange={(event) => setRoleSearch(event.target.value)} placeholder="Role name or key" /></label>
              <label>Business role catalogue<select value={selectedBusinessRoleId} onChange={(event) => chooseBusinessRole(event.target.value)}><option value="">{catalogueRoleBindingRequired ? 'Choose a Role Manager role' : 'Enter a role manually'}</option>{projectedBusinessRoles.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select><span className="create-item-dialog__field-help">The lane pins this exact definition-library role revision. A newer revision is shown as an update and does not silently change the map.</span></label>
            </>}
            <label>Business role name<input value={businessRoleName} readOnly={catalogueRoleLocked} onChange={(event) => setBusinessRoleName(event.target.value)} /></label>
            {actorKind === 'agent' && <>
              <label>AI role kind<select value={effectiveBusinessRoleKind} disabled={catalogueRoleLocked} onChange={(event) => setBusinessRoleKind(event.target.value)}><option value={platform.agentRole}>Platform agent</option><option value="msp_agent">MSP agent</option><option value="client_agent">Client agent</option><option value="third_party_agent">Third-party agent</option></select></label>
              <label>Accountable human role key<input value={supportedBusinessRoleKey} readOnly={catalogueRoleLocked} onChange={(event) => setSupportedBusinessRoleKey(event.target.value)} /></label>
              <label>Agent capability key<input value={nonHumanKey} readOnly={catalogueRoleLocked} onChange={(event) => setNonHumanKey(event.target.value)} /></label>
              <label>Agent capability name<input value={nonHumanName} readOnly={catalogueRoleLocked} onChange={(event) => setNonHumanName(event.target.value)} /></label>
            </>}
            <fieldset className="bpmn-application-roles"><legend>Application roles ({applicationRoles.length})</legend>
              <p className="bpmn-dialog__guidance">Choose the application roles used by this business role. Technical identifiers are kept separately below.</p>
              {applicationRoles.length ? <div className="bpmn-application-roles__list">{applicationRoles.map((role, index) => <div className="bpmn-application-role-row" key={`${role.application_key}:${role.role_key}:${index}`}>
                <label>Application role name<input aria-label={`Application role ${index + 1} name`} value={role.name} readOnly={catalogueRoleLocked} onChange={(event) => updateApplicationRole(index, { name: event.target.value })} /></label>
                <label>Use<select aria-label={`Use of application role ${index + 1}`} value={role.usage_kind} onChange={(event) => updateApplicationRole(index, { usage_kind: event.target.value as 'required' | 'supporting' })}><option value="required">Required</option><option value="supporting">Supporting</option></select></label>
                {!catalogueRoleLocked && <><span className="bpmn-application-role-row__order"><button type="button" disabled={index === 0} aria-label={`Move ${laneApplicationRoleName(role)} up`} onClick={() => moveApplicationRole(index, -1)}>↑</button><button type="button" disabled={index === applicationRoles.length - 1} aria-label={`Move ${laneApplicationRoleName(role)} down`} onClick={() => moveApplicationRole(index, 1)}>↓</button></span>
                <button type="button" className="bpmn-application-role-row__remove" aria-label={`Remove ${laneApplicationRoleName(role)}`} onClick={() => removeApplicationRole(index)}>Remove</button></>}
              </div>)}</div> : <p>No application roles assigned</p>}
              {!catalogueRoleLocked && <button type="button" className="bpmn-application-roles__add" onClick={addApplicationRole}>Add application role</button>}
            </fieldset>
            {!catalogueRoleLocked && suggestedApplicationRoles.length > 0 && <fieldset><legend>Mapped application-role suggestions</legend>{suggestedApplicationRoles.map((item) => {
              const usage = selectedApplicationRoleUsage(item)
              return <label key={item.id}><input type="checkbox" checked={usage !== null} onChange={(event) => setSuggestedApplicationRole(item, event.target.checked ? 'supporting' : null)} /> {item.name}{usage && <select aria-label={`Use of ${item.name}`} value={usage} onChange={(event) => setSuggestedApplicationRole(item, event.target.value as 'required' | 'supporting')}><option value="required">Required</option><option value="supporting">Supporting</option></select>}</label>
            })}</fieldset>}
            {invalidApplicationRoles.length > 0 && <p className="error" role="alert">{invalidApplicationRoles.length} existing application-role selection{invalidApplicationRoles.length === 1 ? ' is' : 's are'} not mapped to the selected business role. Remove or replace the flagged selection before verifying this lane.</p>}
            <details className="bpmn-technical-details"><summary>Show technical identifiers and metadata</summary><div className="bpmn-dialog__fields">
              <label>Role release key<input value={releaseKey} readOnly={catalogueRoleLocked} onChange={(event) => setReleaseKey(event.target.value)} /></label>
              <label>Role release version<input type="number" min="1" value={releaseVersion} readOnly={catalogueRoleLocked} onChange={(event) => setReleaseVersion(event.target.value)} /></label>
              <label>Role release digest<input placeholder="sha256:..." value={releaseDigest} readOnly={catalogueRoleLocked} onChange={(event) => setReleaseDigest(event.target.value)} /></label>
              <label>Business role key<input value={businessRoleKey} readOnly={catalogueRoleLocked} onChange={(event) => setBusinessRoleKey(event.target.value)} /></label>
              <label>Business role version<input type="number" min="1" value={businessRoleVersion} readOnly={catalogueRoleLocked} onChange={(event) => setBusinessRoleVersion(event.target.value)} /></label>
            </div>
              {applicationRoles.map((role, index) => <section className="bpmn-application-role-technical" key={`${role.application_key}:${role.role_key}:${index}:technical`}><h4>{laneApplicationRoleName(role)}</h4><div className="bpmn-dialog__fields">
                <label>Application key<input aria-label={`Application role ${index + 1} application key`} value={role.application_key} readOnly={catalogueRoleLocked} onChange={(event) => updateApplicationRole(index, { application_key: event.target.value })} /></label>
                <label>Application version<input aria-label={`Application role ${index + 1} application version`} value={role.application_version_reference} readOnly={catalogueRoleLocked} onChange={(event) => updateApplicationRole(index, { application_version_reference: event.target.value })} /></label>
                <label>Role key<input aria-label={`Application role ${index + 1} role key`} value={role.role_key} readOnly={catalogueRoleLocked} onChange={(event) => updateApplicationRole(index, { role_key: event.target.value })} /></label>
              </div></section>)}
              {actorKind === 'human' && <label>Secondary responsibilities<textarea rows={3} value={secondaryLines} onChange={(event) => setSecondaryLines(event.target.value)} placeholder="role key | version | role name | consulted" /><span className="create-item-dialog__field-help">One role per line. Use approver, consulted or informed.</span></label>}
            </details>
          </> : <>
            <label>Actor key<input value={nonHumanKey} onChange={(event) => setNonHumanKey(event.target.value)} /></label>
            <label>Actor name<input value={nonHumanName} onChange={(event) => setNonHumanName(event.target.value)} /></label>
          </>}
        </div>}
      </section>}
      {agentActivity && <section className="bpmn-lane-context" aria-labelledby="bpmn-agent-title">
        <div className="bpmn-lane-context__heading"><h3 id="bpmn-agent-title">Execution classification</h3><p>Optionally identify deterministic processing or non-deterministic AI without changing the business task name.</p></div>
        <label>Classification<select value={agentClassification} onChange={(event) => setAgentClassification(event.target.value as '' | 'deterministic' | 'non-deterministic')}><option value="">Human activity or not classified</option><option value="deterministic">Deterministic</option><option value="non-deterministic">Non-deterministic AI</option></select></label>
      </section>}
      {error && <p className="error" role="alert">{error}</p>}
      <footer><button type="button" disabled={saving} onClick={onClose}>Cancel</button><button className="primary-button" disabled={saving}>{saving ? 'Saving…' : editingProcess ? 'Save process' : editingPool ? 'Save pool' : 'Save element'}</button></footer>
    </form>
  </div>
}
