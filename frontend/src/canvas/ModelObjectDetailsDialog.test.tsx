import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ModelObject } from '../types'
import { ModelObjectDetailsDialog } from './ModelObjectDetailsDialog'
import { usesItemEditor } from '../modelObjectReference'

afterEach(cleanup)

const architectureItem = (objectType = 'architecturecomponent'): ModelObject => ({
  id: 'architecture-item', project_id: 'project', folder_id: null, object_type: objectType,
  name: 'Platform identity, roles and policy', created_at: '2026-11-08T12:00:00Z', updated_at: '2026-11-08T12:00:00Z',
  metadata_values: {
    boundary: 'platform', summary: 'Determines who may administer shared Platform definitions.',
    why_it_matters: 'A name or hierarchy membership does not grant access.',
    responsibilities: ['Keep identities and assignments inside the Platform boundary.'],
    information_retained: ['Platform identities, role assignments and decision records.'],
    allowed_information_flow: ['Signed status and receipts from an MSP Provider.'],
    prohibited_behaviour: ['Do not infer access from an email address.'],
    design_status_label: 'Target design', verification_status_label: 'Local development evidence available',
    service_process_landscape_board_id: 'landscape', data_model_board_id: 'data',
    architecture_principles_board_id: 'principles', project_overview_board_id: 'overview',
  },
})

describe('ModelObjectDetailsDialog', () => {
  it.each(['architectureboundary', 'architecturecomponent', 'architectureexternalsystem'])(
    'shows readable architecture details for %s',
    (objectType) => {
      render(<ModelObjectDetailsDialog item={architectureItem(objectType)} requestedName="Architecture" onClose={() => undefined} onOpenBoard={() => true} />)
      expect(screen.getByRole('heading', { name: 'Platform identity, roles and policy' })).toBeInTheDocument()
      expect(screen.getByText('Determines who may administer shared Platform definitions.')).toBeInTheDocument()
      expect(screen.getByText('Platform')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Explore related services and processes' })).toBeInTheDocument()
    },
  )

  it('opens explicit related boards from the readable actions', () => {
    const open = vi.fn()
    render(<ModelObjectDetailsDialog item={architectureItem()} requestedName="Architecture" onClose={() => undefined} onOpenBoard={(boardId) => { open(boardId); return true }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Explore related services and processes' }))
    expect(open).toHaveBeenCalledWith('landscape')
  })

  it('gives an unknown reusable type a safe generic view', () => {
    const item = { ...architectureItem('futureReusableObject'), name: 'Future object', metadata_values: {} }
    render(<ModelObjectDetailsDialog item={item} requestedName="Future object" onClose={() => undefined} onOpenBoard={() => true} />)
    expect(screen.getByRole('heading', { name: 'Future object' })).toBeInTheDocument()
    expect(screen.getAllByText('No further detail is recorded yet.').length).toBeGreaterThan(0)
  })

  it('describes an unavailable object without exposing a technical exception', () => {
    render(<ModelObjectDetailsDialog item={null} requestedName="Missing item" unavailableMessage="This project item is no longer available." onClose={() => undefined} onOpenBoard={() => true} />)
    expect(screen.getByRole('heading', { name: 'Details are not available' })).toBeInTheDocument()
    expect(screen.getByText('This project item is no longer available.')).toBeInTheDocument()
    expect(screen.queryByText(/exception|stack|undefined/i)).not.toBeInTheDocument()
  })

  it('preserves the ordinary item and role editor decision', () => {
    expect(usesItemEditor('item')).toBe(true)
    expect(usesItemEditor('role')).toBe(true)
    expect(usesItemEditor('architecturecomponent')).toBe(false)
    expect(usesItemEditor('futureReusableObject')).toBe(false)
  })

  it('describes an unavailable related board without throwing', () => {
    render(<ModelObjectDetailsDialog item={architectureItem()} requestedName="Architecture" onClose={() => undefined} onOpenBoard={() => false} />)

    fireEvent.click(screen.getByRole('button', { name: 'Explore related services and processes' }))

    expect(screen.getByRole('status')).toHaveTextContent('That related board is no longer available')
  })

  it('contains keyboard focus inside the modal', () => {
    render(<ModelObjectDetailsDialog item={architectureItem()} requestedName="Architecture" onClose={() => undefined} onOpenBoard={() => true} />)
    const first = screen.getByLabelText('Close item details')
    const last = screen.getByRole('button', { name: 'Close', exact: true })

    first.focus()
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Tab', shiftKey: true })
    expect(last).toHaveFocus()
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Tab' })
    expect(first).toHaveFocus()
  })
})
