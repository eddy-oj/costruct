import { lazy, Suspense, useEffect, useRef, useState } from 'react'

const PublicProductDemo = lazy(() => import('./PublicProductDemo'))

interface Props {
  onStartProject: () => void
}

export function DeferredPublicProductDemo({ onStartProject }: Props) {
  const boundaryRef = useRef<HTMLDivElement | null>(null)
  const [shouldLoad, setShouldLoad] = useState(false)

  useEffect(() => {
    if (shouldLoad) return
    if (!('IntersectionObserver' in window)) {
      setShouldLoad(true)
      return
    }
    const observer = new IntersectionObserver((entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return
      setShouldLoad(true)
      observer.disconnect()
    }, { rootMargin: '300px 0px' })
    if (boundaryRef.current) observer.observe(boundaryRef.current)
    return () => observer.disconnect()
  }, [shouldLoad])

  return <div
    id="demo"
    ref={boundaryRef}
    style={{ minHeight: shouldLoad ? undefined : '72vh', background: '#0c0b0a', scrollMarginTop: '72px' }}
  >
    {shouldLoad && <Suspense fallback={<DemoLoadingState />}><PublicProductDemo onStartProject={onStartProject} /></Suspense>}
  </div>
}

function DemoLoadingState() {
  return <section aria-label="Loading guided product demo" style={{ minHeight: '72vh', display: 'grid', placeItems: 'center', color: '#9c917e', background: '#0c0b0a', fontFamily: 'Archivo, sans-serif', letterSpacing: '.18em', textTransform: 'uppercase' }}>
    <span role="status">Preparing guided demo…</span>
  </section>
}
