import { atom } from 'nanostores'

const STORAGE_KEY = 'costruct-show-bpmn-warnings'

function readStored() {
  try { return localStorage.getItem(STORAGE_KEY) === 'true' } catch { return false }
}

/** On-canvas BPMN warning badges are opt-in; Validate is the default way to review issues. */
export const bpmnCanvasWarningsVisible = atom(readStored())

export function setBpmnCanvasWarningsVisible(visible: boolean) {
  bpmnCanvasWarningsVisible.set(visible)
  try {
    if (visible) localStorage.setItem(STORAGE_KEY, 'true')
    else localStorage.removeItem(STORAGE_KEY)
  } catch { /* The choice still applies for this session. */ }
}
