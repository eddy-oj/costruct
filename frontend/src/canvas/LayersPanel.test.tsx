import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DialogProvider } from '../dialogs/DialogProvider'
import type { BoardDocument, CanvasNode } from '../types'
import { createCanvasStore } from './engine/store'
import { LayersPanel } from './LayersPanel'

const placedNode: CanvasNode = {
  id: 'node', board_id: 'board', node_type: 'rect', x: 0, y: 0, width: 120, height: 70,
  style: {}, label: { text: 'Node' }, layer_index: 0, lift: 0, parent_node_id: null,
  locked: false, hidden: false, payload: {}, sort_order: 0, revision: 0,
}

const board: BoardDocument = {
  id: 'board', name: 'Board', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [{ id: 'ground', name: 'Ground' }, { id: 'top', name: 'Delivery' }],
  nodes: { node: placedNode }, edges: {}, order: ['node'],
}

afterEach(cleanup)

describe('LayersPanel', () => {
  it('sets the shared default independently from the active layer', () => {
    const store = createCanvasStore(board)
    render(<DialogProvider><LayersPanel store={store} open pinned={false} onOpenChange={() => undefined} onPinnedChange={() => undefined} /></DialogProvider>)

    expect(screen.getByRole('button', { name: 'Ground is the default layer' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Set Delivery as default layer' }))

    expect(store.$activeLayer.get()).toBe(0)
    expect(store.doc.board.layers.map((layer) => Boolean(layer.isDefault))).toEqual([false, true])
    expect(screen.getByRole('button', { name: 'Delivery is the default layer' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('lists high-to-low layers and supports activation, visibility, assignment, and adding', () => {
    const store = createCanvasStore(board)
    store.actions.setSelection(['node'])
    const onOpenChange = vi.fn()
    render(<DialogProvider><LayersPanel store={store} open pinned={false} onOpenChange={onOpenChange} onPinnedChange={() => undefined} /></DialogProvider>)

    const names = screen.getAllByText(/^(Delivery|Ground)$/).map((item) => item.textContent)
    expect(names).toEqual(['Delivery', 'Ground'])

    fireEvent.click(screen.getByRole('button', { name: 'Move selection to Delivery' }))
    expect(store.doc.board.nodes.node.layer_index).toBe(1)
    expect(store.$activeLayer.get()).toBe(1)

    fireEvent.click(screen.getByRole('button', { name: 'Hide Delivery' }))
    expect(store.doc.board.layers[1].hidden).toBe(true)
    expect(store.$activeLayer.get()).toBe(0)

    fireEvent.click(screen.getByRole('button', { name: 'Add layer' }))
    expect(store.doc.board.layers.at(-1)?.name).toBe('Layer 2')
    expect(store.$activeLayer.get()).toBe(2)
  })

  it('persists view dials and exposes pin and close controls', () => {
    const store = createCanvasStore(board)
    const onOpenChange = vi.fn()
    const onPinnedChange = vi.fn()
    render(<DialogProvider><LayersPanel store={store} open pinned={false} onOpenChange={onOpenChange} onPinnedChange={onPinnedChange} /></DialogProvider>)

    fireEvent.change(screen.getByRole('slider', { name: 'Layer spread' }), { target: { value: '140' } })
    fireEvent.change(screen.getByRole('slider', { name: 'Distant layer fade' }), { target: { value: '0.3' } })
    expect(store.$floorSpacing.get()).toBe(140)
    expect(store.$layerFade.get()).toBe(0.3)

    fireEvent.click(screen.getByRole('button', { name: 'Pin layers panel' }))
    fireEvent.click(screen.getByRole('button', { name: 'Close layers panel' }))
    expect(onPinnedChange).toHaveBeenCalledWith(true)
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('drag-reorders layers and keeps canvas items assigned to the same named layer', () => {
    const store = createCanvasStore(board)
    render(<DialogProvider><LayersPanel store={store} open pinned={false} onOpenChange={() => undefined} onPinnedChange={() => undefined} /></DialogProvider>)
    const transfer = {
      effectAllowed: 'none',
      dropEffect: 'none',
      setData: vi.fn(),
      getData: vi.fn(() => '1'),
    }

    fireEvent.dragStart(screen.getByRole('button', { name: 'Reorder Delivery' }), { dataTransfer: transfer })
    const deliveryRow = screen.getByText('Delivery').closest('.layers-panel__item')
    const groundRow = screen.getByText('Ground').closest('.layers-panel__item')
    expect(deliveryRow).not.toBeNull()
    expect(groundRow).not.toBeNull()
    fireEvent.dragOver(groundRow!, { dataTransfer: transfer })
    expect(deliveryRow).toHaveStyle({ transform: 'translateY(calc(100% + 6px))' })
    expect(groundRow).toHaveStyle({ transform: 'translateY(calc(-100% - 6px))' })
    fireEvent.drop(groundRow!, { dataTransfer: transfer })

    expect(store.doc.board.layers.map((layer) => layer.name)).toEqual(['Delivery', 'Ground'])
    expect(store.doc.board.nodes.node.layer_index).toBe(1)
  })

  it('lists unnamed visual groups separately from Model Explorer concepts', () => {
    const group: CanvasNode = {
      ...placedNode, id: 'group', node_type: 'container', width: 360, height: 220, lift: -1,
      label: { text: '', anchor: 'header', textAlign: 'left', verticalAlign: 'top' },
      payload: { visualGroup: true, visualGroupVersion: 1 },
    }
    const child: CanvasNode = { ...placedNode, id: 'child', parent_node_id: group.id }
    const store = createCanvasStore({ ...board, nodes: { group, child }, order: ['group', 'child'] })
    render(<DialogProvider><LayersPanel store={store} open pinned={false} onOpenChange={() => undefined} onPinnedChange={() => undefined} /></DialogProvider>)

    expect(screen.getByRole('region', { name: 'Visual groups' })).toHaveTextContent('Canvas only')
    const entry = screen.getByRole('button', { name: /Unnamed visual group/i })
    expect(entry).toHaveTextContent('1 item · Layer 0')
    fireEvent.click(entry)
    expect(store.$selection.get().nodes).toEqual(new Set([group.id]))
  })
})
