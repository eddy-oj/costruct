import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { makeBpmnNode } from './bpmn'
import { BpmnEditDialog } from './BpmnEditDialog'
import type { ModelObject } from '../types'

afterEach(cleanup)

describe('BpmnEditDialog', () => {
  it('pre-fills the task subtype and saves the chosen semantic type', async () => {
    const node = makeBpmnNode({
      boardId: 'board', kind: 'bpmnTask', label: 'Review order',
      x: 100, y: 100, payload: { bpmn_task_type: 'userTask' },
    })
    const onSave = vi.fn(async () => {})
    render(<BpmnEditDialog node={node} onSave={onSave} onClose={() => {}} />)
    expect(screen.getByRole('textbox', { name: 'BPMN element name' })).toHaveProperty('value', 'Review order')
    expect(screen.getByRole('combobox', { name: 'BPMN subtype' })).toHaveProperty('value', 'userTask')
    fireEvent.change(screen.getByRole('combobox', { name: 'BPMN subtype' }), { target: { value: 'serviceTask' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save element' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ nodeType: 'bpmnTask', name: 'Review order', subtype: 'serviceTask' }))
  })

  it('keeps structural type fixed while allowing its name to change', async () => {
    const node = makeBpmnNode({ boardId: 'board', kind: 'bpmnLane', label: 'Sales', x: 0, y: 0 })
    const onSave = vi.fn(async () => {})
    render(<BpmnEditDialog node={node} onSave={onSave} onClose={() => {}} />)
    expect(screen.queryByRole('combobox', { name: 'BPMN element type' })).toBeNull()
    fireEvent.change(screen.getByRole('textbox', { name: 'BPMN element name' }), { target: { value: 'Operations' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save element' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ nodeType: 'bpmnLane', name: 'Operations', subtype: '' }))
  })

  it('renames a group by its stage name and never offers a type change', async () => {
    const node = makeBpmnNode({ boardId: 'board', kind: 'bpmnGroup', label: 'Group_Checks', x: 0, y: 0, payload: { bpmn_category_value: 'Checks' } })
    const onSave = vi.fn(async () => {})
    render(<BpmnEditDialog node={node} onSave={onSave} onClose={() => {}} />)
    expect(screen.queryByRole('combobox', { name: 'BPMN element type' })).toBeNull()
    expect(screen.getByRole('textbox', { name: 'BPMN element name' })).toHaveProperty('value', 'Checks')
    expect(screen.getByText('Stage name')).toBeInTheDocument()
    fireEvent.change(screen.getByRole('textbox', { name: 'BPMN element name' }), { target: { value: 'Screening' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save element' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ nodeType: 'bpmnGroup', name: 'Screening', subtype: '' }))
  })

  it('does not offer Group as a conversion target for a task', () => {
    const node = makeBpmnNode({ boardId: 'board', kind: 'bpmnTask', label: 'Review order', x: 0, y: 0 })
    render(<BpmnEditDialog node={node} onSave={vi.fn(async () => {})} onClose={() => {}} />)
    const options = [...(screen.getByRole('combobox', { name: 'BPMN element type' }) as HTMLSelectElement).options].map((option) => option.value)
    expect(options).not.toContain('bpmnGroup')
  })

  it('offers suggested pool names as guidance without restricting custom names', async () => {
    const node = makeBpmnNode({ boardId: 'board', kind: 'bpmnPool', label: 'Supplier network', x: 0, y: 0 })
    const onSave = vi.fn(async () => {})
    render(<BpmnEditDialog node={node} definitionLibraryEnabled onSave={onSave} onClose={() => {}} />)
    expect(screen.getByText(/Suggested names/)).toBeVisible()
    const name = screen.getByLabelText('BPMN element name')
    fireEvent.change(name, { target: { value: 'Regulator roles' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save pool' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ nodeType: 'bpmnPool', name: 'Regulator roles', subtype: '' }))
  })

  it('edits only the process title in process mode', async () => {
    const node = makeBpmnNode({
      boardId: 'board', kind: 'bpmnContainer', label: 'Invoice approval', x: 0, y: 0,
      payload: { bpmn_participant_name: 'Client roles' },
    })
    const onSave = vi.fn(async () => {})
    render(<BpmnEditDialog node={node} target="process" definitionLibraryEnabled onSave={onSave} onClose={() => {}} />)
    expect(screen.getByLabelText('Process title')).toHaveValue('Invoice approval')
    expect(screen.queryByLabelText('BPMN primary pool label')).toBeNull()
    fireEvent.change(screen.getByLabelText('Process title'), { target: { value: 'Invoice release approval' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save process' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({
      nodeType: 'bpmnContainer', name: 'Invoice release approval', subtype: '',
    }))
  })

  it('edits only the primary pool participant in pool mode', async () => {
    const node = makeBpmnNode({
      boardId: 'board', kind: 'bpmnContainer', label: 'Invoice approval', x: 0, y: 0,
      payload: { bpmn_participant_name: 'Client roles' },
    })
    const onSave = vi.fn(async () => {})
    render(<BpmnEditDialog node={node} target="pool" definitionLibraryEnabled onSave={onSave} onClose={() => {}} />)
    expect(screen.queryByLabelText('Process title')).toBeNull()
    expect(screen.getByLabelText('BPMN primary pool label')).toHaveValue('Client roles')
    fireEvent.change(screen.getByLabelText('BPMN primary pool label'), { target: { value: 'Regulator roles' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save pool' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({
      nodeType: 'bpmnContainer', name: 'Invoice approval', participantName: 'Regulator roles', subtype: '',
    }))
  })

  it('saves an empty primary pool label as a draft with a warning', async () => {
    const node = makeBpmnNode({
      boardId: 'board', kind: 'bpmnContainer', label: 'Invoice approval', x: 0, y: 0,
      payload: { bpmn_participant_name: 'Client roles' },
    })
    const onSave = vi.fn(async () => {})
    render(<BpmnEditDialog node={node} target="pool" definitionLibraryEnabled onSave={onSave} onClose={() => {}} />)
    fireEvent.change(screen.getByLabelText('BPMN primary pool label'), { target: { value: '  ' } })
    expect(screen.getByRole('status')).toHaveTextContent('saved as a draft')
    fireEvent.click(screen.getByRole('button', { name: 'Save pool' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ participantName: '' })))
  })

  it('saves a draft business role with its relevant application-role subset', async () => {
    const node = makeBpmnNode({ boardId: 'board', kind: 'bpmnLane', label: 'Review invoices', x: 0, y: 0 })
    const onSave = vi.fn(async () => {})
    render(<BpmnEditDialog node={node} onSave={onSave} onClose={() => {}} />)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Attach typed actor information' }))
    fireEvent.change(screen.getByLabelText('Role release key'), { target: { value: 'platform-roles' } })
    fireEvent.change(screen.getByLabelText('Role release version'), { target: { value: '4' } })
    fireEvent.change(screen.getByLabelText('Role release digest'), { target: { value: `sha256:${'a'.repeat(64)}` } })
    fireEvent.change(screen.getByLabelText('Business role key'), { target: { value: 'invoice-reviewer' } })
    fireEvent.change(screen.getByLabelText('Business role version'), { target: { value: '2' } })
    fireEvent.change(screen.getByLabelText('Business role name'), { target: { value: 'Invoice Reviewer' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add application role' }))
    fireEvent.change(screen.getByLabelText('Application role 1 name'), { target: { value: 'Accounts Payable Reviewer' } })
    fireEvent.change(screen.getByLabelText('Use of application role 1'), { target: { value: 'required' } })
    fireEvent.change(screen.getByLabelText('Application role 1 application key'), { target: { value: 'finance' } })
    fireEvent.change(screen.getByLabelText('Application role 1 application version'), { target: { value: '5' } })
    fireEvent.change(screen.getByLabelText('Application role 1 role key'), { target: { value: 'ap-reviewer' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add application role' }))
    fireEvent.change(screen.getByLabelText('Application role 2 name'), { target: { value: 'Document Viewer' } })
    fireEvent.change(screen.getByLabelText('Application role 2 application key'), { target: { value: 'documents' } })
    fireEvent.change(screen.getByLabelText('Application role 2 application version'), { target: { value: '3' } })
    fireEvent.change(screen.getByLabelText('Application role 2 role key'), { target: { value: 'document-viewer' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save element' }))

    await waitFor(() => expect(onSave).toHaveBeenCalledWith(expect.objectContaining({
      actorBinding: expect.objectContaining({
        actor_kind: 'human', mapping_state: 'draft',
        primary_business_role: { role_key: 'invoice-reviewer', role_version: 2, name: 'Invoice Reviewer' },
        application_roles: [
          expect.objectContaining({ role_key: 'ap-reviewer', usage_kind: 'required', display_order: 0 }),
          expect.objectContaining({ role_key: 'document-viewer', usage_kind: 'supporting', display_order: 1 }),
        ],
      }),
    })))
  })

  it('pins a projected library role and offers its mapped application roles', async () => {
    const node = makeBpmnNode({ boardId: 'board', kind: 'bpmnLane', label: 'Review invoices', x: 0, y: 0 })
    const projection = (overrides: Partial<ModelObject>): ModelObject => ({
      id: 'business-model', project_id: 'project', folder_id: null, object_type: 'role',
      name: 'Invoice Approver', created_at: '', updated_at: '', metadata_values: {}, ...overrides,
    })
    const business = projection({ metadata_values: { definition_projection: {
      source_id: '10000000-0000-4000-8000-000000000001', identity_id: '10000000-0000-4000-8000-000000000002',
      definition_kind: 'business_role', semantic_key: 'platform-roles:invoice-approver', current_revision_id: '10000000-0000-4000-8000-000000000003',
      source_revision_id: 'role-row', source_release_id: 'role-release', source_version: '4',
      semantic_digest: `sha256:${'a'.repeat(64)}`, digest_contract_version: 2, verification_state: 'verified', source_lifecycle: 'active',
      tombstone: false, available_for_new_placement: true, successor_identity_id: null,
      payload: {
        release_key: 'platform-roles', role_key: 'invoice-approver', role_version: 2, kind: 'platform',
        role_release_digest: `sha256:${'b'.repeat(64)}`,
        supported_roles: [], agent_actor: null,
        application_roles: [{ application_key: 'finance', application_version_reference: 'finance-v5', role_key: 'ap-reviewer', name: 'Accounts Payable Reviewer' }],
      },
    } } })
    const application = projection({
      id: 'application-model', name: 'Accounts Payable Reviewer', metadata_values: { definition_projection: {
        source_id: '10000000-0000-4000-8000-000000000001', identity_id: '10000000-0000-4000-8000-000000000004',
        definition_kind: 'application_role', semantic_key: 'platform-roles:finance:ap-reviewer', current_revision_id: '10000000-0000-4000-8000-000000000005',
        source_revision_id: 'application-role-row', source_release_id: 'role-release', source_version: '4',
        semantic_digest: `sha256:${'c'.repeat(64)}`, digest_contract_version: 2, verification_state: 'verified', source_lifecycle: 'active',
        tombstone: false, available_for_new_placement: true, successor_identity_id: null,
        payload: { release_key: 'platform-roles', application_key: 'finance', application_version_reference: 'finance-v5', role_key: 'ap-reviewer' },
      } },
    })
    const onSave = vi.fn(async () => {})
    render(<BpmnEditDialog node={node} modelObjects={[business, application]} onSave={onSave} onClose={() => {}} />)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Attach typed actor information' }))
    fireEvent.change(screen.getByRole('combobox', { name: /Business role catalogue/ }), { target: { value: 'business-model' } })
    fireEvent.change(screen.getByRole('combobox', { name: 'Use of application role 1' }), { target: { value: 'required' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save element' }))

    await waitFor(() => expect(onSave).toHaveBeenCalledWith(expect.objectContaining({
      actorBinding: expect.objectContaining({
        source_reference: expect.objectContaining({
          kind: 'platform_definition', identity_id: '10000000-0000-4000-8000-000000000002',
          revision_id: '10000000-0000-4000-8000-000000000003', digest_contract_version: 2,
        }),
        primary_business_role: { role_key: 'invoice-approver', role_version: 2, name: 'Invoice Approver' },
        application_roles: [expect.objectContaining({ role_key: 'ap-reviewer', usage_kind: 'required' })],
      }),
    })))
  })

  it('pins a BPMN process to an exact Service Catalogue process revision', async () => {
    const node = makeBpmnNode({ boardId: 'board', kind: 'bpmnContainer', label: 'Invoice approval', x: 0, y: 0 })
    const catalogue: ModelObject = {
      id: 'catalogue-model', project_id: 'project', folder_id: null, object_type: 'process',
      name: 'Invoice approval service', created_at: '', updated_at: '', metadata_values: { definition_projection: {
        source_id: '10000000-0000-4000-8000-000000000001', identity_id: '10000000-0000-4000-8000-000000000010',
        definition_kind: 'catalogue_item', semantic_key: 'finance:invoice-approval', current_revision_id: '10000000-0000-4000-8000-000000000011',
        source_revision_id: 'catalogue-row', source_release_id: 'catalogue-release', source_version: '7',
        semantic_digest: `sha256:${'d'.repeat(64)}`, digest_contract_version: 1, verification_state: 'verified', source_lifecycle: 'active',
        tombstone: false, available_for_new_placement: true, successor_identity_id: null,
        payload: { catalogue_key: 'finance', stable_key: 'invoice-approval', service_key: 'invoice-approval', process_definition_key: 'FIN-017', process_definition_version: '3', process_definition_digest: `sha256:${'e'.repeat(64)}` },
      } },
    }
    const onSave = vi.fn(async () => {})
    render(<BpmnEditDialog node={node} modelObjects={[catalogue]} onSave={onSave} onClose={() => {}} />)
    fireEvent.change(screen.getByRole('combobox', { name: 'Service Catalogue process' }), { target: { value: 'catalogue-model' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save process' }))

    await waitFor(() => expect(onSave).toHaveBeenCalledWith(expect.objectContaining({
      catalogueBinding: {
        schema_version: 1,
        source_id: '10000000-0000-4000-8000-000000000001',
        identity_id: '10000000-0000-4000-8000-000000000010',
        revision_id: '10000000-0000-4000-8000-000000000011',
        semantic_key: 'finance:invoice-approval',
        source_version: '7',
        semantic_digest: `sha256:${'d'.repeat(64)}`,
        digest_contract_version: 1,
        catalogue_key: 'finance', service_key: 'invoice-approval',
        process_definition_key: 'FIN-017', process_definition_version: '3',
        process_definition_digest: `sha256:${'e'.repeat(64)}`,
      },
    })))
  })

  it('invalidates verified source evidence when role content is edited manually', async () => {
    const node = makeBpmnNode({
      boardId: 'board', kind: 'bpmnLane', label: 'Review invoices', x: 0, y: 0,
      payload: { bpmn_actor_binding: {
        schema_version: 1, actor_kind: 'human', mapping_state: 'verified',
        source_reference: { kind: 'linked_record', locator: 'roles/invoice-reviewer', digest: `sha256:${'a'.repeat(64)}` },
        role_release: { release_key: 'platform-roles', version: 4, content_digest: `sha256:${'b'.repeat(64)}` },
        primary_business_role: { role_key: 'invoice-reviewer', role_version: 2, name: 'Invoice Reviewer' },
        application_roles: [{ application_key: 'finance', application_version_reference: '5', role_key: 'ap-reviewer', name: 'AP Reviewer', usage_kind: 'required', mapping_state: 'verified', display_order: 0 }],
        secondary_responsibilities: [], non_human_actor: null,
      } },
    })
    const onSave = vi.fn(async () => {})
    render(<BpmnEditDialog node={node} onSave={onSave} onClose={() => {}} />)
    fireEvent.change(screen.getByLabelText('Business role name'), { target: { value: 'Senior Invoice Reviewer' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save element' }))

    await waitFor(() => expect(onSave).toHaveBeenCalledWith(expect.objectContaining({
      actorBinding: expect.objectContaining({
        mapping_state: 'needs_review',
        source_reference: { kind: 'manual', locator: 'lane-editor', digest: null },
        primary_business_role: expect.objectContaining({ name: 'Senior Invoice Reviewer' }),
        application_roles: [expect.objectContaining({ mapping_state: 'needs_review' })],
      }),
    })))
  })

  it('preserves verified participant affiliation when a lane is saved unchanged', async () => {
    const sourceReference = {
      kind: 'linked_record' as const,
      locator: 'roles/invoice-reviewer',
      digest: `sha256:${'a'.repeat(64)}`,
    }
    const participantAffiliation = {
      participant_key: 'client-participant',
      participant_family: 'client_organisation',
      party_reference: { party_key: 'client-party', party_version_reference: '3', name: 'Example client' },
    }
    const node = makeBpmnNode({
      boardId: 'board', kind: 'bpmnLane', label: 'Invoice Approver', x: 0, y: 0,
      payload: { bpmn_actor_binding: {
        schema_version: 1, actor_kind: 'human', mapping_state: 'verified',
        source_reference: sourceReference,
        role_release: { release_key: 'platform-roles', version: 4, content_digest: `sha256:${'b'.repeat(64)}` },
        primary_business_role: { role_key: 'invoice-reviewer', role_version: 2, name: 'Invoice Reviewer' },
        application_roles: [], secondary_responsibilities: [], non_human_actor: null,
        participant_affiliation: participantAffiliation,
      } },
    })
    const onSave = vi.fn(async () => {})
    render(<BpmnEditDialog node={node} onSave={onSave} onClose={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: 'Save element' }))

    await waitFor(() => expect(onSave).toHaveBeenCalledWith(expect.objectContaining({
      actorBinding: expect.objectContaining({
        mapping_state: 'verified',
        source_reference: sourceReference,
        participant_affiliation: participantAffiliation,
      }),
    })))
  })

  it('records only the optional AI classification for an activity', async () => {
    const node = makeBpmnNode({
      boardId: 'board', kind: 'bpmnTask', label: 'Prepare requisition',
      x: 100, y: 100, payload: { bpmn_task_type: 'serviceTask' },
    })
    const onSave = vi.fn(async () => {})
    render(<BpmnEditDialog node={node} onSave={onSave} onClose={() => {}} />)

    expect(screen.queryByText('AI participation')).toBeNull()
    expect(screen.queryByLabelText('Capability key')).toBeNull()
    expect(screen.getByText('Name the business action only. Put deterministic or non-deterministic AI in Classification, not in the task name.')).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Deterministic' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Classification'), { target: { value: 'deterministic' } })
    expect(screen.queryByLabelText('Implementation state')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Save element' }))

    await waitFor(() => expect(onSave).toHaveBeenCalledWith(expect.objectContaining({
      agentBinding: { schema_version: 3, agent_classification: 'deterministic' },
    })))
  })

  it('reduces legacy AI metadata to its classification', async () => {
    const node = makeBpmnNode({
      boardId: 'board', kind: 'bpmnTask', label: 'Prepare requisition', x: 100, y: 100,
      payload: { bpmn_task_type: 'serviceTask', bpmn_agent_activity_binding: {
        schema_version: 2,
        participation_mode: 'delegated_executor',
        executor_kind: 'agent',
        mapping_state: 'verified',
        agent_capability: { capability_key: 'requisition-drafting-assistant', name: 'Requisition Drafting Assistant' },
        agent_release: { agent_key: 'requisition-agent', version: 3, digest: `sha256:${'a'.repeat(64)}` },
        accountable_business_role: { role_key: 'requester', role_version: 1, name: 'Requester' },
        business_role_relationship: 'assists',
        business_role_assumption: { mode: 'delegated-assistance', may_act_as_role: false, authority_inherited_from_role: false },
        application_role: { role_key: 'requester-app', name: 'Requester', role_version: 2, release_digest: `sha256:${'b'.repeat(64)}` },
        agent_classification: 'non-deterministic',
        authority_level: 'R1',
        permitted_action_keys: ['requisition.draft'],
        permitted_tool_keys: ['catalogue.read'],
        human_review_activity_id: 'Task_Confirm',
        manual_takeover_activity_id: 'Task_Confirm',
        failure_boundary_event_id: 'Boundary_AIUnavailable',
        input_references: ['business_need'],
        citation_classes: ['source_evidence'],
        output_reference: 'requisition_draft',
        evidence_required: true,
        unresolved_reasons: [],
      } },
    })
    const onSave = vi.fn(async () => {})
    render(<BpmnEditDialog node={node} onSave={onSave} onClose={() => {}} />)

    expect(screen.getByLabelText('Classification')).toHaveProperty('value', 'non-deterministic')
    expect(screen.queryByLabelText('Capability name')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Save element' }))

    await waitFor(() => expect(onSave).toHaveBeenCalledWith(expect.objectContaining({
      agentBinding: { schema_version: 3, agent_classification: 'non-deterministic' },
    })))
  })

  it('closes on Escape and returns focus to the invoking control', () => {
    const opener = document.createElement('button')
    opener.textContent = 'Edit task'
    document.body.appendChild(opener)
    opener.focus()
    const onClose = vi.fn()
    const node = makeBpmnNode({
      boardId: 'board', kind: 'bpmnTask', label: 'Review proposal',
      x: 100, y: 100, payload: { bpmn_task_type: 'userTask' },
    })
    const view = render(<BpmnEditDialog node={node} onSave={async () => {}} onClose={onClose} />)

    expect(screen.getByRole('heading', { name: 'Edit BPMN element' })).toHaveFocus()
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
    expect(onClose).toHaveBeenCalledOnce()

    view.unmount()
    expect(opener).toHaveFocus()
    opener.remove()
  })
})


it('saves a manual actor proposal with a warning when catalogue selection is required',async()=>{
  const node=makeBpmnNode({boardId:'board',kind:'bpmnLane',label:'Manual proposal',x:0,y:0,payload:{bpmn_actor_binding:{
    schema_version:1,actor_kind:'human',mapping_state:'draft',source_reference:{kind:'manual',locator:'lane-editor'},
    role_release:{release_key:'roles',version:1,content_digest:'sha256:'+'a'.repeat(64)},
    primary_business_role:{role_key:'reviewer',role_version:1,name:'Invoice Reviewer'},application_roles:[],secondary_responsibilities:[],
  }}})
  const onSave=vi.fn(async()=>{})
  render(<BpmnEditDialog node={node} definitionLibraryEnabled catalogueRoleBindingRequired onSave={onSave} onClose={()=>{}} />)
  expect(screen.getByRole('status').textContent).toContain('saved as a draft')
  fireEvent.click(screen.getByRole('button',{name:'Save element'}))
  await waitFor(()=>expect(onSave).toHaveBeenCalledWith(expect.objectContaining({actorBinding:expect.objectContaining({mapping_state:'needs_review'})})))
})


it('reopens an unfinished pool name without replacing it with a default label',()=>{
  const node=makeBpmnNode({boardId:'board',kind:'bpmnContainer',label:'Process',x:0,y:0,payload:{bpmn_participant_name:''}})
  render(<BpmnEditDialog node={node} target="pool" onSave={async()=>{}} onClose={()=>{}} />)
  expect(screen.getByLabelText('BPMN primary pool label')).toHaveValue('')
  expect(screen.getByRole('status')).toHaveTextContent('saved as a draft')
})


it('edits process lane meaning through the process dialog',async()=>{
  const node=makeBpmnNode({boardId:'board',kind:'bpmnContainer',label:'Process',x:0,y:0})
  const onSave=vi.fn(async()=>{})
  render(<BpmnEditDialog node={node} target="process" onSave={onSave} onClose={()=>{}} />)
  fireEvent.change(screen.getByLabelText('Process view'),{target:{value:'execution_detail'}})
  fireEvent.click(screen.getByRole('button',{name:'Save process'}))
  await waitFor(()=>expect(onSave).toHaveBeenCalledWith(expect.objectContaining({viewBinding:{schema_version:1,view_kind:'execution_detail',lane_basis:'execution_actor'}})))
})

it('can remove a process view setting without affecting the pool name',async()=>{
  const node=makeBpmnNode({boardId:'board',kind:'bpmnContainer',label:'Process',x:0,y:0,payload:{bpmn_participant_name:'Operations',
    bpmn_process_view_binding:{schema_version:1,view_kind:'execution_detail',lane_basis:'execution_actor'}}})
  const onSave=vi.fn(async()=>{})
  render(<BpmnEditDialog node={node} target="process" onSave={onSave} onClose={()=>{}} />)
  fireEvent.change(screen.getByLabelText('Process view'),{target:{value:''}})
  fireEvent.click(screen.getByRole('button',{name:'Save process'}))
  await waitFor(()=>expect(onSave).toHaveBeenCalledWith(expect.objectContaining({viewBinding:null})))
  expect(onSave.mock.calls[0][0]).not.toHaveProperty('participantName')
})
