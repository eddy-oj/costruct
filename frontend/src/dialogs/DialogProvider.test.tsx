import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DialogProvider, useDialogs } from './DialogProvider'

function Harness() {
  const dialogs = useDialogs()
  const [value, setValue] = useState('')
  return <><button onClick={async () => setValue(await dialogs.prompt({ title: 'Create board', label: 'Board name', confirmLabel: 'Create' }) || 'cancelled')}>Open prompt</button><output>{value}</output></>
}

function ChoiceHarness() {
  const dialogs = useDialogs()
  const [value, setValue] = useState('')
  return <><button onClick={async () => setValue(await dialogs.choose({
    title: 'Move dependent activities?', cancelLabel: 'Cancel move',
    choices: [
      { value: 'leave', label: 'Leave as they are' },
      { value: 'move', label: 'Move all dependents', tone: 'primary' },
    ],
  }) || 'cancelled')}>Open choice</button><output>{value}</output></>
}

function ExplainedChoiceHarness() {
  const dialogs = useDialogs()
  const [value, setValue] = useState('')
  return <><button onClick={async () => setValue(await dialogs.choose({
    title: 'Dropped item', cancelLabel: 'Cancel',
    choices: [
      { value: 'child', label: 'Make child', description: 'Creates hierarchy.', tone: 'primary' },
      { value: 'attach', label: 'Attach to parent', description: 'Moves with its parent.' },
    ],
  }) || 'cancelled')}>Open explained choice</button><output>{value}</output></>
}

function DetailsHarness() {
  const dialogs = useDialogs()
  return <button onClick={() => void dialogs.choose({
    title: 'Delete “Development”?',
    message: 'This folder holds 3 items.',
    details: [{ heading: 'Items', lines: ['2 tasks', '1 BPMN process'] }],
    choices: [{ value: 'recursive', label: 'Delete folder and everything listed', tone: 'danger' }],
  })}>Open details</button>
}

function AutocompleteHarness() {
  const dialogs = useDialogs()
  const [value, setValue] = useState('')
  const options = Array.from({ length: 1000 }, (_, index) => ({ value: `item-${index}`, label: `Item ${String(index).padStart(4, '0')}` }))
  return <><button onClick={async () => {
    const result = await dialogs.form({ title: 'Change item', confirmLabel: 'Change item', fields: [{ name: 'item', label: 'Replacement item', type: 'autocomplete', required: true, placeholder: 'Search items by name…', options }] })
    setValue(result?.item || 'cancelled')
  }}>Open autocomplete</button><output>{value}</output></>
}

describe('DialogProvider', () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals() })

  it('focuses a non-input action instead of opening the mobile keyboard', async () => {
    vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: true })))
    render(<DialogProvider><Harness /></DialogProvider>)

    fireEvent.click(screen.getByRole('button', { name: 'Open prompt' }))

    expect(await screen.findByRole('button', { name: 'Cancel' })).toHaveFocus()
    expect(screen.getByLabelText('Board name')).not.toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  })

  it('collects form values without invoking a browser prompt', async () => {
    render(<DialogProvider><Harness /></DialogProvider>)
    fireEvent.click(screen.getByRole('button', { name: 'Open prompt' }))
    expect(await screen.findByRole('dialog', { name: 'Create board' })).toBeVisible()
    fireEvent.change(screen.getByLabelText('Board name'), { target: { value: 'Delivery board' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create' }))
    expect(await screen.findByText('Delivery board')).toBeVisible()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('returns one of three explicit outcomes from a choice dialog', async () => {
    render(<DialogProvider><ChoiceHarness /></DialogProvider>)
    fireEvent.click(screen.getByRole('button', { name: 'Open choice' }))
    expect(await screen.findByRole('dialog', { name: 'Move dependent activities?' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Cancel move' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Leave as they are' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Move all dependents' }))
    expect(await screen.findByText('move')).toBeVisible()
  })

  it('provides isolated, accessible information controls for explained choices', async () => {
    render(<DialogProvider><ExplainedChoiceHarness /></DialogProvider>)
    fireEvent.click(screen.getByRole('button', { name: 'Open explained choice' }))

    const info = await screen.findByRole('button', { name: 'About Make child' })
    expect(info).toHaveAttribute('aria-describedby')
    expect(screen.getByRole('tooltip', { name: 'Creates hierarchy.' })).toBeInTheDocument()
    fireEvent.focus(info)
    fireEvent.click(info)
    expect(info).toHaveAttribute('aria-expanded', 'true')
    expect(screen.queryByText('child')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Make child' }))
    expect(await screen.findByText('child')).toBeVisible()
  })

  it('searches large option sets without rendering every option', async () => {
    render(<DialogProvider><AutocompleteHarness /></DialogProvider>)
    fireEvent.click(screen.getByRole('button', { name: 'Open autocomplete' }))

    const input = await screen.findByRole('combobox', { name: 'Replacement item' })
    expect(screen.getAllByRole('option')).toHaveLength(20)
    expect(screen.getByText('Showing 20 of 1000 matches — keep typing to narrow the list.')).toBeVisible()

    fireEvent.change(input, { target: { value: '0999' } })
    expect(screen.getAllByRole('option')).toHaveLength(1)
    fireEvent.click(screen.getByRole('option', { name: 'Item 0999' }))
    fireEvent.click(screen.getByRole('button', { name: 'Change item' }))
    expect(await screen.findByText('item-999')).toBeVisible()
  })

  it('lists itemised details under the message', async () => {
    render(<DialogProvider><DetailsHarness /></DialogProvider>)
    fireEvent.click(screen.getByText('Open details'))
    expect(await screen.findByRole('heading', { name: 'Items' })).toBeTruthy()
    expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toEqual(['2 tasks', '1 BPMN process'])
  })
})
