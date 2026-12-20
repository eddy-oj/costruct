import { compositeCanvasOverlay } from '../canvasDomExport'
import { canvasExportBoard, canvasExportFrame, type CanvasCaptureOptions } from '../canvasExportCapture'
import { markCanvasEditForTiming, recordCanvasPaintForTiming } from '../canvasTiming'
import { dbmlPaintOrder } from '../../dbml/paintOrder'
import { canPivotDbmlRelationshipFocus, dbmlFocusPresentation, type DbmlFocusPresentation } from '../../dbml/neighborhood'
import { edgeNodePaintOrder, nestedEdgePaintOrder } from '../paintOrder'
import type { DbmlNotesTooltip } from '../../dbml/DbmlNotesTooltip'
import { dbmlNotes, fitDbmlPreview } from '../../dbml/notesPresentation'
import type { SpaceToolController } from './SpaceToolController'
import { selectedPoolLanes } from '../bpmnLaneSelection'
import { laneActorApplicationRoleLabel, laneActorBinding, laneActorHeading, laneApplicationRoleName, laneApplicationRoleUsageLabel, sortedLaneApplicationRoles } from '../bpmnLaneActorBinding'
import { agentActivityBinding, agentParticipationBadge } from '../bpmnAgentActivityBinding'
import {
  Application,
  CanvasTextMetrics,
  Assets,
  Circle,
  Container,
  FederatedPointerEvent,
  Graphics,
  Matrix,
  PerspectiveMesh,
  Point,
  Polygon,
  Rectangle,
  Sprite,
  Text,
  TextStyle,
  Texture,
} from 'pixi.js'
import type { BoardDocument, BoardSnapshot, Camera, CanvasEdge, CanvasNode, CanvasTitleBadge, DefinitionPlacementStatusView, NodeTextHorizontalAlignment, NodeTextVerticalAlignment, Task, TaskNotesIntent, Timeline, TimelineLane, TimelineLaneHierarchyFilter, TimelineTask, TimelineTaskCreationIntent, ToolName } from '../../types'
import { contentLinkTitle, contentLinks } from '../../contentLinks'
import { openContentLink } from '../contentLinkNavigation'
import { COSTRUCT_MARK_BONE, COSTRUCT_MARK_C_PATH, COSTRUCT_MARK_COBALT, COSTRUCT_MARK_COLON_PATH, COSTRUCT_MARK_O_PATH, COSTRUCT_MARK_VIEW_BOX } from '../../brandMark'
import { activityHeight, activityStartContinuationOffset, dateOffset, inclusiveDays, isTimelineGridLine, layoutLanes, resolveRange, timelineDayWidth, timelineGridFrequency, timelineStructuralReorderPlan, TIMELINE_GEOMETRY, timelineDropPlacement, todayMarkerX, xFromDate } from '../../timeline/geometry'
import { dateFromX } from '../../timeline/geometry'
import { buildWbsRows } from '../../timeline/wbs'
import { timelineLaneSummary, timelineLaneSummaryGroups, timelineLaneSummaryLevel, timelineLaneTreeRows } from '../../timeline/laneHierarchy'
import { DEFAULT_TIMELINE_APPEARANCE_PREFERENCES, formatTimelineTaskLabel, normalizeTimelineAppearancePreferences, type TimelineAppearancePreferences } from '../../timeline/appearancePreferences'
import { DEFAULT_TIMELINE_TASK_FONT_SIZE, TIMELINE_TASK_COLOURS, TIMELINE_TASK_FONT_SIZES, timelineTaskAppearance, withTimelineTaskAppearance } from '../../timeline/taskAppearance'
import { shouldFoldDragBranch, timelineDescendants } from '../../timeline/hierarchyDrag'
import { nodeVisualSize, nodeVisualSizeForTransientGeometry, timelineVisualGeometry } from '../../timeline/visualGeometry'
import { createCanvasStore, type CanvasStore } from './store'
import { autoLayoutDbml, DBML_LAYOUT_MENU_MODES, dbmlConceptualTableHeight, dbmlDatabaseLayoutMode, dbmlRelationshipOverviewScale, dbmlRelationshipPorts, dbmlViewType, type DbmlLayoutMode } from '../../dbml/canvas'
import { CanvasWheelInputTracker, normalizedWheelZoom, shouldRouteOverlayWheelToCanvas } from './wheelInput'
import { fixedPreviewTextTransform } from './resizePreview'
import { formatTimelineDate } from '../../timeline/dateFormat'
import { dependencyRoute, type DependencyBounds } from './dependencyRouting'
import { clampNodeOpacity, defaultNodeFillOpacity, defaultNodeStrokeOpacity, nodeSupportsCornerRadius, resolveNodeCornerRadius, resolveNodeFontFamily, resolveNodeFontSize, resolveNodeTextHorizontalAlignment, resolveNodeTextVerticalAlignment } from '../nodeAppearance'
import { MIN_CAMERA_ZOOM, cameraProjectionIsAffine, cameraWithCommittedScreenPan, cameraWithDefaultDollyDistance, cameraWithGroundPan, cameraZoomAtViewportCenter, createCameraProjector, projectCameraRectangle } from '../cameraTransform'
import { cameraForBoardContents } from '../fitCamera'
import { collisionAwareOrthogonalWaypoints, waypointsAfterBendpointRemoval, distanceToEdgePath, edgePathDashSegments, edgePathLength, edgePathPoints, sampleEdgePath, translatedDetachedEdgeGeometry, type EdgePoint } from './edgePath'
import { edgeRouteIntersectsMarquee } from './marqueeSelection'
import { canvasViewModeForCamera, type CanvasViewMode } from '../viewModePreference'
import { DEFAULT_CANVAS_EDGE_ROUTING } from '../edgeDefaults'
import {
  BPMN_LANE_GAP,
  BPMN_LANE_INSET_X,
  BPMN_LANE_START_Y,
  BPMN_EVENT_LABEL_WIDTH,
  bpmnContainerTitleFontSize,
  bpmnCanvasPaintOrder,
  bpmnControlTone,
  bpmnControls,
  bpmnEventIsCatching,
  bpmnEventMarker,
  bpmnExternalLabelTop,
  bpmnLaneAncestorHeaderWidth,
  bpmnLaneHeaderBand,
  bpmnNodeRenderedLabel,
  bpmnParticipantBoundaryLabel,
  bpmnNodeUsesExternalLabel,
  bpmnParentAt,
  bpmnPoolForNode,
  bpmnProcessForNode,
  calculateBpmnLanePlacement,
  createBpmnLaneReorderSession,
  createBpmnPoolReorderSession,
  directBpmnLanes,
  isBpmnDataItemNode,
  isBpmnEventNode,
  isBpmnFlowNode,
  isBpmnNode,
  isBpmnStructuralNode,
  nodeDescendants,
  type BpmnLaneReorderPlan,
  type BpmnLaneReorderSession,
  type BpmnLanePlacementPlan,
  type BpmnPoolReorderPlan,
  type BpmnPoolReorderSession,
  type BpmnEventMarker,
  type BpmnEditTarget,
} from '../bpmn'
import { BPMN_GROUP_CORNER_RADIUS, BPMN_GROUP_STROKE_WIDTH, bpmnGroupConfiguredTextColor, bpmnGroupContainsPoint, bpmnGroupFillPaint, bpmnGroupLabelBoxAt, bpmnGroupLabelSpec, bpmnGroupLabelTextColor, bpmnGroupStickyLabelShift, bpmnGroupStickyLabelY, bpmnGroupStrokeColor, drawBpmnGroupFrame, drawBpmnGroupLabelPill } from '../bpmnGroup'
import { bpmnEdgeReconnectionPolicy } from '../bpmnEdgeReconnection'
import { bpmnLaneHeaderLayout } from '../bpmnLaneHeaderLayout'
import { canvasEdgeNotation } from '../bpmnNotation'
import type { CanvasThemeColors } from '../../theme/costructTheme'
import { canvasEdgeLayer, canvasLayer, canvasLayerCount, DEFAULT_LAYER_COLOR, isCanvasEdgeActive, isCanvasEdgeHidden, isCanvasLayerHidden, isCanvasNodeActive } from '../layers'
import { deleteSelectionLabel, objectForContextMenu, objectForDoubleClick, selectableObjectsOnLayer, selectionForObjectClick } from './objectSelection'
import { DBML_DATABASE_HEADER_HEIGHT, DBML_TABLE_FOOTER_HEIGHT, DBML_TABLE_GROUP_HEADER_HEIGHT, DBML_TABLE_HEADER_HEIGHT, DBML_TABLE_ROW_HEIGHT, dbmlDatabaseForNode, isDbmlNode } from '../../dbml/canvas'
import type { DbmlColumn, DbmlExampleRow, DbmlTableGovernance } from '../../dbml/domain'
import { governanceBadges, governanceDetailsText, type GovernanceBadgePresentation } from '../../dbml/governancePresentation'
import { boardBoundsForNodes, type BoardBounds } from '../boardBounds'
import { catalogueLabelLocalPosition, catalogueLabelPlacement, catalogueLabelPlacementAtScreenPoint, standaloneNodeNameplateIsOutside, usesStandaloneNodeNameplate } from '../catalogueLabelPlacement'
import { cameraDisplayDelta, cameraZoomRequiresQualityRefresh, sameCameraProjection } from '../cameraInvalidation'
import { isOrgChartReportingEdge, isOrgChartRole, orgChartContainerForNode, orgChartReportingPaintOrder, orgChartReportingPolicy } from '../orgChart'
import {
  buildCanvasClipboardEnvelope,
  isClipboardNodeCopyable,
  modelObjectIdsForNewItemPaste,
  peekCanvasClipboard,
  readCanvasClipboard,
  rehydrateCanvasClipboard,
  writeCanvasClipboard,
  type CanvasClipboardEnvelope,
  type DuplicatedModelObject,
} from './canvasClipboard'
import { createCanvasNodeDropSession, type CanvasNodeDropIntent, type CanvasNodeDropSession } from '../canvasItemPolicy'
import { isCanvasBadge } from '../badges'
import { cleanedInkNode, createInkNode, inkNodeFromSegment, inkPathTouches, inkPayload, inkWorldPoints, precisionEraseInk, readInkSettings, recogniseInk, sampleInkPoint, type InkPoint, type InkRecognition, type InkSettings } from '../ink'
import type { ModelObjectTimelineDropTarget } from '../../timeline/modelObjectDrop'
import { DemandFrameScheduler, type DemandFrame } from './demandFrameScheduler'
import { CameraInputFrame } from './cameraInputFrame'
import {
  allocateAnimatedEdge,
  allocateAnimatedParticles,
  allocateEdgeLabel,
  allocateNodeRenderMode,
  allocateProxyLabel,
  cameraDeltaExceedsCullWindow,
  CANVAS_SCENE_BUDGET,
  emptySceneBudgetUsage,
  envelopeIntersectsViewport,
  projectedNodeEnvelope,
  projectedPolylineEnvelope,
  type NodeRenderMode,
  type SceneBudgetUsage,
} from './sceneBudget'
import {
  EDGE_LABEL_ENCLOSING_NODE_TYPES,
  EDGE_LABEL_WRAP_WIDTH,
  edgeLabelChipText,
  edgeLabelEnclosingParentIds,
  placeEdgeLabel,
  type EdgeLabelBox,
  type EdgeLabelObstacles,
  type EdgeLabelPlacement,
  type EdgeLabelSizes,
  type EdgeLabelVariant,
} from './edgeLabelPlacement'
import { createNodeMoveSession, edgeWaypointsForNodePositions, type NodeMovePlan, type NodeMoveSession } from './nodeMovePlan'
import { hierarchyOrderPair } from '../hierarchyOrder'
import { canvasNodeSemantics, isHierarchyEdge, isModelObjectPlacement, isSemanticCanvasItem } from '../relationships'
import { isVisualGroup } from '../visualGroups'
import {
  CANVAS_LIVE_DRAG_BUDGET,
  liveDragFallbackReason,
  type LiveDragFallbackReason,
} from './liveDragBudget'
import { instrumentRendererDrawCalls } from './renderDrawCallInstrumentation'
import { canvasTextSizing } from './canvasTextSizing'
import { canvasLabelLayout, measureCanvasLabel } from '../canvasLabelLayout'
import { canGrowTree } from '../treeLayout'
import { EMPTY_FOLD_PRESENTATION, calculateFoldPresentation, clickFoldsCard, type FoldPresentation } from '../treeFolding'
import { SUBTITLE_GAP_RATIO, SUBTITLE_TEXT_ALPHA, borderDashPattern, dashClosedOutline, ellipseOutline, linkListLayout, nodeBorderStyle, nodeFontWeightCss, nodeLinkDisplay, nodeSubtitle, nodeSubtitleFontSize, nodeSupportsBorderStyle, nodeSupportsSubtitle, roundRectOutline, titleSubtitleOffsets, type LinkListLayout, type OutlinePoint } from '../nodeCardFeatures'
import { presentationStatus } from '../presentationStatus'
import { nodeSupportsTitleBadge, nodeTitleBadge, titleBadgeMetrics, type TitleBadgeMetrics } from '../titleBadge'
import { CONTENT_LINK_CONTROL_BOTTOM_INSET, CONTENT_LINK_CONTROL_HEIGHT, CONTENT_LINK_CONTROL_RESERVED_WIDTH, contentLinkControlLabel } from '../contentLinkControl'
import { createContextSubmenuCloseGrace } from './contextSubmenuGrace'
import {
  DEFAULT_FLOW_ANIMATION_PREFERENCES,
  FLOW_ANIMATION_PULSE_GAP_MS,
  flowAnimationPixelsPerSecond,
  flowAnimationPulseSweepDuration,
  isEdgeAnimationEnabled,
  normalizeFlowAnimationPreferences,
  type FlowAnimationPreferences,
  type FlowAnimationStyle,
} from '../flowAnimationPreferences'
import { cameraForTouchPinch, type TouchPair } from './touchCameraGesture'
import { beginTouchTap, touchContactIsDeferred, touchHandleIsDirect, touchTapAfterMove, type TouchTapGesture } from './touchTapGesture'
import {
  BPMN_LANE_HEADER_BADGE_MAX_HEIGHT,
  BPMN_LANE_HEADER_BADGE_INSET,
  BPMN_LANE_HEADER_BADGE_WIDTH,
  BPMN_LANE_HEADER_DEFAULT_FONT_SIZE,
  BPMN_COLLAPSED_POOL_DRAG_HANDLE_SIZE,
  BPMN_POOL_HEADER_WIDTH,
  BPMN_STICKY_HEADER_LEFT_INSET,
  bpmnLaneHeaderFontSize,
  bpmnLaneHeaderTextLayout,
  bpmnCollapsedPoolDragHandlePlacement,
  bpmnContainerLeftExtensionPlacement,
  bpmnNodeSupportsStickyPoolStrip,
  bpmnNodeTitleIsStickyPoolStrip,
  bpmnStickyPoolHeaderPlacement,
  bpmnStickyHeaderPlacement,
  type BpmnStickyHeaderBounds,
} from '../bpmnStickyHeader'
import { timelineStickyCalendarOffset } from '../timelineStickyHeaders'
import {
  TOKEN_FACE_INSET_RATIO,
  TOKEN_FACE_SCALE,
  TOKEN_PEDESTAL_DEPTH,
  TOKEN_PEDESTAL_HEIGHT,
  TOKEN_SHADOW,
  defaultCanvasTokenSize,
  shadeTokenColour,
  tokenFootprintPoints,
  tintTokenColour,
  type TokenFootprintShape,
} from '../pedestalVisual'
import { createCanvasShapeAt, isCanvasPaletteShape } from '../canvasShapeDrag'
import { imageCropRenderTransform } from '../imageCrop'
import { BPMN_LANE_STROKE_WIDTH, bpmnAnnotationTextColor, bpmnExternalLabelColor, bpmnHeaderFillColor, bpmnHeaderTextColor, bpmnLanePaint, bpmnLanePaintIndexes, bpmnLaneStrokeColor } from '../bpmnAppearance'
import { projectBpmnColour, projectFillOpacity } from '../nodeColourDefaults'
import {
  BpmnLaneTooltipController,
  bpmnLaneHeaderAt,
  type BpmnLaneHeaderRegion,
} from '../bpmnLaneTooltip'
import {
  BpmnControlBadgeTooltipController,
  bpmnControlBadgeTooltipTarget,
  type BpmnControlBadgeTooltipTarget,
} from '../bpmnControlBadgeTooltip'
import {
  BpmnElementTooltipController,
  bpmnElementTooltipTarget,
  type BpmnElementTooltipTarget,
} from '../bpmnElementTooltip'
import { canvasDbmlRelationshipColors, canvasEdgeLabelPaint, canvasEdgeSelectionPaint, canvasEdgeStrokeColor, canvasNodeLabelBackgroundPaint, canvasNodeLabelColor, canvasReadableTextColor } from '../canvasAppearance'
import {
  CONNECTOR_SNAP_RADIUS_PX,
  DEFAULT_CONNECTOR_SNAPPING_PREFERENCES,
  connectorAnchorPoint,
  connectorAnchors,
  connectorBoundsContainsPoint,
  nearestConnectorAnchorInScreenSpace,
  normalizeConnectorSnappingPreferences,
  type ConnectorAnchor,
  type ConnectorSnappingPreferences,
} from '../connectorSnapping'
import {
  NODE_RESIZE_HANDLE_HIT_RADIUS_PX,
  NODE_RESIZE_HANDLE_RADIUS_PX,
  nodeResizeHandleCorners,
  resizedNodeBounds,
  type NodeResizeHandleCorner,
} from '../nodeResizeHandles'

interface DragState {
  kind: 'node' | 'label' | 'pan' | 'orbit' | 'timeline-task' | 'timeline-lane' | 'bpmn-lane' | 'bpmn-pool' | 'edge' | 'edge-move' | 'edge-end' | 'edge-waypoint' | 'marquee'
  mode?: 'move' | 'resize' | 'start' | 'finish'
  resizeCorner?: NodeResizeHandleCorner
  resizeStartNodeX?: number
  resizeStartNodeY?: number
  id?: string
  origin: Point
  startX: number
  startY: number
  timelineId?: string
  timelineNodeId?: string
  originalStart?: string
  originalFinish?: string
  dayWidth?: number
  preview?: Container
  previewBody?: Container
  source?: Container
  sources?: Container[]
  previewWidth?: number
  previewHeight?: number
  previewElevation?: number
  previewText?: Array<{ display: Text; offsetX: number }>
  originalLaneId?: string
  originalStackIndex?: number
  targetLaneId?: string
  targetLanePosition?: 'before' | 'after'
  targetStackIndex?: number
  targetLaneIndex?: number
  targetPoolIndex?: number
  targetBpmnParentId?: string
  targetBpmnUsesStructuralPlacement?: boolean
  edgeEnd?: 'source' | 'target'
  edgeWaypointIndex?: number
  edgeOriginal?: CanvasEdge
  edgeDraft?: CanvasEdge
  edgePreviewFrom?: EdgePoint
  edgePreviewTo?: EdgePoint
  edgeSnapNodeId?: string
  edgeSnapAnchor?: ConnectorAnchor
  edgeIndicatorNodeId?: string
  edgeCommitPatch?: Partial<CanvasEdge> | null
  edgeRejectionReason?: string
  edgePointerScreen?: EdgePoint
  edgeBypassSnapping?: boolean
  originGlobalX?: number
  originGlobalY?: number
  activateTimelineDrag?: () => void
  nodeStarts?: Array<{ id: string; x: number; y: number }>
  nodeMovePlan?: NodeMovePlan
  nodeMoveScreenOrigin?: Point
  nodeMoveActivated?: boolean
  nodeMoveSession?: NodeMoveSession
  nodeMoveSessionRevision?: number
  nodeMoveBaseline?: NodeDragBaseline[]
  nodeMoveBaselineRevision?: number
  nodeMoveIncidentEdges?: ReadonlyArray<{ id: string; sourceNodeId: string | null; targetNodeId: string | null }>
  nodeDragOrderRanks?: ReadonlyMap<string, number>
  nodeDropSession?: CanvasNodeDropSession
  nodeDropSessionBoardRevision?: number
  nodeDropSessionSnapshotRevision?: number
  nodeMovePointer?: Point
  nodeMovePreviewDirty?: boolean
  dragPlaneHeight?: number
  nodeDragVisualMode?: DragVisualMode
  nodeDragVisualModeResolved?: boolean
  nodeDragLiveActivated?: boolean
  nodeDragFallbackReason?: LiveDragFallbackReason
  nodeDragSelectionReacquired?: boolean
  nodeDragPausedFlowPhases?: Map<string, { distance: number; elapsedMs: number }>
  nodeDragRenderModes?: ReadonlyMap<string, NodeRenderMode>
  bpmnLaneReorderSession?: BpmnLaneReorderSession
  bpmnLaneReorderPlan?: BpmnLaneReorderPlan
  bpmnLanePlacementPlan?: BpmnLanePlacementPlan
  bpmnPoolReorderSession?: BpmnPoolReorderSession
  bpmnPoolReorderPlan?: BpmnPoolReorderPlan
  bpmnPoolPreviewPositions?: Map<string, { x: number; y: number }>
  bpmnPoolPreviewTargets?: Map<string, { x: number; y: number }>
}

const CANVAS_DIAGNOSTICS_ENABLED = typeof navigator === 'undefined'
  || /HeadlessChrome|jsdom/i.test(navigator.userAgent)
const TIMELINE_DRAG_THRESHOLD_PX = 4
const TOUCH_LONG_PRESS_MS = 560
const TOUCH_LONG_PRESS_MOVEMENT_PX = 10
// A confirmed touch tap is replayed as a mouse click so every item keeps its click behaviour.
const TOUCH_TAP_REPLAY_POINTER_ID = 1
const MIN_GRID_GAP_PX = 10
const MIN_GRID_LINES_PER_AXIS = 6
const MAX_GRID_LINES_PER_AXIS = 180
const MAX_DRAG_NODE_DIAGNOSTICS = 12
const MAX_DRAG_EDGE_DIAGNOSTICS = 12
const MAX_DRAG_ROUTE_POINTS = 24
const MAX_DRAG_PARTICLE_POSITIONS = 3
const MAX_CURRENT_LIVE_DETAIL_PARTS_PER_NODE = 3
const MAX_MANUAL_EDGE_WAYPOINTS = 20
const EDGE_HIT_STROKE_WIDTH_PX = 24
const EDGE_ENDPOINT_HANDLE_RADIUS_PX = 7
const EDGE_ENDPOINT_HIT_RADIUS_PX = 14
const EDGE_MOVE_HANDLE_HIT_RADIUS_PX = 16

const shallowSnapshotValueEqual = (left: unknown, right: unknown) => {
  if (Object.is(left, right)) return true
  if (!left || !right || typeof left !== 'object' || typeof right !== 'object' || Array.isArray(left) || Array.isArray(right)) return false
  const leftRecord = left as Record<string, unknown>
  const rightRecord = right as Record<string, unknown>
  const keys = Object.keys(leftRecord)
  return keys.length === Object.keys(rightRecord).length
    && keys.every((key) => Object.prototype.hasOwnProperty.call(rightRecord, key) && Object.is(leftRecord[key], rightRecord[key]))
}

const shallowSnapshotCollectionEqual = (left: readonly unknown[], right: readonly unknown[]) => left === right
  || (left.length === right.length && left.every((item, index) => shallowSnapshotValueEqual(item, right[index])))

/**
 * Workspace derives a filtered timeline snapshot during render, so unrelated
 * board edits can produce a fresh wrapper and fresh (but shallow-identical)
 * timeline-task objects. Treat those wrappers as render-equivalent; the board
 * revision already schedules the one canonical scene rebuild for the edit.
 */
const boardSnapshotsRenderEquivalent = (left: BoardSnapshot, right: BoardSnapshot) => left === right || (
  shallowSnapshotValueEqual(left.board, right.board)
  && shallowSnapshotCollectionEqual(left.nodes, right.nodes)
  && shallowSnapshotCollectionEqual(left.edges, right.edges)
  && shallowSnapshotCollectionEqual(left.timelinePlacements, right.timelinePlacements)
  && shallowSnapshotCollectionEqual(left.timelines, right.timelines)
  && shallowSnapshotCollectionEqual(left.lanes, right.lanes)
  && shallowSnapshotCollectionEqual(left.timelineTasks, right.timelineTasks)
  && shallowSnapshotCollectionEqual(left.timelineDependencies, right.timelineDependencies)
  && shallowSnapshotCollectionEqual(left.tasks, right.tasks)
  && shallowSnapshotCollectionEqual(left.assignments, right.assignments)
)

const textAlignmentFactor = (value: NodeTextHorizontalAlignment | NodeTextVerticalAlignment) =>
  value === 'left' || value === 'top' ? 0 : value === 'right' || value === 'bottom' ? 1 : 0.5

/** The fold chevron: a square button at the card's left edge, and the room the text leaves for it. */
const FOLD_TOGGLE_SIZE = 28
const FOLD_TOGGLE_INSET = 8
const FOLD_TOGGLE_ROOM = FOLD_TOGGLE_SIZE + FOLD_TOGGLE_INSET
/** Room kept on the right for the muted "4 items" count. */
const FOLD_COUNT_ROOM = 64

const placeTextInBounds = (
  text: Text,
  bounds: { x: number; y: number; width: number; height: number },
  horizontal: NodeTextHorizontalAlignment,
  vertical: NodeTextVerticalAlignment,
  padding = 9,
) => {
  const horizontalFactor = textAlignmentFactor(horizontal)
  const verticalFactor = textAlignmentFactor(vertical)
  text.anchor.set(horizontalFactor, verticalFactor)
  text.position.set(
    horizontalFactor === 0 ? bounds.x + padding : horizontalFactor === 1 ? bounds.x + bounds.width - padding : bounds.x + bounds.width / 2,
    verticalFactor === 0 ? bounds.y + padding : verticalFactor === 1 ? bounds.y + bounds.height - padding : bounds.y + bounds.height / 2,
  )
}

interface AnimatedEdgeFlow {
  edgeId: string
  container: Container
  particles: Graphics[]
  points: EdgePoint[]
  length: number
  spacing: number
  rotateWithPath: boolean
  style: FlowAnimationStyle
  pulseSweepDurationMs: number
  paused: boolean
  distance: number
  elapsedMs: number
}

type DragVisualMode = 'none' | 'live-object' | 'outline'

interface NodeDragBaseline {
  id: string
  x: number
  y: number
  width: number
  height: number
  sortOrder: number
  parentNodeId: string | null
  nodeType: CanvasNode['node_type']
  layerIndex: number
  lift: number
  locked: boolean
  hidden: boolean
  layerHidden: boolean
  moving: boolean
}

interface LiveNodeDisplayRecord {
  nodeId: string
  parts: Container[]
  overlayParts?: Container[]
  selectedAtRender: boolean
  updateAt(x: number, y: number, width?: number, height?: number): void
  baseUpdateAt?: (x: number, y: number, width?: number, height?: number) => void
}

interface ProjectiveSurfaceHandle {
  parts: Container[]
  projected: boolean
  updateAt(x: number, y: number, width?: number, height?: number): void
}

interface LiveEdgeDisplayRecord {
  edgeId: string
  graphic: Graphics
  labelDisplay?: Container
  parts: Container[]
  flow?: AnimatedEdgeFlow
  readonly screenRoute: readonly EdgePoint[]
  dashed: boolean
  directed: boolean
  label: string
  labelSizes?: EdgeLabelSizes
  allowLabelChip?: boolean
  readonly labelPlacement?: EdgeLabelPlacement
  applyLabelPlacement?(placement: EdgeLabelPlacement | null): void
  updateAt(positions: ReadonlyMap<string, TransientNodeGeometry>): boolean
}

interface EdgeLabelObstacleCache {
  nodeBoxes: EdgeLabelBox[]
  labelBoxes: Map<string, EdgeLabelBox>
  routes: Map<string, readonly EdgePoint[]>
}


interface TransientNodeGeometry {
  x: number
  y: number
  width?: number
  height?: number
}

interface EdgeEndpointPresentation {
  source: CanvasEdge['source']
  target: CanvasEdge['target']
}

interface PreparedCanvasApplication {
  app: Application
  ready: Promise<void>
}

interface CanvasDomTextOverlay {
  element: HTMLDivElement
  text: Text
  requestedFontSize: number
  requestedLineHeight: number
  requestedWidth: number
}

let preparedCanvasApplication: PreparedCanvasApplication | null = null
let preparedCanvasStartedAt: number | null = null
let preparedCanvasReadyAt: number | null = null

const requestedRendererPreference = () => typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('renderer') === 'canvas'
  ? { preference: 'canvas' as const }
  : {}

export function prepareCanvasApplication(): void {
  if (preparedCanvasApplication || typeof window === 'undefined') return
  preparedCanvasStartedAt = performance.now()
  const app = new Application()
  const ready = (async () => {
    await import('pixi.js/unsafe-eval')
    await app.init({
      width: 1,
      height: 1,
      antialias: true,
      background: '#000000',
      resolution: Math.min(window.devicePixelRatio || 1, 2),
      autoDensity: true,
      ...requestedRendererPreference(),
    })
    app.ticker.stop()
    preparedCanvasReadyAt = performance.now()
  })()
  preparedCanvasApplication = { app, ready }
}

const takePreparedCanvasApplication = () => {
  const prepared = preparedCanvasApplication
  preparedCanvasApplication = null
  return prepared
}

export interface CanvasEngineOptions {
  host: HTMLElement
  store: CanvasStore
  snapshot: BoardSnapshot
  readOnly?: boolean
  theme: CanvasThemeColors
  flowAnimation?: FlowAnimationPreferences
  timelineAppearance?: TimelineAppearancePreferences
  connectorSnapping?: ConnectorSnappingPreferences
  definitionPlacementStatuses?: Record<string, DefinitionPlacementStatusView>
  onScheduleMove?: (timelineId: string, itemId: string, dayDelta: number, edge: 'move' | 'start' | 'finish', laneId?: string, stackIndex?: number) => void
  onDeleteTimelineTask?: (timelineId: string, itemIds: string[]) => void
  onEditTimelineLaneLabel?: (laneId: string) => void
  onRemoveTimelineLane?: (laneId: string) => void
  onReorderTimelineLane?: (timelineId: string, laneId: string, targetLaneId: string, position: 'before' | 'after') => void
  onDependencyPick?: (timelineId: string, predecessorId: string, successorId: string) => void
  onTimelineTaskStatusChange?: (taskId: string, status: string) => void
  onTimelineTaskTypeChange?: (taskId: string, isMilestone: boolean) => void
  onTimelineTaskAppearanceChange?: (taskId: string, metadataValues: Record<string, unknown>) => void
  onOpenTimelineTaskNotes?: (taskId: string, intent: TaskNotesIntent) => void
  onManageTimelineTaskDependencies?: (timelineTaskId: string) => void
  onAssignTimelineTask?: (taskId: string) => void
  onCreateTimelineTask?: (intent: TimelineTaskCreationIntent) => void
  onTimelineBranchToggle?: (timelineTaskId: string) => void
  onRevealTimelineTaskInTable?: (timelineNodeId: string, timelineTaskId: string) => void
  onCreateBpmnPoolFromLanes?: (laneIds: string[]) => void
  onAddBpmnContent?: (containerId: string) => void
  onEditBpmnElement?: (nodeId: string, target?: BpmnEditTarget) => void
  onRenameBpmnElement?: (nodeId: string, name: string) => void
  onAddBpmnLane?: (containerId: string) => void
  onDeleteBpmnPool?: (poolId: string) => void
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
  onRemoveDbmlTableFromGroup?: (table: CanvasNode) => void
  onViewRelationships?: (nodeId: string) => void
  onEditItem?: (modelObjectId: string, nodeId?: string) => void
  onChangeItem?: (nodeId: string) => void
  onChangeDatabaseRecord?: (nodeId: string) => void
  onEditContentLinks?: (nodeId: string) => void
  onCropImage?: (node: CanvasNode) => void
  onOpenBoardReference?: (boardId: string, nodeId?: string) => void
  onOpenContentLinks?: (nodeId: string, anchor: { x: number; y: number }) => void
  onEditPresentationStatus?: (nodeId: string) => void
  onAskOrAddWithAI?: (request: CanvasAIRequest) => void
  onInsertAt?: (point: { x: number; y: number }) => void
  onCreateItemAt?: (point: { x: number; y: number }) => void
  onCreateCombinedTimelineView?: (nodes: CanvasNode[]) => void
  onManageCombinedTimelineView?: (node: CanvasNode) => void
  onCanvasClick?: (point: { x: number; y: number }) => boolean
  onUndo?: () => void
  onRedo?: () => void
  onDuplicateModelObjects?: (ids: string[]) => Promise<Record<string, DuplicatedModelObject>>
  onCanvasNodeDrop?: (intent: CanvasNodeDropIntent, timelineTarget: ModelObjectTimelineDropTarget | null) => void
  onViewModeChange?: (mode: CanvasViewMode) => void
  onInteractiveReady?: () => void
}

export interface CanvasAIRequest {
  prompt: string
  nodeIds: string[]
  edgeIds: string[]
  canvasPosition: { x: number; y: number; layerIndex: number }
}

const colorNumber = (value: unknown, fallback: number) => {
  if (typeof value !== 'string') return fallback
  const parsed = Number.parseInt(value.replace('#', ''), 16)
  return Number.isFinite(parsed) ? parsed : fallback
}

const drawSixDotGrip = (graphics: Graphics, color: number, x = -6, y = -3, radius = 1.5, alpha = .82) => {
  for (let row = 0; row < 2; row++) {
    for (let column = 0; column < 3; column++) graphics.circle(x + column * 6, y + row * 6, radius).fill({ color, alpha })
  }
}

const nodeCenter = (node: CanvasNode) => ({ x: node.x + node.width / 2, y: node.y + node.height / 2 })
const editableItemModelObjectId = (node: CanvasNode | undefined) => (
  isModelObjectPlacement(node)
    && !node.node_type.startsWith('bpmn')
    && !node.node_type.startsWith('dbml')
    && !['timeline', 'combinedTimelineView'].includes(node.node_type)
    ? node.model_object_id
    : null
)
const modelObjectActionLabel = (node: CanvasNode | undefined) => (
  node && ['item', 'role'].includes(String(node.payload.modelObjectType)) ? 'Edit item' : 'View details'
)
const DBML_COLLAPSED_GROUP_HEIGHT = DBML_TABLE_GROUP_HEADER_HEIGHT + 4

export class CanvasEngine {
  app: Application
  private readonly preparedApplicationReady: Promise<void> | null
  private readonly host: HTMLElement
  private readonly store: CanvasStore
  private snapshot: BoardSnapshot
  private readonly readOnly: boolean
  private theme: CanvasThemeColors
  private flowAnimation: FlowAnimationPreferences
  private timelineAppearance: TimelineAppearancePreferences
  private connectorSnapping: ConnectorSnappingPreferences
  private definitionPlacementStatuses: Record<string, DefinitionPlacementStatusView>
  private readonly scene = new Container()
  private readonly grid = new Graphics()
  private readonly layerFrames = new Graphics()
  private readonly layerBadges = new Container()
  private readonly content = new Container()
  private readonly nodeLabels = new Container()
  private readonly edgeHighlights = new Container()
  private readonly edgeLabels = new Container()
  private readonly overlay = new Container()
  private readonly stickyLaneHeaders = new Container()
  private bpmnPoolContainerExtensionGraphic: Graphics | null = null
  private readonly marquee = new Graphics()
  private readonly nodeDragPreview = new Graphics()
  private readonly liveEdgeDragLayer = new Container()
  private readonly liveNodeDragLayer = new Container()
  private readonly liveEdgeHighlightDragLayer = new Container()
  private readonly liveEdgeLabelDragLayer = new Container()
  private readonly connectorInteractionLayer = new Container()
  private readonly connectorPreviewGraphic = new Graphics()
  private readonly connectorAnchorGraphic = new Graphics()
  private readonly inkPreview = new Graphics()
  private readonly subscriptions: Array<() => void> = []
  private readonly onScheduleMove?: CanvasEngineOptions['onScheduleMove']
  private readonly onDeleteTimelineTask?: CanvasEngineOptions['onDeleteTimelineTask']
  private readonly onEditTimelineLaneLabel?: CanvasEngineOptions['onEditTimelineLaneLabel']
  private readonly onRemoveTimelineLane?: CanvasEngineOptions['onRemoveTimelineLane']
  private readonly onReorderTimelineLane?: CanvasEngineOptions['onReorderTimelineLane']
  private readonly onDependencyPick?: CanvasEngineOptions['onDependencyPick']
  private readonly onTimelineTaskStatusChange?: CanvasEngineOptions['onTimelineTaskStatusChange']
  private readonly onTimelineTaskTypeChange?: CanvasEngineOptions['onTimelineTaskTypeChange']
  private readonly onTimelineTaskAppearanceChange?: CanvasEngineOptions['onTimelineTaskAppearanceChange']
  private readonly onOpenTimelineTaskNotes?: CanvasEngineOptions['onOpenTimelineTaskNotes']
  private readonly onManageTimelineTaskDependencies?: CanvasEngineOptions['onManageTimelineTaskDependencies']
  private readonly onAssignTimelineTask?: CanvasEngineOptions['onAssignTimelineTask']
  private readonly onCreateTimelineTask?: CanvasEngineOptions['onCreateTimelineTask']
  private readonly onTimelineBranchToggle?: CanvasEngineOptions['onTimelineBranchToggle']
  private readonly onRevealTimelineTaskInTable?: CanvasEngineOptions['onRevealTimelineTaskInTable']
  private timelineBranchStates: Record<string, boolean> = {}
  private timelineLaneHierarchyFilters: Record<string, TimelineLaneHierarchyFilter> = {}
  private timelineContextTaskIds = new Set<string>()
  private timelineOutlineCodes = new Map<string, string>()
  private spaceTool?: SpaceToolController
  private readonly onCreateBpmnPoolFromLanes?: CanvasEngineOptions['onCreateBpmnPoolFromLanes']
  private readonly onAddBpmnContent?: CanvasEngineOptions['onAddBpmnContent']
  private readonly onEditBpmnElement?: CanvasEngineOptions['onEditBpmnElement']
  private readonly onRenameBpmnElement?: CanvasEngineOptions['onRenameBpmnElement']
  private readonly onAddBpmnLane?: CanvasEngineOptions['onAddBpmnLane']
  private readonly onDeleteBpmnPool?: CanvasEngineOptions['onDeleteBpmnPool']
  private readonly onRepairBpmnSpacing?: CanvasEngineOptions['onRepairBpmnSpacing']
  private readonly onAutoLayoutBpmn?: CanvasEngineOptions['onAutoLayoutBpmn']
  private readonly onOpenBpmnControls?: CanvasEngineOptions['onOpenBpmnControls']
  private readonly onValidateBpmn?: CanvasEngineOptions['onValidateBpmn']
  private readonly onExportBpmn?: CanvasEngineOptions['onExportBpmn']
  private readonly onExportBpmnPdf?: CanvasEngineOptions['onExportBpmnPdf']
  private readonly onAddOrgChartRole?: CanvasEngineOptions['onAddOrgChartRole']
  private readonly onAutoLayoutOrgChart?: CanvasEngineOptions['onAutoLayoutOrgChart']
  private readonly onOpenDbml?: CanvasEngineOptions['onOpenDbml']
  private readonly onOpenSharedStructure?: CanvasEngineOptions['onOpenSharedStructure']
  private readonly onOpenDbmlTableInstances?: CanvasEngineOptions['onOpenDbmlTableInstances']
  private readonly onAutoLayoutDbml?: CanvasEngineOptions['onAutoLayoutDbml']
  private readonly onIsolateDbmlTable?: CanvasEngineOptions['onIsolateDbmlTable']
  private readonly onRemoveDbmlTableFromGroup?: CanvasEngineOptions['onRemoveDbmlTableFromGroup']
  private readonly onViewRelationships?: CanvasEngineOptions['onViewRelationships']
  private readonly onEditItem?: CanvasEngineOptions['onEditItem']
  private readonly onChangeItem?: CanvasEngineOptions['onChangeItem']
  private readonly onChangeDatabaseRecord?: CanvasEngineOptions['onChangeDatabaseRecord']
  private readonly onEditContentLinks?: CanvasEngineOptions['onEditContentLinks']
  private readonly onCropImage?: CanvasEngineOptions['onCropImage']
  private readonly onOpenBoardReference?: CanvasEngineOptions['onOpenBoardReference']
  private readonly onOpenContentLinks?: CanvasEngineOptions['onOpenContentLinks']
  private readonly onEditPresentationStatus?: CanvasEngineOptions['onEditPresentationStatus']
  private readonly onAskOrAddWithAI?: CanvasEngineOptions['onAskOrAddWithAI']
  private readonly onInsertAt?: CanvasEngineOptions['onInsertAt']
  private readonly onCreateItemAt?: CanvasEngineOptions['onCreateItemAt']
  private readonly onCreateCombinedTimelineView?: CanvasEngineOptions['onCreateCombinedTimelineView']
  private readonly onManageCombinedTimelineView?: CanvasEngineOptions['onManageCombinedTimelineView']
  private readonly onCanvasClick?: CanvasEngineOptions['onCanvasClick']
  private readonly onUndo?: CanvasEngineOptions['onUndo']
  private readonly onRedo?: CanvasEngineOptions['onRedo']
  private readonly onDuplicateModelObjects?: CanvasEngineOptions['onDuplicateModelObjects']
  private readonly onCanvasNodeDrop?: CanvasEngineOptions['onCanvasNodeDrop']
  private readonly onViewModeChange?: CanvasEngineOptions['onViewModeChange']
  private readonly onInteractiveReady?: CanvasEngineOptions['onInteractiveReady']
  private collapsedDbmlGroupIds = new Set<string>()
  /** Folded tree branches as this viewer sees them; recomputed when the board or their folds change. */
  private foldPresentation: FoldPresentation = EMPTY_FOLD_PRESENTATION
  private foldPresentationEdges: BoardDocument['edges'] | null = null
  private foldPresentationKey = ''
  private pendingFoldClick: { nodeId: string; screen: Point } | null = null
  private pendingFoldTimer: ReturnType<typeof setTimeout> | null = null
  private readonly expandedDbmlTableIds = new Set<string>()
  private dbmlFocus: DbmlFocusPresentation | null = null
  private dbmlFocusCamera: Camera | null = null
  private dbmlFocusBanner: HTMLDivElement | null = null
  private dbmlLayoutPreview: { databaseId: string; mode: DbmlLayoutMode; positions: Map<string, TransientNodeGeometry> } | null = null
  private dbmlLayoutPreviewCamera: Camera | null = null
  private dbmlLayoutPreviewBanner: HTMLDivElement | null = null
  private drag: DragState | null = null
  private inkGesture: { pointerId: number; points: InkPoint[]; settings: InkSettings; lastSampleAt: number; held: boolean; holdTimer: number | null } | null = null
  private inkSuggestion: HTMLButtonElement | null = null
  private inkSuggestionTimer: number | null = null
  private touchPointers = new Map<number, Point>()
  private touchPinch: { start: TouchPair; camera: Camera } | null = null
  private touchLongPress: { pointerId: number; origin: Point; timer: number } | null = null
  private guardNextTouchContextMenuClick = false
  private touchTap: TouchTapGesture | null = null
  private suppressTouchTapPointerId: number | null = null
  // Handles that grab on first touch. The value is the node that must be
  // selected first, or null for handles that only exist on a selection.
  private touchDirectTargets = new WeakMap<Container, string | null>()
  private canvasNodeDropIntent: CanvasNodeDropIntent | null = null
  private edgeStart: { nodeId?: string; x: number; y: number; port?: ConnectorAnchor['port']; offset?: ConnectorAnchor['offset'] } | null = null
  private disposed = false
  private initialized = false
  private exportingPng = false
  private contextMenu: HTMLDivElement | null = null
  private contextMenuOrigin: { x: number; y: number } | null = null
  private contextMenuResizeObserver: ResizeObserver | null = null
  private bpmnLaneDropIndicator: HTMLDivElement | null = null
  private lastPointerWorld: Point | null = null
  private lastPointerScreen: Point | null = null
  private deferredSelectionRender = false
  private readonly timelineTaskCenters: Record<string, { x: number; y: number }> = {}
  private readonly timelineTaskWorldBounds: Record<string, Record<string, DependencyBounds>> = {}
  private readonly timelineLaneCenters: Record<string, { x: number; y: number }> = {}
  private readonly canvasNodeCenters: Record<string, { x: number; y: number }> = {}
  private nodeHitPaintOrder: string[] = []
  private objectHitPaintOrder: string[] = []
  private readonly timelineTaskSelectionVisuals = new Map<string, { outline: Graphics; grips: Graphics[] }>()
  private readonly animatedEdgeFlows: AnimatedEdgeFlow[] = []
  private readonly contentLinkSpinners: Container[] = []
  private readonly liveNodeDisplays = new Map<string, LiveNodeDisplayRecord>()
  private readonly liveEdgeDisplays = new Map<string, LiveEdgeDisplayRecord>()
  private edgeLabelObstacleCache: EdgeLabelObstacleCache = { nodeBoxes: [], labelBoxes: new Map(), routes: new Map() }
  private readonly bpmnStickyLaneHeaderBounds = new Map<string, BpmnLaneHeaderRegion>()
  private readonly bpmnStickyPoolHeaderBounds = new Map<string, BpmnLaneHeaderRegion>()
  private readonly bpmnCollapsedPoolDragHandleBounds = new Map<string, BpmnLaneHeaderRegion>()
  private readonly bpmnElementHoverBounds = new Map<string, { left: number; top: number; right: number; bottom: number; mode: NodeRenderMode }>()
  private readonly bpmnContainerTitleBounds = new Map<string, { left: number; top: number; right: number; bottom: number }>()
  private readonly bpmnContainerTitleCardSizes = new Map<string, { width: number; height: number; gap: number }>()
  private readonly bpmnStickyLaneHeaderUpdaters = new Map<string, (x: number, y: number, width?: number, height?: number) => void>()
  private readonly timelineStickyHeaderUpdaters = new Map<string, () => void>()
  /** Step labels that follow vertical scrolling, and their current local offset. */
  private readonly bpmnGroupStickyLabelUpdaters = new Map<string, () => void>()
  private readonly bpmnGroupStickyLabelOffsets = new Map<string, { x: number; y: number }>()
  private bpmnLanePaintIndex = new Map<string, number>()
  private readonly bpmnLaneTooltip: BpmnLaneTooltipController
  private pinnedBpmnLaneTooltipId: string | null = null
  private bpmnLaneTooltipPointer: { point: { x: number; y: number }; pointerType: string } | null = null
  private readonly bpmnControlBadgeTooltip: BpmnControlBadgeTooltipController
  private readonly bpmnElementTooltip: BpmnElementTooltipController
  private dbmlNotesTooltip: DbmlNotesTooltip | null = null
  private bpmnLaneTooltipElement: HTMLDivElement | null = null
  private bpmnControlBadgeTooltipElement: HTMLDivElement | null = null
  private bpmnElementTooltipElement: HTMLDivElement | null = null
  private canvasLabelTooltipElement: HTMLDivElement | null = null
  private canvasDomTextOverlayRoot: HTMLDivElement | null = null
  private readonly canvasDomTextOverlays: CanvasDomTextOverlay[] = []
  private activeLiveNodeDisplays: LiveNodeDisplayRecord[] = []
  private activeLiveEdgeDisplays: LiveEdgeDisplayRecord[] = []
  private readonly imageTextures = new Map<string, Texture>()
  private readonly projectiveTextures = new Set<Texture>()
  private readonly projectedGenericContainerCorners: Record<string, Array<{ x: number; y: number }>> = {}
  private projectedComponentCounts = { generic: 0, bpmn: 0, dbml: 0, timeline: 0 }
  private readonly imageTextureLoads = new Map<string, Promise<void>>()
  private readonly failedImageTextures = new Set<string>()
  private timelineHoverStatus: { itemId: string; message: string } | null = null
  private edgeFlowDistance = 0
  private edgeFlowElapsedMs = 0
  private renderedCamera: Camera | null = null
  private cameraProjectorCache: {
    camera: Camera
    width: number
    height: number
    projector: ReturnType<typeof createCameraProjector>
  } | null = null
  private readonly frameScheduler: DemandFrameScheduler
  private resizeObserver: ResizeObserver | null = null
  private wheelCommitTimer = 0
  private readonly cameraInputFrame = new CameraInputFrame(() => this.applyCameraChange())
  private cameraCullRefreshTimer = 0
  private cameraQualityRefreshTimer = 0
  private temporaryStatusTimer = 0
  private readonly wheelInput = new CanvasWheelInputTracker()
  private maximisedTimelineViewport: { nodeId: string; width: number; height: number; scrollX: number; scrollY: number } | null = null
  private fullRenderCount = 0
  private cameraTransformCount = 0
  private presentedFrameCount = 0
  private interactiveReadyReported = false
  private frameDrawCallCount = 0
  private maximumFrameDrawCallCount = 0
  private maximumFramePresentMs = 0
  private dragPreviewFrameCount = 0
  private dragCommitCount = 0
  private snapshotRenderRevision = 0
  private restoreDrawCallInstrumentation: (() => void) | null = null
  private renderBoardBounds: BoardBounds | null = null
  private sceneBudgetUsage: SceneBudgetUsage = emptySceneBudgetUsage()
  private initialViewportPaint = true
  private initialQualityUpgradeTimer: number | null = null
  private initialQualityUpgradeIdleCallback: number | null = null
  private firstSceneBuildMs: number | null = null
  private nodeRenderModes = new Map<string, NodeRenderMode>()
  private sceneMetrics = {
    totalNodes: 0, visibleNodes: 0, culledNodes: 0,
    totalEdges: 0, visibleEdges: 0, culledEdges: 0,
    renderedTimelineTasks: 0, viewportCulledTimelineTasks: 0,
  }
  private readonly onContextMenuOutsidePointerDown = (event: PointerEvent) => {
    if (this.contextMenu && !event.composedPath().includes(this.contextMenu)) this.closeContextMenu()
  }
  private readonly onContextMenuKeyDown = (event: KeyboardEvent) => {
    const menu = this.contextMenu
    if (!menu) return
    if (event.key === 'Escape') {
      event.preventDefault()
      this.closeContextMenu()
      this.app.canvas.focus()
      return
    }
    const buttons = [...menu.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')]
      .filter((button) => !button.closest<HTMLElement>('[hidden]'))
    const current = document.activeElement instanceof HTMLButtonElement ? document.activeElement : null
    const index = current ? buttons.indexOf(current) : -1
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp' || event.key === 'Home' || event.key === 'End') {
      event.preventDefault()
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1
        : event.key === 'ArrowDown' ? (index + 1 + buttons.length) % buttons.length
          : (index - 1 + buttons.length) % buttons.length
      buttons[next]?.focus()
      return
    }
    if (event.key === 'ArrowRight' && current?.classList.contains('canvas-context-menu__submenu-trigger')) {
      event.preventDefault()
      if (current.getAttribute('aria-expanded') !== 'true') current.click()
      current.parentElement?.querySelector<HTMLElement>('.canvas-context-menu__submenu-panel button:not(:disabled)')?.focus()
      return
    }
    if (event.key === 'ArrowLeft' && current) {
      const panel = current.closest<HTMLElement>('.canvas-context-menu__submenu-panel')
      const submenu = panel?.parentElement
      const trigger = submenu?.querySelector<HTMLButtonElement>(':scope > .canvas-context-menu__submenu-trigger')
      if (panel && trigger) {
        event.preventDefault()
        panel.hidden = true
        trigger.setAttribute('aria-expanded', 'false')
        trigger.focus()
      }
    }
  }
  private readonly onDocumentPointerDown = (event: PointerEvent) => {
    if (this.pinnedBpmnLaneTooltipId) {
      if (event.composedPath().includes(this.app.canvas)) {
        const bounds = this.app.canvas.getBoundingClientRect()
        const hit = bpmnLaneHeaderAt(this.bpmnStickyLaneHeaderBounds.values(), {
          x: event.clientX - bounds.left,
          y: event.clientY - bounds.top,
        })
        if (hit?.id === this.pinnedBpmnLaneTooltipId) return
      }
      this.pinnedBpmnLaneTooltipId = null
      this.bpmnLaneTooltip.clear()
    }
    const hover = this.timelineHoverStatus
    if (!hover) return
    if (event.composedPath().includes(this.app.canvas)) {
      const bounds = this.app.canvas.getBoundingClientRect()
      const world = this.screenToWorld(
        new Point(event.clientX - bounds.left, event.clientY - bounds.top),
        this.layerHeight(this.store.$activeLayer.get()),
      )
      if (this.hitTimelineSchedule(world)?.item.id === hover.itemId) return
    }
    this.clearTimelineHoverStatus()
  }
  private readonly onCanvasPointerLeave = (event: PointerEvent) => {
    this.bpmnLaneTooltipPointer = null
    this.clearTimelineHoverStatus()
    if (!this.pinnedBpmnLaneTooltipId) this.bpmnLaneTooltip.clear()
    this.bpmnControlBadgeTooltip.clear()
    this.bpmnElementTooltip.clear()
    this.hideCanvasLabelTooltip()
    this.dbmlNotesTooltip?.leave()
    this.dbmlNotesTooltip?.leaveRelationship()
    if (event.pointerType === 'touch') this.clearTouchLongPress()
  }
  private readonly onCanvasPointerMove = (event: PointerEvent) => {
    const bounds = this.app.canvas.getBoundingClientRect()
    this.bpmnLaneTooltipPointer = {
      point: { x: event.clientX - bounds.left, y: event.clientY - bounds.top },
      pointerType: event.pointerType,
    }
    this.updateBpmnLaneTooltipHover(this.bpmnLaneTooltipPointer.point, this.bpmnLaneTooltipPointer.pointerType)
    this.updateBpmnElementTooltipHover(this.bpmnLaneTooltipPointer.point, this.bpmnLaneTooltipPointer.pointerType)
  }

  constructor(options: CanvasEngineOptions) {
    const prepared = takePreparedCanvasApplication()
    this.app = prepared?.app || new Application()
    this.preparedApplicationReady = prepared?.ready || null
    this.host = options.host
    this.store = options.store
    this.snapshot = options.store.data.snapshot
    this.readOnly = options.readOnly === true
    this.theme = options.theme
    this.bpmnLaneTooltip = new BpmnLaneTooltipController(
      (region) => this.showBpmnLaneTooltip(region),
      () => this.hideBpmnLaneTooltip(),
    )
    this.bpmnControlBadgeTooltip = new BpmnControlBadgeTooltipController(
      (target) => this.showBpmnControlBadgeTooltip(target),
      () => this.hideBpmnControlBadgeTooltip(),
    )
    this.bpmnElementTooltip = new BpmnElementTooltipController(
      (target) => this.showBpmnElementTooltip(target),
      () => this.hideBpmnElementTooltip(),
    )
    this.flowAnimation = normalizeFlowAnimationPreferences(options.flowAnimation || DEFAULT_FLOW_ANIMATION_PREFERENCES)
    this.timelineAppearance = normalizeTimelineAppearancePreferences(options.timelineAppearance || DEFAULT_TIMELINE_APPEARANCE_PREFERENCES)
    this.connectorSnapping = normalizeConnectorSnappingPreferences(options.connectorSnapping || DEFAULT_CONNECTOR_SNAPPING_PREFERENCES)
    this.definitionPlacementStatuses = options.definitionPlacementStatuses || {}
    this.onScheduleMove = options.onScheduleMove
    this.onDeleteTimelineTask = options.onDeleteTimelineTask
    this.onEditTimelineLaneLabel = options.onEditTimelineLaneLabel
    this.onRemoveTimelineLane = options.onRemoveTimelineLane
    this.onReorderTimelineLane = options.onReorderTimelineLane
    this.onDependencyPick = options.onDependencyPick
    this.onTimelineTaskStatusChange = options.onTimelineTaskStatusChange
    this.onTimelineTaskTypeChange = options.onTimelineTaskTypeChange
    this.onTimelineTaskAppearanceChange = options.onTimelineTaskAppearanceChange
    this.onOpenTimelineTaskNotes = options.onOpenTimelineTaskNotes
    this.onManageTimelineTaskDependencies = options.onManageTimelineTaskDependencies
    this.onAssignTimelineTask = options.onAssignTimelineTask
    this.onCreateTimelineTask = options.onCreateTimelineTask
    this.onTimelineBranchToggle = options.onTimelineBranchToggle
    this.onRevealTimelineTaskInTable = options.onRevealTimelineTaskInTable
    this.onCreateBpmnPoolFromLanes = options.onCreateBpmnPoolFromLanes
    this.onAddBpmnContent = options.onAddBpmnContent
    this.onEditBpmnElement = options.onEditBpmnElement
    this.onRenameBpmnElement = options.onRenameBpmnElement
    this.onAddBpmnLane = options.onAddBpmnLane
    this.onDeleteBpmnPool = options.onDeleteBpmnPool
    this.onRepairBpmnSpacing = options.onRepairBpmnSpacing
    this.onAutoLayoutBpmn = options.onAutoLayoutBpmn
    this.onOpenBpmnControls = options.onOpenBpmnControls
    this.onValidateBpmn = options.onValidateBpmn
    this.onExportBpmn = options.onExportBpmn
    this.onExportBpmnPdf = options.onExportBpmnPdf
    this.onAddOrgChartRole = options.onAddOrgChartRole
    this.onAutoLayoutOrgChart = options.onAutoLayoutOrgChart
    this.onOpenDbml = options.onOpenDbml
    this.onOpenSharedStructure = options.onOpenSharedStructure
    this.onOpenDbmlTableInstances = options.onOpenDbmlTableInstances
    this.onAutoLayoutDbml = options.onAutoLayoutDbml
    this.onIsolateDbmlTable = options.onIsolateDbmlTable
    this.onRemoveDbmlTableFromGroup = options.onRemoveDbmlTableFromGroup
    this.onViewRelationships = options.onViewRelationships
    this.onEditItem = options.onEditItem
    this.onChangeItem = options.onChangeItem
    this.onChangeDatabaseRecord = options.onChangeDatabaseRecord
    this.onEditContentLinks = options.onEditContentLinks
    this.onCropImage = options.onCropImage
    this.onOpenBoardReference = options.onOpenBoardReference
    this.onOpenContentLinks = options.onOpenContentLinks
    this.onEditPresentationStatus = options.onEditPresentationStatus
    this.onAskOrAddWithAI = options.onAskOrAddWithAI
    this.onInsertAt = options.onInsertAt
    this.onCreateItemAt = options.onCreateItemAt
    this.onCreateCombinedTimelineView = options.onCreateCombinedTimelineView
    this.onManageCombinedTimelineView = options.onManageCombinedTimelineView
    this.onCanvasClick = options.onCanvasClick
    this.onUndo = options.onUndo
    this.onRedo = options.onRedo
    this.onDuplicateModelObjects = options.onDuplicateModelObjects
    this.onCanvasNodeDrop = options.onCanvasNodeDrop
    this.onViewModeChange = options.onViewModeChange
    this.onInteractiveReady = options.onInteractiveReady
    this.frameScheduler = new DemandFrameScheduler(this.consumeFrame)
  }

  async mount(): Promise<void> {
    const mountStartedAt = performance.now()
    // Load Pixi's static shader/uniform implementations before renderer
    // initialization so production CSP can keep `unsafe-eval` disabled.
    await import('pixi.js/unsafe-eval')
    if (this.disposed) return
    if (this.preparedApplicationReady) {
      try {
        await this.preparedApplicationReady
        this.app.resizeTo = this.host
        this.app.renderer.background.color = this.theme.background
        this.app.renderer.resolution = Math.min(window.devicePixelRatio || 1, 2)
        this.app.resize()
      } catch {
        this.app = new Application()
        await this.app.init({
          resizeTo: this.host,
          antialias: true,
          background: this.theme.background,
          resolution: Math.min(window.devicePixelRatio || 1, 2),
          autoDensity: true,
          ...requestedRendererPreference(),
        })
      }
    } else {
      await this.app.init({
        resizeTo: this.host,
        antialias: true,
        background: this.theme.background,
        resolution: Math.min(window.devicePixelRatio || 1, 2),
        autoDensity: true,
        ...requestedRendererPreference(),
      })
    }
    this.initialized = true
    this.app.ticker.stop()
    if (this.disposed) {
      this.app.stop()
      this.app.canvas.remove()
      return
    }
    this.app.canvas.className = 'project-canvas'
    this.app.canvas.dataset.mountStartedMs = mountStartedAt.toFixed(2)
    if (preparedCanvasStartedAt !== null) this.app.canvas.dataset.rendererPreparationStartedMs = preparedCanvasStartedAt.toFixed(2)
    if (preparedCanvasReadyAt !== null) this.app.canvas.dataset.rendererPreparationReadyMs = preparedCanvasReadyAt.toFixed(2)
    this.app.canvas.dataset.canvasInsertedMs = performance.now().toFixed(2)
    this.clearNodeDragDiagnostics()
    this.clearConnectorDragPreview()
    const drawInstrumentation = instrumentRendererDrawCalls(this.app.renderer, () => { this.frameDrawCallCount += 1 })
    this.restoreDrawCallInstrumentation = drawInstrumentation.restore
    this.app.canvas.dataset.rendererBackend = drawInstrumentation.backend
    this.app.canvas.dataset.rendererDrawCallInstrumentation = drawInstrumentation.supported ? 'available' : 'unavailable'
    this.app.canvas.tabIndex = 0
    this.app.canvas.setAttribute('aria-label', 'Visual project planning canvas')
    this.host.appendChild(this.app.canvas)
    const textOverlay = document.createElement('div')
    textOverlay.className = 'canvas-dom-text-overlay'
    textOverlay.setAttribute('aria-hidden', 'true')
    textOverlay.style.cssText = 'position:absolute;inset:0;z-index:2;overflow:hidden;pointer-events:none;'
    this.host.appendChild(textOverlay)
    this.canvasDomTextOverlayRoot = textOverlay
    const bpmnLaneTooltip = document.createElement('div')
    bpmnLaneTooltip.className = 'canvas-bpmn-lane-tooltip'
    bpmnLaneTooltip.setAttribute('role', 'tooltip')
    bpmnLaneTooltip.hidden = true
    this.host.appendChild(bpmnLaneTooltip)
    this.bpmnLaneTooltipElement = bpmnLaneTooltip
    const bpmnControlBadgeTooltip = document.createElement('div')
    bpmnControlBadgeTooltip.className = 'canvas-bpmn-control-tooltip'
    bpmnControlBadgeTooltip.setAttribute('role', 'tooltip')
    bpmnControlBadgeTooltip.hidden = true
    this.host.appendChild(bpmnControlBadgeTooltip)
    this.bpmnControlBadgeTooltipElement = bpmnControlBadgeTooltip
    const bpmnElementTooltip = document.createElement('div')
    bpmnElementTooltip.className = 'canvas-bpmn-element-tooltip'
    bpmnElementTooltip.setAttribute('role', 'tooltip')
    bpmnElementTooltip.hidden = true
    this.host.appendChild(bpmnElementTooltip)
    this.bpmnElementTooltipElement = bpmnElementTooltip
    const canvasLabelTooltip = document.createElement('div')
    canvasLabelTooltip.className = 'canvas-label-tooltip'
    canvasLabelTooltip.setAttribute('role', 'tooltip')
    canvasLabelTooltip.hidden = true
    this.host.appendChild(canvasLabelTooltip)
    this.canvasLabelTooltipElement = canvasLabelTooltip
    const [{ DbmlNotesTooltip }, { SpaceToolController }] = await Promise.all([
      import('../../dbml/DbmlNotesTooltip'),
      import('./SpaceToolController'),
    ])
    if (this.disposed) return
    this.dbmlNotesTooltip = new DbmlNotesTooltip(this.host, () => this.requestRender())
    // Older saved cameras can contain a persistent screen-space offset. Keep
    // that offset's visible framing, but express it as board focus so the
    // perspective lens rests at the viewport centre.
    this.store.actions.updateCamera(cameraWithCommittedScreenPan(
      cameraWithDefaultDollyDistance(this.store.$camera.get()),
      this.app.screen,
    ))
    this.scene.addChild(this.grid, this.layerFrames, this.layerBadges, this.content, this.nodeLabels, this.edgeHighlights, this.edgeLabels, this.overlay)
    this.edgeHighlights.eventMode = 'none'
    this.overlay.addChild(this.marquee, this.inkPreview)
    this.nodeDragPreview.eventMode = 'none'
    this.liveEdgeDragLayer.eventMode = 'none'
    this.liveEdgeHighlightDragLayer.eventMode = 'none'
    this.liveEdgeLabelDragLayer.eventMode = 'none'
    this.liveNodeDragLayer.eventMode = 'none'
    this.connectorInteractionLayer.eventMode = 'none'
    this.connectorInteractionLayer.addChild(this.connectorPreviewGraphic, this.connectorAnchorGraphic)
    this.stickyLaneHeaders.eventMode = 'passive'
    this.app.stage.addChild(this.scene, this.nodeDragPreview, this.liveEdgeDragLayer, this.liveNodeDragLayer, this.liveEdgeHighlightDragLayer, this.liveEdgeLabelDragLayer, this.connectorInteractionLayer, this.stickyLaneHeaders)
    this.app.stage.eventMode = 'static'
    this.app.stage.hitArea = this.app.screen
    this.app.stage.on('pointerdowncapture', this.onTouchPointerDownCapture)
    this.app.stage.on('pointertapcapture', this.onHandPointerTapCapture)
    this.app.stage.on('pointerdown', this.onStagePointerDown)
    this.app.stage.on('pointermove', this.onPointerMove)
    this.app.stage.on('pointerup', this.onPointerUp)
    this.app.stage.on('pointerupoutside', this.onPointerUp)
    this.app.stage.on('pointercancel', this.onPointerCancel)
    this.spaceTool = new SpaceToolController({ host: this.host, canvas: this.app.canvas, store: this.store, editable: () => !this.readOnly, protectedIds: () => {
      const board = this.store.doc.board
      const ids = new Set(Object.values(board.nodes).filter(n => this.modelObjectIsReadOnly(n.model_object_id)).map(n => n.id))
      for (const edge of Object.values(board.edges)) if (edge.style.locked || this.modelObjectIsReadOnly(edge.model_object_id) || canvasEdgeLayer(board,edge) !== this.store.$activeLayer.get()) {
        if (edge.source_node_id) ids.add(edge.source_node_id)
        if (edge.target_node_id) ids.add(edge.target_node_id)
      }
      return ids
    }, unproject: (p, layer) => this.screenToWorld(new Point(p.x,p.y), this.layerHeight(layer)), project: (p, layer) => this.projector().project(p.x,p.y,this.layerHeight(layer)) })
    this.app.canvas.addEventListener('wheel', this.onWheel, { passive: false })
    this.app.canvas.addEventListener('keydown', this.onKeyDown)
    this.app.canvas.addEventListener('contextmenu', this.onContextMenu)
    this.app.canvas.addEventListener('dblclick', this.onDoubleClick)
    this.app.canvas.addEventListener('pointercancel', this.onCanvasPointerCancel)
    this.app.canvas.addEventListener('pointerleave', this.onCanvasPointerLeave)
    this.app.canvas.addEventListener('pointermove', this.onCanvasPointerMove)
    document.addEventListener('pointerdown', this.onDocumentPointerDown, true)
    if (typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(() => {
        if (this.disposed) return
        this.closeContextMenu()
        this.app.resize()
        this.app.stage.hitArea = this.app.screen
        this.requestRender()
      })
      this.resizeObserver.observe(this.host)
    }
    this.subscriptions.push(
      this.store.$nodeEditPreviews.listen(() => { markCanvasEditForTiming(); this.requestRender() }),
      this.store.$revision.listen(() => { markCanvasEditForTiming(); this.requestRender() }),
      this.store.$treeFolds.listen(() => this.requestRender()),
      this.store.$nodeColourDefaults.listen(() => this.requestRender()),
      this.store.$labelEditRequest.listen((id) => {
        if (!id) return
        requestAnimationFrame(() => {
          if (this.store.$labelEditRequest.get() !== id) return
          this.store.$labelEditRequest.set(null)
          const node = this.store.doc.board.nodes[id]
          if (node) this.editNode(node)
        })
      }),
      this.store.$selection.listen((selection) => {
        this.closeContextMenu()
        if (this.dbmlFocus && (
          [...selection.nodes].some((id) => !this.dbmlFocus!.tableIds.has(id))
          || [...selection.edges].some((id) => {
            const edge = this.store.doc.board.edges[id]
            return !edge || !edge.source_node_id || !edge.target_node_id || !this.dbmlFocus!.tableIds.has(edge.source_node_id) || !this.dbmlFocus!.tableIds.has(edge.target_node_id)
          })
        )) this.clearDbmlRelationshipFocus()
        this.renderSelectionChange()
      }),
      this.store.$camera.listen(() => this.scheduleCameraChange()),
      this.store.$activeLayer.listen(() => this.requestRender()),
      this.store.$floorSpacing.listen(() => this.requestRender()),
      this.store.$layerFade.listen(() => this.requestRender()),
      this.store.$timelineTaskSelection.listen(() => { this.closeContextMenu(); this.renderSelectionChange() }),
      this.store.$timelineTaskSelections.listen(() => { this.closeContextMenu(); this.renderSelectionChange() }),
      this.store.$dependencyEditTarget.listen(() => this.renderSelectionChange()),
      this.store.$showDependencies.listen(() => this.renderSelectionChange()),
      this.store.$dependencyVisibility.listen(() => this.renderSelectionChange()),
      this.store.$dbmlRelationshipsVisible.listen(() => {
        this.dbmlNotesTooltip?.clearRelationshipFocus()
        this.requestRender()
      }),
      this.store.$dbmlDiffStatuses.listen(() => this.requestRender()),
      this.store.$dbmlContractStatuses.listen(() => this.requestRender()),
      this.store.$dataRevision.listen(() => {
        this.snapshot = this.store.data.snapshot
        this.snapshotRenderRevision += 1
        this.requestRender()
      }),
    )
    this.requestRender()
  }

  setSnapshot(snapshot: BoardSnapshot) {
    const renderEquivalent = boardSnapshotsRenderEquivalent(this.snapshot, snapshot)
    this.snapshot = snapshot
    if (!renderEquivalent) {
      this.snapshotRenderRevision += 1
      this.requestRender()
    }
  }

  setDefinitionPlacementStatuses(statuses: Record<string, DefinitionPlacementStatusView>) {
    this.definitionPlacementStatuses = statuses
    this.requestRender()
  }

  private modelObjectIsReadOnly(modelObjectId: string | null | undefined): boolean {
    return Boolean(modelObjectId) && this.snapshot.access?.modelObjects?.[String(modelObjectId)] === 'view'
  }

  private selectionContainsReadOnlyContent(): boolean {
    const selection = this.store.$selection.get()
    return [...selection.nodes].some((id) => this.modelObjectIsReadOnly(this.store.doc.board.nodes[id]?.model_object_id))
      || [...selection.edges].some((id) => this.modelObjectIsReadOnly(this.store.doc.board.edges[id]?.model_object_id))
  }

  setTimelineBranchStates(states: Record<string, boolean>) {
    const currentKeys = Object.keys(this.timelineBranchStates)
    const nextKeys = Object.keys(states)
    if (currentKeys.length === nextKeys.length && nextKeys.every((key) => this.timelineBranchStates[key] === states[key])) {
      this.timelineBranchStates = states
      return
    }
    this.timelineBranchStates = states
    this.requestRender()
  }

  setTimelineLaneHierarchyFilters(filters: Record<string, TimelineLaneHierarchyFilter>) {
    const keys = Object.keys(filters)
    if (keys.length === Object.keys(this.timelineLaneHierarchyFilters).length && keys.every((key) => this.timelineLaneHierarchyFilters[key] === filters[key])) return
    this.timelineLaneHierarchyFilters = filters
    this.requestRender()
  }

  setTimelineContextTaskIds(ids: ReadonlySet<string>) {
    if (ids.size === this.timelineContextTaskIds.size && [...ids].every((id) => this.timelineContextTaskIds.has(id))) return
    this.timelineContextTaskIds = new Set(ids)
    this.requestRender()
  }

  setTimelineOutlineCodes(codes: ReadonlyMap<string, string>) {
    if (codes.size === this.timelineOutlineCodes.size && [...codes].every(([id, code]) => this.timelineOutlineCodes.get(id) === code)) return
    this.timelineOutlineCodes = new Map(codes)
    this.requestRender()
  }

  setMaximisedTimelineViewport(viewport: { nodeId: string; width: number; height: number } | null) {
    const current = this.maximisedTimelineViewport
    const persistedPayload = viewport ? this.store.doc.board.nodes[viewport.nodeId]?.payload : null
    const next = viewport ? {
      nodeId: viewport.nodeId,
      width: Math.max(1, viewport.width),
      height: Math.max(TIMELINE_GEOMETRY.headerHeight + 1, viewport.height),
      scrollX: current?.nodeId === viewport.nodeId ? current.scrollX : Math.max(0, Number(persistedPayload?.timelineScrollX) || 0),
      scrollY: current?.nodeId === viewport.nodeId ? current.scrollY : Math.max(0, Number(persistedPayload?.timelineScrollY) || 0),
    } : null
    if (current?.nodeId === next?.nodeId && current?.width === next?.width && current?.height === next?.height && current?.scrollX === next?.scrollX && current?.scrollY === next?.scrollY) return
    if (next && this.drag?.kind === 'node' && this.drag.id === next.nodeId) this.cancelDragForPinch()
    this.maximisedTimelineViewport = next
    this.requestRender()
  }

  setMaximisedTimelineScroll(nodeId: string, axis: 'x' | 'y', value: number) {
    const current = this.maximisedTimelineViewport
    if (!current || current.nodeId !== nodeId) return
    const key = axis === 'x' ? 'scrollX' : 'scrollY'
    const nextValue = Math.max(0, Number(value) || 0)
    if (current[key] === nextValue) return
    this.maximisedTimelineViewport = { ...current, [key]: nextValue }
    this.requestRender()
  }

  private timelinePresentation(node: CanvasNode) {
    return this.maximisedTimelineViewport?.nodeId === node.id ? this.maximisedTimelineViewport : null
  }

  setCollapsedDbmlGroups(groupIds: ReadonlySet<string>) {
    if (this.collapsedDbmlGroupIds.size === groupIds.size && [...groupIds].every((id) => this.collapsedDbmlGroupIds.has(id))) return
    this.collapsedDbmlGroupIds = new Set(groupIds)
    this.requestRender()
  }

  focusDbmlRelationships(tableId: string) {
    this.clearDbmlLayoutPreview()
    const table = this.store.doc.board.nodes[tableId]
    const database = table ? dbmlDatabaseForNode(this.store.doc.board, table) : undefined
    const focus = dbmlFocusPresentation(this.store.doc.board, tableId)
    if (!table || !database || !focus) return false
    if (!this.dbmlFocusCamera) this.dbmlFocusCamera = { ...this.store.$camera.get() }
    this.dbmlFocus = focus
    this.dbmlNotesTooltip?.focusRelationships(table, database)
    this.store.actions.setSelection([table.id])
    this.store.actions.setCameraTransient(true)
    const focusNodes = [...focus.tableIds].map((id) => {
      const node = this.store.doc.board.nodes[id]
      const position = focus.positions.get(id)!
      return { ...node, ...position }
    })
    const current = this.store.$camera.get()
    this.store.actions.transitionCamera(cameraForBoardContents(
      focusNodes,
      this.snapshot,
      { width: this.host.clientWidth, height: this.host.clientHeight },
      current,
      this.store.$floorSpacing.get(),
    ), 320)
    this.showDbmlFocusBanner(table, focus.relatedCount)
    this.requestRender()
    return true
  }

  clearDbmlRelationshipFocus() {
    if (!this.dbmlFocus && !this.dbmlNotesTooltip?.focusedTableId()) return
    const camera = this.dbmlFocusCamera
    this.dbmlFocus = null
    this.dbmlFocusCamera = null
    this.dbmlNotesTooltip?.clearRelationshipFocus()
    this.dbmlFocusBanner?.remove()
    this.dbmlFocusBanner = null
    if (camera) this.store.actions.setCamera(camera)
    this.store.actions.setCameraTransient(false)
    this.requestRender()
  }

  private showDbmlFocusBanner(table: CanvasNode, relatedCount: number) {
    this.dbmlFocusBanner?.remove()
    const banner = document.createElement('div')
    banner.className = 'canvas-dbml-focus-banner'
    const summary = document.createElement('span')
    summary.textContent = `${table.label.text || 'Table'} · ${relatedCount} related table${relatedCount === 1 ? '' : 's'}`
    const hint = document.createElement('span')
    hint.className = 'canvas-dbml-focus-banner__hint'
    hint.textContent = 'Right-click another table to pivot'
    const explore = document.createElement('button')
    explore.type = 'button'
    explore.textContent = 'Open explorer'
    explore.onclick = () => this.onIsolateDbmlTable?.(table.id)
    const exit = document.createElement('button')
    exit.type = 'button'
    exit.textContent = 'Exit focus'
    exit.onclick = () => this.clearDbmlRelationshipFocus()
    banner.append(summary, hint, explore, exit)
    this.host.appendChild(banner)
    this.dbmlFocusBanner = banner
  }

  previewDbmlLayout(databaseId: string, mode: DbmlLayoutMode) {
    const database = this.store.doc.board.nodes[databaseId]
    const layout = autoLayoutDbml(this.store.doc.board, databaseId, mode)
    if (!database || database.node_type !== 'dbmlDatabase' || !layout) return false
    this.clearDbmlRelationshipFocus()
    if (!this.dbmlLayoutPreviewCamera) this.dbmlLayoutPreviewCamera = { ...this.store.$camera.get() }
    const positions = new Map<string, TransientNodeGeometry>(layout.patches.map((patch) => [patch.id, patch]))
    positions.set(databaseId, { x: database.x, y: database.y, width: layout.width, height: layout.height })
    this.dbmlLayoutPreview = { databaseId, mode, positions }
    this.store.actions.setCameraTransient(true)
    const previewNodes = [...positions].map(([id, geometry]) => ({ ...this.store.doc.board.nodes[id], ...geometry })).filter(Boolean)
    this.store.actions.transitionCamera(cameraForBoardContents(
      previewNodes,
      this.snapshot,
      { width: this.host.clientWidth, height: this.host.clientHeight },
      this.store.$camera.get(),
      this.store.$floorSpacing.get(),
    ), 320)
    this.showDbmlLayoutPreviewBanner(database, mode)
    this.requestRender()
    return true
  }

  clearDbmlLayoutPreview(restoreCamera = true) {
    if (!this.dbmlLayoutPreview) return
    const camera = this.dbmlLayoutPreviewCamera
    this.dbmlLayoutPreview = null
    this.dbmlLayoutPreviewCamera = null
    this.dbmlLayoutPreviewBanner?.remove()
    this.dbmlLayoutPreviewBanner = null
    if (restoreCamera && camera) this.store.actions.setCamera(camera)
    this.store.actions.setCameraTransient(false)
    this.requestRender()
  }

  private showDbmlLayoutPreviewBanner(database: CanvasNode, mode: DbmlLayoutMode) {
    this.dbmlLayoutPreviewBanner?.remove()
    const labels: Record<DbmlLayoutMode, string> = { balanced: 'Balanced', wide: 'Wide', dependency: 'Dependency flow', force: 'Force-directed', centrality: 'Centrality — hubs first' }
    const banner = document.createElement('div')
    banner.className = 'canvas-dbml-focus-banner canvas-dbml-layout-preview-banner'
    const summary = document.createElement('span')
    summary.textContent = `${database.label.text || 'Database'} · ${labels[mode]} preview`
    const cancel = document.createElement('button')
    cancel.type = 'button'
    cancel.textContent = 'Cancel'
    cancel.onclick = () => this.clearDbmlLayoutPreview()
    const apply = document.createElement('button')
    apply.type = 'button'
    apply.className = 'primary'
    apply.textContent = 'Apply layout'
    apply.onclick = () => {
      this.onAutoLayoutDbml?.(database.id, mode)
      this.clearDbmlLayoutPreview(false)
    }
    banner.append(summary, cancel, apply)
    this.host.appendChild(banner)
    this.dbmlLayoutPreviewBanner = banner
  }

  private refreshFoldPresentation() {
    const folds = this.store.treeFolds()
    const key = `${this.store.doc.board.id}:${this.store.$revision.get()}:${Object.keys(this.store.doc.board.edges).length}:${JSON.stringify(folds)}`
    // The first paint can come from a lighter snapshot before the full board (with its connectors) arrives at the
    // same revision, so the edge collection itself is part of what the cached folds were worked out from.
    if (key === this.foldPresentationKey && this.store.doc.board.edges === this.foldPresentationEdges) return this.foldPresentation
    this.foldPresentationKey = key
    this.foldPresentationEdges = this.store.doc.board.edges
    this.foldPresentation = calculateFoldPresentation(this.store.doc.board, folds)
    return this.foldPresentation
  }

  private foldHidden(node: CanvasNode | undefined) {
    return Boolean(node && this.foldPresentation.hidden.has(node.id))
  }

  /** A card the viewer can fold by clicking it: it has children and nobody switched click-to-fold off. */
  private foldableByClick(node: CanvasNode | undefined) {
    return Boolean(node && this.foldPresentation.badges.has(node.id) && clickFoldsCard(this.store.doc.board, node))
  }

  private toggleTreeFoldSoon(nodeId: string) {
    if (this.pendingFoldTimer) clearTimeout(this.pendingFoldTimer)
    // Wait out a possible second click so a double-click still edits the text.
    this.pendingFoldTimer = setTimeout(() => {
      this.pendingFoldTimer = null
      this.store.actions.toggleTreeFold(nodeId)
    }, 240)
  }

  private cancelPendingFoldToggle() {
    if (this.pendingFoldTimer) clearTimeout(this.pendingFoldTimer)
    this.pendingFoldTimer = null
  }

  private collapsedDbmlGroupForNode(node: CanvasNode | undefined) {
    if (!node || node.node_type !== 'dbmlTable' || !node.parent_node_id || !this.collapsedDbmlGroupIds.has(node.parent_node_id)) return undefined
    const group = this.store.doc.board.nodes[node.parent_node_id]
    return group?.node_type === 'dbmlTableGroup' ? group : undefined
  }

  private edgeHiddenByCollapsedDbmlGroup(edge: CanvasEdge) {
    const sourceGroup = this.collapsedDbmlGroupForNode(edge.source_node_id ? this.store.doc.board.nodes[edge.source_node_id] : undefined)
    const targetGroup = this.collapsedDbmlGroupForNode(edge.target_node_id ? this.store.doc.board.nodes[edge.target_node_id] : undefined)
    return Boolean(sourceGroup && targetGroup && sourceGroup.id === targetGroup.id)
  }

  private edgeHiddenByDbmlPresentation(edge: CanvasEdge) {
    if (this.edgeHiddenByCollapsedDbmlGroup(edge)) return true
    if (edge.style.dbmlRelationship !== true) return false
    const databaseId = String(edge.style.dbmlDatabaseId || '')
    // A table-scoped inspection is local presentation state. It deliberately
    // overrides the personal visibility preference without mutating the saved board,
    // so autosave/reconciliation cannot make the inspected edges disappear.
    if (this.dbmlNotesTooltip?.hasRelationshipFocus(this.store.doc.board, databaseId)) {
      return this.dbmlNotesTooltip.hidesRelationship(this.store.doc.board, edge, databaseId)
    }
    if (!this.store.$dbmlRelationshipsVisible.get()) {
      return true
    }
    return false
  }

  setTheme(theme: CanvasThemeColors) {
    this.theme = theme
    if (this.app.renderer) this.app.renderer.background.color = theme.background
    this.requestRender()
  }

  setFlowAnimationPreferences(preferences: FlowAnimationPreferences) {
    const next = normalizeFlowAnimationPreferences(preferences)
    if (next.speed === this.flowAnimation.speed && next.style === this.flowAnimation.style && next.dotSpacing === this.flowAnimation.dotSpacing) return
    this.flowAnimation = next
    this.edgeFlowDistance = 0
    this.edgeFlowElapsedMs = 0
    this.requestRender()
  }

  setTimelineAppearancePreferences(preferences: TimelineAppearancePreferences) {
    const next = normalizeTimelineAppearancePreferences(preferences)
    if (next.showOutlineNumbers === this.timelineAppearance.showOutlineNumbers) return
    this.timelineAppearance = next
    this.requestRender()
  }

  setConnectorSnappingPreferences(preferences: ConnectorSnappingPreferences) {
    const next = normalizeConnectorSnappingPreferences(preferences)
    if (next.orthogonal === this.connectorSnapping.orthogonal) return
    this.connectorSnapping = next
    if (this.drag?.kind === 'edge-waypoint' && this.drag.edgePointerScreen) {
      this.refreshConnectorDragPreview(this.drag.edgePointerScreen, Boolean(this.drag.edgeBypassSnapping))
      this.requestPresent()
    }
  }

  private renderSelectionChange() {
    if (this.drag) {
      this.deferredSelectionRender = true
      return
    }
    this.requestRender()
  }

  private requestRender() {
    this.frameScheduler.requestFullRender()
  }

  private requestPresent() {
    this.frameScheduler.requestPresent()
  }

  private scheduleCameraChange() {
    if (!this.disposed) this.cameraInputFrame.schedule()
  }

  private scheduleCullWindowRefresh() {
    if (this.cameraCullRefreshTimer) window.clearTimeout(this.cameraCullRefreshTimer)
    if (this.sceneMetrics.culledNodes === 0 && this.sceneMetrics.culledEdges === 0) return
    this.cameraCullRefreshTimer = window.setTimeout(() => {
      this.cameraCullRefreshTimer = 0
      this.requestRender()
    }, 250)
  }

  private cancelCameraQualityRefresh() {
    if (this.cameraQualityRefreshTimer) window.clearTimeout(this.cameraQualityRefreshTimer)
    this.cameraQualityRefreshTimer = 0
  }

  private scheduleCameraQualityRefresh() {
    this.cancelCameraQualityRefresh()
    this.cameraQualityRefreshTimer = window.setTimeout(() => {
      this.cameraQualityRefreshTimer = 0
      if (!this.disposed) this.requestRender()
    }, 180)
  }

  private readonly consumeFrame = ({ fullRender, present, deltaMs }: DemandFrame) => {
    if (!this.app.renderer || this.disposed) return false
    if (fullRender) this.rebuildScene()
    if (this.isLiveNodeGesture(this.drag) && (this.drag.nodeMovePreviewDirty || (fullRender && this.drag.nodeMovePlan))) {
      if (this.drag.kind === 'bpmn-lane') this.refreshBpmnLaneReorderPreview()
      else if (this.drag.kind === 'bpmn-pool') this.refreshBpmnPoolReorderPreview()
      else this.refreshNodeMovePreview()
    }
    const animatingPoolReorder = this.animateBpmnPoolReorderPreview(deltaMs)
    const animating = this.shouldAnimateEdgeFlows()
    if (animating && deltaMs > 0) this.animateEdgeFlows(deltaMs)
    const animatingContentLinks = this.contentLinkSpinners.length > 0 && !this.prefersReducedMotion()
    if (animatingContentLinks && deltaMs > 0) {
      for (const spinner of this.contentLinkSpinners) spinner.rotation += deltaMs * Math.PI * 2 / 720
    }
    if (this.isLiveNodeGesture(this.drag)) this.writeNodeDragEdgeDiagnostics()
    if (fullRender || present || animating || animatingContentLinks) {
      this.frameDrawCallCount = 0
      if (this.isLiveNodeGesture(this.drag) && this.drag.nodeMovePlan?.moves.length) this.dragPreviewFrameCount += 1
      const presentStartedAt = performance.now()
      this.app.render()
      recordCanvasPaintForTiming()
      this.refreshCanvasDomTextOverlays()
      const framePresentMs = performance.now() - presentStartedAt
      this.presentedFrameCount += 1
      this.maximumFrameDrawCallCount = Math.max(this.maximumFrameDrawCallCount, this.frameDrawCallCount)
      this.maximumFramePresentMs = Math.max(this.maximumFramePresentMs, framePresentMs)
      this.app.canvas.dataset.presentedFrameCount = String(this.presentedFrameCount)
      this.app.canvas.dataset.rendererLastFrameDrawCalls = String(this.frameDrawCallCount)
      this.app.canvas.dataset.rendererMaximumFrameDrawCalls = String(this.maximumFrameDrawCallCount)
      this.app.canvas.dataset.framePresentMs = framePresentMs.toFixed(2)
      this.app.canvas.dataset.maximumFramePresentMs = this.maximumFramePresentMs.toFixed(2)
      this.app.canvas.dataset.canvasBufferBytes = String(this.app.canvas.width * this.app.canvas.height * 4)
      this.app.canvas.dataset.dragPreviewFrameCount = String(this.dragPreviewFrameCount)
      this.app.canvas.dataset.dragCommitCount = String(this.dragCommitCount)
      if (fullRender && !this.interactiveReadyReported) {
        this.interactiveReadyReported = true
        this.onInteractiveReady?.()
        this.scheduleInitialQualityUpgrade()
      }
    }
    return animating || animatingContentLinks || animatingPoolReorder
  }

  private scheduleInitialQualityUpgrade() {
    if (this.disposed || this.initialQualityUpgradeTimer !== null) return
    // Keep the first interaction window free of bulk scene construction. The
    // bounded first scene is already clickable; full overscan and relationship
    // fidelity are restored once the browser has had a chance to become idle.
    this.initialQualityUpgradeTimer = window.setTimeout(() => {
      this.initialQualityUpgradeTimer = null
      const upgrade = () => {
        this.initialQualityUpgradeIdleCallback = null
        if (!this.disposed) {
          this.initialViewportPaint = false
          this.requestRender()
        }
      }
      if (typeof window.requestIdleCallback === 'function') {
        this.initialQualityUpgradeIdleCallback = window.requestIdleCallback(upgrade, { timeout: 1_500 })
      } else {
        upgrade()
      }
    }, 1_000)
  }

  private shouldAnimateEdgeFlows() {
    return this.animatedEdgeFlows.some((flow) => !flow.paused)
      && flowAnimationPixelsPerSecond(this.flowAnimation.speed) > 0
      && !this.prefersReducedMotion()
  }

  private applyCameraChange() {
    this.bpmnLaneTooltip.clear()
    this.bpmnControlBadgeTooltip.clear()
    this.bpmnElementTooltip.clear()
    this.dbmlNotesTooltip?.clear()
    if (this.drag && ['edge', 'edge-move', 'edge-end', 'edge-waypoint'].includes(this.drag.kind) && this.drag.edgePointerScreen) {
      this.refreshConnectorDragPreview(this.drag.edgePointerScreen, Boolean(this.drag.edgeBypassSnapping))
    }
    if (this.isLiveNodeGesture(this.drag) && this.drag.nodeMovePointer) {
      this.drag.nodeMovePreviewDirty = true
    }
    if (!this.app.renderer || !this.renderedCamera || this.disposed) return this.requestRender()
    const current = this.store.$camera.get()
    const delta = cameraDisplayDelta(this.renderedCamera, current, this.app.screen)
    if (!delta) return this.requestRender()
    if (cameraZoomRequiresQualityRefresh(this.renderedCamera, current)) this.scheduleCameraQualityRefresh()
    else this.cancelCameraQualityRefresh()
    // Keep the retained scene moving for the entire gesture. Crossing the
    // culling window schedules a quiet-period refresh instead of destroying
    // the scene in the input frame.
    if (cameraDeltaExceedsCullWindow(delta)) this.scheduleCullWindowRefresh()
    else if (this.cameraCullRefreshTimer) {
      window.clearTimeout(this.cameraCullRefreshTimer)
      this.cameraCullRefreshTimer = 0
    }
    this.scene.setFromMatrix(new Matrix(delta.a, delta.b, delta.c, delta.d, delta.e, delta.f))
    this.cameraTransformCount += 1
    this.app.canvas.dataset.cameraTransformCount = String(this.cameraTransformCount)
    this.writeProjectedCenterData(delta)
    for (const [nodeId, updateAt] of this.bpmnStickyLaneHeaderUpdaters) {
      const node = this.store.doc.board.nodes[nodeId]
      if (!node) continue
      const position = this.isActiveLiveObjectGesture(this.drag)
        ? (this.drag.kind === 'bpmn-pool' ? this.drag.bpmnPoolPreviewPositions?.get(nodeId) : this.drag.nodeMovePlan?.positions.get(nodeId)) || node
        : node
      const patch = this.isActiveLiveObjectGesture(this.drag)
        ? this.drag.kind === 'bpmn-lane'
          ? (this.drag.bpmnLanePlacementPlan || this.drag.bpmnLaneReorderPlan)?.patches.get(nodeId)
          : this.drag.kind === 'bpmn-pool'
            ? this.drag.bpmnPoolReorderPlan?.patches.get(nodeId)
            : undefined
        : undefined
      updateAt(position.x, position.y, patch?.width, patch?.height)
    }
    if (this.drag?.kind === 'bpmn-pool') this.updatePrimaryPoolHeaderForPreview(this.drag)
    for (const updateStickyHeader of this.timelineStickyHeaderUpdaters.values()) updateStickyHeader()
    for (const updateStickyLabel of this.bpmnGroupStickyLabelUpdaters.values()) updateStickyLabel()
    this.writeBpmnStickyLaneHeaderData()
    this.refreshPinnedBpmnLaneTooltip()
    this.requestPresent()
  }

  private writeProjectedCenterData(delta = { a: 1, b: 0, c: 0, d: 1, e: 0, f: 0 }) {
    const projector = this.projector()
    if (CANVAS_DIAGNOSTICS_ENABLED) {
      const transformed = (centres: Record<string, { x: number; y: number }>) => Object.fromEntries(Object.entries(centres).map(([id, point]) => [id, {
        x: delta.a * point.x + delta.c * point.y + delta.e,
        y: delta.b * point.x + delta.d * point.y + delta.f,
      }]))
      this.app.canvas.dataset.timelineTaskCenters = JSON.stringify(transformed(this.timelineTaskCenters))
      this.app.canvas.dataset.timelineLaneCenters = JSON.stringify(transformed(this.timelineLaneCenters))
      this.app.canvas.dataset.canvasNodeCenters = JSON.stringify(transformed(this.canvasNodeCenters))
      this.app.canvas.dataset.projectedGenericContainerCorners = JSON.stringify(Object.fromEntries(
        Object.entries(this.projectedGenericContainerCorners).map(([id, corners]) => [id, corners.map((point) => ({
          x: delta.a * point.x + delta.c * point.y + delta.e,
          y: delta.b * point.x + delta.d * point.y + delta.f,
        }))]),
      ))
      this.app.canvas.dataset.bpmnNodeCenters = JSON.stringify(Object.fromEntries(
        Object.values(this.store.doc.board.nodes)
          .filter((node) => isBpmnNode(node) && !node.hidden)
          .map((node) => {
            const point = projector.project(node.x + node.width / 2, node.y + node.height / 2, this.nodeSurfaceHeight(node))
            return [node.id, { x: point.x, y: point.y, visible: point.visible }]
          }),
      ))
    }
    this.bpmnElementHoverBounds.clear()
    const elementHoverBounds = Object.values(this.store.doc.board.nodes).flatMap((node) => {
      if (!isBpmnNode(node) || isBpmnStructuralNode(node) || node.node_type === 'bpmnGroup' || node.hidden || !String(node.label.text || '').trim()) return []
      const mode = this.nodeRenderModes.get(node.id)
      if (!mode || mode === 'culled') return []
      const bounds = projectedNodeEnvelope(node, { width: node.width, height: node.height }, this.nodeSurfaceHeight(node), projector)
      if (!bounds) return []
      this.bpmnElementHoverBounds.set(node.id, { ...bounds, mode })
      return [{ id: node.id, mode, ...bounds }]
    })
    if (CANVAS_DIAGNOSTICS_ENABLED) {
      this.app.canvas.dataset.bpmnElementHoverBoundCount = String(elementHoverBounds.length)
      this.app.canvas.dataset.bpmnElementHoverBounds = JSON.stringify(elementHoverBounds)
    }
    this.bpmnContainerTitleBounds.clear()
    const containerTitleBounds = Object.values(this.store.doc.board.nodes).flatMap((node) => {
      if (node.node_type !== 'bpmnContainer' || node.hidden || !String(node.label.text || '').trim()) return []
      const card = this.bpmnContainerTitleCardSizes.get(node.id)
      if (!card) return []
      const titleNode = { ...node, y: node.y - card.height - card.gap, width: card.width, height: card.height }
      const bounds = projectedNodeEnvelope(titleNode, { width: card.width, height: card.height }, this.nodeSurfaceHeight(node) + .02, projector)
      if (!bounds) return []
      const titleBounds = { left: bounds.left, top: bounds.top, right: bounds.right, bottom: bounds.bottom }
      this.bpmnContainerTitleBounds.set(node.id, titleBounds)
      return [{ id: node.id, minX: titleBounds.left, maxX: titleBounds.right, minY: titleBounds.top, maxY: titleBounds.bottom }]
    })
    if (CANVAS_DIAGNOSTICS_ENABLED) this.app.canvas.dataset.bpmnContainerTitles = JSON.stringify(containerTitleBounds)
  }

  private scheduleCameraCommit() {
    if (this.wheelCommitTimer) window.clearTimeout(this.wheelCommitTimer)
    this.wheelCommitTimer = window.setTimeout(() => {
      this.wheelCommitTimer = 0
      this.store.actions.updateCamera(cameraWithCommittedScreenPan(this.store.$camera.get(), this.app.screen))
      this.store.actions.commitCamera()
    }, 160)
  }

  private projector() {
    const camera = this.store.$camera.get()
    const { width, height } = this.app.screen
    const cached = this.cameraProjectorCache
    if (
      cached
      && cached.width === width
      && cached.height === height
      && sameCameraProjection(cached.camera, camera)
      && cached.camera.panX === camera.panX
      && cached.camera.panY === camera.panY
    ) return cached.projector
    const projector = createCameraProjector(camera, this.app.screen)
    this.cameraProjectorCache = { camera: { ...camera }, width, height, projector }
    return projector
  }

  private nodeHeight(node: Pick<CanvasNode, 'layer_index' | 'lift'>) {
    const perspective = this.store.$camera.get().pitch < Math.PI / 2 - .02
    return perspective ? node.layer_index * this.store.$floorSpacing.get() + (Number(node.lift) || 0) : 0
  }

  private nodeTokenExtrusion(node: Pick<CanvasNode, 'node_type'>) {
    const perspective = this.store.$camera.get().pitch < Math.PI / 2 - .02
    return perspective && [
      'rect',
      'circle',
      'icon',
      'bpmnTask',
      'bpmnGateway',
      'bpmnStartEvent',
      'bpmnIntermediateEvent',
      'bpmnEndEvent',
    ].includes(node.node_type) ? TOKEN_PEDESTAL_HEIGHT : 0
  }

  private nodeSurfaceHeight(node: Pick<CanvasNode, 'node_type' | 'layer_index' | 'lift'>) {
    return this.nodeHeight(node) + this.nodeTokenExtrusion(node)
  }

  private layerHeight(index: number, lift = 0) {
    const perspective = this.store.$camera.get().pitch < Math.PI / 2 - .02
    return perspective ? Math.max(0, index) * this.store.$floorSpacing.get() + lift : 0
  }

  private layerAlpha(index: number) {
    if (this.exportingPng) return 1
    return Math.max(0.18, 1 - Math.abs(index - this.store.$activeLayer.get()) * this.store.$layerFade.get())
  }

  private nodeIsInteractive(node: Pick<CanvasNode, 'layer_index'> & { id?: string }) {
    if (this.dbmlFocus && node.id && !this.dbmlFocus.tableIds.has(node.id)) return false
    const fullNode = 'hidden' in node ? node as Pick<CanvasNode, 'hidden' | 'layer_index'> : { ...node, hidden: false }
    return isCanvasNodeActive(this.store.doc.board, fullNode, this.store.$activeLayer.get())
  }

  private edgeIsInteractive(edge: CanvasEdge) {
    return isCanvasEdgeActive(this.store.doc.board, edge, this.store.$activeLayer.get())
  }

  /** Shapes, other labels and other routes from the last full placement pass. */
  private edgeLabelObstacles(edgeId: string): EdgeLabelObstacles {
    const cache = this.edgeLabelObstacleCache
    const boxes = [...cache.nodeBoxes]
    for (const [id, box] of cache.labelBoxes) if (id !== edgeId) boxes.push(box)
    const routes: Array<readonly EdgePoint[]> = []
    for (const [id, route] of cache.routes) if (id !== edgeId) routes.push(route)
    return { boxes, routes }
  }

  // Runs after every node and connector is painted, so each label can avoid
  // shapes (including external BPMN names), other routes and earlier labels.
  private placeEdgeLabels() {
    const labelled = [...this.liveEdgeDisplays.values()].filter((display) => display.labelSizes && display.applyLabelPlacement
      && display.screenRoute.length >= 2 && display.labelDisplay && !display.labelDisplay.destroyed && display.labelDisplay.visible)
    if (!labelled.length) {
      this.edgeLabelObstacleCache = { nodeBoxes: [], labelBoxes: new Map(), routes: new Map() }
      return
    }
    const board = this.store.doc.board
    const parents = edgeLabelEnclosingParentIds(Object.values(board.nodes))
    const nodeBoxes: EdgeLabelBox[] = []
    for (const [id, display] of this.liveNodeDisplays) {
      const node = board.nodes[id]
      if (!node || parents.has(id) || EDGE_LABEL_ENCLOSING_NODE_TYPES.has(node.node_type)) continue
      for (const part of display.parts) {
        if (part.destroyed || !part.visible || !part.parent) continue
        const bounds = part.getBounds()
        if (bounds.width > 0 && bounds.height > 0) nodeBoxes.push({ left: bounds.minX, top: bounds.minY, right: bounds.maxX, bottom: bounds.maxY })
      }
    }
    const routes = new Map<string, readonly EdgePoint[]>()
    for (const [id, display] of this.liveEdgeDisplays) if (display.screenRoute.length >= 2) routes.set(id, display.screenRoute)
    this.edgeLabelObstacleCache = { nodeBoxes, labelBoxes: new Map(), routes }
    for (const display of labelled) {
      const placement = placeEdgeLabel(display.screenRoute, display.labelSizes!, this.edgeLabelObstacles(display.edgeId), { allowChip: display.allowLabelChip })
      display.applyLabelPlacement!(placement)
      if (placement) this.edgeLabelObstacleCache.labelBoxes.set(display.edgeId, placement.box)
    }
  }

  private endpointHeight(edge: CanvasEdge, source: boolean) {
    const nodeId = source ? edge.source_node_id : edge.target_node_id
    const rawNode = nodeId ? this.store.doc.board.nodes[nodeId] : undefined
    const node = this.collapsedDbmlGroupForNode(rawNode) || rawNode
    return node ? this.nodeSurfaceHeight(node) : this.layerHeight(canvasEdgeLayer(this.store.doc.board, edge))
  }

  private screenToWorld(point: { x: number; y: number }, height = 0) {
    const world = this.projector().unproject(point.x, point.y, height)
    const camera = this.store.$camera.get()
    return new Point(world?.x ?? camera.focusX, world?.y ?? camera.focusY)
  }

  private screenFromWorld(x: number, y: number, height = 0) {
    const point = this.projector().project(x, y, height)
    return new Point(point.x, point.y)
  }

  private positionObject(container: Container, x: number, y: number, height = 0) {
    const matrix = this.projector().localMatrix(x, y, height)
    container.setFromMatrix(new Matrix(matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f))
  }

  /**
   * Render a large structural surface through all four projected corners.
   * A single affine matrix is only tangent-correct at its origin and visibly
   * shears wide timelines / BPMN frames instead of converging in perspective.
   */
  private addProjectiveSurface(container: Container, x: number, y: number, width: number, height: number, elevation = 0) {
    const positionScaledContainer = (nextX: number, nextY: number, nextWidth = width, nextHeight = height) => {
      const matrix = this.projector().localMatrix(nextX, nextY, elevation)
      const scaleX = width > 0 ? nextWidth / width : 1
      const scaleY = height > 0 ? nextHeight / height : 1
      container.setFromMatrix(new Matrix(
        matrix.a * scaleX,
        matrix.b * scaleX,
        matrix.c * scaleY,
        matrix.d * scaleY,
        matrix.e,
        matrix.f,
      ))
    }
    const perspective = this.store.$camera.get().pitch < Math.PI / 2 - .02
    if (!perspective || width <= 0 || height <= 0) {
      const updateAt = (nextX: number, nextY: number, nextWidth = width, nextHeight = height) => positionScaledContainer(nextX, nextY, nextWidth, nextHeight)
      updateAt(x, y)
      this.content.addChild(container)
      return { parts: [container], projected: false, updateAt } satisfies ProjectiveSurfaceHandle
    }
    const projector = this.projector()
    const corners = projectCameraRectangle(projector, x, y, x + width, y + height, elevation)
    if (!corners) {
      const updateAt = (nextX: number, nextY: number, nextWidth = width, nextHeight = height) => positionScaledContainer(nextX, nextY, nextWidth, nextHeight)
      updateAt(x, y)
      this.content.addChild(container)
      return { parts: [container], projected: false, updateAt } satisfies ProjectiveSurfaceHandle
    }
    try {
      const resolution = Math.max(.1, Math.min(1, 3072 / Math.max(width, height)))
      const texture = this.app.renderer.generateTexture({
        target: container,
        frame: new Rectangle(0, 0, width, height),
        resolution,
      })
      this.projectiveTextures.add(texture)
      // Keep the projected plane within Pixi's <=100 vertex mesh batching path.
      // Above that threshold Pixi switches to the shared WebGL mesh adaptor;
      // destroying a generated RenderTexture can invalidate that adaptor's
      // shared bind group and leave later frames with a null texture resource.
      // Costruct/Sketchlab deliberately uses an 8x8 grid for the same reason:
      // it is smooth enough for the camera warp and materially cheaper to pan.
      const mesh = new PerspectiveMesh({ texture, verticesX: 8, verticesY: 8 })
      mesh.eventMode = 'none'
      const updateAt = (nextX: number, nextY: number, nextWidth = width, nextHeight = height) => {
        const currentProjector = this.projector()
        const projectedCorners = projectCameraRectangle(
          currentProjector,
          nextX,
          nextY,
          nextX + nextWidth,
          nextY + nextHeight,
          elevation,
        )
        const visible = Boolean(projectedCorners)
        mesh.visible = visible
        container.visible = visible
        if (projectedCorners) {
          mesh.setFromMatrix(Matrix.IDENTITY)
          mesh.setCorners(
            projectedCorners[0].x, projectedCorners[0].y,
            projectedCorners[1].x, projectedCorners[1].y,
            projectedCorners[2].x, projectedCorners[2].y,
            projectedCorners[3].x, projectedCorners[3].y,
          )
        }
        positionScaledContainer(nextX, nextY, nextWidth, nextHeight)
      }
      updateAt(x, y)
      this.content.addChild(mesh)

      // Retain the original hierarchy as an almost-transparent interaction
      // surface so task bars, lane handles and resize affordances still work.
      container.alpha = .001
      this.content.addChild(container)
      return { parts: [mesh, container], projected: true, updateAt } satisfies ProjectiveSurfaceHandle
    } catch {
      const updateAt = (nextX: number, nextY: number, nextWidth = width, nextHeight = height) => positionScaledContainer(nextX, nextY, nextWidth, nextHeight)
      updateAt(x, y)
      this.content.addChild(container)
      return { parts: [container], projected: false, updateAt } satisfies ProjectiveSurfaceHandle
    }
  }

  private visibleWorldBounds(height = 0, overscan = 120) {
    const projector = this.projector()
    const points = [
      projector.unproject(-overscan, -overscan, height),
      projector.unproject(this.app.screen.width + overscan, -overscan, height),
      projector.unproject(this.app.screen.width + overscan, this.app.screen.height + overscan, height),
      projector.unproject(-overscan, this.app.screen.height + overscan, height),
    ].filter((point): point is { x: number; y: number } => Boolean(point))
    if (points.length < 2) return null
    return {
      left: Math.min(...points.map((point) => point.x)),
      top: Math.min(...points.map((point) => point.y)),
      right: Math.max(...points.map((point) => point.x)),
      bottom: Math.max(...points.map((point) => point.y)),
    }
  }

  private projectedEdgePoints(points: EdgePoint[], fromHeight: number, toHeight: number): EdgePoint[] {
    const projector = this.projector()
    return points.map((point, index) => {
      const progress = points.length <= 1 ? 0 : index / (points.length - 1)
      return projector.project(point.x, point.y, fromHeight + (toHeight - fromHeight) * progress)
    }).filter((point) => point.visible).map((point) => ({ x: point.x, y: point.y }))
  }

  private traceProjectedRect(graphic: Graphics, left: number, top: number, right: number, bottom: number, height = 0) {
    const corners = projectCameraRectangle(this.projector(), left, top, right, bottom, height)
    if (!corners) return false
    graphic.moveTo(corners[0].x, corners[0].y)
    for (let index = 1; index < corners.length; index++) graphic.lineTo(corners[index].x, corners[index].y)
    graphic.closePath()
    return true
  }

  private boardBounds(): BoardBounds {
    this.renderBoardBounds ||= boardBoundsForNodes(
      Object.values(this.store.doc.board.nodes),
      (node) => nodeVisualSize(node, this.snapshot, this.store.doc.board),
    )
    return this.renderBoardBounds
  }

  /** Project the finite board after clipping it against the camera near plane. */
  private clippedBoardPolygon(bounds: BoardBounds, height = 0): Array<{ x: number; y: number }> {
    const projector = this.projector()
    const clipDepth = projector.near + Math.max(1e-5, projector.near * 1e-5)
    const corners = [
      { x: bounds.minX, y: bounds.minY },
      { x: bounds.maxX, y: bounds.minY },
      { x: bounds.maxX, y: bounds.maxY },
      { x: bounds.minX, y: bounds.maxY },
    ].map((point) => ({ ...point, depth: projector.depthAt(point.x, point.y, height) }))
    const clipped: typeof corners = []
    for (let index = 0; index < corners.length; index += 1) {
      const from = corners[index]
      const to = corners[(index + 1) % corners.length]
      const fromVisible = from.depth > clipDepth
      const toVisible = to.depth > clipDepth
      const intersection = () => {
        const ratio = (clipDepth - from.depth) / (to.depth - from.depth)
        return {
          x: from.x + (to.x - from.x) * ratio,
          y: from.y + (to.y - from.y) * ratio,
          depth: clipDepth,
        }
      }
      if (fromVisible && toVisible) clipped.push(to)
      else if (fromVisible) clipped.push(intersection())
      else if (toVisible) clipped.push(intersection(), to)
    }
    return clipped
      .map((point) => projector.project(point.x, point.y, height))
      .filter((point) => point.visible)
  }

  private traceScreenPolygon(graphic: Graphics, points: Array<{ x: number; y: number }>) {
    if (points.length < 3) return false
    graphic.moveTo(points[0].x, points[0].y)
    points.slice(1).forEach((point) => graphic.lineTo(point.x, point.y))
    graphic.closePath()
    return true
  }

  private drawProjectedToken(
    node: CanvasNode,
    shape: TokenFootprintShape,
    fill: number,
    stroke: number,
    fillAlpha: number,
    strokeAlpha: number,
    selected: boolean,
    cornerRadius = 0,
  ) {
    const extrusion = this.nodeTokenExtrusion(node)
    if (!extrusion) return null
    const graphic = new Graphics()
    graphic.eventMode = 'none'
    const updateAt = (x: number, y: number) => {
      // A retained screen-space pedestal may have been reparented out of a
      // camera-transformed scene. Reset its local transform before tracing the
      // latest projection so a fast camera transform is never applied twice.
      graphic.setFromMatrix(Matrix.IDENTITY)
      graphic.clear()
      const projector = this.projector()
      const topHeight = this.nodeHeight(node) + this.nodeTokenExtrusion(node)
      const points = tokenFootprintPoints(shape, x, y, node.width, node.height, cornerRadius)
      const facePoints = shape === 'circle'
        ? Array.from({ length: 24 }, (_, index) => {
            const angle = index / 24 * Math.PI * 2
            return {
              x: x + node.width / 2 + Math.cos(angle) * node.width / 2 * TOKEN_FACE_SCALE,
              y: y + node.height / 2 + Math.sin(angle) * node.height / 2 * TOKEN_FACE_SCALE,
            }
          })
        : shape === 'diamond' || shape === 'pill'
          ? points.map((point) => ({
              x: x + node.width / 2 + (point.x - x - node.width / 2) * TOKEN_FACE_SCALE,
              y: y + node.height / 2 + (point.y - y - node.height / 2) * TOKEN_FACE_SCALE,
            }))
          : (() => {
              const inset = Math.min(node.width, node.height) * TOKEN_FACE_INSET_RATIO
              return tokenFootprintPoints(
                'rect',
                x + inset,
                y + inset,
                Math.max(0, node.width - inset * 2),
                Math.max(0, node.height - inset * 2),
                Math.max(0, cornerRadius - inset),
              )
            })()
      const top = points.map((point) => projector.project(point.x, point.y, topHeight))
      const face = facePoints.map((point) => projector.project(point.x, point.y, topHeight))
      graphic.visible = top.every((point) => point.visible)
      if (!graphic.visible) return
      const shadow = top.map((point) => ({ ...point, x: point.x + TOKEN_SHADOW.x, y: point.y + TOKEN_SHADOW.y }))
      const base = top.map((point) => ({ ...point, x: point.x + TOKEN_PEDESTAL_DEPTH.x, y: point.y + TOKEN_PEDESTAL_DEPTH.y }))
      if (this.traceScreenPolygon(graphic, shadow)) graphic.fill({ color: 0x02060a, alpha: Math.min(TOKEN_SHADOW.alpha, fillAlpha * TOKEN_SHADOW.alpha) })
      for (let index = 0; index < points.length; index += 1) {
        const next = (index + 1) % points.length
        const wall = [top[index], top[next], base[next], base[index]]
        if (!this.traceScreenPolygon(graphic, wall)) continue
        graphic.fill({ color: shadeTokenColour(fill, .32), alpha: Math.min(1, fillAlpha * .94) })
      }
      if (this.traceScreenPolygon(graphic, top)) {
        graphic.fill({ color: fill, alpha: fillAlpha })
        const center = projector.project(x + node.width / 2, y + node.height / 2, topHeight)
        graphic.stroke({
          color: selected ? this.theme.selection : tintTokenColour(fill, .45),
          width: selected ? Math.max(3, center.scale * 3) : Math.max(.5, center.scale * 2),
          alpha: selected ? strokeAlpha : Math.min(.9, strokeAlpha),
        })
      }
      if (face.every((point) => point.visible) && this.traceScreenPolygon(graphic, face)) {
        graphic.fill({ color: tintTokenColour(fill, .16), alpha: fillAlpha })
      }
    }
    graphic.alpha = this.layerAlpha(node.layer_index)
    updateAt(node.x, node.y)
    this.content.addChild(graphic)
    return { part: graphic, updateAt }
  }

  private drawNodeNameplate(node: CanvasNode, textAlpha: number) {
    const textValue = String(node.label.text || '').trim()
    if (!textValue) return
    const requestedFontSize = resolveNodeFontSize(node.label.fontSize, 16)
    const labelColour = canvasNodeLabelColor(node, this.theme, this.theme.labelSurface)
    const sizing = canvasTextSizing(this.app.renderer.name, requestedFontSize)
    const label = new Text({
      text: textValue,
      style: new TextStyle({
        fill: labelColour,
        fontSize: sizing.fontSize,
        fontWeight: '700',
        fontFamily: resolveNodeFontFamily(node.label.fontFamily),
        align: 'center',
      }),
    })
    label.scale.set(sizing.displayScale)
    label.anchor.set(.5)
    label.eventMode = 'none'
    const paddingX = 11
    const paddingY = 5
    const group = new Container()
    const draggable = this.nodeIsInteractive(node) && !node.locked
    group.eventMode = draggable ? 'static' : 'none'
    group.cursor = draggable ? 'grab' : node.locked ? 'not-allowed' : 'default'
    group.alpha = textAlpha
    const anchor = String(node.label.anchor || 'bottom')
    const margin = 14
    const boxWidth = label.width + paddingX * 2
    const boxHeight = label.height + paddingY * 2
    const backgroundPaint = canvasNodeLabelBackgroundPaint(
      node,
      standaloneNodeNameplateIsOutside(node, { width: boxWidth, height: boxHeight }),
    )
    const background = new Graphics().roundRect(
      -boxWidth / 2,
      -boxHeight / 2,
      boxWidth,
      boxHeight,
      4,
    ).fill({ color: backgroundPaint.color, alpha: backgroundPaint.alpha })
      .stroke({
        color: this.theme.labelBorder,
        width: 1.2,
        alpha: backgroundPaint.alpha > 0 ? 0.9 : 0,
      })
    group.addChild(background, label)
    const updateAt = (nodeX: number, nodeY: number) => {
      if (node.node_type === 'rect') {
        const placement = catalogueLabelLocalPosition(node, catalogueLabelPlacement(node), { width: boxWidth, height: boxHeight })
        this.positionObject(group, nodeX + placement.x, nodeY + placement.y, this.nodeSurfaceHeight(node))
        group.rotation = placement.rotation
        return
      }
      let x = nodeX + node.width / 2
      let y = nodeY + node.height + margin + boxHeight / 2 - 4
      let rotation = Number(node.label.rotation) || 0
      if (anchor === 'top') y = nodeY - margin - boxHeight / 2
      else if (anchor === 'top-left') {
        x = nodeX + boxWidth / 2
        y = nodeY - margin - boxHeight / 2
      } else if (anchor === 'top-right') {
        x = nodeX + node.width - boxWidth / 2
        y = nodeY - margin - boxHeight / 2
      } else if (anchor === 'center') {
        x = nodeX + node.width / 2
        y = nodeY + node.height / 2
      } else if (anchor === 'left') {
        x = nodeX - margin - boxHeight / 2
        y = nodeY + node.height / 2
        rotation = Number.isFinite(Number(node.label.rotation)) ? Number(node.label.rotation) : -Math.PI / 2
      } else if (anchor === 'right') {
        x = nodeX + node.width + margin + boxHeight / 2
        y = nodeY + node.height / 2
        rotation = Number.isFinite(Number(node.label.rotation)) ? Number(node.label.rotation) : Math.PI / 2
      } else if (anchor === 'free') {
        x = nodeX + node.width / 2 + (Number(node.label.offsetX) || 0)
        y = nodeY + node.height / 2 + (Number(node.label.offsetY) || 0)
      }
      this.positionObject(group, x, y, this.nodeHeight(node) + .04)
      group.rotation = rotation
    }
    updateAt(node.x, node.y)
    group.hitArea = new Rectangle(-boxWidth / 2, -boxHeight / 2, boxWidth, boxHeight)
    if (draggable) {
      group.on('pointerdown', (event: FederatedPointerEvent) => this.onCatalogueLabelPointerDown(event, node))
      group.on('pointertap', (event: FederatedPointerEvent) => {
        if (event.detail === 2) this.editNode(node)
      })
    }
    // Keep independently draggable nameplates above every node surface. A
    // later-painted ancestor or sibling may geometrically overlap the label;
    // leaving the nameplate in `content` lets that node steal pointer input.
    this.nodeLabels.addChild(group)
    this.addCanvasDomTextOverlay(label, {
      requestedFontSize,
      requestedWidth: Math.max(1, label.width),
      fill: labelColour,
      fontFamily: resolveNodeFontFamily(node.label.fontFamily),
      fontWeight: '700',
      textAlign: 'center',
      opacity: textAlpha,
    })
    return { part: group, updateAt }
  }

  private addCanvasDomTextOverlay(
    text: Text,
    options: {
      requestedFontSize: number
      requestedLineHeight?: number
      requestedWidth: number
      fill: number
      fontFamily: string
      fontWeight: string
      textAlign: NodeTextHorizontalAlignment
      opacity: number
    },
  ) {
    const root = this.canvasDomTextOverlayRoot
    if (!root || !String(text.text || '').trim()) return
    const element = document.createElement('div')
    element.textContent = String(text.text)
    element.style.position = 'absolute'
    element.style.margin = '0'
    element.style.padding = '0'
    element.style.color = `#${options.fill.toString(16).padStart(6, '0')}`
    element.style.fontFamily = options.fontFamily
    element.style.fontWeight = options.fontWeight
    element.style.textAlign = options.textAlign
    element.style.whiteSpace = String(text.text).includes('\n') ? 'pre-line' : text.style.wordWrap ? 'normal' : 'pre'
    element.style.overflowWrap = text.style.wordWrap ? 'anywhere' : 'normal'
    element.style.opacity = String(options.opacity)
    element.style.pointerEvents = 'none'
    root.appendChild(element)
    this.canvasDomTextOverlays.push({
      element,
      text,
      requestedFontSize: options.requestedFontSize,
      requestedLineHeight: options.requestedLineHeight || options.requestedFontSize * 1.2,
      requestedWidth: options.requestedWidth,
    })
    // Pixi can retain a stale glyph raster after text appearance changes.
    // Keep the Pixi object for layout, hit testing and exports, while the DOM
    // copy supplies consistent live text on every renderer backend.
    text.alpha = this.exportingPng ? options.opacity : 0
    this.app.canvas.dataset.canvasDomTextOverlayCount = String(this.canvasDomTextOverlays.length)
  }

  private refreshCanvasDomTextOverlays() {
    for (const overlay of this.canvasDomTextOverlays) {
      if (overlay.text.destroyed || !overlay.text.scale || !overlay.text.anchor) {
        overlay.element.hidden = true
        continue
      }
      const localScale = Math.max(.0001, Math.abs(overlay.text.scale.x))
      const transform = overlay.text.worldTransform
      const screenScale = Math.hypot(transform.a, transform.b) / localScale
      if (![transform.tx, transform.ty, screenScale].every(Number.isFinite)) {
        overlay.element.hidden = true
        continue
      }
      overlay.element.hidden = false
      overlay.element.style.left = `${transform.tx}px`
      overlay.element.style.top = `${transform.ty}px`
      overlay.element.style.width = `${Math.max(1, overlay.requestedWidth * screenScale)}px`
      overlay.element.style.fontSize = `${Math.max(1, overlay.requestedFontSize * screenScale)}px`
      overlay.element.style.lineHeight = `${Math.max(1, overlay.requestedLineHeight * screenScale)}px`
      overlay.element.style.transform = `translate(${-overlay.text.anchor.x * 100}%, ${-overlay.text.anchor.y * 100}%) rotate(${Math.atan2(transform.b, transform.a)}rad)`
    }
  }

  private adaptiveGridStep(bounds: BoardBounds, baseStep: number, axis: 'x' | 'y') {
    const min = axis === 'x' ? bounds.minX : bounds.minY
    const max = axis === 'x' ? bounds.maxX : bounds.maxY
    const centerX = (bounds.minX + bounds.maxX) / 2
    const centerY = (bounds.minY + bounds.maxY) / 2
    const projector = this.projector()
    const projectedGap = (step: number) => {
      const start = projector.project(centerX, centerY)
      const end = axis === 'x'
        ? projector.project(centerX + step, centerY)
        : projector.project(centerX, centerY + step)
      return start.visible && end.visible ? Math.hypot(end.x - start.x, end.y - start.y) : 0
    }
    const lineCount = (step: number) => Math.max(0, Math.floor((max - min) / step) + 1)
    let step = baseStep
    while (
      step < max - min
      && lineCount(step * 2) >= MIN_GRID_LINES_PER_AXIS
      && (projectedGap(step) < MIN_GRID_GAP_PX || lineCount(step) > MAX_GRID_LINES_PER_AXIS)
    ) step *= 2
    return step
  }

  private captureNodeDragBaseline(session: NodeMoveSession): NodeDragBaseline[] {
    const board = this.store.doc.board
    const movingIds = new Set(session.movingNodeIds)
    const baselineIds = new Set(movingIds)
    for (const movingId of movingIds) {
      const seen = new Set<string>()
      let parentId = board.nodes[movingId]?.parent_node_id
      while (parentId && !seen.has(parentId)) {
        seen.add(parentId)
        baselineIds.add(parentId)
        parentId = board.nodes[parentId]?.parent_node_id || null
      }
    }
    return [...baselineIds].flatMap((id) => {
      const node = board.nodes[id]
      return node ? [{
        id: node.id,
        x: node.x,
        y: node.y,
        width: node.width,
        height: node.height,
        sortOrder: node.sort_order,
        parentNodeId: node.parent_node_id,
        nodeType: node.node_type,
        layerIndex: node.layer_index,
        lift: Number(node.lift) || 0,
        locked: node.locked,
        hidden: node.hidden,
        layerHidden: isCanvasLayerHidden(board, node.layer_index),
        moving: movingIds.has(id),
      }] : []
    })
  }

  private nodeDragOrderRanks(nodeIds: Iterable<string>) {
    const requiredIds = new Set(nodeIds)
    const ranks = new Map<string, number>()
    for (let index = 0; index < this.store.doc.board.order.length && ranks.size < requiredIds.size; index += 1) {
      const id = this.store.doc.board.order[index]
      if (requiredIds.has(id)) ranks.set(id, index)
    }
    return ranks
  }

  private nodeDragIncidentEdges(edgeIds: Iterable<string>) {
    return [...edgeIds].flatMap((id) => {
      const edge = this.store.doc.board.edges[id]
      return edge ? [{ id, sourceNodeId: edge.source_node_id, targetNodeId: edge.target_node_id }] : []
    })
  }

  private isLiveNodeGesture(drag: DragState | null | undefined): drag is DragState {
    return Boolean(drag && (
      (drag.kind === 'node' && drag.mode === 'move')
      || drag.kind === 'bpmn-lane'
      || drag.kind === 'bpmn-pool'
    ))
  }

  private isActiveLiveObjectGesture(drag: DragState | null | undefined): drag is DragState {
    return this.isLiveNodeGesture(drag) && drag.nodeDragVisualMode === 'live-object'
  }

  /**
   * Lane reorder mode is locked before visible movement. Use the union of all
   * possible insertion plans so moving farther during the same gesture cannot
   * cross a complexity limit and switch preview representation mid-drag.
   */
  private createBpmnLaneLiveMoveSession(session: BpmnLaneReorderSession): NodeMoveSession | null {
    const movingNodeIds = new Set(session.affectedNodeIds)
    if (!movingNodeIds.size) return null
    const board = this.store.doc.board
    const liveNodeIds = [...movingNodeIds].filter((nodeId) => {
      const node = board.nodes[nodeId]
      return Boolean(node && !node.hidden && !isCanvasLayerHidden(board, node.layer_index))
    })
    return {
      selectedNodeIds: [session.laneId],
      rootIds: [session.laneId],
      movingNodeIds,
      incidentEdgeIds: session.incidentEdgeIds,
      liveNodeIds,
      liveEligibilityFailure: null,
      plan: () => ({ roots: [], moves: [], positions: new Map() }),
    }
  }

  private createBpmnPoolLiveMoveSession(session: BpmnPoolReorderSession): NodeMoveSession | null {
    const movingNodeIds = new Set(session.affectedNodeIds)
    if (!movingNodeIds.size) return null
    const board = this.store.doc.board
    const liveNodeIds = [...movingNodeIds].filter((nodeId) => {
      const node = board.nodes[nodeId]
      return Boolean(node && !node.hidden && !isCanvasLayerHidden(board, node.layer_index))
    })
    return {
      selectedNodeIds: [session.participantId],
      rootIds: [session.participantId],
      movingNodeIds,
      incidentEdgeIds: session.incidentEdgeIds,
      liveNodeIds,
      liveEligibilityFailure: null,
      plan: () => ({ roots: [], moves: [], positions: new Map() }),
    }
  }

  private bpmnLanePlanAsNodeMovePlan(plan: BpmnLaneReorderPlan | BpmnLanePlacementPlan): NodeMovePlan {
    const positions = new Map([...plan.patches].flatMap(([id, patch]) => {
      const canonical = this.store.doc.board.nodes[id]
      const position = plan.positions.get(id)
      if (!canonical && !position) return []
      return [[id, {
        x: position?.x ?? patch.x ?? canonical?.x ?? 0,
        y: position?.y ?? patch.y ?? canonical?.y ?? 0,
        width: patch.width,
        height: patch.height,
      }] as const]
    }))
    return {
      roots: [],
      positions,
      moves: [...positions].map(([id, position]) => ({ id, ...position, rootId: plan.laneId })),
    }
  }

  /**
   * Canonical node state is intentionally retained throughout a drag. If a
   * remote board replacement changes that state, the original pointer-down
   * coordinates are no longer a safe commit base and the gesture is cancelled.
   */
  private validateNodeDragBaseline(drag: DragState) {
    const revision = this.store.$revision.get()
    if (drag.nodeMoveBaselineRevision === revision) return true
    const baseline = drag.nodeMoveBaseline
    const selectedNodeIds = drag.nodeStarts?.map((start) => start.id) || (drag.id ? [drag.id] : [])
    if (!baseline?.length || !selectedNodeIds.length) return false
    const board = this.store.doc.board
    for (const stored of baseline) {
      const node = board.nodes[stored.id]
      if (
        !node
        || node.x !== stored.x
        || node.y !== stored.y
        || node.width !== stored.width
        || node.height !== stored.height
        || node.sort_order !== stored.sortOrder
        || node.parent_node_id !== stored.parentNodeId
        || node.node_type !== stored.nodeType
        || node.layer_index !== stored.layerIndex
        || (Number(node.lift) || 0) !== stored.lift
        || node.locked !== stored.locked
        || node.hidden !== stored.hidden
        || isCanvasLayerHidden(board, node.layer_index) !== stored.layerHidden
      ) return false
    }
    const refreshedLaneSession = drag.kind === 'bpmn-lane' && drag.id
      ? createBpmnLaneReorderSession(board, drag.id)
      : null
    const refreshedPoolSession = drag.kind === 'bpmn-pool' && drag.id
      ? createBpmnPoolReorderSession(board, drag.id)
      : null
    const refreshedSession = refreshedLaneSession
      ? this.createBpmnLaneLiveMoveSession(refreshedLaneSession)
      : refreshedPoolSession
        ? this.createBpmnPoolLiveMoveSession(refreshedPoolSession)
      : createNodeMoveSession(board, selectedNodeIds, this.store.$selection.get().edges)
    if (!refreshedSession) return false
    const baselineMovingIds = new Set(baseline.filter((entry) => entry.moving).map((entry) => entry.id))
    const baselineIncidentEdges = new Map((drag.nodeMoveIncidentEdges || []).map((edge) => [edge.id, edge]))
    if (
      refreshedSession.movingNodeIds.size !== baselineMovingIds.size
      || [...refreshedSession.movingNodeIds].some((id) => !baselineMovingIds.has(id))
      || refreshedSession.incidentEdgeIds.length !== baselineIncidentEdges.size
      || refreshedSession.incidentEdgeIds.some((id) => {
        const baselineEdge = baselineIncidentEdges.get(id)
        const edge = board.edges[id]
        return !baselineEdge
          || !edge
          || edge.source_node_id !== baselineEdge.sourceNodeId
          || edge.target_node_id !== baselineEdge.targetNodeId
      })
    ) return false
    drag.nodeMoveSession = refreshedSession
    drag.nodeMoveSessionRevision = revision
    drag.nodeMoveBaselineRevision = revision
    drag.nodeDragOrderRanks = this.nodeDragOrderRanks(refreshedSession.liveNodeIds)
    if (refreshedLaneSession) drag.bpmnLaneReorderSession = refreshedLaneSession
    if (refreshedPoolSession) drag.bpmnPoolReorderSession = refreshedPoolSession
    return true
  }

  private ensureNodeDragSessions(drag: DragState, selectedNodeIds: Iterable<string>) {
    const ids = [...selectedNodeIds]
    const boardRevision = this.store.$revision.get()
    if (!drag.nodeMoveSession || drag.nodeMoveSessionRevision !== boardRevision) {
      drag.nodeMoveSession = createNodeMoveSession(this.store.doc.board, ids, this.store.$selection.get().edges)
      drag.nodeMoveSessionRevision = boardRevision
    }
    if (
      !drag.nodeDropSession
      || drag.nodeDropSessionBoardRevision !== boardRevision
      || drag.nodeDropSessionSnapshotRevision !== this.snapshotRenderRevision
    ) {
      drag.nodeDropSession = createCanvasNodeDropSession(this.store.doc.board, this.snapshot, drag.nodeMoveSession.rootIds, drag.id)
      drag.nodeDropSessionBoardRevision = boardRevision
      drag.nodeDropSessionSnapshotRevision = this.snapshotRenderRevision
    }
    return { nodeMoveSession: drag.nodeMoveSession!, nodeDropSession: drag.nodeDropSession! }
  }

  private rebuildScene() {
    if (!this.app.renderer || this.disposed) return
    this.cancelCameraQualityRefresh()
    if (this.cameraCullRefreshTimer) {
      window.clearTimeout(this.cameraCullRefreshTimer)
      this.cameraCullRefreshTimer = 0
    }
    this.bpmnLaneTooltip.clear()
    this.bpmnControlBadgeTooltip.clear()
    this.bpmnElementTooltip.clear()
    this.dbmlNotesTooltip?.clear()
    this.canvasDomTextOverlays.length = 0
    this.canvasDomTextOverlayRoot?.replaceChildren()
    const buildStartedAt = performance.now()
    const initialViewportPaint = this.initialViewportPaint
    this.discardLiveDragParts()
    this.liveNodeDisplays.clear()
    this.liveEdgeDisplays.clear()
    this.timelineStickyHeaderUpdaters.clear()
    this.bpmnGroupStickyLabelUpdaters.clear()
    this.bpmnGroupStickyLabelOffsets.clear()
    this.scene.setFromMatrix(Matrix.IDENTITY)
    this.renderedCamera = { ...this.store.$camera.get() }
    this.renderBoardBounds = null
    this.sceneBudgetUsage = emptySceneBudgetUsage()
    this.fullRenderCount += 1
    this.drawGrid()
    this.drawLayerFrames()
    const activePreview = this.drag?.kind === 'timeline-task' ? this.drag.preview : undefined
    if (activePreview?.parent === this.overlay) this.overlay.removeChild(activePreview)
    this.content.removeChildren().forEach((child) => child.destroy({ children: true }))
    this.nodeLabels.removeChildren().forEach((child) => child.destroy({ children: true }))
    this.edgeHighlights.removeChildren().forEach((child) => child.destroy({ children: true }))
    this.edgeLabels.removeChildren().forEach((child) => child.destroy({ children: true }))
    this.projectiveTextures.forEach((texture) => texture.destroy(true))
    this.projectiveTextures.clear()
    for (const id of Object.keys(this.projectedGenericContainerCorners)) delete this.projectedGenericContainerCorners[id]
    this.projectedComponentCounts = { generic: 0, bpmn: 0, dbml: 0, timeline: 0 }
    this.overlay.removeChildren().forEach((child) => child !== this.marquee && child.destroy({ children: true }))
    this.animatedEdgeFlows.length = 0
    this.contentLinkSpinners.length = 0
    for (const id of Object.keys(this.timelineTaskCenters)) delete this.timelineTaskCenters[id]
    for (const id of Object.keys(this.timelineTaskWorldBounds)) delete this.timelineTaskWorldBounds[id]
    for (const id of Object.keys(this.timelineLaneCenters)) delete this.timelineLaneCenters[id]
    for (const id of Object.keys(this.canvasNodeCenters)) delete this.canvasNodeCenters[id]
    this.timelineTaskSelectionVisuals.clear()
    if (!this.marquee.parent) this.overlay.addChild(this.marquee)
    const board = this.store.doc.board
    this.bpmnLanePaintIndex = bpmnLanePaintIndexes(board)
    if (this.isLiveNodeGesture(this.drag)) {
      const draggedNode = this.drag.id ? board.nodes[this.drag.id] : undefined
      if (
        !this.validateNodeDragBaseline(this.drag)
        || !draggedNode
        || draggedNode.hidden
        || draggedNode.locked
        || isCanvasLayerHidden(board, draggedNode.layer_index)
      ) {
        this.cancelInvalidNodeDragDuringRebuild()
      }
    }
    if (this.isLiveNodeGesture(this.drag)) {
      if (this.drag.kind === 'node') {
        const selectedNodeIds = this.drag.nodeStarts?.map((start) => start.id) || (this.drag.id ? [this.drag.id] : [])
        this.ensureNodeDragSessions(this.drag, selectedNodeIds)
      }
      const draggedNode = this.drag.id ? board.nodes[this.drag.id] : undefined
      if (draggedNode) this.drag.dragPlaneHeight = this.nodeSurfaceHeight(draggedNode)
    }
    this.sceneMetrics = {
      totalNodes: Object.keys(board.nodes).length, visibleNodes: 0, culledNodes: 0,
      totalEdges: Object.keys(board.edges).length, visibleEdges: 0, culledEdges: 0,
      renderedTimelineTasks: 0, viewportCulledTimelineTasks: 0,
    }
    // A partially refreshed ordering list must not make a real, editable
    // object disappear from the canvas while it remains in an export.
    const sceneOrder = [...new Set([...board.order, ...Object.keys(board.nodes), ...Object.keys(board.edges)])].filter(id => board.nodes[id] || board.edges[id])
    const orderIndex = new Map(sceneOrder.map((id, index) => [id, index]))
    const projector = this.projector()
    const perspective = this.store.$camera.get().pitch < Math.PI / 2 - .02
    const paintOrder = nestedEdgePaintOrder(board, dbmlPaintOrder(board, [...sceneOrder].sort((leftId, rightId) => {
      const leftNode = board.nodes[leftId]
      const rightNode = board.nodes[rightId]
      const leftEdge = board.edges[leftId]
      const rightEdge = board.edges[rightId]
      const leftLayer = leftNode?.layer_index ?? (leftEdge ? canvasEdgeLayer(board, leftEdge) : 0)
      const rightLayer = rightNode?.layer_index ?? (rightEdge ? canvasEdgeLayer(board, rightEdge) : 0)
      if (leftLayer !== rightLayer) return leftLayer - rightLayer
      const bpmnOrder = bpmnCanvasPaintOrder(board, leftId, rightId)
      if (bpmnOrder) return bpmnOrder
      const orgChartOrder = orgChartReportingPaintOrder(board, leftId, rightId)
      if (orgChartOrder) return orgChartOrder
      if (Boolean(leftEdge) !== Boolean(rightEdge)) {
        const hierarchyEdge = isHierarchyEdge(leftEdge || rightEdge)
        const node = leftNode || rightNode
        const edge = leftEdge || rightEdge
        if (hierarchyEdge && node && edge) {
          const edgeIsLeft = Boolean(leftEdge)
          if (edge.source_node_id === node.id) return edgeIsLeft ? 1 : -1
          if (edge.target_node_id === node.id) return edgeIsLeft ? -1 : 1
        }
        return edgeNodePaintOrder(node!, Boolean(leftEdge))
      }
      if (leftNode && rightNode) {
        const hierarchy = hierarchyOrderPair(board, leftNode, rightNode)
        if (hierarchy.ancestorOrder) return hierarchy.ancestorOrder
        const leftLift = hierarchy.leftBranch.lift || 0
        const rightLift = hierarchy.rightBranch.lift || 0
        if (leftLift !== rightLift) return leftLift - rightLift
        if (perspective) {
          const leftDepth = projector.depthAt(hierarchy.leftBranch.x + hierarchy.leftBranch.width / 2, hierarchy.leftBranch.y + hierarchy.leftBranch.height / 2, this.nodeSurfaceHeight(hierarchy.leftBranch))
          const rightDepth = projector.depthAt(hierarchy.rightBranch.x + hierarchy.rightBranch.width / 2, hierarchy.rightBranch.y + hierarchy.rightBranch.height / 2, this.nodeSurfaceHeight(hierarchy.rightBranch))
          if (Math.abs(leftDepth - rightDepth) > .01) return rightDepth - leftDepth
        }
        return (orderIndex.get(hierarchy.leftBranch.id) || 0) - (orderIndex.get(hierarchy.rightBranch.id) || 0)
      }
      const leftLift = leftNode?.lift || 0
      const rightLift = rightNode?.lift || 0
      if (leftLift !== rightLift) return leftLift - rightLift
      return (orderIndex.get(leftId) || 0) - (orderIndex.get(rightId) || 0)
    })))
    this.objectHitPaintOrder = paintOrder
    this.nodeHitPaintOrder = paintOrder.filter((id) => Boolean(board.nodes[id]))
    this.nodeRenderModes = new Map<string, NodeRenderMode>()
    const selectedNodes = this.store.$selection.get().nodes
    const dbmlFocus = this.dbmlFocus
    const dbmlLayoutPreview = this.dbmlLayoutPreview
    const fold = this.refreshFoldPresentation()
    const dbmlPresentationPositions = dbmlFocus?.positions || dbmlLayoutPreview?.positions || (fold.positions.size ? fold.positions as ReadonlyMap<string, TransientNodeGeometry> : undefined)
    const focusedNode = (node: CanvasNode) => {
      const position = dbmlPresentationPositions?.get(node.id)
      if (!position) return node
      const focusGroup = dbmlFocus && node.parent_node_id ? board.nodes[node.parent_node_id] : undefined
      return {
        ...node,
        ...position,
        locked: true,
        ...(focusGroup?.node_type === 'dbmlTableGroup' && focusGroup.label.text
          ? { label: { ...node.label, text: `${node.label.text || node.payload.dbmlQualifiedName || 'Table'} · ${focusGroup.label.text}` } }
          : {}),
      }
    }
    const retainedLiveNodeIds = this.isActiveLiveObjectGesture(this.drag)
      ? new Set(this.drag.nodeMoveSession?.liveNodeIds || [])
      : null
    let recordedNodeCenterCount = 0
    for (const node of Object.values(board.nodes)) {
      if (dbmlFocus && (node.id === dbmlFocus.databaseId || (node.node_type === 'dbmlTableGroup' && dbmlDatabaseForNode(board, node)?.id === dbmlFocus.databaseId))) continue
      if (node.hidden || this.collapsedDbmlGroupForNode(node) || this.foldHidden(node) || isCanvasLayerHidden(board, node.layer_index)) continue
      const presentationNode = focusedNode(node)
      const transientPosition = this.isActiveLiveObjectGesture(this.drag)
        ? this.drag.nodeMovePlan?.positions.get(node.id)
        : dbmlPresentationPositions?.get(node.id)
      let mode: NodeRenderMode
      if (retainedLiveNodeIds?.has(node.id)) {
        // Once a gesture chooses the live path, every moving Pixi node bypasses
        // culling. Structural BPMN descendants keep the representation chosen
        // at activation so a large held process does not expand every proxy.
        mode = this.drag?.nodeDragRenderModes?.get(node.id) || 'detail'
        if (mode === 'proxy') this.sceneBudgetUsage.proxyNodes += 1
        else this.sceneBudgetUsage.detailedNodes += 1
      } else mode = allocateNodeRenderMode(
        projectedNodeEnvelope(transientPosition || presentationNode, this.dbmlRenderSize(presentationNode), this.nodeSurfaceHeight(presentationNode), projector),
        this.app.screen,
        this.sceneBudgetUsage,
        selectedNodes.has(node.id) || this.expandedDbmlTableIds.has(node.id) || isCanvasBadge(node),
        node.node_type === 'dbmlTable'
          ? {
              minimumDetailPx: dbmlViewType(dbmlDatabaseForNode(board, node)?.style.dbmlViewType) === 'conceptual' ? 36 : 96,
              maximumDetailedNodes: initialViewportPaint ? 48 : 140,
              overscanPx: initialViewportPaint ? 96 : undefined,
            }
          : initialViewportPaint ? { maximumDetailedNodes: 48, overscanPx: 96 } : undefined,
      )
      this.nodeRenderModes.set(node.id, mode)
      if (mode === 'culled') this.sceneMetrics.culledNodes += 1
      else {
        this.sceneMetrics.visibleNodes += 1
        if (recordedNodeCenterCount < 64) {
          const size = nodeVisualSize(presentationNode, this.snapshot, this.store.doc.board)
          const point = projector.project(presentationNode.x + size.width / 2, presentationNode.y + size.height / 2, this.nodeSurfaceHeight(presentationNode))
          if (point.visible) {
            this.canvasNodeCenters[node.id] = { x: point.x, y: point.y }
            recordedNodeCenterCount += 1
          }
        }
      }
    }
    const transientPositions = this.isActiveLiveObjectGesture(this.drag)
      ? this.drag.nodeMovePlan?.positions
      : dbmlPresentationPositions
    for (const id of paintOrder) {
      const edge = board.edges[id]
      const focusedDbmlEdge = Boolean(dbmlFocus && edge?.style.dbmlRelationship === true
        && edge.source_node_id && dbmlFocus.tableIds.has(edge.source_node_id)
        && edge.target_node_id && dbmlFocus.tableIds.has(edge.target_node_id))
      const unrelatedCanvasEdge = Boolean(dbmlFocus && edge?.style.dbmlRelationship !== true)
      if (edge && (!dbmlFocus || focusedDbmlEdge || unrelatedCanvasEdge)
        && !isCanvasEdgeHidden(board, edge) && !this.edgeHiddenByDbmlPresentation(edge)
        && !(edge.source_node_id && fold.hidden.has(edge.source_node_id)) && !(edge.target_node_id && fold.hidden.has(edge.target_node_id))) {
        if (!initialViewportPaint || this.sceneMetrics.visibleEdges < 96) this.drawEdge(edge, transientPositions, initialViewportPaint ? 96 : undefined)
        else this.sceneMetrics.culledEdges += 1
        if (unrelatedCanvasEdge) {
          const display = this.liveEdgeDisplays.get(edge.id)
          display?.parts.forEach((part) => { part.alpha *= .12; part.eventMode = 'none' })
        }
      }
      const node = board.nodes[id]
      const mode = node ? this.nodeRenderModes.get(node.id) : undefined
      if (node && mode && mode !== 'culled') {
        this.drawNode(focusedNode(node), mode)
        if (dbmlFocus && !dbmlFocus.tableIds.has(node.id)) {
          const display = this.liveNodeDisplays.get(node.id)
          display?.parts.forEach((part) => { part.alpha *= .16; part.eventMode = 'none' })
        }
      }
    }
    this.placeEdgeLabels()
    // Expanded notes are temporary inspection surfaces. Paint them above the
    // rest of the schema so nearby tables cannot cover their action button.
    for (const id of this.expandedDbmlTableIds) {
      const display = this.liveNodeDisplays.get(id)
      if (board.nodes[id]?.node_type !== 'dbmlTable' || !display) continue
      for (const part of display.parts) if (part.parent === this.content) this.content.addChild(part)
    }
    this.drawSelectedDependencies()
    this.drawCanvasNodeDropCandidate()
    this.drawBpmnStickyLaneHeaders()
    // Step labels avoid the lane headers drawn just above.
    for (const refreshStickyLabel of this.bpmnGroupStickyLabelUpdaters.values()) refreshStickyLabel()
    if (!this.pinnedBpmnLaneTooltipId && this.bpmnLaneTooltipPointer) {
      this.updateBpmnLaneTooltipHover(this.bpmnLaneTooltipPointer.point, this.bpmnLaneTooltipPointer.pointerType)
    }
    if (activePreview && !activePreview.destroyed) this.overlay.addChild(activePreview)
    this.writeProjectedCenterData()
    this.app.canvas.dataset.fullRenderCount = String(this.fullRenderCount)
    this.app.canvas.dataset.animatedEdgeCount = String(this.animatedEdgeFlows.length)
    this.app.canvas.dataset.animatedParticleCount = String(this.sceneBudgetUsage.animatedParticles)
    this.app.canvas.dataset.sceneTotalNodeCount = String(this.sceneMetrics.totalNodes)
    this.app.canvas.dataset.sceneVisibleNodeCount = String(this.sceneMetrics.visibleNodes)
    this.app.canvas.dataset.sceneCulledNodeCount = String(this.sceneMetrics.culledNodes)
    this.app.canvas.dataset.sceneDetailedNodeCount = String(this.sceneBudgetUsage.detailedNodes)
    this.app.canvas.dataset.sceneProxyNodeCount = String(this.sceneBudgetUsage.proxyNodes)
    this.app.canvas.dataset.sceneProxyLabelCount = String(this.sceneBudgetUsage.proxyLabels)
    this.app.canvas.dataset.sceneTotalEdgeCount = String(this.sceneMetrics.totalEdges)
    this.app.canvas.dataset.sceneVisibleEdgeCount = String(this.sceneMetrics.visibleEdges)
    this.app.canvas.dataset.sceneCulledEdgeCount = String(this.sceneMetrics.culledEdges)
    this.app.canvas.dataset.sceneRenderedTimelineTaskCount = String(this.sceneMetrics.renderedTimelineTasks)
    this.app.canvas.dataset.sceneViewportCulledTimelineTaskCount = String(this.sceneMetrics.viewportCulledTimelineTasks)
    const sceneBuildMs = performance.now() - buildStartedAt
    this.app.canvas.dataset.sceneBuildMs = sceneBuildMs.toFixed(2)
    this.app.canvas.dataset.sceneQuality = initialViewportPaint ? 'bounded' : 'full'
    if (this.firstSceneBuildMs === null) {
      this.firstSceneBuildMs = sceneBuildMs
      this.app.canvas.dataset.firstSceneBuildMs = sceneBuildMs.toFixed(2)
      this.app.canvas.dataset.firstSceneQuality = 'bounded'
    }
    this.app.canvas.dataset.sceneBudget = JSON.stringify(CANVAS_SCENE_BUDGET)
    this.app.canvas.dataset.dragPreviewFrameCount = String(this.dragPreviewFrameCount)
    this.app.canvas.dataset.dragCommitCount = String(this.dragCommitCount)
    this.app.canvas.dataset.loadedImageTextureCount = String(this.imageTextures.size)
    this.app.canvas.dataset.projectiveSurfaceCount = String(this.projectiveTextures.size)
    this.app.canvas.dataset.projectedGenericCount = String(this.projectedComponentCounts.generic)
    this.app.canvas.dataset.projectedBpmnCount = String(this.projectedComponentCounts.bpmn)
    this.app.canvas.dataset.projectedDbmlCount = String(this.projectedComponentCounts.dbml)
    this.app.canvas.dataset.projectedTimelineCount = String(this.projectedComponentCounts.timeline)
    this.app.canvas.dataset.trackedImageTextureBytes = String([...this.imageTextures.values()].reduce(
      (total, texture) => total + texture.source.pixelWidth * texture.source.pixelHeight * 4,
      0,
    ))
    this.app.canvas.dataset.loadedImageTextureSources = JSON.stringify([...this.imageTextures.keys()].filter((src) => src.length < 512))
  }

  private setCanvasNodeDropIntent(intent: CanvasNodeDropIntent | null, schedule = true) {
    if (intent?.kind === this.canvasNodeDropIntent?.kind
      && intent?.sourceId === this.canvasNodeDropIntent?.sourceId
      && intent?.targetId === this.canvasNodeDropIntent?.targetId
      && (intent?.sourceIds || []).join('|') === (this.canvasNodeDropIntent?.sourceIds || []).join('|')) return
    this.canvasNodeDropIntent = intent
    if (!schedule) return
    if (this.drag?.kind === 'node' && this.drag.mode === 'move') this.requestPresent()
    else this.requestRender()
  }

  private drawCanvasNodeDropCandidate() {
    if (this.drag?.kind === 'node' && this.drag.mode === 'move') return
    const target = this.canvasNodeDropIntent ? this.store.doc.board.nodes[this.canvasNodeDropIntent.targetId] : null
    if (!target) return
    const size = nodeVisualSize(target, this.snapshot, this.store.doc.board)
    const glow = new Graphics()
    const traced = this.traceProjectedRect(
      glow,
      target.x,
      target.y,
      target.x + size.width,
      target.y + size.height,
      this.nodeHeight(target),
    )
    if (!traced) return
    glow.fill({ color: this.theme.accent, alpha: .1 })
    glow.stroke({ color: this.theme.accent, width: 8, alpha: .2 })
    this.traceProjectedRect(glow, target.x, target.y, target.x + size.width, target.y + size.height, this.nodeHeight(target))
    glow.stroke({ color: this.theme.accent, width: 3, alpha: .98 })
    glow.eventMode = 'none'
    this.overlay.addChild(glow)
    const badgeLabel = new Text({
      text: this.canvasNodeDropIntent?.kind === 'timeline-task'
        ? 'Create activity'
        : this.canvasNodeDropIntent?.kind === 'dbml-table-group'
          ? target.node_type === 'dbmlTableGroup' ? `Move to ${target.label.text || 'table group'}` : 'Remove from table group'
          : this.canvasNodeDropIntent?.kind === 'attachment'
            ? this.canvasNodeDropIntent.sourceIds?.length
              ? `Attach ${this.canvasNodeDropIntent.sourceIds.length} objects or keep separate`
              : 'Attach or keep independent'
            : 'Visual group',
      style: { fill: 0xf8fafc, fontFamily: 'Archivo, system-ui, sans-serif', fontSize: 11, fontWeight: '700' },
    })
    const badge = new Container()
    const projected = this.projector().project(target.x, target.y, this.nodeHeight(target))
    badge.position.set(projected.x + 8, projected.y + 8)
    badge.addChild(
      new Graphics().roundRect(-6, -4, badgeLabel.width + 12, badgeLabel.height + 8, 6)
        .fill({ color: this.theme.primary, alpha: .95 })
        .stroke({ color: 0xffffff, width: 1, alpha: .35 }),
      badgeLabel,
    )
    badge.eventMode = 'none'
    this.overlay.addChild(badge)
  }

  private discardLiveDragParts() {
    const discarded = Boolean(this.activeLiveNodeDisplays.length || this.activeLiveEdgeDisplays.length)
    for (const edge of this.activeLiveEdgeDisplays) {
      if (!edge.flow) continue
      edge.flow.paused = false
      edge.flow.container.visible = true
    }
    for (const display of this.activeLiveNodeDisplays) {
      for (const part of display.overlayParts || []) {
        part.parent?.removeChild(part)
        if (!part.destroyed) part.destroy({ children: true })
      }
      if (display.overlayParts?.length) {
        this.bpmnStickyLaneHeaderUpdaters.delete(display.nodeId)
        this.bpmnStickyLaneHeaderBounds.delete(display.nodeId)
      }
    }
    this.liveNodeDragLayer.removeChildren().forEach((child) => child.destroy({ children: true }))
    this.liveEdgeDragLayer.removeChildren().forEach((child) => child.destroy({ children: true }))
    this.liveEdgeHighlightDragLayer.removeChildren().forEach((child) => child.destroy({ children: true }))
    this.liveEdgeLabelDragLayer.removeChildren().forEach((child) => child.destroy({ children: true }))
    this.activeLiveNodeDisplays = []
    this.activeLiveEdgeDisplays = []
    return discarded
  }

  private liveNodeDisplayParts(display: LiveNodeDisplayRecord) {
    return [...display.parts, ...(display.overlayParts || [])]
  }

  private preservesBpmnDescendantLod(drag: DragState) {
    if (drag.kind === 'bpmn-lane' || drag.kind === 'bpmn-pool') return true
    return (drag.nodeStarts || []).some((start) => {
      const node = this.store.doc.board.nodes[start.id]
      return node?.node_type === 'bpmnContainer' || node?.node_type === 'bpmnPool'
    })
  }

  private selectedNodeMoveRootIds(drag: DragState) {
    const selectedIds = new Set(drag.nodeStarts?.map((start) => start.id) || [])
    return new Set([...selectedIds].filter((id) => {
      const seen = new Set<string>()
      let parentId = this.store.doc.board.nodes[id]?.parent_node_id
      while (parentId && !seen.has(parentId)) {
        if (selectedIds.has(parentId)) return false
        seen.add(parentId)
        parentId = this.store.doc.board.nodes[parentId]?.parent_node_id || null
      }
      return true
    }))
  }

  private reacquireDetailedLiveNodeDisplay(display: LiveNodeDisplayRecord) {
    const selected = this.store.$selection.get().nodes.has(display.nodeId)
    const renderedInDetail = this.nodeRenderModes.get(display.nodeId) === 'detail'
    if (renderedInDetail && (display.selectedAtRender || !selected)) return display
    const node = this.store.doc.board.nodes[display.nodeId]
    if (!node) return null
    const retainedLaneOverlay = node.node_type === 'bpmnLane'
      ? (display.overlayParts || []).filter((part) => !part.destroyed && part.parent)
      : []
    const retainedLaneHeaderUpdater = node.node_type === 'bpmnLane'
      ? this.bpmnStickyLaneHeaderUpdaters.get(node.id)
      : undefined
    // Selection changes are deliberately deferred while a native gesture is
    // held. Redraw only moving proxies and newly selected nodes as detail so a
    // live group uses its real visuals without an O(board) scene rebuild.
    for (const part of display.parts) {
      part.parent?.removeChild(part)
      if (!part.destroyed) part.destroy({ children: true })
    }
    if (!retainedLaneOverlay.length) {
      for (const part of display.overlayParts || []) {
        part.parent?.removeChild(part)
        if (!part.destroyed) part.destroy({ children: true })
      }
      this.bpmnStickyLaneHeaderBounds.delete(node.id)
      this.bpmnStickyLaneHeaderUpdaters.delete(node.id)
    }
    this.liveNodeDisplays.delete(node.id)
    this.drawNode(node, 'detail')
    this.nodeRenderModes.set(node.id, 'detail')
    const reacquired = this.liveNodeDisplays.get(node.id) || null
    if (reacquired && retainedLaneOverlay.length && retainedLaneHeaderUpdater) {
      const updateSurfaceAt = reacquired.updateAt
      reacquired.baseUpdateAt = updateSurfaceAt
      reacquired.overlayParts = retainedLaneOverlay
      reacquired.updateAt = (x, y, width, height) => {
        updateSurfaceAt(x, y, width, height)
        retainedLaneHeaderUpdater(x, y, width, height)
      }
    }
    return reacquired
  }

  /** The in-progress rebuild restores canonical visuals; no extra frame needed. */
  private cancelInvalidNodeDragDuringRebuild() {
    const invalidDrag = this.drag
    this.drag = null
    this.edgeStart = null
    this.nodeDragPreview.clear()
    this.app.canvas.dataset.dragPreviewNodeCount = '0'
    this.app.canvas.dataset.dragPreviewEdgeCount = '0'
    this.clearNodeDragDiagnostics()
    this.clearBpmnLaneDropTarget()
    if (invalidDrag?.kind === 'bpmn-lane' || invalidDrag?.kind === 'bpmn-pool') this.store.$status.set('')
    this.setCanvasNodeDropIntent(null, false)
    this.deferredSelectionRender = false
  }

  private orderedLiveNodeDisplays(
    displays: LiveNodeDisplayRecord[],
    positions?: ReadonlyMap<string, { x: number; y: number }>,
    orderIndex: ReadonlyMap<string, number> = new Map(),
  ) {
    const board = this.store.doc.board
    const perspective = this.store.$camera.get().pitch < Math.PI / 2 - .02
    const projector = this.projector()
    return [...displays].sort((left, right) => {
      const leftNode = board.nodes[left.nodeId]
      const rightNode = board.nodes[right.nodeId]
      if (!leftNode || !rightNode) return (orderIndex.get(left.nodeId) || 0) - (orderIndex.get(right.nodeId) || 0)
      if (leftNode.layer_index !== rightNode.layer_index) return leftNode.layer_index - rightNode.layer_index
      const hierarchy = hierarchyOrderPair(board, leftNode, rightNode)
      if (hierarchy.ancestorOrder) return hierarchy.ancestorOrder
      if (hierarchy.leftBranch.lift !== hierarchy.rightBranch.lift) return hierarchy.leftBranch.lift - hierarchy.rightBranch.lift
      if (perspective) {
        const leftPosition = positions?.get(hierarchy.leftBranch.id) || hierarchy.leftBranch
        const rightPosition = positions?.get(hierarchy.rightBranch.id) || hierarchy.rightBranch
        const leftDepth = projector.depthAt(leftPosition.x + hierarchy.leftBranch.width / 2, leftPosition.y + hierarchy.leftBranch.height / 2, this.nodeSurfaceHeight(hierarchy.leftBranch))
        const rightDepth = projector.depthAt(rightPosition.x + hierarchy.rightBranch.width / 2, rightPosition.y + hierarchy.rightBranch.height / 2, this.nodeSurfaceHeight(hierarchy.rightBranch))
        if (Math.abs(leftDepth - rightDepth) > .01) return rightDepth - leftDepth
      }
      return (orderIndex.get(hierarchy.leftBranch.id) || 0) - (orderIndex.get(hierarchy.rightBranch.id) || 0)
    })
  }

  private collectLiveDragNodeDisplays(
    drag: DragState,
    positions?: ReadonlyMap<string, { x: number; y: number }>,
  ) {
    const displays: LiveNodeDisplayRecord[] = []
    const preserveDescendantLod = this.preservesBpmnDescendantLod(drag)
    const selectedRoots = this.selectedNodeMoveRootIds(drag)
    for (const nodeId of drag.nodeMoveSession?.liveNodeIds || []) {
      const originalDisplay = this.liveNodeDisplays.get(nodeId)
      const display = originalDisplay && (!preserveDescendantLod || selectedRoots.has(nodeId))
        ? this.reacquireDetailedLiveNodeDisplay(originalDisplay)
        : originalDisplay
      const parts = display ? this.liveNodeDisplayParts(display) : []
      if (!display || !display.parts.length || parts.some((part) => part.destroyed || !part.parent)) continue
      if (display !== originalDisplay) drag.nodeDragSelectionReacquired = true
      displays.push(display)
    }
    return this.orderedLiveNodeDisplays(displays, positions, drag.nodeDragOrderRanks)
  }

  private resolveNodeDragVisualMode(drag: DragState) {
    if (drag.nodeDragVisualModeResolved) return
    const session = drag.nodeMoveSession
    const candidateNodeCount = session?.movingNodeIds.size || 0
    const incidentEdgeCount = session?.incidentEdgeIds.length || 0
    const candidateDisplays = (session?.liveNodeIds || []).flatMap((nodeId) => {
      const display = this.liveNodeDisplays.get(nodeId)
      const parts = display ? this.liveNodeDisplayParts(display) : []
      return display && display.parts.length && parts.every((part) => !part.destroyed && part.parent) ? [display] : []
    })
    const preserveDescendantLod = this.preservesBpmnDescendantLod(drag)
    const selectedRoots = this.selectedNodeMoveRootIds(drag)
    const estimatedDetailPartCount = candidateDisplays.reduce((total, display) => total + (
      this.nodeRenderModes.get(display.nodeId) === 'detail' || (preserveDescendantLod && !selectedRoots.has(display.nodeId))
        ? this.liveNodeDisplayParts(display).length
        : Math.max(MAX_CURRENT_LIVE_DETAIL_PARTS_PER_NODE, this.liveNodeDisplayParts(display).length)
    ), 0)
    const reason = liveDragFallbackReason({
      eligibilityFailure: session?.liveEligibilityFailure || null,
      candidateNodeCount,
      requiredDisplayCount: session?.liveNodeIds.length || 0,
      availableNodeCount: candidateDisplays.length,
      displayPartCount: estimatedDetailPartCount,
      incidentEdgeCount,
    })
    drag.nodeDragVisualMode = reason === 'none' ? 'live-object' : 'outline'
    drag.nodeDragFallbackReason = reason
    drag.nodeDragVisualModeResolved = true
    if (reason === 'none') drag.nodeDragRenderModes = new Map((session?.liveNodeIds || []).map((nodeId) => [
      nodeId,
      selectedRoots.has(nodeId) ? 'detail' : this.nodeRenderModes.get(nodeId) || 'detail',
    ]))
  }

  private activateLiveDragParts(drag: DragState): Extract<LiveDragFallbackReason, 'none' | 'missing-display' | 'part-budget'> {
    const nodeIds = drag.nodeMoveSession?.liveNodeIds || []
    if (!nodeIds.length) return 'missing-display'
    if (
      this.activeLiveNodeDisplays.length === nodeIds.length
      && nodeIds.every((id) => this.activeLiveNodeDisplays.some((display) => display.nodeId === id))
    ) return 'none'
    if (this.activeLiveNodeDisplays.length || this.activeLiveEdgeDisplays.length) this.discardLiveDragParts()
    const nodeDisplays = this.collectLiveDragNodeDisplays(drag, drag.nodeMovePlan?.positions)
    if (nodeDisplays.length !== nodeIds.length) return 'missing-display'
    const allNodeParts = nodeDisplays.flatMap((display) => this.liveNodeDisplayParts(display))
    if (allNodeParts.length > CANVAS_LIVE_DRAG_BUDGET.maximumDisplayParts) return 'part-budget'
    if (allNodeParts.some((part) => part.destroyed || !part.parent)) return 'missing-display'
    for (const display of nodeDisplays) {
      for (const part of display.parts) this.liveNodeDragLayer.reparentChild(part)
    }
    const edgeDisplays: LiveEdgeDisplayRecord[] = []
    for (const edgeId of drag.nodeMoveSession?.incidentEdgeIds || []) {
      const edgeDisplay = this.liveEdgeDisplays.get(edgeId)
      if (!edgeDisplay || edgeDisplay.parts.some((part) => part.destroyed || !part.parent)) continue
      const edge = this.store.doc.board.edges[edgeId]
      const connected = edge && this.edgeSelectionPaint(edge).connected
      for (const part of edgeDisplay.parts) {
        const layer = part === edgeDisplay.labelDisplay ? this.liveEdgeLabelDragLayer
          : connected && part === edgeDisplay.graphic ? this.liveEdgeHighlightDragLayer : this.liveEdgeDragLayer
        layer.reparentChild(part)
      }
      if (edgeDisplay.flow) {
        drag.nodeDragPausedFlowPhases ||= new Map()
        const retainedPhase = drag.nodeDragPausedFlowPhases.get(edgeId)
        if (retainedPhase) {
          edgeDisplay.flow.distance = retainedPhase.distance
          edgeDisplay.flow.elapsedMs = retainedPhase.elapsedMs
          this.positionAnimatedEdgeFlow(edgeDisplay.flow)
        } else {
          drag.nodeDragPausedFlowPhases.set(edgeId, {
            distance: edgeDisplay.flow.distance,
            elapsedMs: edgeDisplay.flow.elapsedMs,
          })
        }
        edgeDisplay.flow.paused = true
        edgeDisplay.flow.container.visible = false
      }
      edgeDisplays.push(edgeDisplay)
    }
    this.activeLiveNodeDisplays = nodeDisplays
    this.activeLiveEdgeDisplays = edgeDisplays
    return 'none'
  }

  private clearNodeDragDiagnostics() {
    this.app.canvas.dataset.nodeDragMode = 'none'
    delete this.app.canvas.dataset.nodeDragNodeId
    delete this.app.canvas.dataset.nodeDragCanonicalPosition
    delete this.app.canvas.dataset.nodeDragTransientWorldBounds
    delete this.app.canvas.dataset.nodeDragTransientScreenBounds
    this.app.canvas.dataset.nodeDragLiveNodeCount = '0'
    this.app.canvas.dataset.nodeDragLivePartCount = '0'
    this.app.canvas.dataset.nodeDragLiveNodePositions = '[]'
    this.app.canvas.dataset.nodeDragLiveNodeScreenBounds = '[]'
    this.app.canvas.dataset.nodeDragFallbackReason = 'none'
    this.app.canvas.dataset.nodeDragBudget = JSON.stringify(CANVAS_LIVE_DRAG_BUDGET)
    this.app.canvas.dataset.nodeDragIncidentEdgeCount = '0'
    this.app.canvas.dataset.nodeDragPausedParticleCount = '0'
    this.app.canvas.dataset.nodeDragSelectionReacquired = 'false'
    this.app.canvas.dataset.nodeDragIncidentEdgeRoutes = '[]'
    this.app.canvas.dataset.nodeDragParticleSamples = '[]'
  }

  private livePartScreenBounds(parts: Container[]) {
    const bounds = parts
      .filter((part) => !part.destroyed && part.visible)
      .map((part) => part.getBounds())
      .filter((item) => Number.isFinite(item.minX) && Number.isFinite(item.minY) && Number.isFinite(item.maxX) && Number.isFinite(item.maxY))
    if (!bounds.length) return null
    const x = Math.min(...bounds.map((item) => item.minX))
    const y = Math.min(...bounds.map((item) => item.minY))
    const right = Math.max(...bounds.map((item) => item.maxX))
    const bottom = Math.max(...bounds.map((item) => item.maxY))
    return { x, y, width: right - x, height: bottom - y }
  }

  private writeNodeDragEdgeDiagnostics() {
    if (!this.isLiveNodeGesture(this.drag) || this.drag.nodeDragVisualMode !== 'live-object') {
      this.app.canvas.dataset.nodeDragIncidentEdgeRoutes = '[]'
      this.app.canvas.dataset.nodeDragParticleSamples = '[]'
      return
    }
    const compact = (value: number) => Math.round(value * 100) / 100
    const compactRoute = (points: readonly EdgePoint[]) => {
      if (points.length <= MAX_DRAG_ROUTE_POINTS) return points.map((point) => ({ x: compact(point.x), y: compact(point.y) }))
      return Array.from({ length: MAX_DRAG_ROUTE_POINTS }, (_, index) => {
        const point = points[Math.round(index * (points.length - 1) / (MAX_DRAG_ROUTE_POINTS - 1))]
        return { x: compact(point.x), y: compact(point.y) }
      })
    }
    const routes = this.activeLiveEdgeDisplays.slice(0, MAX_DRAG_EDGE_DIAGNOSTICS).flatMap((edge) => {
      const points = edge.screenRoute
      if (points.length < 2) return []
      const left = Math.min(...points.map((point) => point.x))
      const top = Math.min(...points.map((point) => point.y))
      const right = Math.max(...points.map((point) => point.x))
      const bottom = Math.max(...points.map((point) => point.y))
      return [{
        id: edge.edgeId,
        points: compactRoute(points),
        bounds: { x: compact(left), y: compact(top), width: compact(right - left), height: compact(bottom - top) },
        dashed: edge.dashed,
        directed: edge.directed,
        label: edge.label,
      }]
    })

    const sampledFlowIds = new Set<string>()
    const sampledFlows: AnimatedEdgeFlow[] = []
    const addFlow = (flow: AnimatedEdgeFlow | undefined) => {
      if (!flow || sampledFlows.length >= MAX_DRAG_EDGE_DIAGNOSTICS || sampledFlowIds.has(flow.edgeId)) return
      sampledFlowIds.add(flow.edgeId)
      sampledFlows.push(flow)
    }
    for (const edge of this.activeLiveEdgeDisplays) {
      addFlow(edge.flow)
      if (sampledFlows.length >= MAX_DRAG_EDGE_DIAGNOSTICS) break
    }
    for (const flow of this.animatedEdgeFlows) {
      addFlow(flow)
      if (sampledFlows.length >= MAX_DRAG_EDGE_DIAGNOSTICS) break
    }
    const particleSamples = sampledFlows.map((flow) => {
      const cycleDurationMs = flow.pulseSweepDurationMs + FLOW_ANIMATION_PULSE_GAP_MS
      const phase = flow.style === 'pulse'
        ? (flow.elapsedMs % cycleDurationMs) / cycleDurationMs
        : ((flow.distance % flow.length) + flow.length) % flow.length / flow.length
      const localPositions: EdgePoint[] = []
      if (flow.style === 'pulse') {
        const cycleTimeMs = flow.elapsedMs % cycleDurationMs
        if (cycleTimeMs < flow.pulseSweepDurationMs) {
          const headDistance = flow.length * cycleTimeMs / flow.pulseSweepDurationMs
          localPositions.push(
            sampleEdgePath(flow.points, Math.max(0, headDistance - 38)),
            sampleEdgePath(flow.points, headDistance),
          )
        }
      } else {
        for (let index = 0; index < Math.min(MAX_DRAG_PARTICLE_POSITIONS, flow.particles.length); index += 1) {
          localPositions.push(sampleEdgePath(flow.points, (index * flow.spacing + flow.distance) % flow.length))
        }
      }
      return {
        id: flow.edgeId,
        paused: flow.paused,
        phase: Math.round(phase * 10_000) / 10_000,
        positions: localPositions.map((point) => {
          const screen = flow.container.toGlobal(point)
          return { x: compact(screen.x), y: compact(screen.y) }
        }),
      }
    })
    this.app.canvas.dataset.nodeDragIncidentEdgeRoutes = JSON.stringify(routes)
    this.app.canvas.dataset.nodeDragParticleSamples = JSON.stringify(particleSamples)
  }

  private writeNodeDragDiagnostics(drag: DragState, plan: NodeMovePlan) {
    const nodeId = drag.id || drag.nodeMoveSession?.liveNodeIds[0]
    const node = nodeId ? this.store.doc.board.nodes[nodeId] : undefined
    if (!node) return this.clearNodeDragDiagnostics()
    const position = plan.positions.get(node.id) || { x: node.x, y: node.y }
    const canonicalSize = nodeVisualSize(node, this.snapshot, this.store.doc.board)
    const lanePatch = drag.kind === 'bpmn-lane'
      ? (drag.bpmnLanePlacementPlan || drag.bpmnLaneReorderPlan)?.patches.get(node.id)
      : drag.kind === 'bpmn-pool'
        ? drag.bpmnPoolReorderPlan?.patches.get(node.id)
        : undefined
    const size = {
      width: lanePatch?.width ?? canonicalSize.width,
      height: lanePatch?.height ?? canonicalSize.height,
    }
    const envelope = projectedNodeEnvelope(position, size, this.nodeSurfaceHeight(node), this.projector())
    const primaryDisplay = this.activeLiveNodeDisplays.find((display) => display.nodeId === node.id)
      || this.activeLiveNodeDisplays[0]
    const livePartCount = this.activeLiveNodeDisplays.reduce((total, display) => total + this.liveNodeDisplayParts(display).length, 0)
    const liveNodePositions = this.activeLiveNodeDisplays.slice(0, MAX_DRAG_NODE_DIAGNOSTICS).flatMap((display) => {
      const canonical = this.store.doc.board.nodes[display.nodeId]
      const transient = plan.positions.get(display.nodeId) || canonical
      return transient ? [{ id: display.nodeId, x: transient.x, y: transient.y }] : []
    })
    const liveNodeScreenBounds = this.activeLiveNodeDisplays.length <= MAX_DRAG_NODE_DIAGNOSTICS
      ? this.activeLiveNodeDisplays.flatMap((display) => {
          const bounds = this.livePartScreenBounds(this.liveNodeDisplayParts(display))
          return bounds ? [{ id: display.nodeId, bounds }] : []
        })
      : []
    // Bound diagnostics to the primary object. Walking every descendant's
    // display tree on every frame would turn a test signal into drag work.
    const actualBounds = drag.nodeDragVisualMode === 'live-object' && primaryDisplay
      ? liveNodeScreenBounds.find((display) => display.id === primaryDisplay.nodeId)?.bounds
        || this.livePartScreenBounds(this.liveNodeDisplayParts(primaryDisplay))
      : null
    this.app.canvas.dataset.nodeDragMode = drag.nodeDragVisualMode || 'outline'
    this.app.canvas.dataset.nodeDragNodeId = node.id
    this.app.canvas.dataset.nodeDragCanonicalPosition = JSON.stringify({ x: node.x, y: node.y })
    this.app.canvas.dataset.nodeDragTransientWorldBounds = JSON.stringify({ x: position.x, y: position.y, width: size.width, height: size.height })
    this.app.canvas.dataset.nodeDragTransientScreenBounds = JSON.stringify(actualBounds || (envelope ? {
      x: envelope.left,
      y: envelope.top,
      width: envelope.width,
      height: envelope.height,
    } : { x: 0, y: 0, width: 0, height: 0 }))
    this.app.canvas.dataset.nodeDragLiveNodeCount = String(this.activeLiveNodeDisplays.length)
    this.app.canvas.dataset.nodeDragLivePartCount = String(livePartCount)
    // Keep collection diagnostics bounded; the count above remains authoritative
    // for larger gestures and avoids traversing every display tree per frame.
    this.app.canvas.dataset.nodeDragLiveNodePositions = JSON.stringify(liveNodePositions)
    this.app.canvas.dataset.nodeDragLiveNodeScreenBounds = JSON.stringify(liveNodeScreenBounds)
    this.app.canvas.dataset.nodeDragFallbackReason = drag.nodeDragFallbackReason || 'none'
    this.app.canvas.dataset.nodeDragIncidentEdgeCount = String(drag.nodeMoveSession?.incidentEdgeIds.length || 0)
    this.app.canvas.dataset.nodeDragPausedParticleCount = String(this.activeLiveEdgeDisplays.reduce(
      (total, edge) => total + (edge.flow?.paused ? edge.flow.particles.length : 0),
      0,
    ))
    this.app.canvas.dataset.nodeDragSelectionReacquired = String(Boolean(drag.nodeDragSelectionReacquired))
  }

  private refreshNodeMovePreview() {
    const drag = this.drag
    if (drag?.kind !== 'node' || drag.mode !== 'move') return
    if (!this.validateNodeDragBaseline(drag)) {
      this.cancelDragForPinch()
      return
    }
    if (!drag.nodeMovePointer) {
      if (drag.nodeMovePlan) {
        this.drawNodeMovePreview(drag.nodeMovePlan, { drawNodes: drag.nodeDragVisualMode !== 'live-object' })
        this.writeNodeDragDiagnostics(drag, drag.nodeMovePlan)
      }
      return
    }
    if (!drag.nodeMoveActivated && drag.nodeMoveScreenOrigin) {
      const distance = Math.hypot(drag.nodeMovePointer.x - drag.nodeMoveScreenOrigin.x, drag.nodeMovePointer.y - drag.nodeMoveScreenOrigin.y)
      if (distance < 4) {
        drag.nodeMovePreviewDirty = false
        this.setCanvasNodeDropIntent(null, false)
        return
      }
      drag.nodeMoveActivated = true
    }
    const world = this.screenToWorld(
      drag.nodeMovePointer,
      drag.dragPlaneHeight ?? this.layerHeight(this.store.$activeLayer.get()),
    )
    const starts = drag.nodeStarts || (drag.id ? [{ id: drag.id, x: drag.startX, y: drag.startY }] : [])
    const { nodeMoveSession, nodeDropSession } = this.ensureNodeDragSessions(drag, starts.map((start) => start.id))
    const dx = world.x - drag.origin.x
    const dy = world.y - drag.origin.y
    const requestedMoves = starts.map((start) => ({
      id: start.id,
      x: start.x + dx,
      y: start.y + dy,
    }))
    const requestedPositions = new Map(requestedMoves.map((move) => [move.id, { x: move.x, y: move.y }]))
    const plan = nodeMoveSession.plan(requestedMoves)
    drag.nodeMovePlan = plan
    drag.nodeMovePreviewDirty = false
    const dropIntent = nodeDropSession.resolve(requestedPositions)
    const sourcePosition = dropIntent ? requestedPositions.get(dropIntent.anchorId || dropIntent.sourceId) : undefined
    this.setCanvasNodeDropIntent(dropIntent && sourcePosition ? { ...dropIntent, position: sourcePosition } : dropIntent, false)
    this.resolveNodeDragVisualMode(drag)
    if (
      drag.nodeDragVisualMode === 'live-object'
      && (plan.moves.length || this.activeLiveNodeDisplays.length)
    ) {
      const activationFailure = this.activateLiveDragParts(drag)
      if (activationFailure !== 'none') {
        if (drag.nodeDragLiveActivated) {
          this.cancelDragForPinch()
          return
        }
        // The first detailed reacquisition may legitimately fail at a clipped
        // viewport boundary even though a coarse proxy existed. Lock this
        // gesture to its conservative preview and rebuild canonical displays.
        drag.nodeDragVisualMode = 'outline'
        drag.nodeDragFallbackReason = activationFailure
        this.discardLiveDragParts()
        this.requestRender()
      } else drag.nodeDragLiveActivated = true
    }

    if (drag.nodeDragVisualMode === 'live-object' && this.activeLiveNodeDisplays.length) {
      if (this.activeLiveNodeDisplays.length > 1 && this.store.$camera.get().pitch < Math.PI / 2 - .02) {
        const orderedDisplays = this.orderedLiveNodeDisplays(
          this.activeLiveNodeDisplays,
          plan.positions,
          drag.nodeDragOrderRanks,
        )
        if (orderedDisplays.some((display, index) => display !== this.activeLiveNodeDisplays[index])) {
          this.activeLiveNodeDisplays = orderedDisplays
          for (const display of orderedDisplays) {
            for (const part of display.parts) {
              if (part.parent === this.liveNodeDragLayer) this.liveNodeDragLayer.addChild(part)
            }
          }
        }
      }
      for (const display of this.activeLiveNodeDisplays) {
        const canonical = this.store.doc.board.nodes[display.nodeId]
        const position = plan.positions.get(display.nodeId) || canonical
        if (position) display.updateAt(position.x, position.y)
      }
      this.writeBpmnStickyLaneHeaderData()
      const liveEdgeIds = new Set<string>()
      for (const edgeDisplay of this.activeLiveEdgeDisplays) {
        if (edgeDisplay.updateAt(plan.positions)) liveEdgeIds.add(edgeDisplay.edgeId)
      }
      const missingEdgeIds = nodeMoveSession.incidentEdgeIds.filter((edgeId) => !liveEdgeIds.has(edgeId))
      this.drawNodeMovePreview(plan, { drawNodes: false, edgeIds: missingEdgeIds })
    } else {
      this.drawNodeMovePreview(plan, { drawNodes: true, edgeIds: nodeMoveSession.incidentEdgeIds })
    }
    this.writeNodeDragDiagnostics(drag, plan)
  }

  private showTemporaryStatus(message: string, duration = 2_400) {
    if (this.temporaryStatusTimer) window.clearTimeout(this.temporaryStatusTimer)
    this.store.$status.set(message)
    this.temporaryStatusTimer = window.setTimeout(() => {
      this.temporaryStatusTimer = 0
      if (this.store.$status.get() === message) this.store.$status.set('')
    }, duration)
  }

  private refreshBpmnLaneReorderPreview() {
    const drag = this.drag
    if (drag?.kind !== 'bpmn-lane' || !drag.id || !drag.bpmnLaneReorderSession || !drag.nodeMoveSession) return
    if (!this.validateNodeDragBaseline(drag)) {
      this.cancelDragForPinch()
      return
    }
    const pointer = drag.nodeMovePointer
    if (!pointer) return
    const distance = Math.hypot(
      pointer.x - (drag.originGlobalX ?? pointer.x),
      pointer.y - (drag.originGlobalY ?? pointer.y),
    )
    if (!drag.nodeDragVisualModeResolved && distance < TIMELINE_DRAG_THRESHOLD_PX) return

    const board = this.store.doc.board
    const lane = board.nodes[drag.id]
    const currentParent = lane?.parent_node_id ? board.nodes[lane.parent_node_id] : null
    if (!lane || !currentParent) {
      this.cancelDragForPinch()
      return
    }
    const world = this.screenToWorld(pointer, drag.dragPlaneHeight ?? this.nodeSurfaceHeight(lane))
    const process = bpmnProcessForNode(board, lane)
    const targetParent = process ? [process, ...nodeDescendants(board, process.id).filter((candidate) => candidate.node_type === 'bpmnPool')]
      .filter((candidate) => world.x >= candidate.x && world.x <= candidate.x + candidate.width && world.y >= candidate.y && world.y <= candidate.y + candidate.height)
      .sort((left, right) => left.node_type === 'bpmnPool' && right.node_type !== 'bpmnPool' ? -1 : right.node_type === 'bpmnPool' && left.node_type !== 'bpmnPool' ? 1 : 0)[0] : null
    if (!targetParent) {
      drag.targetBpmnParentId = undefined
      drag.targetBpmnUsesStructuralPlacement = false
      drag.bpmnLaneReorderPlan = undefined
      drag.bpmnLanePlacementPlan = undefined
      drag.nodeMovePlan = { roots: [], moves: [], positions: new Map<string, { x: number; y: number }>() }
      this.clearBpmnLaneDropTarget()
      this.nodeDragPreview.clear()
      this.app.canvas.dataset.dragPreviewNodeCount = '0'
      this.app.canvas.dataset.dragPreviewEdgeCount = '0'
      this.store.$status.set('Move the lane over the process or a pool to place it')
      return
    }
    drag.targetBpmnParentId = targetParent.id
    const remaining = Object.values(board.nodes)
      .filter((candidate) => candidate.id !== lane.id && candidate.parent_node_id === targetParent.id && (candidate.node_type === 'bpmnLane' || (targetParent.node_type === 'bpmnContainer' && candidate.node_type === 'bpmnPool')))
      .sort((left, right) => left.y - right.y || left.sort_order - right.sort_order)
    const targetIndex = remaining.filter((candidate) => world.y > candidate.y + candidate.height / 2).length
    const sameParent = targetParent.id === currentParent.id
    const usesSimpleLaneOrder = sameParent && !remaining.some((candidate) => candidate.node_type === 'bpmnPool')
    drag.targetBpmnUsesStructuralPlacement = !usesSimpleLaneOrder
    const unchangedTarget = usesSimpleLaneOrder && targetIndex === drag.targetLaneIndex
    drag.targetLaneIndex = targetIndex
    const lanePlan = !usesSimpleLaneOrder ? null : unchangedTarget
      ? drag.bpmnLaneReorderPlan || null
      : drag.bpmnLaneReorderSession.plan(targetIndex)
    drag.bpmnLaneReorderPlan = lanePlan || undefined
    const placementPlan = usesSimpleLaneOrder ? null : calculateBpmnLanePlacement(board, [lane.id], targetParent.id, targetIndex)
    drag.bpmnLanePlacementPlan = placementPlan || undefined
    const effectivePlan = placementPlan || lanePlan
    const plan = unchangedTarget && drag.nodeMovePlan
      ? drag.nodeMovePlan
      : effectivePlan
      ? this.bpmnLanePlanAsNodeMovePlan(effectivePlan)
      : { roots: [], moves: [], positions: new Map<string, { x: number; y: number }>() }
    drag.nodeMovePlan = plan
    drag.nodeMovePreviewDirty = false
    this.drawBpmnLaneDropTarget(targetParent, remaining, targetIndex)
    this.store.$status.set(sameParent
      ? `Move ${lane.label.text || 'lane'} to position ${targetIndex + 1}`
      : `Move ${lane.label.text || 'lane'} into ${targetParent.label.text || 'BPMN process'} at position ${targetIndex + 1}`)

    if (placementPlan) {
      if (drag.nodeDragVisualMode === 'live-object') this.discardLiveDragParts()
      drag.nodeDragVisualMode = 'outline'
      drag.nodeDragVisualModeResolved = true
    } else if (effectivePlan) this.resolveNodeDragVisualMode(drag)
    if (
      effectivePlan
      && drag.nodeDragVisualMode === 'live-object'
      && (plan.moves.length || this.activeLiveNodeDisplays.length)
    ) {
      const activationFailure = this.activateLiveDragParts(drag)
      if (activationFailure !== 'none') {
        if (drag.nodeDragLiveActivated) {
          this.cancelDragForPinch()
          return
        }
        drag.nodeDragVisualMode = 'outline'
        drag.nodeDragFallbackReason = activationFailure
        this.discardLiveDragParts()
        this.requestRender()
      } else drag.nodeDragLiveActivated = true
    }

    if (drag.nodeDragVisualMode === 'live-object' && this.activeLiveNodeDisplays.length) {
      if (this.activeLiveNodeDisplays.length > 1 && this.store.$camera.get().pitch < Math.PI / 2 - .02) {
        const orderedDisplays = this.orderedLiveNodeDisplays(
          this.activeLiveNodeDisplays,
          plan.positions,
          drag.nodeDragOrderRanks,
        )
        if (orderedDisplays.some((display, index) => display !== this.activeLiveNodeDisplays[index])) {
          this.activeLiveNodeDisplays = orderedDisplays
          for (const display of orderedDisplays) {
            for (const part of display.parts) {
              if (part.parent === this.liveNodeDragLayer) this.liveNodeDragLayer.addChild(part)
            }
          }
        }
      }
      for (const display of this.activeLiveNodeDisplays) {
        const canonical = board.nodes[display.nodeId]
        if (!canonical) continue
        const position = plan.positions.get(display.nodeId) || canonical
        const patch = effectivePlan?.patches.get(display.nodeId)
        display.updateAt(position.x, position.y, patch?.width, patch?.height)
      }
      this.writeBpmnStickyLaneHeaderData()
      const liveEdgeIds = new Set<string>()
      for (const edgeDisplay of this.activeLiveEdgeDisplays) {
        if (edgeDisplay.updateAt(plan.positions)) liveEdgeIds.add(edgeDisplay.edgeId)
      }
      const missingEdgeIds = drag.nodeMoveSession.incidentEdgeIds.filter((edgeId) => !liveEdgeIds.has(edgeId))
      this.drawNodeMovePreview(plan, { drawNodes: false, edgeIds: missingEdgeIds })
    } else if (placementPlan) this.drawNodeMovePreview(plan, { drawNodes: true, edgeIds: placementPlan.incidentEdgeIds })
    else if (lanePlan) this.drawBpmnLaneOutlinePreview(lane, lanePlan)
    else {
      this.nodeDragPreview.clear()
      this.app.canvas.dataset.dragPreviewNodeCount = '0'
      this.app.canvas.dataset.dragPreviewEdgeCount = '0'
    }
    this.writeNodeDragDiagnostics(drag, plan)
  }

  private applyBpmnPoolPreviewPositions(drag: DragState) {
    if (drag.kind !== 'bpmn-pool' || !drag.bpmnPoolPreviewPositions || !drag.nodeMoveSession) return
    const positions = drag.bpmnPoolPreviewPositions
    if (drag.nodeDragVisualMode === 'live-object' && this.activeLiveNodeDisplays.length) {
      for (const display of this.activeLiveNodeDisplays) {
        const canonical = this.store.doc.board.nodes[display.nodeId]
        if (!canonical) continue
        const position = positions.get(display.nodeId) || canonical
        const patch = drag.bpmnPoolReorderPlan?.patches.get(display.nodeId)
        display.updateAt(position.x, position.y, patch?.width, patch?.height)
      }
      this.updatePrimaryPoolHeaderForPreview(drag)
      this.writeBpmnStickyLaneHeaderData()
      const liveEdgeIds = new Set<string>()
      for (const edgeDisplay of this.activeLiveEdgeDisplays) {
        if (edgeDisplay.updateAt(positions)) liveEdgeIds.add(edgeDisplay.edgeId)
      }
      const missingEdgeIds = drag.nodeMoveSession.incidentEdgeIds.filter((edgeId) => !liveEdgeIds.has(edgeId))
      const visualPlan: NodeMovePlan = {
        roots: [],
        positions,
        moves: [...positions].map(([id, position]) => ({ id, ...position, rootId: drag.id || id })),
      }
      this.drawNodeMovePreview(visualPlan, { drawNodes: false, edgeIds: missingEdgeIds })
      this.writeNodeDragDiagnostics(drag, visualPlan)
    } else if (drag.nodeMovePlan) {
      this.drawNodeMovePreview(drag.nodeMovePlan, { drawNodes: true, edgeIds: drag.nodeMoveSession.incidentEdgeIds })
      this.writeNodeDragDiagnostics(drag, drag.nodeMovePlan)
    }
  }

  private updatePrimaryPoolHeaderForPreview(drag: DragState) {
    if (drag.kind !== 'bpmn-pool' || !drag.bpmnPoolReorderSession || !drag.bpmnPoolPreviewPositions) return
    const process = this.store.doc.board.nodes[drag.bpmnPoolReorderSession.processId]
    const primaryLane = process ? directBpmnLanes(this.store.doc.board, process.id)[0] : null
    const previewLane = primaryLane ? drag.bpmnPoolPreviewPositions.get(primaryLane.id) : null
    const updateAt = process ? this.bpmnStickyLaneHeaderUpdaters.get(process.id) : null
    if (process && primaryLane && previewLane && updateAt) {
      updateAt(process.x, process.y + previewLane.y - primaryLane.y, process.width, process.height)
    }
  }

  private animateBpmnPoolReorderPreview(deltaMs: number) {
    const drag = this.drag
    if (drag?.kind !== 'bpmn-pool' || !drag.bpmnPoolPreviewPositions || !drag.bpmnPoolPreviewTargets) return false
    const movingIds = new Set(drag.bpmnPoolReorderSession?.movingNodeIds || [])
    const instant = this.prefersReducedMotion()
    const progress = instant ? 1 : Math.min(1, Math.max(0.08, deltaMs / 110))
    let animating = false
    for (const [id, target] of drag.bpmnPoolPreviewTargets) {
      const current = drag.bpmnPoolPreviewPositions.get(id) || target
      if (movingIds.has(id)) {
        drag.bpmnPoolPreviewPositions.set(id, target)
        continue
      }
      const x = current.x + (target.x - current.x) * progress
      const y = current.y + (target.y - current.y) * progress
      const settled = Math.abs(target.x - x) < .25 && Math.abs(target.y - y) < .25
      drag.bpmnPoolPreviewPositions.set(id, settled ? target : { x, y })
      if (!settled) animating = true
    }
    this.applyBpmnPoolPreviewPositions(drag)
    return animating
  }

  private refreshBpmnPoolReorderPreview() {
    const drag = this.drag
    if (drag?.kind !== 'bpmn-pool' || !drag.id || !drag.bpmnPoolReorderSession || !drag.nodeMoveSession) return
    if (!this.validateNodeDragBaseline(drag)) {
      this.cancelDragForPinch()
      return
    }
    const pointer = drag.nodeMovePointer
    if (!pointer) return
    const distance = Math.hypot(pointer.x - (drag.originGlobalX ?? pointer.x), pointer.y - (drag.originGlobalY ?? pointer.y))
    if (!drag.nodeDragVisualModeResolved && distance < TIMELINE_DRAG_THRESHOLD_PX) return
    const session = drag.bpmnPoolReorderSession
    const process = this.store.doc.board.nodes[session.processId]
    if (!process) return this.cancelDragForPinch()
    const world = this.screenToWorld(pointer, drag.dragPlaneHeight ?? this.nodeSurfaceHeight(process))
    const remaining = session.participants.filter((item) => item.id !== drag.id)
    const targetIndex = remaining.filter((item) => world.y > item.y + item.height / 2).length
    const changedTarget = targetIndex !== drag.targetPoolIndex
    drag.targetPoolIndex = targetIndex
    const reorderPlan = session.plan(targetIndex)
    drag.bpmnPoolReorderPlan = reorderPlan || undefined
    const targets = new Map<string, { x: number; y: number }>()
    for (const nodeId of session.affectedNodeIds) {
      const canonical = this.store.doc.board.nodes[nodeId]
      const planned = reorderPlan?.positions.get(nodeId)
      if (canonical) targets.set(nodeId, planned ? { x: planned.x, y: planned.y } : { x: canonical.x, y: canonical.y })
    }
    const deltaY = world.y - drag.origin.y
    for (const nodeId of session.movingNodeIds) {
      const canonical = this.store.doc.board.nodes[nodeId]
      if (canonical) targets.set(nodeId, { x: canonical.x, y: canonical.y + deltaY })
    }
    if (!drag.bpmnPoolPreviewPositions) {
      drag.bpmnPoolPreviewPositions = new Map([...targets].map(([id, _target]) => {
        const canonical = this.store.doc.board.nodes[id]
        return [id, canonical ? { x: canonical.x, y: canonical.y } : _target]
      }))
    }
    drag.bpmnPoolPreviewTargets = targets
    for (const nodeId of session.movingNodeIds) {
      const target = targets.get(nodeId)
      if (target) drag.bpmnPoolPreviewPositions.set(nodeId, target)
    }
    drag.nodeMovePlan = {
      roots: [],
      positions: targets,
      moves: [...targets].map(([id, position]) => ({ id, ...position, rootId: drag.id! })),
    }
    drag.nodeMovePreviewDirty = false
    this.drawBpmnPoolDropTarget(process, remaining, targetIndex)
    const participant = this.store.doc.board.nodes[drag.id]
    this.store.$status.set(`Move ${participant ? bpmnParticipantBoundaryLabel(participant) : 'pool'} to position ${targetIndex + 1}`)
    this.resolveNodeDragVisualMode(drag)
    if (drag.nodeDragVisualMode === 'live-object' && (drag.nodeMovePlan.moves.length || this.activeLiveNodeDisplays.length)) {
      const activationFailure = this.activateLiveDragParts(drag)
      if (activationFailure !== 'none') {
        drag.nodeDragVisualMode = 'outline'
        drag.nodeDragFallbackReason = activationFailure
        this.discardLiveDragParts()
        this.requestRender()
      } else drag.nodeDragLiveActivated = true
    }
    this.applyBpmnPoolPreviewPositions(drag)
    if (changedTarget) this.requestPresent()
  }

  private drawBpmnLaneOutlinePreview(lane: CanvasNode, plan: BpmnLaneReorderPlan) {
    this.nodeDragPreview.clear()
    const patch = plan.patches.get(lane.id)
    const position = plan.positions.get(lane.id)
    if (!patch || !position || !this.traceProjectedRect(
      this.nodeDragPreview,
      position.x,
      position.y,
      position.x + patch.width,
      position.y + patch.height,
      this.nodeSurfaceHeight(lane),
    )) {
      this.app.canvas.dataset.dragPreviewNodeCount = '0'
      this.app.canvas.dataset.dragPreviewEdgeCount = '0'
      return
    }
    this.nodeDragPreview.fill({ color: this.theme.selection, alpha: .14 })
      .stroke({ color: this.theme.selection, width: 2.5, alpha: .96 })
    this.nodeDragPreview.eventMode = 'none'
    this.app.canvas.dataset.dragPreviewNodeCount = '1'
    this.app.canvas.dataset.dragPreviewEdgeCount = '0'
  }

  private drawNodeMovePreview(
    plan: NodeMovePlan | null,
    options: { drawNodes?: boolean; edgeIds?: Iterable<string> } = {},
  ) {
    this.nodeDragPreview.clear()
    if (!plan?.moves.length) {
      this.app.canvas.dataset.dragPreviewNodeCount = '0'
      this.app.canvas.dataset.dragPreviewEdgeCount = '0'
      return
    }

    const board = this.store.doc.board
    const target = this.canvasNodeDropIntent ? board.nodes[this.canvasNodeDropIntent.targetId] : null
    if (target) {
      const size = nodeVisualSize(target, this.snapshot, this.store.doc.board)
      if (this.traceProjectedRect(this.nodeDragPreview, target.x, target.y, target.x + size.width, target.y + size.height, this.nodeSurfaceHeight(target))) {
        this.nodeDragPreview.fill({ color: this.theme.accent, alpha: .12 })
          .stroke({ color: this.theme.accent, width: 5, alpha: .9 })
      }
    }

    let previewNodeCount = 0
    if (options.drawNodes !== false) {
      for (const move of plan.moves) {
        const node = board.nodes[move.id]
        if (!node || node.hidden || isCanvasLayerHidden(board, node.layer_index)) continue
        const size = nodeVisualSize(node, this.snapshot, this.store.doc.board)
        if (!this.traceProjectedRect(this.nodeDragPreview, move.x, move.y, move.x + size.width, move.y + size.height, this.nodeSurfaceHeight(node))) continue
        this.nodeDragPreview.fill({ color: this.theme.selection, alpha: .14 })
          .stroke({ color: this.theme.selection, width: 2.5, alpha: .96 })
        previewNodeCount += 1
      }
    }

    let previewEdgeCount = 0
    const edgeIds = options.edgeIds ? [...options.edgeIds] : Object.keys(board.edges)
    for (const edgeId of edgeIds) {
      const edge = board.edges[edgeId]
      if (!edge) continue
      if (isCanvasEdgeHidden(board, edge) || this.edgeHiddenByDbmlPresentation(edge)) continue
      if ((!edge.source_node_id || !plan.positions.has(edge.source_node_id)) && (!edge.target_node_id || !plan.positions.has(edge.target_node_id))) continue
      const from = this.endpoint(edge, true, plan.positions)
      const to = this.endpoint(edge, false, plan.positions)
      const waypoints = edgeWaypointsForNodePositions(board, edge, plan.positions)
      const routeEdge = waypoints === edge.waypoints ? edge : { ...edge, waypoints }
      const route = this.projectedEdgePoints(edgePathPoints(routeEdge, from, to), this.endpointHeight(edge, true), this.endpointHeight(edge, false))
      if (route.length < 2) continue
      this.drawEdgeStroke(this.nodeDragPreview, route, edge, .87)
      previewEdgeCount += 1
    }
    this.nodeDragPreview.eventMode = 'none'
    this.app.canvas.dataset.dragPreviewNodeCount = String(previewNodeCount)
    this.app.canvas.dataset.dragPreviewEdgeCount = String(previewEdgeCount)
  }

  private drawGrid() {
    this.grid.clear()
    const bounds = this.boardBounds()
    const projector = this.projector()
    const polygon = this.clippedBoardPolygon(bounds)
    if (this.traceScreenPolygon(this.grid, polygon)) {
      this.grid.fill({ color: this.theme.timelineBackground, alpha: 1 })
    }

    const xStep = this.adaptiveGridStep(bounds, 20, 'x')
    const yStep = this.adaptiveGridStep(bounds, 20, 'y')
    const isMajor = (value: number) => Math.abs(value / 100 - Math.round(value / 100)) < 1e-6
    const minorSegments: Array<[{ x: number; y: number }, { x: number; y: number }]> = []
    const majorSegments: Array<[{ x: number; y: number }, { x: number; y: number }]> = []
    for (let x = Math.ceil(bounds.minX / xStep) * xStep; x <= bounds.maxX; x += xStep) {
      const segment = projector.projectSegment(x, bounds.minY, x, bounds.maxY)
      if (segment) (isMajor(x) ? majorSegments : minorSegments).push(segment)
    }
    for (let y = Math.ceil(bounds.minY / yStep) * yStep; y <= bounds.maxY; y += yStep) {
      const segment = projector.projectSegment(bounds.minX, y, bounds.maxX, y)
      if (segment) (isMajor(y) ? majorSegments : minorSegments).push(segment)
    }
    for (const segment of minorSegments) {
      this.grid.moveTo(segment[0].x, segment[0].y).lineTo(segment[1].x, segment[1].y)
    }
    if (minorSegments.length) this.grid.stroke({ color: this.theme.gridMinor, width: 1, alpha: .36 })
    for (const segment of majorSegments) {
      this.grid.moveTo(segment[0].x, segment[0].y).lineTo(segment[1].x, segment[1].y)
    }
    if (majorSegments.length) this.grid.stroke({ color: this.theme.gridMajor, width: 1, alpha: .58 })
    if (this.traceScreenPolygon(this.grid, polygon)) {
      this.grid.stroke({ color: this.theme.gridMajor, width: 2, alpha: .92 })
    }

    this.app.canvas.dataset.boardBounds = JSON.stringify(bounds)
  }

  private drawLayerFrames() {
    this.layerFrames.clear()
    this.layerBadges.removeChildren().forEach((child) => child.destroy({ children: true }))
    const board = this.store.doc.board
    const count = canvasLayerCount(board)
    const perspective = this.store.$camera.get().pitch < Math.PI / 2 - .02
    if (count < 2 || !perspective) return
    const { minX: left, minY: top, maxX: right, maxY: bottom } = this.boardBounds()
    const projector = this.projector()
    for (let index = 0; index < count; index++) {
      if (isCanvasLayerHidden(board, index)) continue
      const height = this.layerHeight(index)
      const corners = [
        projector.project(left, top, height),
        projector.project(right, top, height),
        projector.project(right, bottom, height),
        projector.project(left, bottom, height),
      ]
      if (!corners.every((corner) => corner.visible)) continue
      const color = colorNumber(canvasLayer(board, index).color, colorNumber(DEFAULT_LAYER_COLOR, this.theme.primary))
      const active = index === this.store.$activeLayer.get()
      const alpha = this.layerAlpha(index)
      this.layerFrames.moveTo(corners[0].x, corners[0].y)
      corners.slice(1).forEach((corner) => this.layerFrames.lineTo(corner.x, corner.y))
      this.layerFrames.closePath()
      if (active) this.layerFrames.fill({ color, alpha: .075 })
      this.layerFrames.stroke({ color, width: active ? 2.6 : 1.35, alpha: (active ? .92 : .42) * alpha })
      for (const corner of corners) this.layerFrames.circle(corner.x, corner.y, active ? 3.2 : 2).fill({ color, alpha: (active ? .95 : .5) * alpha })
      const name = canvasLayer(board, index).name
      const text = new Text({ text: `${name}  ·  L${index}`, style: { fill: 0xf1f5f9, fontFamily: 'Archivo, system-ui, sans-serif', fontSize: 10, fontWeight: '700' } })
      const badge = new Container()
      badge.eventMode = 'none'
      badge.alpha = alpha
      badge.position.set(corners[0].x + 8, corners[0].y + 8)
      badge.addChild(new Graphics().roundRect(-6, -4, text.width + 12, text.height + 8, 7)
        .fill({ color: 0x07101e, alpha: .88 }).stroke({ color, width: active ? 1.5 : 1, alpha: active ? .88 : .5 }), text)
      this.layerBadges.addChild(badge)
    }
  }

  private inkPoint(event: FederatedPointerEvent): InkPoint {
    const world = this.screenToWorld(event.global, this.layerHeight(this.store.$activeLayer.get()))
    const pressure = Number.isFinite(event.pressure) && event.pressure > 0 ? event.pressure : .5
    return { x: world.x, y: world.y, pressure }
  }

  private beginInk(event: FederatedPointerEvent) {
    if (this.readOnly || this.store.$tool.get() !== 'pencil' || event.button !== 0) return false
    this.clearInkSuggestion()
    const settings = readInkSettings()
    const point = this.inkPoint(event)
    const gesture = { pointerId: event.pointerId, points: [point], settings, lastSampleAt: performance.now(), held: false, holdTimer: null as number | null }
    if (settings.cleanup === 'hold' && settings.tool !== 'eraser') {
      gesture.holdTimer = window.setTimeout(() => {
        if (!this.inkGesture || this.inkGesture.pointerId !== gesture.pointerId) return
        const moved = Math.hypot(this.inkGesture.points[this.inkGesture.points.length - 1].x - point.x, this.inkGesture.points[this.inkGesture.points.length - 1].y - point.y)
        if (moved < 3) this.inkGesture.held = true
      }, 500)
    }
    this.inkGesture = gesture
    this.store.actions.clearSelection()
    this.app.canvas.style.cursor = settings.tool === 'eraser' ? 'cell' : 'crosshair'
    this.drawInkPreview(gesture.points, settings)
    return true
  }

  private appendInk(event: FederatedPointerEvent) {
    const gesture = this.inkGesture
    if (!gesture || gesture.pointerId !== event.pointerId) return false
    const now = performance.now()
    if (now - gesture.lastSampleAt < 12) return true
    gesture.lastSampleAt = now
    gesture.points = sampleInkPoint(gesture.points, this.inkPoint(event))
    if (gesture.points.length > 1 && Math.hypot(gesture.points[gesture.points.length - 1].x - gesture.points[0].x, gesture.points[gesture.points.length - 1].y - gesture.points[0].y) >= 3 && gesture.holdTimer !== null) {
      window.clearTimeout(gesture.holdTimer)
      gesture.holdTimer = null
    }
    this.drawInkPreview(gesture.points, gesture.settings)
    return true
  }

  private drawInkPreview(points: InkPoint[], settings: InkSettings, recognition?: InkRecognition) {
    this.inkPreview.clear()
    const source = recognition?.points || points
    if (!source.length) return
    const projected = source.map((point) => this.projector().project(point.x, point.y, this.layerHeight(this.store.$activeLayer.get()))).filter((point) => point.visible)
    if (!projected.length) return
    this.inkPreview.moveTo(projected[0].x, projected[0].y)
    projected.slice(1).forEach((point) => this.inkPreview.lineTo(point.x, point.y))
    this.inkPreview.stroke({
      color: colorNumber(settings.tool === 'eraser' ? '#ef4444' : settings.colour, this.theme.primary),
      width: settings.tool === 'eraser' ? Math.max(12, settings.thickness * 2) : settings.tool === 'highlighter' ? settings.thickness * 3 : settings.thickness,
      alpha: settings.tool === 'eraser' ? .45 : settings.tool === 'highlighter' ? .28 : recognition ? .58 : .95,
      cap: 'round', join: 'round',
    })
    this.requestPresent()
  }

  private finishInk(event: FederatedPointerEvent) {
    const gesture = this.inkGesture
    if (!gesture || gesture.pointerId !== event.pointerId) return false
    if (gesture.holdTimer !== null) window.clearTimeout(gesture.holdTimer)
    gesture.points = sampleInkPoint(gesture.points, this.inkPoint(event), 0)
    this.inkGesture = null
    this.inkPreview.clear()
    this.app.canvas.style.cursor = ''
    if (gesture.points.length < 2) return true
    if (gesture.settings.tool === 'eraser') {
      this.eraseInk(gesture.points, gesture.settings)
      return true
    }
    const recognition = recogniseInk(gesture.points)
    const automatic = gesture.settings.cleanup === 'automatic' || (gesture.settings.cleanup === 'hold' && gesture.held)
    const accepted = automatic && recognition && recognition.confidence >= .9 ? recognition : null
    const node = createInkNode({
      boardId: this.store.doc.board.id,
      points: accepted?.points || gesture.points,
      geometry: accepted?.geometry || 'freehand',
      layerIndex: this.store.$activeLayer.get(),
      sortOrder: this.store.doc.board.order.length,
      settings: gesture.settings,
    })
    this.store.actions.createNode(node)
    if (!accepted && gesture.settings.cleanup === 'offer' && recognition && recognition.confidence >= .78) this.showInkSuggestion(node, recognition, gesture.settings)
    return true
  }

  private eraseInk(points: InkPoint[], settings: InkSettings) {
    const radius = Math.max(8, settings.thickness * 1.8)
    const touched = Object.values(this.store.doc.board.nodes).filter((node) => node.node_type === 'ink' && !node.locked && inkPathTouches(node, points, radius))
    if (!touched.length) return
    if (settings.eraserMode === 'stroke') {
      this.store.actions.deleteInk(touched.map((node) => node.id))
      return
    }
    const replacements = touched.map((node) => ({
      sourceId: node.id,
      nodes: precisionEraseInk(node, points, radius).map((segment, index) => inkNodeFromSegment(node, segment, index === 0 ? node.id : undefined)),
    }))
    this.store.actions.replaceInk(replacements)
  }

  private showInkSuggestion(node: CanvasNode, recognition: InkRecognition, settings: InkSettings) {
    this.clearInkSuggestion()
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'ink-cleanup-suggestion'
    button.textContent = `Clean up as ${recognition.geometry}`
    button.setAttribute('aria-label', `Clean up drawing as ${recognition.geometry}`)
    const centre = this.projector().project(node.x + node.width / 2, node.y + node.height, this.layerHeight(node.layer_index))
    button.style.left = `${centre.x}px`
    button.style.top = `${centre.y + 10}px`
    const pause = () => {
      if (this.inkSuggestionTimer !== null) window.clearTimeout(this.inkSuggestionTimer)
      this.inkSuggestionTimer = null
      this.drawInkPreview([], settings, recognition)
    }
    const resume = () => {
      this.inkPreview.clear()
      this.inkSuggestionTimer = window.setTimeout(() => this.clearInkSuggestion(), 6000)
    }
    button.addEventListener('pointerenter', pause)
    button.addEventListener('focus', pause)
    button.addEventListener('pointerleave', resume)
    button.addEventListener('blur', resume)
    button.addEventListener('click', () => {
      const current = this.store.doc.board.nodes[node.id]
      const cleaned = current ? cleanedInkNode(current, .78) : null
      if (cleaned) this.store.actions.updateNode(current.id, { x: cleaned.x, y: cleaned.y, width: cleaned.width, height: cleaned.height, payload: cleaned.payload })
      this.clearInkSuggestion()
    })
    this.host.appendChild(button)
    this.inkSuggestion = button
    this.inkSuggestionTimer = window.setTimeout(() => this.clearInkSuggestion(), 6000)
  }

  private clearInkSuggestion() {
    if (this.inkSuggestionTimer !== null) window.clearTimeout(this.inkSuggestionTimer)
    this.inkSuggestionTimer = null
    this.inkSuggestion?.remove()
    this.inkSuggestion = null
    if (!this.inkPreview.destroyed) this.inkPreview.clear()
  }

  private cancelInk() {
    const holdTimer = this.inkGesture?.holdTimer
    if (holdTimer != null) window.clearTimeout(holdTimer)
    this.inkGesture = null
    if (!this.inkPreview.destroyed) this.inkPreview.clear()
    // React development mode can dispose a newly constructed engine before
    // Pixi has finished creating its renderer and canvas. The canvas getter
    // throws in that state, so cleanup must remain safe before mount completes.
    if (this.initialized) this.app.canvas.style.cursor = ''
  }

  private drawInkNode(node: CanvasNode) {
    const ink = inkPayload(node)
    if (!ink) return
    const container = new Container()
    container.alpha = this.layerAlpha(node.layer_index)
    container.eventMode = this.nodeIsInteractive(node) ? 'static' : 'none'
    container.cursor = this.nodeIsInteractive(node) ? (node.locked ? 'not-allowed' : 'move') : 'default'
    container.on('pointerdown', (event) => this.onNodePointerDown(event, node))
    const selected = this.store.$selection.get().nodes.has(node.id)
    const graphic = new Graphics()
    const sourceWidth = Math.max(1e-6, Number(ink.sourceWidth) || node.width)
    const sourceHeight = Math.max(1e-6, Number(ink.sourceHeight) || node.height)
    const points = ink.points.map((tuple) => ({ x: Number(tuple[0]) * node.width / sourceWidth, y: Number(tuple[1]) * node.height / sourceHeight, pressure: Number(tuple[2]) || .5 }))
    if (points.length) {
      graphic.moveTo(points[0].x, points[0].y)
      points.slice(1).forEach((point) => graphic.lineTo(point.x, point.y))
      const averagePressure = points.reduce((total, point) => total + point.pressure, 0) / points.length
      graphic.stroke({ color: colorNumber(node.style.stroke, this.theme.primary), width: Math.max(.5, Number(node.style.strokeWidth) || 4) * (.55 + averagePressure * .45), alpha: clampNodeOpacity(node.style.strokeOpacity, 1), cap: 'round', join: 'round' })
    }
    container.addChild(graphic)
    if (selected) container.addChild(new Graphics().rect(0, 0, node.width, node.height).stroke({ color: this.theme.selection, width: 2, alpha: .9 }))
    container.hitArea = new Rectangle(-8, -8, node.width + 16, node.height + 16)
    if (selected && !node.locked) this.addResizeHandles(container, node)
    this.positionObject(container, node.x, node.y, this.nodeSurfaceHeight(node))
    this.content.addChild(container)
    this.liveNodeDisplays.set(node.id, { nodeId: node.id, parts: [container], selectedAtRender: selected, updateAt: (x, y) => this.positionObject(container, x, y, this.nodeSurfaceHeight(node)) })
  }

  private drawNode(node: CanvasNode, mode: NodeRenderMode = 'detail') {
    node = { ...node, ...this.store.$nodeEditPreviews.get()[node.id] }
    if (mode === 'proxy') {
      this.drawNodeProxy(node)
      return
    }
    if (node.node_type === 'ink') {
      this.drawInkNode(node)
      return
    }
    if (node.node_type === 'timeline') {
      this.drawTimeline(node)
      return
    }
    if (isBpmnNode(node)) {
      this.drawBpmnNode(node)
      return
    }
    if (isDbmlNode(node)) {
      this.drawDbmlNode(node)
      return
    }
    const container = new Container()
    container.alpha = this.layerAlpha(node.layer_index)
    container.eventMode = this.nodeIsInteractive(node) ? 'static' : 'none'
    container.cursor = this.nodeIsInteractive(node) ? (this.foldPresentation.positions.has(node.id) ? 'pointer' : node.locked ? 'not-allowed' : 'move') : 'default'
    container.on('pointerdown', (event) => this.onNodePointerDown(event, node))
    if (node.payload.linkedRecord === true && ['source_missing', 'cannot_verify'].includes(String(node.payload.linkedRecordStatus || ''))) {
      const message = String(node.payload.linkedRecordStatusMessage || (node.payload.linkedRecordStatus === 'source_missing'
        ? 'Source record could not be found. It may have been deleted or moved.'
        : 'The source database cannot currently be verified.'))
      container.on('pointerover', () => this.setTimelineHoverStatus(node.id, message))
      container.on('pointerout', () => this.clearTimelineHoverStatus(node.id))
    }
    const selected = this.store.$selection.get().nodes.has(node.id)
    const catalogueItem = node.node_type === 'icon' && (
      node.payload.canvasStockItem === true
      || node.payload.modelObjectReference === true
      || node.payload.projectUserReference === true
      || node.payload.boardReference === true
    )
    const customShape = node.node_type === 'image' && node.payload.canvasCustomShape === true
    const catalogueShape = catalogueItem && typeof node.payload.nodeShape === 'string' ? node.payload.nodeShape : 'rounded_rectangle'
    const graphic = new Graphics()
    const fill = colorNumber(node.style.fill, 0xffffff)
    const stroke = selected ? this.theme.primary : colorNumber(node.style.stroke, 0x64748b)
    const fillAlpha = clampNodeOpacity(node.style.fillOpacity, defaultNodeFillOpacity(node))
    const strokeAlpha = selected ? 0.95 : clampNodeOpacity(node.style.strokeOpacity, defaultNodeStrokeOpacity(node))
    const textAlpha = clampNodeOpacity(node.style.textOpacity)
    const cornerRadius = resolveNodeCornerRadius(node)
    const projectedShape = catalogueItem && catalogueShape === 'circle'
      ? 'circle'
      : catalogueItem && catalogueShape === 'diamond'
        ? 'diamond'
        : node.node_type === 'circle'
          ? 'circle'
          : 'rect'
    const projectedDisplay = this.drawProjectedToken(node, projectedShape, fill, stroke, fillAlpha, strokeAlpha, selected, cornerRadius)
    const projected = Boolean(projectedDisplay)
    if (projected) this.projectedComponentCounts.generic += 1
    if (catalogueItem && catalogueShape === 'circle') graphic.ellipse(node.width / 2, node.height / 2, node.width / 2, node.height / 2)
    else if (catalogueItem && catalogueShape === 'diamond') graphic.moveTo(node.width / 2, 0).lineTo(node.width, node.height / 2).lineTo(node.width / 2, node.height).lineTo(0, node.height / 2).closePath()
    else if (node.node_type === 'circle') graphic.ellipse(node.width / 2, node.height / 2, node.width / 2, node.height / 2)
    else graphic.roundRect(0, 0, node.width, node.height, cornerRadius)
    graphic.fill({ color: fill, alpha: projected ? 0 : fillAlpha })
    const borderWidth = selected ? 3 : customShape ? 0 : 1.5
    const borderDash = !selected && !projected && borderWidth > 0 && nodeSupportsBorderStyle(node)
      ? borderDashPattern(nodeBorderStyle(node), borderWidth)
      : null
    graphic.stroke({ color: stroke, width: borderDash ? 0 : borderWidth, alpha: projected || borderDash ? 0 : strokeAlpha })
    container.addChild(graphic)
    if (borderDash) {
      const outline: OutlinePoint[] = catalogueItem && catalogueShape === 'circle' || node.node_type === 'circle'
        ? ellipseOutline(node.width, node.height)
        : catalogueItem && catalogueShape === 'diamond'
          ? [{ x: node.width / 2, y: 0 }, { x: node.width, y: node.height / 2 }, { x: node.width / 2, y: node.height }, { x: 0, y: node.height / 2 }]
          : roundRectOutline(node.width, node.height, cornerRadius)
      const dashed = new Graphics()
      for (const piece of dashClosedOutline(outline, borderDash[0], borderDash[1])) {
        dashed.moveTo(piece[0].x, piece[0].y)
        for (const point of piece.slice(1)) dashed.lineTo(point.x, point.y)
      }
      dashed.stroke({ color: stroke, width: borderWidth, alpha: strokeAlpha, cap: nodeBorderStyle(node) === 'dotted' ? 'round' : 'butt' })
      dashed.eventMode = 'none'
      container.addChild(dashed)
    }
    if (catalogueItem && catalogueShape === 'rounded_rectangle') {
      const themedEdge = new Graphics().roundRect(1, 1, Math.max(18, node.width - 2), 4, 3).fill({ color: this.theme.accent, alpha: selected ? 0.9 : 0.5 })
      container.addChild(themedEdge)
    }
    const containerHeader = node.node_type === 'container'
      && String(node.label.anchor || '') === 'header'
      && Boolean(String(node.label.text || '').trim())
    const containerHeaderHeight = Math.min(node.height, Math.max(38, resolveNodeFontSize(node.label.fontSize, 16) + 22))
    const containerHeaderFill = colorNumber(node.style.headerFill, stroke)
    if (containerHeader) {
      container.addChild(
        new Graphics()
          .roundRect(1, 1, Math.max(0, node.width - 2), containerHeaderHeight, Math.max(0, cornerRadius - 1))
          .fill({ color: containerHeaderFill, alpha: .98 }),
      )
    }
    if (node.node_type === 'image' && typeof node.payload.src === 'string') {
      const texture = this.imageTexture(node.payload.src)
      if (texture) {
        const sprite = new Sprite(texture)
        const cropTransform = imageCropRenderTransform(node.payload.crop, node.width, node.height, customShape ? 0 : 4)
        sprite.width = cropTransform.width
        sprite.height = cropTransform.height
        sprite.position.set(cropTransform.x, cropTransform.y)
        const imageMask = new Graphics().roundRect(cropTransform.mask.x, cropTransform.mask.y, cropTransform.mask.width, cropTransform.mask.height, Math.min(cornerRadius, cropTransform.mask.width / 2, cropTransform.mask.height / 2)).fill(0xffffff)
        sprite.mask = imageMask
        container.addChild(imageMask, sprite)
      }
      if (customShape && selected) container.addChild(new Graphics().roundRect(0, 0, node.width, node.height, cornerRadius).stroke({ color: this.theme.primary, width: 3, alpha: 0.95 }))
    }
    const horizontalAlignment = resolveNodeTextHorizontalAlignment(node.label.textAlign, node.node_type === 'code' ? 'left' : 'center')
    const verticalAlignment = resolveNodeTextVerticalAlignment(node.label.verticalAlign, node.node_type === 'code' ? 'top' : 'middle')
    const externalNameplate = usesStandaloneNodeNameplate(node.label.anchor, Boolean(catalogueItem), node.node_type)
    if (catalogueItem) this.addCatalogueLabel(container, node, selected, horizontalAlignment, textAlpha)
    else if (!externalNameplate) {
      const requestedFontSize = resolveNodeFontSize(node.label.fontSize, 16)
      const labelFontFamily = resolveNodeFontFamily(node.label.fontFamily, node.node_type === 'code' ? 'Courier New' : 'Archivo')
      const folding = this.foldPresentation.badges.has(node.id)
      const foldLeftRoom = folding ? FOLD_TOGGLE_ROOM : 0
      const foldRightRoom = folding ? FOLD_COUNT_ROOM : 0
      const requestedWordWrapWidth = Math.max(20, (containerHeader ? node.width - 24 : node.node_type === 'rect' ? node.width * .9 : node.width - 18) - foldLeftRoom - foldRightRoom)
      const fullLabelText = node.node_type === 'code' ? String(node.payload.code || node.label.text || '') : node.label.text || (node.node_type === 'text' ? 'Text' : '')
      const titleBadge = !containerHeader && node.node_type !== 'code' && nodeSupportsTitleBadge(node) ? nodeTitleBadge(node) : null
      const titleBadgeLayout = titleBadge ? titleBadgeMetrics(titleBadge, requestedFontSize) : null
      const titleWrapWidth = Math.max(20, requestedWordWrapWidth - (titleBadgeLayout?.room || 0))
      const nodeStatus = node.node_type === 'rect' ? presentationStatus(node) : null
      const statusInset = nodeStatus ? Math.max(22, nodeStatus.fontSize + 14) + 16 : 0
      const topInset = nodeStatus?.placement.startsWith('top') ? statusInset : 0
      const labelLinks = contentLinks(node)
      const labelLinkList = nodeLinkDisplay(node) === 'list' ? linkListLayout(node, labelLinks.length) : null
      const linkInset = labelLinkList?.fits ? labelLinkList.reservedHeight : labelLinks.length ? CONTENT_LINK_CONTROL_BOTTOM_INSET : 0
      const bottomInset = Math.max(nodeStatus?.placement.startsWith('bottom') ? statusInset : 0, linkInset)
      const availableTextHeight = Math.max(requestedFontSize * 1.2, (containerHeader ? containerHeaderHeight : node.height - topInset - bottomInset) - 18)
      const titleWeight = nodeFontWeightCss(node, containerHeader)
      const measureTitle = titleWeight === '700' ? (value: string) => measureCanvasLabel(value, requestedFontSize) * 1.07 : undefined
      const subtitleText = !containerHeader && node.node_type !== 'code' && nodeSupportsSubtitle(node) ? nodeSubtitle(node) : ''
      const subtitleFontSize = nodeSubtitleFontSize(node, requestedFontSize)
      const subtitleGap = subtitleText ? Math.round(requestedFontSize * SUBTITLE_GAP_RATIO) : 0
      const subtitleLayout = subtitleText
        ? canvasLabelLayout(subtitleText, requestedWordWrapWidth, Math.max(subtitleFontSize * 1.35, availableTextHeight * .6), subtitleFontSize, { maxLines: 4, lineHeightRatio: 1.35 })
        : null
      const titleTextHeight = subtitleLayout
        ? Math.max(requestedFontSize * 1.2, availableTextHeight - subtitleLayout.lines.length * subtitleLayout.lineHeight - subtitleGap)
        : availableTextHeight
      const boundedLabel = node.node_type === 'rect' || (subtitleLayout && node.node_type === 'circle')
        ? canvasLabelLayout(fullLabelText, titleWrapWidth, titleTextHeight, requestedFontSize, {
          maxLines: node.label.wrapText === false ? 1 : 3,
          measureText: measureTitle,
        })
        : { text: fullLabelText, lineHeight: requestedFontSize * 1.2, truncated: false }
      const sizing = canvasTextSizing(this.app.renderer.name, requestedFontSize, {
        lineHeight: boundedLabel.lineHeight,
        padding: 16,
        wordWrapWidth: titleWrapWidth,
      })
      const labelColour = canvasNodeLabelColor(node, this.theme, containerHeader ? containerHeaderFill : fill)
      const label = new Text({
        text: boundedLabel.text,
        style: new TextStyle({
          fill: labelColour,
          fontSize: sizing.fontSize,
          fontWeight: titleWeight === '700' ? '700' : undefined,
          fontFamily: labelFontFamily,
          padding: sizing.padding,
          lineHeight: sizing.lineHeight,
          align: containerHeader ? 'left' : horizontalAlignment,
          wordWrap: node.node_type !== 'rect' && !(subtitleLayout && node.node_type === 'circle'),
          wordWrapWidth: sizing.wordWrapWidth,
        }),
      })
      label.scale.set(sizing.displayScale)
      placeTextInBounds(
        label,
        { x: foldLeftRoom, y: containerHeader ? 0 : topInset, width: Math.max(1, node.width - foldLeftRoom - foldRightRoom), height: containerHeader ? containerHeaderHeight : Math.max(1, node.height - topInset - bottomInset) },
        containerHeader ? 'left' : horizontalAlignment,
        containerHeader ? 'middle' : verticalAlignment,
        containerHeader ? 12 : node.node_type === 'code' ? 10 : 9,
      )
      let subtitleLabel: Text | null = null
      if (subtitleLayout && node.node_type !== 'image') {
        const subtitleSizing = canvasTextSizing(this.app.renderer.name, subtitleFontSize, {
          lineHeight: subtitleLayout.lineHeight,
          padding: 12,
          wordWrapWidth: requestedWordWrapWidth,
        })
        subtitleLabel = new Text({
          text: subtitleLayout.text,
          style: new TextStyle({
            fill: labelColour,
            fontSize: subtitleSizing.fontSize,
            fontFamily: labelFontFamily,
            padding: subtitleSizing.padding,
            lineHeight: subtitleSizing.lineHeight,
            align: horizontalAlignment,
            wordWrap: false,
            wordWrapWidth: subtitleSizing.wordWrapWidth,
          }),
        })
        subtitleLabel.scale.set(subtitleSizing.displayScale)
        const titleLineCount = 'lines' in boundedLabel ? boundedLabel.lines.length : Math.max(1, boundedLabel.text.split('\n').length)
        const areaHeight = Math.max(1, node.height - topInset - bottomInset)
        const offsets = titleSubtitleOffsets({
          titleHeight: titleLineCount * boundedLabel.lineHeight,
          subtitleHeight: subtitleLayout.lines.length * subtitleLayout.lineHeight,
          gap: subtitleGap,
          areaTop: topInset,
          areaHeight,
          vertical: verticalAlignment,
          padding: 12,
        })
        const horizontalFactor = label.anchor.x
        label.anchor.set(horizontalFactor, 0)
        label.position.y = offsets.titleTop
        if (horizontalFactor === 0) label.position.x = 14 + foldLeftRoom
        else if (horizontalFactor === 1) label.position.x = node.width - 14 - foldRightRoom
        subtitleLabel.anchor.set(horizontalFactor, 0)
        subtitleLabel.position.set(label.position.x, offsets.subtitleTop)
        subtitleLabel.alpha = textAlpha * SUBTITLE_TEXT_ALPHA
      }
      if (titleBadge && titleBadgeLayout && node.node_type !== 'image') {
        // Make room on the title line, then draw the badge level with its first line.
        const anchorX = label.anchor.x
        label.position.x += anchorX === 0 ? titleBadgeLayout.room : anchorX === 1 ? 0 : titleBadgeLayout.room / 2
        const titleLeft = label.position.x - label.width * anchorX
        const titleTop = label.position.y - label.height * label.anchor.y
        this.addTitleBadge(container, titleBadge, titleBadgeLayout, titleLeft - titleBadgeLayout.room, titleTop + boundedLabel.lineHeight / 2, textAlpha)
      }
      if (node.node_type === 'image') label.visible = false
      label.alpha = textAlpha
      const labelBackground = canvasNodeLabelBackgroundPaint(node, false)
      if (labelBackground.alpha > 0) {
        const paddingX = 7
        const paddingY = 4
        container.addChild(
          new Graphics().roundRect(
            label.x - label.width * label.anchor.x - paddingX,
            label.y - label.height * label.anchor.y - paddingY,
            label.width + paddingX * 2,
            label.height + paddingY * 2,
            4,
          ).fill({ color: labelBackground.color, alpha: labelBackground.alpha })
            .stroke({ color: this.theme.labelBorder, width: 1, alpha: 0.65 }),
        )
      }
      container.addChild(label)
      if (node.node_type !== 'image') {
        this.addCanvasDomTextOverlay(label, {
          requestedFontSize,
          requestedWidth: titleWrapWidth,
          fill: labelColour,
          fontFamily: resolveNodeFontFamily(node.label.fontFamily, node.node_type === 'code' ? 'Courier New' : 'Archivo'),
          fontWeight: titleWeight,
          textAlign: containerHeader ? 'left' : horizontalAlignment,
          opacity: textAlpha,
        })
      }
      if (subtitleLabel && subtitleLayout) {
        container.addChild(subtitleLabel)
        this.addCanvasDomTextOverlay(subtitleLabel, {
          requestedFontSize: subtitleFontSize,
          requestedLineHeight: subtitleLayout.lineHeight,
          requestedWidth: requestedWordWrapWidth,
          fill: labelColour,
          fontFamily: resolveNodeFontFamily(node.label.fontFamily, 'Archivo'),
          fontWeight: '400',
          textAlign: horizontalAlignment,
          opacity: textAlpha * SUBTITLE_TEXT_ALPHA,
        })
      }
      if (boundedLabel.truncated) this.attachCanvasLabelTooltip(container, node, fullLabelText)
    }
    this.addPresentationStatusBadge(container, node)
    this.addFoldBadge(container, node, fill)
    const listedLinks = !catalogueItem && nodeLinkDisplay(node) === 'list' ? contentLinks(node) : []
    const listedLinkLayout = listedLinks.length ? linkListLayout(node, listedLinks.length) : null
    if (listedLinkLayout?.fits) this.addContentLinkList(container, node, listedLinks, listedLinkLayout, canvasNodeLabelColor(node, this.theme, fill), textAlpha)
    else if (node.payload.boardReference === true || contentLinks(node).length || this.contentLinksArePending(node.id)) this.addBoardReferenceLinkButton(container, node, fill)
    if (!this.readOnly && node.node_type === 'icon') {
      const semantics = canvasNodeSemantics(node)
      const badgeText = semantics === 'invalid_hybrid' ? 'Invalid' : ''
      if (badgeText) {
        const badge = new Text({ text: badgeText, style: {
          fill: this.theme.danger,
          fontFamily: 'Archivo, system-ui, sans-serif', fontSize: 9, fontWeight: '700',
        } })
        badge.eventMode = 'none'
        badge.position.set(Math.max(5, node.width - badge.width - 7), 5)
        container.addChild(badge)
      }
    }
    if (externalNameplate) this.addLabelSnapGuides(container, node)
    const perspectiveContainer = node.node_type === 'container' && this.store.$camera.get().pitch < Math.PI / 2 - .02
    if (perspectiveContainer) {
      const elevation = this.nodeHeight(node)
      const surface = this.addProjectiveSurface(container, node.x, node.y, node.width, node.height, elevation)
      if (surface.projected) {
        this.projectedComponentCounts.generic += 1
        container.eventMode = 'none'
        container.cursor = 'default'
        const interaction = this.addProjectedContainerInteraction(node, elevation)
        const resize = selected && !node.locked ? this.addProjectedResizeHandles(node, elevation) : undefined
        const updateAt = (x: number, y: number, width = node.width, height = node.height) => {
          surface.updateAt(x, y, width, height)
          interaction.updateAt(x, y, width, height)
          resize?.updateAt(x, y, width, height)
        }
        updateAt(node.x, node.y)
        this.liveNodeDisplays.set(node.id, {
          nodeId: node.id,
          parts: [...surface.parts, interaction.part, ...(resize?.parts || [])],
          selectedAtRender: selected,
          updateAt,
        })
        return
      }
      if (selected && !node.locked) this.addResizeHandles(container, node)
      this.liveNodeDisplays.set(node.id, {
        nodeId: node.id,
        parts: surface.parts,
        selectedAtRender: selected,
        updateAt: surface.updateAt,
      })
      return
    }
    if (selected && !node.locked) this.addResizeHandles(container, node)
    this.positionObject(container, node.x, node.y, this.nodeSurfaceHeight(node))
    this.content.addChild(container)
    const nameplate = externalNameplate ? this.drawNodeNameplate(node, textAlpha) : undefined
    const parts = [projectedDisplay?.part, container, nameplate?.part].filter((part): part is Container => Boolean(part))
    this.liveNodeDisplays.set(node.id, {
      nodeId: node.id,
      parts,
      selectedAtRender: selected,
      updateAt: (x, y) => {
        projectedDisplay?.updateAt(x, y)
        this.positionObject(container, x, y, this.nodeSurfaceHeight(node))
        nameplate?.updateAt(x, y)
      },
    })
  }

  private drawNodeProxy(node: CanvasNode) {
    const size = nodeVisualSize(node, this.snapshot, this.store.doc.board)
    const selected = this.store.$selection.get().nodes.has(node.id)
    const container = new Container()
    container.alpha = this.layerAlpha(node.layer_index)
    container.eventMode = this.nodeIsInteractive(node) ? 'static' : 'none'
    container.cursor = this.nodeIsInteractive(node) ? (node.locked ? 'not-allowed' : 'move') : 'default'
    container.on('pointerdown', (event) => this.onNodePointerDown(event, node))
    container.on('pointertap', (event: FederatedPointerEvent) => {
      if (event.detail === 2 && !node.locked) this.editNode(node)
    })
    const fill = isBpmnNode(node)
      ? colorNumber(node.style.fill, isBpmnStructuralNode(node) ? 0x09111f : 0xffffff)
      : isDbmlNode(node) || node.node_type === 'timeline'
        ? this.theme.timelineLane
        : colorNumber(node.style.fill, 0xffffff)
    const stroke = selected ? this.theme.primary : colorNumber(node.style.stroke, this.theme.timelineGrid)
    const perspective = this.store.$camera.get().pitch < Math.PI / 2 - .02
    const graphic = new Graphics()
    if (perspective) {
      if (isBpmnNode(node)) this.projectedComponentCounts.bpmn += 1
      else if (isDbmlNode(node)) this.projectedComponentCounts.dbml += 1
      else if (node.node_type === 'timeline') this.projectedComponentCounts.timeline += 1
      else this.projectedComponentCounts.generic += 1
    }
    container.addChild(graphic)
    if (!perspective) {
      container.hitArea = new Rectangle(0, 0, size.width, size.height)
    }
    this.content.addChild(container)
    let proxyLabel: Text | undefined
    if (node.node_type === 'dbmlTable') {
      const projector = this.projector()
      const left = projector.project(node.x + 8, node.y + Math.min(DBML_TABLE_HEADER_HEIGHT, size.height) / 2, this.nodeHeight(node))
      const right = projector.project(node.x + size.width - 8, node.y + Math.min(DBML_TABLE_HEADER_HEIGHT, size.height) / 2, this.nodeHeight(node))
      const projectedWidth = left.visible && right.visible ? Math.hypot(right.x - left.x, right.y - left.y) : 0
      if (projectedWidth >= 42 && allocateProxyLabel(this.sceneBudgetUsage)) {
        proxyLabel = new Text({ text: '', style: { fill: canvasNodeLabelColor(node, this.theme, fill), fontFamily: 'Archivo, system-ui', fontSize: 9, fontWeight: '700' } })
        proxyLabel.anchor.set(0, .5)
        proxyLabel.eventMode = 'none'
        proxyLabel.alpha = this.layerAlpha(node.layer_index)
        this.content.addChild(proxyLabel)
      }
    }
    const updateAt = (x: number, y: number, width = size.width, nodeHeight = size.height) => {
      graphic.clear()
      const height = this.nodeHeight(node)
      const radius = nodeSupportsCornerRadius(node)
        ? resolveNodeCornerRadius(node, width, nodeHeight)
        : Math.min(10, Math.max(1, Math.min(width, nodeHeight) * .12))
      const ellipse = node.node_type === 'circle' || ['bpmnStartEvent','bpmnIntermediateEvent','bpmnBoundaryEvent','bpmnEndEvent'].includes(node.node_type)
      const diamond = node.node_type === 'bpmnGateway'
      let traced = true
      if (perspective) {
        container.setFromMatrix(Matrix.IDENTITY)
        if (diamond) {
          const projected = [{x:x+width/2,y},{x:x+width,y:y+nodeHeight/2},{x:x+width/2,y:y+nodeHeight},{x,y:y+nodeHeight/2}].map(point=>this.projector().project(point.x,point.y,height))
          traced = projected.every(point=>point.visible) && this.traceScreenPolygon(graphic,projected)
        } else if (ellipse || (nodeSupportsCornerRadius(node) && radius)) {
          const projected = tokenFootprintPoints(ellipse ? 'circle' : 'rect', x, y, width, nodeHeight, radius)
            .map((point) => this.projector().project(point.x, point.y, height))
          traced = projected.every((point) => point.visible) && this.traceScreenPolygon(graphic, projected)
        } else traced = this.traceProjectedRect(graphic, x, y, x + width, y + nodeHeight, height)
      } else {
        if (ellipse) graphic.ellipse(width/2,nodeHeight/2,width/2,nodeHeight/2)
        else if (diamond) graphic.poly([width/2,0,width,nodeHeight/2,width/2,nodeHeight,0,nodeHeight/2])
        else graphic.roundRect(0, 0, width, nodeHeight, radius)
        container.hitArea = new Rectangle(0, 0, width, nodeHeight)
        this.positionObject(container, x, y, height)
      }
      container.visible = traced
      if (traced) {
        graphic.fill({ color: fill, alpha: clampNodeOpacity(node.style.fillOpacity, .82) })
          .stroke({ color: stroke, width: selected ? 3 : 1.2, alpha: selected ? .95 : .72 })
        if (node.node_type === 'dbmlTable') {
          if (perspective) {
            if (this.traceProjectedRect(graphic, x, y, x + width, y + Math.min(DBML_TABLE_HEADER_HEIGHT, nodeHeight), height)) {
              graphic.fill({ color: colorNumber(node.payload.dbmlHeaderColor, this.theme.timelineHeader), alpha: .96 })
            }
          } else {
            graphic.roundRect(0, 0, width, Math.min(DBML_TABLE_HEADER_HEIGHT, nodeHeight), radius)
              .fill({ color: colorNumber(node.payload.dbmlHeaderColor, this.theme.timelineHeader), alpha: .96 })
          }
        }
      }
      if (proxyLabel) {
        const projector = this.projector()
        const left = projector.project(x + 8, y + Math.min(DBML_TABLE_HEADER_HEIGHT, nodeHeight) / 2, height)
        const right = projector.project(x + width - 8, y + Math.min(DBML_TABLE_HEADER_HEIGHT, nodeHeight) / 2, height)
        const projectedWidth = left.visible && right.visible ? Math.hypot(right.x - left.x, right.y - left.y) : 0
        proxyLabel.visible = projectedWidth >= 42
        if (proxyLabel.visible) {
          const rawName = String(node.payload.dbmlQualifiedName || node.label.text || node.payload.dbmlTableName || 'Table')
          const maximumCharacters = Math.max(4, Math.floor(projectedWidth / 6.3))
          proxyLabel.text = rawName.length > maximumCharacters ? `${rawName.slice(0, Math.max(1, maximumCharacters - 1))}…` : rawName
          proxyLabel.setFromMatrix(Matrix.IDENTITY)
          proxyLabel.position.set(left.x, left.y)
        }
      }
    }
    updateAt(node.x, node.y)
    const parts = [container, proxyLabel].filter((part): part is Container => Boolean(part))
    this.liveNodeDisplays.set(node.id, { nodeId: node.id, parts, selectedAtRender: selected, updateAt })
  }

  private addCatalogueLabel(
    container: Container,
    node: CanvasNode,
    selected: boolean,
    horizontalAlignment: NodeTextHorizontalAlignment,
    textAlpha: number,
  ) {
    const placement = catalogueLabelPlacement(node)
    const horizontalLayout = placement.anchor === 'top' || placement.anchor === 'top-left' || placement.anchor === 'top-right' || placement.anchor === 'bottom' || placement.anchor === 'left' || placement.anchor === 'right'
      || (placement.anchor === 'free' && Math.abs(placement.rotation || 0) > .1)
    const group = new Container()
    group.eventMode = node.locked ? 'none' : 'static'
    group.cursor = node.locked ? 'not-allowed' : 'grab'
    group.alpha = textAlpha

    const placementStatus = this.definitionPlacementStatuses[node.id]?.status
    const statusGlyph = placementStatus === 'cannot_verify' ? '? ⇄'
      : placementStatus && !['current', 'renamed'].includes(placementStatus) ? '! ⇄' : null
    const icon = new Text({
      text: statusGlyph || String(node.payload.icon || '★'),
      style: new TextStyle({
        fill: canvasNodeLabelColor(node, this.theme, colorNumber(node.style.fill, 0x172033)),
        fontSize: 30,
        fontFamily: 'Archivo, system-ui, sans-serif',
        fontWeight: '700',
      }),
    })
    icon.anchor.set(.5)
    icon.eventMode = 'none'
    const requestedCaptionFontSize = resolveNodeFontSize(node.label.fontSize, 14)
    const requestedCaptionWordWrapWidth = horizontalLayout
      ? Math.max(28, (placement.anchor === 'left' || placement.anchor === 'right' ? node.height : node.width) - 54)
      : Math.max(40, node.width - 16)
    const fullCaptionText = node.label.text || String(node.payload.stockItemKey || 'Item')
    const captionLayout = canvasLabelLayout(
      fullCaptionText,
      requestedCaptionWordWrapWidth,
      Math.max(requestedCaptionFontSize * 1.2, horizontalLayout ? node.height - 16 : node.height - 48),
      requestedCaptionFontSize,
      { maxLines: horizontalLayout ? 2 : 3 },
    )
    const captionSizing = canvasTextSizing(this.app.renderer.name, requestedCaptionFontSize, {
      lineHeight: captionLayout.lineHeight,
      wordWrapWidth: requestedCaptionWordWrapWidth,
    })
    const caption = new Text({
      text: captionLayout.text,
      style: new TextStyle({
        fill: canvasNodeLabelColor(node, this.theme, colorNumber(node.style.fill, 0x172033)),
        fontSize: captionSizing.fontSize,
        fontFamily: resolveNodeFontFamily(node.label.fontFamily),
        fontWeight: '600',
        lineHeight: captionSizing.lineHeight,
        align: horizontalAlignment,
        wordWrap: false,
        wordWrapWidth: captionSizing.wordWrapWidth,
      }),
    })
    caption.scale.set(captionSizing.displayScale)
    caption.anchor.set(.5)
    caption.eventMode = 'none'
    const gap = horizontalLayout ? 7 : 4
    if (horizontalLayout) {
      const totalWidth = icon.width + gap + caption.width
      icon.position.set(-totalWidth / 2 + icon.width / 2, 0)
      caption.position.set(totalWidth / 2 - caption.width / 2, 0)
    } else {
      const totalHeight = icon.height + gap + caption.height
      icon.position.set(0, -totalHeight / 2 + icon.height / 2)
      caption.position.set(0, totalHeight / 2 - caption.height / 2)
    }
    group.addChild(icon, caption)
    this.addCanvasDomTextOverlay(caption, {
      requestedFontSize: requestedCaptionFontSize,
      requestedWidth: requestedCaptionWordWrapWidth,
      fill: canvasNodeLabelColor(node, this.theme, colorNumber(node.style.fill, 0x172033)),
      fontFamily: resolveNodeFontFamily(node.label.fontFamily),
      fontWeight: '600',
      textAlign: horizontalAlignment,
      opacity: textAlpha,
    })
    const bounds = group.getLocalBounds()
    const hitPadding = 7
    group.hitArea = new Rectangle(bounds.x - hitPadding, bounds.y - hitPadding, bounds.width + hitPadding * 2, bounds.height + hitPadding * 2)
    if (selected) {
      const affordance = new Graphics().roundRect(bounds.x - 5, bounds.y - 5, bounds.width + 10, bounds.height + 10, 6)
        .fill({ color: this.theme.primary, alpha: .055 })
        .stroke({ color: this.theme.accent, width: 1, alpha: .52 })
      affordance.eventMode = 'none'
      group.addChildAt(affordance, 0)
    }
    const position = catalogueLabelLocalPosition(node, placement, { width: bounds.width, height: bounds.height })
    group.position.set(position.x, position.y)
    group.rotation = position.rotation
    group.on('pointerdown', (event: FederatedPointerEvent) => this.onCatalogueLabelPointerDown(event, node))
    group.on('pointertap', (event: FederatedPointerEvent) => {
      if (event.detail === 2 && !node.locked) this.editNode(node)
    })
    if (captionLayout.truncated) this.attachCanvasLabelTooltip(group, node, fullCaptionText)
    container.addChild(group)

    this.addLabelSnapGuides(container, node)
  }

  private addLabelSnapGuides(container: Container, node: CanvasNode) {
    if (this.drag?.kind !== 'label' || this.drag.id !== node.id) return
    const guides = new Graphics()
    const points = [
      [node.width / 2, node.height / 2],
      [2, 2],
      [node.width / 2, 2],
      [node.width - 2, 2],
      [node.width / 2, node.height - 2],
      [2, node.height / 2],
      [node.width - 2, node.height / 2],
    ]
    for (const [x, y] of points) guides.circle(x, y, 4).fill({ color: this.theme.accent, alpha: .82 }).circle(x, y, 8).stroke({ color: this.theme.accent, width: 1, alpha: .3 })
    guides.eventMode = 'none'
    container.addChild(guides)
  }

  /** A linked card's destination chip under the title: "↗ Supplier approval", or "3 links ▾" when there are several. */
  private addBoardReferenceLinkButton(container: Container, node: CanvasNode, fill = colorNumber(node.style.fill, 0xffffff)) {
    const links = contentLinks(node)
    const pending = !links.length && this.contentLinksArePending(node.id)
    const link = links[0]
    const targetBoardId = link?.boardId || String(node.payload.targetBoardId || '')
    if (!pending && link?.kind !== 'url' && (!targetBoardId || !this.onOpenBoardReference)) return
    const button = new Container()
    const height = CONTENT_LINK_CONTROL_HEIGHT
    const textColor = canvasNodeLabelColor(node, this.theme, fill)
    const destination = link ? contentLinkTitle(link) : String(node.payload.targetBoardName || node.label.text || 'Linked board')
    const label = new Text({
      text: contentLinkControlLabel(links.length, pending, destination),
      style: new TextStyle({ fill: textColor, fontSize: 11, fontFamily: 'Archivo, system-ui, sans-serif', fontWeight: '600' }),
    })
    const folding = this.foldPresentation.badges.has(node.id)
    const boundsLeft = folding ? FOLD_TOGGLE_ROOM : 0
    const boundsWidth = node.width - boundsLeft - (folding ? FOLD_COUNT_ROOM : 0)
    const status = node.node_type === 'rect' ? presentationStatus(node) : null
    // A status in the bottom corner shares this row, so the chip keeps to its half.
    const maxWidth = Math.max(40, (status?.placement.startsWith('bottom') ? node.width / 2 - boundsLeft : boundsWidth) - 24)
    const padStart = pending ? 24 : 10
    const fullText = label.text
    for (let cut = fullText.length; cut > 1 && label.width + padStart + 10 > maxWidth; cut -= 1) label.text = `${fullText.slice(0, cut - 1).trimEnd()}…`
    const width = Math.min(maxWidth, Math.ceil(label.width) + padStart + 10)
    const background = new Graphics()
    const drawBackground = (hovered = false) => background.clear().roundRect(0, 0, width, height, height / 2)
      .fill({ color: textColor, alpha: hovered ? .16 : .07 })
      .stroke({ color: textColor, width: 1, alpha: hovered ? .55 : .3 })
    drawBackground()
    label.anchor.set(0, .5)
    label.position.set(padStart, height / 2)
    label.eventMode = 'none'
    button.addChild(background, label)
    if (pending) {
      const spinner = new Container()
      spinner.addChild(
        new Graphics().circle(0, 0, 4).stroke({ color: textColor, width: 1.4, alpha: .32 }),
        new Graphics().arc(0, 0, 4, -Math.PI / 2, Math.PI / 2).stroke({ color: textColor, width: 1.6, alpha: .95 }),
      )
      spinner.position.set(13, height / 2)
      spinner.eventMode = 'none'
      button.addChild(spinner)
      this.contentLinkSpinners.push(spinner)
    }
    const alignment = resolveNodeTextHorizontalAlignment(node.label.textAlign, node.node_type === 'code' ? 'left' : 'center')
    const x = alignment === 'left' ? boundsLeft + 12 : alignment === 'right' ? boundsLeft + boundsWidth - width - 12 : boundsLeft + (boundsWidth - width) / 2
    button.position.set(Math.max(4, x), Math.max(4, node.height - height - 8))
    button.hitArea = new Rectangle(0, 0, width, height)
    button.eventMode = pending ? 'none' : 'static'
    button.cursor = pending ? 'default' : 'pointer'
    if (pending) {
      container.addChild(button)
      return
    }
    button.on('pointerdown', (event: FederatedPointerEvent) => {
      event.stopPropagation()
      drawBackground(true)
    })
    button.on('pointertap', (event: FederatedPointerEvent) => {
      event.stopPropagation()
      if (links.length > 1) {
        this.onOpenContentLinks?.(node.id, { x: event.global.x, y: event.global.y })
        return
      }
      if (!link || !openContentLink(link, (boardId, nodeId) => this.onOpenBoardReference?.(boardId, nodeId))) this.onOpenBoardReference?.(targetBoardId)
    })
    const hoverStatus = links.length > 1 ? `Choose from ${links.length} links` : `Open ${destination}`
    button.on('pointerover', () => {
      drawBackground(true)
      this.store.$status.set(hoverStatus)
    })
    button.on('pointerout', () => {
      drawBackground(false)
      if (this.store.$status.get() === hoverStatus) this.store.$status.set('')
    })
    container.addChild(button)
  }

  /** The fold chevron at the card's left edge (filled while open, quiet while folded) and a muted count on the right. */
  private addFoldBadge(container: Container, node: CanvasNode, fill: number) {
    const badge = this.foldPresentation.badges.get(node.id)
    if (!badge) return
    const accent = this.theme.primary
    const textColor = canvasNodeLabelColor(node, this.theme, fill)
    const size = FOLD_TOGGLE_SIZE
    // On a linked card the chip takes the bottom row, so the chevron lines up with the title above it.
    const hasChip = (node.payload.boardReference === true || contentLinks(node).length > 0) && nodeLinkDisplay(node) !== 'list'
    const titleArea = Math.min(64, node.height - (hasChip ? CONTENT_LINK_CONTROL_BOTTOM_INSET - 8 : 0))
    const top = Math.max(4, (titleArea - size) / 2)
    const toggle = new Container()
    const background = new Graphics()
    const drawBackground = (hovered = false) => {
      background.clear().roundRect(0, 0, size, size, 7)
      if (badge.folded) background.fill({ color: textColor, alpha: hovered ? .16 : .08 }).stroke({ color: textColor, width: 1, alpha: hovered ? .45 : .2 })
      else background.fill({ color: accent, alpha: hovered ? 1 : .92 })
    }
    drawBackground()
    const chevron = new Graphics()
    if (badge.folded) chevron.moveTo(11.5, 8.5).lineTo(17, 14).lineTo(11.5, 19.5)
    else chevron.moveTo(8.5, 11.5).lineTo(14, 17).lineTo(19.5, 11.5)
    chevron.stroke({ color: badge.folded ? textColor : canvasReadableTextColor(accent), width: 2, cap: 'round', join: 'round' })
    chevron.eventMode = 'none'
    toggle.addChild(background, chevron)
    toggle.position.set(FOLD_TOGGLE_INSET, top)
    toggle.hitArea = new Rectangle(-4, -4, size + 8, size + 8)
    toggle.eventMode = 'static'
    toggle.cursor = 'pointer'
    const count = `${badge.count} item${badge.count === 1 ? '' : 's'}`
    const hoverStatus = `${badge.folded ? 'Show' : 'Hide'} ${count}`
    toggle.on('pointerdown', (event: FederatedPointerEvent) => {
      event.stopPropagation()
      this.cancelPendingFoldToggle()
    })
    toggle.on('pointertap', (event: FederatedPointerEvent) => {
      event.stopPropagation()
      this.store.actions.toggleTreeFold(node.id)
    })
    toggle.on('pointerover', () => {
      drawBackground(true)
      this.store.$status.set(hoverStatus)
    })
    toggle.on('pointerout', () => {
      drawBackground(false)
      if (this.store.$status.get() === hoverStatus) this.store.$status.set('')
    })
    container.addChild(toggle)
    const countLabel = new Text({ text: count, style: new TextStyle({ fill: textColor, fontSize: 12, fontFamily: 'Archivo, system-ui, sans-serif', fontWeight: '500' }) })
    countLabel.anchor.set(1, .5)
    countLabel.position.set(node.width - 12, top + size / 2)
    countLabel.alpha = .62
    countLabel.eventMode = 'none'
    const maxCountWidth = FOLD_COUNT_ROOM - 12
    if (countLabel.width > maxCountWidth) countLabel.scale.set(maxCountWidth / countLabel.width)
    container.addChild(countLabel)
    if (clickFoldsCard(this.store.doc.board, node)) container.cursor = 'pointer'
  }

  private addContentLinkList(container: Container, node: CanvasNode, links: ReturnType<typeof contentLinks>, layout: LinkListLayout, textColour: number, textAlpha: number) {
    links.forEach((link, index) => {
      const row = layout.rows[index]
      if (!row) return
      const button = new Container()
      const background = new Graphics()
      const drawBackground = (hovered = false) => background.clear().roundRect(0, 0, row.width, row.height, 8)
        .fill({ color: textColour, alpha: hovered ? .14 : .07 })
        .stroke({ color: textColour, width: 1, alpha: hovered ? .4 : .18 })
      drawBackground()
      const arrow = new Text({ text: '↗', style: new TextStyle({ fill: textColour, fontSize: 13, fontFamily: 'Archivo, system-ui, sans-serif', fontWeight: '700' }) })
      arrow.anchor.set(1, .5)
      arrow.position.set(row.width - 12, row.height / 2)
      arrow.alpha = .7
      const title = String(link.label || 'Open link')
      const label = new Text({ text: title, style: new TextStyle({ fill: textColour, fontSize: 13, fontFamily: 'Archivo, system-ui, sans-serif', fontWeight: '600' }) })
      const maxLabelWidth = Math.max(20, row.width - 44)
      if (label.width > maxLabelWidth) {
        let shortened = title
        while (shortened.length > 1 && label.width > maxLabelWidth) {
          shortened = shortened.slice(0, -1).trimEnd()
          label.text = `${shortened}…`
        }
      }
      label.anchor.set(0, .5)
      label.position.set(12, row.height / 2)
      label.alpha = textAlpha
      for (const item of [background, arrow, label]) item.eventMode = 'none'
      button.addChild(background, label, arrow)
      button.position.set(row.x, row.y)
      button.hitArea = new Rectangle(0, 0, row.width, row.height)
      button.eventMode = 'static'
      button.cursor = 'pointer'
      button.on('pointerdown', (event: FederatedPointerEvent) => {
        event.stopPropagation()
        drawBackground(true)
      })
      button.on('pointertap', (event: FederatedPointerEvent) => {
        event.stopPropagation()
        openContentLink(link, (boardId, nodeId) => this.onOpenBoardReference?.(boardId, nodeId))
      })
      const status = `Open ${title}`
      button.on('pointerover', () => {
        drawBackground(true)
        this.store.$status.set(status)
      })
      button.on('pointerout', () => {
        drawBackground(false)
        if (this.store.$status.get() === status) this.store.$status.set('')
      })
      container.addChild(button)
    })
  }

  private contentLinksArePending(nodeId: string) {
    return this.snapshot.contentLinksDeferred?.includes(nodeId) === true
  }

  private addTitleBadge(container: Container, badge: CanvasTitleBadge, metrics: TitleBadgeMetrics, left: number, centerY: number, alpha: number) {
    const shape = new Graphics()
      .roundRect(left, centerY - metrics.height / 2, metrics.width, metrics.height, Math.min(metrics.radius, metrics.height / 2))
      .fill({ color: colorNumber(badge.fill, this.theme.primary), alpha })
    shape.eventMode = 'none'
    const textColour = colorNumber(badge.textColor, 0xffffff)
    const text = new Text({
      text: badge.text,
      style: new TextStyle({
        fill: textColour,
        fontSize: metrics.fontSize,
        fontFamily: 'Archivo, system-ui, sans-serif',
        fontWeight: '800',
        letterSpacing: badge.shape === 'pill' ? .6 : 0,
      }),
    })
    text.anchor.set(.5)
    text.position.set(left + metrics.width / 2, centerY)
    text.eventMode = 'none'
    text.alpha = alpha
    container.addChild(shape, text)
    this.addCanvasDomTextOverlay(text, {
      requestedFontSize: metrics.fontSize,
      requestedWidth: metrics.width,
      fill: textColour,
      fontFamily: 'Archivo',
      fontWeight: '800',
      textAlign: 'center',
      opacity: alpha,
    })
  }

  private addPresentationStatusBadge(container: Container, node: CanvasNode) {
    const status = presentationStatus(node)
    if (!status) return
    let badgeText = status.label
    const badgeLabel = new Text({
      text: badgeText,
      style: new TextStyle({
        fill: colorNumber(status.textColor, 0xffffff),
        fontSize: status.fontSize,
        fontFamily: 'Archivo, system-ui, sans-serif',
        fontWeight: '800',
        letterSpacing: .45,
      }),
    })
    const hasLinkControl = contentLinks(node).length > 0 || this.contentLinksArePending(node.id)
    const availableWidth = Math.max(24, node.width - (hasLinkControl ? CONTENT_LINK_CONTROL_RESERVED_WIDTH : 16))
    while (badgeText.length > 1 && badgeLabel.width > availableWidth - 18) {
      badgeText = `${badgeText.slice(0, -2).trimEnd()}…`
      badgeLabel.text = badgeText
    }
    const width = Math.min(availableWidth, Math.max(48, badgeLabel.width + 18))
    const height = Math.max(22, status.fontSize + 14)
    const badge = new Graphics().roundRect(0, 0, width, height, 7)
      .fill({ color: colorNumber(status.fill, this.theme.primary), alpha: .96 })
      .stroke({ color: colorNumber(status.stroke, 0xffffff), width: 1.2, alpha: .92 })
    badgeLabel.anchor.set(.5)
    badgeLabel.position.set(width / 2, height / 2)
    badge.eventMode = 'none'
    badgeLabel.eventMode = 'none'
    const group = new Container()
    const rightInset = status.placement === 'bottom-right' && hasLinkControl ? CONTENT_LINK_CONTROL_RESERVED_WIDTH : 8
    const left = status.placement.endsWith('right') ? Math.max(5, node.width - width - rightInset) : 8
    const top = status.placement.startsWith('top') ? 8 : Math.max(5, node.height - height - 8)
    group.position.set(left, top)
    group.hitArea = new Rectangle(0, 0, width, height)
    group.eventMode = this.readOnly || !this.nodeIsInteractive(node) ? 'none' : 'static'
    group.cursor = group.eventMode === 'static' ? 'pointer' : 'default'
    group.on('pointerdown', (event: FederatedPointerEvent) => event.stopPropagation())
    group.on('pointertap', (event: FederatedPointerEvent) => {
      event.stopPropagation()
      this.store.actions.setSelection([node.id])
      this.onEditPresentationStatus?.(node.id)
    })
    group.addChild(badge, badgeLabel)
    this.addCanvasDomTextOverlay(badgeLabel, {
      requestedFontSize: status.fontSize,
      requestedWidth: Math.max(1, badgeLabel.width),
      fill: colorNumber(status.textColor, 0xffffff),
      fontFamily: 'Archivo',
      fontWeight: '800',
      textAlign: 'center',
      opacity: 1,
    })
    if (badgeText !== status.label) this.attachCanvasLabelTooltip(group, node, status.label)
    container.addChild(group)
  }

  private dbmlNoteDetails(node: CanvasNode) {
    const tableNote = String(node.payload.dbmlNote || '')
    return `ABOUT THIS TABLE\n${dbmlNotes(tableNote)}`
  }

  private fitDbmlText(text: Text, width: number) {
    const source = text.text
    text.text = fitDbmlPreview(source, Math.max(0, width), (candidate) => {
      text.text = candidate
      return text.width
    })
    text.eventMode = 'none'
  }

  private hoverDbmlNotes(event: FederatedPointerEvent, node: CanvasNode, text: string) {
    if (this.drag || !this.nodeIsInteractive(node)) return
    const bounds = this.host.getBoundingClientRect()
    const title = node.node_type === 'dbmlTable'
      ? dbmlViewType(dbmlDatabaseForNode(this.store.doc.board, node)?.style.dbmlViewType) === 'conceptual'
        ? String(node.payload.dbmlTableName || node.label.text || 'Table')
        : String(node.payload.dbmlQualifiedName || node.label.text || 'Table')
      : String(node.label.text || 'Table group')
    const badges = node.node_type === 'dbmlTable' ? governanceBadges(node.payload.dbmlGovernance as DbmlTableGovernance | null, String(node.payload.dbmlEffectiveClassification || '')) : []
    const metadata = node.node_type === 'dbmlTable' ? governanceDetailsText(node.payload.dbmlGovernance as DbmlTableGovernance | null, String(node.payload.dbmlEffectiveClassification || '')) : ''
    const body = metadata && text.startsWith(`${metadata}\n\n`) ? text.slice(metadata.length + 2) : text
    this.dbmlNotesTooltip?.hover({ id: node.id, title, text: body, badges, x: event.clientX - bounds.left, y: event.clientY - bounds.top })
  }

  private dbmlNotesControl(node: CanvasNode, label: string, text: string, onClick?: () => void) {
    const button = new Container()
    button.hitArea = new Rectangle(0, 0, 20, 20)
    button.eventMode = 'static'
    button.cursor = onClick ? 'pointer' : 'help'
    button.on('pointerdown', (event: FederatedPointerEvent) => event.stopPropagation())
    button.on('pointertap', (event: FederatedPointerEvent) => { event.stopPropagation(); onClick?.() })
    button.on('pointermove', (event: FederatedPointerEvent) => this.hoverDbmlNotes(event, node, text))
    button.on('pointerover', (event: FederatedPointerEvent) => this.hoverDbmlNotes(event, node, text))
    button.on('pointerout', () => this.dbmlNotesTooltip?.leave())
    const glyph = new Text({ text: label, style: { fill: this.theme.foreground, fontFamily: 'Archivo, system-ui', fontSize: 15, fontWeight: '700' } })
    glyph.anchor.set(.5)
    glyph.position.set(10, 10)
    glyph.eventMode = 'none'
    const background = new Graphics()
    if (label === 'i') background.circle(10, 10, 8)
    else background.roundRect(0, 0, 20, 20, 5)
    background.fill({ color: this.theme.timelineCalendar, alpha: .96 }).stroke({ color: this.theme.timelineGrid, width: 1 })
    background.eventMode = 'none'
    button.addChild(background, glyph)
    return button
  }

  private dbmlMetadataTagsShown(node: CanvasNode) {
    const database = dbmlDatabaseForNode(this.store.doc.board, node)
    return Boolean(database && database.payload.dbmlShowMetadataTags !== false && node.payload.dbmlGovernance)
  }

  private dbmlMetadataIcon(badge: GovernanceBadgePresentation, size = 16) {
    const icon = new Container()
    icon.eventMode = 'none'
    const color = colorNumber(badge.color, this.theme.primary)
    const background = new Graphics().roundRect(0, 0, size, size, Math.max(4, size * .3))
      .fill({ color, alpha: .18 }).stroke({ color, width: 1, alpha: .9 })
    const glyph = new Graphics().svg(`<svg viewBox="0 0 24 24"><path d="${badge.iconPath}" fill="none" stroke="${badge.color}" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round"/></svg>`)
    const glyphSize = size - 5
    glyph.scale.set(glyphSize / 24)
    glyph.position.set((size - glyphSize) / 2, (size - glyphSize) / 2)
    glyph.eventMode = 'none'
    icon.addChild(background, glyph)
    return icon
  }

  private dbmlContractLabel(status?: string) {
    return status === 'source' ? 'Source' : status === 'enforced' ? 'Follows source'
      : status === 'independent' ? 'Compare only' : status === 'drift' ? 'Different' : ''
  }

  private dbmlMetadataIcons(node: CanvasNode) {
    if (!this.dbmlMetadataTagsShown(node)) return null
    const badges = governanceBadges(node.payload.dbmlGovernance as DbmlTableGovernance | null, String(node.payload.dbmlEffectiveClassification || ''))
    const icons = new Container()
    const width = badges.length * 20 + 4
    icons.position.set(node.width - 32 - width, 6)
    icons.hitArea = new Rectangle(0, 0, width, 22)
    icons.eventMode = 'static'
    icons.cursor = 'help'
    badges.forEach((badge, index) => {
      const icon = this.dbmlMetadataIcon(badge)
      icon.position.set(2 + index * 20, 2)
      icons.addChild(icon)
    })
    icons.on('pointerdown', (event: FederatedPointerEvent) => event.stopPropagation())
    icons.on('pointertap', (event: FederatedPointerEvent) => { event.stopPropagation(); this.openDbmlMetadata(node) })
    icons.on('pointerover', (event: FederatedPointerEvent) => this.hoverDbmlNotes(event, node, ''))
    icons.on('pointermove', (event: FederatedPointerEvent) => this.hoverDbmlNotes(event, node, ''))
    icons.on('pointerout', () => this.dbmlNotesTooltip?.leave())
    return icons
  }

  private openDbmlMetadata(node: CanvasNode) {
    const database = dbmlDatabaseForNode(this.store.doc.board, node)
    if (database) this.onOpenDbml?.(database.id, node.id, 'metadata')
  }

  private toggleDbmlTableNotes(tableId: string) {
    if (this.expandedDbmlTableIds.has(tableId)) this.expandedDbmlTableIds.delete(tableId)
    else this.expandedDbmlTableIds.add(tableId)
    this.requestRender()
  }

  // Expanded notes affect rendering and picking only, never board/layout dimensions.
  private dbmlRenderSize(node: CanvasNode) {
    const size = nodeVisualSize(node, this.snapshot, this.store.doc.board)
    if (node.node_type !== 'dbmlTable' || !this.expandedDbmlTableIds.has(node.id)) return size
    const conceptual = dbmlViewType(dbmlDatabaseForNode(this.store.doc.board, node)?.style.dbmlViewType) === 'conceptual'
    const text = conceptual ? dbmlNotes(node.payload.dbmlNote) : this.dbmlNoteDetails(node)
    const metrics = CanvasTextMetrics.measureText(text, new TextStyle({
      fontFamily: 'Archivo, system-ui', fontSize: 14, lineHeight: 22,
      wordWrap: true, breakWords: true, wordWrapWidth: Math.max(conceptual ? 20 : 80, node.width - 24),
    }))
    return { ...size, height: size.height + Math.ceil(metrics.height) + (conceptual ? 24 : 88) }
  }

  private drawConceptualDbmlTable(node: CanvasNode) {
    const baseHeight = dbmlConceptualTableHeight(node)
    const expanded = this.expandedDbmlTableIds.has(node.id)
    const fullNote = dbmlNotes(node.payload.dbmlNote)
    const details = expanded ? new Text({ text: fullNote, style: { fill: this.theme.foreground, fontFamily: 'Archivo, system-ui', fontSize: 14, lineHeight: 22, wordWrap: true, breakWords: true, wordWrapWidth: Math.max(20, node.width - 24) } }) : null
    if (details) details.eventMode = 'none'
    const height = baseHeight + (details ? details.height + 24 : 0)
    const selected = this.store.$selection.get().nodes.has(node.id)
    const diffStatus = this.store.$dbmlDiffStatuses.get()[node.id]
    const contractStatus = this.store.$dbmlContractStatuses.get()[node.id]
    const fill = this.theme.timelineLane
    const stroke = selected ? this.theme.selection : diffStatus === 'added' ? 0x22c55e : diffStatus === 'changed' ? 0xf59e0b : contractStatus === 'drift' ? 0xf59e0b : contractStatus === 'enforced' ? 0x22c55e : contractStatus === 'source' ? 0x27abaa : this.theme.timelineGrid
    const textColour = canvasNodeLabelColor(node, this.theme, fill)
    const title = new Text({ text: String(node.payload.dbmlTableName || node.label.text || 'Table'), style: { fill: textColour, fontFamily: 'Archivo, system-ui', fontSize: 14, fontWeight: '700' } })
    this.fitDbmlText(title, node.width - (this.dbmlMetadataTagsShown(node) ? 100 : 60))
    const docsButton = new Text({ text: expanded ? 'Hide Table docs' : 'Table docs', style: { fill: this.theme.accent, fontFamily: 'Archivo, system-ui', fontSize: 14, fontWeight: '700' } })
    docsButton.eventMode = 'static'
    docsButton.cursor = 'pointer'
    docsButton.on('pointerdown', (event: FederatedPointerEvent) => event.stopPropagation())
    docsButton.on('pointertap', (event: FederatedPointerEvent) => { event.stopPropagation(); this.toggleDbmlTableNotes(node.id) })
    const container = new Container()
    container.alpha = this.layerAlpha(node.layer_index)
    container.eventMode = this.nodeIsInteractive(node) ? 'static' : 'none'
    container.cursor = this.nodeIsInteractive(node) ? (node.locked ? 'not-allowed' : 'move') : 'default'
    container.on('pointerdown', (event) => this.onNodePointerDown(event, node))
    const surface = new Graphics()
    surface.eventMode = 'none'
    container.addChild(surface, title, docsButton)
    if (details) container.addChild(details)
    const metadataIcons = this.dbmlMetadataIcons(node)
    if (metadataIcons) container.addChild(metadataIcons)
    if (contractStatus) {
      const label = new Text({ text: this.dbmlContractLabel(contractStatus), style: { fill: this.theme.foreground, fontFamily: 'Archivo, system-ui', fontSize: 14, fontWeight: '700' } })
      label.anchor.set(1, 0)
      label.position.set(node.width - 10, 38)
      container.addChild(label)
    }
    const perspective = this.store.$camera.get().pitch < Math.PI / 2 - .02
    const elevation = this.nodeHeight(node)
    const updateAt = (x: number, y: number) => {
      surface.clear()
      if (perspective) {
        container.setFromMatrix(Matrix.IDENTITY)
        const projector = this.projector()
        const corners = [
          projector.project(x, y, elevation),
          projector.project(x + node.width, y, elevation),
          projector.project(x + node.width, y + height, elevation),
          projector.project(x, y + height, elevation),
        ]
        container.visible = corners.every((corner) => corner.visible)
        if (!container.visible) return
        ;(container.hitArea as Polygon).points = corners.flatMap((corner) => [corner.x, corner.y])
        surface.moveTo(corners[0].x, corners[0].y)
        for (let index = 1; index < corners.length; index += 1) surface.lineTo(corners[index].x, corners[index].y)
        surface.closePath().fill({ color: fill, alpha: .98 }).stroke({ color: stroke, width: selected || diffStatus ? 3 : 1.6 })
        const header = [
          projector.project(x, y, elevation),
          projector.project(x + node.width, y, elevation),
          projector.project(x + node.width, y + 4, elevation),
          projector.project(x, y + 4, elevation),
        ]
        surface.moveTo(header[0].x, header[0].y)
        for (let index = 1; index < header.length; index += 1) surface.lineTo(header[index].x, header[index].y)
        surface.closePath().fill({ color: colorNumber(node.payload.dbmlHeaderColor, this.theme.timelineHeader) })
        const positionText = (value: Text, offsetY: number) => {
          const matrix = projector.localMatrix(x + 12, y + offsetY, elevation)
          value.setFromMatrix(new Matrix(matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f))
        }
        positionText(title, 12)
        positionText(docsButton, 38)
        if (details) positionText(details, baseHeight + 12)
        if (metadataIcons) {
          const matrix = projector.localMatrix(x + metadataIcons.x, y + metadataIcons.y, elevation)
          metadataIcons.setFromMatrix(new Matrix(matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f))
        }
      } else {
        container.visible = true
        surface.roundRect(0, 0, node.width, height, 7)
          .fill({ color: fill, alpha: .98 })
          .stroke({ color: stroke, width: selected || diffStatus ? 3 : 1.6 })
        surface.roundRect(0, 0, node.width, 4, 2).fill({ color: colorNumber(node.payload.dbmlHeaderColor, this.theme.timelineHeader) })
        title.position.set(12, 12)
        docsButton.position.set(12, 38)
        if (details) details.position.set(12, baseHeight + 12)
        this.positionObject(container, x, y, elevation)
      }
    }
    container.hitArea = perspective ? new Polygon([]) : new Rectangle(0, 0, node.width, height)
    updateAt(node.x, node.y)
    this.content.addChild(container)
    if (perspective) this.projectedComponentCounts.dbml += 1
    this.liveNodeDisplays.set(node.id, {
      nodeId: node.id,
      parts: [container],
      selectedAtRender: selected,
      updateAt,
    })
  }


  private drawDbmlNode(node: CanvasNode) {
    if (node.node_type === 'dbmlTableGroup' && this.collapsedDbmlGroupIds.has(node.id)) node = { ...node, height: DBML_COLLAPSED_GROUP_HEIGHT }
    if (node.node_type === 'dbmlTable' && dbmlViewType(dbmlDatabaseForNode(this.store.doc.board, node)?.style.dbmlViewType) === 'conceptual') {
      this.drawConceptualDbmlTable(node)
      return
    }
    if (this.store.$camera.get().pitch < Math.PI / 2 - .02) {
      this.drawProjectedDbmlNode(node)
      return
    }
    const container = new Container()
    container.alpha = this.layerAlpha(node.layer_index)
    container.eventMode = this.nodeIsInteractive(node) ? 'static' : 'none'
    container.cursor = this.nodeIsInteractive(node) ? (node.locked ? 'not-allowed' : 'move') : 'default'
    container.on('pointerdown', (event) => this.onNodePointerDown(event, node))
    const selected = this.store.$selection.get().nodes.has(node.id)
    const isDatabase = node.node_type === 'dbmlDatabase'
    const isGroup = node.node_type === 'dbmlTableGroup'
    const expanded = node.node_type === 'dbmlTable' && this.expandedDbmlTableIds.has(node.id)
    const noteText = expanded ? new Text({ text: this.dbmlNoteDetails(node), style: { fill: this.theme.foreground, fontFamily: 'Archivo, system-ui', fontSize: 14, lineHeight: 22, wordWrap: true, breakWords: true, wordWrapWidth: Math.max(80, node.width - 24) } }) : null
    const renderHeight = node.height + (noteText ? noteText.height + 88 : 0)
    const diffStatus = node.node_type === 'dbmlTable' ? this.store.$dbmlDiffStatuses.get()[node.id] : undefined
    const contractStatus = node.node_type === 'dbmlTable' ? this.store.$dbmlContractStatuses.get()[node.id] : undefined
    const fill = isDatabase ? this.theme.timelineBackground : isGroup ? colorNumber(node.style.fill, this.theme.timelineBackground) : this.theme.timelineLane
    const stroke = selected ? this.theme.selection : diffStatus === 'added' ? 0x22c55e : diffStatus === 'changed' ? 0xf59e0b : contractStatus === 'drift' ? 0xf59e0b : contractStatus === 'enforced' ? 0x22c55e : contractStatus === 'source' ? 0x27abaa : isDatabase ? this.theme.primary : isGroup ? colorNumber(node.style.stroke, 0x6366f1) : this.theme.timelineGrid
    const textColour = canvasNodeLabelColor(node, this.theme, fill)
    const headerFill = isGroup
      ? colorNumber(node.style.headerFill, this.theme.timelineHeader)
      : colorNumber(node.payload.dbmlHeaderColor, this.theme.timelineHeader)
    const graphic = new Graphics()
    graphic.roundRect(0, 0, node.width, renderHeight, isDatabase ? 14 : 7)
      .fill({ color: fill, alpha: clampNodeOpacity(node.style.fillOpacity, isDatabase ? 0.86 : isGroup ? .54 : 0.98) })
      .stroke({ color: stroke, width: selected || diffStatus ? 3 : 1.6, alpha: selected || diffStatus ? .98 : .86 })
    const headerHeight = isDatabase ? DBML_DATABASE_HEADER_HEIGHT : isGroup ? DBML_TABLE_GROUP_HEADER_HEIGHT : DBML_TABLE_HEADER_HEIGHT
    graphic.roundRect(1.5, 1.5, Math.max(0, node.width - 3), headerHeight, isDatabase ? 12 : 6)
      .fill({ color: headerFill, alpha: isDatabase ? .96 : 1 })
    graphic.rect(1.5, headerHeight - 8, Math.max(0, node.width - 3), 10).fill({ color: headerFill, alpha: 1 })
    graphic.roundRect(0, 0, isDatabase ? node.width : 4, isDatabase ? 3 : headerHeight, 2).fill({ color: isGroup ? stroke : this.theme.primary, alpha: .95 })
    container.addChild(graphic)

    if (isDatabase) {
      const icon = new Graphics()
      icon.ellipse(0, 0, 11, 4).stroke({ color: this.theme.accent, width: 1.6 })
      icon.moveTo(-11, 0).lineTo(-11, 14).bezierCurveTo(-5, 19, 5, 19, 11, 14).lineTo(11, 0).stroke({ color: this.theme.accent, width: 1.6 })
      icon.ellipse(0, 7, 11, 4).stroke({ color: this.theme.accent, width: 1, alpha: .65 })
      icon.position.set(24, 15)
      container.addChild(icon)
      const name = new Text({ text: node.label.text || 'Database', style: { fill: textColour, fontFamily: 'Archivo, system-ui', fontSize: 16, fontWeight: '700' } })
      name.position.set(47, 10)
      const metadata = new Text({
        text: `${String(node.payload.dbmlDialect || 'generic')}  ·  ${Number(node.payload.dbmlTableCount) || 0} tables  ·  ${Number(node.payload.dbmlRelationshipCount) || 0} refs`,
        style: { fill: this.theme.foregroundMuted, fontFamily: 'Archivo, system-ui', fontSize: 9, fontWeight: '600' },
      })
      metadata.anchor.set(1, .5)
      metadata.position.set(node.width - 15, 25)
      container.addChild(name, metadata)
    } else if (isGroup) {
      const title = new Text({ text: node.label.text || 'Table group', style: { fill: textColour, fontFamily: 'Archivo, system-ui', fontSize: 12, fontWeight: '700' } })
      title.position.set(13, 7)
      const count = Array.isArray(node.payload.dbmlTableNames) ? node.payload.dbmlTableNames.length : 0
      const collapsed = this.collapsedDbmlGroupIds.has(node.id)
      const metadata = new Text({ text: `${collapsed ? '▸  ' : ''}${count} table${count === 1 ? '' : 's'}`, style: { fill: this.theme.foregroundMuted, fontFamily: 'Archivo, system-ui', fontSize: 9, fontWeight: '600' } })
      metadata.anchor.set(1, 0)
      metadata.position.set(node.width - 12, 9)
      this.fitDbmlText(metadata, node.width - 60)
      this.fitDbmlText(title, node.width - metadata.width - 62)
      const info = this.dbmlNotesControl(node, 'i', dbmlNotes(node.payload.dbmlGroupNote, 'group'))
      info.position.set(17 + title.width, 5)
      container.addChild(title, info, metadata)
    } else {
      const title = new Text({ text: node.label.text || 'public.table', style: { fill: textColour, fontFamily: 'Archivo, system-ui', fontSize: 14, fontWeight: '700' } })
      this.fitDbmlText(title, node.width - 48 - (this.dbmlMetadataTagsShown(node) ? 48 : 0))
      title.position.set(13, 8)
      container.addChild(title)
      const metadataIcons = this.dbmlMetadataIcons(node)
      if (metadataIcons) container.addChild(metadataIcons)
      const expandButton = this.dbmlNotesControl(
        node,
        expanded ? '−' : '+',
        this.dbmlNoteDetails(node),
        () => this.toggleDbmlTableNotes(node.id),
      )
      expandButton.position.set(node.width - 27, 5)
      container.addChild(expandButton)
      const columns = Array.isArray(node.payload.dbmlColumns) ? node.payload.dbmlColumns as DbmlColumn[] : []
      const visibleColumns = columns.length ? columns : [{ name: 'No columns', dataType: '', primaryKey: false, notNull: false, unique: false, increment: false, defaultValue: '', note: '', checks: [], sourcePartialName: '' }]
      visibleColumns.forEach((column, index) => {
        const y = DBML_TABLE_HEADER_HEIGHT + index * DBML_TABLE_ROW_HEIGHT
        if (index % 2 === 1) container.addChild(new Graphics().rect(1.5, y, node.width - 3, DBML_TABLE_ROW_HEIGHT).fill({ color: this.theme.timelineLaneAlt, alpha: .92 }))
        const key = new Text({ text: column.primaryKey ? '◆' : column.unique ? '◇' : '·', style: { fill: column.primaryKey ? this.theme.warning : this.theme.foregroundMuted, fontSize: 14, fontWeight: '700' } })
        key.position.set(9, y + 4)
        const name = new Text({ text: column.name, style: { fill: textColour, fontFamily: 'Archivo, system-ui', fontSize: 14, fontWeight: column.primaryKey ? '700' : '600' } })
        this.fitDbmlText(name, node.width * .55 - 27)
        name.position.set(27, y + 4)
        const type = new Text({ text: column.dataType, style: { fill: this.theme.foregroundMuted, fontFamily: 'ui-monospace, SFMono-Regular, monospace', fontSize: 14 } })
        this.fitDbmlText(type, node.width * .45 - 10)
        type.anchor.set(1, 0)
        type.position.set(node.width - 10, y + 4)
        container.addChild(key, name, type)
      })
      const rows = Array.isArray(node.payload.dbmlExampleRows) ? node.payload.dbmlExampleRows as DbmlExampleRow[] : []
      const footerY = Math.max(DBML_TABLE_HEADER_HEIGHT, node.height - DBML_TABLE_FOOTER_HEIGHT)
      container.addChild(new Graphics().rect(1.5, footerY, node.width - 3, DBML_TABLE_FOOTER_HEIGHT - 1).fill({ color: this.theme.timelineCalendar, alpha: .98 }).moveTo(1.5, footerY).lineTo(node.width - 1.5, footerY).stroke({ color: this.theme.timelineGrid, width: 1 }))
      const footerLabel = new Text({ text: 'Table docs', style: { fill: this.theme.accent, fontFamily: 'Archivo, system-ui', fontSize: 14, fontWeight: '700' } })
      footerLabel.position.set(10, footerY + 2)
      footerLabel.eventMode = 'static'
      footerLabel.cursor = 'pointer'
      footerLabel.on('pointerdown', (event: FederatedPointerEvent) => event.stopPropagation())
      footerLabel.on('pointertap', (event: FederatedPointerEvent) => { event.stopPropagation(); this.toggleDbmlTableNotes(node.id) })
      container.addChild(footerLabel)
      if (contractStatus) {
        const contractLabel = new Text({ text: this.dbmlContractLabel(contractStatus), style: { fill: this.theme.foreground, fontFamily: 'Archivo, system-ui', fontSize: 14, fontWeight: '700' } })
        contractLabel.anchor.set(1, 0)
        contractLabel.position.set(node.width - 10, footerY + 2)
        container.addChild(contractLabel)
      }
      if (noteText) {
        container.addChild(new Graphics().moveTo(1.5, node.height).lineTo(node.width - 1.5, node.height).stroke({ color: this.theme.timelineGrid, width: 1 }))
        const heading = new Text({ text: 'TABLE DETAILS', style: { fill: this.theme.accent, fontFamily: 'Archivo, system-ui', fontSize: 13, fontWeight: '700' } })
        heading.position.set(11, node.height + 9)
        noteText.position.set(11, node.height + 32)
        container.addChild(heading, noteText)
        const examplesButton = new Graphics().roundRect(0, 0, node.width - 22, 34, 5).fill({ color: this.theme.timelineHeader, alpha: .98 }).stroke({ color: this.theme.primary, width: 1 })
        examplesButton.position.set(11, renderHeight - 43)
        examplesButton.eventMode = 'static'
        examplesButton.cursor = 'pointer'
        examplesButton.on('pointerdown', (event: FederatedPointerEvent) => event.stopPropagation())
        examplesButton.on('pointertap', (event: FederatedPointerEvent) => { event.stopPropagation(); this.onOpenDbmlTableInstances?.(node.id) })
        const buttonLabel = new Text({ text: `View examples (${rows.length})`, style: { fill: textColour, fontFamily: 'Archivo, system-ui', fontSize: 13, fontWeight: '700' } })
        buttonLabel.eventMode = 'none'
        buttonLabel.anchor.set(.5, .5)
        buttonLabel.position.set((node.width - 22) / 2, 17)
        examplesButton.addChild(buttonLabel)
        container.addChild(examplesButton)
      }
    }
    if (selected && !node.locked && isDatabase) {
      this.addResizeHandles(container, node)
    }
    this.positionObject(container, node.x, node.y, this.nodeHeight(node))
    this.content.addChild(container)
    if (node.node_type === 'dbmlTable') this.liveNodeDisplays.set(node.id, {
      nodeId: node.id,
      parts: [container],
      selectedAtRender: selected,
      updateAt: (x, y) => this.positionObject(container, x, y, this.nodeHeight(node)),
    })
  }

  /** Render DBML surfaces as true four-corner projective geometry in 3D.
   *
   * A single affine transform is only tangent to a perspective plane and made
   * wide database containers visibly shear. Geometry is therefore projected
   * edge-by-edge; text receives a local camera basis at its own world point so
   * rows also scale with depth. This keeps the renderer immediate-mode and
   * avoids allocating a RenderTexture for every table on large schemas.
   */
  private drawProjectedDbmlNode(node: CanvasNode) {
    const container = new Container()
    container.alpha = this.layerAlpha(node.layer_index)
    container.eventMode = this.nodeIsInteractive(node) ? 'static' : 'none'
    container.cursor = this.nodeIsInteractive(node) ? (node.locked ? 'not-allowed' : 'move') : 'default'
    const infoHitArea = new Polygon([])
    let infoX = 0
    const expandHitArea = new Polygon([])
    const examplesHitArea = new Polygon([])
    const metadataHitArea = new Polygon([])
    const metadataIconsHitArea = new Polygon([])
    container.on('pointerdown', (event) => {
      const point = container.toLocal(event.global)
      if (infoHitArea.contains(point.x, point.y) || expandHitArea.contains(point.x, point.y) || examplesHitArea.contains(point.x, point.y) || metadataHitArea.contains(point.x, point.y) || metadataIconsHitArea.contains(point.x, point.y)) { event.stopPropagation(); return }
      this.onNodePointerDown(event, node)
    })
    container.on('pointertap', (event) => {
      const point = container.toLocal(event.global)
      if (infoHitArea.contains(point.x, point.y)) { event.stopPropagation(); return }
      if (expandHitArea.contains(point.x, point.y)) { event.stopPropagation(); this.toggleDbmlTableNotes(node.id) }
      else if (metadataIconsHitArea.contains(point.x, point.y)) { event.stopPropagation(); this.openDbmlMetadata(node) }
      else if (metadataHitArea.contains(point.x, point.y)) { event.stopPropagation(); this.toggleDbmlTableNotes(node.id) }
      else if (examplesHitArea.contains(point.x, point.y)) { event.stopPropagation(); this.onOpenDbmlTableInstances?.(node.id) }
    })
    container.on('pointermove', (event: FederatedPointerEvent) => {
      const point = container.toLocal(event.global)
      const info = infoHitArea.contains(point.x, point.y)
      const expand = expandHitArea.contains(point.x, point.y)
      const metadataIcons = metadataIconsHitArea.contains(point.x, point.y)
      container.cursor = info || metadataIcons ? 'help' : expand || metadataHitArea.contains(point.x, point.y) ? 'pointer' : node.locked ? 'not-allowed' : 'move'
      if (info) this.hoverDbmlNotes(event, node, dbmlNotes(node.payload.dbmlGroupNote, 'group'))
      else if (expand) this.hoverDbmlNotes(event, node, this.dbmlNoteDetails(node))
      else if (metadataIcons) this.hoverDbmlNotes(event, node, '')
      else this.dbmlNotesTooltip?.leave()
    })
    container.on('pointerout', () => this.dbmlNotesTooltip?.leave())
    const selected = this.store.$selection.get().nodes.has(node.id)
    const height = this.nodeHeight(node)
    const isDatabase = node.node_type === 'dbmlDatabase'
    const isGroup = node.node_type === 'dbmlTableGroup'
    const expanded = node.node_type === 'dbmlTable' && this.expandedDbmlTableIds.has(node.id)
    const noteText = expanded ? new Text({ text: this.dbmlNoteDetails(node), style: { fill: this.theme.foreground, fontFamily: 'Archivo, system-ui', fontSize: 14, lineHeight: 22, wordWrap: true, breakWords: true, wordWrapWidth: Math.max(80, node.width - 24) } }) : null
    const renderHeight = node.height + (noteText ? noteText.height + 88 : 0)
    const diffStatus = node.node_type === 'dbmlTable' ? this.store.$dbmlDiffStatuses.get()[node.id] : undefined
    const contractStatus = node.node_type === 'dbmlTable' ? this.store.$dbmlContractStatuses.get()[node.id] : undefined
    const fill = isDatabase ? this.theme.timelineBackground : isGroup ? colorNumber(node.style.fill, this.theme.timelineBackground) : this.theme.timelineLane
    const stroke = selected ? this.theme.selection : diffStatus === 'added' ? 0x22c55e : diffStatus === 'changed' ? 0xf59e0b : contractStatus === 'drift' ? 0xf59e0b : contractStatus === 'enforced' ? 0x22c55e : contractStatus === 'source' ? 0x27abaa : isDatabase ? this.theme.primary : isGroup ? colorNumber(node.style.stroke, 0x6366f1) : this.theme.timelineGrid
    const headerHeight = isDatabase ? DBML_DATABASE_HEADER_HEIGHT : isGroup ? DBML_TABLE_GROUP_HEADER_HEIGHT : DBML_TABLE_HEADER_HEIGHT
    const surface = new Graphics()
    surface.eventMode = 'none'
    container.addChild(surface)
    // Projected DBML children intentionally do not participate in Pixi's
    // event traversal. Give the identity-space parent the exact projected
    // table plane as a hit area so a selection-triggered detail rebuild does
    // not turn the table (or structural DBML surface) non-interactive.
    const projectedHitArea = new Polygon([])
    container.hitArea = projectedHitArea

    const badgePlacements: Array<{ left: number; top: number; width: number; color: number }> = []
    const displayPlacements: Array<{ display: Container; offsetX: number; offsetY: number }> = []
    const addDisplay = (display: Container, offsetX: number, offsetY: number) => {
      display.eventMode = 'none'
      container.addChild(display)
      displayPlacements.push({ display, offsetX, offsetY })
    }
    const addText = (text: Text, offsetX: number, offsetY: number) => {
      addDisplay(text, offsetX, offsetY)
    }
    if (isDatabase) {
      addText(new Text({ text: `◉  ${node.label.text || 'Database'}`, style: { fill: canvasNodeLabelColor(node, this.theme, fill), fontFamily: 'Archivo, system-ui', fontSize: 16, fontWeight: '700' } }), 14, 10)
      const metadata = new Text({
        text: `${String(node.payload.dbmlDialect || 'generic')}  ·  ${Number(node.payload.dbmlTableCount) || 0} tables  ·  ${Number(node.payload.dbmlRelationshipCount) || 0} refs`,
        style: { fill: this.theme.foregroundMuted, fontFamily: 'Archivo, system-ui', fontSize: 9, fontWeight: '600' },
      })
      metadata.anchor.set(1, 0)
      addText(metadata, node.width - 15, 15)
    } else if (isGroup) {
      const count = Array.isArray(node.payload.dbmlTableNames) ? node.payload.dbmlTableNames.length : 0
      const collapsed = this.collapsedDbmlGroupIds.has(node.id)
      const metadata = new Text({ text: `${collapsed ? '▸  ' : ''}${count} table${count === 1 ? '' : 's'}`, style: { fill: this.theme.foregroundMuted, fontFamily: 'Archivo, system-ui', fontSize: 9, fontWeight: '600' } })
      const title = new Text({ text: node.label.text || 'Table group', style: { fill: canvasNodeLabelColor(node, this.theme, fill), fontFamily: 'Archivo, system-ui', fontSize: 12, fontWeight: '700' } })
      this.fitDbmlText(metadata, node.width - 60)
      this.fitDbmlText(title, node.width - metadata.width - 62)
      addText(title, 13, 7)
      infoX = 17 + title.width
      const info = new Text({ text: 'i', style: { fill: this.theme.foreground, fontFamily: 'Archivo, system-ui', fontSize: 15, fontWeight: '700' } })
      info.anchor.set(.5)
      addText(info, infoX + 10, 15)
      metadata.anchor.set(1, 0)
      addText(metadata, node.width - 12, 9)
    } else {
      const tableTitle = new Text({ text: node.label.text || 'public.table', style: { fill: canvasNodeLabelColor(node, this.theme, fill), fontFamily: 'Archivo, system-ui', fontSize: 14, fontWeight: '700' } })
      this.fitDbmlText(tableTitle, node.width - 48 - (this.dbmlMetadataTagsShown(node) ? 48 : 0))
      addText(tableTitle, 13, 8)
      if (this.dbmlMetadataTagsShown(node)) {
        const badges = governanceBadges(node.payload.dbmlGovernance as DbmlTableGovernance | null, String(node.payload.dbmlEffectiveClassification || ''))
        badges.forEach((badge, index) => addDisplay(this.dbmlMetadataIcon(badge), node.width - 83 + index * 20, 7))
      }
      const expandLabel = new Text({ text: expanded ? '−' : '+', style: { fill: canvasNodeLabelColor(node, this.theme, fill), fontFamily: 'Archivo, system-ui', fontSize: 15, fontWeight: '700' } })
      expandLabel.anchor.set(.5, .5)
      addText(expandLabel, node.width - 17, 15)
      const columns = Array.isArray(node.payload.dbmlColumns) ? node.payload.dbmlColumns as DbmlColumn[] : []
      const visibleColumns = columns.length ? columns : [{ name: 'No columns', dataType: '', primaryKey: false, notNull: false, unique: false, increment: false, defaultValue: '', note: '', checks: [], sourcePartialName: '' }]
      visibleColumns.forEach((column, index) => {
        const rowTop = DBML_TABLE_HEADER_HEIGHT + index * DBML_TABLE_ROW_HEIGHT
        const key = new Text({ text: column.primaryKey ? '◆' : column.unique ? '◇' : '·', style: { fill: column.primaryKey ? this.theme.warning : this.theme.foregroundMuted, fontSize: 14, fontWeight: '700' } })
        addText(key, 9, rowTop + 4)
        const name = new Text({ text: column.name, style: { fill: canvasNodeLabelColor(node, this.theme, fill), fontFamily: 'Archivo, system-ui', fontSize: 14, fontWeight: column.primaryKey ? '700' : '600' } })
        this.fitDbmlText(name, node.width * .55 - 27)
        addText(name, 27, rowTop + 4)
        const type = new Text({ text: column.dataType, style: { fill: this.theme.foregroundMuted, fontFamily: 'ui-monospace, SFMono-Regular, monospace', fontSize: 14 } })
        this.fitDbmlText(type, node.width * .45 - 10)
        type.anchor.set(1, 0)
        addText(type, node.width - 10, rowTop + 4)
      })
      const footerY = Math.max(DBML_TABLE_HEADER_HEIGHT, node.height - DBML_TABLE_FOOTER_HEIGHT)
      const rows = Array.isArray(node.payload.dbmlExampleRows) ? node.payload.dbmlExampleRows as DbmlExampleRow[] : []
      addText(new Text({ text: 'Table docs', style: { fill: this.theme.accent, fontFamily: 'Archivo, system-ui', fontSize: 14, fontWeight: '700' } }), 10, footerY + 2)
      if (contractStatus) {
        const contractLabel = new Text({ text: this.dbmlContractLabel(contractStatus), style: { fill: this.theme.foreground, fontFamily: 'Archivo, system-ui', fontSize: 14, fontWeight: '700' } })
        contractLabel.anchor.set(1, 0)
        addText(contractLabel, node.width - 10, footerY + 2)
      }
      if (noteText) {
        addText(new Text({ text: 'TABLE DETAILS', style: { fill: this.theme.accent, fontFamily: 'Archivo, system-ui', fontSize: 13, fontWeight: '700' } }), 11, node.height + 9)
        addText(noteText, 11, node.height + 32)
        const buttonLabel = new Text({ text: `View examples (${rows.length})`, style: { fill: canvasNodeLabelColor(node, this.theme, fill), fontFamily: 'Archivo, system-ui', fontSize: 13, fontWeight: '700' } })
        buttonLabel.anchor.set(.5, .5)
        addText(buttonLabel, node.width / 2, renderHeight - 26)
      }
    }

    const updateAt = (x: number, y: number) => {
      // Projected DBML geometry and text already use screen-space coordinates.
      // Reparenting out of a transformed scene must therefore reset the parent
      // before the projection is redrawn for the current camera.
      container.setFromMatrix(Matrix.IDENTITY)
      surface.clear()
      const projector = this.projector()
      const traceRect = (left: number, top: number, right: number, bottom: number) => {
        const corners = [
          projector.project(left, top, height),
          projector.project(right, top, height),
          projector.project(right, bottom, height),
          projector.project(left, bottom, height),
        ]
        if (!corners.every((corner) => corner.visible)) return null
        surface.moveTo(corners[0].x, corners[0].y)
        for (let index = 1; index < corners.length; index += 1) surface.lineTo(corners[index].x, corners[index].y)
        surface.closePath()
        return corners
      }
      const hitCorners = traceRect(x, y, x + node.width, y + renderHeight)
      const visible = Boolean(hitCorners)
      container.visible = visible
      if (!hitCorners) return false
      projectedHitArea.points = hitCorners.flatMap((point) => [point.x, point.y])
      const controlCorners = [
        projector.project(x + node.width - 27, y + 5, height),
        projector.project(x + node.width - 7, y + 5, height),
        projector.project(x + node.width - 7, y + 25, height),
        projector.project(x + node.width - 27, y + 25, height),
      ]
      expandHitArea.points = !isDatabase && !isGroup && controlCorners.every((point) => point.visible) ? controlCorners.flatMap((point) => [point.x, point.y]) : []
      if (!isDatabase && !isGroup && this.dbmlMetadataTagsShown(node)) {
        const left = node.width - 79 - 4
        const corners = [projector.project(x + left, y + 4, height), projector.project(x + left + 42, y + 4, height), projector.project(x + left + 42, y + 27, height), projector.project(x + left, y + 27, height)]
        metadataIconsHitArea.points = corners.every((point) => point.visible) ? corners.flatMap((point) => [point.x, point.y]) : []
      } else metadataIconsHitArea.points = []
      surface.fill({ color: fill, alpha: clampNodeOpacity(node.style.fillOpacity, isDatabase ? .86 : isGroup ? .54 : .98) })
        .stroke({ color: stroke, width: selected || diffStatus ? 3 : 1.6, alpha: selected || diffStatus ? .98 : .86 })
      if (traceRect(x, y, x + node.width, y + headerHeight)) {
        surface.fill({ color: isGroup ? colorNumber(node.style.headerFill, this.theme.timelineHeader) : colorNumber(node.payload.dbmlHeaderColor, this.theme.timelineHeader), alpha: .98 })
      }
      if (isGroup) {
        const ring = Array.from({ length: 16 }, (_, index) => {
          const angle = index * Math.PI / 8
          return projector.project(x + infoX + 10 + Math.cos(angle) * 8, y + 15 + Math.sin(angle) * 8, height)
        })
        if (ring.every((point) => point.visible)) {
          surface.moveTo(ring[0].x, ring[0].y)
          for (const point of ring.slice(1)) surface.lineTo(point.x, point.y)
          surface.closePath().fill({ color: this.theme.timelineCalendar, alpha: .96 }).stroke({ color: this.theme.timelineGrid, width: 1 })
        }
        const hit = [projector.project(x + infoX, y + 5, height), projector.project(x + infoX + 20, y + 5, height), projector.project(x + infoX + 20, y + 25, height), projector.project(x + infoX, y + 25, height)]
        infoHitArea.points = hit.every((point) => point.visible) ? hit.flatMap((point) => [point.x, point.y]) : []
      }
      if (!isDatabase && !isGroup) {
        if (traceRect(x + node.width - 27, y + 5, x + node.width - 7, y + 25)) {
          surface.fill({ color: this.theme.timelineCalendar, alpha: .96 }).stroke({ color: this.theme.timelineGrid, width: 1 })
        }
        const columns = Array.isArray(node.payload.dbmlColumns) ? node.payload.dbmlColumns as DbmlColumn[] : []
        const rowCount = Math.max(1, columns.length)
        for (let index = 1; index < rowCount; index += 2) {
          const rowTop = y + DBML_TABLE_HEADER_HEIGHT + index * DBML_TABLE_ROW_HEIGHT
          if (traceRect(x, rowTop, x + node.width, rowTop + DBML_TABLE_ROW_HEIGHT)) {
            surface.fill({ color: this.theme.timelineLaneAlt, alpha: .92 })
          }
        }
        const footerY = y + Math.max(DBML_TABLE_HEADER_HEIGHT, node.height - DBML_TABLE_FOOTER_HEIGHT)
        const metadataCorners = traceRect(x, footerY, x + node.width, y + node.height)
        metadataHitArea.points = metadataCorners ? metadataCorners.flatMap((point) => [point.x, point.y]) : []
        if (metadataCorners) surface.fill({ color: this.theme.timelineCalendar, alpha: .98 })
        for (const badge of badgePlacements) {
          if (traceRect(x + badge.left, y + badge.top, x + badge.left + badge.width, y + badge.top + 20)) surface.fill({ color: badge.color, alpha: .14 }).stroke({ color: badge.color, width: 1, alpha: .6 })
        }
        if (noteText) {
          if (traceRect(x, y + node.height, x + node.width, y + renderHeight)) {
            surface.fill({ color: this.theme.timelineLaneAlt, alpha: .98 })
          }
          const buttonTop = y + renderHeight - 43
          const buttonCorners = [
            projector.project(x + 11, buttonTop, height),
            projector.project(x + node.width - 11, buttonTop, height),
            projector.project(x + node.width - 11, buttonTop + 34, height),
            projector.project(x + 11, buttonTop + 34, height),
          ]
          examplesHitArea.points = buttonCorners.every((point) => point.visible) ? buttonCorners.flatMap((point) => [point.x, point.y]) : []
          if (traceRect(x + 11, buttonTop, x + node.width - 11, buttonTop + 34)) {
            surface.fill({ color: this.theme.timelineHeader, alpha: .98 }).stroke({ color: this.theme.primary, width: 1 })
          }
        }
      }
      for (const placement of displayPlacements) {
        placement.display.visible = true
        const matrix = projector.localMatrix(x + placement.offsetX, y + placement.offsetY, height)
        placement.display.setFromMatrix(new Matrix(matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f))
      }
      return true
    }
    if (!updateAt(node.x, node.y)) {
      container.destroy({ children: true })
      return
    }
    this.projectedComponentCounts.dbml += 1
    this.content.addChild(container)
    if (selected && !node.locked && isDatabase) {
      this.addProjectedResizeHandles(node, height)
    }
    if (node.node_type === 'dbmlTable') this.liveNodeDisplays.set(node.id, {
      nodeId: node.id,
      parts: [container],
      selectedAtRender: selected,
      updateAt: (x, y) => { updateAt(x, y) },
    })
  }

  private imageTexture(src: string): Texture | null {
    const texture = this.imageTextures.get(src)
    if (texture) return texture
    if (this.imageTextureLoads.has(src) || this.failedImageTextures.has(src)) return null
    const load = Assets.load<Texture>(src).then((loaded) => {
      this.imageTextureLoads.delete(src)
      if (this.disposed) return
      this.imageTextures.set(src, loaded)
      this.requestRender()
    }).catch(() => {
      this.imageTextureLoads.delete(src)
      this.failedImageTextures.add(src)
    })
    this.imageTextureLoads.set(src, load)
    return null
  }

  private beginBpmnPoolDrag(event: FederatedPointerEvent, node: CanvasNode, handle: Container) {
    if (event.button === 0 && (event.ctrlKey || event.metaKey || event.shiftKey)) { this.onNodePointerDown(event, node); return }
    event.stopPropagation()
    if (event.button !== 0 || node.locked || !this.nodeIsInteractive(node) || this.store.$tool.get() !== 'select') return
    const poolSession = createBpmnPoolReorderSession(this.store.doc.board, node.id)
    if (!poolSession) return
    const nodeMoveSession = this.createBpmnPoolLiveMoveSession(poolSession)
    if (!nodeMoveSession) return
    const world = this.screenToWorld(event.global, this.nodeSurfaceHeight(node))
    const nodeMoveBaseline = this.captureNodeDragBaseline(nodeMoveSession)
    this.pinnedBpmnLaneTooltipId = null
    this.bpmnLaneTooltip.clear()
    this.drag = {
      kind: 'bpmn-pool', id: node.id, origin: world.clone(), startX: node.x, startY: node.y,
      source: handle,
      originGlobalX: event.global.x,
      originGlobalY: event.global.y,
      targetPoolIndex: poolSession.sourceIndex,
      dragPlaneHeight: this.nodeSurfaceHeight(node),
      nodeStarts: [{ id: node.id, x: node.x, y: node.y }],
      nodeMoveSession,
      nodeMoveSessionRevision: this.store.$revision.get(),
      nodeMoveBaseline,
      nodeMoveBaselineRevision: this.store.$revision.get(),
      nodeMoveIncidentEdges: this.nodeDragIncidentEdges(nodeMoveSession.incidentEdgeIds),
      nodeDragOrderRanks: this.nodeDragOrderRanks(nodeMoveSession.liveNodeIds),
      nodeDragVisualMode: 'none',
      nodeDragVisualModeResolved: false,
      nodeDragLiveActivated: false,
      nodeDragFallbackReason: 'none',
      bpmnPoolReorderSession: poolSession,
    }
    this.store.actions.setSelection([node.id])
    handle.cursor = 'grabbing'
  }

  private beginBpmnLaneDrag(event: FederatedPointerEvent, node: CanvasNode, handle: Container) {
    if (event.button === 0 && (event.ctrlKey || event.metaKey || event.shiftKey)) { this.onNodePointerDown(event, node); return }
    event.stopPropagation()
    if (event.button !== 0 || node.locked || !this.nodeIsInteractive(node) || this.store.$tool.get() !== 'select') return
    const parent = node.parent_node_id ? this.store.doc.board.nodes[node.parent_node_id] : null
    if (!parent) return
    const laneSession = createBpmnLaneReorderSession(this.store.doc.board, node.id)
    if (!laneSession) return
    const nodeMoveSession = this.createBpmnLaneLiveMoveSession(laneSession)
    if (!nodeMoveSession) return
    const world = this.screenToWorld(event.global, this.nodeSurfaceHeight(node))
    const nodeMoveBaseline = this.captureNodeDragBaseline(nodeMoveSession)
    this.drag = {
      kind: 'bpmn-lane', id: node.id, origin: world.clone(), startX: node.x, startY: node.y,
      source: handle,
      originGlobalX: event.global.x,
      originGlobalY: event.global.y,
      targetLaneIndex: laneSession.sourceIndex,
      targetBpmnParentId: parent.id,
      targetBpmnUsesStructuralPlacement: false,
      dragPlaneHeight: this.nodeSurfaceHeight(node),
      nodeStarts: [{ id: node.id, x: node.x, y: node.y }],
      nodeMoveSession,
      nodeMoveSessionRevision: this.store.$revision.get(),
      nodeMoveBaseline,
      nodeMoveBaselineRevision: this.store.$revision.get(),
      nodeMoveIncidentEdges: this.nodeDragIncidentEdges(nodeMoveSession.incidentEdgeIds),
      nodeDragOrderRanks: this.nodeDragOrderRanks(nodeMoveSession.liveNodeIds),
      nodeDragVisualMode: 'none',
      nodeDragVisualModeResolved: false,
      nodeDragLiveActivated: false,
      nodeDragFallbackReason: 'none',
      bpmnLaneReorderSession: laneSession,
    }
    this.store.actions.setSelection([node.id])
    handle.cursor = 'grabbing'
  }

  /**
   * Lane labels live in a screen-space overlay so they remain horizontal and
   * readable while a wide lane is panned underneath them.
   */
  private drawBpmnStickyLaneHeaders() {
    this.stickyLaneHeaders.removeChildren().forEach((child) => child.destroy({ children: true }))
    const poolContainerExtensions = new Graphics()
    poolContainerExtensions.eventMode = 'none'
    this.bpmnPoolContainerExtensionGraphic = poolContainerExtensions
    this.stickyLaneHeaders.addChild(poolContainerExtensions)
    this.bpmnStickyLaneHeaderBounds.clear()
    this.bpmnStickyPoolHeaderBounds.clear()
    this.bpmnCollapsedPoolDragHandleBounds.clear()
    this.bpmnStickyLaneHeaderUpdaters.clear()
    const board = this.store.doc.board

    // A participant label is a single rotated strip spanning its direct lanes.
    // It shares the screen-space layer with the lane badges so the two labels
    // remain attached while the canvas moves underneath them.
    for (const id of board.order) {
      const node = board.nodes[id]
      const lanes = node && bpmnNodeSupportsStickyPoolStrip(node.node_type)
        ? directBpmnLanes(board, node.id)
        : []
      const collapsedPool = node?.node_type === 'bpmnPool' && lanes.length === 0
      if (!node || (!lanes.length && !collapsedPool) || node.hidden || isCanvasLayerHidden(board, node.layer_index)) continue
      const rail = new Container()
      rail.alpha = this.layerAlpha(node.layer_index)
      rail.eventMode = this.nodeIsInteractive(node) ? 'passive' : 'none'
      const background = new Graphics()
      background.eventMode = 'static'
      background.on('pointerdown', (event: FederatedPointerEvent) => {
        event.stopPropagation()
        this.onNodePointerDown(event, node)
      })
      const fill = bpmnHeaderFillColor(node, this.theme)
      const defaultStroke = colorNumber(node.style.stroke, 0x94a3b8)
      const fullText = bpmnParticipantBoundaryLabel(node)
      const label = new Text({
        text: fullText,
        style: new TextStyle({
          fill: bpmnHeaderTextColor(node, this.theme),
          fontSize: 12,
          fontWeight: '700',
          fontFamily: resolveNodeFontFamily(node.label.fontFamily),
        }),
      })
      label.anchor.set(.5)
      label.rotation = -Math.PI / 2
      label.eventMode = 'none'
      label.visible = !collapsedPool
      rail.addChild(background, label)
      let poolHandle: Container | undefined
      const poolProcess = bpmnProcessForNode(board, node)
      const poolCanReorder = node.node_type === 'bpmnContainer' || (node.node_type === 'bpmnPool' && node.parent_node_id === poolProcess?.id)
      if (!node.locked && this.nodeIsInteractive(node) && poolCanReorder) {
        poolHandle = new Container()
        poolHandle.eventMode = 'static'
        poolHandle.cursor = 'grab'
        poolHandle.hitArea = new Rectangle(-14, -10, 28, 20)
        const dots = new Graphics()
        drawSixDotGrip(dots, bpmnHeaderTextColor(node, this.theme))
        poolHandle.addChild(dots)
        this.touchDirectTargets.set(poolHandle, node.id)
        poolHandle.on('pointerdown', (event: FederatedPointerEvent) => this.beginBpmnPoolDrag(event, node, poolHandle!))
        rail.addChild(poolHandle)
      }
      let lastDisplayText = fullText

      const updateAt = (x: number, y: number) => {
        const projector = this.projector()
        const viewportWidth = this.app.screen.width
        const viewportHeight = this.app.screen.height
        const leftInset = viewportWidth > 768 ? BPMN_STICKY_HEADER_LEFT_INSET : 0
        const deltaX = x - node.x
        const deltaY = y - node.y
        const lanePoints = (collapsedPool ? [node] : lanes).flatMap((lane) => {
          const elevation = this.nodeHeight(lane) + .03
          const laneX = lane.x + deltaX
          const laneY = lane.y + deltaY
          return [
            projector.project(laneX, laneY, elevation),
            projector.project(laneX + lane.width, laneY, elevation),
            projector.project(laneX + lane.width, laneY + lane.height, elevation),
            projector.project(laneX, laneY + lane.height, elevation),
          ]
        })
        if (!lanePoints.length || !lanePoints.every((point) => point.visible)) {
          rail.visible = false
          this.bpmnStickyPoolHeaderBounds.delete(node.id)
          this.bpmnCollapsedPoolDragHandleBounds.delete(node.id)
          return
        }
        const bounds: BpmnStickyHeaderBounds = {
          minX: Math.min(...lanePoints.map((point) => point.x)),
          minY: Math.min(...lanePoints.map((point) => point.y)),
          maxX: Math.max(...lanePoints.map((point) => point.x)),
          maxY: Math.max(...lanePoints.map((point) => point.y)),
        }
        const placement = collapsedPool
          ? bpmnCollapsedPoolDragHandlePlacement({ bounds, viewportWidth, viewportHeight, leftInset })
          : bpmnStickyPoolHeaderPlacement({ bounds, viewportWidth, viewportHeight, leftInset })
        if (!placement || placement.width < BPMN_POOL_HEADER_WIDTH / 2) {
          rail.visible = false
          this.bpmnStickyPoolHeaderBounds.delete(node.id)
          this.bpmnCollapsedPoolDragHandleBounds.delete(node.id)
          return
        }
        rail.visible = true
        rail.setFromMatrix(Matrix.IDENTITY)
        background.clear()
        background.roundRect(
          placement.left,
          placement.top,
          placement.width,
          placement.height,
          collapsedPool ? 8 : Math.min(7, placement.width / 3),
        )
        background.fill({ color: fill, alpha: .98 })
        background.stroke({
          color: this.store.$selection.get().nodes.has(node.id) ? this.theme.primary : defaultStroke,
          width: 1,
          alpha: .95,
        })
        const handleInset = poolHandle && placement.height >= 58 ? 26 : 0
        if (!collapsedPool) {
          const maximumCharacters = Math.max(4, Math.floor((placement.height - handleInset - 20) / 7))
          const displayText = fullText.length > maximumCharacters
            ? `${fullText.slice(0, Math.max(1, maximumCharacters - 1))}…`
            : fullText
          if (displayText !== lastDisplayText) {
            label.text = displayText
            lastDisplayText = displayText
          }
          label.position.set(placement.left + placement.width / 2, placement.top + handleInset + (placement.height - handleInset) / 2)
        }
        if (poolHandle) {
          poolHandle.visible = placement.height >= 18
          poolHandle.hitArea = collapsedPool
            ? new Rectangle(-BPMN_COLLAPSED_POOL_DRAG_HANDLE_SIZE / 2, -BPMN_COLLAPSED_POOL_DRAG_HANDLE_SIZE / 2, BPMN_COLLAPSED_POOL_DRAG_HANDLE_SIZE, BPMN_COLLAPSED_POOL_DRAG_HANDLE_SIZE)
            : new Rectangle(-14, -10, 28, 20)
          poolHandle.position.set(
            placement.left + placement.width / 2,
            collapsedPool ? placement.top + placement.height / 2 : placement.top + Math.min(14, placement.height / 2),
          )
        }
        const visiblePoints = [
          { x: placement.left, y: placement.top },
          { x: placement.left + placement.width, y: placement.top },
          { x: placement.left + placement.width, y: placement.top + placement.height },
          { x: placement.left, y: placement.top + placement.height },
        ]
        this.bpmnStickyPoolHeaderBounds.set(node.id, {
          id: node.id,
          label: fullText,
          points: visiblePoints,
          minX: placement.left,
          maxX: placement.left + placement.width,
          minY: placement.top,
          maxY: placement.top + placement.height,
        })
        if (collapsedPool) this.bpmnCollapsedPoolDragHandleBounds.set(node.id, {
          id: node.id,
          label: fullText,
          points: visiblePoints,
          minX: placement.left,
          maxX: placement.left + placement.width,
          minY: placement.top,
          maxY: placement.top + placement.height,
        })
        else this.bpmnCollapsedPoolDragHandleBounds.delete(node.id)
      }
      updateAt(node.x, node.y)
      this.bpmnStickyLaneHeaderUpdaters.set(node.id, updateAt)
      this.stickyLaneHeaders.addChild(rail)
      const liveDisplay = this.liveNodeDisplays.get(node.id)
      if (liveDisplay) {
        const updateSurfaceAt = liveDisplay.baseUpdateAt || liveDisplay.updateAt
        liveDisplay.baseUpdateAt = updateSurfaceAt
        liveDisplay.overlayParts = [rail]
        liveDisplay.updateAt = (x, y, width, height) => {
          updateSurfaceAt(x, y, width, height)
          updateAt(x, y)
        }
      }
    }

    const stickyLaneAncestors = (lane: CanvasNode) => {
      const ancestors: CanvasNode[] = []
      const seen = new Set<string>()
      let current = lane.parent_node_id ? board.nodes[lane.parent_node_id] : undefined
      while (current?.node_type === 'bpmnLane' && !seen.has(current.id)) {
        seen.add(current.id)
        ancestors.unshift(current)
        current = current.parent_node_id ? board.nodes[current.parent_node_id] : undefined
      }
      return ancestors
    }
    const stickyLaneBadgeWidth = (lane: CanvasNode) => {
      const fontSize = bpmnLaneHeaderFontSize(lane.label.fontSize, 1)
      const labelLeft = lane.locked ? 12 : 38
      const textLayout = bpmnLaneHeaderTextLayout(
        laneActorHeading(lane),
        BPMN_LANE_HEADER_BADGE_WIDTH - labelLeft - 12,
        fontSize,
      )
      const adaptiveWidth = Math.min(
        BPMN_LANE_HEADER_BADGE_WIDTH,
        Math.max(88, textLayout.width + labelLeft + 12),
      )
      return directBpmnLanes(board, lane.id).length ? BPMN_POOL_HEADER_WIDTH : adaptiveWidth
    }

    for (const id of board.order) {
      const node = board.nodes[id]
      if (!node || node.node_type !== 'bpmnLane' || node.hidden || isCanvasLayerHidden(board, node.layer_index)) continue
      const rail = new Container()
      rail.alpha = this.layerAlpha(node.layer_index)
      // A visible lane header remains readable even when its canvas layer is
      // not active. Editing and dragging are still rejected downstream.
      rail.eventMode = 'passive'
      const background = new Graphics()
      background.eventMode = 'static'
      background.on('pointerdown', (event: FederatedPointerEvent) => {
        event.stopPropagation()
        if (event.button === 0) {
          const region = this.bpmnStickyLaneHeaderBounds.get(node.id)
          if (region && this.pinnedBpmnLaneTooltipId === node.id) {
            this.pinnedBpmnLaneTooltipId = null
            this.bpmnLaneTooltip.clear()
          } else if (region) {
            this.pinnedBpmnLaneTooltipId = node.id
            this.bpmnLaneTooltip.open(region)
          }
        }
        this.onNodePointerDown(event, node)
      })
      const fill = bpmnHeaderFillColor(node, this.theme)
      rail.addChild(background)

      const fullText = laneActorHeading(node)
      const isLaneGroup = directBpmnLanes(board, node.id).length > 0
      const baseHeaderLayout = bpmnLaneHeaderLayout(fullText, node.height)
      const label = new Text({
        text: baseHeaderLayout.lines.join('\n'),
        style: new TextStyle({
          fill: bpmnHeaderTextColor(node, this.theme),
          fontSize: BPMN_LANE_HEADER_DEFAULT_FONT_SIZE,
          fontWeight: '700',
          fontFamily: resolveNodeFontFamily(node.label.fontFamily),
          lineHeight: BPMN_LANE_HEADER_DEFAULT_FONT_SIZE * 1.18,
        }),
      })
      label.anchor.set(0, .5)
      label.eventMode = 'none'
      rail.addChild(label)
      let lastDisplayText = fullText
      let lastFontSize = Number(label.style.fontSize) || BPMN_LANE_HEADER_DEFAULT_FONT_SIZE

      let handle: Container | undefined
      if (!node.locked) {
        const laneHandle = new Container()
        handle = laneHandle
        laneHandle.eventMode = 'static'
        laneHandle.cursor = 'grab'
        laneHandle.hitArea = new Rectangle(-14, -10, 28, 20)
        const dots = new Graphics()
        drawSixDotGrip(dots, bpmnHeaderTextColor(node, this.theme))
        laneHandle.addChild(dots)
        this.touchDirectTargets.set(laneHandle, node.id)
        laneHandle.on('pointerdown', (event: FederatedPointerEvent) => this.beginBpmnLaneDrag(event, node, laneHandle))
        rail.addChild(laneHandle)
      }

      const updateAt = (x: number, y: number, width = node.width, height = node.height) => {
        const projector = this.projector()
        const viewportWidth = this.app.screen.width
        const viewportHeight = this.app.screen.height
        const leftInset = viewportWidth > 768 ? BPMN_STICKY_HEADER_LEFT_INSET : 0
        const elevation = this.nodeHeight(node) + .03
        const lanePoints = [
          projector.project(x, y, elevation),
          projector.project(x + width, y, elevation),
          projector.project(x + width, y + height, elevation),
          projector.project(x, y + height, elevation),
        ]
        if (!lanePoints.every((point) => point.visible)) {
          rail.visible = false
          this.bpmnStickyLaneHeaderBounds.delete(node.id)
          return
        }
        const bounds: BpmnStickyHeaderBounds = {
          minX: Math.min(...lanePoints.map((point) => point.x)),
          minY: Math.min(...lanePoints.map((point) => point.y)),
          maxX: Math.max(...lanePoints.map((point) => point.x)),
          maxY: Math.max(...lanePoints.map((point) => point.y)),
        }
        const participant = bpmnPoolForNode(board, node) || bpmnProcessForNode(board, node)
        const participantHasStickyHeader = Boolean(participant && directBpmnLanes(board, participant.id).length)
        const fontSize = bpmnLaneHeaderFontSize(node.label.fontSize, 1)
        const labelLeft = handle ? 38 : 12
        const badgeWidth = stickyLaneBadgeWidth(node)
        const ancestors = stickyLaneAncestors(node)
        const rootLane = ancestors[0] || node
        const ancestorHeaderWidth = ancestors.reduce((total, ancestor) => total + stickyLaneBadgeWidth(ancestor), 0)
        const poolHeaderWidth = participantHasStickyHeader ? BPMN_POOL_HEADER_WIDTH : 0
        const groupAnchor = projector.project(rootLane.x, y, elevation)
        const placement = bpmnStickyHeaderPlacement({
          bounds,
          viewportWidth,
          viewportHeight,
          headerWidth: badgeWidth,
          headerHeight: isLaneGroup
            ? Math.max(1, bounds.maxY - bounds.minY - BPMN_LANE_HEADER_BADGE_INSET * 2)
            : BPMN_LANE_HEADER_BADGE_MAX_HEIGHT,
          leftInset,
          leadingWidth: poolHeaderWidth + ancestorHeaderWidth,
          groupStartX: groupAnchor.visible
            ? groupAnchor.x + BPMN_LANE_HEADER_BADGE_INSET - poolHeaderWidth
            : undefined,
        })
        if (!placement || placement.maxWidth < 64) {
          rail.visible = false
          this.bpmnStickyLaneHeaderBounds.delete(node.id)
          return
        }
        rail.visible = true
        rail.setFromMatrix(Matrix.IDENTITY)
        background.clear()
        const textLayout = bpmnLaneHeaderTextLayout(
          fullText,
          Math.max(32, placement.width - labelLeft - 12),
          fontSize,
        )
        const badgeHeight = isLaneGroup
          ? placement.height
          : Math.min(placement.height, Math.max(36, textLayout.height))
        background.roundRect(
          placement.left,
          placement.top,
          placement.width,
          badgeHeight,
          Math.min(7, placement.width / 3),
        )
        background.fill({ color: fill, alpha: .98 })
        const maximumCharacters = Math.max(4, Math.floor((badgeHeight - 38) / 7))
        const displayText = isLaneGroup && fullText.length > maximumCharacters
          ? `${fullText.slice(0, Math.max(1, maximumCharacters - 1))}…`
          : isLaneGroup ? fullText : textLayout.text
        if (displayText !== lastDisplayText) {
          label.text = displayText
          lastDisplayText = displayText
        }
        if (fontSize !== lastFontSize) {
          label.style.fontSize = fontSize
          label.style.lineHeight = fontSize * 1.18
          lastFontSize = fontSize
        }
        if (isLaneGroup) {
          label.anchor.set(.5)
          label.rotation = -Math.PI / 2
          label.position.set(placement.left + placement.width / 2, placement.top + badgeHeight / 2)
          if (handle) handle.position.set(placement.left + placement.width / 2, placement.top + 18)
        } else {
          label.rotation = 0
          label.position.set(placement.left + labelLeft, placement.top + badgeHeight / 2)
          if (handle) handle.position.set(placement.left + 18, placement.top + badgeHeight / 2)
        }
        const visiblePoints = [
          { x: placement.left, y: placement.top },
          { x: placement.left + placement.width, y: placement.top },
          { x: placement.left + placement.width, y: placement.top + badgeHeight },
          { x: placement.left, y: placement.top + badgeHeight },
        ]
        this.bpmnStickyLaneHeaderBounds.set(node.id, {
          id: node.id,
          label: fullText,
          points: visiblePoints,
          minX: Math.min(...visiblePoints.map((point) => point.x)),
          maxX: Math.max(...visiblePoints.map((point) => point.x)),
          minY: Math.min(...visiblePoints.map((point) => point.y)),
          maxY: Math.max(...visiblePoints.map((point) => point.y)),
        })
      }
      updateAt(node.x, node.y)
      this.bpmnStickyLaneHeaderUpdaters.set(node.id, updateAt)
      this.stickyLaneHeaders.addChild(rail)
      const liveDisplay = this.liveNodeDisplays.get(node.id)
      if (liveDisplay) {
        const updateSurfaceAt = liveDisplay.baseUpdateAt || liveDisplay.updateAt
        liveDisplay.baseUpdateAt = updateSurfaceAt
        liveDisplay.overlayParts = [rail]
        liveDisplay.updateAt = (x, y, width, height) => {
          updateSurfaceAt(x, y, width, height)
          updateAt(x, y, width, height)
        }
      }
    }
    this.writeBpmnStickyLaneHeaderData()
    this.refreshPinnedBpmnLaneTooltip()
  }

  private refreshPinnedBpmnLaneTooltip() {
    if (!this.pinnedBpmnLaneTooltipId) return
    const region = this.bpmnStickyLaneHeaderBounds.get(this.pinnedBpmnLaneTooltipId)
    if (region) this.bpmnLaneTooltip.open(region)
    else {
      this.pinnedBpmnLaneTooltipId = null
      this.bpmnLaneTooltip.clear()
    }
  }

  private writeBpmnStickyLaneHeaderData() {
    this.drawBpmnPoolContainerExtensions()
    this.app.canvas.dataset.bpmnStickyLaneHeaderCount = String(this.bpmnStickyLaneHeaderBounds.size)
    this.app.canvas.dataset.bpmnStickyLaneHeaders = JSON.stringify(
      [...this.bpmnStickyLaneHeaderBounds].map(([id, bounds]) => ({
        id,
        label: bounds.label,
        minX: bounds.minX,
        maxX: bounds.maxX,
        minY: bounds.minY,
        maxY: bounds.maxY,
      })),
    )
    this.app.canvas.dataset.bpmnStickyPoolHeaderCount = String(this.bpmnStickyPoolHeaderBounds.size)
    this.app.canvas.dataset.bpmnStickyPoolHeaders = JSON.stringify(
      [...this.bpmnStickyPoolHeaderBounds].map(([id, bounds]) => ({
        id,
        label: bounds.label,
        minX: bounds.minX,
        maxX: bounds.maxX,
        minY: bounds.minY,
        maxY: bounds.maxY,
      })),
    )
    this.app.canvas.dataset.bpmnCollapsedPoolDragHandleCount = String(this.bpmnCollapsedPoolDragHandleBounds.size)
    this.app.canvas.dataset.bpmnCollapsedPoolDragHandles = JSON.stringify(
      [...this.bpmnCollapsedPoolDragHandleBounds].map(([id, bounds]) => ({
        id,
        label: bounds.label,
        minX: bounds.minX,
        maxX: bounds.maxX,
        minY: bounds.minY,
        maxY: bounds.maxY,
      })),
    )
  }

  private drawBpmnPoolContainerExtensions() {
    const graphic = this.bpmnPoolContainerExtensionGraphic
    if (!graphic || graphic.destroyed) return
    graphic.clear()
    const board = this.store.doc.board
    const projector = this.projector()
    const viewportWidth = this.app.screen.width
    const viewportHeight = this.app.screen.height
    const headersByProcess = new Map<string, BpmnStickyHeaderBounds[]>()
    for (const [nodeId, bounds] of this.bpmnStickyPoolHeaderBounds) {
      const node = board.nodes[nodeId]
      const process = node ? bpmnProcessForNode(board, node) : null
      if (!process) continue
      const processHeaders = headersByProcess.get(process.id) || []
      processHeaders.push(bounds)
      headersByProcess.set(process.id, processHeaders)
    }
    const extensions: Array<{ processId: string; left: number; top: number; right: number; bottom: number }> = []
    for (const [processId, poolHeaderBounds] of headersByProcess) {
      const process = board.nodes[processId]
      if (!process || process.node_type !== 'bpmnContainer' || process.hidden || isCanvasLayerHidden(board, process.layer_index)) continue
      const elevation = this.nodeHeight(process) + .01
      const corners = [
        projector.project(process.x, process.y, elevation),
        projector.project(process.x + process.width, process.y, elevation),
        projector.project(process.x + process.width, process.y + process.height, elevation),
        projector.project(process.x, process.y + process.height, elevation),
      ]
      if (!corners.every((corner) => corner.visible)) continue
      const placement = bpmnContainerLeftExtensionPlacement({
        containerBounds: {
          minX: Math.min(...corners.map((corner) => corner.x)),
          minY: Math.min(...corners.map((corner) => corner.y)),
          maxX: Math.max(...corners.map((corner) => corner.x)),
          maxY: Math.max(...corners.map((corner) => corner.y)),
        },
        poolHeaderBounds,
        viewportWidth,
        viewportHeight,
      })
      if (!placement) continue
      const fill = colorNumber(process.style.fill, 0x09111f)
      const stroke = this.store.$selection.get().nodes.has(process.id)
        ? this.theme.primary
        : colorNumber(process.style.stroke, 0x2647ff)
      const layerAlpha = this.layerAlpha(process.layer_index)
      const radius = Math.min(12, (placement.bottom - placement.top) / 2, (placement.right - placement.left) / 2)
      graphic.moveTo(placement.right, placement.top)
        .lineTo(placement.left + radius, placement.top)
        .quadraticCurveTo(placement.left, placement.top, placement.left, placement.top + radius)
        .lineTo(placement.left, placement.bottom - radius)
        .quadraticCurveTo(placement.left, placement.bottom, placement.left + radius, placement.bottom)
        .lineTo(placement.right, placement.bottom)
        .closePath()
        .fill({ color: fill, alpha: clampNodeOpacity(process.style.fillOpacity, defaultNodeFillOpacity(process)) * layerAlpha })
      graphic.moveTo(placement.right, placement.top)
        .lineTo(placement.left + radius, placement.top)
        .quadraticCurveTo(placement.left, placement.top, placement.left, placement.top + radius)
        .lineTo(placement.left, placement.bottom - radius)
        .quadraticCurveTo(placement.left, placement.bottom, placement.left + radius, placement.bottom)
        .lineTo(placement.right, placement.bottom)
        .stroke({
          color: stroke,
          width: this.store.$selection.get().nodes.has(process.id) ? 3 : 1.5,
          alpha: (this.store.$selection.get().nodes.has(process.id)
            ? .95
            : clampNodeOpacity(process.style.strokeOpacity, defaultNodeStrokeOpacity(process))) * layerAlpha,
        })
      extensions.push({ processId, ...placement })
    }
    this.app.canvas.dataset.bpmnContainerLeftExtensionCount = String(extensions.length)
    this.app.canvas.dataset.bpmnContainerLeftExtensions = JSON.stringify(extensions)
  }

  private showBpmnLaneTooltip(region: BpmnLaneHeaderRegion) {
    const tooltip = this.bpmnLaneTooltipElement
    const poolHeader = this.bpmnStickyPoolHeaderBounds.has(region.id)
    if (!tooltip || this.disposed || (!poolHeader && !this.bpmnStickyLaneHeaderBounds.has(region.id))) return
    tooltip.classList.toggle('canvas-bpmn-lane-tooltip--pool', poolHeader)
    if (poolHeader) {
      const heading = document.createElement('strong')
      heading.textContent = region.label
      tooltip.replaceChildren(heading)
      tooltip.hidden = false
      const gap = 9
      const width = tooltip.offsetWidth
      const height = tooltip.offsetHeight
      let left = region.maxX + gap
      if (left + width > this.app.screen.width - 6) left = region.minX - width - gap
      left = Math.max(6, Math.min(this.app.screen.width - width - 6, left))
      const top = Math.max(6, Math.min(this.app.screen.height - height - 6, (region.minY + region.maxY - height) / 2))
      tooltip.style.left = `${Math.round(left)}px`
      tooltip.style.top = `${Math.round(top)}px`
      tooltip.dataset.poolId = region.id
      delete tooltip.dataset.laneId
      return
    }
    const node = this.store.doc.board.nodes[region.id]
    const binding = laneActorBinding(node)
    if (!node || !binding) {
      const heading = document.createElement('strong')
      heading.textContent = region.label
      const status = document.createElement('span')
      status.textContent = 'No verified role mapping'
      tooltip.replaceChildren(heading, status)
    } else {
      const heading = document.createElement('strong')
      heading.textContent = laneActorHeading(node)
      const purpose = document.createElement('span')
      purpose.textContent = node.label.text && node.label.text !== heading.textContent
        ? `Lane purpose: ${node.label.text}`
        : binding.actor_kind === 'human' ? 'Human business role' : `${binding.actor_kind} actor`
      const status = document.createElement('span')
      status.textContent = `Mapping: ${binding.mapping_state.replace('_', ' ')}`
      const roles = document.createElement('span')
      roles.className = 'canvas-bpmn-lane-tooltip__section-title'
      roles.textContent = laneActorApplicationRoleLabel(binding.application_roles.length)
      const list = document.createElement('ul')
      for (const role of sortedLaneApplicationRoles(binding.application_roles)) {
        const item = document.createElement('li')
        const name = document.createElement('span')
        name.textContent = laneApplicationRoleName(role)
        const usage = document.createElement('span')
        usage.className = 'canvas-bpmn-lane-tooltip__role-usage'
        usage.textContent = laneApplicationRoleUsageLabel(role)
        item.append(name, usage)
        list.appendChild(item)
      }
      const empty = document.createElement('span')
      empty.textContent = 'No application roles assigned'
      tooltip.replaceChildren(heading, purpose, roles, binding.application_roles.length ? list : empty, status)
    }
    tooltip.hidden = false
    const gap = 9
    const width = tooltip.offsetWidth
    const height = tooltip.offsetHeight
    let left = region.maxX + gap
    if (left + width > this.app.screen.width - 6) left = region.minX - width - gap
    left = Math.max(6, Math.min(this.app.screen.width - width - 6, left))
    const top = Math.max(6, Math.min(this.app.screen.height - height - 6, (region.minY + region.maxY - height) / 2))
    tooltip.style.left = `${Math.round(left)}px`
    tooltip.style.top = `${Math.round(top)}px`
    tooltip.dataset.laneId = region.id
  }

  private hideBpmnLaneTooltip() {
    const tooltip = this.bpmnLaneTooltipElement
    if (!tooltip) return
    tooltip.hidden = true
    tooltip.textContent = ''
    tooltip.classList.remove('canvas-bpmn-lane-tooltip--pool')
    delete tooltip.dataset.laneId
    delete tooltip.dataset.poolId
  }

  private showBpmnControlBadgeTooltip(target: BpmnControlBadgeTooltipTarget) {
    const tooltip = this.bpmnControlBadgeTooltipElement
    if (!tooltip || this.disposed || !this.store.doc.board.nodes[target.id]) return
    const heading = document.createElement('strong')
    heading.textContent = target.title
    const summary = document.createElement('span')
    summary.className = 'canvas-bpmn-control-tooltip__summary'
    summary.textContent = target.summary
    const action = document.createElement('span')
    action.className = 'canvas-bpmn-control-tooltip__action'
    action.textContent = 'Click the badge to view full control details.'
    tooltip.replaceChildren(heading, summary, action)
    tooltip.hidden = false
    const gap = 10
    const width = tooltip.offsetWidth
    const height = tooltip.offsetHeight
    let left = target.x + gap
    if (left + width > this.app.screen.width - 6) left = target.x - width - gap
    let top = target.y + gap
    if (top + height > this.app.screen.height - 6) top = target.y - height - gap
    tooltip.style.left = `${Math.round(Math.max(6, Math.min(this.app.screen.width - width - 6, left)))}px`
    tooltip.style.top = `${Math.round(Math.max(6, Math.min(this.app.screen.height - height - 6, top)))}px`
    tooltip.dataset.nodeId = target.id
  }

  private hideBpmnControlBadgeTooltip() {
    const tooltip = this.bpmnControlBadgeTooltipElement
    if (!tooltip) return
    tooltip.hidden = true
    tooltip.textContent = ''
    delete tooltip.dataset.nodeId
  }

  private showBpmnElementTooltip(target: BpmnElementTooltipTarget) {
    const tooltip = this.bpmnElementTooltipElement
    if (!tooltip || this.disposed || !this.store.doc.board.nodes[target.id]) return
    const heading = document.createElement('strong')
    heading.textContent = target.name
    const type = document.createElement('span')
    type.className = 'canvas-bpmn-element-tooltip__type'
    type.textContent = target.type
    const context = document.createElement('span')
    context.className = 'canvas-bpmn-element-tooltip__context'
    context.textContent = [target.lane ? `Lane: ${target.lane}` : '', target.pool ? `Pool: ${target.pool}` : ''].filter(Boolean).join(' · ')
    tooltip.replaceChildren(heading, type, ...(context.textContent ? [context] : []))
    tooltip.hidden = false
    const gap = 10
    const width = tooltip.offsetWidth
    const height = tooltip.offsetHeight
    let left = target.x + gap
    if (left + width > this.app.screen.width - 6) left = target.x - width - gap
    let top = target.y + gap
    if (top + height > this.app.screen.height - 6) top = target.y - height - gap
    tooltip.style.left = `${Math.round(Math.max(6, Math.min(this.app.screen.width - width - 6, left)))}px`
    tooltip.style.top = `${Math.round(Math.max(6, Math.min(this.app.screen.height - height - 6, top)))}px`
    tooltip.dataset.nodeId = target.id
  }

  private hideBpmnElementTooltip() {
    const tooltip = this.bpmnElementTooltipElement
    if (!tooltip) return
    tooltip.hidden = true
    tooltip.textContent = ''
    delete tooltip.dataset.nodeId
  }

  private showCanvasLabelTooltip(event: FederatedPointerEvent, nodeId: string, text: string) {
    const tooltip = this.canvasLabelTooltipElement
    if (!tooltip || this.disposed || !this.store.doc.board.nodes[nodeId]) return
    tooltip.textContent = text
    tooltip.hidden = false
    const gap = 10
    const width = tooltip.offsetWidth
    const height = tooltip.offsetHeight
    let left = event.global.x + gap
    if (left + width > this.app.screen.width - 6) left = event.global.x - width - gap
    let top = event.global.y + gap
    if (top + height > this.app.screen.height - 6) top = event.global.y - height - gap
    tooltip.style.left = `${Math.round(Math.max(6, Math.min(this.app.screen.width - width - 6, left)))}px`
    tooltip.style.top = `${Math.round(Math.max(6, Math.min(this.app.screen.height - height - 6, top)))}px`
    tooltip.dataset.nodeId = nodeId
  }

  private hideCanvasLabelTooltip() {
    const tooltip = this.canvasLabelTooltipElement
    if (!tooltip) return
    tooltip.hidden = true
    tooltip.textContent = ''
    delete tooltip.dataset.nodeId
  }

  private attachCanvasLabelTooltip(target: Container, node: CanvasNode, fullText: string) {
    target.on('pointerover', (event: FederatedPointerEvent) => this.showCanvasLabelTooltip(event, node.id, fullText))
    target.on('pointermove', (event: FederatedPointerEvent) => this.showCanvasLabelTooltip(event, node.id, fullText))
    target.on('pointerout', () => this.hideCanvasLabelTooltip())
  }

  private updateBpmnLaneTooltipHover(point: { x: number; y: number }, pointerType: string) {
    if (this.pinnedBpmnLaneTooltipId) return
    if (pointerType === 'touch' || this.drag) {
      this.bpmnLaneTooltip.clear()
      this.dbmlNotesTooltip?.clear()
      return
    }
    const poolRegion = bpmnLaneHeaderAt(this.bpmnStickyPoolHeaderBounds.values(), point)
    if (poolRegion) {
      this.bpmnLaneTooltip.open(poolRegion)
      return
    }
    const region = bpmnLaneHeaderAt(this.bpmnStickyLaneHeaderBounds.values(), point)
    const node = region ? this.store.doc.board.nodes[region.id] : undefined
    // A tooltip is a reading aid, not an edit action. Do not hide it merely
    // because this visible lane belongs to a non-active or read-only layer.
    this.bpmnLaneTooltip.hover(node ? region : null)
  }

  private updateBpmnElementTooltipHover(point: { x: number; y: number }, pointerType: string) {
    if (pointerType === 'touch' || this.drag
      || bpmnLaneHeaderAt(this.bpmnStickyPoolHeaderBounds.values(), point)
      || bpmnLaneHeaderAt(this.bpmnStickyLaneHeaderBounds.values(), point)) {
      this.bpmnElementTooltip.clear()
      return
    }
    const paintedNodeId = [...this.nodeHitPaintOrder].reverse().find((id) => {
      const bounds = this.bpmnElementHoverBounds.get(id)
      return bounds && point.x >= bounds.left && point.x <= bounds.right && point.y >= bounds.top && point.y <= bounds.bottom
    })
    const nodeId = paintedNodeId || [...this.bpmnElementHoverBounds.entries()]
      .filter(([, bounds]) => point.x >= bounds.left && point.x <= bounds.right && point.y >= bounds.top && point.y <= bounds.bottom)
      .sort(([, a], [, b]) => ((a.right - a.left) * (a.bottom - a.top)) - ((b.right - b.left) * (b.bottom - b.top)))[0]?.[0]
    const node = nodeId ? this.store.doc.board.nodes[nodeId] : undefined
    this.bpmnElementTooltip.hover(bpmnElementTooltipTarget(this.store.doc.board, node, point))
  }

  private strokeBpmnEventRing(
    graphic: Graphics,
    x: number,
    y: number,
    radius: number,
    colour: number,
    width: number,
    alpha: number,
    dashed: boolean,
  ) {
    if (!dashed) {
      graphic.circle(x, y, radius).stroke({ color: colour, width, alpha })
      return
    }
    const segments = 18
    const visibleArc = Math.PI * 2 / segments * .62
    for (let index = 0; index < segments; index++) {
      const start = index * Math.PI * 2 / segments
      graphic.arc(x, y, radius, start, start + visibleArc).stroke({ color: colour, width, alpha })
    }
  }

  private drawBpmnEventMarker(
    node: CanvasNode,
    kind: BpmnEventMarker,
    colour: number,
    alpha: number,
  ) {
    if (kind === 'none') return null
    const graphic = new Graphics()
    const cx = node.width / 2
    const cy = node.height / 2
    const unit = Math.max(1, Math.min(node.width, node.height) / 36)
    const stroke = { color: colour, width: Math.max(1.2, 1.5 * unit), alpha }
    const catching = bpmnEventIsCatching(node)
    if (kind === 'timer') {
      const radius = 7 * unit
      graphic.circle(cx, cy, radius).stroke(stroke)
      for (let index = 0; index < 12; index++) {
        const angle = index * Math.PI / 6 - Math.PI / 2
        graphic.moveTo(cx + Math.cos(angle) * radius * .72, cy + Math.sin(angle) * radius * .72)
          .lineTo(cx + Math.cos(angle) * radius * .92, cy + Math.sin(angle) * radius * .92)
          .stroke({ color: colour, width: Math.max(1, unit), alpha })
      }
      graphic.moveTo(cx, cy).lineTo(cx, cy - radius * .55).stroke(stroke)
      graphic.moveTo(cx, cy).lineTo(cx + radius * .48, cy + radius * .2).stroke(stroke)
    } else if (kind === 'message') {
      const left = cx - 8 * unit; const top = cy - 5.5 * unit; const right = cx + 8 * unit; const bottom = cy + 5.5 * unit
      graphic.rect(left, top, right - left, bottom - top)
      if (catching) graphic.fill({ color: 0xffffff, alpha }).stroke(stroke)
      else graphic.fill({ color: colour, alpha }).stroke(stroke)
      const foldColour = catching ? colour : 0xffffff
      graphic.moveTo(left, top).lineTo(cx, cy + unit).lineTo(right, top).stroke({ color: foldColour, width: stroke.width, alpha })
    } else if (kind === 'signal') {
      graphic.moveTo(cx, cy - 8 * unit).lineTo(cx + 8 * unit, cy + 7 * unit).lineTo(cx - 8 * unit, cy + 7 * unit).closePath()
      if (catching) graphic.fill({ color: 0xffffff, alpha }).stroke(stroke)
      else graphic.fill({ color: colour, alpha }).stroke(stroke)
    } else if (kind === 'error') {
      graphic.moveTo(cx + 2 * unit, cy - 9 * unit).lineTo(cx - 6 * unit, cy + unit)
        .lineTo(cx - unit, cy).lineTo(cx - 3 * unit, cy + 9 * unit).lineTo(cx + 7 * unit, cy - 2 * unit)
        .lineTo(cx + 2 * unit, cy - unit).closePath()
      if (catching) graphic.fill({ color: 0xffffff, alpha }).stroke(stroke)
      else graphic.fill({ color: colour, alpha }).stroke(stroke)
    } else if (kind === 'conditional') {
      graphic.rect(cx - 6 * unit, cy - 8 * unit, 12 * unit, 16 * unit).stroke(stroke)
      for (let row = -4; row <= 4; row += 4) graphic.moveTo(cx - 3.5 * unit, cy + row * unit).lineTo(cx + 3.5 * unit, cy + row * unit).stroke(stroke)
    } else if (kind === 'escalation') {
      graphic.moveTo(cx, cy - 8 * unit).lineTo(cx + 7 * unit, cy + 7 * unit).lineTo(cx, cy + 2 * unit).lineTo(cx - 7 * unit, cy + 7 * unit).closePath()
      if (catching) graphic.fill({ color: 0xffffff, alpha }).stroke(stroke)
      else graphic.fill({ color: colour, alpha }).stroke(stroke)
    } else if (kind === 'compensation') {
      graphic.moveTo(cx, cy).lineTo(cx + 7 * unit, cy - 6 * unit).lineTo(cx + 7 * unit, cy + 6 * unit).closePath().stroke(stroke)
      graphic.moveTo(cx - 7 * unit, cy).lineTo(cx, cy - 6 * unit).lineTo(cx, cy + 6 * unit).closePath().stroke(stroke)
    } else if (kind === 'terminate') {
      graphic.circle(cx, cy, 7 * unit).fill({ color: colour, alpha })
    } else if (kind === 'cancel') {
      graphic.moveTo(cx - 7 * unit, cy - 7 * unit).lineTo(cx + 7 * unit, cy + 7 * unit).stroke({ ...stroke, width: stroke.width * 2 })
      graphic.moveTo(cx + 7 * unit, cy - 7 * unit).lineTo(cx - 7 * unit, cy + 7 * unit).stroke({ ...stroke, width: stroke.width * 2 })
    } else if (kind === 'link') {
      graphic.moveTo(cx - 8 * unit, cy - 4 * unit).lineTo(cx + unit, cy - 4 * unit).lineTo(cx + unit, cy - 8 * unit)
        .lineTo(cx + 9 * unit, cy).lineTo(cx + unit, cy + 8 * unit).lineTo(cx + unit, cy + 4 * unit).lineTo(cx - 8 * unit, cy + 4 * unit)
        .closePath().stroke(stroke)
    } else if (kind === 'parallel_multiple') {
      graphic.moveTo(cx - 8 * unit, cy).lineTo(cx + 8 * unit, cy).stroke({ ...stroke, width: stroke.width * 2 })
      graphic.moveTo(cx, cy - 8 * unit).lineTo(cx, cy + 8 * unit).stroke({ ...stroke, width: stroke.width * 2 })
    } else if (kind === 'multiple') {
      const points = Array.from({ length: 5 }, (_, index) => {
        const angle = index * Math.PI * 2 / 5 - Math.PI / 2
        return { x: cx + Math.cos(angle) * 8 * unit, y: cy + Math.sin(angle) * 8 * unit }
      })
      graphic.moveTo(points[0].x, points[0].y)
      points.slice(1).forEach((point) => graphic.lineTo(point.x, point.y))
      graphic.closePath()
      if (catching) graphic.fill({ color: 0xffffff, alpha }).stroke(stroke)
      else graphic.fill({ color: colour, alpha }).stroke(stroke)
    }
    graphic.eventMode = 'none'
    return graphic
  }

  /**
   * BPMN Group notation: an unfilled dash-dot frame with its stage name in the
   * top-left corner. Only the border band and label take pointer input, so
   * clicks inside reach the tasks, flows and canvas beneath it.
   */
  private drawBpmnGroup(node: CanvasNode) {
    const container = new Container()
    container.alpha = this.layerAlpha(node.layer_index)
    const interactive = this.nodeIsInteractive(node)
    container.eventMode = interactive ? 'static' : 'none'
    container.cursor = interactive ? (node.locked ? 'not-allowed' : 'move') : 'default'
    container.on('pointerdown', (event) => this.onNodePointerDown(event, node))
    container.on('pointertap', (event: FederatedPointerEvent) => {
      if (event.detail === 2 && !node.locked) this.editNode(node)
    })
    const selected = this.store.$selection.get().nodes.has(node.id)
    const colourDefaults = this.store.$nodeColourDefaults.get()
    // The picked border stays visible while selected; selection is a separate outline.
    const stroke = bpmnGroupStrokeColor(node, this.theme.bpmnGroupStroke, colourDefaults)
    const labelSurface = this.theme.bpmnGroupLabelSurface
    const labelFill = bpmnGroupConfiguredTextColor(node, colourDefaults)
      ?? bpmnGroupLabelTextColor(stroke, labelSurface, [this.theme.bpmnGroupStroke, this.theme.foreground])
    const strokeAlpha = clampNodeOpacity(node.style.strokeOpacity, 0.9)
    const textAlpha = clampNodeOpacity(node.style.textOpacity)
    // Groups paint above lanes and below tasks, so the translucent fill tints
    // lanes without covering tasks or flows. It never takes pointer input.
    const fillPaint = bpmnGroupFillPaint(node, this.theme.bpmnGroupFill, colourDefaults)
    if (fillPaint.alpha > 0) {
      const fill = new Graphics().roundRect(0, 0, node.width, node.height, BPMN_GROUP_CORNER_RADIUS).fill({ color: fillPaint.color, alpha: fillPaint.alpha })
      fill.eventMode = 'none'
      container.addChild(fill)
    }
    const border = new Graphics()
    drawBpmnGroupFrame(border, node.width, node.height, { color: stroke, width: BPMN_GROUP_STROKE_WIDTH, alpha: strokeAlpha })
    border.eventMode = 'none'
    container.addChild(border)
    if (selected) {
      const outline = new Graphics().roundRect(-3, -3, node.width + 6, node.height + 6, BPMN_GROUP_CORNER_RADIUS + 3).stroke({ color: this.theme.primary, width: 2, alpha: .95 })
      outline.eventMode = 'none'
      container.addChild(outline)
    }
    const spec = bpmnGroupLabelSpec(node)
    const requestedFontSize = spec.fontSize
    const requestedWidth = spec.wordWrapWidth
    const sizing = canvasTextSizing(this.app.renderer.name, requestedFontSize, { wordWrapWidth: requestedWidth })
    const label = new Text({
      text: spec.text,
      style: new TextStyle({
        fill: labelFill,
        fontSize: sizing.fontSize,
        fontWeight: spec.fontWeight,
        fontFamily: resolveNodeFontFamily(node.label.fontFamily),
        align: 'left',
        wordWrap: true,
        wordWrapWidth: sizing.wordWrapWidth,
      }),
    })
    label.scale.set(sizing.displayScale)
    label.position.set(spec.x, spec.y)
    label.alpha = textAlpha
    label.eventMode = 'none'
    // The step label sits above task surfaces so it stays readable while it
    // follows vertical scrolling, like a lane header follows horizontal panning.
    const labelLayer = new Container()
    labelLayer.alpha = container.alpha
    labelLayer.eventMode = 'none'
    const labelChip = new Graphics()
    labelChip.eventMode = 'none'
    labelLayer.addChild(labelChip, label)
    this.nodeLabels.addChild(labelLayer)
    this.addCanvasDomTextOverlay(label, {
      requestedFontSize,
      requestedWidth,
      fill: labelFill,
      fontFamily: resolveNodeFontFamily(node.label.fontFamily),
      fontWeight: '700',
      textAlign: 'left',
      opacity: textAlpha,
    })
    const labelHeight = Math.ceil(spec.fontSize * 1.3)
    const labelWidth = Math.min(spec.hitBox.width, Math.max(0, node.width - spec.x * 2))
    let lastX = node.x
    let lastY = node.y
    // Camera movement only slides the label inside its group: the retained
    // scene already carries the group and its label layer with the camera.
    const updateStickyLabel = (x = lastX, y = lastY) => {
      // A finished drag destroys its proxy parts before the next redraw.
      if (labelLayer.destroyed || label.destroyed) {
        if (this.bpmnGroupStickyLabelUpdaters.get(node.id) === refreshStickyLabel) this.bpmnGroupStickyLabelUpdaters.delete(node.id)
        return
      }
      lastX = x
      lastY = y
      const elevation = this.nodeSurfaceHeight(node)
      const projector = this.projector()
      const top = projector.project(x, y, elevation)
      const bottom = projector.project(x, y + node.height, elevation)
      const labelY = top.visible && bottom.visible
        ? bpmnGroupStickyLabelY({ restingY: spec.y, labelHeight, groupHeight: node.height, screenTop: top.y, screenBottom: bottom.y })
        : spec.y
      const pinned = labelY > spec.y + .5
      const scale = (bottom.y - top.y) / Math.max(1e-9, node.height)
      let shiftX = 0
      if (pinned && scale > 0) {
        // Lane and pool headers are pinned to the same top-left corner.
        const screenLeft = top.x + spec.x * scale
        const screenTop = top.y + labelY * scale
        const shift = bpmnGroupStickyLabelShift(
          { minX: screenLeft, maxX: screenLeft + labelWidth * scale, minY: screenTop, maxY: screenTop + labelHeight * scale },
          [...this.bpmnStickyLaneHeaderBounds.values(), ...this.bpmnStickyPoolHeaderBounds.values()],
        )
        shiftX = Math.min(shift / scale, Math.max(0, node.width - labelWidth - spec.x * 2))
      }
      label.position.set(spec.x + shiftX, labelY)
      labelChip.clear()
      drawBpmnGroupLabelPill(labelChip, { x: spec.x + shiftX, y: labelY, width: labelWidth, height: labelHeight }, { surface: labelSurface, stroke, pinned })
      this.bpmnGroupStickyLabelOffsets.set(node.id, { x: shiftX, y: labelY })
    }
    const refreshStickyLabel = () => updateStickyLabel()
    this.positionObject(labelLayer, node.x, node.y, this.nodeSurfaceHeight(node))
    refreshStickyLabel()
    this.bpmnGroupStickyLabelUpdaters.set(node.id, refreshStickyLabel)
    const stickyLabelBox = () => {
      const offset = this.bpmnGroupStickyLabelOffsets.get(node.id)
      return bpmnGroupLabelBoxAt(spec.hitBox, offset?.y ?? spec.y, spec.y, offset?.x ?? 0)
    }
    container.hitArea = {
      contains: (x: number, y: number) => bpmnGroupContainsPoint(
        node.width,
        node.height,
        stickyLabelBox(),
        x,
        y,
      ),
    }
    if (contentLinks(node).length || this.contentLinksArePending(node.id)) this.addBoardReferenceLinkButton(container, node)
    if (selected && !node.locked) this.addResizeHandles(container, node)
    this.positionObject(container, node.x, node.y, this.nodeSurfaceHeight(node))
    this.content.addChild(container)
    this.liveNodeDisplays.set(node.id, {
      nodeId: node.id,
      parts: [container],
      overlayParts: [labelLayer],
      selectedAtRender: selected,
      updateAt: (x, y) => {
        this.positionObject(container, x, y, this.nodeSurfaceHeight(node))
        this.positionObject(labelLayer, x, y, this.nodeSurfaceHeight(node))
        updateStickyLabel(x, y)
      },
    })
  }

  /** A group takes input only on its border band and stage label. */
  private bpmnGroupAcceptsPoint(node: CanvasNode, x: number, y: number) {
    if (node.node_type !== 'bpmnGroup') return true
    const spec = bpmnGroupLabelSpec(node)
    const offset = this.bpmnGroupStickyLabelOffsets.get(node.id)
    const labelBox = bpmnGroupLabelBoxAt(spec.hitBox, offset?.y ?? spec.y, spec.y, offset?.x ?? 0)
    return bpmnGroupContainsPoint(node.width, node.height, labelBox, x - node.x, y - node.y)
  }

  private drawBpmnNode(node: CanvasNode) {
    if (this.store.$camera.get().pitch < Math.PI / 2 - .02) this.projectedComponentCounts.bpmn += 1
    if (node.node_type === 'bpmnGroup') {
      this.drawBpmnGroup(node)
      return
    }
    const container = new Container()
    container.alpha = this.layerAlpha(node.layer_index)
    container.eventMode = this.nodeIsInteractive(node) ? 'static' : 'none'
    container.cursor = this.nodeIsInteractive(node) ? (node.locked ? 'not-allowed' : 'move') : 'default'
    container.on('pointerdown', (event) => this.onNodePointerDown(event, node))
    container.on('pointertap', (event: FederatedPointerEvent) => {
      if (event.detail === 2 && !node.locked) this.editNode(node)
    })
    const selected = this.store.$selection.get().nodes.has(node.id)
    const structural = isBpmnStructuralNode(node)
    const externalLabel = bpmnNodeUsesExternalLabel(node)
    const colourDefaults = this.store.$nodeColourDefaults.get()
    const lanePaint = node.node_type === 'bpmnLane' ? bpmnLanePaint(node, this.theme, this.bpmnLanePaintIndex.get(node.id) || 0, colourDefaults) : null
    const usesStickyPoolHeader = bpmnNodeTitleIsStickyPoolStrip(node.node_type)
      && directBpmnLanes(this.store.doc.board, node.id).length > 0
    const fill = lanePaint?.color ?? colorNumber(projectBpmnColour(node, 'fill', colourDefaults) ?? node.style.fill, structural ? 0x09111f : 0xffffff)
    const defaultStroke = node.node_type === 'bpmnStartEvent' ? 0x28c76f : node.node_type === 'bpmnGateway' ? 0xf59e0b : 0x2647ff
    const stroke = selected ? this.theme.primary : node.node_type === 'bpmnLane' ? bpmnLaneStrokeColor(node, colourDefaults) : colorNumber(projectBpmnColour(node, 'stroke', colourDefaults) ?? node.style.stroke, defaultStroke)
    const textColour = externalLabel
      ? bpmnExternalLabelColor(node, this.theme)
      : structural
        ? bpmnHeaderTextColor(node, this.theme)
        : node.node_type === 'bpmnAnnotation'
          ? bpmnAnnotationTextColor(node, this.theme)
          : colorNumber(projectBpmnColour(node, 'textColor', colourDefaults) ?? node.style.textColor, 0x15130e)
    const fillAlpha = lanePaint?.alpha ?? projectFillOpacity(node, colourDefaults, defaultNodeFillOpacity(node))
    const strokeAlpha = selected ? 0.95 : clampNodeOpacity(node.style.strokeOpacity, defaultNodeStrokeOpacity(node))
    const textAlpha = clampNodeOpacity(node.style.textOpacity)
    const graphic = new Graphics()
    const isEvent = isBpmnEventNode(node)
    const projectedShape = isEvent ? 'circle' : node.node_type === 'bpmnGateway' ? 'diamond' : 'rect'
    const projectedDisplay = this.drawProjectedToken(node, projectedShape, fill, stroke, fillAlpha, strokeAlpha, selected)
    const projected = Boolean(projectedDisplay)
    if (['bpmnContainer', 'bpmnPool', 'bpmnLane'].includes(node.node_type)) {
      graphic.roundRect(0, 0, node.width, node.height, node.node_type === 'bpmnLane' ? 4 : 12)
      graphic.fill({ color: fill, alpha: fillAlpha })
      graphic.stroke({ color: stroke, width: selected ? 3 : node.node_type === 'bpmnLane' ? BPMN_LANE_STROKE_WIDTH : 1.5, alpha: strokeAlpha })
      if (node.node_type === 'bpmnLane') {
        // The readable horizontal label is rendered by the sticky overlay.
        // Keep the lane surface open so the old vertical rail cannot obscure it.
      } else if (node.node_type === 'bpmnPool' && !usesStickyPoolHeader) {
        graphic.rect(2, 2, Math.max(0, node.width - 4), 38).fill({ color: bpmnHeaderFillColor(node, this.theme), alpha: 0.9 })
      }
    } else if (node.node_type === 'bpmnGateway') {
      graphic.moveTo(node.width / 2, 0).lineTo(node.width, node.height / 2).lineTo(node.width / 2, node.height).lineTo(0, node.height / 2).closePath()
      graphic.fill({ color: fill, alpha: projected ? 0 : fillAlpha }).stroke({ color: stroke, width: selected ? 3 : 2, alpha: projected ? 0 : strokeAlpha })
    } else if (isEvent) {
      const cx = node.width / 2
      const cy = node.height / 2
      const radius = Math.min(node.width, node.height) / 2 - 3
      // Keep BPMN event notation visible in the projected canvas as well as
      // the flat canvas; only the filled face is replaced by the 3D token.
      const ringAlpha = strokeAlpha
      const dashed = node.node_type === 'bpmnBoundaryEvent' && node.payload.bpmn_cancel_activity === false
      graphic.circle(cx, cy, radius).fill({ color: fill, alpha: projected ? 0 : fillAlpha })
      this.strokeBpmnEventRing(
        graphic, cx, cy, radius, stroke,
        node.node_type === 'bpmnEndEvent' ? 4 : selected ? 3 : 2,
        ringAlpha, dashed,
      )
      if (node.node_type === 'bpmnIntermediateEvent' || node.node_type === 'bpmnBoundaryEvent') {
        this.strokeBpmnEventRing(graphic, cx, cy, Math.max(2, radius - 5), stroke, 1.5, ringAlpha, dashed)
      }
    } else if (isBpmnDataItemNode(node)) {
      const fold = Math.min(22, node.width * 0.24)
      graphic.moveTo(0, 0).lineTo(node.width - fold, 0).lineTo(node.width, fold).lineTo(node.width, node.height).lineTo(0, node.height).closePath().fill({ color: fill, alpha: fillAlpha }).stroke({ color: stroke, width: selected ? 3 : 2, alpha: strokeAlpha })
      graphic.moveTo(node.width - fold, 0).lineTo(node.width - fold, fold).lineTo(node.width, fold).stroke({ color: stroke, width: 1.5, alpha: strokeAlpha })
      if (node.node_type === 'bpmnDataInput' || node.node_type === 'bpmnDataOutput') {
        const arrowWidth = Math.max(16, Math.min(30, node.width * .3))
        const arrowHeight = Math.max(10, Math.min(20, node.height * .22))
        const arrowX = Math.max(7, node.width * .09)
        const arrowY = Math.max(7, node.height * .1)
        graphic.moveTo(arrowX, arrowY + arrowHeight * .28)
          .lineTo(arrowX + arrowWidth * .56, arrowY + arrowHeight * .28)
          .lineTo(arrowX + arrowWidth * .56, arrowY)
          .lineTo(arrowX + arrowWidth, arrowY + arrowHeight / 2)
          .lineTo(arrowX + arrowWidth * .56, arrowY + arrowHeight)
          .lineTo(arrowX + arrowWidth * .56, arrowY + arrowHeight * .72)
          .lineTo(arrowX, arrowY + arrowHeight * .72)
          .closePath()
        if (node.node_type === 'bpmnDataOutput') graphic.fill({ color: stroke, alpha: strokeAlpha })
        else graphic.fill({ color: fill, alpha: fillAlpha }).stroke({ color: stroke, width: 1.7, alpha: strokeAlpha })
      }
    } else if (node.node_type === 'bpmnAnnotation') {
      graphic.moveTo(16, 0).lineTo(0, 0).lineTo(0, node.height).lineTo(16, node.height).stroke({ color: stroke, width: selected ? 4 : 2.5, alpha: strokeAlpha })
    } else {
      graphic.roundRect(0, 0, node.width, node.height, 10).fill({ color: fill, alpha: projected ? 0 : fillAlpha }).stroke({ color: stroke, width: selected ? 3 : 2, alpha: projected ? 0 : strokeAlpha })
    }
    container.addChild(graphic)
    const definitionStatus = this.definitionPlacementStatuses[node.id]?.status
    if (node.node_type === 'bpmnLane' && definitionStatus && definitionStatus !== 'current') {
      const warning = new Text({
        text: definitionStatus === 'cannot_verify' ? '? ⇄' : '! ⇄',
        style: new TextStyle({
          fill: definitionStatus === 'cannot_verify' ? 0xfbbf24 : 0xfb7185,
          fontSize: 16,
          fontFamily: 'Archivo, system-ui, sans-serif',
          fontWeight: '700',
        }),
      })
      warning.anchor.set(1, 0)
      warning.position.set(Math.max(28, node.width - 10), 8)
      warning.eventMode = 'none'
      container.addChild(warning)
    }

    const horizontalAlignment = resolveNodeTextHorizontalAlignment(node.label.textAlign, structural && node.node_type !== 'bpmnLane' ? 'left' : 'center')
    const verticalAlignment = resolveNodeTextVerticalAlignment(node.label.verticalAlign)
    const labelBounds = node.node_type === 'bpmnLane'
      ? { x: 0, y: 0, width: Math.min(BPMN_LANE_HEADER_BADGE_WIDTH, node.width), height: Math.min(BPMN_LANE_HEADER_BADGE_MAX_HEIGHT, node.height) }
      : structural
        ? { x: 2, y: 2, width: Math.max(0, node.width - 4), height: Math.min(38, Math.max(0, node.height - 4)) }
        : { x: 0, y: 0, width: node.width, height: node.height }
    const requestedLabelFontSize = node.node_type === 'bpmnContainer'
      ? bpmnContainerTitleFontSize(node.label.fontSize)
      : resolveNodeFontSize(node.label.fontSize, node.node_type === 'bpmnLane' ? 18 : 16)
    const requestedLabelWordWrapWidth = externalLabel
      ? BPMN_EVENT_LABEL_WIDTH
      : Math.max(28, labelBounds.width - 18)
    const labelSizing = canvasTextSizing(this.app.renderer.name, requestedLabelFontSize, { wordWrapWidth: requestedLabelWordWrapWidth })
    const label = new Text({
      text: bpmnNodeRenderedLabel(node),
      style: new TextStyle({
        fill: textColour,
        fontSize: labelSizing.fontSize,
        fontWeight: structural ? '700' : '600',
        fontFamily: resolveNodeFontFamily(node.label.fontFamily),
        align: horizontalAlignment,
        wordWrap: true,
        wordWrapWidth: labelSizing.wordWrapWidth,
      }),
    })
    label.scale.set(labelSizing.displayScale)
    if (externalLabel) {
      label.anchor.set(0.5, 0)
      label.position.set(node.width / 2, bpmnExternalLabelTop(node) - node.y)
    } else {
      placeTextInBounds(label, labelBounds, horizontalAlignment, verticalAlignment, structural ? 10 : 9)
    }
    label.alpha = node.node_type === 'bpmnContainer' || node.node_type === 'bpmnLane' || usesStickyPoolHeader ? 0 : textAlpha
    container.addChild(label)
    if (label.alpha > 0) {
      this.addCanvasDomTextOverlay(label, {
        requestedFontSize: requestedLabelFontSize,
        requestedWidth: requestedLabelWordWrapWidth,
        fill: textColour,
        fontFamily: resolveNodeFontFamily(node.label.fontFamily),
        fontWeight: structural ? '700' : '600',
        textAlign: horizontalAlignment,
        opacity: textAlpha,
      })
    }
    if (projected) {
      // The visible pedestal is a non-interactive sibling and the local BPMN
      // graphics can be fully transparent in 3D. A stable local hit area keeps
      // the rebuilt selected node draggable while preserving its resize grip
      // and external event/gateway label in the interaction envelope.
      const hitWidth = externalLabel ? Math.max(node.width, label.width) : node.width
      const hitHeight = node.height + (externalLabel ? label.height + 16 : 0)
      container.hitArea = new Rectangle((node.width - hitWidth) / 2 - 8, -8, hitWidth + 16, hitHeight + 16)
    }

    if (node.node_type === 'bpmnLane' && !node.locked) {
      const laneHandle = new Container()
      laneHandle.eventMode = 'static'
      laneHandle.cursor = 'grab'
      laneHandle.hitArea = new Rectangle(0, 0, 24, 18)
      laneHandle.position.set(7, 7)
      const dots = new Graphics()
      drawSixDotGrip(dots, textColour, 5, 5, 1.5, .78)
      laneHandle.addChild(dots)
      this.touchDirectTargets.set(laneHandle, node.id)
      laneHandle.on('pointerdown', (event: FederatedPointerEvent) => this.beginBpmnLaneDrag(event, node, laneHandle))
      container.addChild(laneHandle)
    }

    const marker = node.node_type === 'bpmnGateway'
      ? String(node.payload.bpmn_gateway_type || 'exclusive') === 'parallel' ? '+' : String(node.payload.bpmn_gateway_type || '') === 'inclusive' ? 'O' : '×'
      : ''
    if (marker) {
      const mark = new Text({ text: marker, style: new TextStyle({ fill: stroke, fontSize: node.node_type === 'bpmnGateway' ? 30 : 18, fontWeight: '700', fontFamily: 'Archivo, system-ui' }) })
      mark.anchor.set(0.5)
      mark.position.set(node.width / 2, node.height / 2)
      mark.alpha = textAlpha
      container.addChild(mark)
    }
    if (isEvent) {
      const eventMarker = this.drawBpmnEventMarker(node, bpmnEventMarker(node), stroke, textAlpha)
      if (eventMarker) container.addChild(eventMarker)
    }
    if (node.node_type === 'bpmnTask' && node.payload.bpmn_task_type && node.payload.bpmn_task_type !== 'task') {
      const typeLabel = new Text({ text: String(node.payload.bpmn_task_type).replace('Task', '').toUpperCase(), style: { fill: stroke, fontSize: 8, fontWeight: '700' } })
      typeLabel.position.set(8, 6)
      typeLabel.alpha = textAlpha
      container.addChild(typeLabel)
    }
    const agentBinding = agentActivityBinding(node)
    if (agentBinding) {
      const badgeText = agentParticipationBadge(agentBinding)
      const badgeWidth = badgeText === 'Deterministic' ? 68 : 98
      const badge = new Graphics()
        .roundRect(0, 0, badgeWidth, 19, 7)
        .fill({ color: 0x4f46e5, alpha: .98 })
        .stroke({ color: 0xffffff, width: 1.2, alpha: .95 })
      badge.position.set(7, Math.max(7, node.height - 26))
      const badgeLabel = new Text({
        text: badgeText,
        style: { fill: 0xffffff, fontSize: 8, fontWeight: '800' },
      })
      badgeLabel.anchor.set(.5)
      badgeLabel.position.set(7 + badgeWidth / 2, Math.max(7, node.height - 26) + 9.5)
      badge.eventMode = 'none'
      badgeLabel.eventMode = 'none'
      container.addChild(badge, badgeLabel)
    }
    const controls = bpmnControls(node)
    if (controls.length) {
      const tone = bpmnControlTone(controls)
      const badgeColour = tone === 'danger' ? this.theme.danger : tone === 'warning' ? this.theme.warning : this.theme.success
      const controlBadge = new Container()
      const badgeLabel = controls.length === 1 ? 'CONTROL' : `CONTROL · ${controls.length}`
      const badgeWidth = controls.length === 1 ? 58 : 70
      controlBadge.position.set(node.width - 7, 10)
      controlBadge.hitArea = new Rectangle(-badgeWidth - 3, -14, badgeWidth + 17, 28)
      controlBadge.eventMode = 'static'
      controlBadge.cursor = this.onOpenBpmnControls ? 'pointer' : 'help'
      const badge = new Graphics().roundRect(-badgeWidth, -10, badgeWidth, 20, 7).fill(badgeColour).stroke({ color: 0xffffff, width: 1.5 })
      badge.eventMode = 'none'
      const count = new Text({ text: `✓ ${badgeLabel}`, style: { fill: 0xffffff, fontSize: 8, fontWeight: '800' } })
      count.anchor.set(0.5)
      count.position.set(-badgeWidth / 2, 0)
      count.eventMode = 'none'
      controlBadge.addChild(badge, count)
      const hover = (event: FederatedPointerEvent) => {
        event.stopPropagation()
        this.bpmnElementTooltip.clear()
        this.bpmnControlBadgeTooltip.hover(bpmnControlBadgeTooltipTarget(node.id, controls, event.global))
      }
      controlBadge.on('pointerover', hover)
      controlBadge.on('pointermove', hover)
      controlBadge.on('pointerout', () => this.bpmnControlBadgeTooltip.clear())
      controlBadge.on('pointertap', (event: FederatedPointerEvent) => {
        const process = bpmnProcessForNode(this.store.doc.board, node)
        if (!process || !this.onOpenBpmnControls) return
        event.stopPropagation()
        this.bpmnControlBadgeTooltip.clear()
        this.store.actions.setSelection([node.id], [])
        this.onOpenBpmnControls(process.id, node.id, controls[0]?.id)
      })
      container.addChild(controlBadge)
    }
    if (contentLinks(node).length || this.contentLinksArePending(node.id)) this.addBoardReferenceLinkButton(container, node)
    if (selected && !node.locked && node.node_type !== 'bpmnBoundaryEvent') this.addResizeHandles(container, node)
    if (isBpmnStructuralNode(node)) {
      const surface = this.addProjectiveSurface(container, node.x, node.y, node.width, node.height, this.nodeHeight(node))
      const titleDisplay = node.node_type === 'bpmnContainer' ? this.addBpmnContainerTitle(node, textAlpha) : null
      this.liveNodeDisplays.set(node.id, {
        nodeId: node.id,
        parts: [...surface.parts, ...(titleDisplay ? [titleDisplay.part] : [])],
        selectedAtRender: selected,
        updateAt: (x, y, width, height) => {
          surface.updateAt(x, y, width, height)
          titleDisplay?.updateAt(x, y)
        },
      })
    } else {
      this.positionObject(container, node.x, node.y, this.nodeSurfaceHeight(node))
      this.content.addChild(container)
      const parts = [projectedDisplay?.part, container].filter((part): part is Container => Boolean(part))
      this.liveNodeDisplays.set(node.id, {
        nodeId: node.id,
        parts,
        selectedAtRender: selected,
        updateAt: (x, y) => {
          projectedDisplay?.updateAt(x, y)
          this.positionObject(container, x, y, this.nodeSurfaceHeight(node))
        },
      })
    }
  }

  private addBpmnContainerTitle(node: CanvasNode, textAlpha: number) {
    const text = bpmnNodeRenderedLabel(node).trim()
    if (!text) return null
    const fontSize = bpmnContainerTitleFontSize(node.label.fontSize)
    const paddingX = 24
    const paddingY = 16
    const gap = 12
    const titleLeft = paddingX + 28
    const requestedLineHeight = Math.ceil(fontSize * 1.18)
    const requestedWordWrapWidth = Math.max(fontSize * 4, node.width - titleLeft - paddingX)
    const sizing = canvasTextSizing(this.app.renderer.name, fontSize, {
      lineHeight: requestedLineHeight,
      wordWrapWidth: requestedWordWrapWidth,
    })
    const title = new Text({
      text,
      style: new TextStyle({
        fill: bpmnHeaderTextColor(node, this.theme),
        fontSize: sizing.fontSize,
        fontWeight: '700',
        fontFamily: resolveNodeFontFamily(node.label.fontFamily),
        lineHeight: sizing.lineHeight,
        align: 'left',
        wordWrap: true,
        wordWrapWidth: sizing.wordWrapWidth,
      }),
    })
    title.scale.set(sizing.displayScale)
    title.eventMode = 'none'
    title.alpha = textAlpha
    title.position.set(titleLeft, paddingY)
    this.addCanvasDomTextOverlay(title, {
      requestedFontSize: fontSize,
      requestedLineHeight,
      requestedWidth: requestedWordWrapWidth,
      fill: bpmnHeaderTextColor(node, this.theme),
      fontFamily: resolveNodeFontFamily(node.label.fontFamily),
      fontWeight: '700',
      textAlign: 'left',
      opacity: textAlpha,
    })
    const cardWidth = Math.max(titleLeft + fontSize * 2 + paddingX, Math.min(node.width, title.width + titleLeft + paddingX))
    const cardHeight = Math.max(title.height + paddingY * 2, 44)
    this.bpmnContainerTitleCardSizes.set(node.id, { width: cardWidth, height: cardHeight, gap })
    const canDrag = this.nodeIsInteractive(node)
      && !this.readOnly
      && !this.modelObjectIsReadOnly(node.model_object_id)
      && !node.locked
    const background = new Graphics()
      .roundRect(0, 0, cardWidth, cardHeight, 12)
      .fill({ color: bpmnHeaderFillColor(node, this.theme), alpha: .98 })
      .stroke({
        color: this.store.$selection.get().nodes.has(node.id) ? this.theme.primary : colorNumber(node.style.stroke, 0x2647ff),
        width: this.store.$selection.get().nodes.has(node.id) ? 3 : 1.5,
        alpha: .95,
      })
    if (canDrag) drawSixDotGrip(background, bpmnHeaderTextColor(node, this.theme), paddingX - 6, cardHeight / 2 - 3, 1.6, .88)
    background.eventMode = 'none'
    const group = new Container()
    group.alpha = this.layerAlpha(node.layer_index)
    group.eventMode = this.nodeIsInteractive(node) ? 'static' : 'none'
    group.cursor = canDrag ? 'move' : 'default'
    group.hitArea = new Rectangle(0, 0, cardWidth, cardHeight)
    group.on('pointerdown', (event: FederatedPointerEvent) => this.onNodePointerDown(event, node))
    const editRegion = new Container()
    editRegion.position.set(36, 0)
    editRegion.hitArea = new Rectangle(0, 0, Math.max(0, cardWidth - 36), cardHeight)
    editRegion.eventMode = canDrag ? 'static' : 'none'
    editRegion.cursor = canDrag ? 'pointer' : 'default'
    editRegion.on('pointerdown', (event: FederatedPointerEvent) => event.stopPropagation())
    editRegion.on('pointertap', (event: FederatedPointerEvent) => {
      event.stopPropagation()
      this.store.actions.setSelection([node.id], [])
      this.editNode(node, 'process')
    })
    group.addChild(background, title, editRegion)
    const updateAt = (x: number, y: number) => this.positionObject(group, x, y - cardHeight - gap, this.nodeHeight(node) + .02)
    updateAt(node.x, node.y)
    this.content.addChild(group)
    return { part: group, updateAt }
  }

  private resizeHandleCorners(node: CanvasNode, elevation: number) {
    const corners = projectCameraRectangle(this.projector(), node.x, node.y, node.x + node.width, node.y + node.height, elevation)
    const screenWidth = corners ? Math.max(...corners.map((point) => point.x)) - Math.min(...corners.map((point) => point.x)) : 0
    const screenHeight = corners ? Math.max(...corners.map((point) => point.y)) - Math.min(...corners.map((point) => point.y)) : 0
    return nodeResizeHandleCorners(screenWidth, screenHeight, node.node_type !== 'bpmnLane')
  }

  private beginNodeResize(event: FederatedPointerEvent, node: CanvasNode, corner: NodeResizeHandleCorner, elevation: number) {
    event.stopPropagation()
    const world = this.screenToWorld(event.global, elevation)
    this.drag = {
      kind: 'node', mode: 'resize', resizeCorner: corner,
      id: node.id, origin: world.clone(), startX: node.width, startY: node.height,
      resizeStartNodeX: node.x, resizeStartNodeY: node.y, dragPlaneHeight: elevation,
    }
  }

  private addResizeHandles(container: Container, node: CanvasNode) {
    const elevation = this.nodeSurfaceHeight(node)
    const matrix = this.projector().localMatrix(node.x, node.y, elevation)
    const scaleX = Math.max(.05, Math.hypot(matrix.a, matrix.b))
    const scaleY = Math.max(.05, Math.hypot(matrix.c, matrix.d))
    for (const corner of this.resizeHandleCorners(node, elevation)) {
      const handle = new Graphics()
        .circle(0, 0, NODE_RESIZE_HANDLE_RADIUS_PX)
        .fill(0xffffff)
        .stroke({ color: this.theme.primary, width: 2 })
      handle.scale.set(1 / scaleX, 1 / scaleY)
      handle.hitArea = new Circle(0, 0, NODE_RESIZE_HANDLE_HIT_RADIUS_PX)
      handle.position.set(corner.endsWith('left') ? 0 : node.width, corner.startsWith('top') ? 0 : node.height)
      handle.eventMode = 'static'
      handle.cursor = corner === 'top-left' || corner === 'bottom-right' ? 'nwse-resize' : 'nesw-resize'
      handle.label = `resize-${corner}`
      this.touchDirectTargets.set(handle, null)
      handle.on('pointerdown', (event: FederatedPointerEvent) => this.beginNodeResize(event, node, corner, elevation))
      container.addChild(handle)
    }
  }

  private addProjectedResizeHandle(node: CanvasNode, elevation: number, corner: NodeResizeHandleCorner) {
    const handle = new Graphics()
      .circle(0, 0, NODE_RESIZE_HANDLE_RADIUS_PX)
      .fill(0xffffff)
      .stroke({ color: this.theme.primary, width: 2 })
    handle.hitArea = new Circle(0, 0, NODE_RESIZE_HANDLE_HIT_RADIUS_PX)
    handle.eventMode = 'static'
    handle.cursor = corner === 'top-left' || corner === 'bottom-right' ? 'nwse-resize' : 'nesw-resize'
    handle.label = `resize-${corner}`
    this.touchDirectTargets.set(handle, null)
    handle.on('pointerdown', (event: FederatedPointerEvent) => this.beginNodeResize(event, node, corner, elevation))
    const updateAt = (x: number, y: number, width = node.width, height = node.height) => {
      handle.setFromMatrix(Matrix.IDENTITY)
      const point = this.projector().project(
        corner.endsWith('left') ? x : x + width,
        corner.startsWith('top') ? y : y + height,
        elevation,
      )
      handle.visible = point.visible
      if (point.visible) handle.position.set(point.x, point.y)
    }
    updateAt(node.x, node.y)
    this.content.addChild(handle)
    return { part: handle, updateAt }
  }

  private addProjectedResizeHandles(node: CanvasNode, elevation: number) {
    const handles = this.resizeHandleCorners(node, elevation).map((corner) => this.addProjectedResizeHandle(node, elevation, corner))
    return {
      parts: handles.map((handle) => handle.part),
      updateAt: (x: number, y: number, width = node.width, height = node.height) => {
        for (const handle of handles) handle.updateAt(x, y, width, height)
      },
    }
  }

  private addProjectedContainerInteraction(node: CanvasNode, elevation: number) {
    const target = new Graphics()
    target.eventMode = this.nodeIsInteractive(node) ? 'static' : 'none'
    target.cursor = this.nodeIsInteractive(node) ? (node.locked ? 'not-allowed' : 'move') : 'default'
    target.on('pointerdown', (event: FederatedPointerEvent) => this.onNodePointerDown(event, node))
    const updateAt = (x: number, y: number, width = node.width, height = node.height) => {
      target.setFromMatrix(Matrix.IDENTITY)
      target.clear()
      const corners = projectCameraRectangle(this.projector(), x, y, x + width, y + height, elevation)
      target.visible = Boolean(corners)
      if (!corners) {
        delete this.projectedGenericContainerCorners[node.id]
        return
      }
      this.projectedGenericContainerCorners[node.id] = corners.map((point) => ({ x: point.x, y: point.y }))
      if (this.traceScreenPolygon(target, corners)) target.fill({ color: 0xffffff, alpha: .001 })
    }
    updateAt(node.x, node.y)
    this.content.addChild(target)
    return { part: target, updateAt }
  }

  private dbmlRelationshipPresentationEndpoints(
    edge: CanvasEdge,
    positions?: ReadonlyMap<string, TransientNodeGeometry>,
  ): EdgeEndpointPresentation | null {
    if (edge.style.dbmlRelationship !== true || edge.style.manualRoute === true) return null
    const sourceRaw = edge.source_node_id ? this.store.doc.board.nodes[edge.source_node_id] : undefined
    const targetRaw = edge.target_node_id ? this.store.doc.board.nodes[edge.target_node_id] : undefined
    const sourceNode = this.collapsedDbmlGroupForNode(sourceRaw) || sourceRaw
    const targetNode = this.collapsedDbmlGroupForNode(targetRaw) || targetRaw
    if (!sourceNode || !targetNode) return null
    const bounds = (candidate: CanvasNode) => {
      const transient = positions?.get(candidate.id)
      const visual = nodeVisualSizeForTransientGeometry(candidate, this.snapshot, this.store.doc.board, transient)
      return {
        x: transient?.x ?? candidate.x,
        y: transient?.y ?? candidate.y,
        width: visual.width,
        height: candidate.node_type === 'dbmlTableGroup' && this.collapsedDbmlGroupIds.has(candidate.id)
          ? DBML_COLLAPSED_GROUP_HEIGHT
          : visual.height,
      }
    }
    const ports = dbmlRelationshipPorts(bounds(sourceNode), bounds(targetNode))
    const selfRelationship = edge.source_node_id === edge.target_node_id
    return {
      source: { port: ports.source, offset: selfRelationship ? 0.25 : 0.5 },
      target: { port: ports.target, offset: selfRelationship ? 0.75 : 0.5 },
    }
  }

  private endpoint(
    edge: CanvasEdge,
    source: boolean,
    positions?: ReadonlyMap<string, TransientNodeGeometry>,
    presentationEndpoints?: EdgeEndpointPresentation | null,
  ) {
    const nodeId = source ? edge.source_node_id : edge.target_node_id
    const rawNode = nodeId ? this.store.doc.board.nodes[nodeId] : undefined
    const node = this.collapsedDbmlGroupForNode(rawNode) || rawNode
    if (node) {
      const transientPosition = positions?.get(node.id)
      const position = transientPosition || node
      const visualSize = nodeVisualSizeForTransientGeometry(node, this.snapshot, this.store.doc.board, transientPosition)
      const width = visualSize.width
      const height = node.node_type === 'dbmlTableGroup' && this.collapsedDbmlGroupIds.has(node.id)
        ? DBML_COLLAPSED_GROUP_HEIGHT
        : visualSize.height
      const edgeEndpoint = presentationEndpoints?.[source ? 'source' : 'target'] || (source ? edge.source : edge.target)
      const port = String(edgeEndpoint.port || '')
      if (port === 'top' || port === 'right' || port === 'bottom' || port === 'left') {
        return connectorAnchorPoint({
          x: position.x,
          y: position.y,
          width,
          height,
          node_type: node.node_type,
          shape: node.node_type === 'bpmnGateway' || node.payload.nodeShape === 'diamond'
            ? 'diamond'
            : ['circle', 'bpmnStartEvent', 'bpmnIntermediateEvent', 'bpmnBoundaryEvent', 'bpmnEndEvent'].includes(node.node_type) || node.payload.nodeShape === 'circle'
              ? 'circle'
              : node.payload.nodeShape === 'pill'
                ? 'pill'
                : 'rectangle',
        }, port, edgeEndpoint.offset)
      }
      return { x: position.x + width / 2, y: position.y + height / 2 }
    }
    const point = source ? edge.source : edge.target
    return { x: Number(point.x) || 0, y: Number(point.y) || 0 }
  }

  private connectorDisplayNode(nodeId: string | null | undefined) {
    const rawNode = nodeId ? this.store.doc.board.nodes[nodeId] : undefined
    return this.collapsedDbmlGroupForNode(rawNode) || rawNode
  }

  private connectorAnchorBounds(node: CanvasNode) {
    const size = nodeVisualSize(node, this.snapshot, this.store.doc.board)
    const height = node.node_type === 'dbmlTableGroup' && this.collapsedDbmlGroupIds.has(node.id)
      ? DBML_COLLAPSED_GROUP_HEIGHT
      : size.height
    const circular = ['circle', 'bpmnStartEvent', 'bpmnIntermediateEvent', 'bpmnBoundaryEvent', 'bpmnEndEvent'].includes(node.node_type)
      || node.payload.nodeShape === 'circle'
    const diamond = node.node_type === 'bpmnGateway' || node.payload.nodeShape === 'diamond'
    const pill = node.payload.nodeShape === 'pill'
    return {
      x: node.x,
      y: node.y,
      width: size.width,
      height,
      node_type: node.node_type,
      shape: diamond ? 'diamond' as const : circular ? 'circle' as const : pill ? 'pill' as const : 'rectangle' as const,
    }
  }

  private connectorAnchorsForNode(node: CanvasNode) {
    return connectorAnchors(this.connectorAnchorBounds(node))
  }

  private connectorNodeAtScreen(pointerScreen: EdgePoint, allowedNodeId?: string | null) {
    const board = this.store.doc.board
    const candidateIds = allowedNodeId
      ? [allowedNodeId]
      : (this.nodeHitPaintOrder.length ? [...this.nodeHitPaintOrder].reverse() : [...board.order].reverse())
    const seenDisplayIds = new Set<string>()
    const projector = this.projector()
    for (const candidateId of candidateIds) {
      const rawNode = board.nodes[candidateId]
      if (!rawNode || (!allowedNodeId && (this.collapsedDbmlGroupForNode(rawNode) || rawNode.node_type === 'bpmnGroup'))) continue
      const displayNode = this.connectorDisplayNode(candidateId)
      if (
        !displayNode
        || seenDisplayIds.has(displayNode.id)
        || displayNode.hidden
        || isCanvasLayerHidden(board, displayNode.layer_index)
        || !this.nodeIsInteractive(displayNode)
      ) continue
      seenDisplayIds.add(displayNode.id)
      const world = projector.unproject(pointerScreen.x, pointerScreen.y, this.nodeSurfaceHeight(displayNode))
      if (!world || !connectorBoundsContainsPoint(this.connectorAnchorBounds(displayNode), world)) continue
      return { nodeId: allowedNodeId || displayNode.id, displayNode }
    }
    return null
  }

  private connectorAnchorTargetForNode(nodeId: string, pointerScreen: EdgePoint, radiusPx: number) {
    const node = this.connectorDisplayNode(nodeId)
    if (!node || node.hidden || !this.nodeIsInteractive(node) || isCanvasLayerHidden(this.store.doc.board, node.layer_index)) return null
    const height = this.nodeSurfaceHeight(node)
    const anchors = this.connectorAnchorsForNode(node)
    const anchor = nearestConnectorAnchorInScreenSpace(
      anchors,
      pointerScreen,
      (point) => this.screenFromWorld(point.x, point.y, height),
      radiusPx,
    )
    return anchor ? { nodeId, displayNode: node, anchor } : null
  }

  private connectorAnchorTargetAt(pointerScreen: EdgePoint, allowedNodeId?: string | null) {
    const candidateIds = allowedNodeId
      ? [allowedNodeId]
      : (this.nodeHitPaintOrder.length
        ? [...this.nodeHitPaintOrder].reverse()
        : [...this.store.doc.board.order].reverse()).filter((id) => {
        const node = this.store.doc.board.nodes[id]
        return Boolean(node && node.node_type !== 'bpmnGroup' && !node.hidden && this.nodeIsInteractive(node) && !this.collapsedDbmlGroupForNode(node) && !this.foldHidden(node) && !isCanvasLayerHidden(this.store.doc.board, node.layer_index))
      })
    let best: ReturnType<CanvasEngine['connectorAnchorTargetForNode']> = null
    let bestDistance = Number.POSITIVE_INFINITY
    for (const nodeId of candidateIds) {
      const candidate = this.connectorAnchorTargetForNode(nodeId, pointerScreen, CONNECTOR_SNAP_RADIUS_PX)
      if (!candidate) continue
      const projected = this.screenFromWorld(candidate.anchor.x, candidate.anchor.y, this.nodeSurfaceHeight(candidate.displayNode))
      const distance = Math.hypot(projected.x - pointerScreen.x, projected.y - pointerScreen.y)
      if (distance >= bestDistance) continue
      best = candidate
      bestDistance = distance
    }
    if (best) return best

    const containedNode = this.connectorNodeAtScreen(pointerScreen, allowedNodeId)
    return containedNode
      ? this.connectorAnchorTargetForNode(containedNode.nodeId, pointerScreen, Number.POSITIVE_INFINITY)
      : null
  }

  private connectorIndicatorNodeIdAt(pointerScreen: EdgePoint, allowedNodeId?: string | null) {
    return this.connectorNodeAtScreen(pointerScreen, allowedNodeId)?.nodeId || null
  }

  private managedConnectorEdge(edge: CanvasEdge) {
    return isHierarchyEdge(edge)
      || edge.style.bpmnFlow === true
      || edge.style.dbmlRelationship === true
      || edge.style.orgChartReporting === true
  }

  private cloneConnectorEdge(edge: CanvasEdge): CanvasEdge {
    return {
      ...edge,
      source: { ...edge.source },
      target: { ...edge.target },
      waypoints: edge.waypoints.map((point) => ({ ...point })),
      style: { ...edge.style },
    }
  }

  private edgeWaypointHeight(edge: CanvasEdge, waypointIndex: number) {
    const progress = (waypointIndex + 1) / (edge.waypoints.length + 1)
    const fromHeight = this.endpointHeight(edge, true)
    return fromHeight + (this.endpointHeight(edge, false) - fromHeight) * progress
  }

  private snapEdgeWaypoint(edge: CanvasEdge, waypointIndex: number, point: EdgePoint, pointerScreen: EdgePoint, bypass: boolean): EdgePoint {
    if (bypass || !this.connectorSnapping.orthogonal || edge.routing !== 'smoothstep') return point
    const candidates = [
      this.endpoint(edge, true),
      ...edge.waypoints.filter((_, index) => index !== waypointIndex),
      this.endpoint(edge, false),
    ]
    const height = this.edgeWaypointHeight(edge, waypointIndex)
    const snapped = { ...point }
    let bestXDistance = CONNECTOR_SNAP_RADIUS_PX + Number.EPSILON
    for (const candidate of candidates) {
      const projected = this.screenFromWorld(candidate.x, snapped.y, height)
      const distance = Math.hypot(projected.x - pointerScreen.x, projected.y - pointerScreen.y)
      if (distance > CONNECTOR_SNAP_RADIUS_PX || distance >= bestXDistance) continue
      snapped.x = candidate.x
      bestXDistance = distance
    }
    let bestYDistance = CONNECTOR_SNAP_RADIUS_PX + Number.EPSILON
    for (const candidate of candidates) {
      const projected = this.screenFromWorld(snapped.x, candidate.y, height)
      const distance = Math.hypot(projected.x - pointerScreen.x, projected.y - pointerScreen.y)
      if (distance > CONNECTOR_SNAP_RADIUS_PX || distance >= bestYDistance) continue
      snapped.y = candidate.y
      bestYDistance = distance
    }
    return snapped
  }

  private edgeEndpointEqual(left: CanvasEdge['source'], right: CanvasEdge['source']) {
    return left.x === right.x && left.y === right.y && left.port === right.port && left.offset === right.offset
  }

  private refreshNewEdgePreview(drag: DragState, pointerScreen: EdgePoint, pointerWorld: EdgePoint, bypass: boolean) {
    if (!this.edgeStart || !drag.id) return
    const snap = bypass ? null : this.connectorAnchorTargetAt(pointerScreen)
    const sourceNode = this.edgeStart.nodeId ? this.store.doc.board.nodes[this.edgeStart.nodeId] : undefined
    const sourceAnchor = sourceNode && !this.edgeStart.port
      ? this.connectorAnchorTargetForNode(sourceNode.id, pointerScreen, Number.POSITIVE_INFINITY)?.anchor
      : null
    const targetNode = snap?.nodeId ? this.store.doc.board.nodes[snap.nodeId] : undefined
    const sourceProcess = bpmnProcessForNode(this.store.doc.board, sourceNode)
    const targetProcess = bpmnProcessForNode(this.store.doc.board, targetNode)
    const connectionTool = this.store.$tool.get()
    const bpmnFlow = Boolean(sourceNode && targetNode && sourceProcess && targetProcess && sourceProcess.id === targetProcess.id && isBpmnFlowNode(sourceNode) && isBpmnFlowNode(targetNode))
    const sourcePoolId = bpmnPoolForNode(this.store.doc.board, sourceNode)?.id || sourceProcess?.id
    const targetPoolId = bpmnPoolForNode(this.store.doc.board, targetNode)?.id || targetProcess?.id
    const associationFlow = bpmnFlow && connectionTool === 'line'
    const messageFlow = bpmnFlow && !associationFlow && sourcePoolId !== targetPoolId
    const sourceEndpoint: CanvasEdge['source'] = this.edgeStart.nodeId && (this.edgeStart.port || sourceAnchor)
      ? { port: this.edgeStart.port || sourceAnchor!.port, offset: this.edgeStart.offset || sourceAnchor!.offset }
      : { x: this.edgeStart.x, y: this.edgeStart.y }
    const targetEndpoint: CanvasEdge['target'] = snap
      ? { port: snap.anchor.port, offset: snap.anchor.offset }
      : { x: pointerWorld.x, y: pointerWorld.y }
    const draft: CanvasEdge = {
      id: drag.id,
      board_id: this.store.doc.board.id,
      source_node_id: this.edgeStart.nodeId || null,
      target_node_id: snap?.nodeId || null,
      source: sourceEndpoint,
      target: targetEndpoint,
      waypoints: [],
      routing: DEFAULT_CANVAS_EDGE_ROUTING,
      style: {
        stroke: bpmnFlow ? '#e9e3d6' : '#004fbd',
        layerIndex: this.store.$activeLayer.get(),
        ...(bpmnFlow ? { bpmnFlow: true, bpmnFlowKind: associationFlow ? 'association' : messageFlow ? 'message' : 'sequence' } : {}),
        ...(associationFlow ? { lineStyle: 'dotted' } : {}),
        ...(messageFlow ? { lineStyle: 'dashed' } : {}),
      },
      label: '',
      directed: bpmnFlow ? !associationFlow : connectionTool === 'arrow',
      rewirable: true,
      sort_order: this.store.doc.board.order.length,
      revision: 0,
    }
    drag.edgeDraft = draft
    drag.edgePreviewFrom = this.endpoint(draft, true)
    drag.edgePreviewTo = snap ? this.endpoint(draft, false) : pointerWorld
    drag.edgeSnapNodeId = snap?.nodeId
    drag.edgeSnapAnchor = snap?.anchor
    drag.edgeIndicatorNodeId = snap?.nodeId
      || this.connectorIndicatorNodeIdAt(pointerScreen)
      || this.edgeStart.nodeId
    if (!snap && drag.edgeIndicatorNodeId === this.edgeStart.nodeId) {
      drag.edgeSnapAnchor = sourceAnchor || (this.edgeStart.port && this.edgeStart.offset != null
        ? { x: this.edgeStart.x, y: this.edgeStart.y, port: this.edgeStart.port, offset: this.edgeStart.offset }
        : undefined)
    }
  }

  private refreshEdgeEndpointPreview(drag: DragState, pointerScreen: EdgePoint, pointerWorld: EdgePoint, bypass: boolean) {
    const original = drag.edgeOriginal
    if (!original || !drag.edgeEnd) return
    const source = drag.edgeEnd === 'source'
    const originalNodeId = source ? original.source_node_id : original.target_node_id
    const managed = this.managedConnectorEdge(original)
    const bpmnFlow = original.style.bpmnFlow === true
    const rawSnap = bypass || (managed && !bpmnFlow && !originalNodeId)
      ? null
      : this.connectorAnchorTargetAt(pointerScreen, managed && !bpmnFlow ? originalNodeId : undefined)
    let snap = rawSnap
    drag.edgeRejectionReason = undefined
    if (isOrgChartReportingEdge(original)) {
      const candidate = bypass ? null : this.connectorAnchorTargetAt(pointerScreen)
      const candidateSourceId = source ? candidate?.nodeId : original.source_node_id
      const candidateTargetId = source ? original.target_node_id : candidate?.nodeId
      const policy = orgChartReportingPolicy(this.store.doc.board, candidateSourceId, candidateTargetId, original.id)
      snap = policy.allowed ? candidate : null
      drag.edgeRejectionReason = policy.allowed ? undefined : policy.reason
    } else if (bpmnFlow) {
      const candidateSourceId = source ? rawSnap?.nodeId : original.source_node_id
      const candidateTargetId = source ? original.target_node_id : rawSnap?.nodeId
      const policy = bpmnEdgeReconnectionPolicy(this.store.doc.board, candidateSourceId, candidateTargetId)
      snap = policy.allowed ? rawSnap : null
      drag.edgeRejectionReason = policy.allowed ? undefined : policy.reason
    }
    const draft = this.cloneConnectorEdge(original)
    const endpoint = snap
      ? { port: snap.anchor.port, offset: snap.anchor.offset }
      : { x: pointerWorld.x, y: pointerWorld.y }
    let patch: Partial<CanvasEdge> | null = null
    if (isOrgChartReportingEdge(original)) {
      if (snap) {
        const previousEndpoint = source ? original.source : original.target
        const nextNodeId = snap.nodeId
        const previousNodeId = source ? original.source_node_id : original.target_node_id
        if (source) {
          draft.source_node_id = nextNodeId
          draft.source = endpoint
        } else {
          draft.target_node_id = nextNodeId
          draft.target = endpoint
        }
        if (nextNodeId !== previousNodeId || !this.edgeEndpointEqual(previousEndpoint, endpoint)) {
          patch = source
            ? { source_node_id: nextNodeId, source: endpoint }
            : { target_node_id: nextNodeId, target: endpoint }
        }
      }
    } else if (bpmnFlow) {
      if (snap) {
        const previousEndpoint = source ? original.source : original.target
        const nextNodeId = snap.nodeId
        const previousNodeId = source ? original.source_node_id : original.target_node_id
        if (source) {
          draft.source_node_id = nextNodeId
          draft.source = endpoint
        } else {
          draft.target_node_id = nextNodeId
          draft.target = endpoint
        }
        if (nextNodeId !== previousNodeId || !this.edgeEndpointEqual(previousEndpoint, endpoint)) {
          patch = source
            ? { source_node_id: nextNodeId, source: endpoint }
            : { target_node_id: nextNodeId, target: endpoint }
          if (nextNodeId !== previousNodeId) {
            draft.waypoints = []
            patch.waypoints = []
          }
        }
      }
    } else if (managed) {
      if (snap) {
        const previousEndpoint = source ? original.source : original.target
        if (!this.edgeEndpointEqual(previousEndpoint, endpoint)) {
          if (source) draft.source = endpoint
          else draft.target = endpoint
          patch = source ? { source: endpoint } : { target: endpoint }
        }
      }
    } else if (source) {
      draft.source_node_id = snap?.nodeId || null
      draft.source = endpoint
      if (draft.source_node_id !== original.source_node_id || !this.edgeEndpointEqual(original.source, endpoint)) {
        patch = { source_node_id: draft.source_node_id, source: endpoint }
      }
    } else {
      draft.target_node_id = snap?.nodeId || null
      draft.target = endpoint
      if (draft.target_node_id !== original.target_node_id || !this.edgeEndpointEqual(original.target, endpoint)) {
        patch = { target_node_id: draft.target_node_id, target: endpoint }
      }
    }
    if (patch) {
      const style = { ...original.style, manualRoute: bpmnFlow ? false : true }
      draft.style = style
      patch.style = style
    }
    drag.edgeDraft = draft
    drag.edgeCommitPatch = patch
    const keepsEndpointAttached = managed && !bpmnFlow
    drag.edgePreviewFrom = source && !snap && !keepsEndpointAttached ? pointerWorld : this.endpoint(draft, true)
    drag.edgePreviewTo = !source && !snap && !keepsEndpointAttached ? pointerWorld : this.endpoint(draft, false)
    drag.edgeSnapNodeId = snap?.nodeId
    drag.edgeSnapAnchor = snap?.anchor
    drag.edgeIndicatorNodeId = snap?.nodeId
      || this.connectorIndicatorNodeIdAt(pointerScreen, isOrgChartReportingEdge(original) || bpmnFlow ? undefined : managed ? originalNodeId : undefined)
      || (managed && !bpmnFlow ? originalNodeId || undefined : undefined)
  }

  private refreshEdgeWaypointPreview(drag: DragState, pointerScreen: EdgePoint, pointerWorld: EdgePoint, bypass: boolean) {
    const original = drag.edgeOriginal
    const waypointIndex = drag.edgeWaypointIndex
    if (!original || waypointIndex == null || !original.waypoints[waypointIndex]) return
    const draft = this.cloneConnectorEdge(original)
    const point = this.snapEdgeWaypoint(draft, waypointIndex, pointerWorld, pointerScreen, bypass)
    draft.waypoints[waypointIndex] = point
    const changed = point.x !== original.waypoints[waypointIndex].x || point.y !== original.waypoints[waypointIndex].y
    if (changed) draft.style = { ...original.style, manualRoute: true }
    drag.edgeDraft = draft
    drag.edgeCommitPatch = changed ? { waypoints: draft.waypoints, style: draft.style } : null
    drag.edgePreviewFrom = this.endpoint(draft, true)
    drag.edgePreviewTo = this.endpoint(draft, false)
    drag.edgeSnapNodeId = undefined
    drag.edgeSnapAnchor = undefined
    drag.edgeIndicatorNodeId = undefined
  }

  private refreshDetachedEdgeMovePreview(drag: DragState, pointerWorld: EdgePoint) {
    const original = drag.edgeOriginal
    if (!original) return
    const geometry = translatedDetachedEdgeGeometry(original, {
      x: pointerWorld.x - drag.origin.x,
      y: pointerWorld.y - drag.origin.y,
    })
    if (!geometry) return
    const draft = this.cloneConnectorEdge(original)
    Object.assign(draft, geometry)
    const changed = pointerWorld.x !== drag.origin.x || pointerWorld.y !== drag.origin.y
    drag.edgeDraft = draft
    drag.edgeCommitPatch = changed ? geometry : null
    drag.edgePreviewFrom = this.endpoint(draft, true)
    drag.edgePreviewTo = this.endpoint(draft, false)
    drag.edgeSnapNodeId = undefined
    drag.edgeSnapAnchor = undefined
    drag.edgeIndicatorNodeId = undefined
  }

  private drawConnectorAnchorIndicators(nodeId: string, active?: ConnectorAnchor) {
    const node = this.connectorDisplayNode(nodeId)
    if (!node) return 0
    const height = this.nodeSurfaceHeight(node)
    const anchors = this.connectorAnchorsForNode(node)
    for (const anchor of anchors) {
      const projected = this.screenFromWorld(anchor.x, anchor.y, height)
      const selected = active?.port === anchor.port && active.offset === anchor.offset
      this.connectorAnchorGraphic.circle(projected.x, projected.y, selected ? 6 : 4)
        .fill({ color: selected ? this.theme.accent : this.theme.background, alpha: selected ? 1 : .88 })
        .stroke({ color: selected ? this.theme.accent : this.theme.primary, width: selected ? 2.5 : 1.5, alpha: 1 })
    }
    return anchors.length
  }

  private drawConnectorDragPreview(drag: DragState) {
    this.connectorPreviewGraphic.clear()
    this.connectorAnchorGraphic.clear()
    const edge = drag.edgeDraft
    const from = drag.edgePreviewFrom
    const to = drag.edgePreviewTo
    let route: EdgePoint[] = []
    if (edge && from && to) {
      route = this.projectedEdgePoints(
        edgePathPoints(edge, from, to),
        this.endpointHeight(edge, true),
        this.endpointHeight(edge, false),
      )
      if (route.length >= 2) {
        this.traceEdgePath(this.connectorPreviewGraphic, route)
        this.connectorPreviewGraphic.stroke({ color: this.theme.accent, width: 3, alpha: .95 })
        const notation = canvasEdgeNotation(edge)
        const length = edgePathLength(route)
        this.drawEdgeMarker(this.connectorPreviewGraphic, notation.targetMarker, route.at(-1)!, sampleEdgePath(route, length).angle, this.theme.accent, 1, true)
        this.drawEdgeMarker(this.connectorPreviewGraphic, notation.sourceMarker, route[0], sampleEdgePath(route, 0).angle + Math.PI, this.theme.accent, 1, true)
      }
    }
    const anchorCount = drag.edgeIndicatorNodeId
      ? this.drawConnectorAnchorIndicators(drag.edgeIndicatorNodeId, drag.edgeSnapAnchor)
      : 0
    this.app.canvas.dataset.connectorPreviewActive = 'true'
    this.app.canvas.dataset.connectorPreviewRoute = JSON.stringify(route)
    this.app.canvas.dataset.connectorAnchorCount = String(anchorCount)
  }

  private refreshConnectorDragPreview(pointerScreen: EdgePoint, bypass: boolean) {
    const drag = this.drag
    if (!drag || !['edge', 'edge-move', 'edge-end', 'edge-waypoint'].includes(drag.kind)) return
    drag.edgePointerScreen = { x: pointerScreen.x, y: pointerScreen.y }
    drag.edgeBypassSnapping = bypass
    const pointerWorld = this.screenToWorld(pointerScreen, drag.dragPlaneHeight ?? this.layerHeight(this.store.$activeLayer.get()))
    if (drag.kind === 'edge') this.refreshNewEdgePreview(drag, pointerScreen, pointerWorld, bypass)
    else if (drag.kind === 'edge-move') this.refreshDetachedEdgeMovePreview(drag, pointerWorld)
    else if (drag.kind === 'edge-end') this.refreshEdgeEndpointPreview(drag, pointerScreen, pointerWorld, bypass)
    else this.refreshEdgeWaypointPreview(drag, pointerScreen, pointerWorld, bypass)
    this.drawConnectorDragPreview(drag)
  }

  private clearConnectorDragPreview() {
    this.connectorPreviewGraphic.clear()
    this.connectorAnchorGraphic.clear()
    this.app.canvas.dataset.connectorPreviewActive = 'false'
    this.app.canvas.dataset.connectorPreviewRoute = '[]'
    this.app.canvas.dataset.connectorAnchorCount = '0'
  }

  private edgeSelectionPaint(edge: CanvasEdge) {
    const dbmlColors = edge.style.dbmlRelationship === true
      ? canvasDbmlRelationshipColors(edge.style.stroke, this.theme)
      : null
    const paint = canvasEdgeSelectionPaint(
      edge, this.store.$selection.get(), this.theme,
      dbmlColors?.normal ?? canvasEdgeStrokeColor(edge.style, this.theme),
      dbmlColors?.highlighted ?? this.theme.primary,
      dbmlColors?.highlighted ?? this.theme.edgeHighlight,
    )
    if (dbmlColors) return { ...paint, width: paint.emphasized ? 2 : 1 }
    const configuredWidth = typeof edge.style.strokeWidth === 'number' && Number.isFinite(edge.style.strokeWidth)
      ? Math.max(1, Math.min(12, edge.style.strokeWidth))
      : 2
    return {
      ...paint,
      width: paint.emphasized ? Math.max(4, configuredWidth + 2) : configuredWidth,
    }
  }

  private drawEdgeStroke(graphic: Graphics, route: EdgePoint[], edge: CanvasEdge, alpha: number, visualScale = 1) {
    const paint = this.edgeSelectionPaint(edge)
    const notation = canvasEdgeNotation(edge)
    if (notation.linePattern !== 'solid') {
      let previousDashEnd: EdgePoint | null = null
      const dashLength = notation.linePattern === 'dotted' ? 1 : 7
      const gapLength = notation.linePattern === 'dotted' ? 5 : 5
      for (const dash of edgePathDashSegments(route, dashLength, gapLength)) {
        if (!previousDashEnd || Math.hypot(dash.from.x - previousDashEnd.x, dash.from.y - previousDashEnd.y) > 0.001) {
          graphic.moveTo(dash.from.x, dash.from.y)
        }
        graphic.lineTo(dash.to.x, dash.to.y)
        previousDashEnd = dash.to
      }
    } else this.traceEdgePath(graphic, route)
    graphic.stroke({
      color: paint.color,
      width: Math.max(1, paint.width * (0.25 + visualScale * 0.75)),
      alpha: 0.9 * alpha * visualScale,
      ...(notation.linePattern === 'dotted' ? { cap: 'round' as const } : {}),
    })
    const totalLength = edgePathLength(route)
    this.drawEdgeMarker(
      graphic,
      notation.targetMarker,
      route.at(-1)!,
      sampleEdgePath(route, totalLength).angle,
      paint.color,
      alpha * visualScale,
      paint.emphasized,
    )
    this.drawEdgeMarker(
      graphic,
      notation.sourceMarker,
      route[0],
      sampleEdgePath(route, 0).angle + Math.PI,
      paint.color,
      alpha * visualScale,
      paint.emphasized,
    )
  }

  private drawEdge(edge: CanvasEdge, initialPositions?: ReadonlyMap<string, TransientNodeGeometry>, overscanPx?: number) {
    const fromHeight = this.endpointHeight(edge, true)
    const toHeight = this.endpointHeight(edge, false)
    const geometryAt = (positions?: ReadonlyMap<string, TransientNodeGeometry>) => {
      const presentationEndpoints = this.dbmlRelationshipPresentationEndpoints(edge, positions)
      const from = this.endpoint(edge, true, positions, presentationEndpoints)
      const to = this.endpoint(edge, false, positions, presentationEndpoints)
      const waypoints = positions ? edgeWaypointsForNodePositions(this.store.doc.board, edge, positions) : edge.waypoints
      const routeEdge = waypoints === edge.waypoints && !presentationEndpoints ? edge : {
        ...edge,
        waypoints,
        ...(presentationEndpoints ? {
          source: { ...edge.source, ...presentationEndpoints.source },
          target: { ...edge.target, ...presentationEndpoints.target },
        } : {}),
      }
      return {
        from,
        to,
        projectedRoute: this.projectedEdgePoints(edgePathPoints(routeEdge, from, to), fromHeight, toHeight),
      }
    }
    const initialGeometry = geometryAt(initialPositions)
    const projectedRoute = initialGeometry.projectedRoute
    if (projectedRoute.length < 2 || !envelopeIntersectsViewport(projectedPolylineEnvelope(projectedRoute), this.app.screen, overscanPx)) {
      this.sceneMetrics.culledEdges += 1
      return
    }
    this.sceneMetrics.visibleEdges += 1
    const { selected, connected } = this.edgeSelectionPaint(edge)
    const alpha = this.layerAlpha(canvasEdgeLayer(this.store.doc.board, edge))
    const notation = canvasEdgeNotation(edge)
    const relationshipOverviewScale = edge.style.dbmlRelationship === true && !selected && !connected && !this.dbmlFocus
      ? dbmlRelationshipOverviewScale(this.store.$camera.get().zoom)
      : 1

    const hitTarget = new Graphics()
    this.traceEdgePath(hitTarget, projectedRoute)
    hitTarget.stroke({ color: 0xffffff, width: EDGE_HIT_STROKE_WIDTH_PX, alpha: 0.001 })
    hitTarget.eventMode = this.edgeIsInteractive(edge) ? 'static' : 'none'
    hitTarget.cursor = this.edgeIsInteractive(edge) ? 'pointer' : 'default'
    hitTarget.alpha = alpha
    hitTarget.on('pointerdown', (event: FederatedPointerEvent) => {
      event.stopPropagation()
      this.store.actions.setTimelineTaskSelection([])
      const next = selectionForObjectClick(this.store.$selection.get(), 'edge', edge.id, {
        toggle: event.ctrlKey || event.metaKey,
        additive: event.shiftKey,
      })
      this.store.actions.setSelection(next.nodes, next.edges)
    })
    this.dbmlNotesTooltip?.bindRelationship(hitTarget, this.store.doc.board, edge)
    this.content.addChild(hitTarget)

    const graphic = new Graphics()
    graphic.eventMode = 'none'
    // Emphasis stays above specialist container fills without stealing hit targets.
    ;(connected && edge.style.dbmlRelationship !== true ? this.edgeHighlights : this.content).addChild(graphic)
    let flow: AnimatedEdgeFlow | undefined
    if (
      edge.style.dbmlRelationship !== true
      && isEdgeAnimationEnabled(edge)
      && this.flowAnimation.speed !== 'static'
      && !this.prefersReducedMotion()
      && edgePathLength(projectedRoute) >= 8
      && allocateAnimatedEdge(this.sceneBudgetUsage)
    ) flow = this.addAnimatedEdgeFlow(edge.id, projectedRoute, alpha)
    // Dense schemas become unreadable when every foreign-key mapping is
    // painted at once. The relationship hover tooltip remains available; keep
    // a persistent label only for the explicitly selected edge.
    const dbmlLabelReadable = edge.style.dbmlRelationship !== true || selected
    let labelContainer: Container | undefined
    let labelSizes: EdgeLabelSizes | undefined
    let labelPlacement: EdgeLabelPlacement | undefined
    let showLabelVariant: ((variant: EdgeLabelVariant) => void) | undefined
    if (edge.label && dbmlLabelReadable && allocateEdgeLabel(this.sceneBudgetUsage)) {
      const labelPaint = canvasEdgeLabelPaint(this.theme, edge.style)
      const textStyle = { fontFamily: 'Archivo, system-ui', fontSize: 11, fontWeight: '600' as const, fill: labelPaint.text }
      const label = new Text({ text: edge.label, style: textStyle })
      label.anchor.set(0.5)
      // Long labels also get a wrapped block and a short chip; placement
      // picks whichever fits the space around the route.
      const texts: Partial<Record<EdgeLabelVariant, Text>> = { single: label }
      if (label.width > EDGE_LABEL_WRAP_WIDTH) {
        const wrapped = new Text({ text: edge.label, style: { ...textStyle, wordWrap: true, wordWrapWidth: EDGE_LABEL_WRAP_WIDTH, align: 'center' } })
        wrapped.anchor.set(0.5)
        if (wrapped.height > label.height * 1.5) texts.wrapped = wrapped
        else wrapped.destroy()
        const chip = new Text({ text: edgeLabelChipText(edge.label, label.width), style: textStyle })
        chip.anchor.set(0.5)
        texts.chip = chip
      }
      const paddedSize = (text: Text) => ({ width: text.width + 14, height: text.height + 8 })
      labelSizes = {
        single: paddedSize(label),
        ...(texts.wrapped ? { wrapped: paddedSize(texts.wrapped) } : {}),
        ...(texts.chip ? { chip: paddedSize(texts.chip) } : {}),
      }
      const container = new Container()
      labelContainer = container
      const background = new Graphics()
      let shownVariant: EdgeLabelVariant | undefined
      showLabelVariant = (variant: EdgeLabelVariant) => {
        if (variant === shownVariant) return
        shownVariant = variant
        const text = texts[variant] || label
        container.removeChildren()
        background.clear().roundRect(-text.width / 2 - 7, -text.height / 2 - 4, text.width + 14, text.height + 8, 6)
          .fill({ color: labelPaint.surface, alpha: 0.96 }).stroke({ color: selected ? this.theme.primary : labelPaint.border, width: 1 })
        container.addChild(background, text)
      }
      // Variants that are not on screen are not children, so destroy them with the label.
      container.on('destroyed', () => {
        for (const text of Object.values(texts)) if (text && !text.destroyed) text.destroy()
        if (!background.destroyed) background.destroy()
      })
      showLabelVariant('single')
      // A chip shows the full label while the pointer is over it.
      container.on('pointerover', () => {
        if (labelPlacement?.variant !== 'chip') return
        showLabelVariant!('single')
        container.parent?.addChild(container)
      })
      container.on('pointerout', () => {
        if (labelPlacement?.variant === 'chip') showLabelVariant!('chip')
      })
      labelContainer.eventMode = this.edgeIsInteractive(edge) ? 'static' : 'none'
      labelContainer.cursor = this.edgeIsInteractive(edge) ? 'text' : 'default'
      labelContainer.alpha = alpha
      labelContainer.on('pointerdown', (event: FederatedPointerEvent) => {
        event.stopPropagation()
        this.store.actions.setTimelineTaskSelection([])
        const next = selectionForObjectClick(this.store.$selection.get(), 'edge', edge.id, {
          toggle: event.ctrlKey || event.metaKey,
          additive: event.shiftKey,
        })
        this.store.actions.setSelection(next.nodes, next.edges)
      })
      // Labels live in a dedicated scene layer above every node/container so
      // dense DBML tables cannot paint over relationship names.
      this.edgeLabels.addChild(labelContainer)
    }

    let liveScreenRoute: EdgePoint[] = projectedRoute
    let livePositions = initialPositions
    let relationshipHovered = false
    let labelObstaclesReady = false
    const applyLabelPlacement = (placement: EdgeLabelPlacement | null) => {
      if (!labelContainer || !placement) return
      labelPlacement = placement
      showLabelVariant?.(placement.variant)
      labelContainer.setFromMatrix(Matrix.IDENTITY)
      labelContainer.position.set(placement.x, placement.y)
    }
    const renderAt = (positions?: ReadonlyMap<string, { x: number; y: number }>) => {
      livePositions = positions
      const { projectedRoute: route } = geometryAt(positions)
      const visible = route.length >= 2
      hitTarget.visible = visible
      graphic.visible = visible
      if (labelContainer) labelContainer.visible = visible
      if (!visible) {
        liveScreenRoute = []
        return false
      }
      liveScreenRoute = route

      // These graphics use absolute screen coordinates. A fast camera update can
      // leave their old scene parent transformed; reset after reparenting before
      // drawing the current route to avoid applying that transform twice.
      hitTarget.setFromMatrix(Matrix.IDENTITY)
      hitTarget.clear()
      this.traceEdgePath(hitTarget, route)
      hitTarget.stroke({ color: 0xffffff, width: EDGE_HIT_STROKE_WIDTH_PX, alpha: 0.001 })

      graphic.setFromMatrix(Matrix.IDENTITY)
      graphic.clear()
      this.drawEdgeStroke(graphic, route, edge, alpha, relationshipHovered ? 1 : relationshipOverviewScale)
      if (labelContainer && labelSizes) {
        // The first paint runs before later shapes exist; the scene-wide pass
        // in rebuildScene places it properly. Live drags reuse that pass's obstacles.
        const obstacles = labelObstaclesReady ? this.edgeLabelObstacles(edge.id) : { boxes: [], routes: [] }
        applyLabelPlacement(placeEdgeLabel(route, labelSizes, obstacles, { allowChip: !selected }))
      }
      return true
    }
    if (edge.style.dbmlRelationship === true && relationshipOverviewScale < 1) {
      hitTarget.on('pointerover', () => {
        relationshipHovered = true
        renderAt(livePositions)
      })
      hitTarget.on('pointerout', () => {
        relationshipHovered = false
        renderAt(livePositions)
      })
    }
    renderAt(initialPositions)
    labelObstaclesReady = true
    const parts = [hitTarget, graphic, labelContainer].filter((part): part is Container => Boolean(part))
    this.liveEdgeDisplays.set(edge.id, {
      edgeId: edge.id,
      graphic,
      labelDisplay: labelContainer,
      parts,
      flow,
      get screenRoute() { return liveScreenRoute },
      dashed: notation.linePattern !== 'solid',
      directed: notation.targetMarker !== 'none',
      label: labelContainer ? edge.label : '',
      labelSizes,
      allowLabelChip: !selected,
      get labelPlacement() { return labelPlacement },
      applyLabelPlacement,
      updateAt: renderAt,
    })

    if (selected && this.edgeIsInteractive(edge) && (edge.rewirable || this.managedConnectorEdge(edge))) {
      if (!edge.source_node_id && !edge.target_node_id) {
        const midpoint = sampleEdgePath(projectedRoute, edgePathLength(projectedRoute) / 2)
        const moveHandle = new Graphics().roundRect(-10, -7, 20, 14, 5)
          .fill({ color: this.theme.background, alpha: .98 })
          .stroke({ color: this.theme.primary, width: 2 })
        for (const x of [-4, 0, 4]) moveHandle.circle(x, 0, 1.25).fill({ color: this.theme.primary })
        moveHandle.hitArea = new Circle(0, 0, EDGE_MOVE_HANDLE_HIT_RADIUS_PX)
        moveHandle.position.set(midpoint.x, midpoint.y)
        moveHandle.eventMode = 'static'
        moveHandle.cursor = 'move'
        this.touchDirectTargets.set(moveHandle, null)
        moveHandle.on('pointerdown', (event: FederatedPointerEvent) => {
          event.stopPropagation()
          if (event.button !== 0) return
          const edgeHeight = this.endpointHeight(edge, true)
          const world = this.screenToWorld(event.global, edgeHeight)
          for (const part of parts) part.alpha = .2
          this.drag = {
            kind: 'edge-move', id: edge.id, origin: world.clone(), startX: world.x, startY: world.y,
            dragPlaneHeight: edgeHeight,
            edgeOriginal: this.cloneConnectorEdge(edge),
            sources: parts,
          }
          this.refreshConnectorDragPreview(event.global, false)
          this.requestPresent()
        })
        this.overlay.addChild(moveHandle)
      }
      ;([['source', initialGeometry.from], ['target', initialGeometry.to]] as const).forEach(([edgeEnd, point]) => {
        const handle = new Graphics().circle(0, 0, EDGE_ENDPOINT_HANDLE_RADIUS_PX).fill(0xffffff).stroke({ color: this.theme.primary, width: 2 })
        handle.hitArea = new Circle(0, 0, EDGE_ENDPOINT_HIT_RADIUS_PX)
        const endpointHeight = edgeEnd === 'source' ? fromHeight : toHeight
        const projected = this.projector().project(point.x, point.y, endpointHeight)
        handle.position.set(projected.x, projected.y)
        handle.eventMode = 'static'
        handle.cursor = 'grab'
        this.touchDirectTargets.set(handle, null)
        handle.on('pointerdown', (event: FederatedPointerEvent) => {
          event.stopPropagation()
          if (event.button !== 0) return
          const world = this.screenToWorld(event.global, endpointHeight)
          for (const part of parts) part.alpha = .2
          this.drag = {
            kind: 'edge-end', id: edge.id, edgeEnd, origin: world.clone(), startX: world.x, startY: world.y,
            dragPlaneHeight: endpointHeight,
            edgeOriginal: this.cloneConnectorEdge(edge),
            sources: parts,
          }
          this.refreshConnectorDragPreview(event.global, event.altKey)
          this.requestPresent()
        })
        this.overlay.addChild(handle)
      })
      edge.waypoints.forEach((point, waypointIndex) => {
        const waypointHeight = this.edgeWaypointHeight(edge, waypointIndex)
        const projected = this.screenFromWorld(point.x, point.y, waypointHeight)
        const handle = new Graphics().roundRect(-5, -5, 10, 10, 2).fill(0xffffff).stroke({ color: this.theme.primary, width: 2 })
        handle.position.set(projected.x, projected.y)
        handle.eventMode = 'static'
        handle.cursor = 'move'
        this.touchDirectTargets.set(handle, null)
        handle.on('pointerdown', (event: FederatedPointerEvent) => {
          event.stopPropagation()
          if (event.button !== 0) return
          const world = this.screenToWorld(event.global, waypointHeight)
          for (const part of parts) part.alpha = .2
          this.drag = {
            kind: 'edge-waypoint', id: edge.id, edgeWaypointIndex: waypointIndex,
            origin: world.clone(), startX: point.x, startY: point.y,
            dragPlaneHeight: waypointHeight,
            edgeOriginal: this.cloneConnectorEdge(edge),
            sources: parts,
          }
          this.refreshConnectorDragPreview(event.global, event.altKey)
          this.requestPresent()
        })
        this.overlay.addChild(handle)
      })
    }
  }

  private traceEdgePath(graphic: Graphics, points: EdgePoint[]) {
    if (!points.length) return
    graphic.moveTo(points[0].x, points[0].y)
    for (let index = 1; index < points.length; index++) graphic.lineTo(points[index].x, points[index].y)
  }

  private drawEdgeMarker(
    graphic: Graphics,
    marker: ReturnType<typeof canvasEdgeNotation>['targetMarker'],
    tip: EdgePoint,
    angle: number,
    colour: number,
    alpha: number,
    selected: boolean,
  ) {
    if (marker === 'none') return
    const size = 11
    const markerWidth = selected ? 3 : 2
    if (marker === 'open-circle') {
      const radius = 5
      const centreX = tip.x - Math.cos(angle) * radius
      const centreY = tip.y - Math.sin(angle) * radius
      graphic.circle(centreX, centreY, radius)
        .fill({ color: this.theme.background, alpha: 1 })
        .stroke({ color: colour, width: markerWidth, alpha })
      return
    }
    const left = {
      x: tip.x - Math.cos(angle - 0.45) * size,
      y: tip.y - Math.sin(angle - 0.45) * size,
    }
    const right = {
      x: tip.x - Math.cos(angle + 0.45) * size,
      y: tip.y - Math.sin(angle + 0.45) * size,
    }
    if (marker === 'open-arrow') {
      graphic.moveTo(left.x, left.y).lineTo(tip.x, tip.y).lineTo(right.x, right.y)
        .stroke({ color: colour, width: markerWidth, alpha, join: 'miter' })
      return
    }
    graphic.moveTo(tip.x, tip.y).lineTo(left.x, left.y).lineTo(right.x, right.y)
      .closePath().fill({ color: colour, alpha })
  }

  private addAnimatedEdgeFlow(edgeId: string, points: EdgePoint[], alpha = 1) {
    if (this.flowAnimation.speed === 'static' || this.prefersReducedMotion()) return
    const length = edgePathLength(points)
    if (length < 8) return
    const { spacing, rotateWithPath } = this.flowStyleConfiguration(this.flowAnimation.style)
    const flow = new Container()
    flow.eventMode = 'none'
    flow.alpha = alpha
    const requestedParticleCount = this.flowAnimation.style === 'pulse' ? 1 : Math.max(1, Math.floor(length / spacing))
    const particleCount = allocateAnimatedParticles(this.sceneBudgetUsage, requestedParticleCount)
    if (!particleCount) return
    const particles = Array.from({ length: particleCount }, () => {
      const particle = this.createFlowParticle(this.flowAnimation.style)
      flow.addChild(particle)
      return particle
    })
    this.content.addChild(flow)
    const retainedPhase = this.isLiveNodeGesture(this.drag)
      ? this.drag.nodeDragPausedFlowPhases?.get(edgeId)
      : undefined
    const animatedFlow: AnimatedEdgeFlow = {
      edgeId, container: flow, particles, points, length, spacing, rotateWithPath, style: this.flowAnimation.style,
      pulseSweepDurationMs: flowAnimationPulseSweepDuration(this.flowAnimation.speed),
      paused: false,
      distance: retainedPhase?.distance ?? this.edgeFlowDistance,
      elapsedMs: retainedPhase?.elapsedMs ?? this.edgeFlowElapsedMs,
    }
    this.animatedEdgeFlows.push(animatedFlow)
    this.positionAnimatedEdgeFlow(animatedFlow)
    return animatedFlow
  }

  private animateEdgeFlows(deltaMs: number) {
    const speed = flowAnimationPixelsPerSecond(this.flowAnimation.speed)
    if (!this.animatedEdgeFlows.length || !speed || this.prefersReducedMotion()) return
    this.edgeFlowDistance += deltaMs * speed / 1000
    this.edgeFlowElapsedMs += deltaMs
    for (const flow of this.animatedEdgeFlows) {
      if (flow.paused) continue
      flow.distance += deltaMs * speed / 1000
      flow.elapsedMs += deltaMs
      this.positionAnimatedEdgeFlow(flow)
    }
  }

  private prefersReducedMotion() {
    return typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  }

  private flowStyleConfiguration(style: FlowAnimationStyle) {
    if (style === 'comet') return { spacing: 52, rotateWithPath: true }
    if (style === 'pulse') return { spacing: 1, rotateWithPath: false }
    return { spacing: this.flowAnimation.dotSpacing, rotateWithPath: false }
  }

  private createFlowParticle(style: FlowAnimationStyle) {
    if (style === 'comet') {
      return new Graphics()
        .roundRect(-9, -2.5, 18, 5, 2.5).fill({ color: this.theme.accent, alpha: 0.2 })
        .circle(6, 0, 2.2).fill({ color: 0xecfeff, alpha: 0.96 })
    }
    if (style === 'pulse') {
      return new Graphics()
    }
    return new Graphics().circle(0, 0, 4).fill({ color: this.theme.accent, alpha: 0.18 })
      .circle(0, 0, 2).fill({ color: 0xecfeff, alpha: 0.94 })
  }

  private positionAnimatedEdgeFlow(flow: AnimatedEdgeFlow) {
    if (flow.paused) return
    if (flow.style === 'pulse') {
      const beam = flow.particles[0]
      const cycleDurationMs = flow.pulseSweepDurationMs + FLOW_ANIMATION_PULSE_GAP_MS
      const cycleTimeMs = flow.elapsedMs % cycleDurationMs
      beam.clear()
      beam.visible = cycleTimeMs < flow.pulseSweepDurationMs
      if (!beam.visible) return
      const headDistance = flow.length * cycleTimeMs / flow.pulseSweepDurationMs
      const tailDistance = Math.max(0, headDistance - 38)
      const traceBeam = () => {
        const sampleCount = Math.max(2, Math.ceil((headDistance - tailDistance) / 6))
        for (let index = 0; index <= sampleCount; index++) {
          const distance = tailDistance + (headDistance - tailDistance) * index / sampleCount
          const point = sampleEdgePath(flow.points, distance)
          if (index === 0) beam.moveTo(point.x, point.y)
          else beam.lineTo(point.x, point.y)
        }
      }
      traceBeam(); beam.stroke({ color: this.theme.accent, width: 10, alpha: 0.12 })
      traceBeam(); beam.stroke({ color: this.theme.accent, width: 5, alpha: 0.56 })
      traceBeam(); beam.stroke({ color: 0xecfeff, width: 2, alpha: 0.98 })
      return
    }
    for (let index = 0; index < flow.particles.length; index++) {
      const position = sampleEdgePath(flow.points, (index * flow.spacing + flow.distance) % flow.length)
      flow.particles[index].position.set(position.x, position.y)
      if (flow.rotateWithPath) flow.particles[index].rotation = position.angle
    }
  }

  private drawSelectedDependencies() {
    if (!this.store.$showDependencies.get()) return
    const visibility = this.store.$dependencyVisibility.get()
    const selectedId = visibility?.kind === 'activity' ? visibility.timelineTaskId : this.store.$timelineTaskSelection.get()
    const timelineId = visibility && visibility.kind !== 'selection'
      ? visibility.timelineId
      : this.snapshot.timelineTasks.find((item) => item.id === selectedId)?.timeline_id
    if (!timelineId) return
    const timelineNodeId = visibility && visibility.kind !== 'selection'
      ? visibility.timelineNodeId
      : this.store.$timelineTaskSelectionNodeId.get()
        || Object.values(this.store.doc.board.nodes).find((node) => node.node_type === 'timeline' && node.payload.timelineId === timelineId)?.id
    if (!timelineNodeId) return
    const placementBounds = this.timelineTaskWorldBounds[timelineNodeId]
    if (!placementBounds) return
    const dependencies = (this.snapshot.timelineDependencies || []).filter((item) => item.timeline_id === timelineId
      && (visibility?.kind === 'timeline' || (selectedId && (item.predecessor_id === selectedId || item.successor_id === selectedId))))
    for (const dependency of dependencies) {
      const from = placementBounds[dependency.predecessor_id]
      const to = placementBounds[dependency.successor_id]
      if (!from || !to) continue
      const colour = visibility?.kind === 'timeline' || dependency.successor_id === selectedId ? this.theme.primary : this.theme.warning
      const route = dependencyRoute(from, to)
      const projector = this.projector()
      const start = projector.project(route.start.x, route.start.y)
      const control1 = projector.project(route.control1.x, route.control1.y)
      const control2 = projector.project(route.control2.x, route.control2.y)
      const end = projector.project(route.end.x, route.end.y)
      if (![start, control1, control2, end].every((point) => point.visible)) continue
      const graphic = new Graphics()
      graphic.moveTo(start.x, start.y)
        .bezierCurveTo(control1.x, control1.y, control2.x, control2.y, end.x, end.y)
        .stroke({ color: colour, width: 2.5, alpha: 0.92 })
      const size = 10
      const arrowAngle = Math.atan2(end.y - control2.y, end.x - control2.x)
      graphic.moveTo(end.x, end.y)
        .lineTo(end.x - Math.cos(arrowAngle - 0.48) * size, end.y - Math.sin(arrowAngle - 0.48) * size)
        .lineTo(end.x - Math.cos(arrowAngle + 0.48) * size, end.y - Math.sin(arrowAngle + 0.48) * size)
        .closePath().fill(colour)
      graphic.eventMode = 'none'
      this.overlay.addChild(graphic)
    }
  }

  private drawTimeline(node: CanvasNode) {
    const timelineId = String(node.payload.timelineId || '')
    const timeline = this.snapshot.timelines.find((item) => item.id === timelineId)
    if (!timeline) return
    if (this.store.$camera.get().pitch < Math.PI / 2 - .02) this.projectedComponentCounts.timeline += 1
    const schedules = this.snapshot.timelineTasks.filter((item) => item.timeline_id === timelineId)
    const structuralPreview = this.drag?.kind === 'timeline-task'
      && this.drag.mode === 'move'
      && this.drag.timelineId === timelineId
      && this.drag.id
      && this.drag.targetLaneId
      && this.drag.targetLaneId !== '__new__'
      && this.drag.targetStackIndex != null
      ? timelineStructuralReorderPlan(schedules, this.drag.id, this.drag.targetLaneId, this.drag.targetStackIndex)
      : null
    const previewStacks = new Map(structuralPreview?.stackChanges.map((change) => [change.timelineTaskId, change.stackIndex]) || [])
    const renderedSchedules = previewStacks.size
      ? schedules.map((item) => previewStacks.has(item.id) ? { ...item, stack_index: previewStacks.get(item.id)! } : item)
      : schedules
    const tasks = new Map(this.snapshot.tasks.map((item) => [item.id, item]))
    const allLanes = this.snapshot.lanes.filter((item) => item.timeline_id === timelineId)
    const laneHierarchyFilter = this.timelineLaneHierarchyFilters[timelineId] || 'all'
    const laneSummaryLevel = timelineLaneSummaryLevel(laneHierarchyFilter)
    const summaryGroups = laneSummaryLevel == null ? [] : timelineLaneSummaryGroups(allLanes, laneSummaryLevel)
    const laneRows = laneSummaryLevel == null ? timelineLaneTreeRows(allLanes, 'all', true) : []
    const lanes = laneSummaryLevel == null ? laneRows.map((row) => row.lane) : summaryGroups.map((group) => ({ ...group.lane, collapsed: false }))
    const laneRowById = new Map(laneRows.map((row) => [row.lane.id, row]))
    const summaryGroupByLaneId = new Map(summaryGroups.map((group) => [group.lane.id, group]))
    const summaryLaneMode = laneSummaryLevel != null
    const calculatedOutlineByScheduleId = new Map(buildWbsRows(
      renderedSchedules,
      [...lanes].sort((left, right) => left.sort_order - right.sort_order).map((lane) => lane.id),
    ).map((row) => [row.id, row.code]))
    const outlineByScheduleId = new Map([...calculatedOutlineByScheduleId].map(([id, code]) => [id, this.timelineOutlineCodes.get(id) || code]))
    const milestoneIds = new Set(this.snapshot.tasks.filter((item) => item.is_milestone).map((item) => item.id))
    const range = resolveRange(timeline, renderedSchedules, milestoneIds)
    const dayWidth = timelineDayWidth(timeline, node.payload.dayWidth)
    const gridFrequency = timelineGridFrequency(timeline)
    const presentation = this.timelinePresentation(node)
    const scrollX = Math.max(0, Number(presentation?.scrollX ?? node.payload.timelineScrollX) || 0)
    const scrollY = Math.max(0, Number(presentation?.scrollY ?? node.payload.timelineScrollY) || 0)
    const dayCount = inclusiveDays(range.start, range.finish)
    const lanePreview = !structuralPreview && this.drag?.kind === 'timeline-task'
      && this.drag.mode === 'move'
      && this.drag.timelineId === timelineId
      && this.drag.id
      && this.drag.targetLaneId
      && this.drag.targetLaneId !== '__new__'
      && this.drag.targetStackIndex != null
      ? { timelineTaskId: this.drag.id, laneId: this.drag.targetLaneId, stackIndex: this.drag.targetStackIndex }
      : undefined
    const summaryLayoutSchedules: TimelineTask[] = summaryGroups.flatMap((group) => {
      let stackIndex = 0
      return group.nodes.flatMap((summaryLane) => {
        const summary = timelineLaneSummary(allLanes, renderedSchedules, summaryLane.id, this.snapshot.tasks, group.synthetic || group.nodes.length === 1 || summaryLane.id !== group.lane.id)
        if (!summary) return []
        const index = stackIndex++
        return [{
          id: `lane-summary:${summaryLane.id}`,
          timeline_id: timelineId,
          task_id: summaryLane.id,
          parent_id: null,
          sibling_order: index,
          lane_id: group.lane.id,
          stack_index: index,
          start_date: summary.start,
          finish_date: summary.finish,
          revision: 0,
        }]
      })
    })
    const layouts = layoutLanes(lanes, summaryLaneMode ? summaryLayoutSchedules : renderedSchedules, lanePreview)
    const visual = timelineVisualGeometry(node, this.snapshot)
    const requiredChartHeight = (layouts.at(-1)?.y || TIMELINE_GEOMETRY.headerHeight) + (layouts.at(-1)?.height || TIMELINE_GEOMETRY.baseLaneHeight) + 12
    const chartHeight = presentation?.height || visual?.chartHeight || Math.max(Number(node.payload.chartHeight || timeline.display_config.chartHeight) || 320, requiredChartHeight)
    const chartWidth = presentation?.width || visual?.width || Math.max(node.width, 170 + dayCount * dayWidth)
    const visibleWorld = this.visibleWorldBounds(this.nodeHeight(node))
    const localVisible = visibleWorld ? {
      left: visibleWorld.left - node.x,
      top: visibleWorld.top - node.y,
      right: visibleWorld.right - node.x,
      bottom: visibleWorld.bottom - node.y,
    } : null
    const localRectVisible = (left: number, top: number, right: number, bottom: number) => !localVisible
      || (right >= localVisible.left && bottom >= localVisible.top && left <= localVisible.right && top <= localVisible.bottom)
    const renderedTaskContainers = new Map<string, Container>()
    const branchBelow = (rootId: string) => timelineDescendants(rootId, renderedSchedules)
    const draggedBranchIds = this.drag?.kind === 'timeline-task' && this.drag.mode === 'move' && this.drag.timelineId === timelineId && this.drag.id
      ? new Set(branchBelow(this.drag.id).map((item) => item.id))
      : new Set<string>()
    if (this.drag?.kind === 'timeline-task' && this.drag.timelineId === timelineId) this.drag.sources = []
    const layoutByLane = new Map(layouts.map((layout) => [layout.lane.id, layout]))
    const schedulesByLane = new Map<string, TimelineTask[]>()
    for (const item of renderedSchedules) schedulesByLane.set(item.lane_id, [...(schedulesByLane.get(item.lane_id) || []), item])
    const assignmentCounts = new Map<string, number>()
    for (const assignment of this.snapshot.assignments) assignmentCounts.set(assignment.task_id, (assignmentCounts.get(assignment.task_id) || 0) + 1)
    const container = new Container()
    container.alpha = this.layerAlpha(node.layer_index)
    container.eventMode = this.nodeIsInteractive(node) ? 'static' : 'none'
    container.cursor = this.nodeIsInteractive(node) ? (node.locked ? 'not-allowed' : presentation ? 'default' : 'move') : 'default'
    container.on('pointerdown', (event: FederatedPointerEvent) => this.onNodePointerDown(event, node))
    const viewportMask = new Graphics().rect(0, 0, chartWidth, chartHeight).fill(0xffffff)
    container.addChild(viewportMask)
    container.mask = viewportMask
    const timelineSelected = this.store.$selection.get().nodes.has(node.id)
    const frame = new Graphics().roundRect(0, 0, chartWidth, chartHeight, 12)
      .fill(this.theme.timelineBackground).stroke({ color: timelineSelected ? this.theme.accent : this.theme.primary, width: timelineSelected ? 2.5 : 1.35, alpha: timelineSelected ? 1 : 0.72 })
    container.addChild(frame)

    // The title and calendar rows are painted above lanes and tasks so they
    // can stay pinned under the HTML title bar while the canvas pans down.
    const stickyHeader = new Container()
    const header = new Graphics().roundRect(1, 1, chartWidth - 2, TIMELINE_GEOMETRY.headerHeight, 11).fill(this.theme.timelineHeader)
    const calendarBand = new Graphics().rect(1, TIMELINE_GEOMETRY.titleRowHeight, chartWidth - 2, TIMELINE_GEOMETRY.calendarRowHeight)
      .fill(this.theme.timelineCalendar).stroke({ color: this.theme.timelineGrid, width: 1, alpha: 0.95 })
    const calendarGrid = new Graphics()
    const accent = new Graphics().roundRect(0, 0, 4, chartHeight, 2).fill(this.theme.primary)
    accent.alpha = timelineSelected ? 1 : 0.92
    const headerAccent = new Graphics().roundRect(0, 0, 4, TIMELINE_GEOMETRY.headerHeight, 2).fill(this.theme.primary)
    headerAccent.alpha = accent.alpha
    stickyHeader.addChild(header, calendarBand, calendarGrid, headerAccent)
    container.addChild(accent)
    const grid = new Graphics()
    const laneBottom = (layouts.at(-1)?.y || TIMELINE_GEOMETRY.headerHeight) + (layouts.at(-1)?.height || 56) - scrollY
    let lastLabelScreenX = Number.NEGATIVE_INFINITY
    const minimumLabelSpacing = 40
    for (let day = 0; day <= dayCount; day++) {
      const x = TIMELINE_GEOMETRY.labelGutter + day * dayWidth - scrollX
      if (!localRectVisible(x - dayWidth, TIMELINE_GEOMETRY.titleRowHeight, x + dayWidth, laneBottom)) continue
      const value = new Date(new Date(`${range.start}T00:00:00Z`).getTime() + day * 86_400_000)
      const valueIso = value.toISOString().slice(0, 10)
      const rangeBoundary = day === 0 || day === dayCount - 1
      const yearBoundary = value.getUTCMonth() === 0 && value.getUTCDate() === 1
      if (day < dayCount && !rangeBoundary && !isTimelineGridLine(range.start, valueIso, gridFrequency)) continue
      grid.moveTo(x, TIMELINE_GEOMETRY.titleRowHeight).lineTo(x, laneBottom)
      calendarGrid.moveTo(x, TIMELINE_GEOMETRY.titleRowHeight).lineTo(x, TIMELINE_GEOMETRY.headerHeight)
      if (day < dayCount) {
        const week = Math.ceil(((value.getTime() - Date.UTC(value.getUTCFullYear(), 0, 1)) / 86_400_000 + new Date(Date.UTC(value.getUTCFullYear(), 0, 1)).getUTCDay() + 1) / 7)
        const primaryText = gridFrequency === 'monthly'
          ? value.toLocaleDateString('en-GB', { timeZone: 'UTC', month: 'short' })
          : gridFrequency === 'daily' && day !== 0 && value.getUTCDate() !== 1
            ? ''
            : value.toLocaleDateString('en-GB', { timeZone: 'UTC', month: 'short', year: gridFrequency === 'daily' ? 'numeric' : undefined, day: gridFrequency === 'daily' ? undefined : 'numeric' })
        const secondaryText = gridFrequency === 'daily'
          ? String(value.getUTCDate())
          : gridFrequency === 'monthly'
            ? String(value.getUTCFullYear())
            : `W${week}`
        const screenX = this.screenFromWorld(node.x + x, node.y + TIMELINE_GEOMETRY.titleRowHeight, this.nodeHeight(node)).x
        const nextYear = Date.UTC(value.getUTCFullYear() + 1, 0, 1)
        const daysToNextYear = Math.round((nextYear - value.getTime()) / 86_400_000)
        const nextYearX = this.screenFromWorld(node.x + x + daysToNextYear * dayWidth, node.y + TIMELINE_GEOMETRY.titleRowHeight, this.nodeHeight(node)).x
        const nearUpcomingYear = !rangeBoundary && !yearBoundary && daysToNextYear > 0 && daysToNextYear <= dayCount - day && Math.abs(nextYearX - screenX) < minimumLabelSpacing
        const showLabel = (rangeBoundary || yearBoundary || Math.abs(screenX - lastLabelScreenX) >= minimumLabelSpacing) && !nearUpcomingYear
        if (showLabel) {
          if (primaryText) {
            const primary = new Text({ text: primaryText, style: { fontSize: 10, fontWeight: '600', fill: 0xcbd5e1 } })
            primary.position.set(x + 3, TIMELINE_GEOMETRY.titleRowHeight + 4)
            stickyHeader.addChild(primary)
          }
          const secondary = new Text({ text: secondaryText, style: { fontSize: 10, fill: 0x94a3b8 } })
          secondary.position.set(x + 3, TIMELINE_GEOMETRY.titleRowHeight + 22)
          stickyHeader.addChild(secondary)
          lastLabelScreenX = screenX
        }
      }
    }
    grid.stroke({ color: this.theme.timelineGrid, width: 1, alpha: 0.9 })
    calendarGrid.stroke({ color: this.theme.timelineGrid, width: 1, alpha: 0.9 })
    container.addChild(grid)

    let todayMarker: Graphics | null = null
    const todayX = todayMarkerX(range.start, range.finish, dayWidth)
    const visibleTodayX = todayX == null ? null : todayX - scrollX
    if (visibleTodayX != null && visibleTodayX >= TIMELINE_GEOMETRY.labelGutter && visibleTodayX <= chartWidth) {
      const marker = new Graphics()
      for (let y = TIMELINE_GEOMETRY.titleRowHeight; y < Math.min(chartHeight, laneBottom); y += 12) {
        marker.moveTo(visibleTodayX, y).lineTo(visibleTodayX, Math.min(y + 7, chartHeight, laneBottom))
      }
      marker.stroke({ color: 0xfca5a5, width: 2, alpha: 0.92 })
      marker.eventMode = 'none'
      todayMarker = marker
      container.addChild(marker)
    }

    const laneBackgroundsContainer = new Container()
    const tasksContainer = new Container()
    const laneLabelsContainer = new Container()
    const lanesMask = new Graphics().rect(0, TIMELINE_GEOMETRY.headerHeight, chartWidth, Math.max(0, chartHeight - TIMELINE_GEOMETRY.headerHeight)).fill(0xffffff)
    const tasksMask = new Graphics()
      .rect(
        TIMELINE_GEOMETRY.labelGutter,
        TIMELINE_GEOMETRY.headerHeight,
        Math.max(0, chartWidth - TIMELINE_GEOMETRY.labelGutter),
        Math.max(0, chartHeight - TIMELINE_GEOMETRY.headerHeight),
      )
      .fill(0xffffff)
    container.addChild(lanesMask, tasksMask, laneBackgroundsContainer, tasksContainer, laneLabelsContainer, stickyHeader)
    if (todayMarker) container.addChild(todayMarker)
    const updateStickyHeader = () => {
      const current = this.store.doc.board.nodes[node.id] || node
      const flat = this.store.$camera.get().pitch >= Math.PI / 2 - .02
      const viewTop = flat ? this.projector().unproject(this.app.screen.width / 2, 0, this.nodeHeight(current)) : null
      stickyHeader.y = viewTop ? timelineStickyCalendarOffset(viewTop.y - current.y, chartHeight, TIMELINE_GEOMETRY.headerHeight) : 0
    }
    updateStickyHeader()
    this.timelineStickyHeaderUpdaters.set(node.id, updateStickyHeader)
    laneBackgroundsContainer.mask = lanesMask
    tasksContainer.mask = tasksMask
    laneLabelsContainer.mask = lanesMask

    for (const layout of layouts) {
      const displayY = layout.y - scrollY
      if (!localRectVisible(0, displayY, chartWidth, displayY + layout.height)) {
        this.sceneMetrics.viewportCulledTimelineTasks += (schedulesByLane.get(layout.lane.id) || []).length
        continue
      }
      const laneCenter = this.screenFromWorld(node.x + chartWidth / 2, node.y + displayY + layout.height / 2, this.nodeHeight(node))
      this.timelineLaneCenters[layout.lane.id] = { x: laneCenter.x, y: laneCenter.y }
      const laneGraphic = new Graphics().rect(0, displayY, chartWidth, layout.height)
        .fill({ color: layout.lane.sort_order % 2 ? this.theme.timelineLaneAlt : this.theme.timelineLane, alpha: 0.99 })
        .stroke({ color: this.theme.timelineGrid, width: 1, alpha: 0.92 })
      laneBackgroundsContainer.addChild(laneGraphic)
      const laneHandle = new Container()
      laneHandle.position.set(0, displayY)
      laneHandle.hitArea = new Rectangle(0, 0, TIMELINE_GEOMETRY.labelGutter, layout.height)
      const laneCanReorder = Boolean(this.onReorderTimelineLane && !summaryLaneMode)
      laneHandle.eventMode = laneCanReorder ? 'static' : 'none'
      laneHandle.cursor = laneCanReorder ? 'grab' : 'default'
      const laneRow = laneRowById.get(layout.lane.id)
      const laneLabel = new Text({ text: `${laneCanReorder ? '⠿  ' : ''}${laneRow?.hasChildren ? '▾ ' : ''}${layout.lane.label}`, style: { fontFamily: 'Archivo, system-ui', fontSize: 12, fontWeight: laneRow?.hasChildren ? '700' : '600', fill: 0xb8c7d9 } })
      laneLabel.position.set(14 + (laneRow?.depth || 0) * 14, 10)
      laneHandle.addChild(laneLabel)
      if (laneCanReorder) laneHandle.on('pointerdown', (event: FederatedPointerEvent) => {
        if (event.button !== 0) return
        event.stopPropagation()
        laneHandle.cursor = 'grabbing'
        this.drag = {
          kind: 'timeline-lane',
          id: layout.lane.id,
          timelineId,
          timelineNodeId: node.id,
          origin: this.screenToWorld(event.global, this.nodeHeight(node)),
          startX: node.x,
          startY: node.y + displayY,
          source: laneHandle,
          dragPlaneHeight: this.nodeHeight(node),
        }
        this.store.$status.set(`Moving ${layout.lane.label} lane`)
      })
      laneLabelsContainer.addChild(laneHandle)
      if (summaryLaneMode) {
        const barHeight = activityHeight(layout.lane.base_height)
        let summaryStack = 0
        for (const summaryLane of summaryGroupByLaneId.get(layout.lane.id)?.nodes || []) {
          const group = summaryGroupByLaneId.get(layout.lane.id)
          const summary = timelineLaneSummary(allLanes, renderedSchedules, summaryLane.id, this.snapshot.tasks, Boolean(group?.synthetic || group?.nodes.length === 1 || summaryLane.id !== group?.lane.id))
          if (!summary) continue
          const index = summaryStack++
          const summaryX = xFromDate(range.start, summary.start, dayWidth) - scrollX
          const summaryWidth = inclusiveDays(summary.start, summary.finish) * dayWidth
          const summaryY = displayY + Math.max(7, Math.round((layout.lane.base_height - barHeight) / 2)) + index * (barHeight + TIMELINE_GEOMETRY.stackGap)
          const summaryBar = new Graphics().roundRect(summaryX, summaryY, Math.max(8, summaryWidth), barHeight, 6)
            .fill({ color: this.theme.primary, alpha: 0.2 }).stroke({ color: this.theme.accent, width: 2, alpha: 0.92 })
          const summaryLabel = new Text({ text: `${summaryLane.label} · ${summary.completedTaskCount}/${summary.taskCount} complete`, style: { fontFamily: 'Archivo, system-ui', fontSize: 10, fontWeight: '600', fill: 0xdffaff } })
          summaryLabel.position.set(summaryX + 8, summaryY + Math.max(2, Math.round((barHeight - 14) / 2)))
          tasksContainer.addChild(summaryBar, summaryLabel)
        }
        continue
      }
      const summary = timelineLaneSummary(allLanes, renderedSchedules, layout.lane.id, this.snapshot.tasks)
      const directSchedules = schedulesByLane.get(layout.lane.id) || []
      if (summary && laneRow?.hasChildren && !directSchedules.length) {
        const summaryX = xFromDate(range.start, summary.start, dayWidth) - scrollX
        const summaryWidth = inclusiveDays(summary.start, summary.finish) * dayWidth
        const summaryY = displayY + Math.max(8, Math.round((layout.height - 22) / 2))
        const summaryBar = new Graphics().roundRect(summaryX, summaryY, Math.max(8, summaryWidth), 22, 6)
          .fill({ color: this.theme.primary, alpha: 0.16 }).stroke({ color: this.theme.accent, width: 2, alpha: 0.9 })
        const summaryLabel = new Text({ text: `${layout.lane.label} · ${summary.completedTaskCount}/${summary.taskCount} complete`, style: { fontFamily: 'Archivo, system-ui', fontSize: 10, fontWeight: '600', fill: 0xdffaff } })
        summaryLabel.position.set(summaryX + 8, summaryY + 4)
        tasksContainer.addChild(summaryBar, summaryLabel)
      }
      if (layout.lane.collapsed) continue
      for (const item of schedulesByLane.get(layout.lane.id) || []) {
        const task = tasks.get(item.task_id)
        if (!task) continue
        const taskAppearance = timelineTaskAppearance(task.metadata_values)
        const taskColour = taskAppearance.colour ? colorNumber(taskAppearance.colour, this.statusColor(task.status)) : this.statusColor(task.status)
        const renderedTaskLabel = formatTimelineTaskLabel(task.title, outlineByScheduleId.get(item.id), this.timelineAppearance)
        const barHeight = activityHeight(layout.lane.base_height)
        const x = xFromDate(range.start, item.start_date, dayWidth) - scrollX
        const y = displayY + Math.max(7, Math.round((layout.lane.base_height - barHeight) / 2)) + item.stack_index * (barHeight + TIMELINE_GEOMETRY.stackGap)
        const width = task.is_milestone ? barHeight : inclusiveDays(item.start_date, item.finish_date) * dayWidth
        if (!localRectVisible(x - (task.is_milestone ? barHeight / 2 : 0), y, x + width, y + barHeight)) {
          this.sceneMetrics.viewportCulledTimelineTasks += 1
          continue
        }
        this.sceneMetrics.renderedTimelineTasks += 1
        const continuationOffset = task.is_milestone ? null : activityStartContinuationOffset(x, width)
        const worldCenter = { x: node.x + x + (task.is_milestone ? dayWidth / 2 : width / 2), y: node.y + y + barHeight / 2 }
        const taskCenter = this.screenFromWorld(worldCenter.x, worldCenter.y, this.nodeHeight(node))
        this.timelineTaskCenters[item.id] = { x: taskCenter.x, y: taskCenter.y }
        const milestoneHalfExtent = barHeight / Math.sqrt(2)
        const placementBounds = this.timelineTaskWorldBounds[node.id] ||= {}
        placementBounds[item.id] = task.is_milestone
          ? { left: worldCenter.x - milestoneHalfExtent, top: worldCenter.y - milestoneHalfExtent, right: worldCenter.x + milestoneHalfExtent, bottom: worldCenter.y + milestoneHalfExtent }
          : { left: node.x + x, top: node.y + y, right: node.x + x + width, bottom: node.y + y + barHeight }
        const taskContainer = new Container()
        taskContainer.alpha = this.timelineContextTaskIds.has(item.id) ? 0.5 : 1
        taskContainer.position.set(x, y)
        taskContainer.eventMode = 'static'
        taskContainer.cursor = 'grab'
        taskContainer.hitArea = new Rectangle(task.is_milestone ? -barHeight / 2 : 0, 0, task.is_milestone ? dayWidth + barHeight / 2 : width, barHeight)
        const branchExpanded = this.timelineBranchStates[item.id]
        const branchControlX = task.is_milestone
          ? dayWidth
          : continuationOffset == null
            ? 10
            : continuationOffset + 20
        if (this.drag?.kind === 'timeline-task' && this.drag.timelineId === timelineId) {
          if (this.drag.id === item.id) {
            taskContainer.alpha = 0.22
            this.drag.source = taskContainer
          } else if (draggedBranchIds.has(item.id)) {
            taskContainer.alpha = 0.12
            this.drag.sources?.push(taskContainer)
          }
        }
        const bar = new Graphics()
        const selected = this.store.$timelineTaskSelections.get().has(item.id)
        const selectionOutline = new Graphics()
        if (task.is_milestone) {
          bar.rect(-barHeight / 2, -barHeight / 2, barHeight, barHeight).fill(taskColour)
          bar.rotation = Math.PI / 4
          bar.position.set(dayWidth / 2, barHeight / 2)
          selectionOutline.rect(-barHeight / 2, -barHeight / 2, barHeight, barHeight).stroke({ color: this.theme.selection, width: 2 })
          selectionOutline.rotation = Math.PI / 4
          selectionOutline.position.set(dayWidth / 2, barHeight / 2)
        } else {
          bar.roundRect(0, 0, width, barHeight, 6).fill(taskColour).stroke({ color: 0xffffff, width: 1, alpha: 0.14 })
          selectionOutline.roundRect(0, 0, width, barHeight, 6).stroke({ color: this.theme.selection, width: 2 })
        }
        selectionOutline.alpha = selected ? 1 : 0
        const createDragPreview = () => {
          const preview = new Container()
          const previewBody = new Container()
          preview.addChild(previewBody)
          const fixedText: Array<{ display: Text; offsetX: number }> = []
          this.positionObject(preview, node.x + x, node.y + y, this.nodeHeight(node))
          const branch = branchBelow(item.id)
          if (shouldFoldDragBranch(branch.length)) {
            const counterWidth = 128
            const counter = new Graphics().roundRect(10, barHeight + 8, counterWidth, 24, 8)
              .fill({ color: this.theme.primary, alpha: 0.94 }).stroke({ color: this.theme.accent, width: 1.5, alpha: 0.9 })
            previewBody.addChild(counter)
            const counterText = new Text({ text: `▸ ${branch.length} child activities`, style: { fontFamily: 'Archivo, system-ui', fontSize: 10, fontWeight: '700', fill: 0xecfeff } })
            counterText.position.set(18, barHeight + 14)
            previewBody.addChild(counterText)
            fixedText.push({ display: counterText, offsetX: 18 })
          } else {
            for (const child of branch) {
              const childTask = tasks.get(child.task_id)
              const childLayout = layoutByLane.get(child.lane_id)
              if (!childTask || !childLayout) continue
              const childHeight = activityHeight(childLayout.lane.base_height)
              const childX = xFromDate(range.start, child.start_date, dayWidth) - scrollX
              const childY = childLayout.y - scrollY + Math.max(7, Math.round((childLayout.lane.base_height - childHeight) / 2)) + child.stack_index * (childHeight + TIMELINE_GEOMETRY.stackGap)
              const childWidth = childTask.is_milestone ? childHeight : inclusiveDays(child.start_date, child.finish_date) * dayWidth
              const childBar = new Graphics().roundRect(childX - x, childY - y, Math.max(8, childWidth), childHeight, 5)
                .fill({ color: this.statusColor(childTask.status), alpha: 0.82 }).stroke({ color: this.theme.accent, width: 1, alpha: 0.55 })
              previewBody.addChild(childBar)
            }
          }
          const glow = new Graphics().roundRect(-5, -5, width + 10, barHeight + 10, 9)
            .fill({ color: this.theme.selection, alpha: 0.1 }).stroke({ color: this.theme.selection, width: 2, alpha: 0.95 })
          previewBody.addChild(glow)
          const previewBar = new Graphics()
          if (task.is_milestone) {
            previewBar.rect(-barHeight / 2, -barHeight / 2, barHeight, barHeight).fill(taskColour)
            previewBar.rotation = Math.PI / 4
            previewBar.position.set(dayWidth / 2, barHeight / 2)
          } else {
            previewBar.roundRect(0, 0, width, barHeight, 6).fill(taskColour).stroke({ color: 0xffffff, width: 1.5, alpha: 0.55 })
          }
          previewBody.addChild(previewBar)
          const previewLabel = new Text({ text: renderedTaskLabel, style: { fontFamily: 'Archivo, system-ui', fontSize: taskAppearance.fontSize, fontWeight: '600', fill: 0xffffff } })
          previewLabel.position.set(task.is_milestone ? dayWidth : 6, Math.max(1, (barHeight - taskAppearance.fontSize) / 2 - 1))
          previewBody.addChild(previewLabel)
          fixedText.push({ display: previewLabel, offsetX: task.is_milestone ? dayWidth : 6 })
          preview.alpha = 0.98
          this.overlay.addChild(preview)
          taskContainer.alpha = 0.22
          return { container: preview, body: previewBody, fixedText }
        }
        const beginTaskDrag = (event: FederatedPointerEvent, mode: 'move' | 'start' | 'finish') => {
          event.stopPropagation()
          if (event.button !== 0) return
          this.app.canvas.focus()
          if (!event.global || !this.onScheduleMove) return
          const dependencyTarget = this.store.$dependencyEditTarget.get()
          if (dependencyTarget) {
            if (item.id !== dependencyTarget) this.onDependencyPick?.(timelineId, item.id, dependencyTarget)
            return
          }
          const world = this.screenToWorld(event.global, this.nodeHeight(node))
          const branchSources = mode === 'move' ? branchBelow(item.id).map((child) => renderedTaskContainers.get(child.id)).filter((value): value is Container => Boolean(value)) : []
          this.drag = {
            kind: 'timeline-task', mode, id: item.id, timelineId, origin: world.clone(), startX: node.x + taskContainer.position.x,
            startY: node.y + taskContainer.position.y, originalStart: item.start_date, originalFinish: item.finish_date,
            originalLaneId: item.lane_id, originalStackIndex: item.stack_index, targetLaneId: item.lane_id, targetStackIndex: item.stack_index,
            dayWidth, previewWidth: width, previewHeight: barHeight, previewElevation: this.nodeHeight(node),
            originGlobalX: event.global.x, originGlobalY: event.global.y,
            activateTimelineDrag: () => {
              if (this.drag?.kind !== 'timeline-task' || this.drag.id !== item.id || this.drag.preview) return
              for (const branchSource of branchSources) branchSource.alpha = 0.12
              const dragPreview = createDragPreview()
              this.drag.preview = dragPreview.container
              this.drag.previewBody = dragPreview.body
              this.drag.previewText = dragPreview.fixedText
              this.drag.source = taskContainer
              this.drag.sources = branchSources
            },
          }
          this.store.actions.clearSelection()
          this.store.actions.setTimelineTaskSelection([item.id], item.id, node.id)
          this.syncTimelineTaskSelectionVisuals(this.store.$timelineTaskSelections.get())
        }
        taskContainer.on('pointerover', () => this.setTimelineHoverStatus(item.id, `${renderedTaskLabel} · ${formatTimelineDate(item.start_date)} to ${formatTimelineDate(item.finish_date)} · ${task.progress}%`))
        taskContainer.on('pointerout', () => this.clearTimelineHoverStatus(item.id))
        taskContainer.on('pointerdown', (event: FederatedPointerEvent) => {
          if (branchExpanded !== undefined) {
            const local = taskContainer.toLocal(event.global)
            if (Math.hypot(local.x - branchControlX, local.y - barHeight / 2) <= 11) {
              event.stopPropagation()
              if (event.button === 0) this.onTimelineBranchToggle?.(item.id)
              return
            }
          }
          beginTaskDrag(event, 'move')
        })
        taskContainer.addChild(bar, selectionOutline)
        if (continuationOffset != null) {
          const continuation = new Container()
          const fade = new Graphics()
          const laneColour = layout.lane.sort_order % 2 ? this.theme.timelineLaneAlt : this.theme.timelineLane
          const fadeWidth = 18
          const stripeWidth = fadeWidth / 6
          for (let stripe = 0; stripe < 6; stripe++) {
            fade.rect(continuationOffset + stripe * stripeWidth, 0, stripeWidth + 0.5, barHeight)
              .fill({ color: laneColour, alpha: 0.82 * (1 - stripe / 6) })
          }
          const markerX = continuationOffset + 9
          const marker = new Graphics().circle(markerX, barHeight / 2, 6.5)
            .fill(0x0b1220).stroke({ color: 0xffffff, width: 1, alpha: 0.5 })
          const chevron = new Graphics()
            .moveTo(markerX + 2, barHeight / 2 - 3)
            .lineTo(markerX - 1.5, barHeight / 2)
            .lineTo(markerX + 2, barHeight / 2 + 3)
            .stroke({ color: 0xffffff, width: 1.5 })
          continuation.eventMode = 'none'
          continuation.addChild(fade, marker, chevron)
          taskContainer.addChild(continuation)
        }
        if (branchExpanded !== undefined) {
          const branchControl = new Container()
          branchControl.position.set(branchControlX, barHeight / 2)
          branchControl.eventMode = 'static'
          branchControl.cursor = 'pointer'
          branchControl.hitArea = new Rectangle(-9, -9, 18, 18)
          const branchButton = new Graphics().circle(0, 0, 7).fill(0x0b1220).stroke({ color: this.theme.accent, width: 1.25, alpha: 0.95 })
          const branchIcon = new Text({ text: branchExpanded ? '−' : '+', style: { fontFamily: 'Archivo, system-ui', fontSize: 11, fontWeight: '700', fill: 0xecfeff } })
          branchIcon.anchor.set(0.5)
          branchIcon.position.y = -0.5
          branchControl.addChild(branchButton, branchIcon)
          branchControl.on('pointerdown', (event: FederatedPointerEvent) => {
            event.stopPropagation()
            if (event.button === 0) this.onTimelineBranchToggle?.(item.id)
          })
          taskContainer.addChild(branchControl)
        }
        const taskLabel = new Text({ text: renderedTaskLabel, style: { fontFamily: 'Archivo, system-ui', fontSize: taskAppearance.fontSize, fontWeight: '500', fill: 0xf8fafc } })
        const naturalTaskLabelX = task.is_milestone
          ? dayWidth + (branchExpanded === undefined ? 0 : 12)
          : branchExpanded === undefined ? 6 : 21
        const visibleLabelInset = continuationOffset == null || branchExpanded === undefined ? 15 : 31
        const taskLabelX = Math.max(
          naturalTaskLabelX,
          TIMELINE_GEOMETRY.labelGutter - x + visibleLabelInset,
        )
        taskLabel.position.set(taskLabelX, Math.max(1, (barHeight - taskAppearance.fontSize) / 2 - 1))
        taskContainer.addChild(taskLabel)
        const assignmentCount = assignmentCounts.get(task.id) || 0
        if (assignmentCount) {
          const badge = new Graphics().circle(0, 0, 7).fill(0xffffff).stroke({ color: this.theme.successStrong, width: 1.5 })
          badge.position.set(task.is_milestone ? dayWidth - 2 : Math.max(12, width - 7), -3)
          taskContainer.addChild(badge)
          const badgeText = new Text({ text: String(assignmentCount), style: { fontSize: 8, fontWeight: '700', fill: this.theme.successStrong } })
          badgeText.anchor.set(0.5)
          badgeText.position.copyFrom(badge.position)
          taskContainer.addChild(badgeText)
        }
        const selectionGrips: Graphics[] = []
        if (!task.is_milestone) {
          const handle = (edge: 'start' | 'finish', handleX: number) => {
            const value = new Container()
            value.position.x = handleX
            value.eventMode = 'static'
            value.cursor = 'ew-resize'
            const hitTarget = new Graphics().rect(-9, -4, 18, barHeight + 8).fill({ color: 0xffffff, alpha: 0.001 })
            const grip = new Graphics().roundRect(-3.5, 2, 7, barHeight - 4, 2)
              .fill(0x0b1220).stroke({ color: this.theme.selection, width: 1.5 })
            grip.alpha = selected ? 1 : 0
            selectionGrips.push(grip)
            value.addChild(hitTarget, grip)
            value.on('pointerover', () => {
              grip.alpha = 1
              this.requestPresent()
            })
            value.on('pointerout', () => {
              if (!this.store.$timelineTaskSelections.get().has(item.id)) grip.alpha = 0
              this.requestPresent()
            })
            value.on('pointerdown', (event: FederatedPointerEvent) => beginTaskDrag(event, edge))
            taskContainer.addChild(value)
          }
          handle('start', 0)
          handle('finish', width)
        }
        this.timelineTaskSelectionVisuals.set(item.id, { outline: selectionOutline, grips: selectionGrips })
        renderedTaskContainers.set(item.id, taskContainer)
        tasksContainer.addChild(taskContainer)
      }
    }
    if (!renderedSchedules.length) {
      const emptyMessage = new Text({ text: 'No activities to show', style: { fontFamily: 'Archivo, system-ui', fontSize: 13, fontWeight: '600', fill: 0x71869f } })
      emptyMessage.anchor.set(0.5)
      emptyMessage.position.set(chartWidth / 2, TIMELINE_GEOMETRY.headerHeight + Math.max(40, (chartHeight - TIMELINE_GEOMETRY.headerHeight) / 2))
      container.addChild(emptyMessage)
    }
    const visualSize = nodeVisualSize(node, this.snapshot, this.store.doc.board)
    this.addProjectiveSurface(container, node.x, node.y, visualSize.width, visualSize.height, this.nodeHeight(node))
  }

  private statusColor(status: string): number {
    if (status === 'complete') return this.theme.success
    if (status === 'in_progress') return this.theme.info
    if (status === 'blocked') return this.theme.danger
    return 0x64748b
  }

  private setTimelineHoverStatus(itemId: string, message: string) {
    this.timelineHoverStatus = { itemId, message }
    this.store.$status.set(message)
  }

  private clearTimelineHoverStatus(itemId?: string) {
    const hover = this.timelineHoverStatus
    if (!hover || (itemId && hover.itemId !== itemId)) return
    this.timelineHoverStatus = null
    if (this.store.$status.get() === hover.message) this.store.$status.set('')
  }

  private syncTimelineTaskSelectionVisuals(selectedIds: Set<string>) {
    for (const [itemId, visual] of this.timelineTaskSelectionVisuals) {
      const selected = selectedIds.has(itemId)
      visual.outline.alpha = selected ? 1 : 0
      for (const grip of visual.grips) grip.alpha = selected ? 1 : 0
    }
    if (this.store.$camera.get().pitch < Math.PI / 2 - .02) this.requestRender()
    else this.requestPresent()
  }

  private onNodePointerDown = (event: FederatedPointerEvent, node: CanvasNode) => {
    event.stopPropagation()
    if (this.beginInk(event)) return
    this.pendingFoldClick = event.button === 0 && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey
      && ['select', 'hand'].includes(this.store.$tool.get()) && this.foldableByClick(node)
      ? { nodeId: node.id, screen: event.global.clone() }
      : null
    this.bpmnElementTooltip.clear()
    if (event.button === 2) return
    // The maximised timeline reuses the timeline node's Pixi interaction
    // surface. It must not turn chart whitespace into a node-move gesture.
    if (this.maximisedTimelineViewport) return
    if (!this.nodeIsInteractive(node)) return
    const tool = this.store.$tool.get()
    if (event.button === 0 && event.altKey && tool !== 'line' && tool !== 'arrow') {
      const camera = this.store.$camera.get()
      this.drag = { kind: 'orbit', origin: event.global.clone(), startX: camera.yaw, startY: camera.pitch }
      return
    }
    const nodeReadOnly = this.readOnly || this.modelObjectIsReadOnly(node.model_object_id)
    if (nodeReadOnly) {
      const next = selectionForObjectClick(this.store.$selection.get(), 'node', node.id, {
        toggle: event.ctrlKey || event.metaKey,
        additive: event.shiftKey,
      })
      this.store.actions.setTimelineTaskSelection([])
      this.store.actions.setSelection(next.nodes, next.edges)
      return
    }
    const world = this.screenToWorld(event.global, this.nodeSurfaceHeight(node))
    if (this.onCanvasClick?.({ x: world.x, y: world.y })) return
    if (event.button === 0 && (tool === 'line' || tool === 'arrow')) {
      this.store.actions.setTimelineTaskSelection([])
      const anchor = event.altKey
        ? null
        : this.connectorAnchorTargetForNode(node.id, event.global, CONNECTOR_SNAP_RADIUS_PX)?.anchor
      this.edgeStart = anchor
        ? { nodeId: node.id, x: anchor.x, y: anchor.y, port: anchor.port, offset: anchor.offset }
        : event.altKey ? { x: world.x, y: world.y } : { nodeId: node.id, x: world.x, y: world.y }
      this.drag = {
        kind: 'edge', id: crypto.randomUUID(), origin: world.clone(), startX: world.x, startY: world.y,
        dragPlaneHeight: this.nodeSurfaceHeight(node),
      }
      this.refreshConnectorDragPreview(event.global, event.altKey)
      this.requestPresent()
      return
    }
    const next = selectionForObjectClick(this.store.$selection.get(), 'node', node.id, {
      toggle: event.ctrlKey || event.metaKey,
      additive: event.shiftKey,
    })
    const nextContainsReadOnly = [...next.nodes].some((id) => this.modelObjectIsReadOnly(this.store.doc.board.nodes[id]?.model_object_id))
      || [...next.edges].some((id) => this.modelObjectIsReadOnly(this.store.doc.board.edges[id]?.model_object_id))
    if (event.button === 0 && !nextContainsReadOnly && !node.locked && !this.timelinePresentation(node) && node.node_type !== 'bpmnLane' && tool === 'select' && next.nodes.has(node.id)) {
      const nodeStarts = [...next.nodes]
        .map((id) => this.store.doc.board.nodes[id])
        .filter((candidate) => candidate && !candidate.locked)
        .map((candidate) => ({ id: candidate.id, x: candidate.x, y: candidate.y }))
      const nodeMoveSession = createNodeMoveSession(this.store.doc.board, next.nodes, next.edges)
      const nodeDropSession = createCanvasNodeDropSession(this.store.doc.board, this.snapshot, nodeMoveSession.rootIds, node.id)
      const nodeMoveBaseline = this.captureNodeDragBaseline(nodeMoveSession)
      this.drag = {
        kind: 'node', mode: 'move', id: node.id, origin: world.clone(), startX: node.x, startY: node.y, nodeStarts,
        nodeMoveScreenOrigin: event.global.clone(),
        dragPlaneHeight: this.nodeSurfaceHeight(node),
        nodeMoveSession,
        nodeMoveSessionRevision: this.store.$revision.get(),
        nodeMoveBaseline,
        nodeMoveBaselineRevision: this.store.$revision.get(),
        nodeMoveIncidentEdges: this.nodeDragIncidentEdges(nodeMoveSession.incidentEdgeIds),
        nodeDragOrderRanks: this.nodeDragOrderRanks(nodeMoveSession.liveNodeIds),
        nodeDropSession,
        nodeDropSessionBoardRevision: this.store.$revision.get(),
        nodeDropSessionSnapshotRevision: this.snapshotRenderRevision,
        nodeDragVisualMode: 'none',
        nodeDragVisualModeResolved: false,
        nodeDragLiveActivated: false,
        nodeDragFallbackReason: 'none',
      }
    }
    this.store.actions.setTimelineTaskSelection([])
    this.store.actions.setSelection(next.nodes, next.edges)
  }

  private onCatalogueLabelPointerDown = (event: FederatedPointerEvent, node: CanvasNode) => {
    event.stopPropagation()
    if (!this.nodeIsInteractive(node)) return
    if (this.readOnly || this.modelObjectIsReadOnly(node.model_object_id) || event.button !== 0 || node.locked || this.store.$tool.get() !== 'select' || event.altKey) {
      this.onNodePointerDown(event, node)
      return
    }
    this.drag = { kind: 'label', id: node.id, origin: event.global.clone(), startX: 0, startY: 0 }
    this.store.actions.setTimelineTaskSelection([])
    const next = selectionForObjectClick(this.store.$selection.get(), 'node', node.id, {
      toggle: event.ctrlKey || event.metaKey,
      additive: event.shiftKey,
    })
    this.store.actions.setSelection(next.nodes, next.edges)
    this.app.canvas.style.cursor = 'grabbing'
    this.app.canvas.dataset.draggingCatalogueLabel = node.id
  }

  private onStagePointerDown = (event: FederatedPointerEvent) => {
    // A maximised timeline is a fixed viewport. Timeline controls and task
    // interactions remain live, but no gesture beginning on the backing canvas
    // may pan, orbit, marquee-select, or create content behind it.
    if (this.maximisedTimelineViewport) return
    this.pinnedBpmnLaneTooltipId = null
    this.bpmnLaneTooltip.clear()
    this.bpmnControlBadgeTooltip.clear()
    this.bpmnElementTooltip.clear()
    this.dbmlNotesTooltip?.clear()
    if (this.beginInk(event)) return
    const world = this.screenToWorld(event.global, this.layerHeight(this.store.$activeLayer.get()))
    this.lastPointerWorld = world.clone()
    this.lastPointerScreen = event.global.clone()
    if (this.onCanvasClick?.({ x: world.x, y: world.y })) return
    const tool = this.store.$tool.get()
    this.store.actions.setTimelineTaskSelection([])
    if (event.button === 0 && event.altKey && tool !== 'line' && tool !== 'arrow') {
      const camera = this.store.$camera.get()
      this.drag = { kind: 'orbit', origin: event.global.clone(), startX: camera.yaw, startY: camera.pitch }
      return
    }
    if (this.readOnly && tool !== 'select' && tool !== 'hand') {
      this.store.actions.setTool('select')
      return
    }
    if (event.pointerType === 'touch' && ['rect', 'circle', 'text'].includes(tool)) {
      this.clearTouchLongPress()
      this.createAt(tool, world.x, world.y)
      return
    }
    if (tool === 'hand' || event.pointerType === 'touch' || event.button === 1 || event.button === 2) {
      const camera = this.store.$camera.get()
      this.drag = { kind: 'pan', origin: event.global.clone(), startX: camera.panX, startY: camera.panY }
      return
    }
    if (event.button === 0 && (tool === 'line' || tool === 'arrow')) {
      this.edgeStart = { x: world.x, y: world.y }
      this.drag = {
        kind: 'edge', id: crypto.randomUUID(), origin: world.clone(), startX: world.x, startY: world.y,
        dragPlaneHeight: this.layerHeight(this.store.$activeLayer.get()),
      }
      this.refreshConnectorDragPreview(event.global, event.altKey)
      this.requestPresent()
      return
    }
    if (tool !== 'select') {
      this.createAt(tool, world.x, world.y)
      return
    }
    this.store.actions.clearSelection()
    this.marquee.clear()
    if (this.traceProjectedRect(this.marquee, world.x, world.y, world.x + 1, world.y + 1)) {
      this.marquee.fill({ color: this.theme.accent, alpha: 0.12 }).stroke({ color: this.theme.primary, width: 1 })
    }
    this.requestPresent()
    this.drag = { kind: 'marquee', origin: world.clone(), startX: world.x, startY: world.y }
  }

  private createAt(tool: ToolName, x: number, y: number) {
    if (this.readOnly) return
    if (!['rect', 'circle', 'text'].includes(tool)) return
    if (isCanvasPaletteShape(tool)) {
      createCanvasShapeAt(this.store, tool, { x, y })
    }
  }

  createToolAt(tool: ToolName, clientX: number, clientY: number): boolean {
    if (this.readOnly) return false
    if (!isCanvasPaletteShape(tool)) return false
    const bounds = this.app.canvas.getBoundingClientRect()
    const world = this.screenToWorld(
      new Point(clientX - bounds.left, clientY - bounds.top),
      this.layerHeight(this.store.$activeLayer.get()),
    )
    this.createAt(tool, world.x, world.y)
    return true
  }

  private onPointerMove = (event: FederatedPointerEvent) => {
    if (this.appendInk(event)) return
    if (this.moveTouchPointer(event)) return
    this.lastPointerWorld = this.screenToWorld(event.global, this.layerHeight(this.store.$activeLayer.get()))
    this.lastPointerScreen = event.global.clone()
    if (!this.drag) return
    if (this.drag.kind === 'pan') {
      if (this.touchTap?.pointerId === event.pointerId && !this.touchTap.panning) {
        this.touchTap = touchTapAfterMove(this.touchTap, event.global)
        if (!this.touchTap.panning) return
        this.clearTouchLongPress()
      }
      const camera = this.store.$camera.get()
      if (!cameraProjectionIsAffine(camera)) {
        this.store.actions.updateCamera(cameraWithGroundPan(camera, this.app.screen, this.drag.origin, event.global))
        this.drag.origin = event.global.clone()
      } else {
        this.store.actions.updateCamera({
          panX: this.drag.startX + event.global.x - this.drag.origin.x,
          panY: this.drag.startY + event.global.y - this.drag.origin.y,
        })
      }
      return
    }
    if (this.drag.kind === 'orbit') {
      const yaw = this.drag.startX + (event.global.x - this.drag.origin.x) * .006
      const pitch = Math.min(Math.PI / 2, Math.max(.05, this.drag.startY - (event.global.y - this.drag.origin.y) * .005))
      this.store.actions.updateCamera({ yaw, pitch }, true)
      return
    }
    this.requestPresent()
    if (this.drag.kind === 'edge' || this.drag.kind === 'edge-move' || this.drag.kind === 'edge-end' || this.drag.kind === 'edge-waypoint') {
      this.refreshConnectorDragPreview(event.global, event.altKey)
      return
    }
    if (this.drag.kind === 'label' && this.drag.id) {
      const node = this.store.doc.board.nodes[this.drag.id]
      if (!node) return
      const height = this.nodeSurfaceHeight(node)
      const next = catalogueLabelPlacementAtScreenPoint(
        node,
        event.global,
        (x, y) => this.screenFromWorld(x, y, height),
        (point) => this.screenToWorld(point, height),
      )
      const current = catalogueLabelPlacement(node)
      if (next.anchor !== current.anchor || next.offsetX !== current.offsetX || next.offsetY !== current.offsetY || next.rotation !== current.rotation) {
        this.store.actions.updateNode(node.id, {
          label: {
            ...node.label,
            anchor: next.anchor,
            offsetX: next.anchor === 'free' ? next.offsetX : undefined,
            offsetY: next.anchor === 'free' ? next.offsetY : undefined,
            rotation: next.rotation,
          },
        }, true)
      }
      return
    }
    if (this.drag.kind === 'node' && this.drag.mode === 'move') {
      if (!this.drag.id || !this.store.doc.board.nodes[this.drag.id]) return
      this.drag.nodeMovePointer = event.global.clone()
      this.drag.nodeMovePreviewDirty = true
      return
    }
    const world = this.screenToWorld(event.global, this.drag.dragPlaneHeight ?? this.layerHeight(this.store.$activeLayer.get()))
    if (this.drag.kind === 'timeline-lane' && this.drag.timelineId) {
      const target = this.timelineLaneReorderTargetAt(this.drag.timelineId, world, this.drag.timelineNodeId)
      this.drag.targetLaneId = target?.laneId
      this.drag.targetLanePosition = target?.position
      if (target) this.drawTimelineLaneReorderTarget(target)
      else this.marquee.clear()
      return
    }
    if (this.drag.kind === 'timeline-task' && !this.drag.preview) {
      const distance = Math.hypot(
        event.global.x - (this.drag.originGlobalX ?? event.global.x),
        event.global.y - (this.drag.originGlobalY ?? event.global.y),
      )
      if (distance < TIMELINE_DRAG_THRESHOLD_PX) return
      const activate = this.drag.activateTimelineDrag
      this.drag.activateTimelineDrag = undefined
      activate?.()
    }
    if (this.drag.kind === 'marquee') {
      const left = Math.min(this.drag.origin.x, world.x)
      const top = Math.min(this.drag.origin.y, world.y)
      const right = Math.max(this.drag.origin.x, world.x)
      const bottom = Math.max(this.drag.origin.y, world.y)
      this.marquee.clear()
      if (this.traceProjectedRect(this.marquee, left, top, right, bottom)) {
        this.marquee.fill({ color: this.theme.accent, alpha: 0.12 }).stroke({ color: this.theme.primary, width: 1 })
      }
      return
    }
    if (this.drag.kind === 'timeline-task' && this.drag.preview && this.drag.dayWidth) {
      const snapped = Math.round((world.x - this.drag.origin.x) / this.drag.dayWidth) * this.drag.dayWidth
      if (this.drag.mode === 'move') {
        const previewX = this.drag.startX + snapped
        const previewY = this.drag.startY + (world.y - this.drag.origin.y)
        this.positionObject(this.drag.preview, previewX, previewY, this.drag.previewElevation)
        const target = this.drag.timelineId && this.drag.id
          ? this.timelineTaskPlacementAt(
            this.drag.timelineId,
            this.drag.id,
            previewY,
            this.drag.previewHeight || 1,
            this.drag.targetLaneId || this.drag.originalLaneId,
          )
          : null
        const changedTarget = target?.laneId !== this.drag.targetLaneId || target?.stackIndex !== this.drag.targetStackIndex
        this.drag.targetLaneId = target?.laneId
        this.drag.targetStackIndex = target?.stackIndex
        if (changedTarget) this.requestRender()
        if (target && this.drag.timelineId) this.drawLaneDropTarget(this.drag.timelineId, target.laneId)
        else this.marquee.clear()
      } else if (this.drag.mode === 'start') {
        this.positionObject(this.drag.preview, this.drag.startX + snapped, this.drag.startY, this.drag.previewElevation)
        const scaleX = Math.max(0.08, 1 - snapped / Math.max(this.drag.previewWidth || 1, this.drag.dayWidth))
        if (this.drag.previewBody) this.drag.previewBody.scale.x = scaleX
        for (const item of this.drag.previewText || []) {
          const transform = fixedPreviewTextTransform(scaleX, item.offsetX)
          item.display.scale.x = transform.scaleX
          item.display.position.x = transform.x
        }
      } else {
        const scaleX = Math.max(0.08, 1 + snapped / Math.max(this.drag.previewWidth || 1, this.drag.dayWidth))
        if (this.drag.previewBody) this.drag.previewBody.scale.x = scaleX
        for (const item of this.drag.previewText || []) {
          const transform = fixedPreviewTextTransform(scaleX, item.offsetX)
          item.display.scale.x = transform.scaleX
          item.display.position.x = transform.x
        }
      }
      return
    }
    if (this.drag.kind === 'bpmn-lane' && this.drag.id) {
      this.drag.nodeMovePointer = event.global.clone()
      this.drag.nodeMovePreviewDirty = true
      return
    }
    if (this.drag.kind === 'bpmn-pool' && this.drag.id) {
      this.drag.nodeMovePointer = event.global.clone()
      this.drag.nodeMovePreviewDirty = true
      return
    }
    if (this.drag.kind === 'node' && this.drag.id) {
      const node = this.store.doc.board.nodes[this.drag.id]
      if (!node) return
      if (this.drag.mode === 'resize') {
        this.setCanvasNodeDropIntent(null)
        const bounds = resizedNodeBounds({
          x: this.drag.resizeStartNodeX ?? node.x,
          y: this.drag.resizeStartNodeY ?? node.y,
          width: this.drag.startX,
          height: this.drag.startY,
          deltaX: world.x - this.drag.origin.x,
          deltaY: world.y - this.drag.origin.y,
          corner: this.drag.resizeCorner || 'bottom-right',
        })
        this.store.actions.updateNode(node.id, bounds, true)
      }
    }
  }

  private onPointerUp = (event: FederatedPointerEvent) => {
    if (this.finishInk(event)) return
    const foldClick = this.pendingFoldClick
    this.pendingFoldClick = null
    if (foldClick && Math.hypot(event.global.x - foldClick.screen.x, event.global.y - foldClick.screen.y) < 5) this.toggleTreeFoldSoon(foldClick.nodeId)
    const touchTap = this.touchTap?.pointerId === event.pointerId ? this.touchTap : null
    if (touchTap) {
      this.touchTap = null
      this.suppressTouchTapPointerId = event.pointerId
      // Replay after Pixi finishes this release so the click starts clean.
      if (!touchTap.panning) {
        const { clientX, clientY } = event
        queueMicrotask(() => this.replayTouchTap(clientX, clientY))
      }
    }
    if (this.endTouchPointer(event)) return
    if (!this.drag) return
    const completedDrag = this.drag
    if (this.isLiveNodeGesture(completedDrag)) {
      // A board reconciliation can land after the last animation frame but
      // before pointer-up. Never commit a plan rooted in stale canonical data.
      if (!this.validateNodeDragBaseline(completedDrag)) {
        this.cancelDragForPinch()
        return
      }
      completedDrag.nodeMovePointer = event.global.clone()
      completedDrag.nodeMovePreviewDirty = true
      if (completedDrag.kind === 'bpmn-lane') this.refreshBpmnLaneReorderPreview()
      else if (completedDrag.kind === 'bpmn-pool') this.refreshBpmnPoolReorderPreview()
      else this.refreshNodeMovePreview()
      // Final refresh can cancel an already-live gesture if a required display
      // vanished during reconciliation. Do not continue through pointer-up
      // using a drag object that is no longer active.
      if (this.drag !== completedDrag) return
    }
    const discardedLiveNodeDrag = this.isLiveNodeGesture(completedDrag)
      ? this.discardLiveDragParts()
      : false
    if (this.isLiveNodeGesture(completedDrag)) this.clearNodeDragDiagnostics()
    const completedCanvasNodeDrop = completedDrag.kind === 'node' && completedDrag.mode === 'move' && completedDrag.nodeMoveActivated ? this.canvasNodeDropIntent : null
    this.setCanvasNodeDropIntent(null)
    const world = this.screenToWorld(event.global, completedDrag.dragPlaneHeight ?? this.layerHeight(this.store.$activeLayer.get()))
    if (completedDrag.kind === 'timeline-lane') {
      const target = completedDrag.timelineId ? this.timelineLaneReorderTargetAt(completedDrag.timelineId, world, completedDrag.timelineNodeId) : null
      const targetLaneId = target?.laneId || completedDrag.targetLaneId
      const position = target?.position || completedDrag.targetLanePosition
      if (completedDrag.timelineId && completedDrag.id && targetLaneId && position && completedDrag.id !== targetLaneId) {
        this.onReorderTimelineLane?.(completedDrag.timelineId, completedDrag.id, targetLaneId, position)
      }
      this.store.$status.set('')
      if (completedDrag.source && !completedDrag.source.destroyed) completedDrag.source.cursor = 'grab'
      this.marquee.clear()
    }
    if (completedDrag.kind === 'edge' || completedDrag.kind === 'edge-move' || completedDrag.kind === 'edge-end' || completedDrag.kind === 'edge-waypoint') {
      this.refreshConnectorDragPreview(event.global, event.altKey)
    }
    if (this.drag.kind === 'marquee') {
      const left = Math.min(this.drag.origin.x, world.x)
      const top = Math.min(this.drag.origin.y, world.y)
      const right = Math.max(this.drag.origin.x, world.x)
      const bottom = Math.max(this.drag.origin.y, world.y)
      const selected = Object.values(this.store.doc.board.nodes).filter((node) => {
        const size = nodeVisualSize(node, this.snapshot, this.store.doc.board)
        const nodeY = node.y
        return !node.hidden && !this.collapsedDbmlGroupForNode(node) && !this.foldHidden(node) && !isCanvasLayerHidden(this.store.doc.board, node.layer_index)
          && node.layer_index === this.store.$activeLayer.get()
          && node.x < right && node.x + size.width > left && nodeY < bottom && nodeY + size.height > top
      }).map((node) => node.id)
      const selectedEdges = Object.values(this.store.doc.board.edges).filter((edge) => (
        canvasEdgeLayer(this.store.doc.board, edge) === this.store.$activeLayer.get()
        && !isCanvasEdgeHidden(this.store.doc.board, edge)
        && !this.edgeHiddenByDbmlPresentation(edge)
        && edgeRouteIntersectsMarquee(
          edgePathPoints(edge, this.endpoint(edge, true), this.endpoint(edge, false)),
          { left, top, right, bottom },
        )
      )).map((edge) => edge.id)
      this.store.actions.setSelection(selected, selectedEdges)
      this.marquee.clear()
    }
    let committedConnectorEdit = false
    if (completedDrag.kind === 'edge' && this.edgeStart && completedDrag.edgeDraft) {
      this.store.actions.createEdge(completedDrag.edgeDraft)
      committedConnectorEdit = true
      this.store.actions.setTool('select')
    }
    if ((completedDrag.kind === 'edge-move' || completedDrag.kind === 'edge-end' || completedDrag.kind === 'edge-waypoint') && completedDrag.id && completedDrag.edgeCommitPatch) {
      committedConnectorEdit = this.store.actions.updateEdge(completedDrag.id, completedDrag.edgeCommitPatch)
    } else if (completedDrag.kind === 'edge-end' && completedDrag.edgeRejectionReason) {
      this.store.$status.set(completedDrag.edgeRejectionReason)
    }
    if (committedConnectorEdit) {
      this.dragCommitCount += 1
      this.app.canvas.dataset.dragCommitCount = String(this.dragCommitCount)
    }
    const completedNodeMovePlan = completedDrag.kind === 'node' && completedDrag.mode === 'move' && completedDrag.nodeMoveActivated
      ? completedDrag.nodeMovePlan
      : undefined
    const commitsDbmlSourceDrop = completedCanvasNodeDrop?.kind === 'dbml-table-group'
    const committedNodeMove = Boolean(completedNodeMovePlan?.roots.length) && !commitsDbmlSourceDrop
    if (completedNodeMovePlan?.roots.length && !commitsDbmlSourceDrop) {
      this.store.actions.moveNodes(completedNodeMovePlan.roots)
      this.dragCommitCount += 1
      this.app.canvas.dataset.dragCommitCount = String(this.dragCommitCount)
    }
    if (committedNodeMove && completedDrag.id) {
      // Only independently moved roots may cross BPMN parents. Descendants
      // collapsed beneath a structural root retain their existing hierarchy.
      for (const movedId of completedNodeMovePlan?.roots.map((item) => item.id) || []) {
        const moved = this.store.doc.board.nodes[movedId]
        if (!moved || !isBpmnNode(moved) || isBpmnStructuralNode(moved) || moved.node_type === 'bpmnBoundaryEvent') continue
        const targetParent = bpmnParentAt(this.store.doc.board, moved, nodeCenter(moved))
        if (targetParent) {
          const changedParent = moved.parent_node_id !== targetParent.id
          const reparented = this.store.actions.reparentBpmnNode(moved.id, targetParent.id, true)
          if (changedParent && reparented) this.store.$status.set(`Moved ${moved.label.text || 'BPMN element'} into ${targetParent.label.text || 'BPMN container'}`)
        }
        else if (moved.parent_node_id) this.store.actions.reparentBpmnNode(moved.id, moved.parent_node_id, true)
      }
    }
    let committedLaneReorder = false
    if (completedDrag.kind === 'bpmn-lane') {
      if (completedDrag.id) {
        const lane = this.store.doc.board.nodes[completedDrag.id]
        const targetParent = completedDrag.targetBpmnParentId
          ? this.store.doc.board.nodes[completedDrag.targetBpmnParentId]
          : null
        const changedParent = Boolean(targetParent && lane?.parent_node_id !== targetParent.id)
        committedLaneReorder = Boolean(targetParent && (changedParent || completedDrag.targetBpmnUsesStructuralPlacement))
          ? this.store.actions.reparentBpmnLanes([completedDrag.id], targetParent!.id, false, completedDrag.targetLaneIndex)
          : Boolean(completedDrag.bpmnLaneReorderPlan && this.store.actions.reorderBpmnLane(completedDrag.id, completedDrag.bpmnLaneReorderPlan.targetIndex))
        if (committedLaneReorder) {
          this.dragCommitCount += 1
          this.app.canvas.dataset.dragCommitCount = String(this.dragCommitCount)
          this.store.$status.set(changedParent && targetParent ? `Moved lane into ${targetParent.label.text || 'BPMN container'}` : 'BPMN lane reordered')
        }
      }
      if (!committedLaneReorder) this.store.$status.set('')
      if (completedDrag.source && !completedDrag.source.destroyed) completedDrag.source.cursor = 'grab'
    }
    let committedPoolReorder = false
    if (completedDrag.kind === 'bpmn-pool') {
      if (completedDrag.id && completedDrag.bpmnPoolReorderPlan) {
        committedPoolReorder = this.store.actions.reorderBpmnParticipantGroup(completedDrag.id, completedDrag.bpmnPoolReorderPlan.targetIndex)
        if (committedPoolReorder) {
          this.dragCommitCount += 1
          this.app.canvas.dataset.dragCommitCount = String(this.dragCommitCount)
          this.store.$status.set('BPMN pool reordered')
        }
      }
      if (!committedPoolReorder) this.store.$status.set('')
      if (completedDrag.source && !completedDrag.source.destroyed) completedDrag.source.cursor = 'grab'
    }
    this.clearBpmnLaneDropTarget()
    let completedSchedule: { timelineId: string; itemId: string; dayDelta: number; edge: 'move' | 'start' | 'finish'; laneId?: string; stackIndex?: number } | null = null
    if (completedDrag.kind === 'timeline-task' && completedDrag.id && completedDrag.timelineId && completedDrag.dayWidth) {
      const dayDelta = Math.round((world.x - completedDrag.origin.x) / completedDrag.dayWidth)
      const laneId = completedDrag.mode === 'move' ? completedDrag.targetLaneId : undefined
      const stackIndex = completedDrag.mode === 'move' ? completedDrag.targetStackIndex : undefined
      const changedLane = laneId != null && laneId !== completedDrag.originalLaneId
      const changedStack = stackIndex != null && stackIndex !== completedDrag.originalStackIndex
      this.marquee.clear()
      if (dayDelta || changedLane || changedStack) completedSchedule = {
        timelineId: completedDrag.timelineId,
        itemId: completedDrag.id,
        dayDelta,
        edge: (completedDrag.mode as 'move' | 'start' | 'finish') || 'move',
        laneId,
        stackIndex,
      }
    }
    this.drag = null
    this.edgeStart = null
    this.clearConnectorDragPreview()
    this.nodeDragPreview.clear()
    this.app.canvas.dataset.dragPreviewNodeCount = '0'
    this.app.canvas.dataset.dragPreviewEdgeCount = '0'
    if (completedDrag.kind === 'pan') {
      this.store.actions.updateCamera(cameraWithCommittedScreenPan(this.store.$camera.get(), this.app.screen))
    }
    if (completedDrag.kind === 'pan' || completedDrag.kind === 'orbit') {
      this.store.actions.commitCamera(completedDrag.kind === 'orbit')
    }
    if (completedDrag.kind === 'orbit') this.onViewModeChange?.(canvasViewModeForCamera(this.store.$camera.get()))
    if (completedDrag.kind === 'label') {
      this.app.canvas.style.cursor = ''
      delete this.app.canvas.dataset.draggingCatalogueLabel
    }
    const shouldRender = (!committedNodeMove && !committedLaneReorder && !committedPoolReorder && (discardedLiveNodeDrag || this.deferredSelectionRender))
      || completedDrag.kind === 'timeline-task'
      || completedDrag.kind === 'timeline-lane'
      || completedDrag.kind === 'marquee'
      || (['edge', 'edge-move', 'edge-end', 'edge-waypoint'].includes(completedDrag.kind) && !committedConnectorEdit)
    this.deferredSelectionRender = false
    if (completedDrag.source) completedDrag.source.alpha = 1
    for (const source of completedDrag.sources || []) source.alpha = 1
    if (shouldRender) this.requestRender()
    if (completedSchedule) this.onScheduleMove?.(completedSchedule.timelineId, completedSchedule.itemId, completedSchedule.dayDelta, completedSchedule.edge, completedSchedule.laneId, completedSchedule.stackIndex)
    if (completedCanvasNodeDrop) {
      const timelineTarget = completedCanvasNodeDrop.kind === 'timeline-task'
        ? this.resolveTimelineDropAtWorld(world, completedCanvasNodeDrop.targetId)
        : null
      const sourcePosition = completedCanvasNodeDrop.position || completedNodeMovePlan?.positions.get(completedCanvasNodeDrop.anchorId || completedCanvasNodeDrop.sourceId)
      this.onCanvasNodeDrop?.({
        ...completedCanvasNodeDrop,
        ...(sourcePosition ? { position: { x: sourcePosition.x, y: sourcePosition.y } } : {}),
      }, timelineTarget)
    }
  }

  private handlePointerCancel(pointerType: string, pointerId: number) {
    const wasPinching = pointerType === 'touch' && Boolean(this.touchPinch)
    if (pointerType === 'touch') {
      if (wasPinching) this.touchPointers.clear()
      else this.touchPointers.delete(pointerId)
      this.clearTouchLongPress()
      this.touchPinch = null
    }
    if (wasPinching) {
      this.store.actions.updateCamera(cameraWithCommittedScreenPan(this.store.$camera.get(), this.app.screen))
      this.store.actions.commitCamera(true)
    }
    this.cancelDragForPinch()
  }

  private onPointerCancel = (event: FederatedPointerEvent) => {
    if (this.inkGesture?.pointerId === event.pointerId) this.cancelInk()
    this.handlePointerCancel(event.pointerType, event.pointerId)
  }

  private readonly onCanvasPointerCancel = (event: PointerEvent) => {
    this.handlePointerCancel(event.pointerType, event.pointerId)
  }

  private touchPair(): TouchPair | null {
    const points = [...this.touchPointers.values()]
    return points.length >= 2 ? { first: points[0], second: points[1] } : null
  }

  private cancelDragForPinch() {
    const cancelledDrag = this.drag
    const discardedLiveNodeDrag = this.isLiveNodeGesture(cancelledDrag)
      ? this.discardLiveDragParts()
      : false
    if (cancelledDrag?.source) cancelledDrag.source.alpha = 1
    for (const source of cancelledDrag?.sources || []) source.alpha = 1
    if (cancelledDrag?.preview && !cancelledDrag.preview.destroyed) {
      cancelledDrag.preview.parent?.removeChild(cancelledDrag.preview)
      cancelledDrag.preview.destroy({ children: true })
    }
    this.drag = null
    this.touchTap = null
    this.edgeStart = null
    this.clearConnectorDragPreview()
    this.marquee.clear()
    this.nodeDragPreview.clear()
    this.app.canvas.dataset.dragPreviewNodeCount = '0'
    this.app.canvas.dataset.dragPreviewEdgeCount = '0'
    if (this.isLiveNodeGesture(cancelledDrag)) this.clearNodeDragDiagnostics()
    this.clearBpmnLaneDropTarget()
    if (cancelledDrag?.kind === 'label') {
      this.app.canvas.style.cursor = ''
      delete this.app.canvas.dataset.draggingCatalogueLabel
    }
    if (cancelledDrag?.kind === 'bpmn-lane' || cancelledDrag?.kind === 'bpmn-pool') {
      this.store.$status.set('')
      if (cancelledDrag.source && !cancelledDrag.source.destroyed) cancelledDrag.source.cursor = 'grab'
    }
    if (cancelledDrag?.kind === 'timeline-lane') {
      this.store.$status.set('')
      if (cancelledDrag.source && !cancelledDrag.source.destroyed) cancelledDrag.source.cursor = 'grab'
    }
    if (cancelledDrag?.kind === 'pan') {
      this.store.actions.updateCamera(cameraWithCommittedScreenPan(this.store.$camera.get(), this.app.screen))
      this.store.actions.commitCamera()
    } else if (cancelledDrag?.kind === 'orbit') this.store.actions.commitCamera(true)
    this.setCanvasNodeDropIntent(null)
    const shouldRenderSelection = this.deferredSelectionRender
    this.deferredSelectionRender = false
    if (discardedLiveNodeDrag || shouldRenderSelection) this.requestRender()
    else this.requestPresent()
  }

  private clearTouchLongPress() {
    if (this.touchLongPress) window.clearTimeout(this.touchLongPress.timer)
    this.touchLongPress = null
  }

  private scheduleTouchLongPress(event: FederatedPointerEvent) {
    this.clearTouchLongPress()
    const pointerId = event.pointerId
    const origin = event.global.clone()
    const timer = window.setTimeout(() => {
      const pending = this.touchLongPress
      if (!pending || pending.pointerId !== pointerId || this.touchPointers.size !== 1 || !this.touchPointers.has(pointerId)) return
      this.touchLongPress = null
      this.cancelDragForPinch()
      this.suppressTouchTapPointerId = pointerId
      const bounds = this.app.canvas.getBoundingClientRect()
      this.guardNextTouchContextMenuClick = true
      this.app.canvas.dispatchEvent(new MouseEvent('contextmenu', {
        bubbles: true,
        cancelable: true,
        clientX: bounds.left + origin.x,
        clientY: bounds.top + origin.y,
      }))
    }, TOUCH_LONG_PRESS_MS)
    this.touchLongPress = { pointerId, origin, timer }
  }

  private beginTouchPointer(event: FederatedPointerEvent): boolean {
    if (event.pointerType !== 'touch') return false
    this.touchPointers.set(event.pointerId, event.global.clone())
    const pair = this.touchPair()
    if (!pair) return false
    this.clearTouchLongPress()
    this.cancelDragForPinch()
    if (this.touchTap) this.suppressTouchTapPointerId = this.touchTap.pointerId
    this.touchPinch = { start: pair, camera: { ...this.store.$camera.get() } }
    return true
  }

  private onTouchPointerDownCapture = (event: FederatedPointerEvent) => {
    if (this.beginTouchPointer(event)) {
      event.stopPropagation()
      return
    }
    if (this.maximisedTimelineViewport) return
    if (this.store.$tool.get() === 'hand' && event.button === 0) {
      const camera = this.store.$camera.get()
      this.drag = { kind: 'pan', origin: event.global.clone(), startX: camera.panX, startY: camera.panY }
      event.stopPropagation()
      return
    }
    if (event.pointerType !== 'touch') return
    this.scheduleTouchLongPress(event)
    this.beginTouchTapOrPan(event)
  }

  /**
   * A single finger with the select tool pans until it lifts in place. Only
   * then is it treated as a tap and replayed to whatever is under it, so
   * starting a pan on an item never selects or moves that item.
   */
  private beginTouchTapOrPan(event: FederatedPointerEvent) {
    this.touchTap = null
    this.suppressTouchTapPointerId = null
    const deferred = touchContactIsDeferred({
      tool: this.store.$tool.get(),
      onDirectHandle: this.touchLandsOnDirectHandle(event),
      onSelectedMovableNode: this.touchLandsOnSelectedMovableNode(event.global),
    })
    if (!deferred) return
    event.stopPropagation()
    this.lastPointerWorld = this.screenToWorld(event.global, this.layerHeight(this.store.$activeLayer.get()))
    this.lastPointerScreen = event.global.clone()
    this.touchTap = beginTouchTap(event.pointerId, event.global)
    const camera = this.store.$camera.get()
    this.drag = { kind: 'pan', origin: event.global.clone(), startX: camera.panX, startY: camera.panY }
  }

  private touchLandsOnDirectHandle(event: FederatedPointerEvent): boolean {
    const owners: (string | null)[] = []
    for (const target of event.composedPath()) {
      const owner = this.touchDirectTargets.get(target as Container)
      if (owner !== undefined) owners.push(owner)
    }
    return touchHandleIsDirect(owners, this.store.$selection.get().nodes)
  }

  private touchLandsOnSelectedMovableNode(global: Point): boolean {
    if (this.readOnly) return false
    const selected = this.store.$selection.get().nodes
    if (!selected.size) return false
    const world = this.screenToWorld(global, this.layerHeight(this.store.$activeLayer.get()))
    const target = objectForDoubleClick(this.store.doc.board, this.hitNodes(world.x, world.y), [], this.objectHitPaintOrder)
    if (target?.kind !== 'node') return false
    const node = target.value
    // Big containers would make the whole diagram un-pannable while selected;
    // they keep their reorder grips instead.
    return selected.has(node.id) && !node.locked && !this.modelObjectIsReadOnly(node.model_object_id) && !this.timelinePresentation(node)
      && !['bpmnLane', 'bpmnPool', 'bpmnContainer'].includes(node.node_type)
  }

  private replayTouchTap(clientX: number, clientY: number) {
    if (this.disposed) return
    const init: PointerEventInit = {
      bubbles: true, cancelable: true, composed: true, clientX, clientY,
      pointerId: TOUCH_TAP_REPLAY_POINTER_ID, pointerType: 'mouse', isPrimary: true, button: 0,
    }
    this.app.canvas.dispatchEvent(new PointerEvent('pointerdown', { ...init, buttons: 1 }))
    this.app.canvas.dispatchEvent(new PointerEvent('pointerup', { ...init, buttons: 0 }))
  }

  private onHandPointerTapCapture = (event: FederatedPointerEvent) => {
    // The finger's own tap is never delivered: a pan must not press the button
    // it ends on, and a real tap has already been replayed as a click.
    if (event.pointerType === 'touch' && this.suppressTouchTapPointerId === event.pointerId) {
      this.suppressTouchTapPointerId = null
      event.stopPropagation()
      return
    }
    if (this.store.$tool.get() !== 'hand' || this.maximisedTimelineViewport) return
    event.stopPropagation()
    if (event.detail !== 2 || event.button !== 0) return
    const world = this.screenToWorld(event.global, this.layerHeight(this.store.$activeLayer.get()))
    const target = objectForDoubleClick(this.store.doc.board, this.hitNodes(world.x, world.y), [], this.objectHitPaintOrder)
    if (target?.kind === 'node') this.store.actions.setSelection([target.value.id])
  }

  private moveTouchPointer(event: FederatedPointerEvent): boolean {
    if (event.pointerType !== 'touch' || !this.touchPointers.has(event.pointerId)) return false
    const pending = this.touchLongPress
    if (pending?.pointerId === event.pointerId && Math.hypot(event.global.x - pending.origin.x, event.global.y - pending.origin.y) > TOUCH_LONG_PRESS_MOVEMENT_PX) {
      this.clearTouchLongPress()
    }
    this.touchPointers.set(event.pointerId, event.global.clone())
    const pair = this.touchPair()
    if (!pair || !this.touchPinch) return false
    this.store.actions.updateCamera(cameraForTouchPinch(
      this.touchPinch.camera,
      this.app.screen,
      this.touchPinch.start,
      pair,
    ))
    return true
  }

  private endTouchPointer(event: FederatedPointerEvent): boolean {
    if (event.pointerType !== 'touch' || !this.touchPointers.has(event.pointerId)) return false
    if (this.touchLongPress?.pointerId === event.pointerId) this.clearTouchLongPress()
    const wasPinching = Boolean(this.touchPinch)
    this.touchPointers.delete(event.pointerId)
    if (wasPinching) {
      this.touchPinch = null
      this.touchPointers.clear()
      this.store.actions.updateCamera(cameraWithCommittedScreenPan(this.store.$camera.get(), this.app.screen))
      this.store.actions.commitCamera(true)
      return true
    }
    return false
  }

  private hitNode(x: number, y: number): CanvasNode | undefined {
    return this.hitNodes(x, y)[0]
  }

  private hitNodes(x: number, y: number): CanvasNode[] {
    const board = this.store.doc.board
    const candidates = this.nodeHitPaintOrder.length ? [...this.nodeHitPaintOrder].reverse() : [...board.order].reverse()
    return candidates.map((id) => board.nodes[id]).filter((node): node is CanvasNode => Boolean(node)).filter((node) => {
      const size = this.dbmlRenderSize(node)
      const shown = this.foldPresentation.positions.get(node.id)
      const nodeX = shown?.x ?? node.x
      const nodeY = shown?.y ?? node.y
      const height = node.node_type === 'dbmlTableGroup' && this.collapsedDbmlGroupIds.has(node.id) ? DBML_COLLAPSED_GROUP_HEIGHT : size.height
      return !node.hidden && this.nodeIsInteractive(node) && !this.collapsedDbmlGroupForNode(node) && !this.foldHidden(node) && !isCanvasLayerHidden(this.store.doc.board, node.layer_index)
        && x >= nodeX && x <= nodeX + size.width && y >= nodeY && y <= nodeY + height
        && this.bpmnGroupAcceptsPoint(node, x, y)
    })
  }

  private hitEdge(x: number, y: number): CanvasEdge | undefined {
    return this.hitEdges(x, y)[0]
  }

  private hitEdges(x: number, y: number): CanvasEdge[] {
    const tolerance = Math.max(5, 10 / Math.max(this.store.$camera.get().zoom, MIN_CAMERA_ZOOM))
    return Object.values(this.store.doc.board.edges).reverse().filter((edge) => {
      if (!this.edgeIsInteractive(edge) || isCanvasEdgeHidden(this.store.doc.board, edge) || this.edgeHiddenByDbmlPresentation(edge)) return false
      const points = edgePathPoints(edge, this.endpoint(edge, true), this.endpoint(edge, false))
      return distanceToEdgePath(points, { x, y }) <= tolerance
    })
  }

  private hitEdgeAtScreen(pointerScreen: EdgePoint, tolerancePx = 10, edgeIds?: ReadonlySet<string>): CanvasEdge | undefined {
    const tolerance = Math.max(0, tolerancePx)
    return Object.values(this.store.doc.board.edges).reverse().find((edge) => {
      if (edgeIds && !edgeIds.has(edge.id)) return false
      if (!this.edgeIsInteractive(edge) || isCanvasEdgeHidden(this.store.doc.board, edge) || this.edgeHiddenByDbmlPresentation(edge)) return false
      const points = this.projectedEdgePoints(
        edgePathPoints(edge, this.endpoint(edge, true), this.endpoint(edge, false)),
        this.endpointHeight(edge, true),
        this.endpointHeight(edge, false),
      )
      return distanceToEdgePath(points, pointerScreen) <= tolerance
    })
  }

  private timelineTaskPlacementAt(timelineId: string, itemId: string, worldTopY: number, draggedHeight: number, activeLaneId?: string) {
    const node = Object.values(this.store.doc.board.nodes).find((candidate) => candidate.node_type === 'timeline' && String(candidate.payload.timelineId || '') === timelineId)
    if (!node) return null
    const hierarchyFilter = this.timelineLaneHierarchyFilters[timelineId] || 'all'
    if (timelineLaneSummaryLevel(hierarchyFilter) != null) return null
    const schedules = this.snapshot.timelineTasks.filter((item) => item.timeline_id === timelineId)
    const lanes = timelineLaneTreeRows(
      this.snapshot.lanes.filter((item) => item.timeline_id === timelineId),
      'all',
      true,
    ).map((row) => row.lane)
    return timelineDropPlacement(lanes, schedules, itemId, worldTopY - node.y + Math.max(0, Number(node.payload.timelineScrollY) || 0), draggedHeight, activeLaneId)
  }

  private drawLaneDropTarget(timelineId: string, laneId: string) {
    const node = Object.values(this.store.doc.board.nodes).find((candidate) => candidate.node_type === 'timeline' && String(candidate.payload.timelineId || '') === timelineId)
    if (!node) return this.marquee.clear()
    const schedules = this.snapshot.timelineTasks.filter((item) => item.timeline_id === timelineId)
    const laneFilter = this.timelineLaneHierarchyFilters[timelineId] || 'all'
    if (timelineLaneSummaryLevel(laneFilter) != null) return this.marquee.clear()
    const lanes = timelineLaneTreeRows(this.snapshot.lanes.filter((item) => item.timeline_id === timelineId), 'all', true).map((row) => row.lane)
    const lanePreview = this.drag?.kind === 'timeline-task'
      && this.drag.mode === 'move'
      && this.drag.timelineId === timelineId
      && this.drag.id
      && this.drag.targetLaneId
      && this.drag.targetLaneId !== '__new__'
      && this.drag.targetStackIndex != null
      ? { timelineTaskId: this.drag.id, laneId: this.drag.targetLaneId, stackIndex: this.drag.targetStackIndex }
      : undefined
    const layouts = layoutLanes(lanes, schedules, lanePreview)
    const visual = timelineVisualGeometry(node, this.snapshot)
    const presentation = this.timelinePresentation(node)
    const layout = layouts.find((item) => item.lane.id === laneId)
    const scrollY = Math.max(0, Number(node.payload.timelineScrollY) || 0)
    const y = layout ? node.y + layout.y - scrollY : node.y + (layouts.at(-1)?.y || TIMELINE_GEOMETRY.headerHeight) + (layouts.at(-1)?.height || 0) - scrollY
    const height = layout?.height || 56
    this.marquee.clear()
    if (this.traceProjectedRect(this.marquee, node.x + 2, y + 2, node.x + (presentation?.width || visual?.width || node.width) - 2, y + height - 2, this.nodeHeight(node))) {
      this.marquee.fill({ color: this.theme.primary, alpha: 0.1 }).stroke({ color: this.theme.accent, width: 2, alpha: 0.82 })
    }
  }

  private timelineLaneReorderTargetAt(timelineId: string, world: Point, timelineNodeId?: string): { laneId: string; position: 'before' | 'after'; node: CanvasNode; y: number; width: number } | null {
    const node = timelineNodeId ? this.store.doc.board.nodes[timelineNodeId] : Object.values(this.store.doc.board.nodes).reverse().find((candidate) => candidate.node_type === 'timeline' && String(candidate.payload.timelineId || '') === timelineId && !candidate.hidden)
    if (!node) return null
    const presentation = this.timelinePresentation(node)
    const visual = timelineVisualGeometry(node, this.snapshot)
    const width = presentation?.width || visual?.width || node.width
    const height = presentation?.height || visual?.chartHeight || node.height
    if (world.x < node.x || world.x > node.x + TIMELINE_GEOMETRY.labelGutter || world.y < node.y + TIMELINE_GEOMETRY.headerHeight || world.y > node.y + height) return null
    const schedules = this.snapshot.timelineTasks.filter((item) => item.timeline_id === timelineId)
    const laneFilter = this.timelineLaneHierarchyFilters[timelineId] || 'all'
    if (timelineLaneSummaryLevel(laneFilter) != null) return null
    const lanes = timelineLaneTreeRows(this.snapshot.lanes.filter((item) => item.timeline_id === timelineId), 'all', true).map((row) => row.lane)
    const scrollY = Math.max(0, Number(presentation?.scrollY ?? node.payload.timelineScrollY) || 0)
    for (const layout of layoutLanes(lanes, schedules)) {
      const top = node.y + layout.y - scrollY
      const bottom = top + layout.height
      if (world.y < top || world.y > bottom) continue
      const position = world.y < top + layout.height / 2 ? 'before' : 'after'
      return { laneId: layout.lane.id, position, node, y: position === 'before' ? top : bottom, width }
    }
    return null
  }

  private drawTimelineLaneReorderTarget(target: { node: CanvasNode; y: number; width: number }) {
    this.marquee.clear()
    if (this.traceProjectedRect(this.marquee, target.node.x + 5, target.y - 2, target.node.x + target.width - 5, target.y + 2, this.nodeHeight(target.node))) {
      this.marquee.fill({ color: this.theme.accent, alpha: 0.95 })
    }
  }

  private drawBpmnLaneDropTarget(parent: CanvasNode, remaining: CanvasNode[], targetIndex: number) {
    const before = remaining[targetIndex - 1]
    const after = remaining[targetIndex]
    const y = before && after
      ? (before.y + before.height + after.y) / 2
      : after
        ? after.y - BPMN_LANE_GAP / 2
        : before
          ? before.y + before.height + BPMN_LANE_GAP / 2
          : parent.y + BPMN_LANE_START_Y
    const elevation = this.nodeSurfaceHeight(parent)
    const start = this.screenFromWorld(parent.x + BPMN_LANE_INSET_X, y, elevation)
    const end = this.screenFromWorld(parent.x + parent.width - BPMN_LANE_INSET_X, y, elevation)
    const width = Math.hypot(end.x - start.x, end.y - start.y)
    const angle = Math.atan2(end.y - start.y, end.x - start.x)
    const indicator = this.bpmnLaneDropIndicator || document.createElement('div')
    if (!this.bpmnLaneDropIndicator) {
      indicator.className = 'canvas-bpmn-lane-drop-indicator'
      indicator.setAttribute('role', 'status')
      this.host.appendChild(indicator)
      this.bpmnLaneDropIndicator = indicator
    }
    indicator.dataset.dropIndex = String(targetIndex)
    indicator.setAttribute('aria-label', `Drop lane at position ${targetIndex + 1}`)
    indicator.style.left = `${start.x}px`
    indicator.style.top = `${start.y}px`
    indicator.style.width = `${Math.max(1, width)}px`
    indicator.style.transform = `translateY(-50%) rotate(${angle}rad)`
  }

  private drawBpmnPoolDropTarget(
    process: CanvasNode,
    remaining: ReadonlyArray<{ y: number; height: number }>,
    targetIndex: number,
  ) {
    const before = remaining[targetIndex - 1]
    const after = remaining[targetIndex]
    const y = before && after
      ? (before.y + before.height + after.y) / 2
      : after
        ? after.y - BPMN_LANE_GAP / 2
        : before
          ? before.y + before.height + BPMN_LANE_GAP / 2
          : process.y + BPMN_LANE_START_Y
    const elevation = this.nodeSurfaceHeight(process)
    const start = this.screenFromWorld(process.x + 24, y, elevation)
    const end = this.screenFromWorld(process.x + process.width - 24, y, elevation)
    const width = Math.hypot(end.x - start.x, end.y - start.y)
    const angle = Math.atan2(end.y - start.y, end.x - start.x)
    const indicator = this.bpmnLaneDropIndicator || document.createElement('div')
    if (!this.bpmnLaneDropIndicator) {
      indicator.className = 'canvas-bpmn-lane-drop-indicator canvas-bpmn-pool-drop-indicator'
      indicator.setAttribute('role', 'status')
      this.host.appendChild(indicator)
      this.bpmnLaneDropIndicator = indicator
    }
    indicator.dataset.dropIndex = String(targetIndex)
    indicator.setAttribute('aria-label', `Drop pool at position ${targetIndex + 1}`)
    indicator.style.left = `${start.x}px`
    indicator.style.top = `${start.y}px`
    indicator.style.width = `${Math.max(1, width)}px`
    indicator.style.transform = `translateY(-50%) rotate(${angle}rad)`
  }

  private clearBpmnLaneDropTarget() {
    this.bpmnLaneDropIndicator?.remove()
    this.bpmnLaneDropIndicator = null
  }

  private onWheel = (event: WheelEvent) => {
    event.preventDefault()
    this.closeContextMenu()
    // CanvasSurface owns wheel scrolling inside the maximised timeline. Keep
    // the backing camera immutable even if a browser targets the WebGL canvas.
    if (this.maximisedTimelineViewport) return
    const camera = this.store.$camera.get()
    const wheelEvent = event as WheelEvent & { wheelDelta?: number; wheelDeltaY?: number }
    // CANVAS INPUT INVARIANT: never add timeline/table wheel ownership here.
    // Physical wheels zoom; every two-finger trackpad gesture pans.
    if (!this.wheelInput.shouldZoom(wheelEvent)) {
      this.panCanvasByWheel(event.deltaX, event.deltaY)
      return
    }
    const bounds = this.app.canvas.getBoundingClientRect()
    const x = event.clientX - bounds.left
    const y = event.clientY - bounds.top
    const delta = normalizedWheelZoom(wheelEvent)
    const factor = Math.exp(-delta * .13)
    const before = createCameraProjector(camera, this.app.screen).unproject(x, y)
    const dolly = cameraZoomAtViewportCenter(camera, camera.zoom * factor)
    const candidate = { ...camera, ...dolly }
    const after = createCameraProjector(candidate, this.app.screen).unproject(x, y)
    this.store.actions.updateCamera({
      ...dolly,
      ...(before && after ? {
        focusX: camera.focusX + before.x - after.x,
        focusY: camera.focusY + before.y - after.y,
      } : {}),
    }, true)
    this.scheduleCameraCommit()
  }

  panCanvasByWheel(deltaX: number, deltaY: number): boolean {
    if (this.maximisedTimelineViewport) return false
    if (!deltaX && !deltaY) return false
    const camera = this.store.$camera.get()
    if (!cameraProjectionIsAffine(camera)) {
      const centre = { x: this.app.screen.width / 2, y: this.app.screen.height / 2 }
      this.store.actions.updateCamera(cameraWithGroundPan(camera, this.app.screen, centre, {
        x: centre.x - deltaX,
        y: centre.y - deltaY,
      }))
    } else {
      this.store.actions.updateCamera({ panX: camera.panX - deltaX, panY: camera.panY - deltaY })
    }
    this.scheduleCameraCommit()
    return true
  }

  handleOverlayWheel(event: WheelEvent): boolean {
    if (!shouldRouteOverlayWheelToCanvas(event as WheelEvent & { wheelDelta?: number; wheelDeltaY?: number })) return false
    this.onWheel(event)
    return true
  }

  private onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Escape') this.bpmnElementTooltip.clear()
    if (event.altKey && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
      const selection = this.store.$selection.get()
      const [selectedId] = selection.nodes
      const badge = selection.nodes.size === 1 ? this.foldPresentation.badges.get(selectedId) : undefined
      if (badge) {
        event.preventDefault()
        if (badge.folded === (event.key === 'ArrowDown')) this.store.actions.toggleTreeFold(selectedId)
        return
      }
    }
    if (event.key === 'Tab' && !event.altKey && !event.ctrlKey && !event.metaKey && !this.readOnly) {
      const selection = this.store.$selection.get()
      const [selectedId] = selection.nodes
      const selected = selection.nodes.size === 1 && !selection.edges.size ? this.store.doc.board.nodes[selectedId] : undefined
      if (selected && canGrowTree(selected) && !this.modelObjectIsReadOnly(selected.model_object_id)) {
        event.preventDefault()
        if (event.shiftKey) this.store.actions.addTreeSibling(selected.id)
        else this.store.actions.addTreeChild(selected.id)
        return
      }
    }
    if (event.key === 'Escape' && this.inkGesture) {
      event.preventDefault()
      this.cancelInk()
    } else if (event.key === 'Escape' && this.pinnedBpmnLaneTooltipId) {
      event.preventDefault()
      this.pinnedBpmnLaneTooltipId = null
      this.bpmnLaneTooltip.clear()
    } else if (event.key === 'Escape' && this.dbmlLayoutPreview) {
      event.preventDefault()
      this.clearDbmlLayoutPreview()
    } else if (event.key === 'Escape' && this.dbmlFocus) {
      event.preventDefault()
      this.clearDbmlRelationshipFocus()
    } else if (event.key === 'Escape' && this.drag) {
      event.preventDefault()
      this.cancelDragForPinch()
    } else if ((event.key === 'Delete' || event.key === 'Backspace') && !this.readOnly && !this.selectionContainsReadOnlyContent()) {
      event.preventDefault()
      const timelineTaskIds = [...this.store.$timelineTaskSelections.get()]
      const timelineTask = timelineTaskIds.length ? this.snapshot.timelineTasks.find((item) => item.id === timelineTaskIds[0]) : undefined
      if (timelineTask) this.onDeleteTimelineTask?.(timelineTask.timeline_id, timelineTaskIds)
      else {
        const selection = this.store.$selection.get()
        const selectedNodes = [...selection.nodes].map((id) => this.store.doc.board.nodes[id]).filter(Boolean)
        const selectedEdges = [...selection.edges].map((id) => this.store.doc.board.edges[id]).filter(Boolean)
        const includesDatabase = selectedNodes.some((node) => node.node_type === 'dbmlDatabase')
        const protectedTable = selectedNodes.find((node) => ['dbmlTable', 'dbmlTableGroup'].includes(node.node_type))
        const protectedRelationship = selectedEdges.find((edge) => edge.style.dbmlRelationship === true)
        if (!includesDatabase && (protectedTable || protectedRelationship)) {
          const database = protectedTable
            ? dbmlDatabaseForNode(this.store.doc.board, protectedTable)
            : this.store.doc.board.nodes[String(protectedRelationship?.style.dbmlDatabaseId || '')]
          if (database) this.onOpenDbml?.(database.id)
          return
        }
        this.deleteSelectedObjects()
      }
    } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'c') {
      event.preventDefault()
      void this.copySelection()
    } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'v' && !this.readOnly) {
      event.preventDefault()
      const screen = this.lastPointerScreen || new Point(this.app.screen.width / 2, this.app.screen.height / 2)
      const world = this.lastPointerWorld || this.screenToWorld(screen, this.layerHeight(this.store.$activeLayer.get()))
      void this.requestPaste({ x: world.x, y: world.y }, { x: screen.x, y: screen.y })
    } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'a') {
      event.preventDefault()
      const selection = selectableObjectsOnLayer(this.store.doc.board, this.store.$activeLayer.get())
      const visibleNodes = new Set([...selection.nodes].filter((nodeId) => !this.collapsedDbmlGroupForNode(this.store.doc.board.nodes[nodeId])))
      const visibleEdges = new Set([...selection.edges].filter((edgeId) => !this.edgeHiddenByDbmlPresentation(this.store.doc.board.edges[edgeId])))
      this.store.actions.setTimelineTaskSelection([])
      this.store.actions.setTool('select')
      this.store.actions.setSelection(visibleNodes, visibleEdges)
    } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z' && !this.readOnly) {
      event.preventDefault()
      event.shiftKey ? this.onRedo?.() : this.onUndo?.()
    } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'y' && !this.readOnly) {
      event.preventDefault()
      this.onRedo?.()
    } else if ((event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === 'g' && !this.readOnly && !this.selectionContainsReadOnlyContent()) {
      event.preventDefault()
      this.store.actions.ungroupSelection()
    } else if ((event.ctrlKey || event.metaKey) && event.key === ']' && !this.readOnly && !this.selectionContainsReadOnlyContent()) {
      event.preventDefault()
      this.store.actions.moveSelectionOrder('front')
    } else if ((event.ctrlKey || event.metaKey) && event.key === '[' && !this.readOnly && !this.selectionContainsReadOnlyContent()) {
      event.preventDefault()
      this.store.actions.moveSelectionOrder('back')
    } else if (!event.ctrlKey && !event.metaKey && event.key === ']' && !this.readOnly && !this.selectionContainsReadOnlyContent()) {
      event.preventDefault()
      this.store.actions.moveSelectionOrder('forward')
    } else if (!event.ctrlKey && !event.metaKey && event.key === '[' && !this.readOnly && !this.selectionContainsReadOnlyContent()) {
      event.preventDefault()
      this.store.actions.moveSelectionOrder('backward')
    } else if (!event.ctrlKey && !event.metaKey && (event.key === 'ArrowUp' || event.key === 'PageUp')) {
      event.preventDefault()
      this.store.actions.setActiveLayer((this.store.$activeLayer.get() + 1) % canvasLayerCount(this.store.doc.board))
    } else if (!event.ctrlKey && !event.metaKey && (event.key === 'ArrowDown' || event.key === 'PageDown')) {
      event.preventDefault()
      const count = canvasLayerCount(this.store.doc.board)
      this.store.actions.setActiveLayer((this.store.$activeLayer.get() - 1 + count) % count)
    } else if (event.key.toLowerCase() === 'v') this.store.actions.setTool('select')
    else if (event.key.toLowerCase() === 'h') this.store.actions.setTool('hand')
    else if (event.key.toLowerCase() === 'r') this.store.actions.setTool('rect')
    else if (event.key.toLowerCase() === 'o') this.store.actions.setTool('circle')
    else if (event.key.toLowerCase() === 't') this.store.actions.setTool('text')
    else if (event.key.toLowerCase() === 'l') this.store.actions.setTool('line')
    else if (event.key.toLowerCase() === 'a') this.store.actions.setTool('arrow')
    else if (event.key.toLowerCase() === 'p' && !this.readOnly) this.store.actions.setTool('pencil')
  }

  private onDoubleClick = (event: MouseEvent) => {
    if (event.button !== 0) return
    this.cancelPendingFoldToggle()
    const bounds = this.app.canvas.getBoundingClientRect()
    const point = new Point(event.clientX - bounds.left, event.clientY - bounds.top)
    const poolRegion = bpmnLaneHeaderAt(this.bpmnStickyPoolHeaderBounds.values(), point)
    const poolNode = poolRegion ? this.store.doc.board.nodes[poolRegion.id] : undefined
    if (poolNode && !this.readOnly && !poolNode.locked && !this.modelObjectIsReadOnly(poolNode.model_object_id)) {
      event.preventDefault()
      this.store.actions.setSelection([poolNode.id])
      this.editNode(poolNode, 'pool')
      return
    }
    const titleNodeId = [...this.bpmnContainerTitleBounds.entries()].find(([, title]) => (
      point.x >= title.left && point.x <= title.right && point.y >= title.top && point.y <= title.bottom
    ))?.[0]
    const titleNode = titleNodeId ? this.store.doc.board.nodes[titleNodeId] : undefined
    if (titleNode) {
      event.preventDefault()
      this.store.actions.setSelection([titleNode.id])
      this.editNode(titleNode, 'process')
      return
    }
    const world = this.screenToWorld(point, this.layerHeight(this.store.$activeLayer.get()))
    const target = objectForDoubleClick(
      this.store.doc.board,
      this.hitNodes(world.x, world.y),
      this.hitEdges(world.x, world.y),
      this.objectHitPaintOrder,
    )
    if (target?.kind === 'node') {
      const node = target.value
      if (this.store.$tool.get() === 'hand') {
        event.preventDefault()
        this.store.actions.setSelection([node.id])
        return
      }
      if (isDbmlNode(node)) {
        const database = dbmlDatabaseForNode(this.store.doc.board, node)
        if (database) {
          event.preventDefault()
          this.store.actions.setSelection([node.id])
          this.onOpenDbml?.(database.id, node.id, 'source')
        }
        return
      }
      if (!this.readOnly && !this.modelObjectIsReadOnly(node.model_object_id) && !node.locked && node.node_type !== 'timeline') {
        event.preventDefault()
        this.store.actions.setSelection([node.id])
        this.editNode(node)
      }
      return
    }
    if (target?.kind !== 'edge' || this.readOnly) return
    const edge = target.value
    event.preventDefault()
    this.store.actions.setSelection([], [edge.id])
    this.editEdgeLabel(edge)
  }

  private editNode(node: CanvasNode, target: BpmnEditTarget = node.node_type === 'bpmnContainer' ? 'process' : node.node_type === 'bpmnPool' ? 'pool' : 'element') {
    if (this.readOnly || this.modelObjectIsReadOnly(node.model_object_id) || node.locked || node.node_type === 'timeline' || isDbmlNode(node)) return
    if (isBpmnNode(node)) {
      if (bpmnProcessForNode(this.store.doc.board, node)?.locked) return
      this.host.querySelector('.canvas-inline-editor')?.remove()
      this.onEditBpmnElement?.(node.id, target)
      return
    }
    const modelObjectId = editableItemModelObjectId(node)
    if (modelObjectId) {
      this.host.querySelector('.canvas-inline-editor')?.remove()
      this.onEditItem?.(modelObjectId, node.id)
      return
    }
    this.editNodeLabel(node)
  }

  private editNodeLabel(node: CanvasNode) {
    this.host.querySelector('.canvas-inline-editor')?.remove()
    if (node.node_type !== 'code' && nodeSupportsSubtitle(node)) {
      this.editCardLabel(node)
      return
    }
    const position = this.screenFromWorld(node.x, node.y, this.nodeHeight(node))
    const editor = document.createElement('textarea')
    editor.className = 'canvas-inline-editor'
    editor.setAttribute('aria-label', 'Node label')
    if (node.node_type !== 'code') editor.title = 'Enter to save · Ctrl+Enter for a new line'
    editor.value = node.node_type === 'code' ? String(node.payload.code || '') : node.label.text || ''
    editor.style.left = `${position.x}px`
    editor.style.top = `${position.y}px`
    editor.style.width = `${Math.max(90, node.width * this.store.$camera.get().zoom)}px`
    editor.style.minHeight = `${Math.max(34, node.height * this.store.$camera.get().zoom)}px`
    let finished = false
    const finish = (commit: boolean) => {
      if (finished) return
      finished = true
      if (commit && editor.value !== (node.node_type === 'code' ? node.payload.code : node.label.text)) {
        if (node.node_type === 'code') this.store.actions.updateNode(node.id, { payload: { ...node.payload, code: editor.value } })
        else if (isBpmnNode(node) && this.onRenameBpmnElement) this.onRenameBpmnElement(node.id, editor.value)
        else this.store.actions.updateNode(node.id, { label: { ...node.label, text: editor.value } })
      }
      editor.remove()
      this.app.canvas.focus()
    }
    editor.addEventListener('blur', () => finish(true), { once: true })
    editor.addEventListener('keydown', (rawEvent) => {
      const event = rawEvent as KeyboardEvent
      if (event.key === 'Escape') { event.preventDefault(); finish(false) }
      if (event.key === 'Enter' && node.node_type !== 'code') {
        event.preventDefault()
        if (event.ctrlKey || event.metaKey) {
          const start = editor.selectionStart ?? editor.value.length
          const end = editor.selectionEnd ?? start
          editor.setRangeText('\n', start, end, 'end')
        } else finish(true)
      }
    })
    this.host.appendChild(editor)
    editor.focus()
    editor.select()
  }

  /** Inline editor for items that carry a title and an optional subtitle. */
  private editCardLabel(node: CanvasNode) {
    const position = this.screenFromWorld(node.x, node.y, this.nodeHeight(node))
    const zoom = this.store.$camera.get().zoom
    const editor = document.createElement('div')
    editor.className = 'canvas-inline-editor canvas-inline-editor--card'
    editor.setAttribute('role', 'group')
    editor.setAttribute('aria-label', 'Edit title and subtitle')
    editor.style.left = `${position.x}px`
    editor.style.top = `${position.y}px`
    editor.style.width = `${Math.max(220, node.width * zoom)}px`
    const title = document.createElement('textarea')
    title.className = 'canvas-inline-editor__title'
    title.setAttribute('aria-label', 'Title')
    title.placeholder = 'Title'
    title.rows = 2
    title.value = node.label.text || ''
    const subtitle = document.createElement('textarea')
    subtitle.className = 'canvas-inline-editor__subtitle'
    subtitle.setAttribute('aria-label', 'Subtitle')
    subtitle.placeholder = 'Add a short description…'
    subtitle.rows = 3
    subtitle.value = typeof node.label.subtitle === 'string' ? node.label.subtitle : ''
    const hint = document.createElement('small')
    hint.textContent = 'Enter to save · Tab for the next field · Esc to cancel'
    editor.append(title, subtitle, hint)
    let finished = false
    const finish = (commit: boolean) => {
      if (finished) return
      finished = true
      const nextTitle = title.value
      const nextSubtitle = subtitle.value.trim()
      const currentSubtitle = typeof node.label.subtitle === 'string' ? node.label.subtitle : ''
      if (commit && (nextTitle !== (node.label.text || '') || nextSubtitle !== currentSubtitle)) {
        const label: CanvasNode['label'] = { ...node.label, text: nextTitle }
        if (nextSubtitle) label.subtitle = nextSubtitle
        else delete label.subtitle
        this.store.actions.updateNode(node.id, { label })
      }
      editor.remove()
      this.app.canvas.focus()
    }
    editor.addEventListener('focusout', (event) => {
      const next = (event as FocusEvent).relatedTarget as Node | null
      if (next && editor.contains(next)) return
      finish(true)
    })
    editor.addEventListener('keydown', (rawEvent) => {
      const event = rawEvent as KeyboardEvent
      event.stopPropagation()
      if (event.key === 'Escape') { event.preventDefault(); finish(false); return }
      if (event.key === 'Enter') {
        event.preventDefault()
        const field = event.target as HTMLTextAreaElement
        if (event.ctrlKey || event.metaKey) {
          const start = field.selectionStart ?? field.value.length
          const end = field.selectionEnd ?? start
          field.setRangeText('\n', start, end, 'end')
        } else finish(true)
      }
    })
    this.host.appendChild(editor)
    title.focus()
    title.select()
  }

  private editEdgeLabel(edge: CanvasEdge) {
    this.host.querySelector('.canvas-inline-editor')?.remove()
    // Open the editor over the label where it is drawn, or mid-route for a new label.
    const placed = this.liveEdgeDisplays.get(edge.id)?.labelPlacement
    const points = edgePathPoints(edge, this.endpoint(edge, true), this.endpoint(edge, false))
    const midpoint = sampleEdgePath(points, edgePathLength(points) / 2)
    const position = placed || this.screenFromWorld(midpoint.x, midpoint.y, (this.endpointHeight(edge, true) + this.endpointHeight(edge, false)) / 2)
    const editor = document.createElement('input')
    editor.className = 'canvas-inline-editor canvas-inline-editor--edge'
    editor.setAttribute('aria-label', 'Edge label')
    editor.setAttribute('placeholder', 'Add label')
    editor.value = edge.label
    editor.style.left = `${position.x - 90}px`
    editor.style.top = `${position.y - 18}px`
    editor.style.width = '180px'
    editor.style.minHeight = '36px'
    let finished = false
    const finish = (commit: boolean) => {
      if (finished) return
      finished = true
      if (commit && editor.value.trim() !== edge.label) this.store.actions.updateEdge(edge.id, { label: editor.value.trim() })
      editor.remove()
      this.app.canvas.focus()
    }
    editor.addEventListener('blur', () => finish(true), { once: true })
    editor.addEventListener('keydown', (event) => {
      event.stopPropagation()
      if (event.key === 'Escape') { event.preventDefault(); finish(false) }
      if (event.key === 'Enter') { event.preventDefault(); finish(true) }
    })
    this.host.appendChild(editor)
    editor.focus()
    editor.select()
  }

  private edgeRouteInsertionAt(edge: CanvasEdge, pointerScreen: EdgePoint) {
    const route = edgePathPoints(edge, this.endpoint(edge, true), this.endpoint(edge, false))
    if (route.length < 2) return null
    const fromHeight = this.endpointHeight(edge, true)
    const toHeight = this.endpointHeight(edge, false)
    const projector = this.projector()
    const samples = route.map((point, index) => {
      const progress = index / (route.length - 1)
      const projected = projector.project(point.x, point.y, fromHeight + (toHeight - fromHeight) * progress)
      return { point, projected, routePosition: index }
    })
    let closest: { point: EdgePoint; routePosition: number; distance: number } | null = null
    for (let index = 1; index < samples.length; index++) {
      const start = samples[index - 1]
      const finish = samples[index]
      if (!start.projected.visible || !finish.projected.visible) continue
      const dx = finish.projected.x - start.projected.x
      const dy = finish.projected.y - start.projected.y
      const lengthSquared = dx * dx + dy * dy
      const progress = lengthSquared
        ? Math.max(0, Math.min(1, ((pointerScreen.x - start.projected.x) * dx + (pointerScreen.y - start.projected.y) * dy) / lengthSquared))
        : 0
      const projectedX = start.projected.x + dx * progress
      const projectedY = start.projected.y + dy * progress
      const distance = Math.hypot(pointerScreen.x - projectedX, pointerScreen.y - projectedY)
      if (closest && closest.distance <= distance) continue
      closest = {
        point: {
          x: start.point.x + (finish.point.x - start.point.x) * progress,
          y: start.point.y + (finish.point.y - start.point.y) * progress,
        },
        routePosition: start.routePosition + progress,
        distance,
      }
    }
    if (!closest) return null

    let searchStart = 0
    const waypointRoutePositions = edge.waypoints.map((waypoint) => {
      let bestIndex = searchStart
      let bestDistance = Number.POSITIVE_INFINITY
      for (let index = searchStart; index < route.length; index++) {
        const distance = Math.hypot(route[index].x - waypoint.x, route[index].y - waypoint.y)
        if (distance >= bestDistance) continue
        bestDistance = distance
        bestIndex = index
      }
      searchStart = bestIndex
      return bestIndex
    })
    const waypointIndex = waypointRoutePositions.filter((position) => position <= closest!.routePosition).length
    return { point: closest.point, waypointIndex }
  }

  private nearbyEdgeWaypointIndex(edge: CanvasEdge, pointerScreen: EdgePoint, radiusPx = CONNECTOR_SNAP_RADIUS_PX) {
    let nearestIndex: number | null = null
    let nearestDistance = Math.max(0, radiusPx)
    edge.waypoints.forEach((point, index) => {
      const projected = this.screenFromWorld(point.x, point.y, this.edgeWaypointHeight(edge, index))
      const distance = Math.hypot(projected.x - pointerScreen.x, projected.y - pointerScreen.y)
      if (distance > nearestDistance) return
      nearestDistance = distance
      nearestIndex = index
    })
    return nearestIndex
  }

  private edgeAtWaypointHandle(pointerScreen: EdgePoint) {
    return Object.values(this.store.doc.board.edges).reverse().find((edge) => (
      this.edgeIsInteractive(edge)
      && !isCanvasEdgeHidden(this.store.doc.board, edge)
      && !this.edgeHiddenByDbmlPresentation(edge)
      && this.nearbyEdgeWaypointIndex(edge, pointerScreen) != null
    ))
  }

  private canvasAIIcon() {
    const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
    icon.setAttribute('viewBox', COSTRUCT_MARK_VIEW_BOX)
    icon.setAttribute('aria-hidden', 'true')
    icon.classList.add('costruct-mark')
    const c = document.createElementNS('http://www.w3.org/2000/svg', 'path')
    c.setAttribute('d', COSTRUCT_MARK_C_PATH)
    c.setAttribute('fill', COSTRUCT_MARK_BONE)
    const o = document.createElementNS('http://www.w3.org/2000/svg', 'path')
    o.setAttribute('d', COSTRUCT_MARK_O_PATH)
    o.setAttribute('fill', COSTRUCT_MARK_BONE)
    o.setAttribute('fill-rule', 'evenodd')
    o.setAttribute('clip-rule', 'evenodd')
    const colon = document.createElementNS('http://www.w3.org/2000/svg', 'path')
    colon.setAttribute('d', COSTRUCT_MARK_COLON_PATH)
    colon.setAttribute('fill', COSTRUCT_MARK_COBALT)
    icon.append(c, o, colon)
    return icon
  }

  private openCanvasAIPrompt(
    point: { x: number; y: number; layerIndex: number },
    screen: { x: number; y: number },
  ) {
    if (!this.onAskOrAddWithAI) return
    const selection = this.store.$selection.get()
    const nodeIds = [...selection.nodes].slice(0, 30)
    const edgeIds = [...selection.edges].slice(0, 30)
    const prompt = document.createElement('div')
    prompt.className = 'canvas-ai-prompt'
    prompt.setAttribute('role', 'dialog')
    prompt.setAttribute('aria-label', 'Ask or add with AI')

    const header = document.createElement('header')
    const heading = document.createElement('strong')
    heading.textContent = 'Ask or add with AI'
    header.append(this.canvasAIIcon(), heading)

    const form = document.createElement('form')
    const textarea = document.createElement('textarea')
    textarea.rows = 3
    textarea.placeholder = nodeIds.length || edgeIds.length ? 'What should AI do with this selection?' : 'What should AI do here?'
    textarea.setAttribute('aria-label', 'Tell AI what to do')
    const actions = document.createElement('footer')
    const cancel = document.createElement('button')
    cancel.type = 'button'
    cancel.textContent = 'Cancel'
    const send = document.createElement('button')
    send.type = 'submit'
    send.className = 'primary'
    send.textContent = 'Send to AI'
    send.disabled = true
    actions.append(cancel, send)
    form.append(textarea, actions)
    prompt.append(header, form)

    textarea.addEventListener('input', () => { send.disabled = !textarea.value.trim() })
    textarea.addEventListener('keydown', (keyEvent) => {
      keyEvent.stopPropagation()
      if ((keyEvent.ctrlKey || keyEvent.metaKey) && keyEvent.key === 'Enter' && textarea.value.trim()) form.requestSubmit()
    })
    cancel.onclick = () => this.closeContextMenu()
    form.onsubmit = (submitEvent) => {
      submitEvent.preventDefault()
      const value = textarea.value.trim()
      if (!value) return
      this.closeContextMenu()
      this.onAskOrAddWithAI?.({
        prompt: value,
        nodeIds,
        edgeIds,
        canvasPosition: { x: point.x, y: point.y, layerIndex: point.layerIndex },
      })
    }

    this.host.appendChild(prompt)
    this.openContextMenuElement(prompt, screen)
    window.setTimeout(() => textarea.focus(), 0)
  }

  private deleteSelectedObjects() {
    const selection = this.store.$selection.get()
    if (selection.nodes.size === 1 && !selection.edges.size) {
      const nodeId = [...selection.nodes][0]
      if (this.store.doc.board.nodes[nodeId]?.node_type === 'bpmnPool' && this.onDeleteBpmnPool) {
        this.onDeleteBpmnPool(nodeId)
        return
      }
    }
    this.store.actions.deleteSelection()
  }

  private resetEdgeRoute(edge: CanvasEdge) {
    const style = { ...edge.style }
    delete style.manualRoute
    this.store.actions.updateEdge(edge.id, {
      waypoints: [], style,
      source: edge.source_node_id ? { ...edge.source, offset: .5 } : { ...edge.source },
      target: edge.target_node_id ? { ...edge.target, offset: .5 } : { ...edge.target },
    })
  }

  private autoRouteEdge(edge: CanvasEdge) {
    const board = this.store.doc.board
    const excluded = new Set<string>()
    for (const endpoint of [edge.source_node_id, edge.target_node_id]) {
      let id = endpoint
      while (id && !excluded.has(id)) {
        excluded.add(id)
        id = board.nodes[id]?.parent_node_id || null
      }
    }
    const obstacles = Object.values(board.nodes).filter(node => !excluded.has(node.id) && !node.hidden
      && !isCanvasLayerHidden(board, node.layer_index) && node.layer_index === canvasEdgeLayer(board, edge))
      .map(node => ({ x: node.x, y: node.y, ...nodeVisualSize(node, this.snapshot) }))
    const waypoints = collisionAwareOrthogonalWaypoints(edge, this.endpoint(edge, true), this.endpoint(edge, false), obstacles)
    this.store.actions.updateEdge(edge.id, { routing: 'smoothstep', waypoints, style: { ...edge.style, manualRoute: true } })
  }

  private onContextMenu = (event: MouseEvent) => {
    event.preventDefault()
    this.closeContextMenu()
    this.host.querySelector('.canvas-inline-editor')?.remove()
    const bounds = this.app.canvas.getBoundingClientRect()
    const global = new Point(event.clientX - bounds.left, event.clientY - bounds.top)
    const world = this.screenToWorld(global, this.layerHeight(this.store.$activeLayer.get()))
    this.lastPointerWorld = world.clone()
    this.lastPointerScreen = global.clone()
    const timelineHit = this.hitTimelineSchedule(world)
    const laneHit = timelineHit ? null : this.hitTimelineLaneLabel(world)
    const stickyPool = bpmnLaneHeaderAt(this.bpmnStickyPoolHeaderBounds.values(), global)
    const stickyLane = stickyPool ? null : bpmnLaneHeaderAt(this.bpmnStickyLaneHeaderBounds.values(), global)
    const stickyHeader = stickyPool || stickyLane
    const selection = this.store.$selection.get()
    const selectedEdgeHit = timelineHit || laneHit || stickyHeader
      ? undefined
      : this.hitEdgeAtScreen(global, EDGE_HIT_STROKE_WIDTH_PX / 2, selection.edges)
    const nodeHit = stickyHeader ? this.store.doc.board.nodes[stickyHeader.id] : timelineHit ? undefined : laneHit ? this.store.doc.board.nodes[laneHit.nodeId] : this.connectorNodeAtScreen(global)?.displayNode
    const edgeHit = timelineHit || laneHit || stickyHeader ? undefined : selectedEdgeHit || this.edgeAtWaypointHandle(global) || this.hitEdgeAtScreen(global)
    const contextTarget = objectForContextMenu(nodeHit, edgeHit, selection)
    const node = contextTarget?.kind === 'node' ? contextTarget.value : undefined
    const edge = contextTarget?.kind === 'edge' ? contextTarget.value : undefined
    const aiWorld = node
      ? this.screenToWorld(global, this.layerHeight(node.layer_index))
      : edge
        ? this.screenToWorld(global, this.layerHeight(canvasEdgeLayer(this.store.doc.board, edge)))
        : world
    const aiLayerIndex = node?.layer_index ?? (edge ? canvasEdgeLayer(this.store.doc.board, edge) : this.store.$activeLayer.get())
    const timelineNodeId = node?.node_type === 'timeline' ? String(node.payload.timelineId || '') : ''
    const selectedTimelineTaskId = this.store.$timelineTaskSelection.get()
    const preserveTimelineSelection = Boolean(timelineNodeId && selectedTimelineTaskId && this.snapshot.timelineTasks.some((item) => item.id === selectedTimelineTaskId && item.timeline_id === timelineNodeId))
    if (timelineHit) {
      this.store.actions.clearSelection()
      this.store.actions.setTimelineTaskSelection([timelineHit.item.id], timelineHit.item.id, timelineHit.nodeId)
      this.app.canvas.focus()
    } else {
      if (!preserveTimelineSelection) this.store.actions.setTimelineTaskSelection([])
      if (node && !this.store.$selection.get().nodes.has(node.id)) this.store.actions.setSelection([node.id])
      else if (edge && !this.store.$selection.get().edges.has(edge.id)) this.store.actions.setSelection([], [edge.id])
      else if (!node && !edge) this.store.actions.clearSelection()
    }
    const menu = document.createElement('div')
    menu.className = 'canvas-context-menu'
    menu.setAttribute('role', 'menu')
    const appendButton = (label: string, action: () => void, options: { active?: boolean; danger?: boolean; disabled?: boolean; description?: string; testId?: string; icon?: 'ai' } = {}) => {
      const button = document.createElement('button')
      button.type = 'button'
      button.setAttribute('role', 'menuitem')
      if (options.icon === 'ai') {
        button.classList.add('canvas-context-menu__ai-action')
        const text = document.createElement('span')
        text.textContent = label
        button.append(this.canvasAIIcon(), text)
      } else button.textContent = label
      if (options.testId) button.dataset.testid = options.testId
      if (options.description) button.dataset.tooltip = options.description
      if (options.active) button.classList.add('active')
      if (options.danger) button.classList.add('danger')
      if (options.disabled) button.disabled = true
      if (options.active !== undefined) button.setAttribute('aria-pressed', String(options.active))
      button.onclick = () => { this.closeContextMenu(); action() }
      menu.appendChild(button)
    }
    type ContextSubmenuItem = { label: string; action: () => void; active?: boolean; disabled?: boolean; description?: string; danger?: boolean }
      | { label: string; actions: ContextSubmenuItem[]; description?: string }
      | { separator: true }
    const createSubmenu = (label: string, actions: ContextSubmenuItem[], description?: string): HTMLElement => {
      const submenu = document.createElement('div')
      submenu.className = 'canvas-context-menu__submenu'
      const trigger = document.createElement('button')
      trigger.type = 'button'
      trigger.className = 'canvas-context-menu__submenu-trigger'
      trigger.setAttribute('aria-haspopup', 'menu')
      trigger.setAttribute('aria-expanded', 'false')
      if (description) trigger.dataset.tooltip = description
      const triggerLabel = document.createElement('span')
      triggerLabel.textContent = label
      const indicator = document.createElement('span')
      indicator.className = 'canvas-context-menu__submenu-indicator'
      indicator.textContent = '›'
      indicator.setAttribute('aria-hidden', 'true')
      trigger.append(triggerLabel, indicator)
      const panel = document.createElement('div')
      panel.className = 'canvas-context-menu__submenu-panel'
      panel.setAttribute('role', 'menu')
      panel.setAttribute('aria-label', label)
      panel.hidden = true
      for (const item of actions) {
        if ('separator' in item) {
          const divider = document.createElement('div')
          divider.className = 'canvas-context-menu__divider'
          divider.setAttribute('role', 'separator')
          panel.appendChild(divider)
          continue
        }
        if ('actions' in item) {
          panel.appendChild(createSubmenu(item.label, item.actions, item.description))
          continue
        }
        const button = document.createElement('button')
        button.type = 'button'
        button.setAttribute('role', item.active === undefined ? 'menuitem' : 'menuitemradio')
        button.textContent = item.label
        if (item.description) button.dataset.tooltip = item.description
        if (item.disabled) button.disabled = true
        if (item.danger) button.classList.add('danger')
        if (item.active) button.classList.add('active')
        if (item.active !== undefined) button.setAttribute('aria-checked', String(item.active))
        button.onclick = () => { this.closeContextMenu(); item.action() }
        panel.appendChild(button)
      }
      const positionPanel = () => {
        const triggerRect = trigger.getBoundingClientRect()
        const panelWidth = panel.offsetWidth
        const panelHeight = panel.offsetHeight
        const gap = 5
        panel.style.left = `${triggerRect.right + gap + panelWidth <= window.innerWidth - gap ? triggerRect.right + gap : Math.max(gap, triggerRect.left - panelWidth - gap)}px`
        panel.style.top = `${Math.max(gap, Math.min(triggerRect.top, window.innerHeight - panelHeight - gap))}px`
      }
      const setPanelOpen = (open: boolean) => {
        panel.hidden = !open
        trigger.setAttribute('aria-expanded', String(!panel.hidden))
        indicator.textContent = panel.hidden ? '›' : '⌄'
        if (open) window.requestAnimationFrame(positionPanel)
      }
      const closeGrace = createContextSubmenuCloseGrace(() => setPanelOpen(false))
      trigger.onclick = () => {
        closeGrace.cancel()
        setPanelOpen(panel.hidden)
        window.requestAnimationFrame(() => this.positionContextMenu())
      }
      submenu.addEventListener('pointerenter', (event) => {
        if (event.pointerType !== 'mouse') return
        closeGrace.cancel()
        setPanelOpen(true)
      })
      submenu.addEventListener('pointerleave', (event) => {
        if (event.pointerType !== 'mouse') return
        if (!submenu.contains(event.relatedTarget as Node) && !panel.contains(event.relatedTarget as Node)) closeGrace.schedule()
      })
      panel.addEventListener('pointerenter', (event) => {
        if (event.pointerType === 'mouse') closeGrace.cancel()
      })
      panel.addEventListener('pointerleave', (event) => {
        if (event.pointerType !== 'mouse') return
        if (!submenu.contains(event.relatedTarget as Node) && !panel.contains(event.relatedTarget as Node)) closeGrace.schedule()
      })
      submenu.append(trigger, panel)
      return submenu
    }
    const appendSubmenu = (label: string, actions: ContextSubmenuItem[], description?: string) => menu.appendChild(createSubmenu(label, actions, description))
    const appendLabel = (label: string) => {
      const value = document.createElement('div')
      value.className = 'canvas-context-menu__label'
      value.textContent = label
      menu.appendChild(value)
    }
    const appendDivider = () => {
      const divider = document.createElement('div')
      divider.className = 'canvas-context-menu__divider'
      menu.appendChild(divider)
    }
    const protectedModelObjectId = node?.model_object_id || edge?.model_object_id
    const selectionReadOnly = this.readOnly || this.modelObjectIsReadOnly(protectedModelObjectId) || this.selectionContainsReadOnlyContent()
    const dbmlFocusPivotTarget = node?.node_type === 'dbmlTable' && canPivotDbmlRelationshipFocus(this.dbmlFocus, node.id) ? node : null
    const poolLanes = selectedPoolLanes(this.store.doc.board, this.store.$selection.get().nodes, this.store.$selection.get().edges)
    if (!selectionReadOnly && poolLanes.length) appendButton('Move selected lanes into new pool…', () => this.onCreateBpmnPoolFromLanes?.(poolLanes.map(l => l.id)))
    if (selectionReadOnly) {
      appendLabel('View only')
      if (dbmlFocusPivotTarget) appendButton('Focus relationships from this table', () => this.focusDbmlRelationships(dbmlFocusPivotTarget.id), {
        description: 'Make this table the centre and reveal its directly related tables',
      })
      if (node && isClipboardNodeCopyable(node)) appendButton('Copy', () => { void this.copySelection() })
      if (node?.payload.boardReference === true && this.onOpenBoardReference) {
        appendButton('Open linked board', () => this.onOpenBoardReference?.(String(node.payload.targetBoardId || '')))
      }
      if (node && this.onViewRelationships && isSemanticCanvasItem(node)) {
        appendButton('Explore relationships…', () => this.onViewRelationships?.(node.id))
      }
      if (timelineHit) {
        const task = this.snapshot.tasks.find((candidate) => candidate.id === timelineHit.item.task_id)
        if (task && this.onOpenTimelineTaskNotes) appendButton('View notes', () => {
          this.onOpenTimelineTaskNotes?.(timelineHit.item.task_id, task.status === 'blocked' ? 'blocked-notes' : 'notes')
        })
      }
      this.host.appendChild(menu)
      this.openContextMenuElement(menu, { x: event.clientX - bounds.left, y: event.clientY - bounds.top })
      return
    }
    if (laneHit) {
      appendLabel(laneHit.lane.label)
      appendButton('Edit lane label', () => this.onEditTimelineLaneLabel?.(laneHit.lane.id))
      const laneCount = this.snapshot.lanes.filter((candidate) => candidate.timeline_id === laneHit.lane.timeline_id).length
      appendButton('Remove lane', () => this.onRemoveTimelineLane?.(laneHit.lane.id), { danger: true, disabled: laneCount <= 1 })
      this.host.appendChild(menu)
      this.openContextMenuElement(menu, { x: event.clientX - bounds.left, y: event.clientY - bounds.top })
      return
    }
    if (!timelineHit && this.onAskOrAddWithAI) {
      appendButton('Ask or add with AI', () => this.openCanvasAIPrompt(
        { x: aiWorld.x, y: aiWorld.y, layerIndex: aiLayerIndex },
        { x: global.x, y: global.y },
      ), { icon: 'ai', testId: 'canvas-context-menu-ai' })
      appendDivider()
    }
    const timelineNode = timelineHit ? this.store.doc.board.nodes[timelineHit.nodeId] : undefined
    const canRevealTimelineTask = Boolean(timelineNode && timelineVisualGeometry(timelineNode, this.snapshot)?.mode !== 'timeline')
    if (timelineHit && !canRevealTimelineTask && !this.onScheduleMove && !this.onOpenTimelineTaskNotes && !this.onCreateTimelineTask && !this.onTimelineTaskAppearanceChange) return
    if (timelineHit) {
      const task = this.snapshot.tasks.find((candidate) => candidate.id === timelineHit.item.task_id)
      appendLabel(task?.title || 'Activity')
      if (this.onCreateTimelineTask) {
        appendSubmenu('Add task', [
          { label: 'Add new task above', action: () => this.onCreateTimelineTask?.({ timelineId: timelineHit.item.timeline_id, timelineNodeId: timelineHit.nodeId, anchorTimelineTaskId: timelineHit.item.id, position: 'before', origin: 'canvas' }) },
          { label: 'Add new task below', action: () => this.onCreateTimelineTask?.({ timelineId: timelineHit.item.timeline_id, timelineNodeId: timelineHit.nodeId, anchorTimelineTaskId: timelineHit.item.id, position: 'after', origin: 'canvas' }) },
        ])
        appendDivider()
      }
      const dependencyVisibility = this.store.$dependencyVisibility.get()
      const activityDependenciesVisible = dependencyVisibility?.kind === 'activity'
        && dependencyVisibility.timelineNodeId === timelineHit.nodeId
        && dependencyVisibility.timelineTaskId === timelineHit.item.id
      appendButton(`${activityDependenciesVisible ? 'Hide' : 'Show'} dependencies for ${task?.title || 'activity'}`, () => {
        this.store.actions.setDependencyVisibility(activityDependenciesVisible ? null : {
          kind: 'activity', timelineNodeId: timelineHit.nodeId, timelineId: timelineHit.item.timeline_id, timelineTaskId: timelineHit.item.id,
        })
      }, { active: activityDependenciesVisible, testId: 'timeline-context-dependencies' })
      if (canRevealTimelineTask) appendButton('Reveal in table', () => {
        if (this.onRevealTimelineTaskInTable) this.onRevealTimelineTaskInTable(timelineHit.nodeId, timelineHit.item.id)
        else this.store.actions.setTimelineTaskSelection([timelineHit.item.id], timelineHit.item.id, timelineHit.nodeId)
      }, { testId: 'timeline-context-reveal-table' })
      if (task && this.onOpenTimelineTaskNotes) appendButton('View notes', () => {
        this.onOpenTimelineTaskNotes?.(timelineHit.item.task_id, task.status === 'blocked' ? 'blocked-notes' : 'notes')
      }, { testId: 'timeline-context-notes' })
      if (this.onScheduleMove) {
        appendDivider()
        appendButton('Add / manage dependencies…', () => this.onManageTimelineTaskDependencies?.(timelineHit.item.id))
        appendButton('Assign project user…', () => this.onAssignTimelineTask?.(timelineHit.item.task_id))
        appendDivider()
        const types = [
          [false, 'Standard activity'],
          [true, 'Milestone'],
        ] as const
        const typeActions = types.map(([isMilestone, label]) => {
          const active = Boolean(task?.is_milestone) === isMilestone
          return { label: `${active ? '✓ ' : ''}${label}`, action: () => this.onTimelineTaskTypeChange?.(timelineHit.item.task_id, isMilestone), active }
        })
        appendSubmenu(`Type · ${task?.is_milestone ? 'Milestone' : 'Standard activity'}`, typeActions)
      }
      if (task && this.onTimelineTaskAppearanceChange) {
        const appearance = timelineTaskAppearance(task.metadata_values)
        const colourActions: ContextSubmenuItem[] = [
          {
            label: `${appearance.colour === null ? '✓ ' : ''}Automatic (status colour)`,
            action: () => this.onTimelineTaskAppearanceChange?.(task.id, withTimelineTaskAppearance(task.metadata_values, { colour: null })),
            active: appearance.colour === null,
          },
          ...TIMELINE_TASK_COLOURS.map(({ label, value }) => ({
            label: `${appearance.colour === value ? '✓ ' : ''}${label} · ${value}`,
            action: () => this.onTimelineTaskAppearanceChange?.(task.id, withTimelineTaskAppearance(task.metadata_values, { colour: value })),
            active: appearance.colour === value,
          })),
        ]
        const fontSizeActions: ContextSubmenuItem[] = TIMELINE_TASK_FONT_SIZES.map((fontSize) => ({
          label: `${appearance.fontSize === fontSize ? '✓ ' : ''}${fontSize === DEFAULT_TIMELINE_TASK_FONT_SIZE ? 'Default · ' : ''}${fontSize} px`,
          action: () => this.onTimelineTaskAppearanceChange?.(task.id, withTimelineTaskAppearance(task.metadata_values, { fontSize })),
          active: appearance.fontSize === fontSize,
        }))
        appendSubmenu('Appearance', [
          { label: `Colour · ${appearance.colour || 'Automatic'}`, actions: colourActions },
          { label: `Text size · ${appearance.fontSize} px`, actions: fontSizeActions },
        ], 'Change this activity or milestone colour and text size')
      }
      if (task && this.onScheduleMove) {
        const statuses = [
          ['not_started', 'Not started'],
          ['in_progress', 'In progress'],
          ['complete', 'Complete'],
          ['blocked', 'Blocked'],
        ] as const
        const statusActions: ContextSubmenuItem[] = statuses.map(([status, label]) => {
          const active = task?.status === status
          return {
            label: `${active ? '✓ ' : ''}${label}`,
            action: () => {
              if (status === 'blocked' && task.status !== 'blocked' && this.onOpenTimelineTaskNotes) {
                this.onOpenTimelineTaskNotes(timelineHit.item.task_id, 'block')
                return
              }
              this.onTimelineTaskStatusChange?.(timelineHit.item.task_id, status)
            },
            active,
          }
        })
        const currentStatus = statuses.find(([status]) => status === task.status)?.[1] || task.status.replaceAll('_', ' ')
        appendSubmenu(`Status · ${currentStatus}`, statusActions)
      }
      if (this.onScheduleMove) {
        appendDivider()
        appendButton('Delete activity', () => this.onDeleteTimelineTask?.(timelineHit.item.timeline_id, [timelineHit.item.id]), { danger: true })
      }
    } else {
      if (!node && !edge && peekCanvasClipboard()) {
        appendButton('Paste here', () => { void this.requestPaste({ x: world.x, y: world.y }, { x: global.x, y: global.y }) }, { testId: 'canvas-context-menu-paste' })
        appendDivider()
      }
      if (!node && !edge) {
        appendLabel('Canvas')
        appendButton('Add something', () => this.onInsertAt?.({ x: world.x, y: world.y }), { testId: 'canvas-context-menu-add-something' })
        appendButton('Add new item', () => this.onCreateItemAt?.({ x: world.x, y: world.y }), { testId: 'canvas-context-menu-add-new-item' })
      }
      if (edge) {
        const disabled = this.readOnly || edge.style.locked === true || this.modelObjectIsReadOnly(edge.model_object_id)
          || [edge.source_node_id, edge.target_node_id].some(id => {
            const endpoint = id ? this.store.doc.board.nodes[id] : undefined
            const process = endpoint && bpmnProcessForNode(this.store.doc.board, endpoint)
            return Boolean(endpoint?.locked || process?.locked || (process && this.modelObjectIsReadOnly(process.model_object_id)))
          })
        const description = disabled ? 'This connector cannot be changed.' : undefined
        appendLabel('Connector route')
        appendButton('Reset route', () => this.resetEdgeRoute(edge), { disabled, description, testId: 'canvas-context-menu-reset-route' })
        appendButton('Auto route', () => this.autoRouteEdge(edge), { disabled, description, testId: 'canvas-context-menu-auto-route' })
        if (!disabled && (edge.rewirable || this.managedConnectorEdge(edge))) {
          const nearbyWaypointIndex = this.nearbyEdgeWaypointIndex(edge, global)
          const insertion = edge.waypoints.length < MAX_MANUAL_EDGE_WAYPOINTS ? this.edgeRouteInsertionAt(edge, global) : null
          if (nearbyWaypointIndex != null) appendButton('Remove bendpoint', () => {
            const waypoints = waypointsAfterBendpointRemoval(edge, this.endpoint(edge, true), this.endpoint(edge, false), nearbyWaypointIndex)
            this.store.actions.updateEdge(edge.id, { waypoints, style: { ...edge.style, manualRoute: true } })
          })
          if (insertion) appendButton('Add bendpoint', () => {
            const waypoints = edge.waypoints.map(point => ({ ...point }))
            waypoints.splice(insertion.waypointIndex, 0, insertion.point)
            this.store.actions.updateEdge(edge.id, { waypoints, style: { ...edge.style, manualRoute: true } })
          })
        }
        appendDivider()
      }
      if (node && isBpmnNode(node)) {
        const process = bpmnProcessForNode(this.store.doc.board, node)
        if (process) {
          appendLabel('BPMN process')
          if (!this.readOnly && !node.locked && !process.locked && !this.modelObjectIsReadOnly(node.model_object_id)) {
            if (node.node_type === 'bpmnContainer') {
              appendButton('Edit process…', () => this.onEditBpmnElement?.(node.id, 'process'))
              appendButton('Edit primary pool…', () => this.onEditBpmnElement?.(node.id, 'pool'))
            } else {
              appendButton(node.node_type === 'bpmnPool' ? 'Edit pool…' : 'Edit BPMN element…', () => this.onEditBpmnElement?.(node.id, node.node_type === 'bpmnPool' ? 'pool' : 'element'))
            }
          }
          appendButton('Add content…', () => this.onAddBpmnContent?.(node.id))
        }
        if (['bpmnContainer', 'bpmnPool', 'bpmnLane'].includes(node.node_type)) {
          appendButton('Add lane…', () => this.onAddBpmnLane?.(node.id))
        }
        if (process) {
          appendButton('Governance controls…', () => this.onOpenBpmnControls?.(process.id, node.id))
          appendSubmenu('BPMN tools', [
            { label: 'Auto layout', action: () => this.onAutoLayoutBpmn?.(process.id) },
            { label: 'Repair heading spacing', action: () => this.onRepairBpmnSpacing?.(process.id) },
            { label: 'Validate', action: () => this.onValidateBpmn?.(process.id) },
          ])
          appendSubmenu('Export', [
            { label: 'BPMN…', action: () => this.onExportBpmn?.(process.id) },
            { label: 'PDF…', action: () => this.onExportBpmnPdf?.(process.id) },
          ])
        }
        appendDivider()
      }
      if (node?.node_type === 'timeline') {
        const timelineId = String(node.payload.timelineId || '')
        const selectedTimelineNodes = [...this.store.$selection.get().nodes]
          .map((id) => this.store.doc.board.nodes[id])
          .filter((item): item is CanvasNode => item?.node_type === 'timeline' && Boolean(item.payload.timelineId))
        const dependencyVisibility = this.store.$dependencyVisibility.get()
        const allDependenciesVisible = dependencyVisibility?.kind === 'timeline' && dependencyVisibility.timelineNodeId === node.id
        appendLabel('Timeline')
        appendButton(selectedTimelineNodes.length >= 2 ? 'Create view…' : 'Fold in other timelines…', () => {
          this.onCreateCombinedTimelineView?.(selectedTimelineNodes.length >= 2 ? selectedTimelineNodes : [node])
        }, { description: selectedTimelineNodes.length >= 2 ? 'Create one PMO view from the selected timelines' : 'Choose other timelines to combine with this one' })
        if (this.onCreateTimelineTask) appendButton('Add new task', () => {
          const anchor = preserveTimelineSelection ? selectedTimelineTaskId || undefined : undefined
          this.onCreateTimelineTask?.({ timelineId, timelineNodeId: node.id, anchorTimelineTaskId: anchor, position: anchor ? 'after' : undefined, origin: 'canvas' })
        })
        if (this.onCreateTimelineTask) appendDivider()
        appendLabel('Timeline dependencies')
        appendButton(allDependenciesVisible ? 'Hide all dependencies' : 'Show all dependencies', () => {
          this.store.actions.setDependencyVisibility(allDependenciesVisible ? null : { kind: 'timeline', timelineNodeId: node.id, timelineId })
        }, { active: allDependenciesVisible, testId: 'timeline-context-all-dependencies' })
        appendDivider()
      }
      if (node?.node_type === 'combinedTimelineView') {
        appendLabel('PMO timeline view')
        appendButton('Manage timelines…', () => this.onManageCombinedTimelineView?.(node), {
          description: 'Add or remove source timelines without deleting the view',
        })
        appendDivider()
      }
      if (node) {
        const orgChart = orgChartContainerForNode(this.store.doc.board, node)
        if (orgChart) {
          appendLabel('Organisation chart')
          appendButton(isOrgChartRole(node) ? 'Add direct report…' : 'Add role…', () => this.onAddOrgChartRole?.(node.id))
          appendSubmenu('Organisation chart tools', [{ label: 'Auto layout chart', action: () => this.onAutoLayoutOrgChart?.(orgChart.id) }])
          appendDivider()
        }
      }
      if (node && isDbmlNode(node)) {
        const database = dbmlDatabaseForNode(this.store.doc.board, node)
        if (database) {
          appendLabel('Database design')
          if (dbmlFocusPivotTarget) appendButton('Focus relationships from this table', () => this.focusDbmlRelationships(dbmlFocusPivotTarget.id), {
            description: 'Make this table the centre and reveal its directly related tables',
          })
          appendButton(node.node_type === 'dbmlTable' ? 'Open table…' : 'Open DBML editor…', () => this.onOpenDbml?.(database.id, node.node_type === 'dbmlTable' ? node.id : undefined), {
            description: node.node_type === 'dbmlTable' ? 'Open this table in the DBML editor' : 'Open this database in the DBML editor',
          })
          const currentView = dbmlViewType(database.style.dbmlViewType)
          const relationshipsHidden = !this.store.$dbmlRelationshipsVisible.get()
          if (node.node_type === 'dbmlTable') {
            const currentLayout = dbmlDatabaseLayoutMode(database)
            const toggleRelationships = () => {
              this.dbmlNotesTooltip?.clearRelationshipFocus()
              this.store.$dbmlRelationshipsVisible.set(relationshipsHidden)
              this.store.$status.set(`${relationshipsHidden ? 'Showing' : 'Hidden'} database relationships`)
            }
            appendSubmenu('Relationships', [
              ...(dbmlFocusPivotTarget ? [] : [{ label: 'Focus relationships', description: 'Temporary canvas focus; does not move or save tables', action: () => this.focusDbmlRelationships(node.id) }]),
              { label: 'Open relationship explorer…', description: 'Open linked fields and table details in a read-only explorer', action: () => this.onIsolateDbmlTable?.(node.id) },
              { separator: true },
              { label: relationshipsHidden ? 'Show all relationship lines' : 'Hide all relationship lines', description: 'Show or hide database relationship lines in your view; saved to your account', active: !relationshipsHidden, action: toggleRelationships },
            ], 'Choose how to inspect foreign-key relationships')
            appendSubmenu('Table details', [
              { label: 'Table metadata…', description: 'Review data labels and retention category', action: () => this.onOpenDbml?.(database.id, node.id, 'metadata') },
              { label: 'Example data…', description: 'View and edit example rows for this table', action: () => this.onOpenDbml?.(database.id, node.id, 'instances') },
              { label: 'Shared structure…', description: 'Link or compare this table across database models', action: () => this.onOpenSharedStructure?.(node.id) },
            ], 'Open metadata, examples and shared structure')
            appendSubmenu('Database view', [
              { label: 'View type', description: 'Choose how every table in this database appears', actions: (['conceptual', 'logical'] as const).map((view) => ({
                label: view === 'conceptual' ? 'Conceptual data model' : 'Logical data model',
                active: currentView === view,
                action: () => {
                  if (currentView === view) return
                  this.store.actions.setDbmlViewType(database.id, view)
                  this.store.$status.set(`Showing ${view} data model`)
                },
              })) },
              { label: database.payload.dbmlShowMetadataTags !== false ? 'Hide metadata tags' : 'Show metadata tags', description: 'Changes metadata-tag visibility for every table in this database', action: () => {
                this.store.actions.updateNode(database.id, { payload: { ...database.payload, dbmlShowMetadataTags: database.payload.dbmlShowMetadataTags === false } })
              } },
              { label: 'Layout preview', description: 'Preview a whole-schema arrangement before applying it', actions: DBML_LAYOUT_MENU_MODES.map((mode) => ({
                label: mode === 'balanced' ? 'Balanced' : mode === 'wide' ? 'Wide · up to 5' : mode === 'dependency' ? 'Dependency flow' : 'Centrality · hubs first',
                active: currentLayout === mode,
                description: 'Rearranges the whole database only after you apply the preview',
                action: () => this.previewDbmlLayout(database.id, mode),
              })) },
            ], 'Change the whole database view and arrangement')
            appendSubmenu('Organize', [
              ...(node.parent_node_id && this.store.doc.board.nodes[node.parent_node_id]?.node_type === 'dbmlTableGroup' ? [{ label: 'Remove from group', description: 'Keep the table but remove it from this visual group', action: () => this.onRemoveDbmlTableFromGroup?.(node) }] : []),
              { label: 'Bring to front', description: 'Place this table above the other items on its layer', action: () => this.store.actions.moveSelectionOrder('front') },
              { label: 'Send to back', description: 'Place this table behind the other items on its layer', action: () => this.store.actions.moveSelectionOrder('back') },
              { label: node.locked ? 'Unlock table' : 'Lock table', description: node.locked ? 'Allow this table to be moved' : 'Keep this table fixed during manual and automatic layout', action: () => this.store.actions.setSelectionLocked(!node.locked) },
            ], 'Grouping, layering and lock actions')
            if (this.onViewRelationships || this.onEditContentLinks) appendSubmenu('Project links', [
              ...(this.onViewRelationships && isSemanticCanvasItem(node) ? [{ label: 'Explore project relationships…', description: 'Explore semantic project links; these are separate from database foreign keys', action: () => this.onViewRelationships?.(node.id) }] : []),
              ...(this.onEditContentLinks ? [{ label: contentLinks(node).length ? 'Manage project links…' : 'Add project link…', description: 'Link this table to another board, process, or web page', action: () => this.onEditContentLinks?.(node.id) }] : []),
            ], 'Open semantic relationships and content links')
          } else appendButton(relationshipsHidden ? 'Show relationships' : 'Hide relationships', () => {
            this.dbmlNotesTooltip?.clearRelationshipFocus()
            this.store.$dbmlRelationshipsVisible.set(relationshipsHidden)
            this.store.$status.set(`${relationshipsHidden ? 'Showing' : 'Hidden'} database relationships`)
          }, { testId: 'dbml-context-relationship-visibility' })
          if (node.node_type !== 'dbmlTable') {
            appendSubmenu('View type', (['conceptual', 'logical'] as const).map((view) => ({
              label: view === 'conceptual' ? 'Conceptual data model' : 'Logical data model', active: currentView === view,
              action: () => this.store.actions.setDbmlViewType(database.id, view),
            })))
            const currentLayout = dbmlDatabaseLayoutMode(database)
            appendSubmenu('Auto layout schema', DBML_LAYOUT_MENU_MODES.map((mode) => ({
              label: mode === 'balanced' ? 'Balanced' : mode === 'wide' ? 'Wide · up to 5' : mode === 'dependency' ? 'Dependency flow' : 'Centrality · hubs first',
              active: currentLayout === mode, action: () => this.previewDbmlLayout(database.id, mode),
            })))
          }
          appendDivider()
        }
      }
      if (node || edge) {
        if (node && canvasNodeSemantics(node) === 'invalid_hybrid') {
          appendLabel('Semantic mismatch — choose a conversion')
        }
        if (node && node.node_type !== 'dbmlTable' && this.onEditContentLinks) {
          appendButton(contentLinks(node).length ? 'Manage links…' : 'Add link…', () => this.onEditContentLinks?.(node.id))
          appendDivider()
        }
        if (node && node.node_type !== 'dbmlTable' && this.onViewRelationships && isSemanticCanvasItem(node)) {
          appendLabel('Relationships')
          appendButton('Explore relationships…', () => this.onViewRelationships?.(node.id))
          appendDivider()
        }
        const selection = this.store.$selection.get()
        const selectedLayers = [
          ...[...selection.nodes].map((id) => this.store.doc.board.nodes[id]?.layer_index),
          ...[...selection.edges].map((id) => {
            const selectedEdge = this.store.doc.board.edges[id]
            return selectedEdge ? canvasEdgeLayer(this.store.doc.board, selectedEdge) : undefined
          }),
        ].filter((index): index is number => Number.isFinite(index))
        const layerActions: ContextSubmenuItem[] = []
        for (let index = canvasLayerCount(this.store.doc.board) - 1; index >= 0; index -= 1) {
          const current = selectedLayers.length > 0 && selectedLayers.every((candidate) => candidate === index)
          layerActions.push({
            label: `${current ? '✓ ' : ''}${canvasLayer(this.store.doc.board, index).name}`,
            action: () => this.store.actions.assignSelectionToLayer(index),
            active: current,
          })
        }
        appendSubmenu('Layering', [
          { label: selectedLayers.length > 1 ? `Move ${selectedLayers.length} items to layer` : 'Move to layer', actions: layerActions },
          { label: 'Bring to front', action: () => this.store.actions.moveSelectionOrder('front') },
          { label: 'Bring forward', action: () => this.store.actions.moveSelectionOrder('forward') },
          { label: 'Send backward', action: () => this.store.actions.moveSelectionOrder('backward') },
          { label: 'Send to back', action: () => this.store.actions.moveSelectionOrder('back') },
        ])
        appendDivider()
      }
      const editableItemId = editableItemModelObjectId(node)
      const sourceItemId = node?.source_model_object_id || (typeof node?.payload.sourceModelObjectId === 'string' ? node.payload.sourceModelObjectId : null)
      const invalidHybrid = Boolean(node && canvasNodeSemantics(node) === 'invalid_hybrid')
      const changeableItem = Boolean(node?.payload.modelObjectReference === true && ['item', 'role'].includes(String(node.payload.modelObjectType)))
      const changeableDatabaseRecord = Boolean(node?.payload.modelObjectReference === true && node.payload.modelObjectType === 'linkedRecord')
      const parentNode = node?.parent_node_id ? this.store.doc.board.nodes[node.parent_node_id] : undefined
      const badge = isCanvasBadge(node)
      const detachableBoundaryEvent = node?.node_type === 'bpmnBoundaryEvent' && Boolean(parentNode && isBpmnNode(parentNode))
      const canUngroupSelection = Boolean(node && !badge && (
        isBpmnNode(node) ? detachableBoundaryEvent : isVisualGroup(node) || node.parent_node_id
      ))
      const actions: Array<[string, () => void, boolean]> = [
        ['Copy', () => { void this.copySelection() }, Boolean(node && isClipboardNodeCopyable(node))],
        ['Edit badge', () => node && this.editNodeLabel(node), Boolean(node && badge && !node.locked && !this.readOnly)],
        ['Add badge…', () => {
          if (!node) return
          const badgeId = this.store.actions.createBadge(node.id)
          const created = badgeId ? this.store.doc.board.nodes[badgeId] : null
          if (created) window.requestAnimationFrame(() => this.editNodeLabel(created))
        }, Boolean(node && !badge && !isVisualGroup(node) && !node.locked && !this.readOnly && !this.modelObjectIsReadOnly(node.model_object_id))],
        ['Detach from parent', () => node && this.store.actions.detachCanvasNode(node.id), Boolean(node && badge && !node.locked && !this.readOnly)],
        ['Crop', () => node && this.onCropImage?.(node), Boolean(node?.node_type === 'image' && this.onCropImage)],
        ['Change database record…', () => node && this.onChangeDatabaseRecord?.(node.id), Boolean(changeableDatabaseRecord && this.onChangeDatabaseRecord)],
        ['Change item…', () => node && this.onChangeItem?.(node.id), Boolean(changeableItem && this.onChangeItem)],
        ['Open source item', () => sourceItemId && node && this.onEditItem?.(sourceItemId, node.id), Boolean(sourceItemId && this.onEditItem)],
        [modelObjectActionLabel(node), () => editableItemId && node && this.onEditItem?.(editableItemId, node.id), Boolean(editableItemId)],
        ['Edit label', () => node && this.editNodeLabel(node), Boolean(node && !badge && !isDbmlNode(node) && !editableItemId)],
        ['Convert to reusable item', () => {
          if (!node?.model_object_id) return
          const payload: Record<string, unknown> = { ...node.payload, modelObjectReference: true, modelObjectType: 'item' }
          delete payload.canvasStockItem
          delete payload.canvasAnnotation
          this.store.actions.updateNode(node.id, { payload, node_semantics: 'model_object_placement' })
        }, invalidHybrid && Boolean(node?.model_object_id)],
        ['Keep as canvas-only icon', () => {
          if (!node) return
          const payload: Record<string, unknown> = { ...node.payload, canvasAnnotation: true }
          delete payload.modelObjectReference
          delete payload.modelObjectType
          this.store.actions.updateNode(node.id, { model_object_id: null, payload, node_semantics: 'canvas_annotation' })
        }, invalidHybrid && Boolean(node)],
        [detachableBoundaryEvent ? 'Detach event' : node?.parent_node_id && parentNode?.payload.visualGroup !== true ? 'Detach from parent' : 'Ungroup', () => { this.store.actions.ungroupSelection() }, canUngroupSelection],
        [node?.locked ? 'Unlock' : 'Lock', () => this.store.actions.setSelectionLocked(!node?.locked), Boolean(node)],
        ['Auto layout', () => { this.store.actions.autoLayoutSelection() }, this.store.$selection.get().nodes.size > 1],
        [deleteSelectionLabel(node, edge, this.store.$selection.get()), () => this.deleteSelectedObjects(), Boolean((node && !['dbmlTable', 'dbmlTableGroup'].includes(node.node_type)) || (edge && edge.style.dbmlRelationship !== true))],
      ]
      actions.filter(([, , visible]) => visible).forEach(([label, action]) => appendButton(label, action))
    }
    this.host.appendChild(menu)
    const requestedLeft = event.clientX - bounds.left
    const requestedTop = event.clientY - bounds.top
    this.openContextMenuElement(menu, { x: requestedLeft, y: requestedTop })
    if (this.guardNextTouchContextMenuClick) {
      this.guardNextTouchContextMenuClick = false
      const preventReleaseClick = (clickEvent: MouseEvent) => {
        clickEvent.preventDefault()
        clickEvent.stopImmediatePropagation()
      }
      menu.addEventListener('click', preventReleaseClick, { capture: true, once: true })
      window.setTimeout(() => menu.removeEventListener('click', preventReleaseClick, { capture: true }), 400)
    }
  }

  private positionContextMenu() {
    const menu = this.contextMenu
    const origin = this.contextMenuOrigin
    if (!menu || !origin) return
    const margin = 6
    const maximumLeft = Math.max(margin, this.host.clientWidth - menu.offsetWidth - margin)
    const maximumTop = Math.max(margin, this.host.clientHeight - menu.offsetHeight - margin)
    menu.style.left = `${Math.max(margin, Math.min(origin.x, maximumLeft))}px`
    menu.style.top = `${Math.max(margin, Math.min(origin.y, maximumTop))}px`
  }

  private openContextMenuElement(menu: HTMLDivElement, origin: { x: number; y: number }) {
    this.contextMenu = menu
    this.contextMenuOrigin = origin
    this.positionContextMenu()
    if (typeof ResizeObserver !== 'undefined') {
      this.contextMenuResizeObserver = new ResizeObserver(() => this.positionContextMenu())
      this.contextMenuResizeObserver.observe(menu)
      this.contextMenuResizeObserver.observe(this.host)
    }
    document.addEventListener('pointerdown', this.onContextMenuOutsidePointerDown, true)
    document.addEventListener('keydown', this.onContextMenuKeyDown, true)
    window.requestAnimationFrame(() => menu.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus())
  }

  private closeContextMenu() {
    document.removeEventListener('pointerdown', this.onContextMenuOutsidePointerDown, true)
    document.removeEventListener('keydown', this.onContextMenuKeyDown, true)
    this.contextMenuResizeObserver?.disconnect()
    this.contextMenuResizeObserver = null
    this.contextMenu?.remove()
    this.contextMenu = null
    this.contextMenuOrigin = null
  }

  private async copySelection() {
    const envelope = buildCanvasClipboardEnvelope(
      this.store.doc.board,
      this.store.$selection.get(),
      this.snapshot.board.project_id,
    )
    if (!envelope) {
      this.store.$status.set('Nothing copyable is selected')
      return
    }
    await writeCanvasClipboard(envelope)
    const count = envelope.nodes.length
    this.store.$status.set(`Copied ${count} ${count === 1 ? 'item' : 'items'}`)
  }

  private async requestPaste(point: { x: number; y: number }, screen: { x: number; y: number }) {
    this.closeContextMenu()
    const envelope = await readCanvasClipboard()
    if (!envelope) {
      this.store.$status.set('There is no canvas item to paste')
      return
    }
    if (envelope.projectId !== this.snapshot.board.project_id) {
      this.store.$status.set('Canvas items can only be pasted within the same project')
      return
    }
    const duplicateIds = modelObjectIdsForNewItemPaste(envelope)
    if (duplicateIds.length && this.onDuplicateModelObjects) {
      this.openPasteModeMenu(envelope, point, screen)
      return
    }
    await this.performPaste(envelope, point, false)
  }

  private openPasteModeMenu(
    envelope: CanvasClipboardEnvelope,
    point: { x: number; y: number },
    screen: { x: number; y: number },
  ) {
    const menu = document.createElement('div')
    menu.className = 'canvas-context-menu canvas-paste-menu'
    menu.setAttribute('role', 'menu')
    const label = document.createElement('div')
    label.className = 'canvas-context-menu__label'
    label.textContent = envelope.nodes.length === 1 ? 'Paste item as…' : `Paste ${envelope.nodes.length} items as…`
    menu.appendChild(label)
    const add = (text: string, detail: string, action: () => void) => {
      const button = document.createElement('button')
      const title = document.createElement('strong')
      const description = document.createElement('small')
      title.textContent = text
      description.textContent = detail
      button.append(title, description)
      button.onclick = () => { this.closeContextMenu(); action() }
      menu.appendChild(button)
    }
    add('Completely new item', 'Creates an independent item in the project catalogue.', () => { void this.performPaste(envelope, point, true) })
    add('Canvas copy only', 'Places another canvas instance linked to the existing item.', () => { void this.performPaste(envelope, point, false) })
    this.host.appendChild(menu)
    this.openContextMenuElement(menu, screen)
  }

  private async performPaste(envelope: CanvasClipboardEnvelope, point: { x: number; y: number }, asNewItem: boolean) {
    let duplicatedModelObjects: Record<string, DuplicatedModelObject> | undefined
    if (asNewItem) {
      const ids = modelObjectIdsForNewItemPaste(envelope)
      if (!ids.length || !this.onDuplicateModelObjects) return
      this.store.$status.set('Creating independent item copy…')
      try {
        duplicatedModelObjects = await this.onDuplicateModelObjects(ids)
      } catch (error) {
        this.store.$status.set(`Item could not be copied: ${(error as Error).message}`)
        return
      }
    }
    const pasted = rehydrateCanvasClipboard(envelope, {
      board: this.store.doc.board,
      point,
      activeLayer: this.store.$activeLayer.get(),
      duplicatedModelObjects,
    })
    this.store.actions.createGraph(pasted.nodes, pasted.edges, pasted.nodes[0]?.id)
    this.store.actions.setSelection(pasted.nodes.map((node) => node.id), pasted.edges.map((edge) => edge.id))
    const count = pasted.nodes.length
    this.store.$status.set(`Pasted ${count} ${count === 1 ? 'item' : 'items'}${asNewItem ? ' as independent copies' : ''}`)
  }

  /** Render every export through the same engine as the interactive canvas.
   * An isolated store avoids changing selection, camera, queued saves or live edits. */
  async captureExportPng(options: CanvasCaptureOptions, themeOverride?: CanvasThemeColors): Promise<Blob> {
    if (!this.initialized || this.disposed) throw new Error('The live canvas is not ready to export.')
    const { settings } = options
    const document = canvasExportBoard(this.store.doc.board, this.store.$selection.get(), settings.scope)
    const snapshot = structuredClone(this.snapshot)
    const camera = { ...this.store.$camera.get() }
    const viewport = { width: this.app.screen.width, height: this.app.screen.height }
    const frame = canvasExportFrame(document, snapshot, settings.scope, options.area)
    const width = settings.scope === 'viewport' ? viewport.width : Math.ceil(frame.width)
    const height = settings.scope === 'viewport' ? viewport.height : Math.ceil(frame.height)
    const requestedResolution = settings.format === 'pdf' ? settings.pdf.resolution : settings.png.resolution
    const fit = Math.min(1, 10000 / Math.max(width, height))
    const outputWidth = Math.max(1, Math.ceil(width * fit))
    const outputHeight = Math.max(1, Math.ceil(height * fit))
    const resolution = Math.min(requestedResolution, 10000 / Math.max(outputWidth, outputHeight), Math.sqrt(40000000 / (outputWidth * outputHeight)))
    document.camera = settings.scope === 'viewport' ? camera : {
      ...camera, focusX: frame.x + frame.width / 2, focusY: frame.y + frame.height / 2,
      panX: 0, panY: 0, zoom: fit, distance: 1200 / fit, pitch: Math.PI / 2, yaw: 0,
    }
    const host = window.document.createElement('div')
    host.style.cssText = `position:fixed;left:-100000px;top:0;width:${outputWidth}px;height:${outputHeight}px;pointer-events:none;`
    window.document.body.appendChild(host)
    const store = createCanvasStore(document, snapshot)
    store.$dbmlRelationshipsVisible.set(this.store.$dbmlRelationshipsVisible.get())
    store.$floorSpacing.set(this.store.$floorSpacing.get())
    store.$activeLayer.set(this.store.$activeLayer.get())
    store.$dependencyVisibility.set(this.store.$dependencyVisibility.get())
    const engine = new CanvasEngine({ host, store, snapshot, readOnly: true,
      theme: themeOverride || this.theme, flowAnimation: { ...this.flowAnimation, ...(settings.disableEdgeAnimation ? {speed:'static' as const} : {}) },
      timelineAppearance: this.timelineAppearance, connectorSnapping: this.connectorSnapping,
    })
    engine.exportingPng = true
    engine.timelineBranchStates = { ...this.timelineBranchStates }
    engine.timelineLaneHierarchyFilters = { ...this.timelineLaneHierarchyFilters }
    engine.timelineContextTaskIds = new Set(this.timelineContextTaskIds)
    engine.timelineOutlineCodes = new Map(this.timelineOutlineCodes)
    engine.collapsedDbmlGroupIds = new Set(this.collapsedDbmlGroupIds)
    engine.dbmlFocus = this.dbmlFocus
    engine.dbmlLayoutPreview = this.dbmlLayoutPreview
    for (const id of this.expandedDbmlTableIds) engine.expandedDbmlTableIds.add(id)
    try {
      await window.document.fonts.ready
      await engine.mount()
      engine.rebuildScene()
      // Texture loading is asynchronous; exporting placeholders would silently
      // drop pictures that are visible on the user's board.
      while (engine.imageTextureLoads.size) {
        await Promise.all([...engine.imageTextureLoads.values()])
        engine.rebuildScene()
      }
      if (engine.failedImageTextures.size) throw new Error('A canvas image could not be loaded. Wait for images to load and try exporting again.')
      engine.grid.visible = Boolean(settings.showGrid)
      engine.overlay.visible = false
      engine.app.render()
      const dataUrl = await engine.app.renderer.extract.base64({ target:engine.app.stage,
        frame:new Rectangle(0,0,outputWidth,outputHeight), resolution,
        clearColor: settings.format === 'png' && settings.png.transparent ? [0,0,0,0] : (themeOverride || this.theme).background,
        format:'png',
      })
      const capture = await (await fetch(dataUrl)).blob()
      const overlay = await options.renderOverlay?.(store, {width:outputWidth,height:outputHeight}, host, resolution)
      return overlay ? await compositeCanvasOverlay(capture, overlay) : capture
    } finally {
      engine.destroy()
      host.remove()
    }
  }

  async exportPng(filename = 'project-board.png') {
    if (!this.initialized || this.disposed || this.exportingPng) return
    const savedCamera = { ...this.store.$camera.get() }
    const savedSelection = this.store.$selection.get()
    const savedTimelineSelection = new Set(this.store.$timelineTaskSelections.get())
    const savedPrimaryTimelineSelection = this.store.$timelineTaskSelection.get()
    const nodes = Object.values(this.store.doc.board.nodes).filter(
      (node) => !node.hidden && !isCanvasLayerHidden(this.store.doc.board, node.layer_index),
    )
    const fitted = cameraForBoardContents(
      nodes,
      this.snapshot,
      { width: this.app.screen.width, height: this.app.screen.height },
      { pitch: Math.PI / 2, yaw: 0 },
      this.store.$floorSpacing.get(),
      undefined,
      'export',
    )
    let dataUrl = ''
    try {
      this.exportingPng = true
      this.store.actions.setSelection([])
      this.store.actions.setTimelineTaskSelection([])
      this.store.actions.updateCamera({ ...fitted, pitch: Math.PI / 2, yaw: 0 })
      this.rebuildScene()
      this.app.render()
      // Extract through Pixi so WebGL readback is bounded to the visible fitted
      // frame. Browser canvas encoders can stall indefinitely on a live WebGL
      // back buffer, especially when projective meshes are present.
      dataUrl = await this.app.renderer.extract.base64({
        target: this.app.stage,
        frame: new Rectangle(0, 0, this.app.screen.width, this.app.screen.height),
        resolution: 1,
        clearColor: this.theme.background,
        format: 'png',
      })
    } finally {
      this.exportingPng = false
      this.store.actions.updateCamera(savedCamera)
      this.store.actions.setSelection(savedSelection.nodes, savedSelection.edges)
      this.store.actions.setTimelineTaskSelection(savedTimelineSelection, savedPrimaryTimelineSelection)
      if (!this.disposed) {
        this.rebuildScene()
        this.app.render()
      }
    }
    if (dataUrl) {
      const link = document.createElement('a')
      link.href = dataUrl
      link.download = filename
      link.click()
    }
  }

  async captureViewportPng(disableEdgeAnimation = false, themeOverride?: CanvasThemeColors): Promise<Blob | null> {
    if (!this.initialized || this.disposed || this.exportingPng) return null
    const savedSelection = this.store.$selection.get()
    const savedTimelineSelection = new Set(this.store.$timelineTaskSelections.get())
    const savedPrimaryTimelineSelection = this.store.$timelineTaskSelection.get()
    const savedFlowAnimation = this.flowAnimation
    const savedTheme = this.theme
    let dataUrl = ''
    try {
      this.exportingPng = true
      if (disableEdgeAnimation) this.flowAnimation = { ...this.flowAnimation, speed: 'static' }
      if (themeOverride) {
        this.theme = themeOverride
        this.app.renderer.background.color = themeOverride.background
      }
      this.store.actions.setSelection([])
      this.store.actions.setTimelineTaskSelection([])
      this.rebuildScene()
      this.app.render()
      dataUrl = await this.app.renderer.extract.base64({
        target: this.app.stage,
        frame: new Rectangle(0, 0, this.app.screen.width, this.app.screen.height),
        resolution: 1,
        clearColor: this.theme.background,
        format: 'png',
      })
    } finally {
      this.exportingPng = false
      this.flowAnimation = savedFlowAnimation
      this.theme = savedTheme
      this.app.renderer.background.color = savedTheme.background
      this.store.actions.setSelection(savedSelection.nodes, savedSelection.edges)
      this.store.actions.setTimelineTaskSelection(savedTimelineSelection, savedPrimaryTimelineSelection)
      if (!this.disposed) {
        this.rebuildScene()
        this.app.render()
      }
    }
    return dataUrl ? await (await fetch(dataUrl)).blob() : null
  }

  resolveCanvasPoint(clientX: number, clientY: number): { x: number; y: number } | null {
    if (!this.initialized || this.disposed) return null
    const bounds = this.app.canvas.getBoundingClientRect()
    if (clientX < bounds.left || clientX > bounds.right || clientY < bounds.top || clientY > bounds.bottom) return null
    const world = this.screenToWorld(new Point(clientX - bounds.left, clientY - bounds.top), this.layerHeight(this.store.$activeLayer.get()))
    return { x: world.x, y: world.y }
  }

  viewportSize(): { width: number; height: number } | null {
    if (!this.initialized || this.disposed) return null
    const bounds = this.app.canvas.getBoundingClientRect()
    return bounds.width > 0 && bounds.height > 0 ? { width: bounds.width, height: bounds.height } : null
  }

  visibleNodeIds(): string[] {
    if (!this.initialized || this.disposed) return []
    return [...this.nodeRenderModes]
      .filter(([, mode]) => mode !== 'culled')
      .map(([nodeId]) => nodeId)
  }

  resolveCanvasDrop(clientX: number, clientY: number): { point: { x: number; y: number }; targetNodeId: string | null } | null {
    const point = this.resolveCanvasPoint(clientX, clientY)
    if (!point) return null
    const orderedIds = [...this.store.doc.board.order].reverse()
    const target = orderedIds
      .map((id) => this.store.doc.board.nodes[id])
      .find((node) => {
        if (!node || node.hidden || !this.nodeIsInteractive(node) || isCanvasLayerHidden(this.store.doc.board, node.layer_index)) return false
        const size = nodeVisualSize(node, this.snapshot, this.store.doc.board)
        return point.x >= node.x && point.x <= node.x + size.width && point.y >= node.y && point.y <= node.y + size.height
      })
    return { point, targetNodeId: target?.id || null }
  }

  resolveTimelineDrop(clientX: number, clientY: number): { timelineId: string; laneId: string | null; date: string } | null {
    const bounds = this.app.canvas.getBoundingClientRect()
    const world = this.screenToWorld(new Point(clientX - bounds.left, clientY - bounds.top), this.layerHeight(this.store.$activeLayer.get()))
    return this.resolveTimelineDropAtWorld(world)
  }

  private resolveTimelineDropAtWorld(world: Point, targetNodeId?: string): ModelObjectTimelineDropTarget | null {
    const node = targetNodeId
      ? this.store.doc.board.nodes[targetNodeId]
      : [...Object.values(this.store.doc.board.nodes)].reverse().find((candidate) =>
        candidate.node_type === 'timeline' && !candidate.hidden && this.nodeIsInteractive(candidate) && !isCanvasLayerHidden(this.store.doc.board, candidate.layer_index) && (() => {
          const visual = timelineVisualGeometry(candidate, this.snapshot)
          const presentation = this.timelinePresentation(candidate)
          return world.x >= candidate.x && world.x <= candidate.x + (presentation?.width || visual?.width || candidate.width) && world.y >= candidate.y && world.y <= candidate.y + (presentation?.height || visual?.chartHeight || candidate.height)
        })(),
      )
    if (!node || node.node_type !== 'timeline' || node.hidden || !this.nodeIsInteractive(node) || isCanvasLayerHidden(this.store.doc.board, node.layer_index)) return null
    const timelineId = String(node.payload.timelineId || '')
    const timeline = this.snapshot.timelines.find((candidate) => candidate.id === timelineId)
    if (!timeline) return null
    const schedules = this.snapshot.timelineTasks.filter((item) => item.timeline_id === timelineId)
    const lanes = this.snapshot.lanes.filter((item) => item.timeline_id === timelineId)
    const range = resolveRange(timeline, schedules, new Set(this.snapshot.tasks.filter((task) => task.is_milestone).map((task) => task.id)))
    const dayWidth = timelineDayWidth(timeline, node.payload.dayWidth)
    const scrollX = Math.max(0, Number(node.payload.timelineScrollX) || 0)
    const relativeY = world.y - node.y + Math.max(0, Number(node.payload.timelineScrollY) || 0)
    const lane = layoutLanes(lanes, schedules).find((item) => !item.lane.collapsed && relativeY >= item.y && relativeY <= item.y + item.height)?.lane
    return { timelineId, laneId: lane?.id || null, date: dateFromX(range.start, world.x - node.x + scrollX, dayWidth) }
  }

  resolveTimelineTaskDrop(clientX: number, clientY: number): string | null {
    const bounds = this.app.canvas.getBoundingClientRect()
    const world = this.screenToWorld(new Point(clientX - bounds.left, clientY - bounds.top), this.layerHeight(this.store.$activeLayer.get()))
    return this.hitTimelineSchedule(world)?.task.id || null
  }

  private hitTimelineLaneLabel(world: Point): { lane: TimelineLane; nodeId: string } | null {
    for (const node of Object.values(this.store.doc.board.nodes).reverse()) {
      if (node.node_type !== 'timeline' || node.hidden || !this.nodeIsInteractive(node) || isCanvasLayerHidden(this.store.doc.board, node.layer_index)) continue
      const timelineId = String(node.payload.timelineId || '')
      const lanes = this.snapshot.lanes.filter((lane) => lane.timeline_id === timelineId).sort((a, b) => a.sort_order - b.sort_order)
      const schedules = this.snapshot.timelineTasks.filter((item) => item.timeline_id === timelineId)
      const scrollY = Math.max(0, Number(node.payload.timelineScrollY) || 0)
      const chartHeight = timelineVisualGeometry(node, this.snapshot)?.chartHeight || node.height
      if (world.x < node.x + 14 || world.x >= node.x + TIMELINE_GEOMETRY.labelGutter || world.y < node.y + TIMELINE_GEOMETRY.headerHeight || world.y > node.y + chartHeight) continue
      for (const layout of layoutLanes(lanes, schedules)) {
        const top = node.y + layout.y - scrollY + 10
        const labelWidth = Math.min(TIMELINE_GEOMETRY.labelGutter - 22, Math.max(35, layout.lane.label.length * 7 + 8))
        if (world.x <= node.x + 14 + labelWidth && world.y >= top && world.y <= top + 18) return { lane: layout.lane, nodeId: node.id }
      }
    }
    return null
  }

  private hitTimelineSchedule(world: Point): { item: TimelineTask; task: Task; nodeId: string } | null {
    for (const node of Object.values(this.store.doc.board.nodes).reverse()) {
      if (node.node_type !== 'timeline' || node.hidden || !this.nodeIsInteractive(node) || isCanvasLayerHidden(this.store.doc.board, node.layer_index)) continue
      const chartStartX = node.x + TIMELINE_GEOMETRY.labelGutter
      if (world.x < chartStartX) continue
      const timelineId = String(node.payload.timelineId || '')
      const timeline = this.snapshot.timelines.find((item) => item.id === timelineId)
      if (!timeline) continue
      const schedules = this.snapshot.timelineTasks.filter((item) => item.timeline_id === timelineId)
      const lanes = this.snapshot.lanes.filter((item) => item.timeline_id === timelineId)
      const tasks = new Map(this.snapshot.tasks.map((task) => [task.id, task]))
      const range = resolveRange(timeline, schedules, new Set(this.snapshot.tasks.filter((task) => task.is_milestone).map((task) => task.id)))
      const dayWidth = timelineDayWidth(timeline, node.payload.dayWidth)
      const scrollX = Math.max(0, Number(node.payload.timelineScrollX) || 0)
      const scrollY = Math.max(0, Number(node.payload.timelineScrollY) || 0)
      for (const layout of layoutLanes(lanes, schedules)) {
        for (const item of schedules.filter((candidate) => candidate.lane_id === layout.lane.id)) {
          const task = tasks.get(item.task_id)
          if (!task) continue
          const height = activityHeight(layout.lane.base_height)
          const x = node.x + xFromDate(range.start, item.start_date, dayWidth) - scrollX
          const y = node.y + layout.y - scrollY + Math.max(7, Math.round((layout.lane.base_height - height) / 2)) + item.stack_index * (height + TIMELINE_GEOMETRY.stackGap)
          const width = task.is_milestone ? dayWidth : inclusiveDays(item.start_date, item.finish_date) * dayWidth
          if (world.x >= x - (task.is_milestone ? height / 2 : 0) && world.x <= x + width && world.y >= y - 4 && world.y <= y + height + 4) return { item, task, nodeId: node.id }
        }
      }
    }
    return null
  }

  destroy() {
    if (this.disposed) return
    this.disposed = true
    this.cancelInk()
    this.clearInkSuggestion()
    this.cameraInputFrame.destroy()
    this.cancelCameraQualityRefresh()
    if (this.cameraCullRefreshTimer) window.clearTimeout(this.cameraCullRefreshTimer)
    this.cameraCullRefreshTimer = 0
    this.spaceTool?.destroy()
    this.dbmlNotesTooltip?.destroy()
    this.dbmlNotesTooltip = null
    this.dbmlFocusBanner?.remove()
    this.dbmlFocusBanner = null
    this.dbmlLayoutPreviewBanner?.remove()
    this.dbmlLayoutPreviewBanner = null
    this.bpmnLaneTooltip.destroy()
    this.bpmnLaneTooltipElement?.remove()
    this.bpmnLaneTooltipElement = null
    this.bpmnControlBadgeTooltip.destroy()
    this.bpmnControlBadgeTooltipElement?.remove()
    this.bpmnControlBadgeTooltipElement = null
    this.bpmnElementTooltip.destroy()
    this.bpmnElementTooltipElement?.remove()
    this.bpmnElementTooltipElement = null
    this.canvasLabelTooltipElement?.remove()
    this.canvasLabelTooltipElement = null
    this.canvasDomTextOverlays.length = 0
    this.canvasDomTextOverlayRoot?.remove()
    this.canvasDomTextOverlayRoot = null
    this.clearTouchLongPress()
    this.frameScheduler.destroy()
    this.resizeObserver?.disconnect()
    this.resizeObserver = null
    if (this.initialQualityUpgradeTimer !== null) window.clearTimeout(this.initialQualityUpgradeTimer)
    if (this.initialQualityUpgradeIdleCallback !== null && typeof window.cancelIdleCallback === 'function') {
      window.cancelIdleCallback(this.initialQualityUpgradeIdleCallback)
    }
    this.initialQualityUpgradeTimer = null
    this.initialQualityUpgradeIdleCallback = null
    if (this.wheelCommitTimer) window.clearTimeout(this.wheelCommitTimer)
    if (this.temporaryStatusTimer) window.clearTimeout(this.temporaryStatusTimer)
    if (!this.initialized) return
    this.discardLiveDragParts()
    this.subscriptions.splice(0).forEach((unsubscribe) => unsubscribe())
    this.app.stage.off('pointerdown', this.onStagePointerDown)
    this.app.stage.off('pointerdowncapture', this.onTouchPointerDownCapture)
    this.app.stage.off('pointertapcapture', this.onHandPointerTapCapture)
    this.app.stage.off('pointermove', this.onPointerMove)
    this.app.stage.off('pointerup', this.onPointerUp)
    this.app.stage.off('pointerupoutside', this.onPointerUp)
    this.app.stage.off('pointercancel', this.onPointerCancel)
    this.app.canvas?.removeEventListener('wheel', this.onWheel)
    this.app.canvas?.removeEventListener('keydown', this.onKeyDown)
    this.app.canvas?.removeEventListener('contextmenu', this.onContextMenu)
    this.app.canvas?.removeEventListener('dblclick', this.onDoubleClick)
    this.app.canvas?.removeEventListener('pointercancel', this.onCanvasPointerCancel)
    this.app.canvas?.removeEventListener('pointerleave', this.onCanvasPointerLeave)
    this.app.canvas?.removeEventListener('pointermove', this.onCanvasPointerMove)
    document.removeEventListener('pointerdown', this.onDocumentPointerDown, true)
    this.closeContextMenu()
    this.clearBpmnLaneDropTarget()
    this.clearTimelineHoverStatus()
    this.restoreDrawCallInstrumentation?.()
    this.restoreDrawCallInstrumentation = null
    this.projectiveTextures.forEach((texture) => texture.destroy(true))
    this.projectiveTextures.clear()
    // Other live canvases and isolated export canvases share Pixi's resource
    // pools. Destroy this renderer without clearing resources owned by another.
    this.app.destroy({ removeView: true, releaseGlobalResources: false }, { children: true, texture: false, textureSource: false })
  }
}
