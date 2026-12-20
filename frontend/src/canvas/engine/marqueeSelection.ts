import type { EdgePoint } from './edgePath'

export interface MarqueeBounds {
  left: number
  top: number
  right: number
  bottom: number
}

function segmentIntersectsBounds(from: EdgePoint, to: EdgePoint, bounds: MarqueeBounds) {
  const dx = to.x - from.x
  const dy = to.y - from.y
  const coefficients = [-dx, dx, -dy, dy]
  const distances = [
    from.x - bounds.left,
    bounds.right - from.x,
    from.y - bounds.top,
    bounds.bottom - from.y,
  ]
  let entry = 0
  let exit = 1

  for (let index = 0; index < coefficients.length; index++) {
    const coefficient = coefficients[index]
    const distance = distances[index]
    if (coefficient === 0) {
      if (distance < 0) return false
      continue
    }
    const ratio = distance / coefficient
    if (coefficient < 0) entry = Math.max(entry, ratio)
    else exit = Math.min(exit, ratio)
    if (entry > exit) return false
  }
  return true
}

/** Returns true when any part of a resolved edge route touches the marquee. */
export function edgeRouteIntersectsMarquee(route: readonly EdgePoint[], bounds: MarqueeBounds) {
  if (!route.length) return false
  if (route.length === 1) {
    const point = route[0]
    return point.x >= bounds.left && point.x <= bounds.right
      && point.y >= bounds.top && point.y <= bounds.bottom
  }
  for (let index = 1; index < route.length; index++) {
    if (segmentIntersectsBounds(route[index - 1], route[index], bounds)) return true
  }
  return false
}
