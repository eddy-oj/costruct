import type { ModelObject, ModelObjectFolder } from './types'
import { compareExplorerEntries } from './explorerSort'

export const AESTHETIC_MODEL_OBJECT_TYPES = new Set([
  'line', 'arrow',
  'rect', 'circle', 'text', 'code', 'container', 'image', 'icon', 'combinedTimelineView',
])

export function isModelExplorerItem(item: ModelObject): boolean {
  const linkedRecord = item.metadata_values.linked_record
  const linkedRole = Boolean(item.object_type === 'linkedRecord' && linkedRecord && typeof linkedRecord === 'object'
    && ['business_role', 'application_role'].includes(String((linkedRecord as Record<string, unknown>).role_kind || ''))
  )
  return (item.object_type !== 'linkedRecord' || linkedRole) && item.object_type !== 'dbmlTableContract' && !AESTHETIC_MODEL_OBJECT_TYPES.has(item.object_type)
}

export function mergeModelObjectPages(...pages: Array<ModelObject[] | undefined>): ModelObject[] {
  const byId = new Map<string, ModelObject>()
  for (const page of pages) for (const item of page || []) byId.set(item.id, item)
  return [...byId.values()]
}

export interface ExplorerTimelineGroup {
  timeline: ModelObject
  activities: ModelObject[]
}

export interface ExplorerBpmnGroup {
  process: ModelObject
  elements: ModelObject[]
}

export interface ExplorerDbmlGroup {
  database: ModelObject
  tables: ModelObject[]
  groups: Array<{ group: ModelObject; tables: ModelObject[] }>
}

export interface ExplorerItems {
  timelines: ExplorerTimelineGroup[]
  bpmnProcesses: ExplorerBpmnGroup[]
  databases: ExplorerDbmlGroup[]
  definitions: Record<'catalogue_item' | 'business_role' | 'application_role', ModelObject[]>
  unavailableDefinitions: ModelObject[]
  unfiled: ModelObject[]
}

export function folderLockedModelObjectIds(items: ExplorerItems): Set<string> {
  const owned = [
    ...items.bpmnProcesses.flatMap(({ elements }) => elements.map((item) => item.id)),
    ...items.timelines.flatMap(({ activities }) => activities.map((item) => item.id)),
    ...items.databases.flatMap(({ tables, groups }) => [...tables.map((item) => item.id), ...groups.map(({ group }) => group.id)]),
  ]
  const owners = [
    ...items.bpmnProcesses.filter(({ elements }) => elements.length).map(({ process }) => process.id),
    ...items.timelines.filter(({ activities }) => activities.length).map(({ timeline }) => timeline.id),
    ...items.databases.filter(({ tables, groups }) => tables.length || groups.length).map(({ database }) => database.id),
  ]
  return new Set([...owned, ...owners])
}

function definitionProjection(item: ModelObject): { definition_kind?: string; available_for_new_placement?: boolean } | null {
  const value = item.metadata_values.definition_projection
  return value && typeof value === 'object' ? value as { definition_kind?: string; available_for_new_placement?: boolean } : null
}

function linkedRoleKind(item: ModelObject): 'business_role' | 'application_role' | null {
  const value = item.metadata_values.linked_record
  if (!value || typeof value !== 'object') return null
  const kind = String((value as Record<string, unknown>).role_kind || '')
  return kind === 'business_role' || kind === 'application_role' ? kind : null
}

export function modelObjectFolderDescendantIds(folders: ModelObjectFolder[], folderId: string): string[] {
  const childrenByParent = new Map<string, string[]>()
  for (const folder of folders) {
    if (!folder.parent_folder_id) continue
    childrenByParent.set(folder.parent_folder_id, [...(childrenByParent.get(folder.parent_folder_id) || []), folder.id])
  }
  const descendants: string[] = []
  const visited = new Set<string>([folderId])
  const pending = [...(childrenByParent.get(folderId) || [])]
  while (pending.length) {
    const candidateId = pending.pop()!
    if (visited.has(candidateId)) continue
    visited.add(candidateId)
    descendants.push(candidateId)
    pending.push(...(childrenByParent.get(candidateId) || []))
  }
  return descendants
}

const isBpmnItem = (item: ModelObject): boolean => item.object_type.startsWith('bpmn')

export function organizeExplorerItems(modelObjects: ModelObject[], folders: ModelObjectFolder[]): ExplorerItems {
  const explorerModelObjects = modelObjects.filter(isModelExplorerItem)
  const projectedDefinitions = explorerModelObjects.filter((item) => definitionProjection(item))
  const projectedDefinitionIds = new Set(projectedDefinitions.map((item) => item.id))
  const linkedRoles = explorerModelObjects.filter((item) => linkedRoleKind(item))
  const linkedRoleIds = new Set(linkedRoles.map((item) => item.id))
  const currentDefinitions = projectedDefinitions.filter((item) => definitionProjection(item)?.available_for_new_placement !== false)
  const knownFolderIds = new Set(folders.map((folder) => folder.id))
  const isManuallyFiled = (item: ModelObject) => Boolean(item.folder_id && knownFolderIds.has(item.folder_id))
  const unsortedActivities = explorerModelObjects.filter((item) => item.object_type === 'activity').sort(compareExplorerEntries)
  // BPMN children always belong to their process group. Filing a process and its
  // children in the same purpose folder must not turn tasks, lanes, gateways and
  // events into unexplained loose Explorer entries.
  const unsortedBpmnElements = explorerModelObjects.filter((item) => isBpmnItem(item) && item.object_type !== 'bpmnContainer').sort(compareExplorerEntries)
  const activitiesByTimeline = new Map<string, ModelObject[]>()
  for (const activity of unsortedActivities) for (const timelineId of activity.timeline_ids || []) {
    const entries = activitiesByTimeline.get(timelineId) || []
    entries.push(activity)
    activitiesByTimeline.set(timelineId, entries)
  }
  const bpmnElementsByProcess = new Map<string, ModelObject[]>()
  for (const element of unsortedBpmnElements) if (element.bpmn_process_model_object_id) {
    const entries = bpmnElementsByProcess.get(element.bpmn_process_model_object_id) || []
    entries.push(element)
    bpmnElementsByProcess.set(element.bpmn_process_model_object_id, entries)
  }

  const timelines = explorerModelObjects
    .filter((item) => item.object_type === 'timeline')
    .sort(compareExplorerEntries)
    .map((timeline) => {
      const timelineId = timeline.timeline_id
      return {
        timeline,
        activities: timelineId ? activitiesByTimeline.get(timelineId) || [] : [],
      }
    })

  const bpmnProcesses = explorerModelObjects
    .filter((item) => item.object_type === 'bpmnContainer')
    .sort(compareExplorerEntries)
    .map((process) => ({
      process,
      elements: bpmnElementsByProcess.get(process.id) || [],
    }))
  const groupedBpmnIds = new Set(bpmnProcesses.flatMap(({ process, elements }) => [process.id, ...elements.map((element) => element.id)]))
  const unsortedDbmlTables = explorerModelObjects.filter((item) => item.object_type === 'dbmlTable')
  const unsortedDbmlGroups = explorerModelObjects.filter((item) => item.object_type === 'dbmlTableGroup')
  const tablesByDatabase = new Map<string, ModelObject[]>()
  for (const table of unsortedDbmlTables) if (table.dbml_database_model_object_id) {
    const entries = tablesByDatabase.get(table.dbml_database_model_object_id) || []
    entries.push(table)
    tablesByDatabase.set(table.dbml_database_model_object_id, entries)
  }
  const groupsByDatabase = new Map<string, ModelObject[]>()
  for (const group of unsortedDbmlGroups) if (group.dbml_database_model_object_id) {
    const entries = groupsByDatabase.get(group.dbml_database_model_object_id) || []
    entries.push(group)
    groupsByDatabase.set(group.dbml_database_model_object_id, entries)
  }
  const databases = explorerModelObjects
    .filter((item) => item.object_type === 'dbmlDatabase')
    .map((database) => {
      const tables = tablesByDatabase.get(database.id) || []
      const groups = (groupsByDatabase.get(database.id) || [])
        .map((group) => ({ group, tables: tables.filter((table) => table.dbml_table_group_model_object_id === group.id) }))
      return { database, tables, groups }
    })
  const groupedDbmlIds = new Set(databases.flatMap(({ database, tables, groups }) => [database.id, ...groups.map(({ group }) => group.id), ...tables.map((table) => table.id)]))

  return {
    timelines,
    bpmnProcesses,
    databases,
    definitions: {
      catalogue_item: currentDefinitions.filter((item) => !isManuallyFiled(item) && definitionProjection(item)?.definition_kind === 'catalogue_item').sort(compareExplorerEntries),
      business_role: [...currentDefinitions.filter((item) => !isManuallyFiled(item) && definitionProjection(item)?.definition_kind === 'business_role'), ...linkedRoles.filter((item) => !isManuallyFiled(item) && linkedRoleKind(item) === 'business_role')].sort(compareExplorerEntries),
      application_role: [...currentDefinitions.filter((item) => !isManuallyFiled(item) && definitionProjection(item)?.definition_kind === 'application_role'), ...linkedRoles.filter((item) => !isManuallyFiled(item) && linkedRoleKind(item) === 'application_role')].sort(compareExplorerEntries),
    },
    unavailableDefinitions: projectedDefinitions.filter((item) => !isManuallyFiled(item) && definitionProjection(item)?.available_for_new_placement === false).sort(compareExplorerEntries),
    // Unsorted activities live only beneath timelines. Other unfiled model items
    // retain the existing flat Explorer placement unless they belong to a BPMN process.
    unfiled: explorerModelObjects.filter((item) => (
      item.object_type !== 'timeline'
      && item.object_type !== 'activity'
      && !groupedBpmnIds.has(item.id)
      && !groupedDbmlIds.has(item.id)
      && !projectedDefinitionIds.has(item.id)
      && !linkedRoleIds.has(item.id)
      && !isManuallyFiled(item)
    )).sort(compareExplorerEntries),
  }
}
