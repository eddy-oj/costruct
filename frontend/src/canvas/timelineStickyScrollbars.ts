export interface ScreenRect {
  left: number
  top: number
  right: number
  bottom: number
}

export interface StickyRailRect {
  left: number
  top: number
  width: number
  height: number
}

export interface StickyScrollbarGeometry {
  horizontal: StickyRailRect | null
  vertical: StickyRailRect | null
}

export function stickyScrollbarGeometry(
  viewport: ScreenRect,
  region: ScreenRect,
  horizontal: boolean,
  vertical: boolean,
  thickness = 14,
  pinVerticalToViewport = false,
): StickyScrollbarGeometry {
  const left = Math.max(viewport.left, region.left)
  const top = Math.max(viewport.top, region.top)
  const right = Math.min(viewport.right, region.right)
  const bottom = Math.min(viewport.bottom, region.bottom)
  if (right <= left || bottom <= top) return { horizontal: null, vertical: null }

  const visibleWidth = right - left
  const visibleHeight = bottom - top
  const horizontalWidth = visibleWidth - (vertical ? thickness : 0)
  const verticalHeight = visibleHeight - (horizontal ? thickness : 0)
  return {
    horizontal: horizontal && horizontalWidth > thickness ? {
      left: left - viewport.left,
      top: bottom - viewport.top - thickness,
      width: horizontalWidth,
      height: thickness,
    } : null,
    vertical: vertical && verticalHeight > thickness ? {
      left: (pinVerticalToViewport ? viewport.right : right) - viewport.left - thickness,
      top: top - viewport.top,
      width: thickness,
      height: verticalHeight,
    } : null,
  }
}

export function visibleLocalExtent(viewport: ScreenRect, region: ScreenRect, localExtent: number): number {
  const screenExtent = region.bottom - region.top
  if (localExtent <= 0 || screenExtent <= 0) return 0
  const visibleScreenExtent = Math.max(0, Math.min(viewport.bottom, region.bottom) - Math.max(viewport.top, region.top))
  return Math.min(localExtent, visibleScreenExtent * localExtent / screenExtent)
}

/**
 * Returns the local extent from a region's own start through its visible end.
 *
 * Unlike `visibleLocalExtent`, this intentionally retains the leading portion
 * when the region starts above the viewport. A scroll container cannot move its
 * own top edge, so dropping that portion would make its bottom stop above the
 * viewport bottom and leave an opaque gap beneath the rows.
 */
export function localExtentThroughVisibleEnd(viewport: ScreenRect, region: ScreenRect, localExtent: number): number {
  const screenExtent = region.bottom - region.top
  const visibleStart = Math.max(viewport.top, region.top)
  const visibleEnd = Math.min(viewport.bottom, region.bottom)
  if (localExtent <= 0 || screenExtent <= 0 || visibleEnd <= visibleStart) return 0
  const screenExtentThroughVisibleEnd = visibleEnd - region.top
  return Math.min(localExtent, screenExtentThroughVisibleEnd * localExtent / screenExtent)
}
