import { canvasExportBoard, canvasExportFrame } from './canvasExportCapture'
import { dbmlPaintOrder } from '../dbml/paintOrder'
import { writeVisioDrawing, type VisioNode } from './vsdxWriter'
import { edgePathPoints, type EdgePoint } from './engine/edgePath'
import { EDGE_LABEL_ENCLOSING_NODE_TYPES, edgeLabelEnclosingParentIds, estimateEdgeLabel, placeEdgeLabels, type EdgeLabelBox } from './engine/edgeLabelPlacement'
import { catalogueLabelLocalPosition, catalogueLabelPlacement, usesStandaloneNodeNameplate } from './catalogueLabelPlacement'
import type { BoardDocument, BoardSnapshot, Camera, CanvasEdge, CanvasNode } from '../types'
import { nodeVisualSize } from '../timeline/visualGeometry'
import { canvasEdgeLayer, isCanvasEdgeHidden, isCanvasLayerHidden } from './layers'
import { imageCropRenderTransform, normalizeImageCrop } from './imageCrop'
import { nodeSupportsCornerRadius, normalizeNodeFontFamily, resolveNodeCornerRadius, clampNodeOpacity, defaultNodeFillOpacity, defaultNodeStrokeOpacity, resolveNodeFontSize, resolveNodeTextHorizontalAlignment, resolveNodeTextVerticalAlignment } from './nodeAppearance'
import type { CanvasExportSettings } from './exportSettings'
import { laneActorHeading } from './bpmnLaneActorBinding'
import { agentActivityAccessibleDescription, agentActivityBinding, agentParticipationBadge } from './bpmnAgentActivityBinding'
import { BPMN_LANE_HEADER_BADGE_INSET, BPMN_LANE_HEADER_BADGE_MAX_HEIGHT, BPMN_LANE_HEADER_BADGE_WIDTH, bpmnLaneHeaderFontSize, bpmnLaneHeaderTextLayout } from './bpmnStickyHeader'
import { canvasLabelLayout, measureCanvasLabel } from './canvasLabelLayout'
import { nodeSupportsTitleBadge, nodeTitleBadge, titleBadgeMetrics, type TitleBadgeMetrics } from './titleBadge'
import { presentationStatus } from './presentationStatus'
import { contentLinks } from '../contentLinks'
import { CONTENT_LINK_CONTROL_RESERVED_WIDTH } from './contentLinkControl'
import { SUBTITLE_GAP_RATIO, SUBTITLE_TEXT_ALPHA, borderDashPattern, linkListLayout, nodeBorderStyle, nodeExportText, nodeFontWeightCss, nodeLinkAreaInset, nodeLinkDisplay, nodeSubtitle, nodeSubtitleFontSize, nodeSupportsBorderStyle, nodeSupportsSubtitle, titleSubtitleOffsets } from './nodeCardFeatures'

export interface CanvasExportMetadata {
  projectName: string
  boardName: string
  author: string
  version?: string
  createdAt?: Date
}

export interface CanvasExportInput {
  board: BoardDocument
  snapshot: BoardSnapshot
  selection: { nodes: Set<string>; edges: Set<string> }
  camera: Camera
  dbmlRelationshipsVisible?: boolean
  settings: CanvasExportSettings
  metadata: CanvasExportMetadata
  viewport?: { width: number; height: number }
}

type Bounds = { x: number; y: number; width: number; height: number }
type ExportScene = { nodes: CanvasNode[]; edges: CanvasEdge[]; order: string[]; bounds: Bounds }
const MIN_EXPORT_CAMERA_ZOOM = .02

const xml = (value: unknown) => String(value ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;')
const finite = (value: unknown, fallback: number) => Number.isFinite(Number(value)) ? Number(value) : fallback
const colour = (value: unknown, fallback: string) => typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value) ? value : fallback
const exportPalette = (settings: CanvasExportSettings) => settings.theme === 'dark' ? {
  background: colour(settings.png.background, '#0c0b0a'),
  surface: '#191a1d', border: '#7c8797', foreground: '#f1ece0', muted: '#c3bbad', edge: '#a8b3c2',
} : {
  background: colour(settings.png.background, '#ffffff'),
  surface: '#e8eef5', border: '#64748b', foreground: '#172033', muted: '#334155', edge: '#334155',
}
const bpmnExportHeaderFill = (node: CanvasNode, palette: ReturnType<typeof exportPalette>) => {
  const configured = colour(node.style.headerFill, '').toLowerCase()
  return configured && configured !== '#15130e' ? configured : palette.surface
}
const bpmnExportHeaderText = (node: CanvasNode, palette: ReturnType<typeof exportPalette>) => {
  const configured = colour(node.style.textColor, '').toLowerCase()
  return configured && configured !== '#e9e3d6' ? configured : palette.foreground
}
const pdfColour = (value: string) => {
  const resolved = colour(value, '#000000')
  return [1, 3, 5].map((offset) => Number.parseInt(resolved.slice(offset, offset + 2), 16) / 255).map((channel) => channel.toFixed(3)).join(' ')
}
const nodeCentre = (node: CanvasNode, snapshot: BoardSnapshot) => {
  const size = nodeVisualSize(node, snapshot)
  return { x: node.x + size.width / 2, y: node.y + size.height / 2 }
}

function nodeBoundaryPoint(
  node: CanvasNode,
  snapshot: BoardSnapshot,
  guide: { x: number; y: number },
  port?: string,
  offset = .5,
) {
  const size = nodeVisualSize(node, snapshot)
  const centre = { x: node.x + size.width / 2, y: node.y + size.height / 2 }
  const resolvedOffset = [0.25, 0.5, 0.75].includes(offset) ? offset : .5
  if (port === 'top') return { x: node.x + size.width * resolvedOffset, y: node.y }
  if (port === 'right') return { x: node.x + size.width, y: node.y + size.height * resolvedOffset }
  if (port === 'bottom') return { x: node.x + size.width * resolvedOffset, y: node.y + size.height }
  if (port === 'left') return { x: node.x, y: node.y + size.height * resolvedOffset }
  const dx = guide.x - centre.x
  const dy = guide.y - centre.y
  if (!dx && !dy) return centre
  if (node.node_type === 'circle') {
    const rx = Math.max(1, size.width / 2)
    const ry = Math.max(1, size.height / 2)
    const scale = 1 / Math.sqrt((dx * dx) / (rx * rx) + (dy * dy) / (ry * ry))
    return { x: centre.x + dx * scale, y: centre.y + dy * scale }
  }
  const scale = Math.min(
    dx ? size.width / 2 / Math.abs(dx) : Number.POSITIVE_INFINITY,
    dy ? size.height / 2 / Math.abs(dy) : Number.POSITIVE_INFINITY,
  )
  return { x: centre.x + dx * scale, y: centre.y + dy * scale }
}

export function buildCanvasExportScene(input: CanvasExportInput): ExportScene {
  const { board, snapshot, selection, settings, camera } = input
  const orderRank = new Map(board.order.map((id, index) => [id, index]))
  let nodes = Object.values(board.nodes)
    .filter((node) => !node.hidden && !isCanvasLayerHidden(board, node.layer_index))
    .sort((left, right) => left.layer_index - right.layer_index || left.lift - right.lift || (orderRank.get(left.id) ?? left.sort_order) - (orderRank.get(right.id) ?? right.sort_order))
  let edges = Object.values(board.edges).filter((edge) => !isCanvasEdgeHidden(board, edge)
    && (edge.style.dbmlRelationship !== true || input.dbmlRelationshipsVisible === true))
  if (settings.scope === 'selection') {
    nodes = nodes.filter((node) => selection.nodes.has(node.id))
    const included = new Set(nodes.map((node) => node.id))
    edges = edges.filter((edge) => selection.edges.has(edge.id) || Boolean(edge.source_node_id && edge.target_node_id && included.has(edge.source_node_id) && included.has(edge.target_node_id)))
  } else if (settings.scope === 'viewport') {
    const width = (input.viewport?.width || 1600) / Math.max(MIN_EXPORT_CAMERA_ZOOM, camera.zoom)
    const height = (input.viewport?.height || 1000) / Math.max(MIN_EXPORT_CAMERA_ZOOM, camera.zoom)
    const viewport = { x: camera.focusX - width / 2 - camera.panX / camera.zoom, y: camera.focusY - height / 2 - camera.panY / camera.zoom, width, height }
    nodes = nodes.filter((node) => {
      const size = nodeVisualSize(node, snapshot)
      return node.x + size.width >= viewport.x && node.x <= viewport.x + viewport.width && node.y + size.height >= viewport.y && node.y <= viewport.y + viewport.height
    })
    const included = new Set(nodes.map((node) => node.id))
    edges = edges.filter((edge) => !edge.source_node_id || !edge.target_node_id || included.has(edge.source_node_id) || included.has(edge.target_node_id))
  }
  if (settings.disableEdgeAnimation) edges = edges.map((edge) => ({ ...edge, style: { ...edge.style, animated: false } }))
  const points = nodes.flatMap((node) => {
    const size = nodeVisualSize(node, snapshot)
    return [{ x: node.x, y: node.y }, { x: node.x + size.width, y: node.y + size.height }, ...nodeLabelExtentPoints(node, size)]
  })
  for (const edge of edges) points.push(...routedEdgePoints(edge, input))
  const minX = points.length ? Math.min(...points.map((point) => point.x)) : 0
  const minY = points.length ? Math.min(...points.map((point) => point.y)) : 0
  const maxX = points.length ? Math.max(...points.map((point) => point.x)) : 800
  const maxY = points.length ? Math.max(...points.map((point) => point.y)) : 600
  const order = dbmlPaintOrder(board, [...edges.map((edge) => edge.id), ...nodes.map((node) => node.id)])
  return { nodes, edges, order, bounds: { x: minX - 32, y: minY - 32, width: Math.max(64, maxX - minX + 64), height: Math.max(64, maxY - minY + 64) } }
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

export function formatCanvasExportDate(value: Date, format: CanvasExportSettings['document']['dateFormat']) {
  if (format === 'locale') return value.toLocaleDateString()
  if (format === 'YYYY-MM-DD') return `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, '0')}-${String(value.getDate()).padStart(2, '0')}`
  return `${String(value.getDate()).padStart(2, '0')}-${MONTHS[value.getMonth()]}-${value.getFullYear()}`
}

function documentValues(settings: CanvasExportSettings, metadata: CanvasExportMetadata) {
  const now = metadata.createdAt || new Date()
  const date = formatCanvasExportDate(now, settings.document.dateFormat)
  const time = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`
  const version = metadata.version || 'Working version'
  const author = settings.document.author || metadata.author
  const expand = (value: string) => value
    .replaceAll('{project}', metadata.projectName).replaceAll('{board}', metadata.boardName)
    .replaceAll('{date}', date).replaceAll('{time}', time).replaceAll('{version}', version).replaceAll('{author}', author)
  return { now, date, time, version, author, expand }
}


function edgePoints(edge: CanvasEdge, input: CanvasExportInput) {
  const sourceNode = edge.source_node_id ? input.board.nodes[edge.source_node_id] : undefined
  const targetNode = edge.target_node_id ? input.board.nodes[edge.target_node_id] : undefined
  const fallbackSource = { x: finite(edge.source.x, 0), y: finite(edge.source.y, 0) }
  const fallbackTarget = { x: finite(edge.target.x, 0), y: finite(edge.target.y, 0) }
  const sourceGuide = edge.waypoints[0] || (targetNode ? nodeCentre(targetNode, input.snapshot) : fallbackTarget)
  const targetGuide = edge.waypoints.at(-1) || (sourceNode ? nodeCentre(sourceNode, input.snapshot) : fallbackSource)
  const source = sourceNode
    ? nodeBoundaryPoint(sourceNode, input.snapshot, sourceGuide, String(edge.source.port || ''), finite(edge.source.offset, .5))
    : fallbackSource
  const target = targetNode
    ? nodeBoundaryPoint(targetNode, input.snapshot, targetGuide, String(edge.target.port || ''), finite(edge.target.offset, .5))
    : fallbackTarget
  return [source, ...edge.waypoints, target]
}

function routedEdgePoints(edge: CanvasEdge, input: CanvasExportInput) {
  const endpoints = edgePoints(edge, input)
  return edgePathPoints(edge, endpoints[0], endpoints.at(-1)!)
}

const svgNumber = (value: number) => Number(value.toFixed(3)).toString()
const svgPoints = (points: EdgePoint[]) => points.map((point) => `${svgNumber(point.x)},${svgNumber(point.y)}`).join(' ')

interface EdgeLabelLayout { x: number; y: number; width: number; height: number; fontSize: number; lines: string[]; lineHeight: number }

// Uses the live canvas placement rules with estimated text sizes. Exports
// always show full text, so labels wrap but never collapse to a chip.
function edgeLabelLayouts(nodes: CanvasNode[], routes: ReadonlyArray<{ edge: CanvasEdge; route: EdgePoint[] }>, snapshot: BoardSnapshot) {
  const fontSize = 11
  const parents = edgeLabelEnclosingParentIds(nodes)
  const shapes: EdgeLabelBox[] = nodes
    .filter((node) => !parents.has(node.id) && !EDGE_LABEL_ENCLOSING_NODE_TYPES.has(node.node_type))
    .map((node) => {
      const size = nodeVisualSize(node, snapshot)
      return { left: node.x, top: node.y, right: node.x + size.width, bottom: node.y + size.height }
    })
  const estimates = new Map(routes.filter(({ edge, route }) => edge.label && route.length >= 2).map(({ edge }) => [edge.id, estimateEdgeLabel(edge.label, fontSize)]))
  const placements = placeEdgeLabels(
    [...estimates].map(([id, estimate]) => ({ id, route: routes.find((item) => item.edge.id === id)!.route, sizes: estimate.sizes, allowChip: false })),
    shapes,
    routes.map(({ edge, route }) => ({ id: edge.id, route })),
  )
  const layouts = new Map<string, EdgeLabelLayout>()
  for (const [id, placement] of placements) {
    const estimate = estimates.get(id)!
    const size = estimate.sizes[placement.variant] ?? estimate.sizes.single
    layouts.set(id, {
      x: placement.x, y: placement.y, width: size.width, height: size.height,
      fontSize, lines: estimate.lines[placement.variant], lineHeight: estimate.lineHeight,
    })
  }
  return layouts
}

function svgEdgeLabel(edge: CanvasEdge, layout: EdgeLabelLayout | undefined, palette: ReturnType<typeof exportPalette>) {
  if (!layout) return ''
  const firstLineY = layout.y - (layout.lines.length - 1) * layout.lineHeight / 2
  const lines = layout.lines.map((line, index) => `<tspan x="${svgNumber(layout.x)}" y="${svgNumber(firstLineY + index * layout.lineHeight)}">${xml(line)}</tspan>`).join('')
  return `<g data-edge-label-for="${xml(edge.id)}"><rect x="${svgNumber(layout.x - layout.width / 2)}" y="${svgNumber(layout.y - layout.height / 2)}" width="${svgNumber(layout.width)}" height="${svgNumber(layout.height)}" rx="6" fill="${palette.surface}" fill-opacity=".96" stroke="${palette.border}"/><text text-anchor="middle" dominant-baseline="middle" fill="${colour(edge.style.labelTextColor, palette.foreground)}" font-family="Archivo,Arial,sans-serif" font-size="${layout.fontSize}" font-weight="600">${lines}</text></g>`
}

function catalogueTextLayout(node: CanvasNode, size: { width: number; height: number }, label: string) {
  const placement = catalogueLabelPlacement(node)
  const horizontal = ['top', 'top-left', 'top-right', 'bottom', 'left', 'right'].includes(placement.anchor)
    || (placement.anchor === 'free' && Math.abs(placement.rotation || 0) > .1)
  const fontSize = resolveNodeFontSize(node.label.fontSize, 14)
  const iconSize = 30
  const gap = horizontal ? 7 : 4
  const caption = label || String(node.payload.stockItemKey || 'Item')
  const availableCaptionWidth = Math.max(28, (placement.anchor === 'left' || placement.anchor === 'right' ? size.height : size.width) - 54)
  const captionWidth = Math.min(availableCaptionWidth, Math.max(fontSize * 2, caption.length * fontSize * .56))
  const captionHeight = Math.max(fontSize * 1.2, Math.ceil(caption.length * fontSize * .56 / availableCaptionWidth) * fontSize * 1.2)
  const group = horizontal
    ? { width: iconSize + gap + captionWidth, height: Math.max(iconSize, captionHeight) }
    : { width: Math.max(iconSize, captionWidth), height: iconSize + gap + captionHeight }
  const position = catalogueLabelLocalPosition({ ...node, ...size }, placement, group)
  return {
    horizontal, fontSize, iconSize, caption, captionWidth, captionHeight, group,
    x: node.x + position.x, y: node.y + position.y, rotation: position.rotation,
  }
}

function standaloneNodeLabelLayout(node: CanvasNode, size: { width: number; height: number }, label: string) {
  const fontSize = resolveNodeFontSize(node.label.fontSize, 16)
  const textWidth = Math.max(fontSize * 2, label.length * fontSize * .56)
  const textHeight = fontSize * 1.2
  const width = textWidth + 22
  const height = textHeight + 10
  const anchor = String(node.label.anchor || 'bottom')
  let x = node.x + size.width / 2
  let y = node.y + size.height + 14 + height / 2 - 4
  let rotation = Number(node.label.rotation) || 0
  if (node.node_type === 'rect') {
    const placement = catalogueLabelLocalPosition({ ...node, ...size }, catalogueLabelPlacement(node), { width, height })
    x = node.x + placement.x
    y = node.y + placement.y
    rotation = placement.rotation
  } else if (anchor === 'top') y = node.y - 14 - height / 2
  else if (anchor === 'top-left') { x = node.x + width / 2; y = node.y - 14 - height / 2 }
  else if (anchor === 'top-right') { x = node.x + size.width - width / 2; y = node.y - 14 - height / 2 }
  else if (anchor === 'center') { x = node.x + size.width / 2; y = node.y + size.height / 2 }
  else if (anchor === 'left') {
    x = node.x - 14 - height / 2; y = node.y + size.height / 2
    rotation = Number.isFinite(Number(node.label.rotation)) ? Number(node.label.rotation) : -Math.PI / 2
  } else if (anchor === 'right') {
    x = node.x + size.width + 14 + height / 2; y = node.y + size.height / 2
    rotation = Number.isFinite(Number(node.label.rotation)) ? Number(node.label.rotation) : Math.PI / 2
  } else if (anchor === 'free') {
    x = node.x + size.width / 2 + finite(node.label.offsetX, 0)
    y = node.y + size.height / 2 + finite(node.label.offsetY, 0)
  }
  return { x, y, width, height, fontSize, rotation }
}

function rotatedExtentPoints(layout: { x: number; y: number; width: number; height: number; rotation: number }) {
  const cos = Math.abs(Math.cos(layout.rotation)); const sin = Math.abs(Math.sin(layout.rotation))
  const halfWidth = (cos * layout.width + sin * layout.height) / 2
  const halfHeight = (sin * layout.width + cos * layout.height) / 2
  return [{ x: layout.x - halfWidth, y: layout.y - halfHeight }, { x: layout.x + halfWidth, y: layout.y + halfHeight }]
}

function nodeLabelExtentPoints(node: CanvasNode, size: { width: number; height: number }) {
  const label = String(node.label.text || node.payload.title || '')
  if (!label) return []
  const catalogue = node.node_type === 'icon' && Boolean(node.payload.canvasStockItem || node.payload.modelObjectReference || node.payload.projectUserReference || node.payload.boardReference)
  if (catalogue) {
    const layout = catalogueTextLayout(node, size, label)
    return rotatedExtentPoints({ x: layout.x, y: layout.y, width: layout.group.width, height: layout.group.height, rotation: layout.rotation })
  }
  if (!usesStandaloneNodeNameplate(node.label.anchor, false, node.node_type)) return []
  return rotatedExtentPoints(standaloneNodeLabelLayout(node, size, label))
}

function svgLinkList(node: CanvasNode, size: { width: number; height: number }, textColor: string, textOpacity: number) {
  const links = nodeLinkDisplay(node) === 'list' ? contentLinks(node) : []
  const layout = links.length ? linkListLayout(size, links.length) : null
  if (!layout?.fits) return ''
  return `<g data-node-links-for="${xml(node.id)}">${layout.rows.map((row, index) => {
    const label = String(links[index].label || 'Open link')
    const maxChars = Math.max(4, Math.floor((row.width - 44) / 7))
    const shown = label.length > maxChars ? `${label.slice(0, maxChars - 1).trimEnd()}…` : label
    const x = node.x + row.x
    const y = node.y + row.y
    return `<rect x="${svgNumber(x)}" y="${svgNumber(y)}" width="${svgNumber(row.width)}" height="${row.height}" rx="8" fill="${textColor}" fill-opacity=".07" stroke="${textColor}" stroke-opacity=".18"/><text x="${svgNumber(x + 12)}" y="${svgNumber(y + row.height / 2)}" dominant-baseline="middle" fill="${textColor}" fill-opacity="${textOpacity}" font-family="Archivo,Arial,sans-serif" font-size="13" font-weight="600">${xml(shown)}</text><text x="${svgNumber(x + row.width - 12)}" y="${svgNumber(y + row.height / 2)}" text-anchor="end" dominant-baseline="middle" fill="${textColor}" fill-opacity=".7" font-family="Archivo,Arial,sans-serif" font-size="13" font-weight="700">↗</text>`
  }).join('')}</g>`
}

function svgTitleBadge(node: CanvasNode, metrics: TitleBadgeMetrics, left: number, centerY: number, opacity: number) {
  const badge = nodeTitleBadge(node)
  if (!badge) return ''
  const top = centerY - metrics.height / 2
  return `<g data-node-title-badge-for="${xml(node.id)}"><rect x="${svgNumber(left)}" y="${svgNumber(top)}" width="${svgNumber(metrics.width)}" height="${svgNumber(metrics.height)}" rx="${svgNumber(Math.min(metrics.radius, metrics.height / 2))}" fill="${badge.fill}" fill-opacity="${svgNumber(opacity)}"/><text x="${svgNumber(left + metrics.width / 2)}" y="${svgNumber(centerY)}" text-anchor="middle" dominant-baseline="central" fill="${badge.textColor}" fill-opacity="${svgNumber(opacity)}" font-family="Archivo,Arial,sans-serif" font-size="${metrics.fontSize}" font-weight="800"${badge.shape === 'pill' ? ' letter-spacing=".6"' : ''}>${xml(badge.text)}</text></g>`
}

/** Left edge of a title line drawn at `x` with the given SVG text anchor. */
function titleLineLeft(x: number, line: string, fontSize: number, weight: string, horizontal: string) {
  const width = measureCanvasLabel(line, fontSize) * (weight === '700' ? 1.07 : 1)
  return horizontal === 'left' ? x : horizontal === 'right' ? x - width : x - width / 2
}

function svgInternalNodeLabel(node: CanvasNode, size: { width: number; height: number }, label: string, textColor: string, textOpacity: number) {
  if (!label) return ''
  const fontSize = resolveNodeFontSize(node.label.fontSize, 16)
  const horizontal = resolveNodeTextHorizontalAlignment(node.label.textAlign, node.node_type === 'code' ? 'left' : 'center')
  const vertical = resolveNodeTextVerticalAlignment(node.label.verticalAlign, node.node_type === 'code' ? 'top' : 'middle')
  const padding = node.node_type === 'code' ? 10 : 9
  const x = horizontal === 'left' ? node.x + padding : horizontal === 'right' ? node.x + size.width - padding : node.x + size.width / 2
  const y = vertical === 'top' ? node.y + padding : vertical === 'bottom' ? node.y + size.height - padding : node.y + size.height / 2
  const anchor = horizontal === 'left' ? 'start' : horizontal === 'right' ? 'end' : 'middle'
  const baseline = vertical === 'top' ? 'hanging' : vertical === 'bottom' ? 'auto' : 'middle'
  if (node.node_type === 'rect') {
    const status = presentationStatus(node)
    const statusInset = status ? Math.max(22, status.fontSize + 14) + 16 : 0
    const topInset = status?.placement.startsWith('top') ? statusInset : 0
    const bottomInset = Math.max(status?.placement.startsWith('bottom') ? statusInset : 0, nodeLinkAreaInset(node, size))
    const availableHeight = Math.max(fontSize * 1.2, size.height - topInset - bottomInset - padding * 2)
    const weight = nodeFontWeightCss(node)
    const titleBadge = nodeSupportsTitleBadge(node) ? nodeTitleBadge(node) : null
    const badgeLayout = titleBadge ? titleBadgeMetrics(titleBadge, fontSize) : null
    const badgeRoom = badgeLayout?.room || 0
    const badgeShift = horizontal === 'left' ? badgeRoom : horizontal === 'right' ? 0 : badgeRoom / 2
    const subtitle = nodeSupportsSubtitle(node) ? nodeSubtitle(node) : ''
    if (subtitle) {
      const subtitleSize = nodeSubtitleFontSize(node, fontSize)
      const gap = Math.round(fontSize * SUBTITLE_GAP_RATIO)
      const textWidth = Math.max(fontSize, size.width - 28)
      const subtitleLayout = canvasLabelLayout(subtitle, textWidth, Math.max(subtitleSize * 1.35, availableHeight * .6), subtitleSize, { maxLines: 4, lineHeightRatio: 1.35 })
      const titleLayout = canvasLabelLayout(label, Math.max(fontSize, textWidth - badgeRoom), Math.max(fontSize * 1.2, availableHeight - subtitleLayout.lines.length * subtitleLayout.lineHeight - gap), fontSize, { maxLines: node.label.wrapText === false ? 1 : 3 })
      const offsets = titleSubtitleOffsets({
        titleHeight: titleLayout.lines.length * titleLayout.lineHeight,
        subtitleHeight: subtitleLayout.lines.length * subtitleLayout.lineHeight,
        gap, areaTop: node.y + topInset, areaHeight: size.height - topInset - bottomInset, vertical, padding: 12,
      })
      const textX = horizontal === 'left' ? node.x + 14 : horizontal === 'right' ? node.x + size.width - 14 : node.x + size.width / 2
      const family = xml(normalizeNodeFontFamily(node.label.fontFamily, 'Archivo'))
      const titleX = textX + badgeShift
      const badgeSvg = badgeLayout
        ? svgTitleBadge(node, badgeLayout, titleLineLeft(titleX, titleLayout.lines[0] || '', fontSize, weight, horizontal) - badgeRoom, offsets.titleTop + titleLayout.lineHeight / 2, textOpacity)
        : ''
      const titleLines = titleLayout.lines.map((line, index) => `<tspan x="${svgNumber(titleX)}" y="${svgNumber(offsets.titleTop + fontSize + index * titleLayout.lineHeight)}">${xml(line)}</tspan>`).join('')
      const subtitleLines = subtitleLayout.lines.map((line, index) => `<tspan x="${svgNumber(textX)}" y="${svgNumber(offsets.subtitleTop + subtitleSize + index * subtitleLayout.lineHeight)}">${xml(line)}</tspan>`).join('')
      return `<text data-node-label-for="${xml(node.id)}" text-anchor="${anchor}" fill="${textColor}" fill-opacity="${textOpacity}" font-family="${family}" font-size="${fontSize}" font-weight="${weight}">${titleLines}</text>${badgeSvg}<text data-node-subtitle-for="${xml(node.id)}" text-anchor="${anchor}" fill="${textColor}" fill-opacity="${svgNumber(textOpacity * SUBTITLE_TEXT_ALPHA)}" font-family="${family}" font-size="${subtitleSize}">${subtitleLines}</text>${svgLinkList(node, size, textColor, textOpacity)}`
    }
    const layout = canvasLabelLayout(label, Math.max(fontSize, size.width - padding * 2 - badgeRoom), availableHeight, fontSize, { maxLines: node.label.wrapText === false ? 1 : 3 })
    const totalHeight = layout.lines.length * layout.lineHeight
    const firstY = vertical === 'top'
      ? node.y + topInset + padding + fontSize
      : vertical === 'bottom'
        ? node.y + size.height - bottomInset - padding - (layout.lines.length - 1) * layout.lineHeight
        : node.y + topInset + (size.height - topInset - bottomInset - totalHeight) / 2 + fontSize
    const lineX = x + badgeShift
    const firstLineCenter = vertical === 'top' ? firstY + fontSize * .5 : vertical === 'bottom' ? firstY - fontSize * .35 : firstY
    const badgeSvg = badgeLayout
      ? svgTitleBadge(node, badgeLayout, titleLineLeft(lineX, layout.lines[0] || '', fontSize, weight, horizontal) - badgeRoom, firstLineCenter, textOpacity)
      : ''
    const lines = layout.lines.map((line, index) => `<tspan x="${svgNumber(lineX)}" y="${svgNumber(firstY + index * layout.lineHeight)}">${xml(line)}</tspan>`).join('')
    return `${badgeSvg}<text data-node-label-for="${xml(node.id)}" x="${svgNumber(lineX)}" y="${svgNumber(firstY)}" text-anchor="${anchor}" dominant-baseline="${baseline}" fill="${textColor}" fill-opacity="${textOpacity}" font-family="${xml(normalizeNodeFontFamily(node.label.fontFamily, 'Archivo'))}" font-size="${fontSize}" font-weight="${weight}">${layout.truncated ? `<title>${xml(label)}</title>` : ''}${lines}</text>${svgLinkList(node, size, textColor, textOpacity)}`
  }
  return `<text data-node-label-for="${xml(node.id)}" x="${svgNumber(x)}" y="${svgNumber(y)}" text-anchor="${anchor}" dominant-baseline="${baseline}" fill="${textColor}" fill-opacity="${textOpacity}" font-family="${xml(normalizeNodeFontFamily(node.label.fontFamily, node.node_type === 'code' ? 'Courier New' : 'Archivo'))}" font-size="${fontSize}">${xml(label)}</text>`
}

function svgPresentationStatus(node: CanvasNode, size: { width: number; height: number }) {
  const status = presentationStatus(node)
  if (!status) return ''
  const height = Math.max(22, status.fontSize + 14)
  const availableWidth = Math.max(24, size.width - (contentLinks(node).length ? CONTENT_LINK_CONTROL_RESERVED_WIDTH : 16))
  const chars = Math.max(1, Math.floor((availableWidth - 18) / Math.max(3, status.fontSize * .56)))
  const label = status.label.length > chars ? `${status.label.slice(0, Math.max(0, chars - 1)).trimEnd()}…` : status.label
  const width = Math.min(availableWidth, Math.max(48, label.length * status.fontSize * .56 + 18))
  const rightInset = status.placement === 'bottom-right' && contentLinks(node).length ? CONTENT_LINK_CONTROL_RESERVED_WIDTH : 8
  const x = status.placement.endsWith('right') ? node.x + size.width - width - rightInset : node.x + 8
  const y = status.placement.startsWith('top') ? node.y + 8 : node.y + size.height - height - 8
  return `<g data-presentation-status-for="${xml(node.id)}"><title>${xml(status.label)}</title><rect x="${svgNumber(x)}" y="${svgNumber(y)}" width="${svgNumber(width)}" height="${svgNumber(height)}" rx="7" fill="${status.fill}" stroke="${status.stroke}" stroke-width="1.2"/><text x="${svgNumber(x + width / 2)}" y="${svgNumber(y + height / 2)}" text-anchor="middle" dominant-baseline="middle" fill="${status.textColor}" font-family="Archivo,Arial,sans-serif" font-size="${status.fontSize}" font-weight="800">${xml(label)}</text></g>`
}

function svgBpmnLaneHeader(node: CanvasNode, size: { width: number; height: number }, textOpacity: number, stroke: string, palette: ReturnType<typeof exportPalette>) {
  const fontSize = bpmnLaneHeaderFontSize(node.label.fontSize, 1)
  const layout = bpmnLaneHeaderTextLayout(laneActorHeading(node), BPMN_LANE_HEADER_BADGE_WIDTH - 24, fontSize)
  const width = Math.min(size.width - BPMN_LANE_HEADER_BADGE_INSET * 2, Math.max(88, layout.width + 24))
  const height = Math.min(size.height - BPMN_LANE_HEADER_BADGE_INSET * 2, BPMN_LANE_HEADER_BADGE_MAX_HEIGHT, Math.max(36, layout.height))
  const x = node.x + BPMN_LANE_HEADER_BADGE_INSET
  const y = node.y + BPMN_LANE_HEADER_BADGE_INSET
  const lineHeight = fontSize * 1.18
  const firstBaseline = y + (height - layout.lineCount * lineHeight) / 2 + fontSize
  const lines = layout.text.split('\n').map((line, index) => `<tspan x="${svgNumber(x + 12)}" y="${svgNumber(firstBaseline + index * lineHeight)}">${xml(line)}</tspan>`).join('')
  return `<g data-bpmn-lane-header-for="${xml(node.id)}"><rect x="${svgNumber(x)}" y="${svgNumber(y)}" width="${svgNumber(width)}" height="${svgNumber(height)}" rx="7" fill="${bpmnExportHeaderFill(node, palette)}" fill-opacity=".98" stroke="${stroke}" stroke-opacity=".95"/><text fill="${bpmnExportHeaderText(node, palette)}" fill-opacity="${textOpacity}" font-family="${xml(normalizeNodeFontFamily(node.label.fontFamily))}" font-size="${fontSize}" font-weight="700">${lines}</text></g>`
}

function svgStandaloneNodeLabel(node: CanvasNode, size: { width: number; height: number }, label: string, textColor: string, textOpacity: number, palette: ReturnType<typeof exportPalette>) {
  if (!label) return ''
  const layout = standaloneNodeLabelLayout(node, size, label)
  return `<g data-node-label-for="${xml(node.id)}" transform="translate(${svgNumber(layout.x)} ${svgNumber(layout.y)}) rotate(${svgNumber(layout.rotation * 180 / Math.PI)})" fill-opacity="${textOpacity}"><rect x="${svgNumber(-layout.width / 2)}" y="${svgNumber(-layout.height / 2)}" width="${svgNumber(layout.width)}" height="${svgNumber(layout.height)}" rx="4" fill="${palette.surface}" fill-opacity=".95" stroke="${palette.border}" stroke-opacity=".9" stroke-width="1.2"/><text x="0" y="0" text-anchor="middle" dominant-baseline="middle" fill="${textColor}" font-family="${xml(normalizeNodeFontFamily(node.label.fontFamily))}" font-size="${layout.fontSize}" font-weight="700">${xml(label)}</text></g>`
}

function exportedTimelineRows(node: CanvasNode, snapshot: BoardSnapshot) {
  const timelineIds = node.node_type === 'timeline'
    ? [String(node.payload.timelineId || '')]
    : node.node_type === 'combinedTimelineView' && Array.isArray(node.payload.combinedTimelineIds)
      ? node.payload.combinedTimelineIds.filter((value): value is string => typeof value === 'string')
      : []
  const tasks = new Map(snapshot.tasks.map((task) => [task.id, task]))
  return snapshot.timelineTasks
    .filter((item) => timelineIds.includes(item.timeline_id))
    .sort((left, right) => left.start_date.localeCompare(right.start_date) || left.sibling_order - right.sibling_order)
    .map((item) => ({
      title: tasks.get(item.task_id)?.title || 'Untitled activity',
      start: item.start_date,
      finish: item.finish_date,
    }))
}

export function canvasDocumentSvg(input: CanvasExportInput): string {
  const scene = buildCanvasExportScene(input)
  const { bounds } = scene
  const palette = exportPalette(input.settings)
  const background = input.settings.png.transparent ? 'none' : palette.background
  const defs: string[] = []
  const fragments = new Map<string, string>()
  scene.nodes.forEach((node, index) => {
    const size = nodeVisualSize(node, input.snapshot)
    const catalogue = node.node_type === 'icon' && Boolean(node.payload.canvasStockItem || node.payload.modelObjectReference || node.payload.projectUserReference || node.payload.boardReference)
    const catalogueShape = catalogue && typeof node.payload.nodeShape === 'string' ? node.payload.nodeShape : ''
    const fill = colour(node.style.fill, node.node_type === 'text' ? palette.background : palette.surface)
    const stroke = colour(node.style.stroke, palette.border)
    const textColor = colour(node.style.textColor, palette.foreground)
    const fillOpacity = clampNodeOpacity(node.style.fillOpacity, defaultNodeFillOpacity(node))
    const strokeOpacity = clampNodeOpacity(node.style.strokeOpacity, defaultNodeStrokeOpacity(node))
    const textOpacity = clampNodeOpacity(node.style.textOpacity)
    const radius = node.node_type === 'circle' || catalogueShape === 'circle'
      ? Math.min(size.width, size.height) / 2
      : nodeSupportsCornerRadius(node) ? resolveNodeCornerRadius(node, size.width, size.height) : 6
    const dashPattern = nodeSupportsBorderStyle(node) ? borderDashPattern(nodeBorderStyle(node), Math.max(1, finite(node.style.strokeWidth, 1.5))) : null
    const dashAttr = dashPattern ? ` stroke-dasharray="${svgNumber(dashPattern[0])} ${svgNumber(dashPattern[1])}"${nodeBorderStyle(node) === 'dotted' ? ' stroke-linecap="round"' : ''}` : ''
    const shape = catalogueShape === 'diamond'
      ? `<polygon points="${node.x + size.width / 2},${node.y} ${node.x + size.width},${node.y + size.height / 2} ${node.x + size.width / 2},${node.y + size.height} ${node.x},${node.y + size.height / 2}" fill="${fill}" fill-opacity="${fillOpacity}" stroke="${stroke}" stroke-opacity="${strokeOpacity}" stroke-width="${Math.max(0, finite(node.style.strokeWidth, 1.5))}"${dashAttr}/>`
      : node.node_type === 'circle' || catalogueShape === 'circle'
        ? `<ellipse cx="${node.x + size.width / 2}" cy="${node.y + size.height / 2}" rx="${size.width / 2}" ry="${size.height / 2}" fill="${fill}" fill-opacity="${fillOpacity}" stroke="${stroke}" stroke-opacity="${strokeOpacity}" stroke-width="${Math.max(0, finite(node.style.strokeWidth, 1.5))}"${dashAttr}/>`
        : `<rect x="${node.x}" y="${node.y}" width="${size.width}" height="${size.height}" rx="${radius}" fill="${fill}" fill-opacity="${fillOpacity}" stroke="${stroke}" stroke-opacity="${strokeOpacity}" stroke-width="${Math.max(0, finite(node.style.strokeWidth, 1.5))}"${dashAttr}/>`
    const source = typeof node.payload.src === 'string' ? node.payload.src : ''
    let image = ''
    if (node.node_type === 'image' && source) {
      const crop = normalizeImageCrop(node.payload.crop)
      const transform = imageCropRenderTransform(crop, size.width, size.height)
      const clipId = `crop-${index}`
      defs.push(`<clipPath id="${clipId}"><rect x="${node.x}" y="${node.y}" width="${size.width}" height="${size.height}" rx="${radius}"/></clipPath>`)
      image = `<image href="${xml(source)}" x="${node.x + transform.x}" y="${node.y + transform.y}" width="${transform.width}" height="${transform.height}" preserveAspectRatio="none" clip-path="url(#${clipId})"/>`
    }
    const label = String(node.label.text || node.payload.title || '')
    const standaloneLabel = !catalogue && usesStandaloneNodeNameplate(node.label.anchor, false, node.node_type)
    const dbmlColumns = node.node_type === 'dbmlTable' && Array.isArray(node.payload.dbmlColumns) ? node.payload.dbmlColumns as Array<Record<string, unknown>> : []
    const dbmlContent = node.node_type === 'dbmlTable' ? (() => {
      const headerHeight = 34; const rowHeight = 25; const footerHeight = 24
      const rows = (dbmlColumns.length ? dbmlColumns : [{ name: 'No columns', dataType: '' }]).map((column, row) => {
        const y = node.y + headerHeight + row * rowHeight
        const marker = column.primaryKey ? '◆' : column.unique ? '◇' : '·'
        const flags = `${column.notNull ? ' NN' : ''}${column.increment ? ' AI' : ''}`
        return `<line x1="${node.x}" y1="${y}" x2="${node.x + size.width}" y2="${y}" stroke="${stroke}" stroke-opacity=".45"/><text x="${node.x + 9}" y="${y + 16}" fill="${textColor}" font-family="Arial,sans-serif" font-size="10">${xml(`${marker} ${String(column.name || '')}${flags}`)}</text><text x="${node.x + size.width - 9}" y="${y + 16}" text-anchor="end" fill="${textColor}" fill-opacity=".68" font-family="Arial,sans-serif" font-size="9">${xml(String(column.dataType || column.data_type || ''))}</text>`
      }).join('')
      const footerY = node.y + size.height - footerHeight
      return `<rect x="${node.x}" y="${node.y}" width="${size.width}" height="${headerHeight}" rx="${radius}" fill="${colour(node.payload.dbmlHeaderColor || node.style.headerFill, '#202226')}"/><text x="${node.x + 10}" y="${node.y + 22}" fill="${textColor}" font-family="Arial,sans-serif" font-size="12" font-weight="700">${xml(label)}</text>${rows}<line x1="${node.x}" y1="${footerY}" x2="${node.x + size.width}" y2="${footerY}" stroke="${stroke}" stroke-opacity=".45"/><text x="${node.x + 9}" y="${footerY + 16}" fill="${textColor}" fill-opacity=".58" font-family="Arial,sans-serif" font-size="8">${dbmlColumns.length} column${dbmlColumns.length === 1 ? '' : 's'}</text>`
    })() : ''
    const timelineContent = node.node_type === 'timeline' || node.node_type === 'combinedTimelineView' ? (() => {
      const headerHeight = 36
      const rowHeight = 24
      const allRows = exportedTimelineRows(node, input.snapshot)
      const visibleRows = allRows.slice(0, Math.max(0, Math.floor((size.height - headerHeight - 22) / rowHeight)))
      const rows = visibleRows.map((row, rowIndex) => {
        const y = node.y + headerHeight + rowIndex * rowHeight
        return `<line x1="${node.x}" y1="${y}" x2="${node.x + size.width}" y2="${y}" stroke="${stroke}" stroke-opacity=".3"/><text x="${node.x + 10}" y="${y + 16}" fill="${textColor}" font-family="Arial,sans-serif" font-size="10">${xml(row.title)}</text><text x="${node.x + size.width - 10}" y="${y + 16}" text-anchor="end" fill="${textColor}" fill-opacity=".68" font-family="Arial,sans-serif" font-size="9">${xml(`${row.start} – ${row.finish}`)}</text>`
      }).join('')
      const remaining = allRows.length - visibleRows.length
      return `<rect x="${node.x}" y="${node.y}" width="${size.width}" height="${headerHeight}" rx="${radius}" fill="${colour(node.style.headerFill, '#1e293b')}"/><text x="${node.x + 10}" y="${node.y + 23}" fill="${textColor}" font-family="Arial,sans-serif" font-size="12" font-weight="700">${xml(label || 'Timeline')}</text><text x="${node.x + size.width - 10}" y="${node.y + 23}" text-anchor="end" fill="${textColor}" fill-opacity=".72" font-family="Arial,sans-serif" font-size="9">${allRows.length} activities</text>${rows}${remaining > 0 ? `<text x="${node.x + 10}" y="${node.y + size.height - 8}" fill="${textColor}" fill-opacity=".62" font-family="Arial,sans-serif" font-size="8">+${remaining} more activities</text>` : ''}`
    })() : ''
    const catalogueContent = catalogue ? (() => {
      const layout = catalogueTextLayout(node, size, label)
      const iconX = layout.horizontal ? -(layout.group.width / 2) + layout.iconSize / 2 : 0
      const iconY = layout.horizontal ? 0 : -(layout.group.height / 2) + layout.iconSize / 2
      const captionX = layout.horizontal ? layout.group.width / 2 - layout.captionWidth / 2 : 0
      const captionY = layout.horizontal ? 0 : layout.group.height / 2 - layout.captionHeight / 2
      return `<g data-node-label-for="${xml(node.id)}" transform="translate(${svgNumber(layout.x)} ${svgNumber(layout.y)}) rotate(${svgNumber(layout.rotation * 180 / Math.PI)})" fill="${textColor}" fill-opacity="${textOpacity}"><text x="${svgNumber(iconX)}" y="${svgNumber(iconY)}" text-anchor="middle" dominant-baseline="middle" font-family="Archivo,Arial,sans-serif" font-size="${layout.iconSize}" font-weight="700">${xml(String(node.payload.icon || '★'))}</text><text x="${svgNumber(captionX)}" y="${svgNumber(captionY)}" text-anchor="middle" dominant-baseline="middle" font-family="${xml(normalizeNodeFontFamily(node.label.fontFamily))}" font-size="${layout.fontSize}" font-weight="600">${xml(layout.caption)}</text></g>`
    })() : ''
    const textNode = dbmlContent || timelineContent || catalogueContent || (node.node_type === 'bpmnLane'
      ? svgBpmnLaneHeader(node, size, textOpacity, stroke, palette)
      : standaloneLabel
      ? svgStandaloneNodeLabel(node, size, label, textColor, textOpacity, palette)
      : svgInternalNodeLabel(node, size, label, textColor, textOpacity))
    const catalogueAccent = catalogue && catalogueShape === 'rounded_rectangle'
      ? `<rect x="${node.x + 1}" y="${node.y + 1}" width="${Math.max(18, size.width - 2)}" height="4" rx="3" fill="#67e8f9" fill-opacity=".5"/>`
      : ''
    const agent = agentActivityBinding(node)
    const aiBadge = agent ? (() => {
      const badge = agentParticipationBadge(agent)
      const width = badge === 'Deterministic' ? 68 : 98
      const x = node.x + 7
      const y = node.y + Math.max(7, size.height - 26)
      return `<g data-ai-classification-for="${xml(node.id)}"><title>${xml(agentActivityAccessibleDescription(node))}</title><rect x="${x}" y="${y}" width="${width}" height="19" rx="7" fill="#4f46e5" stroke="#ffffff" stroke-width="1.2"/><text x="${x + width / 2}" y="${y + 12}" text-anchor="middle" fill="#ffffff" font-family="Arial,sans-serif" font-size="8" font-weight="700">${xml(badge)}</text></g>`
    })() : ''
    fragments.set(node.id, `<g data-node-id="${xml(node.id)}" data-node-type="${xml(node.node_type)}">${shape}${catalogueAccent}${image}${textNode}${svgPresentationStatus(node, size)}${aiBadge}</g>`)
  })
  const edgeLabels: string[] = []
  const edgeRoutes = scene.edges.map((edge) => ({ edge, route: routedEdgePoints(edge, input) }))
  const labelLayouts = edgeLabelLayouts(scene.nodes, edgeRoutes, input.snapshot)
  scene.edges.forEach((edge, index) => {
    const route = edgeRoutes[index].route
    const stroke = colour(edge.style.stroke, palette.edge)
    const marker = `edge-arrow-${index}`
    if (edge.directed) defs.push(`<marker id="${marker}" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto" markerUnits="strokeWidth"><path d="M0,0 L8,4 L0,8 z" fill="${stroke}"/></marker>`)
    const lineStyle = edge.style.lineStyle
    const dash = lineStyle === 'dashed' ? ' stroke-dasharray="7 5"' : lineStyle === 'dotted' ? ' stroke-dasharray="1 5" stroke-linecap="round"' : ''
    edgeLabels.push(svgEdgeLabel(edge, labelLayouts.get(edge.id), palette))
    fragments.set(edge.id, `<polyline data-edge-id="${xml(edge.id)}" points="${svgPoints(route)}" fill="none" stroke="${stroke}" stroke-opacity=".9" stroke-width="${Math.max(1, finite(edge.style.strokeWidth, 2))}" stroke-linejoin="round"${dash}${edge.directed ? ` marker-end="url(#${marker})"` : ''}/>`)
  })
  return `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="${bounds.x} ${bounds.y} ${bounds.width} ${bounds.height}" width="${Math.ceil(bounds.width)}" height="${Math.ceil(bounds.height)}"><title>${xml(input.settings.document.title || input.metadata.boardName)}</title><metadata>${xml(JSON.stringify({ project: input.metadata.projectName, board: input.metadata.boardName, author: input.settings.document.author || input.metadata.author, version: input.metadata.version || null }))}</metadata><defs>${defs.join('')}</defs><rect x="${bounds.x}" y="${bounds.y}" width="${bounds.width}" height="${bounds.height}" fill="${background}"/>${scene.order.map((id) => fragments.get(id) || '').join('')}${edgeLabels.join('')}</svg>`
}

export async function canvasSvgToPng(svg: string, settings: CanvasExportSettings): Promise<Blob> {
  const source = new Blob([svg], { type: 'image/svg+xml;charset=utf-8' })
  const url = URL.createObjectURL(source)
  try {
    const image = new Image()
    await new Promise<void>((resolve, reject) => { image.onload = () => resolve(); image.onerror = () => reject(new Error('The canvas image could not be rendered.')); image.src = url })
    const scale = settings.png.resolution
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.round(image.width * scale)); canvas.height = Math.max(1, Math.round(image.height * scale))
    const context = canvas.getContext('2d')
    if (!context) throw new Error('PNG rendering is unavailable in this browser.')
    if (!settings.png.transparent) { context.fillStyle = settings.png.background; context.fillRect(0, 0, canvas.width, canvas.height) }
    context.drawImage(image, 0, 0, canvas.width, canvas.height)
    return await new Promise<Blob>((resolve, reject) => canvas.toBlob((blob) => blob ? resolve(blob) : reject(new Error('PNG encoding failed.')), 'image/png'))
  } finally { URL.revokeObjectURL(url) }
}

const loadBlobImage = async (source: Blob) => {
  const url = URL.createObjectURL(source)
  try {
    const image = new Image()
    await new Promise<void>((resolve, reject) => {
      image.onload = () => resolve()
      image.onerror = () => reject(new Error('The captured canvas image could not be rendered.'))
      image.src = url
    })
    return image
  } finally {
    // Image data has been decoded before this point, so the backing URL is no
    // longer needed even though the element remains usable for drawImage().
    URL.revokeObjectURL(url)
  }
}

export async function canvasViewportCapturePng(capture: Blob, settings: CanvasExportSettings): Promise<Blob> {
  const image = await loadBlobImage(capture)
  const scale = settings.png.resolution
  const canvas = document.createElement('canvas')
  canvas.width = Math.max(1, Math.round(image.width * scale))
  canvas.height = Math.max(1, Math.round(image.height * scale))
  const context = canvas.getContext('2d')
  if (!context) throw new Error('PNG rendering is unavailable in this browser.')
  if (!settings.png.transparent) {
    context.fillStyle = settings.png.background
    context.fillRect(0, 0, canvas.width, canvas.height)
  }
  context.drawImage(image, 0, 0, canvas.width, canvas.height)
  return await new Promise<Blob>((resolve, reject) => canvas.toBlob(
    (blob) => blob ? resolve(blob) : reject(new Error('PNG encoding failed.')),
    'image/png',
  ))
}

const bytes = (value: string) => new TextEncoder().encode(value)
const combineBytes = (parts: Uint8Array[]) => {
  const output = new Uint8Array(parts.reduce((sum, part) => sum + part.length, 0))
  let offset = 0
  for (const part of parts) { output.set(part, offset); offset += part.length }
  return output
}

/** Package the actual canvas pixels in SVG; never reconstruct different shapes. */
export async function canvasCaptureSvg(capture: Blob, input: CanvasExportInput): Promise<Blob> {
  const image = await loadBlobImage(capture)
  const source = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(new Error('The canvas image could not be read.'))
    reader.readAsDataURL(capture)
  })
  return new Blob([`<svg xmlns="http://www.w3.org/2000/svg" width="${image.width}" height="${image.height}" viewBox="0 0 ${image.width} ${image.height}"><title>${xml(input.board.name)}</title><image width="${image.width}" height="${image.height}" href="${source}"/></svg>`], {type:'image/svg+xml;charset=utf-8'})
}

/** Lossless canvas pixels, with PDF paging applied after rendering the scene. */
export async function canvasViewportCapturePdf(capture: Blob, input: CanvasExportInput): Promise<Blob> {
  const image = await loadBlobImage(capture)
  const raster = document.createElement('canvas')
  raster.width = Math.max(1, image.width)
  raster.height = Math.max(1, image.height)
  const context = raster.getContext('2d')
  if (!context) throw new Error('PDF image rendering is unavailable in this browser.')
  const background = exportPalette(input.settings).background
  context.fillStyle = background
  context.fillRect(0, 0, raster.width, raster.height)
  context.drawImage(image, 0, 0)
  const rgba = context.getImageData(0,0,raster.width,raster.height).data
  const rgb = new Uint8Array(raster.width * raster.height * 3)
  for (let source=0,target=0; source<rgba.length; source+=4) { rgb[target++]=rgba[source]; rgb[target++]=rgba[source+1]; rgb[target++]=rgba[source+2] }
  const compressed = new Uint8Array(await new Response(new Blob([rgb]).stream().pipeThrough(new CompressionStream('deflate'))).arrayBuffer())
  const frame = canvasExportFrame(canvasExportBoard(input.board, input.selection, input.settings.scope), input.snapshot, input.settings.scope, undefined)
  const logicalWidth = input.settings.scope === 'viewport' ? input.viewport?.width || raster.width / input.settings.pdf.resolution : Math.ceil(frame.width)
  const logicalHeight = input.settings.scope === 'viewport' ? input.viewport?.height || raster.height / input.settings.pdf.resolution : Math.ceil(frame.height)
  const pageSizes = { a4: [595,842], a3:[842,1191], letter:[612,792] } as const
  const full = input.settings.pdf.pageSize === 'full'
  const named = full ? 'a4' : input.settings.pdf.pageSize as 'a4'|'a3'|'letter'
  const margin=28
  let pageWidth: number = full ? Math.max(72,logicalWidth*.75+margin*2) : pageSizes[named][0]
  let pageHeight: number = full ? Math.max(72,logicalHeight*.75+margin*2) : pageSizes[named][1]
  if (!full && input.settings.pdf.orientation === 'landscape') [pageWidth,pageHeight]=[pageHeight,pageWidth]
  const availableWidth=pageWidth-margin*2, availableHeight=pageHeight-margin*2
  const tiled=!full && input.settings.pdf.layout === 'tiled'
  const scale=full || tiled ? .75 : Math.min(availableWidth/logicalWidth,availableHeight/logicalHeight)
  const drawWidth=logicalWidth*scale, drawHeight=logicalHeight*scale
  const columns=tiled?Math.max(1,Math.ceil(drawWidth/availableWidth)):1
  const rows=tiled?Math.max(1,Math.ceil(drawHeight/availableHeight)):1
  if (columns*rows>100) throw new Error('This export would exceed 100 PDF pages. Choose Fit to page or a smaller export area.')
  const objects: Uint8Array[]=[bytes('<< /Type /Catalog /Pages 2 0 R >>'),new Uint8Array(),
    combineBytes([bytes(`<< /Type /XObject /Subtype /Image /Width ${raster.width} /Height ${raster.height} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode /Length ${compressed.length} >>\nstream\n`),compressed,bytes('\nendstream')])]
  const pageIds: number[]=[]
  for(let row=0;row<rows;row++) for(let column=0;column<columns;column++) {
    const drawX=margin+(tiled?0:(availableWidth-drawWidth)/2)-column*availableWidth
    const drawY=pageHeight-margin-drawHeight+(tiled?row*availableHeight:-(availableHeight-drawHeight)/2)
    const commands=bytes(`${pdfColour(background)} rg\n0 0 ${pageWidth} ${pageHeight} re f\nq\n${margin} ${margin} ${availableWidth} ${availableHeight} re W n\n${drawWidth} 0 0 ${drawHeight} ${drawX} ${drawY} cm\n/Im1 Do\nQ`)
    const contentId=objects.length+1
    objects.push(combineBytes([bytes(`<< /Length ${commands.length} >>\nstream\n`),commands,bytes('\nendstream')]))
    pageIds.push(objects.length+1)
    objects.push(bytes(`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${pageWidth} ${pageHeight}] /Resources << /XObject << /Im1 3 0 R >> >> /Contents ${contentId} 0 R >>`))
  }
  objects[1]=bytes(`<< /Type /Pages /Kids [${pageIds.map(id=>`${id} 0 R`).join(' ')}] /Count ${pageIds.length} >>`)
  const parts=[bytes('%PDF-1.7\n%Canvas capture\n')],offsets=[0]
  let length=parts[0].length
  objects.forEach((object,index)=>{offsets.push(length);const part=combineBytes([bytes(`${index+1} 0 obj\n`),object,bytes('\nendobj\n')]);parts.push(part);length+=part.length})
  parts.push(bytes(`xref\n0 ${objects.length+1}\n0000000000 65535 f \n${offsets.slice(1).map(offset=>`${String(offset).padStart(10,'0')} 00000 n `).join('\n')}\ntrailer\n<< /Size ${objects.length+1} /Root 1 0 R >>\nstartxref\n${length}\n%%EOF`))
  return new Blob([combineBytes(parts)],{type:'application/pdf'})
}

const ascii = (value: unknown) => String(value ?? '').replace(/[^\x20-\x7e]/g, '?').replaceAll('\\', '\\\\').replaceAll('(', '\\(').replaceAll(')', '\\)')

function pdfRoundedRectangle(node: CanvasNode, width: number, height: number, radius: number): string[] {
  const x = node.x
  const top = -node.y
  const right = x + width
  const bottom = -(node.y + height)
  const resolved = Math.max(0, Math.min(radius, width / 2, height / 2))
  if (!resolved) return [`${x} ${bottom} ${width} ${height} re`]
  const control = resolved * 0.5522847498
  return [
    `${x + resolved} ${top} m`,
    `${right - resolved} ${top} l`,
    `${right - resolved + control} ${top} ${right} ${top - resolved + control} ${right} ${top - resolved} c`,
    `${right} ${bottom + resolved} l`,
    `${right} ${bottom + resolved - control} ${right - resolved + control} ${bottom} ${right - resolved} ${bottom} c`,
    `${x + resolved} ${bottom} l`,
    `${x + resolved - control} ${bottom} ${x} ${bottom + resolved - control} ${x} ${bottom + resolved} c`,
    `${x} ${top - resolved} l`,
    `${x} ${top - resolved + control} ${x + resolved - control} ${top} ${x + resolved} ${top} c`,
    'h',
  ]
}

export function canvasDocumentPdf(input: CanvasExportInput): Blob {
  const scene = buildCanvasExportScene(input)
  const palette = exportPalette(input.settings)
  const pageSizes = { a4: [595, 842], a3: [842, 1191], letter: [612, 792] } as const
  const margin = 28
  const fullDocument = input.settings.pdf.pageSize === 'full'
  const namedPageSize = input.settings.pdf.pageSize === 'full' ? 'a4' : input.settings.pdf.pageSize
  let pageWidth: number = fullDocument ? Math.max(72, scene.bounds.width * .75 + margin * 2) : pageSizes[namedPageSize][0]
  let pageHeight: number = fullDocument ? Math.max(72, scene.bounds.height * .75 + margin * 2) : pageSizes[namedPageSize][1]
  if (!fullDocument && input.settings.pdf.orientation === 'landscape') [pageWidth, pageHeight] = [pageHeight, pageWidth]
  const tileScale = Math.min(1, 1)
  const fitScale = Math.min((pageWidth - margin * 2) / scene.bounds.width, (pageHeight - margin * 2) / scene.bounds.height)
  const scale = fullDocument ? .75 : input.settings.pdf.layout === 'fit' ? fitScale : tileScale
  const tilesX = !fullDocument && input.settings.pdf.layout === 'tiled' ? Math.max(1, Math.ceil(scene.bounds.width * scale / (pageWidth - margin * 2))) : 1
  const tilesY = !fullDocument && input.settings.pdf.layout === 'tiled' ? Math.max(1, Math.ceil(scene.bounds.height * scale / (pageHeight - margin * 2))) : 1
  const objects: string[] = []
  const add = (body: string) => { objects.push(body); return objects.length }
  const catalogId = add('')
  const pagesId = add('')
  const fontId = add('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')
  const serifFontId = add('<< /Type /Font /Subtype /Type1 /BaseFont /Times-Roman >>')
  const monoFontId = add('<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>')
  const pageIds: number[] = []
  for (let tileY = 0; tileY < tilesY; tileY += 1) for (let tileX = 0; tileX < tilesX; tileX += 1) {
    const commands: string[] = [`${pdfColour(palette.background)} rg`, `0 0 ${pageWidth} ${pageHeight} re f`, 'q', `${scale.toFixed(5)} 0 0 ${scale.toFixed(5)} ${(margin - scene.bounds.x * scale - tileX * (pageWidth - margin * 2)).toFixed(2)} ${(pageHeight - margin - scene.bounds.height * scale + scene.bounds.y * scale + tileY * (pageHeight - margin * 2)).toFixed(2)} cm`]
    const sceneEdges = new Map(scene.edges.map((edge) => [edge.id, edge]))
    const sceneNodes = new Map(scene.nodes.map((node) => [node.id, node]))
    for (const id of scene.order) {
      const edge = sceneEdges.get(id)
      if (edge) {
        const points = edgePoints(edge, input)
        if (points.length) commands.push(`${pdfColour(colour(edge.style.stroke, palette.edge))} RG`, `${Math.max(1, finite(edge.style.strokeWidth, 2))} w`, `${points[0].x} ${-points[0].y} m`, ...points.slice(1).map((point) => `${point.x} ${-point.y} l`), 'S')
        continue
      }
      const node = sceneNodes.get(id)
      if (!node) continue
      const size = nodeVisualSize(node, input.snapshot)
      const radius = nodeSupportsCornerRadius(node) ? resolveNodeCornerRadius(node, size.width, size.height) : 0
      const nodeText = pdfColour(colour(node.style.textColor, palette.foreground))
      commands.push(`${pdfColour(colour(node.style.fill, palette.surface))} rg`, `${pdfColour(colour(node.style.stroke, palette.border))} RG`, ...pdfRoundedRectangle(node, size.width, size.height, radius), 'B')
      const label = ascii(node.label.text || node.payload.title || '')
      const dbmlColumns = node.node_type === 'dbmlTable' && Array.isArray(node.payload.dbmlColumns)
        ? node.payload.dbmlColumns as Array<Record<string, unknown>> : []
      const timelineRows = exportedTimelineRows(node, input.snapshot)
      if (node.node_type === 'bpmnLane') {
        const fontSize = bpmnLaneHeaderFontSize(node.label.fontSize, 1)
        const layout = bpmnLaneHeaderTextLayout(ascii(laneActorHeading(node)), BPMN_LANE_HEADER_BADGE_WIDTH - 24, fontSize)
        const badgeWidth = Math.min(size.width - BPMN_LANE_HEADER_BADGE_INSET * 2, Math.max(88, layout.width + 24))
        const badgeHeight = Math.min(size.height - BPMN_LANE_HEADER_BADGE_INSET * 2, BPMN_LANE_HEADER_BADGE_MAX_HEIGHT, Math.max(36, layout.height))
        const badgeX = node.x + BPMN_LANE_HEADER_BADGE_INSET
        const badgeY = -(node.y + BPMN_LANE_HEADER_BADGE_INSET + badgeHeight)
        commands.push(
          `${pdfColour(bpmnExportHeaderFill(node, palette))} rg`,
          `${pdfColour(colour(node.style.stroke, palette.border))} RG`,
          `${badgeX} ${badgeY} ${badgeWidth} ${badgeHeight} re`,
          'B',
        )
        const lineHeight = fontSize * 1.18
        const firstBaseline = node.y + BPMN_LANE_HEADER_BADGE_INSET + (badgeHeight - layout.lineCount * lineHeight) / 2 + fontSize
        layout.text.split('\n').forEach((line, index) => {
          commands.push('BT', `/F1 ${fontSize} Tf`, `${pdfColour(bpmnExportHeaderText(node, palette))} rg`, `${badgeX + 12} ${-(firstBaseline + index * lineHeight)} Td`, `(${line}) Tj`, 'ET')
        })
      } else if (dbmlColumns.length) {
        commands.push('BT', '/F1 11 Tf', `${nodeText} rg`, `${node.x + 7} ${-(node.y + 21)} Td`, `(${label.slice(0, 100)}) Tj`, 'ET')
        dbmlColumns.slice(0, Math.max(0, Math.floor((size.height - 48) / 18))).forEach((column, row) => {
          const marker = column.primaryKey ? 'PK' : column.unique ? 'UQ' : '-'
          const name = ascii(`${marker} ${String(column.name || '')}`).slice(0, 72)
          const type = ascii(String(column.dataType || column.data_type || '')).slice(0, 42)
          commands.push('BT', '/F1 8 Tf', `${nodeText} rg`, `${node.x + 7} ${-(node.y + 42 + row * 18)} Td`, `(${name}) Tj`, 'ET', 'BT', '/F1 7 Tf', `${pdfColour(palette.muted)} rg`, `${node.x + size.width * .58} ${-(node.y + 42 + row * 18)} Td`, `(${type}) Tj`, 'ET')
        })
      } else if (timelineRows.length) {
        commands.push('BT', '/F1 11 Tf', `${nodeText} rg`, `${node.x + 7} ${-(node.y + 21)} Td`, `(${label.slice(0, 100)}) Tj`, 'ET')
        timelineRows.slice(0, Math.max(0, Math.floor((size.height - 46) / 18))).forEach((row, index) => {
          const value = ascii(`${row.title}  ${row.start} - ${row.finish}`).slice(0, 120)
          commands.push('BT', '/F1 8 Tf', `${nodeText} rg`, `${node.x + 7} ${-(node.y + 42 + index * 18)} Td`, `(${value}) Tj`, 'ET')
        })
      } else if (label) {
        const family = normalizeNodeFontFamily(node.label.fontFamily)
        const font = family === 'Georgia' || family === 'Times New Roman' ? 'F2' : family === 'Courier New' ? 'F3' : 'F1'
        const fontSize = Math.max(7, Math.min(72, finite(node.label.fontSize, 12)))
        const status = presentationStatus(node)
        const statusInset = status ? Math.max(22, status.fontSize + 14) + 16 : 0
        const topInset = status?.placement.startsWith('top') ? statusInset : 0
        const bottomInset = Math.max(status?.placement.startsWith('bottom') ? statusInset : 0, nodeLinkAreaInset(node, size))
        const layout = node.node_type === 'rect'
          ? canvasLabelLayout(nodeExportText(node, label), Math.max(fontSize, size.width - 18), Math.max(fontSize * 1.2, size.height - topInset - bottomInset - 18), fontSize, { maxLines: node.label.wrapText === false ? 1 : nodeSubtitle(node) ? 7 : 3 })
          : { lines: [label.slice(0, 100)], lineHeight: fontSize * 1.2 }
        const firstY = node.y + topInset + (size.height - topInset - bottomInset - layout.lines.length * layout.lineHeight) / 2 + fontSize
        layout.lines.forEach((line, index) => commands.push('BT', `/${font} ${fontSize} Tf`, `${nodeText} rg`, `${node.x + 9} ${-(firstY + index * layout.lineHeight)} Td`, `(${ascii(line.replaceAll('…', '...'))}) Tj`, 'ET'))
      }
      const status = presentationStatus(node)
      if (status) {
        const height = Math.max(22, status.fontSize + 14)
        const availableWidth = Math.max(24, size.width - (contentLinks(node).length ? CONTENT_LINK_CONTROL_RESERVED_WIDTH : 16))
        const chars = Math.max(1, Math.floor((availableWidth - 18) / Math.max(3, status.fontSize * .56)))
        const badgeLabel = status.label.length > chars ? `${status.label.slice(0, Math.max(0, chars - 4)).trimEnd()}...` : status.label
        const width = Math.min(availableWidth, Math.max(48, badgeLabel.length * status.fontSize * .56 + 18))
        const rightInset = status.placement === 'bottom-right' && contentLinks(node).length ? CONTENT_LINK_CONTROL_RESERVED_WIDTH : 8
        const x = status.placement.endsWith('right') ? node.x + size.width - width - rightInset : node.x + 8
        const y = status.placement.startsWith('top') ? node.y + 8 : node.y + size.height - height - 8
        commands.push(`${pdfColour(status.fill)} rg`, `${pdfColour(status.stroke)} RG`, `${x} ${-(y + height)} ${width} ${height} re`, 'B', 'BT', `/F1 ${status.fontSize} Tf`, `${pdfColour(status.textColor)} rg`, `${x + 7} ${-(y + height / 2 + status.fontSize / 3)} Td`, `(${ascii(badgeLabel)}) Tj`, 'ET')
      }
      const agent = agentActivityBinding(node)
      if (agent) {
        const badge = ascii(agentParticipationBadge(agent))
        const width = badge === 'Deterministic' ? 68 : 98
        const x = node.x + 7
        const y = -(node.y + Math.max(7, size.height - 26) + 19)
        commands.push(
          '0.31 0.27 0.90 rg',
          `${x} ${y} ${width} 19 re f`,
          'BT', '/F1 8 Tf', '1 1 1 rg', `${x + 5} ${y + 6} Td`, `(${badge}) Tj`, 'ET',
        )
      }
    }
    commands.push('Q')
    const stream = commands.join('\n')
    const contentId = add(`<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`)
    pageIds.push(add(`<< /Type /Page /Parent ${pagesId} 0 R /MediaBox [0 0 ${pageWidth} ${pageHeight}] /Resources << /Font << /F1 ${fontId} 0 R /F2 ${serifFontId} 0 R /F3 ${monoFontId} 0 R >> >> /Contents ${contentId} 0 R >>`))
  }
  objects[catalogId - 1] = `<< /Type /Catalog /Pages ${pagesId} 0 R >>`
  objects[pagesId - 1] = `<< /Type /Pages /Kids [${pageIds.map((id) => `${id} 0 R`).join(' ')}] /Count ${pageIds.length} >>`
  let pdf = '%PDF-1.7\n%Costruct\n'
  const offsets = [0]
  objects.forEach((body, index) => { offsets.push(pdf.length); pdf += `${index + 1} 0 obj\n${body}\nendobj\n` })
  const xref = pdf.length
  pdf += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n${offsets.slice(1).map((offset) => `${String(offset).padStart(10, '0')} 00000 n `).join('\n')}\ntrailer\n<< /Size ${objects.length + 1} /Root ${catalogId} 0 R >>\nstartxref\n${xref}\n%%EOF`
  return new Blob([pdf], { type: 'application/pdf' })
}

export function canvasVisioDrawing(input: CanvasExportInput) {
  const scene = buildCanvasExportScene(input)
  const palette = exportPalette(input.settings)
  const primaryNodes: VisioNode[] = scene.nodes.map(node => {
    const size = nodeVisualSize(node, input.snapshot)
    const catalogue = node.node_type === 'icon' && Boolean(node.payload.canvasStockItem || node.payload.modelObjectReference || node.payload.projectUserReference || node.payload.boardReference)
    const standaloneLabel = !catalogue && usesStandaloneNodeNameplate(node.label.anchor, false, node.node_type)
    const placement = catalogueLabelPlacement(node)
    const horizontalIcon = catalogue && ['top', 'top-left', 'top-right', 'bottom', 'left', 'right'].includes(placement.anchor)
    const fontSize = resolveNodeFontSize(node.label.fontSize, catalogue ? 14 : 16)
    const columns = node.node_type === 'dbmlTable' && Array.isArray(node.payload.dbmlColumns) ? node.payload.dbmlColumns as Array<Record<string, unknown>> : []
    const fullText = [standaloneLabel ? '' : nodeExportText(node, node.label.text || ''), ...columns.map(column => `${column.primaryKey ? '◆' : column.unique ? '◇' : '·'} ${String(column.name || '')}\t${String(column.dataType || column.data_type || '')}`), ...exportedTimelineRows(node, input.snapshot).map(row => `${row.title}\t${row.start} - ${row.finish}`)].filter(Boolean).join('\n')
    const status = presentationStatus(node)
    const statusInset = status ? Math.max(22, status.fontSize + 14) + 16 : 0
    const topInset = status?.placement.startsWith('top') ? statusInset : 0
    const bottomInset = Math.max(status?.placement.startsWith('bottom') ? statusInset : 0, nodeLinkAreaInset(node, size))
    const text = node.node_type === 'rect' && !columns.length
      ? canvasLabelLayout(fullText, Math.max(fontSize, size.width - 18), Math.max(fontSize * 1.2, size.height - topInset - bottomInset - 18), fontSize, { maxLines: node.label.wrapText === false ? 1 : nodeSubtitle(node) ? 7 : 3 }).text
      : fullText
    const textWithStatus = status ? `${text}\nStatus: ${status.label}` : text
    const availableTextWidth = horizontalIcon && ['left', 'right'].includes(placement.anchor) ? size.height : size.width
    const textWidth = horizontalIcon ? Math.min(availableTextWidth, Math.max(70, ...text.split('\n').map(line => line.length * fontSize * .56 + 54))) : availableTextWidth
    const lineCount = text.split('\n').reduce((count, line) => count + Math.max(1, Math.ceil(line.length * fontSize * .56 / Math.max(28, textWidth - (horizontalIcon ? 54 : 16)))), 0)
    const textHeight = Math.max(fontSize * 1.2 * lineCount + 8, catalogue ? 38 : 0) + (catalogue && !horizontalIcon ? 34 : 0)
    const position = catalogueLabelLocalPosition({ ...node, ...size }, placement, { width: textWidth - 16, height: textHeight })
    return {
      id: node.id, x: node.x, y: node.y, width: Math.max(1, size.width), height: Math.max(1, size.height),
      shape: node.node_type === 'circle' || node.payload.nodeShape === 'circle' ? 'circle' : node.payload.nodeShape === 'diamond' ? 'diamond' : 'rect',
      radius: nodeSupportsCornerRadius(node) ? resolveNodeCornerRadius(node, size.width, size.height) : 0,
      fill: colour(node.style.fill, palette.surface), fillOpacity: clampNodeOpacity(node.style.fillOpacity, defaultNodeFillOpacity(node)),
      stroke: colour(node.style.stroke, palette.border), strokeOpacity: clampNodeOpacity(node.style.strokeOpacity, defaultNodeStrokeOpacity(node)), strokeWidth: Math.max(0, finite(node.style.strokeWidth, 1.5)),
      text: textWithStatus, textColor: colour(node.style.textColor, palette.foreground), textOpacity: clampNodeOpacity(node.style.textOpacity),
      font: normalizeNodeFontFamily(node.label.fontFamily), fontSize, bold: catalogue,
      ...(catalogue ? { icon: String(node.payload.icon || '★') } : {}), horizontalIcon,
      align: node.label.textAlign === 'left' || node.label.textAlign === 'right' ? node.label.textAlign : 'center',
      verticalAlign: node.label.verticalAlign === 'top' || node.label.verticalAlign === 'bottom' ? node.label.verticalAlign : 'middle',
      ...(catalogue ? { textX: position.x, textY: position.y, textWidth, textHeight, textAngle: position.rotation } : {}),
    }
  })
  const nodeNameplates: VisioNode[] = scene.nodes.flatMap(node => {
    const label = String(node.label.text || node.payload.title || '')
    const catalogue = node.node_type === 'icon' && Boolean(node.payload.canvasStockItem || node.payload.modelObjectReference || node.payload.projectUserReference || node.payload.boardReference)
    if (!label || catalogue || !usesStandaloneNodeNameplate(node.label.anchor, false, node.node_type)) return []
    const size = nodeVisualSize(node, input.snapshot)
    const layout = standaloneNodeLabelLayout(node, size, label)
    return [{
      id: `export-document-node-label-${node.id}`,
      x: layout.x - layout.width / 2, y: layout.y - layout.height / 2, width: layout.width, height: layout.height, angle: layout.rotation,
      shape: 'rect', radius: 4,
      fill: palette.surface, fillOpacity: .95, stroke: palette.border, strokeOpacity: .9, strokeWidth: 1.2,
      text: label, textColor: colour(node.style.textColor, palette.foreground), textOpacity: clampNodeOpacity(node.style.textOpacity),
      font: normalizeNodeFontFamily(node.label.fontFamily), fontSize: layout.fontSize, bold: true,
      align: 'center', verticalAlign: 'middle',
    }]
  })
  const edges = scene.edges.map(edge => {
    const endpoints = edgePoints(edge, input)
    return { id: edge.id, source: edge.source_node_id, target: edge.target_node_id, points: edgePathPoints(edge, endpoints[0], endpoints.at(-1)!), stroke: colour(edge.style.stroke, palette.edge), width: Math.max(1, finite(edge.style.strokeWidth, 2)), dashed: edge.style.lineStyle === 'dashed', dotted: edge.style.lineStyle === 'dotted', directed: edge.directed, text: edge.label || '', textColor: colour(edge.style.labelTextColor, palette.foreground) }
  })
  const labelLayouts = edgeLabelLayouts(scene.nodes, scene.edges.map((edge, index) => ({ edge, route: edges[index].points })), input.snapshot)
  const edgeNameplates: VisioNode[] = scene.edges.flatMap((edge) => {
    const layout = labelLayouts.get(edge.id)
    if (!layout) return []
    return [{
      id: `export-document-edge-label-${edge.id}`,
      x: layout.x - layout.width / 2, y: layout.y - layout.height / 2, width: layout.width, height: layout.height,
      shape: 'rect', radius: 6,
      fill: palette.surface, fillOpacity: .96, stroke: palette.border, strokeOpacity: 1, strokeWidth: 1,
      text: edge.label, textColor: colour(edge.style.labelTextColor, palette.foreground), textOpacity: 1,
      font: 'Arial', fontSize: layout.fontSize, bold: true,
      align: 'center', verticalAlign: 'middle',
    }]
  })
  const nodes = [...primaryNodes, ...nodeNameplates, ...edgeNameplates]
  const points = edges.flatMap(edge => edge.points)
  // Include routed curves and positioned labels, which can extend beyond node rectangles.
  for (const node of nodes) {
    const shapeAngle = node.angle || 0
    const shapeHalfW = (Math.abs(Math.cos(shapeAngle)) * node.width + Math.abs(Math.sin(shapeAngle)) * node.height) / 2
    const shapeHalfH = (Math.abs(Math.sin(shapeAngle)) * node.width + Math.abs(Math.cos(shapeAngle)) * node.height) / 2
    const shapeX = node.x + node.width / 2; const shapeY = node.y + node.height / 2
    points.push({ x: shapeX - shapeHalfW, y: shapeY - shapeHalfH }, { x: shapeX + shapeHalfW, y: shapeY + shapeHalfH })
    const angle = node.textAngle || 0; const w = node.textWidth ?? node.width; const h = node.textHeight ?? node.height
    const halfW = (Math.abs(Math.cos(angle)) * w + Math.abs(Math.sin(angle)) * h) / 2
    const halfH = (Math.abs(Math.sin(angle)) * w + Math.abs(Math.cos(angle)) * h) / 2
    const x = node.x + (node.textX ?? node.width / 2); const y = node.y + (node.textY ?? node.height / 2)
    points.push({ x: x - halfW, y: y - halfH }, { x: x + halfW, y: y + halfH })
  }
  const minX = Math.min(scene.bounds.x, ...points.map(p => p.x - 32)); const minY = Math.min(scene.bounds.y, ...points.map(p => p.y - 32))
  const maxX = Math.max(scene.bounds.x + scene.bounds.width, ...points.map(p => p.x + 32)); const maxY = Math.max(scene.bounds.y + scene.bounds.height, ...points.map(p => p.y + 32))
  return { nodes, edges, order: [...scene.order, ...nodeNameplates.map(n => n.id), ...edgeNameplates.map(n => n.id)], bounds: { x: minX, y: minY, width: maxX - minX, height: maxY - minY }, background: input.settings.png.transparent ? null : palette.background, title: input.metadata.boardName, author: input.settings.document.author || input.metadata.author }

}

export function canvasDocumentVsdx(input: CanvasExportInput): Blob {
  return writeVisioDrawing(canvasVisioDrawing(input))
}

export function canvasDocumentJson(input: CanvasExportInput): Blob {
  const scene = buildCanvasExportScene(input)
  return new Blob([JSON.stringify({ format: 'costruct.canvas-export.v1', exportedAt: (input.metadata.createdAt || new Date()).toISOString(), metadata: input.metadata, settings: input.settings, board: { ...input.board, nodes: Object.fromEntries(scene.nodes.map((node) => [node.id, node])), edges: Object.fromEntries(scene.edges.map((edge) => [edge.id, edge])), order: input.board.order.filter((id) => scene.nodes.some((node) => node.id === id) || scene.edges.some((edge) => edge.id === id)) }, snapshot: { timelines: input.snapshot.timelines, lanes: input.snapshot.lanes, tasks: input.snapshot.tasks, timelineTasks: input.snapshot.timelineTasks, timelineDependencies: input.snapshot.timelineDependencies, assignments: input.snapshot.assignments } }, null, 2)], { type: 'application/json' })
}

export function canvasExportFilename(settings: CanvasExportSettings, metadata: CanvasExportMetadata) {
  const now = metadata.createdAt || new Date()
  const date = formatCanvasExportDate(now, settings.document.dateFormat)
  const time = `${String(now.getHours()).padStart(2, '0')}${String(now.getMinutes()).padStart(2, '0')}`
  const safe = settings.document.filename.replaceAll('{project}', metadata.projectName).replaceAll('{board}', metadata.boardName).replaceAll('{date}', date).replaceAll('{time}', time).replaceAll('{version}', metadata.version || 'working').replaceAll('{author}', settings.document.author || metadata.author).trim().replace(/[^a-z0-9._-]+/gi, '-').replace(/^-+|-+$/g, '') || 'canvas-export'
  return `${safe}.${settings.format}`
}

export function downloadCanvasBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a'); anchor.href = url; anchor.download = filename; anchor.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 0)
}
