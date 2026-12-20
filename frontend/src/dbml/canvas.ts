import type { BoardDocument, CanvasEdge, CanvasNode, ID } from '../types'
import type { DbmlRelationship, DbmlSchema, DbmlTable } from './domain'

export const DBML_DATABASE_DEFAULT_WIDTH = 780
export const DBML_DATABASE_DEFAULT_HEIGHT = 480
export const DBML_DATABASE_HEADER_HEIGHT = 48
export const DBML_TABLE_WIDTH = 286
export const DBML_TABLE_GROUP_HEADER_HEIGHT = 30
export const DBML_TABLE_HEADER_HEIGHT = 34
export const DBML_TABLE_ROW_HEIGHT = 25
export const DBML_TABLE_FOOTER_HEIGHT = 24
export const DBML_TABLE_MIN_HEIGHT = 112
export type DbmlViewType = 'conceptual' | 'logical'
export const dbmlViewType = (value: unknown): DbmlViewType => value === 'conceptual' ? 'conceptual' : 'logical'
export const dbmlConceptualTableHeight = (_node: Pick<CanvasNode, 'payload'>) => 64

export function dbmlRelationshipOverviewScale(zoom: number) {
  const normalizedZoom = Number.isFinite(zoom) ? Math.max(0, zoom) : 1
  return Math.min(1, Math.max(0.16, normalizedZoom / 0.55))
}

export function dbmlCentralitySpacing(unitSizes: readonly number[]) {
  const ordered = unitSizes.filter(Number.isFinite).map((size) => Math.max(0, size)).sort((a, b) => a - b)
  const typical = ordered[Math.floor(Math.max(0, ordered.length - 1) * 0.75)] || DBML_TABLE_WIDTH
  return Math.max(DBML_TABLE_WIDTH, typical) + DBML_TABLE_GAP
}

export function dbmlTableVisualHeight(board: Pick<BoardDocument, 'nodes'>, node: CanvasNode) {
  const database = dbmlDatabaseForNode(board, node)
  return database && dbmlViewType(database.style.dbmlViewType) === 'conceptual'
    ? dbmlConceptualTableHeight(node)
    : node.height
}

export function dbmlRelationshipPorts(
  source: Pick<CanvasNode, 'x' | 'y' | 'width' | 'height'>,
  target: Pick<CanvasNode, 'x' | 'y' | 'width' | 'height'>,
) {
  const sourceCenter = { x: source.x + source.width / 2, y: source.y + source.height / 2 }
  const targetCenter = { x: target.x + target.width / 2, y: target.y + target.height / 2 }
  const dx = targetCenter.x - sourceCenter.x
  const dy = targetCenter.y - sourceCenter.y
  if (Math.abs(dx) < 0.5 && Math.abs(dy) < 0.5) return { source: 'right', target: 'right' } as const

  // Prefer the axis with the clearest edge-to-edge gap. Comparing centres alone
  // makes wide table cards choose top/bottom ports even when they sit in a row.
  const horizontalGap = Math.abs(dx) - (source.width + target.width) / 2
  const verticalGap = Math.abs(dy) - (source.height + target.height) / 2
  if (horizontalGap >= verticalGap) return dx >= 0
    ? { source: 'right', target: 'left' } as const
    : { source: 'left', target: 'right' } as const
  return dy >= 0
    ? { source: 'bottom', target: 'top' } as const
    : { source: 'top', target: 'bottom' } as const
}
export const DBML_DATABASE_PADDING = 24
export const DBML_TABLE_GAP = 30
export const DBML_TABLE_GROUP_PADDING = 14

export function isDbmlNode(node: CanvasNode | null | undefined) {
  return Boolean(node && (node.node_type === 'dbmlDatabase' || node.node_type === 'dbmlTableGroup' || node.node_type === 'dbmlTable'))
}

export function dbmlDatabaseForNode(board: Pick<BoardDocument, 'nodes'>, node: CanvasNode | null | undefined): CanvasNode | null {
  if (!node || !isDbmlNode(node)) return null
  if (node.node_type === 'dbmlDatabase') return node
  const explicit = String(node.payload.dbmlDatabaseId || '')
  if (explicit && board.nodes[explicit]?.node_type === 'dbmlDatabase') return board.nodes[explicit]
  let parentId = node.parent_node_id
  const seen = new Set<ID>()
  while (parentId && !seen.has(parentId)) {
    seen.add(parentId)
    const parent = board.nodes[parentId]
    if (!parent) return null
    if (parent.node_type === 'dbmlDatabase') return parent
    parentId = parent.parent_node_id
  }
  return null
}

export function dbmlTableNodes(board: BoardDocument, databaseId: ID) {
  return Object.values(board.nodes).filter((node) => node.node_type === 'dbmlTable' && dbmlDatabaseForNode(board, node)?.id === databaseId)
}

export function dbmlTableGroupNodes(board: BoardDocument, databaseId: ID) {
  return Object.values(board.nodes).filter((node) => node.node_type === 'dbmlTableGroup' && dbmlDatabaseForNode(board, node)?.id === databaseId)
}

export function dbmlTableHeight(table: Pick<DbmlTable, 'columns'>) {
  return Math.max(DBML_TABLE_MIN_HEIGHT, DBML_TABLE_HEADER_HEIGHT + Math.max(1, table.columns.length) * DBML_TABLE_ROW_HEIGHT + DBML_TABLE_FOOTER_HEIGHT)
}

type DbmlLayoutItem = { key: string; width: number; height: number }
export type DbmlLayoutMode = 'balanced' | 'wide' | 'dependency' | 'force' | 'centrality'
export const DBML_LAYOUT_MODES: DbmlLayoutMode[] = ['balanced', 'wide', 'dependency', 'force', 'centrality']
export const DBML_LAYOUT_MENU_MODES = ['balanced', 'wide', 'dependency', 'centrality'] as const satisfies readonly DbmlLayoutMode[]
export const dbmlLayoutMode = (value: unknown): DbmlLayoutMode => value === 'relationships'
  ? 'dependency'
  : value === 'force' ? 'centrality'
  : DBML_LAYOUT_MODES.includes(value as DbmlLayoutMode) ? value as DbmlLayoutMode : 'balanced'
export const dbmlDatabaseLayoutMode = (database: CanvasNode | undefined): DbmlLayoutMode =>
  dbmlLayoutMode(database?.style.dbmlLayoutMode ?? database?.payload.dbmlLayoutMode)

export type DbmlLayoutOrder = 'dbml' | 'alphabetical'
export const dbmlLayoutOrder = (value: unknown): DbmlLayoutOrder => value === 'alphabetical' ? value : 'dbml'
export const dbmlDatabaseLayoutOrder = (database: CanvasNode | undefined): DbmlLayoutOrder =>
  dbmlLayoutOrder(database?.style.dbmlLayoutOrder)

/** Source ranks are semantic metadata; canvas stacking order is only a legacy fallback. */
export function orderedDbmlSections(board: BoardDocument, databaseId: ID, order: DbmlLayoutOrder = dbmlDatabaseLayoutOrder(board.nodes[databaseId])) {
  const database = board.nodes[databaseId]
  const legacyGroups = Array.isArray(database?.payload.dbmlTableGroups) ? database.payload.dbmlTableGroups : []
  const groupRanks = new Map(legacyGroups.map((group, index) => [String(group.qualifiedName).toLowerCase(), index]))
  const boardRanks = new Map(board.order.map((id, index) => [id, index]))
  const name = (node: CanvasNode) => String(node.payload.dbmlQualifiedName || '').toLowerCase()
  const sourceRank = (node: CanvasNode) => typeof node.payload.dbmlSourceOrder === 'number'
    ? node.payload.dbmlSourceOrder
    : node.node_type === 'dbmlTableGroup' && groupRanks.has(name(node)) ? groupRanks.get(name(node))!
      : boardRanks.get(node.id) ?? node.sort_order
  const alphabetical = (left: CanvasNode, right: CanvasNode) =>
    String(left.payload.dbmlGroupName || left.payload.dbmlQualifiedName).localeCompare(String(right.payload.dbmlGroupName || right.payload.dbmlQualifiedName))
      || name(left).localeCompare(name(right))
  const compare = order === 'alphabetical' ? alphabetical : (left: CanvasNode, right: CanvasNode) => sourceRank(left) - sourceRank(right)
  const tables = dbmlTableNodes(board, databaseId)
  const byName = new Map(tables.map((table) => [name(table), table]))
  const grouped = new Set<string>()
  const groups = dbmlTableGroupNodes(board, databaseId).sort(compare).map((node) => {
    const members = (Array.isArray(node.payload.dbmlTableNames) ? node.payload.dbmlTableNames : [])
      .flatMap((value): CanvasNode[] => {
        const table = byName.get(String(value).toLowerCase())
        if (!table || grouped.has(table.id)) return []
        grouped.add(table.id)
        return [table]
      })
    if (order === 'alphabetical') members.sort(alphabetical)
    return { node, members }
  })
  return { groups, ungrouped: tables.filter((node) => !grouped.has(node.id)).sort(compare) }
}

export function dbmlOrderSignature(board: BoardDocument, databaseId: ID, order: DbmlLayoutOrder) {
  const { groups, ungrouped } = orderedDbmlSections(board, databaseId, order)
  return JSON.stringify([groups.map(({ node, members }) => [node.id, members.map((member) => member.id)]), ungrouped.map((node) => node.id)])
}

function gridLayout(items: DbmlLayoutItem[], left: number, top: number, mode: DbmlLayoutMode = 'balanced', columnsOverride?: number) {
  const columns = columnsOverride ?? (mode === 'wide' ? Math.min(5, Math.max(1, items.length)) : Math.max(1, Math.ceil(Math.sqrt(Math.max(1, items.length)))))
  const rows = Math.max(1, Math.ceil(Math.max(1, items.length) / columns))
  const columnWidths = Array.from({ length: columns }, (_, column) => Math.max(DBML_TABLE_WIDTH, ...items.filter((_, index) => index % columns === column).map((item) => item.width)))
  const columnOffsets = columnWidths.map((_, column) => columnWidths.slice(0, column).reduce((sum, width) => sum + width + DBML_TABLE_GAP, 0))
  const rowHeights = Array.from({ length: rows }, (_, row) => Math.max(
    48,
    ...items.slice(row * columns, (row + 1) * columns).map((item) => item.height),
  ))
  const rowOffsets: number[] = []
  rowHeights.reduce((offset, height, index) => {
    rowOffsets[index] = offset
    return offset + height + DBML_TABLE_GAP
  }, 0)
  const positions = new Map<string, { x: number; y: number }>()
  items.forEach((item, index) => positions.set(item.key.toLowerCase(), {
    x: left + columnOffsets[index % columns],
    y: top + rowOffsets[Math.floor(index / columns)],
  }))
  return {
    positions,
    width: columnWidths.reduce((sum, width) => sum + width, 0) + Math.max(0, columns - 1) * DBML_TABLE_GAP,
    height: rowHeights.reduce((sum, value) => sum + value, 0) + Math.max(0, rows - 1) * DBML_TABLE_GAP,
  }
}

function packedDbmlLayout(
  database: Pick<CanvasNode, 'x' | 'y'>,
  groups: Array<{ key: string; members: DbmlLayoutItem[] }>,
  ungrouped: DbmlLayoutItem[],
  mode: DbmlLayoutMode = 'balanced',
  relationships: Array<{ from: string; to: string }> = [],
) {
  if (mode === 'dependency') return relationshipDbmlLayout(database, groups, ungrouped, relationships)
  if (mode === 'force' || mode === 'centrality') return networkDbmlLayout(database, groups, ungrouped, relationships, mode)
  const tablePositions = new Map<string, { x: number; y: number }>()
  const groupRects = new Map<string, { x: number; y: number; width: number; height: number }>()
  let cursorY = database.y + DBML_DATABASE_HEADER_HEIGHT + DBML_DATABASE_PADDING
  let contentWidth = DBML_DATABASE_DEFAULT_WIDTH - DBML_DATABASE_PADDING * 2

  const groupSizes = groups.map((group) => {
    const inner = gridLayout(group.members, 0, 0, mode)
    return {
      key: group.key,
      width: Math.max(DBML_TABLE_WIDTH + DBML_TABLE_GROUP_PADDING * 2, inner.width + DBML_TABLE_GROUP_PADDING * 2),
      height: Math.max(48 + DBML_TABLE_GROUP_HEADER_HEIGHT + DBML_TABLE_GROUP_PADDING * 2, DBML_TABLE_GROUP_HEADER_HEIGHT + DBML_TABLE_GROUP_PADDING * 2 + inner.height),
    }
  })
  const groupGrid = mode === 'balanced' && groups.length
    ? gridLayout(groupSizes, database.x + DBML_DATABASE_PADDING, cursorY, mode, Math.min(4, groups.length))
    : null
  for (const [index, group] of groups.entries()) {
    const groupPosition = groupGrid?.positions.get(group.key.toLowerCase())
    const groupX = groupPosition?.x ?? database.x + DBML_DATABASE_PADDING
    const groupY = groupPosition?.y ?? cursorY
    const memberTop = groupY + DBML_TABLE_GROUP_HEADER_HEIGHT + DBML_TABLE_GROUP_PADDING
    const memberLayout = gridLayout(group.members, groupX + DBML_TABLE_GROUP_PADDING, memberTop, mode)
    memberLayout.positions.forEach((position, key) => tablePositions.set(key, position))
    const { width, height } = groupSizes[index]
    groupRects.set(group.key.toLowerCase(), { x: groupX, y: groupY, width, height })
    contentWidth = Math.max(contentWidth, groupGrid?.width ?? width)
    if (!groupGrid) cursorY += height + DBML_TABLE_GAP
  }
  if (groupGrid) cursorY += groupGrid.height + DBML_TABLE_GAP

  if (ungrouped.length) {
    const ungroupedLayout = gridLayout(ungrouped, database.x + DBML_DATABASE_PADDING, cursorY, mode)
    ungroupedLayout.positions.forEach((position, key) => tablePositions.set(key, position))
    contentWidth = Math.max(contentWidth, ungroupedLayout.width)
    cursorY += ungroupedLayout.height
  } else if (groups.length) {
    cursorY -= DBML_TABLE_GAP
  }

  return {
    tablePositions,
    groupRects,
    width: Math.max(DBML_DATABASE_DEFAULT_WIDTH, contentWidth + DBML_DATABASE_PADDING * 2),
    height: Math.max(DBML_DATABASE_DEFAULT_HEIGHT, cursorY - database.y + DBML_DATABASE_PADDING),
  }
}

function relationshipDbmlLayout(
  database: Pick<CanvasNode, 'x' | 'y'>,
  groups: Array<{ key: string; members: DbmlLayoutItem[] }>,
  ungrouped: DbmlLayoutItem[],
  relationships: Array<{ from: string; to: string }>,
) {
  const groupFor = new Map(groups.flatMap((group) => group.members.map((member) => [member.key.toLowerCase(), group.key.toLowerCase()] as const)))
  const units = [
    ...groups.map((group) => {
      const inner = gridLayout(group.members, 0, 0)
      return { key: group.key.toLowerCase(), group, width: inner.width + DBML_TABLE_GROUP_PADDING * 2, height: inner.height + DBML_TABLE_GROUP_HEADER_HEIGHT + DBML_TABLE_GROUP_PADDING * 2 }
    }),
    ...ungrouped.map((table) => ({ key: table.key.toLowerCase(), group: null, width: table.width, height: table.height })),
  ].sort((a, b) => a.key.localeCompare(b.key))
  const unitByKey = new Map(units.map((unit) => [unit.key, unit]))
  const links = relationships.map(({ from, to }) => ({ from: groupFor.get(from.toLowerCase()) || from.toLowerCase(), to: groupFor.get(to.toLowerCase()) || to.toLowerCase() }))
    .filter(({ from, to }) => from !== to && unitByKey.has(from) && unitByKey.has(to))
  const adjacency = new Map(units.map((unit) => [unit.key, links.filter((link) => link.from === unit.key).map((link) => link.to)]))
  let nextIndex = 0
  const index = new Map<string, number>(), low = new Map<string, number>(), stack: string[] = [], onStack = new Set<string>()
  const components: string[][] = []
  const visit = (key: string) => {
    index.set(key, nextIndex); low.set(key, nextIndex++); stack.push(key); onStack.add(key)
    for (const target of adjacency.get(key) || []) {
      if (!index.has(target)) { visit(target); low.set(key, Math.min(low.get(key)!, low.get(target)!)) }
      else if (onStack.has(target)) low.set(key, Math.min(low.get(key)!, index.get(target)!))
    }
    if (low.get(key) === index.get(key)) {
      const component: string[] = []
      let member: string
      do { member = stack.pop()!; onStack.delete(member); component.push(member) } while (member !== key)
      components.push(component.sort())
    }
  }
  units.forEach((unit) => { if (!index.has(unit.key)) visit(unit.key) })
  const componentOf = new Map(components.flatMap((component, i) => component.map((key) => [key, i] as const)))
  const componentLinks = links.map((link) => ({ from: componentOf.get(link.from)!, to: componentOf.get(link.to)! })).filter((link) => link.from !== link.to)
  const ranks = new Map<number, number>()
  const rankOf = (component: number): number => {
    if (ranks.has(component)) return ranks.get(component)!
    const successors = componentLinks.filter((link) => link.from === component).map((link) => link.to)
    const value = successors.length ? 1 + Math.max(...successors.map(rankOf)) : 0
    ranks.set(component, value)
    return value
  }
  components.forEach((_, i) => rankOf(i))
  const layers = new Map<number, typeof units>()
  units.forEach((unit) => { const layer = ranks.get(componentOf.get(unit.key)!)!; layers.set(layer, [...(layers.get(layer) || []), unit]) })
  const positions = new Map<string, { x: number; y: number }>()
  const tablePositions = new Map<string, { x: number; y: number }>()
  const groupRects = new Map<string, { x: number; y: number; width: number; height: number }>()
  let cursorX = database.x + DBML_DATABASE_PADDING
  let maxBottom = database.y + DBML_DATABASE_HEADER_HEIGHT + DBML_DATABASE_PADDING
  for (const [, layer] of [...layers.entries()].sort((a, b) => b[0] - a[0])) {
    layer.sort((a, b) => {
      const score = (key: string) => {
        const neighbors = links.filter((link) => link.from === key || link.to === key)
          .map((link) => positions.get(link.from === key ? link.to : link.from)?.y)
          .filter((value): value is number => value != null)
        return neighbors.length ? neighbors.reduce((sum, value) => sum + value, 0) / neighbors.length : Infinity
      }
      return score(a.key) - score(b.key) || a.key.localeCompare(b.key)
    })
    let cursorY = database.y + DBML_DATABASE_HEADER_HEIGHT + DBML_DATABASE_PADDING
    const layerWidth = Math.max(...layer.map((unit) => unit.width))
    for (const unit of layer) {
      positions.set(unit.key, { x: cursorX, y: cursorY })
      if (unit.group) {
        groupRects.set(unit.key, { x: cursorX, y: cursorY, width: unit.width, height: unit.height })
        gridLayout(unit.group.members, cursorX + DBML_TABLE_GROUP_PADDING, cursorY + DBML_TABLE_GROUP_HEADER_HEIGHT + DBML_TABLE_GROUP_PADDING)
          .positions.forEach((position, key) => tablePositions.set(key, position))
      } else tablePositions.set(unit.key, { x: cursorX, y: cursorY })
      cursorY += unit.height + DBML_TABLE_GAP
    }
    maxBottom = Math.max(maxBottom, cursorY - DBML_TABLE_GAP)
    cursorX += layerWidth + DBML_TABLE_GAP * 2
  }
  return { tablePositions, groupRects, width: Math.max(DBML_DATABASE_DEFAULT_WIDTH, cursorX - database.x - DBML_TABLE_GAP * 2 + DBML_DATABASE_PADDING), height: Math.max(DBML_DATABASE_DEFAULT_HEIGHT, maxBottom - database.y + DBML_DATABASE_PADDING) }
}

function networkDbmlLayout(
  database: Pick<CanvasNode, 'x' | 'y'>,
  groups: Array<{ key: string; members: DbmlLayoutItem[] }>,
  ungrouped: DbmlLayoutItem[],
  relationships: Array<{ from: string; to: string }>,
  mode: 'force' | 'centrality',
) {
  const groupFor = new Map(groups.flatMap((group) => group.members.map((member) => [member.key.toLowerCase(), group.key.toLowerCase()] as const)))
  const units = [
    ...groups.map((group) => {
      const inner = gridLayout(group.members, 0, 0)
      return { key: group.key.toLowerCase(), group, width: inner.width + DBML_TABLE_GROUP_PADDING * 2, height: inner.height + DBML_TABLE_GROUP_HEADER_HEIGHT + DBML_TABLE_GROUP_PADDING * 2 }
    }),
    ...ungrouped.map((table) => ({ key: table.key.toLowerCase(), group: null, width: table.width, height: table.height })),
  ].sort((a, b) => a.key.localeCompare(b.key))
  const keys = new Set(units.map((unit) => unit.key))
  const links = relationships.map(({ from, to }) => ({ from: groupFor.get(from.toLowerCase()) || from.toLowerCase(), to: groupFor.get(to.toLowerCase()) || to.toLowerCase() }))
    .filter(({ from, to }) => from !== to && keys.has(from) && keys.has(to))
  const degrees = new Map(units.map((unit) => [unit.key, 0]))
  links.forEach(({ from, to }) => { degrees.set(from, (degrees.get(from) || 0) + 1); degrees.set(to, (degrees.get(to) || 0) + 1) })
  const positions = new Map<string, { x: number; y: number }>()
  const unitSizes = units.map((unit) => Math.max(unit.width, unit.height)).sort((a, b) => a - b)
  const largest = Math.max(DBML_TABLE_WIDTH, ...unitSizes)
  // A single large table group should not determine every ring's radius. The
  // collision pass below still makes room for that group where it is placed.
  const spacing = mode === 'centrality'
    ? dbmlCentralitySpacing(unitSizes)
    : largest + DBML_TABLE_GAP * 2
  const ordered = [...units].sort((a, b) => (degrees.get(b.key) || 0) - (degrees.get(a.key) || 0) || a.key.localeCompare(b.key))

  if (mode === 'centrality') {
    ordered.forEach((unit, index) => {
      if (index === 0) { positions.set(unit.key, { x: 0, y: 0 }); return }
      const ring = Math.ceil((Math.sqrt(index + 1) - 1) / 2)
      const first = Math.max(1, (2 * ring - 1) ** 2)
      const count = Math.max(8, ring * 8)
      const angle = ((index - first) / count) * Math.PI * 2 - Math.PI / 2
      positions.set(unit.key, { x: Math.cos(angle) * ring * spacing, y: Math.sin(angle) * ring * spacing })
    })
  } else {
    const count = Math.max(1, ordered.length)
    ordered.forEach((unit, index) => {
      const angle = index / count * Math.PI * 2
      const radius = Math.max(spacing, spacing * Math.sqrt(count) / 2)
      positions.set(unit.key, { x: Math.cos(angle) * radius, y: Math.sin(angle) * radius })
    })
    // A deterministic force simulation. Stable alphabetical input and no random
    // jitter make repeat runs produce the same result.
    for (let iteration = 0; iteration < 180; iteration += 1) {
      const movement = new Map(units.map((unit) => [unit.key, { x: 0, y: 0 }]))
      for (let leftIndex = 0; leftIndex < units.length; leftIndex += 1) for (let rightIndex = leftIndex + 1; rightIndex < units.length; rightIndex += 1) {
        const left = units[leftIndex], right = units[rightIndex]
        const a = positions.get(left.key)!, b = positions.get(right.key)!
        let dx = a.x - b.x, dy = a.y - b.y
        if (!dx && !dy) { dx = leftIndex % 2 ? 1 : -1; dy = rightIndex % 2 ? 1 : -1 }
        const distanceSquared = Math.max(400, dx * dx + dy * dy)
        const scale = spacing * spacing / distanceSquared * .22
        movement.get(left.key)!.x += dx * scale; movement.get(left.key)!.y += dy * scale
        movement.get(right.key)!.x -= dx * scale; movement.get(right.key)!.y -= dy * scale
      }
      for (const { from, to } of links) {
        const a = positions.get(from)!, b = positions.get(to)!
        const dx = b.x - a.x, dy = b.y - a.y
        const distance = Math.max(1, Math.hypot(dx, dy))
        const scale = (distance - spacing) / distance * .035
        movement.get(from)!.x += dx * scale; movement.get(from)!.y += dy * scale
        movement.get(to)!.x -= dx * scale; movement.get(to)!.y -= dy * scale
      }
      const cooling = 1 - iteration / 180
      for (const unit of units) {
        const position = positions.get(unit.key)!, delta = movement.get(unit.key)!
        position.x += (delta.x - position.x * .002) * cooling
        position.y += (delta.y - position.y * .002) * cooling
      }
    }
  }

  // Resolve remaining rectangular collisions deterministically before shifting
  // the graph into the database bounds.
  for (let pass = 0; pass < 24; pass += 1) {
    let moved = false
    for (let i = 0; i < units.length; i += 1) for (let j = i + 1; j < units.length; j += 1) {
      const a = units[i], b = units[j], ap = positions.get(a.key)!, bp = positions.get(b.key)!
      const overlapX = (a.width + b.width) / 2 + DBML_TABLE_GAP - Math.abs(ap.x - bp.x)
      const overlapY = (a.height + b.height) / 2 + DBML_TABLE_GAP - Math.abs(ap.y - bp.y)
      if (overlapX <= 0 || overlapY <= 0) continue
      moved = true
      if (overlapX < overlapY) {
        const shift = overlapX / 2, aBeforeB = ap.x <= bp.x
        ap.x += aBeforeB ? -shift : shift; bp.x += aBeforeB ? shift : -shift
      } else {
        const shift = overlapY / 2, aBeforeB = ap.y <= bp.y
        ap.y += aBeforeB ? -shift : shift; bp.y += aBeforeB ? shift : -shift
      }
    }
    if (!moved) break
  }
  const minX = Math.min(0, ...units.map((unit) => positions.get(unit.key)!.x - unit.width / 2))
  const minY = Math.min(0, ...units.map((unit) => positions.get(unit.key)!.y - unit.height / 2))
  const offsetX = database.x + DBML_DATABASE_PADDING - minX
  const offsetY = database.y + DBML_DATABASE_HEADER_HEIGHT + DBML_DATABASE_PADDING - minY
  const tablePositions = new Map<string, { x: number; y: number }>()
  const groupRects = new Map<string, { x: number; y: number; width: number; height: number }>()
  for (const unit of units) {
    const center = positions.get(unit.key)!
    const x = center.x - unit.width / 2 + offsetX, y = center.y - unit.height / 2 + offsetY
    if (unit.group) {
      groupRects.set(unit.key, { x, y, width: unit.width, height: unit.height })
      gridLayout(unit.group.members, x + DBML_TABLE_GROUP_PADDING, y + DBML_TABLE_GROUP_HEADER_HEIGHT + DBML_TABLE_GROUP_PADDING)
        .positions.forEach((position, key) => tablePositions.set(key, position))
    } else tablePositions.set(unit.key, { x, y })
  }
  const right = Math.max(database.x + DBML_DATABASE_DEFAULT_WIDTH, ...units.map((unit) => {
    const position = positions.get(unit.key)!
    return position.x + unit.width / 2 + offsetX + DBML_DATABASE_PADDING
  }))
  const bottom = Math.max(database.y + DBML_DATABASE_DEFAULT_HEIGHT, ...units.map((unit) => {
    const position = positions.get(unit.key)!
    return position.y + unit.height / 2 + offsetY + DBML_DATABASE_PADDING
  }))
  return { tablePositions, groupRects, width: right - database.x, height: bottom - database.y }
}

function relationshipStyle(databaseId: string, relationship: DbmlRelationship, existing?: CanvasEdge) {
  return {
    stroke: relationship.color || '#27abaa',
    lineStyle: relationship.cardinality === 'many_to_many' ? 'dashed' : 'solid',
    animated: typeof existing?.style.animated === 'boolean' ? existing.style.animated : false,
    dbmlRelationship: true,
    dbmlDatabaseId: databaseId,
    dbmlRelationshipKey: relationship.key,
    dbmlCardinality: relationship.cardinality,
    dbmlOnDelete: relationship.onDelete,
    dbmlOnUpdate: relationship.onUpdate,
    dbmlFromColumns: relationship.fromColumns,
    dbmlToColumns: relationship.toColumns,
    ...(existing?.style.manualRoute === true ? { manualRoute: true } : {}),
  }
}

function relationshipColumnLabel(relationship: DbmlRelationship) {
  const fromColumns = relationship.fromColumns.length ? relationship.fromColumns : [relationship.fromColumn]
  const toColumns = relationship.toColumns.length ? relationship.toColumns : [relationship.toColumn]
  return `${fromColumns.filter(Boolean).join(', ') || '?'} → ${toColumns.filter(Boolean).join(', ') || '?'}`
}

export function buildDbmlCanvasGraph({
  board,
  database,
  schema,
  content,
  preservePositions = true,
  tableRenames = {},
  groupRenames = {},
  tablePositions = {},
}: {
  board: BoardDocument
  database: CanvasNode
  schema: DbmlSchema
  content: string
  preservePositions?: boolean
  tableRenames?: Record<string, string>
  groupRenames?: Record<string, string>
  tablePositions?: Record<string, { x: number; y: number }>
}) {
  const existingTables = dbmlTableNodes(board, database.id)
  const existingGroups = dbmlTableGroupNodes(board, database.id)
  const existingByName = new Map(existingTables.map((node) => [String(node.payload.dbmlQualifiedName || '').toLowerCase(), node]))
  const existingGroupByName = new Map(existingGroups.map((node) => [String(node.payload.dbmlQualifiedName || '').toLowerCase(), node]))
  const existingEdges = new Map(Object.values(board.edges)
    .filter((edge) => edge.style.dbmlDatabaseId === database.id)
    .map((edge) => [String(edge.style.dbmlRelationshipKey || ''), edge]))
  const tablesByName = new Map(schema.tables.map((table) => [table.qualifiedName.toLowerCase(), table]))
  const groupedTableNames = new Set(schema.tableGroups.flatMap((group) => group.tableNames.map((name) => name.toLowerCase())))
  const orderedTables = [
    ...schema.tableGroups.flatMap((group) => group.tableNames.map((name) => tablesByName.get(name.toLowerCase())).filter((table): table is DbmlTable => Boolean(table))),
    ...schema.tables.filter((table) => !groupedTableNames.has(table.qualifiedName.toLowerCase())),
  ].filter((table, index, rows) => rows.findIndex((candidate) => candidate.qualifiedName.toLowerCase() === table.qualifiedName.toLowerCase()) === index)
  const layoutMode = dbmlDatabaseLayoutMode(database)
  const alphabetical = !['dependency', 'force', 'centrality'].includes(layoutMode) && dbmlDatabaseLayoutOrder(database) === 'alphabetical'
  const layoutGroups = schema.tableGroups.map((group) => ({
    key: group.qualifiedName,
    name: group.name,
    members: group.tableNames
      .map((name) => tablesByName.get(name.toLowerCase()))
      .filter((table): table is DbmlTable => Boolean(table))
      .map((table) => ({ key: table.qualifiedName, width: DBML_TABLE_WIDTH, height: dbmlTableHeight(table) })),
  }))
  const layoutUngrouped = schema.tables.filter((table) => !groupedTableNames.has(table.qualifiedName.toLowerCase()))
    .map((table) => ({ key: table.qualifiedName, width: DBML_TABLE_WIDTH, height: dbmlTableHeight(table) }))
  if (alphabetical) {
    layoutGroups.sort((a, b) => a.name.localeCompare(b.name) || a.key.localeCompare(b.key))
    layoutGroups.forEach((group) => group.members.sort((a, b) => a.key.localeCompare(b.key)))
    layoutUngrouped.sort((a, b) => a.key.localeCompare(b.key))
  }
  const layout = packedDbmlLayout(database, layoutGroups, layoutUngrouped, layoutMode,
    schema.relationships.map((relationship) => ({ from: relationship.fromTable, to: relationship.toTable })),
  )
  const tableSourceRanks = new Map(schema.tables.map((table, index) => [table.qualifiedName, index]))

  const occupied = existingTables.filter((node) => schema.tables.some((table) => table.qualifiedName.toLowerCase() === String(node.payload.dbmlQualifiedName).toLowerCase()))
    .map((node) => ({ x: node.x, y: node.y, width: node.width, height: node.height }))
  const tableNodes = orderedTables.map((table, index): CanvasNode => {
    const renamedFrom = tableRenames[table.qualifiedName] || tableRenames[table.qualifiedName.toLowerCase()]
    const existing = existingByName.get(table.qualifiedName.toLowerCase()) || (renamedFrom ? existingByName.get(renamedFrom.toLowerCase()) : undefined)
    const planned = layout.tablePositions.get(table.qualifiedName.toLowerCase()) || { x: database.x + DBML_DATABASE_PADDING, y: database.y + DBML_DATABASE_HEADER_HEIGHT + DBML_DATABASE_PADDING }
    const positionOverride = tablePositions[table.qualifiedName] || tablePositions[table.qualifiedName.toLowerCase()]
    const node: CanvasNode = {
      id: existing?.id || crypto.randomUUID(),
      ...(existing?.model_object_id ? { model_object_id: existing.model_object_id } : {}),
      board_id: board.id,
      node_type: 'dbmlTable',
      x: positionOverride?.x ?? (preservePositions && existing ? existing.x : planned.x),
      y: positionOverride?.y ?? (preservePositions && existing ? existing.y : planned.y),
      width: DBML_TABLE_WIDTH,
      height: dbmlTableHeight(table),
      style: { fill: '#191a1d', stroke: '#484b50', textColor: '#eef4fb', headerFill: '#202226' },
      label: { text: table.qualifiedName, anchor: 'header', fontSize: 13 },
      layer_index: database.layer_index,
      lift: Math.max(0, database.lift + 1),
      parent_node_id: database.id,
      locked: existing?.locked || false,
      hidden: false,
      payload: {
        dbmlDatabaseId: database.id,
        dbmlQualifiedName: table.qualifiedName,
        dbmlSchemaName: table.schemaName,
        dbmlTableName: table.name,
        dbmlSourceOrder: tableSourceRanks.get(table.qualifiedName),
        dbmlNote: table.note,
        dbmlHeaderColor: table.headerColor,
        dbmlGovernance: table.governance,
        dbmlEffectiveClassification: table.effectiveClassification,
        dbmlColumns: table.columns,
        dbmlIndexes: table.indexes,
        dbmlChecks: table.checks,
        dbmlPartialNames: table.partialNames,
        dbmlExampleRows: Array.isArray(existing?.payload.dbmlExampleRows) ? existing.payload.dbmlExampleRows : [],
      },
      sort_order: existing?.sort_order ?? board.order.length + index + 1,
      revision: existing?.revision || 0,
    }
    if (!existing && !positionOverride) {
      const overlaps = (a: typeof occupied[number], b: typeof occupied[number]) => a.x < b.x + b.width + DBML_TABLE_GAP / 2 && a.x + a.width + DBML_TABLE_GAP / 2 > b.x && a.y < b.y + b.height + DBML_TABLE_GAP / 2 && a.y + a.height + DBML_TABLE_GAP / 2 > b.y
      while (occupied.some((rect) => overlaps(node, rect))) node.y += node.height + DBML_TABLE_GAP
      occupied.push({ x: node.x, y: node.y, width: node.width, height: node.height })
    }
    return node
  })
  const tableNodeByQualifiedName = new Map(tableNodes.map((node) => [String(node.payload.dbmlQualifiedName).toLowerCase(), node]))
  const groupNodes = schema.tableGroups.flatMap((group, index): CanvasNode[] => {
    const members = group.tableNames.map((name) => tableNodeByQualifiedName.get(name.toLowerCase())).filter((node): node is CanvasNode => Boolean(node))
    const renamedFrom = groupRenames[group.qualifiedName] || groupRenames[group.qualifiedName.toLowerCase()]
    const existing = existingGroupByName.get(group.qualifiedName.toLowerCase()) || (renamedFrom ? existingGroupByName.get(renamedFrom.toLowerCase()) : undefined)
    const planned = layout.groupRects.get(group.qualifiedName.toLowerCase())!
    const left = members.length ? Math.min(...members.map((node) => node.x)) - DBML_TABLE_GROUP_PADDING : (preservePositions && existing ? existing.x : planned.x)
    const top = members.length ? Math.min(...members.map((node) => node.y)) - DBML_TABLE_GROUP_HEADER_HEIGHT - DBML_TABLE_GROUP_PADDING : (preservePositions && existing ? existing.y : planned.y)
    const right = members.length ? Math.max(...members.map((node) => node.x + node.width)) + DBML_TABLE_GROUP_PADDING : left + (preservePositions && existing ? existing.width : planned.width)
    const bottom = members.length ? Math.max(...members.map((node) => node.y + node.height)) + DBML_TABLE_GROUP_PADDING : top + (preservePositions && existing ? existing.height : planned.height)
    const id = existing?.id || crypto.randomUUID()
    members.forEach((node) => { node.parent_node_id = id; node.lift = Math.max(1, database.lift + 2) })
    return [{
      id,
      ...(existing?.model_object_id ? { model_object_id: existing.model_object_id } : {}),
      board_id: board.id,
      node_type: 'dbmlTableGroup',
      x: left,
      y: top,
      width: Math.max(DBML_TABLE_WIDTH + DBML_TABLE_GROUP_PADDING * 2, right - left),
      height: Math.max(DBML_TABLE_MIN_HEIGHT + DBML_TABLE_GROUP_HEADER_HEIGHT + DBML_TABLE_GROUP_PADDING * 2, bottom - top),
      style: {
        fill: '#141a22', fillOpacity: .54, textColor: '#eef4fb', headerFill: '#1b2430',
        ...(existing?.style || {}),
        stroke: group.color || existing?.style.stroke || '#6366f1',
      },
      label: { text: group.name, anchor: 'header', fontSize: 12 },
      layer_index: database.layer_index,
      lift: Math.max(0, database.lift + 1),
      parent_node_id: database.id,
      locked: existing?.locked || false,
      hidden: false,
      payload: {
        dbmlDatabaseId: database.id,
        dbmlQualifiedName: group.qualifiedName,
        dbmlSchemaName: group.schemaName,
        dbmlGroupName: group.name,
        dbmlSourceOrder: index,
        dbmlGroupNote: group.note,
        dbmlGroupColor: group.color,
        dbmlTableNames: group.tableNames,
      },
      sort_order: existing?.sort_order ?? board.order.length + tableNodes.length + index + 1,
      revision: existing?.revision || 0,
    }]
  })
  const nodes = [...groupNodes, ...tableNodes]
  const nodeByQualifiedName = tableNodeByQualifiedName
  const edges = schema.relationships.flatMap((relationship, index): CanvasEdge[] => {
    const source = nodeByQualifiedName.get(relationship.fromTable.toLowerCase())
    const target = nodeByQualifiedName.get(relationship.toTable.toLowerCase())
    if (!source || !target) return []
    const renamedFromTable = tableRenames[relationship.fromTable] || tableRenames[relationship.fromTable.toLowerCase()] || relationship.fromTable
    const renamedToTable = tableRenames[relationship.toTable] || tableRenames[relationship.toTable.toLowerCase()] || relationship.toTable
    const renamedKey = `${renamedFromTable}.(${relationship.fromColumns.join(',')})>${renamedToTable}.(${relationship.toColumns.join(',')})`.toLowerCase()
    const existing = existingEdges.get(relationship.key) || existingEdges.get(renamedKey)
    const preserveManualRoute = existing?.style.manualRoute === true
    return [{
      id: existing?.id || crypto.randomUUID(),
      ...(existing?.model_object_id ? { model_object_id: existing.model_object_id } : {}),
      board_id: board.id,
      source_node_id: source.id,
      target_node_id: target.id,
      source: preserveManualRoute ? { ...existing.source } : { port: 'right', offset: 0.5 },
      target: preserveManualRoute ? { ...existing.target } : { port: 'left', offset: 0.5 },
      waypoints: preserveManualRoute ? existing.waypoints.map((point) => ({ ...point })) : [],
      routing: preserveManualRoute ? existing.routing : 'smoothstep',
      style: relationshipStyle(database.id, relationship, existing),
      label: relationship.name || relationshipColumnLabel(relationship),
      directed: true,
      rewirable: false,
      sort_order: existing?.sort_order ?? board.order.length + nodes.length + index + 1,
      revision: existing?.revision || 0,
    }]
  })
  const databasePayload = { ...database.payload }
  delete databasePayload.dbmlVersions // Native DBML versions are stored separately.
  return {
    nodes,
    edges,
    databasePatch: {
      width: Math.max(database.width, layout.width, ...nodes.map((node) => node.x + node.width - database.x + DBML_DATABASE_PADDING)),
      height: Math.max(database.height, layout.height, ...nodes.map((node) => node.y + node.height - database.y + DBML_DATABASE_PADDING)),
      payload: {
        ...databasePayload,
        dbmlDatabase: true,
        dbmlContent: content,
        dbmlAppliedContent: content,
        dbmlTableCount: schema.tables.length,
        dbmlRelationshipCount: schema.relationships.length,
        dbmlEnums: schema.enums,
        dbmlTablePartials: schema.tablePartials,
        dbmlTableGroups: schema.tableGroups,
        dbmlTheme: 'costruct',
      },
    } satisfies Partial<CanvasNode>,
  }
}

export function createDbmlDatabaseNode({
  boardId,
  name,
  dialect,
  content,
  center,
  sortOrder,
  layerIndex,
}: {
  boardId: ID
  name: string
  dialect: string
  content: string
  center: { x: number; y: number }
  sortOrder: number
  layerIndex: number
}): CanvasNode {
  const id = crypto.randomUUID()
  return {
    id,
    board_id: boardId,
    node_type: 'dbmlDatabase',
    x: center.x - DBML_DATABASE_DEFAULT_WIDTH / 2,
    y: center.y - DBML_DATABASE_DEFAULT_HEIGHT / 2,
    width: DBML_DATABASE_DEFAULT_WIDTH,
    height: DBML_DATABASE_DEFAULT_HEIGHT,
    style: { fill: '#111214', stroke: '#303236', textColor: '#eef4fb', headerFill: '#191a1d', dbmlViewLayouts: { version: 1, views: {} } },
    label: { text: name, anchor: 'header', fontSize: 16, textAlign: 'left' },
    layer_index: layerIndex,
    lift: -2,
    parent_node_id: null,
    locked: false,
    hidden: false,
    payload: {
      dbmlDatabase: true,
      dbmlDatabaseId: id,
      dbmlDialect: dialect,
      dbmlContent: content,
      dbmlAppliedContent: content,
      dbmlTheme: 'costruct',
      dbmlShowMetadataTags: true,
    },
    sort_order: sortOrder,
    revision: 0,
  }
}

export function autoLayoutDbml(board: BoardDocument, databaseId: ID, mode: DbmlLayoutMode = dbmlDatabaseLayoutMode(board.nodes[databaseId])) {
  const database = board.nodes[databaseId]
  if (!database || database.node_type !== 'dbmlDatabase') return null
  // Relationship placement keeps its original alphabetical unit ordering and DBML member order.
  const graphLayout = ['dependency', 'force', 'centrality'].includes(mode)
  const sections = orderedDbmlSections(board, databaseId, graphLayout ? 'dbml' : dbmlDatabaseLayoutOrder(database))
  if (graphLayout) {
    sections.groups.sort((a, b) => String(a.node.payload.dbmlQualifiedName).localeCompare(String(b.node.payload.dbmlQualifiedName)))
    sections.ungrouped.sort((a, b) => String(a.payload.dbmlQualifiedName).localeCompare(String(b.payload.dbmlQualifiedName)))
  }
  const groups = sections.groups.map(({ node }) => node)
  const tables = [...sections.groups.flatMap(({ members }) => members), ...sections.ungrouped]
  const item = (table: CanvasNode) => ({ key: String(table.payload.dbmlQualifiedName), width: table.width, height: dbmlTableVisualHeight(board, table) })
  const layout = packedDbmlLayout(
    database,
    sections.groups.map(({ node, members }) => ({ key: String(node.payload.dbmlQualifiedName), members: members.map(item) })),
    sections.ungrouped.map(item),
    mode,
    Object.values(board.edges).filter((edge) => edge.style.dbmlDatabaseId === databaseId && edge.style.dbmlRelationship === true)
      .flatMap((edge) => {
        const from = board.nodes[edge.source_node_id || '']?.payload.dbmlQualifiedName
        const to = board.nodes[edge.target_node_id || '']?.payload.dbmlQualifiedName
        return from && to ? [{ from: String(from), to: String(to) }] : []
      }),
  )
  const lockedGroupIds = new Set(groups.filter((group) => group.locked).map((group) => group.id))
  const patches: Array<{ id: ID; x: number; y: number; width?: number; height?: number }> = tables.map((table) => ({
    id: table.id,
    ...((table.locked || (table.parent_node_id && lockedGroupIds.has(table.parent_node_id)))
      ? { x: table.x, y: table.y }
      : layout.tablePositions.get(String(table.payload.dbmlQualifiedName).toLowerCase()) || { x: table.x, y: table.y }),
  }))
  const tablePatchById = new Map(patches.map((patch) => [patch.id, patch]))
  groups.forEach((group) => {
    const rect = layout.groupRects.get(String(group.payload.dbmlQualifiedName).toLowerCase())
    if (!rect) return
    if (group.locked) {
      patches.push({ id: group.id, x: group.x, y: group.y, width: group.width, height: group.height })
      return
    }
    const members = tables.filter((table) => table.parent_node_id === group.id)
    if (!members.length) { patches.push({ id: group.id, ...rect }); return }
    const left = Math.min(...members.map((table) => tablePatchById.get(table.id)?.x ?? table.x)) - DBML_TABLE_GROUP_PADDING
    const top = Math.min(...members.map((table) => tablePatchById.get(table.id)?.y ?? table.y)) - DBML_TABLE_GROUP_HEADER_HEIGHT - DBML_TABLE_GROUP_PADDING
    const right = Math.max(...members.map((table) => (tablePatchById.get(table.id)?.x ?? table.x) + table.width)) + DBML_TABLE_GROUP_PADDING
    const bottom = Math.max(...members.map((table) => (tablePatchById.get(table.id)?.y ?? table.y) + dbmlTableVisualHeight(board, table))) + DBML_TABLE_GROUP_PADDING
    patches.push({ id: group.id, x: left, y: top, width: right - left, height: bottom - top })
  })
  const width = Math.max(layout.width, ...patches.map((patch) => patch.x + (patch.width || board.nodes[patch.id]?.width || 0) - database.x + DBML_DATABASE_PADDING))
  const height = Math.max(layout.height, ...patches.map((patch) => {
    const node = board.nodes[patch.id]
    const visualHeight = node?.node_type === 'dbmlTable' ? dbmlTableVisualHeight(board, node) : node?.height || 0
    return patch.y + (patch.height || visualHeight) - database.y + DBML_DATABASE_PADDING
  }))
  return { patches, width: database.locked ? database.width : width, height: database.locked ? database.height : height }
}
