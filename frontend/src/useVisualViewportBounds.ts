import { useEffect, useState } from 'react'

export interface VisualViewportBounds {
  width: number
  height: number
  offsetLeft: number
  offsetTop: number
}

type VisualViewportLike = Pick<VisualViewport, 'width' | 'height' | 'offsetLeft' | 'offsetTop'>

export const resolveVisualViewportBounds = (
  viewport: VisualViewportLike | null,
  fallback: { width: number; height: number },
): VisualViewportBounds => viewport ? {
  width: viewport.width,
  height: viewport.height,
  offsetLeft: viewport.offsetLeft,
  offsetTop: viewport.offsetTop,
} : {
  width: fallback.width,
  height: fallback.height,
  offsetLeft: 0,
  offsetTop: 0,
}

const readVisualViewportBounds = () => resolveVisualViewportBounds(window.visualViewport, {
  width: document.documentElement.clientWidth || window.innerWidth,
  height: document.documentElement.clientHeight || window.innerHeight,
})

const sameBounds = (left: VisualViewportBounds, right: VisualViewportBounds) => (
  left.width === right.width
  && left.height === right.height
  && left.offsetLeft === right.offsetLeft
  && left.offsetTop === right.offsetTop
)

export const useVisualViewportBounds = () => {
  const [bounds, setBounds] = useState(readVisualViewportBounds)

  useEffect(() => {
    const update = () => {
      const next = readVisualViewportBounds()
      setBounds((current) => sameBounds(current, next) ? current : next)
    }
    const viewport = window.visualViewport
    window.addEventListener('resize', update)
    viewport?.addEventListener('resize', update)
    viewport?.addEventListener('scroll', update)
    update()
    return () => {
      window.removeEventListener('resize', update)
      viewport?.removeEventListener('resize', update)
      viewport?.removeEventListener('scroll', update)
    }
  }, [])

  return bounds
}
