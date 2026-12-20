import { authSessionRevision, assertAuthSession, invalidateAuthSession, AuthSessionChangedError } from './authSession'
import type { ItemPatch } from './canvas/itemAppearance'
import type { AgentRun, AIContextUpload, AIConversation, AIGoal, AISkill, AIChatMode, Assignment, BoardFolder, BoardGuide, BoardGuideReference, BoardSnapshot, BoardSnapshotDetails, BpmnNormativeMutationRequest, BpmnNormativeMutationResult, BpmnProcessGraph, BpmnValidationReport, CanvasEdge, CanvasNode, CanvasRelationship, ChangeProposal, ContentAccessImpact, ContentAccessPolicy, ContentPermission, ContentResourceKind, CreatedMCPToken, DatabaseConnectionConfig, DatabaseEngine, DatabaseEnvironment, DatabaseInstance, DatabaseRecordPage, DatabaseRoleTableMapping, DatabaseTable, DefinitionPlacementStatusView, DefinitionSource, MCPToken, ModelObject, ModelObjectFolder, ModelObjectFolderDeletePreview, ModelObjectSummaryPage, ProjectDocument, ProjectDocumentSummary, ProjectUser, RelationshipNeighborhood, Task, TaskDeliverable, Timeline, TimelineLane, ViewportPaintRequest, ViewportPaintResponse } from './types'
import type { MissingDateStrategy, TimelineDeliverableImportRow, TimelineDeliverablesImportMode, TimelineImportReport, TimelineImportRow } from './timeline/xlsx'
import type { DbmlExampleRow, DbmlSchema, DbmlVersion } from './dbml/domain'
import type { CanvasExportSettings, ProjectColourPreset } from './canvas/exportSettings'
import type { CanvasViewMode } from './canvas/viewModePreference'
import { serializeNodeColourDefaults, type NodeColourDefaults } from './canvas/nodeColourDefaults'

const API_ROOT = '/api/v1'

type PackedPaintSnapshot = Omit<BoardSnapshot, 'nodes' | 'edges' | 'detailsDeferred' | 'contentLinksDeferred' | 'access'> & {
  paintFormat: 'tuple-v1'
  nodes: unknown[][]
  edges: unknown[][]
  detailsDeferred: number[]
  contentLinksDeferred?: number[]
  nodeTypes: CanvasNode['node_type'][]
  nodeStyles: CanvasNode['style'][]
  edgeStyles: CanvasEdge['style'][]
  access?: { board: ContentPermission; modelObjects: Array<[string, number]> }
}

const PAINT_LABEL_FIELDS: Array<keyof CanvasNode['label']> = [
  'text', 'anchor', 'offsetX', 'offsetY', 'rotation', 'fontSize', 'fontFamily',
  'wrapText', 'textAlign', 'verticalAlign', 'fontWeight', 'subtitle', 'subtitleFontSize',
  'titleBadge',
]
const PAINT_DBML_PAYLOAD_FIELDS: Partial<Record<CanvasNode['node_type'], string[]>> = {
  dbmlDatabase: ['dbmlDatabase', 'dbmlDialect', 'dbmlLayoutMode', 'dbmlTheme', 'dbmlTableCount', 'dbmlRelationshipCount', 'dbmlRelationshipsHidden', 'dbmlHeaderColor'],
  dbmlTableGroup: ['dbmlDatabaseId', 'dbmlGroupName', 'dbmlGroupColor', 'dbmlTableNames'],
  dbmlTable: ['dbmlDatabaseId', 'dbmlSchemaName', 'dbmlTableName', 'dbmlQualifiedName', 'dbmlHeaderColor', 'dbmlEffectiveClassification', 'dbmlShowMetadataTags', 'dbmlColumnCount'],
}

function unpackPaintRecord(fields: readonly string[], packed: unknown): Record<string, unknown> {
  if (!Array.isArray(packed)) return (packed && typeof packed === 'object') ? packed as Record<string, unknown> : {}
  return Object.fromEntries(fields.flatMap((field, index) => (
    packed[index] === undefined || packed[index] === null ? [] : [[field, packed[index]]]
  )))
}

export function decodePaintSnapshot(value: BoardSnapshot | PackedPaintSnapshot): BoardSnapshot {
  if (!('paintFormat' in value) || value.paintFormat !== 'tuple-v1') return value as BoardSnapshot
  const packedNodes = value.nodes
  const nodeIds = packedNodes.map((row) => String(row[0]))
  const semantics = ['canvas_annotation', 'model_object_placement', 'invalid_hybrid'] as const
  const nodes: CanvasNode[] = packedNodes.map((row) => {
    const nodeType = value.nodeTypes[Number(row[2])]
    const extras = Array.isArray(row[15]) ? row[15] : []
    return {
      id: String(row[0]),
      model_object_id: row[1] == null ? null : String(row[1]),
      source_model_object_id: extras[3] == null ? null : String(extras[3]),
      board_id: value.board.id,
      node_type: nodeType,
      x: Number(row[3]), y: Number(row[4]), width: Number(row[5]), height: Number(row[6]),
      style: { ...(value.nodeStyles[Number(row[7])] || {}) },
      label: unpackPaintRecord(PAINT_LABEL_FIELDS, row[8]) as CanvasNode['label'],
      layer_index: extras[0] == null ? 0 : Number(extras[0]),
      lift: Number(row[9] || 0),
      parent_node_id: row[10] == null ? null : nodeIds[Number(row[10])],
      locked: extras[1] === true,
      hidden: extras[2] === true,
      payload: unpackPaintRecord(PAINT_DBML_PAYLOAD_FIELDS[nodeType] || [], row[11]),
      sort_order: Number(row[12]),
      revision: Number(row[13]),
      node_semantics: semantics[Number(row[14])] || 'canvas_annotation',
    }
  })
  const edges: CanvasEdge[] = value.edges.map((row) => {
    const extras = Array.isArray(row[8]) ? row[8] : []
    return {
      id: String(row[0]),
      model_object_id: row[1] == null ? null : String(row[1]),
      board_id: value.board.id,
      source_node_id: row[2] == null ? null : nodeIds[Number(row[2])],
      target_node_id: row[3] == null ? null : nodeIds[Number(row[3])],
      source: (extras[0] || { port: 'right' }) as CanvasEdge['source'],
      target: (extras[1] || { port: 'left' }) as CanvasEdge['target'],
      waypoints: (extras[2] || []) as CanvasEdge['waypoints'],
      routing: (extras[3] || 'smoothstep') as CanvasEdge['routing'],
      style: { ...(value.edgeStyles[Number(row[5])] || {}) },
      label: String(row[4] || ''),
      directed: extras[4] !== false,
      rewirable: extras[5] !== false,
      sort_order: Number(row[6]),
      revision: Number(row[7]),
    }
  })
  const permissionNames: ContentPermission[] = ['none', 'view', 'edit']
  const { paintFormat: _paintFormat, nodeTypes: _nodeTypes, nodeStyles: _nodeStyles, edgeStyles: _edgeStyles, ...snapshot } = value
  return {
    ...snapshot,
    nodes,
    edges,
    detailsDeferred: value.detailsDeferred.flatMap((index) => nodeIds[index] ? [nodeIds[index]] : []),
    contentLinksDeferred: (value.contentLinksDeferred || []).flatMap((index) => nodeIds[index] ? [nodeIds[index]] : []),
    access: value.access ? {
      board: value.access.board,
      modelObjects: Object.fromEntries(value.access.modelObjects.map(([id, permission]) => [id, permissionNames[permission] || 'none'])),
    } : undefined,
  }
}

export const PRIVACY_CONSENT_KEY = 'costruct-privacy-consent'
export type ProductAnalyticsEventName = 'page_view' | 'register_cta' | 'sign_in_cta' | 'pricing_cta' | 'analytics_enabled'
export type ProductAnalyticsSurface = 'home' | 'pricing' | 'terms' | 'privacy' | 'cookies' | 'login' | 'register'
// Bearer access tokens deliberately live only in memory. The HttpOnly refresh
// cookie restores a tab without exposing a reusable token to browser storage.
let accessToken = ''
let refreshInFlight: Promise<AuthResult> | null = null
export const AUTH_EXPIRED_EVENT = 'workspace:auth-expired'

function notifyAuthExpired() {
  setAccessToken('')
  window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT))
}

export interface AIPlatformConfiguration {
  id: string; is_enabled: boolean; provider: string; model_name: string; support_model_name: string
  reasoning_effort?: string | null
  max_credit_budget: number; allow_file_uploads: boolean; system_instructions: string
  organization_byok_enabled?: boolean
  organization_byok_provider_types?: OrganizationAIProviderType[]
  custom_ai_endpoints_enabled?: boolean
  organization_ai_allowed_hosts?: string[]
  organization_ai_allowed_cidrs?: string[]
  monthly_ai_budget_usd?: string | null
  ai_cost_variance_tolerance_usd?: string
  ai_cost_variance_tolerance_percent?: string
  available_model_names: string[]; credential_configured: boolean; worker_secret_configured: boolean; environment_model: string; updated_at: string
}
export interface PlatformAIOverview {
  configuration: AIPlatformConfiguration
  runs: Record<string, number>
  workers: Array<{ worker_id: string; status: string; capacity: number; active_jobs: number; provider: string; model_name: string; last_seen_at: string }>
  pending_proposals: number
  monitoring?: {
    period_days: number; run_count: number; failure_count: number; failure_rate: number; average_latency_ms: number
    tokens: { input: number; output: number; cached_input: number }; credits_consumed: number
    cost_budget?: { month_to_date_usd: string; monthly_budget_usd: string | null; projected_month_end_usd: string; percent_used: number | null; status: 'not_configured' | 'healthy' | 'at_risk' | 'warning' | 'exceeded'; drift_detected?: boolean; drift_providers?: string[] }
    recent_failures: Array<{ id: string; title: string; provider: string; model_name: string; error: string; created_at: string }>
    organizations: Array<{ id: string; name: string; credits: number; tokens: number }>
    provider_checks: Array<{ created_at: string; status: string; provider: string; model_name: string; latency_ms: number; error?: string }>
  }
}
export interface ProjectAIConfiguration {
  id: string; project_id: string; is_enabled: boolean; project_enabled: boolean; platform_enabled: boolean
  default_mode: AIChatMode; allowed_modes: AIChatMode[]; max_credit_budget: number; project_max_credit_budget: number
  system_instructions: string; provider: string; model_name: string; allow_file_uploads: boolean; updated_at: string
  organization_enabled?: boolean; allowed_model_ids?: string[]; allowed_model_names?: string[]; effective_model_names?: string[]; platform_model_names?: string[]; allowed_skill_ids?: string[]
  context_policy?: 'project_and_selection' | 'project_only' | 'selection_only'
  write_policy?: 'governed_review' | 'read_only'
  effective_ai_access?: 'allowed' | 'blocked'
  effective_goal_access?: 'allowed' | 'blocked'
  restriction_source?: 'organization' | 'project' | null
  organization_policy?: OrganizationAIPolicy
  billing?: {
    organization_id: string; plan_key: PublicPlan['key']; credit_limit: number | null
    credits_consumed: number; credits_reserved: number; credits_remaining: number | null; can_manage_billing: boolean
    credit_balance_usd?: number; credit_reserved_usd?: number
  }
}
export interface AIModelOption {
  selection_id: string; source: 'platform' | 'organization'; provider: string; provider_name: string
  connection_label?: string
  model_name: string; name: string; short_name: string; is_default: boolean
  status?: 'discovered' | 'approved' | 'disabled'
  is_available?: boolean
  supported_reasoning_efforts: string[]
  default_reasoning_effort: string | null
  capability_source: string | null
  description?: string
  blocking_reasons?: string[]
}
export interface AIModelCatalogue {
  available_models: AIModelOption[]
  default_model: { source: 'platform' | 'organization'; selection_id?: string; provider: string; model_name: string; reasoning_effort?: string | null }
  restriction: { restricted_to_platform_models: boolean; model_source_policy?: OrganizationAIPolicy['model_source_policy'] }
}

export interface BpmnImportView {
  process_xml_id: string | null
  diagram_xml_id: string | null
  plane_xml_id: string | null
  collaboration_xml_id: string | null
  primary_participant_xml_id: string | null
  process_name: string | null
  diagram_name: string | null
  collaboration_name: string | null
  primary_participant_name: string | null
  projection_scope?: 'process' | 'collaboration'
  participating_process_xml_ids?: string[]
  participant_xml_ids?: string[]
  fidelity?: 'exact' | 'approximated'
  view_token: string
}

export interface BpmnImportViewSelection {
  view_token: string
}

export type BpmnImportErrorPolicy = 'strict' | 'repair_layout' | 'allow_errors'

export interface BpmnImportPreview {
  valid: boolean
  ingestible?: boolean
  supported_for_commit: boolean
  error_policy: BpmnImportErrorPolicy
  source_error_codes: string[]
  repairable_error_codes: string[]
  accepted_error_codes: string[]
  layout_repaired: boolean
  validation_report: {
    source_xml: BpmnValidationReport
    semantic: BpmnValidationReport | null
    projected_canvas?: BpmnValidationReport | null
    canonical_xml: BpmnValidationReport | null
    xsd_validation: { performed: boolean; validator: string | null; normative_schema_url: string }
    parse_error: string | null
  }
  semantic_document: Record<string, unknown> | null
  diagram: Record<string, unknown> | null
  canonical_xml?: string | null
  semantic_sha256?: string | null
  diagram_sha256?: string | null
  available_views: BpmnImportView[]
  selected_view: BpmnImportView | null
  projection_fidelity?: 'exact' | 'approximated' | null
  process_count: number
  suggested_name: string
  blocker_codes: string[]
}

export interface BpmnOfflineImport {
  namespace: string
  location: string
  xml: string
}

export type BpmnImportCommitTarget =
  | { kind: 'new_process' }
  | { kind: 'replace_process'; process_id: string }

export type BpmnImportCommitDestination =
  | { kind: 'current_board' | 'existing_board'; board_id: string; expected_board_revision: number; anchor?: { x: number; y: number; layer_index: number } }
  | { kind: 'new_board'; name: string; anchor?: { x: number; y: number; layer_index: number } }

export interface BpmnImportCommitResult {
  operation: 'import'
  project_id: string
  board_id: string
  process_id: string
  board_revision: number
  board_created: boolean
  definition_id: string
  definition_revision: number
  semantic_sha256: string
  diagram_sha256: string
  validation_report: {
    pre_validation?: BpmnValidationReport
    post_validation?: BpmnValidationReport
    xml_validation?: BpmnValidationReport
    semantic_sha256?: string
    xsd_validation?: { performed: boolean; validator: string | null; normative_schema_url: string }
    canvas_state?: Record<string, unknown>
    di_validation?: { passed: boolean; shape_count: number; edge_count: number; error_codes: string[]; sha256: string }
    semantic_round_trip?: { passed: boolean; semantic_sha256: string; parsed_sha256: string }
  }
  current_version_id: string | null
  selected_view: BpmnImportView | null
  error_policy: BpmnImportErrorPolicy
  accepted_error_codes: string[]
  layout_repaired: boolean
  click_target: { board_id: string; process_id: string; x: number; y: number }
}

export interface BpmnDefinitionExport {
  blob: Blob
  fileName: string
}

export interface BoardServerExportRequest {
  expected_board_revision: number
  format: CanvasExportSettings['format']
  scope: 'full_canvas' | 'current_view' | 'selection'
  selection_node_ids?: string[]
  theme: CanvasExportSettings['theme']
  max_dimension_px: number
  include_hidden_layers: boolean
  background_color?: string
  resolution: CanvasExportSettings['png']['resolution']
  transparent_background: boolean
  page_size: CanvasExportSettings['pdf']['pageSize']
  orientation: CanvasExportSettings['pdf']['orientation']
  pdf_layout: CanvasExportSettings['pdf']['layout']
  document_title?: string
  author?: string
  header_left?: string
  header_centre?: string
  header_right?: string
  footer_left?: string
  footer_centre?: string
  footer_right?: string
  filename?: string
  include_date?: boolean
  include_time?: boolean
  include_version?: boolean
  date_format?: string
  document_version?: string
}

export interface BpmnDefinitionSummary {
  id: string
  project_id: string
  process_model_object_id: string
  name: string
  standard_version: string
  revision: number
  validated_version_id: string | null
  updated_at: string
}

export type OrganizationAIProviderType = 'openai' | 'anthropic' | 'google_gemini' | 'azure_openai' | 'custom_openai_compatible'

export interface OrganizationAIModel extends AIModelOption {
  id: string
  connection_id: string
  is_enabled: boolean
  last_test_status: 'healthy' | 'failed' | 'untested'
  last_test_error: string
  last_tested_at: string | null
  last_seen_at: string | null
}

export interface OrganizationAIProviderConnection {
  id: string
  organization_id: string
  provider: OrganizationAIProviderType
  provider_name: string
  endpoint_url: string
  is_active: boolean
  credential_configured: boolean
  last_test_status: 'healthy' | 'failed' | 'untested'
  last_test_error: string
  last_tested_at: string | null
  models: OrganizationAIModel[]
  created_at: string
  updated_at: string
}

export interface OrganizationAIProviderCatalogue {
  policy: {
    organization_byok_enabled: boolean
    allowed_provider_types: OrganizationAIProviderType[]
    custom_ai_endpoints_enabled: boolean
  }
  organization_policy: OrganizationAIPolicy
  available_provider_types: OrganizationAIProviderType[]
  connections: OrganizationAIProviderConnection[]
}

export interface AIProviderConfiguration {
  provider: 'openai' | 'anthropic'
  provider_name: string
  is_active: boolean
  is_default: boolean
  default_model_name: string
  support_model_name: string
  credential_configured: boolean
  last_test_status: 'healthy' | 'failed' | 'untested'
  last_tested_at: string | null
  last_refresh_at: string | null
  cost_monitoring?: {
    is_enabled: boolean
    credential_configured: boolean
    scope_id: string
    scope_warning: boolean
    status: 'unconfigured' | 'queued' | 'syncing' | 'healthy' | 'failed'
    error: string
    requested_at: string | null
    started_at: string | null
    completed_at: string | null
    covered_through: string | null
    backfill_start: string | null
  }
  updated_at: string
}

export type AIUsageDashboardRange = '24h' | '7d' | '30d' | '12m' | 'all'
export type AIUsageAccountView = 'platform' | 'organization'
export interface AIUsageDashboardSummary {
  calls: number
  input_tokens: number
  output_tokens: number
  cached_input_tokens: number
  billable_tokens: number
  metered_cost_usd: string
  effective_cost_per_million_tokens_usd: string
}
export interface AIUsageDashboard {
  generated_at: string
  timezone: 'UTC'
  range: { key: AIUsageDashboardRange; bucket: 'hour' | 'day' | 'month' | 'year'; start: string; end: string; previous_start: string | null; previous_end: string | null }
  account_view: AIUsageAccountView
  filters: { provider: string; model: string }
  available_filters: { providers: string[]; models: string[] }
  summary: AIUsageDashboardSummary
  previous: AIUsageDashboardSummary | null
  comparison: { calls_percent: number | null; billable_tokens_percent: number | null; metered_cost_percent: number | null; effective_cost_percent: number | null } | null
  series: Array<{ bucket_start: string; provider: string; calls: number; input_tokens: number; output_tokens: number; cached_input_tokens: number; billable_tokens: number; metered_cost_usd: string }>
  breakdowns: {
    models: Array<{ provider: string; model: string; calls: number; billable_tokens: number; metered_cost_usd: string; cost_basis: 'metered' }>
    organizations: Array<{ id: string; name: string; calls: number; billable_tokens: number; metered_cost_usd: string }>
  }
  budget: { monthly_budget_usd: string | null; month_to_date_usd: string; projected_month_end_usd: string; percent_used: number | null; status: 'not_configured' | 'healthy' | 'at_risk' | 'warning' | 'exceeded' }
  reconciliation: {
    applicable: boolean
    reason: string
    provider_reported_cost_usd: string | null
    metered_covered_cost_usd: string | null
    variance_usd: string | null
    threshold_usd?: string
    drift: boolean
    providers: Array<{ provider: string; scope_id: string; scope_warning: boolean; status: string; error: string; last_synced_at: string | null; covered_from: string | null; covered_through: string | null; provider_reported_cost_usd: string; metered_covered_cost_usd: string; variance_usd: string; threshold_usd: string; drift: boolean }>
    series: Array<{ bucket_start: string; provider: string; reported_cost_usd: string }>
  }
  settings: { variance_tolerance_usd: string; variance_tolerance_percent: string }
}

export interface AdminAIModel extends AIModelOption {
  id: string
  status: 'discovered' | 'approved' | 'disabled'
  is_available: boolean
  has_active_pricing: boolean
  last_seen_at: string | null
  approved_at: string | null
  approved_by_id: string | null
  blocking_reasons: string[]
}

export interface AIOrchestrationOverride {
  role_key: 'intent_router' | 'advisor' | 'bpmn' | 'org_chart' | 'dbml' | 'timeline' | 'docs' | 'generic_canvas'
  is_enabled: boolean
  selection_id: string
  provider: string
  model_name: string
  reasoning_effort: string | null
  updated_at: string | null
}

export function setAccessToken(token: string) {
  if (token === accessToken && token) return
  const subject = tokenSubject(token)
  const sameAccount = subject !== null && subject === tokenSubject(accessToken)
  accessToken = token
  if (!sameAccount) {
    refreshInFlight = null
    invalidateAuthSession()
  }
}

function tokenSubject(token: string): string | null {
  try {
    const sub = JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))).sub
    return typeof sub === 'string' ? sub : null
  } catch { return null }
}

function checkRenewedAccount(result: AuthResult) {
  const subject = tokenSubject(accessToken)
  const nextSubject = tokenSubject(result.access_token)
  if (!nextSubject || nextSubject !== result.user?.id || (accessToken && subject !== result.user?.id)) {
    notifyAuthExpired()
    throw new AuthSessionChangedError()
  }
}

export function getAccessToken() {
  return accessToken
}

// Every page view is logged (without cookies) for traffic monitoring and
// security. The server adds the IP address and browser; the client sends the
// page, how the visitor arrived, their privacy-banner choice and, when signed
// in, their access token so the view is linked to the account. App routes are
// normalised so no project or board identifier is sent.
const SITE_PAGE_VIEW_PATHS = new Set(['/', '/pricing', '/technical', '/legal/terms', '/legal/privacy', '/legal/cookies', '/login', '/register'])

export function pageViewPath(path: string): string | null {
  if (SITE_PAGE_VIEW_PATHS.has(path)) return path
  if (path === '/projects') return '/projects'
  if (/^\/projects\/[^/]+\/boards\/[^/]+$/.test(path)) return '/projects/board'
  if (path === '/admin' || path.startsWith('/admin/') || path.startsWith('/admin-')) return '/admin'
  if (path === '/invitation') return '/invitation'
  return null
}

function pageViewConsent(): 'granted' | 'declined' | 'unset' {
  try {
    const choice = localStorage.getItem(PRIVACY_CONSENT_KEY)
    return choice === 'analytics' ? 'granted' : choice === 'essential' ? 'declined' : 'unset'
  } catch {
    return 'unset'
  }
}
let pageLoadCounted = false
let previousPageView: { path: string; at: number } | null = null

function arrivalSource(): string | undefined {
  const params = new URLSearchParams(window.location.search)
  const campaign = params.get('utm_source') || params.get('ref')
  if (campaign) return campaign.slice(0, 60)
  try {
    const host = document.referrer ? new URL(document.referrer).hostname : ''
    return host && host !== window.location.hostname ? host : undefined
  } catch {
    return undefined
  }
}

export function trackPageView(rawPath: string) {
  // The first route of a page load is the arrival; later routes are in-app
  // navigation, even when the visit started on an untracked page.
  const firstOfLoad = !pageLoadCounted
  pageLoadCounted = true
  const path = pageViewPath(rawPath)
  if (!path) return
  const now = Date.now()
  // React re-runs effects in development; one view per route change.
  if (previousPageView?.path === path && now - previousPageView.at < 1000) return
  previousPageView = { path, at: now }
  let referredInternally = false
  try { referredInternally = Boolean(document.referrer) && new URL(document.referrer).hostname === window.location.hostname } catch { /* unreadable referrer */ }
  const entrance = firstOfLoad && !referredInternally
  void fetch(`${API_ROOT}/analytics/page-views`, {
    method: 'POST',
    credentials: 'omit',
    keepalive: true,
    headers: { 'Content-Type': 'application/json', ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}) },
    body: JSON.stringify({ path, entrance, source: entrance ? arrivalSource() : undefined, consent: pageViewConsent() }),
  }).catch(() => undefined)
}

export async function trackProductEvent(eventName: ProductAnalyticsEventName, surface: ProductAnalyticsSurface) {
  if (localStorage.getItem(PRIVACY_CONSENT_KEY) !== 'analytics') return
  await fetch(`${API_ROOT}/analytics/events`, {
    method: 'POST',
    credentials: 'omit',
    keepalive: true,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ event_name: eventName, surface, consent_version: '2026-08-20' }),
  }).catch(() => undefined)
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const session = authSessionRevision()
  const send = () => fetch(`${API_ROOT}${path}`, {
    ...init,
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}), ...init.headers },
  }).catch(error => { assertAuthSession(session); throw error })
  let response = await send()
  assertAuthSession(session)
  if (response.status === 401 && accessToken && !path.startsWith('/auth/')) {
    try {
      const refreshed = await refreshAccessSession()
      assertAuthSession(session)
      // Renewal has verified the same account; keep its pending edit context.
      accessToken = refreshed.access_token
      response = await send()
      assertAuthSession(session)
    } catch (error) {
      assertAuthSession(session)
      if ((error as { status?: number }).status === 401) notifyAuthExpired()
      throw error
    }
  }
  if (response.status === 204) return undefined as T
  const body = await response.json().catch(() => ({}))
  assertAuthSession(session)
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/auth/')) notifyAuthExpired()
    const detail = body?.detail
    const validationMessage = Array.isArray(detail)
      ? detail.find((item: unknown) => item && typeof item === 'object' && typeof (item as { msg?: unknown }).msg === 'string') as { msg?: string } | undefined
      : undefined
    const error = new Error(typeof detail === 'string' ? detail : validationMessage?.msg || detail?.message || detail?.code || `Request failed (${response.status})`)
    Object.assign(error, { status: response.status, body })
    throw error
  }
  return body as T
}

async function requestRaw(path: string, init: RequestInit = {}): Promise<Response> {
  const session = authSessionRevision()
  const send = () => fetch(`${API_ROOT}${path}`, {
    ...init,
    credentials: 'include',
    headers: { ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}), ...init.headers },
  }).catch(error => { assertAuthSession(session); throw error })
  let response = await send()
  assertAuthSession(session)
  if (response.status === 401 && accessToken && !path.startsWith('/auth/')) {
    try {
      const refreshed = await refreshAccessSession()
      assertAuthSession(session)
      // Renewal has verified the same account; keep its pending edit context.
      accessToken = refreshed.access_token
      response = await send()
      assertAuthSession(session)
    } catch (error) {
      assertAuthSession(session)
      if ((error as { status?: number }).status === 401) notifyAuthExpired()
      throw error
    }
  }
  if (response.ok) return response
  const body = await response.json().catch(() => ({}))
  assertAuthSession(session)
  if (response.status === 401 && !path.startsWith('/auth/')) notifyAuthExpired()
  const detail = body?.detail
  const validationMessage = Array.isArray(detail)
    ? detail.find((item: unknown) => item && typeof item === 'object' && typeof (item as { msg?: unknown }).msg === 'string') as { msg?: string } | undefined
    : undefined
  const error = new Error(typeof detail === 'string' ? detail : validationMessage?.msg || detail?.message || detail?.code || `Request failed (${response.status})`)
  Object.assign(error, { status: response.status, body })
  throw error
}

function responseFileName(response: Response, fallback: string) {
  const disposition = response.headers.get('content-disposition') || ''
  const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1]
  if (encoded) {
    try { return decodeURIComponent(encoded) } catch { /* use the quoted fallback below */ }
  }
  return disposition.match(/filename="([^"]+)"/i)?.[1] || fallback
}

function refreshAccessSession(): Promise<AuthResult> {
  // App bootstrap runs twice in React Strict Mode. Sharing this request keeps
  // refresh-token rotation from making the second bootstrap appear signed out.
  if (!refreshInFlight) {
    const session = authSessionRevision()
    const pending = request<AuthResult>('/auth/refresh', { method: 'POST' })
      .then(result => { assertAuthSession(session); checkRenewedAccount(result); return result })
      .finally(() => { if (refreshInFlight === pending) refreshInFlight = null })
    refreshInFlight = pending
  }
  return refreshInFlight
}

export type OnboardingStatus = 'pending' | 'viewed' | 'dismissed'

export interface CurrentUser {
  id: string
  email: string
  display_name: string
  is_platform_admin: boolean
  email_verified: boolean
  first_run_welcome_status?: OnboardingStatus
  canvas_tour_status?: OnboardingStatus
  canvas_view_mode?: CanvasViewMode
  dbml_relationships_visible?: boolean
  mfa_enabled?: boolean
}

export interface AuthResult {
  access_token: string
  user: CurrentUser
}

export interface MFASetup {
  setup_token: string
  secret: string
  provisioning_uri: string
}

export interface MFAStatus {
  required: boolean
  enabled: boolean
  verified: boolean
  verified_at: string | null
}

export interface MFAConfirmation extends AuthResult {
  recovery_codes: string[]
}

export interface SocialProvider {
  key: 'google' | 'microsoft' | 'github'
  label: string
  enabled: boolean
}

export interface AccountMessage {
  message: string
  verification_required: boolean
}

export interface ProjectInvitation {
  id: string
  project_id: string
  project_name: string
  email: string
  role: 'viewer' | 'editor' | 'administrator'
  claim_membership_id?: string | null
  status: 'pending' | 'accepted' | 'revoked' | 'expired'
  expires_at: string
  created_at: string
}

export interface PlatformUser {
  id: string
  email: string
  display_name: string
  is_active: boolean
  is_platform_admin: boolean
  refresh_session_hours_override?: number | null
  created_at: string
  updated_at: string
  associations?: AccountAssociation[]
}

export interface AccountAssociation {
  organization_id: string
  organization_name: string
  organization_role: 'owner' | 'administrator' | 'member' | null
  project_roles: Array<'owner' | 'administrator' | 'editor' | 'viewer'>
  project_count: number
  sources: Array<'organization' | 'project'>
}

export interface AdminPage<T> {
  items: T[]
  total: number
  offset: number
  limit: number
  active_platform_admins?: number
}

export interface AdminOverview {
  counts: { users: number; active_users: number; organizations: number; active_subscriptions: number; failed_billing_events: number; projects: number; boards: number; pending_proposals: number; open_support_tickets: number; open_data_rights_requests: number }
  recent_events: Array<{ id: string; actor_id: string | null; event_type: string; entity_type: string; entity_id: string | null; data: Record<string, unknown>; created_at: string }>
}

export interface AdminDataObjectSummary {
  key: string
  label: string
  count: number
  columns: string[]
  mutations?: { operations: Array<'create' | 'update' | 'delete'>; create_fields: string[]; update_fields: string[] } | null
}

export interface AdminDataObjectPage extends Omit<AdminDataObjectSummary, 'count'> {
  total: number
  offset: number
  limit: number
  rows: Array<Record<string, unknown>>
}

export interface OperationsHealth {
  status: 'ready' | 'degraded'
  environment: string
  database: { status: string; latency_ms: number; schema_revision: string }
  components: { agent_worker: string; scheduler: string; realtime: string; email: string; billing: string }
  queues: { agent_queued: number; agent_active: number; mcp_active: number; billing_failed: number; support_open: number; privacy_open: number }
  workers: {
    online: number
    stale: number
    capacity: number
    active_jobs: number
    nodes: Array<{ worker_id: string; kind: string; status: string; capacity: number; active_jobs: number; provider: string; model_name: string; version: string; last_seen_at: string }>
  }
}

export interface AnalyticsSummary {
  days: number
  total: number
  events: Array<{ event_name: ProductAnalyticsEventName; surface: ProductAnalyticsSurface; count: number }>
}

export interface SiteVisitSummary {
  days: number
  totals: { page_views: number; visits: number; signups: number; bot_page_views: number; unique_ips: number }
  /** Page views by privacy-banner choice; "unrecorded" predates consent logging. */
  consent: Record<PageViewConsent | 'unrecorded', number>
  daily: Array<{ date: string; page_views: number; visits: number; signups: number }>
  pages: Array<{ path: string; page_views: number; visits: number }>
  /** A null source is a direct arrival (typed in, bookmark, or no referrer). */
  sources: Array<{ source: string | null; visits: number }>
  devices: Array<{ device: 'desktop' | 'mobile'; page_views: number }>
}

export type PageViewConsent = 'granted' | 'declined' | 'unset'

export interface SiteVisitor {
  id: string
  created_at: string
  ip_address: string | null
  /** Null for views logged before consent was recorded. */
  consent: PageViewConsent | null
  path: string
  entrance: boolean
  source: string | null
  device: 'desktop' | 'mobile'
  is_bot: boolean
  user_agent: string | null
  user: { email: string; display_name: string } | null
}

export interface SiteVisitorPage {
  total: number
  unique_ips: number
  offset: number
  limit: number
  items: SiteVisitor[]
}

export interface Organization {
  id: string
  name: string
  role: 'owner' | 'administrator' | 'member'
  plan_key: PublicPlan['key']
  plan_source: 'system' | 'manual' | 'stripe'
  plan_name: string
  limits: PublicPlan['limits']
  usage: { projects: number; ai_credits_consumed: number; ai_credits_reserved: number; credit_balance_usd: number; credit_reserved_usd: number }
  ai_policy?: OrganizationAIPolicy
  created_at: string
  updated_at: string
}

export interface OrganizationAIPolicy {
  is_enabled: boolean
  allowed_modes: AIChatMode[]
  max_credit_budget: number
  allow_file_uploads: boolean
  model_source_policy?: 'platform_only' | 'organization_only' | 'mixed'
  default_model_selection_id?: string
}

export interface OrganizationMember {
  id: string
  organization_id: string
  user_id: string
  email: string
  display_name: string
  role: 'owner' | 'administrator' | 'member'
  ai_access?: 'allowed' | 'blocked'
  goal_access?: 'allowed' | 'blocked'
  effective_ai_access?: 'allowed' | 'blocked'
  effective_goal_access?: 'allowed' | 'blocked'
  restriction_source?: 'organization' | null
  joined_at: string
}

export interface ProjectSummary {
  id: string
  name: string
  description: string
  owner_id: string
  organization_id: string
  project_role: 'viewer' | 'editor' | 'administrator' | 'owner' | null
  member_count: number
  can_open: boolean
  can_manage_access: boolean
  model_object_count?: number
  model_object_counted_at?: string | null
}

export interface TimelinePreference {
  id?: string
  user_id?: string
  project_id?: string
  timeline_id?: string
  hierarchy_filter: string
  lane_hierarchy_filter: string
  expanded_branches: string[]
  table_preferences: Record<string, unknown>
  user_filter_ids: string[]
  sort_mode: 'outline' | 'start_asc' | 'start_desc'
  grid_frequency: 'auto' | 'daily' | 'weekly' | 'fortnightly' | 'monthly'
  visible_range_start: string | null
  visible_range_end: string | null
  shared_hierarchy_filter: 'all' | `level:${number}`
  shared_lane_hierarchy_filter: 'all' | `level:${number}`
  shared_grid_frequency: 'auto' | 'daily' | 'weekly' | 'fortnightly' | 'monthly'
  personal_overrides: { hierarchy: boolean; lane_hierarchy: boolean; grid: boolean; date_range: boolean }
  revision: number
}

export interface PortfolioProject {
  id: string
  name: string
  description: string
  organization_id: string
  progress_percent: number | null
  health: 'blocked' | 'overdue' | 'complete' | 'on_track' | 'unscheduled'
  range_start: string | null
  range_end: string | null
}

export interface PortfolioMilestone {
  id: string
  project_id: string
  project_name: string
  title: string
  start_date: string
  finish_date: string
  effective_date: string | null
  status: string
  progress_percent: number
  is_milestone: boolean
}

export interface PortfolioRisk extends PortfolioMilestone {
  risk_kind: 'blocked' | 'overdue' | 'signoff_drift'
  subject_type?: ProjectVersionSubject['type']
  subject_id?: string
}

export interface PortfolioApproval {
  id: string
  project_id: string
  project_name: string
  summary: string
  operation: string
  status: string
  created_by_id: string
  agent_run_id: string | null
  requested_by: string
  created_at: string
}

export interface PortfolioDeliveryItem {
  id: string
  task_id: string
  project_id: string
  project_name: string
  title: string
  description: string
  item_type: 'task' | 'milestone'
  status: string
  progress_percent: number
  start_date: string
  finish_date: string
}

export interface ProjectsPortfolio {
  generated_at: string
  totals: {
    projects: number
    average_progress: number
    milestones: number
    blocked: number
    overdue: number
    signoff_drift?: number
    pending_approvals: number
    delivery_items: number
  }
  projects: PortfolioProject[]
  milestones: PortfolioMilestone[]
  risks: PortfolioRisk[]
  pending_approvals: PortfolioApproval[]
  delivery_items: PortfolioDeliveryItem[]
  delivery_filters: {
    types: string[]
    statuses: string[]
  }
}

export interface AdminOrganization extends Omit<Organization, 'role'> {
  role: 'platform_admin'
  owner: { display_name: string; email: string } | null
  organization_members: number
  associated_users?: number
  underlying_plan_key?: PublicPlan['key']
  underlying_plan_source?: 'system' | 'stripe'
  entitlement_override?: null | {
    plan_key: PublicPlan['key']; reason: string; expires_at: string | null
    actor_id: string | null; created_at: string | null; is_active: boolean
    deployment_type?: DeploymentType
    actor?: { display_name: string; email: string } | null
  }
  billing: { status: string; mode: 'test' | 'live'; plan_key?: PaidPlanKey; deployment_type?: DeploymentType; billing_cycle?: BillingCycle; cancel_at_period_end: boolean } | null
}

export interface BillingStatus {
  organization_id: string
  return_to: string | null
  billing_enabled: boolean
  configured_mode: 'test' | 'live'
  plan_key: PublicPlan['key']
  plan_source: 'system' | 'manual' | 'stripe'
  credits: {
    balance_usd: number; reserved_usd: number; available_usd: number
    lifetime_purchased_usd: number; lifetime_consumed_usd: number
  }
  self_hosted_licence?: SelfHostedLicence | null
  /** Editors (owners included) occupying a seat in this workspace. */
  editors_in_use?: number | null
  subscription: null | {
    status: string
    mode: 'test' | 'live'
    plan_key: PaidPlanKey
    deployment_type?: DeploymentType
    catalog_version?: string
    pricing_unit?: 'editor' | 'workspace'
    editor_seats?: number | null
    billing_cycle: BillingCycle
    cancel_at_period_end: boolean
    current_period_end: string | null
    portal_available: boolean
    checkout_pending_until: string | null
    last_synced_at: string | null
  }
}

export interface BillingOverviewItem {
  organization_id: string
  organization_name: string
  role: 'owner' | 'administrator' | 'member'
  plan_key: PublicPlan['key']
  plan_source: 'system' | 'manual' | 'stripe'
  status: string
  deployment_type?: DeploymentType | null
  billing_cycle: 'monthly' | 'yearly' | null
  cancel_at_period_end: boolean
  current_period_end: string | null
  credits: { balance_usd: number; reserved_usd: number; available_usd: number }
  can_manage: boolean
  portal_available: boolean
}

export interface BillingCheckoutSelection {
  plan_key: PaidPlanKey
  deployment_type?: DeploymentType
  billing_cycle: BillingCycle
  editor_seats?: number
  credit_pack_id?: string
  return_to?: string
}

export interface SupportTicketEvent {
  id: string
  event_type: 'created' | 'comment' | 'status_changed' | 'priority_changed' | 'assignment_changed'
  actor_id: string | null
  actor_name: string
  message: string
  data: Record<string, unknown>
  created_at: string
}

export interface SupportTicket {
  id: string
  organization_id: string | null
  created_by_id: string | null
  assigned_to_id: string | null
  requester_email: string
  subject: string
  description: string
  status: 'open' | 'in_progress' | 'waiting_on_requester' | 'resolved' | 'closed'
  priority: 'normal' | 'high' | 'urgent'
  resolved_at: string | null
  created_at: string
  updated_at: string
  events: SupportTicketEvent[]
}

export interface SupportAssistantMessage {
  role: 'user' | 'assistant'
  content: string
}

export interface SupportAssistantResponse {
  response: string
  mode: 'ai' | 'product_guide'
  suggest_ticket: boolean
}

export interface SupportTicketDraft {
  subject: string
  description: string
  priority: SupportTicket['priority']
}

export interface SupportTicketRefinementResponse {
  response: string
  mode: 'ai' | 'product_guide'
  ready: boolean
  ticket_data: SupportTicketDraft | null
  cancelled: boolean
}

export interface DataRightsRequest {
  id: string
  user_id: string | null
  requester_email: string
  request_type: 'access' | 'export' | 'correction' | 'restriction' | 'deletion'
  status: 'submitted' | 'in_review' | 'waiting_on_requester' | 'fulfilled' | 'rejected' | 'cancelled'
  assigned_to_id: string | null
  due_at: string
  resolved_at: string | null
  resolution_summary: string
  created_at: string
  updated_at: string
}

export interface BillingWebhookEvent {
  id: string
  provider_event_id: string
  event_type: string
  object_id: string
  livemode: boolean
  event_created_at: string
  status: 'processing' | 'succeeded' | 'ignored' | 'failed' | 'rejected'
  attempt_count: number
  last_error: string
  processed_at: string | null
  created_at: string
  updated_at: string
}

export interface ProjectVersionSummary {
  id: string
  project_id: string
  sequence: number
  label: string
  artifact_kind: 'snapshot' | 'diff'
  created_at: string
  created_by: { id: string; display_name: string; email: string }
  is_latest: boolean
  storage_bytes: number
  release_status: 'unreleased' | 'released' | 'withdrawn'
  release_notes: string
  released_at: string | null
  released_by_id: string | null
  goal_id?: string | null
  provenance?: { source: string; kind?: string; goal_id?: string; provider?: string; model_name?: string; reasoning_effort?: string | null } | null
  changed_subjects?: ProjectVersionSubject[]
}

export interface ProjectVersionSubject {
  id: string
  type: 'project' | 'board' | 'bpmn' | 'database' | 'timeline' | 'document' | 'activity' | 'other'
  subject_id: string
  name: string
  sequence: number
  change_kind: 'added' | 'changed' | 'removed'
}

export interface ProjectVersionSearchResponse {
  items: ProjectVersionSummary[]
  total: number
  next_cursor: string | null
  facets: { types: ProjectVersionSubject['type'][]; subjects_total: number; local_filtering: boolean }
}

export interface SignoffMatrixSummary {
  items: Array<{ type: ProjectVersionSubject['type']; subject_id: string; name: string; latest_sequence: number; status: 'aligned' | 'drift' | 'gap' | 'no_policy'; approved: number; required: number; drift: boolean; evidence: Array<{ signer_id: string; status: string; decision_sequence: number | null; approved_sequence: number | null }>; explanation: string[] }>
  counts: { total: number; aligned: number; drift: number; gap: number }
}

export interface SignoffMatrixDetail {
  type: ProjectVersionSubject['type']; subject_id: string; name: string; next_cursor: string | null
  versions: Array<{ id: string; project_version_id?: string; sequence: number; label: string; created_at: string }>
  signers: Array<{ id: string; display_name: string; active: boolean }>
  cells: Array<{ id?: string; version_id: string; signer_id: string; status: 'pending' | 'approved' | 'changes_requested' | 'cancelled'; comment: string; decided_at: string | null }>
}

export type PlanKey = 'free' | 'pro' | 'team' | 'enterprise'
export type PaidPlanKey = 'pro' | 'team'
export type DeploymentType = 'hosted' | 'self_hosted'
export type BillingCycle = 'monthly' | 'yearly'

export interface PlanPriceOption {
  amount_usd: number
  currency: 'usd'
  /** editor: the amount is per editor seat (Costruct-hosted); workspace: one flat price. */
  pricing_unit: 'editor' | 'workspace'
  /** Fewest seats that can be bought: self-hosted licences start at 4 editors. */
  minimum_seats: number
  catalog_version: string
  checkout_available: boolean
}

export interface PlanDeploymentOption {
  label: string
  /** subscription: self-service price; trial/free: evaluation only; contact: Enterprise quote. */
  kind: 'subscription' | 'trial' | 'free' | 'contact'
  monthly: PlanPriceOption | null
  yearly: PlanPriceOption | null
  from_monthly_usd: number | null
  checkout_available: boolean
  /** Self-hosted production use is free up to this many editors. */
  free_up_to_editors: number | null
}

export interface SelfHostedLicence {
  id: string
  source: 'stripe' | 'manual'
  plan_key: PaidPlanKey | 'enterprise'
  status: 'active' | 'lapsed'
  editor_allowance: number | null
  update_channel: string
  updates_covered_until: string | null
  last_covered_release: string
  lapsed_at: string | null
}

export interface PublicPlan {
  id: string
  key: PlanKey
  ref_name: PlanKey
  name: string
  description: string
  mode: 'test' | 'live'
  duration_months: number
  price_monthly_usd: number | null
  price_yearly_usd: number | null
  max_users: number | null
  max_historical_model_count: number | null
  max_historical_time_period: number | null
  max_projects: number | null
  max_viewers_per_project: number | null
  included_editor_seats: number
  /** Most editors the plan allows; null means no plan cap (Team) or by agreement (Enterprise). */
  editor_allowance: number | null
  /** Most editor seats that can be bought online; null for Enterprise. */
  seat_limit: number | null
  per_seat_price_monthly_usd: number | null
  is_public: boolean
  sort_order: number
  self_service: boolean
  production_use: boolean
  checkout_available: boolean
  deployments: Record<DeploymentType, PlanDeploymentOption>
  extra_seat_checkout_available: boolean
  limits: { projects: number | null; members_per_project: number | null; editors?: number | null; ai_credits: number | null }
  features: string[]
}

export interface CreditPack {
  id: string
  name: string
  credit_amount_usd: number
  price_usd: number
  sort_order: number
  checkout_available: boolean
}

export interface ProjectVersionDetail extends ProjectVersionSummary {
  summary: { added: number; updated: number; removed: number; total: number }
  sections: Array<{
    section: string
    label: string
    added: Array<{ id: string; label: string }>
    updated: Array<{ id: string; label: string; fields: string[] }>
    removed: Array<{ id: string; label: string }>
  }>
  protected_content?: { boards: number; items: number }
}

export interface ProjectVersionComparison {
  from_version: Pick<ProjectVersionSummary, 'id' | 'sequence' | 'label'>
  to_version: Pick<ProjectVersionSummary, 'id' | 'sequence' | 'label'>
  summary: ProjectVersionDetail['summary']
  sections: ProjectVersionDetail['sections']
  protected_content?: { boards: number; items: number }
}

export interface ProjectVersionReview {
  id: string
  project_id: string
  version_id: string
  reviewer: { id: string; display_name: string; email: string }
  requested_by_id: string
  goal_id?: string | null
  is_lead: boolean
  status: 'pending' | 'approved' | 'changes_requested' | 'cancelled'
  comment: string
  created_at: string
  updated_at: string
}

interface MyApprovalBase {
  id: string
  project: { id: string; name: string; organization_id: string }
  requested_by: { id: string; display_name: string; email: string }
  created_at: string
  updated_at: string
}

export interface MyVersionReviewApproval extends MyApprovalBase {
  kind: 'version_review'
  review: {
    id: string
    project_id: string
    version_id: string
    goal_id: string | null
    is_lead: boolean
    status: 'pending'
    comment: string
  }
  version: ProjectVersionSummary
}

export interface MyChangeProposalApproval extends MyApprovalBase {
  kind: 'change_proposal'
  proposal: ChangeProposal
}

export interface MyItemSignoffApproval extends MyApprovalBase {
  kind: 'item_signoff'
  signoff: { id: string; version_subject_id: string; status: 'pending'; comment: string }
  subject: { type: ProjectVersionSubject['type']; id: string; name: string; sequence: number }
  version: { id: string; sequence: number; label: string }
}

export type MyApproval = MyVersionReviewApproval | MyChangeProposalApproval | MyItemSignoffApproval

export interface MyApprovalsResponse {
  generated_at: string
  counts: { total: number; version_reviews: number; item_signoffs?: number; change_proposals: number }
  items: MyApproval[]
}

export interface ProjectVersionRestoreResult {
  target_version_id: string
  safety_version_id: string
  board_ids: string[]
  restored_version: ProjectVersionDetail
}

export interface ProjectGovernanceReadiness {
  score: number
  status: 'ready' | 'controlled' | 'not_ready'
  checks: Array<{ key: string; label: string; status: 'ready' | 'partial' | 'missing' | 'blocked'; detail: string; points: number; max_points: number; finding_count?: number; in_plan_count?: number; drilldown_available?: boolean }>
  counts: { versions: number; documents: number; members: number; reviews: number; released_versions: number; pending_proposals: number; failed_runs: number; bpmn_control_nodes: number; bpmn_controls: number; ready_bpmn_controls: number; tasks: number; ready_tasks: number; signoff_drift: number; signoff_gaps: number }
  dossier: {
    versions: Array<{ id: string; sequence: number; label: string; release_status: string; created_at: string }>
    documents: Array<{ id: string; title: string; updated_at: string }>
    proposals: Array<{ id: string; summary: string; operation: string; status: string; created_at: string }>
    runs: Array<{ id: string; title: string; status: string; created_at: string }>
    controls: Array<{ id: string; node_id: string; control_id: string; name: string; owner: string; status: string; testing_status: string; evidence_complete: boolean; missing_fields: string[] }>
    tasks: Array<{ id: string; title: string; status: string; evidence_complete: boolean; missing_fields: string[]; has_custom_evidence: boolean }>
    signoffs: SignoffMatrixSummary['items']
    context: { project_description_ready: boolean; meaningful_documents: number }
    audit: Array<{ id: string; event_type: string; entity_type: string; source: string; created_at: string }>
  }
}

export interface ReadinessFinding {
  id: string
  check_key: string
  status: 'open' | 'in_plan'
  title: string
  detail: string
  missing_fields: string[]
  group: { id: string; label: string }
  source: {
    kind: string
    id: string
    board_id?: string | null
    board_name?: string | null
    process_id?: string | null
    process_label?: string | null
    node_id?: string | null
    node_label?: string | null
    control_id?: string | null
    task_id?: string | null
    version_id?: string | null
  }
  suggested_title: string
  suggested_description: string
  suggested_responsible_user_id: string | null
  suggested_accountable_user_id: string | null
  in_plan: boolean
  linked_task_ids: string[]
}

export interface ReadinessCheckFindings {
  check_key: string
  total: number
  offset: number
  limit: number
  findings: ReadinessFinding[]
}

export interface RemediationTarget {
  id: string
  name: string
  revision: number
  range_start: string | null
  range_end: string | null
  lanes: Array<Pick<TimelineLane, 'id' | 'parent_id' | 'label' | 'sort_order' | 'sibling_order'>>
  placements: Array<{ board_id: string; board_name: string; canvas_node_id: string }>
}

export interface ReadinessRemediationItemInput {
  findingIds: string[]
  title: string
  description: string
  responsibleUserId: string
  accountableUserId: string
  startDate: string
  finishDate: string
  laneId?: string | null
}

export interface ReadinessRemediationResult {
  dryRun: boolean
  canApply: boolean
  timelineId: string
  timelineRevision: number
  lane: { id: string | null; label: string; willCreate: boolean }
  warnings: string[]
  items: Array<ReadinessRemediationItemInput & { sourceKinds: string[]; action: 'create' | 'update' }>
  summary: { activities: number; findings: number }
  createdTaskIds?: string[]
  updatedTaskIds?: string[]
  timelineTaskIds?: string[]
  placements?: Array<{ boardId: string; canvasNodeId: string }>
}

export interface TimelineHistoryState {
  timeline: Pick<Timeline, 'name' | 'range_start' | 'range_end' | 'display_config'>
  lanes: Array<Pick<TimelineLane, 'id' | 'parent_id' | 'label' | 'sort_order' | 'sibling_order' | 'collapsed' | 'base_height'>>
  tasks: Array<Pick<Task, 'id' | 'title' | 'description' | 'status' | 'progress' | 'is_milestone' | 'metadata_values'>>
  timelineTasks: Array<Pick<BoardSnapshot['timelineTasks'][number], 'id' | 'task_id' | 'parent_id' | 'sibling_order' | 'lane_id' | 'stack_index' | 'start_date' | 'finish_date'>>
  dependencies: Array<Pick<BoardSnapshot['timelineDependencies'][number], 'id' | 'predecessor_id' | 'successor_id' | 'dependency_type' | 'lag_days'>>
  assignments: Assignment[]
}

export interface ResourceDetails {
  id: string
  name: string
  resource_type: 'board' | 'item' | 'project_user'
  usage_count: number
  placements?: Array<{
    board_id: string
    board_name: string
    canvas_node_id: string
    node_type: string
    label: string
    link_type: 'primary' | 'bpmn_source'
    process_id: string | null
    process_name: string | null
    pool_id: string | null
    pool_name: string | null
    lane_id: string | null
    lane_name: string | null
  }>
}

export type BoardDuplicateMode = 'independent' | 'linked' | 'exclude'

export interface BoardDuplicateOptions {
  has_bpmn: boolean
  processes: Array<{ id: string; name: string; governed: boolean }>
  modes: BoardDuplicateMode[]
}

export interface ProjectPaneState {
  explorer: { pinned: boolean; width: number }
  versions: { pinned: boolean; width: number }
  dbml: { pinned: boolean; width: number; database_id: string | null; table_id: string | null }
}

export interface ProjectPreferences {
  pane_state: ProjectPaneState
  export_settings: CanvasExportSettings | Record<string, never>
  colour_presets: ProjectColourPreset[]
  node_colour_defaults?: { version: number; kinds: NodeColourDefaults }
  project_collaboration: { live_cursors_enabled: boolean }
  user_collaboration: { share_cursor: boolean }
  user_access_warnings: { mixed_visibility_dismissed: boolean }
  bpmn_spacing_suggestions?: boolean
}

export interface DatabaseDbmlImport {
  content: string
  table_count: number
  available_tables: string[]
  selected_tables: string[]
  capabilities: string[]
  limitations: string[]
  source: { instance_id?: string; name: string; engine: DatabaseEngine; environment?: DatabaseEnvironment }
}

export const api = {
  publicPlans: () => request<PublicPlan[]>('/public/plans'),
  publicCreditPacks: () => request<CreditPack[]>('/public/credit-packs'),
  definitionPlatform: () => request<{ key: string }>('/auth/definition-platform'),
  socialProviders: () => request<SocialProvider[]>('/auth/social/providers'),
  login: (email: string, password: string) => request<AuthResult>('/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) }),
  register: (email: string, password: string, displayName: string) => request<AuthResult | AccountMessage>('/auth/register', { method: 'POST', body: JSON.stringify({ email, password, display_name: displayName }) }),
  requestEmailVerification: (email: string) => request<AccountMessage>('/auth/verification/request', { method: 'POST', body: JSON.stringify({ email }) }),
  confirmEmailVerification: (token: string) => request<AccountMessage>('/auth/verification/confirm', { method: 'POST', body: JSON.stringify({ token }) }),
  requestPasswordReset: (email: string) => request<AccountMessage>('/auth/password-reset/request', { method: 'POST', body: JSON.stringify({ email }) }),
  confirmPasswordReset: (token: string, password: string) => request<AccountMessage>('/auth/password-reset/confirm', { method: 'POST', body: JSON.stringify({ token, password }) }),
  previewInvitation: (token: string) => request<ProjectInvitation>('/invitations/preview', { method: 'POST', body: JSON.stringify({ token }) }),
  acceptInvitation: (token: string) => request<{ project_id: string; project_name: string; membership_id: string; role: string }>('/invitations/accept', { method: 'POST', body: JSON.stringify({ token }) }),
  refresh: refreshAccessSession,
  mfaStatus: () => request<MFAStatus>('/auth/mfa/status'),
  setupMFA: () => request<MFASetup>('/auth/mfa/setup', { method: 'POST' }),
  confirmMFA: (setupToken: string, code: string) => request<MFAConfirmation>('/auth/mfa/confirm', { method: 'POST', body: JSON.stringify({ setup_token: setupToken, code }) }),
  verifyMFA: (code: string) => request<AuthResult>('/auth/mfa/verify', { method: 'POST', body: JSON.stringify({ code }) }),
  logout: () => request<void>('/auth/logout', { method: 'POST' }).catch(error => { if (!(error instanceof AuthSessionChangedError)) throw error }),
  me: () => request<AuthResult['user']>('/auth/me'),
  updateOnboarding: (payload: { first_run_welcome_status?: Exclude<OnboardingStatus, 'pending'>; canvas_tour_status?: Exclude<OnboardingStatus, 'pending'> }) => request<AuthResult['user']>('/auth/onboarding', { method: 'PATCH', body: JSON.stringify(payload) }),
  updateUserPreferences: (payload: { canvas_view_mode?: CanvasViewMode; dbml_relationships_visible?: boolean }) => request<AuthResult['user']>('/auth/preferences', { method: 'PATCH', body: JSON.stringify(payload) }),
  organizations: () => request<Organization[]>('/organizations'),
  patchOrganization: (organizationId: string, name: string) => request<Organization>(`/organizations/${organizationId}`, { method: 'PATCH', body: JSON.stringify({ name }) }),
  organizationAIPolicy: (organizationId: string) => request<OrganizationAIPolicy>(`/organizations/${organizationId}/ai-policy`),
  patchOrganizationAIPolicy: (organizationId: string, policy: OrganizationAIPolicy) => request<OrganizationAIPolicy>(`/organizations/${organizationId}/ai-policy`, { method: 'PATCH', body: JSON.stringify(policy) }),
  organizationAIProviders: (organizationId: string) => request<OrganizationAIProviderCatalogue>(`/organizations/${organizationId}/ai-providers`),
  putOrganizationAIProvider: (organizationId: string, provider: OrganizationAIProviderType, payload: { api_key?: string; endpoint_url?: string; is_active: boolean }) => request<OrganizationAIProviderConnection>(`/organizations/${organizationId}/ai-providers/${provider}`, { method: 'PUT', body: JSON.stringify(payload) }),
  deleteOrganizationAIProvider: (organizationId: string, provider: OrganizationAIProviderType) => request<void>(`/organizations/${organizationId}/ai-providers/${provider}`, { method: 'DELETE' }),
  testOrganizationAIProvider: (organizationId: string, provider: OrganizationAIProviderType, modelId?: string) => request<{ status: 'healthy'; model_id: string; latency_ms: number }>(`/organizations/${organizationId}/ai-providers/${provider}/test`, { method: 'POST', body: JSON.stringify({ model_id: modelId || null }) }),
  refreshOrganizationAIModels: (organizationId: string, provider: OrganizationAIProviderType) => request<{ provider: string; discovered: number; created: number; unavailable: number }>(`/organizations/${organizationId}/ai-providers/${provider}/models/refresh`, { method: 'POST' }),
  createOrganizationAIModel: (organizationId: string, provider: OrganizationAIProviderType, payload: { model_id: string; display_name?: string }) => request<OrganizationAIModel>(`/organizations/${organizationId}/ai-providers/${provider}/models`, { method: 'POST', body: JSON.stringify(payload) }),
  patchOrganizationAIModel: (organizationId: string, provider: OrganizationAIProviderType, modelId: string, payload: { display_name?: string; is_enabled?: boolean; is_default?: boolean; reasoning_effort?: string | null }) => request<OrganizationAIModel>(`/organizations/${organizationId}/ai-providers/${provider}/models/${modelId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  organizationMembers: (organizationId: string) => request<OrganizationMember[]>(`/organizations/${organizationId}/members`),
  addOrganizationMember: (organizationId: string, payload: { email: string; role: 'administrator' | 'member' }) => request<OrganizationMember>(`/organizations/${organizationId}/members`, { method: 'POST', body: JSON.stringify(payload) }),
  patchOrganizationMember: (organizationId: string, membershipId: string, role: 'administrator' | 'member') => request<OrganizationMember>(`/organizations/${organizationId}/members/${membershipId}`, { method: 'PATCH', body: JSON.stringify({ role }) }),
  patchOrganizationMemberAIAccess: (organizationId: string, membershipId: string, payload: { ai_access: 'allowed' | 'blocked'; goal_access: 'allowed' | 'blocked' }) => request<OrganizationMember>(`/organizations/${organizationId}/members/${membershipId}/ai-access`, { method: 'PATCH', body: JSON.stringify(payload) }),
  removeOrganizationMember: (organizationId: string, membershipId: string) => request<void>(`/organizations/${organizationId}/members/${membershipId}`, { method: 'DELETE' }),
  supportTickets: () => request<SupportTicket[]>('/support/tickets'),
  askSupportAssistant: (message: string, conversationHistory: SupportAssistantMessage[], pageContext: Record<string, string> = {}) => request<SupportAssistantResponse>('/support/assistant', { method: 'POST', body: JSON.stringify({ message, conversation_history: conversationHistory.slice(-10), page_context: pageContext }) }),
  refineSupportTicket: (message: string, conversationHistory: SupportAssistantMessage[], pageContext: Record<string, string> = {}, intent: 'support' | 'bug_report' | 'feature_request' | 'billing' | 'feedback' = 'support') => request<SupportTicketRefinementResponse>('/support/assistant/ticket-draft', { method: 'POST', body: JSON.stringify({ intent, message, conversation_history: conversationHistory.slice(-10), page_context: pageContext }) }),
  createSupportTicket: (payload: { organization_id?: string; subject: string; description: string; priority?: SupportTicket['priority'] }) => request<SupportTicket>('/support/tickets', { method: 'POST', body: JSON.stringify(payload) }),
  commentSupportTicket: (ticketId: string, message: string, emailRequester = false) => request<SupportTicket>(`/support/tickets/${ticketId}/comments`, { method: 'POST', body: JSON.stringify({ message, email_requester: emailRequester }) }),
  dataRightsRequests: () => request<DataRightsRequest[]>('/privacy/requests'),
  createDataRightsRequest: (requestType: DataRightsRequest['request_type']) => request<DataRightsRequest>('/privacy/requests', { method: 'POST', body: JSON.stringify({ request_type: requestType }) }),
  personalDataExport: () => request<Record<string, unknown>>('/privacy/export'),
  billingOverview: () => request<BillingOverviewItem[]>('/billing/overview'),
  billingStatus: (organizationId: string) => request<BillingStatus>(`/organizations/${organizationId}/billing`),
  selfHostedLicence: (organizationId: string) => request<{ licence: Record<string, unknown>; signature: { algorithm: 'Ed25519'; public_key: string; value: string } }>(`/organizations/${organizationId}/billing/self-hosted-licence`),
  updateEditorSeats: (organizationId: string, editorSeats: number) => request<BillingStatus>(`/organizations/${organizationId}/billing/seats`, { method: 'POST', body: JSON.stringify({ editor_seats: editorSeats }) }),
  createBillingCheckout: (organizationId: string, selection: BillingCheckoutSelection) => request<{ url: string; expires_at: string | null }>(`/organizations/${organizationId}/billing/checkout`, { method: 'POST', body: JSON.stringify(selection) }),
  reconcileBillingCheckout: (organizationId: string, checkoutSessionId = '', cancelled = false) => request<BillingStatus>(`/organizations/${organizationId}/billing/reconcile`, { method: 'POST', body: JSON.stringify({ ...(checkoutSessionId ? { checkout_session_id: checkoutSessionId } : {}), cancelled }) }),
  cancelBillingSubscription: (organizationId: string) => request<BillingStatus>(`/organizations/${organizationId}/billing/cancel`, { method: 'POST' }),
  createCreditCheckout: (organizationId: string, creditPackId: string, returnTo = '') => request<{ url: string; expires_at: string | null }>(`/organizations/${organizationId}/billing/credits/checkout`, { method: 'POST', body: JSON.stringify({ credit_pack_id: creditPackId, ...(returnTo ? { return_to: returnTo } : {}) }) }),
  createBillingPortal: (organizationId: string) => request<{ url: string }>(`/organizations/${organizationId}/billing/portal`, { method: 'POST' }),
  projects: () => request<ProjectSummary[]>('/projects'),
  project: (projectId: string) => request<ProjectSummary>(`/projects/${projectId}`),
  projectsPortfolio: () => request<ProjectsPortfolio>('/projects/portfolio'),
  myApprovals: (projectId?: string) => request<MyApprovalsResponse>(`/projects/my-approvals${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ''}`),
  createProject: (payload: unknown) => request<ProjectSummary>('/projects', { method: 'POST', body: JSON.stringify(payload) }),
  deleteProject: (projectId: string) => request<void>(`/projects/${projectId}`, { method: 'DELETE' }),
  projectPreferences: (projectId: string) => request<ProjectPreferences>(`/projects/${projectId}/preferences`),
  updateProjectPreferences: (projectId: string, paneState: ProjectPaneState) => request<ProjectPreferences>(`/projects/${projectId}/preferences`, { method: 'PUT', body: JSON.stringify({ pane_state: paneState }) }),
  updateProjectExportSettings: (projectId: string, exportSettings: CanvasExportSettings) => request<ProjectPreferences>(`/projects/${projectId}/preferences`, { method: 'PUT', body: JSON.stringify({ export_settings: exportSettings }) }),
  updateProjectColourPresets: (projectId: string, colourPresets: ProjectColourPreset[]) => request<ProjectPreferences>(`/projects/${projectId}/preferences`, { method: 'PUT', body: JSON.stringify({ colour_presets: colourPresets }) }),
  updateProjectNodeColourDefaults: (projectId: string, defaults: NodeColourDefaults) => request<ProjectPreferences>(`/projects/${projectId}/preferences`, { method: 'PUT', body: JSON.stringify({ node_colour_defaults: serializeNodeColourDefaults(defaults) }) }),
  updateProjectCollaboration: (projectId: string, liveCursorsEnabled: boolean) => request<ProjectPreferences>(`/projects/${projectId}/preferences`, { method: 'PUT', body: JSON.stringify({ project_collaboration: { live_cursors_enabled: liveCursorsEnabled } }) }),
  updateBpmnSpacingSuggestions: (projectId: string, enabled: boolean) => request<ProjectPreferences>(`/projects/${projectId}/preferences`, { method: 'PUT', body: JSON.stringify({ bpmn_spacing_suggestions: enabled }) }),
  updateAccessWarnings: (projectId: string, mixedVisibilityDismissed: boolean) => request<ProjectPreferences>(`/projects/${projectId}/preferences`, { method: 'PUT', body: JSON.stringify({ user_access_warnings: { mixed_visibility_dismissed: mixedVisibilityDismissed } }) }),
  updateUserCollaboration: (projectId: string, shareCursor: boolean) => request<ProjectPreferences>(`/projects/${projectId}/preferences`, { method: 'PUT', body: JSON.stringify({ user_collaboration: { share_cursor: shareCursor } }) }),
  projectVersions: (projectId: string) => request<ProjectVersionSummary[]>(`/projects/${projectId}/versions`),
  projectGovernanceReadiness: (projectId: string) => request<ProjectGovernanceReadiness>(`/projects/${projectId}/governance/readiness`),
  projectReadinessCheck: (projectId: string, checkKey: string) => request<ReadinessCheckFindings>(`/projects/${projectId}/governance/readiness/checks/${encodeURIComponent(checkKey)}`),
  projectRemediationTargets: (projectId: string) => request<{ timelines: RemediationTarget[] }>(`/projects/${projectId}/governance/remediation-targets`),
  projectReadinessRemediationPlan: (projectId: string, payload: { clientRequestId: string; dryRun: boolean; timelineId: string; baseRevision: number; laneId?: string | null; items: ReadinessRemediationItemInput[] }) => request<ReadinessRemediationResult>(`/projects/${projectId}/governance/remediation-plan`, { method: 'POST', body: JSON.stringify(payload) }),
  dbmlVersions: (projectId: string, databaseModelObjectId: string) => request<DbmlVersion[]>(`/projects/${projectId}/dbml-databases/${databaseModelObjectId}/versions`),
  dbmlVersion: (projectId: string, databaseModelObjectId: string, versionId: string) => request<DbmlVersion>(`/projects/${projectId}/dbml-databases/${databaseModelObjectId}/versions/${versionId}`),
  createDbmlVersion: (projectId: string, databaseModelObjectId: string, payload: { title: string; description: string; change_reason: string; content: string; schema_snapshot: DbmlSchema; examples: Record<string, DbmlExampleRow[]>; table_count: number }) => request<DbmlVersion>(`/projects/${projectId}/dbml-databases/${databaseModelObjectId}/versions`, { method: 'POST', body: JSON.stringify(payload) }),
  applyAtomicDbmlPatch: (projectId: string, databaseModelObjectId: string, payload: unknown) => request<unknown>(`/projects/${projectId}/dbml-databases/${databaseModelObjectId}/schema-patch`, { method: 'POST', body: JSON.stringify(payload) }),
  exportDbmlDatabase: (projectId: string, databaseModelObjectId: string, format: 'dbml' | 'databricks') => request<{ format: string; filename: string; mediaType: string; content: string }>(`/projects/${projectId}/dbml-databases/${databaseModelObjectId}/export?format=${format}`),
  saveProjectVersion: (projectId: string, label?: string) => request<ProjectVersionSummary>(`/projects/${projectId}/versions`, { method: 'POST', body: JSON.stringify({ label: label || null }) }),
  projectVersion: (projectId: string, versionId: string) => request<ProjectVersionDetail>(`/projects/${projectId}/versions/${versionId}`),
  compareProjectVersions: (projectId: string, fromVersionId: string, toVersionId: string) => request<ProjectVersionComparison>(`/projects/${projectId}/versions/${toVersionId}/compare?from_version_id=${encodeURIComponent(fromVersionId)}`),
  renameProjectVersion: (projectId: string, versionId: string, label: string) => request<ProjectVersionDetail>(`/projects/${projectId}/versions/${versionId}`, { method: 'PATCH', body: JSON.stringify({ label }) }),
  releaseProjectVersion: (projectId: string, versionId: string, releaseNotes = '') => request<ProjectVersionDetail>(`/projects/${projectId}/versions/${versionId}/release`, { method: 'POST', body: JSON.stringify({ confirmation: 'RELEASE', release_notes: releaseNotes }) }),
  withdrawProjectVersionRelease: (projectId: string, versionId: string, reason: string) => request<ProjectVersionDetail>(`/projects/${projectId}/versions/${versionId}/release/withdraw`, { method: 'POST', body: JSON.stringify({ confirmation: 'WITHDRAW', reason }) }),
  restoreProjectVersion: (projectId: string, versionId: string) => request<ProjectVersionRestoreResult>(`/projects/${projectId}/versions/${versionId}/restore`, { method: 'POST', body: JSON.stringify({ confirmation: 'RESTORE' }) }),
  projectVersionSnapshot: (projectId: string, versionId: string, boardId: string) => request<BoardSnapshot>(`/projects/${projectId}/versions/${versionId}/boards/${boardId}/snapshot`),
  projectVersionReviews: (projectId: string, versionId: string) => request<ProjectVersionReview[]>(`/projects/${projectId}/versions/${versionId}/reviews`),
  requestProjectVersionReview: (projectId: string, versionId: string, reviewerId: string, comment = '', isLead = false) => request<ProjectVersionReview>(`/projects/${projectId}/versions/${versionId}/reviews`, { method: 'POST', body: JSON.stringify({ reviewer_id: reviewerId, comment, is_lead: isLead }) }),
  decideProjectVersionReview: (projectId: string, versionId: string, reviewId: string, status: 'approved' | 'changes_requested', comment = '') => request<ProjectVersionReview>(`/projects/${projectId}/versions/${versionId}/reviews/${reviewId}`, { method: 'PATCH', body: JSON.stringify({ status, comment }) }),
  projectUsers: (projectId: string) => request<ProjectUser[]>(`/projects/${projectId}/memberships`),
  addProjectUser: (projectId: string, payload: unknown) => request<ProjectUser>(`/projects/${projectId}/memberships`, { method: 'POST', body: JSON.stringify(payload) }),
  inviteProjectUser: (projectId: string, payload: { email: string; role: 'viewer' | 'editor' | 'administrator' }) => request<ProjectInvitation>(`/projects/${projectId}/invitations`, { method: 'POST', body: JSON.stringify(payload) }),
  projectInvitations: (projectId: string) => request<ProjectInvitation[]>(`/projects/${projectId}/invitations`),
  revokeProjectInvitation: (projectId: string, invitationId: string) => request<void>(`/projects/${projectId}/invitations/${invitationId}`, { method: 'DELETE' }),
  projectUserDetails: (projectId: string, userId: string) => request<ResourceDetails>(`/projects/${projectId}/memberships/users/${userId}/details`),
  patchProjectUser: (projectId: string, membershipId: string, payload: { role: 'viewer' | 'editor' | 'administrator' }) => request<ProjectUser>(`/projects/${projectId}/memberships/${membershipId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  claimPendingProjectUser: (projectId: string, membershipId: string, payload: { email: string; role: 'viewer' | 'editor' | 'administrator' }) => request<ProjectInvitation>(`/projects/${projectId}/memberships/${membershipId}/claim-invitation`, { method: 'POST', body: JSON.stringify(payload) }),
  patchProjectUserAIAccess: (projectId: string, membershipId: string, payload: { ai_access: 'allowed' | 'blocked'; goal_access: 'allowed' | 'blocked' }) => request<ProjectUser>(`/projects/${projectId}/memberships/${membershipId}/ai-access`, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteProjectUser: (projectId: string, membershipId: string) => request<void>(`/projects/${projectId}/memberships/${membershipId}`, { method: 'DELETE' }),
  mcpTokens: (projectId: string) => request<MCPToken[]>(`/projects/${projectId}/mcp-tokens`),
  createMcpToken: (projectId: string, payload: { name: string; access_level: 'read' | 'propose' | 'write'; expires_in_days?: number; expires_in_hours?: number; capabilities?: string[] }) => request<CreatedMCPToken>(`/projects/${projectId}/mcp-tokens`, { method: 'POST', body: JSON.stringify(payload) }),
  revokeMcpToken: (projectId: string, tokenId: string) => request<void>(`/projects/${projectId}/mcp-tokens/${tokenId}`, { method: 'DELETE' }),
  changeProposals: (projectId: string) => request<ChangeProposal[]>(`/projects/${projectId}/change-proposals`),
  decideChangeProposal: (projectId: string, proposalId: string, decision: 'approve' | 'reject', comment = '') => request<ChangeProposal>(`/projects/${projectId}/change-proposals/${proposalId}`, { method: 'PATCH', body: JSON.stringify({ decision, comment }) }),
  agentRuns: (projectId: string) => request<AgentRun[]>(`/projects/${projectId}/agent-runs`),
  createAgentRun: (projectId: string, payload: { title: string; instructions: string; max_attempts?: number; credit_budget?: number }) => request<AgentRun>(`/projects/${projectId}/agent-runs`, { method: 'POST', body: JSON.stringify(payload) }),
  cancelAgentRun: (projectId: string, runId: string) => request<AgentRun>(`/projects/${projectId}/agent-runs/${runId}/cancel`, { method: 'POST' }),
  retryAgentRun: (projectId: string, runId: string, reason = '') => request<AgentRun>(`/projects/${projectId}/agent-runs/${runId}/retry`, { method: 'POST', body: JSON.stringify({ reason }) }),
  undoPlanAgentRun: (projectId: string, runId: string, acknowledgeInterveningChanges = false) => request<AgentRun>(`/projects/${projectId}/agent-runs/${runId}/undo`, { method: 'POST', body: JSON.stringify({ confirmation: 'UNDO', acknowledge_intervening_changes: acknowledgeInterveningChanges }) }),
  aiSkills: (projectId: string, includePolicyDisabled = false) => request<AISkill[]>(`/projects/${projectId}/ai/skills${includePolicyDisabled ? '?include_policy_disabled=true' : ''}`),
  aiModels: (projectId: string) => request<AIModelCatalogue>(`/projects/${projectId}/ai/models`),
  adminAIConfiguration: () => request<PlatformAIOverview>('/admin/ai/configuration'),
  patchAdminAIConfiguration: (payload: Partial<Pick<AIPlatformConfiguration, 'is_enabled' | 'provider' | 'model_name' | 'support_model_name' | 'reasoning_effort' | 'max_credit_budget' | 'allow_file_uploads' | 'system_instructions' | 'organization_byok_enabled' | 'organization_byok_provider_types' | 'custom_ai_endpoints_enabled' | 'organization_ai_allowed_hosts' | 'organization_ai_allowed_cidrs' | 'monthly_ai_budget_usd' | 'ai_cost_variance_tolerance_usd' | 'ai_cost_variance_tolerance_percent'>>) => request<AIPlatformConfiguration>('/admin/ai/configuration', { method: 'PATCH', body: JSON.stringify(payload) }),
  adminAIProviders: () => request<AIProviderConfiguration[]>('/admin/ai/providers'),
  upsertAdminAIProvider: (provider: AIProviderConfiguration['provider'], payload: { api_key?: string; is_active: boolean; is_default: boolean; default_model_name: string; support_model_name: string }) => request<AIProviderConfiguration>(`/admin/ai/providers/${provider}`, { method: 'PUT', body: JSON.stringify(payload) }),
  testAdminAIProvider: (provider: AIProviderConfiguration['provider']) => request<{ provider: string; model_name: string; latency_ms: number; status: string }>(`/admin/ai/providers/${provider}/test`, { method: 'POST' }),
  refreshAdminAIModels: (provider: AIProviderConfiguration['provider']) => request<{ provider: string; discovered: number; updated: number; unavailable: number }>(`/admin/ai/providers/${provider}/refresh-models`, { method: 'POST' }),
  adminAIModels: (provider = '') => request<AdminAIModel[]>(`/admin/ai/models${provider ? `?provider=${encodeURIComponent(provider)}` : ''}`),
  patchAdminAIModel: (modelId: string, status: 'approved' | 'disabled') => request<AdminAIModel>(`/admin/ai/models/${modelId}`, { method: 'PATCH', body: JSON.stringify({ status }) }),
  adminAIOrchestrationOverrides: () => request<AIOrchestrationOverride[]>('/admin/ai/orchestration-overrides'),
  putAdminAIOrchestrationOverride: (roleKey: AIOrchestrationOverride['role_key'], payload: { is_enabled: boolean; selection_id: string; reasoning_effort: string | null }) => request<AIOrchestrationOverride>(`/admin/ai/orchestration-overrides/${roleKey}`, { method: 'PUT', body: JSON.stringify(payload) }),
  testAdminAIConnection: () => request<{ status: 'healthy'; provider: string; model_name: string; latency_ms: number }>('/admin/ai/test-connection', { method: 'POST' }),
  adminAIUsageDashboard: (options: { range: AIUsageDashboardRange; accountView: AIUsageAccountView; provider?: string; model?: string }) => {
    const search = new URLSearchParams({ range: options.range, account_view: options.accountView })
    if (options.provider) search.set('provider', options.provider)
    if (options.model) search.set('model', options.model)
    return request<AIUsageDashboard>(`/admin/ai/usage-dashboard?${search}`)
  },
  putAdminAICostMonitoring: (provider: AIProviderConfiguration['provider'], payload: { is_enabled: boolean; admin_api_key?: string; clear_admin_api_key?: boolean; scope_id: string }) => request<AIProviderConfiguration>(`/admin/ai/providers/${provider}/cost-monitoring`, { method: 'PUT', body: JSON.stringify(payload) }),
  refreshAdminAICostMonitoring: () => request<{ status: 'accepted'; providers: Array<{ provider: string; status: string }> }>('/admin/ai/cost-monitoring/sync', { method: 'POST' }),
  projectAIConfiguration: (projectId: string) => request<ProjectAIConfiguration>(`/projects/${projectId}/ai/configuration`),
  patchProjectAIConfiguration: (projectId: string, payload: Partial<Pick<ProjectAIConfiguration, 'project_enabled' | 'default_mode' | 'allowed_modes' | 'project_max_credit_budget' | 'system_instructions' | 'allowed_model_ids' | 'allowed_model_names' | 'allowed_skill_ids' | 'context_policy' | 'write_policy'>> & { is_enabled?: boolean; max_credit_budget?: number }) => request<ProjectAIConfiguration>(`/projects/${projectId}/ai/configuration`, { method: 'PATCH', body: JSON.stringify(payload) }),
  customAISkills: (projectId: string) => request<AISkill[]>(`/projects/${projectId}/ai/custom-skills`),
  createCustomAISkill: (projectId: string, payload: { scope: 'project' | 'user'; name: string; description: string; instructions: string }) => request<AISkill>(`/projects/${projectId}/ai/custom-skills`, { method: 'POST', body: JSON.stringify(payload) }),
  patchCustomAISkill: (projectId: string, skillId: string, payload: { name?: string; description?: string; instructions?: string; is_active?: boolean }) => request<AISkill>(`/projects/${projectId}/ai/custom-skills/${skillId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  archiveCustomAISkill: (projectId: string, skillId: string) => request<void>(`/projects/${projectId}/ai/custom-skills/${skillId}`, { method: 'DELETE' }),
  aiConversations: (projectId: string, options: { limit?: number; offset?: number } = {}) => {
    const search = new URLSearchParams({ limit: String(options.limit ?? 30), offset: String(options.offset ?? 0) })
    return request<AIConversation[]>(`/projects/${projectId}/ai/conversations?${search}`)
  },
  aiConversation: (projectId: string, conversationId: string, options: { messageLimit?: number; messageOffset?: number } = {}) => {
    const search = new URLSearchParams({ message_limit: String(options.messageLimit ?? 100), message_offset: String(options.messageOffset ?? 0) })
    return request<AIConversation>(`/projects/${projectId}/ai/conversations/${conversationId}?${search}`)
  },
  createAIConversation: (projectId: string, payload: { title?: string; mode?: AIChatMode; model_selection_id?: string; provider?: string; model_name?: string; reasoning_effort?: string | null; active_board_id?: string | null; context?: Record<string, unknown>; selected_skill_ids?: string[] }) => request<AIConversation>(`/projects/${projectId}/ai/conversations`, { method: 'POST', body: JSON.stringify(payload) }),
  patchAIConversation: (projectId: string, conversationId: string, payload: { title?: string; mode?: AIChatMode; model_selection_id?: string; provider?: string; model_name?: string; reasoning_effort?: string | null; active_board_id?: string | null; context?: Record<string, unknown>; selected_skill_ids?: string[] }) => request<AIConversation>(`/projects/${projectId}/ai/conversations/${conversationId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  archiveAIConversation: (projectId: string, conversationId: string) => request<void>(`/projects/${projectId}/ai/conversations/${conversationId}`, { method: 'DELETE' }),
  sendAIMessage: (projectId: string, conversationId: string, payload: { content: string; attachment_ids?: string[]; context?: Record<string, unknown>; credit_budget?: number; active_board_id?: string | null }) => request<AIConversation>(`/projects/${projectId}/ai/conversations/${conversationId}/messages`, { method: 'POST', body: JSON.stringify(payload) }),
  createAIGoal: (projectId: string, conversationId: string, payload: { objective: string; user_credit_cap?: number; reasoning_effort?: string | null; active_board_id?: string | null }) => request<AIGoal>(`/projects/${projectId}/ai/conversations/${conversationId}/goals`, { method: 'POST', body: JSON.stringify(payload) }),
  aiGoal: (projectId: string, goalId: string) => request<AIGoal>(`/projects/${projectId}/ai/goals/${goalId}`),
  pauseAIGoal: (projectId: string, goalId: string) => request<AIGoal>(`/projects/${projectId}/ai/goals/${goalId}/pause`, { method: 'POST', body: '{}' }),
  resumeAIGoal: (projectId: string, goalId: string, userCreditCap?: number) => request<AIGoal>(`/projects/${projectId}/ai/goals/${goalId}/resume`, { method: 'POST', body: JSON.stringify(userCreditCap === undefined ? {} : { user_credit_cap: userCreditCap }) }),
  cancelAIGoal: (projectId: string, goalId: string) => request<AIGoal>(`/projects/${projectId}/ai/goals/${goalId}/cancel`, { method: 'POST', body: '{}' }),
  undoAIGoal: (projectId: string, goalId: string, acknowledgeInterveningChanges = false) => request<AIGoal>(`/projects/${projectId}/ai/goals/${goalId}/undo`, { method: 'POST', body: JSON.stringify({ confirmation: 'UNDO', acknowledge_intervening_changes: acknowledgeInterveningChanges }) }),
  uploadAIContext: (projectId: string, conversationId: string, payload: { filename: string; mime_type: string; content_base64: string }) => request<AIContextUpload>(`/projects/${projectId}/ai/conversations/${conversationId}/uploads`, { method: 'POST', body: JSON.stringify(payload) }),
  deleteAIContext: (projectId: string, conversationId: string, uploadId: string) => request<void>(`/projects/${projectId}/ai/conversations/${conversationId}/uploads/${uploadId}`, { method: 'DELETE' }),
  documents: (projectId: string, query = '', modelObjectId?: string) => {
    const search = new URLSearchParams()
    if (query) search.set('query', query)
    if (modelObjectId) search.set('model_object_id', modelObjectId)
    return request<ProjectDocumentSummary[]>(`/projects/${projectId}/documents${search.size ? `?${search}` : ''}`)
  },
  bpmnDefinitions: (projectId: string) => request<BpmnDefinitionSummary[]>(`/projects/${projectId}/bpmn/definitions`),
  document: (projectId: string, documentId: string) => request<ProjectDocument>(`/projects/${projectId}/documents/${documentId}`),
  createDocument: (projectId: string, payload: { title: string; content: string; model_object_id: string | null }) => request<ProjectDocument>(`/projects/${projectId}/documents`, { method: 'POST', body: JSON.stringify(payload) }),
  updateDocument: (projectId: string, documentId: string, payload: { title?: string; content?: string; model_object_id?: string | null }) => request<ProjectDocument>(`/projects/${projectId}/documents/${documentId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteDocument: (projectId: string, documentId: string) => request<void>(`/projects/${projectId}/documents/${documentId}`, { method: 'DELETE' }),
  boardGuide: (projectId: string, boardId: string, includeContent = true) => request<BoardGuide>(`/projects/${projectId}/boards/${boardId}/guide?include_content=${includeContent}`),
  putBoardGuide: (projectId: string, boardId: string, payload: { title: string; summary: string; content: string; references: Array<Omit<BoardGuideReference, 'available' | 'label' | 'status'>>; expected_guide_revision: number | null; expected_board_revision: number }) => request<BoardGuide>(`/projects/${projectId}/boards/${boardId}/guide`, { method: 'PUT', body: JSON.stringify(payload) }),
  deleteBoardGuide: (projectId: string, boardId: string, payload: { expected_guide_revision: number; expected_board_revision: number }) => request<void>(`/projects/${projectId}/boards/${boardId}/guide`, { method: 'DELETE', body: JSON.stringify(payload) }),
  adminOverview: () => request<AdminOverview>('/admin/overview'),
  adminDataObjects: () => request<AdminDataObjectSummary[]>('/admin/data-objects'),
  adminDataObjectRows: (key: string, query = '', offset = 0) => request<AdminDataObjectPage>(`/admin/data-objects/${encodeURIComponent(key)}?query=${encodeURIComponent(query)}&offset=${offset}`),
  createAdminDataObject: (key: string, values: Record<string, unknown>) => request<Record<string, unknown>>(`/admin/data-objects/${encodeURIComponent(key)}`, { method: 'POST', body: JSON.stringify({ values }) }),
  patchAdminDataObject: (key: string, rowId: string, values: Record<string, unknown>) => request<Record<string, unknown>>(`/admin/data-objects/${encodeURIComponent(key)}/${rowId}`, { method: 'PATCH', body: JSON.stringify({ values }) }),
  deleteAdminDataObject: (key: string, rowId: string) => request<void>(`/admin/data-objects/${encodeURIComponent(key)}/${rowId}`, { method: 'DELETE' }),
  adminOperationsHealth: () => request<OperationsHealth>('/admin/operations/health'),
  adminAnalyticsSummary: () => request<AnalyticsSummary>('/admin/analytics/summary'),
  adminVisitSummary: (days = 30) => request<SiteVisitSummary>(`/admin/analytics/visits?days=${days}`),
  adminRecentVisitors: (filters: { days: number; consent?: string; includeBots?: boolean; ip?: string; offset?: number; limit?: number }) => {
    const search = new URLSearchParams({ days: String(filters.days), offset: String(filters.offset ?? 0), limit: String(filters.limit ?? 50) })
    if (filters.consent) search.set('consent', filters.consent)
    if (filters.includeBots) search.set('include_bots', 'true')
    if (filters.ip?.trim()) search.set('ip', filters.ip.trim())
    return request<SiteVisitorPage>(`/admin/analytics/visitors?${search}`)
  },
  adminUsers: (query = '') => request<PlatformUser[]>(`/admin/users${query ? `?query=${encodeURIComponent(query)}` : ''}`),
  adminAccountUsers: (filters: { query?: string; organizationId?: string; accountStatus?: string; associationType?: string; role?: string; offset?: number; limit?: number } = {}) => {
    const search = new URLSearchParams()
    if (filters.query) search.set('query', filters.query)
    if (filters.organizationId) search.set('organization_id', filters.organizationId)
    if (filters.accountStatus) search.set('account_status', filters.accountStatus)
    if (filters.associationType) search.set('association_type', filters.associationType)
    if (filters.role) search.set('role', filters.role)
    search.set('offset', String(filters.offset ?? 0)); search.set('limit', String(filters.limit ?? 50))
    return request<AdminPage<PlatformUser>>(`/admin/accounts/users?${search}`)
  },
  patchAdminUser: (userId: string, patch: { is_active?: boolean; is_platform_admin?: boolean; refresh_session_hours_override?: number | null }) => request<PlatformUser>(`/admin/users/${userId}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  adminOrganizations: (query = '') => request<AdminOrganization[]>(`/admin/organizations${query ? `?query=${encodeURIComponent(query)}` : ''}`),
  adminAccountOrganizations: (filters: { query?: string; planKey?: string; billingStatus?: string; overrideState?: string; offset?: number; limit?: number } = {}) => {
    const search = new URLSearchParams()
    if (filters.query) search.set('query', filters.query)
    if (filters.planKey) search.set('plan_key', filters.planKey)
    if (filters.billingStatus) search.set('billing_status', filters.billingStatus)
    if (filters.overrideState) search.set('override_state', filters.overrideState)
    search.set('offset', String(filters.offset ?? 0)); search.set('limit', String(filters.limit ?? 50))
    return request<AdminPage<AdminOrganization>>(`/admin/accounts/organizations?${search}`)
  },
  patchAdminOrganization: (organizationId: string, planKey: PublicPlan['key']) => request<AdminOrganization>(`/admin/organizations/${organizationId}`, { method: 'PATCH', body: JSON.stringify({ plan_key: planKey }) }),
  putAdminEntitlementOverride: (organizationId: string, payload: { plan_key: PublicPlan['key']; reason: string; expires_at: string | null; deployment_type?: DeploymentType }) => request<AdminOrganization>(`/admin/organizations/${organizationId}/entitlement-override`, { method: 'PUT', body: JSON.stringify(payload) }),
  clearAdminEntitlementOverride: (organizationId: string, reason: string) => request<AdminOrganization>(`/admin/organizations/${organizationId}/entitlement-override/clear`, { method: 'POST', body: JSON.stringify({ reason }) }),
  adjustAdminOrganizationCredit: (organizationId: string, payload: { direction: 'add' | 'deduct'; amount_usd: string; reason: string }) => request<{ organization_id: string; balance_usd: number; reserved_usd: number; available_usd: number }>(`/admin/organizations/${organizationId}/credit-adjustments`, { method: 'POST', body: JSON.stringify(payload) }),
  adminBillingWebhooks: (status = '') => request<BillingWebhookEvent[]>(`/admin/billing/webhooks${status ? `?status=${encodeURIComponent(status)}` : ''}`),
  adminSupportTickets: (status = '') => request<SupportTicket[]>(`/admin/support/tickets${status ? `?status=${encodeURIComponent(status)}` : ''}`),
  adminDataRightsRequests: (status = '') => request<DataRightsRequest[]>(`/admin/privacy/requests${status ? `?status=${encodeURIComponent(status)}` : ''}`),
  patchAdminDataRightsRequest: (requestId: string, patch: { status?: DataRightsRequest['status']; assigned_to_id?: string | null; resolution_summary?: string }) => request<DataRightsRequest>(`/admin/privacy/requests/${requestId}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  patchAdminSupportTicket: (ticketId: string, patch: { status?: SupportTicket['status']; priority?: SupportTicket['priority']; assigned_to_id?: string | null }) => request<SupportTicket>(`/admin/support/tickets/${ticketId}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  reconcileAdminBilling: (organizationId: string) => request<BillingStatus>(`/admin/organizations/${organizationId}/billing/reconcile`, { method: 'POST' }),
  boards: (projectId: string) => request<Array<{ id: string; project_id: string; folder_id: string | null; name: string; revision: number; effective_permission?: ContentPermission; shared_via_override?: boolean }>>(`/projects/${projectId}/boards`),
  boardFolders: (projectId: string) => request<Array<{ id: string; project_id: string; parent_folder_id: string | null; name: string; sort_order: number; created_at: string; updated_at: string; effective_permission?: ContentPermission; shared_via_override?: boolean }>>(`/projects/${projectId}/board-folders`),
  createBoardFolder: (projectId: string, payload: { name: string; parent_folder_id?: string | null }) => request<BoardFolder>(`/projects/${projectId}/board-folders`, { method: 'POST', body: JSON.stringify(payload) }),
  patchBoardFolder: (projectId: string, folderId: string, payload: { name?: string; parent_folder_id?: string | null }) => request<BoardFolder>(`/projects/${projectId}/board-folders/${folderId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteBoardFolder: (projectId: string, folderId: string, recursive = false) => request<void>(`/projects/${projectId}/board-folders/${folderId}?recursive=${recursive}`, { method: 'DELETE' }),
  contentAccess: (projectId: string, resourceType: ContentResourceKind, resourceId: string) => request<ContentAccessPolicy>(`/projects/${projectId}/content-access/${resourceType}/${resourceId}`),
  previewContentAccess: (projectId: string, resourceType: ContentResourceKind, resourceId: string, payload: { mode: 'inherit' | 'restricted'; grants: Array<{ user_id: string; permission: ContentPermission }> }) => request<ContentAccessImpact>(`/projects/${projectId}/content-access/${resourceType}/${resourceId}/preview`, { method: 'POST', body: JSON.stringify(payload) }),
  updateContentAccess: (projectId: string, resourceType: ContentResourceKind, resourceId: string, payload: { mode: 'inherit' | 'restricted'; grants: Array<{ user_id: string; permission: ContentPermission }> }) => request<ContentAccessPolicy>(`/projects/${projectId}/content-access/${resourceType}/${resourceId}`, { method: 'PUT', body: JSON.stringify(payload) }),
  previewMixedVisibility: (projectId: string, payload: { board_id: string; model_object_ids?: string[]; target_board_ids?: string[] }) => request<{ warning: boolean; affected_user_count: number }>(`/projects/${projectId}/content-access/placement-preview`, { method: 'POST', body: JSON.stringify({ model_object_ids: [], target_board_ids: [], ...payload }) }),
  modelObjects: (projectId: string, options: { query?: string; limit?: number; definitionProjection?: boolean; folderedOnly?: boolean; folderId?: string; linkedRoles?: boolean } = {}) => {
    const search = new URLSearchParams()
    if (options.query) search.set('query', options.query)
    if (options.limit) search.set('limit', String(options.limit))
    if (options.definitionProjection) search.set('definition_projection', 'true')
    if (options.folderedOnly) search.set('foldered_only', 'true')
    if (options.folderId) search.set('folder_id', options.folderId)
    if (options.linkedRoles) search.set('linked_roles', 'true')
    const suffix = search.size ? `?${search}` : ''
    return request<ModelObject[]>(`/projects/${projectId}/model-objects${suffix}`)
  },
  modelObjectSummaries: (projectId: string, options: { folderId?: string; query?: string; cursor?: string; limit?: number } = {}) => {
    const search = new URLSearchParams()
    if (options.folderId) search.set('folder_id', options.folderId)
    if (options.query) search.set('query', options.query)
    if (options.cursor) search.set('cursor', options.cursor)
    if (options.limit) search.set('limit', String(options.limit))
    const suffix = search.size ? `?${search}` : ''
    return request<ModelObjectSummaryPage>(`/projects/${projectId}/model-object-summaries${suffix}`)
  },
  definitionSources: (projectId: string) => request<DefinitionSource[]>(`/projects/${projectId}/definition-sources`),
  definitionPlacementStatuses: (projectId: string) => request<DefinitionPlacementStatusView[]>(`/projects/${projectId}/definition-placement-statuses`),
  syncDefinitionSource: (projectId: string, sourceId: string) => request<{ sync_run_id: string; status: string; snapshot_digest: string | null; counts: Record<string, number>; verification_state: string }>(`/projects/${projectId}/definition-sources/${sourceId}/sync`, { method: 'POST' }),
  modelObject: (projectId: string, objectId: string) => request<ModelObject>(`/projects/${projectId}/model-objects/${objectId}`),
  projectRelationships: (projectId: string, options: { nodeId: string; modelObjectId?: string | null; boardId: string; scope: 'board' | 'project'; depth: number; semanticType?: CanvasRelationship['semanticType']; direction?: 'incoming' | 'outgoing' | 'undirected'; query?: string }) => {
    const search = new URLSearchParams({ node_id: options.nodeId, board_id: options.boardId, scope: options.scope, depth: String(options.depth) })
    if (options.modelObjectId) search.set('model_object_id', options.modelObjectId)
    if (options.semanticType) search.set('semantic_type', options.semanticType)
    if (options.direction) search.set('direction', options.direction)
    if (options.query?.trim()) search.set('query', options.query.trim())
    return request<RelationshipNeighborhood>(`/projects/${projectId}/relationships?${search}`)
  },
  createModelObject: (projectId: string, payload: { name: string; object_type?: 'item' | 'role'; icon: string; node_shape: string; fill_color: string; border_color: string; text_color: string }) => request<ModelObject>(`/projects/${projectId}/model-objects`, { method: 'POST', body: JSON.stringify(payload) }),
  updateModelObject: (projectId: string, objectId: string, payload: ItemPatch) => request<ModelObject>(`/projects/${projectId}/model-objects/${objectId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  duplicateModelObject: (projectId: string, objectId: string) => request<ModelObject>(`/projects/${projectId}/model-objects/${objectId}/duplicate`, { method: 'POST' }),
  bpmnProcessGraph: (projectId: string, objectId: string) => request<BpmnProcessGraph>(`/projects/${projectId}/model-objects/${objectId}/bpmn-graph`),
  previewBpmnImport: (projectId: string, xml: string, imports?: BpmnOfflineImport[], selection?: BpmnImportViewSelection, errorPolicy: BpmnImportErrorPolicy = 'strict') => request<BpmnImportPreview>(`/projects/${projectId}/bpmn/import/preview`, {
    method: 'POST', body: JSON.stringify({ xml, error_policy: errorPolicy, ...(imports?.length ? { imports } : {}), ...(selection ? { selection } : {}) }),
  }),
  commitBpmnImport: (projectId: string, payload: {
    xml: string
    imports?: BpmnOfflineImport[]
    selection?: BpmnImportViewSelection
    error_policy?: BpmnImportErrorPolicy
    destination: BpmnImportCommitDestination
    target: BpmnImportCommitTarget
  }) => request<BpmnImportCommitResult>(`/projects/${projectId}/bpmn/import/commit`, {
    method: 'POST', body: JSON.stringify(payload),
  }),
  exportBpmnDefinition: async (projectId: string, definitionId: string, versionId?: string | null): Promise<BpmnDefinitionExport> => {
    const session = authSessionRevision()
    const search = versionId ? `?version_id=${encodeURIComponent(versionId)}` : ''
    const response = await requestRaw(`/projects/${projectId}/bpmn/definitions/${definitionId}/export${search}`, {
      headers: { Accept: 'application/xml, application/bpmn+xml' },
    })
    const bytes = await response.arrayBuffer()
    assertAuthSession(session)
    return {
      blob: new Blob([bytes], { type: response.headers.get('content-type') || 'application/xml;charset=utf-8' }),
      fileName: responseFileName(response, 'process.bpmn'),
    }
  },
  applyBpmnNormativeOperations: (
    projectId: string,
    definitionId: string,
    payload: BpmnNormativeMutationRequest,
    options: { draft?: boolean } = {},
  ): Promise<BpmnNormativeMutationResult> => {
    const session = authSessionRevision()
    return import('./bpmnDrafts').then(({ applyBpmnOperations }) => {
      assertAuthSession(session)
      return applyBpmnOperations(projectId, definitionId, payload, options)
    })
  },
  modelObjectDetails: (projectId: string, objectId: string) => request<ResourceDetails>(`/projects/${projectId}/model-objects/${objectId}/details`),
  modelObjectFolders: (projectId: string) => request<ModelObjectFolder[]>(`/projects/${projectId}/model-object-folders`),
  createModelObjectFolder: (projectId: string, payload: { name: string; parent_folder_id?: string | null; root_group?: 'bpmn' | null }) => request<ModelObjectFolder>(`/projects/${projectId}/model-object-folders`, { method: 'POST', body: JSON.stringify(payload) }),
  patchModelObjectFolder: (projectId: string, folderId: string, payload: { name?: string; parent_folder_id?: string | null; root_group?: 'bpmn' | null }) => request<ModelObjectFolder>(`/projects/${projectId}/model-object-folders/${folderId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  modelObjectFolderDeletePreview: (projectId: string, folderId: string) => request<ModelObjectFolderDeletePreview>(`/projects/${projectId}/model-object-folders/${folderId}/delete-preview`),
  deleteModelObjectFolder: (projectId: string, folderId: string, recursive = false) => request<void>(`/projects/${projectId}/model-object-folders/${folderId}?recursive=${recursive}`, { method: 'DELETE' }),
  moveModelObject: (projectId: string, objectId: string, folderId: string | null) => request<ModelObject>(`/projects/${projectId}/model-objects/${objectId}`, { method: 'PATCH', body: JSON.stringify({ folder_id: folderId }) }),
  renameModelObject: (projectId: string, objectId: string, name: string) => request<ModelObject>(`/projects/${projectId}/model-objects/${objectId}`, { method: 'PATCH', body: JSON.stringify({ name }) }),
  deleteModelObject: (projectId: string, objectId: string) => request<void>(`/projects/${projectId}/model-objects/${objectId}`, { method: 'DELETE' }),
  databaseInstances: (projectId: string) => request<DatabaseInstance[]>(`/projects/${projectId}/database-instances`),
  databaseInstanceCapabilities: (projectId: string) => request<{ allowed_engines: DatabaseEngine[]; sqlite_read_only: boolean }>(`/projects/${projectId}/database-instances/capabilities`),
  testDatabaseInstance: (projectId: string, payload: { engine: DatabaseEngine; config: DatabaseConnectionConfig }) => request<{ ok: boolean; message: string }>(`/projects/${projectId}/database-instances/test`, { method: 'POST', body: JSON.stringify(payload) }),
  previewDatabaseImport: (projectId: string, payload: { engine: DatabaseEngine; config: DatabaseConnectionConfig; model_name: string; selected_tables?: string[] }) => request<DatabaseDbmlImport>(`/projects/${projectId}/database-instances/import-preview`, { method: 'POST', body: JSON.stringify(payload) }),
  createDatabaseInstance: (projectId: string, payload: { database_model_object_id: string; name: string; environment: DatabaseEnvironment; engine: DatabaseEngine; config: DatabaseConnectionConfig; record_browsing_enabled?: boolean; record_browsing_policy?: Record<string, string[]>; role_table_mappings?: DatabaseRoleTableMapping[] }) => request<DatabaseInstance>(`/projects/${projectId}/database-instances`, { method: 'POST', body: JSON.stringify(payload) }),
  databaseInstanceConfig: (projectId: string, instanceId: string) => request<{ engine: DatabaseEngine; config: DatabaseConnectionConfig; record_browsing_enabled?: boolean; record_browsing_policy?: Record<string, string[]>; role_table_mappings?: DatabaseRoleTableMapping[] }>(`/projects/${projectId}/database-instances/${instanceId}/config`),
  patchDatabaseInstance: (projectId: string, instanceId: string, payload: unknown) => request<DatabaseInstance>(`/projects/${projectId}/database-instances/${instanceId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteDatabaseInstance: (projectId: string, instanceId: string) => request<void>(`/projects/${projectId}/database-instances/${instanceId}`, { method: 'DELETE' }),
  databaseInstanceTables: (projectId: string, instanceId: string) => request<{ tables: DatabaseTable[]; schema_summary: DatabaseInstance['schema_summary']; status: DatabaseInstance['status'] }>(`/projects/${projectId}/database-instances/${instanceId}/tables`),
  databaseInstanceDbml: (projectId: string, instanceId: string) => request<DatabaseDbmlImport>(`/projects/${projectId}/database-instances/${instanceId}/dbml`),
  databaseRecords: (projectId: string, instanceId: string, table: Pick<DatabaseTable, 'schema_name' | 'table_name'>, query = '', offset = 0, limit = 50) => {
    const search = new URLSearchParams({ schema_name: table.schema_name, table_name: table.table_name, query, offset: String(offset), limit: String(limit) })
    return request<DatabaseRecordPage>(`/projects/${projectId}/database-instances/${instanceId}/records?${search}`)
  },
  createLinkedRecord: (projectId: string, instanceId: string, payload: { schema_name: string; table_name: string; primary_key: Record<string, unknown>; snapshot: Record<string, unknown>; display_name: string; model_table_model_object_id?: string | null; role_kind?: 'business_role' | 'application_role' | null }) => request<ModelObject>(`/projects/${projectId}/database-instances/${instanceId}/linked-records`, { method: 'POST', body: JSON.stringify(payload) }),
  verifyLinkedRecord: (projectId: string, objectId: string) => request<ModelObject>(`/projects/${projectId}/linked-records/${objectId}/verify`, { method: 'POST' }),
  createBoard: (payload: unknown) => request<{ id: string; project_id: string; name: string }>('/boards', { method: 'POST', body: JSON.stringify(payload) }),
  boardDuplicateOptions: (boardId: string) => request<BoardDuplicateOptions>(`/boards/${boardId}/duplicate-options`),
  duplicateBoard: (boardId: string, bpmnMode: BoardDuplicateMode = 'independent') => request<{ id: string; project_id: string; name: string; revision: number; bpmn_mode?: BoardDuplicateMode; bpmn_process_count?: number }>(`/boards/${boardId}/duplicate`, { method: 'POST', body: JSON.stringify({ bpmn_mode: bpmnMode }) }),
  boardDetails: (boardId: string) => request<ResourceDetails>(`/boards/${boardId}/details`),
  snapshot: (boardId: string) => request<BoardSnapshot>(`/boards/${boardId}/snapshot?compact=true`),
  paintSnapshot: async (boardId: string) => decodePaintSnapshot(
    await request<BoardSnapshot | PackedPaintSnapshot>(`/boards/${boardId}/snapshot?projection=paint`),
  ),
  viewportSnapshot: (boardId: string, payload: ViewportPaintRequest, signal?: AbortSignal) => request<ViewportPaintResponse>(`/boards/${boardId}/snapshot/viewport`, {
    method: 'POST', body: JSON.stringify(payload), signal,
  }),
  snapshotDetails: (boardId: string, boardRevision: number, nodeIds: string[], includeAncestors = true, detailLevel: 'essential' | 'complete' = 'complete') => request<BoardSnapshotDetails>(`/boards/${boardId}/snapshot/details`, {
    method: 'POST',
    body: JSON.stringify({ board_revision: boardRevision, node_ids: nodeIds, include_ancestors: includeAncestors, detail_level: detailLevel }),
  }),
  backgroundSnapshotDetails: (boardId: string, boardRevision: number, nodeIds: string[], signal?: AbortSignal) => request<BoardSnapshotDetails>(`/boards/${boardId}/snapshot/background-details`, {
    method: 'POST', signal,
    body: JSON.stringify({ board_revision: boardRevision, node_ids: nodeIds, include_ancestors: false, detail_level: 'complete' }),
  }),
  backgroundSelectedSnapshotDetails: (boardId: string, boardRevision: number, nodeIds: string[]) => request<BoardSnapshotDetails>(`/boards/${boardId}/snapshot/background-details`, {
    method: 'POST',
    body: JSON.stringify({ board_revision: boardRevision, node_ids: nodeIds, include_ancestors: true, detail_level: 'complete' }),
  }),
  backgroundSnapshot: (boardId: string, signal?: AbortSignal) => request<BoardSnapshot>(`/boards/${boardId}/snapshot/background-full`, { signal }),
  backgroundPaintSnapshot: async (boardId: string, signal?: AbortSignal) => decodePaintSnapshot(
    await request<BoardSnapshot | PackedPaintSnapshot>(`/boards/${boardId}/snapshot/background-paint`, { signal }),
  ),
  exportBoard: async (boardId: string, payload: BoardServerExportRequest) => {
    const session = authSessionRevision()
    const response = await requestRaw(`/boards/${boardId}/export`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    })
    const blob = await response.blob()
    assertAuthSession(session)
    return blob
  },
  patchBoard: (boardId: string, payload: unknown) => request<BoardSnapshot['board'] & { projectSequence?: number }>(`/boards/${boardId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteBoard: (boardId: string) => request<void>(`/boards/${boardId}`, { method: 'DELETE' }),
  boardOperations: (boardId: string, payload: unknown) => request<{ revision: number; clientRequestId: string; nodes: Array<{ id: string; model_object_id?: string | null; revision: number }>; edges: Array<{ id: string; model_object_id?: string | null; revision: number }>; deletedIds: string[] }>(`/boards/${boardId}/operations`, { method: 'POST', body: JSON.stringify(payload) }),
  createTimelinePlacement: (boardId: string, payload: { name: string; x?: number; y?: number; width?: number; height?: number; layer_index?: number; range_start?: string | null; range_end?: string | null; include_demo_items?: boolean }) => request(`/boards/${boardId}/timeline-placements`, { method: 'POST', body: JSON.stringify(payload) }),
  placeExistingTimeline: (boardId: string, timelineId: string, payload: { x: number; y: number; width?: number; height?: number; layer_index?: number }) => request(`/boards/${boardId}/timeline-placements/${timelineId}`, { method: 'POST', body: JSON.stringify(payload) }),
  bulkSchedule: (timelineId: string, payload: unknown) => request<{ revision: number; timelineTasks: BoardSnapshot['timelineTasks'] }>(`/timelines/${timelineId}/schedule/bulk`, { method: 'POST', body: JSON.stringify(payload) }),
  moveSubtree: (timelineId: string, payload: unknown) => request<{ revision: number; timelineTasks: BoardSnapshot['timelineTasks'] }>(`/timelines/${timelineId}/move-subtree`, { method: 'POST', body: JSON.stringify(payload) }),
  adjustParent: (timelineId: string, payload: unknown) => request<{ revision: number; timelineTasks: BoardSnapshot['timelineTasks'] }>(`/timelines/${timelineId}/adjust-parent`, { method: 'POST', body: JSON.stringify(payload) }),
  restoreTimelineHistory: (timelineId: string, payload: { clientRequestId: string; baseRevision: number; state: TimelineHistoryState }) => request<{ revision: number }>(`/timelines/${timelineId}/history/restore`, { method: 'POST', body: JSON.stringify(payload) }),
  patchTask: (taskId: string, payload: unknown) => request<Task>(`/tasks/${taskId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  createTask: (payload: unknown) => request<Task>('/tasks', { method: 'POST', body: JSON.stringify(payload) }),
  projectTasks: (projectId: string) => request<BoardSnapshot['tasks']>(`/projects/${projectId}/tasks`),
  createLane: (timelineId: string, payload: unknown) => request<{ id: string; timelineRevision: number }>(`/timelines/${timelineId}/lanes`, { method: 'POST', body: JSON.stringify(payload) }),
  reorderLane: (timelineId: string, payload: { clientRequestId: string; baseRevision: number; laneId: string; targetLaneId: string; position: 'before' | 'after' | 'inside' }) => request<{ revision: number; lanes: TimelineLane[] }>(`/timelines/${timelineId}/lanes/reorder`, { method: 'POST', body: JSON.stringify(payload) }),
  patchLane: (laneId: string, payload: unknown) => request<TimelineLane>(`/lanes/${laneId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  laneRemovalImpact: (timelineId: string, laneId: string) => request<{ laneId: string; laneLabel: string; timelineEntryCount: number; projectTaskCount: number; otherTimelines: Array<{ id: string; name: string; entryCount: number }>; impactToken: string; baseRevision: number }>(`/timelines/${timelineId}/lanes/${laneId}/removal-impact`),
  removeLane: (timelineId: string, laneId: string, payload: { clientRequestId: string; baseRevision: number; impactToken: string }) => request<{ affectedTimelineIds: string[] }>(`/timelines/${timelineId}/lanes/${laneId}/remove`, { method: 'POST', body: JSON.stringify(payload) }),
  patchTimeline: (timelineId: string, payload: unknown) => request<Timeline>(`/timelines/${timelineId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  addTimelineTask: (timelineId: string, payload: unknown) => request<BoardSnapshot['timelineTasks'][number]>(`/timelines/${timelineId}/tasks`, { method: 'POST', body: JSON.stringify(payload) }),
  deleteTimelineTask: (timelineId: string, timelineTaskId: string, payload: unknown) => request<{ revision: number; timelineTasks: BoardSnapshot['timelineTasks']; deletedTimelineTaskIds: string[] }>(`/timelines/${timelineId}/tasks/${timelineTaskId}/delete`, { method: 'POST', body: JSON.stringify(payload) }),
  deleteTimelineTasks: (timelineId: string, payload: unknown) => request<{ revision: number; timelineTasks: BoardSnapshot['timelineTasks']; deletedTimelineTaskIds: string[] }>(`/timelines/${timelineId}/tasks/delete-bulk`, { method: 'POST', body: JSON.stringify(payload) }),
  createTimelineDependency: (timelineId: string, payload: unknown) => request<{ revision: number; timelineDependencies: BoardSnapshot['timelineDependencies'] }>(`/timelines/${timelineId}/dependencies`, { method: 'POST', body: JSON.stringify(payload) }),
  deleteTimelineDependency: (timelineId: string, dependencyId: string, payload: unknown) => request<{ revision: number; deletedDependencyIds: string[] }>(`/timelines/${timelineId}/dependencies/${dependencyId}/delete`, { method: 'POST', body: JSON.stringify(payload) }),
  moveWbs: (timelineId: string, payload: unknown) => request<{ revision: number; timelineTasks: BoardSnapshot['timelineTasks'] }>(`/timelines/${timelineId}/wbs/move`, { method: 'POST', body: JSON.stringify(payload) }),
  moveWbsBulk: (timelineId: string, payload: unknown) => request(`/timelines/${timelineId}/wbs/move-bulk`, { method: 'POST', body: JSON.stringify(payload) }),
  createAssignment: (taskId: string, payload: unknown) => request<Assignment>(`/tasks/${taskId}/assignments`, { method: 'POST', body: JSON.stringify(payload) }),
  deleteAssignment: (assignmentId: string) => request(`/assignments/${assignmentId}`, { method: 'DELETE' }),
  taskDeliverables: (taskId: string) => request<{ revision: number; deliverables: TaskDeliverable[] }>(`/tasks/${taskId}/deliverables`),
  putTaskDeliverables: (taskId: string, payload: { baseRevision: number; clientRequestId: string; deliverables: Array<Partial<TaskDeliverable> & Pick<TaskDeliverable, 'external_key' | 'kind' | 'title' | 'status' | 'sort_order'>> }) => request<{ revision: number; deliverables: TaskDeliverable[] }>(`/tasks/${taskId}/deliverables`, { method: 'PUT', body: JSON.stringify(payload) }),
  preferences: (timelineId: string, payload: unknown) => request<TimelinePreference>(`/timelines/${timelineId}/preferences`, { method: 'PUT', body: JSON.stringify(payload) }),
  getPreferences: (timelineId: string) => request<TimelinePreference>(`/timelines/${timelineId}/preferences`),
  updateTimelineDisplayPreference: (timelineId: string, payload: { setting: 'hierarchy' | 'lane_hierarchy' | 'grid'; value?: string; scope: 'personal' | 'project'; reset?: boolean; baseRevision?: number }) => request<{ preference: TimelinePreference; timeline?: Timeline }>(`/timelines/${timelineId}/display-preferences`, { method: 'PUT', body: JSON.stringify(payload) }),
  updateTimelineVisibleRange: (timelineId: string, payload: { scope: 'personal' | 'project'; start: string; finish: string }) => request<{ scope: 'personal'; preference: TimelinePreference } | { scope: 'project'; timeline: Timeline }>(`/timelines/${timelineId}/visible-range`, { method: 'PUT', body: JSON.stringify(payload) }),
  importTimeline: (timelineId: string, payload: { clientRequestId: string; baseRevision: number; dryRun: boolean; rows: TimelineImportRow[]; missingDateStrategy: MissingDateStrategy; deliverables?: TimelineDeliverableImportRow[] | null; deliverablesMode?: TimelineDeliverablesImportMode; workbookProjectId?: string; workbookTimelineId?: string }) => request<TimelineImportReport>(`/timelines/${timelineId}/import`, { method: 'POST', body: JSON.stringify(payload) }),
}
