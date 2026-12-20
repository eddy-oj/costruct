import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { DeferredPublicProductDemo } from './DeferredPublicProductDemo'

vi.mock('./PublicProductDemo', () => ({
  default: ({ onStartProject }: { onStartProject: () => void }) => <section><h2>From a prompt to an operating model.</h2><button onClick={onStartProject}>Start project</button></section>,
}))

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('loads the demo only as its reserved section approaches the viewport', async () => {
  let callback: IntersectionObserverCallback = () => undefined
  const observe = vi.fn()
  const disconnect = vi.fn()
  const constructor = vi.fn((nextCallback: IntersectionObserverCallback, options?: IntersectionObserverInit) => {
    callback = nextCallback
    expect(options).toEqual({ rootMargin: '300px 0px' })
    return { observe, disconnect, unobserve: vi.fn(), takeRecords: vi.fn(), root: null, rootMargin: '300px 0px', thresholds: [0] }
  })
  vi.stubGlobal('IntersectionObserver', constructor)
  const onStartProject = vi.fn()
  const { container } = render(<DeferredPublicProductDemo onStartProject={onStartProject} />)

  expect(container.querySelector('#demo')).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: /From a prompt/ })).not.toBeInTheDocument()
  expect(observe).toHaveBeenCalledOnce()

  act(() => callback([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver))
  expect(await screen.findByRole('heading', { name: /From a prompt/ })).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Start project' }))
  expect(onStartProject).toHaveBeenCalledOnce()
  expect(disconnect).toHaveBeenCalled()
})
