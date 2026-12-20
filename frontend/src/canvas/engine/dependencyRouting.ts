export interface DependencyBounds {
  left: number
  top: number
  right: number
  bottom: number
}

export interface DependencyRoute {
  start: { x: number; y: number }
  control1: { x: number; y: number }
  control2: { x: number; y: number }
  end: { x: number; y: number }
  arrowAngle: number
  entry: 'left' | 'top'
}

const centerX = (bounds: DependencyBounds) => (bounds.left + bounds.right) / 2
const centerY = (bounds: DependencyBounds) => (bounds.top + bounds.bottom) / 2

export function dependencyRoute(from: DependencyBounds, to: DependencyBounds): DependencyRoute {
  if (from.right <= to.left) {
    const start = { x: from.right, y: centerY(from) }
    const end = { x: to.left, y: centerY(to) }
    const horizontalPull = Math.max(20, (end.x - start.x) * 0.38)
    return {
      start,
      control1: { x: start.x + horizontalPull, y: start.y },
      control2: { x: end.x - horizontalPull, y: end.y },
      end,
      arrowAngle: 0,
      entry: 'left',
    }
  }

  const end = { x: centerX(to), y: to.top }
  if (from.bottom <= to.top) {
    const start = { x: centerX(from), y: from.bottom }
    const verticalPull = Math.max(20, (end.y - start.y) * 0.42)
    return {
      start,
      control1: { x: start.x, y: start.y + verticalPull },
      control2: { x: end.x, y: end.y - verticalPull },
      end,
      arrowAngle: Math.PI / 2,
      entry: 'top',
    }
  }

  const start = { x: centerX(from), y: from.top }
  const overheadY = Math.min(from.top, to.top) - Math.max(36, Math.abs(end.x - start.x) * 0.18)
  return {
    start,
    control1: { x: start.x, y: overheadY },
    control2: { x: end.x, y: overheadY },
    end,
    arrowAngle: Math.PI / 2,
    entry: 'top',
  }
}
