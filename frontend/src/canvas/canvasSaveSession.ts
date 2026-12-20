import { assertAuthSession, authSessionRevision, onAuthSessionChange } from '../authSession'
import { classifyBoardSyncChanges } from '../boardSync'
import { apiForAuthSession } from '../sessionBoundApi'
import type { BoardDocument } from '../types'
import type { CanvasStore } from './engine/store'
import { keepUnsavedCanvasChanges } from './unsavedCanvasChanges'

export function createCanvasSaveSession<T extends Record<string, (...args: never[]) => Promise<unknown>>>(
  api: T, store: CanvasStore, recoveryKey: string, getBaseline: () => BoardDocument | null,
  onEnd: () => void,
  preserveRecovery?: (baseline: BoardDocument, current: BoardDocument) => unknown,
) {
  const session = authSessionRevision()
  let active = true
  const current = () => active && authSessionRevision() === session
  const check = () => {
    assertAuthSession(session)
    if (!active) throw new Error('This board was closed. Reopen it to continue editing.')
  }
  const preservePending = () => {
    const baseline = getBaseline()
    if (baseline?.id === store.doc.board.id) {
      if (preserveRecovery) preserveRecovery(baseline, store.doc.board)
      else if (classifyBoardSyncChanges(baseline, store.doc.board).hasContentChanges) keepUnsavedCanvasChanges(recoveryKey, baseline, store.doc.board)
    }
  }
  const pagehide = () => { if (current()) preservePending() }
  window.addEventListener('pagehide', pagehide)
  const end = () => {
    if (!active) return
    preservePending()
    active = false
    window.removeEventListener('pagehide', pagehide)
    onEnd()
  }
  const unsubscribe = onAuthSessionChange(end)
  return {
    api: apiForAuthSession(api, session, check), current,
    own: <V,>(value: V): V => { check(); return value },
    dispose: () => { end(); unsubscribe() },
  }
}
