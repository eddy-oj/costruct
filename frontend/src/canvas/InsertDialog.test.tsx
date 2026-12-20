import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { InsertDialog } from './InsertDialog'
import { STOCK_ITEMS } from './stockItems'

afterEach(cleanup)

describe('InsertDialog stock catalogue', () => {
  it('does not offer frame groups in the add modal', () => {
    render(<InsertDialog onClose={vi.fn()} onInsert={vi.fn()} />)

    expect(screen.queryByRole('button', { name: /Frame \/ group/ })).toBeNull()
  })

  it('contains the complete Costruct stock-item list and requires an explicit semantic choice', () => {
    const onInsert = vi.fn()
    render(<InsertDialog onClose={vi.fn()} onInsert={onInsert} />)

    expect(STOCK_ITEMS).toHaveLength(86)
    expect(screen.getAllByTestId(/^stock-item-/)).toHaveLength(86)

    fireEvent.click(screen.getByTestId('stock-item-database'))
    expect(onInsert).not.toHaveBeenCalled()
    expect(screen.getByRole('heading', { name: 'What should this icon mean?' })).toBeTruthy()
    fireEvent.click(screen.getByTestId('stock-as-model-object'))
    expect(onInsert).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'icon',
      text: 'Database',
      stockItem: expect.objectContaining({ key: 'database', category: 'Data & storage' }),
      semanticIntent: 'model_object_placement',
    }))
  })

  it('can explicitly add a stock icon as a canvas-only annotation', () => {
    const onInsert = vi.fn()
    render(<InsertDialog onClose={vi.fn()} onInsert={onInsert} />)

    fireEvent.click(screen.getByTestId('stock-item-server'))
    fireEvent.click(screen.getByTestId('stock-as-annotation'))

    expect(onInsert).toHaveBeenCalledWith(expect.objectContaining({
      stockItem: expect.objectContaining({ key: 'server' }),
      semanticIntent: 'canvas_annotation',
    }))
  })

  it('does not expose legacy artwork in the insert catalogue', () => {
    render(<InsertDialog onClose={vi.fn()} onInsert={vi.fn()} />)

    expect(screen.queryByRole('heading', { name: 'Custom shapes' })).toBeNull()
  })

  it('searches stock items by name and category', () => {
    render(<InsertDialog onClose={vi.fn()} onInsert={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Search palette'), { target: { value: 'security' } })

    expect(screen.getByTestId('stock-item-lock')).toBeTruthy()
    expect(screen.getByTestId('stock-item-shield')).toBeTruthy()
    expect(screen.queryByTestId('stock-item-database')).toBeNull()
  })

  it('offers BPMN XML import from the process-map catalogue item', () => {
    const onOpenBpmnImport = vi.fn()
    render(<InsertDialog onClose={vi.fn()} onInsert={vi.fn()} onOpenBpmnImport={onOpenBpmnImport} />)
    fireEvent.click(screen.getByRole('button', { name: /BPMN process map/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Choose BPMN process map' }))
    fireEvent.click(screen.getByRole('button', { name: 'Import BPMN 2.0 file…' }))

    expect(onOpenBpmnImport).toHaveBeenCalledOnce()
  })

  it('requires a distinct participant when creating a BPMN process map', () => {
    const onInsert = vi.fn()
    render(<InsertDialog onClose={vi.fn()} onInsert={onInsert} />)
    fireEvent.click(screen.getByRole('button', { name: /BPMN process map/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Choose BPMN process map' }))

    const title = screen.getByLabelText('Process title')
    const participant = screen.getByLabelText('Primary pool participant')
    fireEvent.change(title, { target: { value: 'Invoice approval' } })
    fireEvent.click(screen.getByRole('button', { name: 'Continue to canvas' }))
    expect(onInsert).not.toHaveBeenCalled()

    fireEvent.change(participant, { target: { value: ' invoice approval ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Continue to canvas' }))
    expect(screen.getByRole('alert')).toHaveTextContent('not repeat the process title')
    expect(onInsert).not.toHaveBeenCalled()

    fireEvent.change(participant, { target: { value: 'Platform team' } })
    fireEvent.click(screen.getByRole('button', { name: 'Continue to canvas' }))
    expect(onInsert).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'bpmnContainer', text: 'Invoice approval', participantName: 'Platform team',
    }))
  })

  it('rejects SVG and other active image formats before canvas placement', async () => {
    render(<InsertDialog onClose={vi.fn()} onInsert={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: /Image Place an image/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Choose Image' }))
    const file = new File(['<svg xmlns="http://www.w3.org/2000/svg"/>'], 'active.svg', { type: 'image/svg+xml' })

    fireEvent.change(screen.getByLabelText('Image file'), { target: { files: [file] } })

    expect(await screen.findByRole('alert')).toHaveTextContent('Images must use')
    expect(screen.getByRole('button', { name: 'Continue to canvas' })).toBeDisabled()
  })

  it('keeps a valid image selected and enables canvas placement', async () => {
    const onInsert = vi.fn()
    render(<InsertDialog onClose={vi.fn()} onInsert={onInsert} />)
    fireEvent.click(screen.getByRole('button', { name: /Image Place an image/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Choose Image' }))
    const bytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10])
    const file = new File([bytes], 'diagram.png', { type: 'image/png' })
    Object.defineProperty(file, 'arrayBuffer', { value: async () => bytes.buffer })
    const fileInput = screen.getByLabelText('Image file') as HTMLInputElement

    fireEvent.change(fileInput, { target: { files: [file] } })

    await waitFor(() => expect(screen.getByRole('button', { name: 'Continue to canvas' })).toBeEnabled())
    expect(fileInput.files?.[0]).toBe(file)
    fireEvent.click(screen.getByRole('button', { name: 'Continue to canvas' }))
    expect(onInsert).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'image',
      text: 'Image',
      src: expect.stringMatching(/^data:image\/png;base64,/),
    }))
  })

  it('opens the managed database workflow from the add modal', () => {
    const onOpenDatabase = vi.fn()
    render(<InsertDialog onClose={vi.fn()} onInsert={vi.fn()} onOpenDatabase={onOpenDatabase} />)

    fireEvent.click(screen.getByTestId('add-database'))
    expect(onOpenDatabase).toHaveBeenCalledOnce()
  })

  it('lists Create item first and the unified Database action last in the canvas-object sequence', () => {
    render(<InsertDialog onClose={vi.fn()} onInsert={vi.fn()} onOpenCreateItem={vi.fn()} onOpenDatabase={vi.fn()} />)

    const labels = Array.from(document.querySelectorAll('.insert-types button strong')).map((element) => element.textContent)
    expect(labels).toEqual(['＋ Create item', 'Card', 'Timeline', 'BPMN process map', 'Organisation chart', 'Code block', 'Image', '＋ Database'])
  })

  it('configures a card with a title and subtitle for click placement', () => {
    const onInsert = vi.fn()
    render(<InsertDialog onClose={vi.fn()} onInsert={onInsert} />)

    fireEvent.click(screen.getByRole('button', { name: /^Card/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Choose Card' }))
    fireEvent.change(screen.getByLabelText('Label'), { target: { value: 'Technical design' } })
    fireEvent.change(screen.getByLabelText('Card subtitle'), { target: { value: 'Runtime components and data model' } })
    fireEvent.click(screen.getByRole('button', { name: 'Continue to canvas' }))

    expect(onInsert).toHaveBeenCalledWith(expect.objectContaining({ kind: 'card', text: 'Technical design', subtitle: 'Runtime components and data model' }))
  })

  it('configures an organisation chart for click placement', () => {
    const onInsert = vi.fn()
    render(<InsertDialog onClose={vi.fn()} onInsert={onInsert} />)

    fireEvent.click(screen.getByRole('button', { name: /Organisation chart Create reusable roles/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Choose Organisation chart' }))
    fireEvent.change(screen.getByLabelText('Label'), { target: { value: 'Executive structure' } })
    fireEvent.click(screen.getByRole('button', { name: 'Continue to canvas' }))

    expect(onInsert).toHaveBeenCalledWith(expect.objectContaining({ kind: 'orgChart', text: 'Executive structure' }))
  })

  it('makes item creation available as a full Canvas objects card', () => {
    const onOpenCreateItem = vi.fn()
    render(<InsertDialog onClose={vi.fn()} onInsert={vi.fn()} onOpenCreateItem={onOpenCreateItem} />)

    fireEvent.click(screen.getByTestId('create-item-card'))
    expect(onOpenCreateItem).toHaveBeenCalledOnce()
  })

  it('includes demo timeline activities by default', () => {
    const onInsert = vi.fn()
    render(<InsertDialog onClose={vi.fn()} onInsert={onInsert} />)

    expect(screen.queryByLabelText('Label')).toBeNull()
    expect(screen.queryByRole('checkbox', { name: /Include demo activities/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Choose Timeline' }))

    expect(screen.getByRole('heading', { name: 'Configure Timeline' })).toBeTruthy()
    expect(screen.getByLabelText('Label')).toHaveValue('Project timeline')
    const demoItems = screen.getByRole('checkbox', { name: /Include demo activities/ })
    expect(demoItems).toBeChecked()
    fireEvent.click(screen.getByRole('button', { name: 'Continue to canvas' }))
    expect(onInsert).toHaveBeenLastCalledWith(expect.objectContaining({ kind: 'timeline', includeDemoItems: true }))

    fireEvent.click(demoItems)
    fireEvent.click(screen.getByRole('button', { name: 'Continue to canvas' }))
    expect(onInsert).toHaveBeenLastCalledWith(expect.objectContaining({ kind: 'timeline', includeDemoItems: false }))
  })

  it('returns from configuration to the catalogue without inserting', () => {
    const onInsert = vi.fn()
    render(<InsertDialog onClose={vi.fn()} onInsert={onInsert} />)

    fireEvent.click(screen.getByRole('button', { name: 'Choose Timeline' }))
    fireEvent.click(screen.getByRole('button', { name: '← Back' }))

    expect(screen.getByRole('heading', { name: 'Add to canvas' })).toBeTruthy()
    expect(screen.queryByLabelText('Label')).toBeNull()
    expect(onInsert).not.toHaveBeenCalled()
  })

  it('keeps the choose action in the fixed footer and opens item creation from there', () => {
    const onOpenCreateItem = vi.fn()
    render(<InsertDialog onClose={vi.fn()} onInsert={vi.fn()} onOpenCreateItem={onOpenCreateItem} />)

    expect(screen.getByRole('button', { name: 'Choose Timeline' }).closest('footer')).not.toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Create item' }))
    expect(onOpenCreateItem).toHaveBeenCalledOnce()
  })
})
