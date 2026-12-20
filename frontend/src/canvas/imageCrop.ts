export interface ImageCrop {
  x: number
  y: number
  width: number
  height: number
}

export type ImageCropHandle = 'nw' | 'ne' | 'sw' | 'se'

export const FULL_IMAGE_CROP: ImageCrop = { x: 0, y: 0, width: 1, height: 1 }
export const MIN_IMAGE_CROP_SIZE = 0.04

const clamp = (value: number, minimum: number, maximum: number) => Math.min(maximum, Math.max(minimum, value))
const clean = (value: number) => Math.round(value * 1_000_000_000_000) / 1_000_000_000_000
const cleanCrop = (crop: ImageCrop): ImageCrop => ({ x: clean(crop.x), y: clean(crop.y), width: clean(crop.width), height: clean(crop.height) })

export function normalizeImageCrop(value: unknown): ImageCrop {
  const candidate = value && typeof value === 'object' ? value as Partial<ImageCrop> : {}
  const x = clamp(Number(candidate.x) || 0, 0, 1 - MIN_IMAGE_CROP_SIZE)
  const y = clamp(Number(candidate.y) || 0, 0, 1 - MIN_IMAGE_CROP_SIZE)
  const width = clamp(Number(candidate.width) || 1, MIN_IMAGE_CROP_SIZE, 1 - x)
  const height = clamp(Number(candidate.height) || 1, MIN_IMAGE_CROP_SIZE, 1 - y)
  return cleanCrop({ x, y, width, height })
}

export function moveImageCrop(crop: ImageCrop, deltaX: number, deltaY: number): ImageCrop {
  const normalized = normalizeImageCrop(crop)
  return cleanCrop({
    ...normalized,
    x: clamp(normalized.x + deltaX, 0, 1 - normalized.width),
    y: clamp(normalized.y + deltaY, 0, 1 - normalized.height),
  })
}

export function resizeImageCrop(crop: ImageCrop, handle: ImageCropHandle, deltaX: number, deltaY: number): ImageCrop {
  const current = normalizeImageCrop(crop)
  const right = current.x + current.width
  const bottom = current.y + current.height
  const left = handle.includes('w') ? clamp(current.x + deltaX, 0, right - MIN_IMAGE_CROP_SIZE) : current.x
  const top = handle.includes('n') ? clamp(current.y + deltaY, 0, bottom - MIN_IMAGE_CROP_SIZE) : current.y
  const nextRight = handle.includes('e') ? clamp(right + deltaX, left + MIN_IMAGE_CROP_SIZE, 1) : right
  const nextBottom = handle.includes('s') ? clamp(bottom + deltaY, top + MIN_IMAGE_CROP_SIZE, 1) : bottom
  return cleanCrop({ x: left, y: top, width: nextRight - left, height: nextBottom - top })
}

export function imageCropRenderTransform(cropValue: unknown, width: number, height: number, inset = 0) {
  const crop = normalizeImageCrop(cropValue)
  const contentWidth = Math.max(1, width - inset * 2)
  const contentHeight = Math.max(1, height - inset * 2)
  const renderedWidth = contentWidth / crop.width
  const renderedHeight = contentHeight / crop.height
  return {
    x: inset - crop.x * renderedWidth,
    y: inset - crop.y * renderedHeight,
    width: renderedWidth,
    height: renderedHeight,
    mask: { x: inset, y: inset, width: contentWidth, height: contentHeight },
  }
}
