import type { BoardDocument, BoardSnapshot, CanvasNode, ID } from '../types'
import { nodeVisualSize } from '../timeline/visualGeometry'

export type VisualGroupNode = CanvasNode & {
  node_type: 'container'
  payload: CanvasNode['payload'] & { visualGroup: true }
}

export const isVisualGroup = (node: CanvasNode | null | undefined): node is VisualGroupNode =>
  Boolean(node?.node_type === 'container' && node.payload.visualGroup === true)

export const visualGroupMemberIds = (board: BoardDocument, groupId: ID): ID[] =>
  Object.values(board.nodes)
    .filter((node) => node.parent_node_id === groupId)
    .sort((left, right) => left.sort_order - right.sort_order || left.id.localeCompare(right.id))
    .map((node) => node.id)

export const visualGroupDisplayName = (node: CanvasNode): string =>
  node.label.text?.trim() || 'Unnamed visual group'

/** A member leaves a visual group once the centre of its dropped bounds crosses the group boundary. */
export const visualGroupMemberHasExited = (
  board: BoardDocument,
  snapshot: BoardSnapshot,
  memberId: ID,
  position: { x: number; y: number },
): boolean => {
  const member = board.nodes[memberId]
  const group = member?.parent_node_id ? board.nodes[member.parent_node_id] : null
  if (!member || !isVisualGroup(group)) return false
  const size = nodeVisualSize(member, snapshot, board)
  const centerX = position.x + size.width / 2
  const centerY = position.y + size.height / 2
  return centerX < group.x
    || centerX > group.x + group.width
    || centerY < group.y
    || centerY > group.y + group.height
}
