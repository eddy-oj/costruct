export interface StickyHeaderViewport {
  top: number
  bottom: number
}

export interface StickyHeaderRegion {
  top: number
  bottom: number
}

export function timelineStickyHeaderOffset(
  viewport: StickyHeaderViewport,
  region: StickyHeaderRegion,
  regionLocalHeight: number,
  headerLocalHeight: number,
  screenPerLocalY: number,
): number {
  if (
    region.bottom <= viewport.top
    || region.top >= viewport.bottom
    || regionLocalHeight <= 0
    || headerLocalHeight <= 0
    || screenPerLocalY <= .001
  ) return 0
  const maximum = Math.max(0, regionLocalHeight - headerLocalHeight)
  return Math.min(maximum, Math.max(0, (viewport.top - region.top) / screenPerLocalY))
}

/**
 * Local offset that keeps a timeline's title and calendar rows pinned to the
 * top of the view while the canvas is panned down through the chart.
 */
export function timelineStickyCalendarOffset(viewTopLocal: number, chartHeight: number, headerHeight: number): number {
  if (!Number.isFinite(viewTopLocal) || viewTopLocal <= 0) return 0
  return Math.min(Math.max(0, chartHeight - headerHeight), viewTopLocal)
}
