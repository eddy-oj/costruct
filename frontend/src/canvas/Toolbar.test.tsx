import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BoardDocument } from '../types'
import { createCanvasStore } from './engine/store'
import { cameraForBoardContents } from './fitCamera'
import { Toolbar } from './Toolbar'

const board: BoardDocument = {
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 240, panY: -120, yaw: 0 },
  layers: [], nodes: {}, edges: {}, order: [],
}

afterEach(cleanup)

describe('Toolbar canvas zoom', () => {
  it('labels every canvas tool with a custom tooltip', () => {
    const store = createCanvasStore(board)
    render(<Toolbar store={store} onInsert={() => undefined} />)

    expect(screen.getByRole('button', { name: 'Line' })).toHaveAttribute('data-tooltip', 'Line (L)')
    expect(screen.getByRole('button', { name: 'Add element' })).toHaveAttribute('data-tooltip', 'Add element')
    expect(screen.getByRole('button', { name: 'Layers' })).toHaveAttribute('data-tooltip', 'Layers')
  })

  it('separates the shape tools and supports both click selection and drag placement data', () => {
    const store = createCanvasStore(board)
    render(<Toolbar store={store} onInsert={() => undefined} />)
    const rectangle = screen.getByRole('button', { name: 'Rectangle' })
    const circle = screen.getByRole('button', { name: 'Circle' })
    const text = screen.getByRole('button', { name: 'Text' })
    const setData = vi.fn()

    expect(rectangle.previousElementSibling).toHaveClass('canvas-tool-rail__divider--before-shapes')
    expect(text.nextElementSibling).toHaveClass('canvas-tool-rail__divider--after-shapes')
    expect(rectangle).toHaveAttribute('draggable', 'true')
    expect(circle).toHaveAttribute('draggable', 'true')
    expect(text).toHaveAttribute('draggable', 'true')

    fireEvent.click(rectangle)
    expect(store.$tool.get()).toBe('rect')

    fireEvent.dragStart(circle, { dataTransfer: { effectAllowed: 'none', setData } })
    expect(setData).toHaveBeenCalledWith('application/x-canvas-shape', 'circle')
    expect(setData).toHaveBeenCalledWith('text/plain', 'Circle')
  })

  it('zooms around the current camera centre', () => {
    const store = createCanvasStore(board)
    render(<Toolbar store={store} onInsert={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Zoom in' }))

    expect(store.$camera.get()).toMatchObject({ zoom: 1.2, distance: 1000, panX: 240, panY: -120 })
  })

  it('stops zooming out at two percent and displays the real limit', () => {
    const store = createCanvasStore(board)
    render(<Toolbar store={store} onInsert={() => undefined} />)
    const zoomOut = screen.getByRole('button', { name: 'Zoom out' })
    for (let step = 0; step < 30; step += 1) fireEvent.click(zoomOut)
    expect(store.$camera.get()).toMatchObject({ zoom: .02, distance: 60_000 })
    expect(screen.getByText('2%')).toBeInTheDocument()
  })

  it('uses the closer interactive frame for Fit', () => {
    const content = {
      id: 'wide', board_id: 'board', node_type: 'rect' as const, x: 0, y: 0, width: 1000, height: 500,
      style: {}, label: {}, layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
      payload: {}, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { wide: content }, order: ['wide'] })
    const onFit = vi.fn()
    render(<Toolbar store={store} onInsert={() => undefined} onFit={onFit} />)
    fireEvent.click(screen.getByRole('button', { name: 'Fit' }))
    expect(onFit).toHaveBeenCalledOnce()
    const viewport = { width: window.innerWidth, height: window.innerHeight }
    const expected = cameraForBoardContents([content], store.data.snapshot, viewport)
    const exportFrame = cameraForBoardContents([content], store.data.snapshot, viewport, undefined, 0, undefined, 'export')
    expect(store.$camera.get().zoom).toBeCloseTo(expected.zoom)
    expect(store.$camera.get().zoom).toBeGreaterThan(exportFrame.zoom)
  })

  it('frames only visible layers when fitting a board with distant hidden models', () => {
    const visible = {
      id: 'visible', board_id: 'board', node_type: 'rect' as const, x: 0, y: 0, width: 1000, height: 500,
      style: {}, label: {}, layer_index: 1, lift: 0, parent_node_id: null, locked: false, hidden: false,
      payload: {}, sort_order: 0, revision: 0,
    }
    const hidden = { ...visible, id: 'hidden', layer_index: 0, y: 20000 }
    const store = createCanvasStore({
      ...board,
      layers: [{ id: 'older', name: 'Older model', hidden: true }, { id: 'current', name: 'Current model' }],
      nodes: { visible, hidden }, order: ['visible', 'hidden'],
    })
    render(<Toolbar store={store} onInsert={() => undefined} />)
    fireEvent.click(screen.getByRole('button', { name: 'Fit' }))

    const expected = cameraForBoardContents([visible], store.data.snapshot, { width: window.innerWidth, height: window.innerHeight })
    expect(store.$camera.get().focusY).toBe(expected.focusY)
    expect(store.$camera.get().zoom).toBeCloseTo(expected.zoom)
  })

  it('uses wheel gestures to zoom when the pointer is over the zoom panel', () => {
    const store = createCanvasStore(board)
    render(<Toolbar store={store} onInsert={() => undefined} />)

    fireEvent.wheel(screen.getByRole('toolbar', { name: 'Canvas zoom' }), { deltaX: 0, deltaY: 72 })

    expect(store.$camera.get().zoom).toBeCloseTo(Math.exp(-72 * .0022))
    expect(store.$camera.get().distance).toBeCloseTo(1200 / Math.exp(-72 * .0022))
  })

  it('keeps only zoom controls visible in the compact bar and opens camera actions on request', async () => {
    const store = createCanvasStore(board)
    const onFit = vi.fn()
    const transition = vi.spyOn(store.actions, 'transitionCamera').mockImplementation(() => undefined)
    const view = render(<Toolbar store={store} onInsert={() => undefined} compact cameraOpenRequest={0} onFit={onFit} />)

    const zoomBar = screen.getByRole('toolbar', { name: 'Canvas zoom' })
    expect(zoomBar.querySelectorAll('button')).toHaveLength(2)
    expect(screen.queryByRole('button', { name: 'Fit' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Camera angle' })).not.toBeInTheDocument()

    view.rerender(<Toolbar store={store} onInsert={() => undefined} compact cameraOpenRequest={1} onFit={onFit} />)
    await screen.findByRole('dialog', { name: 'Camera controls' })
    await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Close camera controls' })).toHaveFocus())
    expect(screen.getByRole('button', { name: '2D' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: '3D' })).toHaveAttribute('aria-pressed', 'false')

    fireEvent.click(screen.getByRole('button', { name: 'Fit' }))
    fireEvent.click(screen.getByRole('button', { name: '3D' }))

    expect(onFit).toHaveBeenCalledOnce()
    expect(transition).toHaveBeenCalledWith({ pitch: 75 * Math.PI / 180, yaw: 0 }, 420)

    view.unmount()
    render(<Toolbar store={store} onInsert={() => undefined} compact cameraOpenRequest={1} />)
    expect(screen.queryByRole('dialog', { name: 'Camera controls' })).not.toBeInTheDocument()
  })

  it('offers camera presets and precise pitch, rotation, and distance controls', () => {
    const store = createCanvasStore(board)
    const onViewModeChange = vi.fn()
    render(<Toolbar store={store} onInsert={() => undefined} onViewModeChange={onViewModeChange} />)

    fireEvent.click(screen.getByRole('button', { name: 'Camera angle' }))
    expect(screen.getByRole('button', { name: 'Top' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Front' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Left' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Right' })).not.toBeInTheDocument()
    fireEvent.change(screen.getByRole('slider', { name: 'Camera pitch' }), { target: { value: '60' } })
    fireEvent.change(screen.getByRole('slider', { name: 'Camera rotation' }), { target: { value: '35' } })
    fireEvent.change(screen.getByRole('slider', { name: 'Camera distance' }), { target: { value: '900' } })
    fireEvent.pointerUp(screen.getByRole('slider', { name: 'Camera distance' }))

    expect(store.$camera.get()).toMatchObject({
      pitch: 60 * Math.PI / 180,
      yaw: 35 * Math.PI / 180,
      distance: 900,
    })
    expect(store.$cameraRevision.get()).toBe(1)
    expect(onViewModeChange).toHaveBeenCalledWith('3d')
  })

  it('changes projection without fitting or changing zoom, focus, distance, or pan', () => {
    const store = createCanvasStore(board)
    const transition = vi.spyOn(store.actions, 'transitionCamera').mockImplementation(() => undefined)
    const onViewModeChange = vi.fn()
    render(<Toolbar store={store} onInsert={() => undefined} onViewModeChange={onViewModeChange} />)

    fireEvent.click(screen.getByRole('button', { name: 'Switch to 3D' }))

    expect(transition).toHaveBeenCalledWith({ pitch: 75 * Math.PI / 180, yaw: 0 }, 420)
    expect(transition.mock.calls[0][0]).not.toHaveProperty('zoom')
    expect(transition.mock.calls[0][0]).not.toHaveProperty('distance')
    expect(transition.mock.calls[0][0]).not.toHaveProperty('focusX')
    expect(transition.mock.calls[0][0]).not.toHaveProperty('panX')
    expect(onViewModeChange).toHaveBeenCalledOnce()
    expect(onViewModeChange).toHaveBeenCalledWith('3d')
  })

  it('returns to 2D without changing the existing camera scale or centre', () => {
    const store = createCanvasStore({
      ...board,
      camera: { ...board.camera, pitch: 68 * Math.PI / 180, yaw: .4, zoom: 1.8, distance: 860 },
    })
    const transition = vi.spyOn(store.actions, 'transitionCamera').mockImplementation(() => undefined)
    const onViewModeChange = vi.fn()
    render(<Toolbar store={store} onInsert={() => undefined} onViewModeChange={onViewModeChange} />)

    fireEvent.click(screen.getByRole('button', { name: 'Switch to 2D' }))

    expect(transition).toHaveBeenCalledWith({ pitch: Math.PI / 2, yaw: 0 }, 420)
    expect(transition.mock.calls[0][0]).not.toHaveProperty('zoom')
    expect(transition.mock.calls[0][0]).not.toHaveProperty('distance')
    expect(transition.mock.calls[0][0]).not.toHaveProperty('focusX')
    expect(transition.mock.calls[0][0]).not.toHaveProperty('panX')
    expect(onViewModeChange).toHaveBeenCalledOnce()
    expect(onViewModeChange).toHaveBeenCalledWith('2d')
  })

  it('reports top-down and perspective presets as deliberate mode changes', () => {
    const store = createCanvasStore(board)
    const onViewModeChange = vi.fn()
    vi.spyOn(store.actions, 'transitionCamera').mockImplementation(() => undefined)
    render(<Toolbar store={store} onInsert={() => undefined} onViewModeChange={onViewModeChange} />)

    fireEvent.click(screen.getByRole('button', { name: 'Camera angle' }))
    fireEvent.click(screen.getByRole('button', { name: 'Top' }))
    fireEvent.click(screen.getByRole('button', { name: 'Front' }))
    fireEvent.click(screen.getByRole('button', { name: 'Reset camera' }))

    expect(onViewModeChange.mock.calls).toEqual([['2d'], ['3d'], ['3d']])
  })
})
