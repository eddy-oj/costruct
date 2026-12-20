import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { DEFAULT_REWORK_INPUTS, formatGbp, ReworkRiskCalculator, reworkModel } from './ReworkRiskCalculator'

afterEach(cleanup)

it('models requirements waste (5.1% of change spend) plus token and human rework on agent redos', () => {
  const m = reworkModel(DEFAULT_REWORK_INPUTS)
  expect(m.people).toBe(2_000)
  expect(m.requirements).toBeCloseTo(2_000 * 6_000 * 0.051)
  expect(m.redos).toBeCloseTo(2_000 * 0.2 * 10 * 48 * 0.15)
  expect(m.tokens).toBeCloseTo(m.redos * 3)
  expect(m.agentRework).toBeCloseTo(m.redos * 0.25 * 75)
  expect(m.withCostruct).toBeCloseTo(m.without * 0.4)
  expect(m.tokens / m.without).toBeLessThan(0.1)
  expect(formatGbp(m.without)).toBe('£1.2m')
  expect(formatGbp(m.withCostruct)).toBe('£495k')
})

it('updates the estimate when the organisation changes and can reset', () => {
  render(<ReworkRiskCalculator />)
  const tiles = screen.getByText('Waste / year · no spec').closest('dl') as HTMLElement
  expect(within(tiles).getByText('£1.2m')).toBeInTheDocument()

  fireEvent.change(screen.getByLabelText(/Organisation size/), { target: { value: '6' } })
  expect(screen.getByLabelText(/Organisation size/)).toHaveAttribute('aria-valuetext', '10,000')
  expect(within(tiles).getByText('£6.2m')).toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'Reset to typical' }))
  expect(within(tiles).getByText('£1.2m')).toBeInTheDocument()
})

it('offers the chart as a table', () => {
  render(<ReworkRiskCalculator />)
  expect(screen.getByRole('img', { name: /Over 12 months, waste without a spec reaches £1.2m/ })).toBeInTheDocument()
  fireEvent.click(screen.getByText('View as table'))
  expect(screen.getByRole('columnheader', { name: 'With co:struct' })).toBeInTheDocument()
})
