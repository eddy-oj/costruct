export type ID = string
export type ToolName = 'space' | 'select' | 'text' | 'rect' | 'circle' | 'line' | 'arrow' | 'pencil' | 'hand'
export type BpmnNodeKind =
  | 'bpmnContainer'
  | 'bpmnPool'
  | 'bpmnLane'
  | 'bpmnTask'
  | 'bpmnSubProcess'
  | 'bpmnCallActivity'
  | 'bpmnStartEvent'
  | 'bpmnBoundaryEvent'
  | 'bpmnIntermediateEvent'
  | 'bpmnEndEvent'
  | 'bpmnGateway'
  | 'bpmnDataObject'
  | 'bpmnDataStore'
  | 'bpmnDataInput'
  | 'bpmnDataOutput'
  | 'bpmnAnnotation'
  | 'bpmnGroup'
  | 'bpmnConversation'
  | 'bpmnSubConversation'
  | 'bpmnCallConversation'
export type BpmnFlowKind =
  | 'sequence'
  | 'message'
  | 'association'
  | 'data_input'
  | 'data_output'
  | 'conversation_link'
export type DbmlNodeKind = 'dbmlDatabase' | 'dbmlTableGroup' | 'dbmlTable'
export type NodeKind = 'rect' | 'circle' | 'icon' | 'image' | 'text' | 'code' | 'container' | 'ink' | 'timeline' | 'combinedTimelineView' | BpmnNodeKind | DbmlNodeKind
export type TimelineMode = 'timeline' | 'table' | 'both'
export type CombinedTimelineGrouping = 'source' | 'none'
export type TimelineHierarchyFilter = 'all' | `level:${number}`
export type TimelineLaneHierarchyFilter = 'all' | `level:${number}`
export type TimelineSortMode = 'outline' | 'start_asc' | 'start_desc'
export type NodeTextHorizontalAlignment = 'left' | 'center' | 'right'
export type NodeTextVerticalAlignment = 'top' | 'middle' | 'bottom'

export type ContentLink = {
  id: ID
  label: string
  kind: 'board' | 'process' | 'url'
  boardId?: ID
  nodeId?: ID
  url?: string
}

export type BoardSummary = {
  id: ID
  project_id: ID
  folder_id: ID | null
  name: string
  revision: number
  effective_permission?: ContentPermission
  shared_via_override?: boolean
}

export interface BpmnGovernanceParameterRelease {
  version: 1
  elementXmlId: string
  controlKey: string
  controlVersion: number
  processVersion: string
  parameterReleaseId: ID
  parameterSha256: string
  effectiveFrom: string
  effectiveTo: string
  parameterSchema: Record<string, unknown>
  parameterValues: Record<string, unknown>
}

export type ControlParameterType = 'string' | 'boolean' | 'integer' | 'decimal' | 'money' | 'date' | 'closed_list'

export interface ControlParameterDefinition {
  key: string
  label: string
  type: ControlParameterType
  required: boolean
  description: string
  allowedValues?: string[]
  currencyParameterKey?: string
}

export interface LegacyControlDefinitionRelease {
  contract: 'costruct.control-definition.v1'
  controlKey: string
  version: number
  bpmn: { processId: string; processVersion: string; elementId: string }
  controlType: 'purchase_approval_threshold'
  purpose: string
  parameterDefinitions: ControlParameterDefinition[]
  routingTemplate: {
    kind: 'threshold'
    amountParameter: 'threshold_amount_minor_units'
    currencyParameter: 'currency'
    boundaryParameter: 'threshold_boundary'
    belowThresholdRouteParameter: 'below_threshold_route'
    thresholdRoute: 'client_approval'
  }
  evidenceRequirements: string[]
  ownershipRequirements: string[]
  nonOperationalExamples: {
    label: 'Non-operational designer example'
    values: Record<string, string | number | boolean | null>
  }
  definitionDigest: string | null
  publicationState: 'draft' | 'published'
  publishedAt: string | null
}

export type ControlValueType = 'number' | 'text' | 'date' | 'boolean' | 'list'
export type ControlRuleOperator = 'lt' | 'gt' | 'eq' | 'ne' | 'lte' | 'gte' | 'in' | 'not_in'

export interface ControlParameterRule {
  id: string
  name: string
  valueType: ControlValueType
  operator: ControlRuleOperator
  // Decimal strings preserve the user's precision through storage and comparison.
  value: string | boolean | string[] | null
  unitCode: string | null
  currencyCode: string | null
}

export interface GenericControlDefinitionRelease {
  contract: 'costruct.control-definition.v2'
  controlKey: string
  version: number
  bpmn: { processId: string; processVersion: string; elementId: string }
  controlType: 'parameter_rules'
  name: string
  purpose: string
  match: 'all' | 'any'
  parameters: ControlParameterRule[]
  evidenceRequirements: string[]
  ownershipRequirements: string[]
  definitionDigest: string | null
  publicationState: 'draft' | 'published'
  publishedAt: string | null
  legacyDefinition?: LegacyControlDefinitionRelease
}

export type ControlDefinitionRelease = LegacyControlDefinitionRelease | GenericControlDefinitionRelease

export type ControlInstanceGeographyMode = 'none' | 'regions' | 'global'

export interface ControlInstanceScope {
  geographyMode: ControlInstanceGeographyMode
  regions: string[]
  client: string | null
  engagement: string | null
}

export interface ControlInstanceParameterOverride {
  parameterId: string
  value: ControlParameterRule['value']
  unitCode: string | null
  currencyCode: string | null
}

export interface BpmnControlInstance {
  contract: 'costruct.control-instance.v1'
  id: ID
  revision: number
  controlKey: string
  controlVersion: number
  definitionDigest: string
  baseParameters: ControlParameterRule[]
  scope: ControlInstanceScope
  overrides: ControlInstanceParameterOverride[]
  effectiveFrom: string | null
  effectiveTo: string | null
  createdAt: string
  updatedAt: string
}

export interface BpmnFinancialControl {
  id: ID
  control_id: string
  name: string
  description: string
  owner_user_id: ID | null
  owner_label: string
  frequency: string
  risk_level: 'low' | 'medium' | 'high' | 'critical'
  evidence_url: string
  status: 'draft' | 'active' | 'inactive' | 'deficient' | 'remediating'
  key_control: boolean
  control_type: 'preventive' | 'detective'
  execution_type: 'manual' | 'automated'
  assertions: string[]
  testing_status: 'not_tested' | 'in_progress' | 'passed' | 'failed'
  last_tested_date: string
  control_instances?: BpmnControlInstance[]
  _costruct_governance_release?: BpmnGovernanceParameterRelease
  _costruct_control_definition?: ControlDefinitionRelease
}

export interface BpmnControlsAccess {
  enabled: boolean
  authorized_user_ids: ID[]
}

export interface Camera {
  focusX: number
  focusY: number
  zoom: number
  pitch: number
  distance: number
  panX: number
  panY: number
  yaw: number
}

export interface Layer {
  id: ID
  name: string
  color?: string
  hidden?: boolean
  isDefault?: boolean
}

export interface ModelObject {
  id: ID
  project_id: ID
  folder_id: ID | null
  object_type: string
  name: string
  metadata_values: Record<string, unknown>
  timeline_id?: ID | null
  timeline_ids?: ID[]
  timeline_model_object_ids?: ID[]
  bpmn_process_model_object_id?: ID | null
  dbml_database_model_object_id?: ID | null
  dbml_table_group_model_object_id?: ID | null
  created_at: string
  updated_at: string
  effective_permission?: ContentPermission
}

export interface ModelObjectSummary {
  id: ID
  name: string
  object_type: string
  folder_id: ID | null
  effective_permission: ContentPermission
}

export interface ModelObjectSummaryPage {
  items: ModelObjectSummary[]
  next_cursor: string | null
}

export interface ViewportPaintRequest {
  board_revision: number
  camera: Partial<Camera>
  viewport: { left: number; top: number; right: number; bottom: number }
  known_chunk_ids: ID[]
  overscan?: number
}

export interface ViewportPaintResponse {
  revision: number
  chunks: Array<{
    id: ID
    bounds: { left: number; top: number; right: number; bottom: number }
    nodes: CanvasNode[]
    edges: CanvasEdge[]
  }>
  next_cursor: string | null
}

export type DefinitionKind = 'catalogue_item' | 'business_role' | 'application_role'

export interface DefinitionProjection {
  source_id: ID
  identity_id: ID
  definition_kind: DefinitionKind
  semantic_key: string
  current_revision_id: ID
  source_revision_id: string
  source_release_id: string
  source_version: string
  semantic_digest: string
  digest_contract_version: number
  verification_state: 'verified' | 'source_missing' | 'cannot_verify'
  source_lifecycle: string
  tombstone: boolean
  available_for_new_placement: boolean
  successor_identity_id: ID | null
  payload: Record<string, unknown>
}

export interface DefinitionSource {
  id: ID
  project_id: ID
  name: string
  endpoint_url: string
  trusted_key_id: string
  state: 'active' | 'retired'
  auto_sync: boolean
  role_binding_policy?: 'catalogue_optional' | 'catalogue_required'
  source_instance: string | null
  last_attempted_at: string | null
  last_succeeded_at: string | null
  last_snapshot_digest: string | null
  verification_state: 'verified' | 'cannot_verify'
  last_error: string
  created_at: string
  updated_at: string
}

export type DefinitionPlacementStatus = 'current' | 'renamed' | 'update_available' | 'superseded' | 'withdrawn' | 'source_missing' | 'cannot_verify'

export interface DefinitionPlacementStatusView {
  canvas_node_id: ID
  source_id: ID
  identity_id: ID
  revision_id: ID
  current_revision_id: ID | null
  status: DefinitionPlacementStatus
  canonical_name: string
  canonical_name_at_pin: string
  successor_identity_id: ID | null
}

export interface ModelObjectFolder {
  root_group?: 'bpmn' | null
  id: ID
  project_id: ID
  parent_folder_id: ID | null
  name: string
  sort_order: number
  created_at: string
  updated_at: string
  effective_permission?: ContentPermission
  shared_via_override?: boolean
  /** Items filed directly in this folder, as Explorer lists them. */
  item_count?: number
}

/** Everything a recursive item-folder delete would remove. */
export interface ModelObjectFolderDeletePreview {
  folder_id: ID
  folder_name: string
  nested_folder_count: number
  item_count: number
  items_by_type: Array<{ object_type: string; count: number }>
  bpmn_processes: Array<{ id: ID; name: string; boards: string[]; board_ids: ID[] }>
  boards_affected: string[]
  /** Parts of the removed processes filed outside this folder; they go too. */
  outside_item_count: number
  outside_items_by_type: Array<{ object_type: string; count: number }>
  /** Parts of BPMN processes filed elsewhere; these block the delete. */
  blocked: Array<{ id: ID; name: string; object_type: string; process_name: string }>
}

export interface BoardFolder extends ModelObjectFolder {}

export type DatabaseEngine = 'postgresql' | 'mysql' | 'sqlite' | 'sqlserver'
export type DatabaseEnvironment = 'local' | 'development' | 'test' | 'staging' | 'production'

export interface DatabaseRoleTableMapping {
  schema_name: string
  table_name: string
  role_kind: 'business_role' | 'application_role'
  display_name_column: string
}

export interface DatabaseConnectionConfig {
  host: string
  port: number | null
  database: string
  username: string
  password: string
  ssl: boolean
  file_path: string
  driver: string
  trust_server_certificate: boolean
}

export interface DatabaseInstance {
  id: ID
  project_id: ID
  database_model_object_id: ID
  name: string
  environment: DatabaseEnvironment
  engine: DatabaseEngine
  status: 'not_checked' | 'connected' | 'drift' | 'unavailable'
  last_error: string
  last_checked_at: string | null
  schema_summary: {
    model_table_count?: number
    instance_table_count?: number
    matching_table_count?: number
    changed_table_count?: number
    missing_table_count?: number
    additional_table_count?: number
    drift?: boolean
    differences?: {
      changed_tables: string[]
      missing_tables: string[]
      additional_tables: string[]
      table_details?: Record<string, {
        missing_columns: string[]
        additional_columns: string[]
        changed_columns: Array<{ column: string; changes: Array<{ field: 'data_type' | 'nullable' | 'primary_key'; model: unknown; instance: unknown }> }>
      }>
    }
  }
  record_browsing_enabled?: boolean
  record_browsing_policy?: Record<string, string[]>
  role_table_mappings?: DatabaseRoleTableMapping[]
  location: string
  database_name: string
  created_at: string
  updated_at: string
}

export interface DatabaseTable {
  schema_name: string
  table_name: string
  qualified_name: string
  columns: Array<{ name: string; data_type: string; nullable: boolean; primary_key: boolean }>
  primary_key: string[]
}

export interface DatabaseRecordPage {
  columns: Array<{ name: string; data_type: string; primary_key: boolean }>
  primary_key: string[]
  rows: Array<Record<string, unknown>>
  offset: number
  limit: number
  total: number
}

export type CanvasNodeCornerRadius = number | 'pill'

export interface CanvasNodeStyle extends Record<string, unknown> {
  cornerRadius?: CanvasNodeCornerRadius
}

export type CanvasTitleBadgeShape = 'square' | 'circle' | 'pill'

/** A coloured marker drawn on the title line of a card, such as a number or a section tag. */
export interface CanvasTitleBadge {
  text: string
  shape: CanvasTitleBadgeShape
  fill: string
  textColor: string
}

export interface CanvasNode {
  id: ID
  model_object_id?: ID | null
  source_model_object_id?: ID | null
  board_id: ID
  node_type: NodeKind
  x: number
  y: number
  width: number
  height: number
  style: CanvasNodeStyle
  label: {
    text?: string
    anchor?: string
    offsetX?: number
    offsetY?: number
    rotation?: number
    fontSize?: number
    fontFamily?: string
    wrapText?: boolean
    textAlign?: NodeTextHorizontalAlignment
    verticalAlign?: NodeTextVerticalAlignment
    fontWeight?: 'normal' | 'bold'
    subtitle?: string
    subtitleFontSize?: number
    titleBadge?: CanvasTitleBadge
  }
  layer_index: number
  lift: number
  parent_node_id: ID | null
  locked: boolean
  hidden: boolean
  payload: Record<string, unknown>
  sort_order: number
  revision: number
  node_semantics?: 'model_object_placement' | 'canvas_annotation' | 'invalid_hybrid'
}

export type CanvasEdgeAnchorOffset = 0.25 | 0.5 | 0.75

export interface CanvasEdge {
  id: ID
  model_object_id?: ID | null
  board_id: ID
  source_node_id: ID | null
  target_node_id: ID | null
  source: { x?: number; y?: number; port?: string; offset?: CanvasEdgeAnchorOffset }
  target: { x?: number; y?: number; port?: string; offset?: CanvasEdgeAnchorOffset }
  waypoints: Array<{ x: number; y: number }>
  routing: 'straight' | 'smoothstep' | 'curved'
  style: Record<string, unknown>
  label: string
  directed: boolean
  rewirable: boolean
  sort_order: number
  revision: number
}

export interface BpmnProcessGraph {
  process: CanvasNode
  nodes: CanvasNode[]
  edges: CanvasEdge[]
  source_board_id: ID
}

export interface BpmnValidationFinding {
  code: string
  severity: 'error' | 'warning' | 'info'
  message: string
  element_refs: string[]
  suggested_fix: string
  data: Record<string, unknown>
}

export interface BpmnValidationReport {
  standard: 'BPMN 2.0.2'
  profile: string
  validation_scope: 'operational_authoring_profile'
  validator_version: string
  supported_element_matrix_version: string
  phase: 'pre_apply' | 'post_apply' | 'xml_di'
  valid: boolean
  error_count: number
  warning_count: number
  findings: BpmnValidationFinding[]
  validated_version_ref: string | null
  process_modeling_conformance_ready: boolean
  conformance_gap_codes: string[]
}

/** The server-owned source of truth for one BPMN process projection. */
export interface BpmnDefinition {
  id: ID
  processModelObjectId: ID
  standardVersion: string
  conformanceClass: 'process_modeling'
  revision: number
  semanticDocument: Record<string, unknown>
  normativeAuthority: {
    format: string | null
    occurrenceCount: number
    semanticSha256: string | null
    diagramSha256: string | null
    graphSha256: string | null
  } | null
  canonicalXml: string
  validationReport: Record<string, unknown>
  validatedVersionId: ID | null
  updatedAt: string
}

export type BpmnRouteSide = 'top' | 'right' | 'bottom' | 'left'

export interface BpmnSetDiEdgeRouteOperation {
  kind: 'set_di_edge_route'
  semantic_edge_key: string
  source_side: BpmnRouteSide
  source_offset: CanvasEdgeAnchorOffset
  target_side: BpmnRouteSide
  target_offset: CanvasEdgeAnchorOffset
  waypoints: Array<{ x: number; y: number }>
}

export interface BpmnRewireFlowOperation {
  kind: 'rewire_flow'
  semantic_edge_key: string
  source_node_key: string
  target_node_key: string
  source_side: BpmnRouteSide
  source_offset: CanvasEdgeAnchorOffset
  target_side: BpmnRouteSide
  target_offset: CanvasEdgeAnchorOffset
  waypoints: Array<{ x: number; y: number }>
}

export interface BpmnCreateFlowOperation {
  kind: 'create_flow'
  client_edge_id: ID
  flow_kind: 'sequence' | 'message' | 'association'
  source_node_key: string
  target_node_key: string
  source_side: BpmnRouteSide
  source_offset: CanvasEdgeAnchorOffset
  target_side: BpmnRouteSide
  target_offset: CanvasEdgeAnchorOffset
  waypoints: Array<{ x: number; y: number }>
  label: string
}

export interface BpmnCreateNodeOperation {
  kind: 'create_node'
  client_node_id: ID
  node_type: 'bpmnTask' | 'bpmnGateway' | 'bpmnStartEvent' | 'bpmnIntermediateEvent' | 'bpmnEndEvent' | 'bpmnDataObject' | 'bpmnAnnotation' | 'bpmnGroup' | 'bpmnSubProcess' | 'bpmnLane'
  name: string
  subtype: string
  parent_node_key: string | null
  x: number; y: number; width: number; height: number
  style: CanvasNode['style']
  label_style: CanvasNode['label']
  payload: CanvasNode['payload']
}
export interface BpmnRestoreNodeOperation { kind: 'restore_node'; client_node_id: ID }
/** Draft-only bounded Undo; every identity must have signed deletion history. */
export interface BpmnRestoreElementsOperation { kind: 'restore_elements'; node_ids: ID[]; flows: BpmnCreateFlowOperation[] }

export interface BpmnRemoveElementOperation {
  kind: 'remove_bpmn_element'
  semantic_element_key: string
  element_kind: 'node' | 'edge'
}

export interface BpmnMoveDiShapeOperation {
  edge_routes?: BpmnSetDiEdgeRouteOperation[]
  kind: 'move_di_shape'
  semantic_node_key: string
  x: number
  y: number
  width: number
  height: number
  target_lane_key: string | null
}

export interface BpmnTranslateDiAggregateOperation {
  kind: 'translate_di_aggregate'
  semantic_root_key: string
  dx: number
  dy: number
}

export interface BpmnDetachBoundaryEventOperation {
  kind: 'detach_boundary_event'
  semantic_node_key: string
  target_lane_key: string | null
  x: number
  y: number
  width: number
  height: number
}

export interface BpmnEditElementOperation {
  kind: 'edit_element'
  semantic_node_key: string
  node_type: BpmnNodeKind
  name: string
  subtype: string
  primary_participant_name?: string
  actor_binding?: unknown | null
  actor_binding_source_revision_id?: string | null
  agent_binding?: unknown | null
  catalogue_binding?: unknown | null
}

export interface BpmnDeleteLanesOperation {
  kind: 'delete_lanes'
  semantic_lane_keys: string[]
}

export interface BpmnDeletePoolOperation {
  kind: 'delete_pool'
  semantic_pool_key: string
  keep_contents: boolean
}

export type BpmnNormativeCanvasOperation =
  | BpmnSetDiEdgeRouteOperation
  | BpmnCreateFlowOperation
  | BpmnCreateNodeOperation
  | BpmnRestoreNodeOperation
  | BpmnRestoreElementsOperation
  | BpmnRewireFlowOperation
  | BpmnRemoveElementOperation
  | BpmnMoveDiShapeOperation
  | BpmnTranslateDiAggregateOperation
  | BpmnDetachBoundaryEventOperation
  | BpmnEditElementOperation
  | { kind: 'edit_flow_label'; semantic_edge_key: string; name: string }
  | BpmnDeleteLanesOperation
  | BpmnDeletePoolOperation
  | { kind: 'restore_definition_version'; version_id: string }
  | { kind: 'create_pool_from_lanes'; name: string; pool_key: string; semantic_lane_keys: string[]; shapes: Array<{semantic_node_key: string; x: number; y: number; width: number; height: number}> }

export interface BpmnNormativeMutationRequest {
  format: 'costruct.bpmn.normative-mutation-request.v1'
  board_id: ID
  process_id: ID
  client_request_id: string
  expected_board_revision: number
  expected_definition_revision: number
  expected_graph_sha256: string
  version_label?: string
  version_batch_key?: string
  operations: BpmnNormativeCanvasOperation[]
}

export interface BpmnNormativeMutationResult {
  format: 'costruct.bpmn.normative-mutation-result.v1' | 'costruct.bpmn.draft-edit-result.v1'
  operation: 'normative_graph_patch' | 'draft_canvas_patch'
  requires_validation?: boolean
  pending_edit_count?: number
  pending_node_ids?: ID[]
  pending_edge_ids?: ID[]
  deleted_node_ids?: ID[]
  deleted_edge_ids?: ID[]
  project_id: ID
  definition_id: ID
  definition_revision: number
  board_id: ID
  board_revision: number
  process_id: ID
  base_graph_sha256: string
  result_graph_sha256: string
  semantic_sha256: string
  diagram_sha256: string
  current_version_id: ID
  canvas_changed: boolean
  project_sequence: number | null
  changed_nodes: CanvasNode[]
  changed_edges?: CanvasEdge[]
}

export interface CanvasRelationship {
  id: ID
  boardId: ID
  boardName: string | null
  source: ID | null
  target: ID | null
  sourceModelObjectId: ID | null
  targetModelObjectId: ID | null
  direction: 'undirected' | 'source-to-target' | 'bidirectional'
  label: string
  hierarchical: boolean
  kind: 'hierarchy' | 'ordinary' | 'bpmn' | 'attachment'
  semanticType: 'catalogue-containment' | 'hierarchy' | 'business-flow' | 'enablement' | 'connection' | 'bpmn-flow' | 'organisation-chart-reporting' | 'attachment'
  bpmnType: string | null
}

export interface RelationshipNeighborhood {
  scope: 'board' | 'project'
  depth: number
  startingNodeIds: ID[]
  truncated: boolean
  counts: {
    totalNodes: number
    totalRelationships: number
    returnedNodes: number
    returnedRelationships: number
  }
  nodes: Array<{
    id: ID
    boardId: ID
    boardName: string
    modelObjectId: ID | null
    sourceModelObjectId?: ID | null
    label: string
    nodeType: NodeKind
    parentNodeId: ID | null
    hop: number
  }>
  relationships: CanvasRelationship[]
}

export type ModelExplorerRelationshipType = 'lineage' | 'business-flow' | 'enablement' | 'connection' | 'bpmn-flow'

export interface ModelExplorerOccurrence {
  id: ID
  boardId: ID
  boardName: string
  boardRevision: number
  sourceNodeId: ID
  targetNodeId: ID
}

export interface ModelExplorerRelationship {
  id: string
  sourceObjectId: ID
  targetObjectId: ID
  direction: 'undirected' | 'source-to-target' | 'bidirectional'
  label: string
  relationshipType: ModelExplorerRelationshipType
  occurrences: ModelExplorerOccurrence[]
}

export interface ModelExplorerObject {
  id: ID
  name: string
  objectType: string
  hop: number
  placements: Array<{ boardId: ID; boardName: string; nodeId: ID }>
}

export interface ModelExplorerNeighborhood {
  view: 'relationships' | 'lineage'
  boardId: ID | null
  focusObjectId: ID
  depth: number
  objects: ModelExplorerObject[]
  relationships: ModelExplorerRelationship[]
  counts: {
    totalObjects: number
    totalRelationships: number
    returnedObjects: number
    returnedRelationships: number
  }
  truncated: boolean
}

export interface BoardDocument {
  id: ID
  name: string
  revision: number
  camera: Camera
  layers: Layer[]
  nodes: Record<ID, CanvasNode>
  edges: Record<ID, CanvasEdge>
  order: ID[]
}

export interface Timeline {
  id: ID
  model_object_id?: ID
  project_id: ID
  name: string
  range_start: string | null
  range_end: string | null
  display_config: { mode?: TimelineMode; dayWidth?: number; chartHeight?: number; rangeMode?: 'auto' | 'fixed'; gridFrequency?: TimelineGridFrequency }
  revision: number
}

export type TimelineGridFrequency = 'daily' | 'weekly' | 'fortnightly' | 'monthly'
export type TimelineGridPreference = 'auto' | TimelineGridFrequency

export interface TimelineTablePreferences {
  columnWidths: Record<string, number>
  frozenColumnCount: number
  columnOrder?: string[]
}

export interface TimelineLane {
  id: ID
  timeline_id: ID
  parent_id?: ID | null
  label: string
  sort_order: number
  sibling_order?: number
  collapsed: boolean
  base_height: number
}

export interface Task {
  id: ID
  model_object_id?: ID
  project_id: ID
  title: string
  description: string
  status: string
  progress: number
  is_milestone: boolean
  metadata_values: Record<string, unknown>
  deliverables_revision?: number
}

export interface TimelineTask {
  id: ID
  timeline_id: ID
  task_id: ID
  parent_id: ID | null
  sibling_order: number
  lane_id: ID
  stack_index: number
  start_date: string
  finish_date: string
  revision: number
}

export type CombinedTimelineViewMode = 'live' | 'copy'
export type CombinedTimelineEditScope = 'view_only' | 'view_and_source'

export interface CombinedTimelineViewRecord {
  id: ID
  project_id: ID
  board_id: ID
  canvas_node_id: ID
  name: string
  mode: CombinedTimelineViewMode
  working_timeline_id: ID | null
  hierarchy_filter?: TimelineHierarchyFilter
  grid_frequency?: TimelineGridPreference
  range_start?: string | null
  range_end?: string | null
  revision: number
}

export interface CombinedTimelinePreference {
  viewId: ID
  hierarchyFilter: TimelineHierarchyFilter
  gridFrequency: TimelineGridPreference
  visibleRangeStart: string | null
  visibleRangeEnd: string | null
  sharedHierarchyFilter: TimelineHierarchyFilter
  sharedGridFrequency: TimelineGridPreference
  sharedRangeStart: string | null
  sharedRangeEnd: string | null
  personalOverrides: { hierarchy: boolean; grid: boolean; dateRange: boolean }
  revision: number
}

export type CombinedTimelinePreferenceSetting = 'hierarchy' | 'grid' | 'date_range'

export interface CombinedTimelineSource {
  id: ID
  view_id: ID
  timeline_id: ID | null
  timeline_name: string
  sort_order: number
}

export interface CombinedTimelineActivityLink {
  id: ID
  view_id: ID
  source_timeline_id: ID | null
  source_timeline_task_id: ID | null
  copy_timeline_task_id: ID
  source_timeline_name: string
  source_lane_label: string
  source_task_revision: number
}

export type TimelineTaskInsertPosition = 'before' | 'after'

export interface TimelineTaskCreationPlacement {
  anchorTimelineTaskId?: ID
  position?: TimelineTaskInsertPosition
  origin: 'toolbar' | 'table' | 'canvas'
}

export interface TimelineTaskCreationIntent extends TimelineTaskCreationPlacement {
  timelineId: ID
  timelineNodeId: ID
}

export interface TimelineDependency {
  id: ID
  timeline_id: ID
  predecessor_id: ID
  successor_id: ID
  dependency_type: 'finish_to_start' | 'start_to_start' | 'finish_to_finish' | 'start_to_finish'
  lag_days: number
}

export interface Assignment {
  id: ID
  task_id: ID
  user_id: ID | null
  subject_key: string
  subject_label: string
  responsibility: string
}

export type TaskDeliverableKind = 'project_document' | 'board' | 'bpmn_definition' | 'project_version' | 'repository_file' | 'ci_run' | 'external_url'
export type TaskDeliverableStatus = 'planned' | 'available' | 'verified' | 'superseded'

export interface TaskDeliverable {
  id: ID
  project_id: ID
  task_id: ID
  external_key: string
  kind: TaskDeliverableKind
  title: string
  status: TaskDeliverableStatus
  sort_order: number
  project_document_id: ID | null
  board_id: ID | null
  bpmn_definition_id: ID | null
  project_version_id: ID | null
  repository: string | null
  source_revision: string | null
  repository_path: string | null
  sha256: string | null
  external_url: string | null
  notes: string | null
  created_by_id: ID
  updated_by_id: ID
  created_at: string
  updated_at: string
}

export interface ProjectUser {
  id: ID | null
  user_id: ID
  email: string
  display_name: string
  role: 'viewer' | 'editor' | 'administrator' | 'owner'
  needs_email?: boolean
  ai_access?: 'allowed' | 'blocked'
  goal_access?: 'allowed' | 'blocked'
  effective_ai_access?: 'allowed' | 'blocked'
  effective_goal_access?: 'allowed' | 'blocked'
  restriction_source?: 'organization' | 'project' | null
}

export interface MCPToken {
  id: ID
  project_id: ID
  created_by_id: ID
  name: string
  access_level: 'read' | 'propose' | 'write'
  capabilities: string[]
  is_active: boolean
  created_at: string
  expires_at: string | null
  last_used_at: string | null
}

export interface CreatedMCPToken extends MCPToken {
  raw_token: string
}

export interface ChangeProposal {
  id: ID
  project_id: ID
  created_by: { id: ID; display_name?: string; email?: string }
  agent_run_id?: ID | null
  goal_id?: ID | null
  operation: string
  summary: string
  payload: Record<string, unknown>
  domains?: string[]
  validation_reports?: Array<Record<string, unknown>>
  operations?: ChangeProposalOperation[]
  status: 'pending' | 'applying' | 'applied' | 'rejected' | 'failed'
  decision_comment: string
  result: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface ChangeProposalOperation {
  id?: ID
  sequence?: number
  domain: string
  operation: string
  summary: string
  payload?: Record<string, unknown>
  status?: 'pending' | 'applied' | 'failed' | 'rolled_back'
  result?: Record<string, unknown>
}

export interface GovernanceDestination {
  tab: 'versions' | 'dossier' | 'approvals' | 'signoffs'
  versionId?: ID
  approvalId?: ID
}

export type TaskNotesIntent = 'notes' | 'block' | 'blocked-notes'

export type AgentRunStatus = 'queued' | 'leased' | 'running' | 'waiting_review' | 'completed' | 'rejected' | 'failed' | 'cancelled'

export interface AgentRun {
  id: ID
  project_id: ID
  created_by_id: ID
  conversation_id?: ID | null
  goal_id?: ID | null
  base_version_id: ID
  title: string
  instructions: string
  status: AgentRunStatus
  provider: string
  model_name: string
  model_selection_id?: string
  credential_source?: 'platform' | 'organization'
  reasoning_effort?: string | null
  worker_id: string
  attempt: number
  max_attempts: number
  credit_budget: number
  credits_consumed: number
  execution_units?: number
  credits_reserved: number
  input_tokens: number
  output_tokens: number
  cached_input_tokens: number
  progress: number
  checkpoint: Record<string, unknown>
  result: Record<string, unknown>
  error: string
  proposal_id: ID | null
  proposal?: ChangeProposal | null
  orchestration_steps?: Array<{
    id: ID
    step_key: string
    sequence: number
    role: string
    domain: string
    status: string
    attempt: number
    provider: string
    model_name: string
    reasoning_effort: string | null
    checkpoint: Record<string, unknown>
    result: Record<string, unknown>
    validation_report: Record<string, unknown>
    error: string
    started_at: string | null
    finished_at: string | null
    created_at: string
    updated_at: string
  }>
  lease_expires_at: string | null
  started_at: string | null
  finished_at: string | null
  created_at: string
  updated_at: string
}

export type AIChatMode = 'advisor' | 'plan' | 'agent' | 'goal'

export type AIGoalStatus = 'active' | 'paused' | 'budget_limited' | 'awaiting_review' | 'completed' | 'failed' | 'cancelled' | 'undone'

export interface AIGoal {
  id: ID
  project_id: ID
  conversation_id: ID
  creator_id: ID
  status: AIGoalStatus
  objective: string
  provider: string
  model_name: string
  model_selection_id?: string
  credential_source?: 'platform' | 'organization'
  reasoning_effort: string | null
  user_credit_cap: number | null
  effective_credit_cap: number
  credits_consumed: number
  credits_remaining?: number
  pre_goal_version_id: ID | null
  last_project_version_id?: ID | null
  final_version_id: ID | null
  last_run_id: ID | null
  review_id: ID | null
  lead_review_id?: ID | null
  lead_reviewer?: { id: ID; display_name: string; email: string } | null
  step_count: number
  latest_evidence: Array<{ claim: string; project_state_ref: string }>
  pause_reason: string
  can_pause: boolean
  can_resume: boolean
  can_cancel: boolean
  can_undo: boolean
  undo_requires_confirmation: boolean
  started_at?: string
  completed_at: string | null
  cancelled_at: string | null
  undone_at: string | null
  created_at: string
  updated_at: string
  events?: Array<{ id: ID; event_type: string; message: string; data: Record<string, unknown>; created_at: string }>
}

export interface AISkill {
  id: string
  name: string
  description: string
  instructions?: string
  scope?: 'built_in' | 'project' | 'user'
  custom?: boolean
  is_active?: boolean
}

export interface AIContextUpload {
  id: ID
  conversation_id: ID
  filename: string
  mime_type: string
  byte_size: number
  scan_status: 'clean'
  extraction_status: 'text' | 'vision'
  content_preview: string
  expires_at: string
  created_at: string
}

export interface AIChatMessage {
  id: ID
  role: 'user' | 'assistant'
  content: string
  clarification?: AIClarification | null
  plan?: AIStructuredPlan | null
  status: 'queued' | 'running' | 'waiting_review' | 'complete' | 'failed' | 'cancelled'
  attachment_ids: ID[]
  agent_run_id: ID | null
  agent_run: AgentRun | null
  created_at: string
}

export interface AIClarification {
  question: string
  options: Array<{ label: string; description: string }>
  recommended_option: 0 | 1 | 2 | null
  recommendation_reason: string
}

export interface AIStructuredPlan {
  title: string
  objective: string
  steps: Array<{
    title: string
    description: string
    acceptance_checks: string[]
  }>
  dependencies: string[]
  risks: string[]
  acceptance_criteria: string[]
}

export interface AIConversation {
  id: ID
  project_id: ID
  created_by_id: ID
  active_board_id: ID | null
  title: string
  mode: AIChatMode
  provider: string
  model_name: string
  model_selection_id?: string
  credential_source?: 'platform' | 'organization'
  reasoning_effort: string | null
  goal?: AIGoal | null
  context: Record<string, unknown>
  selected_skill_ids: string[]
  message_count: number
  last_message_preview: string
  has_active_run: boolean
  messages_offset?: number
  messages_has_more?: boolean
  messages?: AIChatMessage[]
  uploads?: AIContextUpload[]
  created_at: string
  updated_at: string
}

export interface ProjectDocumentSummary {
  id: ID
  project_id: ID
  model_object_id: ID | null
  linked_object_name: string | null
  title: string
  content_preview: string
  created_by_id: ID
  updated_by_id: ID
  created_at: string
  updated_at: string
}

export interface ProjectDocument extends ProjectDocumentSummary {
  content: string
}

export type BoardGuideReferenceType = 'board' | 'board_node' | 'model_object' | 'definition_revision' | 'project_version' | 'url'

export interface BoardGuideReference {
  type: BoardGuideReferenceType
  board_id?: ID
  node_id?: ID
  model_object_id?: ID
  definition_id?: ID
  revision?: number
  project_version_id?: ID
  url?: string
  available: boolean
  label: string
  status: string | null
}

export interface BoardGuide {
  id: ID
  project_id: ID
  board_id: ID
  document_kind: 'board_guide'
  title: string
  summary: string
  content: string
  revision: number
  content_digest: string
  source_board_revision: number
  source_board_digest: string
  current_board_revision: number
  current_board_digest: string
  freshness: 'fresh' | 'stale'
  references: BoardGuideReference[]
  created_by_id: ID
  updated_by_id: ID
  created_at: string
  updated_at: string
}

export interface ProjectPresenceUser {
  userId: ID
  displayName: string
  status: 'active' | 'idle'
  boards: Array<{ id: ID; name: string }>
  connectionCount: number
}

export interface LiveProjectCursor {
  userId: ID
  displayName: string
  boardId: ID
  x: number
  y: number
  layerIndex: number
  observedAt: string
}

export interface BoardSnapshot {
  /** Monotonic project mutation sequence used to detect and repair missed realtime events. */
  projectSequence?: number
  /** Paint snapshots omit editor-only payloads and hydrate them after first interaction. */
  projection?: 'full' | 'paint'
  /** A permission-valid prior revision shown while background paint refreshes. */
  paintStale?: boolean
  /** Authoritative revision requested by the stale paint refresh. */
  currentBoardRevision?: number
  detailsDeferred?: ID[]
  /** Nodes whose visible content-link details will arrive during background hydration. */
  contentLinksDeferred?: ID[]
  board: {
    id: ID
    project_id: ID
    name: string
    camera: Partial<Camera>
    layers: Layer[]
    revision: number
  }
  nodes: CanvasNode[]
  modelObjectPlacements?: CanvasNode[]
  canvasAnnotations?: CanvasNode[]
  stockCanvasItems?: CanvasNode[]
  invalidHybridNodes?: CanvasNode[]
  edges: CanvasEdge[]
  relationships?: CanvasRelationship[]
  timelinePlacements: Array<{ id: ID; board_id: ID; timeline_id: ID; canvas_node_id: ID }>
  timelines: Timeline[]
  lanes: TimelineLane[]
  timelineTasks: TimelineTask[]
  timelineDependencies: TimelineDependency[]
  combinedTimelineViews?: CombinedTimelineViewRecord[]
  combinedTimelineSources?: CombinedTimelineSource[]
  combinedTimelineActivityLinks?: CombinedTimelineActivityLink[]
  tasks: Task[]
  assignments: Assignment[]
  /** Optional only while older snapshots and cached fixtures are upgraded. */
  taskDeliverables?: TaskDeliverable[]
  /** Optional only while older snapshots are upgraded; current servers always return it. */
  bpmnDefinitions?: BpmnDefinition[]
  access?: {
    board: ContentPermission
    modelObjects: Record<ID, ContentPermission>
  }
}

export interface BoardSnapshotDetails {
  boardRevision: number
  hydration?: 'essential' | 'complete'
  nodes: CanvasNode[]
  bpmnDefinitions: BpmnDefinition[]
}

export type ContentPermission = 'none' | 'view' | 'edit'
export type ContentResourceKind = 'board' | 'board_folder' | 'model_object_folder'

export interface ContentAccessMember {
  user_id: ID
  display_name: string
  email: string
  project_role: ProjectUser['role']
  permission: ContentPermission
  effective_permission: ContentPermission
  fixed: boolean
}

export interface ContentAccessPolicy {
  project_id: ID
  resource_type: ContentResourceKind
  resource_id: ID
  resource_name: string
  mode: 'inherit' | 'restricted'
  inherited_from: { resource_type: ContentResourceKind; resource_id: ID } | null
  members: ContentAccessMember[]
}

export interface ContentAccessImpact {
  affected_user_count: number
  affected_board_count: number
  affected_item_count: number
  affected_folder_count: number
  mixed_board_count: number
}
