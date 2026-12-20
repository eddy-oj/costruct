// Opt-in local diagnostics for repeatable Chrome interaction checks.
// Records durations and request paths only; never records labels, bodies or credentials.
type Interaction = { id: number; kind: string; started: number; inputAt: number; completed?: number; paintMs?: number; requests: Array<{ method: string; path: string; status: number; responseMs: number; savedMs: number }> }
const enabled = (import.meta as unknown as { env: { DEV: boolean } }).env.DEV && new URLSearchParams(location.search).get('canvasTiming') === '1'
let current: Interaction | undefined
let pending: Interaction | undefined
const interactions: Interaction[] = []
const publish = () => { document.documentElement.dataset.canvasTimings = JSON.stringify(interactions) }

if (enabled) {
  const begin = (kind: string) => {
    current = { id: (interactions.at(-1)?.id || 0) + 1, kind, started: performance.now(), inputAt: performance.now(), requests: [] }
    interactions.push(current)
    if (interactions.length > 100) interactions.shift()
    publish()
  }
  window.addEventListener('pointerdown', () => begin('pointer'), true)
  for (const eventName of ['input', 'change']) window.addEventListener(eventName, event => {
    if (!(event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement || event.target instanceof HTMLSelectElement)) return
    begin(eventName)
    if (current) current.completed = performance.now()
  }, true)
  window.addEventListener('pointermove', event => {
    if (current && event.buttons === 1 && event.target instanceof HTMLCanvasElement) {
      current.inputAt = performance.now()
      markCanvasEditForTiming() // Include the actual dragged-object preview.
    }
  }, true)
  window.addEventListener('pointerup', () => {
    if (current) { current.completed = performance.now(); current.inputAt = current.completed }
  }, true)
  window.addEventListener('keydown', event => {
    if (['Enter', 'Delete', 'Backspace', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'z'].includes(event.key)) begin('keyboard')
  }, true)
  const original = window.fetch.bind(window)
  window.fetch = async (...args) => {
    const started = performance.now(), interaction = current
    const response = await original(...args)
    const url = new URL(typeof args[0] === 'string' ? args[0] : args[0] instanceof Request ? args[0].url : args[0].href, location.href)
    const method = String(args[1]?.method || (args[0] instanceof Request ? args[0].method : 'GET')).toUpperCase()
    if (interaction && url.origin === location.origin && url.pathname.startsWith('/api/') && !url.pathname.includes('/auth/')) {
      void response.clone().arrayBuffer().then(() => {
        const ended = performance.now()
        interaction.requests.push({ method, path: url.pathname, status: response.status, responseMs: ended - started, savedMs: ended - (interaction.completed ?? interaction.started) })
        publish()
      }).catch(() => {})
    }
    return response
  }
}

export function markCanvasEditForTiming() {
  if (enabled && current && current.paintMs === undefined) pending = current
}

export function recordCanvasPaintForTiming() {
  if (!pending) return
  const interaction = pending
  pending = undefined
  const inputAt = interaction.inputAt
  requestAnimationFrame(() => {
    interaction.paintMs ??= performance.now() - inputAt
    publish()
  })
}
