import { describe, expect, it } from 'vitest'
import { canvasLabelLayout } from './canvasLabelLayout'

describe('canvasLabelLayout', () => {
  it('keeps short labels unchanged', () => {
    expect(canvasLabelLayout('Approve invoice', 180, 60, 16)).toMatchObject({
      lines: ['Approve invoice'], text: 'Approve invoice', truncated: false,
    })
  })

  it('keeps a process-node label whole when it fits the available node width', () => {
    expect(canvasLabelLayout('3. Qualify a supplier for an agreed scope', 414, 31, 17)).toMatchObject({
      text: '3. Qualify a supplier for an agreed scope',
      truncated: false,
    })
  })

  it('marks an oversized single-line title as truncated', () => {
    const layout = canvasLabelLayout(
      'Life sciences Procure-to-Pay | End-to-end test scenario',
      1764,
      102,
      85,
      { maxLines: 1 },
    )
    expect(layout.text).toMatch(/…$/)
    expect(layout.truncated).toBe(true)
  })

  it('limits labels by height and adds an ellipsis to the final line', () => {
    const layout = canvasLabelLayout(
      'Register and approve a supplier for an agreed purchasing scope',
      150,
      40,
      16,
    )
    expect(layout.lines).toHaveLength(2)
    expect(layout.lines.at(-1)).toMatch(/…$/)
    expect(layout.truncated).toBe(true)
  })

  it('never exceeds three lines even when the node is tall', () => {
    const layout = canvasLabelLayout('One two three four five six seven eight nine ten eleven twelve', 72, 400, 14)
    expect(layout.lines).toHaveLength(3)
    expect(layout.truncated).toBe(true)
  })
})
