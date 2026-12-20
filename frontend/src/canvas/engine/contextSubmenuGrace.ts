export const CONTEXT_SUBMENU_CLOSE_GRACE_MS = 400

export function createContextSubmenuCloseGrace(onClose: () => void, delay = CONTEXT_SUBMENU_CLOSE_GRACE_MS) {
  let timer: number | null = null
  const cancel = () => {
    if (timer === null) return
    window.clearTimeout(timer)
    timer = null
  }
  const schedule = () => {
    cancel()
    timer = window.setTimeout(() => {
      timer = null
      onClose()
    }, delay)
  }
  return { cancel, schedule }
}
