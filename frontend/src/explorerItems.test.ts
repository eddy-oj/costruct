import { describe, expect, it } from 'vitest'
import { folderLockedModelObjectIds, mergeModelObjectPages, modelObjectFolderDescendantIds, organizeExplorerItems } from './explorerItems'
import type { ModelObject, ModelObjectFolder } from './types'

const object = (overrides: Partial<ModelObject> & Pick<ModelObject, 'id' | 'object_type' | 'name'>): ModelObject => ({
  project_id: 'project-1', folder_id: null, metadata_values: {}, created_at: '', updated_at: '',
  ...overrides,
})

describe('organizeExplorerItems', () => {
  it('merges the ordinary catalogue page with projected definitions without duplicates', () => {
    const ordinary = object({ id: 'ordinary', object_type: 'item', name: 'Ordinary item' })
    const definition = object({ id: 'definition', object_type: 'role', name: 'Invoice Approver' })

    expect(mergeModelObjectPages([ordinary, definition], [definition])).toEqual([ordinary, definition])
  })

  it('nests unsorted activities beneath each corresponding timeline', () => {
    const result = organizeExplorerItems([
      object({ id: 'timeline-object-1', object_type: 'timeline', name: 'Delivery', timeline_id: 'timeline-1' }),
      object({ id: 'timeline-object-2', object_type: 'timeline', name: 'Launch', timeline_id: 'timeline-2' }),
      object({ id: 'activity-1', object_type: 'activity', name: 'Plan', timeline_ids: ['timeline-1'] }),
      object({ id: 'activity-2', object_type: 'activity', name: 'Review', timeline_ids: ['timeline-1', 'timeline-2'] }),
      object({ id: 'item-1', object_type: 'item', name: 'Database' }),
    ], [])

    expect(result.timelines.map((group) => [group.timeline.name, group.activities.map((item) => item.name)])).toEqual([
      ['Delivery', ['Plan', 'Review']],
      ['Launch', ['Review']],
    ])
    expect(result.unfiled.map((item) => item.name)).toEqual(['Database'])
  })

  it('keeps manually filed activities with their timeline', () => {
    const folders: ModelObjectFolder[] = [{ id: 'folder-1', project_id: 'project-1', parent_folder_id: null, name: 'My folder', sort_order: 0, created_at: '', updated_at: '' }]
    const result = organizeExplorerItems([
      object({ id: 'timeline-object-1', object_type: 'timeline', name: 'Delivery', timeline_id: 'timeline-1' }),
      object({ id: 'activity-1', object_type: 'activity', name: 'Filed task', timeline_ids: ['timeline-1'], folder_id: 'folder-1' }),
      object({ id: 'activity-2', object_type: 'activity', name: 'Unsorted task', timeline_ids: ['timeline-1'] }),
      object({ id: 'activity-3', object_type: 'activity', name: 'Orphan task', timeline_ids: [] }),
    ], folders)

    expect(result.timelines[0].activities.map((item) => item.name)).toEqual(['Filed task', 'Unsorted task'])
    expect(result.unfiled).toEqual([])
  })

  it('excludes presentation-only canvas primitives and connections', () => {
    const aestheticTypes = ['rect', 'circle', 'text', 'code', 'container', 'image', 'icon', 'line', 'arrow']
    const result = organizeExplorerItems([
      ...aestheticTypes.map((object_type) => object({ id: object_type, object_type, name: object_type })),
      object({ id: 'stock-item', object_type: 'item', name: 'Database' }),
      object({ id: 'bpmn-task', object_type: 'bpmnTask', name: 'Approve invoice' }),
    ], [])

    expect(result.unfiled.map((item) => item.name)).toEqual(['Approve invoice', 'Database'])
  })

  it('keeps durable database record links out of the Items catalogue', () => {
    const result = organizeExplorerItems([
      object({ id: 'item-1', object_type: 'item', name: 'Application' }),
      object({ id: 'record-1', object_type: 'linkedRecord', name: 'boards 42' }),
    ], [])

    expect(result.unfiled.map((item) => item.name)).toEqual(['Application'])
  })

  it('places saved database roles in the role dictionary sections', () => {
    const linkedRole = (id: string, name: string, role_kind: 'business_role' | 'application_role') => object({
      id, object_type: 'linkedRecord', name,
      metadata_values: { linked_record: { role_kind } },
    })
    const result = organizeExplorerItems([
      linkedRole('business-1', 'Invoice Approver', 'business_role'),
      linkedRole('application-1', 'AP Reviewer', 'application_role'),
    ], [])

    expect(result.definitions.business_role.map((item) => item.name)).toEqual(['Invoice Approver'])
    expect(result.definitions.application_role.map((item) => item.name)).toEqual(['AP Reviewer'])
    expect(result.unfiled).toEqual([])
  })

  it('groups current projected definitions and separates unavailable items', () => {
    const projected = (id: string, name: string, kind: 'catalogue_item' | 'business_role' | 'application_role', available: boolean) => object({
      id, object_type: kind === 'catalogue_item' ? 'item' : 'role', name,
      metadata_values: { definition_projection: { definition_kind: kind, available_for_new_placement: available } },
    })
    const result = organizeExplorerItems([
      projected('service', 'Accounts payable', 'catalogue_item', true),
      projected('business', 'Invoice Approver', 'business_role', true),
      projected('application', 'AP Reviewer', 'application_role', true),
      projected('withdrawn', 'Legacy Approver', 'business_role', false),
    ], [])

    expect(result.definitions.catalogue_item.map((item) => item.name)).toEqual(['Accounts payable'])
    expect(result.definitions.business_role.map((item) => item.name)).toEqual(['Invoice Approver'])
    expect(result.definitions.application_role.map((item) => item.name)).toEqual(['AP Reviewer'])
    expect(result.unavailableDefinitions.map((item) => item.name)).toEqual(['Legacy Approver'])
    expect(result.unfiled).toEqual([])
  })

  it('nests BPMN-only elements beneath their process object', () => {
    const result = organizeExplorerItems([
      object({ id: 'process-1', object_type: 'bpmnContainer', name: 'Purchase to pay', bpmn_process_model_object_id: 'process-1' }),
      object({ id: 'process-2', object_type: 'bpmnContainer', name: 'Order to cash', bpmn_process_model_object_id: 'process-2' }),
      object({ id: 'lane-1', object_type: 'bpmnLane', name: 'Accounts payable', bpmn_process_model_object_id: 'process-1' }),
      object({ id: 'task-1', object_type: 'bpmnTask', name: 'Approve invoice', bpmn_process_model_object_id: 'process-1' }),
      object({ id: 'event-1', object_type: 'bpmnEndEvent', name: 'Paid', bpmn_process_model_object_id: 'process-2' }),
      object({ id: 'stock-item', object_type: 'item', name: 'Database' }),
    ], [])

    expect(result.bpmnProcesses.map((group) => [group.process.name, group.elements.map((item) => item.name)])).toEqual([
      ['Order to cash', ['Paid']],
      ['Purchase to pay', ['Accounts payable', 'Approve invoice']],
    ])
    expect(result.unfiled.map((item) => item.name)).toEqual(['Database'])
  })

  it('keeps manually filed BPMN children with their process and leaves true orphans visible', () => {
    const folders: ModelObjectFolder[] = [{ id: 'folder-1', project_id: 'project-1', parent_folder_id: null, name: 'Controls', sort_order: 0, created_at: '', updated_at: '' }]
    const result = organizeExplorerItems([
      object({ id: 'process-1', object_type: 'bpmnContainer', name: 'Purchase to pay', bpmn_process_model_object_id: 'process-1' }),
      object({ id: 'filed-task', object_type: 'bpmnTask', name: 'Filed review', bpmn_process_model_object_id: 'process-1', folder_id: 'folder-1' }),
      object({ id: 'orphan-task', object_type: 'bpmnTask', name: 'Orphan review' }),
    ], folders)

    expect(result.bpmnProcesses[0].elements.map((item) => item.name)).toEqual(['Filed review'])
    expect(result.unfiled.map((item) => item.name)).toEqual(['Orphan review'])
    expect(folderLockedModelObjectIds(result)).toEqual(new Set(['process-1', 'filed-task']))
  })

  it('alphabetizes timeline folders and activities regardless of source order', () => {
    const result = organizeExplorerItems([
      object({ id: 'z', object_type: 'timeline', name: 'Zebra', timeline_id: 'timeline-z' }),
      object({ id: 'a', object_type: 'timeline', name: 'Alpha', timeline_id: 'timeline-a' }),
      object({ id: 'activity-2', object_type: 'activity', name: 'Step 10', timeline_ids: ['timeline-a'] }),
      object({ id: 'activity-1', object_type: 'activity', name: 'Step 2', timeline_ids: ['timeline-a'] }),
    ], [])

    expect(result.timelines.map((group) => group.timeline.name)).toEqual(['Alpha', 'Zebra'])
    expect(result.timelines[0].activities.map((item) => item.name)).toEqual(['Step 2', 'Step 10'])
  })

  it('nests DBML tables beneath their database', () => {
    const result = organizeExplorerItems([
      object({ id: 'database-1', object_type: 'dbmlDatabase', name: 'Orders' }),
      object({ id: 'table-1', object_type: 'dbmlTable', name: 'public.users', dbml_database_model_object_id: 'database-1' }),
      object({ id: 'table-2', object_type: 'dbmlTable', name: 'public.orders', dbml_database_model_object_id: 'database-1' }),
    ], [])

    expect(result.databases.map((group) => [group.database.name, group.tables.map((item) => item.name)])).toEqual([
      ['Orders', ['public.users', 'public.orders']],
    ])
    expect(result.unfiled).toEqual([])
  })

  it('nests DBML table groups and their member tables beneath the database', () => {
    const result = organizeExplorerItems([
      object({ id: 'database-1', object_type: 'dbmlDatabase', name: 'Orders' }),
      object({ id: 'group-1', object_type: 'dbmlTableGroup', name: 'Identity', dbml_database_model_object_id: 'database-1' }),
      object({ id: 'table-1', object_type: 'dbmlTable', name: 'public.users', dbml_database_model_object_id: 'database-1', dbml_table_group_model_object_id: 'group-1' }),
      object({ id: 'table-2', object_type: 'dbmlTable', name: 'public.audit', dbml_database_model_object_id: 'database-1' }),
    ], [])

    expect(result.databases[0].groups).toEqual([
      { group: expect.objectContaining({ id: 'group-1' }), tables: [expect.objectContaining({ id: 'table-1' })] },
    ])
    expect(result.databases[0].tables).toHaveLength(2)
    expect(result.unfiled).toEqual([])
  })
})

describe('modelObjectFolderDescendantIds', () => {
  it('returns the complete nested subtree without looping over malformed cycles', () => {
    const folder = (id: string, parent_folder_id: string | null): ModelObjectFolder => ({
      id, project_id: 'project-1', parent_folder_id, name: id, sort_order: 0, created_at: '', updated_at: '',
    })
    expect(modelObjectFolderDescendantIds([
      folder('root', null), folder('child', 'root'), folder('grandchild', 'child'), folder('other', null),
    ], 'root')).toEqual(expect.arrayContaining(['child', 'grandchild']))
    expect(modelObjectFolderDescendantIds([folder('a', 'b'), folder('b', 'a')], 'a')).toEqual(['b'])
  })
})
