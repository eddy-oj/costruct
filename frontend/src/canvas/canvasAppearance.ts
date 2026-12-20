import type { CanvasEdge, CanvasNode } from '../types'
import type { CanvasThemeColors } from '../theme/costructTheme'

const validHex = (value: unknown): value is string => typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value)
const colorNumber = (value: string) => Number.parseInt(value.slice(1), 16)
const channelLuminance = (value: number) => {
  const channel = value / 255
  return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
}
const luminance = (colour: number) => (
  channelLuminance((colour >> 16) & 255) * 0.2126
  + channelLuminance((colour >> 8) & 255) * 0.7152
  + channelLuminance(colour & 255) * 0.0722
)
export const canvasContrastRatio = (left: number, right: number) => {
  const [lighter, darker] = [luminance(left), luminance(right)].sort((a, b) => b - a)
  return (lighter + 0.05) / (darker + 0.05)
}

export function canvasReadableTextColor(surface: number, preferred?: number) {
  if (preferred != null && canvasContrastRatio(preferred, surface) >= 4.5) return preferred
  const dark = 0x0c0b0a
  const light = 0xffffff
  return canvasContrastRatio(dark, surface) >= canvasContrastRatio(light, surface) ? dark : light
}

/** A visual emphasis only: never expand the actual edge or node selection. */
export function canvasEdgeSelectionPaint(
  edge: Pick<CanvasEdge, 'id' | 'source_node_id' | 'target_node_id'>,
  selection: { nodes: ReadonlySet<string>; edges: ReadonlySet<string> },
  theme: CanvasThemeColors,
  normalColor: number,
  selectedColor: number,
  connectedColor = theme.edgeHighlight,
) {
  const selected = selection.edges.has(edge.id)
  const connected = Boolean(
    (edge.source_node_id && selection.nodes.has(edge.source_node_id))
    || (edge.target_node_id && selection.nodes.has(edge.target_node_id)),
  )
  return {
    selected,
    connected,
    emphasized: selected || connected,
    color: connected ? connectedColor : selected ? selectedColor : normalColor,
    width: selected || connected ? 4 : 2,
  }
}

/** DBML relationships cross translucent group fills, so choose colors that
 * remain legible against the database surface in either theme. */
export function canvasDbmlRelationshipColors(stroke: unknown, theme: CanvasThemeColors) {
  const surface = theme.timelineBackground
  const readable = (colour: number) => canvasContrastRatio(colour, surface) >= 3
  const configured = validHex(stroke) ? colorNumber(stroke) : 0x27abaa
  const normal = readable(configured)
    ? configured
    : [0x086c8d, theme.primary, theme.foreground].find(readable) || theme.foreground
  const highlighted = readable(theme.edgeHighlight)
    ? theme.edgeHighlight
    : [theme.primary, theme.foreground].find(readable) || theme.foreground
  return { normal, highlighted }
}

export function canvasEdgeStrokeColor(style: Record<string, unknown>, theme: CanvasThemeColors) {
  const themedStroke = luminance(theme.background) < 0.5
    ? style.strokeDarkTheme
    : style.strokeLightTheme
  const stroke = validHex(themedStroke) ? themedStroke : style.stroke
  return validHex(stroke) ? colorNumber(stroke) : 0x334155
}

/** Saved canvas text colours belong to the node and stay fixed across themes.
 * Only labels without a valid saved colour use an automatic readable colour. */
export function canvasNodeLabelColor(node: Pick<CanvasNode, 'style'>, theme: CanvasThemeColors, surface?: number) {
  if (validHex(node.style.textColor)) return colorNumber(node.style.textColor)
  if (surface == null || canvasContrastRatio(theme.foreground, surface) >= 4.5) return theme.foreground
  return canvasContrastRatio(0x252a32, surface) >= canvasContrastRatio(0xeef4fb, surface) ? 0x252a32 : 0xeef4fb
}

/** Label backgrounds stay automatic until the user explicitly chooses one.
 * Automatic labels are transparent over their node and black once the label
 * box leaves the node's extents. */
export function canvasNodeLabelBackgroundPaint(
  node: Pick<CanvasNode, 'style'>,
  outsideNode: boolean,
) {
  const configured = validHex(node.style.labelBackgroundColor)
    ? node.style.labelBackgroundColor.toLowerCase()
    : ''
  const explicit = node.style.labelBackgroundColorExplicit === true || Boolean(configured)
  const requestedOpacity = Number(node.style.labelBackgroundOpacity)
  const opacity = Number.isFinite(requestedOpacity)
    ? Math.min(1, Math.max(0, requestedOpacity))
    : 0.95
  return {
    color: configured ? colorNumber(configured) : 0x000000,
    alpha: explicit ? opacity : outsideNode ? 0.95 : 0,
    explicit,
  }
}

export function canvasEdgeLabelPaint(theme: CanvasThemeColors, style: Record<string, unknown> = {}) {
  const configured = validHex(style.labelTextColor) ? style.labelTextColor : ''
  return {
    text: configured ? colorNumber(configured) : theme.foreground,
    surface: theme.labelSurface,
    border: theme.labelBorder,
  }
}
