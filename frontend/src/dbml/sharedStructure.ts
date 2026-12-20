export type SharedStructureMode = 'enforced' | 'independent'
export type SharedDataRole = 'unspecified' | 'authoritative' | 'read_only_copy'

export interface SharedStructureDifference {
  path: string
  source: unknown
  target: unknown
}

export interface SharedStructureMember {
  tableId: string
  name?: string
  databaseId?: string
  mode: SharedStructureMode
  dataRole: SharedDataRole
  status: 'aligned' | 'drift' | 'missing'
  differences: SharedStructureDifference[]
  boardRevision?: number
  databaseRevision?: number
  structure?: Record<string, unknown>
}

export interface SharedStructureContract {
  contractId: string
  revision: number
  source: {
    tableId: string
    name?: string
    databaseId?: string
    boardRevision?: number
    databaseRevision?: number
    status?: string
    structure?: Record<string, unknown>
  }
  sourceDataRole: SharedDataRole
  members: SharedStructureMember[]
}

export interface SharedStructureAudit {
  projectId: string
  contracts: SharedStructureContract[]
}

export interface SharedStructureReview {
  contractId: string
  contractRevision: number
  source: SharedStructureContract['source']
  members: Array<Pick<SharedStructureMember, 'tableId' | 'name' | 'databaseId' | 'mode' | 'dataRole' | 'differences' | 'boardRevision' | 'databaseRevision'> & { willChange: boolean }>
  applied?: boolean
  changedDatabases?: string[]
}

export interface SharedStructureSetupTarget {
  table_id?: string
  database_model_object_id?: string
  schema_name?: string
  name?: string
  mode: SharedStructureMode
  align?: boolean
  data_role: SharedDataRole
}

export interface SharedStructureSetupReview {
  contractId: string | null
  contractRevision: number | null
  source: SharedStructureContract['source']
  targets: Array<{
    key: string
    tableId: string | null
    name: string
    databaseId: string
    databaseNodeId: string
    mode: SharedStructureMode
    dataRole: SharedDataRole
    status: 'in_sync' | 'different'
    differences: SharedStructureDifference[]
    willChange: boolean
    isCopy: boolean
    boardRevision: number
    databaseRevision: number
  }>
  affectedDatabases: string[]
  checkedDatabases: Record<string, { board_revision: number; database_revision: number }>
  applied?: boolean
  changedDatabases?: string[]
}

export function contractForTable(audit: SharedStructureAudit | null, tableId: string) {
  return audit?.contracts.find((contract) => contract.source.tableId === tableId || contract.members.some((member) => member.tableId === tableId))
}

export function sharedStructureNodeStatuses(audit: SharedStructureAudit | null, nodes: Array<{ id: string; node_type: string; model_object_id?: string | null }>) {
  const byTableId = new Map<string, 'source' | 'enforced' | 'independent' | 'drift'>()
  for (const contract of audit?.contracts || []) {
    byTableId.set(contract.source.tableId, 'source')
    for (const member of contract.members) byTableId.set(member.tableId, member.status === 'drift' ? 'drift' : member.mode)
  }
  return Object.fromEntries(nodes.flatMap((node) => {
    const status = node.node_type === 'dbmlTable' && node.model_object_id ? byTableId.get(node.model_object_id) : undefined
    return status ? [[node.id, status]] : []
  }))
}

export function checkedSharedStructureRequest(request: Record<string, unknown>, review: SharedStructureReview) {
  return {
    ...request,
    checked_source: {
      board_revision: review.source.boardRevision,
      database_revision: review.source.databaseRevision,
    },
    checked_members: Object.fromEntries(review.members.map((member) => [member.tableId, {
      board_revision: member.boardRevision,
      database_revision: member.databaseRevision,
    }])),
  }
}
