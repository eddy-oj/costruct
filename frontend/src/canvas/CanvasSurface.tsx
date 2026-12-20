import { canvasDomOverlayPng } from './canvasDomExport'
import { flushSync } from 'react-dom'
import type { CanvasCaptureOptions } from './canvasExportCapture'
import { forwardRef, lazy, Suspense, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useStore } from '@nanostores/react'
import { api } from '../api'
import { linkedItemId, treeEdges } from './treeLayout'
import { isTreeNodeFolded } from './treeFolding'
import { atom, type ReadableAtom } from 'nanostores'
import type { BoardSnapshot, BoardSummary, Camera, CanvasNode, ContentLink, DefinitionPlacementStatusView, LiveProjectCursor, TaskNotesIntent, TimelineTaskCreationIntent } from '../types'
import { CanvasEngine, prepareCanvasApplication, type CanvasAIRequest } from './engine/CanvasEngine'
import type { CanvasStore } from './engine/store'
import { CanvasWheelInputTracker } from './engine/wheelInput'
import { timelineAutoFitPatch, timelineResizePatch, timelineTableAutoFitPatch, timelineTableResizePatch, type TimelineResizeAxis } from './timelineResize'
import { cameraMatrixAt, cameraProjectionIsAffine, cameraWithCommittedScreenPan, cameraWithGroundPan, createCameraProjector, cssCameraPlane } from './cameraTransform'
import { useTheme } from '../theme/ThemeProvider'
import { createAppTheme, type CanvasThemeColors } from '../theme/costructTheme'
import { selectionForObjectClick } from './engine/objectSelection'
import type { DuplicatedModelObject } from './engine/canvasClipboard'
import type { ModelObjectTimelineDropTarget } from '../timeline/modelObjectDrop'
import { DEFAULT_FLOW_ANIMATION_PREFERENCES, type FlowAnimationPreferences } from './flowAnimationPreferences'
import { DEFAULT_CONNECTOR_SNAPPING_PREFERENCES, type ConnectorSnappingPreferences } from './connectorSnapping'
import type { CanvasViewMode } from './viewModePreference'
import { CANVAS_SCENE_BUDGET, envelopeIntersectsViewport, projectedNodeEnvelope } from './engine/sceneBudget'
import { localExtentThroughVisibleEnd, stickyScrollbarGeometry, visibleLocalExtent, type StickyRailRect, type StickyScrollbarGeometry } from './timelineStickyScrollbars'
import { timelineStickyHeaderOffset } from './timelineStickyHeaders'
import { canvasEdgeLayer, canvasLayer, canvasLayerCount, isCanvasEdgeHidden, isCanvasLayerHidden } from './layers'
import { nodeVisualSize, timelineVisualGeometry } from '../timeline/visualGeometry'
import { activityHeight, inclusiveDays, layoutLanes, resolveRange, TIMELINE_GEOMETRY, xFromDate } from '../timeline/geometry'
import type { CanvasFindTarget } from './canvasFind'
import { CANVAS_SHAPE_DRAG_TYPE, isCanvasPaletteShape } from './canvasShapeDrag'
import { DEFAULT_TIMELINE_APPEARANCE_PREFERENCES, type TimelineAppearancePreferences } from '../timeline/appearancePreferences'
import { normalizeImageCrop, type ImageCrop } from './imageCrop'
import type { ProjectColourPreset } from './exportSettings'
import { contentLinkTitle, contentLinks } from '../contentLinks'
import { openContentLink } from './contentLinkNavigation'
import { useDialogs } from '../dialogs/DialogProvider'
import type { DbmlLayoutMode } from '../dbml/canvas'
import { laneActorAccessibleDescription, laneActorApplicationRoleLabel, laneActorBinding, laneApplicationRoleName, laneApplicationRoleUsageLabel, sortedLaneApplicationRoles } from './bpmnLaneActorBinding'
import { agentActivityAccessibleDescription, agentActivityBinding, agentClassificationLabel } from './bpmnAgentActivityBinding'
import { bpmnParticipantBoundaryLabel, nodeDescendants, type BpmnEditTarget } from './bpmn'
import { BpmnContainerIndicators } from './BpmnContainerIndicators'
import './CanvasSurface.css'

const EMPTY_REMOTE_CURSOR_STORE = atom<LiveProjectCursor[]>([])

const SelectionToolbar = lazy(() => import('./SelectionToolbar').then((module) => ({ default: module.SelectionToolbar })))
const ImageCropEditor = lazy(() => import('./ImageCropEditor'))
const ContentLinkDialog = lazy(() => import('./ContentLinkDialog').then((module) => ({ default: module.ContentLinkDialog })))
const ItemPickerDialog = lazy(() => import('./ItemPickerDialog').then((module) => ({ default: module.ItemPickerDialog })))
const MAXIMISED_TIMELINE_DIVIDER = 14
const MIN_MAXIMISED_TIMELINE_HEIGHT = 240
const MIN_MAXIMISED_TABLE_HEIGHT = 180
const maximisedTimelineTableRatios = new Map<string, number>()

if (typeof navigator === 'undefined' || !navigator.userAgent.includes('jsdom')) prepareCanvasApplication()

const clamp = (value: number, minimum: number, maximum: number) => Math.min(maximum, Math.max(minimum, value))

interface Props {
  store: CanvasStore
  snapshot: BoardSnapshot
  definitionPlacementStatuses?: Record<string, DefinitionPlacementStatusView>
  canEditTimeline?: boolean
  onScheduleMove: (timelineId: string, itemId: string, dayDelta: number, edge: 'move' | 'start' | 'finish', laneId?: string, stackIndex?: number) => void
  onDeleteTimelineTask: (timelineId: string, itemIds: string[]) => void
  onEditTimelineLaneLabel?: (laneId: string) => void
  onRemoveTimelineLane?: (laneId: string) => void
  onReorderTimelineLane?: (timelineId: string, laneId: string, targetLaneId: string, position: 'before' | 'after') => void
  onDependencyPick: (timelineId: string, predecessorId: string, successorId: string) => void
  onTimelineTaskStatusChange: (taskId: string, status: string) => void
  onTimelineTaskTypeChange: (taskId: string, isMilestone: boolean) => void
  onTimelineTaskAppearanceChange?: (taskId: string, metadataValues: Record<string, unknown>) => void
  onOpenTimelineTaskNotes?: (taskId: string, intent: TaskNotesIntent) => void
  onManageTimelineTaskDependencies: (timelineTaskId: string) => void
  onAssignTimelineTask: (taskId: string) => void
  onCreateTimelineTask?: (intent: TimelineTaskCreationIntent) => void
  onTimelineBranchToggle?: (timelineTaskId: string) => void
  timelineBranchStates?: Record<string, boolean>
  timelineLaneHierarchyFilters?: Record<string, import('../types').TimelineLaneHierarchyFilter>
  timelineContextTaskIds?: ReadonlySet<string>
  timelineOutlineCodes?: ReadonlyMap<string, string>
  onCreateBpmnPoolFromLanes?: (laneIds: string[]) => void
  onAddBpmnContent?: (containerId: string) => void
  onEditBpmnElement?: (nodeId: string, target?: BpmnEditTarget) => void
  onRenameBpmnElement?: (nodeId: string, name: string) => void
  onAddBpmnLane?: (containerId: string) => void
  onRepairBpmnSpacing?: (processId: string) => void
  onAutoLayoutBpmn?: (containerId: string) => void
  onOpenBpmnControls?: (processId: string, nodeId?: string, controlId?: string) => void
  onValidateBpmn?: (processId: string) => void
  onExportBpmn?: (processId: string) => void
  onExportBpmnPdf?: (processId: string) => void
  onAddOrgChartRole?: (nodeId: string) => void
  onAutoLayoutOrgChart?: (nodeId: string) => void
  onOpenDbml?: (databaseId: string, nodeId?: string, view?: 'source' | 'metadata' | 'instances') => void
  onOpenSharedStructure?: (tableNodeId: string) => void
  onOpenDbmlTableInstances?: (tableId: string) => void
  onAutoLayoutDbml?: (databaseId: string, mode: DbmlLayoutMode) => void
  onIsolateDbmlTable?: (tableId: string) => void
  onCreateDbmlGroup?: (tables: CanvasNode[]) => void
  onEditDbmlGroup?: (group: CanvasNode) => void
  onDissolveDbmlGroup?: (group: CanvasNode) => void
  onRemoveDbmlTableFromGroup?: (table: CanvasNode) => void
  onToggleDbmlGroup?: (group: CanvasNode) => void
  collapsedDbmlGroupIds?: ReadonlySet<string>
  onDbmlTableGroupDrop?: (table: CanvasNode, target: CanvasNode, position?: { x: number; y: number }) => void
  onAskOrAddWithAI?: (request: CanvasAIRequest) => void
  onInsertAt?: (point: { x: number; y: number }) => void
  onCreateItemAt?: (point: { x: number; y: number }) => void
  onCreateCombinedTimelineView?: (nodes: CanvasNode[]) => void
  onManageCombinedTimelineView?: (node: CanvasNode) => void
  onCanvasItemDropOnTimeline?: (node: CanvasNode, target: ModelObjectTimelineDropTarget) => void
  onChooseCanvasItemDrop?: (sources: readonly CanvasNode[], target: CanvasNode) => Promise<'attach' | 'child' | 'separate' | null>
  onConfirmCanvasItemTimelineDrop?: (source: CanvasNode, timeline: CanvasNode) => Promise<boolean>
  onNameVisualGroup?: (group: CanvasNode) => void
  onViewRelationships?: (nodeId: string) => void
  onEditItem?: (modelObjectId: string, nodeId?: string) => void
  onChangeItem?: (nodeId: string) => void
  onChangeDatabaseRecord?: (nodeId: string) => void
  onOpenBoardReference?: (boardId: string, nodeId?: string) => void
  contentLinkBoards?: BoardSummary[]
  onTaskDrop?: (taskId: string, target: { timelineId: string; laneId: string | null; date: string }) => void
  onAssignmentDrop: (taskId: string, responsibility: string) => void
  onExternalFileDrop?: (files: File[], point: { x: number; y: number }) => void
  onCanvasClick?: (point: { x: number; y: number }) => boolean
  onUndo?: () => void
  onRedo?: () => void
  onDuplicateModelObjects?: (ids: string[]) => Promise<Record<string, DuplicatedModelObject>>
  placementActive?: boolean
  timelineOverlays?: TimelineOverlaySpec[]
  flowAnimation?: FlowAnimationPreferences
  timelineAppearance?: TimelineAppearancePreferences
  connectorSnapping?: ConnectorSnappingPreferences
  onViewModeChange?: (mode: CanvasViewMode) => void
  projectColourPresets?: ProjectColourPreset[]
  onAddProjectColourPreset?: (colour: string) => void
  remoteCursorStore?: ReadableAtom<LiveProjectCursor[]>
  onLiveCursorMove?: (point: { x: number; y: number; layerIndex: number } | null) => void
  onInteractiveReady?: () => void
}

export interface TimelineOverlaySpec {
  node: CanvasNode
  chartHeight: number
  contentWidth: number
  contentChartWidth: number
  contentChartHeight: number
  contentTableHeight: number
  renderedWidth: number
  tableHeight: number
  header: ReactNode
  table?: ReactNode
  body?: ReactNode
  onCreateTask?: () => void
  onFoldInView?: () => void
  onManageView?: () => void
}

export interface CanvasSurfaceHandle {
  exportPng(): void
  captureExportPng(options: CanvasCaptureOptions, themeOverride?: CanvasThemeColors): Promise<Blob>
  captureViewportPng(disableEdgeAnimation?: boolean, themeOverride?: CanvasThemeColors): Promise<Blob>
  maximiseTimeline(nodeId: string): void
  restoreTimeline(): void
  revealFindTarget(target: CanvasFindTarget): void
  resolveCanvasPoint(clientX: number, clientY: number): { x: number; y: number } | null
  getViewportSize(): { width: number; height: number } | null
  getVisibleNodeIds(): string[]
  resolveCanvasDrop(clientX: number, clientY: number): { point: { x: number; y: number }; targetNodeId: string | null } | null
  resolveTimelineDrop(clientX: number, clientY: number): { timelineId: string; laneId: string | null; date: string } | null
  resolveTimelineTaskDrop(clientX: number, clientY: number): string | null
  revealTimelineTaskInTable(timelineNodeId: string, timelineTaskId: string): void
}

interface MiddlePanState {
  pointerId: number
  startClientX: number
  startClientY: number
  lastClientX: number
  lastClientY: number
  nextClientX: number
  nextClientY: number
  panX: number
  panY: number
  nextPanX: number
  nextPanY: number
}

function applyMiddlePan(store: CanvasStore, stage: HTMLDivElement, pan: MiddlePanState) {
  const camera = store.$camera.get()
  if (!cameraProjectionIsAffine(camera)) {
    const bounds = stage.getBoundingClientRect()
    store.actions.updateCamera(cameraWithGroundPan(camera, {
      width: stage.clientWidth,
      height: stage.clientHeight,
    }, {
      x: pan.lastClientX - bounds.left,
      y: pan.lastClientY - bounds.top,
    }, {
      x: pan.nextClientX - bounds.left,
      y: pan.nextClientY - bounds.top,
    }))
    pan.lastClientX = pan.nextClientX
    pan.lastClientY = pan.nextClientY
    return
  }
  store.actions.updateCamera({ panX: pan.nextPanX, panY: pan.nextPanY })
}

type AccessibleCanvasObject =
  | { kind: 'node'; id: string; label: string; layer: number; node: CanvasNode }
  | { kind: 'edge'; id: string; label: string; layer: number }

function scenarioProcessAccessibleContext(node: CanvasNode) {
  if (!node.payload.scenarioProcess || typeof node.payload.scenarioProcess !== 'object') return ''
  const process = node.payload.scenarioProcess as Record<string, unknown>
  const phase = process.phase === 'setup' ? 'Setup' : process.phase === 'execution' ? 'Execute' : process.phase === 'wind-down' ? 'Wind down' : ''
  const status = typeof process.mapStatusLabel === 'string' ? process.mapStatusLabel : ''
  return `${phase ? `, phase ${phase}` : ''}${status ? `, map status ${status}` : ''}`
}

function accessibleCanvasObjects(store: CanvasStore, definitionStatuses: Record<string, DefinitionPlacementStatusView> = {}): AccessibleCanvasObject[] {
  const board = store.doc.board
  const activeLayer = store.$activeLayer.get()
  const nodes = board.order
    .map((id) => board.nodes[id])
    .filter((node): node is CanvasNode => Boolean(node) && node.layer_index === activeLayer && !node.hidden && !isCanvasLayerHidden(board, node.layer_index))
    .map((node) => ({
      kind: 'node' as const,
      id: node.id,
      label: `${node.label.text?.trim() || node.node_type}${scenarioProcessAccessibleContext(node)}${node.node_type === 'bpmnContainer' && bpmnParticipantBoundaryLabel(node) !== node.label.text?.trim() ? `, pool ${bpmnParticipantBoundaryLabel(node)}` : ''}${definitionStatuses[node.id] && definitionStatuses[node.id].status !== 'current' ? `, source status ${definitionStatuses[node.id].status.replaceAll('_', ' ')}` : ''}`,
      layer: node.layer_index,
      node,
    }))
  const edges = Object.values(board.edges)
    .filter((edge) => canvasEdgeLayer(board, edge) === activeLayer && !isCanvasEdgeHidden(board, edge))
    .sort((left, right) => left.sort_order - right.sort_order || left.id.localeCompare(right.id))
    .map((edge) => ({
      kind: 'edge' as const,
      id: edge.id,
      label: (typeof edge.style.accessibleLabel === 'string' ? edge.style.accessibleLabel.trim() : '') || edge.label.trim() || 'Unlabelled connection',
      layer: canvasEdgeLayer(board, edge),
    }))
  return [...nodes, ...edges]
}

function accessibleObjectDescription(item: AccessibleCanvasObject, index: number, total: number) {
  const type = item.kind === 'node' ? item.node.node_type : 'connection'
  return `${index + 1} of ${total}: ${item.label}, ${type}, layer ${item.layer + 1}`
}

function edgeFindCentre(store: CanvasStore, edgeId: string) {
  const board = store.doc.board
  const edge = board.edges[edgeId]
  if (!edge) return null
  const endpoint = (nodeId: string | null, fallback: { x?: number; y?: number }) => {
    const node = nodeId ? board.nodes[nodeId] : null
    if (!node) return Number.isFinite(fallback.x) && Number.isFinite(fallback.y) ? { x: fallback.x!, y: fallback.y! } : null
    const size = nodeVisualSize(node, store.data.snapshot, store.doc.board)
    return { x: node.x + size.width / 2, y: node.y + size.height / 2 }
  }
  const points = [
    endpoint(edge.source_node_id, edge.source),
    ...edge.waypoints,
    endpoint(edge.target_node_id, edge.target),
  ].filter((point): point is { x: number; y: number } => point !== null && Number.isFinite(point.x) && Number.isFinite(point.y))
  if (!points.length) return null
  if (points.length === 1) return points[0]
  const lengths = points.slice(1).map((point, index) => Math.hypot(point.x - points[index].x, point.y - points[index].y))
  const total = lengths.reduce((sum, length) => sum + length, 0)
  if (!total) return points[0]
  let traversed = 0
  for (let index = 0; index < lengths.length; index += 1) {
    const length = lengths[index]
    if (traversed + length >= total / 2) {
      const ratio = (total / 2 - traversed) / length
      return {
        x: points[index].x + (points[index + 1].x - points[index].x) * ratio,
        y: points[index].y + (points[index + 1].y - points[index].y) * ratio,
      }
    }
    traversed += length
  }
  return points.at(-1)!
}

function timelineFindScrollPatch(store: CanvasStore, node: CanvasNode, target: Extract<CanvasFindTarget, { kind: 'timelineTask' | 'timelineLane' }>) {
  if (node.node_type !== 'timeline') return null
  const snapshot = store.data.snapshot
  const timelineId = String(node.payload.timelineId || '')
  const timeline = snapshot.timelines.find((item) => item.id === timelineId)
  const visual = timelineVisualGeometry(node, snapshot)
  if (!timeline || !visual) return null
  const schedules = snapshot.timelineTasks.filter((item) => item.timeline_id === timelineId)
  const lanes = snapshot.lanes.filter((item) => item.timeline_id === timelineId).sort((left, right) => left.sort_order - right.sort_order)
  const layouts = layoutLanes(lanes, schedules)
  const task = target.kind === 'timelineTask' ? schedules.find((item) => item.id === target.timelineTaskId) : null
  const laneId = target.kind === 'timelineLane' ? target.timelineLaneId : task?.lane_id
  const lane = layouts.find((layout) => layout.lane.id === laneId)
  if (!lane) return null

  const currentX = Math.max(0, Number(node.payload.timelineScrollX) || 0)
  const currentY = Math.max(0, Number(node.payload.timelineScrollY) || 0)
  let timelineScrollX = currentX
  let timelineScrollY = currentY
  if (task) {
    const range = resolveRange(timeline, schedules, new Set(snapshot.tasks.filter((item) => item.is_milestone).map((item) => item.id)))
    const taskModel = snapshot.tasks.find((item) => item.id === task.task_id)
    const barHeight = activityHeight(lane.lane.base_height)
    const targetLeft = xFromDate(range.start, task.start_date, visual.dayWidth)
    const targetWidth = taskModel?.is_milestone ? barHeight : inclusiveDays(task.start_date, task.finish_date) * visual.dayWidth
    const visibleLeft = currentX + TIMELINE_GEOMETRY.labelGutter
    const visibleRight = currentX + visual.width
    if (targetLeft < visibleLeft + 12) timelineScrollX = Math.max(0, targetLeft - TIMELINE_GEOMETRY.labelGutter - 12)
    else if (targetLeft + targetWidth > visibleRight - 12) timelineScrollX = targetLeft + targetWidth - visual.width + 12
    const targetTop = lane.y + Math.max(7, Math.round((lane.lane.base_height - barHeight) / 2)) + task.stack_index * (barHeight + TIMELINE_GEOMETRY.stackGap)
    const targetBottom = targetTop + barHeight
    if (targetTop < currentY + TIMELINE_GEOMETRY.headerHeight + 8) timelineScrollY = Math.max(0, targetTop - TIMELINE_GEOMETRY.headerHeight - 8)
    else if (targetBottom > currentY + visual.chartHeight - 8) timelineScrollY = targetBottom - visual.chartHeight + 8
  } else {
    if (lane.y < currentY + TIMELINE_GEOMETRY.headerHeight + 8) timelineScrollY = Math.max(0, lane.y - TIMELINE_GEOMETRY.headerHeight - 8)
    else if (lane.y + lane.height > currentY + visual.chartHeight - 8) timelineScrollY = lane.y + lane.height - visual.chartHeight + 8
  }
  timelineScrollX = Math.min(Math.max(0, visual.contentChartWidth - visual.width), Math.max(0, timelineScrollX))
  timelineScrollY = Math.min(Math.max(0, visual.contentChartHeight - visual.chartHeight), Math.max(0, timelineScrollY))
  if (timelineScrollX === currentX && timelineScrollY === currentY) return null
  return { ...node.payload, timelineScrollX, timelineScrollY }
}

function timelineVisibleInsets(matrix: ReturnType<typeof cameraMatrixAt>, width: number, viewportWidth: number): CSSProperties {
  if (matrix.a <= 0.001 || viewportWidth <= 0) return {}
  const screenLeft = matrix.e
  const screenRight = matrix.e + matrix.a * width
  const left = Math.min(width, Math.max(0, -screenLeft / matrix.a))
  const right = Math.min(width, Math.max(0, (screenRight - viewportWidth) / matrix.a))
  return {
    '--timeline-visible-left': `${left}px`,
    '--timeline-visible-right': `${right}px`,
  } as CSSProperties
}

function timelineProjectionHeight(camera: ReturnType<CanvasStore['$camera']['get']>, node: CanvasNode, floorSpacing: number) {
  return camera.pitch < Math.PI / 2 - .02 ? node.layer_index * floorSpacing + (Number(node.lift) || 0) : 0
}

function beginTimelineHeaderDrag(
  event: React.PointerEvent<HTMLDivElement>,
  store: CanvasStore,
  node: CanvasNode,
  viewport: { width: number; height: number },
  floorSpacing: number,
) {
  if (event.button !== 0 || node.layer_index !== store.$activeLayer.get() || store.$tool.get() !== 'select') return
  const target = event.target as Element
  if (target.closest('button,input,select,label,summary,a,[role="separator"]')) return
  event.preventDefault()
  event.stopPropagation()
  store.actions.setTimelineTaskSelection([])
  const next = selectionForObjectClick(store.$selection.get(), 'node', node.id, {
    toggle: event.ctrlKey || event.metaKey,
    additive: event.shiftKey,
  })
  store.actions.setSelection(next.nodes, next.edges)
  if (node.locked || !next.nodes.has(node.id)) return
  const height = timelineProjectionHeight(store.$camera.get(), node, floorSpacing)
  const origin = createCameraProjector(store.$camera.get(), viewport).unproject(event.clientX, event.clientY, height)
  if (!origin) return
  const starts = [...next.nodes]
    .map((id) => store.doc.board.nodes[id])
    .filter((candidate) => candidate && !candidate.locked)
    .map((candidate) => ({ id: candidate.id, x: candidate.x, y: candidate.y }))
  const dragTarget = event.currentTarget
  dragTarget.setPointerCapture?.(event.pointerId)

  const move = (moveEvent: PointerEvent) => {
    const world = createCameraProjector(store.$camera.get(), viewport).unproject(moveEvent.clientX, moveEvent.clientY, height)
    if (world) store.actions.moveNodes(starts.map((start) => ({ id: start.id, x: start.x + world.x - origin.x, y: start.y + world.y - origin.y })), true)
  }
  const finish = () => {
    dragTarget.removeEventListener('pointermove', move)
    dragTarget.removeEventListener('pointerup', finish)
    dragTarget.removeEventListener('pointercancel', finish)
    if (dragTarget.hasPointerCapture?.(event.pointerId)) dragTarget.releasePointerCapture(event.pointerId)
  }
  dragTarget.addEventListener('pointermove', move)
  dragTarget.addEventListener('pointerup', finish)
  dragTarget.addEventListener('pointercancel', finish)
}

function TimelineResizeHandles({ store, node, renderedWidth, chartHeight, contentWidth, contentChartHeight, tableSelected }: { store: CanvasStore; node: CanvasNode; renderedWidth: number; chartHeight: number; contentWidth: number; contentChartHeight: number; tableSelected: boolean }) {
  const projection = useStore(store.$cameraProjection)
  const selection = useStore(store.$selection)
  const canvasDataRevision = useStore(store.$dataRevision)
  const floorSpacing = useStore(store.$floorSpacing)
  useStore(store.$revision)
  const ref = useRef<HTMLDivElement>(null)
  const [viewport, setViewport] = useState({ width: 0, height: 0 })
  const selected = selection.nodes.has(node.id)

  useEffect(() => {
    const stage = ref.current?.closest('.canvas-stage') as HTMLElement | null
    if (!stage) return
    const update = () => setViewport({ width: stage.clientWidth, height: stage.clientHeight })
    const observer = new ResizeObserver(update)
    observer.observe(stage); update()
    return () => observer.disconnect()
  }, [selected])

  if (!selected || tableSelected || node.locked) return null

  const camera = { ...projection, panX: 0, panY: 0 }
  const { a, b, c, d, e, f } = cameraMatrixAt(camera, viewport, node.x, node.y, timelineProjectionHeight(camera, node, floorSpacing))

  const beginResize = (event: React.PointerEvent<HTMLButtonElement>, axis: TimelineResizeAxis) => {
    event.preventDefault()
    event.stopPropagation()
    if (event.detail > 1) return
    event.currentTarget.setPointerCapture(event.pointerId)
    const target = event.currentTarget
    const startClientX = event.clientX
    const startClientY = event.clientY
    const startWidth = renderedWidth
    const startChartHeight = chartHeight
    const determinant = a * d - b * c

    const move = (moveEvent: PointerEvent) => {
      const screenX = moveEvent.clientX - startClientX
      const screenY = moveEvent.clientY - startClientY
      const worldX = determinant ? (d * screenX - c * screenY) / determinant : 0
      const worldY = determinant ? (-b * screenX + a * screenY) / determinant : 0
      store.actions.updateNode(node.id, timelineResizePatch(node, axis, startWidth, startChartHeight, worldX, worldY), true)
    }
    const finish = () => {
      target.removeEventListener('pointermove', move)
      target.removeEventListener('pointerup', finish)
      target.removeEventListener('pointercancel', finish)
    }
    target.addEventListener('pointermove', move)
    target.addEventListener('pointerup', finish)
    target.addEventListener('pointercancel', finish)
  }

  const fitContents = (event: React.MouseEvent<HTMLButtonElement>) => {
    event.preventDefault()
    event.stopPropagation()
    store.actions.updateNode(node.id, timelineAutoFitPatch(node, contentWidth, contentChartHeight), true)
  }

  const style = { width: renderedWidth, height: chartHeight, transform: cssCameraPlane(camera, viewport, node.x, node.y, renderedWidth, chartHeight, timelineProjectionHeight(camera, node, floorSpacing)) }
  return <div ref={ref} className="timeline-resize-controls" style={style} aria-label="Timeline container resize controls">
    <button type="button" className="timeline-resize-handle timeline-resize-handle--width" aria-label="Resize timeline container width; double-click to fit contents" onPointerDown={(event) => beginResize(event, 'width')} onDoubleClick={fitContents}><span className="timeline-resize-tooltip" role="tooltip">Double-click to fit contents</span></button>
    <button type="button" className="timeline-resize-handle timeline-resize-handle--height" aria-label="Resize timeline container height; double-click to fit contents" onPointerDown={(event) => beginResize(event, 'height')} onDoubleClick={fitContents}><span className="timeline-resize-tooltip" role="tooltip">Double-click to fit contents</span></button>
    <button type="button" className="timeline-resize-handle timeline-resize-handle--both" aria-label="Resize timeline container width and height; double-click to fit contents" onPointerDown={(event) => beginResize(event, 'both')} onDoubleClick={fitContents}><span className="timeline-resize-tooltip" role="tooltip">Double-click to fit contents</span></button>
  </div>
}

function TimelineTableResizeHandles({ store, node, renderedWidth, chartHeight, tableHeight, contentTableHeight, tableSelected }: { store: CanvasStore; node: CanvasNode; renderedWidth: number; chartHeight: number; tableHeight: number; contentTableHeight: number; tableSelected: boolean }) {
  const projection = useStore(store.$cameraProjection)
  const floorSpacing = useStore(store.$floorSpacing)
  const selection = useStore(store.$selection)
  useStore(store.$revision)
  const ref = useRef<HTMLDivElement>(null)
  const [viewport, setViewport] = useState({ width: 0, height: 0 })

  useEffect(() => {
    const stage = ref.current?.closest('.canvas-stage') as HTMLElement | null
    if (!stage) return
    const update = () => setViewport({ width: stage.clientWidth, height: stage.clientHeight })
    const observer = new ResizeObserver(update)
    observer.observe(stage); update()
    return () => observer.disconnect()
  }, [tableSelected])

  if (!tableSelected || !selection.nodes.has(node.id) || node.locked || tableHeight <= 0) return null
  const camera = { ...projection, panX: 0, panY: 0 }
  const { a, b, c, d, e, f } = cameraMatrixAt(camera, viewport, node.x, node.y + chartHeight + 2, timelineProjectionHeight(camera, node, floorSpacing))

  const beginResize = (event: React.PointerEvent<HTMLButtonElement>) => {
    event.preventDefault()
    event.stopPropagation()
    if (event.detail > 1) return
    event.currentTarget.setPointerCapture(event.pointerId)
    const target = event.currentTarget
    const startClientX = event.clientX
    const startClientY = event.clientY
    const determinant = a * d - b * c
    const move = (moveEvent: PointerEvent) => {
      const screenX = moveEvent.clientX - startClientX
      const screenY = moveEvent.clientY - startClientY
      const worldY = determinant ? (-b * screenX + a * screenY) / determinant : 0
      store.actions.updateNode(node.id, timelineTableResizePatch(node, tableHeight, worldY), true)
    }
    const finish = () => {
      target.removeEventListener('pointermove', move)
      target.removeEventListener('pointerup', finish)
      target.removeEventListener('pointercancel', finish)
    }
    target.addEventListener('pointermove', move)
    target.addEventListener('pointerup', finish)
    target.addEventListener('pointercancel', finish)
  }

  const fitContents = (event: React.MouseEvent<HTMLButtonElement>) => {
    event.preventDefault()
    event.stopPropagation()
    store.actions.updateNode(node.id, timelineTableAutoFitPatch(node, contentTableHeight), true)
  }

  return <div ref={ref} className="timeline-table-resize-controls" style={{ width: renderedWidth, height: tableHeight, transform: cssCameraPlane(camera, viewport, node.x, node.y + chartHeight + 2, renderedWidth, tableHeight, timelineProjectionHeight(camera, node, floorSpacing)) }} aria-label="Timeline table resize controls">
    <button type="button" className="timeline-resize-handle timeline-table-resize-handle timeline-table-resize-handle--left" aria-label="Resize timeline table height from bottom left; double-click to fit rows" onPointerDown={beginResize} onDoubleClick={fitContents}><span className="timeline-resize-tooltip" role="tooltip">Double-click to fit rows</span></button>
    <button type="button" className="timeline-resize-handle timeline-table-resize-handle timeline-table-resize-handle--middle" aria-label="Resize timeline table height from bottom middle; double-click to fit rows" onPointerDown={beginResize} onDoubleClick={fitContents}><span className="timeline-resize-tooltip" role="tooltip">Double-click to fit rows</span></button>
    <button type="button" className="timeline-resize-handle timeline-table-resize-handle timeline-table-resize-handle--right" aria-label="Resize timeline table height from bottom right; double-click to fit rows" onPointerDown={beginResize} onDoubleClick={fitContents}><span className="timeline-resize-tooltip" role="tooltip">Double-click to fit rows</span></button>
  </div>
}

interface MaximisedTimelineLayout {
  width: number
  height: number
  chartHeight: number
  tableHeight: number
  onTableHeightChange: (height: number) => void
  onResetSplit: () => void
  onRestore: () => void
}

function TimelineMaximisedDivider({ layout }: { layout: MaximisedTimelineLayout }) {
  const start = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return
    event.preventDefault()
    event.stopPropagation()
    const startY = event.clientY
    const startHeight = layout.tableHeight
    const target = event.currentTarget
    target.setPointerCapture?.(event.pointerId)
    target.classList.add('is-resizing')
    document.body.classList.add('is-resizing-timeline-dock')
    const move = (moveEvent: PointerEvent) => layout.onTableHeightChange(startHeight - (moveEvent.clientY - startY))
    const finish = () => {
      target.classList.remove('is-resizing')
      document.body.classList.remove('is-resizing-timeline-dock')
      target.removeEventListener('pointermove', move)
      target.removeEventListener('pointerup', finish)
      target.removeEventListener('pointercancel', finish)
      if (target.hasPointerCapture?.(event.pointerId)) target.releasePointerCapture(event.pointerId)
    }
    target.addEventListener('pointermove', move)
    target.addEventListener('pointerup', finish)
    target.addEventListener('pointercancel', finish)
  }
  return <div
    className="timeline-maximised-divider"
    style={{ top: layout.chartHeight }}
    role="separator"
    aria-label="Resize timeline table dock"
    aria-orientation="horizontal"
    aria-valuemin={MIN_MAXIMISED_TABLE_HEIGHT}
    aria-valuemax={Math.max(MIN_MAXIMISED_TABLE_HEIGHT, layout.height - MAXIMISED_TIMELINE_DIVIDER - MIN_MAXIMISED_TIMELINE_HEIGHT)}
    aria-valuenow={Math.round(layout.tableHeight)}
    tabIndex={0}
    onPointerDown={start}
    onDoubleClick={layout.onResetSplit}
    onKeyDown={(event) => {
      if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return
      event.preventDefault()
      layout.onTableHeightChange(layout.tableHeight + (event.key === 'ArrowUp' ? 16 : -16))
    }}
  ><i /></div>
}

function TimelineObjectFrame({ store, node, chartHeight, contentChartHeight, renderedWidth, contentChartWidth, tableHeight, header, body, table, editable, onCreateTask, onFoldInView, onManageView, onSelectContainer, onSelectTable, maximised }: { store: CanvasStore; node: CanvasNode; chartHeight: number; contentChartHeight: number; renderedWidth: number; contentChartWidth: number; tableHeight: number; header: ReactNode; body?: ReactNode; table?: ReactNode; editable: boolean; onCreateTask?: () => void; onFoldInView?: () => void; onManageView?: () => void; onSelectContainer: () => void; onSelectTable: () => void; maximised?: MaximisedTimelineLayout }) {
  const projection = useStore(store.$cameraProjection)
  const floorSpacing = useStore(store.$floorSpacing)
  const canvasSelection = useStore(store.$selection)
  const timelineTaskSelection = useStore(store.$timelineTaskSelection)
  useStore(store.$revision)
  useStore(store.$cameraRevision)
  const ref = useRef<HTMLDivElement>(null)
  const headerMenuRef = useRef<HTMLDivElement>(null)
  const [headerCreationMenu, setHeaderCreationMenu] = useState<{ x: number; y: number; layeringOpen: boolean } | null>(null)
  const [viewport, setViewport] = useState({ width: 0, height: 0 })
  useEffect(() => {
    const stage = ref.current?.closest('.canvas-stage') as HTMLElement | null
    if (!stage) return
    const update = () => setViewport({ width: stage.clientWidth, height: stage.clientHeight })
    const observer = new ResizeObserver(update)
    observer.observe(stage); update()
    return () => observer.disconnect()
  }, [])
  const camera = { ...projection, panX: 0, panY: 0 }
  const { a, b, c, d, e, f } = cameraMatrixAt(camera, viewport, node.x, node.y, timelineProjectionHeight(camera, node, floorSpacing))
  const displayWidth = maximised?.width || renderedWidth
  const displayChartHeight = maximised?.chartHeight || chartHeight
  const displayTableHeight = maximised?.tableHeight ?? tableHeight
  const totalHeight = maximised?.height || displayChartHeight + (displayTableHeight ? displayTableHeight + 2 : 0)
  const pan = store.$camera.get()
  const drag = (event: React.PointerEvent<HTMLDivElement>) => beginTimelineHeaderDrag(event, store, node, viewport, floorSpacing)
  useEffect(() => {
    if (!headerCreationMenu) return
    headerMenuRef.current?.querySelector<HTMLButtonElement>('button')?.focus()
    const outside = (event: PointerEvent) => {
      if (!headerMenuRef.current?.contains(event.target as Node)) setHeaderCreationMenu(null)
    }
    const keydown = (event: KeyboardEvent) => { if (event.key === 'Escape') setHeaderCreationMenu(null) }
    const close = () => setHeaderCreationMenu(null)
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', keydown)
    window.addEventListener('resize', close)
    window.addEventListener('scroll', close, true)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('keydown', keydown)
      window.removeEventListener('resize', close)
      window.removeEventListener('scroll', close, true)
    }
  }, [headerCreationMenu])
  useEffect(() => setHeaderCreationMenu(null), [canvasSelection, timelineTaskSelection])
  useEffect(() => {
    const frame = ref.current
    const stage = frame?.closest('.canvas-stage') as HTMLElement | null
    const overlayViewport = frame?.closest('.timeline-overlay-viewport')
    if (!frame || !stage) return
    let animationFrame = 0
    const update = () => {
      if (animationFrame) return
      animationFrame = requestAnimationFrame(() => {
        animationFrame = 0
        const viewportRect = stage.getBoundingClientRect()
        const frameRect = frame.getBoundingClientRect()
        const chartRegion = frame.querySelector<HTMLElement>(':scope > .timeline-object-chart-region')
        const tableRegion = frame.querySelector<HTMLElement>(':scope > .timeline-object-table')
        const headerElement = frame.querySelector<HTMLElement>(':scope > .timeline-object-header')
        const tableHeader = tableRegion?.querySelector<HTMLElement>('.timeline-table__title') || null
        const scaleY = Math.abs(d) > .001 ? Math.abs(d) : Math.max(.001, frameRect.height / Math.max(1, totalHeight))
        const chartBottom = chartRegion?.getBoundingClientRect().bottom ?? frameRect.bottom
        const chartOffset = maximised ? 0 : timelineStickyHeaderOffset(
          viewportRect,
          { top: frameRect.top, bottom: chartBottom },
          displayChartHeight,
          // Title bar plus the canvas-drawn date row pinned beneath it.
          TIMELINE_GEOMETRY.headerHeight,
          scaleY,
        )
        headerElement?.style.setProperty('--timeline-sticky-header-y', `${chartOffset}px`)
        headerElement?.classList.toggle('is-sticky', chartOffset > .5)
        if (tableRegion && tableHeader) {
          const tableRect = tableRegion.getBoundingClientRect()
          const tableOffset = maximised ? 0 : timelineStickyHeaderOffset(
            viewportRect,
            tableRect,
            displayTableHeight,
            48,
            scaleY,
          )
          tableHeader.style.setProperty('--timeline-sticky-table-header-y', `${tableOffset}px`)
          tableHeader.classList.toggle('is-sticky', tableOffset > .5)
        }
      })
    }
    const resizeObserver = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update)
    const positionObserver = typeof MutationObserver === 'undefined' ? null : new MutationObserver(update)
    resizeObserver?.observe(stage)
    positionObserver?.observe(frame, { attributes: true, attributeFilter: ['style'] })
    if (overlayViewport) positionObserver?.observe(overlayViewport, { attributes: true, attributeFilter: ['style'] })
    const unsubscribeCamera = store.$camera.listen(update)
    const unsubscribeRevision = store.$revision.listen(update)
    window.addEventListener('resize', update)
    update()
    return () => {
      if (animationFrame) cancelAnimationFrame(animationFrame)
      resizeObserver?.disconnect()
      positionObserver?.disconnect()
      unsubscribeCamera()
      unsubscribeRevision()
      window.removeEventListener('resize', update)
      const headerElement = frame.querySelector<HTMLElement>(':scope > .timeline-object-header')
      const tableHeader = frame.querySelector<HTMLElement>('.timeline-table__title')
      headerElement?.style.removeProperty('--timeline-sticky-header-y')
      headerElement?.classList.remove('is-sticky')
      tableHeader?.style.removeProperty('--timeline-sticky-table-header-y')
      tableHeader?.classList.remove('is-sticky')
    }
  }, [d, displayChartHeight, displayTableHeight, maximised, store, totalHeight])
  return <><div ref={ref} className={`timeline-object-frame${maximised ? ' timeline-object-frame--maximised' : ''}`} data-timeline-node-id={node.id} data-canvas-position-locked={maximised ? 'true' : undefined} onPointerDown={maximised ? (event) => event.stopPropagation() : undefined} style={maximised ? {
    width: displayWidth,
    height: totalHeight,
    transform: 'none',
  } : {
    width: displayWidth,
    height: totalHeight,
    transform: cssCameraPlane(camera, viewport, node.x, node.y, displayWidth, totalHeight, timelineProjectionHeight(camera, node, floorSpacing)),
    ...timelineVisibleInsets({ a, b, c, d, e: e + pan.panX, f: f + pan.panY }, displayWidth, viewport.width),
  }}>
    <div className="timeline-object-chart-region" style={{ height: Math.max(0, displayChartHeight - 44) }} aria-hidden="true" />
    <div className="timeline-object-header" onContextMenu={editable ? (event) => {
      event.preventDefault()
      event.stopPropagation()
      setHeaderCreationMenu({ x: Math.min(event.clientX, window.innerWidth - 230), y: Math.min(event.clientY, window.innerHeight - 96), layeringOpen: false })
    } : undefined} onPointerDown={(event) => { onSelectContainer(); if (editable && !maximised) drag(event) }}>{header}</div>
    {maximised && <button type="button" className="timeline-maximised-close" aria-label="Close maximised timeline view" data-tooltip="Close maximised timeline view" onClick={maximised.onRestore}>×</button>}
    {body && <div className="timeline-object-body" style={{ height: Math.max(0, displayChartHeight - 44) }}>{body}</div>}
    {maximised && table && <TimelineMaximisedDivider layout={maximised} />}
    {table && displayTableHeight > 0 && <div className="timeline-object-table" style={{ top: displayChartHeight + (maximised ? MAXIMISED_TIMELINE_DIVIDER : 2), height: displayTableHeight }} onPointerDown={(event) => {
      const target = event.target as Element
      const title = target.closest('.timeline-table__title')
      const selectionSurface = target === event.currentTarget
        || target.matches('.timeline-table,.timeline-table__scroll,.timeline-lane-strip')
      if (!title && !selectionSurface) return
      onSelectTable()
      if (title && editable && !maximised) drag(event)
    }}>{table}</div>}
  </div>{headerCreationMenu && createPortal(<div ref={headerMenuRef} className="workspace-resource-context-menu timeline-task-creation-menu timeline-header-context-menu" role="menu" aria-label="Timeline actions" style={{ left: headerCreationMenu.x, top: headerCreationMenu.y }}>
    {onCreateTask && <button type="button" role="menuitem" onClick={() => { setHeaderCreationMenu(null); onCreateTask() }}>Add new task</button>}
    {onFoldInView && <button type="button" role="menuitem" onClick={() => { setHeaderCreationMenu(null); onFoldInView() }}>Fold in other timelines…</button>}
    {onManageView && <button type="button" role="menuitem" onClick={() => { setHeaderCreationMenu(null); onManageView() }}>Manage timelines…</button>}
    <button type="button" role="menuitem" className="timeline-header-context-menu__trigger" aria-haspopup="menu" aria-expanded={headerCreationMenu.layeringOpen} onClick={() => setHeaderCreationMenu((current) => current ? { ...current, layeringOpen: !current.layeringOpen } : current)}><span>Layering</span><span aria-hidden="true">{headerCreationMenu.layeringOpen ? '⌄' : '›'}</span></button>
    {headerCreationMenu.layeringOpen && <div className="timeline-header-context-menu__layers" role="menu" aria-label="Move timeline to layer">
      <span>Move to layer</span>
      {Array.from({ length: canvasLayerCount(store.doc.board) }, (_, index) => index).reverse().map((index) => {
        const current = node.layer_index === index
        return <button type="button" role="menuitemradio" aria-checked={current} className={current ? 'active' : ''} key={canvasLayer(store.doc.board, index).id} onClick={() => {
          setHeaderCreationMenu(null)
          if (current) return
          store.actions.setSelection([node.id])
          store.actions.assignSelectionToLayer(index)
        }}>{current ? '✓ ' : ''}{canvasLayer(store.doc.board, index).name}</button>
      })}
    </div>}
  </div>, document.body)}</>
}

function railStyle(rect: StickyRailRect | null): CSSProperties {
  return rect ? { left: rect.left, top: rect.top, width: rect.width, height: rect.height } : { display: 'none' }
}

function TimelineStickyScrollbars({ store, node, renderedWidth, chartHeight, contentChartWidth, contentChartHeight, tableHeight, maximised = false, maximisedScroll, onMaximisedChartScroll }: { store: CanvasStore; node: CanvasNode; renderedWidth: number; chartHeight: number; contentChartWidth: number; contentChartHeight: number; tableHeight: number; maximised?: boolean; maximisedScroll?: { x: number; y: number }; onMaximisedChartScroll?: (axis: 'x' | 'y', value: number) => void }) {
  const containerRef = useRef<HTMLDivElement>(null)
  const chartHorizontalRef = useRef<HTMLDivElement>(null)
  const chartVerticalRef = useRef<HTMLDivElement>(null)
  const tableHorizontalRef = useRef<HTMLDivElement>(null)
  const tableVerticalRef = useRef<HTMLDivElement>(null)
  const tableSourceRef = useRef<HTMLElement | null>(null)
  const chartMaximumX = Math.max(0, contentChartWidth - renderedWidth)
  const intrinsicChartMaximumY = Math.max(0, contentChartHeight - chartHeight)
  const [chartMaximumY, setChartMaximumY] = useState(intrinsicChartMaximumY)
  const [tableMaximum, setTableMaximum] = useState({ x: 0, y: 0 })
  const chartHorizontalVisible = maximised || chartMaximumX > 0
  const chartVerticalVisible = maximised || chartMaximumY > 0
  const tableHorizontalVisible = tableHeight > 0 && (maximised || tableMaximum.x > 0)
  const tableVerticalVisible = tableHeight > 0 && (maximised || tableMaximum.y > 0)
  const [geometry, setGeometry] = useState<{ chart: StickyScrollbarGeometry; table: StickyScrollbarGeometry }>({
    chart: { horizontal: null, vertical: null },
    table: { horizontal: null, vertical: null },
  })

  useEffect(() => {
    const stage = containerRef.current?.closest('.canvas-stage') as HTMLElement | null
    const frame = [...(stage?.querySelectorAll<HTMLElement>('.timeline-object-frame') || [])].find((candidate) => candidate.dataset.timelineNodeId === node.id) || null
    const chartRegion = frame?.querySelector('.timeline-object-chart-region') as HTMLElement | null
    const tableRegion = frame?.querySelector('.timeline-object-table') as HTMLElement | null
    let tableSource = tableRegion?.querySelector('.timeline-table__scroll') as HTMLElement | null
    tableSourceRef.current = tableSource
    if (!stage || !frame) return
    let animationFrame = 0
    const update = () => {
      if (animationFrame) return
      animationFrame = requestAnimationFrame(() => {
        animationFrame = 0
        const viewport = stage.getBoundingClientRect()
        const chartRect = (chartRegion || frame).getBoundingClientRect()
        const tableRect = tableRegion?.getBoundingClientRect()
        const nextChartMaximumY = Math.max(intrinsicChartMaximumY, contentChartHeight - visibleLocalExtent(viewport, chartRect, chartHeight))
        setChartMaximumY((current) => Math.abs(current - nextChartMaximumY) < .5 ? current : nextChartMaximumY)
        if (tableSource && tableRegion && tableRect) {
          const naturalSourceHeight = Math.max(0, tableRegion.clientHeight - tableSource.offsetTop)
          const tableScale = tableRegion.clientHeight > 0 ? tableRect.height / tableRegion.clientHeight : 1
          const sourceRect = tableSource.getBoundingClientRect()
          const naturalSourceRect = {
            left: sourceRect.left,
            top: sourceRect.top,
            right: sourceRect.right,
            bottom: sourceRect.top + naturalSourceHeight * tableScale,
          }
          const visibleSourceHeight = localExtentThroughVisibleEnd(viewport, naturalSourceRect, naturalSourceHeight)
          const nextMaxHeight = visibleSourceHeight + .5 < naturalSourceHeight ? `${Math.max(1, visibleSourceHeight)}px` : ''
          if (tableSource.style.maxHeight !== nextMaxHeight) tableSource.style.maxHeight = nextMaxHeight
        }
        const nextTableMaximum = tableSource ? {
          x: Math.max(0, tableSource.scrollWidth - tableSource.clientWidth),
          y: Math.max(0, tableSource.scrollHeight - tableSource.clientHeight),
        } : { x: 0, y: 0 }
        setTableMaximum((current) => current.x === nextTableMaximum.x && current.y === nextTableMaximum.y ? current : nextTableMaximum)
        setGeometry({
          chart: stickyScrollbarGeometry(viewport, chartRect, maximised || chartMaximumX > 0, maximised || nextChartMaximumY > .5),
          table: tableRect
            ? stickyScrollbarGeometry(viewport, tableRect, maximised || nextTableMaximum.x > 0, maximised || nextTableMaximum.y > 0)
            : { horizontal: null, vertical: null },
        })
      })
    }
    const syncTableRails = () => {
      if (!tableSource) return
      if (tableHorizontalRef.current && tableHorizontalRef.current.scrollLeft !== tableSource.scrollLeft) tableHorizontalRef.current.scrollLeft = tableSource.scrollLeft
      if (tableVerticalRef.current && tableVerticalRef.current.scrollTop !== tableSource.scrollTop) tableVerticalRef.current.scrollTop = tableSource.scrollTop
    }
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update)
    const bindTableSource = () => {
      const next = tableRegion?.querySelector('.timeline-table__scroll') as HTMLElement | null
      if (next === tableSource) return
      if (tableSource) {
        observer?.unobserve(tableSource)
        tableSource.removeEventListener('scroll', syncTableRails)
      }
      tableSource = next
      tableSourceRef.current = next
      if (next) {
        observer?.observe(next)
        next.addEventListener('scroll', syncTableRails)
      }
      syncTableRails()
    }
    const mutationObserver = typeof MutationObserver === 'undefined' || !tableRegion ? null : new MutationObserver(() => {
      bindTableSource()
      update()
    })
    const positionObserver = typeof MutationObserver === 'undefined' ? null : new MutationObserver(update)
    const overlayViewport = frame.closest('.timeline-overlay-viewport')
    observer?.observe(stage)
    if (tableSource) observer?.observe(tableSource)
    tableSource?.addEventListener('scroll', syncTableRails)
    mutationObserver?.observe(tableRegion!, { childList: true, subtree: true, attributes: true })
    positionObserver?.observe(frame, { attributes: true, attributeFilter: ['style'] })
    if (overlayViewport) positionObserver?.observe(overlayViewport, { attributes: true, attributeFilter: ['style'] })
    const unsubscribeCamera = store.$camera.listen(update)
    const unsubscribeRevision = store.$revision.listen(update)
    window.addEventListener('resize', update)
    update()
    syncTableRails()
    return () => {
      if (animationFrame) cancelAnimationFrame(animationFrame)
      observer?.disconnect()
      mutationObserver?.disconnect()
      positionObserver?.disconnect()
      if (tableSource) tableSource.style.maxHeight = ''
      tableSource?.removeEventListener('scroll', syncTableRails)
      unsubscribeCamera()
      unsubscribeRevision()
      window.removeEventListener('resize', update)
    }
  }, [chartHeight, chartMaximumX, contentChartHeight, intrinsicChartMaximumY, maximised, node.id, store, tableHeight])

  useEffect(() => {
    if (chartHorizontalRef.current) chartHorizontalRef.current.scrollLeft = Math.max(0, Number(maximisedScroll?.x ?? node.payload.timelineScrollX) || 0)
    if (chartVerticalRef.current) chartVerticalRef.current.scrollTop = Math.max(0, Number(maximisedScroll?.y ?? node.payload.timelineScrollY) || 0)
  }, [node.payload.timelineScrollX, node.payload.timelineScrollY, maximisedScroll?.x, maximisedScroll?.y, geometry])

  useEffect(() => {
    const source = tableSourceRef.current
    if (!source) return
    // A reveal can scroll the source before React mounts a newly-needed sticky
    // rail. Initialise each rail from the source after geometry renders so the
    // visible thumb never falsely appears at the top of the table.
    if (tableHorizontalRef.current && tableHorizontalRef.current.scrollLeft !== source.scrollLeft) tableHorizontalRef.current.scrollLeft = source.scrollLeft
    if (tableVerticalRef.current && tableVerticalRef.current.scrollTop !== source.scrollTop) tableVerticalRef.current.scrollTop = source.scrollTop
  }, [geometry, tableMaximum.x, tableMaximum.y])

  const updateChart = (axis: 'x' | 'y', value: number) => {
    if (maximised && onMaximisedChartScroll) {
      onMaximisedChartScroll(axis, value)
      return
    }
    const key = axis === 'x' ? 'timelineScrollX' : 'timelineScrollY'
    const currentPayload = store.doc.board.nodes[node.id]?.payload || node.payload
    if (value !== Number(currentPayload[key] || 0)) store.actions.updateNode(node.id, { payload: { ...currentPayload, [key]: value } }, true)
  }
  return <div ref={containerRef} className={`timeline-sticky-scrollbars${maximised ? ' timeline-sticky-scrollbars--maximised' : ''}`} data-timeline-scrollbars={node.id}>
    {chartHorizontalVisible && <div ref={chartHorizontalRef} className="timeline-sticky-scrollbar timeline-sticky-scrollbar--horizontal" style={railStyle(geometry.chart.horizontal)} aria-label="Timeline horizontal scroll" data-scrollable={chartMaximumX > 0} onPointerDown={(event) => event.stopPropagation()} onScroll={(event) => updateChart('x', event.currentTarget.scrollLeft)}><div style={{ width: (geometry.chart.horizontal?.width || 1) + chartMaximumX }} /></div>}
    {chartVerticalVisible && <div ref={chartVerticalRef} className="timeline-sticky-scrollbar timeline-sticky-scrollbar--vertical" style={railStyle(geometry.chart.vertical)} aria-label="Timeline vertical scroll" data-scrollable={chartMaximumY > 0} onPointerDown={(event) => event.stopPropagation()} onScroll={(event) => updateChart('y', event.currentTarget.scrollTop)}><div style={{ height: (geometry.chart.vertical?.height || 1) + chartMaximumY }} /></div>}
    {tableHorizontalVisible && <div ref={tableHorizontalRef} className="timeline-sticky-scrollbar timeline-sticky-scrollbar--horizontal timeline-sticky-scrollbar--table" style={railStyle(geometry.table.horizontal)} aria-label="Timeline table horizontal scroll" data-scrollable={tableMaximum.x > 0} onPointerDown={(event) => event.stopPropagation()} onScroll={(event) => { if (tableSourceRef.current) tableSourceRef.current.scrollLeft = event.currentTarget.scrollLeft }}><div style={{ width: (geometry.table.horizontal?.width || 1) + tableMaximum.x }} /></div>}
    {tableVerticalVisible && <div ref={tableVerticalRef} className="timeline-sticky-scrollbar timeline-sticky-scrollbar--vertical timeline-sticky-scrollbar--table" style={railStyle(geometry.table.vertical)} aria-label="Timeline table vertical scroll" data-scrollable={tableMaximum.y > 0} onPointerDown={(event) => event.stopPropagation()} onScroll={(event) => { if (tableSourceRef.current) tableSourceRef.current.scrollTop = event.currentTarget.scrollTop }}><div style={{ height: (geometry.table.vertical?.height || 1) + tableMaximum.y }} /></div>}
  </div>
}

export const CanvasSurface = forwardRef<CanvasSurfaceHandle, Props>(function CanvasSurface({ store, snapshot, canEditTimeline = true, onScheduleMove, onDeleteTimelineTask, onEditTimelineLaneLabel, onRemoveTimelineLane, onDependencyPick, onTimelineTaskStatusChange, onTimelineTaskTypeChange, onTimelineTaskAppearanceChange, onOpenTimelineTaskNotes, onManageTimelineTaskDependencies, onAssignTimelineTask, onCreateTimelineTask, onTimelineBranchToggle, timelineBranchStates = {}, timelineContextTaskIds = new Set(), timelineOutlineCodes = new Map(), onCreateBpmnPoolFromLanes, onAddBpmnContent, onEditBpmnElement, onRenameBpmnElement, onAddBpmnLane, onRepairBpmnSpacing, onAutoLayoutBpmn, onOpenBpmnControls, onValidateBpmn, onExportBpmnPdf, onExportBpmn, onAddOrgChartRole, onAutoLayoutOrgChart, onOpenDbml, onOpenSharedStructure, onOpenDbmlTableInstances, onAutoLayoutDbml, onIsolateDbmlTable, onCreateDbmlGroup, onEditDbmlGroup, onDissolveDbmlGroup, onRemoveDbmlTableFromGroup, onToggleDbmlGroup, collapsedDbmlGroupIds = new Set(), onDbmlTableGroupDrop, onAskOrAddWithAI, onInsertAt, onCreateItemAt, onCreateCombinedTimelineView, onManageCombinedTimelineView, onCanvasItemDropOnTimeline, onChooseCanvasItemDrop, onConfirmCanvasItemTimelineDrop, onNameVisualGroup, onViewRelationships, onEditItem, onChangeItem, onChangeDatabaseRecord, onOpenBoardReference, contentLinkBoards = [], onTaskDrop, onAssignmentDrop, onExternalFileDrop, onCanvasClick, onUndo, onRedo, onDuplicateModelObjects, onViewModeChange, placementActive = false, timelineOverlays = [], flowAnimation = DEFAULT_FLOW_ANIMATION_PREFERENCES, timelineAppearance = DEFAULT_TIMELINE_APPEARANCE_PREFERENCES, connectorSnapping = DEFAULT_CONNECTOR_SNAPPING_PREFERENCES, projectColourPresets = [], onAddProjectColourPreset, remoteCursorStore, onLiveCursorMove, onInteractiveReady }, ref) {
  const remoteCursors = useStore(remoteCursorStore || EMPTY_REMOTE_CURSOR_STORE)
  const definitionPlacementStatuses = (arguments[0] as Props).definitionPlacementStatuses || {}
  const timelineLaneHierarchyFilters = (arguments[0] as Props).timelineLaneHierarchyFilters || {}
  const onReorderTimelineLane = (arguments[0] as Props).onReorderTimelineLane
  const readOnly = snapshot.access?.board === 'view'
  const { theme } = useTheme()
  const [exportOverlayPortal, setExportOverlayPortal] = useState<ReactNode>(null)
  const dialogs = useDialogs()
  const activeLayer = useStore(store.$activeLayer)
  const layerFade = useStore(store.$layerFade)
  const cameraProjection = useStore(store.$cameraProjection)
  const cameraRevision = useStore(store.$cameraRevision)
  const selection = useStore(store.$selection)
  const selectionContainsViewOnlyContent =
    [...selection.nodes].some((nodeId) => {
      const modelObjectId = store.doc.board.nodes[nodeId]?.model_object_id
      return Boolean(modelObjectId && snapshot.access?.modelObjects?.[modelObjectId] === 'view')
    })
    || [...selection.edges].some((edgeId) => {
      const modelObjectId = store.doc.board.edges[edgeId]?.model_object_id
      return Boolean(modelObjectId && snapshot.access?.modelObjects?.[modelObjectId] === 'view')
    })
  const boardRevision = useStore(store.$revision)
  const canvasDataRevision = useStore(store.$dataRevision)
  const canvasStatus = useStore(store.$status)
  const stageRef = useRef<HTMLDivElement>(null)
  const hostRef = useRef<HTMLDivElement>(null)
  const overlayViewportRef = useRef<HTMLDivElement>(null)
  const [selectedTimelineTableId, setSelectedTimelineTableId] = useState<string | null>(null)
  const [cropDraft, setCropDraft] = useState<{ nodeId: string; crop: ImageCrop } | null>(null)
  const [contentLinkNodeId, setContentLinkNodeId] = useState<string | null>(null)
  const [itemPickerNodeId, setItemPickerNodeId] = useState<string | null>(null)
  const [contentLinkMenu, setContentLinkMenu] = useState<{ nodeId: string; x: number; y: number } | null>(null)
  const [presentationStatusEditorNodeId, setPresentationStatusEditorNodeId] = useState<string | null>(null)
  const contentLinkMenuRef = useRef<HTMLDivElement>(null)
  const contentLinkReturnFocusRef = useRef<HTMLElement | null>(null)
  const [maximisedTimelineId, setMaximisedTimelineId] = useState<string | null>(null)
  const [maximisedTimelineScroll, setMaximisedTimelineScroll] = useState<{ nodeId: string; x: number; y: number } | null>(null)
  const [maximisedTableRatio, setMaximisedTableRatio] = useState(() => maximisedTimelineTableRatios.get(snapshot.board.id) || .5)
  const [accessibleObjectId, setAccessibleObjectId] = useState<string | null>(null)
  const [accessibilityAnnouncement, setAccessibilityAnnouncement] = useState('')
  const [externalFileDragDepth, setExternalFileDragDepth] = useState(0)
  const cropNode = cropDraft ? store.doc.board.nodes[cropDraft.nodeId] : undefined
  const contentLinkNode = contentLinkNodeId ? store.doc.board.nodes[contentLinkNodeId] : undefined
  const itemPickerNode = itemPickerNodeId ? store.doc.board.nodes[itemPickerNodeId] : undefined
  const itemPickerExisting = useMemo(() => new Set(itemPickerNodeId
    ? Object.values(store.doc.board.edges)
      .filter((edge) => edge.source_node_id === itemPickerNodeId && edge.target_node_id)
      .map((edge) => linkedItemId(store.doc.board.nodes[edge.target_node_id!] || { payload: {} }))
      .filter((id): id is string => Boolean(id))
    : []), [itemPickerNodeId, store])
  const refreshLinkedItems = async () => {
    const projectId = snapshot.board.project_id
    const ids = [...new Set(Object.values(store.doc.board.nodes).map((node) => linkedItemId(node)).filter((id): id is string => Boolean(id)))]
    const names = new Map<string, string | null>()
    for (let index = 0; index < ids.length; index += 8) {
      await Promise.all(ids.slice(index, index + 8).map(async (id) => {
        try { names.set(id, (await api.modelObject(projectId, id)).name) }
        catch (error) { if ((error as { status?: number }).status === 404) names.set(id, null) }
      }))
    }
    const changed = store.actions.refreshLinkedItemNames(names)
    store.$status.set(changed ? `Updated ${changed} linked card${changed === 1 ? '' : 's'}` : 'Linked cards are up to date')
  }
  const contentLinkMenuNode = contentLinkMenu ? store.doc.board.nodes[contentLinkMenu.nodeId] : undefined
  const contentLinkMenuLinks = contentLinks(contentLinkMenuNode)

  useEffect(() => {
    if (!contentLinkMenu) return
    contentLinkMenuRef.current?.querySelector<HTMLButtonElement>('[data-content-link-destination]')?.focus()
  }, [contentLinkMenu])

  const closeContentLinkMenu = () => {
    setContentLinkMenu(null)
    const returnFocus = contentLinkReturnFocusRef.current
    contentLinkReturnFocusRef.current = null
    window.requestAnimationFrame(() => {
      if (returnFocus?.isConnected) returnFocus.focus()
    })
  }

  useEffect(() => {
    setContentLinkMenu(null)
  }, [activeLayer, boardRevision, cameraRevision])

  useEffect(() => {
    if (!cropDraft) return
    if (!cropNode || cropNode.locked || cropNode.layer_index !== activeLayer || selection.nodes.size !== 1 || !selection.nodes.has(cropDraft.nodeId)) setCropDraft(null)
  }, [activeLayer, cropDraft, cropNode, selection])

  const applyCrop = () => {
    if (!cropDraft || !cropNode) return
    store.actions.updateNode(cropNode.id, { payload: { ...cropNode.payload, crop: cropDraft.crop } })
    setCropDraft(null)
  }
  const [stageViewport, setStageViewport] = useState({ width: 0, height: 0 })
  const maximisedSplitAvailable = Math.max(0, stageViewport.height - MAXIMISED_TIMELINE_DIVIDER)
  const maximisedTableMaximum = Math.max(MIN_MAXIMISED_TABLE_HEIGHT, maximisedSplitAvailable - MIN_MAXIMISED_TIMELINE_HEIGHT)
  const maximisedTableHeight = maximisedTimelineId
    ? clamp(maximisedSplitAvailable * maximisedTableRatio, Math.min(MIN_MAXIMISED_TABLE_HEIGHT, maximisedSplitAvailable), maximisedTableMaximum)
    : 0
  const maximisedChartHeight = Math.max(0, maximisedSplitAvailable - maximisedTableHeight)
  const maximisedOverlay = maximisedTimelineId ? timelineOverlays.find((overlay) => overlay.node.id === maximisedTimelineId) : null
  const maximisedHasTable = Boolean(maximisedOverlay?.table)
  const maximisedEffectiveChartHeight = maximisedHasTable ? maximisedChartHeight : stageViewport.height
  const maximisedEffectiveTableHeight = maximisedHasTable ? maximisedTableHeight : 0
  const maximisedTimelineIdRef = useRef<string | null>(null)
  maximisedTimelineIdRef.current = maximisedTimelineId
  const timelineOverlaysRef = useRef(timelineOverlays)
  timelineOverlaysRef.current = timelineOverlays
  const savedCameraRef = useRef<Camera | null>(null)
  const maximisedWheelInputRef = useRef(new CanvasWheelInputTracker())
  const engineRef = useRef<CanvasEngine | null>(null)
  const deleteBpmnPoolRef = useRef<(poolId: string) => void>(() => undefined)
  deleteBpmnPoolRef.current = (poolId) => {
    const pool = store.doc.board.nodes[poolId]
    if (!pool || pool.node_type !== 'bpmnPool') return
    const contents = nodeDescendants(store.doc.board, poolId)
    void (contents.length
      ? dialogs.choose({
        title: `Delete pool “${pool.label.text || 'Pool'}”?`,
        message: `This pool contains ${contents.length} item${contents.length === 1 ? '' : 's'}. Choose whether to keep them on the process map or delete them with the pool.`,
        cancelLabel: 'Cancel',
        tone: 'danger',
        choices: [
          { value: 'keep', label: 'Delete pool only (keep contents)', description: 'Remove only the pool boundary. Its lanes and BPMN elements are retained and arranged inside the parent process.', tone: 'primary' },
          { value: 'delete', label: 'Delete pool and contents', description: 'Remove the pool, every item inside it, and their connected BPMN flows.', tone: 'danger' },
        ],
      })
      : dialogs.confirm({
        title: `Delete pool “${pool.label.text || 'Pool'}”?`,
        message: 'This pool is empty.',
        confirmLabel: 'Delete pool',
        cancelLabel: 'Cancel',
        tone: 'danger',
      }).then((confirmed) => confirmed ? 'delete' : null)
    ).then((choice) => {
      if (!choice || !store.doc.board.nodes[poolId]) return
      store.actions.deleteBpmnPool(poolId, choice === 'keep')
    })
  }
  const onInteractiveReadyRef = useRef(onInteractiveReady)
  onInteractiveReadyRef.current = onInteractiveReady
  const maximisedTimelineScrollRef = useRef<{ nodeId: string; x: number; y: number } | null>(null)
  maximisedTimelineScrollRef.current = maximisedTimelineScroll
  const updateMaximisedTimelineScrollRef = useRef<(nodeId: string, axis: 'x' | 'y', value: number) => void>(() => undefined)
  updateMaximisedTimelineScrollRef.current = (nodeId, axis, value) => {
    const node = store.doc.board.nodes[nodeId]
    if (!node) return
    const current = maximisedTimelineScrollRef.current?.nodeId === nodeId
      ? maximisedTimelineScrollRef.current
      : { nodeId, x: Math.max(0, Number(node.payload.timelineScrollX) || 0), y: Math.max(0, Number(node.payload.timelineScrollY) || 0) }
    const next = { ...current, [axis]: Math.max(0, Number(value) || 0) }
    maximisedTimelineScrollRef.current = next
    setMaximisedTimelineScroll(next)
    engineRef.current?.setMaximisedTimelineScroll?.(nodeId, axis, next[axis])
  }
  const middlePanRef = useRef<MiddlePanState | null>(null)
  const middlePanFrameRef = useRef(0)
  const timelineLaneActionsRef = useRef({ onEditTimelineLaneLabel, onRemoveTimelineLane, onReorderTimelineLane })
  timelineLaneActionsRef.current = { onEditTimelineLaneLabel, onRemoveTimelineLane, onReorderTimelineLane }
  const scheduleMoveRef = useRef(onScheduleMove)
  scheduleMoveRef.current = onScheduleMove
  const timelineContextActionsRef = useRef({ onTimelineTaskStatusChange, onTimelineTaskTypeChange, onTimelineTaskAppearanceChange, onManageTimelineTaskDependencies, onAssignTimelineTask, onTimelineBranchToggle })
  timelineContextActionsRef.current = { onTimelineTaskStatusChange, onTimelineTaskTypeChange, onTimelineTaskAppearanceChange, onManageTimelineTaskDependencies, onAssignTimelineTask, onTimelineBranchToggle }
  const createTimelineTaskRef = useRef(onCreateTimelineTask)
  createTimelineTaskRef.current = onCreateTimelineTask
  const combinedTimelineActionsRef = useRef({ onCreateCombinedTimelineView, onManageCombinedTimelineView })
  combinedTimelineActionsRef.current = { onCreateCombinedTimelineView, onManageCombinedTimelineView }
  const openTimelineTaskNotesRef = useRef(onOpenTimelineTaskNotes)
  openTimelineTaskNotesRef.current = onOpenTimelineTaskNotes
  const revealTimelineTableRowRef = useRef<(timelineNodeId: string, timelineTaskId: string) => void>(() => undefined)
  revealTimelineTableRowRef.current = (timelineNodeId, timelineTaskId) => {
    store.actions.clearSelection()
    store.actions.setTimelineTaskSelection([timelineTaskId], timelineTaskId, timelineNodeId)
    setSelectedTimelineTableId(timelineNodeId)
    let attempts = 0
    const reveal = () => {
      const stage = stageRef.current
      if (!stage) return
      const frame = [...stage.querySelectorAll<HTMLElement>('.timeline-object-frame')]
        .find((candidate) => candidate.dataset.timelineNodeId === timelineNodeId)
      const scroller = frame?.querySelector<HTMLElement>('.timeline-table__scroll') || null
      const row = [...(scroller?.querySelectorAll<HTMLTableRowElement>('tr[data-timeline-item-id]') || [])]
        .find((candidate) => candidate.dataset.timelineItemId === timelineTaskId)
      if (!scroller || !row) {
        if (attempts++ < 12) requestAnimationFrame(reveal)
        return
      }
      const stickyHeader = scroller.querySelector<HTMLElement>('thead')
      // REVEAL-IN-TABLE INVARIANT: choose a real table scroll position before
      // moving the canvas. Screen-space scroll deltas are wrong for a scaled
      // timeline and can leave the external thumb at zero while sticky column
      // headings cover the requested row. Keeping two row-heights of clearance
      // also leaves earlier outlines reachable by dragging the vertical thumb.
      const positionTableRow = (currentRow: HTMLTableRowElement) => {
        const stickyHeaderHeight = stickyHeader?.offsetHeight || 0
        const rowHeight = currentRow.offsetHeight || 1
        const maximumScrollTop = Math.max(0, scroller.scrollHeight - scroller.clientHeight)
        const requestedScrollTop = currentRow.offsetTop - stickyHeaderHeight - rowHeight * 2
        const nextScrollTop = clamp(requestedScrollTop, 0, maximumScrollTop)
        if (Math.abs(scroller.scrollTop - nextScrollTop) <= .5) return
        scroller.scrollTop = nextScrollTop
        scroller.dispatchEvent(new Event('scroll'))
      }
      positionTableRow(row)
      const finishReveal = (currentRow: HTMLTableRowElement) => {
        if (maximisedTimelineIdRef.current !== timelineNodeId) store.actions.commitCamera(true)
        currentRow.classList.add('timeline-table-row--revealed')
        currentRow.focus({ preventScroll: true })
        window.setTimeout(() => currentRow.classList.remove('timeline-table-row--revealed'), 1400)
        setAccessibilityAnnouncement('Activity revealed in the timeline table')
      }
      const centreAfterLayout = (remainingCorrections: number) => {
        const currentRow = [...scroller.querySelectorAll<HTMLTableRowElement>('tr[data-timeline-item-id]')]
          .find((candidate) => candidate.dataset.timelineItemId === timelineTaskId)
        if (!currentRow) return
        // The sticky-scrollbar observer can introduce table overflow only after
        // the camera has brought the table into view. Reapply the local scroll
        // target on every settling pass so a fresh reveal cannot get stranded
        // at scrollTop=0 with a newly-mounted rail.
        positionTableRow(currentRow)
        // A maximised table is fixed in screen space. Its row only needs local
        // scrolling; camera correction would move the chart out of the viewport
        // without changing the table row's screen position.
        if (maximisedTimelineIdRef.current === timelineNodeId) {
          finishReveal(currentRow)
          return
        }
        const currentStageRect = stage.getBoundingClientRect()
        const currentRowRect = currentRow.getBoundingClientRect()
        const currentScrollerRect = scroller.getBoundingClientRect()
        const currentStickyHeaderRect = stickyHeader?.getBoundingClientRect()
        const viewportCentreY = currentStageRect.top + currentStageRect.height / 2
        const rowCentreY = currentRowRect.top + currentRowRect.height / 2
        const visibleBodyTop = Math.max(currentStageRect.top, currentScrollerRect.top, currentStickyHeaderRect?.bottom || currentScrollerRect.top)
        const visibleBodyBottom = Math.min(currentStageRect.bottom, currentScrollerRect.bottom)
        const rowMargin = Math.max(4, currentRowRect.height / 2)
        const safeTargetY = visibleBodyBottom > visibleBodyTop + currentRowRect.height + rowMargin * 2
          ? clamp(viewportCentreY, visibleBodyTop + rowMargin + currentRowRect.height / 2, visibleBodyBottom - rowMargin - currentRowRect.height / 2)
          : viewportCentreY
        const screenDeltaY = safeTargetY - rowCentreY
        if (Math.abs(screenDeltaY) <= .5 && remainingCorrections > 2) {
          requestAnimationFrame(() => requestAnimationFrame(() => centreAfterLayout(remainingCorrections - 1)))
          return
        }
        if (Math.abs(screenDeltaY) <= .5 || remainingCorrections <= 0) {
          finishReveal(currentRow)
          return
        }
        const camera = store.$camera.get()
        store.actions.updateCamera(cameraWithCommittedScreenPan(
          { ...camera, panY: camera.panY + screenDeltaY },
          { width: stage.clientWidth || currentStageRect.width, height: stage.clientHeight || currentStageRect.height },
        ), true)
        // Sticky table height and projection measurements settle on successive
        // frames. Re-measure the rendered row instead of assuming the first pan
        // remained exact after those layout updates.
        requestAnimationFrame(() => requestAnimationFrame(() => centreAfterLayout(remainingCorrections - 1)))
      }
      requestAnimationFrame(() => centreAfterLayout(4))
    }
    requestAnimationFrame(reveal)
  }
  const canvasClickRef = useRef(onCanvasClick)
  canvasClickRef.current = onCanvasClick
  const historyActionsRef = useRef({ onUndo, onRedo })
  historyActionsRef.current = { onUndo, onRedo }
  const duplicateModelObjectsRef = useRef(onDuplicateModelObjects)
  duplicateModelObjectsRef.current = onDuplicateModelObjects
  const bpmnActionsRef = useRef({ onCreateBpmnPoolFromLanes, onAddBpmnContent, onEditBpmnElement, onRenameBpmnElement, onAddBpmnLane, onRepairBpmnSpacing, onAutoLayoutBpmn, onOpenBpmnControls, onValidateBpmn, onExportBpmn, onExportBpmnPdf })
  bpmnActionsRef.current = { onCreateBpmnPoolFromLanes, onAddBpmnContent, onEditBpmnElement, onRenameBpmnElement, onAddBpmnLane, onRepairBpmnSpacing, onAutoLayoutBpmn, onOpenBpmnControls, onValidateBpmn, onExportBpmn, onExportBpmnPdf }
  const orgChartActionsRef = useRef({ onAddOrgChartRole, onAutoLayoutOrgChart })
  orgChartActionsRef.current = { onAddOrgChartRole, onAutoLayoutOrgChart }
  const dbmlActionsRef = useRef({ onOpenDbml, onOpenSharedStructure, onOpenDbmlTableInstances, onAutoLayoutDbml, onIsolateDbmlTable, onRemoveDbmlTableFromGroup, onDbmlTableGroupDrop })
  dbmlActionsRef.current = { onOpenDbml, onOpenSharedStructure, onOpenDbmlTableInstances, onAutoLayoutDbml, onIsolateDbmlTable, onRemoveDbmlTableFromGroup, onDbmlTableGroupDrop }
  const askOrAddWithAIRef = useRef(onAskOrAddWithAI)
  askOrAddWithAIRef.current = onAskOrAddWithAI
  const openBoardReferenceRef = useRef(onOpenBoardReference)
  openBoardReferenceRef.current = onOpenBoardReference
  const editItemRef = useRef(onEditItem)
  editItemRef.current = onEditItem
  const changeReferenceRef = useRef({ onChangeItem, onChangeDatabaseRecord })
  changeReferenceRef.current = { onChangeItem, onChangeDatabaseRecord }
  const emptyCanvasActionsRef = useRef({ onInsertAt, onCreateItemAt })
  emptyCanvasActionsRef.current = { onInsertAt, onCreateItemAt }
  const canvasItemDropRef = useRef(onCanvasItemDropOnTimeline)
  canvasItemDropRef.current = onCanvasItemDropOnTimeline
  const chooseCanvasItemDropRef = useRef(onChooseCanvasItemDrop)
  chooseCanvasItemDropRef.current = onChooseCanvasItemDrop
  const confirmCanvasItemTimelineDropRef = useRef(onConfirmCanvasItemTimelineDrop)
  confirmCanvasItemTimelineDropRef.current = onConfirmCanvasItemTimelineDrop
  const updateMaximisedTableHeight = (height: number) => {
    if (!maximisedSplitAvailable) return
    const nextHeight = clamp(height, Math.min(MIN_MAXIMISED_TABLE_HEIGHT, maximisedSplitAvailable), maximisedTableMaximum)
    const ratio = nextHeight / maximisedSplitAvailable
    maximisedTimelineTableRatios.set(snapshot.board.id, ratio)
    setMaximisedTableRatio(ratio)
  }
  const resetMaximisedSplit = () => {
    maximisedTimelineTableRatios.set(snapshot.board.id, .5)
    setMaximisedTableRatio(.5)
  }
  const restoreMaximisedTimeline = () => {
    const savedCamera = savedCameraRef.current
    if (!savedCamera && !maximisedTimelineIdRef.current) return
    engineRef.current?.setMaximisedTimelineViewport?.(null)
    if (savedCamera) store.actions.setCamera(savedCamera)
    store.actions.setCameraTransient(false)
    savedCameraRef.current = null
    maximisedTimelineScrollRef.current = null
    setMaximisedTimelineScroll(null)
    setMaximisedTimelineId(null)
  }
  const focusFindNode = (node: CanvasNode) => {
    if (maximisedTimelineIdRef.current) return
    const size = nodeVisualSize(node, store.data.snapshot, store.doc.board)
    store.actions.setCamera({
      focusX: node.x + size.width / 2,
      focusY: node.y + size.height / 2,
      panX: 0,
      panY: 0,
    })
  }
  const revealFindTarget = (target: CanvasFindTarget) => {
    store.actions.setTool('select')
    setSelectedTimelineTableId(null)
    if (target.kind === 'edge') {
      const edge = store.doc.board.edges[target.edgeId]
      const centre = edgeFindCentre(store, target.edgeId)
      if (!edge || !centre) return
      store.actions.setTimelineTaskSelection([])
      store.actions.setActiveLayer(canvasEdgeLayer(store.doc.board, edge))
      store.actions.setSelection([], [edge.id])
      store.actions.setCamera({ focusX: centre.x, focusY: centre.y, panX: 0, panY: 0 })
      return
    }
    const node = store.doc.board.nodes[target.nodeId]
    if (!node) return
    store.actions.setActiveLayer(node.layer_index)
    if (target.kind === 'timelineTask' && !target.combined) {
      store.actions.clearSelection()
      store.actions.setTimelineTaskSelection([target.timelineTaskId], target.timelineTaskId, node.id)
      const payload = timelineFindScrollPatch(store, node, target)
      if (payload) store.actions.updateNode(node.id, { payload }, true)
    } else {
      store.actions.setTimelineTaskSelection([])
      store.actions.setSelection([node.id])
      if (target.kind === 'timelineLane') {
        const payload = timelineFindScrollPatch(store, node, target)
        if (payload) store.actions.updateNode(node.id, { payload }, true)
      }
    }
    focusFindNode(node)
    if (target.kind === 'timelineTask' && target.combined) requestAnimationFrame(() => {
      const scopes = [...(stageRef.current?.querySelectorAll<HTMLElement>('[data-combined-timeline-node-id]') || [])]
      const scope = scopes.find((candidate) => candidate.dataset.combinedTimelineNodeId === node.id)
      const rows = [...(scope?.querySelectorAll<HTMLElement>('[data-timeline-item-id]') || [])]
      rows.find((candidate) => candidate.dataset.timelineItemId === target.timelineTaskId)
        ?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    })
  }
  useImperativeHandle(ref, () => ({
    exportPng: () => engineRef.current?.exportPng(),
    captureExportPng: async (options, themeOverride) => {
      const engine = engineRef.current
      if (!engine) throw new Error('The live canvas is not ready to export.')
      return engine.captureExportPng({ ...options, renderOverlay: async (exportStore, viewport, host, resolution) => {
        const overlays = timelineOverlaysRef.current.filter(overlay => exportStore.doc.board.nodes[overlay.node.id])
        if (!overlays.length) return null
        host.classList.add('canvas-stage')
        const layer = document.createElement('div')
        layer.className = 'timeline-overlay-viewport'
        const exportCamera = exportStore.$camera.get()
        layer.style.transform = `translate3d(${exportCamera.panX}px,${exportCamera.panY}px,0)`
        host.appendChild(layer)
        const exportTheme = createAppTheme(theme.key, options.settings.theme)
        for (const [key,value] of Object.entries(exportTheme.cssVariables)) host.style.setProperty(key,value)
        try {
          flushSync(() => setExportOverlayPortal(createPortal(<>{overlays.map(overlay => <TimelineObjectFrame key={overlay.node.id} store={exportStore} node={exportStore.doc.board.nodes[overlay.node.id]} chartHeight={overlay.chartHeight} contentChartHeight={overlay.contentChartHeight} renderedWidth={overlay.renderedWidth} contentChartWidth={overlay.contentChartWidth} tableHeight={overlay.tableHeight} header={overlay.header} body={overlay.body} table={overlay.table} editable={false} onSelectContainer={() => undefined} onSelectTable={() => undefined}/>)}</>, layer)))
          for (let frame = 0; frame < 5; frame++) await new Promise<void>(resolve => requestAnimationFrame(() => resolve()))
          return await canvasDomOverlayPng(layer, viewport.width, viewport.height, resolution)
        } finally { flushSync(() => setExportOverlayPortal(null)); layer.remove() }
      } }, themeOverride)
    },
    captureViewportPng: async (disableEdgeAnimation = false, themeOverride) => {
      const capture = await engineRef.current?.captureViewportPng(disableEdgeAnimation, themeOverride)
      if (!capture) throw new Error('The live canvas is not ready to capture.')
      return capture
    },
    maximiseTimeline: (nodeId) => {
      const overlay = timelineOverlaysRef.current.find((candidate) => candidate.node.id === nodeId)
      if (!overlay) return
      if (!savedCameraRef.current) {
        savedCameraRef.current = { ...store.$camera.get() }
        store.actions.setCameraTransient(true)
      }
      const stage = stageRef.current
      if (stage?.clientWidth && stage.clientHeight) setStageViewport({ width: stage.clientWidth, height: stage.clientHeight })
      // Lock the backing canvas synchronously. Waiting for the maximised-state
      // effect leaves a short pointer-input window where the node can still
      // begin a canvas drag while the full-screen frame is already visible.
      engineRef.current?.setMaximisedTimelineViewport?.({
        nodeId,
        width: Math.max(1, stage?.clientWidth || overlay.renderedWidth),
        height: Math.max(MIN_MAXIMISED_TIMELINE_HEIGHT, (stage?.clientHeight || overlay.chartHeight) / 2),
      })
      const initialScroll = {
        nodeId,
        x: Math.max(0, Number(overlay.node.payload.timelineScrollX) || 0),
        y: Math.max(0, Number(overlay.node.payload.timelineScrollY) || 0),
      }
      maximisedTimelineScrollRef.current = initialScroll
      setMaximisedTimelineScroll(initialScroll)
      setMaximisedTableRatio(maximisedTimelineTableRatios.get(snapshot.board.id) || .5)
      setSelectedTimelineTableId(nodeId)
      setMaximisedTimelineId(nodeId)
      store.actions.setActiveLayer(overlay.node.layer_index)
    },
    restoreTimeline: restoreMaximisedTimeline,
    revealFindTarget,
    resolveCanvasPoint: (clientX, clientY) => engineRef.current?.resolveCanvasPoint(clientX, clientY) || null,
    getViewportSize: () => engineRef.current?.viewportSize() || null,
    getVisibleNodeIds: () => engineRef.current?.visibleNodeIds() || [],
    resolveCanvasDrop: (clientX, clientY) => engineRef.current?.resolveCanvasDrop(clientX, clientY) || null,
    resolveTimelineDrop: (clientX, clientY) => engineRef.current?.resolveTimelineDrop(clientX, clientY) || null,
    resolveTimelineTaskDrop: (clientX, clientY) => engineRef.current?.resolveTimelineTaskDrop(clientX, clientY) || null,
    revealTimelineTaskInTable: (timelineNodeId, timelineTaskId) => revealTimelineTableRowRef.current(timelineNodeId, timelineTaskId),
  }), [snapshot.board.id, store])

  useEffect(() => () => {
    const savedCamera = savedCameraRef.current
    if (savedCamera) store.actions.updateCamera(savedCamera)
    store.actions.setCameraTransient(false)
    savedCameraRef.current = null
  }, [store])

  useEffect(() => {
    if (!hostRef.current) return
    const shadow = hostRef.current.shadowRoot || hostRef.current.attachShadow({ mode: 'open' })
    const mount = document.createElement('div')
    mount.className = 'canvas-shadow-host'
    const style = document.createElement('style')
    style.textContent = `
      :host, .canvas-shadow-host { position:relative; display:block; width:100%; height:100%; overflow:hidden; background:var(--theme-board-background,var(--theme-canvas)); }
      .canvas-shadow-host::after { content:''; position:absolute; z-index:2; inset:0; pointer-events:none; opacity:var(--theme-board-glow-opacity,0); background:radial-gradient(circle at 58% 42%,rgb(var(--theme-board-glow-rgb) / .72) 0,transparent 58%); transition:opacity .18s ease,background .18s ease; }
      .project-canvas { position:relative; z-index:1; display:block; width:100%; height:100%; outline:none; touch-action:none; }
      .project-canvas:focus-visible { box-shadow: inset 0 0 0 2px var(--theme-primary); }
      .canvas-context-menu { position:absolute; z-index:20; min-width:218px; max-width:calc(100% - 12px); max-height:calc(100% - 12px); box-sizing:border-box; padding:6px; overflow-y:auto; border:1px solid #33485f; border-radius:10px; color:#dce7f2; background:#0b1420; box-shadow:0 18px 48px rgba(0,0,0,.48),0 0 28px rgb(var(--theme-primary-rgb) / .1); color-scheme:dark; }
      .canvas-context-menu button { display:block; width:100%; padding:8px 10px; border:0; border-radius:6px; text-align:left; color:#dce7f2; background:transparent; font:12px Archivo,system-ui,sans-serif; cursor:pointer; }
      .canvas-context-menu button:hover { color:#f8fafc; background:#17273a; }
      .canvas-context-menu button:focus-visible { color:#f8fafc; background:#17273a; outline:1px solid rgb(var(--theme-primary-rgb) / .8); outline-offset:-1px; }
      .canvas-context-menu button:disabled { color:#60758c; cursor:not-allowed; }
      .canvas-context-menu [data-tooltip] { position:relative; }
      .canvas-context-menu [data-tooltip]::after { position:absolute; z-index:30; left:12px; bottom:calc(100% + 5px); max-width:250px; width:max-content; padding:6px 8px; border:1px solid #405672; border-radius:6px; color:#dce7f2; background:#07101b; box-shadow:0 8px 22px rgba(0,0,0,.45); content:attr(data-tooltip); font:10px/1.35 Archivo,system-ui,sans-serif; opacity:0; pointer-events:none; transform:translateY(2px); transition:opacity .1s ease .2s,transform .1s ease .2s; }
      .canvas-context-menu [data-tooltip]:hover::after,.canvas-context-menu [data-tooltip]:focus-visible::after { opacity:1; transform:translateY(0); }
      .canvas-context-menu [data-tooltip]:focus-visible::after { transition-delay:0s; }
      .canvas-context-menu button.active { color:#fbbf24; background:rgba(245,158,11,.12); }
      .canvas-context-menu button.danger { color:#fca5a5; }
      .canvas-context-menu .canvas-context-menu__ai-action { display:flex; align-items:center; gap:8px; color:#e6f8ff; background:rgb(var(--theme-primary-rgb) / .18); font-weight:750; }
      .canvas-context-menu__ai-action svg,.canvas-ai-prompt header svg { width:22px; height:17px; flex:0 0 22px; }
      .canvas-context-menu .canvas-context-menu__submenu-trigger { display:flex; align-items:center; justify-content:space-between; gap:12px; }
      .canvas-context-menu__submenu { position:relative; }
      .canvas-context-menu__submenu-indicator { color:#9bb0c7; font-size:17px; line-height:10px; }
      .canvas-context-menu__submenu-panel { position:fixed; z-index:24; width:230px; max-height:calc(100vh - 12px); padding:5px; overflow-y:auto; border:1px solid #405672; border-radius:9px; background:#0b1420; box-shadow:0 16px 38px rgba(0,0,0,.48); }
      .canvas-context-menu__submenu-panel[hidden] { display:none; }
      .canvas-context-menu__submenu-panel button { color:#b7c7d8; }
      .canvas-context-menu__label { max-width:220px; padding:5px 10px 4px; overflow:hidden; color:#9bb0c7; font:700 9px Archivo,system-ui,sans-serif; letter-spacing:.07em; text-overflow:ellipsis; text-transform:uppercase; white-space:nowrap; }
      .canvas-context-menu__divider { height:1px; margin:5px 4px; background:#26384e; }
      .canvas-dbml-focus-banner { position:absolute; z-index:18; top:62px; left:50%; display:flex; align-items:center; gap:8px; max-width:calc(100% - 32px); padding:7px 9px 7px 12px; border:1px solid rgb(var(--theme-primary-rgb) / .55); border-radius:10px; color:#e7f5ff; background:rgba(7,16,27,.94); box-shadow:0 12px 34px rgba(0,0,0,.42); font:700 11px Archivo,system-ui,sans-serif; transform:translateX(-50%); }
      .canvas-dbml-focus-banner span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
      .canvas-dbml-focus-banner__hint { color:#9fb3c8; font-weight:600; }
      .canvas-dbml-focus-banner button { flex:0 0 auto; min-height:27px; padding:4px 8px; border:1px solid #405672; border-radius:6px; color:#dce7f2; background:#111f30; font:700 10px Archivo,system-ui,sans-serif; cursor:pointer; }
      .canvas-dbml-focus-banner button:hover,.canvas-dbml-focus-banner button:focus-visible { border-color:var(--theme-primary); color:#fff; outline:0; }
      .canvas-dbml-focus-banner button.primary { border-color:var(--theme-primary); background:var(--theme-primary); color:#fff; }
      .canvas-ai-prompt { position:absolute; z-index:24; width:min(310px,calc(100% - 12px)); display:grid; gap:9px; padding:10px; border:1px solid #3d5871; border-radius:12px; color:#dce8f3; background:linear-gradient(150deg,#101d2c,#091421); box-shadow:0 20px 55px rgba(0,0,0,.58),0 0 28px rgb(var(--theme-primary-rgb) / .12); }
      .canvas-ai-prompt header { display:flex; align-items:center; gap:7px; color:var(--theme-accent-bright); }
      .canvas-ai-prompt header strong { color:#edf8ff; font:750 11px Archivo,system-ui,sans-serif; }
      .canvas-ai-prompt form { display:grid; gap:8px; }
      .canvas-ai-prompt textarea { width:100%; min-height:72px; padding:8px 9px; resize:none; border:1px solid #314a61; border-radius:8px; outline:0; color:#e7f0f7; background:#07111d; font:12px/1.45 Archivo,system-ui,sans-serif; box-sizing:border-box; }
      .canvas-ai-prompt textarea:focus { border-color:var(--theme-primary); box-shadow:0 0 0 2px rgb(var(--theme-primary-rgb) / .14); }
      .canvas-ai-prompt textarea::placeholder { color:#667e94; }
      .canvas-ai-prompt footer { display:flex; justify-content:flex-end; gap:6px; }
      .canvas-ai-prompt footer button { min-height:30px; padding:0 10px; border:1px solid #344b61; border-radius:7px; color:#aebfd0; background:#101c29; font:700 10px Archivo,system-ui,sans-serif; cursor:pointer; }
      .canvas-ai-prompt footer button.primary { border-color:#3ec8e7; color:#061017; background:linear-gradient(135deg,#67e8f9,#2bb4ee); }
      .canvas-ai-prompt footer button:disabled { opacity:.42; cursor:not-allowed; }
      .canvas-inline-editor { position:absolute; z-index:24; padding:8px; border:2px solid var(--theme-primary); border-radius:7px; color:#e2e8f0; background:rgba(8,15,28,.98); box-shadow:0 10px 30px rgba(0,0,0,.45); font:14px Archivo,system-ui,sans-serif; resize:none; outline:none; }
      .canvas-inline-editor--edge { text-align:center; }
      .canvas-inline-editor--card { display:flex; flex-direction:column; gap:6px; padding:10px; }
      .canvas-inline-editor--card textarea { width:100%; box-sizing:border-box; resize:none; border:1px solid rgba(148,163,184,.25); border-radius:6px; padding:6px 8px; background:rgba(15,23,42,.9); color:#e2e8f0; font:inherit; outline:none; }
      .canvas-inline-editor--card textarea:focus { border-color:var(--theme-primary); }
      .canvas-inline-editor__title { font-weight:700 !important; font-size:15px !important; }
      .canvas-inline-editor__subtitle { font-size:13px !important; color:#cbd5e1 !important; }
      .canvas-inline-editor--card small { color:#94a3b8; font-size:11px; }
      .canvas-bpmn-lane-drop-indicator { position:absolute; z-index:18; height:4px; border-radius:999px; pointer-events:none; transform-origin:0 50%; background:var(--theme-accent); box-shadow:0 0 0 2px rgb(var(--theme-primary-rgb) / .28),0 0 15px rgb(var(--theme-primary-rgb) / .75); }
      .canvas-bpmn-lane-drop-indicator::before,.canvas-bpmn-lane-drop-indicator::after { position:absolute; top:50%; width:10px; height:10px; border:2px solid var(--theme-accent); border-radius:50%; background:var(--theme-panel); content:''; transform:translateY(-50%); }
      .canvas-bpmn-lane-drop-indicator::before { left:-5px; }
      .canvas-bpmn-lane-drop-indicator::after { right:-5px; }
      .canvas-bpmn-lane-tooltip { position:absolute; z-index:26; display:grid; gap:3px; max-width:min(340px,calc(100% - 12px)); padding:8px 10px; border:1px solid var(--theme-canvas-label-border); border-radius:7px; color:var(--theme-canvas-text); background:var(--theme-canvas-label); box-shadow:0 10px 28px rgba(0,0,0,.48); font:600 12px/1.35 Archivo,system-ui,sans-serif; overflow-wrap:anywhere; pointer-events:none; }
      .canvas-bpmn-lane-tooltip--pool { max-width:min(520px,calc(100% - 12px)); font-size:12px; white-space:normal; }
      .canvas-bpmn-lane-tooltip__section-title { margin-top:4px; font-weight:700; }
      .canvas-bpmn-lane-tooltip ul { display:grid; gap:4px; margin:2px 0 0; padding-left:18px; font-weight:500; }
      .canvas-bpmn-lane-tooltip li { padding-left:1px; }
      .canvas-bpmn-lane-tooltip__role-usage { display:inline-block; margin-left:7px; padding:1px 5px; border:1px solid color-mix(in srgb,var(--theme-canvas-text) 30%,transparent); border-radius:999px; font-size:11px; font-weight:700; }
      .canvas-bpmn-lane-tooltip[hidden] { display:none; }
      .canvas-bpmn-control-tooltip { position:absolute; z-index:26; display:grid; gap:3px; max-width:min(330px,calc(100% - 12px)); padding:8px 10px; border:1px solid var(--theme-canvas-label-border); border-radius:7px; color:var(--theme-canvas-text); background:var(--theme-canvas-label); box-shadow:0 10px 28px rgba(0,0,0,.48); font:500 11px/1.35 Archivo,system-ui,sans-serif; overflow-wrap:anywhere; pointer-events:none; }
      .canvas-bpmn-control-tooltip strong { font-weight:750; }
      .canvas-bpmn-control-tooltip span { white-space:pre-line; }
      .canvas-bpmn-control-tooltip__summary { color:var(--theme-canvas-text); }
      .canvas-bpmn-control-tooltip__action { margin-top:2px; color:var(--theme-accent); font-weight:700; }
      .canvas-bpmn-control-tooltip[hidden] { display:none; }
      .canvas-bpmn-element-tooltip { position:absolute; z-index:25; display:grid; gap:3px; max-width:min(380px,calc(100% - 12px)); padding:9px 11px; border:1px solid var(--theme-canvas-label-border); border-radius:7px; color:var(--theme-canvas-text); background:var(--theme-canvas-label); box-shadow:0 10px 28px rgba(0,0,0,.48); font:500 12px/1.35 Archivo,system-ui,sans-serif; overflow-wrap:anywhere; pointer-events:none; }
      .canvas-bpmn-element-tooltip strong { font-size:13px; font-weight:750; }
      .canvas-bpmn-element-tooltip__type { color:var(--theme-accent); font-weight:700; }
      .canvas-bpmn-element-tooltip__context { color:color-mix(in srgb,var(--theme-canvas-text) 78%,transparent); }
      .canvas-bpmn-element-tooltip[hidden] { display:none; }
      .canvas-paste-menu button strong,.canvas-paste-menu button small { display:block; }
      .canvas-paste-menu button small { max-width:238px; margin-top:3px; color:#71869f; font-size:10px; line-height:1.35; white-space:normal; }
      @media (pointer:coarse), (max-width:640px) { .canvas-context-menu button { min-height:44px; } }
    `
    shadow.replaceChildren(style, mount)
    const engine = new CanvasEngine({
      host: mount, store, snapshot, readOnly, theme: theme.canvas, flowAnimation, timelineAppearance, connectorSnapping, definitionPlacementStatuses,
      ...(canEditTimeline ? {
        onScheduleMove: (...args: Parameters<Props['onScheduleMove']>) => scheduleMoveRef.current(...args),
        onDeleteTimelineTask, onDependencyPick,
        onEditTimelineLaneLabel: (laneId: string) => timelineLaneActionsRef.current.onEditTimelineLaneLabel?.(laneId),
        onRemoveTimelineLane: (laneId: string) => timelineLaneActionsRef.current.onRemoveTimelineLane?.(laneId),
        onReorderTimelineLane: (timelineId, laneId, targetLaneId, position) => timelineLaneActionsRef.current.onReorderTimelineLane?.(timelineId, laneId, targetLaneId, position),
        onTimelineTaskStatusChange: (...args: Parameters<Props['onTimelineTaskStatusChange']>) => timelineContextActionsRef.current.onTimelineTaskStatusChange(...args),
        onTimelineTaskTypeChange: (...args: Parameters<Props['onTimelineTaskTypeChange']>) => timelineContextActionsRef.current.onTimelineTaskTypeChange(...args),
        onTimelineTaskAppearanceChange: (taskId, patch) => timelineContextActionsRef.current.onTimelineTaskAppearanceChange?.(taskId, patch),
        onManageTimelineTaskDependencies: (...args: Parameters<Props['onManageTimelineTaskDependencies']>) => timelineContextActionsRef.current.onManageTimelineTaskDependencies(...args),
        onAssignTimelineTask: (...args: Parameters<Props['onAssignTimelineTask']>) => timelineContextActionsRef.current.onAssignTimelineTask(...args),
        ...(onCreateTimelineTask ? { onCreateTimelineTask: (intent: TimelineTaskCreationIntent) => createTimelineTaskRef.current?.(intent) } : {}),
      } : {}),
      onTimelineBranchToggle: (timelineTaskId) => timelineContextActionsRef.current.onTimelineBranchToggle?.(timelineTaskId),
      ...(onOpenTimelineTaskNotes ? { onOpenTimelineTaskNotes: (taskId: string, intent: TaskNotesIntent) => openTimelineTaskNotesRef.current?.(taskId, intent) } : {}),
      onRevealTimelineTaskInTable: (timelineNodeId, timelineTaskId) => revealTimelineTableRowRef.current(timelineNodeId, timelineTaskId),
      onCreateBpmnPoolFromLanes: (laneIds) => bpmnActionsRef.current.onCreateBpmnPoolFromLanes?.(laneIds),
      onAddBpmnContent: (containerId) => bpmnActionsRef.current.onAddBpmnContent?.(containerId),
      onEditBpmnElement: (nodeId, target) => bpmnActionsRef.current.onEditBpmnElement?.(nodeId, target),
      onRenameBpmnElement: (nodeId, name) => bpmnActionsRef.current.onRenameBpmnElement?.(nodeId, name),
      onAddBpmnLane: (containerId) => bpmnActionsRef.current.onAddBpmnLane?.(containerId),
      onDeleteBpmnPool: (poolId) => deleteBpmnPoolRef.current(poolId),
      onRepairBpmnSpacing: (processId) => bpmnActionsRef.current.onRepairBpmnSpacing?.(processId),
      onAutoLayoutBpmn: (containerId) => bpmnActionsRef.current.onAutoLayoutBpmn?.(containerId),
      onOpenBpmnControls: (processId, nodeId, controlId) => bpmnActionsRef.current.onOpenBpmnControls?.(processId, nodeId, controlId),
      onValidateBpmn: (processId) => bpmnActionsRef.current.onValidateBpmn?.(processId),
      onExportBpmn: (processId) => bpmnActionsRef.current.onExportBpmn?.(processId),
      onExportBpmnPdf: (processId) => bpmnActionsRef.current.onExportBpmnPdf?.(processId),
      onAddOrgChartRole: (nodeId) => orgChartActionsRef.current.onAddOrgChartRole?.(nodeId),
      onAutoLayoutOrgChart: (nodeId) => orgChartActionsRef.current.onAutoLayoutOrgChart?.(nodeId),
      onOpenDbml: (databaseId, nodeId, view) => dbmlActionsRef.current.onOpenDbml?.(databaseId, nodeId, view),
      onOpenSharedStructure: (tableNodeId) => dbmlActionsRef.current.onOpenSharedStructure?.(tableNodeId),
      onOpenDbmlTableInstances: (tableId) => dbmlActionsRef.current.onOpenDbmlTableInstances?.(tableId),
      onAutoLayoutDbml: (databaseId, mode) => dbmlActionsRef.current.onAutoLayoutDbml?.(databaseId, mode),
      onIsolateDbmlTable: (tableId) => dbmlActionsRef.current.onIsolateDbmlTable?.(tableId),
      onRemoveDbmlTableFromGroup: (table) => dbmlActionsRef.current.onRemoveDbmlTableFromGroup?.(table),
      onViewRelationships,
      onEditItem: (modelObjectId, nodeId) => editItemRef.current?.(modelObjectId, nodeId),
      onChangeItem: (nodeId) => changeReferenceRef.current.onChangeItem?.(nodeId),
      onChangeDatabaseRecord: (nodeId) => changeReferenceRef.current.onChangeDatabaseRecord?.(nodeId),
      onEditContentLinks: (nodeId) => setContentLinkNodeId(nodeId),
      onCropImage: (node) => setCropDraft({ nodeId: node.id, crop: normalizeImageCrop(node.payload.crop) }),
      onOpenBoardReference: (targetBoardId) => openBoardReferenceRef.current?.(targetBoardId),
      onOpenContentLinks: (nodeId, anchor) => {
        contentLinkReturnFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
        setContentLinkMenu({ nodeId, x: anchor.x, y: anchor.y })
      },
      onEditPresentationStatus: (nodeId) => setPresentationStatusEditorNodeId(nodeId),
      onAskOrAddWithAI: (request) => askOrAddWithAIRef.current?.(request),
      onInsertAt: (point) => emptyCanvasActionsRef.current.onInsertAt?.(point),
      onCreateItemAt: (point) => emptyCanvasActionsRef.current.onCreateItemAt?.(point),
      onCreateCombinedTimelineView: (nodes) => combinedTimelineActionsRef.current.onCreateCombinedTimelineView?.(nodes),
      onManageCombinedTimelineView: (node) => combinedTimelineActionsRef.current.onManageCombinedTimelineView?.(node),
      onCanvasClick: (point) => canvasClickRef.current?.(point) || false,
      onUndo: () => historyActionsRef.current.onUndo?.(),
      onRedo: () => historyActionsRef.current.onRedo?.(),
      onDuplicateModelObjects: onDuplicateModelObjects
        ? (ids) => duplicateModelObjectsRef.current?.(ids) || Promise.reject(new Error('Item duplication is unavailable'))
        : undefined,
      onCanvasNodeDrop: (intent, timelineTarget) => {
        if (!canEditTimeline) return
        const sourceIds = [...new Set(intent.sourceIds?.length ? intent.sourceIds : [intent.sourceId])]
        const sources = sourceIds.map((id) => store.doc.board.nodes[id]).filter((node): node is CanvasNode => Boolean(node))
        const source = store.doc.board.nodes[intent.sourceId] || sources[0]
        const target = store.doc.board.nodes[intent.targetId]
        if (!source || !target || sources.length !== sourceIds.length) return
        if (intent.kind === 'timeline-task') {
          if (!timelineTarget) return
          void (confirmCanvasItemTimelineDropRef.current?.(source, target) || Promise.resolve(false)).then((confirmed) => {
            if (confirmed) canvasItemDropRef.current?.(source, timelineTarget)
          })
          return
        }
        if (intent.kind === 'dbml-table-group') {
          dbmlActionsRef.current.onDbmlTableGroupDrop?.(source, target, intent.position)
          return
        }
        void (chooseCanvasItemDropRef.current?.(sources, target) || Promise.resolve(null)).then((decision) => {
          if (sources.length > 1) {
            if (decision === 'attach' && intent.relationship === 'visual-attachment') store.actions.attachCanvasNodes(sourceIds, intent.targetId)
            else if (decision === 'child' && intent.relationship === 'semantic-child') store.actions.makeCanvasItemsChildren(sourceIds, intent.targetId)
            return
          }
          if (decision === 'attach') store.actions.attachCanvasNode(intent.sourceId, intent.targetId, intent.position)
          else if (decision === 'child') store.actions.makeCanvasItemChild(intent.sourceId, intent.targetId, intent.position)
          else if (decision === 'separate') store.actions.detachCanvasNode(intent.sourceId)
        })
      },
      onViewModeChange,
      onInteractiveReady: () => onInteractiveReadyRef.current?.(),
    })
    engineRef.current = engine
    void engine.mount()
    return () => {
      engine.destroy()
      engineRef.current = null
      shadow.replaceChildren()
    }
  }, [store, canEditTimeline, readOnly])

  useEffect(() => engineRef.current?.setSnapshot(snapshot), [snapshot])
  useEffect(() => engineRef.current?.setDefinitionPlacementStatuses?.(definitionPlacementStatuses), [definitionPlacementStatuses])
  useEffect(() => engineRef.current?.setTimelineBranchStates(timelineBranchStates), [timelineBranchStates])
  useEffect(() => engineRef.current?.setTimelineLaneHierarchyFilters?.(timelineLaneHierarchyFilters), [timelineLaneHierarchyFilters])
  useEffect(() => engineRef.current?.setTimelineContextTaskIds?.(timelineContextTaskIds), [timelineContextTaskIds])
  useEffect(() => engineRef.current?.setTimelineOutlineCodes?.(timelineOutlineCodes), [timelineOutlineCodes])
  useEffect(() => engineRef.current?.setTheme(theme.canvas), [theme])
  useEffect(() => engineRef.current?.setFlowAnimationPreferences?.(flowAnimation), [flowAnimation])
  useEffect(() => engineRef.current?.setTimelineAppearancePreferences?.(timelineAppearance), [timelineAppearance])
  useEffect(() => engineRef.current?.setConnectorSnappingPreferences?.(connectorSnapping), [connectorSnapping])
  useEffect(() => engineRef.current?.setCollapsedDbmlGroups?.(collapsedDbmlGroupIds), [collapsedDbmlGroupIds])

  useEffect(() => {
    const stage = stageRef.current
    if (!stage || typeof ResizeObserver === 'undefined') return
    const update = () => setStageViewport({ width: stage.clientWidth, height: stage.clientHeight })
    const observer = new ResizeObserver(update)
    observer.observe(stage)
    update()
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    setMaximisedTableRatio(maximisedTimelineTableRatios.get(snapshot.board.id) || .5)
  }, [snapshot.board.id])

  useEffect(() => {
    maximisedWheelInputRef.current.reset()
  }, [maximisedTimelineId])

  useEffect(() => {
    if (!maximisedTimelineId) {
      engineRef.current?.setMaximisedTimelineViewport?.(null)
      return
    }
    const overlay = timelineOverlaysRef.current.find((candidate) => candidate.node.id === maximisedTimelineId)
    if (!overlay || !stageViewport.width || !maximisedEffectiveChartHeight) return
    // Maximised mode is a transient 1:1 presentation viewport. It must never
    // persist screen-sized dimensions back into the canvas node.
    engineRef.current?.setMaximisedTimelineViewport?.({
      nodeId: overlay.node.id,
      width: stageViewport.width,
      height: maximisedEffectiveChartHeight,
    })
    store.actions.updateCamera({
      focusX: overlay.node.x + stageViewport.width / 2,
      // The renderer still fills the full canvas stage while the table is an
      // HTML dock above it. Anchor the timeline at the stage origin so its
      // chart viewport lines up with the maximised header and divider instead
      // of being vertically centred in the unused canvas area.
      focusY: overlay.node.y + stageViewport.height / 2,
      zoom: 1,
      pitch: Math.PI / 2,
      yaw: 0,
      panX: 0,
      panY: 0,
    })
  }, [maximisedEffectiveChartHeight, maximisedTimelineId, stageViewport.height, stageViewport.width, store])

  useEffect(() => {
    if (!maximisedTimelineId) return
    const restoreOnEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      restoreMaximisedTimeline()
    }
    document.addEventListener('keydown', restoreOnEscape)
    return () => document.removeEventListener('keydown', restoreOnEscape)
  }, [maximisedTimelineId])

  useEffect(() => {
    let frame = 0
    const update = () => {
      if (frame) return
      frame = requestAnimationFrame(() => {
        frame = 0
        const camera = store.$camera.get()
        if (overlayViewportRef.current) overlayViewportRef.current.style.transform = `translate3d(${camera.panX}px,${camera.panY}px,0)`
      })
    }
    update()
    const unsubscribe = store.$camera.listen(update)
    return () => {
      unsubscribe()
      if (frame) cancelAnimationFrame(frame)
    }
  }, [store])

  useEffect(() => () => {
    if (middlePanFrameRef.current) cancelAnimationFrame(middlePanFrameRef.current)
  }, [])

  useEffect(() => {
    const stage = stageRef.current
    if (!stage) return
    const routeOverlayWheel = (event: WheelEvent) => {
      const maximisedId = maximisedTimelineIdRef.current
      if (maximisedId) {
        const overlay = timelineOverlaysRef.current.find((candidate) => candidate.node.id === maximisedId)
        if (!overlay) return
        event.preventDefault()
        event.stopPropagation()
        const unit = event.deltaMode === WheelEvent.DOM_DELTA_LINE ? 16 : event.deltaMode === WheelEvent.DOM_DELTA_PAGE ? stage.clientHeight : 1
        // Maximise mode is the one deliberate exception to normal canvas wheel
        // ownership. Reuse the same device classifier, but ignore Ctrl/Meta so
        // physical wheels remain strictly vertical while trackpads keep both axes.
        const physicalMouseWheel = maximisedWheelInputRef.current.shouldZoom({
          deltaMode: event.deltaMode,
          deltaX: event.deltaX,
          deltaY: event.deltaY,
          wheelDelta: (event as WheelEvent & { wheelDelta?: number }).wheelDelta,
          wheelDeltaY: (event as WheelEvent & { wheelDeltaY?: number }).wheelDeltaY,
        })
        const deltaX = physicalMouseWheel ? 0 : event.deltaX * unit
        const deltaY = event.deltaY * unit
        const frame = [...stage.querySelectorAll<HTMLElement>('.timeline-object-frame')].find((candidate) => candidate.dataset.timelineNodeId === maximisedId)
        const tableRegion = frame?.querySelector<HTMLElement>('.timeline-object-table') || null
        const tableScroller = tableRegion?.querySelector<HTMLElement>('.timeline-table__scroll') || null
        const overTableRail = event.target instanceof Element && Boolean(event.target.closest('.timeline-sticky-scrollbar--table'))
        const overTable = overTableRail || Boolean(tableRegion && event.clientY >= tableRegion.getBoundingClientRect().top)
        if (overTable && tableScroller) {
          tableScroller.scrollLeft = clamp(tableScroller.scrollLeft + deltaX, 0, Math.max(0, tableScroller.scrollWidth - tableScroller.clientWidth))
          tableScroller.scrollTop = clamp(tableScroller.scrollTop + deltaY, 0, Math.max(0, tableScroller.scrollHeight - tableScroller.clientHeight))
          tableScroller.dispatchEvent(new Event('scroll'))
          return
        }
        const node = store.doc.board.nodes[maximisedId]
        if (!node) return
        const chartRegion = frame?.querySelector<HTMLElement>('.timeline-object-chart-region')
        const chartWidth = chartRegion?.clientWidth || stage.clientWidth
        const chartHeight = (chartRegion?.clientHeight || Math.max(0, stage.clientHeight / 2 - 44)) + 44
        const maximumX = Math.max(0, overlay.contentChartWidth - chartWidth)
        const maximumY = Math.max(0, overlay.contentChartHeight - chartHeight)
        const current = maximisedTimelineScrollRef.current?.nodeId === maximisedId
          ? maximisedTimelineScrollRef.current
          : { nodeId: maximisedId, x: Math.max(0, Number(node.payload.timelineScrollX) || 0), y: Math.max(0, Number(node.payload.timelineScrollY) || 0) }
        const nextX = clamp(current.x + deltaX, 0, maximumX)
        const nextY = clamp(current.y + deltaY, 0, maximumY)
        if (nextX !== current.x) updateMaximisedTimelineScrollRef.current(maximisedId, 'x', nextX)
        if (nextY !== current.y) updateMaximisedTimelineScrollRef.current(maximisedId, 'y', nextY)
        return
      }
      const target = event.target instanceof Element ? event.target : null
      if (!target) return
      const overlay = target.closest('.timeline-object-table, .timeline-object-header, .timeline-object-body, .timeline-sticky-scrollbar')
      if (!overlay) return
      // NORMAL CANVAS INPUT INVARIANT: overlays and scrollbar rails never own
      // wheel gestures. Physical wheels zoom and trackpads pan the canvas. The
      // only deliberate exception is the isolated maximised workspace above.
      if (!engineRef.current?.handleOverlayWheel(event)) return
      event.stopPropagation()
    }
    stage.addEventListener('wheel', routeOverlayWheel, { capture: true, passive: false })
    return () => stage.removeEventListener('wheel', routeOverlayWheel, { capture: true })
  }, [])

  const committedCamera = { ...cameraProjection, ...store.$camera.get() }
  const overlayProjector = createCameraProjector(committedCamera, stageViewport)
  const projectedLiveCursors = remoteCursors.map((cursor) => ({
    cursor,
    point: overlayProjector.project(cursor.x, cursor.y, cursor.layerIndex * store.$floorSpacing.get()),
  })).filter(({ point }) => point.visible && point.x >= -40 && point.y >= -40 && point.x <= stageViewport.width + 40 && point.y <= stageViewport.height + 40)
  const visibleTimelineOverlays = !stageViewport.width || !stageViewport.height ? timelineOverlays : timelineOverlays.filter((overlay) => {
    if (maximisedTimelineId === overlay.node.id) return true
    const envelope = projectedNodeEnvelope(
      overlay.node,
      { width: overlay.renderedWidth, height: overlay.chartHeight + (overlay.tableHeight ? overlay.tableHeight + 2 : 0) },
      timelineProjectionHeight(committedCamera, overlay.node, store.$floorSpacing.get()),
      overlayProjector,
    )
    return envelopeIntersectsViewport(envelope, stageViewport)
      && (selection.nodes.has(overlay.node.id) || Math.min(envelope?.width || 0, envelope?.height || 0) >= CANVAS_SCENE_BUDGET.minimumDetailPx)
  })

  const canvasObjects = useMemo(() => accessibleCanvasObjects(store, definitionPlacementStatuses), [store, boardRevision, canvasDataRevision, activeLayer, definitionPlacementStatuses])
  const selectedObjectId = [...selection.nodes, ...selection.edges][0]
  const requestedAccessibleObjectId = selectedObjectId || accessibleObjectId
  const accessibleObjectIndex = Math.max(0, canvasObjects.findIndex((item) => item.id === requestedAccessibleObjectId))
  const accessibleObject = canvasObjects[accessibleObjectIndex]
  const treeFoldState = useStore(store.$treeFolds)
  const accessibleFoldCount = accessibleObject?.kind === 'node' ? new Set(treeEdges(store.doc.board, true).children.get(accessibleObject.node.id) || []).size : 0
  const accessibleFolded = accessibleObject?.kind === 'node' && accessibleFoldCount > 0 && treeFoldState && isTreeNodeFolded(accessibleObject.node, store.treeFolds())
  const accessibleModelObjectId = accessibleObject?.kind === 'node'
    && accessibleObject.node.payload.modelObjectReference === true
    && Boolean(accessibleObject.node.model_object_id)
    && !accessibleObject.node.node_type.startsWith('bpmn')
    && !accessibleObject.node.node_type.startsWith('dbml')
    && !['timeline', 'combinedTimelineView'].includes(accessibleObject.node.node_type)
    ? accessibleObject.node.model_object_id
    : null
  const accessibleLinks = accessibleObject?.kind === 'node' ? contentLinks(accessibleObject.node) : []
  const accessibleLinksPending = accessibleObject?.kind === 'node'
    && store.data.snapshot.contentLinksDeferred?.includes(accessibleObject.node.id) === true
  const accessibleLaneActor = accessibleObject?.kind === 'node' && accessibleObject.node.node_type === 'bpmnLane'
    ? laneActorBinding(accessibleObject.node)
    : null
  const accessibleAgent = accessibleObject?.kind === 'node'
    ? agentActivityBinding(accessibleObject.node)
    : null
  const accessibleDescription = accessibleObject
    ? `${accessibleObjectDescription(accessibleObject, accessibleObjectIndex, canvasObjects.length)}${accessibleObject.kind === 'node' && accessibleObject.node.node_type === 'bpmnLane' ? ` ${laneActorAccessibleDescription(accessibleObject.node)}` : ''}${accessibleObject.kind === 'node' && accessibleAgent ? ` ${agentActivityAccessibleDescription(accessibleObject.node)}` : ''}`
    : 'No visible canvas objects'

  const revealAccessibleObject = (requestedIndex: number) => {
    if (!canvasObjects.length) return
    const index = (requestedIndex + canvasObjects.length) % canvasObjects.length
    const item = canvasObjects[index]
    setAccessibleObjectId(item.id)
    store.actions.setTool('select')
    store.actions.setTimelineTaskSelection([])
    store.actions.setActiveLayer(item.layer)
    store.actions.setSelection(item.kind === 'node' ? [item.id] : [], item.kind === 'edge' ? [item.id] : [])
    const board = store.doc.board
    if (item.kind === 'node') {
      const size = nodeVisualSize(item.node, snapshot, store.doc.board)
      store.actions.setCamera({ focusX: item.node.x + size.width / 2, focusY: item.node.y + size.height / 2, pitch: Math.PI / 2, yaw: 0, panX: 0, panY: 0 })
    } else {
      const edge = board.edges[item.id]
      const source = edge.source_node_id ? board.nodes[edge.source_node_id] : null
      const target = edge.target_node_id ? board.nodes[edge.target_node_id] : null
      const points = [
        source ? { x: source.x + source.width / 2, y: source.y + source.height / 2 } : edge.source,
        ...edge.waypoints,
        target ? { x: target.x + target.width / 2, y: target.y + target.height / 2 } : edge.target,
      ].filter((point): point is { x: number; y: number } => Number.isFinite(point.x) && Number.isFinite(point.y))
      if (points.length) {
        store.actions.setCamera({
          focusX: points.reduce((sum, point) => sum + point.x, 0) / points.length,
          focusY: points.reduce((sum, point) => sum + point.y, 0) / points.length,
          pitch: Math.PI / 2,
          yaw: 0,
          panX: 0,
          panY: 0,
        })
      }
    }
    setAccessibilityAnnouncement(`Selected ${accessibleObjectDescription(item, index, canvasObjects.length)}`)
  }

  return <div ref={stageRef} data-camera-revision={cameraRevision} data-visible-timeline-overlays={visibleTimelineOverlays.length} className={`canvas-stage ${placementActive ? 'canvas-stage--placing' : ''} ${maximisedTimelineId ? 'canvas-stage--timeline-maximised' : ''} ${externalFileDragDepth ? 'canvas-stage--file-drag-over' : ''}`.trim()} onPointerDownCapture={(event) => {
    if (contentLinkMenu && !contentLinkMenuRef.current?.contains(event.target as Node)) closeContentLinkMenu()
    if (event.button !== 1) return
    event.preventDefault()
    event.stopPropagation()
    if (maximisedTimelineIdRef.current) return
    const camera = store.$camera.get()
    middlePanRef.current = {
      pointerId: event.pointerId,
      startClientX: event.clientX,
      startClientY: event.clientY,
      lastClientX: event.clientX,
      lastClientY: event.clientY,
      nextClientX: event.clientX,
      nextClientY: event.clientY,
      panX: camera.panX,
      panY: camera.panY,
      nextPanX: camera.panX,
      nextPanY: camera.panY,
    }
    event.currentTarget.setPointerCapture?.(event.pointerId)
  }} onPointerMoveCapture={(event) => {
    const livePoint = engineRef.current?.resolveCanvasPoint(event.clientX, event.clientY)
    if (livePoint) onLiveCursorMove?.({ ...livePoint, layerIndex: activeLayer })
    const pan = middlePanRef.current
    if (!pan || event.pointerId !== pan.pointerId) return
    event.preventDefault()
    event.stopPropagation()
    pan.nextClientX = event.clientX
    pan.nextClientY = event.clientY
    pan.nextPanX = pan.panX + event.clientX - pan.startClientX
    pan.nextPanY = pan.panY + event.clientY - pan.startClientY
    const stage = event.currentTarget
    if (!middlePanFrameRef.current) middlePanFrameRef.current = requestAnimationFrame(() => {
      middlePanFrameRef.current = 0
      const latest = middlePanRef.current
      if (latest) applyMiddlePan(store, stage, latest)
    })
  }} onPointerUpCapture={(event) => {
    const pan = middlePanRef.current
    if (!pan || event.pointerId !== pan.pointerId) return
    event.preventDefault()
    event.stopPropagation()
    if (middlePanFrameRef.current) cancelAnimationFrame(middlePanFrameRef.current)
    middlePanFrameRef.current = 0
    pan.nextClientX = event.clientX
    pan.nextClientY = event.clientY
    pan.nextPanX = pan.panX + event.clientX - pan.startClientX
    pan.nextPanY = pan.panY + event.clientY - pan.startClientY
    applyMiddlePan(store, event.currentTarget, pan)
    store.actions.updateCamera(cameraWithCommittedScreenPan(store.$camera.get(), {
      width: event.currentTarget.clientWidth,
      height: event.currentTarget.clientHeight,
    }))
    store.actions.commitCamera()
    middlePanRef.current = null
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId)
  }} onPointerCancelCapture={(event) => {
    if (middlePanRef.current?.pointerId !== event.pointerId) return
    if (middlePanFrameRef.current) cancelAnimationFrame(middlePanFrameRef.current)
    middlePanFrameRef.current = 0
    store.actions.updateCamera(cameraWithCommittedScreenPan(store.$camera.get(), {
      width: event.currentTarget.clientWidth,
      height: event.currentTarget.clientHeight,
    }))
    store.actions.commitCamera()
    middlePanRef.current = null
  }} onPointerLeave={() => onLiveCursorMove?.(null)} onAuxClickCapture={(event) => {
    if (event.button === 1) event.preventDefault()
  }} onDragEnter={(event) => {
    if (!event.dataTransfer.types.includes('Files')) return
    event.preventDefault()
    event.dataTransfer.dropEffect = 'copy'
    setExternalFileDragDepth((depth) => depth + 1)
  }} onDragLeave={(event) => {
    if (!event.dataTransfer.types.includes('Files')) return
    event.preventDefault()
    setExternalFileDragDepth((depth) => Math.max(0, depth - 1))
  }} onDragOver={(event) => {
    if (event.dataTransfer.types.includes('Files') || event.dataTransfer.types.includes('application/x-project-task') || event.dataTransfer.types.includes('application/x-assignment-role') || event.dataTransfer.types.includes(CANVAS_SHAPE_DRAG_TYPE)) {
      event.preventDefault(); event.dataTransfer.dropEffect = 'copy'
    }
  }} onDrop={(event) => {
    if (event.dataTransfer.types.includes('Files')) {
      event.preventDefault()
      setExternalFileDragDepth(0)
      const point = engineRef.current?.resolveCanvasPoint(event.clientX, event.clientY)
      if (point) onExternalFileDrop?.(Array.from(event.dataTransfer.files), point)
      return
    }
    const taskId = event.dataTransfer.getData('application/x-project-task')
    const responsibility = event.dataTransfer.getData('application/x-assignment-role')
    const canvasTool = event.dataTransfer.getData(CANVAS_SHAPE_DRAG_TYPE)
    if (isCanvasPaletteShape(canvasTool)) {
      event.preventDefault()
      engineRef.current?.createToolAt(canvasTool, event.clientX, event.clientY)
    } else if (taskId) {
      event.preventDefault()
      const target = engineRef.current?.resolveTimelineDrop(event.clientX, event.clientY)
      if (target) onTaskDrop?.(taskId, target)
    } else if (responsibility) {
      event.preventDefault()
      const targetTaskId = engineRef.current?.resolveTimelineTaskDrop(event.clientX, event.clientY)
      if (targetTaskId) onAssignmentDrop(targetTaskId, responsibility)
    }
  }}>
    {externalFileDragDepth > 0 && <div className="canvas-file-drop-overlay" role="status">Drop one BPMN or image file</div>}
    <div className="canvas-surface" ref={hostRef} />
    {projectedLiveCursors.map(({ cursor, point }) => <div
      className="live-project-cursor"
      key={cursor.userId}
      style={{ '--cursor-x': `${point.x}px`, '--cursor-y': `${point.y}px` } as CSSProperties}
      aria-hidden="true"
    ><svg viewBox="0 0 24 24"><path d="M4 3.5 19 13l-7 .9-3.7 6.1z" /></svg><span><b>{cursor.displayName}</b></span></div>)}
    <section className="canvas-accessibility-navigator" aria-label="Canvas object navigator" onKeyDown={(event) => {
      if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') { event.preventDefault(); revealAccessibleObject(accessibleObjectIndex - 1) }
      else if (event.key === 'ArrowRight' || event.key === 'ArrowDown') { event.preventDefault(); revealAccessibleObject(accessibleObjectIndex + 1) }
      else if (event.key === 'Home') { event.preventDefault(); revealAccessibleObject(0) }
      else if (event.key === 'End') { event.preventDefault(); revealAccessibleObject(canvasObjects.length - 1) }
    }}>
      <span className="canvas-accessibility-navigator__title">Canvas objects</span>
      <button type="button" disabled={!canvasObjects.length} aria-label="Previous canvas object" onClick={() => revealAccessibleObject(accessibleObjectIndex - 1)}>Previous</button>
      <button type="button" disabled={!canvasObjects.length} aria-label={`Show ${accessibleDescription}`} onClick={() => revealAccessibleObject(accessibleObjectIndex)}>{accessibleDescription}</button>
      <button type="button" disabled={!canvasObjects.length} aria-label="Next canvas object" onClick={() => revealAccessibleObject(accessibleObjectIndex + 1)}>Next</button>
      {accessibleLaneActor && <details className="canvas-accessibility-navigator__lane-actor">
        <summary>{laneActorApplicationRoleLabel(accessibleLaneActor.application_roles.length)}</summary>
        <p>Mapping: {accessibleLaneActor.mapping_state.replace('_', ' ')}</p>
        {accessibleLaneActor.application_roles.length ? <ul>{sortedLaneApplicationRoles(accessibleLaneActor.application_roles).map((role) => <li key={`${role.application_key}:${role.role_key}`}><strong>{laneApplicationRoleName(role)}</strong> - {laneApplicationRoleUsageLabel(role)}</li>)}</ul> : <p>No application roles assigned</p>}
        <details>
          <summary>Show technical identifiers and metadata</summary>
          {!!accessibleLaneActor.role_release && <p>Role release: {accessibleLaneActor.role_release.release_key}, version {accessibleLaneActor.role_release.version}, digest {accessibleLaneActor.role_release.content_digest}</p>}
          {sortedLaneApplicationRoles(accessibleLaneActor.application_roles).map((role) => <p key={`${role.application_key}:${role.role_key}:technical`}>{laneApplicationRoleName(role)}: application {role.application_key}, application version {role.application_version_reference}, role {role.role_key}</p>)}
        </details>
      </details>}
      {accessibleAgent && <details className="canvas-accessibility-navigator__lane-actor">
        <summary>AI classification</summary>
        <p>{agentClassificationLabel(accessibleAgent)}</p>
      </details>}
      {accessibleObject?.kind === 'node' && accessibleObject.node.payload.boardReference === true && <button type="button" aria-label={`Open linked board ${String(accessibleObject.node.payload.targetBoardName || accessibleObject.label)}`} onClick={() => openBoardReferenceRef.current?.(String(accessibleObject.node.payload.targetBoardId || ''))}>Open linked board</button>}
      {accessibleObject?.kind === 'node' && accessibleModelObjectId && <button
        type="button"
        aria-label={`${['item', 'role'].includes(String(accessibleObject.node.payload.modelObjectType)) ? 'Edit item' : 'View details'} ${accessibleObject.label}`}
        onClick={() => editItemRef.current?.(accessibleModelObjectId, accessibleObject.node.id)}
      >{['item', 'role'].includes(String(accessibleObject.node.payload.modelObjectType)) ? 'Edit item' : 'View details'}</button>}
      {accessibleObject?.kind === 'node' && accessibleFoldCount > 0 && <button type="button" aria-expanded={!accessibleFolded} onClick={() => store.actions.toggleTreeFold(accessibleObject.node.id)}>{accessibleFolded ? `Show ${accessibleFoldCount} item${accessibleFoldCount === 1 ? '' : 's'} under ${accessibleObject.label}` : `Hide ${accessibleFoldCount} item${accessibleFoldCount === 1 ? '' : 's'} under ${accessibleObject.label}`}</button>}
      {accessibleLinksPending && !accessibleLinks.length && <button type="button" disabled aria-label="Loading links" aria-live="polite">Loading links…</button>}
      {!!accessibleLinks.length && <button type="button" aria-label={accessibleLinks.length === 1 ? `Open link ${accessibleLinks[0].label}` : `Choose from ${accessibleLinks.length} links`} onClick={(event) => {
        if (accessibleLinks.length === 1) openContentLink(accessibleLinks[0], (boardId, nodeId) => openBoardReferenceRef.current?.(boardId, nodeId))
        else {
          contentLinkReturnFocusRef.current = event.currentTarget
          setContentLinkMenu({ nodeId: accessibleObject!.id, x: Math.max(16, stageViewport.width / 2 - 150), y: 56 })
        }
      }}>{accessibleLinks.length === 1 ? 'Open link' : `Choose link (${accessibleLinks.length})`}</button>}
      <span className="sr-only" aria-live="polite" aria-atomic="true">{accessibilityAnnouncement || canvasStatus}</span>
    </section>
    {contentLinkMenu && contentLinkMenuLinks.length > 1 && <div
      ref={contentLinkMenuRef}
      className="canvas-content-link-menu"
      role="dialog"
      aria-modal="false"
      aria-label={`Links for ${contentLinkMenuNode?.label.text || 'selected item'}`}
      style={{ left: Math.max(12, Math.min(contentLinkMenu.x, stageViewport.width - 332)), top: Math.max(12, Math.min(contentLinkMenu.y, stageViewport.height - 280)) }}
      onKeyDown={(event) => { if (event.key === 'Escape') { event.preventDefault(); closeContentLinkMenu() } }}
    >
      <header><div><span>Open linked content</span><strong>{contentLinkMenuNode?.label.text?.split('\n')[0] || 'Selected item'}</strong></div><button type="button" aria-label="Close link menu" onClick={closeContentLinkMenu}>×</button></header>
      <div>{contentLinkMenuLinks.map((link: ContentLink) => <button data-content-link-destination key={link.id} type="button" onClick={() => {
        if (openContentLink(link, (boardId, nodeId) => openBoardReferenceRef.current?.(boardId, nodeId))) closeContentLinkMenu()
      }}><span>{contentLinkTitle(link)}</span><small>{link.kind === 'url' ? 'Service catalogue' : link.kind === 'process' ? 'Process map' : 'Costruct board'}</small></button>)}</div>
    </div>}
    <BpmnContainerIndicators store={store} camera={committedCamera} viewport={stageViewport} readOnly={readOnly} onEdit={onEditBpmnElement} onValidate={onValidateBpmn} />
    <div ref={overlayViewportRef} className="timeline-overlay-viewport" style={{ transform: `translate3d(${store.$camera.get().panX}px,${store.$camera.get().panY}px,0)` }}>
      {visibleTimelineOverlays.map((overlay) => {
        const interactive = overlay.node.layer_index === activeLayer
        return <div {...(interactive ? {} : { inert: '' })} key={overlay.node.id} className={`timeline-controller${maximisedTimelineId && maximisedTimelineId !== overlay.node.id ? ' timeline-controller--hidden' : ''}`} data-timeline-controller={String(overlay.node.payload.timelineId || '')} aria-hidden={!interactive} style={{ opacity: maximisedTimelineId === overlay.node.id ? 1 : Math.max(0.18, 1 - Math.abs(overlay.node.layer_index - activeLayer) * layerFade), pointerEvents: interactive ? undefined : 'none' }}>
        <TimelineObjectFrame store={store} node={overlay.node} chartHeight={overlay.chartHeight} contentChartHeight={overlay.contentChartHeight} renderedWidth={overlay.renderedWidth} contentChartWidth={overlay.contentChartWidth} tableHeight={overlay.tableHeight} header={overlay.header} body={overlay.body} table={overlay.table} editable={canEditTimeline} onCreateTask={overlay.onCreateTask} onFoldInView={overlay.onFoldInView} onManageView={overlay.onManageView} onSelectContainer={() => setSelectedTimelineTableId(null)} onSelectTable={() => { store.actions.setSelection([overlay.node.id]); setSelectedTimelineTableId(overlay.node.id) }} maximised={maximisedTimelineId === overlay.node.id ? {
          width: stageViewport.width,
          height: stageViewport.height,
          chartHeight: maximisedEffectiveChartHeight,
          tableHeight: maximisedEffectiveTableHeight,
          onTableHeightChange: updateMaximisedTableHeight,
          onResetSplit: resetMaximisedSplit,
          onRestore: restoreMaximisedTimeline,
        } : undefined} />
        {canEditTimeline && !maximisedTimelineId && <TimelineResizeHandles store={store} node={overlay.node} renderedWidth={overlay.renderedWidth} chartHeight={overlay.chartHeight} contentWidth={overlay.contentWidth} contentChartHeight={overlay.contentChartHeight} tableSelected={selectedTimelineTableId === overlay.node.id} />}
        {canEditTimeline && !maximisedTimelineId && <TimelineTableResizeHandles store={store} node={overlay.node} renderedWidth={overlay.renderedWidth} chartHeight={overlay.chartHeight} tableHeight={overlay.tableHeight} contentTableHeight={overlay.contentTableHeight} tableSelected={selectedTimelineTableId === overlay.node.id} />}
      </div>})}
    </div>
    {visibleTimelineOverlays.filter((overlay) => !maximisedTimelineId || overlay.node.id === maximisedTimelineId).map((overlay) => <TimelineStickyScrollbars key={`scrollbars-${overlay.node.id}`} store={store} node={overlay.node} renderedWidth={maximisedTimelineId === overlay.node.id ? stageViewport.width : overlay.renderedWidth} chartHeight={maximisedTimelineId === overlay.node.id ? maximisedEffectiveChartHeight : overlay.chartHeight} contentChartWidth={overlay.contentChartWidth} contentChartHeight={overlay.contentChartHeight} tableHeight={maximisedTimelineId === overlay.node.id ? maximisedEffectiveTableHeight : overlay.tableHeight} maximised={maximisedTimelineId === overlay.node.id} maximisedScroll={maximisedTimelineScroll?.nodeId === overlay.node.id ? maximisedTimelineScroll : undefined} onMaximisedChartScroll={(axis, value) => updateMaximisedTimelineScrollRef.current(overlay.node.id, axis, value)} />)}
    {cropDraft && cropNode && <Suspense fallback={null}><ImageCropEditor
      imageLabel={cropNode.label.text ?? 'Image'}
      crop={cropDraft.crop}
      camera={store.$camera.get()}
      viewport={{ width: stageRef.current?.clientWidth || 0, height: stageRef.current?.clientHeight || 0 }}
      projectionHeight={timelineProjectionHeight(store.$camera.get(), cropNode, store.$floorSpacing.get())}
      imageWidth={cropNode.width}
      imageHeight={cropNode.height}
      onChange={(crop) => setCropDraft({ nodeId: cropNode.id, crop })}
      onApply={applyCrop}
      onCancel={() => setCropDraft(null)}
      style={{
        width: cropNode.width,
        height: cropNode.height,
        transform: cssCameraPlane(
          store.$camera.get(),
          { width: stageRef.current?.clientWidth || 0, height: stageRef.current?.clientHeight || 0 },
          cropNode.x,
          cropNode.y,
          cropNode.width,
          cropNode.height,
          timelineProjectionHeight(store.$camera.get(), cropNode, store.$floorSpacing.get()),
        ),
      }}
    /></Suspense>}
    {contentLinkNode && <Suspense fallback={null}><ContentLinkDialog
      node={contentLinkNode}
      boards={contentLinkBoards}
      onClose={() => setContentLinkNodeId(null)}
      onSave={(payload) => { store.actions.updateNode(contentLinkNode.id, { payload }); setContentLinkNodeId(null) }}
    /></Suspense>}
    {itemPickerNode && <Suspense fallback={null}><ItemPickerDialog
      projectId={snapshot.board.project_id}
      title={itemPickerNode.label.text || 'this card'}
      existingIds={itemPickerExisting}
      onClose={() => setItemPickerNodeId(null)}
      onAdd={(items) => {
        const created = store.actions.addLinkedTreeChildren(itemPickerNode.id, items)
        store.$status.set(created.length ? `Added ${created.length} card${created.length === 1 ? '' : 's'}` : 'Those items are already under this card')
        setItemPickerNodeId(null)
      }}
    /></Suspense>}
    {!readOnly && !selectionContainsViewOnlyContent && <Suspense fallback={null}><SelectionToolbar
      store={store}
      onAddItems={(node) => setItemPickerNodeId(node.id)}
      onOpenLinkedItem={(itemId, nodeId) => editItemRef.current?.(itemId, nodeId)}
      onRefreshLinkedItems={() => { void refreshLinkedItems() }}
      onDeleteTimelineTask={onDeleteTimelineTask}
      onAddBpmnContent={onAddBpmnContent}
      onDeleteBpmnPool={(poolId) => deleteBpmnPoolRef.current(poolId)}
      onEditBpmnElement={onEditBpmnElement}
      onRepairBpmnSpacing={onRepairBpmnSpacing}
      onAutoLayoutBpmn={onAutoLayoutBpmn}
      onOpenBpmnControls={onOpenBpmnControls}
      onValidateBpmn={onValidateBpmn}
      onExportBpmn={onExportBpmn}
      onExportBpmnPdf={onExportBpmnPdf}
      onAddOrgChartRole={onAddOrgChartRole}
      onAutoLayoutOrgChart={onAutoLayoutOrgChart}
      onOpenDbml={onOpenDbml}
      onOpenSharedStructure={onOpenSharedStructure}
      onAutoLayoutDbml={(databaseId, mode) => engineRef.current?.previewDbmlLayout(databaseId, mode)}
      onFocusDbmlTable={(tableId) => engineRef.current?.focusDbmlRelationships(tableId)}
      onIsolateDbmlTable={onIsolateDbmlTable}
      onCreateDbmlGroup={onCreateDbmlGroup}
      onEditDbmlGroup={onEditDbmlGroup}
      onDissolveDbmlGroup={onDissolveDbmlGroup}
      onRemoveDbmlTableFromGroup={onRemoveDbmlTableFromGroup}
      onToggleDbmlGroup={onToggleDbmlGroup}
      collapsedDbmlGroupIds={collapsedDbmlGroupIds}
      onCreateCombinedTimelineView={onCreateCombinedTimelineView}
      onNameVisualGroup={onNameVisualGroup}
      onViewRelationships={onViewRelationships}
      onEditContentLinks={(node) => setContentLinkNodeId(node.id)}
      onCropImage={(node) => setCropDraft({ nodeId: node.id, crop: normalizeImageCrop(node.payload.crop) })}
      projectColourPresets={projectColourPresets}
      onAddProjectColourPreset={onAddProjectColourPreset}
      presentationStatusEditorNodeId={presentationStatusEditorNodeId}
      onPresentationStatusEditorClose={() => setPresentationStatusEditorNodeId(null)}
    /></Suspense>}
    {exportOverlayPortal}
  </div>
})
