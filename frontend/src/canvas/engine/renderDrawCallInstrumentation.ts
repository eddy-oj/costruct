export interface RendererDrawCallInstrumentation {
  backend: string
  supported: boolean
  restore: () => void
}

interface DrawTarget {
  draw: (...args: unknown[]) => unknown
}

const drawTarget = (value: unknown): DrawTarget | null => {
  if (!value || typeof value !== 'object') return null
  const candidate = value as Partial<DrawTarget>
  return typeof candidate.draw === 'function' ? candidate as DrawTarget : null
}

export function instrumentRendererDrawCalls(renderer: unknown, onDraw: () => void): RendererDrawCallInstrumentation {
  if (!renderer || typeof renderer !== 'object') return { backend: 'unknown', supported: false, restore: () => undefined }
  const candidate = renderer as { name?: unknown; geometry?: unknown; encoder?: unknown }
  const backend = typeof candidate.name === 'string' ? candidate.name : 'unknown'
  const target = backend === 'webgl'
    ? drawTarget(candidate.geometry)
    : backend === 'webgpu'
      ? drawTarget(candidate.encoder)
      : null
  if (!target) return { backend, supported: false, restore: () => undefined }

  const original = target.draw
  const instrumented = function (this: unknown, ...args: unknown[]) {
    onDraw()
    return Reflect.apply(original, this, args)
  }
  target.draw = instrumented
  return {
    backend,
    supported: true,
    restore: () => {
      if (target.draw === instrumented) target.draw = original
    },
  }
}
