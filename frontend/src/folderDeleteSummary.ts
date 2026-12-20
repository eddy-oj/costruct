import type { ModelObjectFolderDeletePreview } from './types'
import type { DialogDetailSection } from './dialogs/DialogProvider'

/** Singular and plural names for the item types a folder can hold. */
const ITEM_TYPE_NAMES: Record<string, [string, string]> = {
  bpmnContainer: ['BPMN process', 'BPMN processes'],
  bpmnPool: ['pool', 'pools'],
  bpmnLane: ['lane', 'lanes'],
  bpmnTask: ['task', 'tasks'],
  bpmnSubProcess: ['sub-process', 'sub-processes'],
  bpmnCallActivity: ['call activity', 'call activities'],
  bpmnGateway: ['gateway', 'gateways'],
  bpmnStartEvent: ['start event', 'start events'],
  bpmnIntermediateEvent: ['intermediate event', 'intermediate events'],
  bpmnBoundaryEvent: ['boundary event', 'boundary events'],
  bpmnEndEvent: ['end event', 'end events'],
  bpmnDataObject: ['data object', 'data objects'],
  bpmnDataStore: ['data store', 'data stores'],
  bpmnAnnotation: ['annotation', 'annotations'],
  bpmnGroup: ['stage box', 'stage boxes'],
  arrow: ['connector', 'connectors'],
  timeline: ['timeline', 'timelines'],
  activity: ['activity', 'activities'],
  dbmlDatabase: ['database model', 'database models'],
  dbmlTable: ['table', 'tables'],
  dbmlTableGroup: ['table group', 'table groups'],
  linkedRecord: ['linked record', 'linked records'],
  role: ['role', 'roles'],
  item: ['item', 'items'],
}

export function itemTypeCount(objectType: string, count: number): string {
  const [singular, plural] = ITEM_TYPE_NAMES[objectType] || ['other item', 'other items']
  return `${count} ${count === 1 ? singular : plural}`
}

const plural = (count: number, singular: string, many: string) => `${count} ${count === 1 ? singular : many}`

/** Dialog wording for a recursive folder delete, so the user sees exactly what goes. */
export function folderDeleteSummary(preview: ModelObjectFolderDeletePreview): { message: string; details: DialogDetailSection[] } {
  const parts = [plural(preview.item_count, 'item', 'items')]
  if (preview.nested_folder_count) parts.push(plural(preview.nested_folder_count, 'nested folder', 'nested folders'))
  const outside = preview.outside_item_count
    ? ` Deleting its BPMN processes also removes ${plural(preview.outside_item_count, 'part', 'parts')} of them filed elsewhere.`
    : ''
  const details: DialogDetailSection[] = []
  if (preview.items_by_type.length) {
    details.push({ heading: 'Items', lines: preview.items_by_type.map((entry) => itemTypeCount(entry.object_type, entry.count)) })
  }
  if (preview.outside_items_by_type.length) {
    details.push({
      heading: 'Also removed with these processes (filed outside this folder)',
      lines: preview.outside_items_by_type.map((entry) => itemTypeCount(entry.object_type, entry.count)),
    })
  }
  if (preview.bpmn_processes.length) {
    details.push({
      heading: `BPMN processes removed from ${plural(preview.boards_affected.length, 'board', 'boards')}`,
      lines: preview.bpmn_processes.map((process) => process.boards.length ? `${process.name} — on ${process.boards.join(', ')}` : `${process.name} — not on any board`),
    })
  }
  return {
    message: `“${preview.folder_name}” holds ${parts.join(' and ')}.${outside} Choose whether to keep them or delete everything.`,
    details,
  }
}

/** Plain-English reasons a folder could not be deleted. */
export function folderDeleteErrorMessage(error: unknown): string {
  const code = error instanceof Error ? error.message : String(error || '')
  switch (code) {
    case 'folder_contains_bpmn_elements_of_other_processes':
      return 'This folder holds parts of BPMN processes that are filed in another folder. Delete or move those processes first.'
    case 'normative_graph_patch_required':
      return 'This folder holds BPMN process parts that can only be removed with their process. Delete the process from its board, or delete the folder that holds the process.'
    case 'source_managed_item':
      return 'This folder holds items managed by a connected source. Remove them from the source instead.'
    case 'folder_board_in_use':
      return 'Another editor has a board in this folder open. Ask them to leave it, then try again.'
    case 'folder_delete_access_denied':
      return 'You need edit access to every affected board and nested folder.'
    case 'board_state_changed':
      return 'A board changed while deleting. Nothing was deleted — please try again.'
    default:
      // Machine codes are not explanations; anything else is already prose.
      return /^[a-z0-9_]+$/.test(code) || !code ? 'Something went wrong, so nothing was deleted. Please try again.' : code
  }
}
