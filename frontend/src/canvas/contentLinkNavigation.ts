import type { ContentLink } from '../types'
import { openExternalContentLink } from '../contentLinks'

export function openContentLink(link: ContentLink, openBoard: (boardId: string, nodeId?: string) => void) {
  if (openExternalContentLink(link)) return true
  if (!link.boardId) return false
  openBoard(link.boardId, link.kind === 'process' ? link.nodeId : undefined)
  return true
}
