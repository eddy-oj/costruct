export function compareExplorerEntries(left: { name: string; id: string }, right: { name: string; id: string }): number {
  return left.name.localeCompare(right.name, undefined, { sensitivity: 'base', numeric: true }) || left.id.localeCompare(right.id)
}
