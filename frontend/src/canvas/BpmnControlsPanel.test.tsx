import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { atom } from 'nanostores'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BpmnFinancialControl, CanvasNode, GenericControlDefinitionRelease } from '../types'
import type { CanvasStore } from './engine/store'
import { BpmnControlsPanel } from './BpmnControlsPanel'
import { BPMN_CONTROLS_ATTR, makeBpmnControl } from './bpmn'
import { makePurchaseApprovalDefinition, publishControlDefinition as publishLegacy } from './legacyControlDefinitions'
import { publishControlDefinition, verifyControlDefinitionDigest } from './controlDefinitions'
import { DialogProvider } from '../dialogs/DialogProvider'

vi.mock('./BpmnVersionGovernance', () => ({ BpmnVersionGovernance: () => null }))
afterEach(cleanup)
const target = { processId: 'Process_1', elementId: 'Task_1' }
function fixture(controls: BpmnFinancialControl[] = [makeBpmnControl(0, target)], canEdit = true, protectedAccess = false) {
  const process = { id: 'process', node_type: 'bpmnContainer', payload: { bpmn_semantic_key: 'Process_1', ...(protectedAccess ? { bpmn_financial_controls_access: { enabled: true, authorized_user_ids: ['someone-else'] } } : {}) }, label: { text: 'Data quality' }, parent_node_id: null, sort_order: 0 } as unknown as CanvasNode
  const task = { id: 'task', node_type: 'bpmnTask', payload: { bpmn_semantic_key: 'Task_1', [BPMN_CONTROLS_ATTR]: controls }, label: { text: 'Check data' }, parent_node_id: process.id, sort_order: 1 } as unknown as CanvasNode
  const other = { ...task, id: 'other', label: { text: 'Check result' }, payload: { bpmn_semantic_key: 'Task_2' }, sort_order: 2 }
  const call = { ...task, id: 'call', node_type: 'bpmnCallActivity' as const, label: { text: 'Run subprocess' }, payload: { bpmn_semantic_key: 'Call_1' }, sort_order: 3 }
  const nodes: Record<'process' | 'task' | 'other' | 'call', CanvasNode> = { process, task, other, call }
  const revision = atom(0)
  const selection = atom({ nodes: new Set<string>(), edges: new Set<string>() })
  const updateNode = vi.fn((id: keyof typeof nodes, patch: Partial<CanvasNode>) => { nodes[id] = { ...nodes[id], ...patch }; revision.set(revision.get() + 1) })
  const store = { doc: { board: { nodes } }, data: { snapshot: {} }, $revision: revision, $selection: selection, $status: atom(''), actions: { updateNode } } as unknown as CanvasStore
  const props = { store, projectId: 'project', processId: 'process', users: [], currentUserId: 'editor', canEditProcess: canEdit, canManageAccess: false, onClose: vi.fn(), onAddContent: vi.fn() }
  const view = render(<DialogProvider><BpmnControlsPanel {...props} /></DialogProvider>)
  const saved = () => nodes.task.payload[BPMN_CONTROLS_ATTR] as BpmnFinancialControl[]
  return { props, view, updateNode, saved, nodes, selection }
}
const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const nameAndNumber = () => { change('Control name', 'Data quality'); change('Parameter name', 'Duration'); change('Threshold value', '-0.125'); change('Unit of measure', 'HUR') }

describe('generic BPMN controls editor', () => {
  it('shows blank generic controls and saves incomplete drafts without inserting finance defaults', () => {
    const f = fixture()
    expect(screen.getByLabelText('Threshold value')).toHaveValue('')
    expect(screen.getByLabelText('Unit of measure')).toHaveValue('')
    expect(screen.queryByLabelText('Currency')).not.toBeInTheDocument()
    expect(screen.queryByText(/non.operational|Below the threshold|Legal entity scope|Purchase category|Continue without approval|customer approval/i)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }))
    expect(f.updateNode).toHaveBeenCalledOnce()
    expect(f.saved()[0]._costruct_control_definition).toMatchObject({ contract: 'costruct.control-definition.v2', name: '', parameters: [{ value: '' }] })
  })

  it('uses one autocomplete for units and currencies, including dollar searches', () => {
    fixture()
    expect(screen.queryByLabelText('Search units')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Currency')).not.toBeInTheDocument()
    change('Unit of measure', 'dollar')
    fireEvent.mouseDown(screen.getByRole('option', { name: 'USD — US Dollar' }))
    expect(screen.getByLabelText('Unit of measure')).toHaveValue('USD — US Dollar')
    change('Unit of measure', 'hour')
    fireEvent.mouseDown(screen.getByRole('option', { name: 'hour (h) — HUR' }))
    expect(screen.getByLabelText('Unit of measure')).toHaveValue('hour (h) — HUR')
    change('Value type', 'text')
    expect(screen.queryByLabelText('Unit of measure')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Currency')).not.toBeInTheDocument()
    expect(within(screen.getByLabelText('Rule type')).getAllByRole('option').map(o => o.textContent)).toEqual(['=', '<>'])
  })

  it('follows canvas selection and includes call activities as control targets', () => {
    const f = fixture()
    act(() => f.selection.set({ nodes: new Set(['call']), edges: new Set() }))
    expect(screen.getByRole('heading', { name: 'Run subprocess' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Run subprocess/ })).toHaveClass('active')
  })

  it('adds, edits, removes and reopens independent rows with All/Any matching', () => {
    const f = fixture(); nameAndNumber()
    fireEvent.click(screen.getByRole('button', { name: '+ Add parameter' }))
    const second = within(screen.getByRole('group', { name: 'Parameter 2' }))
    fireEvent.change(second.getByLabelText('Parameter name'), { target: { value: 'Status' } })
    fireEvent.change(second.getByLabelText('Value type'), { target: { value: 'list' } })
    fireEvent.change(second.getByLabelText('Rule type'), { target: { value: 'not_in' } })
    fireEvent.change(second.getByLabelText('Threshold value'), { target: { value: 'Failed\nBlocked' } })
    change('Matching', 'any')
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }))
    const saved = f.saved()[0]._costruct_control_definition as GenericControlDefinitionRelease
    expect(saved).toMatchObject({ match: 'any', parameters: [{ name: 'Duration', value: '-0.125', unitCode: 'HUR' }, { name: 'Status', valueType: 'list', operator: 'not_in', value: ['Failed', 'Blocked'] }] })
    expect(new Set(saved.parameters.map(row => row.id)).size).toBe(2)
    f.view.unmount(); render(<DialogProvider><BpmnControlsPanel {...f.props} /></DialogProvider>)
    expect(screen.getByLabelText('Matching')).toHaveValue('any')
    expect(screen.getAllByLabelText('Threshold value')[0]).toHaveValue('-0.125')
    fireEvent.click(screen.getByRole('button', { name: 'Remove parameter 1' }))
    expect(screen.getByLabelText('Parameter name')).toHaveValue('Status')
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }))
    expect((f.saved()[0]._costruct_control_definition as GenericControlDefinitionRelease).parameters[0].id).toBe(saved.parameters[1].id)
  }, 10_000)

  it('keeps separate controls and process steps independent', () => {
    const f = fixture(); nameAndNumber()
    fireEvent.click(screen.getByRole('button', { name: /＋ Add control/ }))
    change('Control name', 'Second control')
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }))
    expect(f.saved().map(c => c.name)).toEqual(['Data quality', 'Second control'])
    fireEvent.click(screen.getByRole('button', { name: /Check result/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Add control' }))
    change('Control name', 'Other step')
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }))
    expect(f.saved().map(c => c.name)).toEqual(['Data quality', 'Second control'])
    expect((f.nodes.other.payload[BPMN_CONTROLS_ATTR] as BpmnFinancialControl[])[0].name).toBe('Other step')
  })

  it('reports invalid fields at publication while retaining draft saving', () => {
    const f = fixture()
    fireEvent.click(screen.getByRole('button', { name: 'Publish control definition' }))
    expect(screen.getByText('Enter a control name.')).toBeInTheDocument()
    expect(screen.getByText('Enter a parameter name.')).toBeInTheDocument()
    expect(screen.getByText('Enter a decimal number.')).toBeInTheDocument()
    expect(screen.getByText('Choose a unit of measure.')).toBeInTheDocument()
    expect(f.updateNode).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Remove parameter 1' }))
    expect(screen.getByText('Add at least one parameter.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }))
    expect(f.saved()[0]._costruct_control_definition).toMatchObject({ parameters: [] })
  })

  it('publishes valid values, locks the release and creates an editable next version', async () => {
    const f = fixture(); nameAndNumber()
    fireEvent.click(screen.getByRole('button', { name: 'Publish control definition' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Create new version' })).toBeEnabled())
    const first = structuredClone(f.saved()[0]._costruct_control_definition!)
    expect(await verifyControlDefinitionDigest(first)).toBe(true)
    expect(screen.getByLabelText('Control name')).toBeDisabled()
    expect(screen.getByRole('button', { name: '+ Add parameter' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Create new version' }))
    change('Threshold value', '3.5')
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }))
    expect(f.saved()[0]._costruct_control_definition).toMatchObject({ version: 2, publicationState: 'draft', definitionDigest: null, parameters: [{ value: '3.5' }] })
    expect(await verifyControlDefinitionDigest(first)).toBe(true)
  })

  it('reveals scoped instance options only after the add button and saves combined scopes', async () => {
    const control = makeBpmnControl(0, target)
    const draft = control._costruct_control_definition as GenericControlDefinitionRelease
    draft.name = 'Approval threshold'
    draft.parameters[0] = { ...draft.parameters[0], id: 'amount', name: 'Amount', operator: 'gte', value: '10000', unitCode: 'currency', currencyCode: 'GBP' }
    control.name = draft.name
    control._costruct_control_definition = await publishControlDefinition(draft, '2026-10-01T10:00:00.000Z')
    const f = fixture([control])
    expect(screen.queryByLabelText('Geographic scope')).not.toBeInTheDocument()
    const add = screen.getByRole('button', { name: 'Add control instance' })
    expect(add).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(add)
    await waitFor(() => expect(add).toHaveAttribute('aria-expanded', 'true'))
    fireEvent.change(screen.getByLabelText('Geographic scope'), { target: { value: 'regions' } })
    change('Region', 'UK')
    fireEvent.click(screen.getByRole('button', { name: 'Add region' }))
    change('Region', 'Ireland')
    fireEvent.click(screen.getByRole('button', { name: 'Add region' }))
    change('Client Optional', 'Client A')
    change('Engagement Optional', 'AP transformation')
    fireEvent.click(screen.getByLabelText('Override default for Amount'))
    change('Override value', '7500.125')
    fireEvent.click(screen.getByRole('button', { name: 'Save instance' }))
    expect(f.saved()[0].control_instances).toMatchObject([{
      contract: 'costruct.control-instance.v1', controlVersion: 1,
      scope: { geographyMode: 'regions', regions: ['UK', 'Ireland'], client: 'Client A', engagement: 'AP transformation' },
      overrides: [{ parameterId: 'amount', value: '7500.125', unitCode: 'currency', currencyCode: 'GBP' }],
    }])
    expect(screen.queryByLabelText('Geographic scope')).not.toBeInTheDocument()
    expect(screen.getByText('UK, Ireland · Client: Client A · Engagement: AP transformation')).toBeInTheDocument()
  })

  it('requires explicit confirmation before removing only the selected control', async () => {
    const first = makeBpmnControl(0, target)
    first.name = 'Invoice approval'
    ;(first._costruct_control_definition as GenericControlDefinitionRelease).name = first.name
    const second = makeBpmnControl(1, target)
    second.name = 'Duplicate check'
    ;(second._costruct_control_definition as GenericControlDefinitionRelease).name = second.name
    const f = fixture([first, second])
    fireEvent.click(screen.getByRole('button', { name: 'Remove control' }))
    let dialog = await screen.findByRole('dialog', { name: 'Remove “Invoice approval” from this step?' })
    expect(within(dialog).getByText(/governance data.*future diagram exports/i)).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Keep control' }))
    expect(f.updateNode).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Remove control' }))
    dialog = await screen.findByRole('dialog', { name: 'Remove “Invoice approval” from this step?' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove control' }))
    await waitFor(() => expect(f.saved().map((control) => control.name)).toEqual(['Duplicate check']))
    expect(screen.getByLabelText('Control name')).toHaveValue('Duplicate check')

    fireEvent.click(screen.getByRole('button', { name: 'Remove control' }))
    dialog = await screen.findByRole('dialog', { name: 'Remove “Duplicate check” from this step?' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove control' }))
    await waitFor(() => expect(f.saved()).toEqual([]))
    expect(screen.getByText('No controls are attached to this step.')).toBeInTheDocument()
  })

  it('opens legacy controls without writing and saves preserved values as generic rules', () => {
    const original = makePurchaseApprovalDefinition(target)
    original.nonOperationalExamples.values.purchase_category = 'Saved category'
    const f = fixture([{ ...makeBpmnControl(), name: 'Existing threshold', _costruct_control_definition: original }])
    expect(f.updateNode).not.toHaveBeenCalled()
    expect(screen.getByLabelText('Threshold value')).toHaveValue('10000.00')
    expect(screen.getByLabelText('Rule type')).toHaveValue('gte')
    expect(screen.queryByText('Saved category')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }))
    expect(f.saved()[0]._costruct_control_definition).toMatchObject({ contract: 'costruct.control-definition.v2', legacyDefinition: original })
  })

  it('requires a new version before editing a published legacy release', async () => {
    const original = await publishLegacy(makePurchaseApprovalDefinition(target))
    const f = fixture([{ ...makeBpmnControl(), name: 'Existing threshold', _costruct_control_definition: original }])
    expect(screen.getByLabelText('Threshold value')).toBeDisabled()
    expect(f.updateNode).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Create new version' }))
    change('Threshold value', '15')
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }))
    expect(f.saved()[0]._costruct_control_definition).toMatchObject({ version: 2, legacyDefinition: original, parameters: [{ value: '15' }] })
    expect(await verifyControlDefinitionDigest(original)).toBe(true)
  })

  it.each([[false, false], [true, true]])('honours edit permission %s and process protection %s', (canEdit, protectedAccess) => {
    const f = fixture(undefined, canEdit, protectedAccess)
    expect(screen.getByLabelText('Control name')).toBeDisabled()
    expect(screen.getByLabelText('Threshold value')).toBeDisabled()
    expect(screen.getByRole('button', { name: '+ Add parameter' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Save draft' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Publish control definition' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Remove control' })).toBeDisabled()
    expect(f.updateNode).not.toHaveBeenCalled()
  })
})
