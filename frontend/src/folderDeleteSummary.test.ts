import { describe, expect, it } from 'vitest'
import { folderDeleteErrorMessage, folderDeleteSummary, itemTypeCount } from './folderDeleteSummary'
import type { ModelObjectFolderDeletePreview } from './types'

const preview = (overrides: Partial<ModelObjectFolderDeletePreview> = {}): ModelObjectFolderDeletePreview => ({
  folder_id: 'folder', folder_name: 'Development', nested_folder_count: 1, item_count: 389,
  items_by_type: [
    { object_type: 'bpmnTask', count: 170 },
    { object_type: 'bpmnLane', count: 60 },
    { object_type: 'bpmnContainer', count: 8 },
    { object_type: 'bpmnCallActivity', count: 1 },
  ],
  bpmn_processes: [
    { id: 'p1', name: 'Develop and verify a module - Manual', boards: ['L2 - Develop and verify a platform module'], board_ids: ['b1'] },
    { id: 'p2', name: 'Unplaced process', boards: [], board_ids: [] },
  ],
  boards_affected: ['L2 - Develop and verify a platform module'],
  outside_item_count: 44,
  outside_items_by_type: [{ object_type: 'bpmnGroup', count: 42 }, { object_type: 'bpmnTask', count: 2 }],
  blocked: [],
  ...overrides,
})

describe('folder delete summary', () => {
  it('names each type with the right singular or plural', () => {
    expect(itemTypeCount('bpmnTask', 170)).toBe('170 tasks')
    expect(itemTypeCount('bpmnCallActivity', 1)).toBe('1 call activity')
    expect(itemTypeCount('bpmnContainer', 8)).toBe('8 BPMN processes')
    expect(itemTypeCount('somethingNew', 2)).toBe('2 other items')
  })

  it('tells the user everything a recursive delete removes, by type and by process', () => {
    const summary = folderDeleteSummary(preview())
    expect(summary.message).toBe('“Development” holds 389 items and 1 nested folder. Deleting its BPMN processes also removes 44 parts of them filed elsewhere. Choose whether to keep them or delete everything.')
    expect(summary.details).toEqual([
      { heading: 'Items', lines: ['170 tasks', '60 lanes', '8 BPMN processes', '1 call activity'] },
      { heading: 'Also removed with these processes (filed outside this folder)', lines: ['42 stage boxes', '2 tasks'] },
      {
        heading: 'BPMN processes removed from 1 board',
        lines: [
          'Develop and verify a module - Manual — on L2 - Develop and verify a platform module',
          'Unplaced process — not on any board',
        ],
      },
    ])
  })

  it('leaves out the process section when there are no BPMN processes', () => {
    const summary = folderDeleteSummary(preview({ item_count: 1, nested_folder_count: 0, items_by_type: [{ object_type: 'item', count: 1 }], bpmn_processes: [], boards_affected: [], outside_item_count: 0, outside_items_by_type: [] }))
    expect(summary.message).toBe('“Development” holds 1 item. Choose whether to keep them or delete everything.')
    expect(summary.details).toEqual([{ heading: 'Items', lines: ['1 item'] }])
  })
})

describe('folder delete errors', () => {
  it('explains known codes in plain English', () => {
    expect(folderDeleteErrorMessage(new Error('normative_graph_patch_required'))).toMatch(/only be removed with their process/)
    expect(folderDeleteErrorMessage(new Error('folder_contains_bpmn_elements_of_other_processes'))).toMatch(/filed in another folder/)
  })

  it('never shows a raw code, but keeps readable messages', () => {
    expect(folderDeleteErrorMessage(new Error('some_new_backend_code'))).toBe('Something went wrong, so nothing was deleted. Please try again.')
    expect(folderDeleteErrorMessage(new Error('Your pending canvas changes are kept.'))).toBe('Your pending canvas changes are kept.')
  })
})
