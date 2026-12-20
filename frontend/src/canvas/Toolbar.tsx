import { useDesktopSpaceTool } from './desktopSpaceTool'
import { useStore } from '@nanostores/react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { ToolName } from '../types'
import { MAX_CAMERA_DISTANCE, cameraZoomAtViewportCenter } from './cameraTransform'
import type { CanvasStore } from './engine/store'
import { cameraForBoardContents } from './fitCamera'
import { isCanvasLayerHidden } from './layers'
import { CANVAS_SHAPE_DRAG_TYPE, isCanvasPaletteShape } from './canvasShapeDrag'
import { DEFAULT_3D_PITCH, canvasViewModeForCamera, type CanvasViewMode } from './viewModePreference'
import { PencilPopover } from './PencilPopover'

const Icon = ({ children }: { children: ReactNode }) => (
  <svg viewBox="0 0 24 24" aria-hidden="true"><path d={String(children)} /></svg>
)

const TOOLS: Array<{ value: ToolName; label: string; key: string; icon: string }> = [
  { value: 'select', label: 'Select', key: 'V', icon: 'M5 3l14 8-6 2-3 6L5 3z' },
  { value: 'hand', label: 'Pan', key: 'H', icon: 'M7.5 11V6.5a1.5 1.5 0 013 0V10 4.5a1.5 1.5 0 013 0v.5a1.5 1.5 0 013 0v1a1.5 1.5 0 013 0v4.5c0 3.6-2.7 6.5-6.3 6.5H12c-2 0-3.7-.9-4.9-2.4L3.5 15.5a1.6 1.6 0 012.4-2.1L7.5 15v-4z' },
  { value: 'rect', label: 'Rectangle', key: 'R', icon: 'M4 5h16v14H4z' },
  { value: 'circle', label: 'Circle', key: 'O', icon: 'M12 4a8 8 0 110 16 8 8 0 010-16z' },
  { value: 'text', label: 'Text', key: 'T', icon: 'M5 5h14v3h-5.5v11h-3V8H5V5z' },
  { value: 'line', label: 'Line', key: 'L', icon: 'M5 18L19 6' },
  { value: 'arrow', label: 'Arrow', key: 'A', icon: 'M5 18L19 6m-7 0h7v7' },
]

interface Props {
  store: CanvasStore
  onInsert: () => void
  readOnly?: boolean
  layersOpen?: boolean
  onLayersToggle?: () => void
  onViewModeChange?: (mode: CanvasViewMode) => void
  onFit?: () => void
  compact?: boolean
  cameraOpenRequest?: number
}

export function Toolbar({ store, onInsert, readOnly = false, layersOpen = false, onLayersToggle, onViewModeChange, onFit, compact = false, cameraOpenRequest = 0 }: Props) {
  const [cameraControlsOpen, setCameraControlsOpen] = useState(false)
  const cameraPanelRef = useRef<HTMLElement>(null)
  const cameraCloseRef = useRef<HTMLButtonElement>(null)
  const lastCameraOpenRequestRef = useRef(cameraOpenRequest)
  const spaceEnabled = useDesktopSpaceTool()
  const tool = useStore(store.$tool)
  const camera = useStore(store.$camera)
  const perspective = camera.pitch < Math.PI / 2 - 0.02

  const zoom = (factor: number) => {
    const current = store.$camera.get()
    store.actions.setCamera(cameraZoomAtViewportCenter(current, current.zoom * factor), true)
  }
  const fit = () => {
    const nodes = Object.values(store.doc.board.nodes).filter((node) => !node.hidden && !isCanvasLayerHidden(store.doc.board, node.layer_index))
    store.actions.setCamera(cameraForBoardContents(nodes, store.data.snapshot, { width: window.innerWidth, height: window.innerHeight }, camera, store.$floorSpacing.get()), true)
    onFit?.()
  }

  const setProjection = (mode: CanvasViewMode) => {
    const targetProjection = mode === '2d'
      ? { pitch: Math.PI / 2, yaw: 0 }
      : { pitch: DEFAULT_3D_PITCH, yaw: camera.yaw }
    // Projection is a view-angle change, not a fit operation. The projector is
    // constructed so the current focus point has the same screen position and
    // scale at every pitch; retaining zoom, distance, focus and pan therefore
    // prevents the board jumping or appearing to zoom out in either direction.
    store.actions.transitionCamera(targetProjection, 420)
    onViewModeChange?.(mode)
  }
  const toggleProjection = () => setProjection(perspective ? '2d' : '3d')
  const updateAngle = (patch: Partial<typeof camera>) => store.actions.updateCamera(patch, true)
  const commitAngle = () => {
    store.actions.commitCamera(true)
    onViewModeChange?.(canvasViewModeForCamera(store.$camera.get()))
  }
  const applyCameraPreset = (pitchDegrees: number, yawDegrees: number) => {
    store.actions.transitionCamera({ pitch: pitchDegrees * Math.PI / 180, yaw: yawDegrees * Math.PI / 180 }, 320)
    onViewModeChange?.(pitchDegrees < 90 ? '3d' : '2d')
  }
  const resetCamera = () => {
    store.actions.transitionCamera({ pitch: DEFAULT_3D_PITCH, yaw: 0, distance: 1200 }, 320)
    onViewModeChange?.('3d')
  }
  const closeCameraControls = () => {
    setCameraControlsOpen(false)
    if (compact) window.requestAnimationFrame(() => document.querySelector<HTMLButtonElement>('.workspace-mobile-actions-button')?.focus())
  }

  useEffect(() => {
    if (cameraOpenRequest === lastCameraOpenRequestRef.current) return
    lastCameraOpenRequestRef.current = cameraOpenRequest
    setCameraControlsOpen(true)
  }, [cameraOpenRequest])

  useEffect(() => {
    if (!cameraControlsOpen || !compact) return
    const frame = window.requestAnimationFrame(() => cameraCloseRef.current?.focus())
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      closeCameraControls()
    }
    const closeOnOutsidePointer = (event: PointerEvent) => {
      if (cameraPanelRef.current?.contains(event.target as Node)) return
      closeCameraControls()
    }
    const keepFocusInside = (event: KeyboardEvent) => {
      if (event.key !== 'Tab' || !cameraPanelRef.current) return
      const controls = [...cameraPanelRef.current.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), [tabindex]:not([tabindex="-1"])')]
      if (!controls.length) return
      const first = controls[0]
      const last = controls[controls.length - 1]
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
    }
    const onKeyDown = (event: KeyboardEvent) => {
      closeOnEscape(event)
      keepFocusInside(event)
    }
    window.addEventListener('keydown', onKeyDown)
    window.addEventListener('pointerdown', closeOnOutsidePointer)
    return () => {
      window.cancelAnimationFrame(frame)
      window.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('pointerdown', closeOnOutsidePointer)
    }
  }, [cameraControlsOpen, compact])
  const toolButton = (item: (typeof TOOLS)[number]) => {
    const draggableShape = isCanvasPaletteShape(item.value)
    const disabled = readOnly && !['select', 'hand'].includes(item.value)
    return <button
      key={item.value}
      className={tool === item.value ? 'active' : ''}
      data-canvas-tool={item.value}
      data-tooltip={`${item.label} (${item.key})${draggableShape ? ' · Drag to canvas' : ''}`}
      aria-label={item.label}
      aria-keyshortcuts={item.key}
      aria-pressed={tool === item.value}
      disabled={disabled}
      draggable={draggableShape && !disabled}
      onDragStart={draggableShape && !disabled ? (event) => {
        event.dataTransfer.effectAllowed = 'copy'
        event.dataTransfer.setData(CANVAS_SHAPE_DRAG_TYPE, item.value)
        event.dataTransfer.setData('text/plain', item.label)
      } : undefined}
      onClick={() => store.actions.setTool(item.value)}
    ><Icon>{item.icon}</Icon>{draggableShape && <span className="canvas-tool-rail__drag-cue" aria-hidden="true">⠿</span>}<kbd>{item.key}</kbd></button>
  }
  const cameraControls = cameraControlsOpen ? <section ref={cameraPanelRef} id="canvas-camera-controls" className={`camera-controls${compact ? ' camera-controls--mobile' : ''}`} role={compact ? 'dialog' : undefined} aria-modal={compact || undefined} aria-label="Camera controls">
    <header><div><span>Presentation</span><strong>Camera</strong></div><button ref={cameraCloseRef} type="button" aria-label="Close camera controls" onClick={closeCameraControls}>×</button></header>
    {compact ? <div className="camera-controls__mobile-actions" aria-label="Camera view">
      <button type="button" onClick={fit}>Fit</button>
      <button type="button" aria-pressed={!perspective} onClick={() => setProjection('2d')}>2D</button>
      <button type="button" aria-pressed={perspective} onClick={() => setProjection('3d')}>3D</button>
    </div> : <div className="camera-controls__presets" aria-label="Camera presets">
      <button type="button" onClick={() => applyCameraPreset(90, 0)}>Top</button>
      <button type="button" onClick={() => applyCameraPreset(75, 0)}>Front</button>
    </div>}
    <label><span>Pitch <output>{Math.round(camera.pitch * 180 / Math.PI)}°</output></span><input aria-label="Camera pitch" type="range" min="36" max="90" step="1" value={Math.round(camera.pitch * 180 / Math.PI)} onChange={(event) => updateAngle({ pitch: Number(event.target.value) * Math.PI / 180 })} onPointerUp={commitAngle} onBlur={commitAngle} /></label>
    <label><span>Rotation <output>{Math.round(camera.yaw * 180 / Math.PI)}°</output></span><input aria-label="Camera rotation" type="range" min="-180" max="180" step="1" value={Math.round(camera.yaw * 180 / Math.PI)} onChange={(event) => updateAngle({ yaw: Number(event.target.value) * Math.PI / 180 })} onPointerUp={commitAngle} onBlur={commitAngle} /></label>
    <label><span>Distance <output>{Math.round(camera.distance)}</output></span><input aria-label="Camera distance" type="range" min="300" max={MAX_CAMERA_DISTANCE} step="20" value={camera.distance} onChange={(event) => updateAngle({ distance: Number(event.target.value) })} onPointerUp={commitAngle} onBlur={commitAngle} /></label>
    <button type="button" className="camera-controls__reset" onClick={resetCamera}>Reset camera</button>
  </section> : null

  return <>
    <div className="canvas-tool-rail" role="toolbar" aria-label="Canvas tools" data-tour="canvas-tools">
      {TOOLS.slice(0, 2).map(toolButton)}
      {spaceEnabled && toolButton({ value: 'space', label: 'Create/remove space', key: 'S', icon: 'M9 3v18M15 3v18M2 12h5m-3-3-3 3 3 3m13-3h5m-3-3 3 3-3 3' })}
      <span className="canvas-tool-rail__divider" />
      <button className="canvas-tool-rail__insert" data-tooltip="Add element" aria-label="Add element" disabled={readOnly} onClick={onInsert}><span className="canvas-tool-rail__plus" aria-hidden="true">+</span></button>
      <span className="canvas-tool-rail__divider canvas-tool-rail__divider--before-shapes" />
      {TOOLS.slice(2, 5).map(toolButton)}
      <PencilPopover store={store} readOnly={readOnly} />
      <span className="canvas-tool-rail__divider canvas-tool-rail__divider--after-shapes" />
      {TOOLS.slice(5).map(toolButton)}
      <span className="canvas-tool-rail__divider" />
      <button data-layers-toggle data-tooltip="Layers" type="button" className={layersOpen ? 'active' : ''} aria-label="Layers" aria-expanded={layersOpen} aria-controls="canvas-layers-panel" onClick={onLayersToggle}><Icon>M4 8l8-4 8 4-8 4-8-4zm0 4l8 4 8-4M4 16l8 4 8-4</Icon></button>
    </div>
    <div className={`zoom-bar${cameraControlsOpen ? ' has-camera-controls' : ''}`} role="toolbar" aria-label="Canvas zoom" onWheel={(event) => {
      event.preventDefault()
      event.stopPropagation()
      zoom(Math.exp(-event.deltaY * .0022))
    }}>
      <button aria-label="Zoom out" title="Zoom out" onClick={() => zoom(1 / 1.2)}>−</button>
      <span>{Math.round(camera.zoom * 100)}%</span>
      <button aria-label="Zoom in" title="Zoom in" onClick={() => zoom(1.2)}>+</button>
      {!compact && <>
        <button className="zoom-bar__fit" onClick={fit}>Fit</button>
        <span className="zoom-bar__divider" />
        <button aria-label={perspective ? 'Switch to 2D' : 'Switch to 3D'} onClick={toggleProjection}>{perspective ? '2D' : '3D'}</button>
        <button aria-label="Camera angle" aria-expanded={cameraControlsOpen} aria-controls="canvas-camera-controls" onClick={() => setCameraControlsOpen((open) => !open)}>Camera</button>
      </>}
      {!compact && cameraControls}
    </div>
    {compact && cameraControlsOpen && <div className="camera-controls__scrim" aria-hidden="true" />}
    {compact && cameraControls}
  </>
}
