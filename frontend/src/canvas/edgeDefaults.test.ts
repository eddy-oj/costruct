import { describe, expect, it } from 'vitest'
import { DEFAULT_CANVAS_EDGE_ROUTING } from './edgeDefaults'

describe('canvas edge defaults', () => {
  it('uses elbow routing', () => {
    expect(DEFAULT_CANVAS_EDGE_ROUTING).toBe('smoothstep')
  })
})
