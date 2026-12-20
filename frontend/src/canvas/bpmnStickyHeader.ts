export interface BpmnStickyHeaderBounds {
  minX: number
  minY: number
  maxX: number
  maxY: number
}

export interface BpmnStickyHeaderPlacement {
  left: number
  top: number
  maxWidth: number
  width: number
  height: number
}

export interface BpmnStickyPoolHeaderPlacement {
  left: number
  top: number
  width: number
  height: number
}

export interface BpmnCollapsedPoolDragHandlePlacement {
  left: number
  top: number
  width: number
  height: number
}

export interface BpmnContainerLeftExtensionPlacement {
  left: number
  top: number
  right: number
  bottom: number
}

/** Desktop canvas tool rail right edge plus a small visual gap. */
export const BPMN_STICKY_HEADER_LEFT_INSET = 76
export const BPMN_LANE_HEADER_BADGE_WIDTH = 196
export const BPMN_LANE_HEADER_BADGE_MAX_HEIGHT = 64
export const BPMN_LANE_HEADER_BADGE_INSET = 8
export const BPMN_POOL_HEADER_WIDTH = 36
export const BPMN_COLLAPSED_POOL_DRAG_HANDLE_SIZE = 32
export const BPMN_LANE_HEADER_DEFAULT_FONT_SIZE = 14
export const BPMN_LANE_HEADER_MIN_FONT_SIZE = 12
export const BPMN_LANE_HEADER_MAX_FONT_SIZE = 14

/** Process containers back legacy participant strips, but keep their own top title. */
export function bpmnNodeSupportsStickyPoolStrip(nodeType: string) {
  return nodeType === 'bpmnContainer' || nodeType === 'bpmnPool'
}

/** A native pool replaces its structural title with the participant strip. */
export function bpmnNodeTitleIsStickyPoolStrip(nodeType: string) {
  return nodeType === 'bpmnPool'
}

export function bpmnLaneHeaderFontSize(configuredFontSize: number | undefined, effectiveScale: number) {
  const fontSize = Number.isFinite(configuredFontSize) && Number(configuredFontSize) > 0
    ? Number(configuredFontSize)
    : BPMN_LANE_HEADER_DEFAULT_FONT_SIZE
  return Math.max(BPMN_LANE_HEADER_MIN_FONT_SIZE, Math.min(BPMN_LANE_HEADER_MAX_FONT_SIZE, fontSize * effectiveScale))
}

export function bpmnLaneHeaderTextLayout(text: string, availableWidth: number, fontSize: number, maxLines = 3) {
  const value = text.trim() || 'Lane'
  const characterWidth = Math.max(1, fontSize * .58)
  const charactersPerLine = Math.max(4, Math.floor(availableWidth / characterWidth))
  const words = value.split(/\s+/)
  const lines: string[] = []
  let line = ''
  let truncated = false

  const pushLine = (next: string) => {
    if (lines.length < maxLines) lines.push(next)
    else truncated = true
  }
  for (const [wordIndex, word] of words.entries()) {
    if (word.length > charactersPerLine) {
      if (line) { pushLine(line); line = '' }
      for (let offset = 0; offset < word.length; offset += charactersPerLine) {
        const chunk = word.slice(offset, offset + charactersPerLine)
        if (offset + charactersPerLine < word.length || wordIndex < words.length - 1) pushLine(chunk)
        else line = chunk
      }
      continue
    }
    const candidate = line ? `${line} ${word}` : word
    if (candidate.length <= charactersPerLine) line = candidate
    else { pushLine(line); line = word }
  }
  if (line) pushLine(line)
  if (!lines.length) lines.push(value.slice(0, charactersPerLine))
  if (truncated) {
    const last = lines.length - 1
    lines[last] = `${lines[last].slice(0, Math.max(1, charactersPerLine - 1)).trimEnd()}…`
  }
  return {
    text: lines.join('\n'),
    lineCount: lines.length,
    width: Math.ceil(Math.max(...lines.map((item) => item.length), 1) * characterWidth),
    height: Math.ceil(lines.length * fontSize * 1.18 + 14),
    truncated,
  }
}

/** Keep a compact horizontal lane label attached to the visible top-left of its lane. */
export function bpmnStickyHeaderPlacement({
  bounds,
  viewportWidth,
  viewportHeight,
  headerWidth,
  headerHeight,
  leftInset = 0,
  laneInset = BPMN_LANE_HEADER_BADGE_INSET,
  leadingWidth = 0,
  groupStartX,
}: {
  bounds: BpmnStickyHeaderBounds | null
  viewportWidth: number
  viewportHeight: number
  headerWidth: number
  headerHeight: number
  leftInset?: number
  laneInset?: number
  /** Width of an attached label immediately before the lane badge. */
  leadingWidth?: number
  /** Screen-space start of the complete pool and ancestor-lane header group. */
  groupStartX?: number
}): BpmnStickyHeaderPlacement | null {
  if (!bounds || viewportWidth <= 0 || viewportHeight <= 0) return null
  const safeLeft = Math.min(viewportWidth, Math.max(0, leftInset))
  const safeLeadingWidth = Math.max(0, leadingWidth)
  const desiredGroupLeft = Number.isFinite(groupStartX)
    ? Number(groupStartX)
    : bounds.minX + laneInset - safeLeadingWidth
  const stuck = desiredGroupLeft < safeLeft && bounds.maxX > safeLeft
  const groupLeft = Math.max(safeLeft, desiredGroupLeft)
  const left = groupLeft + safeLeadingWidth
  const laneRight = bounds.maxX - (stuck ? 0 : laneInset)
  // Lane labels are fixed-size screen UI. A projected world-space content
  // reserve shrinks with zoom and must not clip the label before it becomes
  // sticky; only the visible lane and viewport boundaries constrain it.
  const right = Math.min(viewportWidth, laneRight)
  const top = Math.max(0, bounds.minY) + laneInset
  const bottom = Math.min(viewportHeight, bounds.maxY)
  if (right - left <= 1 || bottom - top <= 1) return null
  return {
    left,
    top,
    maxWidth: right - left,
    width: Math.min(right - left, Math.max(1, headerWidth)),
    height: Math.min(bottom - top, Math.max(1, headerHeight)),
  }
}

/** Keep a rotated pool label attached immediately before its lane labels. */
export function bpmnStickyPoolHeaderPlacement({
  bounds,
  viewportWidth,
  viewportHeight,
  leftInset = 0,
  width = BPMN_POOL_HEADER_WIDTH,
  laneInset = BPMN_LANE_HEADER_BADGE_INSET,
}: {
  bounds: BpmnStickyHeaderBounds | null
  viewportWidth: number
  viewportHeight: number
  leftInset?: number
  width?: number
  laneInset?: number
}): BpmnStickyPoolHeaderPlacement | null {
  if (!bounds || viewportWidth <= 0 || viewportHeight <= 0) return null
  const safeWidth = Math.max(1, width)
  const safeLeft = Math.min(viewportWidth, Math.max(0, leftInset))
  const left = Math.max(safeLeft, bounds.minX + laneInset - safeWidth)
  const top = Math.max(0, bounds.minY) + laneInset
  const bottom = Math.min(viewportHeight, bounds.maxY) - laneInset
  if (left >= viewportWidth || bounds.maxX <= safeLeft || bottom - top <= 1) return null
  return { left, top, width: Math.min(safeWidth, viewportWidth - left), height: bottom - top }
}

/** Keep an empty/collapsed participant pool's reorder handle usable at low zoom. */
export function bpmnCollapsedPoolDragHandlePlacement({
  bounds,
  viewportWidth,
  viewportHeight,
  leftInset = 0,
  size = BPMN_COLLAPSED_POOL_DRAG_HANDLE_SIZE,
  laneInset = BPMN_LANE_HEADER_BADGE_INSET,
}: {
  bounds: BpmnStickyHeaderBounds | null
  viewportWidth: number
  viewportHeight: number
  leftInset?: number
  size?: number
  laneInset?: number
}): BpmnCollapsedPoolDragHandlePlacement | null {
  if (!bounds || viewportWidth <= 0 || viewportHeight <= 0) return null
  const safeLeft = Math.min(viewportWidth, Math.max(0, leftInset))
  if (bounds.maxX <= safeLeft || bounds.maxY <= 0 || bounds.minY >= viewportHeight) return null
  const safeSize = Math.min(Math.max(1, size), viewportWidth, viewportHeight)
  if (safeSize < 18) return null
  const left = Math.min(viewportWidth - safeSize, Math.max(safeLeft, bounds.minX + laneInset))
  const visibleTop = Math.max(0, bounds.minY)
  const visibleBottom = Math.min(viewportHeight, bounds.maxY)
  const top = Math.min(viewportHeight - safeSize, Math.max(0, (visibleTop + visibleBottom - safeSize) / 2))
  return { left, top, width: safeSize, height: safeSize }
}

/**
 * Extend a visible BPMN process frame far enough left to contain its fixed-width
 * pool strips. The calculation stays in screen space because the strips retain
 * a readable pixel width while the process surface scales with canvas zoom.
 */
export function bpmnContainerLeftExtensionPlacement({
  containerBounds,
  poolHeaderBounds,
  viewportWidth,
  viewportHeight,
  seamOverlap = 2,
}: {
  containerBounds: BpmnStickyHeaderBounds | null
  poolHeaderBounds: BpmnStickyHeaderBounds[]
  viewportWidth: number
  viewportHeight: number
  seamOverlap?: number
}): BpmnContainerLeftExtensionPlacement | null {
  if (!containerBounds || !poolHeaderBounds.length || viewportWidth <= 0 || viewportHeight <= 0) return null
  const containerLeft = containerBounds.minX
  // Once the process edge has panned off screen, the pool strip is intentionally
  // pinned to the tool rail and no visible container edge needs extending.
  if (containerLeft < 0 || containerLeft >= viewportWidth) return null
  const left = Math.max(0, Math.min(...poolHeaderBounds.map((bounds) => bounds.minX)))
  const top = Math.max(0, containerBounds.minY)
  const right = Math.min(viewportWidth, containerLeft + Math.max(0, seamOverlap))
  const bottom = Math.min(viewportHeight, containerBounds.maxY)
  if (right - left <= Math.max(1, seamOverlap) || bottom - top <= 1) return null
  return { left, top, right, bottom }
}
