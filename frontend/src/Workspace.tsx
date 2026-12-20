import { createBpmnEditRecovery, bpmnAwareCanvasStatus, BpmnEditQueuedError, type BpmnEditRecovery, type BpmnRecoveryState } from './canvas/bpmnEditRecovery'
import type { SaveBpmnElementOptions } from './canvas/bpmnElementEdit'
import { authSessionRevision, assertAuthSession } from './authSession'
import { createCanvasSaveSession } from './canvas/canvasSaveSession'
import { createBpmnCanvasRecovery, rebaseRecoveredBpmnCanvas } from './canvas/bpmnCreationRecovery'
import { captureBpmnRecoveryChanges } from './canvas/bpmnRecoveryPatches'
import { applyBpmnCanvasReceipt } from './canvas/bpmnCanvasReceipt'
import { drainCanvasFlush } from './canvas/canvasFlushDrain'
import { restoreUnsavedCanvasChanges, clearUnsavedCanvasChanges } from './canvas/unsavedCanvasChanges'
import { isTransientNormativeConflict } from './bpmnNormativeAuthority'
import { applyCanonicalBpmnReceipt as applyBpmnSaveReceipt } from './canvas/canonicalBpmnReceipt'
import { validateBpmnDraft } from './bpmnDrafts'
import { OverflowNameTooltip } from './OverflowNameTooltip'
import { CanvasToast } from './CanvasToast'
import { Fragment, lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type DragEvent, type MouseEvent as ReactMouseEvent, type ReactNode } from 'react'
import { useQueries, useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query'
import { useStore } from '@nanostores/react'
import { atom } from 'nanostores'
import { api, getAccessToken, setAccessToken } from './api'
import { filterModelObjects, MODEL_OBJECT_SEARCH_LIMIT, MODEL_OBJECT_SUBSET_LIMIT, shouldPreloadAllModelObjects as shouldPreloadCatalogue } from './modelObjectCatalogue'
import { definitionSourceApi } from './definitionSourceApi'
import { boardSnapshotQueryOptions, paintSnapshotEnabledForProject } from './boardSnapshotQuery'
import type { ProjectPaneState, ProjectVersionSummary, TimelineHistoryState } from './api'
import type { SharedStructureAudit } from './dbml/sharedStructure'
import type { CanvasSurfaceHandle, TimelineOverlaySpec } from './canvas/CanvasSurface'
import type { AIDraftRequest } from './AIChatPanel'
import { buildCanvasFindIndex } from './canvas/canvasFind'
import { cameraForBoardContents, cameraForBoardOpening, cameraShowsBoardContent } from './canvas/fitCamera'
import { boardViewStorageKey, readRecentBoardView, saveBoardView } from './canvas/boardViewPreference'
import { classifyBoardSyncChanges, collaborationSocketConfig, preserveLocalBoardCamera, rebaseBoardChanges, remoteBoardRefreshCanApply, savedConnectionNotice, type RemoteBoardRefreshState, type SavedConnectionNotice } from './boardSync'
import './WorkspaceEnhancements.css'
import './LightThemeOverrides.css'
import { Toolbar } from './canvas/Toolbar'
import { cameraForCanvasViewMode, normalizeCanvasViewMode, type CanvasViewMode } from './canvas/viewModePreference'
import { CANVAS_SHAPE_DRAG_TYPE, createCanvasShapeAt, isCanvasPaletteShape } from './canvas/canvasShapeDrag'
import { isCanvasLayerHidden } from './canvas/layers'
import { diffBoards } from './canvas/engine/diff'
import { boardFromSnapshot, createCanvasStore, type CanvasStore, type DataHistoryCheckpoint } from './canvas/engine/store'
import { addDays, automaticTimelineGridFrequency, resolveRange, timelineStackReorder, timelineStructuralDropTarget } from './timeline/geometry'
import { formatTimelineDate } from './timeline/dateFormat'
import { SUGGESTED_TIMELINE_DAYS, suggestTimelineRange } from './timeline/rangeSuggestion'
import { canDropModelObjectOnTimeline, nextTimelineStackIndex, type ModelObjectTimelineDropTarget } from './timeline/modelObjectDrop'
import { fallsOutsideParent, timelineDescendants } from './timeline/hierarchyDrag'
import { schedulePatchForDrag } from './timeline/scheduleDrag'
import { planDependencyMove } from './timeline/dependencyMove'
import { timelineVisualGeometry } from './timeline/visualGeometry'
import { buildWbsRows, canToggleWbsBranch, isTimelineHierarchyFilter, resolveTimelineView } from './timeline/wbs'
import { combinedTimelineIds, combinedViewForNode, type CombinedTimelineActivityContext } from './timeline/combinedTimelineModel'
import type { DeliverableResourceOption } from './timeline/DeliverablesEditor'
import type { TimelineTaskCreateValues } from './timeline/TimelineTaskCreateDialog'
import type { InsertValue } from './canvas/InsertDialog'
import type { CreateItemValue } from './canvas/CreateItemDialog'
import { instanceItemPatch } from './canvas/itemAppearance'
import type { BpmnContentValue, BpmnLaneDraft } from './canvas/BpmnContentDialog'
import type { BpmnElementEdit } from './canvas/BpmnEditDialog'
import type { BpmnImportCompletion, BpmnImportRequest } from './canvas/BpmnImportModal'
import { BpmnPlacementChoiceModal, type BpmnPlacementMode } from './canvas/BpmnPlacementChoiceModal'
import { BpmnValidationModal, type BpmnValidationRun } from './canvas/BpmnValidationModal'
import { instantiateBpmnProcessGraph } from './canvas/bpmnCataloguePlacement'
import {
  BPMN_LANE_CONTENT_LEFT_INSET,
  BPMN_LANE_START_Y,
  bpmnProcessForNode,
  buildStarterBpmnProcess,
  isBpmnNode,
  isBpmnFlow,
  makeBpmnNode,
  nextBpmnLane,
  nodeDescendants,
  validateBpmnProcess,
  type BpmnEditTarget,
} from './canvas/bpmn'
import { downloadCanonicalBpmnXml } from './canvas/bpmnExport'
import { parseDrawioVisualXml } from './canvas/bpmnImport'
import { applicationRoleBinding, businessRoleActorBinding, linkedRoleMetadata } from './canvas/databaseRoleBindings'
import { laneActorBinding } from './canvas/bpmnLaneActorBinding'
import { calculateBpmnSpacingRepair } from './canvas/bpmnSpacing'
import { readSafeImageDataUrl } from './fileSafety'
import { createLiveCursorStore } from './liveCursorStore'
import { folderDeleteErrorMessage, folderDeleteSummary } from './folderDeleteSummary'
import { folderLockedModelObjectIds, isModelExplorerItem, mergeModelObjectPages, modelObjectFolderDescendantIds, organizeExplorerItems } from './explorerItems'
import { compareExplorerEntries } from './explorerSort'
import type { ExplorerSearchResult } from './explorerSearch'
import { compactExplorerGrid, orderedExplorerSelection, updateExplorerSelection } from './explorerSelection'
import {
  explorerFolderSessionKey,
  readExplorerFolderSessionState,
  writeExplorerFolderSessionState,
  type ExplorerSectionKey,
  type ExplorerFolderSessionState,
} from './explorerSessionState'
import { createBoardReferenceNode, createModelObjectReferenceNode, createProjectUserReferenceNode, definitionPlacementLocalCaption, usesItemEditor } from './modelObjectReference'
import { CostructWordmark } from './CostructBrand'
import { laneRemovalWarning } from './timeline/laneRemoval'
import type { Assignment, BoardDocument, BoardFolder, BoardSnapshot, CanvasEdge, CanvasNode, CombinedTimelineGrouping, ContentPermission, ContentResourceKind, DatabaseInstance, DatabaseRoleTableMapping, DatabaseTable, DefinitionProjection, DefinitionSource, GovernanceDestination, LiveProjectCursor, ModelObject, ModelObjectFolder, ModelObjectFolderDeletePreview, ProjectPresenceUser, ProjectUser, Task, TaskDeliverable, TaskNotesIntent, Timeline, TimelineGridFrequency, TimelineGridPreference, TimelineHierarchyFilter, TimelineLane, TimelineSortMode, TimelineTablePreferences, TimelineTask, TimelineTaskCreationIntent } from './types'
import { useDialogs } from './dialogs/DialogProvider'
import { useTheme } from './theme/ThemeProvider'
import { createAppTheme } from './theme/costructTheme'
import { useVisualViewportBounds } from './useVisualViewportBounds'
import type { CreateDatabaseValue } from './dbml/CreateDatabaseDialog'
import type { LiveDatabaseImportValue } from './dbml/DatabaseInstanceDialog'
import { buildDbmlCanvasGraph, createDbmlDatabaseNode, dbmlDatabaseForNode, DBML_DATABASE_HEADER_HEIGHT, DBML_DATABASE_PADDING, DBML_TABLE_GROUP_HEADER_HEIGHT, DBML_TABLE_GROUP_PADDING } from './dbml/canvas'
import { createDbmlTableGroup, dissolveDbmlTableGroup, parseDbml, setDbmlTableGroup, updateDbmlTableGroup, type DbmlSchema, type DbmlTableGroup, type DbmlTableGroupInput } from './dbml/domain'
import { parseDbmlTabs } from './dbml/tabs'
import { PanePinButton, PaneResizeHandle } from './PaneResizeHandle'
import { readFlowAnimationPreferences, writeFlowAnimationPreferences, type FlowAnimationPreferences } from './canvas/flowAnimationPreferences'
import { readTimelineAppearancePreferences, writeTimelineAppearancePreferences, type TimelineAppearancePreferences } from './timeline/appearancePreferences'
import { normalizeProjectColourPresets, type CanvasExportSettings } from './canvas/exportSettings'
import { connectorSnappingStorageKey, readConnectorSnappingPreferences, writeConnectorSnappingPreferences, type ConnectorSnappingPreferences } from './canvas/connectorSnapping'
import { canvasItemHierarchyPolicy, canvasVisualAttachmentPolicy } from './canvas/canvasItemPolicy'
import { describeCanvasSaveError, unsavedCanvasVersionMessage } from './canvas/canvasSaveErrors'
import { normalizeNodeColourDefaults, type NodeColourDefaults } from './canvas/nodeColourDefaults'
import { ProjectColourDefaultsDialog } from './canvas/ProjectColourDefaultsDialog'
import { buildStarterOrgChart, isOrgChartRole, makeOrgChartReportingEdge, makeOrgChartRoleNode, orgChartContainerForNode } from './canvas/orgChart'
import { CanvasTour, CanvasTourOffer } from './CanvasTour'
import { WorkspaceBoardCreateMenu } from './WorkspaceBoardCreateMenu'
import { ExplorerSourceSyncMenu } from './ExplorerSourceSyncMenu'
import type { ModelObjectFolderEditValue } from './ModelObjectFolderEditDialog'
import type { CombinedTimelineDialogValue } from './timeline/CombinedTimelineDialog'

const ModelObjectFolderEditDialog = lazy(() => import('./ModelObjectFolderEditDialog').then((module) => ({ default: module.ModelObjectFolderEditDialog })))
const ExplorerSearchPopover = lazy(() => import('./ExplorerSearchPopover').then((module) => ({ default: module.ExplorerSearchPopover })))
const CombinedTimelineHeader = lazy(() => import('./timeline/CombinedTimelineView').then((module) => ({ default: module.CombinedTimelineHeader })))
const CombinedTimelineBody = lazy(() => import('./timeline/CombinedTimelineView').then((module) => ({ default: module.CombinedTimelineBody })))
const CombinedTimelineDialog = lazy(() => import('./timeline/CombinedTimelineDialog').then((module) => ({ default: module.CombinedTimelineDialog })))
const canvasSurfaceModule = import('./canvas/CanvasSurface')
const CanvasSurface = lazy(() => canvasSurfaceModule.then((module) => ({ default: module.CanvasSurface })))

interface Props {
  projectId: string
  boardId: string
  currentUser: { id: string; email: string; display_name: string; is_platform_admin?: boolean; email_verified?: boolean; first_run_welcome_status?: 'pending' | 'viewed' | 'dismissed'; canvas_tour_status?: 'pending' | 'viewed' | 'dismissed'; canvas_view_mode?: CanvasViewMode; dbml_relationships_visible?: boolean }
  onCurrentUserChange?: (user: { id: string; email: string; display_name: string; is_platform_admin: boolean; email_verified: boolean; first_run_welcome_status?: 'pending' | 'viewed' | 'dismissed'; canvas_tour_status?: 'pending' | 'viewed' | 'dismissed'; canvas_view_mode?: CanvasViewMode; dbml_relationships_visible?: boolean }) => void
  onBack: () => void
  backLabel?: string
  onSubscriptions?: () => void
  onBoardChange: (boardId: string) => void
  initialGovernanceDestination?: GovernanceDestination | null
}

type BoardSummary = { id: string; project_id: string; folder_id: string | null; name: string; revision: number; effective_permission?: ContentPermission; shared_via_override?: boolean }
type ModelExplorerRequest = {
  objectId?: string
  boardId?: string
  view?: 'relationships' | 'lineage'
  lineageBoardId?: string
  depth?: number
  relationshipType?: 'all' | 'business-flow' | 'enablement' | 'connection' | 'bpmn-flow'
  direction?: 'all' | 'incoming' | 'outgoing' | 'undirected'
  objectType?: string
}

const isGovernedBpmnProcess = (snapshot: BoardSnapshot, process: CanvasNode): boolean => (
  Boolean(process.model_object_id) && (snapshot.bpmnDefinitions || []).some((definition) => (
    definition.processModelObjectId === process.model_object_id
    && /^[0-9a-f]{64}$/.test(definition.normativeAuthority?.graphSha256 || '')
  ))
)
type ExplorerContextTarget =
  | { kind: 'board'; value: BoardSummary }
  | { kind: 'boardFolder'; value: BoardFolder }
  | { kind: 'itemFolder'; value: ModelObjectFolder }
  | { kind: 'item'; value: ModelObject }
  | { kind: 'projectUser'; value: ProjectUser }
  | { kind: 'databaseInstance'; value: DatabaseInstance }
  | { kind: 'databaseTable'; value: { instance: DatabaseInstance; table: DatabaseTable } }
type ExplorerSectionContextTarget = { kind: 'section'; section: 'boards' | 'items' | 'bpmn'; label: 'Boards' | 'Items' | 'BPMN Processes' }
type ExplorerContextMenu = (ExplorerContextTarget | ExplorerSectionContextTarget) & { x: number; y: number }
type ExplorerResource = ExplorerContextTarget & { key: string; label: string }
type CombinedTimelineDialogRequest = {
  title: string
  message: string
  initial: CombinedTimelineDialogValue
  minimumSources: number
  showMode: boolean
  submitLabel: string
  resolve: (value: CombinedTimelineDialogValue | null) => void
}

const clone = <T,>(value: T): T => structuredClone(value)
const markLoadMilestone = (name: 'shell-ready' | 'paint-snapshot-ready' | 'first-viewport-paint' | 'interactive-ready' | 'background-hydration-complete', boardId: string) => {
  if (typeof performance === 'undefined') return
  const mark = `costruct:${name}:${boardId}`
  const firstReport = !performance.getEntriesByName(mark, 'mark').length
  if (firstReport) performance.mark(mark)
  if (name === 'interactive-ready' && firstReport) {
    document.documentElement.dataset.costructPageReadyMs = String(Math.round(performance.now()))
  }
}
const boardCameraFitTargets = (board: BoardDocument, snapshot: BoardSnapshot) => {
  const liveTimelineIds = new Set(snapshot.timelines.map((timeline) => timeline.id))
  const visibleNodes = Object.values(board.nodes).filter((node) => !node.hidden && !isCanvasLayerHidden(board, node.layer_index))
  const timelineNodes = visibleNodes.filter((node) => {
    if (node.node_type === 'timeline') return liveTimelineIds.has(String(node.payload.timelineId || ''))
    if (node.node_type !== 'combinedTimelineView') return false
    return true
  })
  return {
    nodes: timelineNodes.length ? timelineNodes : visibleNodes,
    // Hydrating a timeline can change its measured height substantially.
    // Opening and recovery should frame its persisted container dimensions.
    visualSize: timelineNodes.length ? (node: CanvasNode) => ({ width: node.width, height: node.height }) : undefined,
  }
}
const sameValue = (left: unknown, right: unknown) => Object.is(left, right) || JSON.stringify(left) === JSON.stringify(right)
const rollbackUnchangedFields = <T extends object>(current: T, optimistic: Partial<T>, previous: T): Partial<T> => {
  const rollback: Partial<T> = {}
  for (const key of Object.keys(optimistic) as Array<keyof T>) {
    if (sameValue(current[key], optimistic[key])) rollback[key] = previous[key]
  }
  return rollback
}
const EMPTY_TIMELINE_SELECTION = atom<string | null>(null)
const DEFAULT_PROJECT_PANE_STATE: ProjectPaneState = {
  explorer: { pinned: false, width: 320 },
  versions: { pinned: false, width: 500 },
  dbml: { pinned: false, width: 700, database_id: null, table_id: null },
}
const EMPTY_TIMELINE_SELECTIONS = atom<Set<string>>(new Set())
const EMPTY_STATUS = atom('')
const EMPTY_DATA_REVISION = atom(0)
const EMPTY_CANVAS_SELECTION = atom({ nodes: new Set<string>(), edges: new Set<string>() })
const loadSharedStructure = () => Promise.all([import('./dbml/sharedStructureApi'), import('./dbml/sharedStructure')])
const McpSetupDialog = lazy(() => import('./McpSetupDialog').then((module) => ({ default: module.McpSetupDialog })))
const ContentAccessDialog = lazy(() => import('./ContentAccessDialog').then((module) => ({ default: module.ContentAccessDialog })))
const AIChatPanel = lazy(() => import('./AIChatPanel').then((module) => ({ default: module.AIChatPanel })))
const BoardGuidePanel = lazy(() => import('./BoardGuidePanel').then((module) => ({ default: module.BoardGuidePanel })))
const ProjectAIAdminDialog = lazy(() => import('./ProjectAIAdminDialog').then((module) => ({ default: module.ProjectAIAdminDialog })))
const SupportDialog = lazy(() => import('./SupportDialog').then((module) => ({ default: module.SupportDialog })))
const ProjectDocumentsDialog = lazy(() => import('./ProjectDocumentsDialog').then((module) => ({ default: module.ProjectDocumentsDialog })))
const ProjectInvitationsDialog = lazy(() => import('./ProjectInvitationsDialog').then((module) => ({ default: module.ProjectInvitationsDialog })))
const ProjectSettingsDialog = lazy(() => import('./ProjectSettingsDialog').then((module) => ({ default: module.ProjectSettingsDialog })))
const ProjectVersionsPanel = lazy(() => import('./ProjectVersionsPanel').then((module) => ({ default: module.ProjectVersionsPanel })))
const BpmnControlsPanel = lazy(() => import('./canvas/BpmnControlsPanel').then((module) => ({ default: module.BpmnControlsPanel })))
const BpmnContentDialog = lazy(() => import('./canvas/BpmnContentDialog').then((module) => ({ default: module.BpmnContentDialog })))
const BpmnEditDialog = lazy(() => import('./canvas/BpmnEditDialog').then((module) => ({ default: module.BpmnEditDialog })))
const TaskNotesDialog = lazy(() => import('./timeline/TaskNotesDialog').then((module) => ({ default: module.TaskNotesDialog })))
const CanvasExportModal = lazy(() => import('./canvas/CanvasExportModal').then((module) => ({ default: module.CanvasExportModal })))
const ProjectVersionPreview = lazy(() => import('./ProjectVersionPreview').then((module) => ({ default: module.ProjectVersionPreview })))
const CreateDatabaseDialog = lazy(() => import('./dbml/CreateDatabaseDialog').then((module) => ({ default: module.CreateDatabaseDialog })))
const DatabaseStartDialog = lazy(() => import('./dbml/DatabaseStartDialog').then((module) => ({ default: module.DatabaseStartDialog })))
const DatabaseInstanceDialog = lazy(() => import('./dbml/DatabaseInstanceDialog').then((module) => ({ default: module.DatabaseInstanceDialog })))
const DatabaseRecordBrowser = lazy(() => import('./dbml/DatabaseRecordBrowser').then((module) => ({ default: module.DatabaseRecordBrowser })))
const RoleDictionaryDialog = lazy(() => import('./dbml/RoleDictionaryDialog').then((module) => ({ default: module.RoleDictionaryDialog })))
const DbmlEditorPanel = lazy(() => import('./dbml/DbmlEditorPanel').then((module) => ({ default: module.DbmlEditorPanel })))
const DbmlSharedStructureDialog = lazy(() => import('./dbml/DbmlSharedStructureDialog').then((module) => ({ default: module.DbmlSharedStructureDialog })))
const DbmlNeighborhoodDialog = lazy(() => import('./dbml/DbmlNeighborhoodDialog').then((module) => ({ default: module.DbmlNeighborhoodDialog })))
const DbmlTableInstancesDialog = lazy(() => import('./dbml/DbmlTableInstancesDialog').then((module) => ({ default: module.DbmlTableInstancesDialog })))
const ModelExplorerDialog = lazy(() => import('./canvas/ModelExplorerDialog').then((module) => ({ default: module.ModelExplorerDialog })))
const DbmlTableGroupDialog = lazy(() => import('./dbml/DbmlTableGroupDialog').then((module) => ({ default: module.DbmlTableGroupDialog })))
const TimelineContainerHeader = lazy(() => import('./timeline/TimelineContainerHeader').then((module) => ({ default: module.TimelineContainerHeader })))
const TimelineTable = lazy(() => import('./timeline/TimelineTable').then((module) => ({ default: module.TimelineTable })))
const TimelineTaskCreateDialog = lazy(() => import('./timeline/TimelineTaskCreateDialog').then((module) => ({ default: module.TimelineTaskCreateDialog })))
const ProjectPresence = lazy(() => import('./ProjectPresence').then((module) => ({ default: module.ProjectPresence })))
const WorkspaceBoardSwitcher = lazy(() => import('./WorkspaceBoardSwitcher').then((module) => ({ default: module.WorkspaceBoardSwitcher })))
const CanvasFind = lazy(() => import('./canvas/CanvasFind').then((module) => ({ default: module.CanvasFind })))
const LayersPanel = lazy(() => import('./canvas/LayersPanel').then((module) => ({ default: module.LayersPanel })))
const DependencyEditor = lazy(() => import('./timeline/DependencyEditor').then((module) => ({ default: module.DependencyEditor })))
const InsertDialog = lazy(() => import('./canvas/InsertDialog').then((module) => ({ default: module.InsertDialog })))
const EditItemDialog = lazy(() => import('./canvas/EditItemDialog').then((module) => ({ default: module.EditItemDialog })))
const ModelObjectDetailsDialog = lazy(() => import('./canvas/ModelObjectDetailsDialog').then((module) => ({ default: module.ModelObjectDetailsDialog })))
const CreateItemDialog = lazy(() => import('./canvas/CreateItemDialog').then((module) => ({ default: module.CreateItemDialog })))
const BpmnImportModal = lazy(() => import('./canvas/BpmnImportModal').then((module) => ({ default: module.BpmnImportModal })))
const HeaderIcon = ({ path }: { path: string }) => <svg viewBox="0 0 24 24" aria-hidden="true"><path d={path} /></svg>
const FeatureLoading = ({ label }: { label: string }) => <div className="workspace-feature-loading" role="status">{label}</div>
const WorkspaceHistoryControls = ({ store, onHistory }: { store: CanvasStore; onHistory: (direction: 'undo' | 'redo') => void }) => {
  useStore(store.$cameraRevision)
  return <div className="workspace-history" aria-label="History controls">
    <button className="nav-action" aria-label="Undo" data-tooltip="Undo (Ctrl/⌘+Z)" disabled={!store.actions.canUndo()} onClick={() => onHistory('undo')}><HeaderIcon path="M9 7 4.5 11.5 9 16m-4-4.5h8.2a5.3 5.3 0 0 1 5.3 5.3" /></button>
    <button className="nav-action" aria-label="Redo" data-tooltip="Redo (Ctrl/⌘+Shift+Z)" disabled={!store.actions.canRedo()} onClick={() => onHistory('redo')}><HeaderIcon path="m15 7 4.5 4.5L15 16m4-4.5h-8.2a5.3 5.3 0 0 0-5.3 5.3" /></button>
  </div>
}
type PendingInsertValue = InsertValue
  | { kind: 'modelObjectReference'; text: string; modelObject: ModelObject }
  | { kind: 'modelObjectReferences'; text: string; modelObjects: ModelObject[] }
  | { kind: 'boardReference'; text: string; board: BoardSummary }
  | { kind: 'projectUserReference'; text: string; projectUser: ProjectUser }
  | { kind: 'bpmnProcessInstance'; text: string; modelObject: ModelObject }
  | { kind: 'bpmnImport'; importKind: BpmnImportRequest['kind']; text: string; xml: string; preview?: BpmnImportRequest['preview']; errorPolicy?: BpmnImportRequest['errorPolicy']; selection?: BpmnImportRequest['selection']; imports?: BpmnImportRequest['imports']; legacyReport?: BpmnImportRequest['legacyReport'] }
  | ({ kind: 'dbmlDatabase'; text: string; liveInstance?: LiveDatabaseImportValue['instance'] } & CreateDatabaseValue)
interface TimelineControllerView {
  hierarchyFilter: TimelineHierarchyFilter
  sharedHierarchyFilter: TimelineHierarchyFilter
  expandedBranches: string[]
  tablePreferences: TimelineTablePreferences
  userFilterIds: string[]
  sortMode: TimelineSortMode
  gridFrequency: TimelineGridPreference
  sharedGridFrequency: TimelineGridPreference
  personalOverrides: { hierarchy: boolean; grid: boolean; dateRange: boolean }
  visibleRange: { start: string; finish: string } | null
}
const DEFAULT_TIMELINE_TABLE_PREFERENCES: TimelineTablePreferences = { columnWidths: {}, frozenColumnCount: 0, columnOrder: [] }
const DEFAULT_TIMELINE_CONTROLLER_VIEW: TimelineControllerView = { hierarchyFilter: 'all', sharedHierarchyFilter: 'all', expandedBranches: [], tablePreferences: DEFAULT_TIMELINE_TABLE_PREFERENCES, userFilterIds: [], sortMode: 'outline', gridFrequency: 'auto', sharedGridFrequency: 'auto', personalOverrides: { hierarchy: false, grid: false, dateRange: false }, visibleRange: null }

const timelinePreferencePayload = (view: TimelineControllerView) => ({
  expanded_branches: view.expandedBranches,
  table_preferences: view.tablePreferences,
  user_filter_ids: view.userFilterIds,
  sort_mode: view.sortMode,
  visible_range_start: view.visibleRange?.start || null,
  visible_range_end: view.visibleRange?.finish || null,
})

const timelineTablePreferences = (value: Record<string, unknown> | undefined): TimelineTablePreferences => {
  const rawWidths = value?.columnWidths
  const columnWidths = rawWidths && typeof rawWidths === 'object'
    ? Object.fromEntries(Object.entries(rawWidths).filter((entry): entry is [string, number] => typeof entry[1] === 'number' && Number.isFinite(entry[1])))
    : {}
  const frozenColumnCount = typeof value?.frozenColumnCount === 'number' && Number.isFinite(value.frozenColumnCount)
    ? Math.max(0, Math.floor(value.frozenColumnCount))
    : 0
  const columnOrder = Array.isArray(value?.columnOrder)
    ? [...new Set(value.columnOrder.filter((key): key is string => typeof key === 'string' && Boolean(key)))]
    : []
  return { columnWidths, frozenColumnCount, columnOrder }
}

const timelineHistoryState = (snapshot: BoardSnapshot, timelineId: string): TimelineHistoryState | null => {
  const timeline = snapshot.timelines.find((item) => item.id === timelineId)
  if (!timeline) return null
  const timelineTasks = snapshot.timelineTasks.filter((item) => item.timeline_id === timelineId)
  const taskIds = new Set(timelineTasks.map((item) => item.task_id))
  return {
    timeline: { name: timeline.name, range_start: timeline.range_start, range_end: timeline.range_end, display_config: clone(timeline.display_config) },
    lanes: snapshot.lanes.filter((item) => item.timeline_id === timelineId).map(({ id, parent_id, label, sort_order, sibling_order, collapsed, base_height }) => ({ id, parent_id, label, sort_order, sibling_order, collapsed, base_height })),
    tasks: snapshot.tasks.filter((item) => taskIds.has(item.id)).map(({ id, title, description, status, progress, is_milestone, metadata_values }) => ({ id, title, description, status, progress, is_milestone, metadata_values: clone(metadata_values) })),
    timelineTasks: timelineTasks.map(({ id, task_id, parent_id, sibling_order, lane_id, stack_index, start_date, finish_date }) => ({ id, task_id, parent_id, sibling_order, lane_id, stack_index, start_date, finish_date })),
    dependencies: snapshot.timelineDependencies.filter((item) => item.timeline_id === timelineId).map(({ id, predecessor_id, successor_id, dependency_type, lag_days }) => ({ id, predecessor_id, successor_id, dependency_type, lag_days })),
    assignments: snapshot.assignments.filter((item) => taskIds.has(item.task_id)).map(clone),
  }
}


// Stable combiner so expanded-folder pages keep their identity between renders.
const folderContentPages = (results: Array<UseQueryResult<ModelObject[]>>) => results.map((result) => result.data)

export function Workspace({ projectId, boardId, currentUser, onCurrentUserChange = () => undefined, onBack, backLabel = 'Back to all projects', onSubscriptions = onBack, onBoardChange, initialGovernanceDestination }: Props) {
  const editingSession = useRef(authSessionRevision()).current
  const dialogs = useDialogs()
  const { theme } = useTheme()
  const visualViewportBounds = useVisualViewportBounds()
  const queryClient = useQueryClient()
  const explorerSessionKey = explorerFolderSessionKey(currentUser.id, projectId)
  const paintSnapshotEnabled = paintSnapshotEnabledForProject(projectId)
  const snapshotQuery = useQuery(boardSnapshotQueryOptions(projectId, boardId))
  useEffect(() => markLoadMilestone('shell-ready', boardId), [boardId])
  const initialCanvasViewMode = normalizeCanvasViewMode(currentUser.canvas_view_mode)
  const activeCanvasViewModeRef = useRef(initialCanvasViewMode)
  const preferredBoardFromSnapshot = useCallback((value: BoardSnapshot) => {
    const board = boardFromSnapshot(value)
    board.camera = cameraForCanvasViewMode(board.camera, activeCanvasViewModeRef.current)
    return board
  }, [])
  const [syncStatus, setSyncStatus] = useState('saved')
  const [realtimeStatus, setRealtimeStatus] = useState<'connecting' | 'live' | 'recovering'>('connecting')
  const [presenceUsers, setPresenceUsers] = useState<ProjectPresenceUser[]>([])
  const remoteCursorStore = useMemo(() => createLiveCursorStore(), [boardId])
  useEffect(() => () => remoteCursorStore.destroy(), [remoteCursorStore])
  const [mcpActivityAt, setMcpActivityAt] = useState(0)
  const [documentRealtimeRevision, setDocumentRealtimeRevision] = useState(0)
  const [navigationOpen, setNavigationOpen] = useState(false)
  const [syncingDefinitionSourceIds, setSyncingDefinitionSourceIds] = useState<Set<string>>(() => new Set())
  const [boardDirectoryRequested, setBoardDirectoryRequested] = useState(false)
  const [workspaceInteractive, setWorkspaceInteractive] = useState(false)
  const workspaceInteractiveTimerRef = useRef<number | null>(null)
  useEffect(() => {
    setWorkspaceInteractive(false)
    if (workspaceInteractiveTimerRef.current !== null) window.clearTimeout(workspaceInteractiveTimerRef.current)
    return () => {
      if (workspaceInteractiveTimerRef.current !== null) window.clearTimeout(workspaceInteractiveTimerRef.current)
    }
  }, [boardId])
  const [mobileActionsOpen, setMobileActionsOpen] = useState(false)
  const [cameraOpenRequest, setCameraOpenRequest] = useState(0)
  const [notificationsOpen, setNotificationsOpen] = useState(false)
  const [accountOpen, setAccountOpen] = useState(false)
  const [explorerFolderState, setExplorerFolderState] = useState<ExplorerFolderSessionState>(() => readExplorerFolderSessionState(explorerSessionKey))
  const boardsExpanded = explorerFolderState.expandedSections.includes('boards')
  const itemsExpanded = explorerFolderState.expandedSections.includes('items')
  const databasesExpanded = explorerFolderState.expandedSections.includes('databases')
  const projectUsersExpanded = explorerFolderState.expandedSections.includes('project-users')
  const expandedBoardFolders = explorerFolderState.expandedBoardFolders
  const expandedItemFolders = explorerFolderState.expandedItemFolders
  const expandedExplorerTimelines = explorerFolderState.expandedTimelineFolders
  const expandedExplorerBpmnProcesses = explorerFolderState.expandedBpmnFolders
  const [draggingExplorerResource, setDraggingExplorerResource] = useState(false)
  const [explorerDragPreview, setExplorerDragPreview] = useState<{ x: number; y: number; label: string; count: number } | null>(null)
  const [explorerDrawerReceded, setExplorerDrawerReceded] = useState(false)
  const [draggingItemFolderId, setDraggingItemFolderId] = useState<string | null>(null)
  const [folderDropTargetId, setFolderDropTargetId] = useState<string | null>(null)
  const [explorerContextMenu, setExplorerContextMenu] = useState<ExplorerContextMenu | null>(null)
  const [editingBoardFolder, setEditingBoardFolder] = useState<BoardFolder | null>(null)
  const [editingItemFolder, setEditingItemFolder] = useState<ModelObjectFolder | null>(null)
  const [explorerSelection, setExplorerSelection] = useState<Set<string>>(() => new Set())
  const [explorerSelectionAnchor, setExplorerSelectionAnchor] = useState<string | null>(null)
  const [explorerSearchOpen, setExplorerSearchOpen] = useState(false)
  const [explorerSearchQuery, setExplorerSearchQuery] = useState('')
  const [debouncedExplorerSearchQuery, setDebouncedExplorerSearchQuery] = useState('')
  const [showInsert, setShowInsert] = useState(false)
  const [showCanvasExport, setShowCanvasExport] = useState(false)
  const [showColourDefaults, setShowColourDefaults] = useState(false)
  const [canvasFindOpen, setCanvasFindOpen] = useState(false)
  const [canvasFindQuery, setCanvasFindQuery] = useState('')
  const [showMcpSetup, setShowMcpSetup] = useState(false)
  const [projectSettingsTab, setProjectSettingsTab] = useState<'appearance' | 'extensions' | null>(null)
  const [showProjectAIAdmin, setShowProjectAIAdmin] = useState(false)
  const [aiOpenRequest, setAiOpenRequest] = useState(0)
  const [aiCloseRequest, setAiCloseRequest] = useState(0)
  const [guideOpen, setGuideOpen] = useState(false)
  const guideReturnFocusRef = useRef<HTMLButtonElement | null>(null)
  const [aiDraftRequest, setAiDraftRequest] = useState<AIDraftRequest | null>(null)
  const [aiLayout, setAiLayout] = useState({ open: false, pinned: false, width: 430 })
  const [showSupport, setShowSupport] = useState(false)
  const [canvasTourStage, setCanvasTourStage] = useState<'idle' | 'offer' | 'running'>('idle')
  const [canvasTourReplay, setCanvasTourReplay] = useState(false)
  const [showDocuments, setShowDocuments] = useState(false)
  const [contentAccessTarget, setContentAccessTarget] = useState<{ resourceType: ContentResourceKind; resourceId: string } | null>(null)
  const [mixedVisibilityWarning, setMixedVisibilityWarning] = useState<{ affectedUserCount: number } | null>(null)
  const [dismissMixedVisibilityWarning, setDismissMixedVisibilityWarning] = useState(false)
  const [documentId, setDocumentId] = useState<string | null>(null)
  const [showInvitations, setShowInvitations] = useState(false)
  const [documentModelObjectId, setDocumentModelObjectId] = useState<string | null>(null)
  const [showBpmnImport, setShowBpmnImport] = useState(false)
  const [initialBpmnImportFile, setInitialBpmnImportFile] = useState<File | null>(null)
  const [showDatabaseCreate, setShowDatabaseCreate] = useState(false)
  const [showDatabaseStart, setShowDatabaseStart] = useState(false)
  const [showDatabaseInstance, setShowDatabaseInstance] = useState(false)
  const [showRoleDictionarySetup, setShowRoleDictionarySetup] = useState(false)
  const [editingDatabaseInstance, setEditingDatabaseInstance] = useState<DatabaseInstance | null>(null)
  const [instanceDatabaseId, setInstanceDatabaseId] = useState<string | undefined>()
  const [instanceTables, setInstanceTables] = useState<Record<string, { loading: boolean; tables: DatabaseTable[]; error: string }>>({})
  const [recordBrowser, setRecordBrowser] = useState<{ instance: DatabaseInstance; table: DatabaseTable; modelTable?: ModelObject; replaceNodeId?: string } | null>(null)
  const [showItemCreate, setShowItemCreate] = useState(false)
  const [editingModelObject, setEditingModelObject] = useState<ModelObject | null>(null)
  const [editingCanvasNodeId, setEditingCanvasNodeId] = useState<string | null>(null)
  const [modelObjectDetails, setModelObjectDetails] = useState<{
    item: ModelObject | null
    requestedName: string
    unavailableMessage?: string
  } | null>(null)
  const [dbmlEditorDatabaseId, setDbmlEditorDatabaseId] = useState<string | null>(null)
  const [dbmlEditorTableId, setDbmlEditorTableId] = useState<string | null>(null)
  const [sharedStructureTarget, setSharedStructureTarget] = useState<{ tableId?: string; tableName?: string } | null>(null)
  const [sharedStructureAudit, setSharedStructureAudit] = useState<SharedStructureAudit | null>(null)
  const [sharedStructureError, setSharedStructureError] = useState('')
  const [dbmlEditorSourceNodeId, setDbmlEditorSourceNodeId] = useState<string | null>(null)
  const [dbmlNavigationKey, setDbmlNavigationKey] = useState(0)
  const [dbmlEditorView, setDbmlEditorView] = useState<'source' | 'metadata' | 'instances'>('source')
  const [dirtyDbmlEditorDatabaseId, setDirtyDbmlEditorDatabaseId] = useState<string | null>(null)
  const handleDbmlEditorDirtyChange = useCallback((dirty: boolean) => {
    setDirtyDbmlEditorDatabaseId(dirty ? dbmlEditorDatabaseId : null)
  }, [dbmlEditorDatabaseId])
  const handleActiveDbmlSourceTabChange = useCallback((tabId: string) => {
    if (!dbmlEditorDatabaseId) return
    setActiveDbmlSourceTab((current) => current?.databaseId === dbmlEditorDatabaseId && current.tabId === tabId ? current : { databaseId: dbmlEditorDatabaseId, tabId })
  }, [dbmlEditorDatabaseId])
  const [activeDbmlSourceTab, setActiveDbmlSourceTab] = useState<{ databaseId: string; tabId: string } | null>(null)
  const [canvasDbmlGroupDialog, setCanvasDbmlGroupDialog] = useState<{ databaseId: string; schema: DbmlSchema; group?: DbmlTableGroup; initialTableNames?: string[]; insertionOffset?: number; insertionTabId?: string } | null>(null)
  const [dbmlCanvasNotice, setDbmlCanvasNotice] = useState('')
  const [saveFailureNotice, setSaveFailureNotice] = useState<{ id: string; message: string } | null>(null)
  // Why the last canvas save was turned down, so a saved version can explain missing edits.
  const lastCanvasRejectionRef = useRef<string | null>(null)
  const [connectionSavedNotice, setConnectionSavedNotice] = useState<(SavedConnectionNotice & { id: string }) | null>(null)
  useEffect(() => {
    if (!connectionSavedNotice) return
    const timer = window.setTimeout(() => setConnectionSavedNotice((current) => current?.id === connectionSavedNotice.id ? null : current), 3_500)
    return () => window.clearTimeout(timer)
  }, [connectionSavedNotice])
  const collapsedDbmlGroupsKey = `costruct-dbml-collapsed:${currentUser.id}:${boardId}`
  const [collapsedDbmlGroupIds, setCollapsedDbmlGroupIds] = useState<Set<string>>(() => {
    try { return new Set(JSON.parse(localStorage.getItem(collapsedDbmlGroupsKey) || '[]') as string[]) } catch { return new Set() }
  })
  const [dbmlNeighborhoodTableId, setDbmlNeighborhoodTableId] = useState<string | null>(null)
  const [dbmlInstancesTableId, setDbmlInstancesTableId] = useState<string | null>(null)
  const [modelExplorerRequest, setModelExplorerRequest] = useState<ModelExplorerRequest | null>(() => {
    const params = new URLSearchParams(window.location.search)
    const objectId = params.get('explore') || undefined
    const boardScopeId = params.get('exploreBoard') || undefined
    const view = params.get('exploreView') === 'lineage' ? 'lineage' : 'relationships'
    const lineageBoardId = params.get('lineageBoard') || undefined
    const parsedDepth = Number(params.get('exploreDepth'))
    const depth = [1, 2, 3].includes(parsedDepth) ? parsedDepth : undefined
    const relationshipValue = params.get('exploreRelationship')
    const relationshipType = ['business-flow', 'enablement', 'connection', 'bpmn-flow'].includes(relationshipValue || '')
      ? relationshipValue as ModelExplorerRequest['relationshipType']
      : undefined
    const directionValue = params.get('exploreDirection')
    const direction = ['incoming', 'outgoing', 'undirected'].includes(directionValue || '')
      ? directionValue as ModelExplorerRequest['direction']
      : undefined
    const objectType = params.get('exploreObjectType')?.slice(0, 80) || undefined
    return objectId || boardScopeId || depth || relationshipType || direction || objectType || (view === 'lineage' && lineageBoardId)
      ? { objectId, boardId: boardScopeId, view, lineageBoardId, depth, relationshipType, direction, objectType }
      : null
  })
  const [versionsOpen, setVersionsOpen] = useState(false)
  const [governanceTarget, setGovernanceTarget] = useState<GovernanceDestination | null>(initialGovernanceDestination || null)
  const [canvasTaskNotes, setCanvasTaskNotes] = useState<{ taskId: string; intent: TaskNotesIntent } | null>(null)
  const [timelineTaskCreation, setTimelineTaskCreation] = useState<TimelineTaskCreationIntent | null>(null)
  const [combinedTimelineDialog, setCombinedTimelineDialog] = useState<CombinedTimelineDialogRequest | null>(null)
  const [paneState, setPaneState] = useState<ProjectPaneState>(DEFAULT_PROJECT_PANE_STATE)
  const [compactWorkspace, setCompactWorkspace] = useState(() => typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 640px)').matches)
  const explorerPinned = paneState.explorer.pinned && !compactWorkspace
  const versionsPinned = paneState.versions.pinned && !compactWorkspace
  const [versionSaving, setVersionSaving] = useState(false)
  const [versionSaveNotice, setVersionSaveNotice] = useState('')
  const [viewingVersion, setViewingVersion] = useState<ProjectVersionSummary | null>(null)
  const layersPinnedKey = `costruct-layers-pinned:${currentUser.id}`
  const [layersPinned, setLayersPinned] = useState(() => localStorage.getItem(layersPinnedKey) === 'true')
  const [layersOpen, setLayersOpen] = useState(() => localStorage.getItem(layersPinnedKey) === 'true')
  const [flowAnimation, setFlowAnimation] = useState<FlowAnimationPreferences>(() => readFlowAnimationPreferences())
  const [timelineAppearance, setTimelineAppearance] = useState<TimelineAppearancePreferences>(() => readTimelineAppearancePreferences())
  const connectorSnappingKey = connectorSnappingStorageKey(currentUser.id)
  const [connectorSnapping, setConnectorSnapping] = useState<ConnectorSnappingPreferences>(() => readConnectorSnappingPreferences(localStorage, connectorSnappingKey))
  const [bpmnImportCompletion, setBpmnImportCompletion] = useState<BpmnImportCompletion | null>(null)
  const [bpmnImportSaving, setBpmnImportSaving] = useState(false)
  const [bpmnValidation, setBpmnValidation] = useState<BpmnValidationRun | null>(null)
  const bpmnValidationRunRef = useRef(0)
  const [bpmnPlacementChoice, setBpmnPlacementChoice] = useState<{ item: ModelObject; point?: { x: number; y: number }; targetNodeId?: string | null } | null>(null)

  useEffect(() => {
    if (!initialGovernanceDestination) return
    setGovernanceTarget(initialGovernanceDestination)
    setVersionsOpen(true)
  }, [initialGovernanceDestination])
  const [pendingInsert, setPendingInsert] = useState<PendingInsertValue | null>(null)
  const [bpmnContentAdoptLaneIds, setBpmnContentAdoptLaneIds] = useState<string[]>([])
  const [bpmnContentContainerId, setBpmnContentContainerId] = useState<string | null>(null)
  const [bpmnEditTarget, setBpmnEditTarget] = useState<{ nodeId: string; target: BpmnEditTarget } | null>(null)
  const backgroundHydrationControllerRef = useRef<AbortController | null>(null)
  const [backgroundHydrationEpoch, setBackgroundHydrationEpoch] = useState(0)
  const [bpmnContentSource, setBpmnContentSource] = useState<ModelObject | null>(null)
  const [bpmnContentInitialKind, setBpmnContentInitialKind] = useState<BpmnContentValue['kind']>('bpmnTask')
  const [bpmnContentLaneDraft, setBpmnContentLaneDraft] = useState<BpmnLaneDraft | null>(null)
  const [bpmnLaneRecordReturn, setBpmnLaneRecordReturn] = useState<{ containerId: string; draft: BpmnLaneDraft } | null>(null)
  const [bpmnControlsProcessId, setBpmnControlsProcessId] = useState<string | null>(null)
  const [bpmnControlsFocus, setBpmnControlsFocus] = useState<{ nodeId?: string; controlId?: string }>({})
  const crossBoardFocusRef = useRef<{ boardId: string; nodeId?: string; processId?: string; controlId?: string } | null>(null)
  const [timelineControllerViews, setTimelineControllerViews] = useState<Record<string, TimelineControllerView>>({})
  const boardViewKey = boardViewStorageKey('costruct', currentUser.id, boardId)
  const unsavedCanvasKey = `${boardViewKey}:unsaved`
  const bpmnEditRecoveryRef = useRef<BpmnEditRecovery | null>(null)
  const bpmnEditOptionsRef = useRef<SaveBpmnElementOptions | null>(null)
  const [bpmnRecoveryNotice, setBpmnRecoveryNotice] = useState<BpmnRecoveryState | null>(null)
  const needsFirstContentFitRef = useRef(false)
  const automaticCameraUpdateRef = useRef(false)
  const baselineRef = useRef<BoardDocument | null>(null)
  const baseRevisionRef = useRef(0)
  const applyingRemote = useRef(false)
  const store = useMemo(() => {
    if (!snapshotQuery.data) return null
    const nextStore = createCanvasStore(preferredBoardFromSnapshot(snapshotQuery.data), snapshotQuery.data)
    nextStore.$dbmlRelationshipsVisible.set(currentUser.dbml_relationships_visible === true)
    const snapshot = nextStore.data.snapshot
    const { nodes, visualSize } = boardCameraFitTargets(nextStore.doc.board, snapshot)
    const recent = readRecentBoardView(boardViewKey)
    const restored = recent && cameraForCanvasViewMode(recent, activeCanvasViewModeRef.current)
    needsFirstContentFitRef.current = !nodes.length && !restored
    if (!nodes.length) {
      if (restored) nextStore.actions.setCamera(restored)
      return nextStore
    }
    const viewport = { width: window.innerWidth, height: window.innerHeight }
    const projection = nextStore.$camera.get()
    const floorSpacing = nextStore.$floorSpacing.get()
    nextStore.actions.setCamera(cameraForBoardOpening(nodes, snapshot, viewport, projection, restored, floorSpacing, visualSize))
    return nextStore
  }, [boardId, boardViewKey, currentUser.id, Boolean(snapshotQuery.data)])
  useEffect(() => {
    if (!store) return
    markLoadMilestone('paint-snapshot-ready', boardId)
    let cancelled = false
    const controller = new AbortController()
    backgroundHydrationControllerRef.current = controller
    let timer = 0
    const hydrateWhenIdle = () => {
      const idleFor = Date.now() - lastCanvasInteractionAtRef.current
      if (idleFor < 250) {
        timer = window.setTimeout(hydrateWhenIdle, 250 - idleFor)
        return
      }
      void import('./canvas/snapshotHydration').then(({ applySnapshotDetails, hydrateBoardAfterPaint }) => hydrateBoardAfterPaint({
        boardId, projectId, store, cancelled: () => cancelled,
        signal: controller.signal,
        prioritizedNodeIds: canvasRef.current?.getVisibleNodeIds() || [],
        onDetails: (details) => {
          if (baselineRef.current && classifyBoardSyncChanges(baselineRef.current, store.doc.board).hasContentChanges) return
          applyingRemote.current = true
          try {
            applySnapshotDetails(store, details).forEach((id) => hydratedDetailIdsRef.current.add(id))
            if (baselineRef.current) details.nodes.forEach((node) => { baselineRef.current!.nodes[node.id] = clone(node) })
          } finally {
            applyingRemote.current = false
          }
        },
        onSnapshot: (fullSnapshot) => {
          if (baselineRef.current && classifyBoardSyncChanges(baselineRef.current, store.doc.board).hasContentChanges) return
          applyingRemote.current = true
          try {
            const hydratedBoard = preferredBoardFromSnapshot(fullSnapshot)
            hydratedBoard.camera = { ...store.doc.board.camera }
            store.actions.loadBoard(hydratedBoard, { preserveSelection: true })
            store.actions.loadSnapshot(fullSnapshot)
            baselineRef.current = clone(hydratedBoard)
            baseRevisionRef.current = fullSnapshot.board.revision
          } finally {
            applyingRemote.current = false
          }
        },
        onComplete: () => markLoadMilestone('background-hydration-complete', boardId),
      })).catch(() => undefined)
    }
    // Keep catalogue reads and bulk detail hydration away from the user's
    // first interaction. Selected-object hydration remains immediate.
    timer = window.setTimeout(hydrateWhenIdle, store.data.snapshot.paintStale ? 0 : 5_000)
    return () => {
      cancelled = true
      controller.abort()
      if (backgroundHydrationControllerRef.current === controller) backgroundHydrationControllerRef.current = null
      window.clearTimeout(timer)
    }
  }, [backgroundHydrationEpoch, boardId, preferredBoardFromSnapshot, projectId, store])
  const requestedCanvasViewModeRef = useRef(initialCanvasViewMode)
  const persistedCanvasViewModeRef = useRef(initialCanvasViewMode)
  const canvasViewModeSaveChainRef = useRef<Promise<void>>(Promise.resolve())
  const persistCanvasViewMode = useCallback((mode: CanvasViewMode) => {
    if (requestedCanvasViewModeRef.current === mode) return
    requestedCanvasViewModeRef.current = mode
    activeCanvasViewModeRef.current = mode
    canvasViewModeSaveChainRef.current = canvasViewModeSaveChainRef.current
      .catch(() => undefined)
      .then(async () => {
        const updated = await api.updateUserPreferences({ canvas_view_mode: mode })
        persistedCanvasViewModeRef.current = normalizeCanvasViewMode(updated.canvas_view_mode)
        onCurrentUserChange(updated)
      })
      .catch(() => {
        if (requestedCanvasViewModeRef.current !== mode) return
        requestedCanvasViewModeRef.current = persistedCanvasViewModeRef.current
        const message = 'View changed, but your 2D/3D preference could not be saved.'
        store?.$status.set(message)
        window.setTimeout(() => {
          if (store?.$status.get() === message) store.$status.set('')
        }, 3_000)
      })
  }, [onCurrentUserChange, store])
  const relationshipPreferenceSaveChain = useRef<Promise<void>>(Promise.resolve())
  useEffect(() => {
    if (!store) return
    return store.$dbmlRelationshipsVisible.listen((visible) => {
      relationshipPreferenceSaveChain.current = relationshipPreferenceSaveChain.current
        .catch(() => undefined)
        .then(async () => {
          const updated = await api.updateUserPreferences({ dbml_relationships_visible: visible })
          onCurrentUserChange(updated)
        })
        .catch(() => {
          store.$status.set('Relationship visibility changed, but your preference could not be saved. Try again.')
        })
    })
  }, [store, onCurrentUserChange])
  const localEditAt = useRef(0)
  const localDataEditAt = useRef(0)
  const pendingDataMutations = useRef(0)
  const dataMutationChains = useRef(new Map<string, Promise<unknown>>())
  const applyingHistory = useRef(false)
  const saveTimer = useRef<number | null>(null)
  const saving = useRef(false)
  const canonicalRouteReconcileIds = useRef(new Set<string>())
  const itemProjectSaveInProgress = useRef(false)
  const flushBoardChangesRef = useRef<(() => Promise<void>) | null>(null)
  const syncStatusRef = useRef(syncStatus)
  const retryDelay = useRef(1_000)
  const verifiedLinkedRecords = useRef(new Set<string>())
  const syncingDefinitionSourceIdsRef = useRef(new Set<string>())
  const canvasRef = useRef<CanvasSurfaceHandle>(null)
  const lastCanvasInteractionAtRef = useRef(0)
  const collaborationSocketRef = useRef<WebSocket | null>(null)
  const lastProjectSequenceRef = useRef(0)
  const lastCursorSentAtRef = useRef(0)
  const collaborationPreferenceRef = useRef({ projectEnabled: false, userEnabled: false, serverAllowed: false })
  const canvasTourOfferedRef = useRef(false)
  const contextInsertPointRef = useRef<{ x: number; y: number } | null>(null)
  const placePendingInsertRef = useRef<(point: { x: number; y: number }) => boolean>(() => false)
  const hydratingDetailIdsRef = useRef(new Set<string>())
  const hydratedDetailIdsRef = useRef(new Set<string>())
  const boardDirectoryEnabled = boardDirectoryRequested || navigationOpen || showBpmnImport || versionsOpen
  const boardsQuery = useQuery({ queryKey: ['boards', projectId], queryFn: () => api.boards(projectId), enabled: boardDirectoryEnabled })
  const boardFoldersQuery = useQuery({ queryKey: ['board-folders', projectId], queryFn: () => api.boardFolders(projectId), enabled: boardDirectoryEnabled })
  const projectQuery = useQuery({ queryKey: ['project', projectId], queryFn: () => api.project(projectId) })
  const catalogueUiOpen = (navigationOpen && (itemsExpanded || databasesExpanded || explorerSearchOpen))
    || showInsert || showDatabaseStart || showDatabaseCreate || showDatabaseInstance || showRoleDictionarySetup
    || showItemCreate || Boolean(editingModelObject) || showDocuments
    || Boolean(bpmnContentContainerId) || Boolean(dbmlEditorDatabaseId)
  const cachedModelObjectCount = projectQuery.data?.model_object_count
  const shouldPreloadAllModelObjects = shouldPreloadCatalogue(cachedModelObjectCount)
  const modelObjectsQuery = useQuery({
    queryKey: ['model-objects', projectId],
    queryFn: () => api.modelObjects(projectId, shouldPreloadAllModelObjects ? {} : { limit: MODEL_OBJECT_SUBSET_LIMIT }),
    enabled: Boolean(projectQuery.data) && catalogueUiOpen,
  })
  const folderedModelObjectsQuery = useQuery({
    queryKey: ['model-objects', projectId, 'foldered'],
    queryFn: () => api.modelObjects(projectId, { folderedOnly: true, limit: MODEL_OBJECT_SUBSET_LIMIT }),
    enabled: Boolean(projectQuery.data) && !shouldPreloadAllModelObjects && catalogueUiOpen,
  })
  const allModelObjectsLoaded = Boolean(modelObjectsQuery.data) && (
    shouldPreloadAllModelObjects
    || (cachedModelObjectCount !== undefined && modelObjectsQuery.data!.length >= cachedModelObjectCount)
  )
  const modelObjectSearchQuery = useQuery({
    queryKey: ['model-object-search', projectId, debouncedExplorerSearchQuery],
    queryFn: () => api.modelObjects(projectId, { query: debouncedExplorerSearchQuery, limit: MODEL_OBJECT_SEARCH_LIMIT }),
    enabled: explorerSearchOpen && !allModelObjectsLoaded && debouncedExplorerSearchQuery.trim().length >= 2,
    staleTime: 30_000,
  })
  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedExplorerSearchQuery(explorerSearchQuery.trim()), 180)
    return () => window.clearTimeout(timer)
  }, [explorerSearchQuery])
  const definitionSourcesQuery = useQuery({
    queryKey: ['definition-sources', projectId],
    queryFn: () => api.definitionSources(projectId),
    // Definition-backed items are also consumed by BPMN lane assignment,
    // canvas replacement and status rendering. Load the small source directory
    // for the project itself instead of coupling correctness to Explorer state.
    enabled: Boolean(projectQuery.data),
  })
  const definitionModelObjectsQuery = useQuery({
    queryKey: ['definition-model-objects', projectId],
    queryFn: () => api.modelObjects(projectId, { definitionProjection: true }),
    enabled: Boolean(projectQuery.data) && catalogueUiOpen && Boolean(definitionSourcesQuery.data?.some((source) => source.state === 'active')),
  })
  const linkedRoleModelObjectsQuery = useQuery({
    queryKey: ['linked-role-model-objects', projectId],
    queryFn: () => api.modelObjects(projectId, { linkedRoles: true }),
    enabled: Boolean(projectQuery.data) && catalogueUiOpen,
  })
  const definitionPlacementStatusesQuery = useQuery({
    queryKey: ['definition-placement-statuses', projectId],
    queryFn: () => api.definitionPlacementStatuses(projectId),
    enabled: catalogueUiOpen || Boolean(store && Object.values(store.doc.board.nodes).some((node) => node.payload.definition_projection)),
  })
  const definitionPlacementStatuses = useMemo(() => Object.fromEntries(
    (definitionPlacementStatusesQuery.data || []).map((status) => [status.canvas_node_id, status]),
  ), [definitionPlacementStatusesQuery.data])
  const refreshSharedStructureAudit = async () => {
    const [{ sharedStructureApi }, { sharedStructureNodeStatuses }] = await loadSharedStructure()
    const audit = await sharedStructureApi.audit(projectId)
    setSharedStructureAudit(audit)
    if (store) store.actions.setDbmlContractStatuses(sharedStructureNodeStatuses(audit, Object.values(store.doc.board.nodes)))
    return audit
  }
  const openSharedStructures = (target: { tableId?: string; tableName?: string } = {}) => {
    setSharedStructureTarget(target)
    setSharedStructureAudit(null)
    setSharedStructureError('')
    void refreshSharedStructureAudit().catch((reason: Error) => setSharedStructureError(reason.message))
  }
  const openSharedStructureTable = (nodeId: string) => {
    const node = store?.doc.board.nodes[nodeId]
    if (!node?.model_object_id) { store?.$status.set('Apply this table before linking its structure.'); return }
    openSharedStructures({ tableId: node.model_object_id, tableName: String(node.payload.dbmlQualifiedName || node.label.text || 'Table') })
  }
  const modelObjectFoldersQuery = useQuery({
    queryKey: ['model-object-folders', projectId],
    queryFn: () => api.modelObjectFolders(projectId),
    enabled: navigationOpen && (itemsExpanded || explorerSearchOpen),
  })
  // Large projects load only a subset of items up front. Each expanded folder
  // loads its own contents so it never looks emptier than it is.
  const knownItemFolderIds = useMemo(() => new Set((modelObjectFoldersQuery.data || []).map((folder) => folder.id)), [modelObjectFoldersQuery.data])
  const expandedFolderContents = useQueries({
    queries: (allModelObjectsLoaded ? [] : expandedItemFolders.filter((key) => knownItemFolderIds.has(key))).map((folderId) => ({
      queryKey: ['model-objects', projectId, 'folder', folderId],
      queryFn: () => api.modelObjects(projectId, { folderId }),
      enabled: catalogueUiOpen,
    })),
    combine: folderContentPages,
  })
  const databaseInstancesQuery = useQuery({
    queryKey: ['database-instances', projectId],
    queryFn: () => api.databaseInstances(projectId),
    enabled: (navigationOpen && (databasesExpanded || explorerSearchOpen))
      || showDatabaseStart || showDatabaseInstance || showRoleDictionarySetup || Boolean(bpmnContentContainerId),
  })
  useEffect(() => {
    if (!explorerSearchOpen || !databaseInstancesQuery.data?.length) return
    const missing = databaseInstancesQuery.data.filter((instance) => !instanceTables[instance.id])
    if (!missing.length) return
    let active = true
    setInstanceTables((current) => ({
      ...current,
      ...Object.fromEntries(missing.map((instance) => [instance.id, { loading: true, tables: [], error: '' }])),
    }))
    missing.forEach((instance) => {
      void api.databaseInstanceTables(projectId, instance.id).then((result) => {
        if (active) setInstanceTables((current) => ({ ...current, [instance.id]: { loading: false, tables: result.tables, error: '' } }))
      }).catch((error: Error) => {
        if (active) setInstanceTables((current) => ({ ...current, [instance.id]: { loading: false, tables: [], error: error.message } }))
      })
    })
    return () => { active = false }
  }, [databaseInstancesQuery.data, explorerSearchOpen, projectId])
  const projectUsersQuery = useQuery({ queryKey: ['project-users', projectId], queryFn: () => api.projectUsers(projectId) })
  const deliverableDocumentsQuery = useQuery({ queryKey: ['deliverable-documents', projectId], queryFn: () => api.documents(projectId), enabled: false })
  const deliverableVersionsQuery = useQuery({ queryKey: ['project-versions', projectId], queryFn: () => api.projectVersions(projectId), enabled: false })
  const deliverableBpmnQuery = useQuery({ queryKey: ['bpmn-definitions', projectId], queryFn: () => api.bpmnDefinitions(projectId), enabled: false })
  const panePreferencesQuery = useQuery({
    queryKey: ['project-preferences', projectId, currentUser.id],
    queryFn: () => api.projectPreferences(projectId),
    enabled: Boolean(projectQuery.data),
  })
  const selectedTimelineTask = useStore(store?.$timelineTaskSelection || EMPTY_TIMELINE_SELECTION)
  const selectedTimelineTasks = useStore(store?.$timelineTaskSelections || EMPTY_TIMELINE_SELECTIONS)
  const dependencyEditTarget = useStore(store?.$dependencyEditTarget || EMPTY_TIMELINE_SELECTION)
  const canvasStatus = useStore(store?.$status || EMPTY_STATUS)
  const canvasSelection = useStore(store?.$selection || EMPTY_CANVAS_SELECTION)
  const canvasRevision = useStore(store?.$revision || EMPTY_DATA_REVISION)
  const canvasDataRevision = useStore(store?.$dataRevision || EMPTY_DATA_REVISION)
  useEffect(() => {
    if (!store || !store.data.snapshot.detailsDeferred?.length || !canvasSelection.nodes.size) return
    void import('./canvas/snapshotHydration').then(({ applySnapshotDetails, hydrateSelectedSnapshotDetails }) => hydrateSelectedSnapshotDetails({
      store, boardId, selectedIds: canvasSelection.nodes,
      inFlight: hydratingDetailIdsRef.current, hydrated: hydratedDetailIdsRef.current,
      fetchDetails: api.snapshotDetails,
      apply: (details) => {
        applyingRemote.current = true
        try {
          const hydratedIds = applySnapshotDetails(store, details)
          if (details.hydration !== 'essential') {
            hydratedIds.forEach((id) => hydratedDetailIdsRef.current.add(id))
          }
          if (baselineRef.current) details.nodes.forEach((node) => { baselineRef.current!.nodes[node.id] = clone(node) })
        } finally { applyingRemote.current = false }
      },
    })).catch(() => undefined)
  }, [boardId, canvasSelection.nodes, canvasDataRevision, store])
  const canvasFindIndex = useMemo(
    () => store ? buildCanvasFindIndex(store.doc.board, store.data.snapshot) : [],
    [store, canvasRevision, canvasDataRevision],
  )
  const deliverableResourceOptions = useMemo<DeliverableResourceOption[]>(() => [
    ...(boardsQuery.data || []).map((board) => ({ kind: 'board' as const, id: board.id, label: board.name, detail: `Board · revision ${board.revision}` })),
    ...(deliverableDocumentsQuery.data || []).map((document) => ({ kind: 'project_document' as const, id: document.id, label: document.title, detail: document.linked_object_name ? `Document · ${document.linked_object_name}` : 'Project document' })),
    ...(deliverableBpmnQuery.data || []).map((definition) => ({ kind: 'bpmn_definition' as const, id: definition.id, label: definition.name, detail: `BPMN ${definition.standard_version} · revision ${definition.revision}` })),
    ...(deliverableVersionsQuery.data || []).map((version) => ({ kind: 'project_version' as const, id: version.id, label: version.label, detail: `Version ${version.sequence} · ${version.release_status}` })),
  ], [boardsQuery.data, deliverableBpmnQuery.data, deliverableDocumentsQuery.data, deliverableVersionsQuery.data])
  const deliverableResourcesLoading = boardsQuery.isLoading || deliverableDocumentsQuery.isFetching || deliverableVersionsQuery.isFetching || deliverableBpmnQuery.isFetching
    || deliverableDocumentsQuery.data === undefined || deliverableVersionsQuery.data === undefined || deliverableBpmnQuery.data === undefined
  const deliverableResourcesError = [boardsQuery.error, deliverableDocumentsQuery.error, deliverableVersionsQuery.error, deliverableBpmnQuery.error]
    .find((error): error is Error => error instanceof Error)?.message || ''
  const loadDeliverableResources = useCallback(() => {
    void Promise.all([
      deliverableDocumentsQuery.refetch(),
      deliverableVersionsQuery.refetch(),
      deliverableBpmnQuery.refetch(),
    ])
  }, [deliverableBpmnQuery.refetch, deliverableDocumentsQuery.refetch, deliverableVersionsQuery.refetch])

  useEffect(() => { syncStatusRef.current = syncStatus }, [syncStatus])
  useEffect(() => {
    collaborationPreferenceRef.current.projectEnabled = Boolean(panePreferencesQuery.data?.project_collaboration.live_cursors_enabled)
    collaborationPreferenceRef.current.userEnabled = Boolean(panePreferencesQuery.data?.user_collaboration.share_cursor)
  }, [panePreferencesQuery.data])
  // Shared project colour defaults restyle automatic BPMN colours live.
  const projectNodeColourDefaults = useMemo(
    () => normalizeNodeColourDefaults(panePreferencesQuery.data?.node_colour_defaults),
    [panePreferencesQuery.data?.node_colour_defaults],
  )
  useEffect(() => {
    store?.$nodeColourDefaults.set(projectNodeColourDefaults)
  }, [store, projectNodeColourDefaults])

  useEffect(() => {
    if (canvasTourStage !== 'idle' || !snapshotQuery.data || !panePreferencesQuery.isFetched || !projectUsersQuery.isFetched || currentUser.canvas_tour_status !== 'pending' || canvasTourOfferedRef.current) return
    const timer = window.setTimeout(() => {
      canvasTourOfferedRef.current = true
      setCanvasTourReplay(false)
      setCanvasTourStage('offer')
    }, 550)
    return () => window.clearTimeout(timer)
  }, [canvasTourStage, currentUser.canvas_tour_status, panePreferencesQuery.isFetched, projectUsersQuery.isFetched, snapshotQuery.data])

  useEffect(() => {
    verifiedLinkedRecords.current.clear()
    setInstanceTables({})
  }, [projectId])

  useEffect(() => {
    if (!modelObjectsQuery.data && !folderedModelObjectsQuery.data) return
    const linked = mergeModelObjectPages(modelObjectsQuery.data, folderedModelObjectsQuery.data)
      .filter((item) => item.object_type === 'linkedRecord' && !verifiedLinkedRecords.current.has(item.id))
    for (const item of linked) {
      verifiedLinkedRecords.current.add(item.id)
      void api.verifyLinkedRecord(projectId, item.id).then((verified) => {
        queryClient.setQueryData<ModelObject[]>(['model-objects', projectId], (current = []) => current.map((candidate) => candidate.id === verified.id ? verified : candidate))
      }).catch(() => { verifiedLinkedRecords.current.delete(item.id) })
    }
  }, [projectId, modelObjectsQuery.data, folderedModelObjectsQuery.data, queryClient])

  useEffect(() => {
    if (!store || (!modelObjectsQuery.data && !folderedModelObjectsQuery.data && !linkedRoleModelObjectsQuery.data)) return
    const linkedById = new Map(mergeModelObjectPages(modelObjectsQuery.data, folderedModelObjectsQuery.data, linkedRoleModelObjectsQuery.data).filter((item) => item.object_type === 'linkedRecord').map((item) => [item.id, item]))
    for (const node of Object.values(store.doc.board.nodes)) {
      const item = node.model_object_id ? linkedById.get(node.model_object_id) : undefined
      if (!item) continue
      const link = item.metadata_values.linked_record as { status?: string; status_message?: string } | undefined
      const status = link?.status || 'linked'
      const message = link?.status_message || ''
      const icon = status === 'source_missing' ? '! ⇄' : status === 'cannot_verify' ? '? ⇄' : '⇄'
      if (node.payload.linkedRecordStatus === status && node.payload.linkedRecordStatusMessage === message && node.payload.icon === icon) continue
      store.actions.updateNode(node.id, { payload: { ...node.payload, icon, linkedRecord: true, linkedRecordStatus: status, linkedRecordStatusMessage: message } })
    }
  }, [boardId, store, modelObjectsQuery.data, folderedModelObjectsQuery.data, linkedRoleModelObjectsQuery.data])

  useEffect(() => {
    setExplorerFolderState(readExplorerFolderSessionState(explorerSessionKey))
    syncingDefinitionSourceIdsRef.current.clear()
    setSyncingDefinitionSourceIds(new Set())
  }, [explorerSessionKey])

  useEffect(() => {
    try { setCollapsedDbmlGroupIds(new Set(JSON.parse(localStorage.getItem(collapsedDbmlGroupsKey) || '[]') as string[])) }
    catch { setCollapsedDbmlGroupIds(new Set()) }
  }, [collapsedDbmlGroupsKey])

  const persistPaneState = (next: ProjectPaneState) => {
    setPaneState(next)
    void api.updateProjectPreferences(projectId, next).catch(() => undefined)
  }

  const openDbmlEditor = (databaseId: string, nodeId?: string | null, view: 'source' | 'metadata' | 'instances' = nodeId ? 'instances' : 'source') => {
    setDbmlEditorDatabaseId(databaseId)
    setDbmlEditorView(view)
    setDbmlNavigationKey((current) => current + 1)
    setDbmlEditorTableId(view !== 'source' ? nodeId || null : null)
    setDbmlEditorSourceNodeId(view === 'source' ? nodeId || null : null)
    if (paneState.dbml.pinned) persistPaneState({
      ...paneState,
      dbml: { ...paneState.dbml, database_id: databaseId, table_id: view === 'instances' ? nodeId || null : null },
    })
  }

  useEffect(() => {
    const loaded = panePreferencesQuery.data?.pane_state
    if (!loaded) return
    setPaneState(loaded)
    if (loaded.explorer.pinned) setNavigationOpen(true)
    if (loaded.versions.pinned) setVersionsOpen(true)
    if (loaded.dbml.pinned && loaded.dbml.database_id && store?.doc.board.nodes[loaded.dbml.database_id]?.node_type === 'dbmlDatabase') {
      setDbmlEditorDatabaseId(loaded.dbml.database_id)
      const tableId = loaded.dbml.table_id && store.doc.board.nodes[loaded.dbml.table_id] ? loaded.dbml.table_id : null
      setDbmlEditorTableId(tableId)
      setDbmlEditorView(tableId ? 'instances' : 'source')
    }
  }, [boardId, panePreferencesQuery.data, store])

  const updateExplorerFolderState = (update: (current: ExplorerFolderSessionState) => ExplorerFolderSessionState) => {
    setExplorerFolderState((current) => {
      const next = update(current)
      writeExplorerFolderSessionState(explorerSessionKey, next)
      return next
    })
  }
  const setExplorerSectionExpanded = (section: ExplorerSectionKey, update: boolean | ((current: boolean) => boolean)) => {
    updateExplorerFolderState((current) => {
      const expanded = current.expandedSections.includes(section)
      const nextExpanded = typeof update === 'function' ? update(expanded) : update
      if (nextExpanded === expanded) return current
      return {
        ...current,
        expandedSections: nextExpanded
          ? [...current.expandedSections, section]
          : current.expandedSections.filter((key) => key !== section),
      }
    })
  }
  const setBoardsExpanded = (update: boolean | ((current: boolean) => boolean)) => setExplorerSectionExpanded('boards', update)
  const setItemsExpanded = (update: boolean | ((current: boolean) => boolean)) => setExplorerSectionExpanded('items', update)
  const setDatabasesExpanded = (update: boolean | ((current: boolean) => boolean)) => setExplorerSectionExpanded('databases', update)
  const setProjectUsersExpanded = (update: boolean | ((current: boolean) => boolean)) => setExplorerSectionExpanded('project-users', update)
  const setExpandedBoardFolders = (update: (current: string[]) => string[]) => {
    updateExplorerFolderState((current) => ({ ...current, expandedBoardFolders: update(current.expandedBoardFolders) }))
  }
  const setExpandedItemFolders = (update: (current: string[]) => string[]) => {
    updateExplorerFolderState((current) => ({ ...current, expandedItemFolders: update(current.expandedItemFolders) }))
  }
  const setExpandedExplorerTimelines = (update: (current: string[]) => string[]) => {
    updateExplorerFolderState((current) => ({ ...current, expandedTimelineFolders: update(current.expandedTimelineFolders) }))
  }
  const setExpandedExplorerBpmnProcesses = (update: (current: string[]) => string[]) => {
    updateExplorerFolderState((current) => ({ ...current, expandedBpmnFolders: update(current.expandedBpmnFolders) }))
  }

  useEffect(() => {
    setNavigationOpen(explorerPinned)
    setMobileActionsOpen(false)
    setDraggingExplorerResource(false)
    setExplorerDragPreview(null)
    setExplorerDrawerReceded(false)
    setPendingInsert(null)
    setCanvasFindOpen(false)
    setCanvasFindQuery('')
    contextInsertPointRef.current = null
    setShowMcpSetup(false)
    setShowProjectAIAdmin(false)
    setAiDraftRequest(null)
    setShowSupport(false)
    setShowBpmnImport(false)
    setShowDatabaseCreate(false)
    setDbmlEditorDatabaseId(null)
    setDbmlEditorTableId(null)
    setDbmlEditorView('source')
    setDbmlNeighborhoodTableId(null)
    setModelExplorerRequest(null)
    setBpmnImportCompletion(null)
    setBpmnContentContainerId(null)
    setBpmnContentSource(null)
    setBpmnContentInitialKind('bpmnTask')
    setBpmnContentLaneDraft(null)
    setBpmnLaneRecordReturn(null)
    const crossBoardFocus = crossBoardFocusRef.current
    if (crossBoardFocus?.boardId === boardId) {
      setBpmnControlsProcessId(crossBoardFocus.processId || null)
      setBpmnControlsFocus({ nodeId: crossBoardFocus.nodeId, controlId: crossBoardFocus.controlId })
      window.setTimeout(() => {
        if (crossBoardFocus.nodeId) canvasRef.current?.revealFindTarget({ kind: 'node', nodeId: crossBoardFocus.nodeId })
        crossBoardFocusRef.current = null
      }, 250)
    } else {
      setBpmnControlsProcessId(null)
      setBpmnControlsFocus({})
    }
    setLayersOpen(layersPinned)
  }, [boardId])

  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const query = window.matchMedia('(max-width: 640px)')
    const update = () => setCompactWorkspace(query.matches)
    query.addEventListener('change', update)
    update()
    return () => query.removeEventListener('change', update)
  }, [])

  useEffect(() => {
    if (!compactWorkspace) return
    setNavigationOpen(false)
    setVersionsOpen(false)
  }, [compactWorkspace])

  useEffect(() => {
    if (!navigationOpen) return
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      if (explorerSelection.size) {
        setExplorerSelection(new Set())
        setExplorerSelectionAnchor(null)
        event.stopImmediatePropagation()
      } else setNavigationOpen(false)
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [explorerSelection, navigationOpen])

  useEffect(() => {
    if (!mobileActionsOpen) return
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMobileActionsOpen(false)
    }
    const closeOnOutsidePointer = (event: PointerEvent) => {
      if (event.target instanceof Element && event.target.closest('.workspace-actions-control')) return
      setMobileActionsOpen(false)
    }
    window.addEventListener('keydown', closeOnEscape)
    window.addEventListener('pointerdown', closeOnOutsidePointer)
    return () => {
      window.removeEventListener('keydown', closeOnEscape)
      window.removeEventListener('pointerdown', closeOnOutsidePointer)
    }
  }, [mobileActionsOpen])

  useEffect(() => {
    if (!explorerContextMenu) return
    const close = () => setExplorerContextMenu(null)
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === 'Escape') close() }
    window.addEventListener('pointerdown', close)
    window.addEventListener('resize', close)
    window.addEventListener('scroll', close, true)
    window.addEventListener('keydown', closeOnEscape)
    return () => {
      window.removeEventListener('pointerdown', close)
      window.removeEventListener('resize', close)
      window.removeEventListener('scroll', close, true)
      window.removeEventListener('keydown', closeOnEscape)
    }
  }, [explorerContextMenu])

  useEffect(() => {
    if (!pendingInsert) return
    const cancelPlacement = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setPendingInsert(null)
    }
    window.addEventListener('keydown', cancelPlacement)
    return () => window.removeEventListener('keydown', cancelPlacement)
  }, [pendingInsert])

  useEffect(() => {
    const point = contextInsertPointRef.current
    if (!pendingInsert || !point) return
    contextInsertPointRef.current = null
    placePendingInsertRef.current(point)
  }, [pendingInsert])

  const preferenceTimelineIds = [...new Set((snapshotQuery.data?.nodes || [])
    .filter((node) => node.node_type === 'timeline')
    .map((node) => String(node.payload.timelineId || ''))
    .filter(Boolean))]
  const preferenceTimelineKey = preferenceTimelineIds.map((id) => `${id}:${snapshotQuery.data?.timelines.find((timeline) => timeline.id === id)?.revision || 0}`).join('|')
  useEffect(() => {
    let active = true
    const ids = preferenceTimelineKey ? preferenceTimelineKey.split('|').map((entry) => entry.split(':')[0]) : []
    setTimelineControllerViews(Object.fromEntries(ids.map((id) => [id, DEFAULT_TIMELINE_CONTROLLER_VIEW])))
    void Promise.all(ids.map(async (id) => {
      const preference = await api.getPreferences(id)
      const hierarchyFilter = preference.hierarchy_filter === 'roots'
        ? 'level:1'
        : isTimelineHierarchyFilter(preference.hierarchy_filter) ? preference.hierarchy_filter : 'all'
      const userFilterIds = [...new Set((preference.user_filter_ids || []).filter((value): value is string => typeof value === 'string' && Boolean(value)))]
      const view: TimelineControllerView = {
        hierarchyFilter,
        sharedHierarchyFilter: isTimelineHierarchyFilter(preference.shared_hierarchy_filter) ? preference.shared_hierarchy_filter : 'all',
        expandedBranches: preference.expanded_branches || [],
        tablePreferences: timelineTablePreferences(preference.table_preferences),
        userFilterIds,
        sortMode: ['outline', 'start_asc', 'start_desc'].includes(preference.sort_mode) ? preference.sort_mode as TimelineSortMode : 'outline',
        gridFrequency: preference.grid_frequency || 'auto',
        sharedGridFrequency: preference.shared_grid_frequency || 'auto',
        personalOverrides: preference.personal_overrides
          ? { hierarchy: preference.personal_overrides.hierarchy, grid: preference.personal_overrides.grid, dateRange: preference.personal_overrides.date_range }
          : { hierarchy: false, grid: false, dateRange: false },
        visibleRange: preference.visible_range_start && preference.visible_range_end
          ? { start: preference.visible_range_start, finish: preference.visible_range_end }
          : null,
      }
      return [id, view] as const
    })).then((entries) => {
      if (active) setTimelineControllerViews(Object.fromEntries(entries))
    }).catch(() => undefined)
    return () => { active = false }
  }, [preferenceTimelineKey])

  useEffect(() => {
    if (!store || !snapshotQuery.data) return
    baselineRef.current = clone(store.doc.board)
    baseRevisionRef.current = snapshotQuery.data.board.revision
    if (snapshotQuery.data.access?.board !== 'view') {
      const recovered = restoreUnsavedCanvasChanges(unsavedCanvasKey, store.doc.board)
      if (recovered) {
        applyingRemote.current = true
        try { store.actions.loadBoard(recovered, { preserveSelection: true }) } finally { applyingRemote.current = false }
        store.$status.set('Recovered your unsaved canvas changes. Saving them again.')
      }
    }
  }, [store])

  useEffect(() => {
    if (!store) return
    const session = authSessionRevision()
    let active = true
    void import('./canvas/bpmnElementEdit').then(module => {
      if (!active || authSessionRevision() !== session || bpmnEditOptionsRef.current?.store !== store) return
      const recovery = ensureBpmnRecovery(module.sendPendingBpmnElementEdit)
      void recovery.resume()
    })
    return () => {
      active = false
      if (bpmnEditRecoveryRef.current?.store === store) {
        bpmnEditRecoveryRef.current.dispose()
        bpmnEditRecoveryRef.current = null
      }
    }
  }, [store, unsavedCanvasKey, editingSession])

  useEffect(() => {
    if (!store) return
    let recoveryQueued = false
    let active = true
    const fitIfNeeded = () => {
      const snapshot = store.data.snapshot
      const { nodes, visualSize } = boardCameraFitTargets(store.doc.board, snapshot)
      if (!nodes.length) return
      const viewport = { width: window.innerWidth, height: window.innerHeight }
      const camera = store.$camera.get()
      const floorSpacing = store.$floorSpacing.get()
      if (!needsFirstContentFitRef.current && cameraShowsBoardContent(nodes, snapshot, viewport, camera, floorSpacing, visualSize)) return
      automaticCameraUpdateRef.current = true
      try {
        store.actions.setCamera(cameraForBoardContents(nodes, snapshot, viewport, camera, floorSpacing, visualSize))
        needsFirstContentFitRef.current = false
      } finally {
        automaticCameraUpdateRef.current = false
      }
    }
    const recoverAfterBoardLoad = () => {
      // Realtime reconciliation replaces shared board content while retaining
      // this tab's camera. Treating that replacement like an initial load would
      // immediately auto-fit and undo an intentional wheel zoom.
      if (applyingRemote.current) return
      if (recoveryQueued) return
      recoveryQueued = true
      queueMicrotask(() => {
        recoveryQueued = false
        if (active) fitIfNeeded()
      })
    }
    fitIfNeeded()
    const stopBoardLoads = store.$boardLoadRevision.listen(recoverAfterBoardLoad)
    window.addEventListener('resize', fitIfNeeded)
    return () => {
      active = false
      stopBoardLoads()
      window.removeEventListener('resize', fitIfNeeded)
    }
  }, [store])

  useEffect(() => {
    if (!store) return
    return store.$cameraRevision.listen(() => {
      if (automaticCameraUpdateRef.current || applyingRemote.current) return
      needsFirstContentFitRef.current = false
      saveBoardView(boardViewKey, store.$camera.get())
    })
  }, [store, boardViewKey])

  useEffect(() => {
    if (!store) return
    const session = authSessionRevision()
    const bpmnCanvasRecovery = createBpmnCanvasRecovery(unsavedCanvasKey, projectId, boardId, store.doc.board)
    const saveSession = createCanvasSaveSession(api, store, unsavedCanvasKey, () => baselineRef.current,
      () => { if (saveTimer.current) window.clearTimeout(saveTimer.current) },
      (baseline, current) => bpmnCanvasRecovery.preserve(baseline, current))
    const { api: sessionApi, current: isCurrentSession, own: owned } = saveSession
    let contentPending = false
    let rejectedRevision: number | null = null
    const updateSyncStatus = (status: string) => {
      status = bpmnAwareCanvasStatus(status, bpmnEditRecoveryRef.current?.state())
      syncStatusRef.current = status
      setSyncStatus(status)
    }
    const finishNativePhase = () => {
      const pending = classifyBoardSyncChanges(baselineRef.current!, store.doc.board)
      contentPending = pending.hasContentChanges
      updateSyncStatus(pending.hasContentChanges ? 'unsaved' : 'saved')
      if (!pending.hasContentChanges) clearUnsavedCanvasChanges(unsavedCanvasKey)
      setSaveFailureNotice(null)
      retryDelay.current = 1_000
    }
    const scheduleFlush = (delay: number) => {
      if (!isCurrentSession()) return
      if (saveTimer.current) window.clearTimeout(saveTimer.current)
      saveTimer.current = window.setTimeout(() => {
        saveTimer.current = null
        void flush()
      }, delay)
    }
    const replaceWithAuthoritativeSnapshot = async (capturedBoard: BoardDocument) => {
      const fresh = owned(await sessionApi.snapshot(boardId))
      const authoritativeBoard = preferredBoardFromSnapshot(fresh)
      const board = rebaseBoardChanges(authoritativeBoard, capturedBoard, clone(store.doc.board))
      applyingRemote.current = true
      try {
        store.actions.loadBoard(board, { preserveSelection: true })
        store.actions.loadSnapshot(fresh)
      } finally {
        applyingRemote.current = false
      }
      baselineRef.current = clone(authoritativeBoard)
      baseRevisionRef.current = fresh.board.revision
      queryClient.setQueryData(['board', boardId], fresh)
      canonicalRouteReconcileIds.current.clear()
      retryDelay.current = 1_000
      const pending = classifyBoardSyncChanges(authoritativeBoard, board)
      if (pending.hasAnyChanges) {
        contentPending = pending.hasContentChanges
        localEditAt.current = Date.now()
        updateSyncStatus(pending.cameraOnly ? 'saved' : 'unsaved')
        scheduleFlush(pending.cameraOnly ? 700 : 60)
      } else {
        contentPending = false
        updateSyncStatus('saved')
      }
    }
    const reconcileCanonicalRoutes = async (expectedBoardRevision: number) => {
      const edgeIds = [...canonicalRouteReconcileIds.current]
      if (!edgeIds.length || !baselineRef.current) return
      const fresh = owned(await sessionApi.snapshot(boardId))
      if (fresh.board.revision !== expectedBoardRevision) {
        const conflict = new Error('The board changed before canonical BPMN routes could be reconciled') as Error & { status: number }
        conflict.status = 409
        throw conflict
      }
      const canonicalBoard = preferredBoardFromSnapshot(fresh)
      const liveCanonicalEdges: CanvasEdge[] = []
      for (const edgeId of edgeIds) {
        const canonical = canonicalBoard.edges[edgeId]
        if (!canonical) throw new Error(`Canonical BPMN route edge ${edgeId} is missing from the board snapshot`)
        const baselineEdge = baselineRef.current.edges[edgeId]
        const liveEdge = store.doc.board.edges[edgeId]
        if (baselineEdge && liveEdge && JSON.stringify(liveEdge) === JSON.stringify(baselineEdge)) {
          liveCanonicalEdges.push(canonical)
        }
        baselineRef.current.edges[edgeId] = clone(canonical)
      }
      baselineRef.current.revision = fresh.board.revision
      applyingRemote.current = true
      try {
        store.actions.reconcileCanonicalEdges(liveCanonicalEdges, fresh.board.revision)
        store.actions.loadSnapshot(fresh)
      } finally {
        applyingRemote.current = false
      }
      baseRevisionRef.current = fresh.board.revision
      queryClient.setQueryData(['board', boardId], fresh)
      canonicalRouteReconcileIds.current.clear()
    }
    const reconcileCanonicalNodes = async (nodeIds: string[], capturedBoard: BoardDocument, expectedBoardRevision: number) => {
      if (!nodeIds.length || !baselineRef.current) return
      const fresh = owned(await sessionApi.snapshot(boardId))
      if (fresh.board.revision !== expectedBoardRevision) {
        const conflict = new Error('The board changed before canonical BPMN shapes could be reconciled') as Error & { status: number }
        conflict.status = 409
        throw conflict
      }
      const canonicalBoard = preferredBoardFromSnapshot(fresh)
      const liveCanonicalNodes: CanvasNode[] = []
      for (const nodeId of nodeIds) {
        const canonical = canonicalBoard.nodes[nodeId]
        if (!canonical) throw new Error(`Canonical BPMN node ${nodeId} is missing from the board snapshot`)
        const captured = capturedBoard.nodes[nodeId]
        const live = store.doc.board.nodes[nodeId]
        if (captured && live && JSON.stringify(live) === JSON.stringify(captured)) liveCanonicalNodes.push(canonical)
        baselineRef.current.nodes[nodeId] = clone(canonical)
        capturedBoard.nodes[nodeId] = clone(canonical)
      }
      const liveCanonicalEdges: CanvasEdge[] = []
      for (const [edgeId, canonical] of Object.entries(canonicalBoard.edges)) {
        if (!isBpmnFlow(canonical)) continue
        const baselineEdge = baselineRef.current.edges[edgeId]
        if (baselineEdge && JSON.stringify(baselineEdge) === JSON.stringify(canonical)) continue
        const captured = capturedBoard.edges[edgeId]
        const live = store.doc.board.edges[edgeId]
        if (captured && live && JSON.stringify(live) === JSON.stringify(captured)) {
          liveCanonicalEdges.push(canonical)
        }
        baselineRef.current.edges[edgeId] = clone(canonical)
        capturedBoard.edges[edgeId] = clone(canonical)
      }
      baselineRef.current.revision = fresh.board.revision
      applyingRemote.current = true
      try {
        store.actions.reconcileCanonicalEdges(liveCanonicalEdges, fresh.board.revision)
        store.actions.reconcileCanonicalNodes(liveCanonicalNodes, fresh.board.revision)
        store.actions.loadSnapshot(fresh)
      } finally {
        applyingRemote.current = false
      }
      baseRevisionRef.current = fresh.board.revision
      queryClient.setQueryData(['board', boardId], fresh)
    }
    const sendPendingCanvasRequest = async () => {
      const entry = bpmnCanvasRecovery.pending()
      if (!entry) throw new Error('There is no pending BPMN canvas change to recover.')
      try {
        return owned(await sessionApi.applyBpmnNormativeOperations(entry.projectId, entry.definitionId, entry.request, { draft: true }))
      } catch (error) {
        if (!isCurrentSession()) throw error
        // These responses prove rejection rather than an ambiguous commit.
        // A fresh authority rebase can safely build a new request afterwards.
        if (isTransientNormativeConflict(error)) bpmnCanvasRecovery.complete(baselineRef.current!, store.doc.board)
        throw error
      }
    }
    const reconcilePendingCanvasRequest = async (result: Awaited<ReturnType<typeof sendPendingCanvasRequest>>) => {
      const entry = bpmnCanvasRecovery.pending()!
      const fresh = owned(await sessionApi.snapshot(boardId))
      const authoritativeBoard = preferredBoardFromSnapshot(fresh)
      const board = rebaseRecoveredBpmnCanvas(authoritativeBoard, baselineRef.current!, clone(store.doc.board), entry, result)
      // Persist the resolved request and remaining proposal before exposing
      // the new view. A storage failure leaves the old local intent intact.
      bpmnCanvasRecovery.complete(authoritativeBoard, board)
      baselineRef.current = clone(authoritativeBoard)
      baseRevisionRef.current = fresh.board.revision
      applyingRemote.current = true
      try {
        owned(await store.actions.preserveHistoryDuring(async () => {
          store.actions.reconcileBpmnNodeIdentities(entry.nodes.flatMap(node => authoritativeBoard.nodes[node.id] ? [authoritativeBoard.nodes[node.id]] : []))
          store.actions.loadBoard(board, { preserveSelection: true })
          store.actions.loadSnapshot(fresh)
        }))
      } finally { applyingRemote.current = false }
      baselineRef.current = clone(authoritativeBoard)
      baseRevisionRef.current = fresh.board.revision
      lastProjectSequenceRef.current = Math.max(lastProjectSequenceRef.current, fresh.projectSequence || 0)
      queryClient.setQueryData(['board', boardId], fresh)
      canonicalRouteReconcileIds.current.clear()
      finishNativePhase()
    }
    const reconcileCanonicalDeletion = async (
      nodeIds: string[],
      edgeIds: string[],
      capturedBoard: BoardDocument,
      minimumBoardRevision: number,
    ) => {
      const fresh = owned(await sessionApi.snapshot(boardId))
      if (fresh.board.revision < minimumBoardRevision) {
        const conflict = new Error('The board snapshot predates the BPMN deletion') as Error & { status: number }
        conflict.status = 409
        throw conflict
      }
      const authoritativeBoard = preferredBoardFromSnapshot(fresh)
      if (
        nodeIds.some((nodeId) => Boolean(authoritativeBoard.nodes[nodeId]))
        || edgeIds.some((edgeId) => Boolean(authoritativeBoard.edges[edgeId]))
      ) {
        throw new Error('The BPMN element is still present in the authoritative board snapshot')
      }
      const board = rebaseBoardChanges(authoritativeBoard, capturedBoard, clone(store.doc.board))
      applyingRemote.current = true
      try {
        store.actions.loadBoard(board, { preserveSelection: true })
        store.actions.loadSnapshot(fresh)
      } finally {
        applyingRemote.current = false
      }
      baselineRef.current = clone(authoritativeBoard)
      baseRevisionRef.current = fresh.board.revision
      capturedBoard.revision = fresh.board.revision
      queryClient.setQueryData(['board', boardId], fresh)
      canonicalRouteReconcileIds.current.clear()
    }
    const flush = async () => {
      if (!isCurrentSession()) return
      if (saving.current || itemProjectSaveInProgress.current || !baselineRef.current || rejectedRevision === store.$revision.get()) return
      if (canonicalRouteReconcileIds.current.size) {
        const reconciliationCapture = clone(store.doc.board)
        saving.current = true
        try {
          owned(await reconcileCanonicalRoutes(baseRevisionRef.current))
        } catch (error) {
          if (!isCurrentSession()) return
          const apiError = error as Error & { status?: number }
          if (apiError.status === 409) {
            updateSyncStatus('conflict')
            try {
              owned(await replaceWithAuthoritativeSnapshot(reconciliationCapture))
            } catch {
              if (!isCurrentSession()) return
              updateSyncStatus('offline')
              retryDelay.current = Math.min(30_000, retryDelay.current * 2)
              scheduleFlush(retryDelay.current)
            }
          } else {
            updateSyncStatus('offline')
            retryDelay.current = Math.min(30_000, retryDelay.current * 2)
            scheduleFlush(retryDelay.current)
          }
          return
        } finally {
          if (flushBoardChangesRef.current === retryFlush) saving.current = false
        }
      }
      const sentBoard = clone(store.doc.board)
      const changes = classifyBoardSyncChanges(baselineRef.current, sentBoard)
      if (!changes.hasAnyChanges && !bpmnCanvasRecovery.hasPending()) {
        contentPending = false
        updateSyncStatus('saved')
        return
      }
      saving.current = true
      if (!changes.cameraOnly && syncStatusRef.current !== 'offline') updateSyncStatus('saving')
      let genericBatchesCommitted = 0
      try {
        if (bpmnCanvasRecovery.hasPending()) {
          owned(await reconcilePendingCanvasRequest(owned(await sendPendingCanvasRequest())))
          return
        }
        const { applyCommittedCanvasBatch, canvasOperationsAffectModelObjectCatalogue, commitCanvasOperationBatches } = owned(await import('./canvas/engine/operationBatches'))
        const { buildBpmnRouteMutationRequest, partitionGovernedBpmnOperations } = owned(await import('./canvas/bpmnRouteSync'))
        const { genericOperations, mutationGroups } = partitionGovernedBpmnOperations(
          baselineRef.current,
          sentBoard,
          store.data.snapshot,
          changes.operations,
        )
        const connectionNotice = savedConnectionNotice(baselineRef.current, sentBoard, genericOperations)
        let usedCanonicalReceipt = false
        const transientDeletionConflicts = new Set([
          'stale_board_revision',
          'bpmn_definition_revision_conflict',
          'bpmn_normative_graph_conflict',
        ])
        const removalGroups = mutationGroups.filter((candidate) => candidate.mode === 'remove')
        const createGroups = mutationGroups.filter((candidate) => candidate.mode === 'create')
        for (const group of removalGroups) {
          if (group.operations.every(operation => operation.kind === 'remove_bpmn_element') && group.nodeIds.every(id => { const node=baselineRef.current!.nodes[id]; return node && !node.source_model_object_id && ['bpmnTask','bpmnGateway','bpmnStartEvent','bpmnIntermediateEvent','bpmnEndEvent','bpmnBoundaryEvent','bpmnDataObject','bpmnAnnotation','bpmnSubProcess','bpmnLane'].includes(node.node_type) })) {
            const definition = store.data.snapshot.bpmnDefinitions?.find(item => item.id === group.definitionId)
            const draftGroup = { ...group, expectedDefinitionRevision: definition?.revision ?? group.expectedDefinitionRevision,
              expectedGraphSha256: definition?.normativeAuthority?.graphSha256 ?? group.expectedGraphSha256 }
            bpmnCanvasRecovery.prepare({ projectId: group.projectId, definitionId: group.definitionId, mode: 'remove',
              request: buildBpmnRouteMutationRequest(draftGroup, crypto.randomUUID(), { expectedBoardRevision: baseRevisionRef.current, versionLabel: 'Delete BPMN elements' }),
              nodes: group.nodeIds.map(id => clone(baselineRef.current!.nodes[id])), edges: group.edgeIds.map(id => clone(baselineRef.current!.edges[id])),
            }, baselineRef.current!, store.doc.board)
            const deletion = owned(await sendPendingCanvasRequest())
            if (deletion.requires_validation) {
              applyingRemote.current = true
              try { usedCanonicalReceipt = applyBpmnCanvasReceipt(store, baselineRef.current!, sentBoard, bpmnCanvasRecovery.pending()!, deletion) }
              finally { applyingRemote.current = false }
              if (usedCanonicalReceipt) {
                baseRevisionRef.current = deletion.board_revision
                lastProjectSequenceRef.current = Math.max(lastProjectSequenceRef.current, deletion.project_sequence || 0)
                queryClient.setQueryData(['board', boardId], store.data.snapshot)
                bpmnCanvasRecovery.complete(baselineRef.current!, store.doc.board)
                finishNativePhase()
                return
              }
            }
            owned(await reconcilePendingCanvasRequest(deletion))
            return
          }
          const { readBpmnNormativeAuthority } = owned(await import('./bpmnNormativeAuthority'))
          let removalResult: Awaited<ReturnType<typeof sessionApi.applyBpmnNormativeOperations>> | null = null
          for (let attempt = 0; attempt < 3; attempt += 1) {
            const authority = owned(await readBpmnNormativeAuthority(
              group.projectId,
              group.definitionId,
              group.boardId,
              group.processId,
            ))
            const removalGroup = {
              ...group,
              expectedBoardRevision: authority.board_revision,
              expectedDefinitionRevision: authority.definition_revision,
              expectedGraphSha256: authority.graph_sha256,
            }
            try {
              removalResult = owned(await sessionApi.applyBpmnNormativeOperations(
                removalGroup.projectId,
                removalGroup.definitionId,
                buildBpmnRouteMutationRequest(removalGroup, crypto.randomUUID(), {
                  expectedBoardRevision: authority.board_revision,
                  versionLabel: 'Delete BPMN element',
                }),
              ))
              break
            } catch (error) {
              if (!isCurrentSession()) return
              const apiError = error as Error & { status?: number; body?: { detail?: { code?: string } } }
              const code = String(apiError.body?.detail?.code || '')
              if (attempt === 2 || apiError.status !== 409 || !transientDeletionConflicts.has(code)) throw error
            }
          }
          if (!removalResult) throw new Error('The BPMN deletion did not complete')
          owned(await reconcileCanonicalDeletion(
            group.nodeIds,
            group.edgeIds,
            sentBoard,
            removalResult.board_revision,
          ))
        }
        for (const group of createGroups) {
          const definition = store.data.snapshot.bpmnDefinitions?.find(item => item.id === group.definitionId)
          const createGroup = { ...group, expectedDefinitionRevision: definition?.revision ?? group.expectedDefinitionRevision,
            expectedGraphSha256: definition?.normativeAuthority?.graphSha256 ?? group.expectedGraphSha256 }
          bpmnCanvasRecovery.prepare({ projectId: group.projectId, definitionId: group.definitionId,
            request: buildBpmnRouteMutationRequest(createGroup,crypto.randomUUID(),{ expectedBoardRevision: baseRevisionRef.current, versionLabel: 'Create or restore BPMN elements' }),
            nodes: group.nodeIds.map(id => clone(sentBoard.nodes[id])), edges: group.edgeIds.map(id => clone(sentBoard.edges[id])),
          }, baselineRef.current!, store.doc.board)
          const createResult = owned(await sendPendingCanvasRequest())
          if (createResult.requires_validation) {
            applyingRemote.current = true
            try { usedCanonicalReceipt = applyBpmnCanvasReceipt(store,baselineRef.current!,sentBoard,bpmnCanvasRecovery.pending()!,createResult) }
            finally { applyingRemote.current = false }
            if (usedCanonicalReceipt) {
              baseRevisionRef.current = createResult.board_revision
              lastProjectSequenceRef.current = Math.max(lastProjectSequenceRef.current,createResult.project_sequence || 0)
              queryClient.setQueryData(['board',boardId],store.data.snapshot)
              bpmnCanvasRecovery.complete(baselineRef.current!, store.doc.board)
              finishNativePhase()
              return
            }
          }
          owned(await reconcilePendingCanvasRequest(createResult))
          return // Repartition remaining work against the fresh saved baseline.
        }
        for (const group of mutationGroups.filter((candidate) => candidate.mode === 'route' || candidate.mode === 'rewire')) {
          // A public route intent can lower to many exact graph operations. Keep
          // each request to one edge so even a 20-bendpoint route remains below
          // the server's exact-operation cap, chaining canonical authority after
          // every response.
          for (let routeIndex = 0; routeIndex < group.operations.length; routeIndex += 1) {
            const edgeId = group.edgeIds[routeIndex]
            const operation = group.operations[routeIndex]
            if (operation.kind !== 'set_di_edge_route' && operation.kind !== 'rewire_flow' && operation.kind !== 'edit_flow_label') continue
            const currentDefinition = (store.data.snapshot.bpmnDefinitions || [])
              .find((item) => item.id === group.definitionId)
            const routeGroup = {
              ...group,
              edgeIds: [edgeId],
              operations: [operation],
              expectedDefinitionRevision: currentDefinition?.revision ?? group.expectedDefinitionRevision,
              expectedGraphSha256: currentDefinition?.normativeAuthority?.graphSha256 ?? group.expectedGraphSha256,
            }
            const request = buildBpmnRouteMutationRequest(routeGroup, crypto.randomUUID(), {
              expectedBoardRevision: baseRevisionRef.current,
              versionLabel: operation.kind === 'rewire_flow' ? 'Reattach BPMN connector'
                : operation.kind === 'edit_flow_label' ? 'Edit BPMN connector label' : 'Update BPMN connector route',
            })
            const changes = captureBpmnRecoveryChanges(baselineRef.current!, sentBoard, request)
            if (!changes.length) throw Object.assign(new Error('This BPMN route could not be matched to its local draft. Your edit is kept for review.'), { status: 422 })
            bpmnCanvasRecovery.prepare({ projectId: group.projectId, definitionId: group.definitionId, request, mode: 'change', changes, nodes: [], edges: [] }, baselineRef.current!, store.doc.board)
            const routeResult = owned(await sendPendingCanvasRequest())
            if (mutationGroups.length === 1 && baselineRef.current && routeResult.changed_edges) {
              applyingRemote.current = true
              try { usedCanonicalReceipt = applyBpmnCanvasReceipt(store, baselineRef.current, sentBoard, bpmnCanvasRecovery.pending()!, routeResult) }
              finally { applyingRemote.current = false }
              if (usedCanonicalReceipt) {
                baseRevisionRef.current = routeResult.board_revision
                lastProjectSequenceRef.current = Math.max(lastProjectSequenceRef.current, routeResult.project_sequence || 0)
                queryClient.setQueryData(['board', boardId], store.data.snapshot)
                bpmnCanvasRecovery.complete(baselineRef.current!, store.doc.board)
                continue
              }
            }
            owned(await reconcilePendingCanvasRequest(routeResult))
            return // Repartition any remaining route/formatting intent after recovery.
          }
        }
        for (const group of mutationGroups.filter((candidate) => candidate.mode === 'shape')) {
          const currentDefinition = (store.data.snapshot.bpmnDefinitions || [])
            .find((item) => item.id === group.definitionId)
          const deletedVersionId = group.historyDeletion ? currentDefinition?.validatedVersionId : null
          const clientRequestId = crypto.randomUUID()
          let shapeResult: Awaited<ReturnType<typeof sessionApi.applyBpmnNormativeOperations>> | undefined
          const nativeShape = group.operations.every(operation => ['move_di_shape', 'translate_di_aggregate', 'detach_boundary_event', 'set_di_edge_route'].includes(operation.kind))
          if (nativeShape) {
            const request = buildBpmnRouteMutationRequest({ ...group,
              expectedDefinitionRevision: currentDefinition?.revision ?? group.expectedDefinitionRevision,
              expectedGraphSha256: currentDefinition?.normativeAuthority?.graphSha256 ?? group.expectedGraphSha256,
            }, clientRequestId, { expectedBoardRevision: baseRevisionRef.current, versionLabel: 'Move BPMN element or group' })
            const changes = captureBpmnRecoveryChanges(baselineRef.current!, sentBoard, request)
            if (!changes.length) throw Object.assign(new Error('This BPMN move could not be matched to its local draft. Your edit is kept for review.'), { status: 422 })
            bpmnCanvasRecovery.prepare({ projectId: group.projectId, definitionId: group.definitionId, request, mode: 'change', changes, nodes: [], edges: [] }, baselineRef.current!, store.doc.board)
            shapeResult = owned(await sendPendingCanvasRequest())
          } else {
          const { readBpmnNormativeAuthority } = owned(await import('./bpmnNormativeAuthority'))
          for (let attempt = 0; attempt < 3; attempt++) {
            // Try the exact saved snapshot first. A preflight read cannot
            // prevent races; refresh authority only after a retryable conflict.
            const authority = attempt === 0 ? {
              board_revision: baseRevisionRef.current,
              definition_revision: currentDefinition?.revision ?? group.expectedDefinitionRevision,
              graph_sha256: currentDefinition?.normativeAuthority?.graphSha256 ?? group.expectedGraphSha256,
            } : owned(await readBpmnNormativeAuthority(group.projectId, group.definitionId, group.boardId, group.processId))
            const shapeGroup = { ...group, expectedBoardRevision: authority.board_revision,
              expectedDefinitionRevision: authority.definition_revision, expectedGraphSha256: authority.graph_sha256 }
            try {
          shapeResult = owned(await sessionApi.applyBpmnNormativeOperations(
            shapeGroup.projectId,
            shapeGroup.definitionId,
            buildBpmnRouteMutationRequest(shapeGroup, clientRequestId, {
              expectedBoardRevision: authority.board_revision,
              versionLabel: group.operations.some((operation) => operation.kind === 'delete_lanes')
                ? 'Delete BPMN lane'
                : group.operations.some((operation) => operation.kind === 'delete_pool')
                  ? 'Delete BPMN pool'
                : group.operations.some((operation) => operation.kind === 'detach_boundary_event')
                  ? 'Detach BPMN boundary event'
                  : group.operations.some((operation) => operation.kind === 'translate_di_aggregate')
                    ? 'Move BPMN process'
                  : 'Move BPMN element',
            }),
            { draft: true },
          ))
              break
            } catch (error) {
              if (!isCurrentSession()) return
              if (attempt === 2 || !isTransientNormativeConflict(error)) throw error
            }
          }
          }
          if (!shapeResult) throw new Error('The BPMN shape change did not complete.')
          if (nativeShape && shapeResult.board_revision < Math.max(baseRevisionRef.current, store.doc.board.revision, store.data.snapshot.board.revision)) {
            owned(await reconcilePendingCanvasRequest(shapeResult))
            return
          }
          if (shapeResult.board_revision < Math.max(baseRevisionRef.current, store.doc.board.revision, store.data.snapshot.board.revision)) {
            throw Object.assign(new Error('A newer canvas update arrived before this save reply.'), { status: 409 })
          }
          if (!nativeShape) {
          baseRevisionRef.current = shapeResult.board_revision
          store.doc.board.revision = shapeResult.board_revision
          store.data.snapshot.board.revision = shapeResult.board_revision
          }
          const definition = (store.data.snapshot.bpmnDefinitions || []).find((item) => item.id === group.definitionId)
          if (definition) {
            definition.revision = shapeResult.definition_revision
            if (definition.normativeAuthority) {
              definition.normativeAuthority.graphSha256 = shapeResult.result_graph_sha256
              definition.normativeAuthority.semanticSha256 = shapeResult.semantic_sha256
              definition.normativeAuthority.diagramSha256 = shapeResult.diagram_sha256
            }
          }
          // A single geometry transaction supplies exact changed rows. Other
          // combinations keep the complete snapshot reconciliation path.
          if (nativeShape && mutationGroups.length === 1 && shapeResult.changed_edges) {
            applyingRemote.current = true
            try { usedCanonicalReceipt = applyBpmnCanvasReceipt(store, baselineRef.current!, sentBoard, bpmnCanvasRecovery.pending()!, shapeResult) }
            finally { applyingRemote.current = false }
            if (usedCanonicalReceipt) {
              lastProjectSequenceRef.current = Math.max(lastProjectSequenceRef.current, shapeResult.project_sequence || 0)
              queryClient.setQueryData(['board', boardId], store.data.snapshot)
            }
          }
          if (nativeShape) {
            if (usedCanonicalReceipt) {
              baseRevisionRef.current = shapeResult.board_revision
              bpmnCanvasRecovery.complete(baselineRef.current!, store.doc.board)
            } else {
              owned(await reconcilePendingCanvasRequest(shapeResult))
              return
            }
          } else if (!usedCanonicalReceipt) owned(await reconcileCanonicalNodes(group.nodeIds, sentBoard, shapeResult.board_revision))
          if (group.historyDeletion && deletedVersionId) {
            const { registerLaneDeleteHistory } = owned(await import('./canvas/bpmnDeletionHistory'))
            registerLaneDeleteHistory(store, group, shapeResult, deletedVersionId, queryClient,
              () => baseRevisionRef.current, flushCurrentBoard, reloadCurrentBoard)
          }
        }
        const result = owned(await commitCanvasOperationBatches(
          boardId,
          genericOperations,
          baseRevisionRef.current,
          sessionApi.boardOperations,
          (batch, committed) => {
            genericBatchesCommitted += 1
            baseRevisionRef.current = committed.revision
            store.data.snapshot.board.revision = committed.revision
            applyCommittedCanvasBatch(baselineRef.current, store.doc.board, sentBoard, batch, committed)
          },
        ))
        let committedRevision = result.revision
        if (changes.cameraChanged || changes.nameChanged || changes.layersChanged) {
          const patchedBoard = owned(await sessionApi.patchBoard(boardId, { name: sentBoard.name, camera: sentBoard.camera, layers: sentBoard.layers }))
          committedRevision = patchedBoard.revision
          lastProjectSequenceRef.current = Math.max(lastProjectSequenceRef.current, patchedBoard.projectSequence || 0)
        }
        for (const canonical of result.nodes) {
          if (store.doc.board.nodes[canonical.id]) store.doc.board.nodes[canonical.id].model_object_id = canonical.model_object_id
          if (sentBoard.nodes[canonical.id]) sentBoard.nodes[canonical.id].model_object_id = canonical.model_object_id
        }
        for (const canonical of result.edges) {
          if (store.doc.board.edges[canonical.id]) store.doc.board.edges[canonical.id].model_object_id = canonical.model_object_id
          if (sentBoard.edges[canonical.id]) sentBoard.edges[canonical.id].model_object_id = canonical.model_object_id
        }
        sentBoard.revision = committedRevision
        baselineRef.current = sentBoard
        contentPending = false
        baseRevisionRef.current = committedRevision
        store.doc.board.revision = committedRevision
        store.data.snapshot.board.revision = committedRevision
        if (canvasOperationsAffectModelObjectCatalogue(genericOperations)) {
          owned(await queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] }))
        }
        if (mutationGroups.length) {
          owned(await Promise.all([
            queryClient.invalidateQueries({ queryKey: ['board', boardId], refetchType: usedCanonicalReceipt ? 'none' : 'active' }),
            queryClient.invalidateQueries({ queryKey: ['project-versions', projectId] }),
          ]))
        }
        clearUnsavedCanvasChanges(unsavedCanvasKey)
        lastCanvasRejectionRef.current = null
        setSaveFailureNotice(null)
        if (!changes.cameraOnly) {
          updateSyncStatus('saved')
          if (['The board changed while saving. Your canvas change was kept and is being retried.', 'Recovered your unsaved canvas changes. Saving them again.'].includes(store.$status.get())) {
            store.$status.set('Your canvas change was saved.')
          }
        }
        if (connectionNotice) setConnectionSavedNotice({ id: crypto.randomUUID(), ...connectionNotice })
        retryDelay.current = 1_000
      } catch (error) {
        if (!isCurrentSession()) return
        if (genericBatchesCommitted) {
          try {
            owned(await replaceWithAuthoritativeSnapshot(clone(baselineRef.current!)))
            rejectedRevision = store.$revision.get()
            bpmnCanvasRecovery.preserve(baselineRef.current!, store.doc.board)
            updateSyncStatus('save failed')
            setSaveFailureNotice({
              id: crypto.randomUUID(),
              message: 'Some canvas changes saved. The remaining changes are kept here. Review them and retry saving.',
            })
          } catch {
            if (!isCurrentSession()) return
            updateSyncStatus('offline')
            retryDelay.current = Math.min(30_000, retryDelay.current * 2)
            scheduleFlush(retryDelay.current)
          }
          return
        }
        if (changes.cameraOnly && !bpmnCanvasRecovery.hasPending()) {
          retryDelay.current = Math.min(30_000, retryDelay.current * 2)
          return
        }
        const apiError = error as Error & { status?: number; body?: { detail?: { code?: string } } }
        const bpmnAccessDenied = apiError.status === 403 && String(apiError.body?.detail?.code || '').startsWith('bpmn_control_access_')
        if ((apiError.status === 409 || bpmnAccessDenied) && !bpmnCanvasRecovery.hasPending()) {
          updateSyncStatus('conflict')
          try {
            owned(await replaceWithAuthoritativeSnapshot(apiError.status === 409 && baselineRef.current ? clone(baselineRef.current) : sentBoard))
            if (apiError.status === 409) store.$status.set('The board changed while saving. Your canvas change was kept and is being retried.')
            if (bpmnAccessDenied) void dialogs.alert({
              title: 'BPMN process is restricted',
              message: apiError.body?.detail?.code === 'bpmn_control_access_manage_denied'
                ? 'Only a project owner or administrator can change BPMN control access.'
                : 'You are not an authorised editor for this controlled BPMN process. Your local change was reverted.',
              tone: 'danger',
              confirmLabel: 'Close',
            })
          } catch {
            if (!isCurrentSession()) return
            updateSyncStatus('offline')
            retryDelay.current = Math.min(30_000, retryDelay.current * 2)
            if (canonicalRouteReconcileIds.current.size) scheduleFlush(retryDelay.current)
          }
        } else if (apiError.status != null && apiError.status >= 400 && apiError.status < 500 && ![408, 429].includes(apiError.status)) {
          rejectedRevision = store.$revision.get()
          const retained = baselineRef.current && bpmnCanvasRecovery.preserve(baselineRef.current, store.doc.board)
          updateSyncStatus('save failed')
          const reason = describeCanvasSaveError(apiError)
          lastCanvasRejectionRef.current = reason
          setSaveFailureNotice({
            id: crypto.randomUUID(),
            message: `${reason} Your edits are kept ${retained ? 'in this browser, including after a reload' : 'in this tab'}. You can correct them or retry saving.`,
          })
        } else {
          if (baselineRef.current) bpmnCanvasRecovery.preserve(baselineRef.current, store.doc.board)
          if (bpmnCanvasRecovery.hasPending()) setSaveFailureNotice({ id: crypto.randomUUID(), message: `Your BPMN change is kept ${bpmnCanvasRecovery.persisted() ? 'in this browser, including after a reload' : 'in this tab'}. The original save will be checked when the connection returns.` })
          updateSyncStatus('offline')
          retryDelay.current = Math.min(30_000, retryDelay.current * 2)
          if (canonicalRouteReconcileIds.current.size) scheduleFlush(retryDelay.current)
        }
      } finally {
        if (flushBoardChangesRef.current === retryFlush) saving.current = false
        if (isCurrentSession() && baselineRef.current) {
          const pending = classifyBoardSyncChanges(baselineRef.current, store.doc.board)
          if ((pending.hasAnyChanges || bpmnCanvasRecovery.hasPending()) && rejectedRevision !== store.$revision.get()) {
            contentPending = pending.hasContentChanges
            const delay = syncStatusRef.current === 'offline' ? retryDelay.current : pending.cameraOnly ? 700 : 60
            scheduleFlush(delay)
          }
        }
      }
    }
    const retryFlush = async () => {
      if (saving.current) return
      rejectedRevision = null
      await drainCanvasFlush({ current: isCurrentSession, flush,
        remaining: () => {
          if (!baselineRef.current) return null
          const pending = classifyBoardSyncChanges(baselineRef.current, store.doc.board)
          if (!pending.hasContentChanges && !bpmnCanvasRecovery.hasPending()) return null
          let requestId: string | null = null
          try { requestId = bpmnCanvasRecovery.pending()?.request.client_request_id || null } catch { requestId = 'needs-review' }
          return JSON.stringify({ operations: pending.operations, name: store.doc.board.name, layers: store.doc.board.layers, requestId })
        },
        failed: () => ['offline', 'save failed', 'conflict'].includes(syncStatusRef.current),
        stalled: () => {
          rejectedRevision = store.$revision.get()
          bpmnCanvasRecovery.preserve(baselineRef.current!, store.doc.board)
          updateSyncStatus('save failed')
          lastCanvasRejectionRef.current = 'A canvas change needs attention before it can finish saving.'
          setSaveFailureNotice({ id: crypto.randomUUID(), message: 'This canvas change needs attention before it can finish saving. Your local edits are kept. You can correct them or retry.' })
        },
      })
    }
    flushBoardChangesRef.current = retryFlush
    const unsubscribeRevision = store.$revision.listen(() => {
      if (!isCurrentSession() || applyingRemote.current || !baselineRef.current) return
      bpmnCanvasRecovery.observe(store.doc.board)
      const changes = classifyBoardSyncChanges(baselineRef.current, store.doc.board)
      if (!changes.hasAnyChanges) return
      contentPending = changes.hasContentChanges
      localEditAt.current = Date.now()
      if (!changes.cameraOnly && syncStatusRef.current !== 'offline') updateSyncStatus('unsaved')
      scheduleFlush(changes.cameraOnly ? 700 : 60)
    })
    const unsubscribeCamera = store.$cameraRevision.listen(() => {
      if (applyingRemote.current || !baselineRef.current) return
      if (automaticCameraUpdateRef.current) {
        // Recovery is local presentation state, not a shared-board edit.
        baselineRef.current.camera = clone(store.doc.board.camera)
        return
      }
      const cameraChanged = JSON.stringify(baselineRef.current.camera) !== JSON.stringify(store.doc.board.camera)
      if (!cameraChanged) return
      localEditAt.current = Date.now()
      scheduleFlush(contentPending ? 60 : 700)
    })
    // The initial auto-fit effect runs during the same effect flush as this
    // subscription setup. If it updates the camera just before the listener is
    // attached, preserve that change instead of carrying it into the next
    // unrelated content mutation.
    if (baselineRef.current) {
      const pending = classifyBoardSyncChanges(baselineRef.current, store.doc.board)
      if (pending.hasAnyChanges || bpmnCanvasRecovery.hasPending()) {
        if (pending.cameraOnly && !bpmnCanvasRecovery.hasPending()) {
          // Initial fit-to-contents is local presentation setup, not a user
          // collaboration edit. Absorb it so simultaneous viewers do not race
          // camera-only writes or carry the fit into their first content save.
          baselineRef.current.camera = clone(store.doc.board.camera)
        } else {
          contentPending = pending.hasContentChanges
          scheduleFlush(60)
        }
      }
    }
    return () => {
      saveSession.dispose()
      unsubscribeRevision()
      unsubscribeCamera()
      if (flushBoardChangesRef.current === retryFlush) {
        flushBoardChangesRef.current = null
        saving.current = false
      }
      if (saveTimer.current) window.clearTimeout(saveTimer.current)
    }
  }, [store, boardId])

  useEffect(() => {
    if (!snapshotQuery.data) return
    lastProjectSequenceRef.current = Math.max(lastProjectSequenceRef.current, snapshotQuery.data.projectSequence || 0)
    let disposed = false
    let socket: WebSocket | null = null
    let reconnectTimer: number | null = null
    let remoteTimer: number | null = null
    let mcpTimer: number | null = null
    let reconnectAttempt = 0
    let credentialRefreshAttempted = false
    let pendingRemoteSequence = 0
    const remoteRefreshState = (): RemoteBoardRefreshState => ({
      localEditAt: localEditAt.current,
      localDataEditAt: localDataEditAt.current,
      pendingDataMutations: pendingDataMutations.current,
      saving: saving.current,
      syncStatus: syncStatusRef.current,
    })
    const reconcileRemote = () => {
      if (remoteTimer) window.clearTimeout(remoteTimer)
      const lastLocalEdit = Math.max(localEditAt.current, localDataEditAt.current)
      const quietFor = Date.now() - lastLocalEdit
      if (pendingDataMutations.current > 0 || saving.current || syncStatusRef.current !== 'saved' || quietFor < 500) {
        remoteTimer = window.setTimeout(reconcileRemote, Math.max(120, 500 - quietFor))
        return
      }
      const refreshStarted = remoteRefreshState()
      void queryClient.fetchQuery({ queryKey: ['board', boardId], queryFn: () => api.snapshot(boardId), staleTime: 0 }).then((fresh) => {
        if (disposed || !store) return
        if (!remoteBoardRefreshCanApply(refreshStarted, remoteRefreshState())) {
          reconcileRemote()
          return
        }
        const board = preserveLocalBoardCamera(preferredBoardFromSnapshot(fresh), store.$camera.get())
        applyingRemote.current = true
        store.actions.loadBoard(board, { preserveSelection: true })
        baselineRef.current = clone(board)
        baseRevisionRef.current = fresh.board.revision
        store.actions.loadSnapshot(fresh)
        applyingRemote.current = false
        lastProjectSequenceRef.current = Math.max(lastProjectSequenceRef.current, fresh.projectSequence || pendingRemoteSequence)
        pendingRemoteSequence = 0
      })
    }
    const invalidateProjectQueries = () => {
      void queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] })
      void queryClient.invalidateQueries({ queryKey: ['model-object-folders', projectId] })
      void queryClient.invalidateQueries({ queryKey: ['board-folders', projectId] })
      void queryClient.invalidateQueries({ queryKey: ['boards', projectId] })
      void queryClient.invalidateQueries({ queryKey: ['project-users', projectId] })
      void queryClient.invalidateQueries({ queryKey: ['database-instances', projectId] })
    }
    const handleMessage = (message: MessageEvent) => {
      let event: { type: string; source?: string; actorId?: string; entityType?: string; entityId?: string; timelineId?: string; projectSequence?: number; cursorSharingAllowed?: boolean; users?: ProjectPresenceUser[]; boardId?: string; userId?: string; displayName?: string; x?: number; y?: number; layerIndex?: number; hidden?: boolean }
      try { event = JSON.parse(String(message.data)) }
      catch { return }
      if (!event || typeof event.type !== 'string') return
      if (event.source === 'mcp' || event.type.startsWith('mcp.')) {
        setMcpActivityAt(Date.now())
        setDocumentRealtimeRevision((revision) => revision + 1)
        if (mcpTimer) window.clearTimeout(mcpTimer)
        mcpTimer = window.setTimeout(() => setMcpActivityAt(0), 8_000)
      }
      if (event.type.startsWith('document.')) setDocumentRealtimeRevision((revision) => revision + 1)
      if (event.type === 'project.presence.changed') {
        if (Array.isArray(event.users)) setPresenceUsers(event.users)
        return
      }
      if (event.type === 'project.cursor.moved' && event.userId && event.boardId) {
        remoteCursorStore.update((current) => {
          const others = current.filter((cursor) => cursor.userId !== event.userId)
          if (event.hidden || event.boardId !== boardId || !Number.isFinite(event.x) || !Number.isFinite(event.y)) return others
          return [...others, {
            userId: event.userId!, displayName: event.displayName || 'Collaborator', boardId: event.boardId!,
            x: event.x!, y: event.y!, layerIndex: Number.isInteger(event.layerIndex) ? event.layerIndex! : 0,
            observedAt: new Date().toISOString(),
          }]
        })
        return
      }
      if (event.type === 'connection.ready' || event.type === 'pong') {
        collaborationPreferenceRef.current.serverAllowed = Boolean(event.cursorSharingAllowed)
        if ((event.projectSequence || 0) > lastProjectSequenceRef.current) {
          pendingRemoteSequence = Math.max(pendingRemoteSequence, event.projectSequence || 0)
          invalidateProjectQueries()
          reconcileRemote()
        }
        if (event.type === 'connection.ready') void queryClient.invalidateQueries({ queryKey: ['project-preferences', projectId, currentUser.id] })
        return
      }
      if (event.type === 'timeline.visible_range.reset' && event.timelineId) {
        setTimelineControllerViews((current) => {
          const view = current[event.timelineId!]
          return view ? { ...current, [event.timelineId!]: { ...view, visibleRange: null } } : current
        })
      }
      if (event.type === 'entity.deleted' && event.entityType === 'board' && event.entityId === boardId) {
        void api.boards(projectId).then((boards) => boards[0] ? onBoardChange(boards[0].id) : onBack())
        return
      }
      // The server broadcasts before the originating HTTP request completes, so
      // in-flight state identifies this tab's own echo. Actor and elapsed-time
      // heuristics can discard a different tab's valid edit when both tabs belong
      // to the same user.
      const isLikelyLocalEcho = event.actorId === currentUser.id
        && (saving.current || pendingDataMutations.current > 0)
      if (isLikelyLocalEcho) {
        lastProjectSequenceRef.current = Math.max(lastProjectSequenceRef.current, event.projectSequence || 0)
        return
      }
      if (event.projectSequence && event.projectSequence <= lastProjectSequenceRef.current) return
      pendingRemoteSequence = Math.max(pendingRemoteSequence, event.projectSequence || 0)
      if (event.type === 'project.node_colour_defaults.changed') {
        // Only appearance changed, so the board does not need reloading.
        void queryClient.invalidateQueries({ queryKey: ['project-preferences', projectId, currentUser.id] })
        lastProjectSequenceRef.current = Math.max(lastProjectSequenceRef.current, event.projectSequence || 0)
        return
      }
      if (event.type === 'project.collaboration.settings.changed') {
        void queryClient.invalidateQueries({ queryKey: ['project-preferences', projectId, currentUser.id] })
        remoteCursorStore.clear()
      }
      if (event.type.startsWith('project.version.')) {
        void queryClient.invalidateQueries({ queryKey: ['project-versions', projectId] })
        void queryClient.invalidateQueries({ queryKey: ['project-version', projectId] })
        void queryClient.invalidateQueries({ queryKey: ['project-version-reviews', projectId] })
        void queryClient.invalidateQueries({ queryKey: ['project-governance-readiness', projectId] })
        if (event.type === 'project.version.released' || event.type === 'project.version.release_withdrawn') return
      }
      invalidateProjectQueries()
      reconcileRemote()
    }
    const send = (payload: object) => {
      if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(payload))
    }
    const connect = () => {
      if (disposed || socket?.readyState === WebSocket.OPEN || socket?.readyState === WebSocket.CONNECTING) return
      const currentToken = getAccessToken()
      if (!currentToken) return
      const socketConfig = collaborationSocketConfig(projectId, currentToken, location)
      setRealtimeStatus(reconnectAttempt ? 'recovering' : 'connecting')
      const createdSocket = new WebSocket(socketConfig.url, socketConfig.protocols)
      socket = createdSocket
      collaborationSocketRef.current = createdSocket
      createdSocket.onopen = () => {
        reconnectAttempt = 0
        credentialRefreshAttempted = false
        setRealtimeStatus('live')
        send({ type: 'presence.view', boardId })
        send({ type: 'presence.activity', boardId })
      }
      createdSocket.onmessage = handleMessage
      createdSocket.onerror = () => createdSocket.close()
      createdSocket.onclose = () => {
        if (collaborationSocketRef.current === createdSocket) collaborationSocketRef.current = null
        if (socket === createdSocket) socket = null
        collaborationPreferenceRef.current.serverAllowed = false
        remoteCursorStore.clear()
        if (disposed) return
        setRealtimeStatus('recovering')
        const scheduleReconnect = () => {
          reconnectAttempt += 1
          reconnectTimer = window.setTimeout(connect, Math.min(10_000, 750 * 2 ** Math.min(reconnectAttempt, 4)))
        }
        if (!credentialRefreshAttempted) {
          credentialRefreshAttempted = true
          void api.refresh().then((refreshed) => {
            if (disposed) return
            setAccessToken(refreshed.access_token)
            scheduleReconnect()
          }).catch((error: unknown) => {
            if (!disposed && (error as { status?: number }).status !== 401) scheduleReconnect()
          })
          return
        }
        scheduleReconnect()
      }
    }
    let lastActivityAt = 0
    const reportActivity = () => {
      if (Date.now() - lastActivityAt < 10_000) return
      lastActivityAt = Date.now()
      send({ type: 'presence.activity', boardId })
    }
    const handleOnline = () => connect()
    const handleVisibility = () => {
      if (document.visibilityState === 'visible') {
        connect()
        send({ type: 'presence.view', boardId })
        reportActivity()
      }
    }
    window.addEventListener('online', handleOnline)
    window.addEventListener('focus', reportActivity)
    window.addEventListener('pointerdown', reportActivity, { capture: true })
    window.addEventListener('keydown', reportActivity, { capture: true })
    document.addEventListener('visibilitychange', handleVisibility)
    connect()
    const ping = window.setInterval(() => send({ type: 'ping' }), 25_000)
    return () => {
      disposed = true
      window.clearInterval(ping)
      if (reconnectTimer) window.clearTimeout(reconnectTimer)
      if (remoteTimer) window.clearTimeout(remoteTimer)
      if (mcpTimer) window.clearTimeout(mcpTimer)
      window.removeEventListener('online', handleOnline)
      window.removeEventListener('focus', reportActivity)
      window.removeEventListener('pointerdown', reportActivity, { capture: true })
      window.removeEventListener('keydown', reportActivity, { capture: true })
      document.removeEventListener('visibilitychange', handleVisibility)
      collaborationSocketRef.current = null
      socket?.close()
    }
  }, [projectId, boardId, store, currentUser.id, remoteCursorStore])

  const sendLiveCursor = (point: { x: number; y: number; layerIndex: number } | null) => {
    const socket = collaborationSocketRef.current
    if (!socket || socket.readyState !== WebSocket.OPEN) return
    if (point === null) {
      socket.send(JSON.stringify({ type: 'project.cursor.hide', boardId }))
      return
    }
    const preference = collaborationPreferenceRef.current
    if (!preference.projectEnabled || !preference.userEnabled || !preference.serverAllowed) return
    const now = performance.now()
    if (now - lastCursorSentAtRef.current < 125) return
    lastCursorSentAtRef.current = now
    socket.send(JSON.stringify({ type: 'project.cursor.move', boardId, ...point }))
  }

  const reportLiveCursor = (point: { x: number; y: number; layerIndex: number } | null) => {
    lastCanvasInteractionAtRef.current = Date.now()
    sendLiveCursor(point)
  }

  const updateCursorSharing = async (enabled: boolean) => {
    if (!enabled) sendLiveCursor(null)
    const preferences = await api.updateUserCollaboration(projectId, enabled)
    queryClient.setQueryData(['project-preferences', projectId, currentUser.id], preferences)
    collaborationPreferenceRef.current.userEnabled = preferences.user_collaboration.share_cursor
    collaborationPreferenceRef.current.serverAllowed = preferences.project_collaboration.live_cursors_enabled && preferences.user_collaboration.share_cursor
  }

  const modelObjects = useMemo(() => mergeModelObjectPages(
    modelObjectsQuery.data,
    folderedModelObjectsQuery.data,
    definitionModelObjectsQuery.data,
    linkedRoleModelObjectsQuery.data,
    ...expandedFolderContents,
  ).filter((item) => isModelExplorerItem(item) && item.metadata_values.internalCombinedView !== true), [
    modelObjectsQuery.data,
    folderedModelObjectsQuery.data,
    definitionModelObjectsQuery.data,
    linkedRoleModelObjectsQuery.data,
    expandedFolderContents,
  ])
  const modelObjectFolders = modelObjectFoldersQuery.data || []
  const definitionSources = definitionSourcesQuery.data || []
  const activeDefinitionSources = definitionSources.filter((source) => source.state === 'active')
  const explorerModelObjects = useMemo(() => activeDefinitionSources.length
    ? modelObjects
    : modelObjects.filter((item) => !item.metadata_values.definition_projection), [activeDefinitionSources.length, modelObjects])
  const explorerItems = useMemo(() => organizeExplorerItems(explorerModelObjects, modelObjectFoldersQuery.data || []), [explorerModelObjects, modelObjectFoldersQuery.data])

  if (snapshotQuery.isLoading || !snapshotQuery.data || !store) return <div className="loading-screen">Loading board…</div>
  if (snapshotQuery.error) return <div className="error-screen">Could not load this board. <button onClick={() => void snapshotQuery.refetch()}>Retry</button></div>

  const snapshot = store.data.snapshot
  const timelineNodes = Object.values(store.doc.board.nodes).filter((node) => node.node_type === 'timeline' && !node.hidden && !isCanvasLayerHidden(store.doc.board, node.layer_index))
  const combinedTimelineNodes = Object.values(store.doc.board.nodes).filter((node) => node.node_type === 'combinedTimelineView' && !node.hidden && !isCanvasLayerHidden(store.doc.board, node.layer_index))
  const controllerView = (timelineId: string) => timelineControllerViews[timelineId] || DEFAULT_TIMELINE_CONTROLLER_VIEW
  const projectUsers = projectUsersQuery.data || []
  const projectUserIds = new Set(projectUsers.map((user) => user.user_id))
  const timelineViewState = (() => {
    const visibleTasksByTimeline = new Map<string, Map<string, TimelineTask>>()
    const contextTaskIds = new Set<string>()
    for (const node of timelineNodes) {
      const id = String(node.payload.timelineId || '')
      if (!id) continue
      const view = controllerView(id)
      const timelineSchedules = snapshot.timelineTasks.filter((item) => item.timeline_id === id)
      const laneIds = snapshot.lanes.filter((lane) => lane.timeline_id === id).sort((a, b) => a.sort_order - b.sort_order).map((lane) => lane.id)
      const selectedForTimeline = snapshot.timelineTasks.some((item) => item.id === selectedTimelineTask && item.timeline_id === id) ? selectedTimelineTask : null
      const activeUserFilterIds = view.userFilterIds.filter((userId) => projectUserIds.has(userId))
      const resolved = resolveTimelineView(timelineSchedules, laneIds, view.hierarchyFilter, new Set(view.expandedBranches), selectedForTimeline, snapshot.assignments, activeUserFilterIds, view.sortMode)
      resolved.contextRowIds.forEach((taskId) => contextTaskIds.add(taskId))
      visibleTasksByTimeline.set(id, new Map(resolved.schedules.map((item) => [item.id, item])))
    }
    return {
      contextTaskIds,
      snapshot: {
        ...snapshot,
        timelines: snapshot.timelines.map((timeline) => {
          const view = controllerView(timeline.id)
          const schedules = snapshot.timelineTasks.filter((item) => item.timeline_id === timeline.id)
          const milestoneIds = new Set(snapshot.tasks.filter((task) => task.is_milestone).map((task) => task.id))
          const rangedTimeline = view.visibleRange ? {
            ...timeline,
            range_start: view.visibleRange.start,
            range_end: view.visibleRange.finish,
            display_config: { ...timeline.display_config, rangeMode: 'fixed' as const },
          } : timeline
          const range = resolveRange(rangedTimeline, schedules, milestoneIds)
          const frequency = view.gridFrequency === 'auto'
            ? automaticTimelineGridFrequency(range.start, range.finish)
            : view.gridFrequency
          return {
            ...rangedTimeline,
            range_start: range.start,
            range_end: range.finish,
            display_config: { ...rangedTimeline.display_config, rangeMode: 'fixed' as const, gridFrequency: frequency },
          }
        }),
        timelineTasks: snapshot.timelineTasks.flatMap((item) => {
          const visibleTasks = visibleTasksByTimeline.get(item.timeline_id)
          if (!visibleTasks) return [item]
          const visible = visibleTasks.get(item.id)
          return visible ? [visible] : []
        }),
        timelineDependencies: snapshot.timelineDependencies.filter((dependency) => !visibleTasksByTimeline.has(dependency.timeline_id) || (visibleTasksByTimeline.get(dependency.timeline_id)!.has(dependency.predecessor_id) && visibleTasksByTimeline.get(dependency.timeline_id)!.has(dependency.successor_id))),
      },
    }
  })()
  const timelineViewSnapshot = timelineViewState.snapshot
  const timelineOutlineCodes = new Map(timelineNodes.flatMap((node) => {
    const id = String(node.payload.timelineId || '')
    return buildWbsRows(
      snapshot.timelineTasks.filter((item) => item.timeline_id === id),
      snapshot.lanes.filter((lane) => lane.timeline_id === id).sort((left, right) => left.sort_order - right.sort_order).map((lane) => lane.id),
    ).map((row) => [row.id, row.code] as const)
  }))
  const timelineBranchStates = Object.fromEntries(timelineNodes.flatMap((node) => {
    const id = String(node.payload.timelineId || '')
    const view = controllerView(id)
    if (view.userFilterIds.some((userId) => projectUserIds.has(userId))) return []
    const rows = buildWbsRows(
      snapshot.timelineTasks.filter((item) => item.timeline_id === id),
      snapshot.lanes.filter((lane) => lane.timeline_id === id).sort((a, b) => a.sort_order - b.sort_order).map((lane) => lane.id),
    )
    const parentIds = new Set(rows.filter((row) => row.parentId).map((row) => row.parentId!))
    return rows.filter((row) => parentIds.has(row.id) && canToggleWbsBranch(row.depth, view.hierarchyFilter))
      .map((row) => [row.id, view.expandedBranches.includes(row.id)] as const)
  }))
  const boardFolders = boardFoldersQuery.data || []
  const compareFoldersByPurpose = <T extends { id: string; name: string; sort_order: number }>(left: T, right: T) => left.sort_order - right.sort_order || compareExplorerEntries(left, right)
  const folderableModelObjects = modelObjects
  const knownFolderIds = new Set(modelObjectFolders.map((folder) => folder.id))
  const definitionLibraryEnabled = activeDefinitionSources.length > 0
  const catalogueRoleBindingRequired = activeDefinitionSources.some((source) => source.role_binding_policy === 'catalogue_required')
  const timelineModelObjects = explorerItems.timelines.map((group) => group.timeline)
  const timelineGroupsById = new Map(explorerItems.timelines.map((group) => [group.timeline.id, group]))
  const defaultTimelines = explorerItems.timelines.filter(({ timeline }) => !timeline.folder_id || !knownFolderIds.has(timeline.folder_id))
  const bpmnProcessGroupsById = new Map(explorerItems.bpmnProcesses.map((group) => [group.process.id, group]))
  const bpmnProcessFolderById = new Map(explorerItems.bpmnProcesses.map((group) => [group.process.id, group.process.folder_id]))
  const defaultBpmnProcesses = explorerItems.bpmnProcesses.filter(({ process }) => !process.folder_id || !knownFolderIds.has(process.folder_id))
  const builtinBpmnFolder: ModelObjectFolder = { id: 'bpmn-processes', project_id: projectId, name: 'BPMN Processes', parent_folder_id: null, sort_order: 0, created_at: '', updated_at: '' }
  const dbmlDatabaseModelObjects = explorerItems.databases.map((group) => group.database)
  const defaultDatabases = explorerItems.databases.filter(({ database }) => !database.folder_id || !knownFolderIds.has(database.folder_id))
  const databaseGroupsById = new Map(explorerItems.databases.map((group) => [group.database.id, group]))
  const databaseFolderById = new Map(explorerItems.databases.map((group) => [group.database.id, group.database.folder_id]))
  const folderLockedObjectIds = folderLockedModelObjectIds(explorerItems)
  const rolesFolder = modelObjectFolders.find((folder) => folder.name === 'Roles' && !folder.parent_folder_id)
  const sharedDataFolder = modelObjectFolders.find((folder) => folder.name === 'Shared data' && !folder.parent_folder_id)
  const databaseInstances = databaseInstancesQuery.data || []
  const itemModelObjects = modelObjects
  const normalizedExplorerSearchQuery = explorerSearchQuery.trim().toLocaleLowerCase()
  const searchableModelObjects = (allModelObjectsLoaded
    ? filterModelObjects(modelObjects, normalizedExplorerSearchQuery)
    : modelObjectSearchQuery.data || []
  ).filter((item) => isModelExplorerItem(item) && item.metadata_values.internalCombinedView !== true)
  const explorerSearchLoading = Boolean(normalizedExplorerSearchQuery) && (
    (!allModelObjectsLoaded && (modelObjectSearchQuery.isFetching || debouncedExplorerSearchQuery !== explorerSearchQuery.trim()))
    || databaseInstancesQuery.isFetching
    || Object.values(instanceTables).some((state) => state.loading)
  )
  const unfiledModelObjects = explorerItems.unfiled
  const definitionProjection = (item: ModelObject): DefinitionProjection | null => {
    const value = item.metadata_values.definition_projection
    return value && typeof value === 'object' ? value as DefinitionProjection : null
  }
  const definitionSections = [
    { key: 'catalogue_item' as const, label: 'Service Catalogue', items: explorerItems.definitions.catalogue_item },
  ]
  const roleDefinitionSections = [
    { key: 'business_role' as const, label: 'Business Roles', items: explorerItems.definitions.business_role },
    { key: 'application_role' as const, label: 'Application Roles', items: explorerItems.definitions.application_role },
  ]
  const refreshDefinitionSourceData = () => Promise.all([
    queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] }),
    queryClient.invalidateQueries({ queryKey: ['definition-model-objects', projectId] }),
    queryClient.invalidateQueries({ queryKey: ['definition-sources', projectId] }),
    queryClient.invalidateQueries({ queryKey: ['definition-placement-statuses', projectId] }),
  ])
  const runDefinitionSourceSync = async (source: DefinitionSource): Promise<boolean | null> => {
    if (syncingDefinitionSourceIdsRef.current.has(source.id)) return null
    syncingDefinitionSourceIdsRef.current.add(source.id)
    setSyncingDefinitionSourceIds(new Set(syncingDefinitionSourceIdsRef.current))
    try {
      await api.syncDefinitionSource(projectId, source.id)
      return true
    } catch {
      return false
    } finally {
      syncingDefinitionSourceIdsRef.current.delete(source.id)
      setSyncingDefinitionSourceIds(new Set(syncingDefinitionSourceIdsRef.current))
    }
  }
  const syncDefinitionSourceNow = async (source: DefinitionSource) => {
    const succeeded = await runDefinitionSourceSync(source)
    if (succeeded === null) return
    await refreshDefinitionSourceData()
    store.$status.set(succeeded ? `${source.name} synchronised` : `${source.name} could not be verified; existing definitions were retained`)
  }
  const syncDefinitionsNow = async () => {
    if (!activeDefinitionSources.length || syncingDefinitionSourceIdsRef.current.size) return
    const results = await Promise.all(activeDefinitionSources.map((source) => runDefinitionSourceSync(source)))
    await refreshDefinitionSourceData()
    const failures = results.filter((result) => result === false)
    store.$status.set(failures.length
      ? `Definitions retained; ${failures.length} ${failures.length === 1 ? 'source could' : 'sources could'} not be verified`
      : 'Definitions synchronised')
  }
  const connectDefinitionLibrary = async (values: import('./ProjectSettingsDialog').DefinitionLibraryConnectionValues, retiredSourceId?: string) => {
    const { name, ...connection } = values
    const source = retiredSourceId
      ? await definitionSourceApi.activate(projectId, retiredSourceId, connection)
      : await definitionSourceApi.create(projectId, { name, ...connection })
    queryClient.setQueryData<DefinitionSource[]>(['definition-sources', projectId], (current = []) => [
      ...current.filter((item) => item.id !== source.id), source,
    ])
    const succeeded = await runDefinitionSourceSync(source)
    store.$status.set(succeeded ? `${source.name} synchronised` : `${source.name} connected; the first snapshot could not be verified`)
    await refreshDefinitionSourceData()
  }
  const disconnectDefinitionLibrary = async (source: DefinitionSource) => {
    const retired = await definitionSourceApi.retire(projectId, source.id)
    queryClient.setQueryData<DefinitionSource[]>(['definition-sources', projectId], (current = []) => current.map((item) => item.id === retired.id ? retired : item))
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] }),
      queryClient.invalidateQueries({ queryKey: ['definition-model-objects', projectId] }),
      queryClient.invalidateQueries({ queryKey: ['definition-placement-statuses', projectId] }),
    ])
    store.$status.set('Definition library disconnected; linked nodes retained')
  }
  const currentProjectUser = projectUsers.find((item) => item.user_id === currentUser.id)
  const canManageProjectUsers = currentProjectUser?.role === 'owner' || currentProjectUser?.role === 'administrator'
  const canAssignProjectUsers = canManageProjectUsers || currentProjectUser?.role === 'editor'
  const canManageItemFolders = canAssignProjectUsers
  const canSaveProjectVersion = canAssignProjectUsers
  const projectColourPresets = normalizeProjectColourPresets(panePreferencesQuery.data?.colour_presets)

  const addProjectColourPreset = async (colour: string) => {
    if (!canAssignProjectUsers || projectColourPresets.some((preset) => preset.colour === colour.toLowerCase())) return
    const name = (await dialogs.prompt({
      title: 'Add project colour preset', message: 'Give this shared project colour a recognizable name.',
      label: 'Preset name', value: colour.toUpperCase(), confirmLabel: 'Add preset',
    }))?.trim()
    if (!name) return
    const next = [...projectColourPresets, { id: crypto.randomUUID(), name, colour: colour.toLowerCase() }]
    const preferences = await api.updateProjectColourPresets(projectId, next)
    queryClient.setQueryData(['project-preferences', projectId, currentUser.id], preferences)
  }

  const saveProjectNodeColourDefaults = async (defaults: NodeColourDefaults) => {
    const preferences = await api.updateProjectNodeColourDefaults(projectId, defaults)
    queryClient.setQueryData(['project-preferences', projectId, currentUser.id], preferences)
  }

  const explorerResourceKey = (target: ExplorerContextTarget) => target.kind === 'projectUser'
    ? `projectUser:${target.value.user_id}`
    : target.kind === 'databaseTable'
      ? `databaseTable:${target.value.instance.id}:${target.value.table.qualified_name}`
      : `${target.kind}:${target.value.id}`
  const explorerResource = (target: ExplorerContextTarget): ExplorerResource => ({
    ...target,
    key: explorerResourceKey(target),
    label: target.kind === 'projectUser' ? target.value.display_name
      : target.kind === 'databaseTable' ? target.value.table.qualified_name
        : target.value.name,
  })
  const logicalItemResources: ExplorerResource[] = []
  const appendItem = (item: ModelObject) => {
    logicalItemResources.push(explorerResource({ kind: 'item', value: item }))
    bpmnProcessGroupsById.get(item.id)?.elements.forEach((element) => logicalItemResources.push(explorerResource({ kind: 'item', value: element })))
  }
  for (const group of explorerItems.timelines) {
    appendItem(group.timeline)
    group.activities.forEach(appendItem)
  }
  defaultBpmnProcesses.forEach(({ process }) => appendItem(process))
  const appendFolderResources = (parentId: string | null) => {
    for (const folder of modelObjectFolders.filter((candidate) => candidate.parent_folder_id === parentId || (parentId === null && candidate.parent_folder_id && !knownFolderIds.has(candidate.parent_folder_id)))) {
      appendFolderResources(folder.id)
      folderableModelObjects.filter((item) => item.folder_id === folder.id).forEach(appendItem)
    }
  }
  appendFolderResources(null)
  unfiledModelObjects.forEach(appendItem)
  for (const group of explorerItems.databases) {
    appendItem(group.database)
    for (const entry of group.groups) {
      appendItem(entry.group)
      entry.tables.forEach(appendItem)
    }
    group.tables.filter((table) => !table.dbml_table_group_model_object_id).forEach(appendItem)
  }
  const logicalDatabaseRuntimeResources = databaseInstances.flatMap((instance) => [
    explorerResource({ kind: 'databaseInstance', value: instance }),
    ...(instanceTables[instance.id]?.tables || []).map((table) => explorerResource({ kind: 'databaseTable', value: { instance, table } })),
  ])
  const logicalExplorerResources = [
    ...(boardsQuery.data || []).map((value) => explorerResource({ kind: 'board', value })),
    ...boardFolders.map((value) => explorerResource({ kind: 'boardFolder', value })),
    ...modelObjectFolders.map((value) => explorerResource({ kind: 'itemFolder', value })),
    ...logicalItemResources,
    ...logicalDatabaseRuntimeResources,
    ...projectUsers.map((value) => explorerResource({ kind: 'projectUser', value })),
  ]
    .filter((resource, index, resources) => resources.findIndex((candidate) => candidate.key === resource.key) === index)
  const explorerResourcesByKey = new Map(logicalExplorerResources.map((resource) => [resource.key, resource]))
  const logicalExplorerOrder = logicalExplorerResources.map((resource) => resource.key)
  const orderedSelectedExplorerKeys = orderedExplorerSelection(explorerSelection, logicalExplorerOrder)
  const selectedExplorerResources = orderedSelectedExplorerKeys.map((key) => explorerResourcesByKey.get(key)).filter((resource): resource is ExplorerResource => Boolean(resource))
  const multipleExplorerResourcesSelected = selectedExplorerResources.length > 1

  const guardCanvasDbmlEdit = async (databaseId: string) => {
    if (!canAssignProjectUsers) return false
    if (dirtyDbmlEditorDatabaseId !== databaseId) return true
    openDbmlEditor(databaseId)
    await dialogs.alert({
      title: 'Apply or discard the open DBML draft first',
      message: 'This canvas action also edits DBML source. Resolve the unapplied editor changes first so neither edit is overwritten.',
      confirmLabel: 'Open editor',
      tone: 'info',
    })
    return false
  }

  const applyCanvasDbmlContent = async (databaseId: string, content: string, notice: string, groupRenames: Record<string, string> = {}, tablePositions: Record<string, { x: number; y: number }> = {}) => {
    const database = store.doc.board.nodes[databaseId]
    if (!database || database.node_type !== 'dbmlDatabase') throw new Error('The DBML database is no longer available.')
    const schema = await parseDbml(content)
    const graph = buildDbmlCanvasGraph({ board: store.doc.board, database, schema, content, groupRenames, tablePositions })
    store.actions.replaceDbmlGraph(databaseId, graph.databasePatch, graph.nodes, graph.edges)
    setDbmlCanvasNotice(notice)
    window.setTimeout(() => setDbmlCanvasNotice((current) => current === notice ? '' : current), 6000)
  }

  const openCanvasDbmlGroupDialog = async (databaseId: string, groupNode?: CanvasNode, initialTables: CanvasNode[] = []) => {
    if (!await guardCanvasDbmlEdit(databaseId)) return
    const database = store.doc.board.nodes[databaseId]
    if (!database) return
    try {
      const content = String(database.payload.dbmlAppliedContent || database.payload.dbmlContent || '')
      const schema = await parseDbml(content)
      const qualifiedName = String(groupNode?.payload.dbmlQualifiedName || '')
      const initialTableNames = initialTables.map((table) => String(table.payload.dbmlQualifiedName)).filter(Boolean)
      const sourceTabs = parseDbmlTabs(content).tabs
      const activeTab = activeDbmlSourceTab?.databaseId === databaseId ? sourceTabs.find((tab) => tab.id === activeDbmlSourceTab.tabId) : undefined
      const selectedTableNames = new Set(initialTableNames)
      const bestSelectedTab = sourceTabs.map((tab, index) => ({
        tab,
        index,
        matches: schema.tables.filter((table) => selectedTableNames.has(table.qualifiedName) && table.sourceRange && table.sourceRange.start >= tab.sourceStart && table.sourceRange.start <= tab.sourceEnd).length,
      })).sort((left, right) => right.matches - left.matches || left.index - right.index)[0]?.tab
      const insertionTab = activeTab || bestSelectedTab
      setCanvasDbmlGroupDialog({
        databaseId,
        schema,
        group: schema.tableGroups.find((group) => group.qualifiedName === qualifiedName),
        initialTableNames,
        insertionOffset: insertionTab?.sourceEnd ?? content.length,
        insertionTabId: insertionTab?.id,
      })
    } catch (reason) {
      await dialogs.alert({ title: 'Table group could not be opened', message: (reason as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const removeCanvasDbmlTableFromGroup = async (table: CanvasNode) => {
    const database = dbmlDatabaseForNode(store.doc.board, table)
    if (!database || !await guardCanvasDbmlEdit(database.id)) return
    try {
      const content = String(database.payload.dbmlAppliedContent || database.payload.dbmlContent || '')
      const schema = await parseDbml(content)
      const next = setDbmlTableGroup(content, schema, String(table.payload.dbmlQualifiedName), '')
      await applyCanvasDbmlContent(database.id, next, `${table.label.text || 'Table'} removed from its DBML group.`)
    } catch (reason) {
      await dialogs.alert({ title: 'Table was not moved', message: (reason as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const moveCanvasDbmlTableToGroup = async (table: CanvasNode, target: CanvasNode, position?: { x: number; y: number }) => {
    const database = dbmlDatabaseForNode(store.doc.board, table)
    if (!database || !await guardCanvasDbmlEdit(database.id)) return
    try {
      const content = String(database.payload.dbmlAppliedContent || database.payload.dbmlContent || '')
      const schema = await parseDbml(content)
      const tableName = String(table.payload.dbmlQualifiedName)
      const targetGroup = target.node_type === 'dbmlTableGroup' ? String(target.payload.dbmlQualifiedName) : ''
      const next = setDbmlTableGroup(content, schema, tableName, targetGroup)
      let nextPosition = position
      if (nextPosition && target.node_type === 'dbmlTableGroup') nextPosition = {
        x: Math.max(target.x + DBML_TABLE_GROUP_PADDING, Math.min(nextPosition.x, target.x + target.width - table.width - DBML_TABLE_GROUP_PADDING)),
        y: Math.max(target.y + DBML_TABLE_GROUP_HEADER_HEIGHT + DBML_TABLE_GROUP_PADDING, Math.min(nextPosition.y, target.y + target.height - table.height - DBML_TABLE_GROUP_PADDING)),
      }
      if (nextPosition && target.node_type === 'dbmlDatabase') nextPosition = {
        x: Math.max(database.x + DBML_DATABASE_PADDING, Math.min(nextPosition.x, database.x + database.width - table.width - DBML_DATABASE_PADDING)),
        y: Math.max(database.y + DBML_DATABASE_HEADER_HEIGHT + DBML_DATABASE_PADDING, nextPosition.y),
      }
      await applyCanvasDbmlContent(database.id, next, targetGroup ? `${table.label.text || 'Table'} moved to ${target.label.text || 'the table group'}.` : `${table.label.text || 'Table'} removed from its DBML group.`, {}, nextPosition ? { [tableName]: nextPosition } : {})
    } catch (reason) {
      await dialogs.alert({ title: 'Table was not moved', message: (reason as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const dissolveCanvasDbmlGroup = async (groupNode: CanvasNode) => {
    const database = dbmlDatabaseForNode(store.doc.board, groupNode)
    if (!database || !await guardCanvasDbmlEdit(database.id)) return
    const confirmed = await dialogs.confirm({
      title: `Dissolve ${groupNode.label.text || 'this table group'}?`,
      message: 'The TableGroup definition will be removed from DBML. Its tables and relationships will stay in the schema.',
      confirmLabel: 'Dissolve group', cancelLabel: 'Keep group', tone: 'danger',
    })
    if (!confirmed) return
    try {
      const content = String(database.payload.dbmlAppliedContent || database.payload.dbmlContent || '')
      const schema = await parseDbml(content)
      const group = schema.tableGroups.find((candidate) => candidate.qualifiedName === String(groupNode.payload.dbmlQualifiedName))
      if (!group) throw new Error('The TableGroup definition could not be found.')
      await applyCanvasDbmlContent(database.id, dissolveDbmlTableGroup(content, group), `${group.name} dissolved.`)
    } catch (reason) {
      await dialogs.alert({ title: 'Group was not dissolved', message: (reason as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const toggleCanvasDbmlGroup = (group: CanvasNode) => {
    setCollapsedDbmlGroupIds((current) => {
      const next = new Set(current)
      if (next.has(group.id)) next.delete(group.id)
      else next.add(group.id)
      localStorage.setItem(collapsedDbmlGroupsKey, JSON.stringify([...next]))
      return next
    })
  }

  const loadInstanceTables = async (instance: DatabaseInstance, force = false) => {
    if (!force && instanceTables[instance.id] && !instanceTables[instance.id].error) return
    setInstanceTables((current) => ({ ...current, [instance.id]: { loading: true, tables: current[instance.id]?.tables || [], error: '' } }))
    try {
      const result = await api.databaseInstanceTables(projectId, instance.id)
      setInstanceTables((current) => ({ ...current, [instance.id]: { loading: false, tables: result.tables, error: '' } }))
      await queryClient.invalidateQueries({ queryKey: ['database-instances', projectId] })
    } catch (error) {
      setInstanceTables((current) => ({ ...current, [instance.id]: { loading: false, tables: [], error: (error as Error).message } }))
    }
  }

  const updateRoleTableMappings = async (instance: DatabaseInstance, mappings: DatabaseRoleTableMapping[]) => {
    const updated = await api.patchDatabaseInstance(projectId, instance.id, { role_table_mappings: mappings })
    queryClient.setQueryData<DatabaseInstance[]>(['database-instances', projectId], (current = []) => current.map((candidate) => candidate.id === updated.id ? updated : candidate))
    return updated
  }

  const removeDatabaseInstance = async (instance: DatabaseInstance) => {
    const approved = await dialogs.confirm({
      title: `Remove ${instance.name}?`,
      message: 'The saved connection will be removed. Existing linked Items and canvas objects will be preserved and marked as unable to verify.',
      tone: 'danger',
      confirmLabel: 'Remove instance',
      cancelLabel: 'Keep instance',
    })
    if (!approved) return
    try {
      await api.deleteDatabaseInstance(projectId, instance.id)
      setInstanceTables((current) => Object.fromEntries(Object.entries(current).filter(([key]) => key !== instance.id)))
      await queryClient.invalidateQueries({ queryKey: ['database-instances', projectId] })
    } catch (error) {
      await dialogs.alert({ title: 'Instance was not removed', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const refreshModelCatalogue = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] }),
      queryClient.invalidateQueries({ queryKey: ['model-object-folders', projectId] }),
    ])
  }

  const duplicateCanvasModelObjects = async (ids: string[]) => {
    beginDataMutation()
    try {
      const duplicates = await Promise.all(ids.map((id) => api.duplicateModelObject(projectId, id)))
      queryClient.setQueryData<ModelObject[]>(['model-objects', projectId], (current = []) => [
        ...current,
        ...duplicates.filter((duplicate) => !current.some((item) => item.id === duplicate.id)),
      ])
      return Object.fromEntries(ids.map((id, index) => [id, {
        id: duplicates[index].id,
        name: duplicates[index].name,
      }]))
    } finally {
      finishDataMutation()
    }
  }

  const selectExplorerRow = (event: Pick<ReactMouseEvent, 'ctrlKey' | 'metaKey' | 'shiftKey'>, target: ExplorerContextTarget) => {
    const key = explorerResourceKey(target)
    const visibleOrder = [...document.querySelectorAll<HTMLElement>('#workspace-navigation-drawer [data-resource-key]')]
      .map((element) => element.dataset.resourceKey || '')
      .filter((candidate, index, order) => candidate && order.indexOf(candidate) === index)
    const next = updateExplorerSelection(
      { selected: explorerSelection, anchor: explorerSelectionAnchor },
      key,
      visibleOrder.length ? visibleOrder : logicalExplorerOrder,
      { toggle: event.ctrlKey || event.metaKey, range: event.shiftKey },
    )
    setExplorerSelection(next.selected)
    setExplorerSelectionAnchor(next.anchor)
  }

  const openExplorerContextMenu = (event: ReactMouseEvent, target: ExplorerContextTarget) => {
    event.preventDefault()
    event.stopPropagation()
    const key = explorerResourceKey(target)
    if (!explorerSelection.has(key)) {
      setExplorerSelection(new Set([key]))
      setExplorerSelectionAnchor(key)
    }
    setExplorerContextMenu({
      ...target,
      x: event.clientX,
      y: event.clientY,
    })
  }

  const openExplorerSectionContextMenu = (event: ReactMouseEvent, target: ExplorerSectionContextTarget) => {
    event.preventDefault()
    event.stopPropagation()
    setExplorerContextMenu({ ...target, x: event.clientX, y: event.clientY })
  }

  const placeExplorerContextMenu = (menu: HTMLDivElement | null) => {
    if (!menu || !explorerContextMenu) return
    const margin = 8
    const maximumLeft = Math.max(margin, window.innerWidth - menu.offsetWidth - margin)
    const maximumTop = Math.max(margin, window.innerHeight - menu.offsetHeight - margin)
    menu.style.left = `${Math.max(margin, Math.min(explorerContextMenu.x, maximumLeft))}px`
    menu.style.top = `${Math.max(margin, Math.min(explorerContextMenu.y, maximumTop))}px`
  }

  const flushCurrentBoard = async () => {
    while (saving.current) await new Promise((resolve) => window.setTimeout(resolve, 20))
    await flushBoardChangesRef.current?.()
    while (saving.current) await new Promise((resolve) => window.setTimeout(resolve, 20))
    if (['offline', 'save failed', 'conflict'].includes(syncStatusRef.current)
        || baselineRef.current && classifyBoardSyncChanges(baselineRef.current, store.doc.board).hasContentChanges) {
      const error = new Error('Your pending canvas changes are kept. Finish saving or correct them before continuing with this item.')
      if (syncStatusRef.current !== 'offline') Object.assign(error, { status: 409, body: { detail: { code: 'bpmn_pending_canvas_changes' } } })
      throw error
    }
  }

  const reloadCurrentBoard = async (current?: () => boolean) => {
    const fresh = await api.snapshot(boardId)
    if (current && !current()) throw new Error('This board was closed before its refresh completed.')
    const authoritative = preferredBoardFromSnapshot(fresh)
    const board = preserveLocalBoardCamera(authoritative, store.$camera.get())
    applyingRemote.current = true
    try {
      store.actions.loadBoard(board, { preserveSelection: true })
      store.actions.loadSnapshot(fresh)
    } finally { applyingRemote.current = false }
    baselineRef.current = clone(authoritative)
    baseRevisionRef.current = fresh.board.revision
    queryClient.setQueryData(['board', boardId], fresh)
  }

  const refreshAfterDbmlMutation = async () => {
    await reloadCurrentBoard()
    await queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] })
  }

  const viewResourceDetails = async (target: ExplorerContextTarget) => {
    if (target.kind === 'databaseInstance' || target.kind === 'databaseTable' || target.kind === 'boardFolder' || target.kind === 'itemFolder') return
    try {
      const details = target.kind === 'board'
        ? await api.boardDetails(target.value.id)
        : target.kind === 'item'
          ? await api.modelObjectDetails(projectId, target.value.id)
          : await api.projectUserDetails(projectId, target.value.user_id)
      const usage = details.usage_count === 1 ? '1 use' : `${details.usage_count} uses`
      const message = target.kind === 'board'
        ? `Name: “${details.name}”. This board contains ${usage} across the project.`
        : `Name: “${details.name}”. Used ${usage} across the project.`
      await dialogs.alert({ title: 'View details', message, tone: 'info', confirmLabel: 'Close' })
    } catch (error) {
      await dialogs.alert({ title: 'Details could not be loaded', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const editBoard = async (board: BoardSummary) => {
    const name = (await dialogs.prompt({ title: 'Edit board', label: 'Board name', value: board.name, confirmLabel: 'Save changes' }))?.trim()
    if (!name || name === board.name) return
    try {
      if (board.id === boardId) await flushCurrentBoard()
      await api.patchBoard(board.id, { name })
      await queryClient.invalidateQueries({ queryKey: ['boards', projectId] })
      if (board.id === boardId) await reloadCurrentBoard()
    } catch (error) {
      await dialogs.alert({ title: 'Board was not updated', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const createProjectBoard = async () => {
    const name = (await dialogs.prompt({ title: 'Create board', message: 'Add another canvas to this project.', label: 'Board name', value: 'New board', confirmLabel: 'Create board' }))?.trim()
    if (!name) return
    try {
      const board = await api.createBoard({ project_id: projectId, name })
      await queryClient.invalidateQueries({ queryKey: ['boards', projectId] })
      onBoardChange(board.id)
    } catch (error) {
      await dialogs.alert({ title: 'Board was not created', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const createBoardFolder = async () => {
    const name = (await dialogs.prompt({
      title: 'New board folder', message: 'Create a folder to organise related boards.', label: 'Folder name',
      value: 'New folder', confirmLabel: 'Create folder',
    }))?.trim()
    if (!name) return
    try {
      const folder = await api.createBoardFolder(projectId, { name })
      setExpandedBoardFolders((current) => current.includes(folder.id) ? current : [...current, folder.id])
      setBoardsExpanded(true)
      await queryClient.invalidateQueries({ queryKey: ['board-folders', projectId] })
    } catch (error) {
      const message = (error as Error).message === 'folder_name_exists' ? 'A folder with that name already exists.' : (error as Error).message
      await dialogs.alert({ title: 'Folder was not created', message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const updateBoardFolder = async (folder: BoardFolder, value: ModelObjectFolderEditValue) => {
    await api.patchBoardFolder(projectId, folder.id, { name: value.name, parent_folder_id: value.parentFolderId })
    const parentFolderId = value.parentFolderId
    if (parentFolderId) {
      setExpandedBoardFolders((current) => current.includes(parentFolderId) ? current : [...current, parentFolderId])
    }
    await queryClient.invalidateQueries({ queryKey: ['board-folders', projectId] })
  }

  const deleteBoardFolder = async (folder: BoardFolder) => {
    const subtreeIds = new Set<string>([folder.id])
    let previousSize = 0
    while (subtreeIds.size !== previousSize) {
      previousSize = subtreeIds.size
      boardFolders.forEach((candidate) => { if (candidate.parent_folder_id && subtreeIds.has(candidate.parent_folder_id)) subtreeIds.add(candidate.id) })
    }
    const boardsInTree = (boardsQuery.data || []).filter((board) => board.folder_id && subtreeIds.has(board.folder_id))
    const choice = await dialogs.choose({
      title: `Delete “${folder.name}”?`,
      message: `This folder contains ${boardsInTree.length} ${boardsInTree.length === 1 ? 'board' : 'boards'} and ${subtreeIds.size - 1} nested ${subtreeIds.size === 2 ? 'folder' : 'folders'}.`,
      tone: 'danger', cancelLabel: 'Keep folder',
      choices: [
        { value: 'folder-only', label: 'Delete folder only', description: 'Keeps its boards and nested folders, moving them up one level.' },
        { value: 'recursive', label: 'Delete folder and contents', tone: 'danger', description: 'Deletes every board and nested folder in this folder.' },
      ],
    })
    if (!choice) return
    try {
      if (choice === 'recursive' && boardsInTree.some((board) => board.id === boardId)) await flushCurrentBoard()
      await api.deleteBoardFolder(projectId, folder.id, choice === 'recursive')
      setExpandedBoardFolders((current) => current.filter((id) => choice === 'recursive' ? !subtreeIds.has(id) : id !== folder.id))
      setExplorerSelection((current) => new Set([...current].filter((key) => {
        if (key === `boardFolder:${folder.id}`) return false
        return choice !== 'recursive' || (!([...subtreeIds].some((id) => key === `boardFolder:${id}`)) && !boardsInTree.some((board) => key === `board:${board.id}`))
      })))
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['board-folders', projectId] }),
        queryClient.invalidateQueries({ queryKey: ['boards', projectId] }),
      ])
      if (choice === 'recursive' && boardsInTree.some((board) => board.id === boardId)) {
        const result = await boardsQuery.refetch()
        const next = result.data?.find((board) => board.id !== boardId)
        next ? onBoardChange(next.id) : onBack()
      }
    } catch (error) {
      await dialogs.alert({ title: 'Folder was not deleted', message: folderDeleteErrorMessage(error), tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const duplicateBoard = async (board: BoardSummary) => {
    try {
      if (board.id === boardId) await flushCurrentBoard()
      const { duplicateBoardWithChoices } = await import('./boardDuplication')
      const duplicate = await duplicateBoardWithChoices(dialogs, board)
      if (!duplicate) return
      await queryClient.invalidateQueries({ queryKey: ['boards', projectId] })
      onBoardChange(duplicate.id)
    } catch (error) {
      await dialogs.alert({ title: 'Board was not duplicated', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const deleteBoard = async (board: BoardSummary) => {
    const confirmed = await dialogs.confirm({
      title: `Delete “${board.name}”?`,
      message: 'The board and its canvas contents will no longer be available to project users.',
      tone: 'danger', confirmLabel: 'Delete board', cancelLabel: 'Keep board',
    })
    if (!confirmed) return
    try {
      if (board.id === boardId) await flushCurrentBoard()
      await api.deleteBoard(board.id)
      const result = await boardsQuery.refetch()
      if (board.id === boardId) {
        const next = result.data?.find((candidate) => candidate.id !== board.id)
        next ? onBoardChange(next.id) : onBack()
      }
    } catch (error) {
      await dialogs.alert({ title: 'Board was not deleted', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const editModelObject = async (item: ModelObject) => {
    if (item.object_type === 'item' || item.object_type === 'role') {
      setEditingCanvasNodeId(null)
      setEditingModelObject(item)
      setShowItemCreate(false)
      return
    }
    const name = (await dialogs.prompt({
      title: 'Edit item', message: 'The new name will be applied to every use of this item across the project.',
      label: 'Item name', value: item.name, confirmLabel: 'Save changes',
    }))?.trim()
    if (!name || name === item.name) return
    try {
      await flushCurrentBoard()
      await api.renameModelObject(projectId, item.id, name)
      await refreshModelCatalogue()
      await reloadCurrentBoard()
    } catch (error) {
      const message = (error as Error).message === 'item_name_exists' ? 'Another project item already uses that name.' : (error as Error).message
      await dialogs.alert({ title: 'Item was not updated', message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const openCanvasModelObjectEditor = async (modelObjectId: string, nodeId?: string) => {
    const node = nodeId ? store.doc.board.nodes[nodeId] : undefined
    const requestedName = node?.label.text?.trim() || 'Project item'
    try {
      const catalogue = queryClient.getQueryData<ModelObject[]>(['model-objects', projectId])
      let item = catalogue?.find((candidate) => candidate.id === modelObjectId)
      if (!item) {
        item = await queryClient.fetchQuery<ModelObject>({
          queryKey: ['model-object', projectId, modelObjectId],
          queryFn: () => api.modelObject(projectId, modelObjectId),
          staleTime: 30_000,
        })
      }
      if (nodeId) {
        if (!node || node.model_object_id !== modelObjectId) {
          setModelObjectDetails({
            item: null,
            requestedName,
            unavailableMessage: 'This canvas placement is no longer available. Reload the board and try again.',
          })
          return
        }
      }
      if (catalogue) {
        queryClient.setQueryData<ModelObject[]>(['model-objects', projectId], catalogue.map((candidate) => (
          candidate.id === item.id ? item : candidate
        )))
      }
      if (usesItemEditor(item.object_type)) {
        setEditingCanvasNodeId(nodeId || null)
        setEditingModelObject(item)
        setShowItemCreate(false)
        return
      }
      setModelObjectDetails({ item, requestedName: item.name })
    } catch {
      setModelObjectDetails({
        item: null,
        requestedName,
        unavailableMessage: 'This project item could not be loaded. It may have been removed or you may no longer have access. Reload the board or ask the project owner to check the item.',
      })
    }
  }

  const deleteModelObject = async (item: ModelObject) => {
    let usageCount: number | null = null
    try { usageCount = (await api.modelObjectDetails(projectId, item.id)).usage_count } catch { /* The delete request will report an authoritative error. */ }
    const usageMessage = usageCount === null ? '' : ` It is currently used ${usageCount} ${usageCount === 1 ? 'time' : 'times'} across the project.`
    const confirmed = await dialogs.confirm({
      title: `Delete “${item.name}”?`,
      message: `This removes the item and all of its project-wide uses.${usageMessage}`,
      tone: 'danger', confirmLabel: 'Delete item', cancelLabel: 'Keep item',
    })
    if (!confirmed) return
    try {
      await flushCurrentBoard()
      await api.deleteModelObject(projectId, item.id)
      await refreshModelCatalogue()
      await reloadCurrentBoard()
    } catch (error) {
      await dialogs.alert({ title: 'Item was not deleted', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const editProjectUser = async (projectUser: ProjectUser) => {
    if (!projectUser.id || projectUser.role === 'owner') return
    const result = await dialogs.form({
      title: projectUser.needs_email ? 'Complete project user' : 'Edit project user',
      message: projectUser.needs_email ? `${projectUser.display_name} was created from an imported assignment and needs an email address.` : `${projectUser.display_name} · ${projectUser.email}`,
      confirmLabel: projectUser.needs_email ? 'Send claim invitation' : 'Save changes',
      fields: [
        ...(projectUser.needs_email ? [{ name: 'email', label: 'Email address', type: 'email' as const, value: '', placeholder: 'person@example.com', required: true }] : []),
        { name: 'role', label: 'Project role', type: 'select', value: projectUser.role, options: [
          { value: 'viewer', label: 'Viewer' }, { value: 'editor', label: 'Editor' }, { value: 'administrator', label: 'Administrator' },
        ] },
      ],
    })
    if (!result || (!projectUser.needs_email && result.role === projectUser.role)) return
    try {
      await flushCurrentBoard()
      const role = result.role as 'viewer' | 'editor' | 'administrator'
      if (projectUser.needs_email) {
        await api.claimPendingProjectUser(projectId, projectUser.id, { email: result.email.trim().toLowerCase(), role })
        await dialogs.alert({ title: 'Claim invitation sent', message: 'The project user will be linked to the invited account only after the recipient signs in and accepts.', tone: 'info', confirmLabel: 'Close' })
      } else {
        await api.patchProjectUser(projectId, projectUser.id, { role })
      }
      await queryClient.invalidateQueries({ queryKey: ['project-users', projectId] })
      await reloadCurrentBoard()
    } catch (error) {
      const message = (error as Error).message === 'membership_exists' ? 'That account is already a project user.' : (error as Error).message
      await dialogs.alert({ title: 'Project user was not updated', message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const deleteProjectUser = async (projectUser: ProjectUser) => {
    if (!projectUser.id || projectUser.role === 'owner') return
    let usageCount: number | null = null
    try { usageCount = (await api.projectUserDetails(projectId, projectUser.user_id)).usage_count } catch { /* The delete request will report an authoritative error. */ }
    const usageMessage = usageCount === null ? '' : ` Their ${usageCount} project ${usageCount === 1 ? 'use' : 'uses'} will also be removed.`
    const confirmed = await dialogs.confirm({
      title: `Remove ${projectUser.display_name}?`,
      message: `This removes their project access.${usageMessage}`,
      tone: 'danger', confirmLabel: 'Remove user', cancelLabel: 'Keep user',
    })
    if (!confirmed) return
    try {
      await flushCurrentBoard()
      await api.deleteProjectUser(projectId, projectUser.id)
      await queryClient.invalidateQueries({ queryKey: ['project-users', projectId] })
      await reloadCurrentBoard()
    } catch (error) {
      await dialogs.alert({ title: 'Project user was not removed', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  // Edits still waiting to save never block a version; return why they are
  // missing (empty string when no reason is known), or null when none are.
  const pendingCanvasEditsReason = () => {
    if (!baselineRef.current || !classifyBoardSyncChanges(baselineRef.current, store.doc.board).hasAnyChanges) return null
    if (lastCanvasRejectionRef.current) return lastCanvasRejectionRef.current
    return syncStatusRef.current === 'offline' ? 'Costruct could not reach the server and will keep retrying.' : ''
  }

  const saveProjectVersion = async () => {
    if (!canSaveProjectVersion || versionSaving) return
    setVersionSaving(true)
    setVersionSaveNotice('')
    try {
      while (pendingDataMutations.current > 0) {
        const activeMutations = [...dataMutationChains.current.values()]
        if (activeMutations.length) await Promise.allSettled(activeMutations)
        else await new Promise((resolve) => window.setTimeout(resolve, 20))
      }
      while (syncStatusRef.current === 'saving') await new Promise((resolve) => window.setTimeout(resolve, 20))
      while (saving.current) await new Promise((resolve) => window.setTimeout(resolve, 20))
      await flushBoardChangesRef.current?.()
      while (saving.current) await new Promise((resolve) => window.setTimeout(resolve, 20))
      const unsavedReason = pendingCanvasEditsReason()
      const version = await api.saveProjectVersion(projectId)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['project-versions', projectId] }),
        queryClient.invalidateQueries({ queryKey: ['project-governance-readiness', projectId] }),
      ])
      setVersionSaveNotice(`Saved V${version.sequence}`)
      window.setTimeout(() => setVersionSaveNotice(''), 2200)
      if (unsavedReason !== null) {
        await dialogs.alert({ title: `Version V${version.sequence} saved with a note`, message: unsavedCanvasVersionMessage(unsavedReason), tone: 'info', confirmLabel: 'Close' })
      }
    } catch (error) {
      await dialogs.alert({ title: 'Version was not saved', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      setVersionSaving(false)
    }
  }

  const createExportVersion = async () => {
    while (pendingDataMutations.current > 0) {
      const activeMutations = [...dataMutationChains.current.values()]
      if (activeMutations.length) await Promise.allSettled(activeMutations)
      else await new Promise((resolve) => window.setTimeout(resolve, 20))
    }
    while (syncStatusRef.current === 'saving' || saving.current) await new Promise((resolve) => window.setTimeout(resolve, 20))
    // Unlike flushCurrentBoard, pending edits do not stop the version; it explains them instead.
    await flushBoardChangesRef.current?.()
    while (saving.current) await new Promise((resolve) => window.setTimeout(resolve, 20))
    const unsavedReason = pendingCanvasEditsReason()
    const version = await api.saveProjectVersion(projectId)
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['project-versions', projectId] }),
      queryClient.invalidateQueries({ queryKey: ['project-governance-readiness', projectId] }),
    ])
    setVersionSaveNotice(`Saved V${version.sequence}`)
    window.setTimeout(() => setVersionSaveNotice(''), 2200)
    if (unsavedReason !== null) {
      void dialogs.alert({ title: `Version V${version.sequence} saved with a note`, message: unsavedCanvasVersionMessage(unsavedReason), tone: 'info', confirmLabel: 'Close' })
    }
    return `V${version.sequence}`
  }

  const addProjectUser = async () => {
    const result = await dialogs.form({
      title: 'Invite project user',
      message: 'Send a secure, seven-day project invitation by email.',
      confirmLabel: 'Send invitation',
      fields: [
        { name: 'email', label: 'Email address', type: 'email', placeholder: 'person@example.com', required: true },
        { name: 'role', label: 'Project role', type: 'select', value: 'viewer', options: [
          { value: 'viewer', label: 'Viewer' }, { value: 'editor', label: 'Editor' }, { value: 'administrator', label: 'Administrator' },
        ] },
      ],
    })
    if (!result) return
    try {
      const invitation = await api.inviteProjectUser(projectId, { email: result.email.trim().toLowerCase(), role: result.role as 'viewer' | 'editor' | 'administrator' })
      setProjectUsersExpanded(true)
      await dialogs.alert({ title: 'Invitation sent', message: `${invitation.email} can accept ${invitation.role} access for the next seven days.`, confirmLabel: 'Done' })
    } catch (error) {
      const code = (error as Error).message
      const message = code === 'membership_exists' ? 'That person is already a project user.' : code
      await dialogs.alert({ title: 'Invitation was not sent', message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const beginModelObjectPlacement = (item: ModelObject) => {
    const projection = item.metadata_values.definition_projection as { available_for_new_placement?: boolean } | undefined
    if (projection?.available_for_new_placement === false) {
      store.$status.set('This source item is unavailable for new use. Existing nodes remain readable.')
      return
    }
    if (item.object_type === 'bpmnContainer') {
      setBpmnPlacementChoice({ item })
      store.actions.setTool('select')
      return
    }
    setPendingInsert({ kind: 'modelObjectReference', text: item.name, modelObject: item })
    store.actions.setTool('select')
    if (!explorerPinned) setNavigationOpen(false)
  }

  const warnIfMixedVisibility = (modelObjectIds: string[] = [], targetBoardIds: string[] = []) => {
    if (panePreferencesQuery.data?.user_access_warnings?.mixed_visibility_dismissed) return
    void api.previewMixedVisibility(projectId, {
      board_id: boardId,
      model_object_ids: modelObjectIds,
      target_board_ids: targetBoardIds,
    }).then((result) => {
      if (result.warning) {
        setDismissMixedVisibilityWarning(false)
        setMixedVisibilityWarning({ affectedUserCount: result.affected_user_count })
      }
    }).catch(() => undefined)
  }

  const placeModelObjectInstance = (item: ModelObject, point: { x: number; y: number }) => {
    warnIfMixedVisibility([item.id])
    if (item.object_type === 'timeline' && item.timeline_id) {
      setSyncStatus('saving')
      void api.placeExistingTimeline(boardId, item.timeline_id, {
        x: point.x - 560, y: point.y - 340, width: 1120, height: 680, layer_index: store.$activeLayer.get(),
      }).then(async () => {
        await reloadCurrentBoard()
        setSyncStatus('saved')
      }).catch(async (error: Error) => {
        setSyncStatus('saved')
        const message = error.message === 'timeline_already_placed'
          ? 'This timeline is already on the current board.'
          : error.message
        await dialogs.alert({ title: 'Timeline was not added', message, tone: 'danger', confirmLabel: 'Close' })
      })
      return null
    }
    const node = createModelObjectReferenceNode(item, {
      boardId: store.doc.board.id,
      point,
      layerIndex: store.$activeLayer.get(),
      sortOrder: store.doc.board.order.length,
      accent: theme.palette[3],
    })
    store.actions.createNode(node)
    return node
  }

  const replaceCanvasModelReference = (nodeId: string, item: ModelObject) => {
    const current = store.doc.board.nodes[nodeId]
    if (!current) return
    const replacement = createModelObjectReferenceNode(item, {
      id: current.id,
      boardId: store.doc.board.id,
      point: { x: current.x + current.width / 2, y: current.y + current.height / 2 },
      layerIndex: current.layer_index,
      sortOrder: current.sort_order,
      accent: theme.palette[3],
    })
    const currentItem = current.model_object_id
      ? modelObjects.find((candidate) => candidate.id === current.model_object_id)
      : undefined
    const localCaption = definitionPlacementLocalCaption(current, currentItem?.name)
    store.actions.updateNode(nodeId, {
      model_object_id: replacement.model_object_id,
      node_type: replacement.node_type,
      x: current.x,
      y: current.y,
      width: current.width,
      height: current.height,
      style: current.style,
      label: { ...current.label, text: localCaption || item.name },
      payload: {
        ...replacement.payload,
        definitionLocalCaption: localCaption || null,
        nodeShape: current.payload?.nodeShape || replacement.payload?.nodeShape,
      },
    })
    store.actions.setSelection([nodeId])
    store.$status.set(`Changed to ${item.name}; connections were preserved`)
  }

  const changeCanvasItemReference = async (nodeId: string) => {
    const current = store.doc.board.nodes[nodeId]
    const currentItem = current?.model_object_id ? itemModelObjects.find((item) => item.id === current.model_object_id) : undefined
    const currentProjection = currentItem ? definitionProjection(currentItem) : null
    const candidates = itemModelObjects.filter((item) => {
      if (!['item', 'role'].includes(item.object_type) || item.id === current?.model_object_id) return false
      if (!currentProjection) return true
      const projection = definitionProjection(item)
      return projection?.definition_kind === currentProjection.definition_kind && projection.available_for_new_placement
    }).sort((left, right) => {
      const leftIdentity = definitionProjection(left)?.identity_id
      const rightIdentity = definitionProjection(right)?.identity_id
      return Number(rightIdentity === currentProjection?.successor_identity_id) - Number(leftIdentity === currentProjection?.successor_identity_id)
    })
    if (!current || !candidates.length) {
      await dialogs.alert({ title: 'No replacement items available', message: 'Create another Item first, then use Change item again.', tone: 'info', confirmLabel: 'Close' })
      return
    }
    const result = await dialogs.form({
      title: 'Change item',
      message: currentProjection
        ? `Preview: this changes one node from ${currentItem?.name || 'the current definition'} and pins the chosen replacement's exact definition-library revision. Position, size, presentation and every connection stay unchanged. Other uses on this board are not changed.`
        : 'Swap the item used by this node while keeping its position and every inbound and outbound connection.',
      confirmLabel: 'Change item',
      fields: [{ name: 'modelObjectId', label: 'Replacement item', type: 'autocomplete', value: '', placeholder: 'Search items by name…', required: true, options: candidates.map((item) => ({
        value: item.id,
        label: `${item.name}${definitionProjection(item)?.identity_id === currentProjection?.successor_identity_id ? ' (declared replacement)' : ''}`,
      })) }],
    })
    const replacement = result ? candidates.find((item) => item.id === result.modelObjectId) : undefined
    if (replacement) replaceCanvasModelReference(nodeId, replacement)
  }

  const changeCanvasDatabaseRecord = async (nodeId: string) => {
    const node = store.doc.board.nodes[nodeId]
    const item = node?.model_object_id ? modelObjects.find((candidate) => candidate.id === node.model_object_id) : undefined
    const link = item?.metadata_values.linked_record && typeof item.metadata_values.linked_record === 'object'
      ? item.metadata_values.linked_record as Record<string, unknown>
      : null
    const instance = databaseInstances.find((candidate) => candidate.id === String(link?.instance_id || ''))
    const schemaName = String(link?.schema_name || '')
    const tableName = String(link?.table_name || '')
    if (!node || !item || !link || !instance || !tableName) {
      await dialogs.alert({ title: 'Database record cannot be changed', message: 'The original database instance or table is no longer available.', tone: 'danger', confirmLabel: 'Close' })
      return
    }
    const table = instanceTables[instance.id]?.tables.find((candidate) => candidate.schema_name === schemaName && candidate.table_name === tableName) || {
      schema_name: schemaName,
      table_name: tableName,
      qualified_name: [schemaName, tableName].filter(Boolean).join('.'),
      columns: [],
      primary_key: Object.keys(link.primary_key && typeof link.primary_key === 'object' ? link.primary_key as Record<string, unknown> : {}),
    }
    const modelTableId = String(link.model_table_model_object_id || '')
    const modelTable = modelObjects.find((candidate) => candidate.id === modelTableId)
    setRecordBrowser({ instance, table, modelTable, replaceNodeId: nodeId })
  }

  const placeProjectUserInstance = (projectUser: ProjectUser, point: { x: number; y: number }) => {
    const node = createProjectUserReferenceNode(projectUser, {
      boardId: store.doc.board.id,
      point,
      layerIndex: store.$activeLayer.get(),
      sortOrder: store.doc.board.order.length,
      accent: theme.palette[3],
    })
    store.actions.createNode(node)
    return node
  }

  const placeBoardReferenceInstance = (targetBoard: BoardSummary, point: { x: number; y: number }) => {
    warnIfMixedVisibility([], [targetBoard.id])
    const node = createBoardReferenceNode(targetBoard, {
      boardId: store.doc.board.id,
      point,
      layerIndex: store.$activeLayer.get(),
      sortOrder: store.doc.board.order.length,
      accent: theme.palette[3],
    })
    store.actions.createNode(node)
    return node
  }

  const chooseCanvasItemDropDecision = async (sources: readonly CanvasNode[], target: CanvasNode): Promise<'attach' | 'child' | 'separate' | null> => {
    if (sources.length > 1) {
      const visualAttachment = sources.every((source) => canvasVisualAttachmentPolicy(store.doc.board, source.id, target.id).allowed)
      const semanticChildren = sources.every((source) => canvasItemHierarchyPolicy(store.doc.board, source.id, target.id).allowed)
      if (!visualAttachment && !semanticChildren) return null
      const count = sources.length
      const attach = await dialogs.confirm({
        title: visualAttachment
          ? `Attach ${count} objects to ${target.label.text || 'this parent'}?`
          : `Make ${count} items children of ${target.label.text || 'this parent'}?`,
        message: visualAttachment
          ? 'The selected objects will move with this parent. Keeping them separate preserves their dropped positions and existing relationships.'
          : 'The target becomes the parent of the selected items. Keeping them separate preserves their dropped positions and existing relationships.',
        confirmLabel: visualAttachment ? 'Attach to parent' : 'Make children', cancelLabel: 'Keep separate', tone: 'info',
      })
      return attach ? visualAttachment ? 'attach' : 'child' : 'separate'
    }
    const source = sources[0]
    if (!source) return null
    const canAttach = canvasVisualAttachmentPolicy(store.doc.board, source.id, target.id).allowed
    if (canAttach) {
      return dialogs.choose({
        title: `Place ${source.label.text || 'visual'} on ${target.label.text || 'item'}`,
        message: 'Attach it to this parent so it moves with the parent, or keep it independent.',
        hideCancel: true,
        tone: 'info',
        choices: [
          { value: 'attach' as const, label: 'Attach to parent', tone: 'primary' as const, description: 'Keeps both shapes unchanged and moves this visual with its parent.' },
          { value: 'separate' as const, label: 'Keep independent', description: 'Keeps the dropped position without creating a parent relationship.' },
        ],
      })
    }
    if (canvasItemHierarchyPolicy(store.doc.board, source.id, target.id).allowed) {
      return dialogs.choose({
        title: `Place ${source.label.text || 'item'} on ${target.label.text || 'item'}`,
        message: 'Make the dropped item a child of the target, or keep the items separate.',
        hideCancel: true,
        tone: 'info',
        choices: [
          { value: 'child', label: 'Make child', tone: 'primary', description: 'Makes the target the parent and the dropped item its child. Nesting is stored on the child; no connector is created.' },
          { value: 'separate', label: 'Keep separate', description: 'Keeps the item at its dropped position without creating a parent relationship.' },
        ],
      })
    }
    return null
  }

  const applyExplorerNodeDrop = async (source: CanvasNode, targetNodeId: string | null | undefined) => {
    if (!targetNodeId) return
    const target = store.doc.board.nodes[targetNodeId]
    if (!target) return
    const canAttach = canvasVisualAttachmentPolicy(store.doc.board, source.id, target.id).allowed
    const canMakeChild = canvasItemHierarchyPolicy(store.doc.board, source.id, target.id).allowed
    if (!canAttach && !canMakeChild) return
    const decision = await chooseCanvasItemDropDecision([source], target)
    if (decision === 'attach') store.actions.attachCanvasNode(source.id, target.id, { x: source.x, y: source.y })
    else if (decision === 'child') store.actions.makeCanvasItemChild(source.id, target.id, { x: source.x, y: source.y })
  }

  const placeBpmnProcessInstance = async (item: ModelObject, point: { x: number; y: number }) => {
    const graph = await api.bpmnProcessGraph(projectId, item.id)
    const instance = instantiateBpmnProcessGraph(graph, {
      boardId: store.doc.board.id,
      point,
      layerIndex: store.$activeLayer.get(),
      sortOrder: store.doc.board.order.length,
    })
    store.actions.createGraph(instance.nodes, instance.edges, instance.process.id)
    store.actions.setTool('select')
    store.$status.set(`Added the complete ${item.name} BPMN diagram`)
  }

  const chooseBpmnPlacement = async (mode: BpmnPlacementMode) => {
    const request = bpmnPlacementChoice
    if (!request) return
    if (request.point) {
      if (mode === 'entire') await placeBpmnProcessInstance(request.item, request.point)
      else {
        const node = placeModelObjectInstance(request.item, request.point)
        if (node) await applyExplorerNodeDrop(node, request.targetNodeId)
      }
    } else {
      setPendingInsert(mode === 'entire'
        ? { kind: 'bpmnProcessInstance', text: request.item.name, modelObject: request.item }
        : { kind: 'modelObjectReference', text: request.item.name, modelObject: request.item })
      store.actions.setTool('select')
    }
    setBpmnPlacementChoice(null)
    if (!explorerPinned) setNavigationOpen(false)
  }

  const canPlaceExplorerResource = (resource: ExplorerResource) => resource.kind === 'board'
    || (resource.kind === 'projectUser' && canAssignProjectUsers)
    || (resource.kind === 'item' && (!resource.value.object_type.startsWith('dbml') || resource.value.object_type === 'dbmlTable'))
  const canMoveExplorerResourceToFolder = (resource: ExplorerResource) => resource.kind === 'item'
    && canManageItemFolders && resource.value.effective_permission !== 'view' && resource.value.effective_permission !== 'none'
    && !folderLockedObjectIds.has(resource.value.id)
    && folderableModelObjects.some((item) => item.id === resource.value.id)
  const canMoveBoardResourceToFolder = (resource: ExplorerResource) => resource.kind === 'board'
  const canDeleteExplorerResource = (resource: ExplorerResource) => resource.kind === 'board'
    ? canManageProjectUsers
    : resource.kind === 'projectUser'
      ? Boolean(canManageProjectUsers && resource.value.id && resource.value.role !== 'owner')
      : resource.kind === 'item'
        ? Boolean(canAssignProjectUsers && resource.value.object_type !== 'dbmlTable')
        : resource.kind === 'databaseInstance' ? canAssignProjectUsers : false

  const deleteExplorerResources = async (resources: ExplorerResource[]) => {
    if (!resources.length || !resources.every(canDeleteExplorerResource)) return
    if (resources.length === 1) {
      const resource = resources[0]
      if (resource.kind === 'board') await deleteBoard(resource.value)
      else if (resource.kind === 'item') await deleteModelObject(resource.value)
      else if (resource.kind === 'projectUser') await deleteProjectUser(resource.value)
      else if (resource.kind === 'databaseInstance') await removeDatabaseInstance(resource.value)
      return
    }
    const boardCount = resources.filter((resource) => resource.kind === 'board').length
    const itemCount = resources.filter((resource) => resource.kind === 'item').length
    const userCount = resources.filter((resource) => resource.kind === 'projectUser').length
    const instanceCount = resources.filter((resource) => resource.kind === 'databaseInstance').length
    const summary = [boardCount && `${boardCount} ${boardCount === 1 ? 'board' : 'boards'}`, itemCount && `${itemCount} ${itemCount === 1 ? 'item' : 'items'}`, userCount && `${userCount} project ${userCount === 1 ? 'user' : 'users'}`, instanceCount && `${instanceCount} database ${instanceCount === 1 ? 'instance' : 'instances'}`].filter(Boolean).join(', ')
    const confirmed = await dialogs.confirm({
      title: `Delete ${resources.length} selected resources?`,
      message: `This will delete ${summary}. Catalogue items and their project-wide canvas uses will be removed; users will lose project access.`,
      tone: 'danger', confirmLabel: `Delete ${resources.length} resources`, cancelLabel: 'Keep resources',
    })
    if (!confirmed) return
    await flushCurrentBoard()
    const results = await Promise.allSettled(resources.map((resource) => {
      if (resource.kind === 'board') return api.deleteBoard(resource.value.id)
      if (resource.kind === 'item') return api.deleteModelObject(projectId, resource.value.id)
      if (resource.kind === 'databaseInstance') return api.deleteDatabaseInstance(projectId, resource.value.id)
      if (resource.kind === 'projectUser') return resource.value.id ? api.deleteProjectUser(projectId, resource.value.id) : Promise.reject(new Error('Project user cannot be deleted'))
      return Promise.reject(new Error('Resource cannot be deleted'))
    }))
    const deletedKeys = new Set(resources.filter((_, index) => results[index].status === 'fulfilled').map((resource) => resource.key))
    const deletedInstanceIds = new Set(resources.flatMap((resource, index) => resource.kind === 'databaseInstance' && results[index].status === 'fulfilled' ? [resource.value.id] : []))
    setExplorerSelection((current) => new Set([...current].filter((key) => !deletedKeys.has(key))))
    if (deletedInstanceIds.size) setInstanceTables((current) => Object.fromEntries(Object.entries(current).filter(([key]) => !deletedInstanceIds.has(key))))
    await Promise.all([
      refreshModelCatalogue(),
      queryClient.invalidateQueries({ queryKey: ['project-users', projectId] }),
      queryClient.invalidateQueries({ queryKey: ['boards', projectId] }),
      queryClient.invalidateQueries({ queryKey: ['database-instances', projectId] }),
    ])
    const currentBoardDeleted = resources.some((resource, index) => resource.kind === 'board' && resource.value.id === boardId && results[index].status === 'fulfilled')
    if (currentBoardDeleted) {
      const boards = await boardsQuery.refetch()
      const next = boards.data?.find((board) => board.id !== boardId)
      next ? onBoardChange(next.id) : onBack()
    } else await reloadCurrentBoard()
    const failures = results.filter((result) => result.status === 'rejected')
    if (failures.length) await dialogs.alert({
      title: `${failures.length} ${failures.length === 1 ? 'resource was' : 'resources were'} not deleted`,
      message: `${resources.length - failures.length} of ${resources.length} selected resources were deleted successfully.`,
      tone: 'danger', confirmLabel: 'Close',
    })
  }

  const selectedResourcesFor = (target: ExplorerContextTarget) => {
    const resource = explorerResource(target)
    return explorerSelection.has(resource.key) && selectedExplorerResources.length ? selectedExplorerResources : [resource]
  }

  const writeExplorerResourceDragData = (event: DragEvent, target: ExplorerContextTarget) => {
    const resources = selectedResourcesFor(target)
    const key = explorerResourceKey(target)
    if (!explorerSelection.has(key)) {
      setExplorerSelection(new Set([key]))
      setExplorerSelectionAnchor(key)
    }
    event.dataTransfer.effectAllowed = resources.every((resource) => canMoveExplorerResourceToFolder(resource) || canMoveBoardResourceToFolder(resource)) ? 'copyMove' : 'copy'
    event.dataTransfer.setData('application/x-explorer-resources', JSON.stringify({ keys: resources.map((resource) => resource.key) }))
    event.dataTransfer.setData('text/plain', resources.map((resource) => resource.label).join(', '))
    setDraggingExplorerResource(true)
    setExplorerDrawerReceded(false)
    setExplorerDragPreview({ x: event.clientX, y: event.clientY, label: resources[0]?.label || 'Selected resource', count: resources.length })
    setPendingInsert(null)
  }

  const finishExplorerDrag = () => {
    setDraggingExplorerResource(false)
    setExplorerDragPreview(null)
    setExplorerDrawerReceded(false)
    setFolderDropTargetId(null)
  }

  const writeModelObjectDragData = (event: DragEvent, item: ModelObject) => writeExplorerResourceDragData(event, { kind: 'item', value: item })
  const writeBoardDragData = (event: DragEvent, targetBoard: BoardSummary) => writeExplorerResourceDragData(event, { kind: 'board', value: targetBoard })

  const expandBoardFolderPath = (folderId: string) => {
    const ids = new Set<string>()
    let currentId: string | null = folderId
    while (currentId && !ids.has(currentId)) {
      ids.add(currentId)
      currentId = boardFolders.find((candidate) => candidate.id === currentId)?.parent_folder_id || null
    }
    setExpandedBoardFolders((current) => [...new Set([...current, ...ids])])
  }

  const expandItemFolderPath = (folderId: string) => {
    const ids = new Set<string>()
    let currentId: string | null = folderId
    while (currentId && !ids.has(currentId)) {
      ids.add(currentId)
      const folder = modelObjectFolders.find((candidate) => candidate.id === currentId)
      currentId = folder?.parent_folder_id || (folder?.root_group === 'bpmn' ? 'bpmn-processes' : null)
    }
    setExpandedItemFolders((current) => [...new Set([...current, ...ids])])
  }

  const createItemFolder = async (parentId: string | null = null) => {
    const name = (await dialogs.prompt({
      title: 'New item folder', message: 'Create a folder to bundle related items.', label: 'Folder name',
      value: 'New folder', confirmLabel: 'Create folder',
    }))?.trim()
    if (!name) return
    try {
      const folder = await api.createModelObjectFolder(projectId, { name, parent_folder_id: parentId === 'bpmn-processes' ? null : parentId, root_group: parentId === 'bpmn-processes' ? 'bpmn' : null })
      if (parentId) expandItemFolderPath(parentId)
      setExpandedItemFolders((current) => current.includes(folder.id) ? current : [...current, folder.id])
      await refreshModelCatalogue()
    } catch (error) {
      const message = (error as Error).message === 'folder_name_exists' ? 'A folder with that name already exists.' : (error as Error).message
      await dialogs.alert({ title: 'Folder was not created', message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const updateItemFolder = async (folder: (typeof modelObjectFolders)[number], value: ModelObjectFolderEditValue) => {
    await api.patchModelObjectFolder(projectId, folder.id, { name: value.name, parent_folder_id: value.parentFolderId === 'bpmn-processes' ? null : value.parentFolderId, root_group: value.parentFolderId === 'bpmn-processes' ? 'bpmn' : null })
    const parentFolderId = value.parentFolderId
    if (parentFolderId) {
      expandItemFolderPath(parentFolderId)
    }
    await refreshModelCatalogue()
  }

  const deleteItemFolder = async (folder: (typeof modelObjectFolders)[number]) => {
    const descendantIds = modelObjectFolderDescendantIds(modelObjectFolders, folder.id)
    const subtreeIds = new Set([folder.id, ...descendantIds])
    // Ask the server: Explorer may have loaded only part of a large project.
    let preview: ModelObjectFolderDeletePreview
    try {
      preview = await api.modelObjectFolderDeletePreview(projectId, folder.id)
    } catch (error) {
      await dialogs.alert({ title: 'Could not check this folder', message: folderDeleteErrorMessage(error), tone: 'danger', confirmLabel: 'Close' })
      return
    }
    const summary = folderDeleteSummary(preview)
    const empty = !preview.item_count && !preview.nested_folder_count
    const blocked = preview.blocked.length > 0
    const choice = empty
      ? (await dialogs.confirm({ title: `Delete “${folder.name}”?`, message: 'This folder is empty.', tone: 'danger', confirmLabel: 'Delete folder', cancelLabel: 'Keep folder' }) ? 'folder-only' : null)
      : await dialogs.choose({
        title: `Delete “${folder.name}”?`,
        message: blocked
          ? `${summary.message} It also holds parts of BPMN processes filed elsewhere, so its contents cannot be deleted from here.`
          : summary.message,
        details: blocked
          ? [...summary.details, { heading: 'Parts of processes filed elsewhere', lines: preview.blocked.slice(0, 12).map((item) => `${item.name} — part of “${item.process_name}”`) }]
          : summary.details,
        tone: 'danger', cancelLabel: 'Keep folder',
        choices: [
          {
            value: 'folder-only', label: 'Delete folder only',
            description: 'Keeps all items and nested folders, moving them up one level.',
          },
          ...(blocked ? [] : [{
            value: 'recursive' as const, label: 'Delete folder and everything listed', tone: 'danger' as const,
            description: preview.bpmn_processes.length
              ? 'Deletes every item and nested folder listed, and removes the BPMN processes from their boards.'
              : 'Deletes every item and nested folder listed.',
          }]),
        ],
      })
    if (!choice) return
    const changesOpenBoard = choice === 'recursive' && preview.bpmn_processes.some((process) => process.board_ids.includes(boardId))
    try {
      if (changesOpenBoard) await flushCurrentBoard()
      await api.deleteModelObjectFolder(projectId, folder.id, choice === 'recursive')
      setExpandedItemFolders((current) => current.filter((key) => choice === 'recursive' ? !subtreeIds.has(key) : key !== folder.id))
      await refreshModelCatalogue()
      if (changesOpenBoard) await reloadCurrentBoard()
    } catch (error) {
      await dialogs.alert({ title: 'Folder was not deleted', message: folderDeleteErrorMessage(error), tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const moveItemFolder = async (folderId: string, parentFolderId: string | null) => {
    const folder = modelObjectFolders.find((candidate) => candidate.id === folderId)
    if (!folder || !canManageItemFolders || folder.effective_permission === 'view' || folder.effective_permission === 'none') return
    const actualParentId = parentFolderId === 'bpmn-processes' ? null : parentFolderId
    const rootGroup = parentFolderId === 'bpmn-processes' ? 'bpmn' : null
    if (folder.parent_folder_id === actualParentId && (folder.root_group || null) === rootGroup) return
    const descendantIds = new Set(modelObjectFolderDescendantIds(modelObjectFolders, folderId))
    if (parentFolderId === folderId || (parentFolderId && descendantIds.has(parentFolderId))) return
    try {
      await api.patchModelObjectFolder(projectId, folderId, { parent_folder_id: actualParentId, root_group: rootGroup })
      if (parentFolderId) {
        expandItemFolderPath(parentFolderId)
      }
      await refreshModelCatalogue()
    } catch (error) {
      await dialogs.alert({ title: 'Folder was not moved', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      setDraggingItemFolderId(null)
      setFolderDropTargetId(null)
    }
  }

  const writeItemFolderDragData = (event: DragEvent, folder: (typeof modelObjectFolders)[number]) => {
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('application/x-model-object-folder', JSON.stringify({ folderId: folder.id }))
    event.dataTransfer.setData('text/plain', folder.name)
    setDraggingItemFolderId(folder.id)
  }

  const moveModelObject = async (item: ModelObject, folderId: string | null) => {
    try {
      await api.moveModelObject(projectId, item.id, folderId)
      if (folderId) expandItemFolderPath(folderId)
      await refreshModelCatalogue()
    } catch (error) {
      await dialogs.alert({ title: 'Item was not moved', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const moveExplorerResourcesToFolder = async (resources: ExplorerResource[], folderId: string | null) => {
    if (!resources.length || !resources.every(canMoveExplorerResourceToFolder)
      || (folderId === 'bpmn-processes' && !resources.every((resource) => resource.kind === 'item' && resource.value.object_type === 'bpmnContainer'))
      || modelObjectFolders.some((folder) => folder.id === folderId && (folder.effective_permission === 'view' || folder.effective_permission === 'none'))) {
      await dialogs.alert({ title: 'Selection cannot be moved', message: 'Every selected row must be an item that can be filed.', tone: 'info', confirmLabel: 'Close' })
      return
    }
    const results = await Promise.allSettled(resources.map((resource) => resource.kind === 'item'
      ? api.moveModelObject(projectId, resource.value.id, folderId === 'bpmn-processes' ? null : folderId)
      : Promise.reject(new Error('Resource cannot be filed'))))
    if (folderId) expandItemFolderPath(folderId)
    await refreshModelCatalogue()
    const failures = results.filter((result) => result.status === 'rejected')
    if (failures.length) {
      await dialogs.alert({
        title: `${failures.length} ${failures.length === 1 ? 'item was' : 'items were'} not moved`,
        message: `${resources.length - failures.length} of ${resources.length} selected items were moved successfully.`,
        tone: 'danger', confirmLabel: 'Close',
      })
    }
  }

  const moveBoardsToFolder = async (resources: ExplorerResource[], folderId: string | null) => {
    if (!resources.length || !resources.every(canMoveBoardResourceToFolder)) return
    const results = await Promise.allSettled(resources.map((resource) => resource.kind === 'board'
      ? api.patchBoard(resource.value.id, { folder_id: folderId })
      : Promise.reject(new Error('Resource is not a board'))))
    if (folderId) setExpandedBoardFolders((current) => current.includes(folderId) ? current : [...current, folderId])
    await queryClient.invalidateQueries({ queryKey: ['boards', projectId] })
    const failures = results.filter((result) => result.status === 'rejected')
    if (failures.length) await dialogs.alert({
      title: `${failures.length} ${failures.length === 1 ? 'board was' : 'boards were'} not moved`,
      message: `${resources.length - failures.length} of ${resources.length} selected boards were moved successfully.`,
      tone: 'danger', confirmLabel: 'Close',
    })
  }

  const chooseBoardFolder = async (resources: ExplorerResource[]) => {
    if (!resources.length || !resources.every(canMoveBoardResourceToFolder)) return
    const destination = await dialogs.choose({
      title: 'Move to folder',
      choices: [
        { value: '', label: 'No folder' },
        ...boardFolders.map((folder) => ({ value: folder.id, label: folder.name })),
      ],
    })
    if (destination !== null) await moveBoardsToFolder(resources, destination || null)
  }

  const revealExplorerSearchResult = (result: ExplorerSearchResult) => {
    if (result.kind === 'board') {
      setExplorerSearchOpen(false)
      if (result.value.id !== boardId) {
        onBoardChange(result.value.id)
        return
      }
      const board = (boardsQuery.data || []).find((candidate) => candidate.id === result.value.id)
      if (!board) return
      setBoardsExpanded(true)
      if (board.folder_id) expandBoardFolderPath(board.folder_id)
      const resourceKey = explorerResourceKey({ kind: 'board', value: board })
      setExplorerSelection(new Set([resourceKey]))
      setExplorerSelectionAnchor(resourceKey)
      window.setTimeout(() => {
        Array.from(document.querySelectorAll<HTMLElement>('[data-resource-key]'))
          .find((element) => element.dataset.resourceKey === resourceKey)
          ?.scrollIntoView({ block: 'nearest' })
      }, 0)
      return
    }
    let target: ExplorerContextTarget
    if (result.kind === 'item') {
      const item = result.value
      queryClient.setQueryData<ModelObject[]>(['model-objects', projectId], (current = []) => (
        current.some((candidate) => candidate.id === item.id) ? current : [...current, item]
      ))
      target = { kind: 'item', value: item }
      if (!item.object_type.startsWith('dbml')) setItemsExpanded(true)
      if (item.folder_id) expandItemFolderPath(item.folder_id)
      if (item.object_type === 'timeline' || item.object_type === 'activity') {
        setExpandedItemFolders((current) => current.includes('timelines') ? current : [...current, 'timelines'])
      }
      if (item.object_type === 'activity') {
        setExpandedExplorerTimelines((current) => [...new Set([...current, ...(item.timeline_model_object_ids || [])])])
      }
      if (item.object_type.startsWith('bpmn') && item.bpmn_process_model_object_id) {
        setExpandedExplorerBpmnProcesses((current) => current.includes(item.bpmn_process_model_object_id!)
          ? current : [...current, item.bpmn_process_model_object_id!])
      }
      if (item.object_type.startsWith('dbml')) {
        setDatabasesExpanded(true)
        const databaseId = item.dbml_database_model_object_id || item.id
        setExpandedItemFolders((current) => [...new Set([...current, `dbml:${databaseId}`, `dbml-model-tables:${databaseId}`])])
      }
    } else if (result.kind === 'projectUser') {
      target = { kind: 'projectUser', value: result.value }
      setProjectUsersExpanded(true)
    } else if (result.kind === 'databaseInstance') {
      const instance = result.value
      target = { kind: 'databaseInstance', value: instance }
      setDatabasesExpanded(true)
      setExpandedItemFolders((current) => [...new Set([...current, `dbml:${instance.database_model_object_id}`, `dbml-instances:${instance.database_model_object_id}`, `instance:${instance.id}`])])
      void loadInstanceTables(instance)
    } else {
      const { instance, table } = result.value
      target = { kind: 'databaseTable', value: { instance, table } }
      setDatabasesExpanded(true)
      setExpandedItemFolders((current) => [...new Set([...current, `dbml:${instance.database_model_object_id}`, `dbml-instances:${instance.database_model_object_id}`, `instance:${instance.id}`])])
    }
    const resourceKey = explorerResourceKey(target)
    setExplorerSelection(new Set([resourceKey]))
    setExplorerSelectionAnchor(resourceKey)
    setExplorerSearchOpen(false)
    window.setTimeout(() => {
      Array.from(document.querySelectorAll<HTMLElement>('[data-resource-key]'))
        .find((element) => element.dataset.resourceKey === resourceKey)
        ?.scrollIntoView({ block: 'nearest' })
    }, 0)
  }

  const renderExplorerItem = (item: ModelObject) => {
    const target: ExplorerContextTarget = { kind: 'item', value: item }
    const resourceKey = explorerResourceKey(target)
    const instanceCount = Object.values(store.doc.board.nodes).filter((candidate) => candidate.model_object_id === item.id).length
    const rawTypeLabel = String(item.metadata_values.stock_item_category || item.object_type)
    const typeLabel = rawTypeLabel.startsWith('bpmn')
      ? `BPMN ${rawTypeLabel.slice(4).replace(/([a-z])([A-Z])/g, '$1 $2')}`
      : rawTypeLabel.replaceAll('_', ' ')
    const context = `${typeLabel} · ${instanceCount} ${instanceCount === 1 ? 'instance' : 'instances'} on this board`
    const managedDbmlTable = item.object_type === 'dbmlTable'
    const linkedRecord = item.metadata_values.linked_record && typeof item.metadata_values.linked_record === 'object' ? item.metadata_values.linked_record as { status?: string; status_message?: string; instance_name?: string; table_name?: string } : null
    const projection = definitionProjection(item)
    const definitionUnavailable = projection?.available_for_new_placement === false
    const definitionWarning = projection?.verification_state === 'cannot_verify' ? '? ⇄'
      : projection?.verification_state === 'source_missing' || projection?.source_lifecycle === 'withdrawn' || projection?.successor_identity_id ? '! ⇄'
        : null
    const definitionContext = projection
      ? `${projection.source_lifecycle.replaceAll('_', ' ')} · source version ${projection.source_version || 'observed draft'}`
      : ''
    const dbmlDatabaseNode = managedDbmlTable
      ? Object.values(store.doc.board.nodes).find((candidate) => candidate.node_type === 'dbmlDatabase' && candidate.model_object_id === item.dbml_database_model_object_id)
      : undefined
    const dbmlTableNode = managedDbmlTable
      ? Object.values(store.doc.board.nodes).find((candidate) => candidate.node_type === 'dbmlTable' && candidate.model_object_id === item.id)
      : undefined
    return <div key={item.id} className="workspace-navigation-item-row" data-object-type={item.object_type} data-resource-key={resourceKey} onContextMenu={(event) => openExplorerContextMenu(event, target)}>
      <button
        type="button"
        className={`placeable${explorerSelection.has(resourceKey) ? ' selected' : ''}`}
        draggable={!definitionUnavailable}
        aria-disabled={definitionUnavailable || undefined}
        aria-pressed={explorerSelection.has(resourceKey)}
        onClick={(event) => selectExplorerRow(event, target)}
        onDoubleClick={() => {
          if (dbmlDatabaseNode) openDbmlEditor(dbmlDatabaseNode.id, dbmlTableNode?.id)
        }}
        onDragStart={(event) => { if (!definitionUnavailable) writeModelObjectDragData(event, item) }}
      >
        <span className={`workspace-navigation-item-icon ${linkedRecord?.status ? `linked-record--${linkedRecord.status}` : ''}`} aria-hidden="true">{definitionWarning || (linkedRecord?.status === 'source_missing' ? '! ⇄' : linkedRecord?.status === 'cannot_verify' ? '? ⇄' : String(item.metadata_values.glyph || (item.object_type === 'timeline' ? '▥' : item.object_type.slice(0, 1).toUpperCase())))}</span>
        <span><strong data-overflow-name={item.name}>{item.name}</strong><small>{projection ? definitionContext : linkedRecord ? `${linkedRecord.instance_name} · ${linkedRecord.table_name}` : context}</small></span>
      </button>
      {!multipleExplorerResourcesSelected && <button type="button" className="workspace-navigation-row-add" disabled={definitionUnavailable} aria-label={definitionUnavailable ? `${item.name} cannot be added` : `Add ${item.name} to canvas`} title={definitionUnavailable ? 'This source item is unavailable for new use' : `Add ${item.name} to canvas`} onClick={() => beginModelObjectPlacement(item)}>＋</button>}
      {canManageItemFolders && item.effective_permission !== 'view' && item.effective_permission !== 'none' && modelObjectFolders.length > 0 && !folderLockedObjectIds.has(item.id) && !managedDbmlTable && <select
        aria-label={`Folder for ${item.name}`}
        title="Move to folder"
        value={item.folder_id && knownFolderIds.has(item.folder_id) ? item.folder_id : ''}
        onChange={(event) => void moveModelObject(item, event.target.value || null)}
      >
        <option value="">No folder</option>
        {modelObjectFolders.map((folder) => <option key={folder.id} value={folder.id}>{folder.name}</option>)}
      </select>}
    </div>
  }

  const renderExplorerTimeline = ({ timeline: item, activities }: (typeof explorerItems.timelines)[number]) => {
    const target: ExplorerContextTarget = { kind: 'item', value: item }
    const resourceKey = explorerResourceKey(target)
    const expanded = expandedExplorerTimelines.includes(item.id)
    const contentsId = `workspace-navigation-timeline-${item.id}`
    return <section className="workspace-navigation-timeline-directory" key={item.id} data-resource-key={resourceKey} onContextMenu={(event) => openExplorerContextMenu(event, target)}>
      <div className="workspace-navigation-timeline-directory__header">
        <button
          className={`workspace-navigation-item-folder workspace-navigation-resource-row${explorerSelection.has(resourceKey) ? ' selected' : ''}`}
          type="button"
          draggable
          aria-pressed={explorerSelection.has(resourceKey)}
          aria-expanded={expanded}
          aria-controls={contentsId}
          aria-label={`${item.name}, ${activities.length} ${activities.length === 1 ? 'activity' : 'activities'}`}
          onClick={(event) => selectExplorerRow(event, target)}
          onDoubleClick={() => setExpandedExplorerTimelines((current) => current.includes(item.id) ? current.filter((key) => key !== item.id) : [...current, item.id])}
          onDragStart={(event) => writeModelObjectDragData(event, item)}
        >
          <span><HeaderIcon path="M4.5 5.5h15v13h-15zM8 9h8m-8 3h8m-8 3h5" /><b data-overflow-name={item.name}>{item.name}</b></span>
          <small>{activities.length}</small>
        </button>
        {!multipleExplorerResourcesSelected && <button
          type="button"
          className="workspace-navigation-timeline-focus"
          draggable
          aria-label={`Add another reference to ${item.name}`}
          title={`Add another reference to ${item.name}`}
          onClick={() => beginModelObjectPlacement(item)}
          onDragStart={(event) => writeModelObjectDragData(event, item)}
        >＋</button>}
        <button type="button" className="workspace-navigation-row-disclosure" aria-label={`${expanded ? 'Collapse' : 'Expand'} ${item.name}`} onClick={() => setExpandedExplorerTimelines((current) => current.includes(item.id) ? current.filter((key) => key !== item.id) : [...current, item.id])}><HeaderIcon path="m8 10 4 4 4-4" /></button>
      </div>
      {expanded && <div id={contentsId} className="workspace-navigation-timeline-directory__contents" aria-label={`${item.name} activities`} onContextMenu={(event) => event.stopPropagation()}>
        {activities.length ? activities.map(renderExplorerItem) : <p className="workspace-navigation-empty-folder">No unsorted activities.</p>}
      </div>}
    </section>
  }

  const renderExplorerBpmnProcess = ({ process: item, elements }: (typeof explorerItems.bpmnProcesses)[number]) => {
    const target: ExplorerContextTarget = { kind: 'item', value: item }
    const resourceKey = explorerResourceKey(target)
    const expanded = expandedExplorerBpmnProcesses.includes(item.id)
    const contentsId = `workspace-navigation-bpmn-${item.id}`
    const variantLabel = /agent[- ]assisted|assisted$/i.test(item.name)
      ? 'Agent-assisted'
      : /manual$/i.test(item.name) ? 'Manual' : null
    return <section className="workspace-navigation-timeline-directory workspace-navigation-bpmn-directory" key={item.id} data-resource-key={resourceKey} onContextMenu={(event) => openExplorerContextMenu(event, target)}>
      <div className="workspace-navigation-timeline-directory__header">
        <button
          className={`workspace-navigation-item-folder workspace-navigation-resource-row${explorerSelection.has(resourceKey) ? ' selected' : ''}`}
          type="button"
          draggable
          aria-pressed={explorerSelection.has(resourceKey)}
          aria-expanded={expanded}
          aria-controls={contentsId}
          aria-label={`${item.name}, ${elements.length} BPMN ${elements.length === 1 ? 'element' : 'elements'}`}
          onClick={(event) => {
            selectExplorerRow(event, target)
            setExpandedExplorerBpmnProcesses((current) => current.includes(item.id) ? current.filter((key) => key !== item.id) : [...current, item.id])
          }}
          onDragStart={(event) => writeModelObjectDragData(event, item)}
        >
          <span><span className="workspace-navigation-bpmn-mark" aria-hidden="true">B</span>{variantLabel && <em className="workspace-navigation-bpmn-variant">{variantLabel}</em>}<b data-overflow-name={item.name}>{item.name}</b></span>
          <small>{elements.length}</small>
        </button>
        {!multipleExplorerResourcesSelected && <button
          type="button"
          className="workspace-navigation-timeline-focus"
          draggable
          aria-label={`Choose how to add ${item.name} to the canvas`}
          title={`Choose how to add ${item.name}`}
          onClick={() => beginModelObjectPlacement(item)}
          onDragStart={(event) => writeModelObjectDragData(event, item)}
        >＋</button>}
        <button type="button" className="workspace-navigation-row-disclosure" aria-label={`${expanded ? 'Collapse' : 'Expand'} ${item.name}`} onClick={() => setExpandedExplorerBpmnProcesses((current) => current.includes(item.id) ? current.filter((key) => key !== item.id) : [...current, item.id])}><HeaderIcon path="m8 10 4 4 4-4" /></button>
      </div>
      {expanded && <div id={contentsId} className="workspace-navigation-timeline-directory__contents" aria-label={`${item.name} BPMN elements`} onContextMenu={(event) => event.stopPropagation()}>
        {elements.length ? elements.map(renderExplorerItem) : <p className="workspace-navigation-empty-folder">No process elements.</p>}
      </div>}
    </section>
  }

  const renderExplorerDatabase = ({ database: item, tables, groups }: (typeof explorerItems.databases)[number]) => {
    const target: ExplorerContextTarget = { kind: 'item', value: item }
    const resourceKey = explorerResourceKey(target)
    const expanded = expandedItemFolders.includes(`dbml:${item.id}`)
    const contentsId = `workspace-navigation-dbml-${item.id}`
    const modelTablesKey = `dbml-model-tables:${item.id}`
    const instancesKey = `dbml-instances:${item.id}`
    const modelTablesExpanded = expandedItemFolders.includes(modelTablesKey)
    const instancesExpanded = expandedItemFolders.includes(instancesKey)
    const toggleDatabaseSubsection = (key: string) => setExpandedItemFolders((current) => current.includes(key) ? current.filter((entry) => entry !== key) : [...current, key])
    const databaseNode = Object.values(store.doc.board.nodes).find((node) => node.node_type === 'dbmlDatabase' && node.model_object_id === item.id)
    const instances = databaseInstances.filter((instance) => instance.database_model_object_id === item.id)
    return <section className="workspace-navigation-timeline-directory workspace-navigation-dbml-directory" key={item.id} data-resource-key={resourceKey} onContextMenu={(event) => openExplorerContextMenu(event, target)}>
      <div className="workspace-navigation-timeline-directory__header">
        <button
          className={`workspace-navigation-item-folder workspace-navigation-resource-row${explorerSelection.has(resourceKey) ? ' selected' : ''}`}
          type="button"
          aria-pressed={explorerSelection.has(resourceKey)}
          aria-expanded={expanded}
          aria-controls={contentsId}
          aria-label={`${item.name}, ${tables.length} database ${tables.length === 1 ? 'table' : 'tables'}`}
          onClick={(event) => {
            selectExplorerRow(event, target)
            setExpandedItemFolders((current) => current.includes(`dbml:${item.id}`) ? current.filter((key) => key !== `dbml:${item.id}`) : [...current, `dbml:${item.id}`])
          }}
        >
          <span><span className="workspace-navigation-dbml-mark" aria-hidden="true">DB</span><b data-overflow-name={item.name}>{item.name}</b></span>
          <small title={`${tables.length} model tables, ${instances.length} instances`}>{tables.length} · {instances.length}</small>
        </button>
        {!multipleExplorerResourcesSelected && <button type="button" className="workspace-navigation-timeline-focus" aria-label={`Add an instance to ${item.name}`} title="Add database instance" onClick={() => { setInstanceDatabaseId(item.id); setShowDatabaseInstance(true) }}>＋</button>}
        <button type="button" className="workspace-navigation-timeline-focus" disabled={!databaseNode} aria-label={`Open ${item.name} model editor`} title={databaseNode ? 'Open database model' : 'Database is not placed on this board'} onClick={() => { if (databaseNode) openDbmlEditor(databaseNode.id) }}>↗</button>
        <button type="button" className="workspace-navigation-row-disclosure" aria-label={`${expanded ? 'Collapse' : 'Expand'} ${item.name}`} onClick={() => setExpandedItemFolders((current) => current.includes(`dbml:${item.id}`) ? current.filter((key) => key !== `dbml:${item.id}`) : [...current, `dbml:${item.id}`])}><HeaderIcon path="m8 10 4 4 4-4" /></button>
      </div>
      {expanded && <div id={contentsId} className="workspace-navigation-timeline-directory__contents" aria-label={`${item.name} database tables`} onContextMenu={(event) => event.stopPropagation()}>
        <div className="workspace-navigation-db-group">
          <button type="button" className="workspace-navigation-db-group__toggle" aria-expanded={modelTablesExpanded} aria-controls={`${contentsId}-model-tables`} onClick={() => toggleDatabaseSubsection(modelTablesKey)}>
            <span>Model tables</span><small>{tables.length}</small><HeaderIcon path="m8 10 4 4 4-4" />
          </button>
          {modelTablesExpanded && <div id={`${contentsId}-model-tables`} className="workspace-navigation-db-group__contents">
            {groups.map(({ group, tables: groupTables }) => <section className="workspace-navigation-dbml-table-group" key={group.id}>
              <strong>▱ {group.name} <small>{groupTables.length}</small></strong>
              {groupTables.map(renderExplorerItem)}
            </section>)}
            {tables.filter((table) => !table.dbml_table_group_model_object_id).map(renderExplorerItem)}
            {!tables.length && <p className="workspace-navigation-empty-folder">No model tables defined.</p>}
          </div>}
        </div>
        <div className="workspace-navigation-db-group">
          <button type="button" className="workspace-navigation-db-group__toggle" aria-expanded={instancesExpanded} aria-controls={`${contentsId}-instances`} onClick={() => toggleDatabaseSubsection(instancesKey)}>
            <span>Instances</span><small>{instances.length}</small><HeaderIcon path="m8 10 4 4 4-4" />
          </button>
          {instancesExpanded && <div id={`${contentsId}-instances`} className="workspace-navigation-db-group__contents">
            {!instances.length && <button className="workspace-navigation-db-empty-action" type="button" onClick={() => { setInstanceDatabaseId(item.id); setShowDatabaseInstance(true) }}>＋ Connect an instance</button>}
            {instances.map((instance) => {
            const instanceKey = `instance:${instance.id}`
            const instanceExpanded = expandedItemFolders.includes(instanceKey)
            const tableState = instanceTables[instance.id]
            const statusTitle = instance.status === 'drift' ? 'Schema drift detected' : instance.status === 'unavailable' ? instance.last_error || 'Instance unavailable' : instance.status === 'connected' ? 'Connected' : 'Not checked'
            const target: ExplorerContextTarget = { kind: 'databaseInstance', value: instance }
            const resourceKey = explorerResourceKey(target)
            const toggleInstance = () => {
                setExpandedItemFolders((current) => current.includes(instanceKey) ? current.filter((key) => key !== instanceKey) : [...current, instanceKey])
                if (!instanceExpanded) void loadInstanceTables(instance)
              }
            return <section className="workspace-navigation-db-instance" key={instance.id} data-resource-key={resourceKey} onContextMenu={(event) => openExplorerContextMenu(event, target)}>
              <div><button type="button" className={`workspace-navigation-db-instance__toggle${explorerSelection.has(resourceKey) ? ' selected' : ''}`} aria-expanded={instanceExpanded} aria-pressed={explorerSelection.has(resourceKey)} title={statusTitle} onClick={(event) => { selectExplorerRow(event, target); toggleInstance() }}><i className={`database-status database-status--${instance.status}`} aria-hidden="true" /><span><b data-overflow-name={instance.name}>{instance.name}</b><small>{instance.environment} · {instance.engine === 'sqlserver' ? 'SQL Server' : instance.engine}</small></span></button>
                <button type="button" className="workspace-navigation-db-instance__disclosure" aria-label={`${instanceExpanded ? 'Collapse' : 'Expand'} ${instance.name}`} title={instanceExpanded ? 'Collapse' : 'Expand'} onClick={toggleInstance}><HeaderIcon path="m8 10 4 4 4-4" /></button>
                <button type="button" aria-label={`Refresh ${instance.name}`} title="Refresh tables" onClick={() => void loadInstanceTables(instance, true)}>↻</button>
                <button type="button" aria-label={`Remove ${instance.name}`} title="Remove instance" onClick={() => void removeDatabaseInstance(instance)}>×</button>
              </div>
              {instanceExpanded && <div className="workspace-navigation-db-instance__tables">
                {tableState?.loading && <p>Loading tables…</p>}
                {tableState?.error && <p className="error">{tableState.error} <button type="button" onClick={() => void loadInstanceTables(instance, true)}>Retry</button></p>}
                {instance.status === 'drift' && instance.schema_summary.differences && <details className="workspace-navigation-db-drift" open>
                  <summary>Schema drift · {instance.schema_summary.changed_table_count || 0} changed, {instance.schema_summary.missing_table_count || 0} missing, {instance.schema_summary.additional_table_count || 0} additional</summary>
                  {!!instance.schema_summary.differences.missing_tables.length && <p><strong>Missing tables:</strong> {instance.schema_summary.differences.missing_tables.join(', ')}</p>}
                  {!!instance.schema_summary.differences.additional_tables.length && <p><strong>Additional tables:</strong> {instance.schema_summary.differences.additional_tables.join(', ')}</p>}
                  {Object.entries(instance.schema_summary.differences.table_details || {}).map(([tableName, detail]) => <div key={tableName}><strong>{tableName}</strong>
                    {!!detail.missing_columns.length && <small>Missing columns: {detail.missing_columns.join(', ')}</small>}
                    {!!detail.additional_columns.length && <small>Additional columns: {detail.additional_columns.join(', ')}</small>}
                    {detail.changed_columns.map((column) => <small key={column.column}>{column.column}: {column.changes.map((change) => `${change.field} (${String(change.model)} → ${String(change.instance)})`).join(', ')}</small>)}
                  </div>)}
                </details>}
                {!tableState?.loading && !tableState?.error && tableState?.tables.map((table) => {
                  const modelTable = tables.find((candidate) => candidate.name.toLowerCase().split('.').at(-1) === table.table_name.toLowerCase())
                  const roleMapping = (instance.role_table_mappings || []).find((mapping) => (
                    (mapping.schema_name || 'main') === (table.schema_name || 'main')
                    && mapping.table_name === table.table_name
                  ))
                  const tableTarget: ExplorerContextTarget = { kind: 'databaseTable', value: { instance, table } }
                  const tableResourceKey = explorerResourceKey(tableTarget)
                  const browse = () => setRecordBrowser({ instance, table, modelTable })
                  return <div className={`workspace-navigation-db-table${explorerSelection.has(tableResourceKey) ? ' selected' : ''}`} key={table.qualified_name} data-resource-key={tableResourceKey} onContextMenu={(event) => openExplorerContextMenu(event, tableTarget)}><button type="button" className="workspace-navigation-db-table__resource" aria-pressed={explorerSelection.has(tableResourceKey)} data-overflow-name={table.qualified_name} onClick={(event) => selectExplorerRow(event, tableTarget)} onDoubleClick={browse}>▦ {table.qualified_name}{roleMapping && <span className={`role-table-kind role-table-kind--${roleMapping.role_kind}`} title={roleMapping.role_kind === 'business_role' ? 'Business role table' : 'Application role table'}>{roleMapping.role_kind === 'business_role' ? 'BR' : 'AR'}</span>}</button><button type="button" aria-label={`Browse ${table.qualified_name} records`} title="Browse records" onClick={browse}><HeaderIcon path="M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zm5 12 4 4" /></button></div>
                })}
                {!tableState?.loading && !tableState?.error && tableState && !tableState.tables.length && <p>No tables found.</p>}
              </div>}
            </section>
            })}
          </div>}
        </div>
      </div>}
    </section>
  }

  const renderExplorerBoard = (board: BoardSummary): ReactNode => {
    const target: ExplorerContextTarget = { kind: 'board', value: board }
    const resourceKey = explorerResourceKey(target)
    const goToBoard = () => {
      if (!explorerPinned) setNavigationOpen(false)
      if (board.id !== boardId) onBoardChange(board.id)
    }
    return <div className="workspace-navigation-board-row" key={board.id} data-resource-key={resourceKey} onContextMenu={(event) => openExplorerContextMenu(event, target)}>
      <button className={`${board.id === boardId ? 'active ' : ''}${explorerSelection.has(resourceKey) ? 'selected' : ''}`.trim()} type="button" draggable={!compactWorkspace} aria-pressed={compactWorkspace ? undefined : explorerSelection.has(resourceKey)} onDragStart={compactWorkspace ? undefined : (event) => writeBoardDragData(event, board)} onClick={compactWorkspace ? goToBoard : (event) => selectExplorerRow(event, target)} onDoubleClick={compactWorkspace ? undefined : goToBoard}>
        <span className="workspace-navigation-board-icon"><HeaderIcon path="M6 4.5h12a1.5 1.5 0 0 1 1.5 1.5v12A1.5 1.5 0 0 1 18 19.5H6A1.5 1.5 0 0 1 4.5 18V6A1.5 1.5 0 0 1 6 4.5zM8.5 4.5v15" /></span>
        <span><strong data-overflow-name={board.name}>{board.name}</strong><small>{board.id === boardId ? 'Current board' : compactWorkspace ? 'Tap to open' : 'Double-click to open'}</small></span>
        {board.id === boardId && <i aria-hidden="true">✓</i>}
      </button>
      {!compactWorkspace && !multipleExplorerResourcesSelected && <button type="button" className="workspace-navigation-row-add" aria-label={`Add ${board.name} link to canvas`} title="Add board link to canvas" onClick={() => { setPendingInsert({ kind: 'boardReference', text: board.name, board }); store.actions.setTool('select'); if (!explorerPinned) setNavigationOpen(false) }}>＋</button>}
      {!compactWorkspace && <button type="button" className="workspace-navigation-row-open" aria-label={`Go to board ${board.name}`} title="Go to board" onClick={goToBoard}>↗</button>}
    </div>
  }

  const renderBoardFolder = (folder: (typeof boardFolders)[number]): ReactNode => {
    const target: ExplorerContextTarget = { kind: 'boardFolder', value: folder }
    const childFolders = boardFolders.filter((candidate) => candidate.parent_folder_id === folder.id).sort(compareFoldersByPurpose)
    const folderBoards = (boardsQuery.data || []).filter((board) => board.folder_id === folder.id).sort(compareExplorerEntries)
    const subtreeFolderIds = new Set([folder.id, ...modelObjectFolderDescendantIds(boardFolders, folder.id)])
    const folderBoardCount = (boardsQuery.data || []).filter((board) => board.folder_id && subtreeFolderIds.has(board.folder_id)).length
    const folderExpanded = expandedBoardFolders.includes(folder.id)
    const toggleFolder = () => setExpandedBoardFolders((current) => current.includes(folder.id) ? current.filter((key) => key !== folder.id) : [...current, folder.id])
    const contentsId = `workspace-navigation-board-folder-${folder.id}`
    const invalidDropTarget = Boolean(draggingExplorerResource && selectedExplorerResources.length && !selectedExplorerResources.every(canMoveBoardResourceToFolder))
    return <section className={`workspace-navigation-board-folder${folderDropTargetId === folder.id ? ' is-drop-target' : ''}${invalidDropTarget && (draggingItemFolderId || draggingExplorerResource) ? ' is-invalid-drop-target' : ''}`} data-testid="board-folder" data-folder-id={folder.id} data-resource-key={explorerResourceKey(target)} key={folder.id} onContextMenu={(event) => openExplorerContextMenu(event, target)}>
      <div
        className="workspace-navigation-board-folder__heading"
        onDragOver={(event) => {
          if (!event.dataTransfer.types.includes('application/x-explorer-resources') || invalidDropTarget) return
          if (selectedExplorerResources.length && !selectedExplorerResources.every(canMoveBoardResourceToFolder)) return
          event.preventDefault()
          event.stopPropagation()
          event.dataTransfer.dropEffect = 'move'
          setFolderDropTargetId(folder.id)
        }}
        onDragLeave={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFolderDropTargetId((current) => current === folder.id ? null : current)
        }}
        onDrop={(event) => {
          const serializedResources = event.dataTransfer.getData('application/x-explorer-resources')
          if (!serializedResources) return
          event.preventDefault()
          event.stopPropagation()
          try {
            const { keys } = JSON.parse(serializedResources) as { keys?: string[] }
            const resources = (keys || []).map((key) => explorerResourcesByKey.get(key)).filter((resource): resource is ExplorerResource => Boolean(resource))
            void moveBoardsToFolder(resources, folder.id)
          } catch { /* Ignore malformed drag data. */ }
          setFolderDropTargetId(null)
        }}
      >
        <button type="button" className="workspace-navigation-board-folder__title" onClick={toggleFolder} aria-label={`${folderExpanded ? 'Collapse' : 'Expand'} ${folder.name}`} aria-expanded={folderExpanded} aria-controls={contentsId}>
          <b data-overflow-name={folder.name}>{folder.name}</b>{folder.name === 'Project overview' && <em>Start here</em>}
        </button>
        <small>{folderBoardCount}</small>
        <button
          type="button"
          className="workspace-navigation-board-folder__expander"
          aria-label={`${folderExpanded ? 'Collapse' : 'Expand'} ${folder.name}`}
          aria-expanded={folderExpanded}
          aria-controls={contentsId}
          title={folderExpanded ? 'Collapse folder' : 'Expand folder'}
          onClick={toggleFolder}
        ><HeaderIcon path="m8 10 4 4 4-4" /></button>
      </div>
      {folderExpanded && <div id={contentsId} className="workspace-navigation-board-folder__contents">
        {childFolders.map(renderBoardFolder)}
        {folderBoards.map(renderExplorerBoard)}
      </div>}
    </section>
  }

  const renderUserItemFolder = (folder: (typeof modelObjectFolders)[number]): ReactNode => {
    const target: ExplorerContextTarget = { kind: 'itemFolder', value: folder }
    const builtin = folder.id === 'bpmn-processes'
    const folderItems = (builtin ? defaultBpmnProcesses.map(({ process }) => process) : folderableModelObjects.filter((item) => (
      item.folder_id === folder.id
      && !(item.object_type.startsWith('bpmn')
        && item.object_type !== 'bpmnContainer'
        && item.bpmn_process_model_object_id
        && bpmnProcessFolderById.get(item.bpmn_process_model_object_id) === folder.id)
      && !(item.object_type === 'activity'
        && item.timeline_ids?.some((timelineId) => timelineModelObjects.some((timeline) => timeline.timeline_id === timelineId && timeline.folder_id === folder.id)))
      && !(item.object_type === 'dbmlTable'
        && item.dbml_database_model_object_id
        && databaseFolderById.get(item.dbml_database_model_object_id) === folder.id)
      && !(item.object_type === 'dbmlTableGroup'
        && item.dbml_database_model_object_id
        && databaseFolderById.get(item.dbml_database_model_object_id) === folder.id)
    ))).sort(compareExplorerEntries)
    const childFolders = modelObjectFolders.filter((candidate) => builtin ? !candidate.parent_folder_id && candidate.root_group === 'bpmn' : candidate.parent_folder_id === folder.id).sort(compareFoldersByPurpose)
    const descendantIds = builtin ? childFolders.flatMap((child) => [child.id, ...modelObjectFolderDescendantIds(modelObjectFolders, child.id)]) : modelObjectFolderDescendantIds(modelObjectFolders, folder.id)
    const subtreeIds = new Set([folder.id, ...descendantIds])
    const loadedItemCount = folderableModelObjects.filter((item) => item.folder_id && subtreeIds.has(item.folder_id)).length
    // The server counts every filed item, including ones not loaded yet.
    const serverItemCount = modelObjectFolders.reduce((total, candidate) => total + (subtreeIds.has(candidate.id) ? candidate.item_count || 0 : 0), 0)
    const totalItemCount = (builtin ? defaultBpmnProcesses.length : 0) + Math.max(loadedItemCount, serverItemCount)
    const folderExpanded = expandedItemFolders.includes(folder.id)
    const toggleFolder = () => setExpandedItemFolders((current) => current.includes(folder.id) ? current.filter((key) => key !== folder.id) : [...current, folder.id])
    const contentsId = `workspace-navigation-item-folder-${folder.id}`
    const canEditFolder = canManageItemFolders && folder.effective_permission !== 'view' && folder.effective_permission !== 'none'
    const invalidDropTarget = !canEditFolder || draggingItemFolderId === folder.id
      || Boolean(builtin && draggingExplorerResource && selectedExplorerResources.some((resource) => resource.kind !== 'item' || resource.value.object_type !== 'bpmnContainer'))
      || Boolean(draggingItemFolderId && modelObjectFolderDescendantIds(modelObjectFolders, draggingItemFolderId).includes(folder.id))
      || Boolean(draggingExplorerResource && selectedExplorerResources.length && !selectedExplorerResources.every(canMoveExplorerResourceToFolder))
    return <section
      key={folder.id}
      data-testid="item-folder"
      data-folder-id={folder.id}
      data-resource-key={builtin ? undefined : explorerResourceKey(target)}
      className={`workspace-navigation-user-folder${folderDropTargetId === folder.id ? ' is-drop-target' : ''}${invalidDropTarget && (draggingItemFolderId || draggingExplorerResource) ? ' is-invalid-drop-target' : ''}`}
      onContextMenu={(event) => builtin ? openExplorerSectionContextMenu(event, { kind: 'section', section: 'bpmn', label: 'BPMN Processes' }) : openExplorerContextMenu(event, target)}
    >
      <div
        className="workspace-navigation-user-folder-header"
        onDragOver={(event) => {
          const movingResources = event.dataTransfer.types.includes('application/x-explorer-resources')
          if ((!event.dataTransfer.types.includes('application/x-model-object-folder') && !movingResources) || invalidDropTarget) return
          if (movingResources && selectedExplorerResources.length && !selectedExplorerResources.every(canMoveExplorerResourceToFolder)) return
          event.preventDefault()
          event.stopPropagation()
          event.dataTransfer.dropEffect = 'move'
          setFolderDropTargetId(folder.id)
        }}
        onDragLeave={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFolderDropTargetId((current) => current === folder.id ? null : current)
        }}
        onDrop={(event) => {
          if (invalidDropTarget) return
          const serializedResources = event.dataTransfer.getData('application/x-explorer-resources')
          if (serializedResources) {
            event.preventDefault()
            event.stopPropagation()
            try {
              const { keys } = JSON.parse(serializedResources) as { keys?: string[] }
              const resources = (keys || []).map((key) => explorerResourcesByKey.get(key)).filter((resource): resource is ExplorerResource => Boolean(resource))
              void moveExplorerResourcesToFolder(resources, folder.id)
            } catch { /* Ignore malformed drag data. */ }
            setFolderDropTargetId(null)
            return
          }
          const serialized = event.dataTransfer.getData('application/x-model-object-folder')
          if (!serialized || invalidDropTarget) return
          event.preventDefault()
          event.stopPropagation()
          try {
            const { folderId } = JSON.parse(serialized) as { folderId?: string }
            if (folderId) void moveItemFolder(folderId, folder.id)
          } catch { /* Ignore malformed external drag data. */ }
        }}
      >
        <h3><button
          className="workspace-navigation-item-folder"
          type="button"
          draggable={canEditFolder && !builtin}
          aria-expanded={folderExpanded}
          aria-controls={contentsId}
          aria-label={`${folder.name}, ${totalItemCount} ${totalItemCount === 1 ? 'item' : 'items'}, ${childFolders.length} nested ${childFolders.length === 1 ? 'folder' : 'folders'}`}
          onClick={toggleFolder}
          onDragStart={(event) => writeItemFolderDragData(event, folder)}
          onDragEnd={() => {
            setDraggingItemFolderId(null)
            setFolderDropTargetId(null)
          }}
        >
          <span><HeaderIcon path="M3.5 7.5h6l1.6 2H20.5v8.5a1.5 1.5 0 0 1-1.5 1.5H5a1.5 1.5 0 0 1-1.5-1.5zM3.5 7.5V6A1.5 1.5 0 0 1 5 4.5h4l1.5 2" /><b data-overflow-name={folder.name}>{folder.name}</b></span>
          <small title={`${totalItemCount} items in this folder tree`}>{totalItemCount}</small>
          <HeaderIcon path="m8 10 4 4 4-4" />
        </button></h3>
        <div className="workspace-navigation-folder-actions">
          <button type="button" className="workspace-navigation-folder-disclosure" aria-label={`${folderExpanded ? 'Collapse' : 'Expand'} ${folder.name}`} title={folderExpanded ? 'Collapse' : 'Expand'} onClick={toggleFolder}><HeaderIcon path="m8 10 4 4 4-4" /></button>
          {folder.id === rolesFolder?.id && canManageProjectUsers && <button type="button" aria-label="Connect role table" title="Connect role table" onClick={() => setShowRoleDictionarySetup(true)}>＋</button>}
          {folder.id === sharedDataFolder?.id && canAssignProjectUsers && <button type="button" aria-label="Add database" title="Add database" onClick={() => setShowDatabaseStart(true)}>＋</button>}
          {canEditFolder && !builtin && <><button type="button" aria-label={`Edit ${folder.name}`} title="Edit folder" onClick={() => setEditingItemFolder(folder)}>✎</button>
          <button type="button" aria-label={`Delete ${folder.name}`} title="Delete folder" onClick={() => void deleteItemFolder(folder)}>×</button></>}
        </div>
      </div>
      {folderExpanded && <div id={contentsId} className="workspace-navigation-item-folder__contents">
        {!!childFolders.length && <div className="workspace-navigation-user-folder-children">{childFolders.map(renderUserItemFolder)}</div>}
        {folderItems.map((item) => {
          if (bpmnProcessGroupsById.has(item.id)) return renderExplorerBpmnProcess(bpmnProcessGroupsById.get(item.id)!)
          if (timelineGroupsById.has(item.id)) return renderExplorerTimeline(timelineGroupsById.get(item.id)!)
          if (databaseGroupsById.has(item.id)) return renderExplorerDatabase(databaseGroupsById.get(item.id)!)
          return renderExplorerItem(item)
        })}
        {!childFolders.length && !folderItems.length && <p className="workspace-navigation-empty-folder">This folder is empty.</p>}
      </div>}
    </section>
  }

  const refresh = async () => {
    const result = await snapshotQuery.refetch({ throwOnError: true })
    if (result.data) store.actions.loadSnapshot(result.data)
    await modelObjectsQuery.refetch()
  }

  const offerLongTimelineRange = async (fresh: BoardSnapshot, timeline: Timeline) => {
    const schedules = fresh.timelineTasks.filter((item) => item.timeline_id === timeline.id)
    const milestoneIds = new Set(fresh.tasks.filter((task) => task.is_milestone).map((task) => task.id))
    const range = resolveRange(timeline, schedules, milestoneIds)
    const suggestion = suggestTimelineRange(range.start, range.finish)
    if (!suggestion) return
    const next = await dialogs.form({
      title: 'This timeline covers a long date range',
      message: `${timeline.name} currently runs from ${formatTimelineDate(suggestion.originalStart)} to ${formatTimelineDate(suggestion.originalFinish)} (${suggestion.dayCount} days). A shorter visible range keeps the canvas manageable; the suggested range shows the last ${SUGGESTED_TIMELINE_DAYS} days. Activities are not deleted.`,
      tone: 'info',
      confirmLabel: 'Clip visible range',
      cancelLabel: 'Keep full range',
      fields: [
        { name: 'start', label: 'Visible start date', type: 'date', value: suggestion.suggestedStart, required: true },
        { name: 'finish', label: 'Visible end date', type: 'date', value: suggestion.suggestedFinish, required: true },
      ],
    })
    if (!next) return
    if (next.finish < next.start) {
      await dialogs.alert({ title: 'The visible range was not changed', message: 'The end date must be on or after the start date.', tone: 'danger', confirmLabel: 'Close' })
      return
    }
    const historyBefore = store.actions.captureDataHistory()
    beginDataMutation()
    try {
      const canonical = await api.patchTimeline(timeline.id, {
        range_start: next.start,
        range_end: next.finish,
        display_config: { ...timeline.display_config, rangeMode: 'fixed' },
      })
      store.actions.updateTimeline(timeline.id, canonical)
      recordTimelineHistory(historyBefore, timeline.id)
    } catch (error) {
      await dialogs.alert({ title: 'The visible range was not changed', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      finishDataMutation()
    }
  }

  const placePendingInsert = (point: { x: number; y: number }): boolean => {
    const value = pendingInsert
    if (!value) return false
    setPendingInsert(null)

    if (value.kind === 'modelObjectReference') {
      placeModelObjectInstance(value.modelObject, point)
      return true
    }

    if (value.kind === 'modelObjectReferences') {
      const columns = Math.ceil(Math.sqrt(value.modelObjects.length))
      const rows = Math.ceil(value.modelObjects.length / columns)
      value.modelObjects.forEach((item, index) => {
        const column = index % columns
        const row = Math.floor(index / columns)
        placeModelObjectInstance(item, {
          x: point.x + (column - (columns - 1) / 2) * 190,
          y: point.y + (row - (rows - 1) / 2) * 130,
        })
      })
      store.$status.set(`Added ${value.modelObjects.length} database records`)
      return true
    }

    if (value.kind === 'boardReference') {
      placeBoardReferenceInstance(value.board, point)
      return true
    }

    if (value.kind === 'projectUserReference') {
      placeProjectUserInstance(value.projectUser, point)
      return true
    }

    if (value.kind === 'bpmnProcessInstance') {
      void placeBpmnProcessInstance(value.modelObject, point).catch((error: Error) => void dialogs.alert({
        title: 'BPMN process was not added', message: error.message, tone: 'danger', confirmLabel: 'Close',
      }))
      return true
    }

    if (value.kind === 'bpmnImport') {
      if (value.importKind === 'canonical') {
        if (!value.preview?.supported_for_commit) {
          void dialogs.alert({ title: 'BPMN was not imported', message: 'The server did not approve this file for canonical import under the selected error policy.', tone: 'danger', confirmLabel: 'Close' })
          return true
        }
        setBpmnImportSaving(true)
        setSyncStatus('saving')
        void api.commitBpmnImport(projectId, {
          xml: value.xml,
          imports: value.imports,
          selection: value.selection,
          error_policy: value.errorPolicy,
          destination: {
            kind: 'current_board', board_id: boardId, expected_board_revision: store.doc.board.revision,
            anchor: { x: point.x, y: point.y, layer_index: store.$activeLayer.get() },
          },
          target: { kind: 'new_process' },
        }).then(async (committed) => {
          const fresh = await api.snapshot(boardId)
          const freshBoard = preferredBoardFromSnapshot(fresh)
          applyingRemote.current = true
          store.actions.loadBoard(freshBoard)
          store.actions.loadSnapshot(fresh)
          applyingRemote.current = false
          baselineRef.current = clone(freshBoard)
          baseRevisionRef.current = fresh.board.revision
          queryClient.setQueryData(['board', boardId], fresh)
          await queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] })
          store.actions.setTool('select')
          store.actions.setSelection([committed.process_id])
          store.$status.set('Canonical BPMN definition imported')
          setSyncStatus('saved')
          setBpmnImportCompletion({
            kind: 'canonical', boardId, pageName: fresh.board.name, preview: value.preview, definitionId: committed.definition_id,
          })
          setShowBpmnImport(true)
        }).catch((error: Error) => {
          setSyncStatus('offline')
          void dialogs.alert({ title: 'BPMN was not imported', message: error.message, tone: 'danger', confirmLabel: 'Close' })
        }).finally(() => setBpmnImportSaving(false))
        return true
      }
      try {
        const imported = parseDrawioVisualXml(value.xml, {
          board: store.doc.board,
          centerX: point.x,
          centerY: point.y,
          layerIndex: store.$activeLayer.get(),
        })
        store.actions.createGraph(imported.nodes, imported.edges, imported.process.id)
        store.actions.setTool('select')
        store.$status.set(`Imported ${imported.report.elementCount} Draw.io shape${imported.report.elementCount === 1 ? '' : 's'} and ${imported.report.flowCount} connector${imported.report.flowCount === 1 ? '' : 's'}`)
        setBpmnImportCompletion({ kind: 'legacy_drawio_visual', boardId, pageName: store.doc.board.name, legacyReport: imported.report })
        setShowBpmnImport(true)
      } catch (error) {
        void dialogs.alert({ title: 'BPMN was not imported', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
      }
      return true
    }

    if (value.kind === 'timeline') {
      const existingTimelineIds = new Set(store.data.snapshot.timelines.map((timeline) => timeline.id))
      setSyncStatus('saving')
      void api.createTimelinePlacement(boardId, {
        name: value.text || 'Project timeline', x: point.x - 360, y: point.y - 160, width: 720, height: 320,
        layer_index: store.$activeLayer.get(),
        include_demo_items: value.includeDemoItems === true,
      }).then(async () => {
        const fresh = await api.snapshot(boardId)
        const board = preferredBoardFromSnapshot(fresh)
        applyingRemote.current = true
        store.actions.loadBoard(board)
        store.actions.loadSnapshot(fresh)
        applyingRemote.current = false
        baselineRef.current = clone(board)
        baseRevisionRef.current = fresh.board.revision
        queryClient.setQueryData(['board', boardId], fresh)
        await queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] })
        const addedTimeline = fresh.timelines.find((timeline) => !existingTimelineIds.has(timeline.id))
        if (addedTimeline) await offerLongTimelineRange(fresh, addedTimeline)
        setSyncStatus('saved')
      }).catch(async (error: Error) => {
        setSyncStatus('offline')
        await dialogs.alert({ title: 'Item was not added', message: error.message, tone: 'danger', confirmLabel: 'Close' })
      })
      return true
    }

    if (value.kind === 'dbmlDatabase') {
      let canonicalModelCreated = false
      void parseDbml(value.content).then(async (schema) => {
        const database = createDbmlDatabaseNode({
          boardId: store.doc.board.id,
          name: value.name,
          dialect: value.dialect,
          content: value.content,
          center: point,
          sortOrder: store.doc.board.order.length,
          layerIndex: store.$activeLayer.get(),
        })
        const boardWithDatabase = {
          ...store.doc.board,
          nodes: { ...store.doc.board.nodes, [database.id]: database },
          order: [...store.doc.board.order, database.id],
        }
        const graph = buildDbmlCanvasGraph({ board: boardWithDatabase, database, schema, content: value.content, preservePositions: false })
        Object.assign(database, graph.databasePatch)
        store.actions.createGraph([database, ...graph.nodes], graph.edges, database.id)
        store.actions.setTool('select')
        if (!value.liveInstance) return openDbmlEditor(database.id)
        store.$status.set('Saving imported database model…')
        setSyncStatus('saving')
        await flushCurrentBoard()
        const databaseModelObjectId = store.doc.board.nodes[database.id]?.model_object_id
        if (!databaseModelObjectId) throw new Error('The imported model could not be saved before attaching its live connection.')
        canonicalModelCreated = true
        store.$status.set('Attaching live database instance…')
        await api.createDatabaseInstance(projectId, { database_model_object_id: databaseModelObjectId, ...value.liveInstance })
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ['database-instances', projectId] }),
          queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] }),
        ])
        setDatabasesExpanded(true)
        store.actions.setSelection([database.id])
        store.$status.set('Database model imported and live instance connected')
        setSyncStatus('saved')
        openDbmlEditor(database.id, null, 'instances')
      }).catch((error: Error) => {
        setSyncStatus(canonicalModelCreated ? 'saved' : 'offline')
        void dialogs.alert({
          title: canonicalModelCreated ? 'The model was imported, but the instance was not connected' : 'Database was not added',
          message: canonicalModelCreated ? `${error.message} The canonical model remains on the canvas; you can retry the connection from its instance menu.` : error.message,
          tone: 'danger', confirmLabel: 'Close',
        })
      })
      return true
    }

    if (value.kind === 'icon' && value.stockItem && value.semanticIntent === 'model_object_placement') {
      beginDataMutation()
      void api.createModelObject(projectId, {
        name: value.text,
        object_type: 'item',
        icon: value.stockItem.glyph,
        node_shape: 'rounded_rectangle',
        fill_color: '#101c2d',
        border_color: theme.palette[3],
        text_color: '#e2e8f0',
      }).then((item) => {
        queryClient.setQueryData<ModelObject[]>(['model-objects', projectId], (current = []) => [
          ...current.filter((candidate) => candidate.id !== item.id), item,
        ])
        placeModelObjectInstance(item, point)
        store.$status.set(`Created and placed reusable item ${item.name}`)
      }).catch((error: Error) => {
        setSyncStatus('offline')
        void dialogs.alert({ title: 'Reusable item was not added', message: error.message, tone: 'danger', confirmLabel: 'Close' })
      }).finally(finishDataMutation)
      return true
    }

    if (value.kind === 'bpmnContainer') {
      const { process, lanes } = buildStarterBpmnProcess({
        boardId: store.doc.board.id,
        label: value.text || 'BPMN Process Map',
        participantName: value.participantName || 'Participant',
        centerX: point.x,
        centerY: point.y,
        sortOrder: store.doc.board.order.length,
        layerIndex: store.$activeLayer.get(),
      })
      store.actions.createNodes([process, ...lanes], process.id)
      setBpmnContentInitialKind('bpmnTask')
      setBpmnContentLaneDraft(null)
      setBpmnContentContainerId(process.id)
      return true
    }

    if (value.kind === 'orgChart') {
      setSyncStatus('saving')
      void (async () => {
        beginDataMutation()
        const created: ModelObject[] = []
        const roleDefinitions = [
          { name: 'Chief Executive', icon: 'CE', fill_color: '#172033' },
          { name: 'Operations Lead', icon: 'OL', fill_color: '#12303a' },
          { name: 'Technology Lead', icon: 'TL', fill_color: '#1e2d4f' },
          { name: 'Finance Lead', icon: 'FL', fill_color: '#33264a' },
        ]
        try {
          for (const role of roleDefinitions) created.push(await api.createModelObject(projectId, {
            name: role.name, object_type: 'role', icon: role.icon, node_shape: 'rounded_rectangle',
            fill_color: role.fill_color, border_color: '#67e8f9', text_color: '#e2e8f0',
          }))
          const graph = buildStarterOrgChart({
            board: store.doc.board, name: value.text || 'Organisation chart', center: point,
            roles: created, layerIndex: store.$activeLayer.get(),
          })
          store.actions.createGraph([graph.container, ...graph.nodes], graph.edges, graph.container.id)
          queryClient.setQueryData<ModelObject[]>(['model-objects', projectId], (current = []) => [
            ...current,
            ...created.filter((item) => !current.some((candidate) => candidate.id === item.id)),
          ])
          store.$status.set(`Created organisation chart with ${created.length} reusable roles`)
        } catch (error) {
          await Promise.allSettled(created.map((item) => api.deleteModelObject(projectId, item.id)))
          setSyncStatus('offline')
          await dialogs.alert({ title: 'Organisation chart was not added', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
        } finally {
          finishDataMutation()
        }
      })()
      return true
    }

    if (value.kind === 'card') {
      const width = 300
      const height = 180
      const cardId = crypto.randomUUID()
      store.actions.createNode({
        id: cardId, board_id: store.doc.board.id, node_type: 'rect',
        x: point.x - width / 2, y: point.y - height / 2, width, height,
        style: { fill: '#121621', stroke: '#2b3144', textColor: '#e9ecf5', cornerRadius: 14 },
        label: {
          text: value.text, anchor: 'inside', fontSize: 20, fontWeight: 'bold', textAlign: 'left', verticalAlign: 'top',
          ...(value.subtitle ? { subtitle: value.subtitle } : {}),
        },
        layer_index: store.$activeLayer.get(), lift: 0, parent_node_id: null, locked: false, hidden: false,
        payload: {}, sort_order: store.doc.board.order.length, revision: 0,
      })
      store.actions.setSelection([cardId])
      return true
    }

    const dimensions = value.customShape ? { width: value.customShape.width, height: value.customShape.height }
      : value.kind === 'container' ? { width: 420, height: 260 }
      : value.kind === 'code' ? { width: 300, height: 170 }
        : value.kind === 'image' ? { width: 260, height: 180 }
          : { width: 120, height: 94 }
    const id = crypto.randomUUID()
    store.actions.createNode({
      id, board_id: store.doc.board.id, node_type: value.kind,
      x: point.x - dimensions.width / 2, y: point.y - dimensions.height / 2,
      ...dimensions,
      style: { fill: value.kind === 'code' ? '#070d17' : '#172033', ...(value.customShape ? { fillOpacity: 0 } : {}), stroke: value.stockItem ? theme.palette[3] : '#475569', textColor: value.kind === 'code' ? '#d1fae5' : '#e2e8f0' },
      label: { text: value.kind === 'image' ? (value.customShape?.label || 'Image') : value.text, anchor: value.kind === 'container' ? 'header' : value.kind === 'icon' ? 'center' : 'inside', fontSize: value.kind === 'icon' ? 14 : 14, ...(value.kind === 'icon' ? { rotation: 0 } : {}) },
      layer_index: store.$activeLayer.get(), lift: 0, parent_node_id: null, locked: false, hidden: false,
      payload: value.kind === 'image' ? {
        src: value.src,
        ...(value.customShape ? {
          canvasCustomShape: true,
          customShapeKey: value.customShape.key,
          customShapeCategory: value.customShape.category,
          sourceUrl: value.customShape.sourceUrl,
        } : {}),
      }
        : value.stockItem ? {
          icon: value.stockItem.glyph,
          stockItemKey: value.stockItem.key,
          stockItemCategory: value.stockItem.category,
          canvasStockItem: true,
          canvasAnnotation: true,
        }
          : value.kind === 'code' ? { code: value.text } : {},
      sort_order: store.doc.board.order.length, revision: 0,
    })
    return true
  }
  placePendingInsertRef.current = placePendingInsert

  const handleExternalFileDrop = async (files: File[], point: { x: number; y: number }) => {
    if (!canAssignProjectUsers || snapshot.access?.board === 'view') {
      await dialogs.alert({
        title: 'Files cannot be added here',
        message: 'This canvas is read-only. Ask a project editor to add the BPMN diagram or image.',
        tone: 'danger',
        confirmLabel: 'Close',
      })
      return
    }
    if (files.length !== 1) {
      await dialogs.alert({
        title: 'Drop one file at a time',
        message: 'Choose one BPMN diagram or one image for each canvas drop.',
        tone: 'danger',
        confirmLabel: 'Close',
      })
      return
    }

    const file = files[0]
    const lowerName = file.name.toLowerCase()
    if (/\.(?:bpmn|xml)$/.test(lowerName)) {
      contextInsertPointRef.current = null
      setPendingInsert(null)
      setShowInsert(false)
      setBpmnImportCompletion(null)
      setInitialBpmnImportFile(file)
      setShowBpmnImport(true)
      return
    }

    if (/\.(?:png|jpe?g|gif|webp)$/.test(lowerName)) {
      try {
        const src = await readSafeImageDataUrl(file)
        contextInsertPointRef.current = point
        setPendingInsert({ kind: 'image', text: file.name.replace(/\.[^.]+$/, '') || 'Image', src })
        store.actions.setTool('select')
      } catch (reason) {
        contextInsertPointRef.current = null
        await dialogs.alert({
          title: 'Image was not added',
          message: (reason as Error).message,
          tone: 'danger',
          confirmLabel: 'Close',
        })
      }
      return
    }

    await dialogs.alert({
      title: 'Unsupported canvas file',
      message: 'Drop a `.bpmn` or `.xml` BPMN diagram, or a PNG, JPEG, GIF, or WebP image.',
      tone: 'danger',
      confirmLabel: 'Close',
    })
  }

  const openBpmnContent = (containerId: string) => {
    setBpmnContentAdoptLaneIds([])
    const node = store.doc.board.nodes[containerId]
    if (!node || !isBpmnNode(node)) return
    const structural = ['bpmnContainer', 'bpmnPool', 'bpmnLane', 'bpmnSubProcess'].includes(node.node_type)
      ? node
      : node.parent_node_id && ['bpmnContainer', 'bpmnPool', 'bpmnLane', 'bpmnSubProcess'].includes(store.doc.board.nodes[node.parent_node_id]?.node_type)
        ? store.doc.board.nodes[node.parent_node_id]
        : bpmnProcessForNode(store.doc.board, node)
    if (structural) {
      setBpmnContentSource(null)
      setBpmnContentInitialKind('bpmnTask')
      setBpmnContentLaneDraft(null)
      setBpmnContentContainerId(structural.id)
    }
  }

  const bpmnElementSaveOptions: SaveBpmnElementOptions = {
      store, projectId, boardId,
      canEdit: snapshot.access?.board !== 'view' && currentProjectUser?.role !== 'viewer',
      getBoardRevision: () => baseRevisionRef.current,
      flushCurrentBoard, reloadCurrentBoard,
      applyCanonicalResult: (result, captured) => {
        lastProjectSequenceRef.current = Math.max(lastProjectSequenceRef.current, result.project_sequence || 0)
        if (result.board_revision < Math.max(baseRevisionRef.current, store.doc.board.revision, store.data.snapshot.board.revision)) return true
        if (!baselineRef.current) return false
        applyingRemote.current = true
        try {
          const applied = applyBpmnSaveReceipt(store, baselineRef.current, captured, result)
          if (applied) baseRevisionRef.current = result.board_revision
          return applied
        } finally { applyingRemote.current = false }
      },
      afterCanonicalSave: async () => {
        window.setTimeout(() => {
          void queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] })
          void queryClient.invalidateQueries({ queryKey: ['project-versions', projectId] })
        }, 0)
      },
    }
  bpmnEditOptionsRef.current = bpmnElementSaveOptions

  function ensureBpmnRecovery(send: typeof import('./canvas/bpmnElementEdit').sendPendingBpmnElementEdit) {
    const recoveryStore = bpmnEditOptionsRef.current?.store
    if (!recoveryStore || recoveryStore !== store) throw new Error('Reopen this board to recover its BPMN edits.')
    if (bpmnEditRecoveryRef.current?.store === recoveryStore) return bpmnEditRecoveryRef.current
    bpmnEditRecoveryRef.current?.dispose()
    const recovery = createBpmnEditRecovery({ store: recoveryStore, projectId, boardId, key: `${unsavedCanvasKey}:bpmn`,
      send: (entry, beforeRequest, current) => {
        assertAuthSession(editingSession)
        const options = bpmnEditOptionsRef.current
        if (!options || options.store !== recoveryStore) throw new Error('Reopen this board to save its pending BPMN edits.')
        return send(options, entry, beforeRequest, current)
      },
      onState: state => {
        if (authSessionRevision() !== editingSession) return
        setBpmnRecoveryNotice(state)
        if (state.state === 'saved' && (saving.current || baselineRef.current && classifyBoardSyncChanges(baselineRef.current, recoveryStore.doc.board).hasAnyChanges)) return
        const status = state.state === 'attention' ? 'save failed' : state.state
        syncStatusRef.current = status
        setSyncStatus(status)
        recoveryStore.$status.set(state.message)
      },
    })
    bpmnEditRecoveryRef.current = recovery
    return recovery
  }

  const saveBpmnElement = async (nodeId: string, edit: BpmnElementEdit) => {
    assertAuthSession(editingSession)
    const { saveBpmnElementEdit, sendPendingBpmnElementEdit } = await import('./canvas/bpmnElementEdit')
    assertAuthSession(editingSession)
    syncStatusRef.current = 'saving'
    setSyncStatus('saving')
    try {
    const recovery = ensureBpmnRecovery(sendPendingBpmnElementEdit)
    await saveBpmnElementEdit({ ...bpmnElementSaveOptions, recovery }, nodeId, edit)
    if (recovery.pending().length || saving.current || baselineRef.current && classifyBoardSyncChanges(baselineRef.current, store.doc.board).hasAnyChanges) return
    syncStatusRef.current = 'saved'
    setSyncStatus('saved')
    } catch (error) {
      assertAuthSession(editingSession)
      if (error instanceof BpmnEditQueuedError && error.retryable) return
      syncStatusRef.current = 'save failed'
      setSyncStatus('save failed')
      store.$status.set('Your proposed edit is still shown. Correct it or retry in the editor to save it.')
      throw error
    }
  }

  const renameBpmnElement = (nodeId: string, name: string) => {
    const stored = store.doc.board.nodes[nodeId]
    if (!stored) return
    const node = { ...stored, ...store.$nodeEditPreviews.get()[nodeId] }
    const subtype = node.node_type === 'bpmnTask' ? String(node.payload.bpmn_task_type || 'task')
      : node.node_type === 'bpmnGateway' ? String(node.payload.bpmn_gateway_type || 'exclusive')
        : node.node_type.includes('Event') ? String(node.payload.bpmn_event_definition || '') : ''
    void saveBpmnElement(nodeId, { nodeType: node.node_type as BpmnElementEdit['nodeType'], name, subtype }).catch((error: Error) => {
      void dialogs.alert({ title: 'BPMN element was not changed', message: error.message, tone: 'danger', confirmLabel: 'Close' })
    })
  }

  const insertBpmnLane = (containerId: string, label: string, source: ModelObject | null = null) => {
    const container = store.doc.board.nodes[containerId]
    if (!container || !['bpmnContainer', 'bpmnPool'].includes(container.node_type)) return
    const lane = nextBpmnLane(store.doc.board, container, label)
    lane.source_model_object_id = source?.id || null
    const actorBinding = source ? businessRoleActorBinding(source) : null
    if (actorBinding) lane.payload = { ...lane.payload, bpmn_actor_binding: actorBinding }
    const process = bpmnProcessForNode(store.doc.board, container)
    store.actions.createNode(lane)
    if (process) store.actions.reflowBpmnStructure(process.id, true)
    if (source) warnIfMixedVisibility([source.id])
  }

  const bpmnLaneForNode = (node: CanvasNode | null): CanvasNode | null => {
    let current = node
    const visited = new Set<string>()
    while (current && !visited.has(current.id)) {
      if (current.node_type === 'bpmnLane') return current
      visited.add(current.id)
      current = current.parent_node_id ? store.doc.board.nodes[current.parent_node_id] || null : null
    }
    return null
  }

  const replaceLaneBusinessRole = async (lane: CanvasNode, item: ModelObject) => {
    const currentBinding = laneActorBinding(lane)
    const replacement = businessRoleActorBinding(item, currentBinding?.application_roles || [])
    if (!replacement) return false
    const actorBinding = { ...replacement, mapping_state: 'needs_review' as const }
    const confirmed = await dialogs.confirm({
      title: `Use ${item.name} for this lane?`,
      message: 'The lane contents and assigned application roles will be preserved.',
      confirmLabel: 'Replace business role', cancelLabel: 'Cancel', tone: 'info',
    })
    if (!confirmed) return false
    await saveBpmnElement(lane.id, { nodeType: 'bpmnLane', name: item.name, subtype: '', actorBinding })
    store.actions.updateNode(lane.id, { source_model_object_id: item.id })
    warnIfMixedVisibility([item.id])
    return true
  }

  const addLaneApplicationRole = async (lane: CanvasNode, item: ModelObject) => {
    const currentBinding = laneActorBinding(lane)
    if (!currentBinding || currentBinding.actor_kind !== 'human' || !currentBinding.primary_business_role) {
      await dialogs.alert({ title: 'Choose a business-role lane', message: 'Application roles can be assigned only to a lane that has a business role.', tone: 'info', confirmLabel: 'Close' })
      return false
    }
    const role = applicationRoleBinding(item, currentBinding.application_roles.length)
    if (!role) return false
    if (currentBinding.application_roles.some((candidate) => candidate.role_key === role.role_key || candidate.source_reference?.model_object_id === item.id)) {
      await dialogs.alert({ title: 'Role already assigned', message: `${item.name} is already assigned to this lane.`, tone: 'info', confirmLabel: 'Close' })
      return false
    }
    await saveBpmnElement(lane.id, {
      nodeType: 'bpmnLane', name: lane.label.text || currentBinding.primary_business_role.name, subtype: '',
      actorBinding: { ...currentBinding, mapping_state: 'needs_review', application_roles: [...currentBinding.application_roles, role] },
    })
    warnIfMixedVisibility([item.id])
    return true
  }

  const addLaneApplicationRoles = async (lane: CanvasNode, items: ModelObject[]) => {
    const currentBinding = laneActorBinding(lane)
    if (!currentBinding || currentBinding.actor_kind !== 'human' || !currentBinding.primary_business_role) {
      await dialogs.alert({ title: 'Choose a business-role lane', message: 'Application roles can be assigned only to a lane that has a business role.', tone: 'info', confirmLabel: 'Close' })
      return false
    }
    const existingKeys = new Set(currentBinding.application_roles.map((role) => role.role_key))
    const additions = []
    for (const item of items) {
      const role = applicationRoleBinding(item, currentBinding.application_roles.length + additions.length)
      if (!role || existingKeys.has(role.role_key)) continue
      existingKeys.add(role.role_key)
      additions.push(role)
    }
    if (!additions.length) {
      await dialogs.alert({ title: 'Roles already assigned', message: 'Every selected application role is already assigned to this lane.', tone: 'info', confirmLabel: 'Close' })
      return false
    }
    await saveBpmnElement(lane.id, {
      nodeType: 'bpmnLane', name: lane.label.text || currentBinding.primary_business_role.name, subtype: '',
      actorBinding: { ...currentBinding, mapping_state: 'needs_review', application_roles: [...currentBinding.application_roles, ...additions] },
    })
    warnIfMixedVisibility(items.map((item) => item.id))
    return true
  }

  const addBpmnLane = (containerId: string) => {
    const requested = store.doc.board.nodes[containerId]
    const container = requested?.node_type === 'bpmnLane' && requested.parent_node_id ? store.doc.board.nodes[requested.parent_node_id] : requested
    if (!container || !['bpmnContainer', 'bpmnPool'].includes(container.node_type)) return
    setBpmnContentSource(null)
    setBpmnContentInitialKind('bpmnLane')
    setBpmnContentLaneDraft(null)
    setBpmnContentContainerId(container.id)
  }

  const addBpmnContent = async (containerId: string, value: BpmnContentValue) => {
    const container = store.doc.board.nodes[containerId]
    const parent = store.doc.board.nodes[value.parentId]
    const process = bpmnProcessForNode(store.doc.board, container)
    if (!container || !parent || !process) return
    if (value.kind === 'bpmnPool') {
      const { saveBpmnPool } = await import('./canvas/bpmnPoolSave')
      await saveBpmnPool({ store, projectId, boardId,
        canEdit: snapshot.access?.board !== 'view' && currentProjectUser?.role !== 'viewer',
        getBoardRevision: () => baseRevisionRef.current,
        flushCurrentBoard, reloadCurrentBoard,
        afterCanonicalSave: async () => {
          void queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] })
          void queryClient.invalidateQueries({ queryKey: ['project-versions', projectId] })
        },
      }, process.id, value.label, value.adoptLaneIds)
      setBpmnContentContainerId(null)
      setBpmnContentSource(null)
      setBpmnContentInitialKind('bpmnTask')
      setBpmnContentLaneDraft(null)
      setBpmnContentAdoptLaneIds([])
      return
    }
    const contentPayload = value.payload
    if (value.kind === 'bpmnLane') {
      if (!['bpmnContainer', 'bpmnPool'].includes(parent.node_type)) return
      insertBpmnLane(parent.id, value.label, value.source)
      setBpmnContentContainerId(null)
      setBpmnContentSource(null)
      setBpmnContentInitialKind('bpmnTask')
      setBpmnContentLaneDraft(null)
      return
    }
    const siblings = Object.values(store.doc.board.nodes).filter((node) => node.parent_node_id === parent.id && !['bpmnLane', 'bpmnPool'].includes(node.node_type))
    const row = Math.floor(siblings.length / 3)
    const column = siblings.length % 3
    const node = makeBpmnNode({
      boardId: store.doc.board.id,
      kind: value.kind,
      label: value.label,
      x: parent.x + BPMN_LANE_CONTENT_LEFT_INSET + column * 190,
      y: parent.y + (parent.node_type === 'bpmnLane' ? 32 : BPMN_LANE_START_Y) + row * 120,
      parentId: parent.id,
      processId: process.id,
      laneId: parent.node_type === 'bpmnLane' ? parent.id : null,
      sortOrder: store.doc.board.order.length,
      payload: contentPayload,
      layerIndex: process.layer_index,
    })
    node.source_model_object_id = value.source?.id || null
    {
      const requiredWidth = node.x + node.width + 20 - parent.x
      const requiredHeight = node.y + node.height + 20 - parent.y
      if (requiredWidth > parent.width || requiredHeight > parent.height) {
        store.actions.updateNode(parent.id, { width: Math.max(parent.width, requiredWidth), height: Math.max(parent.height, requiredHeight) })
      }
      const processRequiredWidth = node.x + node.width + 24 - process.x
      const processRequiredHeight = node.y + node.height + 24 - process.y
      if (processRequiredWidth > process.width || processRequiredHeight > process.height) {
        store.actions.updateNode(process.id, { width: Math.max(process.width, processRequiredWidth), height: Math.max(process.height, processRequiredHeight) })
      }
    }
    store.actions.createNode(node)
    if (value.source) warnIfMixedVisibility([value.source.id])
    setBpmnContentContainerId(null)
    setBpmnContentSource(null)
    setBpmnContentInitialKind('bpmnTask')
    setBpmnContentLaneDraft(null)
    store.actions.setSelection([node.id])
  }

  const autoLayoutBpmn = async (containerId: string) => {
    const process = bpmnProcessForNode(store.doc.board, store.doc.board.nodes[containerId])
    if (!process) return
    const governed = isGovernedBpmnProcess(store.data.snapshot, process)
    const lockedCount = [process, ...nodeDescendants(store.doc.board, process.id)].filter((node) => node.locked).length
    let includeLocked = false
    if (lockedCount) {
      const choice = await dialogs.choose({
        title: `${lockedCount} locked BPMN element${lockedCount === 1 ? '' : 's'}`,
        message: 'Choose whether auto layout may reposition locked elements. Their locked state will be preserved.',
        choices: [
          { value: 'all', label: 'Move all elements', description: 'Lay out the complete process and preserve every lock.' },
          { value: 'unlocked', label: 'Keep locked elements fixed', description: 'Lay out the remaining elements around the locked positions.' },
        ],
        cancelLabel: 'Cancel',
      })
      if (!choice) return
      includeLocked = choice === 'all'
    }
    const changed = store.actions.autoLayoutBpmn(process.id, includeLocked, governed)
    store.$status.set(changed
      ? governed ? 'Canonical BPMN auto layout applied and saving' : 'BPMN auto layout applied'
      : 'BPMN layout is already organised')
  }

  const repairBpmnSpacing = (containerId: string) => {
    const process = bpmnProcessForNode(store.doc.board, store.doc.board.nodes[containerId])
    if (!process) return
    const repair = calculateBpmnSpacingRepair(store.doc.board, process.id)
    if (repair.blockedIds.length) {
      store.$status.set('Unlock the affected BPMN elements before repairing their spacing')
      return
    }
    const changed = store.actions.repairBpmnSpacing(process.id)
    store.$status.set(changed ? 'BPMN header spacing repaired and saving' : 'BPMN header spacing is already clear')
  }

  const validateBpmn = async (processId: string) => {
    const runId = ++bpmnValidationRunRef.current
    const settle = (next: BpmnValidationRun) => setBpmnValidation(current => current?.runId === runId ? next : current)
    setBpmnValidation({ processId, runId, phase: 'checking' })
    let releaseBpmnEdits = () => {}
    try {
      assertAuthSession(editingSession)
      await flushCurrentBoard()
      assertAuthSession(editingSession)
      releaseBpmnEdits = await bpmnEditRecoveryRef.current?.holdForValidation(processId) || (() => {})
      assertAuthSession(editingSession)
      const process = store.doc.board.nodes[processId]
      const definition = (store.data.snapshot.bpmnDefinitions || []).find(item => item.processModelObjectId === process?.model_object_id)
      const captured = structuredClone(store.doc.board)
      const result = definition ? await validateBpmnDraft(projectId, definition.id, boardId, processId) : null
      assertAuthSession(editingSession)
      if (result?.validated) {
        applyingRemote.current = true
        try {
          if (baselineRef.current && applyBpmnSaveReceipt(store, baselineRef.current, captured, result)) baseRevisionRef.current = result.board_revision
        } finally { applyingRemote.current = false }
        lastProjectSequenceRef.current = Math.max(lastProjectSequenceRef.current, result.project_sequence || 0)
        void queryClient.invalidateQueries({ queryKey: ['project-versions', projectId] })
        void queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] })
      }
      releaseBpmnEdits()
      settle({ processId, runId, phase: 'done', savedProcess: !result ? 'not_checked' : result.validated ? 'validated' : 'needs_attention' })
    } catch (error) {
      releaseBpmnEdits()
      if (authSessionRevision() !== editingSession) { setBpmnValidation(current => current?.runId === runId ? null : current); return }
      settle({ processId, runId, phase: 'failed', message: (error as Error).message || 'Your saved drafts are still available. Try again.' })
    }
  }

  const exportBpmn = async (processId: string) => {
    try {
      const process = bpmnProcessForNode(store.doc.board, store.doc.board.nodes[processId])
      const definition = process?.model_object_id
        ? (snapshot.bpmnDefinitions || []).find((candidate) => candidate.processModelObjectId === process.model_object_id)
        : undefined
      if (!process || !definition) throw new Error('This canvas diagram has no current canonical BPMN definition. Repair or re-import it before exporting standard BPMN XML.')
      const exported = await api.exportBpmnDefinition(projectId, definition.id)
      downloadCanonicalBpmnXml(exported.blob, exported.fileName)
      store.$status.set('Canonical BPMN XML exported')
    } catch (error) {
      void dialogs.alert({ title: 'BPMN was not exported', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const exportBpmnPdf = async (processId: string) => {
    try {
      const blocking = validateBpmnProcess(store.doc.board, processId).filter((issue) => issue.severity === 'error')
      if (blocking.length) {
        void dialogs.alert({
          title: 'BPMN PDF was not exported',
          message: `Resolve ${blocking.length} validation error${blocking.length === 1 ? '' : 's'} before export.\n\n${blocking.map((issue) => `• ${issue.message}`).join('\n')}`,
          tone: 'danger',
          confirmLabel: 'Close',
        })
        return
      }
      await flushCurrentBoard()
      if (baselineRef.current && classifyBoardSyncChanges(baselineRef.current, store.doc.board).hasAnyChanges) throw new Error('The latest canvas changes could not be saved. Check your connection and try again.')
      const { downloadBpmnPdf } = await import('./canvas/bpmnPdfExport')
      await downloadBpmnPdf(store.doc.board, processId)
      store.$status.set('BPMN PDF exported')
    } catch (error) {
      void dialogs.alert({ title: 'BPMN PDF was not exported', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const addOrgChartRole = async (anchorId: string) => {
    const anchor = store.doc.board.nodes[anchorId]
    const container = orgChartContainerForNode(store.doc.board, anchor)
    if (!container) return
    const values = await dialogs.form({
      title: isOrgChartRole(anchor) ? `Add a role reporting to ${anchor.label.text || 'this role'}` : 'Add a top-level role',
      message: 'The role becomes a reusable Model Explorer item; this chart stores only its placement and reporting line.',
      confirmLabel: 'Add role', cancelLabel: 'Cancel',
      fields: [{ name: 'name', label: 'Role name', value: 'New role', required: true }],
    })
    const name = values?.name.trim()
    if (!name) return
    setSyncStatus('saving')
    let item: ModelObject | null = null
    beginDataMutation()
    try {
      const initials = name.split(/\s+/).slice(0, 2).map((part) => part[0]).join('').toUpperCase() || 'R'
      item = await api.createModelObject(projectId, {
        name, object_type: 'role', icon: initials, node_shape: 'rounded_rectangle',
        fill_color: '#172033', border_color: '#67e8f9', text_color: '#e2e8f0',
      })
      const node = makeOrgChartRoleNode(item, {
        boardId: store.doc.board.id, containerId: container.id,
        point: isOrgChartRole(anchor) ? { x: anchor.x + anchor.width / 2, y: anchor.y + 190 } : { x: container.x + container.width / 2, y: container.y + 120 },
        layerIndex: container.layer_index, sortOrder: store.doc.board.order.length,
      })
      const edge = isOrgChartRole(anchor) ? makeOrgChartReportingEdge(store.doc.board.id, anchor.id, node.id, store.doc.board.order.length + 1) : null
      if (!store.actions.createOrgChartRole(node, edge, container.id)) throw new Error('The organisation chart is locked or no longer available.')
      queryClient.setQueryData<ModelObject[]>(['model-objects', projectId], (current = []) => current.some((candidate) => candidate.id === item!.id) ? current : [...current, item!])
      store.$status.set(`Added reusable role ${item.name}`)
    } catch (error) {
      if (item) await api.deleteModelObject(projectId, item.id).catch(() => undefined)
      setSyncStatus('offline')
      await dialogs.alert({ title: 'Role was not added', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      finishDataMutation()
    }
  }

  const autoLayoutOrgChart = (nodeId: string) => {
    const container = orgChartContainerForNode(store.doc.board, store.doc.board.nodes[nodeId])
    if (container && store.actions.autoLayoutOrgChart(container.id)) store.$status.set('Organisation chart laid out top to bottom')
  }

  const importBpmn = async (request: BpmnImportRequest): Promise<BpmnImportCompletion | null> => {
    setInitialBpmnImportFile(null)
    if (request.destination === 'canvas') {
      setPendingInsert({
        kind: 'bpmnImport',
        importKind: request.kind,
        text: request.fileName.replace(/\.(bpmn|xml|drawio)$/i, '') || 'Imported BPMN process',
        xml: request.xml,
        preview: request.preview,
        errorPolicy: request.errorPolicy,
        selection: request.selection,
        imports: request.imports,
        legacyReport: request.legacyReport,
      })
      setBpmnImportCompletion(null)
      setShowBpmnImport(false)
      store.actions.setTool('select')
      return null
    }

    if (request.kind === 'canonical') {
      if (!request.preview?.supported_for_commit) throw new Error('The server did not approve this file for canonical import under the selected error policy.')
      let targetPageName = request.newPageName || 'Imported BPMN process'
      let destination: Parameters<typeof api.commitBpmnImport>[1]['destination']
      if (request.destination === 'new') {
        destination = { kind: 'new_board', name: targetPageName }
      } else {
        if (!request.targetBoardId) throw new Error('Choose a page for this import.')
        const targetSnapshot = await api.snapshot(request.targetBoardId)
        targetPageName = targetSnapshot.board.name
        destination = {
          kind: 'existing_board', board_id: request.targetBoardId, expected_board_revision: targetSnapshot.board.revision,
        }
      }
      const committed = await api.commitBpmnImport(projectId, {
        xml: request.xml,
        imports: request.imports,
        selection: request.selection,
        error_policy: request.errorPolicy,
        destination,
        target: { kind: 'new_process' },
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['boards', projectId] }),
        queryClient.invalidateQueries({ queryKey: ['board', committed.board_id] }),
        queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] }),
      ])
      return {
        kind: 'canonical', boardId: committed.board_id, pageName: targetPageName,
        preview: request.preview, definitionId: committed.definition_id,
      }
    }

    let targetBoardId = request.targetBoardId
    let targetPageName = boardsQuery.data?.find((candidate) => candidate.id === targetBoardId)?.name || 'selected page'
    if (request.destination === 'new') {
      const created = await api.createBoard({ project_id: projectId, name: request.newPageName || 'Imported BPMN process' })
      targetBoardId = created.id
      targetPageName = created.name
      await queryClient.invalidateQueries({ queryKey: ['boards', projectId] })
    }
    if (!targetBoardId) throw new Error('Choose a page for this import.')

    const targetSnapshot = await api.snapshot(targetBoardId)
    const targetBoard = preferredBoardFromSnapshot(targetSnapshot)
    targetPageName = targetSnapshot.board.name
    const imported = parseDrawioVisualXml(request.xml, {
      board: targetBoard,
      centerX: Number(targetBoard.camera.focusX) || 0,
      centerY: Number(targetBoard.camera.focusY) || 0,
      layerIndex: 0,
    })
    const mergedBoard = clone(targetBoard)
    for (const node of imported.nodes) mergedBoard.nodes[node.id] = node
    for (const edge of imported.edges) mergedBoard.edges[edge.id] = edge
    mergedBoard.order.push(...imported.nodes.map((node) => node.id), ...imported.edges.map((edge) => edge.id))
    const operations = diffBoards(targetBoard, mergedBoard)
    await api.boardOperations(targetBoardId, {
      clientRequestId: crypto.randomUUID(),
      baseRevision: targetSnapshot.board.revision,
      operations,
    })
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['board', targetBoardId] }),
      queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] }),
    ])
    return { kind: 'legacy_drawio_visual', boardId: targetBoardId, pageName: targetPageName, legacyReport: imported.report }
  }

  const beginDataMutation = () => {
    pendingDataMutations.current += 1
    localDataEditAt.current = Date.now()
  }

  const finishDataMutation = () => {
    pendingDataMutations.current = Math.max(0, pendingDataMutations.current - 1)
    localDataEditAt.current = Date.now()
  }

  const assignProjectUser = async (taskId: string, projectUser: ProjectUser, responsibility: string, changedTimelineId?: string) => {
    const historyBefore = store.actions.captureDataHistory()
    const optimistic = {
      id: `local-${crypto.randomUUID()}`,
      task_id: taskId,
      user_id: projectUser.user_id,
      subject_key: `user:${projectUser.user_id}`,
      subject_label: projectUser.display_name,
      responsibility,
    }
    store.actions.addAssignment(optimistic)
    beginDataMutation()
    try {
      const saved = await api.createAssignment(taskId, {
        user_id: projectUser.user_id,
        subject_key: optimistic.subject_key,
        subject_label: projectUser.display_name,
        responsibility,
      })
      store.actions.removeAssignment(optimistic.id)
      store.actions.addAssignment(saved)
      const historyTimelineId = changedTimelineId || store.data.snapshot.timelineTasks.find((item) => item.task_id === taskId)?.timeline_id
      if (historyTimelineId) recordTimelineHistory(historyBefore, historyTimelineId)
    } catch (error) {
      store.actions.removeAssignment(optimistic.id)
      const message = (error as Error).message === 'assignment_exists'
        ? `${projectUser.display_name} already has that responsibility for this activity.`
        : (error as Error).message
      await dialogs.alert({ title: 'Assignment was not added', message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      finishDataMutation()
    }
  }

  const removeTaskAssignment = async (assignment: Assignment, changedTimelineId?: string) => {
    const historyBefore = store.actions.captureDataHistory()
    store.actions.removeAssignment(assignment.id)
    beginDataMutation()
    try {
      await api.deleteAssignment(assignment.id)
      const historyTimelineId = changedTimelineId || store.data.snapshot.timelineTasks.find((item) => item.task_id === assignment.task_id)?.timeline_id
      if (historyTimelineId) recordTimelineHistory(historyBefore, historyTimelineId)
    } catch (error) {
      store.actions.addAssignment(assignment)
      await dialogs.alert({ title: 'Assignment was not removed', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      finishDataMutation()
    }
  }

  const chooseProjectUserAssignment = async (taskId: string) => {
    if (!projectUsers.length) {
      await dialogs.alert({ title: 'No project users available', message: 'Add a user in the Project explorer before assigning this activity.', tone: 'info', confirmLabel: 'Close' })
      return
    }
    const assignment = await dialogs.form({
      title: 'Assign project user',
      message: 'Choose a project user and their responsibility for this activity.',
      confirmLabel: 'Add assignment',
      fields: [
        {
          name: 'user_id', label: 'Assignee', type: 'select', value: projectUsers[0].user_id, required: true,
          options: projectUsers.map((item) => ({ value: item.user_id, label: item.email ? `${item.display_name} · ${item.email}` : `${item.display_name} · email required` })),
        },
        { name: 'responsibility', label: 'Responsibility', type: 'select', value: 'responsible', options: [
          { value: 'responsible', label: 'Responsible' }, { value: 'accountable', label: 'Accountable' },
          { value: 'consulted', label: 'Consulted' }, { value: 'informed', label: 'Informed' },
        ] },
      ],
    })
    if (!assignment) return
    const projectUser = projectUsers.find((item) => item.user_id === assignment.user_id)
    if (projectUser) await assignProjectUser(taskId, projectUser, assignment.responsibility)
  }

  const serializeDataMutation = <T,>(key: string, work: () => Promise<T>): Promise<T> => {
    const previous = dataMutationChains.current.get(key) || Promise.resolve()
    const next = previous.catch(() => undefined).then(work)
    dataMutationChains.current.set(key, next)
    void next.finally(() => {
      if (dataMutationChains.current.get(key) === next) dataMutationChains.current.delete(key)
    }).catch(() => undefined)
    return next
  }

  const recordTimelineHistory = (previous: DataHistoryCheckpoint, changedTimelineId: string) => {
    store.actions.recordDataHistory(previous, [changedTimelineId])
  }

  const persistTimelineHistory = async (timelineIds: string[], baseRevisions: Map<string, number>) => {
    for (const changedTimelineId of timelineIds) {
      const currentTimeline = store.data.snapshot.timelines.find((item) => item.id === changedTimelineId)
      const state = timelineHistoryState(store.data.snapshot, changedTimelineId)
      if (!currentTimeline || !state) throw new Error('timeline_history_state_missing')
      await serializeDataMutation(`timeline:${changedTimelineId}`, () => api.restoreTimelineHistory(changedTimelineId, {
        clientRequestId: crypto.randomUUID(),
        baseRevision: baseRevisions.get(changedTimelineId) ?? currentTimeline.revision,
        state,
      }))
    }
    await refresh()
    await queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] })
  }

  const applyHistory = async (direction: 'undo' | 'redo') => {
    if (applyingHistory.current || pendingDataMutations.current > 0) return
    applyingHistory.current = true
    try {
      if (await store.actions.applyCanonicalHistory(direction)) { applyingHistory.current = false; return }
    } catch (error) {
      applyingHistory.current = false
      await dialogs.alert({ title: 'BPMN history was not applied', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
      return
    }
    const baseRevisions = new Map(store.data.snapshot.timelines.map((item) => [item.id, item.revision]))
    const restored = direction === 'undo' ? store.actions.undo() : store.actions.redo()
    if (!restored || restored.kind === 'board') {
      applyingHistory.current = false
      return
    }
    beginDataMutation()
    try {
      await persistTimelineHistory(restored.timelineIds, baseRevisions)
    } catch (error) {
      direction === 'undo' ? store.actions.redo() : store.actions.undo()
      await dialogs.alert({
        title: direction === 'undo' ? 'Timeline change was not undone' : 'Timeline change was not redone',
        message: (error as Error).message,
        tone: 'danger', confirmLabel: 'Close',
      })
    } finally {
      finishDataMutation()
      applyingHistory.current = false
    }
  }

  const patchTask = async (taskId: string, patch: Partial<Task>, changedTimelineId?: string) => {
    const task = store.data.snapshot.tasks.find((candidate) => candidate.id === taskId)
    if (!task) return
    const previous = clone(task)
    const historyBefore = store.actions.captureDataHistory()
    store.actions.updateTask(taskId, patch)
    beginDataMutation()
    try {
      await serializeDataMutation(`task:${taskId}`, () => api.patchTask(taskId, patch))
      if (patch.title !== undefined) await queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] })
    } catch (error) {
      const current = store.data.snapshot.tasks.find((candidate) => candidate.id === taskId)
      if (current) store.actions.updateTask(taskId, rollbackUnchangedFields(current, patch, previous))
      finishDataMutation()
      await dialogs.alert({ title: 'Activity was not changed', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
      return
    }
    finishDataMutation()
    const historyTimelineId = changedTimelineId || store.data.snapshot.timelineTasks.find((item) => item.task_id === taskId)?.timeline_id
    if (historyTimelineId) recordTimelineHistory(historyBefore, historyTimelineId)
  }

  const manageDependencies = (itemId: string) => {
    store.actions.clearSelection()
    store.actions.setTimelineTaskSelection([itemId], itemId)
    store.$dependencyEditTarget.set(itemId)
  }

  const confirmAncestorExpansion = async (item: TimelineTask, startDate: string, finishDate: string) => {
    if (!item.parent_id) return true
    const parent = snapshot.timelineTasks.find((candidate) => candidate.id === item.parent_id)
    if (!parent || (startDate >= parent.start_date && finishDate <= parent.finish_date)) return true
    const taskName = snapshot.tasks.find((task) => task.id === item.task_id)?.title || 'this activity'
    const parentName = snapshot.tasks.find((task) => task.id === parent.task_id)?.title || 'its parent'
    return dialogs.confirm({
      title: 'Extend parent schedules?',
      message: `Extend ${parentName} and every required ancestor to include ${taskName}'s date range (${startDate} to ${finishDate})?`,
      tone: 'info', confirmLabel: 'Extend all parents', cancelLabel: 'Keep current schedule',
    })
  }

  const patchSchedule = async (timeline: Timeline, item: TimelineTask, patch: Partial<TimelineTask>, capturedHistory?: DataHistoryCheckpoint) => {
    const next = { ...item, ...patch }
    if (next.finish_date < next.start_date) {
      await dialogs.alert({ title: 'Invalid schedule', message: 'Finish must be on or after start.', tone: 'danger', confirmLabel: 'Review dates' })
      return
    }
    const parent = item.parent_id ? snapshot.timelineTasks.find((candidate) => candidate.id === item.parent_id) : undefined
    if (parent && patch.lane_id && patch.lane_id !== parent.lane_id) {
      await dialogs.alert({ title: 'Lane is inherited from the parent', message: 'Nested activities stay in the same lane as their parent. Move the parent to move its complete branch.', tone: 'info', confirmLabel: 'Close' })
      return
    }
    const requiresAncestorExpansion = fallsOutsideParent(item, next.start_date, next.finish_date, snapshot.timelineTasks)
    if (requiresAncestorExpansion && !(await confirmAncestorExpansion(item, next.start_date, next.finish_date))) return
    const hasChildren = snapshot.timelineTasks.some((candidate) => candidate.parent_id === item.id)
    if (hasChildren && (patch.start_date || patch.finish_date)) {
      const approved = await dialogs.confirm({ title: 'Adjust descendant dates?', message: 'Changing this parent activity may shift or clamp dates for activities beneath it. The complete change will be saved atomically.', confirmLabel: 'Adjust schedule', cancelLabel: 'Keep current dates' })
      if (!approved) return
    }

    const historyBefore = capturedHistory || store.actions.captureDataHistory()
    const previous = clone(item)
    const previousSchedules = new Map(snapshot.timelineTasks.map((candidate) => [candidate.id, clone(candidate)]))
    store.actions.updateTimelineTask(item.id, patch)
    beginDataMutation()
    try {
      await serializeDataMutation(`timeline:${timeline.id}`, async () => {
        const submit = (baseRevision: number, baseItem: TimelineTask) => {
          const desired = { ...baseItem, ...patch }
          if (hasChildren && (patch.start_date || patch.finish_date)) {
            return api.adjustParent(timeline.id, {
              clientRequestId: crypto.randomUUID(), baseRevision,
              timeline_task_id: item.id, start_date: desired.start_date, finish_date: desired.finish_date,
              rangeResolution: requiresAncestorExpansion ? 'expand_ancestors' : 'reject',
            })
          }
          return api.bulkSchedule(timeline.id, {
            clientRequestId: crypto.randomUUID(), baseRevision,
            rangeResolution: requiresAncestorExpansion ? 'expand_ancestors' : 'reject',
            changes: [{ timeline_task_id: item.id, start_date: desired.start_date, finish_date: desired.finish_date, lane_id: desired.lane_id, stack_index: desired.stack_index }],
          })
        }
        let result: Awaited<ReturnType<typeof api.bulkSchedule>>
        const currentRevision = store.data.snapshot.timelines.find((candidate) => candidate.id === timeline.id)?.revision ?? timeline.revision
        try {
          result = await submit(currentRevision, item)
        } catch (error) {
          if ((error as Error & { status?: number }).status !== 409) throw error
          const fresh = await api.snapshot(boardId)
          const freshTimeline = fresh.timelines.find((candidate) => candidate.id === timeline.id)
          const freshItem = fresh.timelineTasks.find((candidate) => candidate.id === item.id)
          if (!freshTimeline || !freshItem) throw error
          result = await submit(freshTimeline.revision, freshItem)
        }
        for (const canonical of result.timelineTasks) {
          const current = store.data.snapshot.timelineTasks.find((candidate) => candidate.id === canonical.id)
          const before = previousSchedules.get(canonical.id)
          if (!current || !before) continue
          const canonicalPatch: Partial<TimelineTask> = {}
          for (const key of Object.keys(canonical) as Array<keyof TimelineTask>) {
            const expected = canonical.id === item.id && key in patch ? patch[key] : before[key]
            if (sameValue(current[key], expected)) canonicalPatch[key] = canonical[key] as never
          }
          store.actions.updateTimelineTask(canonical.id, canonicalPatch)
        }
        store.actions.updateTimeline(timeline.id, { revision: result.revision })
      })
    } catch (error) {
      const current = store.data.snapshot.timelineTasks.find((candidate) => candidate.id === item.id)
      if (current) store.actions.updateTimelineTask(item.id, rollbackUnchangedFields(current, patch, previous))
      finishDataMutation()
      await dialogs.alert({ title: 'Schedule was not changed', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
      return
    }
    finishDataMutation()
    recordTimelineHistory(historyBefore, timeline.id)
  }

  const scheduleMove = async (movedTimelineId: string, itemId: string, dayDelta: number, edge: 'move' | 'start' | 'finish', laneId?: string, stackIndex?: number) => {
    const item = snapshot.timelineTasks.find((candidate) => candidate.id === itemId && candidate.timeline_id === movedTimelineId)
    if (!item) return
    const historyBefore = store.actions.captureDataHistory()
    try {
      let resolvedLaneId = laneId
      const parent = item.parent_id ? snapshot.timelineTasks.find((candidate) => candidate.id === item.parent_id) : undefined
      if (parent && resolvedLaneId) resolvedLaneId = parent.lane_id
      const branch = timelineDescendants(item.id, snapshot.timelineTasks)
      let dependencyMovePlan: ReturnType<typeof planDependencyMove> | null = null
      let dependencyDecision: 'leave' | 'move' | null = null
      if (edge === 'move' && dayDelta > 0) {
        const plan = planDependencyMove(item.id, dayDelta, snapshot.timelineTasks, snapshot.timelineDependencies || [])
        if (plan.violatedDependencies.length) {
          const taskName = snapshot.tasks.find((task) => task.id === item.task_id)?.title || 'This activity'
          const dependentCount = plan.dependentIds.size
          const decision = await dialogs.choose({
            title: 'Move dependent activities?',
            message: `Moving ${taskName} ${dayDelta} ${dayDelta === 1 ? 'day' : 'days'} later would put it after ${plan.violatedDependencies.length === 1 ? 'a dependent activity' : `${plan.violatedDependencies.length} dependency constraints`}. Move ${dependentCount === 1 ? 'the dependent activity' : `all ${dependentCount} dependent activities`} later too, leave their dates as they are, or cancel this move.`,
            tone: 'info', cancelLabel: 'Cancel move',
            choices: [
              { value: 'leave', label: 'Leave as they are' },
              { value: 'move', label: dependentCount === 1 ? 'Move dependent' : 'Move all dependents', tone: 'primary' },
            ],
          })
          if (!decision) return
          dependencyMovePlan = plan
          dependencyDecision = decision
        }
      }
      if (resolvedLaneId === '__new__') {
        const label = (await dialogs.prompt({ title: 'Create lane', message: 'The activity will move into this new lane.', label: 'Lane name', value: 'New lane', confirmLabel: 'Create lane' }))?.trim()
        if (!label) return
        const createdLane = await api.createLane(movedTimelineId, { label, base_height: 56, collapsed: false })
        resolvedLaneId = createdLane.id
        store.actions.updateTimeline(movedTimelineId, { revision: createdLane.timelineRevision })
      }
      const timelineView = controllerView(movedTimelineId)
      if (edge === 'move' && dayDelta === 0 && stackIndex != null && resolvedLaneId && timelineView.sortMode === 'outline' && timelineView.userFilterIds.length === 0) {
        const timelineSchedules = snapshot.timelineTasks.filter((candidate) => candidate.timeline_id === movedTimelineId)
        const visibleTimelineSchedules = timelineViewSnapshot.timelineTasks.filter((candidate) => candidate.timeline_id === movedTimelineId)
        const structuralTarget = timelineStructuralDropTarget(visibleTimelineSchedules, item.id, resolvedLaneId, stackIndex)
        if (structuralTarget) {
          beginDataMutation()
          try {
            const submit = (baseRevision: number) => api.moveWbs(movedTimelineId, {
              clientRequestId: crypto.randomUUID(), baseRevision,
              timeline_task_id: item.id,
              target_timeline_task_id: structuralTarget.timelineTaskId,
              position: structuralTarget.position,
              syncStackOrder: true,
            })
            let currentRevision = store.data.snapshot.timelines.find((candidate) => candidate.id === movedTimelineId)?.revision ?? 0
            let result
            try { result = await submit(currentRevision) } catch (error) {
              if ((error as Error & { status?: number }).status !== 409) throw error
              const fresh = await api.snapshot(boardId)
              currentRevision = fresh.timelines.find((candidate) => candidate.id === movedTimelineId)?.revision ?? currentRevision
              result = await submit(currentRevision)
            }
            for (const canonical of result.timelineTasks) store.actions.updateTimelineTask(canonical.id, canonical)
            store.actions.updateTimeline(movedTimelineId, { revision: result.revision })
            recordTimelineHistory(historyBefore, movedTimelineId)
          } finally {
            finishDataMutation()
          }
          return
        }
        const stackChanges = timelineStackReorder(
          timelineSchedules,
          item.id,
          resolvedLaneId,
          stackIndex,
        )
        if (!stackChanges.length) return
        const byId = new Map(snapshot.timelineTasks.map((candidate) => [candidate.id, candidate]))
        beginDataMutation()
        try {
          const submit = (baseRevision: number) => api.bulkSchedule(movedTimelineId, {
            clientRequestId: crypto.randomUUID(), baseRevision,
            changes: stackChanges.map((change) => {
              const candidate = byId.get(change.timelineTaskId)!
              return {
                timeline_task_id: candidate.id,
                start_date: candidate.start_date,
                finish_date: candidate.finish_date,
                lane_id: change.laneId,
                stack_index: change.stackIndex,
              }
            }),
            rangeResolution: 'reject',
          })
          let currentRevision = store.data.snapshot.timelines.find((candidate) => candidate.id === movedTimelineId)?.revision ?? 0
          let result
          try { result = await submit(currentRevision) } catch (error) {
            if ((error as Error & { status?: number }).status !== 409) throw error
            const fresh = await api.snapshot(boardId)
            currentRevision = fresh.timelines.find((candidate) => candidate.id === movedTimelineId)?.revision ?? currentRevision
            result = await submit(currentRevision)
          }
          for (const canonical of result.timelineTasks) store.actions.updateTimelineTask(canonical.id, canonical)
          store.actions.updateTimeline(movedTimelineId, { revision: result.revision })
          recordTimelineHistory(historyBefore, movedTimelineId)
        } finally {
          finishDataMutation()
        }
        return
      }
      if (dependencyDecision === 'move' && dependencyMovePlan) {
        const nextStart = addDays(item.start_date, dayDelta)
        const nextFinish = addDays(item.finish_date, dayDelta)
        const requiresAncestorExpansion = fallsOutsideParent(item, nextStart, nextFinish, snapshot.timelineTasks)
        if (requiresAncestorExpansion && !(await confirmAncestorExpansion(item, nextStart, nextFinish))) return
        const movedIds = new Set([...dependencyMovePlan.movedBranchIds, ...dependencyMovePlan.dependentIds])
        const changes = snapshot.timelineTasks.filter((candidate) => movedIds.has(candidate.id)).map((candidate) => {
          const movingBranch = dependencyMovePlan.movedBranchIds.has(candidate.id)
          return {
            timeline_task_id: candidate.id,
            start_date: addDays(candidate.start_date, dayDelta),
            finish_date: addDays(candidate.finish_date, dayDelta),
            lane_id: movingBranch && resolvedLaneId ? resolvedLaneId : candidate.lane_id,
            stack_index: movingBranch && stackIndex != null ? Math.max(0, candidate.stack_index + Math.round(stackIndex - item.stack_index)) : candidate.stack_index,
          }
        })
        beginDataMutation()
        try {
          const submit = (baseRevision: number) => api.bulkSchedule(movedTimelineId, {
            clientRequestId: crypto.randomUUID(), baseRevision, changes,
            rangeResolution: 'expand_ancestors',
          })
          let currentRevision = store.data.snapshot.timelines.find((candidate) => candidate.id === movedTimelineId)?.revision ?? 0
          let result
          try { result = await submit(currentRevision) } catch (error) {
            if ((error as Error & { status?: number }).status !== 409) throw error
            const fresh = await api.snapshot(boardId)
            currentRevision = fresh.timelines.find((candidate) => candidate.id === movedTimelineId)?.revision ?? currentRevision
            result = await submit(currentRevision)
          }
          for (const canonical of result.timelineTasks) store.actions.updateTimelineTask(canonical.id, canonical)
          store.actions.updateTimeline(movedTimelineId, { revision: result.revision })
          recordTimelineHistory(historyBefore, movedTimelineId)
        } finally {
          finishDataMutation()
        }
        return
      }
      if (edge === 'move' && branch.length) {
        const nextStart = addDays(item.start_date, dayDelta)
        const nextFinish = addDays(item.finish_date, dayDelta)
        const requiresAncestorExpansion = fallsOutsideParent(item, nextStart, nextFinish, snapshot.timelineTasks)
        if (requiresAncestorExpansion && !(await confirmAncestorExpansion(item, nextStart, nextFinish))) return
        beginDataMutation()
        try {
          const submit = (baseRevision: number) => api.moveSubtree(movedTimelineId, {
            clientRequestId: crypto.randomUUID(), baseRevision, timeline_task_id: item.id,
            day_delta: dayDelta, lane_id: resolvedLaneId, stack_delta: stackIndex == null ? 0 : stackIndex - item.stack_index,
            rangeResolution: requiresAncestorExpansion ? 'expand_ancestors' : 'reject',
          })
          let currentRevision = store.data.snapshot.timelines.find((candidate) => candidate.id === movedTimelineId)?.revision ?? 0
          let result
          try { result = await submit(currentRevision) } catch (error) {
            if ((error as Error & { status?: number }).status !== 409) throw error
            const fresh = await api.snapshot(boardId)
            currentRevision = fresh.timelines.find((candidate) => candidate.id === movedTimelineId)?.revision ?? currentRevision
            result = await submit(currentRevision)
          }
          for (const canonical of result.timelineTasks) store.actions.updateTimelineTask(canonical.id, canonical)
          store.actions.updateTimeline(movedTimelineId, { revision: result.revision })
          recordTimelineHistory(historyBefore, movedTimelineId)
        } finally {
          finishDataMutation()
        }
        return
      }
      const patch = schedulePatchForDrag(item, dayDelta, edge, resolvedLaneId)
      if (resolvedLaneId || stackIndex != null) {
        const nextStart = patch.start_date || item.start_date
        const nextFinish = patch.finish_date || item.finish_date
        if (stackIndex != null) {
          patch.stack_index = Math.max(0, Math.round(stackIndex))
        } else {
          const occupied = new Set(snapshot.timelineTasks.filter((candidate) => candidate.id !== item.id && candidate.timeline_id === movedTimelineId && candidate.lane_id === resolvedLaneId && candidate.start_date <= nextFinish && candidate.finish_date >= nextStart).map((candidate) => candidate.stack_index))
          let availableStackIndex = 0
          while (occupied.has(availableStackIndex)) availableStackIndex += 1
          patch.stack_index = availableStackIndex
        }
      }
      const movedTimeline = snapshot.timelines.find((candidate) => candidate.id === movedTimelineId)
      if (movedTimeline) await patchSchedule(movedTimeline, item, patch, historyBefore)
    } catch (error) {
      await dialogs.alert({ title: 'Schedule was not changed', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const deleteTimelineTask = async (deletedTimelineId: string, itemIds: string[]) => {
    const uniqueItemIds = [...new Set(itemIds)]
    const items = store.data.snapshot.timelineTasks.filter((candidate) => uniqueItemIds.includes(candidate.id) && candidate.timeline_id === deletedTimelineId)
    if (!items.length || items.length !== uniqueItemIds.length) return
    const item = items[0]
    const taskName = store.data.snapshot.tasks.find((candidate) => candidate.id === item.task_id)?.title || 'this activity'
    const selectedSet = new Set(uniqueItemIds)
    const childCount = store.data.snapshot.timelineTasks.filter((candidate) => candidate.parent_id && selectedSet.has(candidate.parent_id) && !selectedSet.has(candidate.id)).length
    const multiple = items.length > 1
    const approved = await dialogs.confirm({
      title: multiple ? `Remove ${items.length} activities from timeline?` : 'Remove activity from timeline?',
      message: childCount
        ? `${multiple ? `Remove the ${items.length} selected activities` : `Remove ${taskName}`} from this timeline? ${childCount} retained ${childCount === 1 ? 'child will' : 'children will'} be promoted to the nearest remaining hierarchy level. The project tasks will remain available.`
        : multiple
          ? `Remove the ${items.length} selected activities from this timeline? Their project tasks will remain available in the task list.`
        : `Remove ${taskName} from this timeline? The project task will remain available in the task list.`,
      tone: 'danger', confirmLabel: multiple ? `Remove ${items.length} activities` : 'Remove activity', cancelLabel: multiple ? 'Keep activities' : 'Keep activity',
    })
    if (!approved) return
    const historyBefore = store.actions.captureDataHistory()
    beginDataMutation()
    try {
      await serializeDataMutation(`timeline:${deletedTimelineId}`, async () => {
        const clientRequestId = crypto.randomUUID()
        const submit = (baseRevision: number) => api.deleteTimelineTasks(deletedTimelineId, {
          clientRequestId, baseRevision, timeline_task_ids: uniqueItemIds,
        })
        let currentRevision = store.data.snapshot.timelines.find((candidate) => candidate.id === deletedTimelineId)?.revision ?? 0
        try {
          await submit(currentRevision)
        } catch (error) {
          if ((error as Error & { status?: number }).status !== 409) throw error
          const fresh = await api.snapshot(boardId)
          currentRevision = fresh.timelines.find((candidate) => candidate.id === deletedTimelineId)?.revision ?? currentRevision
          await submit(currentRevision)
        }
      })
      store.actions.setTimelineTaskSelection([])
      await refresh()
      recordTimelineHistory(historyBefore, deletedTimelineId)
    } catch (error) {
      await dialogs.alert({ title: multiple ? 'Activities were not removed' : 'Activity was not removed', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      finishDataMutation()
    }
  }

  const addDependency = async (dependencyTimelineId: string, predecessorId: string, successorId: string) => {
    if (predecessorId === successorId || (store.data.snapshot.timelineDependencies || []).some((item) => item.predecessor_id === predecessorId && item.successor_id === successorId)) return
    const historyBefore = store.actions.captureDataHistory()
    beginDataMutation()
    try {
      await serializeDataMutation(`timeline:${dependencyTimelineId}`, async () => {
        const submit = (baseRevision: number) => api.createTimelineDependency(dependencyTimelineId, {
          clientRequestId: crypto.randomUUID(), baseRevision, predecessor_id: predecessorId, successor_id: successorId,
          dependency_type: 'finish_to_start', lag_days: 0,
        })
        let revision = store.data.snapshot.timelines.find((item) => item.id === dependencyTimelineId)?.revision ?? 0
        try {
          await submit(revision)
        } catch (error) {
          if ((error as Error & { status?: number }).status !== 409) throw error
          const fresh = await api.snapshot(boardId)
          revision = fresh.timelines.find((item) => item.id === dependencyTimelineId)?.revision ?? revision
          await submit(revision)
        }
        await refresh()
      })
      recordTimelineHistory(historyBefore, dependencyTimelineId)
    } catch (error) {
      await dialogs.alert({ title: 'Dependency was not added', message: (error as Error).message === 'dependency_cycle' ? 'That relationship would create a dependency cycle.' : (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      finishDataMutation()
    }
  }

  const removeDependency = async (dependencyTimelineId: string, dependencyId: string) => {
    const historyBefore = store.actions.captureDataHistory()
    beginDataMutation()
    try {
      await serializeDataMutation(`timeline:${dependencyTimelineId}`, async () => {
        const submit = (baseRevision: number) => api.deleteTimelineDependency(dependencyTimelineId, dependencyId, { clientRequestId: crypto.randomUUID(), baseRevision })
        let revision = store.data.snapshot.timelines.find((item) => item.id === dependencyTimelineId)?.revision ?? 0
        try {
          await submit(revision)
        } catch (error) {
          if ((error as Error & { status?: number }).status !== 409) throw error
          const fresh = await api.snapshot(boardId)
          revision = fresh.timelines.find((item) => item.id === dependencyTimelineId)?.revision ?? revision
          await submit(revision)
        }
        await refresh()
      })
      recordTimelineHistory(historyBefore, dependencyTimelineId)
    } catch (error) {
      await dialogs.alert({ title: 'Dependency was not removed', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      finishDataMutation()
    }
  }

  const openTimelineTaskCreation = (intent: TimelineTaskCreationIntent) => {
    if (!canAssignProjectUsers) return
    const timeline = store.data.snapshot.timelines.find((candidate) => candidate.id === intent.timelineId)
    const node = store.doc.board.nodes[intent.timelineNodeId]
    if (!timeline || node?.node_type !== 'timeline' || String(node.payload.timelineId || '') !== timeline.id) return
    const anchor = intent.anchorTimelineTaskId
      ? store.data.snapshot.timelineTasks.find((candidate) => candidate.id === intent.anchorTimelineTaskId && candidate.timeline_id === timeline.id)
      : undefined
    setTimelineTaskCreation(anchor ? intent : { ...intent, anchorTimelineTaskId: undefined, position: undefined })
  }

  const createTimelineTask = async (intent: TimelineTaskCreationIntent, values: TimelineTaskCreateValues) => {
    const current = store.data.snapshot
    const timeline = current.timelines.find((candidate) => candidate.id === intent.timelineId)
    if (!timeline) throw new Error('The timeline is no longer available.')
    const anchor = intent.anchorTimelineTaskId
      ? current.timelineTasks.find((candidate) => candidate.id === intent.anchorTimelineTaskId && candidate.timeline_id === timeline.id)
      : undefined
    if (intent.anchorTimelineTaskId && !anchor) throw new Error('The selected task is no longer available.')
    const historyBefore = store.actions.captureDataHistory()
    beginDataMutation()
    try {
      const created = await serializeDataMutation(`timeline:${timeline.id}`, async () => {
        const existingLane = current.lanes.find((item) => item.id === values.laneId && item.timeline_id === timeline.id)
        const laneId = anchor?.lane_id || existingLane?.id || (await api.createLane(timeline.id, { label: 'Work', base_height: 56, collapsed: false })).id
        const task = await api.createTask({ project_id: timeline.project_id, title: values.name, status: 'not_started', progress: 0, is_milestone: values.isMilestone, metadata_values: {} })
        const timelineSchedules = current.timelineTasks.filter((candidate) => candidate.timeline_id === timeline.id)
        const siblingOrder = timelineSchedules
          .filter((candidate) => candidate.parent_id === null)
          .reduce((maximum, candidate) => Math.max(maximum, candidate.sibling_order + 1), 0)
        const createdItem = await api.addTimelineTask(timeline.id, {
          task_id: task.id,
          lane_id: laneId,
          sibling_order: siblingOrder,
          stack_index: nextTimelineStackIndex(timelineSchedules, laneId, values.startDate, values.finishDate),
          start_date: values.startDate,
          finish_date: values.finishDate,
          ...(anchor ? { relativeToTimelineTaskId: anchor.id, relativePosition: intent.position || 'after' } : {}),
        })
        await refresh()
        return createdItem
      })
      recordTimelineHistory(historyBefore, timeline.id)
      if (created.parent_id) {
        const view = controllerView(timeline.id)
        if (!view.expandedBranches.includes(created.parent_id)) {
          const updated = { ...view, expandedBranches: [...view.expandedBranches, created.parent_id] }
          setControllerView(timeline.id, updated)
          void api.preferences(timeline.id, timelinePreferencePayload(updated)).catch(() => undefined)
        }
      }
      setTimelineTaskCreation(null)
      store.actions.clearSelection()
      store.actions.setTimelineTaskSelection([created.id], created.id, intent.timelineNodeId)
      requestAnimationFrame(() => canvasRef.current?.revealTimelineTaskInTable(intent.timelineNodeId, created.id))
    } finally {
      finishDataMutation()
    }
  }

  const addCanvasItemToTimeline = async (item: { name: string; modelObjectId?: string; metadataValues?: Record<string, unknown> }, target: ModelObjectTimelineDropTarget) => {
    const timeline = store.data.snapshot.timelines.find((candidate) => candidate.id === target.timelineId)
    if (!timeline) return
    const historyBefore = store.actions.captureDataHistory()
    beginDataMutation()
    try {
      await serializeDataMutation(`timeline:${timeline.id}`, async () => {
        const timelineLanes = store.data.snapshot.lanes
          .filter((lane) => lane.timeline_id === timeline.id)
          .sort((left, right) => left.sort_order - right.sort_order)
        const resolvedLaneId = target.laneId && timelineLanes.some((lane) => lane.id === target.laneId)
          ? target.laneId
          : timelineLanes[0]?.id || (await api.createLane(timeline.id, { label: 'Work', base_height: 56, collapsed: false })).id
        const task = await api.createTask({
          project_id: timeline.project_id,
          ...(item.modelObjectId ? { model_object_id: item.modelObjectId } : {}),
          title: item.name,
          status: 'not_started',
          progress: 0,
          is_milestone: false,
          metadata_values: item.metadataValues || {},
        })
        const schedules = store.data.snapshot.timelineTasks.filter((candidate) => candidate.timeline_id === timeline.id)
        const finishDate = task.is_milestone ? target.date : addDays(target.date, 4)
        const stackIndex = nextTimelineStackIndex(schedules, resolvedLaneId, target.date, finishDate)
        const siblingOrder = schedules
          .filter((candidate) => candidate.parent_id === null)
          .reduce((maximum, candidate) => Math.max(maximum, candidate.sibling_order + 1), 0)
        await api.addTimelineTask(timeline.id, {
          task_id: task.id,
          lane_id: resolvedLaneId,
          sibling_order: siblingOrder,
          stack_index: stackIndex,
          start_date: target.date,
          finish_date: finishDate,
        })
        await refresh()
      })
      recordTimelineHistory(historyBefore, timeline.id)
      store.$status.set(`Activity created on ${timeline.name} — canvas items remain separate.`)
      if (!explorerPinned) setNavigationOpen(false)
    } catch (error) {
      const message = (error as Error).message === 'task_already_scheduled'
        ? `${item.name} is already on ${timeline.name}.`
        : (error as Error).message
      await dialogs.alert({ title: 'Item was not added to the timeline', message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      finishDataMutation()
    }
  }

  const dropModelObjectOnTimeline = async (item: ModelObject, target: ModelObjectTimelineDropTarget) => {
    if (!canDropModelObjectOnTimeline(item)) {
      await dialogs.alert({
        title: 'This item cannot be added to a timeline',
        message: 'Timelines accept ordinary model objects and activities, not timeline or BPMN containers and elements.',
        tone: 'info', confirmLabel: 'Close',
      })
      return
    }
    await addCanvasItemToTimeline({ name: item.name, modelObjectId: item.id, metadataValues: item.metadata_values }, target)
  }

  const dropCanvasNodeOnTimeline = async (node: CanvasNode, target: ModelObjectTimelineDropTarget) => {
    const modelObject = node.model_object_id ? modelObjects.find((candidate) => candidate.id === node.model_object_id) : undefined
    if (modelObject) {
      await dropModelObjectOnTimeline(modelObject, target)
      return
    }
    const name = (node.label.text || '').trim() || 'Canvas item'
    await addCanvasItemToTimeline({ name, metadataValues: { canvas_node_type: node.node_type } }, target)
  }

  const setControllerView = (timelineId: string, view: TimelineControllerView) => {
    setTimelineControllerViews((current) => ({ ...current, [timelineId]: view }))
  }

  const projectTimelineOptions = modelObjects
    .filter((item) => item.object_type === 'timeline' && item.timeline_id)
    .map((item) => ({ value: String(item.timeline_id), label: item.name }))

  const promptCombinedTimelineDialog = (request: Omit<CombinedTimelineDialogRequest, 'resolve'>) => new Promise<CombinedTimelineDialogValue | null>((resolve) => {
    setCombinedTimelineDialog({ ...request, resolve })
  })

  const finishCombinedTimelineDialog = (value: CombinedTimelineDialogValue | null) => {
    const current = combinedTimelineDialog
    if (!current) return
    setCombinedTimelineDialog(null)
    current.resolve(value)
  }

  const openCombinedTimelineCreator = async (initialSourceIds: string[], nodes: CanvasNode[] = []) => {
    const sourceIds = [...new Set(initialSourceIds.filter(Boolean))]
    const result = await promptCombinedTimelineDialog({
      title: sourceIds.length === 1 ? 'Fold in other timelines' : 'Create PMO timeline view',
      message: 'Choose at least two decentralised timelines, then decide whether this stays live or becomes an independent PMO working copy.',
      initial: { name: 'PMO programme overview', sourceIds, mode: 'live', grouping: 'source' },
      minimumSources: 2,
      showMode: true,
      submitLabel: 'Create view',
    })
    if (!result) return
    const selectedIds = result.sourceIds
    if (selectedIds.length < 2) {
      await dialogs.alert({ title: 'Choose at least two timelines', message: 'A combined PMO view needs two or more different source timelines.', tone: 'info', confirmLabel: 'Close' })
      return
    }
    const stage = document.querySelector('.canvas-stage')?.getBoundingClientRect()
    const centre = stage ? canvasRef.current?.resolveCanvasPoint(stage.left + stage.width / 2, stage.top + stage.height / 2) : null
    const left = nodes.length ? Math.min(...nodes.map((node) => node.x)) : (centre?.x || 80) - 560
    const bottom = nodes.length ? Math.max(...nodes.map((node) => node.y + node.height)) + 72 : (centre?.y || 80) - 310
    const width = nodes.length ? Math.max(1120, ...nodes.map((node) => node.width)) : 1120
    const height = Math.min(760, Math.max(520, 150 + snapshot.timelineTasks.filter((item) => selectedIds.includes(item.timeline_id)).length * 38))
    beginDataMutation()
    try {
      const { combinedTimelineApi } = await import('./timeline/combinedTimelineApi')
      const created = await combinedTimelineApi.create(store.doc.board.id, {
        name: result.name, sourceTimelineIds: selectedIds, mode: result.mode, grouping: result.grouping,
        x: left, y: bottom, width, height, layerIndex: store.$activeLayer.get(),
      })
      await reloadCurrentBoard()
      await modelObjectsQuery.refetch()
      requestAnimationFrame(() => canvasRef.current?.revealFindTarget({ kind: 'node', nodeId: created.node.id }))
      store.$status.set(result.mode === 'copy' ? 'PMO working copy created · source links retained' : 'Live PMO presentation created · sources remain synchronised')
    } catch (error) {
      await dialogs.alert({ title: 'PMO view was not created', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      finishDataMutation()
    }
  }

  const createCombinedTimelineView = async (nodes: CanvasNode[]) => {
    await openCombinedTimelineCreator(nodes.map((node) => String(node.payload.timelineId || '')).filter(Boolean), nodes)
  }

  const manageCombinedTimelineSources = async (node: CanvasNode) => {
    const view = combinedViewForNode(node, snapshot)
    if (!view) {
      await dialogs.alert({ title: 'Refresh this legacy view', message: 'This older combined view will be upgraded when the board is refreshed.', tone: 'info', confirmLabel: 'Close' })
      return
    }
    const currentIds = (snapshot.combinedTimelineSources || []).filter((item) => item.view_id === view.id && item.timeline_id).map((item) => String(item.timeline_id))
    const result = await promptCombinedTimelineDialog({
      title: 'Manage PMO view timelines',
      message: view.mode === 'copy' ? 'Removed sources leave their copied PMO work in place as detached activities. Switching to live uses current source activities and keeps the old copy as hidden history.' : 'Removed sources stop appearing in the live presentation. Switching to a working copy captures the current source activities.',
      initial: { name: view.name, sourceIds: currentIds, mode: view.mode, grouping: 'source' },
      minimumSources: 1,
      showMode: true,
      submitLabel: 'Save changes',
    })
    if (!result) return
    const selectedIds = result.sourceIds
    if (!selectedIds.length) {
      await dialogs.alert({ title: 'Keep at least one source', message: 'A PMO view can temporarily have one source while it is being repaired, but not zero.', tone: 'info', confirmLabel: 'Close' })
      return
    }
    try {
      const { combinedTimelineApi } = await import('./timeline/combinedTimelineApi')
      await combinedTimelineApi.patch(view.id, { name: result.name, sourceTimelineIds: selectedIds, mode: result.mode, baseRevision: view.revision })
      await reloadCurrentBoard()
      store.$status.set('PMO view timelines updated')
    } catch (error) {
      await dialogs.alert({ title: 'PMO view was not updated', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const openCombinedTimelineTask = async (timeline: Timeline, item: TimelineTask, context?: CombinedTimelineActivityContext) => {
    const displayItem = context?.displayItem || item
    const task = snapshot.tasks.find((candidate) => candidate.id === displayItem.task_id)
    if (!task) return
    if (!canAssignProjectUsers) {
      await dialogs.alert({ title: task.title, message: `From ${timeline.name}. This is a live linked task, but your project role is read-only.`, tone: 'info', confirmLabel: 'Close' })
      return
    }
    if (!context?.view) {
      await dialogs.alert({ title: 'Refresh this legacy view', message: 'This older combined view must be refreshed before guarded editing is available.', tone: 'info', confirmLabel: 'Close' })
      return
    }
    const impactedNames = [...new Set(snapshot.timelineTasks.filter((candidate) => candidate.task_id === item.task_id).map((candidate) => snapshot.timelines.find((entry) => entry.id === candidate.timeline_id)?.name).filter((name): name is string => Boolean(name)))]
    const laneTimelineId = context.link?.source_timeline_id || displayItem.timeline_id
    const laneOptions = snapshot.lanes.filter((lane) => lane.timeline_id === laneTimelineId).sort((left, right) => left.sort_order - right.sort_order).map((lane) => ({ value: lane.id, label: lane.label }))
    const { promptCombinedTimelineActivityEdit } = await import('./timeline/combinedTimelineDialogs')
    const edit = await promptCombinedTimelineActivityEdit(dialogs, timeline, task, context.sourceItem, impactedNames, laneOptions, Boolean(context.link?.source_timeline_task_id || (!context.link && context.sourceItem.id)))
    if (!edit) return
    try {
      const { combinedTimelineApi } = await import('./timeline/combinedTimelineApi')
      await combinedTimelineApi.patchActivity(context.view.id, displayItem.id, {
        scope: edit.scope,
        baseRevision: context.view.revision,
        sourceRevision: edit.scope === 'view_and_source' ? context.sourceItem.revision : undefined,
        title: edit.title,
        status: edit.status,
        progress: edit.progress,
        isMilestone: edit.isMilestone,
        startDate: edit.startDate,
        finishDate: edit.finishDate,
        laneId: edit.laneId,
      })
      await refresh()
      store.$status.set(edit.scope === 'view_only' ? 'PMO-only change saved · linked source unchanged' : 'PMO view and linked source updated')
    } catch (error) {
      await dialogs.alert({ title: 'Activity was not changed', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const changeCombinedTimelineSchedule = async (
    timeline: Timeline,
    item: TimelineTask,
    context: CombinedTimelineActivityContext,
    dates: { startDate: string; finishDate: string },
  ) => {
    if (!context.view) return
    const canPropagate = Boolean(context.link?.source_timeline_task_id || (!context.link && context.sourceItem.id))
    const impactedNames = [...new Set(snapshot.timelineTasks
      .filter((candidate) => candidate.task_id === item.task_id)
      .map((candidate) => snapshot.timelines.find((entry) => entry.id === candidate.timeline_id)?.name)
      .filter((name): name is string => Boolean(name)))]
    const scope = await dialogs.choose<'view_only' | 'view_and_source'>({
      title: 'Where should this schedule change apply?',
      message: !canPropagate
        ? 'The linked source is unavailable, so this move can only be kept in the PMO view.'
        : impactedNames.length > 1
          ? `This activity is shared by ${impactedNames.join(', ')}. Updating its source may be visible in each timeline.`
          : `Move this activity in the PMO view only, or update its linked schedule in ${timeline.name} too.`,
      cancelLabel: 'Cancel',
      choices: [
        { value: 'view_only', label: 'PMO view only', description: 'Keep the linked schedule unchanged and create a local PMO override.', tone: 'primary' },
        ...(canPropagate ? [{ value: 'view_and_source' as const, label: 'PMO view and linked timeline', description: 'Apply these dates to both records in one transaction.' }] : []),
      ],
    })
    if (!scope) return
    try {
      const { combinedTimelineApi } = await import('./timeline/combinedTimelineApi')
      await combinedTimelineApi.patchActivity(context.view.id, context.displayItem.id, {
        scope,
        baseRevision: context.view.revision,
        sourceRevision: scope === 'view_and_source' ? context.sourceItem.revision : undefined,
        startDate: dates.startDate,
        finishDate: dates.finishDate,
      })
      await refresh()
      store.$status.set(scope === 'view_only' ? 'PMO-only schedule change saved' : 'PMO view and linked schedule updated')
    } catch (error) {
      await dialogs.alert({ title: 'Schedule was not changed', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const addTimelineLane = async (timelineId: string, label: string, parentId?: string | null) => {
    const historyBefore = store.actions.captureDataHistory()
    beginDataMutation()
    try {
      await api.createLane(timelineId, { label, parent_id: parentId || null, base_height: 56, collapsed: false })
      await refresh()
      recordTimelineHistory(historyBefore, timelineId)
    } catch (error) {
      await dialogs.alert({ title: 'Lane was not added', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      finishDataMutation()
    }
  }

  const patchTimelineLane = async (timelineId: string, laneId: string, patch: Partial<TimelineLane>) => {
    const lane = store.data.snapshot.lanes.find((candidate) => candidate.id === laneId && candidate.timeline_id === timelineId)
    if (!lane) return
    const previous = clone(lane)
    const historyBefore = store.actions.captureDataHistory()
    store.actions.updateLane(laneId, patch)
    beginDataMutation()
    try {
      await serializeDataMutation(`timeline:${timelineId}`, async () => {
        await api.patchLane(laneId, patch)
        const revision = store.data.snapshot.timelines.find((candidate) => candidate.id === timelineId)?.revision ?? 0
        store.actions.updateTimeline(timelineId, { revision: revision + 1 })
      })
      recordTimelineHistory(historyBefore, timelineId)
    } catch (error) {
      const current = store.data.snapshot.lanes.find((candidate) => candidate.id === laneId)
      if (current) store.actions.updateLane(laneId, rollbackUnchangedFields(current, patch, previous))
      await dialogs.alert({ title: 'Lane was not changed', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      finishDataMutation()
    }
  }

  const reorderTimelineLane = async (timelineId: string, lane: TimelineLane, target: TimelineLane, position: 'before' | 'after' | 'inside') => {
    if (lane.id === target.id) return
    const historyBefore = store.actions.captureDataHistory()
    beginDataMutation()
    try {
      const revision = store.data.snapshot.timelines.find((candidate) => candidate.id === timelineId)?.revision ?? 0
      await serializeDataMutation(`timeline:${timelineId}`, () => api.reorderLane(timelineId, {
        clientRequestId: crypto.randomUUID(), baseRevision: revision, laneId: lane.id, targetLaneId: target.id, position,
      }))
      await refresh()
      recordTimelineHistory(historyBefore, timelineId)
    } catch (error) {
      await dialogs.alert({ title: 'Lane was not moved', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    } finally {
      finishDataMutation()
    }
  }

  const editTimelineLaneLabel = async (laneId: string) => {
    const lane = store.data.snapshot.lanes.find((candidate) => candidate.id === laneId)
    if (!lane) return
    const label = (await dialogs.prompt({ title: 'Edit lane label', label: 'Lane name', value: lane.label, confirmLabel: 'Save' }))?.trim()
    if (label && label !== lane.label) await patchTimelineLane(lane.timeline_id, lane.id, { label })
  }

  const removeTimelineLane = async (laneId: string) => {
    const lane = store.data.snapshot.lanes.find((candidate) => candidate.id === laneId)
    if (!lane) return
    const timelineId = lane.timeline_id
    try {
      const impact = await api.laneRemovalImpact(timelineId, laneId)
      const approved = await dialogs.confirm({
        title: `Remove lane “${impact.laneLabel}”?`,
        message: laneRemovalWarning(impact),
        tone: 'danger', confirmLabel: 'Delete lane and tasks', cancelLabel: 'Keep lane',
      })
      if (!approved) return
      beginDataMutation()
      try {
        await serializeDataMutation(`timeline:${timelineId}`, () => api.removeLane(timelineId, laneId, {
          clientRequestId: crypto.randomUUID(), baseRevision: impact.baseRevision, impactToken: impact.impactToken,
        }))
        store.actions.setTimelineTaskSelection([])
        await refresh()
        await queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] })
      } finally {
        finishDataMutation()
      }
    } catch (error) {
      await dialogs.alert({ title: 'Lane was not removed', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
    }
  }

  const sourceTimelineOverlays: TimelineOverlaySpec[] = timelineNodes.flatMap((node) => {
    const timelineId = String(node.payload.timelineId || '')
    const canonicalTimeline = snapshot.timelines.find((candidate) => candidate.id === timelineId)
    const timeline = timelineViewSnapshot.timelines.find((candidate) => candidate.id === timelineId)
    if (!timeline || !canonicalTimeline) return []
    const view = controllerView(timeline.id)
    const activeUserFilterIds = view.userFilterIds.filter((userId) => projectUserIds.has(userId))
    const rows = buildWbsRows(
      snapshot.timelineTasks.filter((item) => item.timeline_id === timeline.id),
      snapshot.lanes.filter((lane) => lane.timeline_id === timeline.id).sort((a, b) => a.sort_order - b.sort_order).map((lane) => lane.id),
    )
    const parentIds = new Set(rows.filter((row) => row.parentId).map((row) => row.parentId!))
    const selectedItemId = snapshot.timelineTasks.some((item) => item.id === selectedTimelineTask && item.timeline_id === timeline.id) ? selectedTimelineTask : null
    const selectedItemIds = snapshot.timelineTasks.filter((item) => selectedTimelineTasks.has(item.id) && item.timeline_id === timeline.id).map((item) => item.id)
    const visual = timelineVisualGeometry(node, timelineViewSnapshot)
    const chartHeight = visual?.chartHeight || 320
    const contentWidth = visual?.contentWidth || node.width || 720
    const contentChartWidth = visual?.contentChartWidth || contentWidth
    const contentChartHeight = visual?.contentChartHeight || chartHeight
    const contentTableHeight = visual?.contentTableHeight || 0
    const renderedWidth = visual?.width || node.width || 720
    const tableHeight = visual?.attachedTableHeight || 0
    const saveView = async (next: TimelineControllerView) => {
      setControllerView(timeline.id, next)
      await api.preferences(timeline.id, timelinePreferencePayload(next))
    }
    const saveDisplayPreference = async (
      setting: 'hierarchy' | 'grid',
      value: TimelineHierarchyFilter | TimelineGridPreference | undefined,
      scope: 'personal' | 'project',
      base = view,
      reset = false,
    ) => {
      const revision = store.data.snapshot.timelines.find((candidate) => candidate.id === timeline.id)?.revision ?? canonicalTimeline.revision
      const result = await api.updateTimelineDisplayPreference(timeline.id, {
        setting, value, scope, reset, ...(scope === 'project' ? { baseRevision: revision } : {}),
      })
      if (result.timeline) store.actions.updateTimeline(canonicalTimeline.id, result.timeline)
      const preference = result.preference
      setControllerView(timeline.id, {
        ...base,
        hierarchyFilter: isTimelineHierarchyFilter(preference.hierarchy_filter) ? preference.hierarchy_filter : 'all',
        sharedHierarchyFilter: isTimelineHierarchyFilter(preference.shared_hierarchy_filter) ? preference.shared_hierarchy_filter : 'all',
        gridFrequency: preference.grid_frequency || 'auto',
        sharedGridFrequency: preference.shared_grid_frequency || 'auto',
        personalOverrides: { hierarchy: preference.personal_overrides.hierarchy, grid: preference.personal_overrides.grid, dateRange: preference.personal_overrides.date_range },
      })
    }

    const table = <Suspense fallback={null}><TimelineTable
      snapshot={snapshot}
      timeline={timeline}
      canEdit={canAssignProjectUsers && snapshotQuery.data?.access?.board !== 'view'}
      deliverableResourceOptions={deliverableResourceOptions}
      deliverableResourcesLoading={deliverableResourcesLoading}
      deliverableResourcesError={deliverableResourcesError}
      onLoadDeliverableResources={loadDeliverableResources}
      onTaskPatch={(taskId, patch) => patchTask(taskId, patch, timeline.id)}
      onSchedulePatch={(item, patch) => patchSchedule(timeline, item, patch)}
      onDeleteRow={(itemId) => deleteTimelineTask(timeline.id, [itemId])}
      onCreateTask={(intent) => openTimelineTaskCreation({ timelineId: timeline.id, timelineNodeId: node.id, ...intent })}
      onAddLane={(label, parentId) => addTimelineLane(timeline.id, label, parentId)}
      onLanePatch={(laneId, patch) => patchTimelineLane(timeline.id, laneId, patch)}
      onLaneReorder={(lane, target, position) => reorderTimelineLane(timeline.id, lane, target, position)}
      onRemoveLane={(lane) => removeTimelineLane(lane.id)}
      onWbsMove={async (sourceId, targetId, position) => {
        const historyBefore = store.actions.captureDataHistory()
        beginDataMutation()
        try {
          const revision = store.data.snapshot.timelines.find((candidate) => candidate.id === timeline.id)?.revision ?? timeline.revision
          await api.moveWbs(timeline.id, { clientRequestId: crypto.randomUUID(), baseRevision: revision, timeline_task_id: sourceId, target_timeline_task_id: targetId, position })
          if (position === 'indent' && !view.expandedBranches.includes(targetId)) {
            const next = { ...view, expandedBranches: [...view.expandedBranches, targetId] }
            setControllerView(timeline.id, next)
            void api.preferences(timeline.id, timelinePreferencePayload(next)).catch(() => undefined)
          }
          await refresh()
          recordTimelineHistory(historyBefore, timeline.id)
        } catch (error) {
          await dialogs.alert({ title: 'Hierarchy was not changed', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
        } finally {
          finishDataMutation()
        }
      }}
      onWbsBulkMove={async (sourceIds, targetId, position) => {
        const historyBefore = store.actions.captureDataHistory()
        beginDataMutation()
        try {
          const revision = store.data.snapshot.timelines.find((candidate) => candidate.id === timeline.id)?.revision ?? timeline.revision
          await api.moveWbsBulk(timeline.id, { clientRequestId: crypto.randomUUID(), baseRevision: revision, timeline_task_ids: sourceIds, target_timeline_task_id: targetId, position })
          await refresh()
          recordTimelineHistory(historyBefore, timeline.id)
        } catch (error) {
          const message = (error as Error).message === 'different_wbs_parent'
            ? 'Bulk dragging keeps the hierarchy intact. Select rows with the same parent and drop them beside one of their siblings.'
            : (error as Error).message
          await dialogs.alert({ title: 'Activities were not moved', message, tone: 'danger', confirmLabel: 'Close' })
        } finally {
          finishDataMutation()
        }
      }}
      onWbsReparent={async (sourceId, targetId) => {
        const timelineItems = snapshot.timelineTasks.filter((item) => item.timeline_id === timeline.id)
        const source = timelineItems.find((item) => item.id === sourceId)
        const target = timelineItems.find((item) => item.id === targetId)
        if (!source || !target || source.id === target.id) return
        const childrenByParent = new Map<string, string[]>()
        for (const item of timelineItems) if (item.parent_id) childrenByParent.set(item.parent_id, [...(childrenByParent.get(item.parent_id) || []), item.id])
        const descendants = new Set<string>()
        const queue = [...(childrenByParent.get(source.id) || [])]
        while (queue.length) {
          const id = queue.shift()!
          descendants.add(id)
          queue.push(...(childrenByParent.get(id) || []))
        }
        if (descendants.has(target.id)) {
          await dialogs.alert({ title: 'This parent cannot be used', message: 'An activity cannot be moved beneath one of its own descendants.', tone: 'danger', confirmLabel: 'Close' })
          return
        }
        let rangeResolution: 'reject' | 'clip_child' | 'expand_parent' = 'reject'
        if (source.start_date < target.start_date || source.finish_date > target.finish_date) {
          const taskName = snapshot.tasks.find((task) => task.id === source.task_id)?.title || 'The moved activity'
          const parentName = snapshot.tasks.find((task) => task.id === target.task_id)?.title || 'the selected parent'
          const answer = await dialogs.form({
            title: 'Schedule does not fit the new parent', message: `${taskName} (${source.start_date} to ${source.finish_date}) falls outside ${parentName} (${target.start_date} to ${target.finish_date}). Choose how to reconcile the dates before moving it.`, tone: 'info', confirmLabel: 'Move activity',
            fields: [{ name: 'resolution', label: 'Date resolution', type: 'select', value: 'clip_child', required: true, options: [
              { value: 'clip_child', label: 'Clip moved branch to the new parent range' }, { value: 'expand_parent', label: 'Expand the new parent to contain the moved branch' },
            ] }],
          })
          if (!answer) return
          rangeResolution = answer.resolution as typeof rangeResolution
        }
        const historyBefore = store.actions.captureDataHistory()
        beginDataMutation()
        try {
          const revision = store.data.snapshot.timelines.find((candidate) => candidate.id === timeline.id)?.revision ?? timeline.revision
          await api.moveWbs(timeline.id, { clientRequestId: crypto.randomUUID(), baseRevision: revision, timeline_task_id: sourceId, target_timeline_task_id: targetId, position: 'reparent', rangeResolution })
          if (!view.expandedBranches.includes(targetId)) {
            const next = { ...view, expandedBranches: [...view.expandedBranches, targetId] }
            setControllerView(timeline.id, next)
            void api.preferences(timeline.id, timelinePreferencePayload(next)).catch(() => undefined)
          }
          await refresh()
          recordTimelineHistory(historyBefore, timeline.id)
        } catch (error) {
          await dialogs.alert({ title: 'Activity was not moved', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
        } finally {
          finishDataMutation()
        }
      }}
      projectUsers={projectUsers}
      onAssignment={async (taskId, userId, responsibility) => {
        const projectUser = projectUsers.find((item) => item.user_id === userId)
        if (projectUser) await assignProjectUser(taskId, projectUser, responsibility, timeline.id)
      }}
      onAssignmentRemove={(assignment) => removeTaskAssignment(assignment, timeline.id)}
      onEditProjectUser={editProjectUser}
      onManageDependencies={manageDependencies}
      onDeliverablesSave={async (task, deliverables) => {
        beginDataMutation()
        try {
          await api.putTaskDeliverables(task.id, {
            baseRevision: task.deliverables_revision || 0,
            clientRequestId: crypto.randomUUID(),
            deliverables,
          })
          await refresh()
        } finally {
          finishDataMutation()
        }
      }}
      onOpenDeliverable={(deliverable: TaskDeliverable) => {
        if (deliverable.board_id) {
          onBoardChange(deliverable.board_id)
          return
        }
        if (deliverable.project_document_id) {
          setDocumentId(deliverable.project_document_id)
          setDocumentModelObjectId(null)
          setShowDocuments(true)
          return
        }
        if (deliverable.project_version_id) {
          setGovernanceTarget({ tab: 'versions', versionId: deliverable.project_version_id })
          setVersionsOpen(true)
          return
        }
        if (deliverable.bpmn_definition_id) {
          const definition = (store.data.snapshot.bpmnDefinitions || []).find((item) => item.id === deliverable.bpmn_definition_id)
          const node = definition ? Object.values(store.doc.board.nodes).find((item) => item.model_object_id === definition.processModelObjectId && item.node_type === 'bpmnContainer') : undefined
          if (node) openBpmnContent(node.id)
        }
      }}
      onAddMetadata={async (key) => {
        const taskIds = new Set(snapshot.timelineTasks.filter((item) => item.timeline_id === timeline.id).map((item) => item.task_id))
        const timelineTasks = snapshot.tasks.filter((task) => taskIds.has(task.id))
        const historyBefore = store.actions.captureDataHistory()
        for (const task of timelineTasks) store.actions.updateTask(task.id, { metadata_values: { ...task.metadata_values, [key]: '' } })
        beginDataMutation()
        const results = await Promise.allSettled(timelineTasks.map((task) => serializeDataMutation(`task:${task.id}`, () => api.patchTask(task.id, { metadata_values: { ...task.metadata_values, [key]: '' } }))))
        finishDataMutation()
        const failed = results.find((result): result is PromiseRejectedResult => result.status === 'rejected')
        if (failed) {
          try { await refresh() } catch { /* Deferred WebSocket reconciliation remains active. */ }
          await dialogs.alert({ title: 'Column was only partly added', message: `${(failed.reason as Error).message}. The table has been reconciled with the saved records.`, tone: 'danger', confirmLabel: 'Close' })
        } else recordTimelineHistory(historyBefore, timeline.id)
      }}
      hierarchyFilter={view.hierarchyFilter}
      expandedBranches={view.expandedBranches}
      userFilterIds={activeUserFilterIds}
      sortMode={view.sortMode}
      onExpandedChange={async (expanded, filter) => {
        const next = { ...view, hierarchyFilter: filter, expandedBranches: expanded }
        await saveView(next)
        if (filter !== view.hierarchyFilter) await saveDisplayPreference('hierarchy', filter, 'personal', next)
      }}
      tablePreferences={view.tablePreferences}
      onTablePreferencesChange={async (tablePreferences) => saveView({ ...view, tablePreferences })}
      onMaximiseView={() => canvasRef.current?.maximiseTimeline(node.id)}
      selectedItemId={selectedItemId}
      selectedItemIds={selectedItemIds}
      onSelectItem={(id, additive) => {
        store.actions.clearSelection()
        if (!additive) {
          store.actions.setTimelineTaskSelection([id], id, node.id)
          return
        }
        const timelineItemIds = new Set(snapshot.timelineTasks.filter((item) => item.timeline_id === timeline.id).map((item) => item.id))
        const next = new Set([...store.$timelineTaskSelections.get()].filter((itemId) => timelineItemIds.has(itemId)))
        next.has(id) ? next.delete(id) : next.add(id)
        store.actions.setTimelineTaskSelection(next, next.has(id) ? id : undefined, node.id)
      }}
      onImportTimeline={async (importRows, dryRun, clientRequestId, missingDateStrategy, deliverables, deliverablesMode, contract) => {
        const historyBefore = dryRun ? null : store.actions.captureDataHistory()
        if (!dryRun) beginDataMutation()
        try {
          const revision = store.data.snapshot.timelines.find((candidate) => candidate.id === timeline.id)?.revision ?? timeline.revision
          const report = await api.importTimeline(timeline.id, {
            clientRequestId, baseRevision: revision, dryRun, rows: importRows, missingDateStrategy,
            deliverables, deliverablesMode,
            workbookProjectId: contract?.projectId || undefined,
            workbookTimelineId: contract?.timelineId || undefined,
          })
          if (!dryRun) {
            await refresh()
            await queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] })
            if (historyBefore) recordTimelineHistory(historyBefore, timeline.id)
          }
          return report
        } finally {
          if (!dryRun) finishDataMutation()
        }
      }}
    /></Suspense>

    return [{
      node, chartHeight, contentWidth, contentChartWidth, contentChartHeight, contentTableHeight, renderedWidth, tableHeight,
      onCreateTask: () => openTimelineTaskCreation({ timelineId: timeline.id, timelineNodeId: node.id, anchorTimelineTaskId: selectedItemId || undefined, position: selectedItemId ? 'after' : undefined, origin: 'canvas' }),
      onFoldInView: () => void openCombinedTimelineCreator([timeline.id], [node]),
      header: <Suspense fallback={null}><TimelineContainerHeader
        snapshot={snapshot} timeline={timeline} hierarchyFilter={view.hierarchyFilter}
        projectUsers={projectUsers}
        userFilterIds={activeUserFilterIds}
        sortMode={view.sortMode}
        gridFrequency={view.gridFrequency}
        sharedHierarchyFilter={view.sharedHierarchyFilter}
        sharedGridFrequency={view.sharedGridFrequency}
        personalOverrides={view.personalOverrides}
        effectiveGridFrequency={(timeline.display_config.gridFrequency || 'daily') as TimelineGridFrequency}
        hasPersonalRange={Boolean(view.visibleRange)}
        canEditSharedRange={canAssignProjectUsers}
        onHierarchyFilter={async (filter, scope) => {
          const next = { ...view, hierarchyFilter: filter, expandedBranches: filter === 'all' ? [...parentIds] : [] }
          store.actions.setTimelineTaskSelection([])
          await saveDisplayPreference('hierarchy', filter, scope, next)
        }}
        onUserFilter={async (userFilterIds) => {
          store.actions.setTimelineTaskSelection([])
          await saveView({ ...view, userFilterIds })
        }}
        onSortMode={async (sortMode) => saveView({ ...view, sortMode })}
        onGridFrequency={async (gridFrequency, scope) => saveDisplayPreference('grid', gridFrequency, scope, { ...view, gridFrequency })}
        onResetDisplayPreference={async (setting) => saveDisplayPreference(setting, undefined, 'personal', view, true)}
        onVisibleRange={async (scope, start, finish) => {
          const result = await api.updateTimelineVisibleRange(timeline.id, { scope, start, finish })
          if (result.scope === 'personal') {
            setControllerView(timeline.id, { ...view, visibleRange: { start, finish }, personalOverrides: { ...view.personalOverrides, dateRange: true } })
            return
          }
          store.actions.updateTimeline(canonicalTimeline.id, result.timeline)
          setControllerView(timeline.id, { ...view, visibleRange: null, personalOverrides: { ...view.personalOverrides, dateRange: false } })
        }}
        onResetPersonalRange={async () => {
          const next = { ...view, visibleRange: null, personalOverrides: { ...view.personalOverrides, dateRange: false } }
          setControllerView(timeline.id, next)
          await api.preferences(timeline.id, timelinePreferencePayload(next))
        }}
        onMaximiseView={() => canvasRef.current?.maximiseTimeline(node.id)}
      /></Suspense>,
      table,
    }]
  })
  const combinedTimelineOverlays: TimelineOverlaySpec[] = combinedTimelineNodes.flatMap((node) => {
    const ids = combinedTimelineIds(node)
    const view = combinedViewForNode(node, snapshot)
    if (!ids.length && !view) return []
    const chartHeight = Math.max(180, Number(node.payload.chartHeight) || node.height || 480)
    const renderedWidth = Math.max(400, node.width || 960)
    const setGrouping = (grouping: CombinedTimelineGrouping) => store.actions.updateNode(node.id, { payload: { ...node.payload, grouping } })
    const toggleTimeline = (timelineId: string) => {
      const collapsed = new Set(Array.isArray(node.payload.collapsedTimelineIds) ? node.payload.collapsedTimelineIds.filter((value): value is string => typeof value === 'string') : [])
      collapsed.has(timelineId) ? collapsed.delete(timelineId) : collapsed.add(timelineId)
      store.actions.updateNode(node.id, { payload: { ...node.payload, collapsedTimelineIds: [...collapsed] } })
    }
    return [{
      node,
      chartHeight,
      contentWidth: renderedWidth,
      contentChartWidth: renderedWidth,
      contentChartHeight: chartHeight,
      contentTableHeight: 0,
      renderedWidth,
      tableHeight: 0,
      onManageView: () => void manageCombinedTimelineSources(node),
      header: <CombinedTimelineHeader node={node} snapshot={snapshot} canEditSharedSettings={canAssignProjectUsers} onGroupingChange={setGrouping} onManageSources={() => void manageCombinedTimelineSources(node)} onMaximise={() => canvasRef.current?.maximiseTimeline(node.id)} />,
      body: <CombinedTimelineBody node={node} snapshot={snapshot} onToggleTimeline={toggleTimeline} onOpenTask={(timeline, item, context) => void openCombinedTimelineTask(timeline, item, context)} onScheduleChange={(timeline, item, context, dates) => void changeCombinedTimelineSchedule(timeline, item, context, dates)} />,
    }]
  })
  const timelineOverlays = [...sourceTimelineOverlays, ...combinedTimelineOverlays]
  const explorerResourceSize = (resource: ExplorerResource) => {
    if (resource.kind === 'board') return { width: 190, height: 108 }
    if (resource.kind === 'projectUser') return { width: 150, height: 100 }
    if (resource.kind !== 'item') return { width: 150, height: 100 }
    if (resource.value.object_type === 'timeline') return { width: 1120, height: 680 }
    if (resource.value.object_type === 'bpmnContainer') return { width: 760, height: 480 }
    const shape = String(resource.value.metadata_values.node_shape || '')
    if (shape === 'circle' || shape === 'diamond') return { width: 130, height: 130 }
    if (shape === 'pill') return { width: 170, height: 84 }
    return { width: 150, height: 100 }
  }

  const placeExplorerResources = async (resources: ExplorerResource[], drop: { point: { x: number; y: number }; targetNodeId: string | null }, clientX: number, clientY: number) => {
    if (!resources.length || !resources.every(canPlaceExplorerResource)) {
      await dialogs.alert({ title: 'Selection cannot be added to the canvas', message: 'Every selected row must support canvas placement.', tone: 'info', confirmLabel: 'Close' })
      return false
    }
    if (resources.length === 1) {
      const resource = resources[0]
      if (resource.kind === 'projectUser') {
        const taskId = canvasRef.current?.resolveTimelineTaskDrop(clientX, clientY)
        if (taskId) {
          await assignProjectUser(taskId, resource.value, 'responsible')
          return true
        }
      }
      if (resource.kind === 'item') {
        const bpmnDropTarget = drop.targetNodeId ? store.doc.board.nodes[drop.targetNodeId] : null
        const linkedRole = linkedRoleMetadata(resource.value)
        if (bpmnDropTarget && isBpmnNode(bpmnDropTarget) && linkedRole) {
          const laneTarget = bpmnLaneForNode(bpmnDropTarget)
          if (linkedRole.role_kind === 'business_role') {
            if (laneTarget) return replaceLaneBusinessRole(laneTarget, resource.value)
            const structuralTarget = ['bpmnContainer', 'bpmnPool'].includes(bpmnDropTarget.node_type)
              ? bpmnDropTarget
              : bpmnDropTarget.parent_node_id && ['bpmnContainer', 'bpmnPool'].includes(store.doc.board.nodes[bpmnDropTarget.parent_node_id]?.node_type)
                ? store.doc.board.nodes[bpmnDropTarget.parent_node_id]
                : bpmnProcessForNode(store.doc.board, bpmnDropTarget)
            if (structuralTarget) {
              insertBpmnLane(structuralTarget.id, resource.value.name, resource.value)
              return true
            }
          }
          if (linkedRole.role_kind === 'application_role' && laneTarget) return addLaneApplicationRole(laneTarget, resource.value)
        }
        if (bpmnDropTarget && isBpmnNode(bpmnDropTarget) && resource.value.object_type !== 'bpmnContainer') {
          if (linkedRole?.role_kind === 'application_role') {
            const source = placeModelObjectInstance(resource.value, drop.point)
            return Boolean(source)
          }
          const structuralTarget = ['bpmnContainer', 'bpmnPool', 'bpmnLane'].includes(bpmnDropTarget.node_type)
            ? bpmnDropTarget
            : bpmnDropTarget.parent_node_id && ['bpmnContainer', 'bpmnPool', 'bpmnLane'].includes(store.doc.board.nodes[bpmnDropTarget.parent_node_id]?.node_type)
              ? store.doc.board.nodes[bpmnDropTarget.parent_node_id]
              : bpmnProcessForNode(store.doc.board, bpmnDropTarget)
          if (structuralTarget) {
            setBpmnContentSource(resource.value)
            setBpmnContentInitialKind('bpmnTask')
            setBpmnContentLaneDraft(null)
            setBpmnContentContainerId(structuralTarget.id)
            return true
          }
        }
        const timelineTarget = canvasRef.current?.resolveTimelineDrop(clientX, clientY)
        if (timelineTarget && resource.value.object_type !== 'timeline') {
          const timelineName = store.data.snapshot.timelines.find((timeline) => timeline.id === timelineTarget.timelineId)?.name || 'the timeline'
          const confirmed = await dialogs.confirm({
            title: `Add ${resource.value.name} as a timeline activity?`,
            message: `This creates one activity in ${timelineName}. The Explorer item remains separate.`,
            confirmLabel: 'Create activity', cancelLabel: 'Keep separate', tone: 'info',
          })
          if (confirmed) await dropModelObjectOnTimeline(resource.value, timelineTarget)
          return confirmed
        }
        if (resource.value.object_type === 'bpmnContainer') {
          setBpmnPlacementChoice({ item: resource.value, point: drop.point, targetNodeId: drop.targetNodeId })
          return true
        }
      }
      const source = resource.kind === 'board'
        ? placeBoardReferenceInstance(resource.value, drop.point)
        : resource.kind === 'projectUser'
          ? placeProjectUserInstance(resource.value, drop.point)
          : resource.kind === 'item' ? placeModelObjectInstance(resource.value, drop.point) : null
      if (source) await applyExplorerNodeDrop(source, resource.kind === 'item' && linkedRoleMetadata(resource.value)?.role_kind === 'application_role' ? null : drop.targetNodeId)
      return true
    }

    const multiBpmnTarget = drop.targetNodeId ? store.doc.board.nodes[drop.targetNodeId] : null
    const multiApplicationRoles = resources.every((resource) => resource.kind === 'item' && linkedRoleMetadata(resource.value)?.role_kind === 'application_role')
      ? resources.map((resource) => (resource as ExplorerResource & { kind: 'item' }).value)
      : []
    const multiLaneTarget = multiBpmnTarget && isBpmnNode(multiBpmnTarget) ? bpmnLaneForNode(multiBpmnTarget) : null
    if (multiLaneTarget && multiApplicationRoles.length === resources.length) return addLaneApplicationRoles(multiLaneTarget, multiApplicationRoles)

    const timelineTarget = canvasRef.current?.resolveTimelineDrop(clientX, clientY)
    const timelineItems = resources.every((resource) => resource.kind === 'item' && resource.value.object_type !== 'timeline')
      ? resources.map((resource) => (resource as ExplorerResource & { kind: 'item' }).value)
      : []
    if (timelineTarget && timelineItems.length === resources.length) {
      const timelineName = store.data.snapshot.timelines.find((timeline) => timeline.id === timelineTarget.timelineId)?.name || 'the timeline'
      const confirmed = await dialogs.confirm({
        title: `Add ${resources.length} selected items as activities?`,
        message: `This creates one activity per selected Explorer item in ${timelineName}. The source items remain separate.`,
        confirmLabel: `Create ${resources.length} activities`, cancelLabel: 'Keep separate', tone: 'info',
      })
      if (!confirmed) return false
      for (const item of timelineItems) await dropModelObjectOnTimeline(item, timelineTarget)
      return true
    }

    const sizes = resources.map(explorerResourceSize)
    const points = compactExplorerGrid(sizes, drop.point)
    for (let index = 0; index < resources.length; index += 1) {
      const resource = resources[index]
      const point = points[index]
      if (resource.kind === 'board') placeBoardReferenceInstance(resource.value, point)
      else if (resource.kind === 'projectUser') placeProjectUserInstance(resource.value, point)
      else if (resource.kind === 'item' && resource.value.object_type === 'bpmnContainer') {
        const mode = await dialogs.choose({
          title: `Add ${resource.value.name}`,
          message: 'Choose how to place this BPMN process as part of the selection.',
          choices: [
            { value: 'reference', label: 'Process reference', description: 'Adds a compact reference to the process.' },
            { value: 'entire', label: 'Entire BPMN diagram', description: 'Adds the complete process graph.' },
          ],
          cancelLabel: 'Skip process',
        })
        if (mode === 'entire') await placeBpmnProcessInstance(resource.value, point)
        else if (mode === 'reference') placeModelObjectInstance(resource.value, point)
      } else if (resource.kind === 'item') placeModelObjectInstance(resource.value, point)
    }
    return true
  }

  const contextIsSection = explorerContextMenu?.kind === 'section'
  const contextIsManagedDbmlTable = explorerContextMenu?.kind === 'item' && explorerContextMenu.value.object_type === 'dbmlTable'
  const contextIsAccessContainer = explorerContextMenu?.kind === 'boardFolder' || explorerContextMenu?.kind === 'itemFolder'
  const contextCanEdit = explorerContextMenu?.kind === 'projectUser'
    ? Boolean(canManageProjectUsers && explorerContextMenu.value.id && explorerContextMenu.value.role !== 'owner')
    : explorerContextMenu?.kind === 'board' || explorerContextMenu?.kind === 'item'
      ? Boolean(canAssignProjectUsers && !contextIsManagedDbmlTable)
      : false
  const contextLabel = explorerContextMenu
    ? explorerContextMenu.kind === 'section' ? explorerContextMenu.label
      : explorerContextMenu.kind === 'projectUser' ? explorerContextMenu.value.display_name
      : explorerContextMenu.kind === 'databaseTable' ? explorerContextMenu.value.table.qualified_name
        : explorerContextMenu.value.name
    : ''
  const contextResources = explorerContextMenu && explorerContextMenu.kind !== 'section' ? selectedResourcesFor(explorerContextMenu) : []
  const contextCanMoveBoards = contextResources.length > 0 && contextResources.every(canMoveBoardResourceToFolder)
  const contextTimelineIds = contextResources.every((resource) => resource.kind === 'item' && resource.value.object_type === 'timeline' && resource.value.timeline_id)
    ? contextResources.map((resource) => String(resource.kind === 'item' ? resource.value.timeline_id : '')).filter(Boolean)
    : []
  const contextCanDeleteSelection = contextResources.length > 0 && contextResources.every(canDeleteExplorerResource)

  return <main
    className={`workspace ${draggingExplorerResource ? `workspace--explorer-dragging${!explorerPinned && explorerDrawerReceded ? ' workspace--explorer-dragging-unpinned' : ''}` : ''} ${(aiLayout.open && aiLayout.pinned) || guideOpen ? 'workspace--ai-pinned' : ''}`.trim()}
    style={{
      top: visualViewportBounds.offsetTop,
      left: visualViewportBounds.offsetLeft,
      width: visualViewportBounds.width,
      height: visualViewportBounds.height,
      '--ai-panel-width': `${guideOpen ? 440 : aiLayout.width}px`,
    } as CSSProperties}
    onDragOverCapture={(event) => {
      if (!event.dataTransfer.types.includes(CANVAS_SHAPE_DRAG_TYPE) && !event.dataTransfer.types.includes('application/x-explorer-resources') && !event.dataTransfer.types.includes('application/x-project-user') && !event.dataTransfer.types.includes('application/x-model-object') && !event.dataTransfer.types.includes('application/x-board-reference')) return
      event.preventDefault()
      event.dataTransfer.dropEffect = 'copy'
      if (draggingExplorerResource) {
        setExplorerDragPreview((current) => current ? { ...current, x: event.clientX, y: event.clientY } : current)
        const overExplorer = event.target instanceof Element && Boolean(event.target.closest('#workspace-navigation-drawer'))
        if (!explorerPinned) setExplorerDrawerReceded(!overExplorer && Boolean(canvasRef.current?.resolveCanvasDrop(event.clientX, event.clientY)))
      }
    }}
    onDragEndCapture={finishExplorerDrag}
    onDropCapture={(event) => {
      const draggedShape = event.dataTransfer.getData(CANVAS_SHAPE_DRAG_TYPE)
      if (isCanvasPaletteShape(draggedShape)) {
        event.preventDefault()
        event.stopPropagation()
        const point = canvasRef.current?.resolveCanvasPoint(event.clientX, event.clientY)
        if (point) createCanvasShapeAt(store, draggedShape, point)
        return
      }
      if (event.dataTransfer.types.includes('application/x-explorer-resources') || event.dataTransfer.types.includes('application/x-project-user') || event.dataTransfer.types.includes('application/x-model-object') || event.dataTransfer.types.includes('application/x-board-reference')) {
        finishExplorerDrag()
      }
      const serializedExplorerResources = event.dataTransfer.getData('application/x-explorer-resources')
      if (serializedExplorerResources) {
        const droppedInExplorer = event.target instanceof Element && Boolean(event.target.closest('#workspace-navigation-drawer'))
        if (droppedInExplorer) return
        const drop = canvasRef.current?.resolveCanvasDrop(event.clientX, event.clientY)
        if (!drop) return
        event.preventDefault()
        event.stopPropagation()
        try {
          const { keys } = JSON.parse(serializedExplorerResources) as { keys?: string[] }
          const resources = (keys || []).map((key) => explorerResourcesByKey.get(key)).filter((resource): resource is ExplorerResource => Boolean(resource))
          void placeExplorerResources(resources, drop, event.clientX, event.clientY).then((placed) => {
            if (placed && !explorerPinned) setNavigationOpen(false)
          })
        } catch { /* Ignore malformed external drag data. */ }
        return
      }
      const serializedBoard = event.dataTransfer.getData('application/x-board-reference')
      if (serializedBoard) {
        event.preventDefault()
        event.stopPropagation()
        try {
          const { boardId: targetBoardId } = JSON.parse(serializedBoard) as { boardId?: string }
          const targetBoard = boardsQuery.data?.find((candidate) => candidate.id === targetBoardId)
          const point = canvasRef.current?.resolveCanvasPoint(event.clientX, event.clientY)
          if (targetBoard && point) {
            placeBoardReferenceInstance(targetBoard, point)
            if (!explorerPinned) setNavigationOpen(false)
          }
        } catch { /* Ignore malformed external drag data. */ }
        return
      }
      const serializedModelObject = event.dataTransfer.getData('application/x-model-object')
      if (serializedModelObject) {
        event.preventDefault()
        event.stopPropagation()
        try {
          const { modelObjectId } = JSON.parse(serializedModelObject) as { modelObjectId?: string }
          const item = modelObjects.find((candidate) => candidate.id === modelObjectId)
          if (item) {
            const timelineTarget = canvasRef.current?.resolveTimelineDrop(event.clientX, event.clientY)
            if (timelineTarget) {
              void dropModelObjectOnTimeline(item, timelineTarget)
            } else {
              const point = canvasRef.current?.resolveCanvasPoint(event.clientX, event.clientY)
              if (point) {
                if (item.object_type === 'bpmnContainer') setBpmnPlacementChoice({ item, point })
                else placeModelObjectInstance(item, point)
                if (!explorerPinned) setNavigationOpen(false)
              }
            }
          }
        } catch { /* Ignore malformed external drag data. */ }
        return
      }
      const serialized = event.dataTransfer.getData('application/x-project-user')
      if (!serialized) return
      event.preventDefault()
      event.stopPropagation()
      const taskId = canvasRef.current?.resolveTimelineTaskDrop(event.clientX, event.clientY)
      try {
        const { userId } = JSON.parse(serialized) as { userId?: string }
        const projectUser = projectUsers.find((item) => item.user_id === userId)
        if (!projectUser) return
        if (taskId) {
          void assignProjectUser(taskId, projectUser, 'responsible')
          return
        }
        const point = canvasRef.current?.resolveCanvasPoint(event.clientX, event.clientY)
        if (point) {
          placeProjectUserInstance(projectUser, point)
          if (!explorerPinned) setNavigationOpen(false)
        }
      } catch { /* Ignore malformed external drag data. */ }
    }}
  >
    <header className="workspace-header">
      <div className="workspace-project-nav">
      <button
        className={`workspace-menu-button ${navigationOpen ? 'active' : ''}`}
        type="button"
        aria-label={navigationOpen ? 'Close project explorer' : 'Open project explorer'}
        data-tooltip={navigationOpen ? 'Close project explorer' : 'Open project explorer'}
        data-tooltip-align="start"
        aria-expanded={navigationOpen}
        aria-controls="workspace-navigation-drawer"
        data-tour="project-explorer"
        onClick={() => {
          setMobileActionsOpen(false)
          if (!navigationOpen && compactWorkspace) setBoardsExpanded(true)
          setNavigationOpen((open) => !open)
        }}
      ><HeaderIcon path="M4 7h16M4 12h16M4 17h16" /></button>
      {!compactWorkspace && <a className="nav-action workspace-projects-link" href="/projects" onClick={(event) => { event.preventDefault(); onBack() }} data-tooltip={backLabel} aria-label={backLabel}><HeaderIcon path="M19 12H5m6-6-6 6 6 6" /></a>}
      {!compactWorkspace && (workspaceInteractive ? <Suspense fallback={<span className="workspace-current-board">{snapshot.board.name}</span>}><WorkspaceBoardSwitcher
        boards={boardsQuery.data || []}
        folders={boardFolders}
        activeBoardId={boardId}
        activeBoardName={snapshot.board.name}
        loading={boardsQuery.isPending || boardFoldersQuery.isPending}
        loadError={boardsQuery.isError || boardFoldersQuery.isError}
        onOpen={() => setBoardDirectoryRequested(true)}
        onRetry={() => {
          void boardsQuery.refetch()
          void boardFoldersQuery.refetch()
        }}
        onBoardSelect={onBoardChange}
        onCreateBoard={createProjectBoard}
      /></Suspense> : <span className="workspace-current-board">{snapshot.board.name}</span>)}
      {!compactWorkspace && <button className={`nav-action nav-action--label workspace-guide-action${guideOpen ? ' active' : ''}`} type="button" aria-label="Open board guide" aria-expanded={guideOpen} onClick={(event) => {
        guideReturnFocusRef.current = event.currentTarget
        setMobileActionsOpen(false)
        setAiCloseRequest((request) => request + 1)
        setGuideOpen(true)
      }}><HeaderIcon path="M6 3.5h9l3 3v14H6zm8.5 0v4h3.5M9 11h6M9 15h6" /><span>Guide</span></button>}
      </div>
      <div className="workspace-header__spacer" />
      <div className="workspace-utility-nav">
      <a className="workspace-brand" href="/projects" onClick={(event) => { event.preventDefault(); onBack() }} aria-label="Go to all projects" data-tooltip="All projects" data-tooltip-align="start">
        <CostructWordmark />
      </a>
      <WorkspaceHistoryControls store={store} onHistory={(direction) => void applyHistory(direction)} />
      <button
        className={`nav-action workspace-find-action ${canvasFindOpen ? 'active' : ''}`}
        type="button"
        aria-label="Find on current board"
        aria-expanded={canvasFindOpen}
        data-tooltip="Find on current board (Ctrl/⌘+F)"
        onClick={() => {
          setNotificationsOpen(false)
          setAccountOpen(false)
          setMobileActionsOpen(false)
          setCanvasFindOpen(true)
        }}
      ><HeaderIcon path="m20 20-4.2-4.2M18 11a7 7 0 1 1-14 0 7 7 0 0 1 14 0z" /></button>
      {!compactWorkspace && <div className="workspace-header-popover" onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setNotificationsOpen(false) }}>
        <button className={`nav-action workspace-notifications${saveFailureNotice || bpmnRecoveryNotice?.pending ? ' has-unread' : ''}`} type="button" data-tooltip="Notifications" aria-label={saveFailureNotice || bpmnRecoveryNotice?.pending ? 'Notifications, changes need attention' : 'Notifications'} aria-haspopup="menu" aria-expanded={notificationsOpen} onClick={() => { setAccountOpen(false); setNotificationsOpen((open) => !open) }}><HeaderIcon path="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 8h18c0-1-3-1-3-8M10 20h4" /></button>
        {notificationsOpen && <section className="workspace-header-menu workspace-notification-menu" role="menu" aria-label="Notifications menu"><header><strong>Notifications</strong><span>Live</span></header>{bpmnRecoveryNotice && bpmnRecoveryNotice.pending > 0 && <article className={bpmnRecoveryNotice.state === 'attention' ? 'is-error' : ''}><i className={bpmnRecoveryNotice.state === 'attention' ? 'is-save-failed' : 'is-offline'} /><div><strong>{bpmnRecoveryNotice.pending} BPMN edit{bpmnRecoveryNotice.pending === 1 ? '' : 's'} waiting to save</strong><small>{bpmnRecoveryNotice.message}</small><button type="button" onClick={() => { void bpmnEditRecoveryRef.current?.retry() }}>Retry saving BPMN edits</button><button type="button" onClick={() => { const ids = bpmnEditRecoveryRef.current?.pending().map(entry => entry.nodeId).filter(id => Object.hasOwn(store.doc.board.nodes, id)) || []; store.actions.setSelection(ids); setNotificationsOpen(false) }}>Show pending elements</button></div></article>}{saveFailureNotice && <article className="is-error"><i className="is-save-failed" /><div><strong>Canvas change not saved</strong><small>{saveFailureNotice.message}</small></div><button type="button" aria-label="Dismiss save failure notification" onClick={() => setSaveFailureNotice(null)}>×</button></article>}<article><i className={`is-${syncStatus.replace(/\s+/g, '-')}`} /><div><strong>Canvas {syncStatus}</strong><small>{syncStatus === 'saved' ? 'Your latest project changes are safely stored.' : syncStatus === 'save failed' ? 'The latest save did not complete. Review the board and the notification above.' : syncStatus === 'offline' ? 'Costruct will retry when the connection is available.' : 'Costruct is reconciling the latest canvas changes.'}</small></div></article><article><i className="is-ready" /><div><strong>AI governance ready</strong><small>Project actions remain reviewable and bounded by your role.</small></div></article><footer>{saveFailureNotice || bpmnRecoveryNotice?.pending ? 'Changes waiting to save' : 'No unread notifications'}</footer></section>}
      </div>}
      <div className="workspace-header-actions">
        <button className="nav-action nav-action--label workspace-save-version" type="button" aria-label="Save version" disabled={!canSaveProjectVersion || versionSaving || syncStatus === 'saving'} onClick={() => void saveProjectVersion()} data-tooltip={canSaveProjectVersion ? 'Save a new project version' : 'Editors can save project versions'} data-tooltip-align="end"><HeaderIcon path="M5 4.5h12l2 2v13H5zm3 0v5h8v-5M8 19.5v-6h8v6" /><span>{versionSaving ? 'Saving…' : versionSaveNotice || 'Save version'}</span></button>
      </div>
      <div className="workspace-actions-control" onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setMobileActionsOpen(false) }}>
        <button className={`workspace-mobile-actions-button ${mobileActionsOpen ? 'active' : ''}`} type="button" aria-label="Project actions" data-tooltip="More project actions" data-tooltip-align="end" aria-haspopup="menu" aria-expanded={mobileActionsOpen} aria-controls="workspace-mobile-actions" onClick={() => { setNavigationOpen(false); setMobileActionsOpen((open) => !open) }}><HeaderIcon path="M5 12h.01M12 12h.01M19 12h.01" /></button>
        {mobileActionsOpen && <section id="workspace-mobile-actions" className="workspace-mobile-actions" aria-label="Project actions menu" role="menu">
          <button className="workspace-mobile-actions__mobile-only" role="menuitem" type="button" onClick={() => { setMobileActionsOpen(false); setCanvasFindOpen(true) }}><HeaderIcon path="m20 20-4.2-4.2M18 11a7 7 0 1 1-14 0 7 7 0 0 1 14 0z" />Find on canvas</button>
          <button className="workspace-mobile-actions__mobile-only" role="menuitem" type="button" disabled={!canSaveProjectVersion || versionSaving || syncStatus === 'saving'} onClick={() => { setMobileActionsOpen(false); void saveProjectVersion() }}><HeaderIcon path="M5 4.5h12l2 2v13H5zm3 0v5h8v-5M8 19.5v-6h8v6" />{versionSaving ? 'Saving…' : 'Save version'}</button>
          <button className="workspace-mobile-actions__mobile-only" role="menuitem" type="button" onClick={() => { setMobileActionsOpen(false); setCameraOpenRequest((request) => request + 1) }}><HeaderIcon path="M4 8h3l1.5-2h7L17 8h3v10H4zm8 2.5a3 3 0 1 0 0 6 3 3 0 0 0 0-6z" />Camera</button>
          <button className="workspace-mobile-actions__mobile-only" role="menuitem" type="button" onClick={(event) => { guideReturnFocusRef.current = event.currentTarget; setMobileActionsOpen(false); setAiCloseRequest((request) => request + 1); setGuideOpen(true) }}><HeaderIcon path="M6 3.5h9l3 3v14H6zm8.5 0v4h3.5M9 11h6M9 15h6" />Board guide</button>
          <button role="menuitem" type="button" onClick={() => { setMobileActionsOpen(false); setGovernanceTarget({ tab: 'versions' }); setVersionsOpen(true) }}><HeaderIcon path="M12 7v5l3 2M5.2 6.2A8 8 0 1 1 4 12M4 5v4h4" />Versions &amp; dossier</button>
          <button role="menuitem" type="button" onClick={() => { setMobileActionsOpen(false); setGovernanceTarget({ tab: 'approvals' }); setVersionsOpen(true) }}><HeaderIcon path="M12 3 20 6v5c0 5-3.4 8.4-8 10-4.6-1.6-8-5-8-10V6zm-3 9 2 2 4-4" />My approvals</button>
          <button role="menuitem" type="button" onClick={() => { setMobileActionsOpen(false); setDocumentModelObjectId(null); setShowDocuments(true) }}><HeaderIcon path="M6 3.5h9l3 3v14H6zm8.5 0v4h3.5M9 11h6M9 15h6" />Documentation</button>
          <button role="menuitem" type="button" onClick={() => { setMobileActionsOpen(false); setShowMcpSetup(true) }}><HeaderIcon path="M8 9V7a4 4 0 0 1 8 0v2m-9 0h10a2 2 0 0 1 2 2v7H5v-7a2 2 0 0 1 2-2zm3 4h.01M14 13h.01" />MCP access</button>
          {canManageProjectUsers && <button role="menuitem" type="button" onClick={() => { setMobileActionsOpen(false); setShowProjectAIAdmin(true) }}><HeaderIcon path="M12 3a3 3 0 1 1 0 6 3 3 0 0 1 0-6ZM5 21v-2a7 7 0 0 1 14 0v2M19 4v4m-2-2h4" />AI administration</button>}
          <button role="menuitem" type="button" onClick={() => { setMobileActionsOpen(false); setShowSupport(true) }}><HeaderIcon path="M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17zm0 3a5.5 5.5 0 0 1 5.5 5.5M12 17.5A5.5 5.5 0 0 1 6.5 12M8.1 8.1l2.1 2.1m3.6 3.6 2.1 2.1m0-7.8-2.1 2.1m-3.6 3.6-2.1 2.1" />Support</button>
          <button role="menuitem" type="button" onClick={() => { setMobileActionsOpen(false); onSubscriptions() }}><HeaderIcon path="M4 6.5h16v11H4zm0 4h16M7 14.5h4" />Subscriptions &amp; billing</button>
          <button role="menuitem" type="button" data-testid="replay-canvas-tour" onClick={() => {
            setMobileActionsOpen(false)
            setNavigationOpen(false)
            setNotificationsOpen(false)
            setAccountOpen(false)
            canvasTourOfferedRef.current = true
            setCanvasTourReplay(currentUser.canvas_tour_status !== 'pending')
            setCanvasTourStage('running')
          }}><HeaderIcon path="M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17M12 7v5l3 2" />Take canvas tour</button>
          <div className="workspace-mobile-actions__divider" role="separator" />
          <button role="menuitem" type="button" onClick={() => { setMobileActionsOpen(false); setProjectSettingsTab('appearance') }}><HeaderIcon path="M12 15.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zm7.4-3.5a7.9 7.9 0 0 0-.1-1l2-1.6-2-3.4-2.5 1a8 8 0 0 0-1.8-1L14.6 3h-4l-.4 3a8 8 0 0 0-1.8 1L5.9 6 4 9.4 6 11a8 8 0 0 0 0 2l-2 1.6L5.9 18l2.5-1a8 8 0 0 0 1.8 1l.4 3h4l.4-3a8 8 0 0 0 1.8-1l2.5 1 2-3.4-2-1.6a7.9 7.9 0 0 0 .1-1z" />Settings</button>
          <button role="menuitem" type="button" aria-label="Export" onClick={() => { setMobileActionsOpen(false); setShowCanvasExport(true) }}><HeaderIcon path="M12 3v12m0 0 4-4m-4 4-4-4M5 15v4h14v-4" />Export canvas…</button>
        </section>}
      </div>
      {workspaceInteractive && <Suspense fallback={null}><ProjectPresence users={presenceUsers} currentBoardId={boardId} mcpActive={mcpActivityAt > 0} /></Suspense>}
      <span className={`sync-status sync-status--${syncStatus.replace(/\s+/g, '-')}`}><i />{syncStatus}</span>
      <div className="workspace-header-popover workspace-account-control" onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setAccountOpen(false) }}>
        <button className="workspace-user-avatar" type="button" title={currentUser.email} aria-label="Account menu" aria-haspopup="menu" aria-expanded={accountOpen} onClick={() => { setNotificationsOpen(false); setAccountOpen((open) => !open) }}>{currentUser.display_name.trim().split(/\s+/).slice(0, 2).map((part) => part[0]).join('').toUpperCase() || currentUser.email[0].toUpperCase()}</button>
        {accountOpen && <section className="workspace-header-menu workspace-account-menu" role="menu" aria-label="Account menu"><header><span className="workspace-user-avatar" aria-hidden="true">{currentUser.display_name.trim().split(/\s+/).slice(0, 2).map((part) => part[0]).join('').toUpperCase() || currentUser.email[0].toUpperCase()}</span><div><strong>{currentUser.display_name}</strong><small>{currentUser.email}</small></div></header><p><span>Project role</span><strong>{currentProjectUser?.role || 'member'}</strong></p><label className="workspace-account-cursor"><input type="checkbox" checked={Boolean(panePreferencesQuery.data?.user_collaboration.share_cursor)} disabled={!panePreferencesQuery.data?.project_collaboration.live_cursors_enabled} onChange={(event) => void updateCursorSharing(event.target.checked)} /><span><strong>Share my pointer</strong><small>{panePreferencesQuery.data?.project_collaboration.live_cursors_enabled ? 'Visible only while you use this project.' : 'A project administrator must enable shared pointers first.'}</small></span></label><button type="button" role="menuitem" onClick={() => { setAccountOpen(false); onSubscriptions() }}><HeaderIcon path="M4 6.5h16v11H4zm0 4h16M7 14.5h4" />Subscriptions &amp; billing</button><a href="/projects" role="menuitem" onClick={(event) => { event.preventDefault(); setAccountOpen(false); onBack() }}><HeaderIcon path="M19 12H5m6-6-6 6 6 6" />All projects</a></section>}
      </div>
      </div>
    </header>
    {versionsOpen && <Suspense fallback={<FeatureLoading label="Loading version history…" />}><ProjectVersionsPanel
      projectId={projectId}
      target={governanceTarget}
      open={versionsOpen}
      pinned={versionsPinned}
      width={paneState.versions.width}
      onClose={() => { setVersionsOpen(false); setGovernanceTarget(null) }}
      onPinnedChange={(pinned) => {
        persistPaneState({ ...paneState, versions: { ...paneState.versions, pinned } })
        if (pinned) setVersionsOpen(true)
      }}
      onWidthChange={(width) => setPaneState((current) => ({ ...current, versions: { ...current.versions, width } }))}
      onWidthCommit={(width) => persistPaneState({ ...paneState, versions: { ...paneState.versions, width } })}
      canRename={Boolean(canSaveProjectVersion)}
      canManageReviews={Boolean(canSaveProjectVersion)}
      canRelease={Boolean(canManageProjectUsers)}
      canRestore={Boolean(canManageProjectUsers)}
      currentUserId={currentUser.id}
      projectUsers={projectUsers}
      onView={setViewingVersion}
      onOpenReadinessSource={(finding) => {
        const source = finding.source
        if (source.board_id && source.board_id !== boardId) {
          crossBoardFocusRef.current = { boardId: source.board_id, nodeId: source.node_id || undefined, processId: source.process_id || undefined, controlId: source.control_id || undefined }
          onBoardChange(source.board_id)
          return
        }
        if (source.node_id) canvasRef.current?.revealFindTarget({ kind: 'node', nodeId: source.node_id })
        if (source.process_id) {
          setBpmnControlsFocus({ nodeId: source.node_id || undefined, controlId: source.control_id || undefined })
          setBpmnControlsProcessId(source.process_id)
        }
      }}
      onOpenProgrammePlan={(result) => {
        const placement = result.placements?.find((item) => item.boardId === boardId) || result.placements?.[0]
        setVersionsOpen(false)
        if (!placement) {
          setNavigationOpen(true)
          setExpandedExplorerTimelines((current) => current.includes(result.timelineId) ? current : [...current, result.timelineId])
          return
        }
        if (placement.boardId !== boardId) {
          crossBoardFocusRef.current = { boardId: placement.boardId, nodeId: placement.canvasNodeId }
          onBoardChange(placement.boardId)
        }
        else canvasRef.current?.revealFindTarget({ kind: 'node', nodeId: placement.canvasNodeId })
      }}
      onRestore={async (versionId) => {
        await flushCurrentBoard()
        const result = await api.restoreProjectVersion(projectId, versionId)
        setViewingVersion(null)
        await Promise.all([
          refreshModelCatalogue(),
          queryClient.invalidateQueries({ queryKey: ['boards', projectId] }),
        ])
        if (result.board_ids.includes(boardId)) await reloadCurrentBoard()
        else if (result.board_ids[0]) onBoardChange(result.board_ids[0])
        return result
      }}
    /></Suspense>}
    {navigationOpen && <>
      {!explorerPinned && <button className="workspace-navigation-scrim" type="button" aria-label="Close project explorer" onClick={() => setNavigationOpen(false)} />}
      <OverflowNameTooltip><aside id="workspace-navigation-drawer" className="workspace-navigation-drawer" aria-label="Project explorer" style={{ width: paneState.explorer.width }}>
        <PaneResizeHandle edge="right" label="Explorer pane" width={paneState.explorer.width} defaultWidth={320} minWidth={248} maxWidth={520} onResize={(width) => setPaneState((current) => ({ ...current, explorer: { ...current.explorer, width } }))} onResizeEnd={(width) => persistPaneState({ ...paneState, explorer: { ...paneState.explorer, width } })} />
        <header className="workspace-navigation-drawer__header">
          <div><span>Project workspace</span><strong>Explorer</strong></div>
          <div className="pane-header-actions">
            {activeDefinitionSources.length > 0 && canAssignProjectUsers && <ExplorerSourceSyncMenu
              sources={activeDefinitionSources}
              syncingSourceIds={syncingDefinitionSourceIds}
              onSyncSource={(source) => void syncDefinitionSourceNow(source)}
              onSyncAll={() => void syncDefinitionsNow()}
              onManage={() => setProjectSettingsTab('extensions')}
            />}
            <button
              type="button"
              aria-label="Explore model relationships"
              title="Explore model relationships"
              data-tooltip="Explore model relationships"
              onClick={() => setModelExplorerRequest({})}
            ><HeaderIcon path="M5 5h4v4H5zM15 5h4v4h-4zM10 15h4v4h-4zM9 7h6M7 9l5 6M17 9l-5 6" /></button>
            <button
              className={`workspace-navigation-search-toggle${explorerSearchOpen ? ' is-open' : ''}`}
              type="button"
              aria-label="Search Explorer"
              title="Search boards, items, users, databases and models"
              aria-expanded={explorerSearchOpen}
              onClick={() => setExplorerSearchOpen((open) => !open)}
            ><HeaderIcon path="m21 21-4.35-4.35M19 11a8 8 0 1 1-16 0 8 8 0 0 1 16 0" /></button>
            <PanePinButton pinned={explorerPinned} label="Explorer pane" onChange={(pinned) => {
              persistPaneState({ ...paneState, explorer: { ...paneState.explorer, pinned } })
              if (pinned) setNavigationOpen(true)
            }} />
            <button type="button" aria-label="Close project explorer" onClick={() => setNavigationOpen(false)}><HeaderIcon path="M6 6l12 12M18 6 6 18" /></button>
          </div>
        </header>
        {!explorerSearchOpen && <button type="button" className="workspace-navigation-search-prompt" onClick={() => setExplorerSearchOpen(true)}><HeaderIcon path="m21 21-4.35-4.35M19 11a8 8 0 1 1-16 0 8 8 0 0 1 16 0" /><span>Search boards and {itemModelObjects.length.toLocaleString()} items</span></button>}
        {explorerSearchOpen && <Suspense fallback={<div className="workspace-navigation-search-popover"><p className="workspace-navigation-search-status">Loading search…</p></div>}><ExplorerSearchPopover
          query={explorerSearchQuery}
          loading={explorerSearchLoading}
          limit={MODEL_OBJECT_SEARCH_LIMIT}
          boards={boardsQuery.data || []}
          modelObjects={searchableModelObjects}
          projectUsers={projectUsers}
          databaseInstances={databaseInstances}
          instanceTables={instanceTables}
          onQueryChange={setExplorerSearchQuery}
          onClose={() => setExplorerSearchOpen(false)}
          onReveal={revealExplorerSearchResult}
          onAddItem={(item) => { setExplorerSearchOpen(false); beginModelObjectPlacement(item) }}
        /></Suspense>}
        <nav aria-label="Project resources" onClick={(event) => {
          if (event.target !== event.currentTarget) return
          setExplorerSelection(new Set())
          setExplorerSelectionAnchor(null)
        }}>
          <div className="workspace-navigation-section-row" onContextMenu={(event) => openExplorerSectionContextMenu(event, { kind: 'section', section: 'boards', label: 'Boards' })}>
            <button
              className={`workspace-navigation-section ${boardsExpanded ? 'expanded' : ''}`}
              type="button"
              aria-expanded={boardsExpanded}
              aria-controls="workspace-navigation-boards"
              onClick={() => setBoardsExpanded((expanded) => !expanded)}
            >
              <HeaderIcon path="M4 5.5h6.5v5H4zm9.5 0H20v5h-6.5zM4 13.5h6.5v5H4zm9.5 0H20v5h-6.5z" />
              <span>Boards</span>
              <small>{boardsQuery.data?.length || 0}</small>
              <HeaderIcon path="m8 10 4 4 4-4" />
            </button>
            {canManageItemFolders && <WorkspaceBoardCreateMenu
              onCreateFolder={() => void createBoardFolder()}
              onCreateBoard={() => {
                if (!explorerPinned) setNavigationOpen(false)
                void createProjectBoard()
              }}
            />}
          </div>
          {boardsExpanded && <div id="workspace-navigation-boards" className="workspace-navigation-boards">
            {(boardsQuery.isLoading || boardFoldersQuery.isLoading) && <p>Loading boards…</p>}
            {boardFolders
              .filter((folder) => !folder.parent_folder_id || !boardFolders.some((candidate) => candidate.id === folder.parent_folder_id))
              .sort(compareFoldersByPurpose)
              .map(renderBoardFolder)}
            {(boardsQuery.data || []).filter((board) => !board.folder_id || !boardFolders.some((folder) => folder.id === board.folder_id)).sort(compareExplorerEntries).map(renderExplorerBoard)}
            <button className="workspace-navigation-new-board" type="button" onClick={() => {
              if (!explorerPinned) setNavigationOpen(false)
              void createProjectBoard()
            }}>
              <span>＋</span> New board
            </button>
          </div>}
          <div className="workspace-navigation-section-row" onContextMenu={(event) => openExplorerSectionContextMenu(event, { kind: 'section', section: 'items', label: 'Items' })}>
            <button
              className={`workspace-navigation-section ${itemsExpanded ? 'expanded' : ''}`}
              type="button"
              aria-expanded={itemsExpanded}
              aria-controls="workspace-navigation-items"
              onClick={() => setItemsExpanded((expanded) => !expanded)}
            >
              <HeaderIcon path="M6 4.5h12v15H6zM9 8h6M9 12h6M9 16h4" />
              <span>Items</span>
              <small>{itemModelObjects.length}</small>
              <HeaderIcon path="m8 10 4 4 4-4" />
            </button>
            {canManageItemFolders && <button className="workspace-navigation-section-add" type="button" aria-label="New item folder" title="New item folder" onClick={() => void createItemFolder()}>＋</button>}
          </div>
          {itemsExpanded && <div id="workspace-navigation-items" className="workspace-navigation-items">
            {(modelObjectsQuery.isLoading || modelObjectFoldersQuery.isLoading) && <p>Loading items…</p>}
            {(modelObjectsQuery.isError || modelObjectFoldersQuery.isError) && <p>Items could not be loaded.</p>}
            {!modelObjectsQuery.isLoading && !modelObjectFoldersQuery.isLoading && !itemModelObjects.length && !modelObjectFolders.length && <p>No items yet. Add one from the + palette or create a folder.</p>}
            {<div
              className={`workspace-navigation-user-folders${folderDropTargetId === 'root' ? ' is-drop-target' : ''}`}
              aria-label="Item folders"
              onDragOver={(event) => {
                if (!event.dataTransfer.types.includes('application/x-model-object-folder') || event.target !== event.currentTarget) return
                event.preventDefault()
                event.dataTransfer.dropEffect = 'move'
                setFolderDropTargetId('root')
              }}
              onDragLeave={(event) => {
                if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFolderDropTargetId((current) => current === 'root' ? null : current)
              }}
              onDrop={(event) => {
                if (event.defaultPrevented || event.target !== event.currentTarget) return
                const serialized = event.dataTransfer.getData('application/x-model-object-folder')
                if (!serialized) return
                event.preventDefault()
                try {
                  const { folderId } = JSON.parse(serialized) as { folderId?: string }
                  if (folderId) void moveItemFolder(folderId, null)
                } catch { /* Ignore malformed external drag data. */ }
              }}
            >
              {[
                ...definitionSections.filter((section) => section.items.length > 0).map((section) => {
                  const folderKey = `definition:${section.key}`
                  const expanded = expandedItemFolders.includes(folderKey)
                  return { id: folderKey, name: section.label, sortOrder: 100, node: <section>
                    <h3><button
                      className="workspace-navigation-item-folder"
                      type="button"
                      aria-expanded={expanded}
                      aria-controls={`workspace-navigation-${folderKey}`}
                      aria-label={`${section.label}, ${section.items.length} ${section.items.length === 1 ? 'item' : 'items'}`}
                      onClick={() => setExpandedItemFolders((current) => current.includes(folderKey) ? current.filter((key) => key !== folderKey) : [...current, folderKey])}
                    >
                      <span><HeaderIcon path="M3.5 7.5h6l1.6 2H20.5v8.5a1.5 1.5 0 0 1-1.5 1.5H5a1.5 1.5 0 0 1-1.5-1.5zM3.5 7.5V6A1.5 1.5 0 0 1 5 4.5h4l1.5 2" /><b>{section.label}</b></span>
                      <small>{section.items.length}</small>
                      <HeaderIcon path="m8 10 4 4 4-4" />
                    </button></h3>
                    {expanded && <div id={`workspace-navigation-${folderKey}`} className="workspace-navigation-item-folder__contents">{section.items.map(renderExplorerItem)}</div>}
                  </section> }
                }),
                ...(roleDefinitionSections.some((section) => section.items.length > 0) ? [{ id: 'role-dictionary', name: 'Role Dictionary', sortOrder: 110, node: <section className="workspace-navigation-role-dictionary">
                  <h3><span className="workspace-navigation-role-dictionary__heading">
                    <button
                      className="workspace-navigation-item-folder"
                      type="button"
                      aria-expanded={expandedItemFolders.includes('role-dictionary')}
                      aria-controls="workspace-navigation-role-dictionary"
                      aria-label={`Role Dictionary, ${roleDefinitionSections.reduce((count, section) => count + section.items.length, 0)} roles`}
                      onClick={() => setExpandedItemFolders((current) => current.includes('role-dictionary') ? current.filter((key) => key !== 'role-dictionary') : [...current, 'role-dictionary'])}
                    >
                      <span><HeaderIcon path="M3.5 7.5h6l1.6 2H20.5v8.5a1.5 1.5 0 0 1-1.5 1.5H5a1.5 1.5 0 0 1-1.5-1.5zM3.5 7.5V6A1.5 1.5 0 0 1 5 4.5h4l1.5 2" /><b>Role Dictionary</b></span>
                      <small>{roleDefinitionSections.reduce((count, section) => count + section.items.length, 0)}</small>
                      <HeaderIcon path="m8 10 4 4 4-4" />
                    </button>
                    {canManageProjectUsers && <button type="button" className="workspace-navigation-section-add" aria-label="Connect role table" title="Connect role table" onClick={() => setShowRoleDictionarySetup(true)}>＋</button>}
                  </span></h3>
                  {expandedItemFolders.includes('role-dictionary') && <div id="workspace-navigation-role-dictionary" className="workspace-navigation-item-folder__contents">
                    {roleDefinitionSections.map((section) => {
                      const folderKey = `definition:${section.key}`
                      const expanded = expandedItemFolders.includes(folderKey)
                      return <section key={folderKey} className="workspace-navigation-role-kind">
                        <h4><button type="button" aria-expanded={expanded} aria-controls={`workspace-navigation-${folderKey}`} onClick={() => setExpandedItemFolders((current) => current.includes(folderKey) ? current.filter((key) => key !== folderKey) : [...current, folderKey])}><span>{section.label}</span><small>{section.items.length}</small><HeaderIcon path="m8 10 4 4 4-4" /></button></h4>
                        {expanded && <div id={`workspace-navigation-${folderKey}`}>{section.items.length ? section.items.map(renderExplorerItem) : <p className="workspace-navigation-empty-folder">No saved {section.label.toLocaleLowerCase()} yet.</p>}</div>}
                      </section>
                    })}
                    {canManageProjectUsers && <button type="button" className="workspace-navigation-db-empty-action" onClick={() => setShowRoleDictionarySetup(true)}>＋ Connect a role table</button>}
                  </div>}
                </section> }] : []),
                ...(definitionLibraryEnabled && explorerItems.unavailableDefinitions.length > 0 ? (() => {
                  const folderKey = 'definition:unavailable'
                  const expanded = expandedItemFolders.includes(folderKey)
                  return [{ id: folderKey, name: 'Unavailable and superseded', sortOrder: 120, node: <section>
                    <h3><button
                      className="workspace-navigation-item-folder"
                      type="button"
                      aria-expanded={expanded}
                      aria-controls="workspace-navigation-definition-unavailable"
                      aria-label={`Unavailable and superseded, ${explorerItems.unavailableDefinitions.length} items`}
                      onClick={() => setExpandedItemFolders((current) => current.includes(folderKey) ? current.filter((key) => key !== folderKey) : [...current, folderKey])}
                    >
                      <span><HeaderIcon path="M12 3.5 21 20.5H3zM12 9v5m0 3v.2" /><b>Unavailable and superseded</b></span>
                      <small>{explorerItems.unavailableDefinitions.length}</small>
                      <HeaderIcon path="m8 10 4 4 4-4" />
                    </button></h3>
                    {expanded && <div id="workspace-navigation-definition-unavailable" className="workspace-navigation-item-folder__contents">{explorerItems.unavailableDefinitions.map(renderExplorerItem)}</div>}
                  </section> }]
                })() : []),
                ...(defaultTimelines.length > 0 ? [{ id: 'builtin-timelines', name: 'Timelines', sortOrder: 130, node: <section>
              <h3><button
                className="workspace-navigation-item-folder"
                type="button"
                aria-expanded={expandedItemFolders.includes('timelines')}
                aria-controls="workspace-navigation-item-folder-timelines"
                aria-label={`Timelines, ${defaultTimelines.length} ${defaultTimelines.length === 1 ? 'item' : 'items'}`}
                onClick={() => setExpandedItemFolders((current) => current.includes('timelines') ? current.filter((key) => key !== 'timelines') : [...current, 'timelines'])}
              >
                <span><HeaderIcon path="M3.5 7.5h6l1.6 2H20.5v8.5a1.5 1.5 0 0 1-1.5 1.5H5a1.5 1.5 0 0 1-1.5-1.5zM3.5 7.5V6A1.5 1.5 0 0 1 5 4.5h4l1.5 2" /><b>Timelines</b></span>
                <small>{defaultTimelines.length}</small>
                <HeaderIcon path="m8 10 4 4 4-4" />
              </button></h3>
              {expandedItemFolders.includes('timelines') && <div id="workspace-navigation-item-folder-timelines" className="workspace-navigation-item-folder__contents">{defaultTimelines.map(renderExplorerTimeline)}</div>}
                </section> }] : []),
                ...(defaultBpmnProcesses.length > 0 ? [{ id: builtinBpmnFolder.id, name: builtinBpmnFolder.name, sortOrder: 140, node: renderUserItemFolder(builtinBpmnFolder) }] : []),
                ...modelObjectFolders
                .filter((folder) => (!folder.parent_folder_id && folder.root_group !== 'bpmn') || (folder.parent_folder_id && !knownFolderIds.has(folder.parent_folder_id)))
                .map((folder) => ({ id: folder.id, name: folder.name, sortOrder: folder.sort_order, node: renderUserItemFolder(folder) })),
              ].sort((left, right) => left.sortOrder - right.sortOrder || compareExplorerEntries(left, right)).map(({ id, node }) => <Fragment key={id}>{node}</Fragment>)}
            </div>}
            {unfiledModelObjects.length > 0 && <div className="workspace-navigation-flat-items" aria-label="Unfiled items">{[...unfiledModelObjects].sort(compareExplorerEntries).map(renderExplorerItem)}</div>}
          </div>}
          {(!sharedDataFolder || defaultDatabases.length > 0) && <><div className="workspace-navigation-section-row">
            <button className={`workspace-navigation-section ${databasesExpanded ? 'expanded' : ''}`} type="button" aria-expanded={databasesExpanded} aria-controls="workspace-navigation-databases" onClick={() => setDatabasesExpanded((expanded) => !expanded)}>
              <HeaderIcon path="M5 6c0-2 3.1-3.5 7-3.5S19 4 19 6v12c0 2-3.1 3.5-7 3.5S5 20 5 18zm0 0c0 2 3.1 3.5 7 3.5S19 8 19 6M5 12c0 2 3.1 3.5 7 3.5s7-1.5 7-3.5" />
              <span>Databases</span><small>{defaultDatabases.length}</small><HeaderIcon path="m8 10 4 4 4-4" />
            </button>
            {canAssignProjectUsers && <button className="workspace-navigation-section-add" type="button" aria-label="Add database" title="Add database" onClick={() => setShowDatabaseStart(true)}>＋</button>}
          </div>
          {databasesExpanded && <div id="workspace-navigation-databases" className="workspace-navigation-items workspace-navigation-databases">
            <button type="button" className="workspace-navigation-section" onClick={() => openSharedStructures()} aria-label="Open shared structures project overview">Shared structures</button>
            {(modelObjectsQuery.isLoading || databaseInstancesQuery.isLoading) && <p>Loading databases…</p>}
            {(modelObjectsQuery.isError || databaseInstancesQuery.isError) && <p>Databases could not be loaded.</p>}
            {!modelObjectsQuery.isLoading && !defaultDatabases.length && <div className="workspace-navigation-databases__empty"><p>No databases yet.</p>{canAssignProjectUsers && <button type="button" onClick={() => setShowDatabaseStart(true)}>＋ Add database</button>}</div>}
            {defaultDatabases.map(renderExplorerDatabase)}
          </div>}</>}
          <div className="workspace-navigation-section-row">
            <button
              className={`workspace-navigation-section ${projectUsersExpanded ? 'expanded' : ''}`}
              type="button"
              aria-expanded={projectUsersExpanded}
              aria-controls="workspace-navigation-project-users"
              onClick={() => setProjectUsersExpanded((expanded) => !expanded)}
            >
              <HeaderIcon path="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8m13 10v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75" />
              <span>Project users</span>
              <small>{projectUsers.length}</small>
              <HeaderIcon path="m8 10 4 4 4-4" />
            </button>
            {canManageProjectUsers && <button className="workspace-navigation-section-add" type="button" aria-label="Invite project user" title="Invite project user by email" onClick={() => void addProjectUser()}>＋</button>}
          </div>
          {projectUsersExpanded && <div id="workspace-navigation-project-users" className="workspace-navigation-users">
            <p className="workspace-navigation-users__hint">{canAssignProjectUsers ? 'Drag a user onto the canvas to place them, or onto a timeline activity to assign them.' : 'People with access to this project.'}</p>
            {projectUsersQuery.isLoading && <p>Loading project users…</p>}
            {projectUsersQuery.isError && <p>Project users could not be loaded.</p>}
            {projectUsers.map((projectUser) => {
              const target: ExplorerContextTarget = { kind: 'projectUser', value: projectUser }
              const resourceKey = explorerResourceKey(target)
              return <article
              key={projectUser.user_id}
              data-resource-key={resourceKey}
              className={`${projectUser.needs_email ? 'needs-email ' : ''}${explorerSelection.has(resourceKey) ? 'selected' : ''}`.trim() || undefined}
              draggable={Boolean(canAssignProjectUsers)}
              aria-label={`${projectUser.display_name}, ${projectUser.role}${projectUser.needs_email ? ', email required' : ''}`}
              title={projectUser.needs_email ? `${projectUser.display_name} needs an email address. Right-click and choose Edit to add one.` : canAssignProjectUsers ? `Select or drag ${projectUser.display_name} onto the canvas or an activity` : undefined}
              onContextMenu={(event) => openExplorerContextMenu(event, target)}
              onDragStart={(event) => { if (canAssignProjectUsers) writeExplorerResourceDragData(event, target) }}
              onDragEnd={finishExplorerDrag}
            >
              <button type="button" className="workspace-navigation-user-resource" aria-pressed={explorerSelection.has(resourceKey)} onClick={(event) => selectExplorerRow(event, target)} onDoubleClick={() => void viewResourceDetails(target)}>
                <span className="workspace-navigation-user-avatar" aria-hidden="true">{projectUser.display_name.split(/\s+/).slice(0, 2).map((part) => part[0]).join('').toUpperCase()}</span>
                <span><strong>{projectUser.display_name}</strong><small>{projectUser.email || 'Email required'}</small></span>
                {projectUser.needs_email ? <i className="workspace-navigation-user-warning" title="Email address required" aria-label="Email address required">!</i> : <i>{projectUser.role}</i>}
              </button>
              {!multipleExplorerResourcesSelected && canAssignProjectUsers && <button type="button" className="workspace-navigation-row-add" aria-label={`Add ${projectUser.display_name} to canvas`} title="Add user reference to canvas" onClick={(event) => { event.stopPropagation(); setPendingInsert({ kind: 'projectUserReference', text: projectUser.display_name, projectUser }); store.actions.setTool('select'); if (!explorerPinned) setNavigationOpen(false) }}>＋</button>}
            </article>})}
            {canManageProjectUsers && <><button className="workspace-navigation-add-user" type="button" onClick={() => void addProjectUser()}><span>＋</span> Invite project user</button><button className="workspace-navigation-manage-invitations" type="button" onClick={() => setShowInvitations(true)}>Manage invitations</button></>}
          </div>}
        </nav>
        <footer className="workspace-navigation-drawer__footer">
          <button type="button" onClick={() => { setNavigationOpen(false); onBack() }}><HeaderIcon path="M19 12H5m6-6-6 6 6 6" /><span>All projects</span></button>
        </footer>
      </aside></OverflowNameTooltip>
    </>}
    {explorerContextMenu && <div
      ref={placeExplorerContextMenu}
      className="workspace-resource-context-menu"
      role="menu"
      aria-label={`${contextLabel} actions`}
      style={{ left: explorerContextMenu.x, top: explorerContextMenu.y }}
      onPointerDown={(event) => event.stopPropagation()}
      onContextMenu={(event) => event.preventDefault()}
    >
      {!!contextTimelineIds.length && <button type="button" role="menuitem" onClick={() => {
        setExplorerContextMenu(null)
        void openCombinedTimelineCreator(contextTimelineIds)
      }}>{contextTimelineIds.length >= 2 ? 'Create view…' : 'Fold in other timelines…'}</button>}
      {(contextIsSection || explorerContextMenu.kind === 'itemFolder') && <button type="button" role="menuitem" disabled={!canManageItemFolders || (explorerContextMenu.kind === 'itemFolder' && (explorerContextMenu.value.effective_permission === 'view' || explorerContextMenu.value.effective_permission === 'none'))} title={canManageItemFolders ? undefined : 'You do not have permission to create folders'} onClick={() => {
        if (explorerContextMenu.kind === 'itemFolder') {
          const folderId = explorerContextMenu.value.id
          setExplorerContextMenu(null)
          void createItemFolder(folderId)
          return
        }
        if (explorerContextMenu.kind !== 'section') return
        const section = explorerContextMenu.section
        setExplorerContextMenu(null)
        if (section === 'boards') void createBoardFolder()
        else void createItemFolder(section === 'bpmn' ? 'bpmn-processes' : null)
      }}>Add New Folder</button>}
      {contextCanMoveBoards && <button type="button" role="menuitem" onClick={() => {
        setExplorerContextMenu(null)
        void chooseBoardFolder(contextResources)
      }}>Move to folder…</button>}
      {contextResources.length === 1 && explorerContextMenu.kind === 'board' && <button type="button" role="menuitem" onClick={() => {
        const target = explorerContextMenu
        setExplorerContextMenu(null)
        setModelExplorerRequest({ boardId: target.value.id })
      }}>Explore board relationships</button>}
      {contextResources.length === 1 && explorerContextMenu.kind === 'item' && <button type="button" role="menuitem" onClick={() => {
        const target = explorerContextMenu
        setExplorerContextMenu(null)
        setDocumentModelObjectId(target.value.id)
        setShowDocuments(true)
      }}>Documentation</button>}
      {contextResources.length === 1 && explorerContextMenu.kind === 'item' && <button type="button" role="menuitem" onClick={() => {
        const target = explorerContextMenu
        setExplorerContextMenu(null)
        setModelExplorerRequest({ objectId: target.value.id })
      }}>Explore relationships</button>}
      {contextResources.length === 1 && !contextIsAccessContainer && explorerContextMenu.kind !== 'section' && explorerContextMenu.kind !== 'databaseInstance' && explorerContextMenu.kind !== 'databaseTable' && <button type="button" role="menuitem" onClick={() => { const target = explorerContextMenu; setExplorerContextMenu(null); void viewResourceDetails(target) }}>View details</button>}
      {contextResources.length === 1 && !contextIsAccessContainer && explorerContextMenu.kind !== 'section' && explorerContextMenu.kind !== 'databaseInstance' && explorerContextMenu.kind !== 'databaseTable' && <button type="button" role="menuitem" disabled={!contextCanEdit} title={contextCanEdit ? undefined : 'You do not have permission to edit this resource'} onClick={() => {
        const target = explorerContextMenu
        setExplorerContextMenu(null)
        if (target.kind === 'board') void editBoard(target.value)
        else if (target.kind === 'item') void editModelObject(target.value)
        else if (target.kind === 'projectUser') void editProjectUser(target.value)
      }}>Edit</button>}
      {contextResources.length === 1 && (explorerContextMenu.kind === 'boardFolder' || explorerContextMenu.kind === 'itemFolder') && <button type="button" role="menuitem" disabled={!canManageItemFolders} title={canManageItemFolders ? undefined : 'You do not have permission to edit folders'} onClick={() => {
        const folder = explorerContextMenu.value
        const kind = explorerContextMenu.kind
        setExplorerContextMenu(null)
        if (kind === 'boardFolder') setEditingBoardFolder(folder)
        else setEditingItemFolder(folder)
      }}>Edit</button>}
      {contextResources.length === 1 && (explorerContextMenu.kind === 'boardFolder' || explorerContextMenu.kind === 'itemFolder') && <button type="button" role="menuitem" className="danger" disabled={!canManageItemFolders || explorerContextMenu.value.effective_permission === 'view'} title={canManageItemFolders ? undefined : 'You do not have permission to delete folders'} onClick={() => {
        const target = explorerContextMenu
        setExplorerContextMenu(null)
        if (target.kind === 'boardFolder') void deleteBoardFolder(target.value)
        else void deleteItemFolder(target.value)
      }}>Delete</button>}
      {contextResources.length === 1 && explorerContextMenu.kind === 'databaseInstance' && <button type="button" role="menuitem" disabled={!canManageProjectUsers} title={canManageProjectUsers ? 'Edit the approved tables and columns for record browsing' : 'Only project administrators and owners can manage database record access'} onClick={() => {
        if (!canManageProjectUsers) return
        const instance = explorerContextMenu.value
        setExplorerContextMenu(null)
        setEditingDatabaseInstance(instance)
      }}>Manage access…</button>}
      {contextResources.length === 1 && (explorerContextMenu.kind === 'board' || explorerContextMenu.kind === 'boardFolder' || explorerContextMenu.kind === 'itemFolder') && <button type="button" role="menuitem" disabled={!canManageProjectUsers} title={canManageProjectUsers ? undefined : 'Only project administrators can manage access'} onClick={() => {
        const target = explorerContextMenu
        setExplorerContextMenu(null)
        setContentAccessTarget({
          resourceType: target.kind === 'board' ? 'board' : target.kind === 'boardFolder' ? 'board_folder' : 'model_object_folder',
          resourceId: target.value.id,
        })
      }}>Manage access</button>}
      {contextResources.length === 1 && explorerContextMenu.kind === 'board' && <button type="button" role="menuitem" disabled={explorerContextMenu.value.effective_permission !== 'edit'} title={explorerContextMenu.value.effective_permission === 'edit' ? undefined : 'You need edit access to duplicate this board'} onClick={() => {
        const board = explorerContextMenu.value
        setExplorerContextMenu(null)
        void duplicateBoard(board)
      }}>Duplicate</button>}
      {!contextIsAccessContainer && !contextIsSection && <div role="separator" />}
      {!contextIsAccessContainer && !contextIsSection && <button type="button" role="menuitem" className="danger" disabled={!contextCanDeleteSelection} title={contextCanDeleteSelection ? undefined : 'Every selected resource must support deletion'} onClick={() => {
        setExplorerContextMenu(null)
        void deleteExplorerResources(contextResources)
      }}>Delete{contextResources.length > 1 ? ` ${contextResources.length} resources` : ''}</button>}
    </div>}
    {editingBoardFolder && <Suspense fallback={null}><ModelObjectFolderEditDialog
      key={editingBoardFolder.id}
      includeBpmnRoot={false} folder={editingBoardFolder}
      folders={boardFolders}
      onClose={() => setEditingBoardFolder(null)}
      onSave={(value) => updateBoardFolder(editingBoardFolder, value)}
    /></Suspense>}
    {editingItemFolder && <Suspense fallback={null}><ModelObjectFolderEditDialog
      key={editingItemFolder.id}
      folder={editingItemFolder}
      folders={modelObjectFolders}
      onClose={() => setEditingItemFolder(null)}
      onSave={(value) => updateItemFolder(editingItemFolder, value)}
    /></Suspense>}
    {explorerDragPreview && <div className="workspace-explorer-drag-preview" aria-hidden="true" style={{ left: explorerDragPreview.x + 14, top: explorerDragPreview.y + 14 }}><strong>{explorerDragPreview.count > 1 ? `${explorerDragPreview.count} selected resources` : explorerDragPreview.label}</strong><span>Drop on the canvas or a timeline</span></div>}
    <div className="workspace-content" data-tour="canvas-workspace">
      {workspaceInteractive && <Suspense fallback={null}><CanvasFind
        open={canvasFindOpen}
        query={canvasFindQuery}
        index={canvasFindIndex}
        onOpenChange={setCanvasFindOpen}
        onQueryChange={setCanvasFindQuery}
        onReveal={(result) => canvasRef.current?.revealFindTarget(result.target)}
      /></Suspense>}
      <Toolbar store={store} readOnly={snapshotQuery.data?.access?.board === 'view'} onInsert={() => { contextInsertPointRef.current = null; setShowInsert(true) }} layersOpen={layersOpen} onLayersToggle={() => setLayersOpen((open) => !open)} onViewModeChange={persistCanvasViewMode} onFit={() => saveBoardView(boardViewKey, store.$camera.get())} compact={compactWorkspace} cameraOpenRequest={cameraOpenRequest} />
      {workspaceInteractive && <Suspense fallback={null}><LayersPanel
        store={store}
        open={layersOpen}
        pinned={layersPinned}
        onOpenChange={setLayersOpen}
        onPinnedChange={(pinned) => {
          setLayersPinned(pinned)
          setLayersOpen(true)
          localStorage.setItem(layersPinnedKey, String(pinned))
        }}
      /></Suspense>}
      {canvasStatus && !canvasStatus.startsWith('Moved ') && <CanvasToast key={canvasStatus} message={canvasStatus} onDismiss={() => {
        if (store.$status.get() === canvasStatus) store.$status.set('')
      }} />}
      {canvasStatus.startsWith('Moved ') && <div className="dbml-canvas-snackbar" role="status"><span>{canvasStatus}</span><button type="button" onClick={() => { store.$status.set(''); void applyHistory('undo') }}>Undo</button><button type="button" aria-label="Dismiss BPMN move message" onClick={() => store.$status.set('')}>×</button></div>}
    {saveFailureNotice && <div className="dbml-canvas-snackbar workspace-save-error-snackbar" role="alert"><span>{saveFailureNotice.message}</span><button type="button" onClick={() => void flushBoardChangesRef.current?.()}>Retry saving</button><button type="button" aria-label="Dismiss save failure message" onClick={() => setSaveFailureNotice(null)}>×</button></div>}
    {connectionSavedNotice && <div className="dbml-canvas-snackbar workspace-connection-snackbar" role="status" aria-live="polite" aria-atomic="true"><i aria-hidden="true">✓</i><span><strong>Connection made</strong><small>{connectionSavedNotice.sourceLabel} → {connectionSavedNotice.targetLabel}</small></span><button type="button" aria-label="Dismiss connection notification" onClick={() => setConnectionSavedNotice(null)}>×</button></div>}
    {combinedTimelineDialog && <Suspense fallback={null}><CombinedTimelineDialog
      title={combinedTimelineDialog.title}
      message={combinedTimelineDialog.message}
      options={projectTimelineOptions}
      initial={combinedTimelineDialog.initial}
      minimumSources={combinedTimelineDialog.minimumSources}
      showMode={combinedTimelineDialog.showMode}
      submitLabel={combinedTimelineDialog.submitLabel}
      onCancel={() => finishCombinedTimelineDialog(null)}
      onSubmit={finishCombinedTimelineDialog}
    /></Suspense>}
      {dbmlCanvasNotice && <div className="dbml-canvas-snackbar" role="status"><span>{dbmlCanvasNotice}</span><button type="button" onClick={() => { setDbmlCanvasNotice(''); void applyHistory('undo') }}>Undo</button><button type="button" aria-label="Dismiss DBML action message" onClick={() => setDbmlCanvasNotice('')}>×</button></div>}
      {pendingInsert && <div className="canvas-placement-notice" role="status">
        <span>Click on canvas to add <strong>{pendingInsert.text}</strong></span>
        <button type="button" onClick={() => setPendingInsert(null)} aria-label="Cancel placement">×</button>
      </div>}
      {bpmnImportSaving && <div className="canvas-processing-indicator" role="status" aria-live="polite" aria-atomic="true">
        <i aria-hidden="true" />
        <span><strong>Adding BPMN process</strong><small>Validating and saving to the canvas…</small></span>
      </div>}
      <Suspense fallback={<div className="loading-screen">Preparing canvas…</div>}><CanvasSurface
        ref={canvasRef}
        store={store}
        snapshot={timelineViewSnapshot}
        definitionPlacementStatuses={definitionPlacementStatuses}
        canEditTimeline={canAssignProjectUsers && snapshotQuery.data?.access?.board !== 'view'}
        timelineBranchStates={timelineBranchStates}
        timelineLaneHierarchyFilters={Object.fromEntries(snapshot.timelines.map((timeline) => [timeline.id, controllerView(timeline.id).hierarchyFilter]))}
        timelineContextTaskIds={timelineViewState.contextTaskIds}
        timelineOutlineCodes={timelineOutlineCodes}
        timelineOverlays={timelineOverlays}
        flowAnimation={flowAnimation}
        timelineAppearance={timelineAppearance}
        connectorSnapping={connectorSnapping}
        projectColourPresets={projectColourPresets}
        onAddProjectColourPreset={canAssignProjectUsers ? (colour) => void addProjectColourPreset(colour) : undefined}
        remoteCursorStore={remoteCursorStore.cursors}
        onLiveCursorMove={reportLiveCursor}
        onInteractiveReady={() => {
          // CanvasEngine invokes this immediately after presenting its first
          // bounded, clickable frame. Keep paint and readiness as distinct
          // milestones even though they currently occur in the same frame.
          markLoadMilestone('first-viewport-paint', boardId)
          markLoadMilestone('interactive-ready', boardId)
          if (workspaceInteractiveTimerRef.current !== null) window.clearTimeout(workspaceInteractiveTimerRef.current)
          workspaceInteractiveTimerRef.current = window.setTimeout(() => {
            setWorkspaceInteractive(true)
            workspaceInteractiveTimerRef.current = null
          }, 100)
        }}
        onViewModeChange={persistCanvasViewMode}
        onScheduleMove={(id, item, delta, edge, laneId, stackIndex) => void scheduleMove(id, item, delta, edge, laneId, stackIndex)}
        onDeleteTimelineTask={(id, item) => void deleteTimelineTask(id, item)}
        onEditTimelineLaneLabel={(laneId) => void editTimelineLaneLabel(laneId)}
        onReorderTimelineLane={(timelineId, laneId, targetLaneId, position) => {
          const lane = snapshot.lanes.find((candidate) => candidate.id === laneId)
          const target = snapshot.lanes.find((candidate) => candidate.id === targetLaneId)
          if (lane && target) void reorderTimelineLane(timelineId, lane, target, position)
        }}
        onRemoveTimelineLane={(laneId) => void removeTimelineLane(laneId)}
        onDependencyPick={(id, predecessorId, successorId) => void addDependency(id, predecessorId, successorId)}
        onTimelineTaskStatusChange={(taskId, status) => void patchTask(taskId, { status })}
        onTimelineTaskTypeChange={(taskId, isMilestone) => void patchTask(taskId, { is_milestone: isMilestone })}
        onTimelineTaskAppearanceChange={(taskId, metadataValues) => void patchTask(taskId, { metadata_values: metadataValues })}
        onOpenTimelineTaskNotes={(taskId, intent) => setCanvasTaskNotes({ taskId, intent })}
        onManageTimelineTaskDependencies={manageDependencies}
        onCreateTimelineTask={openTimelineTaskCreation}
        onAssignTimelineTask={(taskId) => void chooseProjectUserAssignment(taskId)}
        onTimelineBranchToggle={(itemId) => {
          const item = snapshot.timelineTasks.find((candidate) => candidate.id === itemId)
          if (!item) return
          const view = controllerView(item.timeline_id)
          const next = view.expandedBranches.includes(itemId) ? view.expandedBranches.filter((id) => id !== itemId) : [...view.expandedBranches, itemId]
          const updated = { ...view, expandedBranches: next }
          setControllerView(item.timeline_id, updated)
          void api.preferences(item.timeline_id, timelinePreferencePayload(updated)).catch(() => undefined)
        }}
        onCreateBpmnPoolFromLanes={(laneIds) => {
          const process = bpmnProcessForNode(store.doc.board, store.doc.board.nodes[laneIds[0]])
          if (!process) return
          setBpmnContentSource(null)
          setBpmnContentLaneDraft(null)
          setBpmnContentInitialKind('bpmnPool')
          setBpmnContentAdoptLaneIds(laneIds)
          setBpmnContentContainerId(process.id)
        }}
        onAddBpmnContent={openBpmnContent}
        onEditBpmnElement={(nodeId, target = 'element') => {
          backgroundHydrationControllerRef.current?.abort()
          setBpmnEditTarget({ nodeId, target })
        }}
        onRenameBpmnElement={renameBpmnElement}
        onAddBpmnLane={(containerId) => void addBpmnLane(containerId)}
        onRepairBpmnSpacing={repairBpmnSpacing}
        onAutoLayoutBpmn={autoLayoutBpmn}
        onOpenBpmnControls={(processId, nodeId, controlId) => {
          setBpmnControlsFocus({ nodeId, controlId })
          setBpmnControlsProcessId(processId)
        }}
        onValidateBpmn={validateBpmn}
        onExportBpmn={exportBpmn}
        onExportBpmnPdf={exportBpmnPdf}
        onAddOrgChartRole={(nodeId) => void addOrgChartRole(nodeId)}
        onAutoLayoutOrgChart={autoLayoutOrgChart}
        onOpenDbml={(databaseId, nodeId, view) => openDbmlEditor(databaseId, nodeId, view)}
        onOpenSharedStructure={openSharedStructureTable}
        onOpenDbmlTableInstances={setDbmlInstancesTableId}
        onAutoLayoutDbml={(databaseId, mode) => store.actions.autoLayoutDbml(databaseId, mode)}
        onIsolateDbmlTable={setDbmlNeighborhoodTableId}
        onCreateDbmlGroup={(tables) => {
          const database = dbmlDatabaseForNode(store.doc.board, tables[0])
          if (database) void openCanvasDbmlGroupDialog(database.id, undefined, tables)
        }}
        onEditDbmlGroup={(group) => {
          const database = dbmlDatabaseForNode(store.doc.board, group)
          if (database) void openCanvasDbmlGroupDialog(database.id, group)
        }}
        onDissolveDbmlGroup={(group) => void dissolveCanvasDbmlGroup(group)}
        onRemoveDbmlTableFromGroup={(table) => void removeCanvasDbmlTableFromGroup(table)}
        onToggleDbmlGroup={toggleCanvasDbmlGroup}
        collapsedDbmlGroupIds={collapsedDbmlGroupIds}
        onDbmlTableGroupDrop={(table, target, position) => void moveCanvasDbmlTableToGroup(table, target, position)}
        onAskOrAddWithAI={(canvasRequest) => setAiDraftRequest((request) => ({
          id: (request?.id || 0) + 1,
          value: canvasRequest.prompt,
          canvasPosition: { x: canvasRequest.canvasPosition.x, y: canvasRequest.canvasPosition.y, layer_index: canvasRequest.canvasPosition.layerIndex },
          canvasSelection: { nodeIds: canvasRequest.nodeIds, edgeIds: canvasRequest.edgeIds },
          confirmSend: true,
        }))}
        onInsertAt={(point) => { contextInsertPointRef.current = point; setShowInsert(true) }}
        onCreateItemAt={(point) => { contextInsertPointRef.current = point; setShowItemCreate(true) }}
        onCreateCombinedTimelineView={(nodes) => void createCombinedTimelineView(nodes)}
        onManageCombinedTimelineView={(node) => void manageCombinedTimelineSources(node)}
        onCanvasItemDropOnTimeline={(node, target) => void dropCanvasNodeOnTimeline(node, target)}
        onChooseCanvasItemDrop={chooseCanvasItemDropDecision}
        onConfirmCanvasItemTimelineDrop={(source, timelineNode) => dialogs.confirm({
          title: `Add ${source.label.text || 'canvas item'} as a timeline activity?`,
          message: `This creates one activity in ${timelineNode.label.text || 'the timeline'}. The original canvas item remains separate, and no new Model Explorer catalogue item is created.`,
          confirmLabel: 'Create activity',
          cancelLabel: 'Keep separate',
          tone: 'info',
        })}
        onNameVisualGroup={async (group) => {
          const name = await dialogs.prompt({
            title: group.label.text?.trim() ? 'Rename visual group' : 'Name visual group',
            message: 'This name identifies the group on this canvas only. It does not create a Model Explorer item.',
            label: 'Group name',
            value: group.label.text || '',
            placeholder: 'Optional group name',
            required: false,
            confirmLabel: 'Save name',
          })
          if (name !== null) store.actions.updateNode(group.id, { label: { ...group.label, text: name.trim(), textAlign: 'left', verticalAlign: 'top' } })
        }}
        onViewRelationships={(nodeId) => {
          const objectId = store.doc.board.nodes[nodeId]?.model_object_id
          if (objectId) setModelExplorerRequest({ objectId })
        }}
        onEditItem={(modelObjectId, nodeId) => { void openCanvasModelObjectEditor(modelObjectId, nodeId) }}
        onChangeItem={(nodeId) => void changeCanvasItemReference(nodeId)}
        onChangeDatabaseRecord={(nodeId) => void changeCanvasDatabaseRecord(nodeId)}
        onDuplicateModelObjects={duplicateCanvasModelObjects}
        onAssignmentDrop={async (taskId, responsibility) => {
          const label = (await dialogs.prompt({ title: 'Assign activity', message: `Choose who should be ${responsibility}.`, label: 'Person, team, or role', placeholder: 'Name', confirmLabel: 'Assign' }))?.trim()
          if (!label) return
          const historyBefore = store.actions.captureDataHistory()
          const optimistic = {
            id: `local-${crypto.randomUUID()}`, task_id: taskId, user_id: null,
            subject_key: label.toLowerCase().replace(/\s+/g, '-'), subject_label: label, responsibility,
          }
          store.actions.addAssignment(optimistic)
          beginDataMutation()
          try {
            const saved = await api.createAssignment(taskId, { subject_key: optimistic.subject_key, subject_label: label, responsibility })
            store.actions.removeAssignment(optimistic.id)
            store.actions.addAssignment(saved)
            const assignedTimelineId = store.data.snapshot.timelineTasks.find((item) => item.task_id === taskId)?.timeline_id
            if (assignedTimelineId) recordTimelineHistory(historyBefore, assignedTimelineId)
          } catch (error) {
            store.actions.removeAssignment(optimistic.id)
            finishDataMutation()
            await dialogs.alert({ title: 'Assignment was not added', message: (error as Error).message, tone: 'danger', confirmLabel: 'Close' })
            return
          }
          finishDataMutation()
        }}
        onExternalFileDrop={(files, point) => void handleExternalFileDrop(files, point)}
        onCanvasClick={placePendingInsert}
        onOpenBoardReference={(targetBoardId, nodeId) => {
          if (!targetBoardId) return
          if (targetBoardId !== boardId) {
            crossBoardFocusRef.current = { boardId: targetBoardId, nodeId }
            onBoardChange(targetBoardId)
            return
          }
          if (nodeId) {
            store.actions.setSelection([nodeId])
            canvasRef.current?.revealFindTarget({ kind: 'node', nodeId })
          }
        }}
        contentLinkBoards={boardsQuery.data || []}
        onUndo={() => void applyHistory('undo')}
        onRedo={() => void applyHistory('redo')}
        placementActive={Boolean(pendingInsert)}
      /></Suspense>
      {canvasTaskNotes && (() => {
        const task = snapshot.tasks.find((candidate) => candidate.id === canvasTaskNotes.taskId)
        if (!task) return null
        return <Suspense fallback={null}><TaskNotesDialog
          key={`${task.id}:${canvasTaskNotes.intent}:${task.description}`}
          task={task}
          canEdit={canAssignProjectUsers}
          intent={canvasTaskNotes.intent}
          onClose={() => setCanvasTaskNotes(null)}
          onSave={(description) => patchTask(task.id, canvasTaskNotes.intent === 'block' ? { status: 'blocked', description } : { description })}
        /></Suspense>
      })()}
      {dependencyEditTarget && (() => {
        const target = snapshot.timelineTasks.find((item) => item.id === dependencyEditTarget)
        if (!target) return null
        return <Suspense fallback={null}><DependencyEditor
        snapshot={snapshot}
        timelineId={target.timeline_id}
        targetId={dependencyEditTarget}
        onAdd={(predecessorId, successorId) => addDependency(target.timeline_id, predecessorId, successorId)}
        onRemove={(dependencyId) => removeDependency(target.timeline_id, dependencyId)}
        onClose={() => store.$dependencyEditTarget.set(null)}
      /></Suspense>})()}
      {viewingVersion && <Suspense fallback={<FeatureLoading label="Loading saved canvas…" />}><ProjectVersionPreview projectId={projectId} boardId={boardId} version={viewingVersion} onClose={() => setViewingVersion(null)} /></Suspense>}
    </div>
    {showInsert && <Suspense fallback={<FeatureLoading label="Loading insert options…" />}><InsertDialog onClose={() => { contextInsertPointRef.current = null; setShowInsert(false) }} onOpenDatabase={() => {
      setShowInsert(false)
      setShowDatabaseStart(true)
    }} onOpenCreateItem={() => {
      setShowInsert(false)
      setShowItemCreate(true)
    }} onOpenBpmnImport={() => {
      setShowInsert(false)
      setBpmnImportCompletion(null)
      setInitialBpmnImportFile(null)
      setShowBpmnImport(true)
    }} onInsert={(value: InsertValue) => {
      setPendingInsert(value)
      setShowInsert(false)
      store.actions.setTool('select')
    }} /></Suspense>}
    {showColourDefaults && <ProjectColourDefaultsDialog defaults={projectNodeColourDefaults} canEdit={canAssignProjectUsers} onSave={saveProjectNodeColourDefaults} onClose={() => setShowColourDefaults(false)} />}
    {showCanvasExport && <Suspense fallback={<FeatureLoading label="Loading export options…" />}><CanvasExportModal
      dbmlRelationshipsVisible={store.$dbmlRelationshipsVisible.get()}
      board={store.doc.board}
      snapshot={snapshot}
      camera={store.$camera.get()}
      viewport={canvasRef.current?.getViewportSize() || undefined}
      selection={canvasSelection}
      projectName={projectQuery.data?.name || 'Project'}
      author={currentUser.display_name || currentUser.email}
      initialSettings={panePreferencesQuery.data?.export_settings}
      canCreateVersion={Boolean(canSaveProjectVersion)}
      onCreateVersion={createExportVersion}
      onSaveSettings={async (settings: CanvasExportSettings) => {
        const preferences = await api.updateProjectExportSettings(projectId, settings)
        queryClient.setQueryData(['project-preferences', projectId, currentUser.id], preferences)
      }}
      onRevealNode={(nodeId) => {
        setShowCanvasExport(false)
        canvasRef.current?.revealFindTarget({ kind: 'node', nodeId })
      }}
      onCaptureViewport={async (settings) => {
        if (!canvasRef.current) throw new Error('The live canvas is not ready to capture.')
        const exportTheme = createAppTheme(theme.key, settings.theme, { background: settings.png.background, glow: false, glowColor: settings.png.background })
        return canvasRef.current.captureExportPng({ settings }, exportTheme.canvas)
      }}
      onClose={() => setShowCanvasExport(false)}
    /></Suspense>}
    {projectSettingsTab && <Suspense fallback={<FeatureLoading label="Loading settings…" />}><ProjectSettingsDialog
      initialTab={projectSettingsTab}
      sources={definitionSources}
      loadingSources={definitionSourcesQuery.isLoading}
      canManageExtensions={Boolean(canManageProjectUsers)}
      canSyncExtensions={Boolean(canAssignProjectUsers)}
      syncingSourceIds={syncingDefinitionSourceIds}
      flowAnimation={flowAnimation}
      onFlowAnimationChange={(next) => { setFlowAnimation(next); writeFlowAnimationPreferences(next) }}
      timelineAppearance={timelineAppearance}
      onTimelineAppearanceChange={(next) => { setTimelineAppearance(next); writeTimelineAppearancePreferences(next) }}
      connectorSnapping={connectorSnapping}
      onConnectorSnappingChange={(next) => { setConnectorSnapping(next); writeConnectorSnappingPreferences(next, localStorage, connectorSnappingKey) }}
      onOpenProjectColourDefaults={() => { setProjectSettingsTab(null); setShowColourDefaults(true) }}
      onConnectDefinitionLibrary={connectDefinitionLibrary}
      onSyncSource={syncDefinitionSourceNow}
      onDisconnectDefinitionLibrary={disconnectDefinitionLibrary}
      onClose={() => {
        setProjectSettingsTab(null)
        window.requestAnimationFrame(() => document.querySelector<HTMLButtonElement>('.workspace-mobile-actions-button')?.focus())
      }}
    /></Suspense>}
    <Suspense fallback={<FeatureLoading label="Loading item editor…" />}>
    {showItemCreate && <CreateItemDialog onClose={() => { contextInsertPointRef.current = null; setShowItemCreate(false) }} onCreate={async (value: CreateItemValue) => {
      const item = await api.createModelObject(projectId, value)
      queryClient.setQueryData<ModelObject[]>(['model-objects', projectId], (current = []) => [...current.filter((candidate) => candidate.id !== item.id), item])
      setShowItemCreate(false)
      setPendingInsert({ kind: 'modelObjectReference', text: item.name, modelObject: item })
      store.actions.setTool('select')
    }} />}
    {editingModelObject && <EditItemDialog
      key={`${editingModelObject.id}:${editingCanvasNodeId || 'project'}`}
      item={editingModelObject}
      node={editingCanvasNodeId ? store.doc.board.nodes[editingCanvasNodeId] : undefined}
      theme={theme.canvas}
      projectPresets={projectColourPresets}
      onAddProjectPreset={canAssignProjectUsers ? (colour) => { void addProjectColourPreset(colour) } : undefined}
      onClose={() => { setEditingModelObject(null); setEditingCanvasNodeId(null) }}
      onSave={async (edit) => {
        if (edit.scope === 'instance') {
          const node = editingCanvasNodeId ? store.doc.board.nodes[editingCanvasNodeId] : undefined
          if (!node || node.locked || node.model_object_id !== editingModelObject.id) throw new Error('This placement is no longer available for editing.')
          const currentItem = queryClient.getQueryData<ModelObject[]>(['model-objects', projectId])?.find((candidate) => candidate.id === editingModelObject.id) || editingModelObject
          const patch = instanceItemPatch(node, edit.patch, edit.canvasLabel, currentItem.name)
          if (Object.keys(patch).length) store.actions.updateNode(node.id, patch)
          setEditingModelObject(null)
          setEditingCanvasNodeId(null)
          return
        }
        if (!Object.keys(edit.patch).length) {
          setEditingModelObject(null)
          setEditingCanvasNodeId(null)
          return
        }
        await flushCurrentBoard()
        if (syncStatusRef.current !== 'saved') throw new Error('Wait for pending canvas changes to save before updating the project item.')
        itemProjectSaveInProgress.current = true
        beginDataMutation()
        const captured = clone(store.doc.board)
        try {
          const item = await api.updateModelObject(projectId, editingModelObject.id, edit.patch)
          queryClient.setQueryData(['model-object', projectId, item.id], item)
          queryClient.setQueryData<ModelObject[] | undefined>(['model-objects', projectId], (current) => current?.map((candidate) => candidate.id === item.id ? item : candidate))
          const fresh = await api.snapshot(boardId)
          const authoritative = preferredBoardFromSnapshot(fresh)
          const board = rebaseBoardChanges(authoritative, captured, clone(store.doc.board))
          applyingRemote.current = true
          try {
            store.actions.loadBoard(board, { preserveSelection: true })
            store.actions.loadSnapshot(fresh)
          } finally { applyingRemote.current = false }
          baselineRef.current = clone(authoritative)
          baseRevisionRef.current = fresh.board.revision
          queryClient.setQueryData(['board', boardId], fresh)
          setEditingModelObject(null)
          setEditingCanvasNodeId(null)
        } catch (error) {
          if ((error as Error).message === 'item_name_exists') throw new Error('Another project item already uses that name.')
          throw error
        } finally {
          itemProjectSaveInProgress.current = false
          finishDataMutation()
          void flushBoardChangesRef.current?.()
        }
      }}
    />}
    {modelObjectDetails && <ModelObjectDetailsDialog
      item={modelObjectDetails.item}
      requestedName={modelObjectDetails.requestedName}
      unavailableMessage={modelObjectDetails.unavailableMessage}
      onClose={() => setModelObjectDetails(null)}
      onOpenBoard={(targetBoardId) => {
        if (!(boardsQuery.data || []).some((candidate) => candidate.id === targetBoardId)) return false
        if (targetBoardId !== boardId) onBoardChange(targetBoardId)
        return true
      }}
    />}
    </Suspense>
    <Suspense fallback={<FeatureLoading label="Loading feature…" />}>
    {showDatabaseStart && <DatabaseStartDialog databases={dbmlDatabaseModelObjects} onClose={() => { contextInsertPointRef.current = null; setShowDatabaseStart(false) }} onDesign={() => { setShowDatabaseStart(false); setShowDatabaseCreate(true) }} onConnect={() => { contextInsertPointRef.current = null; setShowDatabaseStart(false); setInstanceDatabaseId(undefined); setShowDatabaseInstance(true) }} />}
    {showRoleDictionarySetup && <RoleDictionaryDialog
      instances={databaseInstances}
      instanceTables={instanceTables}
      onLoadTables={(instance) => void loadInstanceTables(instance)}
      onUpdate={updateRoleTableMappings}
      onClose={() => setShowRoleDictionarySetup(false)}
    />}
    {showDatabaseInstance && <DatabaseInstanceDialog projectId={projectId} databases={dbmlDatabaseModelObjects} initialDatabaseId={instanceDatabaseId} onClose={() => { contextInsertPointRef.current = null; setShowDatabaseInstance(false) }} onCreated={(instance) => {
      setShowDatabaseInstance(false)
      setDatabasesExpanded(true)
      void queryClient.invalidateQueries({ queryKey: ['database-instances', projectId] })
      const databaseNode = Object.values(store.doc.board.nodes).find((node) => node.node_type === 'dbmlDatabase' && node.model_object_id === instance.database_model_object_id)
      if (databaseNode) openDbmlEditor(databaseNode.id, null, 'instances')
    }} onImport={(value) => {
      setShowDatabaseInstance(false)
      setPendingInsert({ kind: 'dbmlDatabase', text: value.name, name: value.name, dialect: value.dialect, content: value.content, liveInstance: value.instance })
      store.actions.setTool('select')
    }} />}
    {editingDatabaseInstance && <DatabaseInstanceDialog
      projectId={projectId}
      databases={[]}
      editingInstance={editingDatabaseInstance}
      onClose={() => setEditingDatabaseInstance(null)}
      onCreated={() => undefined}
      onUpdated={(instance) => {
        queryClient.setQueryData<DatabaseInstance[]>(['database-instances', projectId], (current = []) => current.map((candidate) => candidate.id === instance.id ? instance : candidate))
        setEditingDatabaseInstance(null)
      }}
    />}
    {showDatabaseCreate && <CreateDatabaseDialog onClose={() => { contextInsertPointRef.current = null; setShowDatabaseCreate(false) }} onCreate={(value) => {
      setShowDatabaseCreate(false)
      setPendingInsert({ kind: 'dbmlDatabase', text: value.name, ...value })
      store.actions.setTool('select')
    }} />}
    {recordBrowser && <DatabaseRecordBrowser projectId={projectId} {...recordBrowser} mode={recordBrowser.replaceNodeId ? 'replace' : bpmnLaneRecordReturn ? 'select' : 'create'} onClose={() => {
      setRecordBrowser(null)
      if (bpmnLaneRecordReturn) {
        setBpmnContentContainerId(bpmnLaneRecordReturn.containerId)
        setBpmnContentInitialKind('bpmnLane')
        setBpmnContentLaneDraft(bpmnLaneRecordReturn.draft)
        setBpmnLaneRecordReturn(null)
      }
    }} onCreated={(items) => {
      queryClient.setQueryData<ModelObject[]>(['model-objects', projectId], (current = []) => [
        ...current.filter((candidate) => !items.some((item) => item.id === candidate.id)),
        ...items,
      ])
      queryClient.setQueryData<ModelObject[]>(['linked-role-model-objects', projectId], (current = []) => [
        ...current.filter((candidate) => !items.some((item) => item.id === candidate.id)),
        ...items.filter((item) => linkedRoleMetadata(item)),
      ])
      const replaceNodeId = recordBrowser.replaceNodeId
      const createdRoleMapping = (recordBrowser.instance.role_table_mappings || []).find((mapping) => (
        (mapping.schema_name || 'main') === (recordBrowser.table.schema_name || 'main')
        && mapping.table_name === recordBrowser.table.table_name
      ))
      setRecordBrowser(null)
      if (bpmnLaneRecordReturn) {
        const { containerId, draft } = bpmnLaneRecordReturn
        setBpmnLaneRecordReturn(null)
        setBpmnContentInitialKind('bpmnLane')
        setBpmnContentLaneDraft(items[0] ? { ...draft, mode: 'record', label: items[0].name, sourceId: items[0].id, source: items[0] } : draft)
        setBpmnContentContainerId(containerId)
        return
      }
      if (replaceNodeId) {
        if (items[0]) replaceCanvasModelReference(replaceNodeId, items[0])
        return
      }
      if (createdRoleMapping) {
        setItemsExpanded(true)
        setExpandedItemFolders((current) => [...new Set([...current, 'role-dictionary', `definition:${createdRoleMapping.role_kind}`])])
        store.$status.set(`${items.length} ${items.length === 1 ? 'role' : 'roles'} saved to the Role Dictionary`)
        return
      }
      setPendingInsert(items.length === 1
        ? { kind: 'modelObjectReference', text: items[0].name, modelObject: items[0] }
        : { kind: 'modelObjectReferences', text: `${items.length} database records`, modelObjects: items })
      store.actions.setTool('select')
      if (!explorerPinned) setNavigationOpen(false)
    }} />}
    {showMcpSetup && <McpSetupDialog
      projectId={projectId}
      activeBoardId={boardId}
      activeBoardName={snapshot.board.name}
      canWrite={Boolean(currentProjectUser && currentProjectUser.role !== 'viewer')}
      canDirectWrite={Boolean(canManageProjectUsers)}
      onClose={() => setShowMcpSetup(false)}
    />}
    {showProjectAIAdmin && <ProjectAIAdminDialog
      projectId={projectId}
      canManageProject={Boolean(canManageProjectUsers)}
      onClose={() => setShowProjectAIAdmin(false)}
    />}
    {workspaceInteractive && <Suspense fallback={null}><AIChatPanel
      projectId={projectId}
      boardId={boardId}
      boardName={snapshot.board.name}
      selectedNodeIds={[...canvasSelection.nodes]}
      selectedEdgeIds={[...canvasSelection.edges]}
      openRequest={aiOpenRequest}
      closeRequest={aiCloseRequest}
      suspended={guideOpen}
      draftRequest={aiDraftRequest}
      canWrite={Boolean(currentProjectUser && currentProjectUser.role !== 'viewer')}
      canDirectWrite={Boolean(canManageProjectUsers)}
      canManageProject={Boolean(canManageProjectUsers)}
      onManageAI={() => setShowProjectAIAdmin(true)}
      onSupport={() => setShowSupport(true)}
      onProjectChanged={refresh}
      onLayoutChange={setAiLayout}
    /></Suspense>}
    {workspaceInteractive && guideOpen && <Suspense fallback={null}><BoardGuidePanel
      projectId={projectId}
      boardId={boardId}
      boardName={snapshot.board.name}
      boardRevision={snapshot.board.revision}
      canWrite={Boolean(currentProjectUser && currentProjectUser.role !== 'viewer')}
      onClose={() => {
        setGuideOpen(false)
        window.requestAnimationFrame(() => {
          if (compactWorkspace) document.querySelector<HTMLButtonElement>('.workspace-mobile-actions-button')?.focus()
          else guideReturnFocusRef.current?.focus()
        })
      }}
      onSaved={refresh}
    /></Suspense>}
    {mixedVisibilityWarning && <div className="content-access-backdrop" role="presentation">
      <section className="content-access-dialog mixed-visibility-warning" role="alertdialog" aria-modal="true" aria-labelledby="mixed-visibility-title">
        <header><div><span>Protected content</span><h2 id="mixed-visibility-title">Some users will see an incomplete map</h2><p>{mixedVisibilityWarning.affectedUserCount} project {mixedVisibilityWarning.affectedUserCount === 1 ? 'user does' : 'users do'} not have access to the item you placed. It will be omitted from their canvas together with dependent connections.</p></div></header>
        <label className="mixed-visibility-warning__dismiss"><input type="checkbox" checked={dismissMixedVisibilityWarning} onChange={(event) => setDismissMixedVisibilityWarning(event.target.checked)} /> Don’t show this warning again for this project</label>
        <footer><button type="button" className="primary" onClick={() => {
          if (dismissMixedVisibilityWarning) {
            void api.updateAccessWarnings(projectId, true).then((preferences) => queryClient.setQueryData(['project-preferences', projectId, currentUser.id], preferences)).catch(() => undefined)
          }
          setMixedVisibilityWarning(null)
        }}>I understand</button></footer>
      </section>
    </div>}
    {contentAccessTarget && <ContentAccessDialog
      projectId={projectId}
      resourceType={contentAccessTarget.resourceType}
      resourceId={contentAccessTarget.resourceId}
      onChanged={() => {
        void Promise.all([
          queryClient.invalidateQueries({ queryKey: ['boards', projectId] }),
          queryClient.invalidateQueries({ queryKey: ['board-folders', projectId] }),
          queryClient.invalidateQueries({ queryKey: ['model-objects', projectId] }),
          queryClient.invalidateQueries({ queryKey: ['model-object-folders', projectId] }),
          queryClient.invalidateQueries({ queryKey: ['board', boardId] }),
        ])
      }}
      onClose={() => setContentAccessTarget(null)}
    />}
    {showSupport && <SupportDialog
      organizationId={projectQuery.data?.organization_id}
      projectId={projectId}
      projectName={projectQuery.data?.name}
      surface="project_editor"
      onClose={() => setShowSupport(false)}
    />}
    {showDocuments && <ProjectDocumentsDialog
      projectId={projectId}
      modelObjects={modelObjects}
      canWrite={Boolean(currentProjectUser && currentProjectUser.role !== 'viewer')}
      initialModelObjectId={documentModelObjectId}
      initialDocumentId={documentId}
      realtimeRevision={documentRealtimeRevision}
      onClose={() => { setShowDocuments(false); setDocumentModelObjectId(null); setDocumentId(null) }}
    />}
    {showInvitations && <ProjectInvitationsDialog projectId={projectId} onClose={() => setShowInvitations(false)} />}
    {showBpmnImport && <BpmnImportModal
      board={store.doc.board}
      boards={boardsQuery.data || []}
      currentBoardId={boardId}
      canCreatePage={Boolean(canManageProjectUsers)}
      completion={bpmnImportCompletion}
      initialFile={initialBpmnImportFile}
      onClose={() => { contextInsertPointRef.current = null; setShowBpmnImport(false); setBpmnImportCompletion(null); setInitialBpmnImportFile(null) }}
      onPreview={(xml, _fileName, selection, imports, errorPolicy) => api.previewBpmnImport(projectId, xml, imports, selection, errorPolicy)}
      onCommit={importBpmn}
      onOpenPage={(destinationBoardId) => {
        contextInsertPointRef.current = null
        setShowBpmnImport(false)
        setBpmnImportCompletion(null)
        setInitialBpmnImportFile(null)
        if (destinationBoardId !== boardId) onBoardChange(destinationBoardId)
      }}
    />}
    {bpmnValidation && store.doc.board.nodes[bpmnValidation.processId] && <BpmnValidationModal
      store={store}
      run={bpmnValidation}
      readOnly={snapshotQuery.data?.access?.board === 'view'}
      onValidateAgain={() => void validateBpmn(bpmnValidation.processId)}
      onEdit={(nodeId, target) => {
        backgroundHydrationControllerRef.current?.abort()
        setBpmnEditTarget({ nodeId, target })
      }}
      onRepairLayout={() => void autoLayoutBpmn(bpmnValidation.processId)}
      onClose={() => setBpmnValidation(null)}
    />}
    {bpmnPlacementChoice && <BpmnPlacementChoiceModal
      processName={bpmnPlacementChoice.item.name}
      onClose={() => setBpmnPlacementChoice(null)}
      onChoose={chooseBpmnPlacement}
    />}
    {bpmnContentContainerId && store.doc.board.nodes[bpmnContentContainerId] && <BpmnContentDialog
      store={store}
      container={store.doc.board.nodes[bpmnContentContainerId]}
      initialAdoptLaneIds={bpmnContentAdoptLaneIds}
      initialKind={bpmnContentInitialKind}
      initialLabel={bpmnContentSource?.name}
      source={bpmnContentSource}
      initialLaneDraft={bpmnContentLaneDraft}
      explorerItems={modelObjects.filter((item) => item.object_type !== 'bpmnContainer' && (!item.effective_permission || item.effective_permission === 'edit'))}
      definitionLibraryEnabled={definitionLibraryEnabled}
      databaseInstances={databaseInstances.filter((instance) => instance.record_browsing_enabled !== false)}
      instanceTables={instanceTables}
      onLoadTables={(instance) => void loadInstanceTables(instance)}
      onBrowseRecord={(instance, table, draft) => {
        const modelTable = explorerItems.databases.find((entry) => entry.database.id === instance.database_model_object_id)?.tables.find((candidate) => candidate.name.toLowerCase().split('.').at(-1) === table.table_name.toLowerCase())
        setBpmnLaneRecordReturn({ containerId: bpmnContentContainerId, draft })
        setBpmnContentContainerId(null)
        setRecordBrowser({ instance, table, modelTable })
      }}
      onClose={() => { setBpmnContentContainerId(null); setBpmnContentSource(null); setBpmnContentInitialKind('bpmnTask'); setBpmnContentLaneDraft(null) }}
      onInsert={(value) => addBpmnContent(bpmnContentContainerId, value)}
      onStartConnection={(tool) => { setBpmnContentContainerId(null); setBpmnContentSource(null); setBpmnContentInitialKind('bpmnTask'); setBpmnContentLaneDraft(null); store.actions.setTool(tool) }}
    />}
    {bpmnEditTarget && store.doc.board.nodes[bpmnEditTarget.nodeId] && <BpmnEditDialog
      key={`${bpmnEditTarget.nodeId}:${bpmnEditTarget.target}`}
      node={{ ...store.doc.board.nodes[bpmnEditTarget.nodeId], ...store.$nodeEditPreviews.get()[bpmnEditTarget.nodeId] }}
      target={bpmnEditTarget.target}
      modelObjects={modelObjects}
      definitionLibraryEnabled={definitionLibraryEnabled}
      catalogueRoleBindingRequired={catalogueRoleBindingRequired}
      onClose={() => {
        setBpmnEditTarget(null)
        setBackgroundHydrationEpoch((current) => current + 1)
      }}
      onSave={(edit) => saveBpmnElement(bpmnEditTarget.nodeId, edit)}
    />}
    {bpmnControlsProcessId && <Suspense fallback={null}><BpmnControlsPanel
      store={store}
      processId={bpmnControlsProcessId}
      initialNodeId={bpmnControlsFocus.nodeId}
      initialControlId={bpmnControlsFocus.controlId}
      users={projectUsers}
      currentUserId={currentUser.id}
      canEditProcess={Boolean(currentProjectUser && currentProjectUser.role !== 'viewer')}
      canManageAccess={canManageProjectUsers}
      onClose={() => { setBpmnControlsProcessId(null); setBpmnControlsFocus({}) }}
      onAddContent={() => { setBpmnControlsProcessId(null); openBpmnContent(bpmnControlsProcessId) }}
    /></Suspense>}
    {dbmlEditorDatabaseId && store.doc.board.nodes[dbmlEditorDatabaseId] && <DbmlEditorPanel
      store={store}
      projectId={projectId}
      databaseId={dbmlEditorDatabaseId}
      canEdit={Boolean(currentProjectUser && currentProjectUser.role !== 'viewer')}
      initialTableId={dbmlEditorTableId || undefined}
      selectedCanvasNodeId={canvasSelection.nodes.size === 1 ? [...canvasSelection.nodes][0] : undefined}
      initialSourceNodeId={dbmlEditorSourceNodeId || undefined}
      initialView={dbmlEditorView === 'source' ? 'editor' : dbmlEditorView}
      navigationKey={dbmlNavigationKey}
      pinned={paneState.dbml.pinned}
      width={paneState.dbml.width}
      onPinnedChange={(pinned) => {
        persistPaneState({
          ...paneState,
          dbml: { ...paneState.dbml, pinned, database_id: pinned ? dbmlEditorDatabaseId : null, table_id: pinned ? dbmlEditorTableId : null },
        })
      }}
      onWidthChange={(width) => setPaneState((current) => ({ ...current, dbml: { ...current.dbml, width } }))}
      onWidthCommit={(width) => persistPaneState({ ...paneState, dbml: { ...paneState.dbml, width } })}
      onDirtyChange={handleDbmlEditorDirtyChange}
      onActiveSourceTabChange={handleActiveDbmlSourceTabChange}
      onRefreshBoard={refreshAfterDbmlMutation}
      onRevealCanvasNode={(nodeId) => canvasRef.current?.revealFindTarget({ kind: 'node', nodeId })}
      onClose={() => { setDbmlEditorDatabaseId(null); setDbmlEditorTableId(null); setDbmlEditorSourceNodeId(null); setDbmlEditorView('source') }}
    />}
    {sharedStructureTarget && sharedStructureAudit && <Suspense fallback={null}><DbmlSharedStructureDialog key={sharedStructureTarget.tableId || 'overview'} projectId={projectId} tableId={sharedStructureTarget.tableId} tableName={sharedStructureTarget.tableName} canEdit={Boolean(currentProjectUser && currentProjectUser.role !== 'viewer')} audit={sharedStructureAudit} onRefresh={refreshSharedStructureAudit} onApplied={refreshAfterDbmlMutation} onClose={() => setSharedStructureTarget(null)} /></Suspense>}
    {sharedStructureTarget && sharedStructureError && <div className="dialog-backdrop"><section role="alertdialog" aria-label="Shared structures unavailable"><p>{sharedStructureError}</p><button type="button" onClick={() => setSharedStructureTarget(null)}>Close</button></section></div>}
    {canvasDbmlGroupDialog && <DbmlTableGroupDialog
      key={`${canvasDbmlGroupDialog.databaseId}:${canvasDbmlGroupDialog.group?.qualifiedName || 'new'}`}
      group={canvasDbmlGroupDialog.group}
      tables={canvasDbmlGroupDialog.schema.tables}
      initialTableNames={canvasDbmlGroupDialog.initialTableNames}
      unavailableTableNames={new Set(canvasDbmlGroupDialog.schema.tableGroups.filter((group) => group.qualifiedName !== canvasDbmlGroupDialog.group?.qualifiedName).flatMap((group) => group.tableNames))}
      onClose={() => setCanvasDbmlGroupDialog(null)}
      onSave={async (input: DbmlTableGroupInput) => {
        const request = canvasDbmlGroupDialog
        const database = store.doc.board.nodes[request.databaseId]
        if (!database) throw new Error('The DBML database is no longer available.')
        const content = String(database.payload.dbmlAppliedContent || database.payload.dbmlContent || '')
        const currentSchema = await parseDbml(content)
        const currentGroup = request.group
          ? currentSchema.tableGroups.find((group) => group.qualifiedName === request.group?.qualifiedName)
          : undefined
        if (request.group && !currentGroup) throw new Error('The TableGroup changed while this dialog was open. Reopen it and try again.')
        const currentInsertionOffset = request.insertionTabId
          ? parseDbmlTabs(content).tabs.find((tab) => tab.id === request.insertionTabId)?.sourceEnd
          : request.insertionOffset
        const next = currentGroup
          ? updateDbmlTableGroup(content, currentSchema, currentGroup.qualifiedName, input)
          : createDbmlTableGroup(content, currentSchema, input, currentInsertionOffset)
        const groupRenames = currentGroup && currentGroup.name !== input.name
          ? { [`${currentGroup.schemaName}.${input.name}`]: currentGroup.qualifiedName }
          : {}
        await applyCanvasDbmlContent(request.databaseId, next, `${input.name} ${request.group ? 'updated' : 'created'}.`, groupRenames)
        setCanvasDbmlGroupDialog(null)
      }}
    />}
    {dbmlNeighborhoodTableId && <DbmlNeighborhoodDialog
      board={store.doc.board}
      tableId={dbmlNeighborhoodTableId}
      onClose={() => setDbmlNeighborhoodTableId(null)}
    />}
    {dbmlInstancesTableId && store.doc.board.nodes[dbmlInstancesTableId]?.node_type === 'dbmlTable' && <DbmlTableInstancesDialog
      table={store.doc.board.nodes[dbmlInstancesTableId]}
      onClose={() => setDbmlInstancesTableId(null)}
      onEdit={() => {
        const table = store.doc.board.nodes[dbmlInstancesTableId]
        const database = table && dbmlDatabaseForNode(store.doc.board, table)
        setDbmlInstancesTableId(null)
        if (database) openDbmlEditor(database.id, table.id, 'instances')
      }}
    />}
    {modelExplorerRequest && <Suspense fallback={<FeatureLoading label="Opening model explorer…" />}><ModelExplorerDialog
      projectId={projectId}
      boards={boardsQuery.data || []}
      currentBoardId={boardId}
      knownObjects={modelObjects}
      modelObjectCount={projectQuery.data?.model_object_count || modelObjects.length}
      initialObjectId={modelExplorerRequest.objectId}
      initialBoardId={modelExplorerRequest.boardId}
      initialView={modelExplorerRequest.view}
      initialLineageBoardId={modelExplorerRequest.lineageBoardId}
      initialDepth={modelExplorerRequest.depth}
      initialRelationshipType={modelExplorerRequest.relationshipType}
      initialDirection={modelExplorerRequest.direction}
      initialObjectType={modelExplorerRequest.objectType}
      onClose={() => {
        setModelExplorerRequest(null)
        const url = new URL(window.location.href)
        url.searchParams.delete('explore')
        url.searchParams.delete('exploreView')
        url.searchParams.delete('lineageBoard')
        url.searchParams.delete('exploreBoard')
        url.searchParams.delete('exploreDepth')
        url.searchParams.delete('exploreRelationship')
        url.searchParams.delete('exploreDirection')
        url.searchParams.delete('exploreObjectType')
        window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`)
      }}
      onOpenPlacement={(targetBoardId, nodeId) => {
        setModelExplorerRequest(null)
        if (targetBoardId !== boardId) {
          crossBoardFocusRef.current = { boardId: targetBoardId, nodeId }
          onBoardChange(targetBoardId)
          return
        }
        store.actions.setSelection([nodeId])
        canvasRef.current?.revealFindTarget({ kind: 'node', nodeId })
      }}
    /></Suspense>}
    {canvasTourStage === 'offer' && <CanvasTourOffer
      compact={compactWorkspace}
      canEditCanvas={Boolean(canAssignProjectUsers)}
      canCreatePages={Boolean(canManageProjectUsers)}
      onStart={() => setCanvasTourStage('running')}
      onDismiss={() => {
        setCanvasTourStage('idle')
        void api.updateOnboarding({ canvas_tour_status: 'dismissed' }).then(onCurrentUserChange).catch(() => undefined)
      }}
    />}
    {canvasTourStage === 'running' && <CanvasTour
      compact={compactWorkspace}
      canEditCanvas={Boolean(canAssignProjectUsers)}
      canCreatePages={Boolean(canManageProjectUsers)}
      onComplete={() => {
        setCanvasTourStage('idle')
        void api.updateOnboarding({ canvas_tour_status: 'viewed' }).then(onCurrentUserChange).catch(() => undefined)
      }}
      onDismiss={() => {
        setCanvasTourStage('idle')
        if (!canvasTourReplay) void api.updateOnboarding({ canvas_tour_status: 'dismissed' }).then(onCurrentUserChange).catch(() => undefined)
      }}
    />}
    {timelineTaskCreation && (() => {
      const timeline = snapshot.timelines.find((candidate) => candidate.id === timelineTaskCreation.timelineId)
      const anchor = timelineTaskCreation.anchorTimelineTaskId
        ? snapshot.timelineTasks.find((candidate) => candidate.id === timelineTaskCreation.anchorTimelineTaskId && candidate.timeline_id === timelineTaskCreation.timelineId)
        : undefined
      if (!timeline || (timelineTaskCreation.anchorTimelineTaskId && !anchor)) return null
      const lanes = snapshot.lanes.filter((lane) => lane.timeline_id === timeline.id).sort((left, right) => left.sort_order - right.sort_order)
      const today = new Date().toISOString().slice(0, 10)
      const parent = anchor?.parent_id ? snapshot.timelineTasks.find((candidate) => candidate.id === anchor.parent_id) : undefined
      return <TimelineTaskCreateDialog
        key={`${timeline.id}:${anchor?.id || 'root'}:${timelineTaskCreation.position || 'append'}`}
        lanes={lanes}
        laneLocked={Boolean(anchor)}
        parentBounds={parent ? { startDate: parent.start_date, finishDate: parent.finish_date } : undefined}
        initialValues={{
          name: '',
          startDate: anchor?.start_date || today,
          finishDate: anchor?.finish_date || addDays(today, 4),
          laneId: anchor?.lane_id || lanes[0]?.id || '__create_work_lane__',
          isMilestone: false,
        }}
        onClose={() => setTimelineTaskCreation(null)}
        onSubmit={(values) => createTimelineTask(timelineTaskCreation, values)}
      />
    })()}
    </Suspense>
  </main>
}
