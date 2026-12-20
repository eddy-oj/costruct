import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { CanvasNode } from '../types'
import { ContentLinkDialog } from './ContentLinkDialog'

afterEach(cleanup)

const node: CanvasNode = {
  id: 'card', board_id: 'board', node_type: 'rect', x: 0, y: 0, width: 300, height: 220,
  style: {}, label: { text: 'Technical design' }, layer_index: 0, lift: 0, parent_node_id: null,
  locked: false, hidden: false, sort_order: 0, revision: 0,
  payload: { contentLinks: [{ id: 'l1', label: 'Runtime components', kind: 'board', boardId: 'b1' }] },
}
const boards = [{ id: 'b1', name: 'Runtime components' }] as never

describe('ContentLinkDialog', () => {
  it('saves the chosen link display and clears it for the default button', () => {
    const onSave = vi.fn()
    const { unmount } = render(<ContentLinkDialog node={node} boards={boards} onClose={vi.fn()} onSave={onSave} />)
    fireEvent.click(screen.getByRole('radio', { name: /List on card/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Save links' }))
    expect(onSave).toHaveBeenLastCalledWith(expect.objectContaining({ linkDisplay: 'list' }))
    unmount()

    render(<ContentLinkDialog node={{ ...node, payload: { ...node.payload, linkDisplay: 'list' } }} boards={boards} onClose={vi.fn()} onSave={onSave} />)
    expect(screen.getByRole('radio', { name: /List on card/ })).toBeChecked()
    fireEvent.click(screen.getByRole('radio', { name: /Button/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Save links' }))
    expect(onSave.mock.lastCall?.[0]).not.toHaveProperty('linkDisplay')
  })
})
