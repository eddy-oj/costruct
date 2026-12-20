export const MOBILE_MODAL_INPUT_QUERY = '(max-width: 760px), (pointer: coarse)'

// Let mobile users read a newly opened modal before they choose to summon the keyboard.
export function shouldAutoFocusModalInput(): boolean {
  if (typeof window === 'undefined') return false
  if (typeof window.matchMedia !== 'function') return window.innerWidth > 760
  return !window.matchMedia(MOBILE_MODAL_INPUT_QUERY).matches
}
