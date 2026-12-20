import { expect, test } from 'vitest'
import { atomicDbmlPatch } from './atomicPatch'
import { parseDbml } from './domain'

test('atomic patch carries Party rename, field notes, checks and relationships', async () => {
  const schema = await parseDbml(`Project Cell { database_type: 'postgres' }
Table public.business_entities {
  id uuid [pk]
}
Table public.parties {
  id uuid [pk]
  party_kind varchar [not null, note: 'Whether this Party is a person, organisation or group.']
  checks {
    \`party_kind IN ('person','organization','group')\` [name: 'party_kind_allowed']
  }
  Note: 'Business Explanation: Identifies a person, organisation or group.\\n\\nExample: Organisation: Aster Labs Ltd.\\n\\nTechnical Detail: Shares its ID with business_entities.'
}
Ref: public.parties.id > public.business_entities.id
`)
  const patch = atomicDbmlPatch(schema, {
    databaseNodeId: 'db', boardRevision: 7, databaseRevision: 3,
    tableRenames: { 'public.parties': 'party.parties' },
    exampleOverrides: { 'public.parties': [{ id: 'synthetic-party-1', values: {
      id: '01994900-0000-7000-8000-000000000200', party_kind: 'organization',
    } }] },
  })
  expect(patch.database_node_id).toBe('db')
  expect(patch.base_revision).toBe(7)
  expect(patch.tables[1]).toMatchObject({
    name: 'parties', rename_from: 'party.parties',
    columns: [expect.anything(), expect.objectContaining({ name: 'party_kind', not_null: true })],
    checks: [expect.objectContaining({ name: 'party_kind_allowed' })],
  })
  expect(patch.relationships[0]).toMatchObject({
    from_table: 'public.parties', to_table: 'public.business_entities', cardinality: 'many_to_one',
  })
  expect(patch.example_overrides?.['public.parties']).toEqual([{
    key: 'synthetic-party-1', values: {
      id: '01994900-0000-7000-8000-000000000200', party_kind: 'organization',
    },
  }])
})

test('atomic patch lets the server identify composite relationships by full endpoints', async () => {
  const schema = await parseDbml(`Project Cell { database_type: 'postgres' }
Table public.owners {
  boundary_id uuid [not null]
  id uuid [pk]
}
Table public.records {
  boundary_id uuid [not null]
  owner_id uuid
  reviewer_id uuid
}
Ref: public.records.(boundary_id, owner_id) > public.owners.(boundary_id, id)
Ref: public.records.(boundary_id, reviewer_id) > public.owners.(boundary_id, id)
`)
  const patch = atomicDbmlPatch(schema, {
    databaseNodeId: 'db', boardRevision: 7, databaseRevision: 3,
  })
  expect(patch.relationships).toHaveLength(2)
  expect(new Set(schema.relationships.map((relationship) => relationship.key)).size).toBe(2)
  expect(patch.relationships.every((relationship) => !('key' in relationship))).toBe(true)
  expect(patch.relationships.map((relationship) => relationship.from_columns)).toEqual([
    ['boundary_id', 'owner_id'], ['boundary_id', 'reviewer_id'],
  ])
})
