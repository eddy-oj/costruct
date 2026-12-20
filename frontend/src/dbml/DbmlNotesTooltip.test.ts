import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DbmlNotesTooltip } from './DbmlNotesTooltip'
import type { BoardDocument, CanvasEdge, CanvasNode } from '../types'

let host: HTMLDivElement
let tooltip: DbmlNotesTooltip
const target = { id: 'table', title: 'very_long_table_title_to_truncate', text: 'First line\nSecond line <b>literal</b>', x: 290, y: 190 }
beforeEach(() => {
  vi.useFakeTimers()
  host = document.createElement('div')
  document.body.appendChild(host)
  Object.defineProperties(host, { clientWidth: { value: 300 }, clientHeight: { value: 200 } })
  tooltip = new DbmlNotesTooltip(host)
  Object.defineProperties(tooltip.element, { offsetWidth: { value: 100 }, offsetHeight: { value: 80 } })
})
afterEach(() => { tooltip.destroy(); host.remove(); vi.useRealTimers() })

describe('DBML notes tooltip', () => {
  it('shows readable metadata labels directly below the table name', () => {
    tooltip.hover({ ...target, badges: [
      { label: 'Reference data', color: '#38bdf8', iconPath: 'M3 5h18' },
      { label: 'Public', color: '#22c55e', iconPath: 'M12 2a10 10 0 1 0 0 20' },
    ] })
    vi.advanceTimersByTime(100)
    const heading = tooltip.element.querySelector('.canvas-dbml-notes-tooltip__heading')
    const labels = tooltip.element.querySelector('.canvas-dbml-notes-tooltip__badges')
    expect(heading?.nextElementSibling).toBe(labels)
    expect(labels?.textContent).toBe('Reference dataPublic')
    expect(labels?.querySelectorAll('.canvas-dbml-notes-tooltip__icon')).toHaveLength(2)
    expect(labels?.querySelector('path')?.getAttribute('d')).toBe('M3 5h18')
    expect(tooltip.element.querySelector('.canvas-dbml-notes-tooltip__body')?.textContent).toBe(target.text)
  })
  it('shows complete plain text after 100ms and stays inside the viewport', () => {
    tooltip.hover(target)
    vi.advanceTimersByTime(99)
    expect(tooltip.element.hidden).toBe(true)
    vi.advanceTimersByTime(1)
    expect(tooltip.element.hidden).toBe(false)
    expect(tooltip.element.querySelector('.canvas-dbml-notes-tooltip__heading')?.tagName).toBe('STRONG')
    expect(tooltip.element.querySelector('.canvas-dbml-notes-tooltip__heading')?.textContent).toBe(target.title)
    expect(tooltip.element.querySelector('.canvas-dbml-notes-tooltip__body')?.textContent).toBe(target.text)
    expect(tooltip.element.querySelector('b')).toBeNull()
    expect(tooltip.element.style.left).toBe('194px')
    expect(tooltip.element.style.top).toBe('114px')
  })
  it('shows table and key endpoints immediately for a relationship edge', () => {
    const table = (id: string): CanvasNode => ({
      id, board_id: 'board', node_type: 'dbmlTable', x: 0, y: 0, width: 200, height: 100,
      style: {}, label: { text: `public.${id}` }, layer_index: 0, lift: 0, parent_node_id: 'database',
      locked: false, hidden: false, payload: { dbmlDatabaseId: 'database', dbmlQualifiedName: `public.${id}` }, sort_order: 0, revision: 0,
    })
    const orders = table('orders')
    const customers = table('customers')
    const board = { nodes: { orders, customers } } as unknown as BoardDocument
    const edge = {
      id: 'relationship', source_node_id: orders.id, target_node_id: customers.id, label: 'customer owner',
      style: { dbmlRelationship: true, dbmlDatabaseId: 'database', dbmlFromColumns: ['customer_id'], dbmlToColumns: ['id'] },
    } as unknown as CanvasEdge

    tooltip.showRelationship(board, edge, { x: 40, y: 80 })

    const relationship = host.querySelector<HTMLElement>('.canvas-dbml-relationship-tooltip')!
    expect(relationship.hidden).toBe(false)
    expect(relationship).toHaveTextContent('Foreign-key tablepublic.ordersKey · customer_id')
    expect(relationship).toHaveTextContent('Referenced tablepublic.customersKey · id')
    const database = { ...orders, id: 'database', node_type: 'dbmlDatabase', payload: { dbmlRelationshipsHidden: true } } as CanvasNode
    tooltip.focusRelationships(orders, database)
    expect(database.payload.dbmlRelationshipsHidden).toBe(true)
    expect(tooltip.hasRelationshipFocus(board, 'database')).toBe(true)
    expect(tooltip.hidesRelationship(board, edge, 'database')).toBe(false)
    tooltip.leaveRelationship()
    expect(relationship.hidden).toBe(true)
  })
  it('keeps table isolation local and hides unrelated edges even when the database is globally hidden', () => {
    const render = vi.fn()
    tooltip.destroy()
    tooltip = new DbmlNotesTooltip(host, render)
    const table = (id: string): CanvasNode => ({
      id, board_id: 'board', node_type: 'dbmlTable', x: 0, y: 0, width: 200, height: 100,
      style: {}, label: { text: id }, layer_index: 0, lift: 0, parent_node_id: 'database',
      locked: false, hidden: false, payload: { dbmlDatabaseId: 'database' }, sort_order: 0, revision: 0,
    })
    const selected = table('selected')
    const related = table('related')
    const unrelated = table('unrelated')
    const board = { nodes: { selected, related, unrelated } } as unknown as BoardDocument
    const edge = (id: string, source: string, target: string) => ({
      id, source_node_id: source, target_node_id: target,
      style: { dbmlRelationship: true, dbmlDatabaseId: 'database' },
    }) as unknown as CanvasEdge
    const database = { ...selected, id: 'database', node_type: 'dbmlDatabase', payload: { dbmlRelationshipsHidden: true } } as CanvasNode

    tooltip.focusRelationships(selected, database)

    expect(render).toHaveBeenCalledOnce()
    expect(database.payload.dbmlRelationshipsHidden).toBe(true)
    expect(tooltip.hasRelationshipFocus(board, 'database')).toBe(true)
    expect(tooltip.hidesRelationship(board, edge('related-edge', selected.id, related.id), 'database')).toBe(false)
    expect(tooltip.hidesRelationship(board, edge('unrelated-edge', related.id, unrelated.id), 'database')).toBe(true)
  })
  it('installs its styles in the canvas shadow root', () => {
    const shell = document.createElement('div')
    document.body.appendChild(shell)
    const shadow = shell.attachShadow({ mode: 'open' })
    const shadowHost = document.createElement('div')
    shadow.appendChild(shadowHost)
    const shadowTooltip = new DbmlNotesTooltip(shadowHost)
    const style = shadow.querySelector<HTMLStyleElement>('style[data-dbml-notes-tooltip-styles]')
    expect(style).not.toBeNull()
    shadowTooltip.destroy()
    shell.remove()
  })
  it('uses the latest pointer position during the delay without restarting it', () => {
    tooltip.hover({ ...target, x: 10, y: 10 })
    vi.advanceTimersByTime(80)
    tooltip.hover({ ...target, x: 20, y: 30 })
    vi.advanceTimersByTime(20)
    expect(tooltip.element.hidden).toBe(false)
    expect(tooltip.element.style.left).toBe('30px')
    expect(tooltip.element.style.top).toBe('44px')
  })
  it('does not reopen after invalidation or show in a disconnected canvas', () => {
    tooltip.hover(target)
    tooltip.clear()
    vi.advanceTimersByTime(100)
    expect(tooltip.element.hidden).toBe(true)
    tooltip.hover(target)
    host.remove()
    vi.advanceTimersByTime(100)
    expect(tooltip.element.hidden).toBe(true)
  })
  it('cancels a pending hover on exit and replaces content when the target changes', () => {
    tooltip.hover(target)
    tooltip.leave()
    vi.runAllTimers()
    expect(tooltip.element.hidden).toBe(true)
    tooltip.hover(target)
    vi.advanceTimersByTime(60)
    tooltip.hover({ ...target, id: 'group', title: 'Full group name', text: 'Group notes' })
    vi.advanceTimersByTime(99)
    expect(tooltip.element.hidden).toBe(true)
    vi.advanceTimersByTime(1)
    expect(tooltip.element.querySelector('.canvas-dbml-notes-tooltip__heading')?.textContent).toBe('Full group name')
    expect(tooltip.element.querySelector('.canvas-dbml-notes-tooltip__body')?.textContent).toBe('Group notes')
  })
  it('allows moving into the scrollable tooltip and dismisses after leaving it', () => {
    tooltip.hover(target)
    vi.advanceTimersByTime(100)
    tooltip.leave()
    vi.advanceTimersByTime(100)
    tooltip.element.dispatchEvent(new Event('pointerenter'))
    vi.advanceTimersByTime(500)
    expect(tooltip.element.hidden).toBe(false)
    tooltip.element.dispatchEvent(new Event('wheel', { bubbles: true }))
    expect(tooltip.element.hidden).toBe(false)
    tooltip.element.dispatchEvent(new Event('pointerleave'))
    vi.advanceTimersByTime(150)
    expect(tooltip.element.hidden).toBe(true)
  })
  it('clears on Escape, canvas manipulation, explicit invalidation, and destruction', () => {
    for (const dismiss of [
      () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })),
      () => host.dispatchEvent(new Event('pointerdown')),
      () => host.dispatchEvent(new Event('wheel')),
      () => tooltip.clear(),
    ]) {
      tooltip.hover(target)
      vi.advanceTimersByTime(100)
      dismiss()
      expect(tooltip.element.hidden).toBe(true)
    }
    tooltip.hover(target)
    tooltip.destroy()
    vi.runAllTimers()
    expect(host.querySelector('[role="tooltip"]')).toBeNull()
  })
})
