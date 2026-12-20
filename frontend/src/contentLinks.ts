import type { CanvasNode, ContentLink } from './types'

export const CONTENT_LINKS_KEY = 'contentLinks'
export const MAX_CONTENT_LINKS = 8

export function contentLinks(node: Pick<CanvasNode, 'payload'> | null | undefined): ContentLink[] {
  const value = node?.payload?.[CONTENT_LINKS_KEY]
  if (!Array.isArray(value)) return []
  return value.filter((item): item is ContentLink => Boolean(
    item && typeof item === 'object'
    && typeof (item as ContentLink).id === 'string'
    && typeof (item as ContentLink).label === 'string'
    && ['board', 'process', 'url'].includes(String((item as ContentLink).kind)),
  )).slice(0, MAX_CONTENT_LINKS)
}

export function contentLinkTitle(link: ContentLink) {
  return link.label.trim() || (link.kind === 'url' ? link.url || 'Web link' : link.kind === 'process' ? 'Linked process' : 'Linked board')
}

export function openExternalContentLink(link: ContentLink) {
  if (link.kind !== 'url' || !link.url) return false
  window.open(link.url, '_blank', 'noopener,noreferrer')
  return true
}
