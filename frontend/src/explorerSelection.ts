export interface ExplorerSelectionState {
  selected: Set<string>
  anchor: string | null
}

export interface ExplorerSelectionGesture {
  toggle?: boolean
  range?: boolean
}

export function updateExplorerSelection(
  state: ExplorerSelectionState,
  key: string,
  logicalOrder: readonly string[],
  gesture: ExplorerSelectionGesture = {},
): ExplorerSelectionState {
  if (gesture.range && state.anchor) {
    const anchorIndex = logicalOrder.indexOf(state.anchor)
    const targetIndex = logicalOrder.indexOf(key)
    if (anchorIndex >= 0 && targetIndex >= 0) {
      const range = logicalOrder.slice(Math.min(anchorIndex, targetIndex), Math.max(anchorIndex, targetIndex) + 1)
      return {
        selected: gesture.toggle ? new Set([...state.selected, ...range]) : new Set(range),
        anchor: state.anchor,
      }
    }
  }

  if (gesture.toggle) {
    const selected = new Set(state.selected)
    if (selected.has(key)) selected.delete(key)
    else selected.add(key)
    return { selected, anchor: key }
  }

  return { selected: new Set([key]), anchor: key }
}

export function orderedExplorerSelection(selected: ReadonlySet<string>, logicalOrder: readonly string[]): string[] {
  return logicalOrder.filter((key) => selected.has(key))
}

export function compactExplorerGrid(
  sizes: ReadonlyArray<{ width: number; height: number }>,
  center: { x: number; y: number },
  gap = 32,
): Array<{ x: number; y: number }> {
  if (!sizes.length) return []
  const columns = Math.ceil(Math.sqrt(sizes.length))
  const rows = Math.ceil(sizes.length / columns)
  const cellWidth = Math.max(...sizes.map((size) => size.width)) + gap
  const cellHeight = Math.max(...sizes.map((size) => size.height)) + gap
  return sizes.map((_, index) => ({
    x: center.x + (index % columns - (columns - 1) / 2) * cellWidth,
    y: center.y + (Math.floor(index / columns) - (rows - 1) / 2) * cellHeight,
  }))
}
