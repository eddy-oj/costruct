import type { SpacePlan } from '../spaceToolPlan'
import type { PoolCreationPlan } from '../bpmnPoolCreation'
import { atom } from 'nanostores'
import type { NodeColourDefaults } from '../nodeColourDefaults'
import type { Assignment, BoardDocument, BoardSnapshot, Camera, CanvasEdge, CanvasNode, ID, Layer, Task, Timeline, TimelineLane, TimelineTask, ToolName } from '../../types'
import { canvasDefaultLayerIndex, canvasEdgeLayer, isCanvasEdgeHidden } from '../layers'
import {
  BPMN_LANE_HEIGHT,
  BPMN_LANE_GAP,
  BPMN_LANE_CONTENT_LEFT_INSET,
  BPMN_LANE_INSET_X,
  BPMN_LANE_START_Y,
  BPMN_PROCESS_DEFAULT_HEIGHT,
  BPMN_PROCESS_DEFAULT_WIDTH,
  bpmnLaneHeaderBand,
  bpmnLaneForNode,
  bpmnProcessForNode,
  calculateBpmnAutoLayout,
  calculateBpmnLanePlacement,
  calculateBpmnStructuralLayout,
  createBpmnLaneReorderSession,
  createBpmnPoolReorderSession,
  directBpmnLanes,
  isBpmnFlow,
  isBpmnNode,
  isBpmnStructuralNode,
  nodeDescendants,
  projectBoundaryEventToActivityPerimeter,
} from '../bpmn'
import { bpmnEdgeReconnectionPolicy } from '../bpmnEdgeReconnection'
import { dbmlTableHeight, dbmlOrderSignature, dbmlDatabaseLayoutMode, dbmlDatabaseLayoutOrder, type DbmlLayoutOrder, type DbmlLayoutMode, type DbmlViewType } from '../../dbml/canvas'
import { applyDbmlAutoLayout, captureDbmlViewLayouts, markDbmlNodesManuallyPositioned, reconcileDbmlViewLayouts, saveDbmlViewLayout, switchDbmlView } from '../../dbml/viewLayouts'
import type { DbmlColumn, DbmlExampleRow } from '../../dbml/domain'
import { cameraProjection, type CameraProjection } from '../cameraInvalidation'
import { canvasBadgeAttachmentPolicy, canvasItemHierarchyPolicy, canvasVisualAttachmentPolicy, isBpmnCanvasNode, isCanvasNodeAncestor, isDatabaseCanvasNode, isVisualAttachment } from '../canvasItemPolicy'
import { canvasBadgeMetadata, canvasBadgePayload, canvasBadgePosition, clearCanvasBadgePayload, createCanvasBadgeNode, isCanvasBadge } from '../badges'
import { isVisualGroup } from '../visualGroups'
import { HIERARCHY_EDGE_STYLE_KEY, isHierarchyEdge } from '../relationships'
import { nodeVisualSize } from '../../timeline/visualGeometry'
import { calculateGenericAutoLayout } from '../genericAutoLayout'
import { foldsForBranch, readTreeFolds, toggledFolds, writeTreeFolds, type TreeFolds } from '../treeFolding'
import { childTemplate, linkedItemCard, linkedItemId, type LinkedItemRef } from '../treeLayout'
import { calculateGridLayout, calculateTreeArrangement, childPlacement, siblingPlacement, treeConnector, treeItemFrom, treeParent, type GridLayoutOptions, type TreeLayoutOptions } from '../treeLayout'
import { calculateOrgChartLayout, isOrgChartContainer, isOrgChartReportingEdge, isOrgChartRole, orgChartContainerForNode, orgChartLayoutPatchesWithAttachments, orgChartReportingPolicy } from '../orgChart'
import { edgeWaypointsForNodePositions, planNodeMoves } from './nodeMovePlan'
import { bpmnContentBounds, calculateBpmnSpacingRepair } from '../bpmnSpacing'
import { MAX_CAMERA_ZOOM, MIN_CAMERA_ZOOM } from '../cameraTransform'

export interface SelectionState {
  nodes: Set<ID>
  edges: Set<ID>
}

export type TimelineDependencyVisibility =
  | { kind: 'selection' }
  | { kind: 'timeline'; timelineNodeId: ID; timelineId: ID }
  | { kind: 'activity'; timelineNodeId: ID; timelineId: ID; timelineTaskId: ID }

export interface CanvasStore {
  doc: { board: BoardDocument }
  data: { snapshot: BoardSnapshot }
  $tool: ReturnType<typeof atom<ToolName>>
  $camera: ReturnType<typeof atom<Camera>>
  $cameraProjection: ReturnType<typeof atom<CameraProjection>>
  $cameraRevision: ReturnType<typeof atom<number>>
  $selection: ReturnType<typeof atom<SelectionState>>
  // Semantic previews render immediately without entering the generic autosave path.
  $nodeEditPreviews: ReturnType<typeof atom<Record<ID, Partial<CanvasNode>>>>
  $revision: ReturnType<typeof atom<number>>
  $boardLoadRevision: ReturnType<typeof atom<number>>
  $dataRevision: ReturnType<typeof atom<number>>
  $boardName: ReturnType<typeof atom<string>>
  $style: ReturnType<typeof atom<{ fill: string; fontSize: number }>>
  /** Shared project colour defaults, applied live to automatic BPMN colours. */
  $nodeColourDefaults: ReturnType<typeof atom<NodeColourDefaults>>
  $status: ReturnType<typeof atom<string>>
  /** Asks the canvas to open the text editor on this item once it has been drawn. */
  $labelEditRequest: ReturnType<typeof atom<ID | null>>
  /** This viewer's folded and unfolded tree branches on the current board (remembered on their device). */
  $treeFolds: ReturnType<typeof atom<{ boardId: ID; folds: TreeFolds }>>
  treeFolds(): TreeFolds
  $activeLayer: ReturnType<typeof atom<number>>
  $floorSpacing: ReturnType<typeof atom<number>>
  $layerFade: ReturnType<typeof atom<number>>
  $timelineTaskSelection: ReturnType<typeof atom<ID | null>>
  $timelineTaskSelections: ReturnType<typeof atom<Set<ID>>>
  $timelineTaskSelectionNodeId: ReturnType<typeof atom<ID | null>>
  $dependencyEditTarget: ReturnType<typeof atom<ID | null>>
  $showDependencies: ReturnType<typeof atom<boolean>>
  $dependencyVisibility: ReturnType<typeof atom<TimelineDependencyVisibility | null>>
  $dbmlRelationshipsVisible: ReturnType<typeof atom<boolean>>
  $dbmlDiffStatuses: ReturnType<typeof atom<Record<ID, 'added' | 'changed'>>>
  $dbmlContractStatuses: ReturnType<typeof atom<Record<ID, 'source' | 'enforced' | 'independent' | 'drift'>>>
  actions: CanvasActions
}

export interface CanvasActions {
  loadBoard(board: BoardDocument, options?: { preserveSelection?: boolean }): void
  loadSnapshot(snapshot: BoardSnapshot): void
  reconcileCanonicalNodes(nodes: Iterable<CanvasNode>, boardRevision: number): void
  reconcileBpmnNodeIdentities(nodes: Iterable<CanvasNode>): void
  reconcileCanonicalEdges(edges: Iterable<CanvasEdge>, boardRevision: number): void
  updateTask(id: ID, patch: Partial<Task>): void
  updateTimelineTask(id: ID, patch: Partial<TimelineTask>): void
  updateLane(id: ID, patch: Partial<TimelineLane>): void
  updateTimeline(id: ID, patch: Partial<Timeline>): void
  addAssignment(assignment: Assignment): void
  removeAssignment(id: ID): void
  setTool(tool: ToolName): void
  updateCamera(camera: Partial<Camera>, record?: boolean): void
  commitCamera(record?: boolean): void
  setCameraTransient(transient: boolean): void
  setCamera(camera: Partial<Camera>, record?: boolean): void
  transitionCamera(camera: Partial<Camera>, duration?: number): void
  setSelection(nodes: Iterable<ID>, edges?: Iterable<ID>): void
  clearSelection(): void
  setTimelineTaskSelection(ids: Iterable<ID>, primaryId?: ID | null, timelineNodeId?: ID | null): void
  toggleTimelineTaskSelection(id: ID): void
  setDependencyVisibility(target: TimelineDependencyVisibility | null): void
  setActiveLayer(index: number): void
  setDefaultLayer(index: number): void
  addLayer(name?: string): number
  renameLayer(index: number, name: string): void
  setLayerColor(index: number, color: string): void
  setLayerHidden(index: number, hidden: boolean): void
  toggleLayerHidden(index: number): void
  soloLayer(index: number): void
  deleteLayer(index: number, mode?: 'drop' | 'purge'): void
  assignSelectionToLayer(index: number): void
  reorderLayer(fromIndex: number, toIndex: number): void
  setFloorSpacing(value: number): void
  setLayerFade(value: number): void
  createNode(node: CanvasNode, coalesce?: boolean): void
  createBadge(parentId: ID, label?: string): ID | null
  createPoolFromLanes(plan: PoolCreationPlan): ID
  commitSpacePlan(plan: SpacePlan): void
  createNodeWithUpdates(node: CanvasNode, updates: Iterable<{ id: ID; patch: Partial<CanvasNode> }>): void
  createNodes(nodes: CanvasNode[], selectedId?: ID): void
  createGraph(nodes: CanvasNode[], edges: CanvasEdge[], selectedId?: ID): void
  createOrgChartRole(node: CanvasNode, edge: CanvasEdge | null, containerId: ID): boolean
  replaceDbmlGraph(databaseId: ID, databasePatch: Partial<CanvasNode>, nodes: CanvasNode[], edges: CanvasEdge[]): void
  autoLayoutDbml(databaseId: ID, mode?: DbmlLayoutMode): boolean
  setDbmlLayoutOrder(databaseId: ID, order: DbmlLayoutOrder): boolean
  setDbmlViewType(databaseId: ID, view: DbmlViewType): boolean
  updateDbmlExamples(tableId: ID, rows: DbmlExampleRow[], coalesce?: boolean): void
  setDbmlDiffStatuses(statuses: Record<ID, 'added' | 'changed'>): void
  setDbmlContractStatuses(statuses: Record<ID, 'source' | 'enforced' | 'independent' | 'drift'>): void
  updateNode(id: ID, patch: Partial<CanvasNode>, coalesce?: boolean): void
  moveNode(id: ID, x: number, y: number, coalesce?: boolean): void
  moveNodes(moves: Iterable<{ id: ID; x: number; y: number }>, coalesce?: boolean): number
  reorderBpmnLane(id: ID, targetIndex: number): boolean
  reorderBpmnParticipantGroup(id: ID, targetIndex: number): boolean
  reparentBpmnLanes(ids: ID[], parentId: ID, coalesce?: boolean, targetIndex?: number): boolean
  reflowBpmnStructure(processId: ID, coalesce?: boolean): boolean
  reparentBpmnNode(id: ID, parentId: ID, coalesce?: boolean): boolean
  deleteBpmnPool(id: ID, keepContents: boolean): boolean
  deleteSelection(): void
  deleteInk(ids: Iterable<ID>): void
  replaceInk(replacements: Array<{ sourceId: ID; nodes: CanvasNode[] }>): void
  createEdge(edge: CanvasEdge): void
  updateEdge(id: ID, patch: Partial<CanvasEdge>, coalesce?: boolean): boolean
  attachCanvasNodes(childIds: Iterable<ID>, parentId: ID, positions?: ReadonlyMap<ID, { x: number; y: number }>): boolean
  attachCanvasNode(childId: ID, parentId: ID, position?: { x: number; y: number }): boolean
  attachCanvasNodesAsBadges(childIds: Iterable<ID>, parentId: ID, positions?: ReadonlyMap<ID, { x: number; y: number }>): boolean
  attachCanvasNodeAsBadge(childId: ID, parentId: ID, position?: { x: number; y: number }): boolean
  detachCanvasNode(childId: ID): boolean
  makeCanvasItemsChildren(childIds: Iterable<ID>, parentId: ID, positions?: ReadonlyMap<ID, { x: number; y: number }>): boolean
  makeCanvasItemChild(childId: ID, parentId: ID, position?: { x: number; y: number }): boolean
  ungroupSelection(): boolean
  autoLayoutSelection(): boolean
  arrangeSelectionAsTree(options?: TreeLayoutOptions): boolean
  arrangeSelectionAsGrid(options: GridLayoutOptions): boolean
  addTreeChild(parentId: ID): ID | null
  addTreeSibling(nodeId: ID): ID | null
  addLinkedTreeChildren(parentId: ID, items: LinkedItemRef[]): ID[]
  refreshLinkedItemNames(names: ReadonlyMap<ID, string | null>): number
  toggleTreeFold(nodeId: ID): void
  setTreeBranchFolded(nodeId: ID, folded: boolean): void
  unfoldAllTrees(): void
  autoLayoutBpmn(containerId: ID, includeLocked?: boolean, preserveComplexLayout?: boolean): boolean
  repairBpmnSpacing(containerId: ID, includeLocked?: boolean): boolean
  autoLayoutOrgChart(containerId: ID): boolean
  setSelectionLocked(locked: boolean): void
  moveSelectionOrder(direction: 'front' | 'forward' | 'backward' | 'back'): void
  captureDataHistory(): DataHistoryCheckpoint
  recordDataHistory(previous: DataHistoryCheckpoint, timelineIds: ID[]): void
  undo(): HistoryRestore | null
  redo(): HistoryRestore | null
  canUndo(): boolean
  preserveHistoryDuring(work: () => Promise<void>): Promise<void>
  recordCanonicalHistory(undo: () => Promise<void>, redo: () => Promise<void>): void
  replaceDeletionHistory(nodeId: ID, undo: () => Promise<void>, redo: () => Promise<void>): boolean
  applyCanonicalHistory(direction: 'undo' | 'redo'): Promise<boolean>
  canRedo(): boolean
}

const DEFAULT_CAMERA: Camera = {
  focusX: 0,
  focusY: 0,
  zoom: 1,
  pitch: Math.PI / 2,
  distance: 1200,
  panX: 0,
  panY: 0,
  yaw: 0,
}

interface BoardHistoryEntry {
  kind: 'board'
  board: BoardDocument
  selection: { nodes: ID[]; edges: ID[] }
}

const resetManagedEdgeRoute = (
  edge: CanvasEdge,
  sourcePort: 'top' | 'right' | 'bottom' | 'left',
  targetPort: 'top' | 'right' | 'bottom' | 'left',
  forceSourcePort = false,
  forceTargetPort = false,
) => {
  const nextSource = edge.source_node_id
    ? { port: String(forceSourcePort ? sourcePort : edge.source.port || sourcePort), offset: 0.5 as const }
    : edge.source
  const nextTarget = edge.target_node_id
    ? { port: String(forceTargetPort ? targetPort : edge.target.port || targetPort), offset: 0.5 as const }
    : edge.target
  const hadManualRoute = Object.prototype.hasOwnProperty.call(edge.style, 'manualRoute')
  const changed = edge.waypoints.length > 0
    || hadManualRoute
    || (edge.source_node_id != null && (edge.source.offset !== 0.5 || edge.source.x != null || edge.source.y != null || edge.source.port !== nextSource.port))
    || (edge.target_node_id != null && (edge.target.offset !== 0.5 || edge.target.x != null || edge.target.y != null || edge.target.port !== nextTarget.port))
  if (!changed) return false
  const { manualRoute: _manualRoute, ...style } = edge.style
  edge.source = nextSource
  edge.target = nextTarget
  edge.waypoints = []
  edge.style = style
  edge.revision += 1
  return true
}

interface DataHistoryEntry {
  kind: 'data'
  taskReferences: BoardSnapshot['tasks']
  before: DataHistoryPatch
  after: DataHistoryPatch
  timelineIds: ID[]
  beforeSelection: TimelineHistorySelection
  afterSelection: TimelineHistorySelection
}

interface TimelineHistorySelection {
  primary: ID | null
  ids: ID[]
}

export interface DataHistoryCheckpoint {
  data: BoardSnapshot
  selection: TimelineHistorySelection
}

interface DataHistoryPatch {
  timelines: Record<ID, Timeline | null>
  lanes: Record<ID, TimelineLane | null>
  timelineTasks: Record<ID, TimelineTask | null>
  timelineDependencies: Record<ID, BoardSnapshot['timelineDependencies'][number] | null>
  tasks: Record<ID, Task | null>
  assignments: Record<ID, Assignment | null>
}

interface CanonicalHistoryEntry { kind: 'canonical'; undo: () => Promise<void>; redo: () => Promise<void> }
type HistoryEntry = BoardHistoryEntry | DataHistoryEntry | CanonicalHistoryEntry

export interface HistoryRestore {
  kind: HistoryEntry['kind']
  timelineIds: ID[]
}

const cloneBoard = (board: BoardDocument): BoardDocument => structuredClone(board)

function layerCount(board: BoardDocument): number {
  const highestNodeLayer = Object.values(board.nodes).reduce((highest, node) => Math.max(highest, Math.max(0, Math.floor(Number(node.layer_index) || 0))), 0)
  const highestEdgeLayer = Object.values(board.edges).reduce((highest, edge) => Math.max(highest, canvasEdgeLayer(board, edge)), 0)
  return Math.max(1, board.layers.length, highestNodeLayer + 1, highestEdgeLayer + 1)
}

function layerName(index: number) {
  return index === 0 ? 'Ground' : `Layer ${index}`
}

function materializeLayers(board: BoardDocument): Layer[] {
  while (board.layers.length < layerCount(board)) {
    const index = board.layers.length
    board.layers.push({ id: crypto.randomUUID(), name: layerName(index) })
  }
  return board.layers
}

function validLayerIndex(board: BoardDocument, index: number): number {
  return Math.max(0, Math.min(Math.floor(Number(index) || 0), layerCount(board) - 1))
}

function layerIsHidden(board: BoardDocument, index: number): boolean {
  return board.layers[index]?.hidden === true
}

function reorderedLayerIndex(index: number, fromIndex: number, toIndex: number): number {
  if (index === fromIndex) return toIndex
  if (fromIndex < toIndex && index > fromIndex && index <= toIndex) return index - 1
  if (fromIndex > toIndex && index >= toIndex && index < fromIndex) return index + 1
  return index
}

function explicitEdgeLayerKey(edge: CanvasEdge): 'layerOverride' | 'layerIndex' | null {
  if (Number.isFinite(Number(edge.style.layerOverride))) return 'layerOverride'
  return edge.source_node_id || edge.target_node_id ? null : 'layerIndex'
}

function emptySnapshot(board: BoardDocument): BoardSnapshot {
  return {
    board: { id: board.id, project_id: '', name: board.name, camera: board.camera, layers: board.layers, revision: board.revision },
    nodes: Object.values(board.nodes), edges: Object.values(board.edges), timelinePlacements: [], timelines: [], lanes: [], timelineTasks: [], timelineDependencies: [], tasks: [], assignments: [], taskDeliverables: [], bpmnDefinitions: [],
  }
}

export function createCanvasStore(initialBoard: BoardDocument, initialSnapshot?: BoardSnapshot): CanvasStore {
  const doc = { board: cloneBoard(initialBoard) }
  const normalizedSnapshot = structuredClone(initialSnapshot || emptySnapshot(initialBoard))
  normalizedSnapshot.timelineDependencies ||= []
  normalizedSnapshot.bpmnDefinitions ||= []
  normalizedSnapshot.taskDeliverables ||= []
  const data = { snapshot: normalizedSnapshot }
  const $tool = atom<ToolName>('select')
  const $camera = atom<Camera>({ ...DEFAULT_CAMERA, ...initialBoard.camera })
  const $cameraProjection = atom<CameraProjection>(cameraProjection($camera.get()))
  const $cameraRevision = atom(0)
  const $selection = atom<SelectionState>({ nodes: new Set(), edges: new Set() })
  const $nodeEditPreviews = atom<Record<ID, Partial<CanvasNode>>>({})
  const $revision = atom(0)
  const $boardLoadRevision = atom(0)
  const $dataRevision = atom(0)
  const $boardName = atom(initialBoard.name)
  const $style = atom({ fill: '#0f2740', fontSize: 16 })
  const $nodeColourDefaults = atom<NodeColourDefaults>({})
  const $status = atom('')
  const $labelEditRequest = atom<ID | null>(null)
  const $treeFolds = atom<{ boardId: ID; folds: TreeFolds }>({ boardId: '', folds: {} })
  const treeFolds = (): TreeFolds => {
    const current = $treeFolds.get()
    if (current.boardId === doc.board.id) return current.folds
    const folds = readTreeFolds(doc.board.id)
    $treeFolds.set({ boardId: doc.board.id, folds })
    return folds
  }
  const saveTreeFolds = (folds: TreeFolds) => {
    $treeFolds.set({ boardId: doc.board.id, folds })
    writeTreeFolds(doc.board.id, folds)
  }
  const $activeLayer = atom(canvasDefaultLayerIndex(doc.board))
  const storedFloorSpacing = Number(localStorage.getItem('costruct-floor-spacing'))
  const storedLayerFade = Number(localStorage.getItem('costruct-layer-fade'))
  const $floorSpacing = atom(Number.isFinite(storedFloorSpacing) && storedFloorSpacing >= 28 && storedFloorSpacing <= 240 ? storedFloorSpacing : 92)
  const $layerFade = atom(Number.isFinite(storedLayerFade) && storedLayerFade >= 0 && storedLayerFade <= 0.5 ? storedLayerFade : 0.16)
  const $timelineTaskSelection = atom<ID | null>(null)
  const $timelineTaskSelections = atom<Set<ID>>(new Set())
  const $timelineTaskSelectionNodeId = atom<ID | null>(null)
  const $dependencyEditTarget = atom<ID | null>(null)
  const dependencyVisibilityKey = `costruct-show-dependencies:${initialBoard.id}`
  const dependencyTargetKey = `costruct-dependency-visibility:${initialBoard.id}`
  let initialDependencyVisibility: TimelineDependencyVisibility | null = null
  try {
    const stored = JSON.parse(sessionStorage.getItem(dependencyTargetKey) || 'null') as TimelineDependencyVisibility | null
    if (stored?.kind === 'selection'
      || (stored?.kind === 'timeline' && stored.timelineNodeId && stored.timelineId)
      || (stored?.kind === 'activity' && stored.timelineNodeId && stored.timelineId && stored.timelineTaskId)) initialDependencyVisibility = stored
  } catch { /* Ignore malformed board-session state. */ }
  if (!initialDependencyVisibility && sessionStorage.getItem(dependencyVisibilityKey) === 'true') initialDependencyVisibility = { kind: 'selection' }
  const $dependencyVisibility = atom<TimelineDependencyVisibility | null>(initialDependencyVisibility)
  const $showDependencies = atom(Boolean(initialDependencyVisibility))
  const $dbmlRelationshipsVisible = atom(false)
  const $dbmlDiffStatuses = atom<Record<ID, 'added' | 'changed'>>({})
  const $dbmlContractStatuses = atom<Record<ID, 'source' | 'enforced' | 'independent' | 'drift'>>({})
  let preserveHistory = 0
  const history: HistoryEntry[] = []
  const future: HistoryEntry[] = []
  let lastSnapshotAt = 0
  let cameraFrame = 0
  let pendingCameraHistory: BoardHistoryEntry | null = null
  let cameraTransient = false
  let pendingNodeMoveHistory: BoardHistoryEntry | null = null
  let pendingNodeMoveHistoryToken = 0

  const applyCanvasPatches = (plan: Pick<PoolCreationPlan, 'nodes' | 'edges'>) => {
    for (const [collection, patches] of [[doc.board.nodes, plan.nodes], [doc.board.edges, plan.edges]] as const) {
      for (const [id, patch] of Object.entries(patches)) {
        const target = collection[id]
        if (target) { Object.assign(target, patch); target.revision += 1 }
      }
    }
  }

  const boardHistorySnapshot = (): BoardHistoryEntry => ({
    kind: 'board',
    board: cloneBoard(doc.board),
    selection: {
      nodes: [...$selection.get().nodes],
      edges: [...$selection.get().edges],
    },
  })

  const timelineHistorySelection = (): TimelineHistorySelection => ({
    primary: $timelineTaskSelection.get(),
    ids: [...$timelineTaskSelections.get()],
  })

  const collectionPatch = <T extends { id: ID }>(before: T[], after: T[]) => {
    const beforeById = new Map(before.map((item) => [item.id, item]))
    const afterById = new Map(after.map((item) => [item.id, item]))
    const beforePatch: Record<ID, T | null> = {}
    const afterPatch: Record<ID, T | null> = {}
    for (const id of new Set([...beforeById.keys(), ...afterById.keys()])) {
      const previous = beforeById.get(id)
      const next = afterById.get(id)
      if (JSON.stringify(previous) === JSON.stringify(next)) continue
      beforePatch[id] = previous ? structuredClone(previous) : null
      afterPatch[id] = next ? structuredClone(next) : null
    }
    return { before: beforePatch, after: afterPatch }
  }

  const dataHistoryPatch = (before: BoardSnapshot, after: BoardSnapshot): { before: DataHistoryPatch; after: DataHistoryPatch } => {
    const timelines = collectionPatch(before.timelines, after.timelines)
    const lanes = collectionPatch(before.lanes, after.lanes)
    const timelineTasks = collectionPatch(before.timelineTasks, after.timelineTasks)
    const timelineDependencies = collectionPatch(before.timelineDependencies || [], after.timelineDependencies || [])
    const tasks = collectionPatch(before.tasks, after.tasks)
    const persistentTaskIds = new Set(before.tasks.map((item) => item.id).filter((id) => after.tasks.some((item) => item.id === id)))
    for (const id of new Set([...Object.keys(tasks.before), ...Object.keys(tasks.after)])) {
      // Scheduling/unscheduling never owns the underlying project task. Only
      // field edits to tasks that exist on both sides belong in this entry.
      if (persistentTaskIds.has(id)) continue
      delete tasks.before[id]
      delete tasks.after[id]
    }
    const assignments = collectionPatch(before.assignments, after.assignments)
    return {
      before: {
        timelines: timelines.before,
        lanes: lanes.before,
        timelineTasks: timelineTasks.before,
        timelineDependencies: timelineDependencies.before,
        tasks: tasks.before,
        assignments: assignments.before,
      },
      after: {
        timelines: timelines.after,
        lanes: lanes.after,
        timelineTasks: timelineTasks.after,
        timelineDependencies: timelineDependencies.after,
        tasks: tasks.after,
        assignments: assignments.after,
      },
    }
  }

  const timelineHistorySnapshot = (snapshot: BoardSnapshot, timelineIds: ID[]): BoardSnapshot => {
    const ids = new Set(timelineIds)
    const timelineTasks = snapshot.timelineTasks.filter((item) => ids.has(item.timeline_id))
    const taskIds = new Set(timelineTasks.map((item) => item.task_id))
    return {
      ...snapshot,
      timelines: snapshot.timelines.filter((item) => ids.has(item.id)),
      lanes: snapshot.lanes.filter((item) => ids.has(item.timeline_id)),
      timelineTasks,
      timelineDependencies: (snapshot.timelineDependencies || []).filter((item) => ids.has(item.timeline_id)),
      tasks: snapshot.tasks.filter((item) => taskIds.has(item.id)),
      assignments: snapshot.assignments.filter((item) => taskIds.has(item.task_id)),
    }
  }

  const patchIsEmpty = (patch: DataHistoryPatch) => Object.values(patch).every((collection) => Object.keys(collection).length === 0)

  const applyCollectionPatch = <T extends { id: ID }>(items: T[], patch: Record<ID, T | null>): T[] => {
    const patchedIds = new Set(Object.keys(patch))
    const result = items
      .filter((item) => !patchedIds.has(item.id) || patch[item.id] !== null)
      .map((item) => patchedIds.has(item.id) ? structuredClone(patch[item.id]!) : item)
    const existingIds = new Set(items.map((item) => item.id))
    for (const [id, item] of Object.entries(patch)) {
      if (item && !existingIds.has(id)) result.push(structuredClone(item))
    }
    return result
  }

  const restoreData = (patch: DataHistoryPatch, selection: TimelineHistorySelection, taskReferences: BoardSnapshot['tasks']) => {
    data.snapshot.timelines = applyCollectionPatch(data.snapshot.timelines, patch.timelines)
    data.snapshot.lanes = applyCollectionPatch(data.snapshot.lanes, patch.lanes)
    data.snapshot.timelineTasks = applyCollectionPatch(data.snapshot.timelineTasks, patch.timelineTasks)
    data.snapshot.timelineDependencies = applyCollectionPatch(data.snapshot.timelineDependencies || [], patch.timelineDependencies)
    data.snapshot.tasks = applyCollectionPatch(data.snapshot.tasks, patch.tasks)
    // Unscheduling can remove task details from the board snapshot. Restore
    // missing references for resurrected rows without replacing current tasks.
    const neededTaskIds = new Set(data.snapshot.timelineTasks.map((item) => item.task_id))
    const existingTaskIds = new Set(data.snapshot.tasks.map((item) => item.id))
    for (const task of taskReferences) {
      if (neededTaskIds.has(task.id) && !existingTaskIds.has(task.id)) {
        data.snapshot.tasks.push(structuredClone(task))
        existingTaskIds.add(task.id)
      }
    }
    data.snapshot.assignments = applyCollectionPatch(data.snapshot.assignments, patch.assignments)
    $timelineTaskSelection.set(selection.primary)
    $timelineTaskSelections.set(new Set(selection.ids))
    $dataRevision.set($dataRevision.get() + 1)
  }

  const restore = (entry: HistoryEntry) => {
    if (entry.kind === 'board') {
      const activeLayerId = doc.board.layers[$activeLayer.get()]?.id
      doc.board = cloneBoard(entry.board)
      $boardName.set(doc.board.name)
      $camera.set({ ...doc.board.camera })
      $cameraProjection.set(cameraProjection(doc.board.camera))
      pendingCameraHistory = null
      const matchingLayer = activeLayerId ? doc.board.layers.findIndex((layer) => layer.id === activeLayerId) : -1
      const currentLayer = matchingLayer >= 0 ? matchingLayer : validLayerIndex(doc.board, $activeLayer.get())
      const restoredLayer = layerIsHidden(doc.board, currentLayer) ? canvasDefaultLayerIndex(doc.board) : currentLayer
      $activeLayer.set(restoredLayer)
      $selection.set({
        nodes: new Set(entry.selection.nodes.filter((id) => doc.board.nodes[id]?.layer_index === restoredLayer)),
        edges: new Set(entry.selection.edges.filter((id) => {
          const edge = doc.board.edges[id]
          return Boolean(edge && canvasEdgeLayer(doc.board, edge) === restoredLayer)
        })),
      })
      $revision.set($revision.get() + 1)
      return
    }
    if (entry.kind === 'data') restoreData(entry.before, entry.beforeSelection, entry.taskReferences)
  }

  const commit = (previous: BoardHistoryEntry, coalesce = false, sharePendingNodeMove = false) => {
    const now = performance.now()
    if (!sharePendingNodeMove && (!coalesce || now - lastSnapshotAt > 350 || history.length === 0)) {
      history.push(previous)
      if (history.length > 60) history.shift()
      lastSnapshotAt = now
    }
    if (!sharePendingNodeMove) {
      pendingNodeMoveHistory = null
      pendingNodeMoveHistoryToken += 1
    }
    // Any new mutation starts a new branch, including a pointer-frequency
    // update that was coalesced into the current history entry.
    future.length = 0
    // Presentation-only camera changes (for example the maximised timeline
    // workspace) must never leak into the persisted board document when an
    // unrelated node edit or scroll commits while that presentation is active.
    if (!cameraTransient) doc.board.camera = { ...$camera.get() }
    $revision.set($revision.get() + 1)
  }

  const updateCamera = (patch: Partial<Camera>, record = false, fromTransition = false) => {
    const current = $camera.get()
    const next = { ...current, ...patch }
    next.zoom = Math.min(MAX_CAMERA_ZOOM, Math.max(MIN_CAMERA_ZOOM, next.zoom))
    next.pitch = Math.min(Math.PI / 2, Math.max(Math.PI / 5, next.pitch))
    if (Object.keys(next).every((key) => next[key as keyof Camera] === current[key as keyof Camera])) return
    if (cameraFrame && !fromTransition) {
      cancelAnimationFrame(cameraFrame)
      cameraFrame = 0
    }
    if (record && !pendingCameraHistory) pendingCameraHistory = boardHistorySnapshot()
    $camera.set(next)
    const projection = cameraProjection(next)
    const previousProjection = $cameraProjection.get()
    if (Object.keys(projection).some((key) => projection[key as keyof CameraProjection] !== previousProjection[key as keyof CameraProjection])) {
      $cameraProjection.set(projection)
    }
  }

  const commitCamera = (record = false) => {
    if (cameraTransient) {
      pendingCameraHistory = null
      return
    }
    const current = $camera.get()
    const changed = Object.keys(current).some((key) => current[key as keyof Camera] !== doc.board.camera[key as keyof Camera])
    if (!changed) {
      pendingCameraHistory = null
      return
    }
    const previous = record ? pendingCameraHistory || boardHistorySnapshot() : pendingCameraHistory
    pendingCameraHistory = null
    if (previous) {
      const now = performance.now()
      if (now - lastSnapshotAt > 350 || history.length === 0) {
        history.push(previous)
        if (history.length > 60) history.shift()
        lastSnapshotAt = now
      }
      future.length = 0
    }
    doc.board.camera = { ...current }
    $cameraRevision.set($cameraRevision.get() + 1)
  }

  const fitVisualGroup = (group: CanvasNode, members: CanvasNode[]) => {
    const padding = 26
    const memberBounds = members.map((node) => ({ node, size: nodeVisualSize(node, data.snapshot, doc.board) }))
    group.x = Math.min(...members.map((node) => node.x)) - padding
    group.y = Math.min(...members.map((node) => node.y)) - padding
    group.width = Math.max(...memberBounds.map(({ node, size }) => node.x + size.width)) + padding - group.x
    group.height = Math.max(...memberBounds.map(({ node, size }) => node.y + size.height)) + padding - group.y
    group.revision += 1
  }

  const removeHierarchyEdgesForChild = (childId: ID, exceptEdgeId?: ID) => {
    const removed: ID[] = []
    for (const edge of Object.values(doc.board.edges)) {
      if (edge.id === exceptEdgeId || !isHierarchyEdge(edge) || edge.target_node_id !== childId) continue
      delete doc.board.edges[edge.id]
      removed.push(edge.id)
    }
    if (removed.length) doc.board.order = doc.board.order.filter((id) => !removed.includes(id))
    return removed
  }

  const redundantHierarchyEdgeIds = () => Object.values(doc.board.edges)
    .filter((edge) => isHierarchyEdge(edge)
      && Boolean(edge.source_node_id)
      && Boolean(edge.target_node_id)
      && doc.board.nodes[edge.target_node_id!]?.parent_node_id === edge.source_node_id)
    .map((edge) => edge.id)

  const purgeRedundantHierarchyEdges = () => {
    const removed = redundantHierarchyEdgeIds()
    if (!removed.length) return removed
    const removedIds = new Set(removed)
    removed.forEach((id) => delete doc.board.edges[id])
    doc.board.order = doc.board.order.filter((id) => !removedIds.has(id))
    return removed
  }

  const raiseDetachedNodes = (nodes: CanvasNode[]) => {
    const detachedIds = new Set(nodes.map((node) => node.id))
    const frontByLayer = new Map<number, number>()
    for (const node of nodes) {
      const front = frontByLayer.get(node.layer_index) ?? Math.max(0, ...Object.values(doc.board.nodes)
        .filter((peer) => peer.layer_index === node.layer_index && !peer.parent_node_id && !detachedIds.has(peer.id))
        .map((peer) => Number(peer.lift) || 0))
      node.lift = front + 1
      frontByLayer.set(node.layer_index, node.lift)
    }
  }

  const expandHierarchyAncestors = (startingParentId: ID) => {
    const seen = new Set<ID>()
    let parentId: ID | null = startingParentId
    while (parentId && !seen.has(parentId)) {
      seen.add(parentId)
      const parent: CanvasNode | undefined = doc.board.nodes[parentId]
      if (!parent) break
      const children = Object.values(doc.board.nodes).filter((node) => node.parent_node_id === parent.id && !isVisualGroup(parent))
      if (children.length) {
        const padding = 24
        const header = 34
        const bounds = children.map((node) => ({ node, size: nodeVisualSize(node, data.snapshot, doc.board) }))
        const nextX = Math.min(parent.x, ...bounds.map(({ node }) => node.x - padding))
        const nextY = Math.min(parent.y, ...bounds.map(({ node }) => node.y - header - padding))
        const right = Math.max(parent.x + parent.width, ...bounds.map(({ node, size }) => node.x + size.width + padding))
        const bottom = Math.max(parent.y + parent.height, ...bounds.map(({ node, size }) => node.y + size.height + padding))
        const nextWidth = right - nextX
        const nextHeight = bottom - nextY
        if (nextX !== parent.x || nextY !== parent.y || nextWidth !== parent.width || nextHeight !== parent.height) {
          parent.x = nextX
          parent.y = nextY
          parent.width = nextWidth
          parent.height = nextHeight
          parent.revision += 1
        }
      }
      parentId = parent.parent_node_id
    }
  }

  const clearLayerInteractionSelection = () => {
    $selection.set({ nodes: new Set(), edges: new Set() })
    $timelineTaskSelections.set(new Set())
    $timelineTaskSelection.set(null)
    $timelineTaskSelectionNodeId.set(null)
  }

  const actions: CanvasActions = {
    loadBoard(board, options) {
      if (cameraFrame) cancelAnimationFrame(cameraFrame)
      pendingCameraHistory = null
      pendingNodeMoveHistory = null
      pendingNodeMoveHistoryToken += 1
      const currentSelection = $selection.get()
      const activeLayerId = doc.board.layers[$activeLayer.get()]?.id
      doc.board = cloneBoard(board)
      purgeRedundantHierarchyEdges()
      $boardName.set(board.name)
      $camera.set({ ...DEFAULT_CAMERA, ...board.camera })
      $cameraProjection.set(cameraProjection($camera.get()))
      const matchingLayer = activeLayerId ? doc.board.layers.findIndex((layer) => layer.id === activeLayerId) : -1
      const activeLayer = matchingLayer >= 0 && !layerIsHidden(doc.board, matchingLayer)
        ? matchingLayer
        : canvasDefaultLayerIndex(doc.board)
      $selection.set(options?.preserveSelection ? {
        nodes: new Set([...currentSelection.nodes].filter((id) => doc.board.nodes[id]?.layer_index === activeLayer)),
        edges: new Set([...currentSelection.edges].filter((id) => {
          const edge = doc.board.edges[id]
          return Boolean(edge && canvasEdgeLayer(doc.board, edge) === activeLayer)
        })),
      } : { nodes: new Set(), edges: new Set() })
      $activeLayer.set(activeLayer)
      $timelineTaskSelection.set(null)
      $timelineTaskSelections.set(new Set())
      $timelineTaskSelectionNodeId.set(null)
      $dependencyEditTarget.set(null)
      if (!preserveHistory) { history.length = 0; future.length = 0 }
      $revision.set($revision.get() + 1)
      $boardLoadRevision.set($boardLoadRevision.get() + 1)
    },
    loadSnapshot(nextSnapshot) {
      data.snapshot = structuredClone(nextSnapshot)
      data.snapshot.timelineDependencies ||= []
      $dataRevision.set($dataRevision.get() + 1)
    },
    reconcileBpmnNodeIdentities(nodes) {
      const entries=[...history,...future,...(pendingCameraHistory?[pendingCameraHistory]:[]),...(pendingNodeMoveHistory?[pendingNodeMoveHistory]:[])]
      for(const node of nodes)for(const entry of entries){
        if(entry.kind!=='board'||entry.board.id!==doc.board.id)continue
        const saved=entry.board.nodes[node.id]
        if(!saved)continue
        saved.model_object_id=node.model_object_id
        for(const key of ['bpmn_semantic_key','bpmn_process_container_id','bpmn_profile'])if(key in node.payload)saved.payload[key]=structuredClone(node.payload[key])
      }
    },
    reconcileCanonicalNodes(nodes, boardRevision) {
      let changed = false
      for (const node of nodes) {
        if (!doc.board.nodes[node.id]) continue
        const canonical = structuredClone(node)
        if (JSON.stringify(doc.board.nodes[node.id]) === JSON.stringify(canonical)) continue
        doc.board.nodes[node.id] = canonical
        changed = true
      }
      doc.board.revision = boardRevision
      if (changed) $revision.set($revision.get() + 1)
    },
    reconcileCanonicalEdges(edges, boardRevision) {
      let changed = false
      for (const edge of edges) {
        if (!doc.board.edges[edge.id]) continue
        const canonical = structuredClone(edge)
        if (JSON.stringify(doc.board.edges[edge.id]) === JSON.stringify(canonical)) continue
        doc.board.edges[edge.id] = canonical
        changed = true
      }
      doc.board.revision = boardRevision
      if (changed) $revision.set($revision.get() + 1)
    },
    updateTask(id, patch) {
      const task = data.snapshot.tasks.find((item) => item.id === id)
      if (!task) return
      Object.assign(task, patch)
      $dataRevision.set($dataRevision.get() + 1)
    },
    updateTimelineTask(id, patch) {
      const item = data.snapshot.timelineTasks.find((candidate) => candidate.id === id)
      if (!item) return
      Object.assign(item, patch)
      $dataRevision.set($dataRevision.get() + 1)
    },
    updateLane(id, patch) {
      const lane = data.snapshot.lanes.find((item) => item.id === id)
      if (!lane) return
      Object.assign(lane, patch)
      $dataRevision.set($dataRevision.get() + 1)
    },
    updateTimeline(id, patch) {
      const timeline = data.snapshot.timelines.find((item) => item.id === id)
      if (!timeline) return
      Object.assign(timeline, patch)
      $dataRevision.set($dataRevision.get() + 1)
    },
    addAssignment(assignment) {
      data.snapshot.assignments.push(assignment)
      $dataRevision.set($dataRevision.get() + 1)
    },
    removeAssignment(id) {
      const index = data.snapshot.assignments.findIndex((assignment) => assignment.id === id)
      if (index < 0) return
      data.snapshot.assignments.splice(index, 1)
      $dataRevision.set($dataRevision.get() + 1)
    },
    setTool(tool) {
      $tool.set(tool)
      $status.set(tool === 'hand' ? 'Drag to pan' : '')
    },
    updateCamera,
    commitCamera,
    setCameraTransient(transient) {
      cameraTransient = transient
      if (transient) pendingCameraHistory = null
    },
    setCamera(patch, record = false) {
      updateCamera(patch, record)
      commitCamera(record)
    },
    transitionCamera(patch, duration = 420) {
      if (cameraFrame) cancelAnimationFrame(cameraFrame)
      const from = { ...$camera.get() }
      const target = { ...from, ...patch }
      const started = performance.now()
      const step = (now: number) => {
        const raw = Math.min(1, (now - started) / duration)
        const eased = 1 - Math.pow(1 - raw, 3)
        const next = Object.fromEntries(Object.keys(patch).map((key) => {
          const name = key as keyof Camera
          return [name, from[name] + (target[name] - from[name]) * eased]
        })) as Partial<Camera>
        updateCamera(next, true, true)
        if (raw < 1) cameraFrame = requestAnimationFrame(step)
        else {
          cameraFrame = 0
          commitCamera(true)
        }
      }
      cameraFrame = requestAnimationFrame(step)
    },
    setSelection(nodes, edges = []) {
      $selection.set({ nodes: new Set(nodes), edges: new Set(edges) })
    },
    clearSelection() {
      if ($selection.get().nodes.size || $selection.get().edges.size) {
        $selection.set({ nodes: new Set(), edges: new Set() })
      }
    },
    setTimelineTaskSelection(ids, primaryId, timelineNodeId) {
      const next = new Set(ids)
      const primary = primaryId !== undefined
        ? primaryId
        : ($timelineTaskSelection.get() && next.has($timelineTaskSelection.get()!) ? $timelineTaskSelection.get() : [...next].at(-1) || null)
      const current = $timelineTaskSelections.get()
      const nextPrimary = primary && next.has(primary) ? primary : [...next].at(-1) || null
      const nextNodeId = next.size ? (timelineNodeId === undefined ? $timelineTaskSelectionNodeId.get() : timelineNodeId) : null
      if (current.size === next.size && [...next].every((id) => current.has(id)) && $timelineTaskSelection.get() === nextPrimary && $timelineTaskSelectionNodeId.get() === nextNodeId) return
      $timelineTaskSelections.set(next)
      $timelineTaskSelection.set(nextPrimary)
      $timelineTaskSelectionNodeId.set(nextNodeId)
    },
    toggleTimelineTaskSelection(id) {
      const next = new Set($timelineTaskSelections.get())
      if (next.has(id)) next.delete(id)
      else next.add(id)
      actions.setTimelineTaskSelection(next, next.has(id) ? id : undefined)
    },
    setDependencyVisibility(target) {
      $dependencyVisibility.set(target)
      $showDependencies.set(Boolean(target))
      sessionStorage.setItem(dependencyVisibilityKey, String(Boolean(target)))
      if (target) sessionStorage.setItem(dependencyTargetKey, JSON.stringify(target))
      else sessionStorage.removeItem(dependencyTargetKey)
    },
    setActiveLayer(index) {
      const next = validLayerIndex(doc.board, index)
      const changed = next !== $activeLayer.get()
      if (layerIsHidden(doc.board, next)) {
        const previous = boardHistorySnapshot()
        materializeLayers(doc.board)[next].hidden = false
        commit(previous)
      }
      if (changed) clearLayerInteractionSelection()
      $activeLayer.set(next)
    },
    setDefaultLayer(index) {
      const next = validLayerIndex(doc.board, index)
      const layers = materializeLayers(doc.board)
      if (layers[next]?.isDefault === true && layers.every((layer, candidate) => candidate === next || layer.isDefault !== true)) return
      const previous = boardHistorySnapshot()
      layers.forEach((layer, candidate) => {
        if (candidate === next) layer.isDefault = true
        else delete layer.isDefault
      })
      commit(previous)
    },
    addLayer(name) {
      const previous = boardHistorySnapshot()
      const layers = materializeLayers(doc.board)
      const index = layers.length
      layers.push({ id: crypto.randomUUID(), name: name?.trim() || layerName(index) })
      commit(previous)
      clearLayerInteractionSelection()
      $activeLayer.set(index)
      return index
    },
    renameLayer(index, name) {
      const nextName = name.trim()
      const existing = doc.board.layers[index]
      if (!nextName || existing?.name === nextName || index < 0 || index >= layerCount(doc.board)) return
      const previous = boardHistorySnapshot()
      const layer = materializeLayers(doc.board)[index]
      layer.name = nextName
      commit(previous)
    },
    setLayerColor(index, color) {
      const existing = doc.board.layers[index]
      if (existing?.color === color || index < 0 || index >= layerCount(doc.board)) return
      const previous = boardHistorySnapshot()
      const layer = materializeLayers(doc.board)[index]
      layer.color = color
      commit(previous)
    },
    setLayerHidden(index, hidden) {
      if (index < 0 || index >= layerCount(doc.board) || layerIsHidden(doc.board, index) === hidden) return
      const previous = boardHistorySnapshot()
      const layers = materializeLayers(doc.board)
      const layer = layers[index]
      if (hidden) layer.hidden = true
      else delete layer.hidden
      const selection = $selection.get()
      if (hidden) {
        const visibleNodes = [...selection.nodes].filter((id) => doc.board.nodes[id]?.layer_index !== index)
        const visibleEdges = [...selection.edges].filter((id) => {
          const edge = doc.board.edges[id]
          return Boolean(edge && !isCanvasEdgeHidden(doc.board, edge))
        })
        if (visibleNodes.length !== selection.nodes.size || visibleEdges.length !== selection.edges.size) {
          $selection.set({ nodes: new Set(visibleNodes), edges: new Set(visibleEdges) })
        }
        if ($activeLayer.get() === index) {
          const next = layers.findIndex((candidate) => !candidate.hidden)
          if (next >= 0) {
            clearLayerInteractionSelection()
            $activeLayer.set(next)
          }
        }
      }
      commit(previous)
    },
    toggleLayerHidden(index) {
      actions.setLayerHidden(index, !layerIsHidden(doc.board, index))
    },
    soloLayer(index) {
      if (index < 0 || index >= layerCount(doc.board) || layerCount(doc.board) < 2) return
      const alreadySoloed = Array.from({ length: layerCount(doc.board) }, (_, candidate) => candidate)
        .every((candidate) => candidate === index ? !layerIsHidden(doc.board, candidate) : layerIsHidden(doc.board, candidate))
      const previous = boardHistorySnapshot()
      const layers = materializeLayers(doc.board)
      layers.forEach((layer, candidate) => {
        if (!alreadySoloed && candidate !== index) layer.hidden = true
        else delete layer.hidden
      })
      const selection = $selection.get()
      if (!alreadySoloed) {
        $selection.set({
          nodes: new Set([...selection.nodes].filter((id) => doc.board.nodes[id]?.layer_index === index)),
          edges: new Set([...selection.edges].filter((id) => {
            const edge = doc.board.edges[id]
            return Boolean(edge && canvasEdgeLayer(doc.board, edge) === index)
          })),
        })
      }
      $activeLayer.set(index)
      clearLayerInteractionSelection()
      commit(previous)
    },
    deleteLayer(index, mode = 'drop') {
      if (layerCount(doc.board) <= 1 || index < 0 || index >= layerCount(doc.board)) return
      const previous = boardHistorySnapshot()
      const layers = materializeLayers(doc.board)
      const deletedDefault = layers[index]?.isDefault === true
      if (mode === 'purge') {
        const deletedNodeIds = new Set(Object.values(doc.board.nodes).filter((node) => node.layer_index === index).map((node) => node.id))
        const descendants = [...deletedNodeIds]
        while (descendants.length) {
          const parentId = descendants.shift()!
          for (const child of Object.values(doc.board.nodes)) {
            if (child.parent_node_id !== parentId || deletedNodeIds.has(child.id)) continue
            deletedNodeIds.add(child.id)
            descendants.push(child.id)
          }
        }
        const deletedEdgeIds = new Set(Object.values(doc.board.edges)
          .filter((edge) => (edge.source_node_id && deletedNodeIds.has(edge.source_node_id))
            || (edge.target_node_id && deletedNodeIds.has(edge.target_node_id))
            || canvasEdgeLayer(doc.board, edge) === index)
          .map((edge) => edge.id))
        deletedNodeIds.forEach((id) => delete doc.board.nodes[id])
        deletedEdgeIds.forEach((id) => delete doc.board.edges[id])
        doc.board.order = doc.board.order.filter((id) => !deletedNodeIds.has(id) && !deletedEdgeIds.has(id))
      }
      layers.splice(index, 1)
      if (deletedDefault) {
        layers.forEach((layer) => delete layer.isDefault)
        layers[Math.max(0, index - 1)].isDefault = true
      }
      for (const node of Object.values(doc.board.nodes)) {
        if (node.layer_index === index) node.layer_index = Math.max(0, index - 1)
        else if (node.layer_index > index) node.layer_index -= 1
        else continue
        node.revision += 1
      }
      for (const edge of Object.values(doc.board.edges)) {
        const key = explicitEdgeLayerKey(edge)
        if (!key) continue
        const currentLayer = Math.max(0, Math.floor(Number(edge.style[key]) || 0))
        const nextLayer = currentLayer === index ? Math.max(0, index - 1) : currentLayer > index ? currentLayer - 1 : currentLayer
        if (nextLayer === currentLayer) continue
        edge.style = { ...edge.style, [key]: nextLayer }
        edge.revision += 1
      }
      const nextActive = $activeLayer.get() === index
        ? Math.max(0, index - 1)
        : $activeLayer.get() > index ? $activeLayer.get() - 1 : $activeLayer.get()
      $activeLayer.set(Math.min(nextActive, layers.length - 1))
      clearLayerInteractionSelection()
      commit(previous)
    },
    assignSelectionToLayer(index) {
      const target = validLayerIndex(doc.board, index)
      const selected = [...$selection.get().nodes].filter((id) => Boolean(doc.board.nodes[id]))
      const selectedEdges = [...$selection.get().edges].map((id) => doc.board.edges[id]).filter((edge): edge is CanvasEdge => Boolean(edge))
      if (!selected.length && !selectedEdges.length) return
      const movingIds = new Set(selected)
      const queue = [...selected]
      while (queue.length) {
        const parentId = queue.shift()!
        for (const child of Object.values(doc.board.nodes)) {
          if (child.parent_node_id !== parentId || movingIds.has(child.id)) continue
          movingIds.add(child.id)
          queue.push(child.id)
        }
      }
      if ([...movingIds].every((id) => doc.board.nodes[id].layer_index === target)
        && selectedEdges.every((edge) => canvasEdgeLayer(doc.board, edge) === target)) return
      const previous = boardHistorySnapshot()
      movingIds.forEach((id) => {
        doc.board.nodes[id].layer_index = target
        doc.board.nodes[id].revision += 1
      })
      selectedEdges.forEach((edge) => {
        const key = edge.source_node_id || edge.target_node_id ? 'layerOverride' : 'layerIndex'
        edge.style = { ...edge.style, [key]: target }
        edge.revision += 1
      })
      if (layerIsHidden(doc.board, target)) delete materializeLayers(doc.board)[target].hidden
      $activeLayer.set(target)
      clearLayerInteractionSelection()
      commit(previous)
    },
    reorderLayer(fromIndex, toIndex) {
      const count = layerCount(doc.board)
      const from = Math.floor(Number(fromIndex))
      const to = Math.floor(Number(toIndex))
      if (!Number.isFinite(from) || !Number.isFinite(to) || from < 0 || to < 0 || from >= count || to >= count || from === to) return
      const previous = boardHistorySnapshot()
      const layers = materializeLayers(doc.board)
      const [movedLayer] = layers.splice(from, 1)
      layers.splice(to, 0, movedLayer)
      for (const node of Object.values(doc.board.nodes)) {
        const nextLayer = reorderedLayerIndex(node.layer_index, from, to)
        if (nextLayer === node.layer_index) continue
        node.layer_index = nextLayer
        node.revision += 1
      }
      for (const edge of Object.values(doc.board.edges)) {
        const key = explicitEdgeLayerKey(edge)
        if (!key) continue
        const currentLayer = Math.max(0, Math.floor(Number(edge.style[key]) || 0))
        const nextLayer = reorderedLayerIndex(currentLayer, from, to)
        if (nextLayer === currentLayer) continue
        edge.style = { ...edge.style, [key]: nextLayer }
        edge.revision += 1
      }
      $activeLayer.set(reorderedLayerIndex($activeLayer.get(), from, to))
      commit(previous)
    },
    setFloorSpacing(value) {
      const next = Math.max(28, Math.min(240, Number(value) || 92))
      $floorSpacing.set(next)
      localStorage.setItem('costruct-floor-spacing', String(next))
    },
    setLayerFade(value) {
      const next = Math.max(0, Math.min(0.5, Number(value) || 0))
      $layerFade.set(next)
      localStorage.setItem('costruct-layer-fade', String(next))
    },
    createNode(node, coalesce = false) {
      const previous = boardHistorySnapshot()
      const parent = node.parent_node_id ? doc.board.nodes[node.parent_node_id] : undefined
      if (isBpmnNode(node) && !isBpmnStructuralNode(node) && node.node_type !== 'bpmnBoundaryEvent' && parent?.node_type === 'bpmnLane') {
        node.x = Math.max(node.x, parent.x + BPMN_LANE_CONTENT_LEFT_INSET + node.x - bpmnContentBounds(node).x)
      }
      doc.board.nodes[node.id] = node
      doc.board.order.push(node.id)
      $selection.set({ nodes: new Set([node.id]), edges: new Set() })
      commit(previous, coalesce)
    },
    createBadge(parentId, label = 'BADGE') {
      const parent = doc.board.nodes[parentId]
      if (!parent || parent.locked || parent.hidden || isCanvasBadge(parent) || isVisualGroup(parent)) return null
      const previous = boardHistorySnapshot()
      const existingBadges = Object.values(doc.board.nodes)
        .filter((node) => node.parent_node_id === parent.id && canvasBadgeMetadata(node)?.anchor === 'bottom-left')
        .sort((first, second) => first.sort_order - second.sort_order)
      existingBadges.forEach((existingBadge, index) => {
        const position = canvasBadgePosition(parent, index, existingBadge.width, existingBadge.height)
        if (existingBadge.x === position.x && existingBadge.y === position.y) return
        existingBadge.x = position.x
        existingBadge.y = position.y
        existingBadge.revision += 1
      })
      const badge = createCanvasBadgeNode(parent, doc.board.order.length, label, existingBadges)
      doc.board.nodes[badge.id] = badge
      doc.board.order.push(badge.id)
      $selection.set({ nodes: new Set([badge.id]), edges: new Set() })
      $status.set(`Added badge to ${parent.label.text || 'item'}.`)
      commit(previous)
      return badge.id
    },
    createPoolFromLanes(plan) {
      const previous = boardHistorySnapshot()
      applyCanvasPatches(plan)
      doc.board.nodes[plan.pool.id] = plan.pool
      doc.board.order.push(plan.pool.id)
      $selection.set({ nodes: new Set([plan.pool.id]), edges: new Set() })
      commit(previous)
      return plan.pool.id
    },
    commitSpacePlan(plan) {
      if (!Object.keys(plan.nodes).length && !Object.keys(plan.edges).length) return
      const previous = boardHistorySnapshot()
      applyCanvasPatches(plan)
      commit(previous)
    },
    createNodeWithUpdates(node, updates) {
      const previous = boardHistorySnapshot()
      for (const update of updates) {
        const target = doc.board.nodes[update.id]
        if (!target) continue
        Object.assign(target, update.patch)
        target.revision += 1
      }
      doc.board.nodes[node.id] = node
      if (!doc.board.order.includes(node.id)) doc.board.order.push(node.id)
      $selection.set({ nodes: new Set([node.id]), edges: new Set() })
      commit(previous)
    },
    createNodes(nodes, selectedId) {
      if (!nodes.length) return
      const previous = boardHistorySnapshot()
      for (const node of nodes) {
        doc.board.nodes[node.id] = node
        if (!doc.board.order.includes(node.id)) doc.board.order.push(node.id)
      }
      const selectionId = selectedId && doc.board.nodes[selectedId] ? selectedId : nodes.at(-1)!.id
      $selection.set({ nodes: new Set([selectionId]), edges: new Set() })
      commit(previous)
    },
    createGraph(nodes, edges, selectedId) {
      if (!nodes.length && !edges.length) return
      const previous = boardHistorySnapshot()
      for (const node of nodes) {
        doc.board.nodes[node.id] = node
        if (!doc.board.order.includes(node.id)) doc.board.order.push(node.id)
      }
      for (const edge of edges) {
        doc.board.edges[edge.id] = edge
        if (!doc.board.order.includes(edge.id)) doc.board.order.push(edge.id)
      }
      const selectionId = selectedId && doc.board.nodes[selectedId] ? selectedId : nodes[0]?.id
      $selection.set({ nodes: new Set(selectionId ? [selectionId] : []), edges: new Set() })
      commit(previous)
    },
    createOrgChartRole(node, edge, containerId) {
      const container = doc.board.nodes[containerId]
      const manager = edge?.source_node_id ? doc.board.nodes[edge.source_node_id] : null
      if (
        !isOrgChartContainer(container) || container.locked || !isOrgChartRole(node) || !node.model_object_id || node.parent_node_id !== containerId
        || (edge && (!isOrgChartReportingEdge(edge) || edge.target_node_id !== node.id || !isOrgChartRole(manager) || orgChartContainerForNode(doc.board, manager)?.id !== containerId))
      ) return false
      const previous = boardHistorySnapshot()
      doc.board.nodes[node.id] = node
      doc.board.order.push(node.id)
      if (edge) { doc.board.edges[edge.id] = edge; doc.board.order.push(edge.id) }
      const layout = calculateOrgChartLayout(doc.board, containerId)
      if (layout) for (const [id, patch] of orgChartLayoutPatchesWithAttachments(doc.board, layout.patches)) {
        const target = doc.board.nodes[id]
        if (!target || (target.locked && layout.patches.has(id) && id !== node.id)) continue
        Object.assign(target, patch)
        target.revision += 1
      }
      $selection.set({ nodes: new Set([node.id]), edges: new Set() })
      commit(previous)
      return true
    },
    replaceDbmlGraph(databaseId, databasePatch, nodes, edges) {
      const database = doc.board.nodes[databaseId]
      if (!database || database.node_type !== 'dbmlDatabase') return
      const previous = boardHistorySnapshot()
      const viewLayouts = captureDbmlViewLayouts(doc.board, database)
      const previousOrder = { dbml: dbmlOrderSignature(doc.board, databaseId, 'dbml'), alphabetical: dbmlOrderSignature(doc.board, databaseId, 'alphabetical') }
      const incomingNodeIds = new Set(nodes.map((node) => node.id))
      const incomingEdgeIds = new Set(edges.map((edge) => edge.id))
      const managedNodeIds = new Set(Object.values(doc.board.nodes)
        .filter((node) => ['dbmlTable', 'dbmlTableGroup'].includes(node.node_type) && (node.parent_node_id === databaseId || node.payload.dbmlDatabaseId === databaseId))
        .map((node) => node.id))
      const managedEdgeIds = new Set(Object.values(doc.board.edges)
        .filter((edge) => edge.style.dbmlDatabaseId === databaseId)
        .map((edge) => edge.id))
      for (const id of managedNodeIds) if (!incomingNodeIds.has(id)) delete doc.board.nodes[id]
      for (const id of managedEdgeIds) if (!incomingEdgeIds.has(id)) delete doc.board.edges[id]
      Object.assign(database, databasePatch)
      database.revision += 1
      for (const node of nodes) doc.board.nodes[node.id] = node
      for (const edge of edges) doc.board.edges[edge.id] = edge
      doc.board.order = doc.board.order.filter((id) => Boolean(doc.board.nodes[id] || doc.board.edges[id]))
      const managedIds = new Set([...incomingNodeIds, ...incomingEdgeIds])
      doc.board.order = doc.board.order.filter((id) => !managedIds.has(id))
      const databaseIndex = Math.max(0, doc.board.order.indexOf(databaseId))
      doc.board.order.splice(databaseIndex + 1, 0, ...edges.map((edge) => edge.id), ...nodes.map((node) => node.id))
      reconcileDbmlViewLayouts(doc.board, databaseId, viewLayouts, previousOrder)
      $selection.set({ nodes: new Set([databaseId]), edges: new Set() })
      commit(previous)
    },
    setDbmlLayoutOrder(databaseId, order) {
      const database = doc.board.nodes[databaseId]
      if (!database || database.node_type !== 'dbmlDatabase' || database.locked
        || ['dependency', 'force', 'centrality'].includes(dbmlDatabaseLayoutMode(database)) || dbmlDatabaseLayoutOrder(database) === order) return false
      const previous = boardHistorySnapshot()
      database.style = { ...database.style, dbmlLayoutOrder: order }
      applyDbmlAutoLayout(doc.board, databaseId)
      saveDbmlViewLayout(doc.board, database, [])
      commit(previous)
      return true
    },
    setDbmlViewType(databaseId, view) {
      const previous = boardHistorySnapshot()
      if (!switchDbmlView(doc.board, databaseId, view)) return false
      commit(previous)
      return true
    },
    autoLayoutDbml(databaseId, mode) {
      const previous = boardHistorySnapshot()
      if (!applyDbmlAutoLayout(doc.board, databaseId, mode)) return false
      saveDbmlViewLayout(doc.board, doc.board.nodes[databaseId], [])
      commit(previous)
      return true
    },
    updateDbmlExamples(tableId, rows, coalesce = false) {
      const table = doc.board.nodes[tableId]
      if (!table || table.node_type !== 'dbmlTable') return
      const previous = boardHistorySnapshot()
      table.payload = { ...table.payload, dbmlExampleRows: rows }
      const columns = Array.isArray(table.payload.dbmlColumns) ? table.payload.dbmlColumns as DbmlColumn[] : []
      table.height = dbmlTableHeight({ columns })
      table.revision += 1
      commit(previous, coalesce)
    },
    setDbmlDiffStatuses(statuses) {
      $dbmlDiffStatuses.set({ ...statuses })
    },
    setDbmlContractStatuses(statuses) {
      $dbmlContractStatuses.set({ ...statuses })
    },
    updateNode(id, patch, coalesce = false) {
      const node = doc.board.nodes[id]
      if (!node || node.locked) return
      const previous = boardHistorySnapshot()
      const previousBounds = { x: node.x, y: node.y, width: node.width, height: node.height }
      const nextPatch = { ...patch }
      if (node.node_type === 'bpmnLane') {
        const parent = node.parent_node_id ? doc.board.nodes[node.parent_node_id] : null
        const childBottom = Math.max(node.y, ...nodeDescendants(doc.board, node.id).map((child) => child.y + child.height + 12))
        const nextHeight = Math.max(BPMN_LANE_HEIGHT, childBottom - node.y, Number(nextPatch.height ?? node.height))
        const heightDelta = nextHeight - node.height
        nextPatch.height = nextHeight
        // Lanes are structural rows. They fill their parent and cannot be moved
        // or narrowed independently; users resize the row by its bottom edge.
        nextPatch.y = node.y
        if (parent && ['bpmnContainer', 'bpmnPool'].includes(parent.node_type)) {
          nextPatch.x = parent.x + BPMN_LANE_INSET_X
          nextPatch.width = Math.max(1, parent.width - BPMN_LANE_INSET_X * 2)
          if (heightDelta) {
            const moveSubtree = (parentId: ID, deltaY: number) => {
              for (const child of Object.values(doc.board.nodes)) {
                if (child.parent_node_id !== parentId) continue
                child.y += deltaY
                child.revision += 1
                moveSubtree(child.id, deltaY)
              }
            }
            for (const lowerLane of directBpmnLanes(doc.board, parent.id)) {
              if (lowerLane.id === node.id || lowerLane.y <= node.y) continue
              lowerLane.y += heightDelta
              lowerLane.revision += 1
              moveSubtree(lowerLane.id, heightDelta)
            }
            const fittedBottom = Math.max(parent.y, ...directBpmnLanes(doc.board, parent.id).map((lane) => (
              lane.id === node.id ? lane.y + nextHeight + BPMN_LANE_GAP : lane.y + lane.height + BPMN_LANE_GAP
            )))
            parent.height = Math.max(parent.height, fittedBottom - parent.y)
            parent.revision += 1
          }
        }
      } else if (['bpmnContainer', 'bpmnPool'].includes(node.node_type)) {
        const lanes = directBpmnLanes(doc.board, node.id)
        const laneBottom = Math.max(node.y, ...lanes.map((lane) => lane.y + lane.height + 16))
        const minWidth = node.node_type === 'bpmnContainer' ? BPMN_PROCESS_DEFAULT_WIDTH : 400
        const minHeight = node.node_type === 'bpmnContainer' ? BPMN_PROCESS_DEFAULT_HEIGHT : 180
        nextPatch.width = Math.max(minWidth, Number(nextPatch.width ?? node.width))
        nextPatch.height = Math.max(minHeight, laneBottom - node.y, Number(nextPatch.height ?? node.height))
      }
      Object.assign(node, nextPatch)
      const hostDx = node.x - previousBounds.x
      const hostDy = node.y - previousBounds.y
      const hostWidthDelta = node.width - previousBounds.width
      const hostHeightDelta = node.height - previousBounds.height
      if (hostDx || hostDy || hostWidthDelta || hostHeightDelta) {
        for (const badge of Object.values(doc.board.nodes)) {
          if (badge.parent_node_id !== node.id || !isCanvasBadge(badge)) continue
          const anchor = canvasBadgeMetadata(badge)?.anchor || 'free'
          badge.x += hostDx + (anchor.endsWith('right') ? hostWidthDelta : 0)
          badge.y += hostDy + (anchor.startsWith('bottom') ? hostHeightDelta : 0)
          badge.revision += 1
        }
      }
      if (['bpmnContainer', 'bpmnPool'].includes(node.node_type)) {
        for (const lane of directBpmnLanes(doc.board, node.id)) {
          lane.x = node.x + BPMN_LANE_INSET_X
          lane.width = Math.max(1, node.width - BPMN_LANE_INSET_X * 2)
          lane.revision += 1
        }
      }
      node.revision += 1
      commit(previous, coalesce)
    },
    moveNode(id, x, y, coalesce = false) {
      const node = doc.board.nodes[id]
      if (!node || node.locked || node.node_type === 'bpmnLane') return
      const previous = boardHistorySnapshot()
      const parent = node.parent_node_id ? doc.board.nodes[node.parent_node_id] : null
      const canLeaveParent = isBpmnNode(node) && !isBpmnStructuralNode(node)
      const nextX = parent && !canLeaveParent ? Math.min(parent.x + parent.width - node.width, Math.max(parent.x, x)) : x
      const nextY = parent && !canLeaveParent ? Math.min(parent.y + parent.height - node.height, Math.max(parent.y, y)) : y
      const dx = nextX - node.x
      const dy = nextY - node.y
      node.x = nextX
      node.y = nextY
      node.revision += 1
      const moveChildren = (parentId: ID) => {
        for (const child of Object.values(doc.board.nodes)) {
          if (child.parent_node_id !== parentId) continue
          child.x += dx
          child.y += dy
          child.revision += 1
          moveChildren(child.id)
        }
      }
      moveChildren(id)
      commit(previous, coalesce)
    },
    moveNodes(moves, coalesce = false) {
      const plan = planNodeMoves(doc.board, moves)
      if (!plan.moves.length) return 0
      const previous = boardHistorySnapshot()
      const movedEdgeWaypoints = new Map(Object.values(doc.board.edges).flatMap((edge) => {
        const waypoints = edgeWaypointsForNodePositions(doc.board, edge, plan.positions)
        return waypoints === edge.waypoints ? [] : [[edge.id, waypoints] as const]
      }))
      for (const move of plan.moves) {
        const node = doc.board.nodes[move.id]
        if (!node) continue
        node.x = move.x
        node.y = move.y
        node.revision += 1
      }
      markDbmlNodesManuallyPositioned(doc.board, plan.roots.map((move) => move.id))
      for (const [edgeId, waypoints] of movedEdgeWaypoints) {
        const edge = doc.board.edges[edgeId]
        if (!edge) continue
        edge.waypoints = waypoints
        edge.revision += 1
      }
      const movedBoundaryIds = new Set(plan.roots
        .filter((move) => doc.board.nodes[move.id]?.node_type === 'bpmnBoundaryEvent')
        .map((move) => move.id))
      if (movedBoundaryIds.size) {
        for (const edge of Object.values(doc.board.edges)) {
          if (!isBpmnFlow(edge) || (!movedBoundaryIds.has(edge.source_node_id || '') && !movedBoundaryIds.has(edge.target_node_id || ''))) continue
          const sourceBoundary = edge.source_node_id && movedBoundaryIds.has(edge.source_node_id) ? doc.board.nodes[edge.source_node_id] : null
          const targetBoundary = edge.target_node_id && movedBoundaryIds.has(edge.target_node_id) ? doc.board.nodes[edge.target_node_id] : null
          const sourceParent = sourceBoundary?.parent_node_id ? doc.board.nodes[sourceBoundary.parent_node_id] : null
          const targetParent = targetBoundary?.parent_node_id ? doc.board.nodes[targetBoundary.parent_node_id] : null
          const sourceSide = sourceBoundary && sourceParent
            ? projectBoundaryEventToActivityPerimeter(sourceParent, sourceBoundary, sourceBoundary).side
            : 'bottom'
          const targetSide = targetBoundary && targetParent
            ? projectBoundaryEventToActivityPerimeter(targetParent, targetBoundary, targetBoundary).side
            : 'top'
          resetManagedEdgeRoute(edge, sourceSide, targetSide, Boolean(sourceBoundary), Boolean(targetBoundary))
        }
      }
      commit(previous, coalesce)
      // CanvasEngine immediately follows a BPMN move with one or more
      // reparent operations. Preserve this exact checkpoint for the current
      // JavaScript turn so those structural adjustments are one undo step even
      // if cloning a large board takes longer than the normal time window.
      pendingNodeMoveHistory = previous
      const token = ++pendingNodeMoveHistoryToken
      queueMicrotask(() => {
        if (pendingNodeMoveHistoryToken !== token) return
        pendingNodeMoveHistory = null
        pendingNodeMoveHistoryToken += 1
      })
      return 0
    },
    reorderBpmnLane(id, targetIndex) {
      const plan = createBpmnLaneReorderSession(doc.board, id)?.plan(targetIndex)
      if (!plan) return false
      const previous = boardHistorySnapshot()
      for (const [nodeId, patch] of plan.patches) {
        const node = doc.board.nodes[nodeId]
        if (!node) continue
        Object.assign(node, patch)
        node.revision += 1
      }
      commit(previous)
      return true
    },
    reorderBpmnParticipantGroup(id, targetIndex) {
      const plan = createBpmnPoolReorderSession(doc.board, id)?.plan(targetIndex)
      if (!plan) return false
      const previous = boardHistorySnapshot()
      for (const [nodeId, patch] of plan.patches) {
        const node = doc.board.nodes[nodeId]
        if (!node) continue
        Object.assign(node, patch)
        node.revision += 1
      }
      $selection.set({ nodes: new Set([id]), edges: new Set() })
      commit(previous)
      return true
    },
    reparentBpmnLanes(ids, parentId, coalesce = false, targetIndex) {
      const parent = doc.board.nodes[parentId]
      if (!parent || !['bpmnContainer', 'bpmnPool'].includes(parent.node_type)) return false
      const process = bpmnProcessForNode(doc.board, parent)
      if (!process) return false
      const lanes = [...new Set(ids)].map((id) => doc.board.nodes[id]).filter((node): node is CanvasNode => Boolean(node && node.node_type === 'bpmnLane' && !node.locked && bpmnProcessForNode(doc.board, node)?.id === process.id))
      if (!lanes.length) return false
      const plan = calculateBpmnLanePlacement(doc.board, lanes.map((lane) => lane.id), parent.id, targetIndex)
      if (!plan || !plan.patches.size) return false
      const previous = boardHistorySnapshot()
      for (const [nodeId, patch] of plan.patches) {
        const node = doc.board.nodes[nodeId]
        if (!node) continue
        Object.assign(node, patch)
        node.revision += 1
      }
      $selection.set({ nodes: new Set(lanes.map((lane) => lane.id)), edges: new Set() })
      commit(previous, coalesce)
      return true
    },
    reflowBpmnStructure(processId, coalesce = false) {
      const layout = calculateBpmnStructuralLayout(doc.board, processId)
      if (!layout) return false
      const changes = [...layout].filter(([id, patch]) => {
        const node = doc.board.nodes[id]
        return Boolean(node && Object.entries(patch).some(([key, value]) => node[key as keyof CanvasNode] !== value))
      })
      if (!changes.length) return false
      const previous = boardHistorySnapshot()
      for (const [id, patch] of changes) {
        Object.assign(doc.board.nodes[id], patch)
        doc.board.nodes[id].revision += 1
      }
      commit(previous, coalesce)
      return true
    },
    reparentBpmnNode(id, parentId, coalesce = false) {
      const node = doc.board.nodes[id]
      const parent = doc.board.nodes[parentId]
      if (!node || node.locked || !isBpmnNode(node) || isBpmnStructuralNode(node) || node.node_type === 'bpmnBoundaryEvent' || !parent || !['bpmnContainer', 'bpmnPool', 'bpmnLane'].includes(parent.node_type)) return false
      const process = bpmnProcessForNode(doc.board, parent)
      if (!process) return false
      const previous = boardHistorySnapshot()
      node.parent_node_id = parent.id
      const lane = bpmnLaneForNode(doc.board, parent)
      node.payload = {
        ...node.payload,
        bpmn_process_container_id: process.id,
        ...(lane ? { bpmn_lane_id: lane.id } : { bpmn_lane_id: undefined }),
      }
      const headerInset = parent.node_type === 'bpmnLane' ? BPMN_LANE_CONTENT_LEFT_INSET + node.x - bpmnContentBounds(node).x : 12
      const topInset = parent.node_type === 'bpmnLane' ? 12 : BPMN_LANE_START_Y
      node.x = Math.max(parent.x + headerInset, node.x)
      node.y = Math.max(parent.y + topInset, node.y)

      const moveSubtree = (rootId: ID, deltaY: number) => {
        for (const child of Object.values(doc.board.nodes)) {
          if (child.parent_node_id !== rootId) continue
          child.y += deltaY
          child.revision += 1
          moveSubtree(child.id, deltaY)
        }
      }
      const fitContainerWidth = (container: CanvasNode, requiredRight: number) => {
        const nextWidth = Math.max(container.width, requiredRight - container.x + BPMN_LANE_INSET_X)
        if (nextWidth === container.width) return
        container.width = nextWidth
        container.revision += 1
        for (const childLane of directBpmnLanes(doc.board, container.id)) {
          childLane.x = container.x + BPMN_LANE_INSET_X
          childLane.width = Math.max(1, container.width - BPMN_LANE_INSET_X * 2)
          childLane.revision += 1
        }
      }

      const requiredRight = node.x + node.width + 12
      const requiredBottom = node.y + node.height + 12
      if (parent.node_type === 'bpmnLane') {
        const container = parent.parent_node_id ? doc.board.nodes[parent.parent_node_id] : null
        if (container && ['bpmnContainer', 'bpmnPool'].includes(container.node_type)) {
          fitContainerWidth(container, requiredRight)
          const requiredLaneHeight = Math.max(BPMN_LANE_HEIGHT, requiredBottom - parent.y)
          const heightDelta = requiredLaneHeight - parent.height
          if (heightDelta > 0) {
            parent.height = requiredLaneHeight
            parent.revision += 1
            for (const lowerLane of directBpmnLanes(doc.board, container.id)) {
              if (lowerLane.id === parent.id || lowerLane.y <= parent.y) continue
              lowerLane.y += heightDelta
              lowerLane.revision += 1
              moveSubtree(lowerLane.id, heightDelta)
            }
          }
          const laneBottom = Math.max(container.y, ...directBpmnLanes(doc.board, container.id).map((candidate) => candidate.y + candidate.height + BPMN_LANE_GAP))
          container.height = Math.max(container.height, laneBottom - container.y)
          container.revision += 1
        }
      } else {
        fitContainerWidth(parent, requiredRight)
        parent.height = Math.max(parent.height, requiredBottom - parent.y)
        parent.revision += 1
      }

      let child = parent
      let ancestor = child.parent_node_id ? doc.board.nodes[child.parent_node_id] : null
      while (ancestor) {
        if (['bpmnContainer', 'bpmnPool'].includes(ancestor.node_type)) {
          fitContainerWidth(ancestor, child.x + child.width + 12)
          ancestor.height = Math.max(ancestor.height, child.y + child.height + BPMN_LANE_GAP - ancestor.y)
          ancestor.revision += 1
        }
        child = ancestor
        ancestor = ancestor.parent_node_id ? doc.board.nodes[ancestor.parent_node_id] : null
      }
      node.revision += 1
      const sharesNodeMoveCheckpoint = coalesce
        && pendingNodeMoveHistory !== null
        && history[history.length - 1] === pendingNodeMoveHistory
      commit(previous, coalesce, sharesNodeMoveCheckpoint)
      return true
    },
    deleteSelection() {
      const selection = $selection.get()
      if (!selection.nodes.size && !selection.edges.size) return
      const previous = boardHistorySnapshot()
      const deletedNodeIds = new Set<ID>()
      const deletedEdgeIds = new Set<ID>(selection.edges)
      for (const id of selection.nodes) {
        deletedNodeIds.add(id)
        for (const descendant of nodeDescendants(doc.board, id)) deletedNodeIds.add(descendant.id)
      }
      for (const [edgeId, edge] of Object.entries(doc.board.edges)) {
        if ((edge.source_node_id && deletedNodeIds.has(edge.source_node_id)) || (edge.target_node_id && deletedNodeIds.has(edge.target_node_id))) deletedEdgeIds.add(edgeId)
      }
      for (const id of deletedEdgeIds) {
        const edge = doc.board.edges[id]
        if (!isHierarchyEdge(edge) || !edge.source_node_id || !edge.target_node_id || deletedNodeIds.has(edge.target_node_id)) continue
        const child = doc.board.nodes[edge.target_node_id]
        if (child?.parent_node_id === edge.source_node_id) {
          child.parent_node_id = null
          child.revision += 1
        }
      }
      for (const id of deletedNodeIds) delete doc.board.nodes[id]
      for (const id of deletedEdgeIds) delete doc.board.edges[id]
      doc.board.order = doc.board.order.filter((id) => doc.board.nodes[id] || doc.board.edges[id])
      $selection.set({ nodes: new Set(), edges: new Set() })
      commit(previous)
    },
    deleteInk(ids) {
      const removable = new Set([...ids].filter((id) => doc.board.nodes[id]?.node_type === 'ink' && !doc.board.nodes[id]?.locked))
      if (!removable.size) return
      const previous = boardHistorySnapshot()
      for (const id of removable) delete doc.board.nodes[id]
      doc.board.order = doc.board.order.filter((id) => !removable.has(id))
      const selection = $selection.get()
      $selection.set({ nodes: new Set([...selection.nodes].filter((id) => !removable.has(id))), edges: new Set(selection.edges) })
      commit(previous)
    },
    replaceInk(replacements) {
      const valid = replacements.filter(({ sourceId }) => doc.board.nodes[sourceId]?.node_type === 'ink' && !doc.board.nodes[sourceId]?.locked)
      if (!valid.length) return
      const previous = boardHistorySnapshot()
      const removed = new Set(valid.map(({ sourceId }) => sourceId))
      for (const id of removed) delete doc.board.nodes[id]
      doc.board.order = doc.board.order.filter((id) => !removed.has(id))
      for (const replacement of valid) for (const node of replacement.nodes) {
        doc.board.nodes[node.id] = node
        doc.board.order.push(node.id)
      }
      $selection.set({ nodes: new Set(valid.flatMap(({ nodes }) => nodes.map((node) => node.id))), edges: new Set() })
      commit(previous)
    },
    deleteBpmnPool(id, keepContents) {
      const pool = doc.board.nodes[id]
      if (!pool || pool.node_type !== 'bpmnPool') return false
      const previous = boardHistorySnapshot()
      const deletedNodeIds = new Set<ID>([id])
      if (keepContents) {
        const parentId = pool.parent_node_id
        const laneIds = Object.values(doc.board.nodes)
          .filter((child) => child.parent_node_id === id && child.node_type === 'bpmnLane')
          .map((child) => child.id)
        if (parentId && laneIds.length) {
          const planningBoard = { ...doc.board, nodes: { ...doc.board.nodes } }
          delete planningBoard.nodes[id]
          const plan = calculateBpmnLanePlacement(planningBoard, laneIds, parentId, undefined, false, 0)
          for (const [nodeId, patch] of plan?.patches || []) {
            const node = doc.board.nodes[nodeId]
            if (!node) continue
            Object.assign(node, patch)
            node.revision += 1
          }
        }
        for (const child of Object.values(doc.board.nodes)) {
          if (child.parent_node_id !== id) continue
          child.parent_node_id = parentId
          child.revision += 1
        }
      } else {
        for (const descendant of nodeDescendants(doc.board, id)) deletedNodeIds.add(descendant.id)
      }
      const deletedEdgeIds = new Set<ID>()
      for (const [edgeId, edge] of Object.entries(doc.board.edges)) {
        if ((edge.source_node_id && deletedNodeIds.has(edge.source_node_id)) || (edge.target_node_id && deletedNodeIds.has(edge.target_node_id))) {
          deletedEdgeIds.add(edgeId)
        }
      }
      for (const nodeId of deletedNodeIds) delete doc.board.nodes[nodeId]
      for (const edgeId of deletedEdgeIds) delete doc.board.edges[edgeId]
      doc.board.order = doc.board.order.filter((itemId) => doc.board.nodes[itemId] || doc.board.edges[itemId])
      $selection.set({ nodes: new Set(), edges: new Set() })
      commit(previous)
      return true
    },
    createEdge(edge) {
      const previous = boardHistorySnapshot()
      doc.board.edges[edge.id] = edge
      doc.board.order.push(edge.id)
      $selection.set({ nodes: new Set(), edges: new Set([edge.id]) })
      commit(previous)
    },
    updateEdge(id, patch, coalesce = false) {
      const edge = doc.board.edges[id]
      if (!edge) return false
      const managedRoute = isHierarchyEdge(edge)
        || edge.style.bpmnFlow === true
        || edge.style.dbmlRelationship === true
        || edge.style.orgChartReporting === true
      const bpmnFlow = edge.style.bpmnFlow === true
      const nextSourceId = patch.source_node_id === undefined ? edge.source_node_id : patch.source_node_id
      const nextTargetId = patch.target_node_id === undefined ? edge.target_node_id : patch.target_node_id
      if (bpmnFlow && (nextSourceId !== edge.source_node_id || nextTargetId !== edge.target_node_id)) {
        const policy = bpmnEdgeReconnectionPolicy(doc.board, nextSourceId, nextTargetId)
        if (!policy.allowed) {
          $status.set(policy.reason)
          return false
        }
      }
      if (!edge.rewirable) {
        const routeFields = new Set(['source', 'target', 'waypoints', 'routing', 'style', ...(bpmnFlow ? ['source_node_id', 'target_node_id'] : [])])
        const styleWithoutRouteMarker = (style: Record<string, unknown>) => {
          const { manualRoute: _manualRoute, ...rest } = style
          return rest
        }
        const routeOnly = managedRoute
          && Object.keys(patch).every((key) => routeFields.has(key))
          && (!patch.style || JSON.stringify(styleWithoutRouteMarker(patch.style)) === JSON.stringify(styleWithoutRouteMarker(edge.style)))
          && (!patch.source || (edge.source_node_id != null && patch.source.x == null && patch.source.y == null))
          && (!patch.target || (edge.target_node_id != null && patch.target.x == null && patch.target.y == null))
        if (!routeOnly) return false
      }
      const hierarchy = isHierarchyEdge(edge)
      const orgChartReporting = isOrgChartReportingEdge(edge)
      const previousSourceId = edge.source_node_id
      const previousTargetId = edge.target_node_id
      if (hierarchy && (nextSourceId !== previousSourceId || nextTargetId !== previousTargetId)) {
        if (!nextSourceId || !nextTargetId || !canvasItemHierarchyPolicy(doc.board, nextTargetId, nextSourceId).allowed) return false
      }
      if (orgChartReporting && (nextSourceId !== previousSourceId || nextTargetId !== previousTargetId)) {
        const policy = orgChartReportingPolicy(doc.board, nextSourceId, nextTargetId, edge.id)
        if (!policy.allowed) {
          $status.set(policy.reason || 'That reporting-line change is not allowed.')
          return false
        }
      }
      const previous = boardHistorySnapshot()
      Object.assign(edge, patch)
      if (orgChartReporting) {
        edge.directed = true
        edge.style = { ...edge.style, orgChartReporting: true }
      }
      if (hierarchy) {
        edge.directed = true
        edge.style = { ...edge.style, [HIERARCHY_EDGE_STYLE_KEY]: true }
        if (previousTargetId && previousSourceId && (previousTargetId !== nextTargetId || previousSourceId !== nextSourceId)) {
          const previousChild = doc.board.nodes[previousTargetId]
          if (previousChild?.parent_node_id === previousSourceId) {
            previousChild.parent_node_id = null
            previousChild.revision += 1
          }
        }
        if (nextTargetId && nextSourceId) {
          removeHierarchyEdgesForChild(nextTargetId, edge.id)
          const nextChild = doc.board.nodes[nextTargetId]
          nextChild.parent_node_id = nextSourceId
          if (isVisualAttachment(nextChild)) nextChild.payload = { ...nextChild.payload, parentRelation: undefined }
          nextChild.revision += 1
          expandHierarchyAncestors(nextSourceId)
        }
      }
      edge.revision += 1
      commit(previous, coalesce)
      return true
    },
    attachCanvasNodes(childIds, parentId, positions) {
      const ids = [...new Set(childIds)]
      if (!ids.length) return false
      const decisions = ids.map((id) => canvasVisualAttachmentPolicy(doc.board, id, parentId))
      const rejected = decisions.find((decision) => !decision.allowed)
      if (rejected) {
        if (rejected.reason) $status.set(rejected.reason)
        return false
      }
      const parent = doc.board.nodes[parentId]
      const children = ids.map((id) => doc.board.nodes[id])
      if (!parent || children.some((child) => !child)) return false
      const previous = boardHistorySnapshot()
      const oldVisualGroupIds = new Set<ID>()
      for (const child of children) {
        const oldParent = child.parent_node_id ? doc.board.nodes[child.parent_node_id] : null
        if (oldParent && isVisualGroup(oldParent) && oldParent.id !== parent.id) oldVisualGroupIds.add(oldParent.id)
        removeHierarchyEdgesForChild(child.id)
        const position = positions?.get(child.id)
        if (position) Object.assign(child, position)
        child.parent_node_id = parent.id
        child.layer_index = parent.layer_index
        if (isCanvasBadge(child)) {
          child.lift = Math.max(Number(child.lift) || 0, Number(parent.lift) + 1)
          child.payload = { ...child.payload, parentRelation: 'visual_attachment' }
        } else child.payload = { ...clearCanvasBadgePayload(child.payload), parentRelation: 'visual_attachment' }
        child.revision += 1
      }
      for (const groupId of oldVisualGroupIds) {
        const group = doc.board.nodes[groupId]
        if (!group) continue
        const remainingMembers = Object.values(doc.board.nodes).filter((node) => node.parent_node_id === group.id)
        if (remainingMembers.length) fitVisualGroup(group, remainingMembers)
        else {
          delete doc.board.nodes[group.id]
          doc.board.order = doc.board.order.filter((id) => id !== group.id)
        }
      }
      $selection.set({ nodes: new Set(ids), edges: new Set() })
      $status.set(ids.length === 1
        ? `${children[0].label.text || 'Visual'} is attached to ${parent.label.text || 'its parent'}.`
        : `${ids.length} visuals are attached to ${parent.label.text || 'their parent'}.`)
      commit(previous)
      return true
    },
    attachCanvasNode(childId, parentId, position) {
      return actions.attachCanvasNodes([childId], parentId, position ? new Map([[childId, position]]) : undefined)
    },
    attachCanvasNodesAsBadges(childIds, parentId, positions) {
      const ids = [...new Set(childIds)]
      if (!ids.length) return false
      const decisions = ids.map((id) => canvasBadgeAttachmentPolicy(doc.board, id, parentId))
      const rejected = decisions.find((decision) => !decision.allowed)
      if (rejected) {
        if (rejected.reason) $status.set(rejected.reason)
        return false
      }
      const parent = doc.board.nodes[parentId]
      const children = ids.map((id) => doc.board.nodes[id])
      if (!parent || children.some((child) => !child)) return false
      const previous = boardHistorySnapshot()
      for (const child of children) {
        removeHierarchyEdgesForChild(child.id)
        const position = positions?.get(child.id)
        if (position) Object.assign(child, position)
        child.parent_node_id = parent.id
        child.layer_index = parent.layer_index
        child.lift = Math.max(Number(child.lift) || 0, Number(parent.lift) + 1)
        child.payload = canvasBadgePayload(child.payload, { anchor: 'free' })
        child.revision += 1
      }
      $selection.set({ nodes: new Set(ids), edges: new Set() })
      $status.set(ids.length === 1
        ? `${children[0].label.text || 'Visual'} is now a badge on ${parent.label.text || 'its parent'}.`
        : `${ids.length} visuals are now badges on ${parent.label.text || 'their parent'}.`)
      commit(previous)
      return true
    },
    attachCanvasNodeAsBadge(childId, parentId, position) {
      return actions.attachCanvasNodesAsBadges([childId], parentId, position ? new Map([[childId, position]]) : undefined)
    },
    detachCanvasNode(childId) {
      const child = doc.board.nodes[childId]
      if (!child?.parent_node_id || !isVisualAttachment(child)) return false
      const previous = boardHistorySnapshot()
      child.parent_node_id = null
      child.payload = clearCanvasBadgePayload(child.payload)
      raiseDetachedNodes([child])
      child.revision += 1
      $selection.set({ nodes: new Set([child.id]), edges: new Set() })
      $status.set(`${child.label.text || 'Visual'} is now independent.`)
      commit(previous)
      return true
    },
    makeCanvasItemsChildren(childIds, parentId, positions) {
      const ids = [...new Set(childIds)]
      if (!ids.length) return false
      const decisions = ids.map((id) => canvasItemHierarchyPolicy(doc.board, id, parentId))
      const rejected = decisions.find((decision) => !decision.allowed)
      if (rejected) {
        if (rejected.reason) $status.set(rejected.reason)
        return false
      }
      if (ids.some((id) => ids.some((otherId) => id !== otherId && isCanvasNodeAncestor(doc.board, id, otherId)))) {
        $status.set('Move parent items separately from their existing descendants.')
        return false
      }
      const parent = doc.board.nodes[parentId]
      const children = ids.map((id) => doc.board.nodes[id])
      if (!parent || children.some((child) => !child)) return false
      const previous = boardHistorySnapshot()
      for (const child of children) {
        removeHierarchyEdgesForChild(child.id)
        const position = positions?.get(child.id)
        if (position) Object.assign(child, position)
        child.parent_node_id = parent.id
        child.layer_index = parent.layer_index
        if (isVisualAttachment(child)) child.payload = { ...child.payload, parentRelation: undefined }
        child.revision += 1
      }
      parent.label = { ...parent.label, anchor: 'top' }
      parent.payload = { ...parent.payload, hierarchyContainer: true }
      parent.revision += 1
      expandHierarchyAncestors(parent.id)
      $selection.set({ nodes: new Set(ids), edges: new Set() })
      $status.set(ids.length === 1
        ? `${children[0].label.text || 'Item'} is now a child of ${parent.label.text || 'its parent'}.`
        : `${ids.length} items are now children of ${parent.label.text || 'their parent'}.`)
      commit(previous)
      return true
    },
    makeCanvasItemChild(childId, parentId, position) {
      return actions.makeCanvasItemsChildren([childId], parentId, position ? new Map([[childId, position]]) : undefined)
    },
    ungroupSelection() {
      const selectedNodes = [...$selection.get().nodes].map((id) => doc.board.nodes[id]).filter((node): node is CanvasNode => Boolean(node))
      const visualGroupIds = selectedNodes.filter(isVisualGroup).map((node) => node.id)
      const directChildren = selectedNodes.filter((node) => !isVisualGroup(node) && node.parent_node_id && !isDatabaseCanvasNode(node) && !isBpmnCanvasNode(node))
      const boundaryEvents = selectedNodes.filter((node) => {
        const parent = node.parent_node_id ? doc.board.nodes[node.parent_node_id] : null
        return node.node_type === 'bpmnBoundaryEvent' && Boolean(parent && isBpmnNode(parent) && !isBpmnStructuralNode(parent))
      })
      if (!visualGroupIds.length && !directChildren.length && !boundaryEvents.length) return false
      const previous = boardHistorySnapshot()
      const children: string[] = []
      for (const node of directChildren) {
        removeHierarchyEdgesForChild(node.id)
        node.parent_node_id = null
        if (isVisualAttachment(node)) node.payload = clearCanvasBadgePayload(node.payload)
        node.revision += 1
        children.push(node.id)
      }
      raiseDetachedNodes(directChildren)
      for (const node of boundaryEvents) {
        const activity = node.parent_node_id ? doc.board.nodes[node.parent_node_id] : null
        const lane = activity ? bpmnLaneForNode(doc.board, activity) : null
        const process = activity ? bpmnProcessForNode(doc.board, activity) : null
        if (!activity || !process) continue
        const owner = lane || process
        const gap = 20
        const eventCenter = { x: node.x + node.width / 2, y: node.y + node.height / 2 }
        const sides = [
          { side: 'bottom', distance: Math.abs(eventCenter.y - (activity.y + activity.height)), x: node.x, y: activity.y + activity.height + gap },
          { side: 'top', distance: Math.abs(eventCenter.y - activity.y), x: node.x, y: activity.y - node.height - gap },
          { side: 'right', distance: Math.abs(eventCenter.x - (activity.x + activity.width)), x: activity.x + activity.width + gap, y: node.y },
          { side: 'left', distance: Math.abs(eventCenter.x - activity.x), x: activity.x - node.width - gap, y: node.y },
        ].sort((left, right) => left.distance - right.distance)
        const minX = owner.x + (lane ? BPMN_LANE_CONTENT_LEFT_INSET + node.x - bpmnContentBounds(node).x : 12)
        const maxX = owner.x + owner.width - node.width - 12
        const minY = owner.y + 12
        const maxY = owner.y + owner.height - node.height - 12
        const candidates = sides.map((candidate) => ({
          x: Math.min(maxX, Math.max(minX, candidate.x)),
          y: Math.min(maxY, Math.max(minY, candidate.y)),
        }))
        const overlapsPeer = (position: { x: number; y: number }) => Object.values(doc.board.nodes).some((peer) => {
          if (peer.id === node.id || peer.hidden || isBpmnStructuralNode(peer)) return false
          if (bpmnProcessForNode(doc.board, peer)?.id !== process.id) return false
          return position.x < peer.x + peer.width + 8
            && position.x + node.width + 8 > peer.x
            && position.y < peer.y + peer.height + 8
            && position.y + node.height + 8 > peer.y
        })
        const detachedPosition = candidates.find((candidate) => !overlapsPeer(candidate)) || candidates[0]
        node.node_type = 'bpmnIntermediateEvent'
        node.parent_node_id = lane?.id || process.id
        node.x = detachedPosition.x
        node.y = detachedPosition.y
        node.payload = {
          ...node.payload,
          bpmn_kind: 'intermediateCatchEvent',
          bpmn_event_behavior: 'catch',
          bpmn_attached_to_key: undefined,
          bpmn_cancel_activity: undefined,
          bpmn_lane_id: lane?.id,
        }
        node.revision += 1
        children.push(node.id)
      }
      const detachedGroupChildren: CanvasNode[] = []
      for (const groupId of visualGroupIds) {
        const inheritedParentId = doc.board.nodes[groupId]?.parent_node_id || null
        for (const node of Object.values(doc.board.nodes)) {
          if (node.parent_node_id === groupId) {
            node.parent_node_id = inheritedParentId
            node.revision += 1
            children.push(node.id)
            if (!inheritedParentId) detachedGroupChildren.push(node)
          }
        }
        delete doc.board.nodes[groupId]
      }
      raiseDetachedNodes(detachedGroupChildren)
      doc.board.order = doc.board.order.filter((id) => !visualGroupIds.includes(id))
      $selection.set({ nodes: new Set(children), edges: new Set() })
      commit(previous)
      return true
    },
    autoLayoutSelection() {
      const layout = calculateGenericAutoLayout(doc.board, $selection.get().nodes)
      if (layout.size < 2) return false
      const previous = boardHistorySnapshot()
      for (const [id, patch] of layout) {
        const node = doc.board.nodes[id]
        node.x = patch.x
        node.y = patch.y
        node.revision += 1
      }
      commit(previous)
      return true
    },
    arrangeSelectionAsTree(options = {}) {
      const result = calculateTreeArrangement(doc.board, $selection.get().nodes, options)
      const unmarked = [...result.branches].filter((id) => doc.board.edges[id]?.style.treeBranch !== true)
      if (!result.nodes.size && !result.connectors.size && !unmarked.length) return false
      const previous = boardHistorySnapshot()
      for (const [id, patch] of result.nodes) {
        const node = doc.board.nodes[id]
        node.x = patch.x
        node.y = patch.y
        node.revision += 1
      }
      for (const [id, ports] of result.connectors) {
        const edge = doc.board.edges[id]
        edge.source = { ...ports.source }
        edge.target = { ...ports.target }
        if (edge.source.offset === undefined) delete edge.source.offset
        if (edge.target.offset === undefined) delete edge.target.offset
        edge.routing = 'smoothstep'
        edge.waypoints = []
        edge.revision += 1
      }
      for (const id of unmarked) {
        const edge = doc.board.edges[id]
        edge.style = { ...edge.style, treeBranch: true }
        edge.revision += 1
      }
      commit(previous)
      return true
    },
    arrangeSelectionAsGrid(options) {
      const layout = calculateGridLayout(doc.board, $selection.get().nodes, options)
      if (layout.size < 2) return false
      const previous = boardHistorySnapshot()
      for (const [id, patch] of layout) {
        Object.assign(doc.board.nodes[id], patch)
        doc.board.nodes[id].revision += 1
      }
      commit(previous)
      return true
    },
    addTreeChild(parentId) {
      const parent = doc.board.nodes[parentId]
      if (!parent || parent.locked) return null
      const node = treeItemFrom(parent, crypto.randomUUID(), childPlacement(doc.board, parentId), doc.board.order.length)
      const edge = treeConnector(doc.board.id, crypto.randomUUID(), parentId, node.id, doc.board.order.length + 1, typeof parent.style.stroke === 'string' ? parent.style.stroke : undefined)
      const previous = boardHistorySnapshot()
      doc.board.nodes[node.id] = node
      doc.board.edges[edge.id] = edge
      doc.board.order.push(node.id, edge.id)
      $selection.set({ nodes: new Set([node.id]), edges: new Set() })
      commit(previous)
      $labelEditRequest.set(node.id)
      return node.id
    },
    addTreeSibling(nodeId) {
      const template = doc.board.nodes[nodeId]
      if (!template) return null
      const parentId = treeParent(doc.board, nodeId)
      const node = treeItemFrom(template, crypto.randomUUID(), siblingPlacement(doc.board, nodeId), doc.board.order.length)
      const previous = boardHistorySnapshot()
      doc.board.nodes[node.id] = node
      doc.board.order.push(node.id)
      if (parentId) {
        const parent = doc.board.nodes[parentId]
        const existing = Object.values(doc.board.edges).find((edge) => edge.source_node_id === parentId && edge.target_node_id === nodeId)
        const edge = treeConnector(doc.board.id, crypto.randomUUID(), parentId, node.id, doc.board.order.length, typeof existing?.style.stroke === 'string' ? existing.style.stroke : typeof parent?.style.stroke === 'string' ? parent.style.stroke : undefined)
        if (existing) {
          edge.source = { ...existing.source }
          edge.target = { ...existing.target }
          edge.style = { ...existing.style }
        }
        doc.board.edges[edge.id] = edge
        doc.board.order.push(edge.id)
      }
      $selection.set({ nodes: new Set([node.id]), edges: new Set() })
      commit(previous)
      $labelEditRequest.set(node.id)
      return node.id
    },
    addLinkedTreeChildren(parentId, items) {
      const parent = doc.board.nodes[parentId]
      if (!parent || parent.locked) return []
      const already = new Set(Object.values(doc.board.edges)
        .filter((edge) => edge.source_node_id === parentId && edge.target_node_id)
        .map((edge) => doc.board.nodes[edge.target_node_id!])
        .map((node) => node && linkedItemId(node))
        .filter(Boolean))
      const fresh = items.filter((item) => !already.has(item.id))
      if (!fresh.length) return []
      const template = childTemplate(doc.board, parentId)
      const previous = boardHistorySnapshot()
      const created: ID[] = []
      fresh.forEach((item, index) => {
        const id = crypto.randomUUID()
        const position = { x: parent.x + 24, y: parent.y + parent.height + 16 + index * (template.height + 12) }
        const node = linkedItemCard(template, item, id, position, doc.board.order.length)
        const edge = treeConnector(doc.board.id, crypto.randomUUID(), parentId, id, doc.board.order.length + 1, typeof parent.style.stroke === 'string' ? parent.style.stroke : undefined)
        doc.board.nodes[id] = node
        doc.board.edges[edge.id] = edge
        doc.board.order.push(id, edge.id)
        created.push(id)
      })
      const arranged = calculateTreeArrangement(doc.board, [parentId], { stackLeaves: true })
      for (const [id, patch] of arranged.nodes) Object.assign(doc.board.nodes[id], patch)
      for (const [id, ports] of arranged.connectors) {
        const edge = doc.board.edges[id]
        edge.source = { port: ports.source.port }
        edge.target = { port: ports.target.port }
        edge.routing = 'smoothstep'
        edge.waypoints = []
      }
      $selection.set({ nodes: new Set([parentId]), edges: new Set() })
      commit(previous)
      saveTreeFolds({ ...treeFolds(), [parentId]: false })
      return created
    },
    refreshLinkedItemNames(names) {
      const changes = Object.values(doc.board.nodes).flatMap((node) => {
        const itemId = linkedItemId(node)
        if (!itemId || !names.has(itemId)) return []
        const name = names.get(itemId) ?? null
        const missing = name === null
        const keptOwnWording = node.label.text !== node.payload.linkedItemName
        const nextText = missing || keptOwnWording ? node.label.text : name
        if (nextText === node.label.text && (missing ? node.payload.linkedItemMissing === true : node.payload.linkedItemName === name && node.payload.linkedItemMissing !== true)) return []
        return [{ node, nextText, name, missing }]
      })
      if (!changes.length) return 0
      const previous = boardHistorySnapshot()
      for (const { node, nextText, name, missing } of changes) {
        node.label = { ...node.label, text: nextText }
        const payload = { ...node.payload }
        if (missing) payload.linkedItemMissing = true
        else { delete payload.linkedItemMissing; payload.linkedItemName = name }
        node.payload = payload
        node.revision += 1
      }
      commit(previous)
      return changes.length
    },
    toggleTreeFold(nodeId) {
      const node = doc.board.nodes[nodeId]
      if (node) saveTreeFolds(toggledFolds(node, treeFolds()))
    },
    setTreeBranchFolded(nodeId, folded) {
      if (doc.board.nodes[nodeId]) saveTreeFolds(foldsForBranch(doc.board, nodeId, folded, treeFolds()))
    },
    unfoldAllTrees() {
      const folds = Object.fromEntries(Object.values(doc.board.nodes)
        .filter((node) => node.payload.treeStartsFolded === true || treeFolds()[node.id] === true)
        .map((node) => [node.id, false]))
      saveTreeFolds(folds)
    },
    repairBpmnSpacing(containerId, includeLocked = false) {
      const result = calculateBpmnSpacingRepair(doc.board, containerId, includeLocked)
      if (!result.patches.size) return false
      const previous = boardHistorySnapshot()
      const offsets = new Map([...result.patches].map(([id, patch]) => [id, { x: (patch.x ?? doc.board.nodes[id].x) - doc.board.nodes[id].x, y: (patch.y ?? doc.board.nodes[id].y) - doc.board.nodes[id].y }]))
      for (const [id, patch] of result.patches) { Object.assign(doc.board.nodes[id], patch); doc.board.nodes[id].revision += 1 }
      for (const edge of Object.values(doc.board.edges)) {
        if (!isBpmnFlow(edge)) continue
        const source = offsets.get(edge.source_node_id || '') || { x: 0, y: 0 }
        const target = offsets.get(edge.target_node_id || '') || { x: 0, y: 0 }
        if (!source.x && !source.y && !target.x && !target.y) continue
        if (source.x === target.x && source.y === target.y) {
          edge.waypoints = edge.waypoints.map((point) => ({ x: point.x + source.x, y: point.y + source.y }))
          edge.revision += 1
        }
      }
      commit(previous)
      return true
    },
    autoLayoutBpmn(containerId, includeLocked = false, preserveComplexLayout = false) {
      const previous = boardHistorySnapshot()
      const descendants = nodeDescendants(doc.board, containerId)
      const managedNodeIds = new Set([containerId, ...descendants.map((node) => node.id)])
      const layoutMovedNodeIds = new Set<ID>()
      const nestedPools = descendants.filter((node) => node.node_type === 'bpmnPool').map((node) => node.id).reverse()
      const lockedObstacles = descendants.filter((node) => node.locked && !isBpmnStructuralNode(node))
      const rootLayout = calculateBpmnAutoLayout(doc.board, containerId)
      let changed = false
      // Governed diagrams already have canonical, validated geometry. Their
      // toolbar action may repair structural spacing, but must not replace the
      // authored layout with the compact local heuristic.
      const preserveAuthoredLayout = preserveComplexLayout || rootLayout?.preserveAuthoredLayout
      for (const layoutId of preserveAuthoredLayout ? [] : [...nestedPools, containerId]) {
        const result = layoutId === containerId ? rootLayout : calculateBpmnAutoLayout(doc.board, layoutId)
        if (!result) continue
        for (const [id, patch] of result.patches) {
          const node = doc.board.nodes[id]
          if (!node || (node.locked && !includeLocked) || !Object.entries(patch).some(([key, value]) => node[key as keyof CanvasNode] !== value)) continue
          const resolved = { ...patch }
          if (!includeLocked && typeof resolved.x === 'number' && typeof resolved.y === 'number' && !isBpmnStructuralNode(node)) {
            let attempts = 0
            while (attempts++ < lockedObstacles.length + 1) {
              const collision = lockedObstacles.find((obstacle) => resolved.x! < obstacle.x + obstacle.width + 18 && resolved.x! + node.width + 18 > obstacle.x && resolved.y! < obstacle.y + obstacle.height + 18 && resolved.y! + node.height + 18 > obstacle.y)
              if (!collision) break
              resolved.y = collision.y + collision.height + 18
            }
          }
          Object.assign(node, resolved)
          node.revision += 1
          layoutMovedNodeIds.add(id)
          changed = true
        }
      }
      const spacing = calculateBpmnSpacingRepair(doc.board, containerId, includeLocked)
      for (const [id, patch] of spacing.patches) {
        Object.assign(doc.board.nodes[id], patch)
        doc.board.nodes[id].revision += 1
        changed = true
      }
      for (const edge of Object.values(doc.board.edges)) {
        if (edge.style.bpmnFlow !== true || !edge.source_node_id || !edge.target_node_id) continue
        if (!managedNodeIds.has(edge.source_node_id) || !managedNodeIds.has(edge.target_node_id)) continue
        if (!layoutMovedNodeIds.has(edge.source_node_id) && !layoutMovedNodeIds.has(edge.target_node_id)) continue
        if (resetManagedEdgeRoute(edge, 'right', 'left')) changed = true
      }
      if (!changed) return false
      commit(previous)
      return true
    },
    autoLayoutOrgChart(containerId) {
      if (doc.board.nodes[containerId]?.locked) return false
      const layout = calculateOrgChartLayout(doc.board, containerId)
      if (!layout) return false
      const previous = boardHistorySnapshot()
      let changed = false
      for (const [id, patch] of orgChartLayoutPatchesWithAttachments(doc.board, layout.patches)) {
        const node = doc.board.nodes[id]
        if (!node || (node.locked && layout.patches.has(id)) || !Object.entries(patch).some(([key, value]) => node[key as keyof CanvasNode] !== value)) continue
        Object.assign(node, patch)
        node.revision += 1
        changed = true
      }
      const managedNodeIds = new Set([containerId, ...nodeDescendants(doc.board, containerId).map((node) => node.id)])
      for (const edge of Object.values(doc.board.edges)) {
        if (edge.style.orgChartReporting !== true || !edge.source_node_id || !edge.target_node_id) continue
        if (!managedNodeIds.has(edge.source_node_id) || !managedNodeIds.has(edge.target_node_id)) continue
        if (resetManagedEdgeRoute(edge, 'bottom', 'top')) changed = true
      }
      if (!changed) return false
      commit(previous)
      return true
    },
    setSelectionLocked(locked) {
      const nodes = [...$selection.get().nodes].map((id) => doc.board.nodes[id]).filter(Boolean)
      if (!nodes.length) return
      const previous = boardHistorySnapshot()
      nodes.forEach((node) => { node.locked = locked; node.revision += 1 })
      commit(previous)
    },
    moveSelectionOrder(direction) {
      const selected = $selection.get().nodes
      const selectedEdges = new Set([...$selection.get().edges].filter((id) => Boolean(doc.board.edges[id])))
      if (!selected.size && !selectedEdges.size) return
      const selectedRoots = [...selected].filter((id) => ![...selected].some((candidate) => candidate !== id && isCanvasNodeAncestor(doc.board, candidate, id)))
      const orderIndex = new Map(doc.board.order.map((id, index) => [id, index]))
      const scopes = new Map<string, Set<ID>>()
      for (const id of selectedRoots) {
        const node = doc.board.nodes[id]
        if (!node) continue
        const key = `${node.layer_index}:${node.parent_node_id || ''}`
        const ids = scopes.get(key) || new Set<ID>()
        ids.add(id)
        scopes.set(key, ids)
      }
      const previous = boardHistorySnapshot()
      let changed = false
      for (const selectedIds of scopes.values()) {
        const first = doc.board.nodes[[...selectedIds][0]]
        if (!first) continue
        const siblings = Object.values(doc.board.nodes)
          .filter((node) => node.layer_index === first.layer_index && node.parent_node_id === first.parent_node_id)
          .sort((left, right) => (Number(left.lift) || 0) - (Number(right.lift) || 0)
            || (orderIndex.get(left.id) ?? 0) - (orderIndex.get(right.id) ?? 0))
        if (siblings.length < 2) {
          if (direction === 'forward' || direction === 'backward') continue
          const layerPeers = Object.values(doc.board.nodes)
            .filter((node) => node.layer_index === first.layer_index && !selectedIds.has(node.id))
          const boundary = layerPeers.length
            ? (direction === 'front'
              ? Math.max(...layerPeers.map((node) => Number(node.lift) || 0))
              : Math.min(...layerPeers.map((node) => Number(node.lift) || 0)))
            : 0
          const lift = direction === 'front' ? boundary + 4 : Math.min(-1, boundary - 4)
          for (const node of siblings) {
            if (node.lift === lift) continue
            node.lift = lift
            node.revision += 1
            changed = true
          }
          continue
        }
        const reordered = [...siblings]
        if (direction === 'front') {
          reordered.splice(0, reordered.length, ...siblings.filter((node) => !selectedIds.has(node.id)), ...siblings.filter((node) => selectedIds.has(node.id)))
        } else if (direction === 'back') {
          reordered.splice(0, reordered.length, ...siblings.filter((node) => selectedIds.has(node.id)), ...siblings.filter((node) => !selectedIds.has(node.id)))
        } else if (direction === 'forward') {
          for (let index = reordered.length - 2; index >= 0; index -= 1) {
            if (selectedIds.has(reordered[index].id) && !selectedIds.has(reordered[index + 1].id)) {
              ;[reordered[index], reordered[index + 1]] = [reordered[index + 1], reordered[index]]
            }
          }
        } else {
          for (let index = 1; index < reordered.length; index += 1) {
            if (selectedIds.has(reordered[index].id) && !selectedIds.has(reordered[index - 1].id)) {
              ;[reordered[index], reordered[index - 1]] = [reordered[index - 1], reordered[index]]
            }
          }
        }
        const liftOffset = direction === 'back' ? -selectedIds.size : 0
        reordered.forEach((node, index) => {
          const lift = index + liftOffset
          if (node.lift === lift) return
          node.lift = lift
          node.revision += 1
          changed = true
        })
      }
      const edgeScopes = new Map<number, Set<ID>>()
      for (const id of selectedEdges) {
        const edge = doc.board.edges[id]
        if (!edge) continue
        const layer = canvasEdgeLayer(doc.board, edge)
        const ids = edgeScopes.get(layer) || new Set<ID>()
        ids.add(id)
        edgeScopes.set(layer, ids)
      }
      for (const [layer, selectedIds] of edgeScopes) {
        const peers = Object.values(doc.board.edges)
          .filter((edge) => canvasEdgeLayer(doc.board, edge) === layer)
          .sort((left, right) => (orderIndex.get(left.id) ?? 0) - (orderIndex.get(right.id) ?? 0))
        if (peers.length < 2) continue
        const reordered = [...peers]
        if (direction === 'front') {
          reordered.splice(0, reordered.length, ...peers.filter((edge) => !selectedIds.has(edge.id)), ...peers.filter((edge) => selectedIds.has(edge.id)))
        } else if (direction === 'back') {
          reordered.splice(0, reordered.length, ...peers.filter((edge) => selectedIds.has(edge.id)), ...peers.filter((edge) => !selectedIds.has(edge.id)))
        } else if (direction === 'forward') {
          for (let index = reordered.length - 2; index >= 0; index -= 1) {
            if (selectedIds.has(reordered[index].id) && !selectedIds.has(reordered[index + 1].id)) {
              ;[reordered[index], reordered[index + 1]] = [reordered[index + 1], reordered[index]]
            }
          }
        } else {
          for (let index = 1; index < reordered.length; index += 1) {
            if (selectedIds.has(reordered[index].id) && !selectedIds.has(reordered[index - 1].id)) {
              ;[reordered[index], reordered[index - 1]] = [reordered[index - 1], reordered[index]]
            }
          }
        }
        if (reordered.every((edge, index) => edge.id === peers[index].id)) continue
        const peerSlots = doc.board.order
          .map((id, index) => doc.board.edges[id] && canvasEdgeLayer(doc.board, doc.board.edges[id]) === layer ? index : -1)
          .filter((index) => index >= 0)
        reordered.forEach((edge, index) => {
          doc.board.order[peerSlots[index]] = edge.id
          if (edge.sort_order === index) return
          edge.sort_order = index
          edge.revision += 1
        })
        changed = true
      }
      if (changed) commit(previous)
    },
    captureDataHistory: () => ({ data: structuredClone(data.snapshot), selection: timelineHistorySelection() }),
    recordDataHistory(previous, timelineIds) {
      const uniqueTimelineIds = [...new Set(timelineIds)]
      const beforeSnapshot = timelineHistorySnapshot(previous.data, uniqueTimelineIds)
      const afterSnapshot = timelineHistorySnapshot(data.snapshot, uniqueTimelineIds)
      const patch = dataHistoryPatch(beforeSnapshot, afterSnapshot)
      if (patchIsEmpty(patch.after)) return
      history.push({
        kind: 'data',
        taskReferences: structuredClone([...new Map([...beforeSnapshot.tasks, ...afterSnapshot.tasks].map((task) => [task.id, task])).values()]),
        before: patch.before,
        after: patch.after,
        timelineIds: uniqueTimelineIds,
        beforeSelection: previous.selection,
        afterSelection: timelineHistorySelection(),
      })
      if (history.length > 60) history.shift()
      future.length = 0
      $dataRevision.set($dataRevision.get() + 1)
    },
    undo() {
      if (history.at(-1)?.kind === 'canonical') return null
      pendingNodeMoveHistory = null
      pendingNodeMoveHistoryToken += 1
      const entry = history.pop()
      if (!entry) return null
      if (entry.kind === 'board') future.push(boardHistorySnapshot())
      else future.push(entry)
      restore(entry)
      return { kind: entry.kind, timelineIds: entry.kind === 'data' ? entry.timelineIds : [] }
    },
    redo() {
      if (future.at(-1)?.kind === 'canonical') return null
      pendingNodeMoveHistory = null
      pendingNodeMoveHistoryToken += 1
      const entry = future.pop()
      if (!entry) return null
      if (entry.kind === 'board') {
        history.push(boardHistorySnapshot())
        restore(entry)
      } else {
        history.push(entry)
        if (entry.kind === 'data') restoreData(entry.after, entry.afterSelection, entry.taskReferences)
      }
      return { kind: entry.kind, timelineIds: entry.kind === 'data' ? entry.timelineIds : [] }
    },
    async preserveHistoryDuring(work) {
      preserveHistory += 1
      try { await work() } finally { preserveHistory -= 1 }
    },
    recordCanonicalHistory(undo, redo) {
      history.push({ kind: 'canonical', undo, redo })
      future.length = 0
      $dataRevision.set($dataRevision.get() + 1)
    },
    replaceDeletionHistory(nodeId, undo, redo) {
      for (let index = history.length; index--;) {
        const entry = history[index]
        if (entry.kind !== 'board' || !entry.board.nodes[nodeId]) continue
        history[index] = { kind: 'canonical', undo, redo }
        future.length = 0
        $dataRevision.set($dataRevision.get() + 1)
        return true
      }
      return false
    },
    async applyCanonicalHistory(direction) {
      const source = direction === 'undo' ? history : future
      const target = direction === 'undo' ? future : history
      const entry = source.at(-1)
      if (entry?.kind !== 'canonical') return false
      preserveHistory += 1
      try { await entry[direction]() } finally { preserveHistory -= 1 }
      source.pop(); target.push(entry)
      $dataRevision.set($dataRevision.get() + 1)
      return true
    },
    canUndo: () => history.length > 0,
    canRedo: () => future.length > 0,
  }

  return {
    doc,
    data,
    $tool,
    $camera,
    $cameraProjection,
    $cameraRevision,
    $selection,
    $nodeEditPreviews,
    $revision,
    $boardLoadRevision,
    $dataRevision,
    $boardName,
    $style,
    $nodeColourDefaults,
    $status,
    $labelEditRequest,
    $treeFolds,
    treeFolds,
    $activeLayer,
    $floorSpacing,
    $layerFade,
    $timelineTaskSelection,
    $timelineTaskSelections,
    $timelineTaskSelectionNodeId,
    $dependencyEditTarget,
    $showDependencies,
    $dependencyVisibility,
    $dbmlRelationshipsVisible,
    $dbmlDiffStatuses,
    $dbmlContractStatuses,
    actions,
  }
}

export function boardFromSnapshot(snapshot: import('../../types').BoardSnapshot): BoardDocument {
  const camera = { ...DEFAULT_CAMERA, ...snapshot.board.camera }
  return {
    id: snapshot.board.id,
    name: snapshot.board.name,
    revision: snapshot.board.revision,
    camera,
    layers: snapshot.board.layers || [],
    nodes: Object.fromEntries(snapshot.nodes.map((node) => [node.id, structuredClone(node)])),
    edges: Object.fromEntries(snapshot.edges.map((edge) => [edge.id, structuredClone(edge)])),
    order: [...snapshot.nodes, ...snapshot.edges]
      .sort((a, b) => a.sort_order - b.sort_order)
      .map((item) => item.id),
  }
}
