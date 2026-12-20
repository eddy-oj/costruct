import type { ToolName } from '../../types'

/** How far a finger may drift before a touch stops being a tap and becomes a pan. */
export const TOUCH_TAP_SLOP_PX = 8

export type TouchTapGesture = {
  pointerId: number
  origin: { x: number; y: number }
  panning: boolean
}

export type TouchContact = {
  tool: ToolName
  /** The finger landed on a resize, connector or reorder handle that should grab straight away. */
  onDirectHandle: boolean
  /** The finger landed on an item that is already selected and can be dragged. */
  onSelectedMovableNode: boolean
}

/**
 * With the select tool, a single finger never acts on the item under it until
 * the gesture is known: moving pans the board, lifting in place is a tap.
 * Handles and already-selected items keep direct dragging so editing still works.
 */
export function touchContactIsDeferred(contact: TouchContact): boolean {
  return contact.tool === 'select' && !contact.onDirectHandle && !contact.onSelectedMovableNode
}

/** Handles are registered with the node they belong to, or null when they only exist for a selected item. */
export function touchHandleIsDirect(owners: Iterable<string | null>, selectedNodeIds: ReadonlySet<string>): boolean {
  for (const owner of owners) if (owner === null || selectedNodeIds.has(owner)) return true
  return false
}

export function beginTouchTap(pointerId: number, origin: { x: number; y: number }): TouchTapGesture {
  return { pointerId, origin: { x: origin.x, y: origin.y }, panning: false }
}

/** Once the finger leaves the slop circle the gesture stays a pan, even if it comes back. */
export function touchTapAfterMove(gesture: TouchTapGesture, point: { x: number; y: number }, slop = TOUCH_TAP_SLOP_PX): TouchTapGesture {
  if (gesture.panning) return gesture
  if (Math.hypot(point.x - gesture.origin.x, point.y - gesture.origin.y) <= slop) return gesture
  return { ...gesture, panning: true }
}
