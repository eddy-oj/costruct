import { expect, it, vi } from 'vitest'
import { drainCanvasFlush } from './canvasFlushDrain'

it('finishes replay, restoration and formatting before the next explicit edit continues', async () => {
  const steps = ['recover-delete:old-request', 'restore-node', 'save-font']
  const completed: string[] = []
  await drainCanvasFlush({ current: () => true, remaining: () => steps[0] || null,
    flush: async () => { completed.push(steps.shift()!) }, failed: () => false, stalled: vi.fn() })
  completed.push('rename')
  expect(completed).toEqual(['recover-delete:old-request', 'restore-node', 'save-font', 'rename'])
})
it('stops at a failed phase without repeatedly retrying the unsaved intent', async () => {
  const flush = vi.fn(async () => {}), stalled = vi.fn()
  await drainCanvasFlush({ current: () => true, remaining: () => 'restore-node', flush, failed: () => true, stalled })
  expect(flush).toHaveBeenCalledOnce(); expect(stalled).not.toHaveBeenCalled()
})
it('reports unchanged intent rather than spinning after an unsuccessful normalization', async () => {
  const flush = vi.fn(async () => {}), stalled = vi.fn()
  await drainCanvasFlush({ current: () => true, remaining: () => 'same-unsaved-intent', flush, failed: () => false, stalled })
  expect(flush).toHaveBeenCalledOnce(); expect(stalled).toHaveBeenCalledOnce()
})
it('allows the same visible edit after its older ambiguous request has been resolved', async () => {
  let request = 'old-request', dirty = true
  const flush = vi.fn(async () => { if (request) request = ''; else dirty = false })
  await drainCanvasFlush({ current: () => true, remaining: () => dirty ? `restore:${request}` : null, flush, failed: () => false, stalled: () => { throw new Error('Should progress') } })
  expect(flush).toHaveBeenCalledTimes(2)
})
it('stops when the account or board closes while a phase is in flight', async () => {
  let current = true
  const flush = vi.fn(async () => { current = false })
  await drainCanvasFlush({ current: () => current, remaining: () => 'pending', flush, failed: () => false, stalled: vi.fn() })
  expect(flush).toHaveBeenCalledOnce()
})
