export interface BoardRoute {
  projectId: string
  boardId: string
}

export const COSTRUCT_HISTORY_STATE_KEY = 'costructNavigation'

export type CostructHistoryTarget =
  | { kind: 'board'; route: BoardRoute }
  | { kind: 'projects' }

export type CostructHistoryEntry = {
  kind: 'board' | 'projects' | 'public'
  route?: BoardRoute
  backTarget?: CostructHistoryTarget
}

export function boardRouteFromPath(pathname: string): BoardRoute | null {
  const match = pathname.match(/^\/projects\/([^/]+)\/boards\/([^/]+)\/?$/)
  if (!match) return null
  try {
    return { projectId: decodeURIComponent(match[1]), boardId: decodeURIComponent(match[2]) }
  } catch {
    return null
  }
}

export function boardPath(route: BoardRoute): string {
  return `/projects/${encodeURIComponent(route.projectId)}/boards/${encodeURIComponent(route.boardId)}`
}

export function costructHistoryEntryFromPath(pathname: string): CostructHistoryEntry {
  const route = boardRouteFromPath(pathname)
  if (route) return { kind: 'board', route }
  if (pathname === '/projects') return { kind: 'projects' }
  return { kind: 'public' }
}

export function costructHistoryTarget(entry: CostructHistoryEntry | null | undefined): CostructHistoryTarget | undefined {
  if (entry?.kind === 'board' && entry.route) return { kind: 'board', route: entry.route }
  if (entry?.kind === 'projects') return { kind: 'projects' }
  return undefined
}

export function readCostructHistoryEntry(state: unknown = window.history.state): CostructHistoryEntry | null {
  if (!state || typeof state !== 'object') return null
  const entry = (state as Record<string, unknown>)[COSTRUCT_HISTORY_STATE_KEY]
  if (!entry || typeof entry !== 'object') return null
  const value = entry as CostructHistoryEntry
  if (!['board', 'projects', 'public'].includes(value.kind)) return null
  return value
}

export function withCostructHistoryEntry(state: unknown, entry: CostructHistoryEntry) {
  return {
    ...(state && typeof state === 'object' ? state as Record<string, unknown> : {}),
    [COSTRUCT_HISTORY_STATE_KEY]: entry,
  }
}
