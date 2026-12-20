import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { EditItemDialog } from './EditItemDialog'
import { changedItemFields, instanceItemPatch, nodeItemAppearance, projectItemAppearance } from './itemAppearance'
import { createModelObjectReferenceNode } from '../modelObjectReference'
import { DEFAULT_APP_THEME } from '../theme/costructTheme'
import { createCanvasStore } from './engine/store'
import { rebaseBoardChanges } from '../boardSync'
import type { BoardDocument, ModelObject } from '../types'

const item: ModelObject = { id: 'item', project_id: 'project', folder_id: null, object_type: 'item', name: 'Customer', metadata_values: { glyph: '◆', node_fill_color: '#101c2d' }, created_at: '', updated_at: '' }
const makeNode = () => {
  const node = createModelObjectReferenceNode(item, { id: 'node', boardId: 'board', point: { x: 100, y: 100 }, layerIndex: 0, sortOrder: 0 })
  node.style = { ...node.style, fill: '#112233', stroke: '#445566', textColor: '#abcdef', textColorExplicit: true, fillOpacity: .3, strokeOpacity: .4, textOpacity: .5, cornerRadius: 25 }
  node.label = { ...node.label, fontFamily: 'Georgia', fontSize: 29, textAlign: 'right', verticalAlign: 'bottom' }
  return node
}
afterEach(cleanup)

describe('scoped item editing', () => {
  it('opens icon choices and still accepts a custom text icon', async () => {
    const save = vi.fn()
    render(<EditItemDialog item={item} theme={DEFAULT_APP_THEME.canvas} onClose={vi.fn()} onSave={save} />)
    const icon = screen.getByRole('combobox', { name: 'Icon' })

    expect(screen.queryByRole('listbox', { name: 'Icon choices' })).not.toBeInTheDocument()
    fireEvent.click(icon)
    expect(screen.getByRole('listbox', { name: 'Icon choices' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('option', { name: 'Use ★ icon' }))
    expect(icon).toHaveValue('★')
    expect(screen.queryByRole('listbox', { name: 'Icon choices' })).not.toBeInTheDocument()

    fireEvent.click(icon)
    fireEvent.change(icon, { target: { value: 'DATA' } })
    expect(icon).toHaveValue('DATA')
    fireEvent.click(screen.getByLabelText(/Preserve custom styling/))
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith({ scope: 'project', patch: { icon: 'DATA', appearance_propagation: 'preserve_custom' } }))
  })

  it('loads live appearance, retains separate drafts and submits only the changed instance label', async () => {
    const save = vi.fn()
    render(<EditItemDialog item={item} node={makeNode()} theme={DEFAULT_APP_THEME.canvas} onClose={vi.fn()} onSave={save} />)
    expect(screen.getByRole('tab', { name: 'This canvas instance' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByLabelText('Canvas label (this placement)')).toHaveValue('')
    expect(screen.getByText('Georgia · 29 px')).toBeInTheDocument()
    expect(screen.getByLabelText('Custom corner radius in pixels')).toHaveValue(25)
    fireEvent.click(screen.getByRole('button', { name: 'Fill color' }))
    expect(screen.getByLabelText('Fill hex color')).toHaveValue('#112233')
    expect(screen.getByLabelText('Selected node fill opacity')).toHaveValue('30')
    fireEvent.change(screen.getByLabelText('Canvas label (this placement)'), { target: { value: 'DATA\nCustomer details' } })
    fireEvent.click(screen.getByRole('tab', { name: 'Project-wide' }))
    fireEvent.change(screen.getByLabelText('Item name'), { target: { value: 'Renamed' } })
    fireEvent.click(screen.getByRole('tab', { name: /This canvas instance/ }))
    expect(screen.getByLabelText('Canvas label (this placement)')).toHaveValue('DATA\nCustomer details')
    expect(screen.getByText(/other tab has unsaved edits/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith({ scope: 'instance', patch: {}, canvasLabel: 'DATA\nCustomer details' }))
  })

  it('requires an explicit propagation choice for appearance but not a name-only edit', async () => {
    const save = vi.fn()
    render(<EditItemDialog item={item} theme={DEFAULT_APP_THEME.canvas} onClose={vi.fn()} onSave={save} />)
    expect(screen.getByRole('tab', { name: 'This canvas instance' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Item name'), { target: { value: 'Renamed' } })
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled()
    fireEvent.click(screen.getByRole('button', { name: 'Text color' }))
    fireEvent.change(screen.getByLabelText('Selected node font'), { target: { value: 'Georgia' } })
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled()
    fireEvent.click(screen.getByLabelText(/Preserve custom styling/))
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith({ scope: 'project', patch: { name: 'Renamed', font_family: 'Georgia', appearance_propagation: 'preserve_custom' } }))
  })

  it('retains the draft and allows retry after failure; cancellation never saves', async () => {
    const close = vi.fn()
    const save = vi.fn().mockRejectedValue(new Error('Name already exists'))
    render(<EditItemDialog item={item} theme={DEFAULT_APP_THEME.canvas} onClose={close} onSave={save} />)
    fireEvent.change(screen.getByLabelText('Item name'), { target: { value: 'Duplicate' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Name already exists')
    expect(screen.getByLabelText('Item name')).toHaveValue('Duplicate')
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(close).toHaveBeenCalledOnce()
    expect(save).toHaveBeenCalledOnce()
  })

  it('previews a shape’s implicit radius without submitting an untouched radius', async () => {
    const save = vi.fn()
    render(<EditItemDialog item={item} theme={DEFAULT_APP_THEME.canvas} onClose={vi.fn()} onSave={save} />)
    fireEvent.change(screen.getByLabelText('Node shape'), { target: { value: 'rectangle' } })
    expect(screen.getByLabelText('Custom corner radius in pixels')).toHaveValue(0)
    fireEvent.click(screen.getByLabelText(/Update every placement/))
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith({ scope: 'project', patch: { node_shape: 'rectangle', appearance_propagation: 'all' } }))
  })

  it('keeps Enter inside a color control from submitting the modal', () => {
    const save = vi.fn()
    render(<EditItemDialog item={item} node={makeNode()} theme={DEFAULT_APP_THEME.canvas} onClose={vi.fn()} onSave={save} />)
    fireEvent.click(screen.getByRole('button', { name: 'Text color' }))
    expect(fireEvent.keyDown(screen.getByLabelText('Selected node text size in pixels'), { key: 'Enter' })).toBe(false)
    expect(fireEvent.keyDown(screen.getByLabelText('Text hex color'), { key: 'Enter' })).toBe(false)
    expect(save).not.toHaveBeenCalled()
  })

  it('preserves automatic color and merges label edits into the live node, with one undo step', () => {
    const node = makeNode()
    delete node.style.textColorExplicit
    node.style.textColor = '#e2e8f0'
    const initial = nodeItemAppearance(item, node, DEFAULT_APP_THEME.canvas)
    expect(changedItemFields(initial, initial)).toEqual({})
    const board: BoardDocument = { id: 'board', name: 'Board', revision: 0, camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 }, layers: [], nodes: { node }, edges: {}, order: ['node'] }
    const store = createCanvasStore(board)
    const before = structuredClone(store.doc.board.nodes.node)
    const start = performance.now()
    store.actions.updateNode('node', instanceItemPatch(store.doc.board.nodes.node, { font_size: 31 }, '   ', item.name))
    expect(performance.now() - start).toBeLessThan(100)
    expect(store.doc.board.nodes.node.label).toMatchObject({ text: item.name, fontSize: 31 })
    expect(store.doc.board.nodes.node.style).toEqual(before.style)
    store.actions.undo()
    expect(store.doc.board.nodes.node.label).toEqual(before.label)
    store.actions.redo()
    expect(store.doc.board.nodes.node.label.fontSize).toBe(31)
    expect(instanceItemPatch(node, {}, undefined, item.name)).toEqual({})
  })

  it('records a projected definition caption explicitly and can return to the canonical title', () => {
    const node = makeNode()
    node.payload = { ...node.payload, definitionIdentityId: 'definition-1', definitionLocalCaption: null }

    expect(instanceItemPatch(node, {}, 'Approval lead', 'Invoice Approver').payload).toMatchObject({
      definitionLocalCaption: 'Approval lead',
    })
    expect(instanceItemPatch(node, {}, '  ', 'Invoice Approver')).toMatchObject({
      label: { text: 'Invoice Approver' },
      payload: { definitionLocalCaption: null },
    })
  })

  it('uses new library defaults for new placements and rebases only fields changed locally', () => {
    const configured = { ...item, metadata_values: { ...item.metadata_values, node_font_family: 'Arial', node_font_size: 32, node_text_opacity: .4, node_corner_radius: 'pill', node_text_align: 'left', node_text_color_explicit: true } }
    expect(projectItemAppearance(configured)).toMatchObject({ font_family: 'Arial', font_size: 32, text_opacity: .4, corner_radius: 'pill', text_align: 'left' })
    const captured = { id: 'board', nodes: { node: makeNode() }, edges: {}, order: ['node'] } as unknown as BoardDocument
    const authoritative = structuredClone(captured)
    authoritative.nodes.node.style.fill = '#ff0000'
    authoritative.nodes.node.label.fontSize = 40
    const current = structuredClone(captured)
    current.nodes.node.style.stroke = '#00ff00'
    current.nodes.node.label.text = 'While saving'
    const rebased = rebaseBoardChanges(authoritative, captured, current)
    expect(rebased.nodes.node.style).toMatchObject({ fill: '#ff0000', stroke: '#00ff00' })
    expect(rebased.nodes.node.label).toMatchObject({ fontSize: 40, text: 'While saving' })
  })
})
