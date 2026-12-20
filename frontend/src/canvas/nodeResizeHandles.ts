export type NodeResizeHandleCorner = 'top-left' | 'top-right' | 'bottom-left' | 'bottom-right'

export const NODE_RESIZE_HANDLE_RADIUS_PX = 9
export const NODE_RESIZE_HANDLE_HIT_RADIUS_PX = 16
export const NODE_FOUR_CORNER_RESIZE_MIN_WIDTH_PX = 120
export const NODE_FOUR_CORNER_RESIZE_MIN_HEIGHT_PX = 80

const FOUR_CORNERS: NodeResizeHandleCorner[] = ['top-left', 'top-right', 'bottom-left', 'bottom-right']

export function nodeResizeHandleCorners(
  screenWidth: number,
  screenHeight: number,
  allowFourCorners = true,
): NodeResizeHandleCorner[] {
  return allowFourCorners
    && screenWidth >= NODE_FOUR_CORNER_RESIZE_MIN_WIDTH_PX
    && screenHeight >= NODE_FOUR_CORNER_RESIZE_MIN_HEIGHT_PX
    ? [...FOUR_CORNERS]
    : ['bottom-right']
}

export function resizedNodeBounds({
  x,
  y,
  width,
  height,
  deltaX,
  deltaY,
  corner,
  minWidth = 40,
  minHeight = 28,
}: {
  x: number
  y: number
  width: number
  height: number
  deltaX: number
  deltaY: number
  corner: NodeResizeHandleCorner
  minWidth?: number
  minHeight?: number
}) {
  const fromLeft = corner.endsWith('left')
  const fromTop = corner.startsWith('top')
  const nextWidth = Math.max(minWidth, width + (fromLeft ? -deltaX : deltaX))
  const nextHeight = Math.max(minHeight, height + (fromTop ? -deltaY : deltaY))
  return {
    x: fromLeft ? x + width - nextWidth : x,
    y: fromTop ? y + height - nextHeight : y,
    width: nextWidth,
    height: nextHeight,
  }
}
