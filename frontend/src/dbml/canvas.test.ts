import { describe, expect, it } from 'vitest'
import type { BoardDocument } from '../types'
import { diffBoards } from '../canvas/engine/diff'
import { createCanvasStore } from '../canvas/engine/store'
import { dbmlDatabaseLayoutMode, autoLayoutDbml, buildDbmlCanvasGraph, createDbmlDatabaseNode } from './canvas'
import { parseDbml, setDbmlTableGroup } from './domain'

const board = (): BoardDocument => ({
  id: 'board', name: 'Data model', revision: 0,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1200, panX: 0, panY: 0, yaw: 0 },
  layers: [], nodes: {}, edges: {}, order: [],
})

describe('DBML canvas projection', () => {
  it('creates managed table children and relationship edges beneath a database container', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Orders', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    expect(database.payload.dbmlShowMetadataTags).toBe(true)
    document.nodes[database.id] = database
    document.order.push(database.id)
    const schema = await parseDbml('Table users { id int [pk] }\nTable orders { id int [pk]\n user_id int }\nRef: orders.user_id > users.id')
    const graph = buildDbmlCanvasGraph({ board: document, database, schema, content: 'schema' })

    expect(graph.nodes).toHaveLength(2)
    expect(graph.nodes.every((node) => node.parent_node_id === database.id)).toBe(true)
    expect(graph.edges).toHaveLength(1)
    expect(graph.edges[0]).toMatchObject({ routing: 'smoothstep', style: { animated: false, dbmlRelationship: true, dbmlDatabaseId: database.id } })
    expect(graph.databasePatch.payload).toMatchObject({ dbmlTableCount: 2, dbmlRelationshipCount: 1 })
  })

  it('omits cached native versions from a database schema update', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Client Cell', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    database.payload.dbmlVersions = Array.from({ length: 7 }, (_, index) => ({
      id: `version-${index}`, sequence: index + 1, content: 'x'.repeat(100_000),
    }))
    document.nodes[database.id] = database
    document.order.push(database.id)
    const source = Array.from({ length: 57 }, (_, index) => `Table table_${index} { id int [pk] }`).join('\n')
    const schema = await parseDbml(`${source}\n// A one-sentence schema note.`)
    const graph = buildDbmlCanvasGraph({ board: document, database, schema, content: `${source}\n// A one-sentence schema note.` })
    expect(graph.databasePatch.payload).not.toHaveProperty('dbmlVersions')
    const store = createCanvasStore(structuredClone(document))
    store.actions.replaceDbmlGraph(database.id, graph.databasePatch, graph.nodes, graph.edges)
    const operations = diffBoards(document, store.doc.board)
    const rootUpdate = operations.find((operation) => operation.id === database.id)
    const payloadPatch = rootUpdate?.data?.payload_patch as { set?: Record<string, unknown>; unset?: string[] } | undefined
    expect(payloadPatch?.set).not.toHaveProperty('dbmlVersions')
    expect(payloadPatch?.unset).toContain('dbmlVersions')
    expect(new TextEncoder().encode(JSON.stringify(operations)).byteLength).toBeLessThan(512 * 1024)
    expect(database.payload.dbmlVersions).toHaveLength(7) // Projection does not mutate the source snapshot.
  })

  it('atomically replaces the database-managed graph and supports schema auto layout', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Orders', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    document.nodes[database.id] = database
    document.order.push(database.id)
    const store = createCanvasStore(document)
    const first = buildDbmlCanvasGraph({ board: store.doc.board, database, schema: await parseDbml('Table users { id int [pk] }'), content: 'first' })
    store.actions.replaceDbmlGraph(database.id, first.databasePatch, first.nodes, first.edges)
    const originalTableId = first.nodes[0].id

    const second = buildDbmlCanvasGraph({ board: store.doc.board, database: store.doc.board.nodes[database.id], schema: await parseDbml('Table users { id int [pk]\n email varchar }\nTable teams { id int [pk] }'), content: 'second' })
    store.actions.replaceDbmlGraph(database.id, second.databasePatch, second.nodes, second.edges)

    expect(Object.values(store.doc.board.nodes).filter((node) => node.node_type === 'dbmlTable')).toHaveLength(2)
    expect(store.doc.board.nodes[originalTableId].payload.dbmlColumns).toHaveLength(2)
    const tables = Object.values(store.doc.board.nodes).filter((node) => node.node_type === 'dbmlTable')
    store.doc.board.edges['manual-dbml-route'] = {
      id: 'manual-dbml-route', board_id: document.id, source_node_id: tables[0].id, target_node_id: tables[1].id,
      source: { port: 'bottom', offset: 0.25 }, target: { port: 'top', offset: 0.75 },
      waypoints: [{ x: 40, y: 60 }], routing: 'smoothstep',
      style: { dbmlRelationship: true, dbmlDatabaseId: database.id, manualRoute: true },
      label: '', directed: true, rewirable: false, sort_order: store.doc.board.order.length, revision: 0,
    }
    store.doc.board.order.push('manual-dbml-route')
    store.actions.updateEdge('manual-dbml-route', {
      waypoints: [{ x: 80, y: 90 }],
      style: { ...store.doc.board.edges['manual-dbml-route'].style, manualRoute: true },
    })
    expect(store.doc.board.edges['manual-dbml-route'].waypoints).toEqual([{ x: 80, y: 90 }])
    expect(store.actions.autoLayoutDbml(database.id)).toBe(true)
    expect(store.doc.board.edges['manual-dbml-route']).toMatchObject({
      source: { port: 'bottom', offset: 0.5 }, target: { port: 'top', offset: 0.5 }, waypoints: [],
    })
    expect(store.doc.board.edges['manual-dbml-route'].style.manualRoute).toBeUndefined()
    expect(store.actions.canUndo()).toBe(true)
  })

  it('projects table groups as managed containers and retains advanced table metadata', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Orders', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    document.nodes[database.id] = database
    document.order.push(database.id)
    const schema = await parseDbml(`
      TablePartial audit { created_at timestamp [not null] }
      Table users [headercolor: #123456] {
        id int [pk, check: \`id > 0\`]
        ~audit
        indexes { created_at [name: 'created_idx'] }
      }
      Table teams { id int [pk] }
      TableGroup identity [color: #334455] { users\n teams }
    `)
    const graph = buildDbmlCanvasGraph({ board: document, database, schema, content: 'advanced' })
    const group = graph.nodes.find((node) => node.node_type === 'dbmlTableGroup')
    const users = graph.nodes.find((node) => node.payload.dbmlQualifiedName === 'public.users')

    expect(group).toMatchObject({
      parent_node_id: database.id,
      payload: { dbmlGroupName: 'identity', dbmlTableNames: ['public.users', 'public.teams'] },
    })
    expect(graph.nodes.filter((node) => node.node_type === 'dbmlTable').every((node) => node.parent_node_id === group?.id)).toBe(true)
    expect(users?.payload).toMatchObject({
      dbmlHeaderColor: '#123456',
      dbmlPartialNames: ['audit'],
      dbmlIndexes: [expect.objectContaining({ name: 'created_idx' })],
    })
    expect(graph.databasePatch.payload).toMatchObject({ dbmlTableGroups: [expect.objectContaining({ name: 'identity' })] })
  })

  it('preserves table and relationship identities across reviewed renames', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Orders', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    document.nodes[database.id] = database
    document.order.push(database.id)
    const store = createCanvasStore(document)
    const before = buildDbmlCanvasGraph({
      board: store.doc.board, database,
      schema: await parseDbml('Table customers { id bigint [pk] }\nTable orders { customer_id bigint }\nRef: orders.customer_id > customers.id'),
      content: 'before',
    })
    before.nodes.find((node) => node.payload.dbmlQualifiedName === 'public.customers')!.payload.dbmlExampleRows = [{ id: 'row-1', values: { id: '1' } }]
    store.actions.replaceDbmlGraph(database.id, before.databasePatch, before.nodes, before.edges)
    const customerId = before.nodes.find((node) => node.payload.dbmlQualifiedName === 'public.customers')!.id
    const relationshipId = before.edges[0].id
    store.actions.updateEdge(relationshipId, {
      source: { port: 'bottom', offset: 0.25 }, target: { port: 'top', offset: 0.75 },
      waypoints: [{ x: 320, y: 210 }], style: { ...store.doc.board.edges[relationshipId].style, manualRoute: true },
    })

    const after = buildDbmlCanvasGraph({
      board: store.doc.board, database: store.doc.board.nodes[database.id],
      schema: await parseDbml('Table accounts { id bigint [pk] }\nTable orders { customer_id bigint }\nRef: orders.customer_id > accounts.id'),
      content: 'after', tableRenames: { 'public.accounts': 'public.customers' },
    })
    const account = after.nodes.find((node) => node.payload.dbmlQualifiedName === 'public.accounts')!
    expect(account.id).toBe(customerId)
    expect(account.payload.dbmlExampleRows).toEqual([{ id: 'row-1', values: { id: '1' } }])
    expect(after.edges[0].id).toBe(relationshipId)
    expect(after.edges[0]).toMatchObject({
      source: { port: 'bottom', offset: 0.25 }, target: { port: 'top', offset: 0.75 },
      waypoints: [{ x: 320, y: 210 }], style: { manualRoute: true },
    })
  })

  it('preserves an explicit animation override when rebuilding a DBML relationship', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Orders', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    document.nodes[database.id] = database
    document.order.push(database.id)
    const schema = await parseDbml('Table users { id int [pk] }\nTable orders { user_id int }\nRef: orders.user_id > users.id')
    const first = buildDbmlCanvasGraph({ board: document, database, schema, content: 'first' })
    document.edges[first.edges[0].id] = { ...first.edges[0], style: { ...first.edges[0].style, animated: true } }

    const rebuilt = buildDbmlCanvasGraph({ board: document, database, schema, content: 'second' })

    expect(rebuilt.edges[0].id).toBe(first.edges[0].id)
    expect(rebuilt.edges[0].style.animated).toBe(true)
  })

  it('includes every composite foreign-key column in the generated relationship label', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Orders', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    document.nodes[database.id] = database
    document.order.push(database.id)
    const schema = await parseDbml(`
      Table users { tenant_id int
        id int
        indexes { (tenant_id, id) [pk] }
      }
      Table orders { tenant_id int
        user_id int
      }
      Ref: orders.(tenant_id, user_id) > users.(tenant_id, id)
    `)

    const graph = buildDbmlCanvasGraph({ board: document, database, schema, content: 'composite' })

    expect(graph.edges).toHaveLength(1)
    expect(graph.edges[0]).toMatchObject({
      label: 'tenant_id, user_id → tenant_id, id',
      style: {
        dbmlFromColumns: ['tenant_id', 'user_id'],
        dbmlToColumns: ['tenant_id', 'id'],
      },
    })
  })

  it('keeps empty groups visible and preserves their identity across a rename', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Orders', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    document.nodes[database.id] = database
    document.order.push(database.id)
    const before = buildDbmlCanvasGraph({
      board: document,
      database,
      schema: await parseDbml('Table users { id int [pk] }\nTableGroup identity { }'),
      content: 'before',
    })
    const originalGroup = before.nodes.find((node) => node.node_type === 'dbmlTableGroup')!
    originalGroup.model_object_id = 'group-model-object'
    originalGroup.style = { ...originalGroup.style, fillOpacity: .27, headerFill: '#224466' }
    expect(originalGroup).toBeTruthy()
    expect(originalGroup.payload.dbmlTableNames).toEqual([])
    document.nodes = Object.fromEntries([database, ...before.nodes].map((node) => [node.id, node]))

    const after = buildDbmlCanvasGraph({
      board: document,
      database,
      schema: await parseDbml('Table users { id int [pk] }\nTableGroup accounts { }'),
      content: 'after',
      groupRenames: { 'public.accounts': 'public.identity' },
    })

    expect(after.nodes.find((node) => node.node_type === 'dbmlTableGroup')).toMatchObject({
      id: originalGroup.id,
      model_object_id: 'group-model-object',
      style: { fillOpacity: .27, headerFill: '#224466' },
      payload: { dbmlGroupName: 'accounts' },
    })
  })

  it('packs table groups into independent non-overlapping auto-layout sections', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Orders', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    document.nodes[database.id] = database
    document.order.push(database.id)
    const content = `
      Table users { id int [pk] }
      Table teams { id int [pk] }
      Table orders { id int [pk] }
      Table invoices { id int [pk] }
      TableGroup identity { users\n teams }
      TableGroup commerce { orders\n invoices }
    `
    const graph = buildDbmlCanvasGraph({ board: document, database, schema: await parseDbml(content), content })
    graph.nodes.forEach((node) => { document.nodes[node.id] = node })
    const layout = autoLayoutDbml(document, database.id)!
    const groupPatches = layout.patches.filter((patch) => document.nodes[patch.id].node_type === 'dbmlTableGroup')

    expect(groupPatches).toHaveLength(2)
    const [first, second] = groupPatches.sort((left, right) => left.y - right.y)
    expect(first.y).toBe(second.y)
    expect(first.x + first.width!).toBeLessThan(second.x)
  })

  it('places at most four balanced table groups per row with uneven group heights', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Grouped', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    document.nodes[database.id] = database
    const content = `Table a { id int [pk]\n name varchar\n description text }
Table b { id int [pk] }
Table c { id int [pk] }
Table d { id int [pk] }
Table e { id int [pk] }
TableGroup first { a }
TableGroup second { b }
TableGroup third { c }
TableGroup fourth { d }
TableGroup fifth { e }`
    const graph = buildDbmlCanvasGraph({ board: document, database, schema: await parseDbml(content), content })
    graph.nodes.forEach((node) => { document.nodes[node.id] = node })
    const layout = autoLayoutDbml(document, database.id, 'balanced')!
    const groups = layout.patches.filter((patch) => document.nodes[patch.id].node_type === 'dbmlTableGroup')
      .sort((a, b) => String(document.nodes[a.id].payload.dbmlGroupName).localeCompare(String(document.nodes[b.id].payload.dbmlGroupName)))
    const firstRow = groups.filter((group) => group.y === Math.min(...groups.map((item) => item.y))).sort((a, b) => a.x - b.x)
    expect(firstRow).toHaveLength(4)
    expect(new Set(firstRow.map((group) => group.x)).size).toBe(4)
    const secondRow = groups.find((group) => !firstRow.includes(group))!
    expect(secondRow.y).toBeGreaterThan(Math.max(...firstRow.map((group) => group.y + group.height!)))
    expect(layout.width).toBeGreaterThanOrEqual(Math.max(...groups.map((group) => group.x + group.width! - database.x + 24)))
  })

  it('offers a five-across wide layout and remembers it as one undoable database choice', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Wide', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    document.nodes[database.id] = database
    document.order.push(database.id)
    const store = createCanvasStore(document)
    const content = ['a', 'b', 'c', 'd', 'e', 'f'].map((name) => `Table ${name} { id int [pk] }`).join('\n')
    const graph = buildDbmlCanvasGraph({ board: store.doc.board, database, schema: await parseDbml(content), content })
    store.actions.replaceDbmlGraph(database.id, graph.databasePatch, graph.nodes, graph.edges)
    const balanced = autoLayoutDbml(store.doc.board, database.id, 'balanced')!
    expect(store.actions.autoLayoutDbml(database.id, 'wide')).toBe(true)
    const tables = Object.values(store.doc.board.nodes).filter((node) => node.node_type === 'dbmlTable').sort((a, b) => String(a.payload.dbmlQualifiedName).localeCompare(String(b.payload.dbmlQualifiedName)))
    expect(new Set(tables.slice(0, 5).map((node) => node.x)).size).toBe(5)
    expect(new Set(tables.slice(0, 5).map((node) => node.y)).size).toBe(1)
    expect(tables[5].y).toBeGreaterThan(tables[0].y)
    expect(store.doc.board.nodes[database.id].width).toBeGreaterThan(balanced.width)
    expect(store.doc.board.nodes[database.id].style.dbmlLayoutMode).toBe('wide')
    store.actions.undo()
    expect(dbmlDatabaseLayoutMode(store.doc.board.nodes[database.id])).toBe('balanced')
  })

  it('places referencing tables left of their targets and groups cycles deterministically', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Flow', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    document.nodes[database.id] = database
    const content = `Table a { id int [pk]\n b_id int }
Table b { id int [pk]\n c_id int }
Table c { id int [pk] }
Ref: a.b_id > b.id
Ref: b.c_id > c.id`
    const graph = buildDbmlCanvasGraph({ board: document, database, schema: await parseDbml(content), content })
    graph.nodes.forEach((node) => { document.nodes[node.id] = node })
    graph.edges.forEach((edge) => { document.edges[edge.id] = edge })
    const layout = autoLayoutDbml(document, database.id, 'dependency')!
    const x = (name: string) => layout.patches.find((patch) => document.nodes[patch.id].payload.dbmlQualifiedName === `public.${name}`)!.x
    expect(x('a')).toBeLessThan(x('b'))
    expect(x('b')).toBeLessThan(x('c'))
    document.edges[graph.edges[1].id].source_node_id = graph.nodes.find((node) => node.payload.dbmlQualifiedName === 'public.b')!.id
    document.edges[graph.edges[1].id].target_node_id = graph.nodes.find((node) => node.payload.dbmlQualifiedName === 'public.a')!.id
    const cycleLayout = autoLayoutDbml(document, database.id, 'dependency')!
    expect(cycleLayout.patches).toHaveLength(3)
    const cycleX = (name: string) => cycleLayout.patches.find((patch) => document.nodes[patch.id].payload.dbmlQualifiedName === `public.${name}`)!.x
    expect(cycleX('a')).toBe(cycleX('b'))
    expect(cycleLayout.width).toBeGreaterThanOrEqual(database.width)
  })

  it('keeps legacy relationship layouts readable and produces deterministic large force and centrality layouts', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Actual scale', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    document.nodes[database.id] = database
    const tables = Array.from({ length: 100 }, (_, index) => `Table t_${index} { id int [pk]\n parent_id int }`)
    const relationships = [
      ...Array.from({ length: 99 }, (_, index) => `Ref: t_${index + 1}.parent_id > t_${index}.id`),
      ...Array.from({ length: 38 }, (_, index) => `Ref: t_${index + 2}.id > t_0.id`),
    ]
    const content = [...tables, ...relationships].join('\n')
    const graph = buildDbmlCanvasGraph({ board: document, database, schema: await parseDbml(content), content })
    graph.nodes.forEach((node) => { document.nodes[node.id] = node })
    graph.edges.forEach((edge) => { document.edges[edge.id] = edge })
    database.style.dbmlLayoutMode = 'relationships'
    expect(dbmlDatabaseLayoutMode(database)).toBe('dependency')
    const locked = graph.nodes.find((node) => node.payload.dbmlQualifiedName === 'public.t_50')!
    locked.locked = true
    const lockedPosition = { x: locked.x, y: locked.y }

    const force = autoLayoutDbml(document, database.id, 'force')!
    expect(autoLayoutDbml(document, database.id, 'force')).toEqual(force)
    expect(force.patches.find((patch) => patch.id === locked.id)).toMatchObject(lockedPosition)
    const tablePatches = force.patches.filter((patch) => document.nodes[patch.id]?.node_type === 'dbmlTable')
    for (let left = 0; left < tablePatches.length; left += 1) for (let right = left + 1; right < tablePatches.length; right += 1) {
      const a = tablePatches[left], b = tablePatches[right]
      const an = document.nodes[a.id], bn = document.nodes[b.id]
      expect(a.x + an.width <= b.x || b.x + bn.width <= a.x || a.y + an.height <= b.y || b.y + bn.height <= a.y).toBe(true)
    }
    const centrality = autoLayoutDbml(document, database.id, 'centrality')!
    expect(autoLayoutDbml(document, database.id, 'centrality')).toEqual(centrality)
    expect(centrality.patches).toHaveLength(100)
  })

  it('keeps groups together and routes movable sections around locked tables', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Grouped', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    document.nodes[database.id] = database
    const store = createCanvasStore(document)
    const content = `Table a { id int [pk] }
Table b { id int [pk] }
Table c { id int [pk] }
TableGroup grouped { a\n b }`
    const graph = buildDbmlCanvasGraph({ board: store.doc.board, database, schema: await parseDbml(content), content })
    store.actions.replaceDbmlGraph(database.id, graph.databasePatch, graph.nodes, graph.edges)
    const group = Object.values(store.doc.board.nodes).find((node) => node.node_type === 'dbmlTableGroup')!
    const locked = Object.values(store.doc.board.nodes).find((node) => node.payload.dbmlQualifiedName === 'public.c')!
    locked.x = group.x
    locked.y = group.y
    locked.locked = true
    const before = { x: locked.x, y: locked.y }
    expect(store.actions.autoLayoutDbml(database.id, 'wide')).toBe(true)
    expect({ x: locked.x, y: locked.y }).toEqual(before)
    expect(group.y).toBeGreaterThanOrEqual(locked.y + locked.height)
    const members = Object.values(store.doc.board.nodes).filter((node) => node.parent_node_id === group.id)
    expect(members).toHaveLength(2)
    expect(members.every((node) => node.x >= group.x && node.y >= group.y && node.x + node.width <= group.x + group.width && node.y + node.height <= group.y + group.height)).toBe(true)
    expect(store.doc.board.nodes[database.id].height).toBeGreaterThanOrEqual(group.y + group.height - database.y)
  })

  it('uses the saved wide style for new tables without moving established tables', async () => {
    const document = board()
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Growing', dialect: 'postgres', content: '', center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    document.nodes[database.id] = database
    const store = createCanvasStore(document)
    const firstContent = ['a', 'b', 'c', 'd'].map((name) => `Table ${name} { id int [pk] }`).join('\n')
    const first = buildDbmlCanvasGraph({ board: store.doc.board, database, schema: await parseDbml(firstContent), content: firstContent })
    store.actions.replaceDbmlGraph(database.id, first.databasePatch, first.nodes, first.edges)
    store.actions.autoLayoutDbml(database.id, 'wide')
    const positions = new Map(Object.values(store.doc.board.nodes).filter((node) => node.node_type === 'dbmlTable').map((node) => [node.id, { x: node.x, y: node.y }]))
    const nextContent = `${firstContent}\nTable e { id int [pk] }`
    const currentDatabase = store.doc.board.nodes[database.id]
    const next = buildDbmlCanvasGraph({ board: store.doc.board, database: currentDatabase, schema: await parseDbml(nextContent), content: nextContent })
    expect(next.nodes.filter((node) => node.node_type === 'dbmlTable' && positions.has(node.id)).every((node) => node.x === positions.get(node.id)!.x && node.y === positions.get(node.id)!.y)).toBe(true)
    expect(next.nodes.find((node) => node.payload.dbmlQualifiedName === 'public.e')!.x).toBeGreaterThan(next.nodes.find((node) => node.payload.dbmlQualifiedName === 'public.d')!.x)
    expect(dbmlDatabaseLayoutMode(currentDatabase)).toBe('wide')
  })

  it('undoes a canonical membership rewrite and graph projection as one history entry', async () => {
    const document = board()
    const initialContent = 'Table users { id int [pk] }\nTableGroup identity { }\n'
    const database = createDbmlDatabaseNode({ boardId: document.id, name: 'Orders', dialect: 'postgres', content: initialContent, center: { x: 500, y: 400 }, sortOrder: 0, layerIndex: 0 })
    document.nodes[database.id] = database
    document.order.push(database.id)
    const store = createCanvasStore(document)
    const initialSchema = await parseDbml(initialContent)
    const initialGraph = buildDbmlCanvasGraph({ board: store.doc.board, database, schema: initialSchema, content: initialContent })
    store.actions.replaceDbmlGraph(database.id, initialGraph.databasePatch, initialGraph.nodes, initialGraph.edges)
    store.actions.undo()
    store.actions.redo()

    const nextContent = setDbmlTableGroup(initialContent, initialSchema, 'public.users', 'public.identity')
    const nextGraph = buildDbmlCanvasGraph({ board: store.doc.board, database: store.doc.board.nodes[database.id], schema: await parseDbml(nextContent), content: nextContent })
    store.actions.replaceDbmlGraph(database.id, nextGraph.databasePatch, nextGraph.nodes, nextGraph.edges)
    expect(store.doc.board.nodes[nextGraph.nodes.find((node) => node.node_type === 'dbmlTable')!.id].parent_node_id)
      .toBe(nextGraph.nodes.find((node) => node.node_type === 'dbmlTableGroup')!.id)

    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
    expect(String(store.doc.board.nodes[database.id].payload.dbmlAppliedContent)).toBe(initialContent)
    expect(store.actions.undo()).toEqual({ kind: 'board', timelineIds: [] })
  })
})
