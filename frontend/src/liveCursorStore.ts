import { atom, type ReadableAtom } from 'nanostores'

import type { LiveProjectCursor } from './types'

const DEFAULT_CURSOR_TTL_MS = 10_000

export function liveCursorExpiryAt(cursor: LiveProjectCursor, ttlMs = DEFAULT_CURSOR_TTL_MS) {
  return Date.parse(cursor.observedAt) + ttlMs
}

export function pruneExpiredLiveCursors(cursors: LiveProjectCursor[], now: number, ttlMs = DEFAULT_CURSOR_TTL_MS) {
  return cursors.filter((cursor) => liveCursorExpiryAt(cursor, ttlMs) > now)
}

export interface LiveCursorStore {
  cursors: ReadableAtom<LiveProjectCursor[]>
  update: (updater: (current: LiveProjectCursor[]) => LiveProjectCursor[]) => void
  clear: () => void
  destroy: () => void
}

/**
 * Keeps short-lived presence state outside Workspace. The timer is scheduled
 * for the next real expiry and never publishes when the value is unchanged.
 */
export function createLiveCursorStore(ttlMs = DEFAULT_CURSOR_TTL_MS): LiveCursorStore {
  const cursors = atom<LiveProjectCursor[]>([])
  let expiryTimer: ReturnType<typeof setTimeout> | null = null
  let destroyed = false

  const scheduleExpiry = () => {
    if (expiryTimer !== null) clearTimeout(expiryTimer)
    expiryTimer = null
    if (destroyed) return
    const current = cursors.get()
    if (!current.length) return
    const nextExpiry = Math.min(...current.map((cursor) => liveCursorExpiryAt(cursor, ttlMs)))
    expiryTimer = setTimeout(expire, Math.max(0, nextExpiry - Date.now()) + 1)
  }

  const publish = (next: LiveProjectCursor[]) => {
    const current = cursors.get()
    if (next === current || (next.length === current.length && next.every((cursor, index) => cursor === current[index]))) {
      scheduleExpiry()
      return
    }
    cursors.set(next)
    scheduleExpiry()
  }

  function expire() {
    expiryTimer = null
    const current = cursors.get()
    const next = pruneExpiredLiveCursors(current, Date.now(), ttlMs)
    if (next.length !== current.length) cursors.set(next)
    scheduleExpiry()
  }

  return {
    cursors,
    update: (updater) => publish(updater(cursors.get())),
    clear: () => publish([]),
    destroy: () => {
      destroyed = true
      if (expiryTimer !== null) clearTimeout(expiryTimer)
      expiryTimer = null
    },
  }
}
