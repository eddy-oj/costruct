import type { CSSProperties, PointerEvent as ReactPointerEvent } from 'react'
import type { Camera } from '../types'
import { createCameraProjector } from './cameraTransform'
import { FULL_IMAGE_CROP, moveImageCrop, normalizeImageCrop, resizeImageCrop, type ImageCrop, type ImageCropHandle } from './imageCrop'

interface Props {
  imageLabel: string
  crop: ImageCrop
  style: CSSProperties
  camera: Camera
  viewport: { width: number; height: number }
  projectionHeight: number
  imageWidth: number
  imageHeight: number
  onChange: (crop: ImageCrop) => void
  onApply: () => void
  onCancel: () => void
}

export default function ImageCropEditor({ imageLabel, crop, style, camera, viewport, projectionHeight, imageWidth, imageHeight, onChange, onApply, onCancel }: Props) {
  const updatePercentage = (field: keyof ImageCrop, value: string) => {
    const percentage = Number(value)
    if (Number.isFinite(percentage)) onChange(normalizeImageCrop({ ...crop, [field]: percentage / 100 }))
  }
  const beginGesture = (event: ReactPointerEvent<HTMLElement>, mode: 'move' | ImageCropHandle) => {
    if (event.button !== 0) return
    event.preventDefault()
    event.stopPropagation()
    const projector = createCameraProjector(camera, viewport)
    const origin = projector.unproject(event.clientX, event.clientY, projectionHeight)
    if (!origin) return
    const initial = crop
    const target = event.currentTarget
    target.setPointerCapture?.(event.pointerId)
    const move = (moveEvent: globalThis.PointerEvent) => {
      const point = projector.unproject(moveEvent.clientX, moveEvent.clientY, projectionHeight)
      if (!point) return
      const dx = (point.x - origin.x) / Math.max(1, imageWidth)
      const dy = (point.y - origin.y) / Math.max(1, imageHeight)
      onChange(mode === 'move' ? moveImageCrop(initial, dx, dy) : resizeImageCrop(initial, mode, dx, dy))
    }
    const finish = () => {
      target.removeEventListener('pointermove', move)
      target.removeEventListener('pointerup', finish)
      target.removeEventListener('pointercancel', finish)
      if (target.hasPointerCapture?.(event.pointerId)) target.releasePointerCapture(event.pointerId)
    }
    target.addEventListener('pointermove', move)
    target.addEventListener('pointerup', finish)
    target.addEventListener('pointercancel', finish)
  }
  return <div className="canvas-image-crop" role="dialog" aria-label={`Crop ${imageLabel || 'image'}`} tabIndex={0} autoFocus onKeyDown={(event) => {
    if (event.key === 'Escape') { event.preventDefault(); onCancel() }
    else if (event.key === 'Enter') { event.preventDefault(); onApply() }
  }} style={style}>
    <div className="canvas-image-crop__shade" />
    <div className="canvas-image-crop__frame" style={{ left: `${crop.x * 100}%`, top: `${crop.y * 100}%`, width: `${crop.width * 100}%`, height: `${crop.height * 100}%` }} onPointerDown={(event) => beginGesture(event, 'move')}>
      {(['nw', 'ne', 'sw', 'se'] as ImageCropHandle[]).map((handle) => <button key={handle} type="button" className={`canvas-image-crop__handle canvas-image-crop__handle--${handle}`} aria-label={`Resize crop ${handle}`} onPointerDown={(event) => beginGesture(event, handle)} />)}
    </div>
    <div className="canvas-image-crop__actions">
      <div className="canvas-image-crop__fields" aria-label="Crop percentages">
        {([['x', 'Left'], ['y', 'Top'], ['width', 'Width'], ['height', 'Height']] as const).map(([field, label]) => <label key={field}>{label}<span><input aria-label={`Crop ${label.toLowerCase()} percentage`} type="number" min={field === 'width' || field === 'height' ? 4 : 0} max="100" step="1" value={Math.round(crop[field] * 100)} onChange={(event) => updatePercentage(field, event.target.value)} />%</span></label>)}
      </div>
      <div className="canvas-image-crop__buttons">
        <button type="button" onClick={() => onChange({ ...FULL_IMAGE_CROP })}>Reset</button>
        <button type="button" onClick={onCancel}>Cancel</button>
        <button type="button" className="primary" onClick={onApply}>Apply</button>
      </div>
    </div>
  </div>
}
