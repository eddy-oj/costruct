import { describe, expect, it } from 'vitest'
import { searchExplorerResources } from './explorerSearch'
import type { DatabaseInstance, DatabaseTable, ModelObject, ProjectUser } from './types'

const model = (id: string, name: string, objectType: string) => ({ id, name, object_type: objectType, metadata_values: {} } as ModelObject)
const instance = { id: 'instance-1', name: 'Reporting replica', database_name: 'warehouse', location: 'db.internal', engine: 'postgresql', environment: 'production' } as DatabaseInstance
const table = { schema_name: 'sales', table_name: 'orders', qualified_name: 'sales.orders', columns: [], primary_key: [] } as DatabaseTable
const user = { user_id: 'user-1', display_name: 'Ada Lovelace', email: 'ada@example.com', role: 'editor' } as ProjectUser

describe('Explorer search', () => {
  const input = {
    boards: [{ id: 'board-1', name: 'Quarterly plan' }],
    modelObjects: [model('item-1', 'Customer journey', 'item'), model('database-1', 'Warehouse model', 'dbmlDatabase'), model('table-1', 'sales.customers', 'dbmlTable')],
    projectUsers: [user],
    databaseInstances: [instance],
    instanceTables: { [instance.id]: { tables: [table] } },
  }

  it('searches every Explorer resource category', () => {
    expect(searchExplorerResources(input, 'quarterly', 20)[0]?.kind).toBe('board')
    expect(searchExplorerResources(input, 'ada', 20)[0]?.kind).toBe('projectUser')
    expect(searchExplorerResources(input, 'reporting', 20).map((result) => result.kind)).toEqual(['databaseInstance', 'databaseTable'])
    expect(searchExplorerResources(input, 'sales orders', 20)[0]?.kind).toBe('databaseTable')
    expect(searchExplorerResources(input, 'warehouse model', 20)[0]?.detail).toBe('Database model')
    expect(searchExplorerResources(input, 'sales customers', 20)[0]?.detail).toBe('Model table')
    expect(searchExplorerResources(input, 'customer journey', 20)[0]?.kind).toBe('item')
  })

  it('returns no results for a blank query and respects the limit', () => {
    expect(searchExplorerResources(input, '   ', 20)).toEqual([])
    expect(searchExplorerResources(input, 'database', 1)).toHaveLength(1)
  })
})
