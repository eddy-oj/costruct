import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BoardDocument, BoardSnapshot, CanvasEdge, CanvasNode } from '../types'
import { createCanvasStore } from './engine/store'
import { SelectionToolbar } from './SelectionToolbar'
import { bpmnDraftStates, rememberBpmnDraft } from '../bpmnDrafts'
import { bpmnCanvasWarningsVisible, setBpmnCanvasWarningsVisible } from './bpmnWarningVisibility'

afterEach(() => {
  cleanup()
  bpmnDraftStates.set({})
  sessionStorage.clear()
  vi.useRealTimers()
})

const node: CanvasNode = {
  id: 'node', board_id: 'board', node_type: 'rect', x: 0, y: 0, width: 160, height: 90,
  style: { fill: '#172033', stroke: '#64748b', textColor: '#e2e8f0' }, label: { text: 'Node', fontSize: 16 },
  layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
}

const board: BoardDocument = {
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: { node }, edges: {}, order: ['node'],
}

const edge: CanvasEdge = {
  id: 'edge', board_id: 'board', source_node_id: null, target_node_id: null,
  source: { x: 0, y: 0 }, target: { x: 120, y: 0 }, waypoints: [], routing: 'straight',
  style: { stroke: '#334155' }, label: '', directed: true, rewirable: true, sort_order: 0, revision: 0,
}

describe('SelectionToolbar appearance controls', () => {
  it('shows a BPMN group\'s effective colours and marks picked colours as explicit', () => {
    const stage: CanvasNode = { ...node, node_type: 'bpmnGroup', style: { fill: '#ffffff', stroke: '#6366f1', textColor: '#15130e' } }
    const store = createCanvasStore({ ...board, nodes: { node: stage } })
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Fill color' }))
    expect(screen.getByLabelText('Fill hex color')).toHaveValue('#c2c2c2')
    expect(screen.getByLabelText('Selected node fill opacity')).toHaveValue('35')
    fireEvent.change(screen.getByLabelText('Fill hex color'), { target: { value: '#123456' } })
    fireEvent.click(screen.getByRole('button', { name: 'Border color' }))
    expect(screen.getByLabelText('Border hex color')).toHaveValue('#6366f1')
    // Re-picking the built-in accent is still a deliberate choice.
    fireEvent.change(screen.getByLabelText('Border hex color'), { target: { value: '#2647ff' } })
    fireEvent.click(screen.getByRole('button', { name: 'Text appearance' }))
    fireEvent.change(screen.getByLabelText('Text hex color'), { target: { value: '#abcdef' } })

    expect(store.doc.board.nodes.node.style).toMatchObject({
      fill: '#123456', fillExplicit: true, stroke: '#2647ff', strokeExplicit: true, textColor: '#abcdef', textColorExplicit: true,
    })
  })

  it('opens the BPMN element editor for an unlocked selected task', () => {
    const task: CanvasNode = { ...node, node_type: 'bpmnTask', payload: { bpmn_task_type: 'userTask' } }
    const store = createCanvasStore({ ...board, nodes: { node: task } })
    const onEditBpmnElement = vi.fn()
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onEditBpmnElement={onEditBpmnElement} />)
    fireEvent.click(screen.getByRole('button', { name: 'Edit BPMN element' }))
    expect(onEditBpmnElement).toHaveBeenCalledWith('node', 'element')
  })

  it('offers non-destructive crop for one unlocked image', () => {
    const image = { ...node, node_type: 'image' as const, payload: { src: '/photo.png' } }
    const store = createCanvasStore({ ...board, nodes: { node: image } })
    const onCropImage = vi.fn()
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onCropImage={onCropImage} />)

    fireEvent.click(screen.getByRole('button', { name: 'Crop' }))
    expect(onCropImage).toHaveBeenCalledWith(image)
  })

  it('shows descriptive node control tooltips after a 200ms hover delay', () => {
    vi.useFakeTimers()
    const store = createCanvasStore(board)
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    const toolbar = screen.getByRole('toolbar', { name: 'Selected node actions' })
    const controls = toolbar.querySelectorAll('button,input,select')
    expect(controls.length).toBeGreaterThan(0)
    controls.forEach((control) => expect(control.closest('[data-tooltip]')?.getAttribute('data-tooltip')).toBeTruthy())

    fireEvent.pointerOver(screen.getByRole('button', { name: 'Fill color' }))
    act(() => vi.advanceTimersByTime(199))
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
    act(() => vi.advanceTimersByTime(1))
    expect(screen.getByRole('tooltip')).toHaveTextContent('Change the selected node fill color and opacity')
  })

  it('sets and resets a custom label background from text appearance', () => {
    const store = createCanvasStore(board)
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Text appearance' }))
    expect(screen.getByText('Automatic: transparent inside the node, black outside.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Label background hex color'), { target: { value: '#123456' } })

    expect(store.doc.board.nodes.node.style).toMatchObject({
      labelBackgroundColor: '#123456',
      labelBackgroundColorExplicit: true,
    })
    fireEvent.click(screen.getByRole('button', { name: 'Reset label background to automatic' }))
    expect(store.doc.board.nodes.node.style.labelBackgroundColor).toBeUndefined()
    expect(store.doc.board.nodes.node.style.labelBackgroundColorExplicit).toBeUndefined()
  })

  it('toggles a bold title and adds, edits, sizes and removes a subtitle from the Text menu', () => {
    const store = createCanvasStore(board)
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Text appearance' }))
    fireEvent.click(screen.getByRole('button', { name: 'Bold title' }))
    expect(store.doc.board.nodes.node.label.fontWeight).toBe('bold')

    fireEvent.click(screen.getByRole('button', { name: 'Add subtitle' }))
    expect(store.doc.board.nodes.node.label.subtitle).toBe('Short description')
    const subtitle = screen.getByLabelText('Subtitle text')
    fireEvent.change(subtitle, { target: { value: 'Runtime components and data model' } })
    fireEvent.blur(subtitle)
    expect(store.doc.board.nodes.node.label.subtitle).toBe('Runtime components and data model')
    const size = screen.getByLabelText('Subtitle text size in pixels')
    fireEvent.change(size, { target: { value: '13' } })
    fireEvent.blur(size)
    expect(store.doc.board.nodes.node.label.subtitleFontSize).toBe(13)

    fireEvent.click(screen.getByRole('button', { name: 'Remove subtitle' }))
    expect(store.doc.board.nodes.node.label.subtitle).toBeUndefined()
  })

  it('adds a title badge and edits its text, type and colours from the Text menu', () => {
    const store = createCanvasStore(board)
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Text appearance' }))
    fireEvent.click(screen.getByRole('button', { name: 'Add title badge' }))
    expect(store.doc.board.nodes.node.label.titleBadge).toEqual({ text: '1', shape: 'square', fill: '#1b2f52', textColor: '#92afff' })

    const text = screen.getByLabelText('Title badge text')
    fireEvent.change(text, { target: { value: 'SECTION 1' } })
    fireEvent.blur(text)
    fireEvent.click(screen.getByRole('button', { name: 'Tag' }))
    fireEvent.change(screen.getByLabelText('Title badge colour'), { target: { value: '#0b2a33' } })
    fireEvent.change(screen.getByLabelText('Title badge text colour'), { target: { value: '#67e8f9' } })
    expect(store.doc.board.nodes.node.label.titleBadge).toEqual({ text: 'SECTION 1', shape: 'pill', fill: '#0b2a33', textColor: '#67e8f9' })
    expect(store.doc.board.nodes.node.label.text).toBe('Node')

    fireEvent.click(screen.getByRole('button', { name: 'Remove title badge' }))
    expect(store.doc.board.nodes.node.label.titleBadge).toBeUndefined()
  })

  it('numbers several selected cards in reading order when adding title badges', () => {
    const second: CanvasNode = { ...node, id: 'second', x: 300, y: 0 }
    const third: CanvasNode = { ...node, id: 'third', x: 0, y: 200 }
    const store = createCanvasStore({ ...board, nodes: { third, node, second }, order: ['third', 'node', 'second'] })
    store.actions.setSelection(['third', 'second', 'node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Text appearance' }))
    fireEvent.click(screen.getByRole('button', { name: 'Add title badge' }))
    expect(store.doc.board.nodes.node.label.titleBadge?.text).toBe('1')
    expect(store.doc.board.nodes.second.label.titleBadge?.text).toBe('2')
    expect(store.doc.board.nodes.third.label.titleBadge?.text).toBe('3')
  })

  it('switches the border between solid, dashed and dotted', () => {
    const store = createCanvasStore(board)
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Border color' }))
    fireEvent.click(screen.getByRole('button', { name: 'Dashed border' }))
    expect(store.doc.board.nodes.node.style.borderStyle).toBe('dashed')
    fireEvent.click(screen.getByRole('button', { name: 'Dotted border' }))
    expect(store.doc.board.nodes.node.style.borderStyle).toBe('dotted')
    fireEvent.click(screen.getByRole('button', { name: 'Solid border' }))
    expect(store.doc.board.nodes.node.style.borderStyle).toBeUndefined()
  })

  it('grows a tree from the selected card and arranges several cards from the Arrange menu', () => {
    const store = createCanvasStore(board)
    store.actions.setSelection(['node'])
    const { unmount } = render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)
    fireEvent.click(screen.getByRole('button', { name: 'Add child' }))
    const childId = [...store.$selection.get().nodes][0]
    expect(childId).not.toBe('node')
    expect(Object.values(store.doc.board.edges).some((item) => item.source_node_id === 'node' && item.target_node_id === childId)).toBe(true)
    unmount()

    store.actions.setSelection(['node', childId])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)
    fireEvent.click(screen.getByRole('button', { name: 'Arrange' }))
    fireEvent.change(screen.getByLabelText('Grid columns'), { target: { value: '2' } })
    fireEvent.change(screen.getByLabelText('Grid gap in pixels'), { target: { value: '10' } })
    fireEvent.click(screen.getByRole('button', { name: 'Arrange in grid' }))
    expect(store.doc.board.nodes[childId]).toMatchObject({ x: 170, y: 0 })
  })

  it('adds model-explorer items under a card and opens or refreshes a linked card', () => {
    const store = createCanvasStore(board)
    store.actions.setSelection(['node'])
    const onAddItems = vi.fn()
    const { unmount } = render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onAddItems={onAddItems} onOpenLinkedItem={() => undefined} />)
    fireEvent.click(screen.getByRole('button', { name: 'Add items' }))
    expect(onAddItems).toHaveBeenCalledWith(expect.objectContaining({ id: 'node' }))
    expect(screen.queryByRole('button', { name: 'Open item' })).toBeNull()
    unmount()

    const [linked] = store.actions.addLinkedTreeChildren('node', [{ id: 'item-1', name: 'Invoice capture' }])
    store.actions.setSelection([linked])
    const onOpen = vi.fn()
    const onRefresh = vi.fn()
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onAddItems={onAddItems} onOpenLinkedItem={onOpen} onRefreshLinkedItems={onRefresh} />)
    fireEvent.click(screen.getByRole('button', { name: 'Open item' }))
    expect(onOpen).toHaveBeenCalledWith('item-1', linked)
    fireEvent.click(screen.getByRole('button', { name: 'Update names from items' }))
    expect(onRefresh).toHaveBeenCalled()
  })

  it('provides a descriptive tooltip for every edge toolbar control', () => {
    const store = createCanvasStore({ ...board, nodes: {}, edges: { edge }, order: ['edge'] })
    store.actions.setSelection([], ['edge'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    const toolbar = screen.getByRole('toolbar', { name: 'Selected edge actions' })
    const controls = toolbar.querySelectorAll('button,input,select')
    expect(controls.length).toBeGreaterThan(0)
    controls.forEach((control) => expect(control.closest('[data-tooltip]')?.getAttribute('data-tooltip')).toBeTruthy())
  })

  it('shows the selected row count and deletes all selected timeline rows together', () => {
    const snapshot: BoardSnapshot = {
      board: { id: 'board', project_id: 'project', name: 'Board', camera: {}, layers: [], revision: 0 },
      nodes: [], edges: [], timelinePlacements: [], assignments: [], timelineDependencies: [],
      timelines: [{ id: 'timeline', project_id: 'project', name: 'Plan', range_start: null, range_end: null, display_config: {}, revision: 0 }],
      lanes: [{ id: 'lane', timeline_id: 'timeline', label: 'Lane', sort_order: 0, collapsed: false, base_height: 56 }],
      tasks: [
        { id: 'task-1', project_id: 'project', title: 'One', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} },
        { id: 'task-2', project_id: 'project', title: 'Two', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} },
      ],
      timelineTasks: [
        { id: 'item-1', timeline_id: 'timeline', task_id: 'task-1', parent_id: null, sibling_order: 0, lane_id: 'lane', stack_index: 0, start_date: '2026-08-01', finish_date: '2026-08-02', revision: 0 },
        { id: 'item-2', timeline_id: 'timeline', task_id: 'task-2', parent_id: null, sibling_order: 1, lane_id: 'lane', stack_index: 0, start_date: '2026-08-03', finish_date: '2026-08-04', revision: 0 },
      ],
    }
    const store = createCanvasStore(board, snapshot)
    const onDelete = vi.fn()
    store.actions.setTimelineTaskSelection(['item-1', 'item-2'], 'item-2')
    render(<SelectionToolbar store={store} onDeleteTimelineTask={onDelete} />)

    expect(screen.getByText('2 activities')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Delete 2 rows' }))
    expect(onDelete).toHaveBeenCalledWith('timeline', ['item-1', 'item-2'])
    expect(screen.queryByRole('button', { name: /dependencies/i })).not.toBeInTheDocument()
  })

  it('uses the placement-scoped board-session dependency state for the selected activity toolbar', () => {
    const timelineNode: CanvasNode = { ...node, node_type: 'timeline', payload: { timelineId: 'timeline' } }
    const snapshot: BoardSnapshot = {
      board: { id: 'board', project_id: 'project', name: 'Board', camera: {}, layers: [], revision: 0 },
      nodes: [], edges: [], timelinePlacements: [], assignments: [],
      timelines: [{ id: 'timeline', project_id: 'project', name: 'Plan', range_start: null, range_end: null, display_config: {}, revision: 0 }],
      lanes: [{ id: 'lane', timeline_id: 'timeline', label: 'Lane', sort_order: 0, collapsed: false, base_height: 56 }],
      tasks: [{ id: 'task-1', project_id: 'project', title: 'Groundworks', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} }],
      timelineTasks: [{ id: 'item-1', timeline_id: 'timeline', task_id: 'task-1', parent_id: null, sibling_order: 0, lane_id: 'lane', stack_index: 0, start_date: '2026-08-01', finish_date: '2026-08-02', revision: 0 }],
      timelineDependencies: [{ id: 'dependency', timeline_id: 'timeline', predecessor_id: 'item-1', successor_id: 'item-2', dependency_type: 'finish_to_start', lag_days: 0 }],
    }
    const placedBoard = { ...board, nodes: { node: timelineNode } }
    const store = createCanvasStore(placedBoard, snapshot)
    store.actions.setTimelineTaskSelection(['item-1'], 'item-1', 'node')
    const view = render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Show dependencies (1)' }))
    expect(store.$dependencyVisibility.get()).toEqual({ kind: 'activity', timelineNodeId: 'node', timelineId: 'timeline', timelineTaskId: 'item-1' })
    expect(sessionStorage.getItem('costruct-dependency-visibility:board')).toContain('item-1')
    expect(screen.getByRole('button', { name: 'Hide dependencies (1)' })).toHaveAttribute('aria-pressed', 'true')

    view.unmount()
    const restored = createCanvasStore(placedBoard, snapshot)
    expect(restored.$dependencyVisibility.get()).toEqual({ kind: 'activity', timelineNodeId: 'node', timelineId: 'timeline', timelineTaskId: 'item-1' })
  })

  it('updates fill, text, border, their opacity, and custom text size overrides', () => {
    const store = createCanvasStore(board)
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    const fillTrigger = screen.getByRole('button', { name: 'Fill color' })
    const textTrigger = screen.getByRole('button', { name: 'Text appearance' })
    const borderTrigger = screen.getByRole('button', { name: 'Border color' })
    expect(fillTrigger).toHaveTextContent('')
    expect(textTrigger).toHaveTextContent('Aa')
    expect(borderTrigger).toHaveTextContent('')
    expect(screen.queryByText('Node')).not.toBeInTheDocument()

    fireEvent.click(fillTrigger)
    fireEvent.change(screen.getByLabelText('Fill hex color'), { target: { value: '#123456' } })
    fireEvent.change(screen.getByLabelText('Selected node fill opacity'), { target: { value: '35' } })
    fireEvent.click(textTrigger)
    fireEvent.change(screen.getByLabelText('Text hex color'), { target: { value: 'abcdef' } })
    fireEvent.change(screen.getByLabelText('Selected node text opacity'), { target: { value: '70' } })
    expect(screen.getByRole('group', { name: 'Text size' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Selected node font'), { target: { value: 'Georgia' } })
    fireEvent.click(borderTrigger)
    fireEvent.change(screen.getByLabelText('Border hex color'), { target: { value: '#fedcba' } })
    fireEvent.change(screen.getByLabelText('Selected node border opacity'), { target: { value: '55' } })
    const size = screen.getByLabelText('Selected node text size in pixels')
    fireEvent.change(size, { target: { value: '28' } })
    fireEvent.blur(size)
    fireEvent.click(screen.getByRole('button', { name: 'Increase selected node text size' }))

    expect(store.doc.board.nodes.node.style).toMatchObject({ fill: '#123456', fillOpacity: 0.35, textColor: '#abcdef', textOpacity: 0.7, stroke: '#fedcba', strokeOpacity: 0.55 })
    expect(store.doc.board.nodes.node.label.fontSize).toBe(29)
    expect(store.doc.board.nodes.node.label.fontFamily).toBe('Georgia')
  })

  it('edits derived badge appearance without changing its process state', () => {
    const derived: CanvasNode = {
      ...node,
      payload: {
        contentLinks: [{ id: 'link', kind: 'board', boardId: 'other', label: 'Open' }],
        scenarioProcess: { mapStatus: 'mapped', mapStatusLabel: 'Mapped and bound' },
        presentationStatus: {
          value: 'mapped', source: 'derived', label: 'MAPPED AND BOUND', fill: '#315fba', stroke: '#5c82c7', textColor: '#ffffff', fontSize: 8, placement: 'bottom-left',
          managedAppearance: { fill: '#315fba', stroke: '#5c82c7', textColor: '#ffffff', fontSize: 14, placement: 'top-left' },
          options: [{ value: 'mapped', label: 'Mapped and bound', fill: '#315fba', stroke: '#5c82c7', textColor: '#ffffff' }],
        },
      },
    }
    const store = createCanvasStore({ ...board, nodes: { node: derived } })
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Status badge' }))
    expect(screen.getByText(/comes from the process mapping/i)).toBeInTheDocument()
    expect(screen.getByText(/draft design binding, not runtime readiness/i)).toBeInTheDocument()
    expect(screen.queryByLabelText('Status badge text')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remove badge' })).not.toBeInTheDocument()
    expect(screen.getByRole('option', { name: /Bottom right/ })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Status badge position'), { target: { value: 'top-right' } })
    fireEvent.change(screen.getByLabelText('Status badge text size in pixels'), { target: { value: '14' } })

    expect(store.doc.board.nodes.node.payload.scenarioProcess).toEqual({ mapStatus: 'mapped', mapStatusLabel: 'Mapped and bound' })
    expect(store.doc.board.nodes.node.payload.presentationStatusOverride).toMatchObject({ placement: 'top-right', fontSize: 14 })

    fireEvent.click(screen.getByRole('button', { name: 'Reset badge appearance' }))
    expect(store.doc.board.nodes.node.payload.presentationStatusOverride).toBeUndefined()
    expect(store.doc.board.nodes.node.payload.presentationStatus).toMatchObject({ placement: 'top-left', fontSize: 14 })
  })

  it('reports a mapped process state without recreating its suppressed default badge', () => {
    const mapped: CanvasNode = {
      ...node,
      payload: {
        contentLinks: [{ id: 'link', kind: 'board', boardId: 'other', label: 'Open' }],
        scenarioProcess: { mapStatus: 'exact-catalogue-binding', mapStatusLabel: 'Mapped and bound' },
      },
    }
    const store = createCanvasStore({ ...board, nodes: { node: mapped } })
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Status badge' }))

    expect(screen.getByRole('dialog', { name: 'Mapping status details' })).toBeInTheDocument()
    expect(screen.getByText('Mapped and bound')).toBeInTheDocument()
    expect(screen.getByText(/no duplicate badge is shown/i)).toBeInTheDocument()
    expect(screen.queryByLabelText('Status badge position')).not.toBeInTheDocument()
    expect(store.doc.board.nodes.node.payload.presentationStatus).toBeUndefined()
  })

  it('stores and can clear an explicit typography override for managed nodes', () => {
    const managed: CanvasNode = { ...node, payload: { _costruct_mcp_architecture: { externalKey: 'node' } } }
    const store = createCanvasStore({ ...board, nodes: { node: managed } })
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Text appearance' }))
    const size = screen.getByLabelText('Selected node text size in pixels')
    fireEvent.change(size, { target: { value: '54' } })
    fireEvent.blur(size)
    expect(store.doc.board.nodes.node.payload.presentationLabelOverride).toMatchObject({ fontSize: 54 })
    expect(store.doc.board.nodes.node.payload.presentationLabelManaged).toEqual({ fontSize: 16 })

    fireEvent.click(screen.getByRole('button', { name: 'Reset typography' }))
    expect(store.doc.board.nodes.node.payload.presentationLabelOverride).toBeUndefined()
    expect(store.doc.board.nodes.node.payload.presentationLabelManaged).toBeUndefined()
    expect(store.doc.board.nodes.node.label.fontSize).toBe(16)
  })

  it('applies square, curved, pill, and custom corner radii', () => {
    const store = createCanvasStore(board)
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Border color' }))
    fireEvent.click(screen.getByRole('button', { name: 'Square corners' }))
    expect(store.doc.board.nodes.node.style.cornerRadius).toBe(0)
    fireEvent.click(screen.getByRole('button', { name: 'Curved corners' }))
    expect(store.doc.board.nodes.node.style.cornerRadius).toBe(12)
    fireEvent.click(screen.getByRole('button', { name: 'Pill corners' }))
    expect(store.doc.board.nodes.node.style.cornerRadius).toBe('pill')
    const custom = screen.getByLabelText('Custom corner radius in pixels')
    fireEvent.change(custom, { target: { value: '24' } })
    fireEvent.blur(custom)
    expect(store.doc.board.nodes.node.style.cornerRadius).toBe(24)
  })

  it('lets the context toolbar override automatic rectangle label wrapping', () => {
    const store = createCanvasStore(board)
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Text appearance' }))
    const wrap = screen.getByRole('button', { name: 'Wrap text' })
    expect(wrap).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(wrap)
    expect(store.doc.board.nodes.node.label.wrapText).toBe(false)
    expect(wrap).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(wrap)
    expect(store.doc.board.nodes.node.label.wrapText).toBe(true)
  })

  it('supports mixed card selections while excluding and disabling protected geometry', () => {
    const second = { ...node, id: 'second', x: 220, style: { ...node.style, cornerRadius: 12 } }
    const store = createCanvasStore({ ...board, nodes: { node: { ...node, style: { ...node.style, cornerRadius: 0 } }, second }, order: ['node', 'second'] })
    store.actions.setSelection(['node', 'second'])
    const view = render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Border color' }))
    expect(screen.getByLabelText('Custom corner radius in pixels')).toHaveValue(null)
    fireEvent.click(screen.getByRole('button', { name: 'Pill corners' }))
    expect(store.doc.board.nodes.node.style.cornerRadius).toBe('pill')
    expect(store.doc.board.nodes.second.style.cornerRadius).toBe('pill')

    act(() => store.actions.setSelectionLocked(true))
    expect(screen.getByRole('button', { name: 'Square corners' })).toBeDisabled()
    expect(screen.getByLabelText('Custom corner radius in pixels')).toBeDisabled()

    const circle = { ...node, node_type: 'circle' as const }
    const circleStore = createCanvasStore({ ...board, nodes: { node: circle } })
    circleStore.actions.setSelection(['node'])
    view.rerender(<SelectionToolbar store={circleStore} onDeleteTimelineTask={() => undefined} />)
    expect(screen.queryByRole('group', { name: 'Corner radius' })).not.toBeInTheDocument()
  })

  it('applies and adds shared project colour presets from the picker', () => {
    const store = createCanvasStore(board)
    const onAdd = vi.fn()
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} projectColourPresets={[{ id: 'brand', name: 'Brand blue', colour: '#123abc' }]} onAddProjectColourPreset={onAdd} />)

    fireEvent.click(screen.getByRole('button', { name: 'Fill color' }))
    fireEvent.click(screen.getByRole('button', { name: 'Use Brand blue #123abc' }))
    expect(store.doc.board.nodes.node.style.fill).toBe('#123abc')
    fireEvent.change(screen.getByLabelText('Fill hex color'), { target: { value: '#654321' } })
    fireEvent.click(screen.getByRole('button', { name: '＋ Add to project presets' }))
    expect(onAdd).toHaveBeenCalledWith('#654321')
  })

  it('groups locking and stacking actions under More', () => {
    const store = createCanvasStore(board)
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'More node actions' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Lock selected nodes' }))

    expect(store.doc.board.nodes.node.locked).toBe(true)
    expect(screen.queryByRole('menu', { name: 'More node actions' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'More node actions' }))
    expect(screen.getByRole('menuitem', { name: 'Unlock selected nodes' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /send to back/i })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /send backward/i })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /bring forward/i })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: /bring to front/i })).toBeInTheDocument()
  })

  it('applies context-bar text sizing and deletion to a multi-selection', () => {
    const second = { ...node, id: 'second', x: 220, label: { ...node.label, text: 'Second', fontSize: 20 } }
    const store = createCanvasStore({ ...board, nodes: { node, second }, order: ['node', 'second'] })
    store.actions.setSelection(['node', 'second'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    expect(screen.queryByText('2 objects')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Group' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Text appearance' }))
    expect(screen.getByLabelText('Selected node font')).toHaveValue('Archivo')
    fireEvent.click(screen.getByRole('button', { name: 'Increase selected node text size' }))
    expect(store.doc.board.nodes.node.label.fontSize).toBe(17)
    expect(store.doc.board.nodes.second.label.fontSize).toBe(21)
    fireEvent.change(screen.getByLabelText('Selected node font'), { target: { value: 'Courier New' } })
    expect(store.doc.board.nodes.node.label.fontFamily).toBe('Courier New')
    expect(store.doc.board.nodes.second.label.fontFamily).toBe('Courier New')

    fireEvent.click(screen.getByRole('button', { name: 'More node actions' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Delete 2' }))
    expect(store.doc.board.nodes).toEqual({})
  })

  it('offers horizontal and vertical alignment in one pop-out menu', () => {
    const store = createCanvasStore(board)
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    const trigger = screen.getByRole('button', { name: 'Text alignment' })
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('menu', { name: 'Text alignment options' })).not.toBeInTheDocument()

    fireEvent.click(trigger)
    expect(screen.getByRole('menu', { name: 'Text alignment options' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Align text right' }))
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Align text bottom' }))

    expect(store.doc.board.nodes.node.label).toMatchObject({ textAlign: 'right', verticalAlign: 'bottom' })
    expect(screen.getByRole('menuitemradio', { name: 'Align text right' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByRole('menuitemradio', { name: 'Align text bottom' })).toHaveAttribute('aria-checked', 'true')
  })

  it('moves an externally placed child-container label back inside when it is aligned', () => {
    const parent: CanvasNode = { ...node, id: 'parent', node_type: 'container' }
    const child: CanvasNode = {
      ...node,
      id: 'child',
      node_type: 'container',
      parent_node_id: parent.id,
      label: { text: 'Child service', anchor: 'top', offsetX: 12, offsetY: -8, rotation: .2, verticalAlign: 'top' },
    }
    const store = createCanvasStore({ ...board, nodes: { parent, child }, order: [parent.id, child.id] })
    store.actions.setSelection([child.id])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Text alignment' }))
    expect(screen.getByRole('menuitemradio', { name: 'Align text top' })).toHaveAttribute('aria-checked', 'true')
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Align text middle' }))

    expect(store.doc.board.nodes.child.label).toMatchObject({ anchor: 'inside', verticalAlign: 'middle' })
    expect(store.doc.board.nodes.child.label.offsetX).toBeUndefined()
    expect(store.doc.board.nodes.child.label.offsetY).toBeUndefined()
    expect(store.doc.board.nodes.child.label.rotation).toBeUndefined()
  })

  it('does not show text alignment for timelines or image-only nodes', () => {
    const timelineNode: CanvasNode = { ...node, node_type: 'timeline' }
    const store = createCanvasStore({ ...board, nodes: { node: timelineNode } })
    store.actions.setSelection(['node'])
    const view = render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)
    expect(screen.queryByRole('button', { name: 'Text alignment' })).not.toBeInTheDocument()

    store.doc.board.nodes.node = { ...node, node_type: 'image' }
    store.actions.setSelection([])
    store.actions.setSelection(['node'])
    view.rerender(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)
    expect(screen.queryByRole('button', { name: 'Text alignment' })).not.toBeInTheDocument()
  })

  it('makes a selected edge label directly editable', () => {
    const store = createCanvasStore({ ...board, nodes: {}, edges: { edge }, order: ['edge'] })
    store.actions.setSelection([], ['edge'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Edit connector label' }))
    const label = screen.getByLabelText('Edge label')
    expect(label).toHaveAttribute('placeholder', 'Add label')
    fireEvent.change(label, { target: { value: 'Approves' } })

    expect(store.doc.board.edges.edge.label).toBe('Approves')
    fireEvent.keyDown(label, { key: 'Escape' })
    expect(screen.queryByRole('dialog', { name: 'Edit connector label' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Edit connector label' })).toHaveFocus()
  })

  it('identifies reporting lines and keeps their directed semantics fixed', () => {
    const reporting = { ...edge, style: { ...edge.style, orgChartReporting: true } }
    const store = createCanvasStore({ ...board, nodes: {}, edges: { edge: reporting }, order: ['edge'] })
    store.actions.setSelection([], ['edge'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    expect(screen.getByText('Reporting line')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Edit connector label' }))
    expect(screen.getByLabelText('Edge label')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Connector settings' }))
    expect(screen.getByRole('button', { name: 'Animated' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Arrow' })).not.toBeInTheDocument()
  })

  it('changes a selected edge color and switches between solid and dashed lines', () => {
    const store = createCanvasStore({ ...board, nodes: {}, edges: { edge }, order: ['edge'] })
    store.actions.setSelection([], ['edge'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Edge color' }))
    fireEvent.change(screen.getByLabelText('Edge hex color'), { target: { value: '#abcdef' } })
    fireEvent.click(screen.getByRole('button', { name: 'Connector settings' }))
    fireEvent.click(screen.getByRole('button', { name: 'Dashed edge' }))

    expect(store.doc.board.edges.edge.style).toMatchObject({ stroke: '#abcdef', lineStyle: 'dashed' })
    fireEvent.click(screen.getByRole('button', { name: 'Solid edge' }))
    expect(store.doc.board.edges.edge.style).toEqual({ stroke: '#abcdef' })
  })

  it('changes the color of every selected edge together', () => {
    const second = { ...edge, id: 'second', style: { stroke: '#64748b' } }
    const store = createCanvasStore({ ...board, nodes: {}, edges: { edge, second }, order: ['edge', 'second'] })
    store.actions.setSelection([], ['edge', 'second'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Edges color' }))
    fireEvent.change(screen.getByLabelText('Edges hex color'), { target: { value: '#123abc' } })

    expect(store.doc.board.edges.edge.style.stroke).toBe('#123abc')
    expect(store.doc.board.edges.second.style.stroke).toBe('#123abc')
  })

  it('offers color as an appearance control for hierarchy edges', () => {
    const hierarchy = { ...edge, style: { ...edge.style, hierarchyRelationship: true } }
    const store = createCanvasStore({ ...board, nodes: {}, edges: { edge: hierarchy }, order: ['edge'] })
    store.actions.setSelection([], ['edge'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Edge color' }))
    fireEvent.change(screen.getByLabelText('Edge hex color'), { target: { value: '#fedcba' } })

    expect(store.doc.board.edges.edge.style.stroke).toBe('#fedcba')
  })

  it('toggles animation for an individual selected edge', () => {
    const store = createCanvasStore({ ...board, nodes: {}, edges: { edge }, order: ['edge'] })
    store.actions.setSelection([], ['edge'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Connector settings' }))
    const animated = screen.getByRole('button', { name: 'Animated' })
    expect(animated).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(animated)

    expect(store.doc.board.edges.edge.style).toMatchObject({ stroke: '#334155', animated: false })
    expect(animated).toHaveAttribute('aria-pressed', 'false')
  })

  it('does not offer BPMN flow semantics for ordinary connected nodes', () => {
    const target = { ...node, id: 'target', x: 240 }
    const connected = { ...edge, source_node_id: node.id, target_node_id: target.id }
    const store = createCanvasStore({ ...board, nodes: { node, target }, edges: { edge: connected }, order: ['node', 'target', 'edge'] })
    store.actions.setSelection([], ['edge'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    expect(screen.queryByRole('button', { name: 'BPMN flow' })).not.toBeInTheDocument()
  })

  it('routes managed DBML relationships back to the editor instead of exposing direct edits', () => {
    const database: CanvasNode = { ...node, id: 'database', node_type: 'dbmlDatabase' }
    const relationship: CanvasEdge = { ...edge, style: { ...edge.style, dbmlRelationship: true, dbmlDatabaseId: database.id } }
    const store = createCanvasStore({ ...board, nodes: { database }, edges: { edge: relationship }, order: ['database', 'edge'] })
    const onOpenDbml = vi.fn()
    store.actions.setSelection([], ['edge'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onOpenDbml={onOpenDbml} />)

    expect(screen.queryByRole('button', { name: 'Delete' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Edge label')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Open DBML' }))
    expect(onOpenDbml).toHaveBeenCalledWith(database.id)
  })

  it('does not expose direct deletion for a managed DBML table', () => {
    const database: CanvasNode = { ...node, id: 'database', node_type: 'dbmlDatabase' }
    const table: CanvasNode = { ...node, id: 'table', node_type: 'dbmlTable', parent_node_id: database.id }
    const store = createCanvasStore({ ...board, nodes: { database, table }, edges: {}, order: ['database', 'table'] })
    store.actions.setSelection(['table'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    expect(screen.getByRole('button', { name: 'Open table' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete' })).not.toBeInTheDocument()
  })

  it('groups BPMN and PDF exports into one icon menu for every node in a process', () => {
    const process: CanvasNode = { ...node, id: 'process', node_type: 'bpmnContainer' }
    const task: CanvasNode = { ...node, id: 'task', node_type: 'bpmnTask', parent_node_id: process.id }
    const store = createCanvasStore({ ...board, nodes: { process, task }, edges: {}, order: ['process', 'task'] })
    const onExportBpmn = vi.fn()
    const onExportBpmnPdf = vi.fn()
    store.actions.setSelection([task.id])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onExportBpmn={onExportBpmn} onExportBpmnPdf={onExportBpmnPdf} />)

    const trigger = screen.getByRole('button', { name: 'Export' })
    expect(trigger).toHaveTextContent('')
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('button', { name: 'Export BPMN' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Export PDF' })).not.toBeInTheDocument()

    fireEvent.click(trigger)
    expect(screen.getByRole('menu', { name: 'Export' })).toBeInTheDocument()
    expect(trigger).toHaveAttribute('aria-expanded', 'true')
    fireEvent.click(screen.getByRole('menuitem', { name: 'BPMN' }))
    expect(onExportBpmn).toHaveBeenCalledWith(process.id)
    expect(screen.queryByRole('menu', { name: 'Export' })).not.toBeInTheDocument()

    fireEvent.click(trigger)
    fireEvent.click(screen.getByRole('menuitem', { name: 'PDF' }))
    expect(onExportBpmnPdf).toHaveBeenCalledWith(process.id)
  })

  it('keeps lane creation out of the BPMN node toolbar', () => {
    const process: CanvasNode = { ...node, id: 'process', node_type: 'bpmnContainer' }
    const call: CanvasNode = { ...node, id: 'call', node_type: 'bpmnCallActivity', parent_node_id: process.id }
    const callStore = createCanvasStore({ ...board, nodes: { process, call }, edges: {}, order: ['process', 'call'] })
    const onOpenBpmnControls = vi.fn()
    callStore.actions.setSelection([call.id])
    const callView = render(<SelectionToolbar store={callStore} onDeleteTimelineTask={() => undefined} onOpenBpmnControls={onOpenBpmnControls} />)
    expect(screen.getByRole('button', { name: 'Governance controls' })).toHaveTextContent('')
    fireEvent.click(screen.getByRole('button', { name: 'Governance controls' }))
    expect(onOpenBpmnControls).toHaveBeenCalledWith(process.id, call.id)
    callView.unmount()

    const store = createCanvasStore({ ...board, nodes: { process }, edges: {}, order: ['process'] })
    store.actions.setSelection([process.id])
    const addContent = vi.fn()
    const autoLayout = vi.fn()
    const repairSpacing = vi.fn()
    const validate = vi.fn()
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onAddBpmnContent={addContent} onAutoLayoutBpmn={autoLayout} onRepairBpmnSpacing={repairSpacing} onValidateBpmn={validate} />)

    const add = screen.getByRole('button', { name: 'Add content' })
    expect(add).toHaveTextContent('')
    fireEvent.click(add)
    expect(addContent).toHaveBeenCalledWith(process.id)
    expect(screen.queryByRole('button', { name: 'Add lane' })).not.toBeInTheDocument()
    expect(screen.queryByText('Auto layout', { exact: true })).not.toBeInTheDocument()
    expect(screen.queryByText('Repair heading spacing')).not.toBeInTheDocument()
    expect(screen.queryByText('Validate', { exact: true })).not.toBeInTheDocument()
    const tools = screen.getByRole('button', { name: 'BPMN tools' })
    expect(tools).toHaveTextContent('')
    for (const [name, action] of [['Auto layout', autoLayout], ['Repair heading spacing', repairSpacing], ['Validate', validate]] as const) {
      fireEvent.click(tools)
      fireEvent.click(screen.getByRole('menuitem', { name }))
      expect(action).toHaveBeenCalledWith(process.id)
      expect(screen.queryByRole('menu', { name: 'BPMN tools' })).not.toBeInTheDocument()
      expect(tools).toHaveFocus()
    }
    fireEvent.keyDown(tools, { key: 'ArrowDown' })
    expect(screen.getByRole('menuitem', { name: 'Auto layout' })).toHaveFocus()
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' })
    expect(screen.getByRole('menuitem', { name: 'Repair heading spacing' })).toHaveFocus()
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
    expect(screen.queryByRole('menu', { name: 'BPMN tools' })).not.toBeInTheDocument()
    expect(tools).toHaveFocus()
    fireEvent.click(tools)
    fireEvent.pointerDown(document.body)
    expect(screen.queryByRole('menu', { name: 'BPMN tools' })).not.toBeInTheDocument()
  })

  it('offers detachment only for an attached BPMN boundary event', () => {
    const process: CanvasNode = { ...node, id: 'process', node_type: 'bpmnContainer' }
    const lane: CanvasNode = { ...node, id: 'lane', node_type: 'bpmnLane', parent_node_id: process.id }
    const task: CanvasNode = { ...node, id: 'task', node_type: 'bpmnTask', parent_node_id: lane.id }
    const boundary: CanvasNode = { ...node, id: 'boundary', node_type: 'bpmnBoundaryEvent', parent_node_id: task.id }
    const store = createCanvasStore({ ...board, nodes: { process, lane, task, boundary }, order: ['process', 'lane', 'task', 'boundary'] })
    store.actions.setSelection([task.id])
    const view = render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)
    expect(screen.queryByRole('button', { name: /detach/i })).not.toBeInTheDocument()

    act(() => store.actions.setSelection([boundary.id]))
    view.rerender(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)
    fireEvent.click(screen.getByRole('button', { name: 'More node actions' }))
    expect(screen.getByRole('menuitem', { name: 'Detach event' })).toHaveAttribute(
      'data-tooltip',
      'Convert this boundary event to a freely movable intermediate event',
    )
  })

  it('opens the relationship isolation view for a selected DBML table', () => {
    const database: CanvasNode = { ...node, id: 'database', node_type: 'dbmlDatabase' }
    const table: CanvasNode = { ...node, id: 'table', node_type: 'dbmlTable', parent_node_id: database.id }
    const store = createCanvasStore({ ...board, nodes: { database, table }, order: ['database', 'table'] })
    const onIsolateDbmlTable = vi.fn()
    store.actions.setSelection([table.id])

    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onIsolateDbmlTable={onIsolateDbmlTable} />)
    fireEvent.click(screen.getByRole('button', { name: 'Relationship options' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Open relationship explorer…' }))

    expect(onIsolateDbmlTable).toHaveBeenCalledWith(table.id)
  })

  it('opens metadata for the selected table in its owning database', () => {
    const database: CanvasNode = { ...node, id: 'database', node_type: 'dbmlDatabase' }
    const table: CanvasNode = { ...node, id: 'table', node_type: 'dbmlTable', parent_node_id: database.id }
    const store = createCanvasStore({ ...board, nodes: { database, table }, order: ['database', 'table'] })
    const open = vi.fn()
    store.actions.setSelection([table.id])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onOpenDbml={open} />)
    fireEvent.click(screen.getByRole('button', { name: 'Table ▾' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Table metadata…' }))
    expect(open).toHaveBeenCalledWith(database.id, table.id, 'metadata')
  })

  it('opens shared structure and toggles metadata labels for the database model', () => {
    const database: CanvasNode = { ...node, id: 'database', node_type: 'dbmlDatabase' }
    const table: CanvasNode = { ...node, id: 'table', node_type: 'dbmlTable', parent_node_id: database.id }
    const store = createCanvasStore({ ...board, nodes: { database, table }, order: ['database', 'table'] })
    const open = vi.fn()
    store.actions.setSelection([table.id])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onOpenSharedStructure={open} />)
    fireEvent.click(screen.getByRole('button', { name: 'Table ▾' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Shared structure…' }))
    expect(open).toHaveBeenCalledWith(table.id)
    fireEvent.click(screen.getByRole('button', { name: 'Table ▾' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Hide metadata tags' }))
    expect(store.doc.board.nodes.database.payload.dbmlShowMetadataTags).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Table ▾' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Show metadata tags' }))
    expect(store.doc.board.nodes.database.payload.dbmlShowMetadataTags).toBe(true)
  })

  it('toggles relationship edges from the selected DBML database toolbar', () => {
    const database: CanvasNode = { ...node, id: 'database', node_type: 'dbmlDatabase' }
    const store = createCanvasStore({ ...board, nodes: { database }, order: ['database'] })
    store.actions.setSelection([database.id])

    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)
    expect(screen.getByRole('button', { name: 'View type ▾' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Auto layout schema ▾' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Order ▾' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Lock selected nodes' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Delete' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Database tools' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'More node actions' })).not.toBeInTheDocument()
    const before = structuredClone(store.doc.board)
    const show = screen.getByRole('button', { name: 'Show relationships' })
    expect(show).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(show)
    expect(store.$dbmlRelationshipsVisible.get()).toBe(true)
    const hide = screen.getByRole('button', { name: 'Hide relationships' })
    expect(hide).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(hide)
    expect(store.$dbmlRelationshipsVisible.get()).toBe(false)
    expect(store.doc.board).toEqual(before)
  })

  it('offers a direct visibility toggle on a table, independent of other users and board history', () => {
    const database: CanvasNode = { ...node, id: 'database', node_type: 'dbmlDatabase' }
    const table: CanvasNode = { ...node, id: 'table', node_type: 'dbmlTable', parent_node_id: database.id, payload: { dbmlDatabaseId: database.id } }
    const document = { ...board, nodes: { database, table }, order: ['database', 'table'] }
    const store = createCanvasStore(structuredClone(document))
    const anotherUser = createCanvasStore(structuredClone(document))
    store.actions.setSelection([table.id])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)
    fireEvent.click(screen.getByRole('button', { name: 'Show relationships', exact: true }))
    expect(store.$dbmlRelationshipsVisible.get()).toBe(true)
    expect(anotherUser.$dbmlRelationshipsVisible.get()).toBe(false)
    expect(store.doc.board).toEqual(document)
    store.actions.loadBoard(structuredClone(document))
    expect(store.$dbmlRelationshipsVisible.get()).toBe(true)
  })

  it('switches a database between conceptual and logical views without changing its schema payload', () => {
    const database: CanvasNode = { ...node, id: 'database', node_type: 'dbmlDatabase', payload: { dbmlContent: 'Table clients { id int }' } }
    const store = createCanvasStore({ ...board, nodes: { database }, order: ['database'] })
    store.actions.setSelection([database.id])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: /View type/ }))
    expect(screen.getByRole('menuitemradio', { name: 'Logical data model' })).toHaveAttribute('aria-checked', 'true')
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Conceptual data model' }))
    expect(store.doc.board.nodes.database.style.dbmlViewType).toBe('conceptual')
    expect(store.doc.board.nodes.database.payload).toEqual({ dbmlContent: 'Table clients { id int }' })

    fireEvent.click(screen.getByRole('button', { name: /View type/ }))
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Logical data model' }))
    expect(store.doc.board.nodes.database.style.dbmlViewType).toBe('logical')
  })

  it('offers all database layouts from the selected schema toolbar', () => {
    const database: CanvasNode = { ...node, id: 'database', node_type: 'dbmlDatabase', payload: { dbmlLayoutMode: 'wide' } }
    const store = createCanvasStore({ ...board, nodes: { database }, order: ['database'] })
    const onAutoLayoutDbml = vi.fn()
    store.actions.setSelection([database.id])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onAutoLayoutDbml={onAutoLayoutDbml} />)
    fireEvent.click(screen.getByRole('button', { name: /Auto layout schema/ }))
    expect(screen.getByRole('menuitemradio', { name: 'Balanced' })).toHaveAttribute('aria-checked', 'false')
    expect(screen.getByRole('menuitemradio', { name: 'Wide · up to 5' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.queryByRole('menuitemradio', { name: 'Force-directed' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Dependency flow' }))
    expect(onAutoLayoutDbml).toHaveBeenCalledWith(database.id, 'dependency')
  })

  it('toggles the selected timeline placement between its own table and chart-only modes', () => {
    const timelineNode: CanvasNode = { ...node, node_type: 'timeline', payload: { timelineId: 'timeline-a', displayMode: 'both' } }
    const store = createCanvasStore({ ...board, nodes: { node: timelineNode } })
    store.actions.setSelection(['node'])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)

    fireEvent.click(screen.getByRole('button', { name: 'Hide table' }))
    expect(store.doc.board.nodes.node.payload.displayMode).toBe('timeline')
    fireEvent.click(screen.getByRole('button', { name: 'Show table' }))
    expect(store.doc.board.nodes.node.payload.displayMode).toBe('both')
  })

  it('offers a combined live view when only multiple source timelines are selected', () => {
    const first: CanvasNode = { ...node, id: 'timeline-node-a', node_type: 'timeline', payload: { timelineId: 'timeline-a' } }
    const second: CanvasNode = { ...node, id: 'timeline-node-b', node_type: 'timeline', payload: { timelineId: 'timeline-b' } }
    const store = createCanvasStore({ ...board, nodes: { [first.id]: first, [second.id]: second }, order: [first.id, second.id] })
    const onCreateCombinedTimelineView = vi.fn()
    store.actions.setSelection([first.id, second.id])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onCreateCombinedTimelineView={onCreateCombinedTimelineView} />)

    fireEvent.click(screen.getByRole('button', { name: 'Create combined view' }))
    expect(onCreateCombinedTimelineView).toHaveBeenCalledWith([first, second])
  })

  it('identifies an anonymous visual group by membership and offers naming', () => {
    const group: CanvasNode = {
      ...node, id: 'group', node_type: 'container', width: 420, height: 260,
      label: { text: '', anchor: 'header', textAlign: 'left', verticalAlign: 'top' },
      payload: { visualGroup: true, visualGroupVersion: 1 }, lift: -1,
    }
    const first: CanvasNode = { ...node, id: 'first', parent_node_id: group.id }
    const second: CanvasNode = { ...node, id: 'second', parent_node_id: group.id }
    const store = createCanvasStore({ ...board, nodes: { group, first, second }, order: ['group', 'first', 'second'] })
    const onNameVisualGroup = vi.fn()
    store.actions.setSelection([group.id])
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onNameVisualGroup={onNameVisualGroup} />)

    expect(screen.queryByText('Visual group · 2 items')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'More node actions' }))
    expect(screen.getByRole('menuitem', { name: 'Ungroup' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('menuitem', { name: 'Name group' }))
    expect(onNameVisualGroup).toHaveBeenCalledWith(group)
  })
})

it.each(['dbmlDatabase', 'dbmlTableGroup', 'dbmlTable'] as const)('offers database ordering from a selected %s', (kind) => {
  const database: CanvasNode = { ...node, id: 'database', node_type: 'dbmlDatabase', style: {} }
  const selected: CanvasNode = kind === 'dbmlDatabase' ? database : { ...node, id: 'child', node_type: kind, parent_node_id: database.id, payload: { dbmlDatabaseId: database.id } }
  const store = createCanvasStore({ ...board, nodes: { database, [selected.id]: selected }, order: [database.id, ...(selected.id === database.id ? [] : [selected.id])] })
  store.actions.setSelection([selected.id])
  render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)
  fireEvent.click(screen.getByRole('button', { name: kind === 'dbmlTable' ? 'Layout ▾' : 'Order ▾' }))
  expect(screen.getByRole('menuitemradio', { name: 'DBML order' })).toHaveAttribute('aria-checked', 'true')
  fireEvent.click(screen.getByRole('menuitemradio', { name: 'Alphabetical' }))
  expect(store.doc.board.nodes.database.style.dbmlLayoutOrder).toBe('alphabetical')
  fireEvent.click(screen.getByRole('button', { name: kind === 'dbmlTable' ? 'Layout ▾' : 'Order ▾' }))
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.queryByRole('menu', { name: 'DBML order' })).not.toBeInTheDocument()
  act(() => { store.actions.autoLayoutDbml(database.id, 'dependency') })
  if (kind === 'dbmlTable') {
    fireEvent.click(screen.getByRole('button', { name: 'Layout ▾' }))
    expect(screen.queryByRole('menuitemradio', { name: 'Alphabetical' })).not.toBeInTheDocument()
    fireEvent.keyDown(document, { key: 'Escape' })
  } else expect(screen.queryByRole('button', { name: 'Order ▾' })).not.toBeInTheDocument()
  act(() => { store.actions.autoLayoutDbml(database.id, 'balanced') })
  fireEvent.click(screen.getByRole('button', { name: kind === 'dbmlTable' ? 'Layout ▾' : 'Order ▾' }))
  expect(screen.getByRole('menuitemradio', { name: 'Alphabetical' })).toHaveAttribute('aria-checked', 'true')
})


describe('BPMN tools menu', () => {
  afterEach(() => { setBpmnCanvasWarningsVisible(false); bpmnDraftStates.set({}) })
  const unnamedTask = () => {
    const process: CanvasNode = { ...node, id: 'process', node_type: 'bpmnContainer', width: 1000, height: 600 }
    const task: CanvasNode = { ...node, id: 'task', node_type: 'bpmnTask', x: 250, y: 120, parent_node_id: 'process', label: { text: '' }, payload: { bpmn_semantic_key: 'Task' } }
    const store = createCanvasStore({ ...board, nodes: { process, task }, order: ['process', 'task'] })
    store.actions.setSelection(['task'])
    return store
  }

  it('validates the whole process from any element', () => {
    const store = unnamedTask(), onValidate = vi.fn()
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onValidateBpmn={onValidate} />)
    fireEvent.click(screen.getByRole('button', { name: 'BPMN tools' }))
    expect(screen.queryByRole('menuitem', { name: /warnings/i })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('menuitem', { name: 'Validate' }))
    expect(onValidate).toHaveBeenCalledWith('process')
  })

  it('hides the warning dot until canvas warnings are turned on', () => {
    const store = unnamedTask()
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)
    const tools = screen.getByRole('button', { name: 'BPMN tools' })
    expect(tools.querySelector('.selection-toolbar__warning-indicator')).not.toBeInTheDocument()
    expect(tools).not.toHaveAttribute('aria-description')
    fireEvent.click(tools)
    const toggle = screen.getByRole('menuitemcheckbox', { name: 'Show warnings on canvas' })
    expect(toggle).toHaveAttribute('aria-checked', 'false')
    fireEvent.click(toggle)
    expect(bpmnCanvasWarningsVisible.get()).toBe(true)
    expect(tools.querySelector('.selection-toolbar__warning-indicator')).toBeInTheDocument()
    expect(tools).toHaveAttribute('aria-description', expect.stringMatching(/warnings for this element/))
    expect(store.doc.board.nodes.task.label.text).toBe('')
  })

  it('counts a saved draft finding on the warning dot when warnings are on', () => {
    setBpmnCanvasWarningsVisible(true)
    const process: CanvasNode = { ...node, id: 'process', node_type: 'bpmnContainer', width: 1000, height: 600, payload: { bpmn_participant_name: '' } }
    const store = createCanvasStore({ ...board, nodes: { process }, order: ['process'] }); store.actions.setSelection(['process'])
    rememberBpmnDraft({ storage_available: true, prepared: true, base_id: 'base', project_id: 'project', definition_id: 'definition',
      board_id: 'board', process_id: 'process', definition_revision: 1, board_revision: 0, graph_sha256: 'graph', requires_validation: true,
      pending_edit_count: 1, pending_node_ids: ['process'], pending_edge_ids: [], validation: { valid: false, findings: [{
        code: 'bpmn_primary_participant_name_required', severity: 'warning', message: 'Enter who this pool represents.', data: { node_ids: ['process'] },
      }] } })
    render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} />)
    const tools = screen.getByRole('button', { name: 'BPMN tools' })
    expect(tools.querySelector('.selection-toolbar__warning-indicator')).toBeInTheDocument()
  })
})


it('adds content directly inside a selected subprocess', () => {
  const process: CanvasNode={...node,id:'process',node_type:'bpmnContainer'}
  const sub: CanvasNode={...node,id:'sub',node_type:'bpmnSubProcess',parent_node_id:process.id,payload:{bpmn_process_container_id:process.id}}
  const store=createCanvasStore({...board,nodes:{process,sub},order:[process.id,sub.id]})
  const add=vi.fn();store.actions.setSelection([sub.id])
  render(<SelectionToolbar store={store} onDeleteTimelineTask={()=>undefined} onAddBpmnContent={add} />)
  fireEvent.click(screen.getByRole('button',{name:'Add content'}))
  expect(add).toHaveBeenCalledWith(sub.id)
})


it('keeps organisation-chart additions direct and layout under Tools', () => {
  const chart: CanvasNode = { ...node, id: 'chart', node_type: 'container', payload: { orgChart: true } }
  const store = createCanvasStore({ ...board, nodes: { chart }, order: ['chart'] })
  store.actions.setSelection(['chart'])
  const add = vi.fn()
  const layout = vi.fn()
  render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onAddOrgChartRole={add} onAutoLayoutOrgChart={layout} />)
  const addButton = screen.getByRole('button', { name: 'Add role' })
  expect(addButton).toHaveTextContent('')
  fireEvent.click(addButton)
  expect(add).toHaveBeenCalledWith('chart')
  expect(screen.queryByText('Auto layout chart')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Organisation chart tools' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Auto layout chart' }))
  expect(layout).toHaveBeenCalledWith('chart')
})

it('preserves the pool-specific deletion workflow under More', () => {
  const process: CanvasNode = { ...node, id: 'process', node_type: 'bpmnContainer' }
  const pool: CanvasNode = { ...node, id: 'pool', node_type: 'bpmnPool', parent_node_id: process.id }
  const store = createCanvasStore({ ...board, nodes: { process, pool }, order: ['process', 'pool'] })
  store.actions.setSelection(['pool'])
  const deletePool = vi.fn()
  render(<SelectionToolbar store={store} onDeleteTimelineTask={() => undefined} onDeleteBpmnPool={deletePool} />)
  fireEvent.click(screen.getByRole('button', { name: 'More node actions' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Delete pool' }))
  expect(deletePool).toHaveBeenCalledWith('pool')
  expect(store.doc.board.nodes.pool).toBeDefined()
})
