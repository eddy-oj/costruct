/** Client account boundaries; server permissions remain authoritative. */
let revision = 0
const changes = new EventTarget()
export const authSessionRevision = () => revision
export function onAuthSessionChange(listener: () => void) {
  changes.addEventListener('change', listener)
  return () => changes.removeEventListener('change', listener)
}
export function invalidateAuthSession() {
  revision++
  changes.dispatchEvent(new Event('change'))
}
export class AuthSessionChangedError extends Error {
  readonly code = 'auth_session_changed'
  constructor() { super('Your account changed. Try this action again.') }
}
export function assertAuthSession(expected: number) {
  if (expected !== revision) throw new AuthSessionChangedError()
}
