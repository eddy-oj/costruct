import { createElement, lazy, useState, type ComponentType } from 'react'

export type PreloadableComponent<P extends object> = ComponentType<P> & { preload: () => Promise<ComponentType<P>> }

/**
 * React.lazy suspends on first render even when its module is already loaded,
 * which flashes the Suspense fallback over pre-rendered markup. Once preload()
 * has resolved, this renders the loaded component directly instead.
 */
export function lazyWithPreload<P extends object>(load: () => Promise<ComponentType<P>>): PreloadableComponent<P> {
  let loaded: ComponentType<P> | undefined
  let pending: Promise<ComponentType<P>> | undefined
  const preload = () => {
    pending ??= load().then((component) => {
      loaded = component
      return component
    }, (error: unknown) => {
      // Let a later render or preload retry after a dropped connection.
      pending = undefined
      throw error
    })
    return pending
  }
  const Lazy = lazy(async () => ({ default: await preload() }))
  function Preloadable(props: P) {
    // Choose once per mount: switching from the lazy wrapper to the loaded
    // component on a later render would remount it and drop its state.
    const [Component] = useState(() => (loaded ?? Lazy) as ComponentType<P>)
    return createElement(Component, props)
  }
  return Object.assign(Preloadable, { preload })
}
