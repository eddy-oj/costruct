import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { CanvasNode } from '../types'
import type { CanvasStore } from './engine/store'
import { BpmnContentDialog } from './BpmnContentDialog'
import { makeBpmnNode } from './bpmn'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('BpmnContentDialog', () => {
  it('does not focus the label field on mobile', () => {
    vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: true })))
    const process = {
      id: 'process', node_type: 'bpmnContainer', payload: {}, label: { text: 'Process' }, parent_node_id: null,
    } as CanvasNode
    const store = { doc: { board: { nodes: { [process.id]: process } } } } as CanvasStore

    render(<BpmnContentDialog store={store} container={process} onClose={vi.fn()} onInsert={vi.fn()} />)

    expect(screen.getByLabelText('Label')).not.toHaveFocus()
  })

  it('keeps an Explorer source name and places a lane beside the target lane in its pool', () => {
    const process = { id: 'process', node_type: 'bpmnContainer', payload: {}, label: { text: 'Process' }, parent_node_id: null } as CanvasNode
    const pool = { id: 'pool', node_type: 'bpmnPool', payload: {}, label: { text: 'Pool' }, parent_node_id: process.id } as CanvasNode
    const lane = { id: 'lane', node_type: 'bpmnLane', payload: {}, label: { text: 'Existing lane' }, parent_node_id: pool.id } as CanvasNode
    const store = { doc: { board: { nodes: { process, pool, lane } } } } as unknown as CanvasStore
    const onInsert = vi.fn()

    render(<BpmnContentDialog store={store} container={lane} source={{ id: 'source', name: 'Treasury', object_type: 'capability' } as never} onClose={vi.fn()} onInsert={onInsert} />)
    fireEvent.click(screen.getByRole('radio', { name: /^Lane/ }))

    expect(screen.getByLabelText('Lane name')).toHaveValue('Treasury')
    expect(screen.getByLabelText('Place inside')).toHaveValue(pool.id)
    expect(screen.getByRole('tab', { name: /Explorer item/ })).toHaveAttribute('aria-selected', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Add Lane' }))
    expect(onInsert).toHaveBeenCalledWith(expect.objectContaining({ kind: 'bpmnLane', label: 'Treasury', parentId: pool.id, source: expect.objectContaining({ id: 'source' }) }))
  })

  it('adds a Group step box on the process rather than inside a lane', () => {
    const process = { id: 'process', node_type: 'bpmnContainer', payload: {}, label: { text: 'Process' }, parent_node_id: null } as CanvasNode
    const lane = { id: 'lane', node_type: 'bpmnLane', payload: {}, label: { text: 'Buyer' }, parent_node_id: process.id } as CanvasNode
    const store = { doc: { board: { nodes: { process, lane } } } } as unknown as CanvasStore
    const onInsert = vi.fn()
    render(<BpmnContentDialog store={store} container={process} onClose={vi.fn()} onInsert={onInsert} />)
    fireEvent.click(screen.getByRole('radio', { name: /^Group/ }))
    expect(screen.getByLabelText('BPMN element label')).toHaveValue('Step')
    expect(screen.getByLabelText('Place inside')).toHaveValue(process.id)
    expect([...(screen.getByLabelText('Place inside') as HTMLSelectElement).options].map((option) => option.value)).toEqual([process.id])
    fireEvent.change(screen.getByLabelText('BPMN element label'), { target: { value: 'Capture' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add Group' }))
    expect(onInsert).toHaveBeenCalledWith(expect.objectContaining({ kind: 'bpmnGroup', label: 'Capture', parentId: process.id }))
  })

  it('presents connectors as a separate illustrated section and activates their tools', () => {
    const process = { id: 'process', node_type: 'bpmnContainer', payload: {}, label: { text: 'Process' }, parent_node_id: null } as CanvasNode
    const store = { doc: { board: { nodes: { process } } } } as unknown as CanvasStore
    const onStartConnection = vi.fn()
    render(<BpmnContentDialog store={store} container={process} onClose={vi.fn()} onInsert={vi.fn()} onStartConnection={onStartConnection} />)

    expect(screen.getByRole('heading', { name: 'Connectors' })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Dotted association line preview' })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Sequence and message flow previews' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Association line/ }))
    expect(onStartConnection).toHaveBeenCalledWith('line')
  })

  it('suggests the pool naming convention but accepts a custom participant name', () => {
    const process = { id: 'process', node_type: 'bpmnContainer', payload: {}, label: { text: 'Process' }, parent_node_id: null } as CanvasNode
    const store = { doc: { board: { nodes: { process } } } } as unknown as CanvasStore
    const onInsert = vi.fn()
    render(<BpmnContentDialog store={store} container={process} initialKind="bpmnPool" definitionLibraryEnabled onClose={vi.fn()} onInsert={onInsert} />)
    expect(screen.getByText(/Suggested: choose the participant boundary/)).toBeVisible()
    fireEvent.change(screen.getByLabelText('BPMN pool label'), { target: { value: 'Regulator roles' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add Pool' }))
    expect(onInsert).toHaveBeenCalledWith(expect.objectContaining({ kind: 'bpmnPool', label: 'Regulator roles' }))
  })

  it('always lets a new lane choose between its process and pools', () => {
    const process = { id: 'process', node_type: 'bpmnContainer', payload: {}, label: { text: 'Process' }, parent_node_id: null } as CanvasNode
    const pool = { id: 'pool', node_type: 'bpmnPool', payload: {}, label: { text: 'Supplier' }, parent_node_id: process.id } as CanvasNode
    const store = { doc: { board: { nodes: { process, pool } } } } as unknown as CanvasStore
    const onInsert = vi.fn()
    render(<BpmnContentDialog store={store} container={pool} initialKind="bpmnLane" onClose={vi.fn()} onInsert={onInsert} />)

    expect(screen.getByLabelText('Place inside')).toHaveValue(pool.id)
    fireEvent.change(screen.getByLabelText('Place inside'), { target: { value: process.id } })
    fireEvent.change(screen.getByLabelText('Lane name'), { target: { value: 'Independent review' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add Lane' }))
    expect(onInsert).toHaveBeenCalledWith(expect.objectContaining({ parentId: process.id, label: 'Independent review', source: null }))
  })

  it('restores a database-record lane draft with its chosen placement', () => {
    const process = { id: 'process', node_type: 'bpmnContainer', payload: {}, label: { text: 'Process' }, parent_node_id: null } as CanvasNode
    const pool = { id: 'pool', node_type: 'bpmnPool', payload: {}, label: { text: 'Supplier' }, parent_node_id: process.id } as CanvasNode
    const record = { id: 'record', name: 'Treasury record', object_type: 'linkedRecord' } as never
    const store = { doc: { board: { nodes: { process, pool } } } } as unknown as CanvasStore
    render(<BpmnContentDialog store={store} container={process} initialKind="bpmnLane" initialLaneDraft={{ mode: 'record', label: 'Treasury approvals', parentId: pool.id, sourceId: 'record', source: record }} onClose={vi.fn()} onInsert={vi.fn()} />)

    expect(screen.getByText(/Selected database record/)).toHaveTextContent('Treasury record')
    expect(screen.getByLabelText('Lane name')).toHaveValue('Treasury approvals')
    expect(screen.getByLabelText('Place inside')).toHaveValue(pool.id)
    expect(screen.getByRole('button', { name: 'Add Lane' })).toBeEnabled()
  })
})

it('groups every process lane by pool, preselects eligible lanes and explains protected choices', async () => {
  const { createCanvasStore } = await import('./engine/store')
  const { makeBpmnNode } = await import('./bpmn')
  const process = makeBpmnNode({id:'p',boardId:'board',kind:'bpmnContainer',label:'Process',x:0,y:0,processId:'p'})
  const pool = makeBpmnNode({id:'pool',boardId:'board',kind:'bpmnPool',label:'Existing participant',x:20,y:50,processId:'p',parentId:'p'})
  const outside = makeBpmnNode({id:'outside',boardId:'board',kind:'bpmnLane',label:'Outside',x:20,y:400,processId:'p',parentId:'p'})
  const inside = makeBpmnNode({id:'inside',boardId:'board',kind:'bpmnLane',label:'Inside',x:40,y:100,processId:'p',parentId:'pool'})
  const locked = {...makeBpmnNode({id:'locked',boardId:'board',kind:'bpmnLane',label:'Protected',x:40,y:250,processId:'p',parentId:'pool'}),locked:true}
  const store=createCanvasStore({id:'board',name:'Board',revision:0,layers:[],nodes:Object.fromEntries([process,pool,outside,inside,locked].map(n=>[n.id,n])),edges:{},order:[],camera:{focusX:0,focusY:0,zoom:1,pitch:Math.PI/2,yaw:0,distance:1200,panX:0,panY:0}})
  const insert=vi.fn(),close=vi.fn()
  render(<BpmnContentDialog store={store} container={process} initialKind="bpmnPool" initialAdoptLaneIds={['inside','outside','locked']} onClose={close} onInsert={insert}/>)
  expect(screen.getByRole('heading',{name:'Existing participant'})).toBeVisible()
  expect(screen.getByRole('heading',{name:'Outside a pool'})).toBeVisible()
  expect(screen.getByRole('checkbox',{name:'Inside'})).toBeChecked()
  expect(screen.getByRole('checkbox',{name:'Outside'})).toBeChecked()
  expect(screen.getByRole('checkbox',{name:/Protected.*Locked/})).toBeDisabled()
  expect(screen.getByRole('checkbox',{name:/Protected.*Locked/})).not.toBeChecked()
  fireEvent.click(screen.getByRole('button',{name:'Cancel'}))
  expect(close).toHaveBeenCalledOnce();expect(insert).not.toHaveBeenCalled()
  expect(store.doc.board.nodes.inside.parent_node_id).toBe('pool')
})


it('offers a subprocess and lets a new task choose an existing nested subprocess', () => {
  const process = { id: 'process', node_type: 'bpmnContainer', payload: {}, label: { text: 'Process' }, parent_node_id: null } as CanvasNode
  const sub = makeBpmnNode({ id: 'sub', boardId: 'board', kind: 'bpmnSubProcess', label: 'Review group', x: 0, y: 0, parentId: process.id, processId: process.id })
  const store = { doc: { board: { nodes: { process, sub } } } } as unknown as CanvasStore
  const onInsert = vi.fn()
  render(<BpmnContentDialog store={store} container={process} onClose={vi.fn()} onInsert={onInsert} />)
  expect(screen.getByRole('radio', { name: /^Subprocess/ })).toBeVisible()
  fireEvent.change(screen.getByLabelText('Place inside'), { target: { value: sub.id } })
  fireEvent.change(screen.getByLabelText('Label'), { target: { value: 'Check proposal' } })
  fireEvent.click(screen.getByRole('button', { name: 'Add Task' }))
  expect(onInsert).toHaveBeenCalledWith(expect.objectContaining({ kind: 'bpmnTask', parentId: sub.id, label: 'Check proposal' }))
})

it('adds a nested subprocess inside the selected subprocess', () => {
  const process = { id: 'process', node_type: 'bpmnContainer', payload: {}, label: { text: 'Process' }, parent_node_id: null } as CanvasNode
  const sub = makeBpmnNode({ id: 'sub', boardId: 'board', kind: 'bpmnSubProcess', label: 'Review group', x: 0, y: 0, parentId: process.id, processId: process.id })
  const store = { doc: { board: { nodes: { process, sub } } } } as unknown as CanvasStore
  const onInsert = vi.fn()
  render(<BpmnContentDialog store={store} container={sub} onClose={vi.fn()} onInsert={onInsert} />)
  fireEvent.click(screen.getByRole('radio', { name: /^Subprocess/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Add Subprocess' }))
  expect(onInsert).toHaveBeenCalledWith(expect.objectContaining({ kind: 'bpmnSubProcess', parentId: sub.id }))
})
