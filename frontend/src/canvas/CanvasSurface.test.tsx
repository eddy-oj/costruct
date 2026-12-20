import { act, fireEvent, render as testingRender, screen, waitFor, within } from '@testing-library/react'
import { createRef, type ReactElement } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { DialogProvider } from '../dialogs/DialogProvider'
import type { BoardDocument, BoardSnapshot, CanvasNode } from '../types'
import { createCameraProjector } from './cameraTransform'
import { createCanvasStore } from './engine/store'

const engineMock = vi.hoisted(() => ({
  options: null as {
    onScheduleMove?: (...args: unknown[]) => void
    onTimelineTaskTypeChange?: (taskId: string, isMilestone: boolean) => void
    onOpenTimelineTaskNotes?: (taskId: string, intent: 'notes' | 'block' | 'blocked-notes') => void
    onTimelineBranchToggle?: (timelineTaskId: string) => void
    onRevealTimelineTaskInTable?: (timelineNodeId: string, timelineTaskId: string) => void
    onCreateTimelineTask?: (intent: import('../types').TimelineTaskCreationIntent) => void
    onUndo?: () => void
    onRedo?: () => void
    onAskOrAddWithAI?: (request: { prompt: string; nodeIds: string[]; edgeIds: string[]; canvasPosition: { x: number; y: number; layerIndex: number } }) => void
    onInsertAt?: (point: { x: number; y: number }) => void
    onCreateItemAt?: (point: { x: number; y: number }) => void
    onEditItem?: (modelObjectId: string, nodeId?: string) => void
    onCropImage?: (node: CanvasNode) => void
    onOpenBoardReference?: (boardId: string, nodeId?: string) => void
    onOpenContentLinks?: (nodeId: string, anchor: { x: number; y: number }) => void
    onOpenDbmlTableInstances?: (tableId: string) => void
    onViewModeChange?: (mode: '2d' | '3d') => void
    onCanvasNodeDrop?: (intent: { kind: 'attachment' | 'group' | 'timeline-task' | 'dbml-table-group'; sourceId: string; sourceIds?: readonly string[]; anchorId?: string; relationship?: 'visual-attachment' | 'semantic-child'; targetId: string; position?: { x: number; y: number } }, timelineTarget: { timelineId: string; laneId: string | null; date: string } | null) => void
  } | null,
  handleOverlayWheel: vi.fn<(event: WheelEvent) => boolean>(() => false),
  panCanvasByWheel: vi.fn<(deltaX: number, deltaY: number) => boolean>(() => false),
  captureViewportPng: vi.fn<(disableEdgeAnimation?: boolean, themeOverride?: unknown) => Promise<Blob>>(async () => new Blob(['capture'], { type: 'image/png' })),
  setMaximisedTimelineViewport: vi.fn(),
  setMaximisedTimelineScroll: vi.fn(),
  resolveCanvasPoint: vi.fn<(clientX: number, clientY: number) => { x: number; y: number } | null>(() => null),
}))

vi.mock('./engine/CanvasEngine', () => ({
  CanvasEngine: class {
    constructor(options: {
      onScheduleMove?: (...args: unknown[]) => void
      onTimelineTaskTypeChange?: (taskId: string, isMilestone: boolean) => void
      onOpenTimelineTaskNotes?: (taskId: string, intent: 'notes' | 'block' | 'blocked-notes') => void
      onTimelineBranchToggle?: (timelineTaskId: string) => void
      onRevealTimelineTaskInTable?: (timelineNodeId: string, timelineTaskId: string) => void
      onCreateTimelineTask?: (intent: import('../types').TimelineTaskCreationIntent) => void
      onUndo?: () => void
      onRedo?: () => void
      onAskOrAddWithAI?: (request: { prompt: string; nodeIds: string[]; edgeIds: string[]; canvasPosition: { x: number; y: number; layerIndex: number } }) => void
      onInsertAt?: (point: { x: number; y: number }) => void
      onCreateItemAt?: (point: { x: number; y: number }) => void
      onEditItem?: (modelObjectId: string, nodeId?: string) => void
      onCropImage?: (node: CanvasNode) => void
      onOpenBoardReference?: (boardId: string, nodeId?: string) => void
      onOpenContentLinks?: (nodeId: string, anchor: { x: number; y: number }) => void
      onOpenDbmlTableInstances?: (tableId: string) => void
      onViewModeChange?: (mode: '2d' | '3d') => void
      onCanvasNodeDrop?: (intent: { kind: 'attachment' | 'group' | 'timeline-task' | 'dbml-table-group'; sourceId: string; sourceIds?: readonly string[]; anchorId?: string; relationship?: 'visual-attachment' | 'semantic-child'; targetId: string; position?: { x: number; y: number } }, timelineTarget: { timelineId: string; laneId: string | null; date: string } | null) => void
    }) {
      engineMock.options = options
    }
    mount() { return Promise.resolve() }
    destroy() {}
    setSnapshot() {}
    setTimelineBranchStates() {}
    setTheme() {}
    setMaximisedTimelineViewport(viewport: { nodeId: string; width: number; height: number } | null) { engineMock.setMaximisedTimelineViewport(viewport) }
    setMaximisedTimelineScroll(nodeId: string, axis: 'x' | 'y', value: number) { engineMock.setMaximisedTimelineScroll(nodeId, axis, value) }
    exportPng() {}
    captureViewportPng(disableEdgeAnimation?: boolean, themeOverride?: unknown) { return engineMock.captureViewportPng(disableEdgeAnimation, themeOverride) }
    resolveCanvasPoint(clientX: number, clientY: number) { return engineMock.resolveCanvasPoint(clientX, clientY) }
    resolveTimelineTaskDrop() { return null }
    resolveTimelineDrop() { return null }
    handleOverlayWheel(event: WheelEvent) { return engineMock.handleOverlayWheel(event) }
    panCanvasByWheel(deltaX: number, deltaY: number) { return engineMock.panCanvasByWheel(deltaX, deltaY) }
  },
}))

import { CanvasSurface } from './CanvasSurface'

const render = (ui: ReactElement) => testingRender(ui, { wrapper: DialogProvider })

const observedResizeTargets: Element[] = []
vi.stubGlobal('ResizeObserver', class {
  observe(target: Element) { observedResizeTargets.push(target) }
  disconnect() {}
})

const board: BoardDocument = {
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: {}, edges: {}, order: [],
}

const snapshot: BoardSnapshot = {
  board: { id: 'board', project_id: 'project', name: 'Board', camera: board.camera, layers: [], revision: 0 },
  nodes: [], edges: [], timelinePlacements: [], timelines: [], lanes: [], timelineTasks: [], timelineDependencies: [], tasks: [], assignments: [],
}

const requiredProps = {
  onDeleteTimelineTask: () => undefined,
  onDependencyPick: () => undefined,
  onTimelineTaskStatusChange: () => undefined,
  onTimelineTaskTypeChange: () => undefined,
  onManageTimelineTaskDependencies: () => undefined,
  onAssignTimelineTask: () => undefined,
  onAssignmentDrop: () => undefined,
}

describe('CanvasSurface timeline callbacks', () => {
  it('forwards the DBML example-instance action to its dialog owner', () => {
    const store = createCanvasStore(board, snapshot)
    const onOpenDbmlTableInstances = vi.fn()
    render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onOpenDbmlTableInstances={onOpenDbmlTableInstances} {...requiredProps} />)
    engineMock.options?.onOpenDbmlTableInstances?.('orders')
    expect(onOpenDbmlTableInstances).toHaveBeenCalledWith('orders')
  })

  it('forwards editable chart creation intents and suppresses them for read-only users', () => {
    const store = createCanvasStore(board, snapshot)
    const onCreateTimelineTask = vi.fn()
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onCreateTimelineTask={onCreateTimelineTask} {...requiredProps} />)

    const intent = { timelineId: 'timeline-1', timelineNodeId: 'node-1', anchorTimelineTaskId: 'item-1', position: 'before' as const, origin: 'canvas' as const }
    engineMock.options?.onCreateTimelineTask?.(intent)
    expect(onCreateTimelineTask).toHaveBeenCalledWith(intent)

    view.rerender(<CanvasSurface store={store} snapshot={snapshot} canEditTimeline={false} onScheduleMove={() => undefined} onCreateTimelineTask={onCreateTimelineTask} {...requiredProps} />)
    expect(engineMock.options?.onCreateTimelineTask).toBeUndefined()
  })

  it('opens timeline header actions, moves the whole timeline to another layer, and forwards task creation', () => {
    const timelineNode: CanvasNode = {
      id: 'timeline-node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({
      ...board,
      layers: [
        { id: 'ground', name: 'Ground', isDefault: true },
        { id: 'planning', name: 'Planning' },
      ],
      nodes: { [timelineNode.id]: timelineNode },
      order: [timelineNode.id],
    }, snapshot)
    const onCreateTask = vi.fn()
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 720, contentChartWidth: 720, contentChartHeight: 320, contentTableHeight: 0, renderedWidth: 720, tableHeight: 0,
        header: <span>Timeline controls</span>, onCreateTask,
      }]}
    />)

    fireEvent.contextMenu(view.container.querySelector('.timeline-object-header')!, { clientX: 30, clientY: 40 })
    let menu = screen.getByRole('menu', { name: 'Timeline actions' })
    expect(within(menu).getAllByRole('menuitem').map((button) => button.textContent)).toEqual(['Add new task', 'Layering›'])
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Layering' }))
    const layers = screen.getByRole('menu', { name: 'Move timeline to layer' })
    expect(within(layers).getAllByRole('menuitemradio').map((button) => button.textContent)).toEqual(['Planning', '✓ Ground'])
    fireEvent.click(within(layers).getByRole('menuitemradio', { name: 'Planning' }))
    expect(store.doc.board.nodes[timelineNode.id].layer_index).toBe(1)

    fireEvent.contextMenu(view.container.querySelector('.timeline-object-header')!, { clientX: 30, clientY: 40 })
    menu = screen.getByRole('menu', { name: 'Timeline actions' })
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Add new task' }))
    expect(onCreateTask).toHaveBeenCalledOnce()
  })

  it('forwards timeline note requests without requiring timeline edit access', () => {
    const store = createCanvasStore(board, snapshot)
    const onOpenTimelineTaskNotes = vi.fn()
    render(<CanvasSurface store={store} snapshot={snapshot} canEditTimeline={false} onScheduleMove={() => undefined} onOpenTimelineTaskNotes={onOpenTimelineTaskNotes} {...requiredProps} />)

    engineMock.options?.onOpenTimelineTaskNotes?.('task-1', 'blocked-notes')

    expect(onOpenTimelineTaskNotes).toHaveBeenCalledWith('task-1', 'blocked-notes')
  })

  it('forwards asynchronous viewport capture through its imperative handle', async () => {
    const store = createCanvasStore(board, snapshot)
    const surfaceRef = createRef<import('./CanvasSurface').CanvasSurfaceHandle>()
    render(<CanvasSurface ref={surfaceRef} store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps} />)

    await expect(surfaceRef.current?.captureViewportPng(true)).resolves.toBeInstanceOf(Blob)
    expect(engineMock.captureViewportPng).toHaveBeenCalledWith(true, undefined)
  })

  it('forwards deliberate engine view-mode changes to the workspace', () => {
    const store = createCanvasStore(board, snapshot)
    const onViewModeChange = vi.fn()
    render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onViewModeChange={onViewModeChange} {...requiredProps} />)

    engineMock.options?.onViewModeChange?.('2d')

    expect(onViewModeChange).toHaveBeenCalledWith('2d')
  })

  it('scrolls, pans, focuses, and highlights a context-menu table reveal', async () => {
    const timelineNode: CanvasNode = {
      id: 'timeline-node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { [timelineNode.id]: timelineNode }, order: [timelineNode.id] }, snapshot)
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 720, contentChartWidth: 720, contentChartHeight: 320, contentTableHeight: 600, renderedWidth: 720, tableHeight: 280,
        header: <span>Timeline controls</span>,
        table: <section className="timeline-table"><div className="timeline-table__scroll"><table><tbody><tr tabIndex={-1} data-timeline-item-id="item"><td>Target row</td></tr></tbody></table></div></section>,
      }]}
    />)
    const stage = view.container.querySelector('.canvas-stage') as HTMLElement
    const scroller = view.container.querySelector('.timeline-table__scroll') as HTMLElement
    const row = view.container.querySelector('tr[data-timeline-item-id="item"]') as HTMLTableRowElement
    Object.defineProperties(stage, { clientWidth: { value: 1000 }, clientHeight: { value: 700 } })
    Object.defineProperties(scroller, { clientHeight: { value: 250 }, scrollHeight: { value: 650 } })
    Object.defineProperties(row, { offsetTop: { value: 330 }, offsetHeight: { value: 30 } })
    vi.spyOn(stage, 'getBoundingClientRect').mockReturnValue({ left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}) })
    vi.spyOn(scroller, 'getBoundingClientRect').mockReturnValue({ left: 100, top: 400, right: 900, bottom: 650, width: 800, height: 250, x: 100, y: 400, toJSON: () => ({}) })
    vi.spyOn(row, 'getBoundingClientRect').mockReturnValue({ left: 100, top: 600, right: 900, bottom: 630, width: 800, height: 30, x: 100, y: 600, toJSON: () => ({}) })
    const initialCamera = { ...store.$camera.get() }

    act(() => engineMock.options?.onRevealTimelineTaskInTable?.('timeline-node', 'item'))

    await waitFor(() => expect(row).toHaveClass('timeline-table-row--revealed'))
    expect(scroller.scrollTop).toBe(270)
    expect(row).toHaveFocus()
    expect(store.$timelineTaskSelection.get()).toBe('item')
    expect(store.$camera.get()).not.toEqual(initialCamera)
  })

  it('reveals a maximised timeline row without panning its canvas camera', async () => {
    const timelineNode: CanvasNode = {
      id: 'timeline-node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, camera: { ...board.camera, zoom: .6, panY: 42 }, nodes: { [timelineNode.id]: timelineNode }, order: [timelineNode.id] }, snapshot)
    const surfaceRef = createRef<import('./CanvasSurface').CanvasSurfaceHandle>()
    const view = render(<CanvasSurface
      ref={surfaceRef} store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 720, contentChartWidth: 720, contentChartHeight: 320, contentTableHeight: 600, renderedWidth: 720, tableHeight: 280,
        header: <span>Timeline controls</span>,
        table: <section className="timeline-table"><div className="timeline-table__scroll"><table><tbody><tr tabIndex={-1} data-timeline-item-id="item"><td>Target row</td></tr></tbody></table></div></section>,
      }]}
    />)
    const stage = view.container.querySelector('.canvas-stage') as HTMLElement
    const scroller = view.container.querySelector('.timeline-table__scroll') as HTMLElement
    const row = view.container.querySelector('tr[data-timeline-item-id="item"]') as HTMLTableRowElement
    Object.defineProperties(stage, { clientWidth: { value: 1000 }, clientHeight: { value: 700 } })
    Object.defineProperties(scroller, { clientHeight: { value: 250 }, scrollHeight: { value: 650 } })
    Object.defineProperties(row, { offsetTop: { value: 330 }, offsetHeight: { value: 30 } })
    vi.spyOn(stage, 'getBoundingClientRect').mockReturnValue({ left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}) })
    vi.spyOn(scroller, 'getBoundingClientRect').mockReturnValue({ left: 100, top: 400, right: 900, bottom: 650, width: 800, height: 250, x: 100, y: 400, toJSON: () => ({}) })
    vi.spyOn(row, 'getBoundingClientRect').mockReturnValue({ left: 100, top: 600, right: 900, bottom: 630, width: 800, height: 30, x: 100, y: 600, toJSON: () => ({}) })

    act(() => surfaceRef.current?.maximiseTimeline(timelineNode.id))
    await waitFor(() => expect(store.$camera.get()).toMatchObject({ zoom: 1, panY: 0 }))
    const maximisedCamera = { ...store.$camera.get() }
    act(() => engineMock.options?.onRevealTimelineTaskInTable?.(timelineNode.id, 'item'))

    await waitFor(() => expect(row).toHaveClass('timeline-table-row--revealed'))
    expect(scroller.scrollTop).toBe(270)
    expect(store.$camera.get()).toEqual(maximisedCamera)
    act(() => surfaceRef.current?.restoreTimeline())
    view.unmount()
  })

  it('opens an engine context-menu crop request and applies a non-destructive image crop draft', async () => {
    const image: CanvasNode = {
      id: 'image', board_id: 'board', node_type: 'image', x: 10, y: 20, width: 200, height: 100,
      style: {}, label: { text: 'Photo' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { src: '/photo.png', crop: { x: .2, y: .2, width: .6, height: .6 } }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { image }, order: ['image'] }, snapshot)
    store.actions.setSelection(['image'])
    render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps} />)

    act(() => engineMock.options?.onCropImage?.(image))
    expect(await screen.findByRole('dialog', { name: 'Crop Photo' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Reset' }))
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Crop left percentage' }), { target: { value: '10' } })
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Crop top percentage' }), { target: { value: '20' } })
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Crop width percentage' }), { target: { value: '70' } })
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Crop height percentage' }), { target: { value: '60' } })
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))

    expect(store.doc.board.nodes.image.payload.crop).toEqual({ x: .1, y: .2, width: .7, height: .6 })
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Crop Photo' })).not.toBeInTheDocument())
  })

  it('does not layer a legacy fixed glow over the themed board canvas', () => {
    const store = createCanvasStore(board, snapshot)
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps} />)

    expect(view.container.querySelector('.canvas-background-glow')).not.toBeInTheDocument()
    expect(view.container.querySelector('.canvas-surface')).toBeInTheDocument()
  })

  it('keeps the canvas context menu dark and legible in every app theme', () => {
    const store = createCanvasStore(board, snapshot)
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps} />)
    const shadowStyles = view.container.querySelector('.canvas-surface')?.shadowRoot?.querySelector('style')?.textContent

    expect(shadowStyles).toContain('.canvas-context-menu')
    expect(shadowStyles).toContain('color:#dce7f2; background:#0b1420')
    expect(shadowStyles).toContain('.canvas-context-menu button:hover { color:#f8fafc; background:#17273a; }')
  })

  it('maximises into a 1:1 split workspace with a centred top-down camera', () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 100, y: 200, width: 800, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 2, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const initialCamera = { focusX: 17, focusY: 29, zoom: .7, pitch: .9, distance: 980, panX: 31, panY: -24, yaw: .35 }
    const store = createCanvasStore({ ...board, camera: initialCamera, nodes: { [timelineNode.id]: timelineNode }, order: [timelineNode.id] }, snapshot)
    const surfaceRef = createRef<import('./CanvasSurface').CanvasSurfaceHandle>()
    const view = render(<CanvasSurface
      ref={surfaceRef} store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 800, contentChartWidth: 800, contentChartHeight: 320, contentTableHeight: 180, renderedWidth: 800, tableHeight: 180,
        header: <span>Timeline</span>, table: <span>Table</span>,
      }]}
    />)
    const stage = view.container.querySelector('.canvas-stage') as HTMLElement
    Object.defineProperties(stage, { clientWidth: { value: 1000 }, clientHeight: { value: 700 } })

    act(() => surfaceRef.current?.maximiseTimeline('node'))

    expect(engineMock.setMaximisedTimelineViewport).toHaveBeenCalledWith(expect.objectContaining({ nodeId: 'node', width: 1000 }))
    expect(store.$camera.get()).toEqual({
      focusX: 600, focusY: 550, zoom: 1, pitch: Math.PI / 2,
      distance: 980, panX: 0, panY: 0, yaw: 0,
    })
    expect(store.doc.board.camera).toEqual(initialCamera)
    expect(store.$activeLayer.get()).toBe(2)
    expect(stage).toHaveClass('canvas-stage--timeline-maximised')
    const maximisedFrame = view.container.querySelector('.timeline-object-frame--maximised') as HTMLElement
    expect(maximisedFrame).toBeInTheDocument()
    expect(maximisedFrame).toHaveAttribute('data-canvas-position-locked', 'true')
    expect(view.container.querySelector('.timeline-sticky-scrollbars--maximised')).toBeInTheDocument()
    expect(view.container.querySelectorAll('.timeline-sticky-scrollbars--maximised .timeline-sticky-scrollbar')).toHaveLength(4)
    expect(view.container.querySelector('[aria-label="Timeline horizontal scroll"]')).toHaveAttribute('data-scrollable', 'false')
    expect(view.container.querySelector('[aria-label="Timeline vertical scroll"]')).toHaveAttribute('data-scrollable', 'false')
    const revisionBeforeScroll = store.$revision.get()
    const chartHorizontal = view.container.querySelector('[aria-label="Timeline horizontal scroll"]') as HTMLElement
    engineMock.setMaximisedTimelineScroll.mockClear()
    chartHorizontal.scrollLeft = 77
    fireEvent.scroll(chartHorizontal)
    expect(engineMock.setMaximisedTimelineScroll).toHaveBeenCalledWith('node', 'x', 77)
    expect(store.doc.board.nodes.node.payload.timelineScrollX).toBeUndefined()
    expect(store.$revision.get()).toBe(revisionBeforeScroll)
    const placementBeforeDrag = { x: store.doc.board.nodes.node.x, y: store.doc.board.nodes.node.y }
    fireEvent.pointerDown(maximisedFrame.querySelector('.timeline-object-header')!, { button: 0, pointerId: 51, clientX: 120, clientY: 22 })
    fireEvent.pointerMove(maximisedFrame.querySelector('.timeline-object-header')!, { buttons: 1, pointerId: 51, clientX: 420, clientY: 180 })
    fireEvent.pointerUp(maximisedFrame.querySelector('.timeline-object-header')!, { button: 0, pointerId: 51, clientX: 420, clientY: 180 })
    expect({ x: store.doc.board.nodes.node.x, y: store.doc.board.nodes.node.y }).toEqual(placementBeforeDrag)
    const divider = screen.getByRole('separator', { name: 'Resize timeline table dock' })
    expect(divider).toHaveAttribute('aria-valuenow', '343')
    fireEvent.keyDown(divider, { key: 'ArrowUp' })
    expect(divider).toHaveAttribute('aria-valuenow', '359')
    fireEvent.doubleClick(divider)
    expect(divider).toHaveAttribute('aria-valuenow', '343')
    expect(screen.getByRole('button', { name: 'Close maximised timeline view' })).toBeInTheDocument()
  })

  it('hides unrelated timeline controllers and resize controls while maximised', () => {
    const makeNode = (id: string, x: number): CanvasNode => ({
      id, board_id: 'board', node_type: 'timeline', x, y: 30, width: 720, height: 320,
      style: {}, label: { text: id }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: id, displayMode: 'both' }, sort_order: 0, revision: 0,
    })
    const first = makeNode('first', 20)
    const second = makeNode('second', 800)
    const store = createCanvasStore({ ...board, nodes: { first, second }, order: ['first', 'second'] }, snapshot)
    store.actions.setSelection(['first'])
    const surfaceRef = createRef<import('./CanvasSurface').CanvasSurfaceHandle>()
    const overlay = (node: CanvasNode) => ({
      node, chartHeight: 320, contentWidth: 720, contentChartWidth: 720, contentChartHeight: 320, contentTableHeight: 180, renderedWidth: 720, tableHeight: 180,
      header: <span>{node.id}</span>, table: <span>Table</span>,
    })
    const view = render(<CanvasSurface ref={surfaceRef} store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps} timelineOverlays={[overlay(first), overlay(second)]} />)
    expect(view.container.querySelector('[aria-label="Timeline container resize controls"]')).toBeInTheDocument()

    act(() => surfaceRef.current?.maximiseTimeline('first'))

    expect(view.container.querySelector('[aria-label="Timeline container resize controls"]')).not.toBeInTheDocument()
    expect(view.container.querySelector('[data-timeline-controller="second"]')).toHaveClass('timeline-controller--hidden')
    expect(view.container.querySelectorAll('.timeline-sticky-scrollbars')).toHaveLength(1)
    expect(view.container.querySelector('[data-timeline-scrollbars="first"]')).toBeInTheDocument()
  })

  it('restores every saved camera field exactly after maximising', () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const initialCamera = { focusX: 82, focusY: -14, zoom: 1.7, pitch: .88, distance: 735, panX: -42, panY: 61, yaw: -.27 }
    const store = createCanvasStore({ ...board, camera: initialCamera, nodes: { node: timelineNode }, order: ['node'] }, snapshot)
    const surfaceRef = createRef<import('./CanvasSurface').CanvasSurfaceHandle>()
    const view = render(<CanvasSurface
      ref={surfaceRef} store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 720, contentChartWidth: 720, contentChartHeight: 320, contentTableHeight: 180, renderedWidth: 720, tableHeight: 180,
        header: <span>Timeline</span>, table: <span>Table</span>,
      }]}
    />)

    act(() => surfaceRef.current?.maximiseTimeline('node'))
    fireEvent.click(view.container.querySelector('[aria-label="Close maximised timeline view"]') as HTMLElement)

    expect(store.$camera.get()).toEqual(initialCamera)
    expect(store.doc.board.camera).toEqual(initialCamera)
    expect(view.container.querySelector('.canvas-stage')).not.toHaveClass('canvas-stage--timeline-maximised')

    act(() => surfaceRef.current?.maximiseTimeline('node'))
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(store.$camera.get()).toEqual(initialCamera)
    expect(view.container.querySelector('.canvas-stage')).not.toHaveClass('canvas-stage--timeline-maximised')
  })

  it('does not let middle-button panning persist a temporary maximised camera', () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const initialCamera = { focusX: 82, focusY: -14, zoom: 1.7, pitch: .88, distance: 735, panX: -42, panY: 61, yaw: -.27 }
    const store = createCanvasStore({ ...board, camera: initialCamera, nodes: { node: timelineNode }, order: ['node'] }, snapshot)
    const surfaceRef = createRef<import('./CanvasSurface').CanvasSurfaceHandle>()
    const view = render(<CanvasSurface
      ref={surfaceRef} store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 720, contentChartWidth: 720, contentChartHeight: 320, contentTableHeight: 180, renderedWidth: 720, tableHeight: 180,
        header: <span>Timeline</span>, table: <span>Table</span>,
      }]}
    />)
    const stage = view.container.querySelector('.canvas-stage') as HTMLElement
    Object.defineProperties(stage, { clientWidth: { value: 900 }, clientHeight: { value: 600 } })
    act(() => surfaceRef.current?.maximiseTimeline('node'))
    const maximisedCamera = { ...store.$camera.get() }

    fireEvent.pointerDown(stage, { button: 1, pointerId: 7, clientX: 100, clientY: 100 })
    fireEvent.pointerMove(stage, { buttons: 4, pointerId: 7, clientX: 220, clientY: 180 })
    fireEvent.pointerUp(stage, { button: 1, pointerId: 7, clientX: 220, clientY: 180 })

    expect(store.$camera.get()).toEqual(maximisedCamera)
    expect(store.doc.board.camera).toEqual(initialCamera)
    act(() => surfaceRef.current?.restoreTimeline())
    expect(store.$camera.get()).toEqual(initialCamera)
    expect(store.doc.board.camera).toEqual(initialCamera)
  })

  it('uses a cancellable native wheel listener for timeline overlays', () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { [timelineNode.id]: timelineNode }, order: [timelineNode.id] }, snapshot)
    engineMock.handleOverlayWheel.mockImplementation((event) => {
      event.preventDefault()
      return true
    })
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 720, contentChartWidth: 720, contentChartHeight: 320, contentTableHeight: 180, renderedWidth: 720, tableHeight: 180,
        header: <span>Timeline controls</span>, table: <span>Timeline table</span>,
      }]}
    />)
    const overlay = view.container.querySelector('.timeline-object-table') as HTMLElement
    const wheel = new WheelEvent('wheel', { bubbles: true, cancelable: true, deltaY: 100 })

    expect(overlay.dispatchEvent(wheel)).toBe(false)
    expect(wheel.defaultPrevented).toBe(true)
    expect(engineMock.handleOverlayWheel).toHaveBeenCalledWith(wheel)

    engineMock.handleOverlayWheel.mockReset()
  })

  it('routes a physical mouse wheel over the table to canvas zoom without scrolling the table', () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { [timelineNode.id]: timelineNode }, order: [timelineNode.id] }, snapshot)
    engineMock.handleOverlayWheel.mockImplementation((event) => { event.preventDefault(); return true })
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 720, contentChartWidth: 720, contentChartHeight: 320, contentTableHeight: 520, renderedWidth: 720, tableHeight: 180,
        header: <span>Timeline controls</span>, table: <section className="timeline-table"><header className="timeline-table__title">Activities</header><div className="timeline-table__scroll">Rows</div></section>,
      }]}
    />)
    const scroller = view.container.querySelector('.timeline-table__scroll') as HTMLElement
    Object.defineProperty(scroller, 'clientHeight', { value: 180 })
    Object.defineProperty(scroller, 'scrollHeight', { value: 520 })
    const wheel = new WheelEvent('wheel', { bubbles: true, cancelable: true, deltaY: 100 })

    expect(scroller.dispatchEvent(wheel)).toBe(false)
    expect(scroller.scrollTop).toBe(0)
    expect(engineMock.handleOverlayWheel).toHaveBeenCalledWith(wheel)
  })

  it('routes a two-axis trackpad gesture over the table to canvas pan without scrolling the table', () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { [timelineNode.id]: timelineNode }, order: [timelineNode.id] }, snapshot)
    engineMock.handleOverlayWheel.mockClear()
    engineMock.handleOverlayWheel.mockImplementation((event) => { event.preventDefault(); return true })
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 960, contentChartWidth: 960, contentChartHeight: 520, contentTableHeight: 520, renderedWidth: 720, tableHeight: 180,
        header: <span>Timeline controls</span>, table: <section className="timeline-table"><div className="timeline-table__scroll">Rows</div></section>,
      }]}
    />)
    const stage = view.container.querySelector('.canvas-stage') as HTMLElement
    const scroller = view.container.querySelector('.timeline-table__scroll') as HTMLElement
    Object.defineProperties(scroller, {
      clientHeight: { value: 180 }, scrollHeight: { value: 520 },
      clientWidth: { value: 720 }, scrollWidth: { value: 960 },
    })

    scroller.dispatchEvent(new WheelEvent('wheel', { bubbles: true, cancelable: true, deltaX: 12, deltaY: 8 }))
    stage.dispatchEvent(new WheelEvent('wheel', { bubbles: true, cancelable: true, deltaX: 10, deltaY: 7 }))

    expect(scroller.scrollLeft).toBe(0)
    expect(scroller.scrollTop).toBe(0)
    expect(engineMock.handleOverlayWheel).toHaveBeenCalledOnce()
  })

  it('locks maximised wheel and trackpad gestures to the chart or table under the pointer', () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { node: timelineNode }, order: ['node'] }, snapshot)
    const persistedCamera = { ...store.doc.board.camera }
    const surfaceRef = createRef<import('./CanvasSurface').CanvasSurfaceHandle>()
    const view = render(<CanvasSurface
      ref={surfaceRef} store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 1600, contentChartWidth: 1600, contentChartHeight: 900, contentTableHeight: 900, renderedWidth: 720, tableHeight: 180,
        header: <span>Timeline controls</span>, table: <section className="timeline-table"><header className="timeline-table__title">Activities</header><div className="timeline-table__scroll">Rows</div></section>,
      }]}
    />)
    const stage = view.container.querySelector('.canvas-stage') as HTMLElement
    Object.defineProperties(stage, { clientWidth: { value: 1000 }, clientHeight: { value: 700 } })
    act(() => surfaceRef.current?.maximiseTimeline('node'))
    const maximisedCamera = { ...store.$camera.get() }
    const revisionBeforeScroll = store.$revision.get()
    engineMock.setMaximisedTimelineScroll.mockClear()
    const header = view.container.querySelector('.timeline-object-header') as HTMLElement
    const chart = view.container.querySelector('.timeline-object-chart-region') as HTMLElement
    const table = view.container.querySelector('.timeline-object-table') as HTMLElement
    const scroller = view.container.querySelector('.timeline-table__scroll') as HTMLElement
    Object.defineProperties(chart, { clientWidth: { value: 1000 }, clientHeight: { value: 299 } })
    Object.defineProperties(scroller, {
      clientHeight: { value: 260 }, scrollHeight: { value: 900 },
      clientWidth: { value: 1000 }, scrollWidth: { value: 1600 },
    })
    vi.spyOn(table, 'getBoundingClientRect').mockReturnValue({ left: 0, top: 357, right: 1000, bottom: 700, width: 1000, height: 343, x: 0, y: 357, toJSON: () => ({}) })

    const physicalWheel = new WheelEvent('wheel', { bubbles: true, cancelable: true, clientY: 100, deltaX: .7, deltaY: 53 })
    Object.defineProperty(physicalWheel, 'wheelDeltaY', { value: -53 })
    expect(header.dispatchEvent(physicalWheel)).toBe(false)
    expect(engineMock.setMaximisedTimelineScroll).toHaveBeenLastCalledWith('node', 'y', 53)

    const physicalWheelFollowUp = new WheelEvent('wheel', { bubbles: true, cancelable: true, clientY: 100, deltaX: .5, deltaY: 10 })
    expect(header.dispatchEvent(physicalWheelFollowUp)).toBe(false)
    expect(engineMock.setMaximisedTimelineScroll).toHaveBeenLastCalledWith('node', 'y', 63)

    const chartWheel = new WheelEvent('wheel', { bubbles: true, cancelable: true, clientY: 100, deltaX: 24, deltaY: 42, ctrlKey: true })
    expect(header.dispatchEvent(chartWheel)).toBe(false)
    expect(engineMock.setMaximisedTimelineScroll).toHaveBeenCalledWith('node', 'x', 24)
    expect(engineMock.setMaximisedTimelineScroll).toHaveBeenLastCalledWith('node', 'y', 105)
    expect(store.doc.board.nodes.node.payload.timelineScrollX).toBeUndefined()
    expect(store.doc.board.nodes.node.payload.timelineScrollY).toBeUndefined()
    expect(store.$revision.get()).toBe(revisionBeforeScroll)
    expect(store.$camera.get()).toEqual(maximisedCamera)

    const tableWheel = new WheelEvent('wheel', { bubbles: true, cancelable: true, clientY: 500, deltaX: 18, deltaY: 60 })
    expect(scroller.dispatchEvent(tableWheel)).toBe(false)
    expect(scroller.scrollLeft).toBe(18)
    expect(scroller.scrollTop).toBe(60)
    expect(store.$camera.get()).toEqual(maximisedCamera)
    expect(store.doc.board.camera).toEqual(persistedCamera)
  })

  it('never partially assigns a table gesture to internal scrolling', () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 900, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { [timelineNode.id]: timelineNode }, order: [timelineNode.id] }, snapshot)
    engineMock.handleOverlayWheel.mockClear()
    engineMock.handleOverlayWheel.mockImplementation((event) => { event.preventDefault(); return true })
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 900, contentChartWidth: 900, contentChartHeight: 520, contentTableHeight: 520, renderedWidth: 900, tableHeight: 180,
        header: <span>Timeline controls</span>, table: <section className="timeline-table"><div className="timeline-table__scroll">Rows</div></section>,
      }]}
    />)
    const scroller = view.container.querySelector('.timeline-table__scroll') as HTMLElement
    Object.defineProperties(scroller, {
      clientHeight: { value: 180 }, scrollHeight: { value: 520 },
      clientWidth: { value: 900 }, scrollWidth: { value: 900 },
    })

    scroller.dispatchEvent(new WheelEvent('wheel', { bubbles: true, cancelable: true, deltaX: 14, deltaY: 9 }))

    expect(scroller.scrollTop).toBe(0)
    expect(scroller.scrollLeft).toBe(0)
    expect(engineMock.handleOverlayWheel).toHaveBeenCalledOnce()
  })

  it('keeps a continuous canvas pan gesture when it crosses over the table', () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { [timelineNode.id]: timelineNode }, order: [timelineNode.id] }, snapshot)
    engineMock.handleOverlayWheel.mockClear()
    engineMock.handleOverlayWheel.mockImplementation((event) => { event.preventDefault(); return true })
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 720, contentChartWidth: 720, contentChartHeight: 320, contentTableHeight: 520, renderedWidth: 720, tableHeight: 180,
        header: <span>Timeline controls</span>, table: <section className="timeline-table"><div className="timeline-table__scroll">Rows</div></section>,
      }]}
    />)
    const stage = view.container.querySelector('.canvas-stage') as HTMLElement
    const scroller = view.container.querySelector('.timeline-table__scroll') as HTMLElement
    Object.defineProperty(scroller, 'clientHeight', { value: 180 })
    Object.defineProperty(scroller, 'scrollHeight', { value: 520 })

    stage.dispatchEvent(new WheelEvent('wheel', { bubbles: true, cancelable: true, deltaY: 8 }))
    scroller.dispatchEvent(new WheelEvent('wheel', { bubbles: true, cancelable: true, deltaY: 8 }))

    expect(scroller.scrollTop).toBe(0)
    expect(engineMock.handleOverlayWheel).toHaveBeenCalledOnce()
  })

  it('synchronises sticky chart and table rails while wheel input remains assigned to the canvas', async () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { node: timelineNode }, order: ['node'] }, snapshot)
    engineMock.handleOverlayWheel.mockClear()
    engineMock.handleOverlayWheel.mockImplementation((event) => { event.preventDefault(); return true })
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 1100, contentChartWidth: 1100, contentChartHeight: 540, contentTableHeight: 520, renderedWidth: 720, tableHeight: 180,
        header: <span>Timeline controls</span>, body: <span>Chart</span>, table: <section className="timeline-table"><div className="timeline-table__scroll">Rows</div></section>,
      }]}
    />)
    const stage = view.container.querySelector('.canvas-stage') as HTMLElement
    const frame = view.container.querySelector('.timeline-object-frame') as HTMLElement
    const chart = view.container.querySelector('.timeline-object-chart-region') as HTMLElement
    const table = view.container.querySelector('.timeline-object-table') as HTMLElement
    const source = view.container.querySelector('.timeline-table__scroll') as HTMLElement
    Object.defineProperties(source, {
      clientHeight: { value: 180 }, scrollHeight: { value: 520 },
      clientWidth: { value: 720 }, scrollWidth: { value: 1100 },
    })
    vi.spyOn(stage, 'getBoundingClientRect').mockReturnValue({ left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}) })
    vi.spyOn(frame, 'getBoundingClientRect').mockReturnValue({ left: 100, top: 80, right: 900, bottom: 650, width: 800, height: 570, x: 100, y: 80, toJSON: () => ({}) })
    let chartRect = { left: 100, top: 120, right: 900, bottom: 430, width: 800, height: 310, x: 100, y: 120, toJSON: () => ({}) }
    let tableRect = { left: 100, top: 432, right: 900, bottom: 650, width: 800, height: 218, x: 100, y: 432, toJSON: () => ({}) }
    vi.spyOn(chart, 'getBoundingClientRect').mockImplementation(() => chartRect)
    vi.spyOn(table, 'getBoundingClientRect').mockImplementation(() => tableRect)
    source.scrollTop = 91
    fireEvent(window, new Event('resize'))

    const rails = view.container.querySelector('[data-timeline-scrollbars="node"]') as HTMLElement
    const chartHorizontal = rails.querySelector('[aria-label="Timeline horizontal scroll"]') as HTMLElement
    const chartVertical = rails.querySelector('[aria-label="Timeline vertical scroll"]') as HTMLElement
    await waitFor(() => expect(rails.querySelector('[aria-label="Timeline table horizontal scroll"]')).toBeInTheDocument())
    const tableHorizontal = rails.querySelector('[aria-label="Timeline table horizontal scroll"]') as HTMLElement
    const tableVertical = rails.querySelector('[aria-label="Timeline table vertical scroll"]') as HTMLElement
    await waitFor(() => expect(tableVertical.scrollTop).toBe(91))
    expect(chartVertical.style.left).toBe('886px')
    expect(tableVertical.style.left).toBe('886px')
    chartRect = { ...chartRect, left: 150, right: 950, x: 150 }
    tableRect = { ...tableRect, left: 150, right: 950, x: 150 }
    frame.style.transform = 'translate(50px, 0)'
    await waitFor(() => expect(chartVertical.style.left).toBe('936px'))
    expect(tableVertical.style.left).toBe('936px')
    chartHorizontal.scrollLeft = 77
    fireEvent.scroll(chartHorizontal)
    chartVertical.scrollTop = 43
    fireEvent.scroll(chartVertical)
    tableHorizontal.scrollLeft = 55
    fireEvent.scroll(tableHorizontal)
    tableVertical.scrollTop = 66
    fireEvent.scroll(tableVertical)

    expect(store.doc.board.nodes.node.payload).toMatchObject({ timelineScrollX: 77, timelineScrollY: 43 })
    expect(source.scrollLeft).toBe(55)
    expect(source.scrollTop).toBe(66)
    const wheel = new WheelEvent('wheel', { bubbles: true, cancelable: true, deltaY: 100 })
    tableVertical.dispatchEvent(wheel)
    expect(engineMock.handleOverlayWheel).toHaveBeenCalledWith(wheel)
    expect(source.scrollTop).toBe(66)
  })

  it('shows a timeline-edge vertical rail when a fitted timeline is vertically clipped by the viewport', async () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 800,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'timeline' }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { node: timelineNode }, order: ['node'] }, snapshot)
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 800, contentWidth: 720, contentChartWidth: 720, contentChartHeight: 800, contentTableHeight: 0, renderedWidth: 720, tableHeight: 0,
        header: <span>Timeline controls</span>, body: <span>Chart</span>,
      }]}
    />)
    const stage = view.container.querySelector('.canvas-stage') as HTMLElement
    const chart = view.container.querySelector('.timeline-object-chart-region') as HTMLElement
    vi.spyOn(stage, 'getBoundingClientRect').mockReturnValue({ left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}) })
    vi.spyOn(chart, 'getBoundingClientRect').mockReturnValue({ left: 120, top: 100, right: 840, bottom: 900, width: 720, height: 800, x: 120, y: 100, toJSON: () => ({}) })

    fireEvent(window, new Event('resize'))

    await waitFor(() => expect(view.container.querySelector('[aria-label="Timeline vertical scroll"]')).toBeInTheDocument())
    expect(view.container.querySelector<HTMLElement>('[aria-label="Timeline vertical scroll"]')?.style.left).toBe('826px')
  })

  it('pins the timeline and table headers only while their own container is in view', async () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both', tableHeight: 180 }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { node: timelineNode }, order: ['node'] }, snapshot)
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 720, contentChartWidth: 720, contentChartHeight: 320, contentTableHeight: 180, renderedWidth: 720, tableHeight: 180,
        header: <span>Timeline controls</span>, body: <span>Chart</span>, table: <section className="timeline-table"><header className="timeline-table__title">Activities</header><div className="timeline-table__scroll">Rows</div></section>,
      }]}
    />)
    const stage = view.container.querySelector('.canvas-stage') as HTMLElement
    const frame = view.container.querySelector('.timeline-object-frame') as HTMLElement
    const chart = view.container.querySelector('.timeline-object-chart-region') as HTMLElement
    const table = view.container.querySelector('.timeline-object-table') as HTMLElement
    const header = view.container.querySelector('.timeline-object-header') as HTMLElement
    const tableHeader = view.container.querySelector('.timeline-table__title') as HTMLElement
    let frameRect = { left: 100, top: -120, right: 820, bottom: 382, width: 720, height: 502, x: 100, y: -120, toJSON: () => ({}) }
    let chartRect = { left: 100, top: -76, right: 820, bottom: 200, width: 720, height: 276, x: 100, y: -76, toJSON: () => ({}) }
    let tableRect = { left: 100, top: 202, right: 820, bottom: 382, width: 720, height: 180, x: 100, y: 202, toJSON: () => ({}) }
    vi.spyOn(stage, 'getBoundingClientRect').mockReturnValue({ left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}) })
    vi.spyOn(frame, 'getBoundingClientRect').mockImplementation(() => frameRect)
    vi.spyOn(chart, 'getBoundingClientRect').mockImplementation(() => chartRect)
    vi.spyOn(table, 'getBoundingClientRect').mockImplementation(() => tableRect)

    fireEvent(window, new Event('resize'))
    await waitFor(() => expect(header).toHaveClass('is-sticky'))
    expect(Number.parseFloat(header.style.getPropertyValue('--timeline-sticky-header-y'))).toBeGreaterThan(0)
    expect(tableHeader).not.toHaveClass('is-sticky')

    frameRect = { ...frameRect, top: -500, bottom: 2, y: -500 }
    chartRect = { ...chartRect, top: -456, bottom: -180, y: -456 }
    tableRect = { ...tableRect, top: -178, bottom: 2, y: -178 }
    frame.style.transform = 'translateY(-380px)'

    await waitFor(() => expect(header).not.toHaveClass('is-sticky'))
    expect(tableHeader).toHaveClass('is-sticky')
    expect(Number.parseFloat(tableHeader.style.getPropertyValue('--timeline-sticky-table-header-y'))).toBeGreaterThan(0)
  })

  it('renders an independent header, table, and controller for every timeline placement', () => {
    observedResizeTargets.length = 0
    const makeTimelineNode = (id: string, timelineId: string, y: number): CanvasNode => ({
      id, board_id: 'board', node_type: 'timeline', x: 20, y, width: 720, height: 320,
      style: {}, label: { text: timelineId }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId, displayMode: 'both' }, sort_order: 0, revision: 0,
    })
    const first = makeTimelineNode('node-a', 'timeline-a', 20)
    const second = makeTimelineNode('node-b', 'timeline-b', 700)
    const store = createCanvasStore({ ...board, nodes: { [first.id]: first, [second.id]: second }, order: [first.id, second.id] }, snapshot)
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[
        { node: first, chartHeight: 320, contentWidth: 720, contentChartWidth: 720, contentChartHeight: 320, contentTableHeight: 180, renderedWidth: 720, tableHeight: 180, header: <span>First controls</span>, table: <span>First table</span> },
        { node: second, chartHeight: 360, contentWidth: 840, contentChartWidth: 840, contentChartHeight: 360, contentTableHeight: 220, renderedWidth: 840, tableHeight: 220, header: <span>Second controls</span>, table: <span>Second table</span> },
      ]}
    />)

    expect(view.container.querySelectorAll('.timeline-controller')).toHaveLength(2)
    expect(view.container.querySelectorAll('.timeline-sticky-scrollbars')).toHaveLength(2)
    expect(view.container.querySelectorAll('.timeline-object-frame')).toHaveLength(2)
    expect([...view.container.querySelectorAll('.timeline-object-frame')].every((frame) => (
      frame.querySelector(':scope > .timeline-object-header') && frame.querySelector(':scope > .timeline-object-table')
    ))).toBe(true)
    expect(view.getByText('First controls')).toBeInTheDocument()
    expect(view.getByText('First table')).toBeInTheDocument()
    expect(view.getByText('Second controls')).toBeInTheDocument()
    expect(view.getByText('Second table')).toBeInTheDocument()
    expect(observedResizeTargets.length).toBeGreaterThan(0)
    expect(observedResizeTargets.every((target) => target.classList.contains('canvas-stage'))).toBe(true)
  })

  it.each([
    ['timeline header', '.timeline-object-header'],
    ['table header', '.timeline-table__title'],
  ])('moves the complete timeline from its %s without stealing button interactions', (_, selector) => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { [timelineNode.id]: timelineNode }, order: [timelineNode.id] }, snapshot)
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 720, contentChartWidth: 720, contentChartHeight: 320, contentTableHeight: 180, renderedWidth: 720, tableHeight: 180,
        header: <header className="timeline-container-header"><span>Timeline</span><button type="button">Options</button></header>,
        table: <section className="timeline-table"><header className="timeline-table__title"><strong>Activities</strong><button type="button">Add</button></header></section>,
      }]}
    />)
    const handle = view.container.querySelector(selector) as HTMLElement
    const dragTarget = handle.closest(selector === '.timeline-table__title' ? '.timeline-object-table' : '.timeline-object-header') as HTMLElement
    const pointerEvent = (type: string, clientX: number, clientY: number) => {
      const event = new MouseEvent(type, { bubbles: true, button: 0, clientX, clientY })
      Object.defineProperty(event, 'pointerId', { value: 9 })
      return event
    }

    fireEvent(handle, pointerEvent('pointerdown', 100, 80))
    fireEvent(dragTarget, pointerEvent('pointermove', 145, 105))
    fireEvent(dragTarget, pointerEvent('pointerup', 145, 105))
    expect(store.doc.board.nodes.node).toMatchObject({ x: 65, y: 55 })

    const action = handle.querySelector('button') as HTMLButtonElement
    fireEvent(action, pointerEvent('pointerdown', 145, 105))
    fireEvent(dragTarget, pointerEvent('pointermove', 200, 160))
    fireEvent(dragTarget, pointerEvent('pointerup', 200, 160))
    expect(store.doc.board.nodes.node).toMatchObject({ x: 65, y: 55 })
  })

  it('drags every selected canvas object from a selected timeline header', () => {
    const timelineNode: CanvasNode = {
      id: 'timeline-node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both' }, sort_order: 0, revision: 0,
    }
    const note: CanvasNode = {
      id: 'note', board_id: 'board', node_type: 'rect', x: 900, y: 140, width: 140, height: 80,
      style: {}, label: { text: 'Note' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 1, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { [timelineNode.id]: timelineNode, [note.id]: note }, order: [timelineNode.id, note.id] }, snapshot)
    store.actions.setSelection([timelineNode.id, note.id])
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 720, contentChartWidth: 720, contentChartHeight: 320, contentTableHeight: 0, renderedWidth: 720, tableHeight: 0,
        header: <header className="timeline-container-header">Timeline</header>,
      }]}
    />)
    const handle = view.container.querySelector('.timeline-object-header') as HTMLElement
    const pointerEvent = (type: string, clientX: number, clientY: number) => {
      const event = new MouseEvent(type, { bubbles: true, button: 0, clientX, clientY })
      Object.defineProperty(event, 'pointerId', { value: 11 })
      return event
    }

    fireEvent(handle, pointerEvent('pointerdown', 100, 80))
    fireEvent(handle, pointerEvent('pointermove', 150, 110))
    fireEvent(handle, pointerEvent('pointerup', 150, 110))

    expect(store.doc.board.nodes['timeline-node']).toMatchObject({ x: 70, y: 60 })
    expect(store.doc.board.nodes.note).toMatchObject({ x: 950, y: 170 })
  })

  it('auto-fits a selected timeline when a resize handle is double-clicked', () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 1200, height: 600,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both', widthMode: 'fixed', chartHeightMode: 'fixed' }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { [timelineNode.id]: timelineNode }, order: [timelineNode.id] }, snapshot)
    store.actions.setSelection([timelineNode.id])
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 600, contentWidth: 900, contentChartWidth: 900, contentChartHeight: 280, contentTableHeight: 180, renderedWidth: 1200, tableHeight: 180,
        header: <span>Timeline</span>, table: <span>Table</span>,
      }]}
    />)

    const handle = view.container.querySelector(
      'button[aria-label="Resize timeline container width and height; double-click to fit contents"]',
    ) as HTMLButtonElement
    expect(handle).toHaveTextContent('Double-click to fit contents')
    fireEvent.doubleClick(handle)

    expect(store.doc.board.nodes.node).toMatchObject({
      width: 900,
      height: 280,
      payload: expect.objectContaining({ widthMode: 'auto', chartHeightMode: 'auto', chartHeight: 280 }),
    })
  })

  it('selects and auto-fits the attached table independently from the timeline container', () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both', tableHeight: 180, tableHeightMode: 'fixed' }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { [timelineNode.id]: timelineNode }, order: [timelineNode.id] }, snapshot)
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 960, contentChartWidth: 960, contentChartHeight: 480, contentTableHeight: 420, renderedWidth: 720, tableHeight: 180,
        header: <span>Timeline</span>, table: <section className="timeline-table"><header className="timeline-table__title">Activities</header><div className="timeline-table__scroll" /></section>,
      }]}
    />)
    const whitespace = view.container.querySelector('.timeline-table__scroll') as HTMLElement
    const event = new MouseEvent('pointerdown', { bubbles: true, button: 0, clientX: 100, clientY: 380 })
    Object.defineProperty(event, 'pointerId', { value: 12 })
    fireEvent(whitespace, event)

    expect(view.container.querySelector('[aria-label="Timeline horizontal scroll"]')).toBeInTheDocument()
    expect(view.container.querySelector('[aria-label="Timeline vertical scroll"]')).toBeInTheDocument()
    expect(view.container.querySelector('[aria-label="Timeline table resize controls"]')).toBeInTheDocument()
    expect(view.container.querySelector('[aria-label="Timeline container resize controls"]')).not.toBeInTheDocument()
    const tableHandles = view.container.querySelectorAll('.timeline-table-resize-handle')
    expect(tableHandles).toHaveLength(3)
    expect(view.container.querySelector('button[aria-label="Resize timeline table height from bottom left; double-click to fit rows"]')).toBeInTheDocument()
    expect(view.container.querySelector('button[aria-label="Resize timeline table height from bottom right; double-click to fit rows"]')).toBeInTheDocument()
    const handle = view.container.querySelector('button[aria-label="Resize timeline table height from bottom middle; double-click to fit rows"]') as HTMLButtonElement
    fireEvent.doubleClick(handle)
    expect(store.doc.board.nodes.node.payload).toMatchObject({ tableHeight: 420, tableHeightMode: 'auto' })
  })

  it('selects the attached table from its outer corner', () => {
    const timelineNode: CanvasNode = {
      id: 'node', board_id: 'board', node_type: 'timeline', x: 20, y: 30, width: 720, height: 320,
      style: {}, label: { text: 'Timeline' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'timeline', displayMode: 'both', tableHeight: 180 }, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { [timelineNode.id]: timelineNode }, order: [timelineNode.id] }, snapshot)
    store.actions.setSelection([timelineNode.id])
    const view = render(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      timelineOverlays={[{
        node: timelineNode, chartHeight: 320, contentWidth: 960, contentChartWidth: 960, contentChartHeight: 480, contentTableHeight: 420, renderedWidth: 720, tableHeight: 180,
        header: <span>Timeline</span>, table: <section className="timeline-table"><header className="timeline-table__title">Activities</header><div className="timeline-table__scroll" /></section>,
      }]}
    />)
    const tableCorner = view.container.querySelector('.timeline-object-table') as HTMLElement

    fireEvent.pointerDown(tableCorner, { button: 0, pointerId: 13 })

    expect(view.container.querySelector('[aria-label="Timeline table resize controls"]')).toBeInTheDocument()
    expect(view.container.querySelector('[aria-label="Timeline container resize controls"]')).not.toBeInTheDocument()
  })

  it('forwards a completed schedule drag to the latest render callback', () => {
    const store = createCanvasStore(board, snapshot)
    const initialMove = vi.fn()
    const currentMove = vi.fn()
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={initialMove} {...requiredProps} />)

    view.rerender(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={currentMove} {...requiredProps} />)
    engineMock.options?.onScheduleMove?.('timeline', 'task', -14, 'move', 'lane', 1)

    expect(initialMove).not.toHaveBeenCalled()
    expect(currentMove).toHaveBeenCalledWith('timeline', 'task', -14, 'move', 'lane', 1)
  })

  it('forwards canvas type changes to the latest callback', () => {
    const store = createCanvasStore(board, snapshot)
    const initialChange = vi.fn()
    const currentChange = vi.fn()
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps} onTimelineTaskTypeChange={initialChange} />)

    view.rerender(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps} onTimelineTaskTypeChange={currentChange} />)
    engineMock.options?.onTimelineTaskTypeChange?.('task-1', true)

    expect(initialChange).not.toHaveBeenCalled()
    expect(currentChange).toHaveBeenCalledWith('task-1', true)
  })

  it('forwards undo and redo to the latest workspace history callbacks', () => {
    const store = createCanvasStore(board, snapshot)
    const initialUndo = vi.fn()
    const currentUndo = vi.fn()
    const redo = vi.fn()
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onUndo={initialUndo} onRedo={redo} {...requiredProps} />)

    view.rerender(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onUndo={currentUndo} onRedo={redo} {...requiredProps} />)
    engineMock.options?.onUndo?.()
    engineMock.options?.onRedo?.()

    expect(initialUndo).not.toHaveBeenCalled()
    expect(currentUndo).toHaveBeenCalledOnce()
    expect(redo).toHaveBeenCalledOnce()
  })

  it('attaches every source from a confirmed multi-object parent drop', async () => {
    const target: CanvasNode = {
      id: 'target', board_id: 'board', node_type: 'rect', x: 0, y: 0, width: 180, height: 120,
      style: {}, label: { text: 'Target' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const first: CanvasNode = { ...target, id: 'first', node_type: 'text', x: 240, width: 80, height: 50, label: { text: 'First' }, sort_order: 1 }
    const second: CanvasNode = { ...target, id: 'second', node_type: 'circle', x: 340, width: 60, height: 60, label: { text: 'Second' }, sort_order: 2 }
    const store = createCanvasStore({ ...board, nodes: { target, first, second }, order: ['target', 'first', 'second'] }, snapshot)
    const chooseDrop = vi.fn(async () => 'attach' as const)
    render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onChooseCanvasItemDrop={chooseDrop} {...requiredProps} />)

    engineMock.options?.onCanvasNodeDrop?.({
      kind: 'attachment', sourceId: 'first', sourceIds: ['first', 'second'], anchorId: 'second',
      relationship: 'visual-attachment', targetId: 'target',
    }, null)

    expect(chooseDrop).toHaveBeenCalledWith([first, second], target)
    await waitFor(() => expect(store.doc.board.nodes.first.parent_node_id).toBe('target'))
    expect(store.doc.board.nodes.second.parent_node_id).toBe('target')
    expect([...store.$selection.get().nodes]).toEqual(['first', 'second'])
  })

  it('keeps existing parent links when a multi-object parent drop stays separate', async () => {
    const parent: CanvasNode = {
      id: 'parent', board_id: 'board', node_type: 'rect', x: 0, y: 0, width: 180, height: 120,
      style: {}, label: { text: 'Parent' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const target: CanvasNode = { ...parent, id: 'target', x: 500, label: { text: 'Target' }, sort_order: 1 }
    const first: CanvasNode = { ...parent, id: 'first', node_type: 'text', x: 240, width: 80, height: 50, parent_node_id: 'parent', payload: { parentRelation: 'visual_attachment' }, sort_order: 2 }
    const second: CanvasNode = { ...first, id: 'second', x: 340, label: { text: 'Second' }, sort_order: 3 }
    const store = createCanvasStore({ ...board, nodes: { parent, target, first, second }, order: ['parent', 'target', 'first', 'second'] }, snapshot)
    const chooseDrop = vi.fn(async () => 'separate' as const)
    render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onChooseCanvasItemDrop={chooseDrop} {...requiredProps} />)

    engineMock.options?.onCanvasNodeDrop?.({
      kind: 'attachment', sourceId: 'first', sourceIds: ['first', 'second'], anchorId: 'first',
      relationship: 'visual-attachment', targetId: 'target',
    }, null)

    await waitFor(() => expect(chooseDrop).toHaveBeenCalledOnce())
    expect(store.doc.board.nodes.first.parent_node_id).toBe('parent')
    expect(store.doc.board.nodes.second.parent_node_id).toBe('parent')
  })

  it('confirms a canvas-item timeline drop before forwarding one activity', async () => {
    const timeline: CanvasNode = {
      id: 'timeline', board_id: 'board', node_type: 'timeline', x: 0, y: 0, width: 500, height: 260,
      style: {}, label: { text: 'Plan' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { timelineId: 'plan' }, sort_order: 0, revision: 0,
    }
    const source: CanvasNode = { ...timeline, id: 'source', node_type: 'rect', x: 30, y: 30, width: 80, height: 50, label: { text: 'Source' }, payload: {}, sort_order: 1 }
    const store = createCanvasStore({ ...board, nodes: { timeline, source }, order: ['timeline', 'source'] }, snapshot)
    const confirmDrop = vi.fn(async () => true)
    const onDrop = vi.fn()
    render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onConfirmCanvasItemTimelineDrop={confirmDrop} onCanvasItemDropOnTimeline={onDrop} {...requiredProps} />)
    const target = { timelineId: 'plan', laneId: 'lane', date: '2026-08-18' }

    engineMock.options?.onCanvasNodeDrop?.({ kind: 'timeline-task', sourceId: 'source', targetId: 'timeline' }, target)

    expect(confirmDrop).toHaveBeenCalledWith(source, timeline)
    await waitFor(() => expect(onDrop).toHaveBeenCalledWith(source, target))
  })

  it('forwards canvas hierarchy drills to the latest callback', () => {
    const store = createCanvasStore(board, snapshot)
    const initialToggle = vi.fn()
    const currentToggle = vi.fn()
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onTimelineBranchToggle={initialToggle} {...requiredProps} />)

    view.rerender(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onTimelineBranchToggle={currentToggle} {...requiredProps} />)
    engineMock.options?.onTimelineBranchToggle?.('item-parent')

    expect(initialToggle).not.toHaveBeenCalled()
    expect(currentToggle).toHaveBeenCalledWith('item-parent')
  })

  it('keeps the exact top-down middle-button pan behavior', async () => {
    const testBoard = { ...board, camera: { ...board.camera, panX: 12, panY: -8 } }
    const store = createCanvasStore(testBoard, snapshot)
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps} />)
    const stage = view.container.querySelector('.canvas-stage') as HTMLElement

    const pointerEvent = (type: string, init: MouseEventInit) => {
      const event = new MouseEvent(type, { bubbles: true, ...init })
      Object.defineProperty(event, 'pointerId', { value: 7 })
      return event
    }
    fireEvent(stage, pointerEvent('pointerdown', { button: 1, clientX: 100, clientY: 80 }))
    fireEvent(stage, pointerEvent('pointermove', { buttons: 4, clientX: 145, clientY: 110 }))

    await waitFor(() => expect(store.$camera.get()).toMatchObject({ panX: 57, panY: 22 }))
    const samples = [{ x: -80, y: 40 }, { x: 220, y: -140 }, { x: 510, y: 330 }]
    const liveProjector = createCameraProjector(store.$camera.get(), { width: 1000, height: 700 })
    const livePoints = samples.map((point) => liveProjector.project(point.x, point.y))
    expect(store.doc.board.camera).toMatchObject({ panX: 12, panY: -8 })
    expect(store.$revision.get()).toBe(0)
    expect(store.$cameraRevision.get()).toBe(0)

    fireEvent(stage, pointerEvent('pointerup', { button: 1, clientX: 145, clientY: 110 }))

    expect(store.$camera.get()).toMatchObject({ focusX: -57, focusY: -22, panX: 0, panY: 0 })
    expect(store.doc.board.camera).toMatchObject({ focusX: -57, focusY: -22, panX: 0, panY: 0 })
    expect(store.$revision.get()).toBe(0)
    expect(store.$cameraRevision.get()).toBe(1)
    const committedProjector = createCameraProjector(store.$camera.get(), { width: 1000, height: 700 })
    samples.forEach((point, index) => {
      expect(committedProjector.project(point.x, point.y).x).toBeCloseTo(livePoints[index].x, 8)
      expect(committedProjector.project(point.x, point.y).y).toBeCloseTo(livePoints[index].y, 8)
    })
  })

  it('resolves a perspective middle-button pan before pointer release', async () => {
    const initialCamera = {
      ...board.camera,
      focusX: 80,
      focusY: -30,
      zoom: .8,
      pitch: 75 * Math.PI / 180,
      distance: 1500,
      yaw: .18,
    }
    const store = createCanvasStore({ ...board, camera: initialCamera }, snapshot)
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps} />)
    const stage = view.container.querySelector('.canvas-stage') as HTMLElement
    Object.defineProperties(stage, { clientWidth: { value: 1000 }, clientHeight: { value: 700 } })
    const from = { x: 330, y: 250 }
    const to = { x: 405, y: 292 }
    const grabbed = createCameraProjector(initialCamera, { width: 1000, height: 700 }).unproject(from.x, from.y)!

    const pointerEvent = (type: string, init: MouseEventInit) => {
      const event = new MouseEvent(type, { bubbles: true, ...init })
      Object.defineProperty(event, 'pointerId', { value: 9 })
      return event
    }
    fireEvent(stage, pointerEvent('pointerdown', { button: 1, clientX: from.x, clientY: from.y }))
    fireEvent(stage, pointerEvent('pointermove', { buttons: 4, clientX: to.x, clientY: to.y }))

    await waitFor(() => {
      const live = store.$camera.get()
      const projected = createCameraProjector(live, { width: 1000, height: 700 }).project(grabbed.x, grabbed.y)
      expect(projected.x).toBeCloseTo(to.x, 8)
      expect(projected.y).toBeCloseTo(to.y, 8)
    })
    const live = store.$camera.get()
    expect(live).toMatchObject({
      zoom: initialCamera.zoom,
      pitch: initialCamera.pitch,
      distance: initialCamera.distance,
      panX: 0,
      panY: 0,
      yaw: initialCamera.yaw,
    })
    expect(store.doc.board.camera).toEqual(initialCamera)
    expect(store.$cameraRevision.get()).toBe(0)

    fireEvent(stage, pointerEvent('pointerup', { button: 1, clientX: to.x, clientY: to.y }))

    expect(store.$camera.get()).toEqual(live)
    expect(store.doc.board.camera).toEqual(live)
    expect(store.$cameraRevision.get()).toBe(1)
  })

  it('provides constant-size keyboard navigation across a large canvas scene', () => {
    const nodes = Object.fromEntries(Array.from({ length: 250 }, (_, index) => {
      const node: CanvasNode = {
        id: `node-${index}`, board_id: 'board', node_type: 'rect', x: index * 20, y: index * 10, width: 100, height: 60,
        style: {}, label: { text: `Object ${index + 1}` }, layer_index: 0, lift: 0, parent_node_id: null,
        locked: false, hidden: false, payload: {}, sort_order: index, revision: 0,
      }
      return [node.id, node]
    }))
    const edge = {
      id: 'edge-1', board_id: 'board', source_node_id: 'node-0', target_node_id: 'node-1', source: {}, target: {}, waypoints: [],
      routing: 'straight' as const, style: {}, label: 'First connection', directed: true, rewirable: true, sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes, edges: { [edge.id]: edge }, order: Object.keys(nodes) }, snapshot)
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps} />)
    const navigator = view.container.querySelector('[aria-label="Canvas object navigator"]') as HTMLElement

    expect(navigator.querySelectorAll('button')).toHaveLength(3)
    expect(navigator.querySelector('[aria-label^="Show 1 of 251: Object 1"]')).toBeInTheDocument()

    fireEvent.keyDown(navigator, { key: 'ArrowRight' })

    expect(store.$selection.get().nodes).toEqual(new Set(['node-1']))
    expect(store.$camera.get()).toMatchObject({ focusX: 70, focusY: 40, pitch: Math.PI / 2, yaw: 0, panX: 0, panY: 0 })
    expect(navigator.textContent).toContain('Selected 2 of 251: Object 2')
  })

  it('opens reusable model-object details from the keyboard navigator', () => {
    const openDetails = vi.fn()
    const architectureNode: CanvasNode = {
      id: 'architecture-node', board_id: 'board', node_type: 'architecturecomponent', x: 0, y: 0,
      width: 250, height: 145, style: {}, label: { text: 'What shared definitions exist?' },
      layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
      model_object_id: 'architecture-object',
      payload: { modelObjectReference: true, modelObjectType: 'architecturecomponent' },
      sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({
      ...board, nodes: { [architectureNode.id]: architectureNode }, edges: {}, order: [architectureNode.id],
    }, snapshot)
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onEditItem={openDetails} {...requiredProps} />)

    fireEvent.click(view.getByRole('button', { name: 'View details What shared definitions exist?' }))

    expect(openDetails).toHaveBeenCalledWith('architecture-object', 'architecture-node')
  })

  it('uses a non-visual accessible label for a connection', () => {
    const first: CanvasNode = {
      id: 'first', board_id: 'board', node_type: 'rect', x: 0, y: 0, width: 100, height: 60,
      style: {}, label: { text: 'First' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const second: CanvasNode = { ...first, id: 'second', x: 200, label: { text: 'Second' }, sort_order: 1 }
    const edge = {
      id: 'edge', board_id: 'board', source_node_id: first.id, target_node_id: second.id, source: {}, target: {}, waypoints: [],
      routing: 'straight' as const, style: { accessibleLabel: 'Primary route from First to Second' }, label: '',
      directed: true, rewirable: true, sort_order: 2, revision: 0,
    }
    const store = createCanvasStore({
      ...board, nodes: { first, second }, edges: { edge }, order: ['first', 'second'],
    }, snapshot)
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps} />)
    const navigator = view.container.querySelector('[aria-label="Canvas object navigator"]') as HTMLElement

    fireEvent.keyDown(navigator, { key: 'End' })

    expect(navigator).toHaveTextContent('Primary route from First to Second, connection')
    expect(edge.label).toBe('')
  })

  it('limits accessible canvas navigation to objects on the active layer', () => {
    const ground: CanvasNode = {
      id: 'ground', board_id: 'board', node_type: 'image', x: 0, y: 0, width: 800, height: 600,
      style: {}, label: { text: 'Background' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: { src: '/background.png' }, sort_order: 0, revision: 0,
    }
    const content: CanvasNode = { ...ground, id: 'content', node_type: 'rect', label: { text: 'Content' }, layer_index: 1, sort_order: 1 }
    const store = createCanvasStore({ ...board, layers: [{ id: 'ground', name: 'Ground' }, { id: 'content', name: 'Content', isDefault: true }], nodes: { ground, content }, order: ['ground', 'content'] }, snapshot)
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps} />)
    const navigator = view.container.querySelector('[aria-label="Canvas object navigator"]') as HTMLElement

    expect(navigator).toHaveTextContent('1 of 1: Content')
    act(() => store.actions.setActiveLayer(0))
    expect(navigator).toHaveTextContent('1 of 1: Background')
  })

  it('reveals found nodes and routed connections without flattening or changing zoom', () => {
    const first: CanvasNode = {
      id: 'first', board_id: 'board', node_type: 'rect', x: 100, y: 80, width: 100, height: 60,
      style: {}, label: { text: 'First' }, layer_index: 2, lift: 0, parent_node_id: null,
      locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
    }
    const second: CanvasNode = { ...first, id: 'second', x: 500, y: 240, label: { text: 'Second' }, sort_order: 1 }
    const edge = {
      id: 'edge', board_id: 'board', source_node_id: first.id, target_node_id: second.id, source: {}, target: {},
      waypoints: [{ x: 300, y: 110 }, { x: 350, y: 270 }], routing: 'smoothstep' as const,
      style: {}, label: 'Delivery path', directed: true, rewirable: true, sort_order: 2, revision: 0,
    }
    const initialCamera = { focusX: -20, focusY: 30, zoom: .72, pitch: .88, distance: 940, panX: 70, panY: -35, yaw: .31 }
    const store = createCanvasStore({
      ...board, camera: initialCamera, nodes: { first, second }, edges: { edge }, order: ['first', 'second'],
    }, snapshot)
    const surfaceRef = createRef<import('./CanvasSurface').CanvasSurfaceHandle>()
    render(<CanvasSurface ref={surfaceRef} store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps} />)

    act(() => surfaceRef.current?.revealFindTarget({ kind: 'node', nodeId: first.id }))
    expect(store.$selection.get().nodes).toEqual(new Set([first.id]))
    expect(store.$activeLayer.get()).toBe(2)
    expect(store.$camera.get()).toMatchObject({ focusX: 150, focusY: 110, zoom: initialCamera.zoom, pitch: initialCamera.pitch, yaw: initialCamera.yaw, panX: 0, panY: 0 })

    act(() => surfaceRef.current?.revealFindTarget({ kind: 'edge', edgeId: edge.id }))
    expect(store.$selection.get().edges).toEqual(new Set([edge.id]))
    expect(store.$selection.get().nodes).toEqual(new Set())
    expect(store.$camera.get()).toMatchObject({ zoom: initialCamera.zoom, pitch: initialCamera.pitch, yaw: initialCamera.yaw, panX: 0, panY: 0 })
    expect(store.$camera.get().focusX).toBeGreaterThan(250)
    expect(store.$camera.get().focusX).toBeLessThan(400)
  })

  it('reveals a found timeline activity and scrolls its internal chart into view', () => {
    const timelineNode: CanvasNode = {
      id: 'timeline-node', board_id: 'board', node_type: 'timeline', x: 100, y: 160, width: 420, height: 240,
      style: {}, label: { text: 'Roadmap' }, layer_index: 1, lift: 0, parent_node_id: null,
      locked: false, hidden: false,
      payload: { timelineId: 'timeline', widthMode: 'fixed', chartHeightMode: 'fixed', chartHeight: 240, timelineScrollX: 0, timelineScrollY: 0 },
      sort_order: 0, revision: 0,
    }
    const timelineSnapshot: BoardSnapshot = {
      ...snapshot,
      timelines: [{ id: 'timeline', project_id: 'project', name: 'Roadmap', range_start: '2026-01-01', range_end: '2026-12-31', display_config: { mode: 'timeline', rangeMode: 'fixed', dayWidth: 12 }, revision: 0 }],
      lanes: [{ id: 'lane', timeline_id: 'timeline', label: 'Delivery', sort_order: 0, collapsed: false, base_height: 56 }],
      timelineTasks: [{ id: 'late-task', timeline_id: 'timeline', task_id: 'task', parent_id: null, sibling_order: 0, lane_id: 'lane', stack_index: 0, start_date: '2026-11-20', finish_date: '2026-11-28', revision: 0 }],
      tasks: [{ id: 'task', project_id: 'project', title: 'Late delivery', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} }],
    }
    const initialCamera = { ...board.camera, zoom: .8, pitch: 1.1, yaw: .2 }
    const store = createCanvasStore({ ...board, camera: initialCamera, nodes: { [timelineNode.id]: timelineNode }, order: [timelineNode.id] }, timelineSnapshot)
    const surfaceRef = createRef<import('./CanvasSurface').CanvasSurfaceHandle>()
    render(<CanvasSurface ref={surfaceRef} store={store} snapshot={timelineSnapshot} onScheduleMove={() => undefined} {...requiredProps} />)

    act(() => surfaceRef.current?.revealFindTarget({ kind: 'timelineTask', nodeId: timelineNode.id, timelineTaskId: 'late-task' }))

    expect(store.$timelineTaskSelection.get()).toBe('late-task')
    expect(store.$timelineTaskSelections.get()).toEqual(new Set(['late-task']))
    expect(store.$selection.get().nodes).toEqual(new Set())
    expect(Number(store.doc.board.nodes[timelineNode.id].payload.timelineScrollX)).toBeGreaterThan(0)
    expect(store.$camera.get()).toMatchObject({ zoom: initialCamera.zoom, pitch: initialCamera.pitch, yaw: initialCamera.yaw, panX: 0, panY: 0 })
  })

  it('forwards annotated canvas AI requests without remounting the engine', () => {
    const store = createCanvasStore(board, snapshot)
    const first = vi.fn()
    const second = vi.fn()
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onAskOrAddWithAI={first} {...requiredProps} />)
    const engineOptions = engineMock.options

    view.rerender(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onAskOrAddWithAI={second} {...requiredProps} />)
    const request = { prompt: 'Explain this connection', nodeIds: ['node-1'], edgeIds: ['edge-1'], canvasPosition: { x: 120, y: 240, layerIndex: 2 } }
    engineOptions?.onAskOrAddWithAI?.(request)

    expect(first).not.toHaveBeenCalled()
    expect(second).toHaveBeenCalledWith(request)
  })

  it('forwards empty-canvas menu actions without remounting the engine', () => {
    const store = createCanvasStore(board, snapshot)
    const onInsertAt = vi.fn()
    const onCreateItemAt = vi.fn()
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps} />)
    const engineOptions = engineMock.options

    view.rerender(<CanvasSurface
      store={store} snapshot={snapshot} onScheduleMove={() => undefined} {...requiredProps}
      onInsertAt={onInsertAt} onCreateItemAt={onCreateItemAt}
    />)
    engineOptions?.onInsertAt?.({ x: 120, y: 240 })
    engineOptions?.onCreateItemAt?.({ x: 120, y: 240 })

    expect(onInsertAt).toHaveBeenCalledWith({ x: 120, y: 240 })
    expect(onCreateItemAt).toHaveBeenCalledWith({ x: 120, y: 240 })
  })

  it('forwards the current project-wide item edit action without remounting the engine', () => {
    const store = createCanvasStore(board, snapshot)
    const first = vi.fn()
    const second = vi.fn()
    const view = render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onEditItem={first} {...requiredProps} />)
    const engineOptions = engineMock.options

    view.rerender(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onEditItem={second} {...requiredProps} />)
    engineOptions?.onEditItem?.('model-item-1', 'node-1')

    expect(first).not.toHaveBeenCalled()
    expect(second).toHaveBeenCalledWith('model-item-1', 'node-1')
  })

  it('opens a linked board from the accessible board-reference control', () => {
    const reference: CanvasNode = {
      id: 'board-link', board_id: 'board', node_type: 'icon', x: 50, y: 60, width: 190, height: 108,
      style: {}, label: { text: 'Controls' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false,
      payload: { boardReference: true, targetBoardId: 'controls-board', targetBoardName: 'Controls' },
      sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { [reference.id]: reference }, order: [reference.id] }, snapshot)
    const openBoard = vi.fn()
    render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onOpenBoardReference={openBoard} {...requiredProps} />)

    fireEvent.click(screen.getByRole('button', { name: 'Open linked board Controls' }))

    expect(openBoard).toHaveBeenCalledWith('controls-board')
  })

  it('offers every visible content link, focuses the first destination, and restores trigger focus on Escape', async () => {
    const reference: CanvasNode = {
      id: 'process-link', board_id: 'board', node_type: 'rect', x: 50, y: 60, width: 190, height: 108,
      style: {}, label: { text: 'Supplier approval' }, layer_index: 0, lift: 0, parent_node_id: null,
      locked: false, hidden: false,
      payload: { contentLinks: [
        { id: 'board-link', kind: 'board', label: 'Open process board', boardId: 'board-one' },
        { id: 'process-link', kind: 'process', label: 'Open manual process', boardId: 'board-two', nodeId: 'node-two' },
      ] },
      sort_order: 0, revision: 0,
    }
    const store = createCanvasStore({ ...board, nodes: { [reference.id]: reference }, order: [reference.id] }, snapshot)
    const openBoard = vi.fn()
    render(<CanvasSurface store={store} snapshot={snapshot} onScheduleMove={() => undefined} onOpenBoardReference={openBoard} {...requiredProps} />)

    const trigger = screen.getByRole('button', { name: 'Choose from 2 links' })
    fireEvent.click(trigger)
    const menu = screen.getByRole('dialog', { name: 'Links for Supplier approval' })
    expect(within(menu).getByText('Costruct board')).toBeInTheDocument()
    expect(within(menu).getByText('Process map')).toBeInTheDocument()
    expect(within(menu).getByRole('button', { name: /Open process board/ })).toHaveFocus()
    fireEvent.keyDown(menu, { key: 'Escape' })
    await waitFor(() => expect(trigger).toHaveFocus())

    fireEvent.click(trigger)
    const reopenedMenu = screen.getByRole('dialog', { name: 'Links for Supplier approval' })
    fireEvent.click(within(reopenedMenu).getByRole('button', { name: /Open manual process/ }))

    expect(openBoard).toHaveBeenCalledWith('board-two', 'node-two')
    expect(screen.queryByRole('dialog', { name: 'Links for Supplier approval' })).not.toBeInTheDocument()
  })

  it('shows external file-drop feedback and forwards files at the resolved canvas point', () => {
    const store = createCanvasStore(board, snapshot)
    const onExternalFileDrop = vi.fn()
    const file = new File(['image'], 'diagram.png', { type: 'image/png' })
    engineMock.resolveCanvasPoint.mockClear()
    engineMock.resolveCanvasPoint.mockReturnValue({ x: 145, y: 280 })
    const view = render(<CanvasSurface
      store={store}
      snapshot={snapshot}
      onScheduleMove={() => undefined}
      onExternalFileDrop={onExternalFileDrop}
      {...requiredProps}
    />)
    const stage = view.container.querySelector('.canvas-stage')!
    const dataTransfer = { types: ['Files'], files: [file], dropEffect: 'none' }

    fireEvent.dragEnter(stage, { dataTransfer })
    expect(stage).toHaveClass('canvas-stage--file-drag-over')
    expect(screen.getByRole('status')).toHaveTextContent('Drop one BPMN or image file')
    fireEvent.dragOver(stage, { dataTransfer, clientX: 400, clientY: 300 })
    fireEvent.drop(stage, { dataTransfer, clientX: 400, clientY: 300 })

    expect(stage).not.toHaveClass('canvas-stage--file-drag-over')
    expect(onExternalFileDrop).toHaveBeenCalledWith([file], { x: 145, y: 280 })
    expect(engineMock.resolveCanvasPoint).toHaveBeenCalled()
    engineMock.resolveCanvasPoint.mockReturnValue(null)
  })
})
