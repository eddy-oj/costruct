import { jsonEqual } from './jsonEqual'
/** Merge an acknowledgement while retaining edits made after it was sent. */
const missing = Symbol('missing')
function same(a: unknown, b: unknown) {
  if (a === missing || b === missing) return a === b
  return jsonEqual(a, b)
}
function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}
function copy(value: unknown) { return value === missing ? missing : structuredClone(value) }
function merge(before: unknown, current: unknown, saved: unknown): unknown {
  if (same(before, current)) return copy(saved)
  if (record(before) && record(current) && record(saved)) {
    const result: Record<string, unknown> = {}
    for (const key of new Set([...Object.keys(current), ...Object.keys(saved)])) {
      const value = merge(Object.hasOwn(before, key) ? before[key] : missing,
        Object.hasOwn(current, key) ? current[key] : missing, Object.hasOwn(saved, key) ? saved[key] : missing)
      if (value !== missing) result[key] = value
    }
    return result
  }
  return copy(current)
}
export function mergeSavedCanvasRow<T extends { revision: number }>(before: T, current: T, saved: T): T {
  return { ...(merge(before, current, saved) as T), revision: saved.revision }
}
