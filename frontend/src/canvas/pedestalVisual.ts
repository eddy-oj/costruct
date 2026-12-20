export const TOKEN_PEDESTAL_HEIGHT = 38
export const TOKEN_PEDESTAL_DEPTH = Object.freeze({ x: 7, y: 9 })
export const TOKEN_SHADOW = Object.freeze({ x: 10, y: 12, alpha: .4 })
export const TOKEN_FACE_INSET_RATIO = .12
export const TOKEN_FACE_SCALE = .84

export type TokenFootprintShape = 'rect' | 'circle' | 'diamond' | 'pill'

export interface TokenFootprintPoint {
  x: number
  y: number
}

const TOKEN_CURVE_SEGMENTS = 24
const TOKEN_CAPSULE_ARC_SEGMENTS = TOKEN_CURVE_SEGMENTS / 2

const channel = (value: number) => Math.max(0, Math.min(255, Math.round(value)))

/** Multiply an RGB colour toward black. */
export function shadeTokenColour(colour: number, factor: number) {
  return (channel(((colour >> 16) & 255) * factor) << 16)
    | (channel(((colour >> 8) & 255) * factor) << 8)
    | channel((colour & 255) * factor)
}

/** Blend an RGB colour toward white. */
export function tintTokenColour(colour: number, factor: number) {
  const mix = (value: number) => channel(value + (255 - value) * factor)
  return (mix((colour >> 16) & 255) << 16)
    | (mix((colour >> 8) & 255) << 8)
    | mix(colour & 255)
}

/** World-space perimeter used by projected token tops and extruded walls. */
export function tokenFootprintPoints(
  shape: TokenFootprintShape,
  x: number,
  y: number,
  width: number,
  height: number,
  cornerRadius = 0,
): TokenFootprintPoint[] {
  if (shape === 'circle') {
    return Array.from({ length: TOKEN_CURVE_SEGMENTS }, (_, index) => {
      const angle = index / TOKEN_CURVE_SEGMENTS * Math.PI * 2
      return { x: x + width / 2 + Math.cos(angle) * width / 2, y: y + height / 2 + Math.sin(angle) * height / 2 }
    })
  }
  if (shape === 'diamond') return [
    { x: x + width / 2, y },
    { x: x + width, y: y + height / 2 },
    { x: x + width / 2, y: y + height },
    { x, y: y + height / 2 },
  ]
  if (shape === 'pill') {
    const radius = Math.max(0, Math.min(width, height) / 2)
    if (radius && width !== height) {
      if (width > height) {
        const centreY = y + height / 2
        const leftCapX = x + radius
        const rightCapX = x + width - radius
        const rightCap = Array.from({ length: TOKEN_CAPSULE_ARC_SEGMENTS + 1 }, (_, index) => {
          const angle = -Math.PI / 2 + Math.PI * index / TOKEN_CAPSULE_ARC_SEGMENTS
          return { x: rightCapX + Math.cos(angle) * radius, y: centreY + Math.sin(angle) * radius }
        })
        const leftCap = Array.from({ length: TOKEN_CAPSULE_ARC_SEGMENTS + 1 }, (_, index) => {
          const angle = Math.PI / 2 + Math.PI * index / TOKEN_CAPSULE_ARC_SEGMENTS
          return { x: leftCapX + Math.cos(angle) * radius, y: centreY + Math.sin(angle) * radius }
        })
        return [...rightCap, ...leftCap]
      }

      const centreX = x + width / 2
      const topCapY = y + radius
      const bottomCapY = y + height - radius
      const topCap = Array.from({ length: TOKEN_CAPSULE_ARC_SEGMENTS + 1 }, (_, index) => {
        const angle = Math.PI + Math.PI * index / TOKEN_CAPSULE_ARC_SEGMENTS
        return { x: centreX + Math.cos(angle) * radius, y: topCapY + Math.sin(angle) * radius }
      })
      const bottomCap = Array.from({ length: TOKEN_CAPSULE_ARC_SEGMENTS + 1 }, (_, index) => {
        const angle = Math.PI * index / TOKEN_CAPSULE_ARC_SEGMENTS
        return { x: centreX + Math.cos(angle) * radius, y: bottomCapY + Math.sin(angle) * radius }
      })
      return [...topCap, ...bottomCap]
    }
    if (radius) return tokenFootprintPoints('circle', x, y, width, height)
  }
  const radius = Math.max(0, Math.min(Number(cornerRadius) || 0, width / 2, height / 2))
  if (shape === 'rect' && radius) {
    const corners = [
      { x: x + width - radius, y: y + radius, start: -Math.PI / 2 },
      { x: x + width - radius, y: y + height - radius, start: 0 },
      { x: x + radius, y: y + height - radius, start: Math.PI / 2 },
      { x: x + radius, y: y + radius, start: Math.PI },
    ]
    return corners.flatMap((corner) => Array.from({ length: TOKEN_CURVE_SEGMENTS / 4 + 1 }, (_, index) => {
      const angle = corner.start + Math.PI / 2 * index / (TOKEN_CURVE_SEGMENTS / 4)
      return { x: corner.x + Math.cos(angle) * radius, y: corner.y + Math.sin(angle) * radius }
    }))
  }
  return [
    { x, y },
    { x: x + width, y },
    { x: x + width, y: y + height },
    { x, y: y + height },
  ]
}

/** The ordinary rectangular token footprint used for click placement. */
export function defaultCanvasTokenSize(kind: 'rect' | 'circle' | 'text') {
  if (kind === 'text') return { width: 180, height: 46 }
  if (kind === 'circle') return { width: 110, height: 110 }
  return { width: 150, height: 110 }
}
