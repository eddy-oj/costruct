export const CONTENT_LINK_CONTROL_HEIGHT = 22
/** The destination chip sits at the bottom-left, so the bottom-right corner only keeps its usual inset. */
export const CONTENT_LINK_CONTROL_RESERVED_WIDTH = 16
export const CONTENT_LINK_CONTROL_BOTTOM_INSET = CONTENT_LINK_CONTROL_HEIGHT + 14

/** The text on a linked card's chip: where the link goes, or how many links there are. */
export function contentLinkControlLabel(linkCount: number, pending = false, destination = '') {
  if (pending) return 'Links…'
  if (linkCount > 1) return `${linkCount} links ▾`
  const name = destination.trim()
  return `↗ ${name || (linkCount === 1 ? 'Open link' : 'Open')}`
}
