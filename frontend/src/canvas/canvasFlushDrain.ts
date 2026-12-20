/** Explicit actions (rename, Validate, version) must finish the successful
 * recovery/restore phases first. Stop on failure or unchanged intent rather
 * than repeatedly sending a rejected or unrepresentable change. */
export async function drainCanvasFlush(options: {
  current: () => boolean
  flush: () => Promise<void>
  remaining: () => string | null
  failed: () => boolean
  stalled: () => void
}) {
  const seen = new Set<string>()
  if (!options.current()) return
  const first = options.remaining()
  if (first !== null) seen.add(first)
  do {
    await options.flush()
    if (!options.current() || options.failed()) return
    const next = options.remaining()
    if (next === null) return
    if (seen.has(next)) { options.stalled(); return }
    seen.add(next)
  } while (options.current())
}
