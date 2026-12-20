/** Fit the complete source to a measured width, including the ellipsis itself. */
export function fitDbmlPreview(source: string, width: number, measure: (text: string) => number): string {
  const text = source.trim().replace(/\s+/g, ' ')
  if (measure(text) <= width) return text
  if (measure('…') > width) return ''
  const characters = Array.from(text)
  let low = 0
  let high = characters.length
  while (low < high) {
    const mid = Math.ceil((low + high) / 2)
    if (measure(characters.slice(0, mid).join('') + '…') <= width) low = mid
    else high = mid - 1
  }
  return characters.slice(0, low).join('') + '…'
}

export function dbmlNotes(value: unknown, kind: 'table' | 'group' = 'table') {
  const original = String(value ?? '')
  return original.trim() ? original : `No ${kind} notes`
}
