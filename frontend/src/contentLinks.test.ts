import { afterEach, describe, expect, it, vi } from 'vitest'
import { contentLinkTitle, contentLinks, openExternalContentLink } from './contentLinks'
import type { CanvasNode, ContentLink } from './types'

const node = (payload: Record<string, unknown>): Pick<CanvasNode, 'payload'> => ({ payload })

afterEach(() => vi.unstubAllGlobals())

describe('content links', () => {
  it('reads only supported link records and supplies useful fallback titles', () => {
    const links = contentLinks(node({ contentLinks: [
      { id: 'one', kind: 'board', label: '', boardId: 'board-one' },
      { id: 'two', kind: 'url', label: 'Runbook', url: 'https://example.com' },
      { id: 'three', kind: 'unsupported', label: 'Ignored' },
      null,
    ] }))

    expect(links).toHaveLength(2)
    expect(contentLinkTitle(links[0])).toBe('Linked board')
    expect(contentLinkTitle(links[1])).toBe('Runbook')
  })

  it('opens web links in a separate, isolated tab and leaves internal links to board navigation', () => {
    const open = vi.fn()
    vi.stubGlobal('window', { open })

    expect(openExternalContentLink({ id: 'web', kind: 'url', label: 'Docs', url: 'https://example.com' })).toBe(true)
    expect(open).toHaveBeenCalledWith('https://example.com', '_blank', 'noopener,noreferrer')
    expect(openExternalContentLink({ id: 'board', kind: 'board', label: 'Board', boardId: 'board-one' } satisfies ContentLink)).toBe(false)
  })

})
