import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { TimelineDateInput } from './TimelineDateInput'

afterEach(() => {
  cleanup()
  Reflect.deleteProperty(HTMLInputElement.prototype, 'showPicker')
})

describe('TimelineDateInput', () => {
  it('opens a calendar when the readable date field is clicked', () => {
    const showPicker = vi.fn()
    Object.defineProperty(HTMLInputElement.prototype, 'showPicker', { configurable: true, value: showPicker })
    render(<TimelineDateInput label="Start for Example" value="2026-08-20" onCommit={vi.fn()} />)

    fireEvent.click(screen.getByLabelText('Start for Example'))

    expect(showPicker).toHaveBeenCalledOnce()
  })

  it('commits dates selected from the calendar', () => {
    const onCommit = vi.fn()
    const { container } = render(<TimelineDateInput label="Finish for Example" value="2026-08-20" onCommit={onCommit} />)
    const picker = container.querySelector('input[type="date"]')!

    fireEvent.change(picker, { target: { value: '2026-09-03' } })

    expect(onCommit).toHaveBeenCalledWith('2026-09-03')
    expect(screen.getByLabelText('Finish for Example')).toHaveValue('03-Sep-26')
  })

  it('still accepts manually typed dates', () => {
    const onCommit = vi.fn()
    render(<TimelineDateInput label="Start for Example" value="2026-08-20" onCommit={onCommit} />)
    const input = screen.getByLabelText('Start for Example')

    fireEvent.change(input, { target: { value: '22-Aug-26' } })
    fireEvent.blur(input)

    expect(onCommit).toHaveBeenCalledWith('2026-08-22')
  })
})
