export const BPMN_LANE_HEADER_MIN_WIDTH = 74
export const BPMN_LANE_HEADER_MAX_WIDTH = 120
export const BPMN_LANE_HEADER_DEFAULT_FONT_SIZE = 16
export const BPMN_LANE_HEADER_MIN_LAYOUT_FONT_SIZE = 12
export const BPMN_LANE_HEADER_MAX_LINES = 3

export interface BpmnLaneHeaderLayout {
  width: number
  fontSize: number
  lines: string[]
  truncated: boolean
}

/** Deterministic text measurement shared with the server-side export contract. */
export function measureBpmnLaneTitle(text: string, fontSize: number) {
  let width = 0
  for (const character of text) {
    const ratio = /[\silI1|.,:;'`!]/.test(character)
      ? .32
      : /[MW@#%&]/.test(character)
        ? .88
        : /[A-Z]/.test(character)
          ? .68
          : .54
    width += fontSize * ratio
  }
  return width
}

function splitToken(token: string, available: number, fontSize: number) {
  const parts: string[] = []
  let part = ''
  for (const character of token) {
    if (part && measureBpmnLaneTitle(part + character, fontSize) > available) {
      parts.push(part)
      part = character
    } else part += character
  }
  if (part) parts.push(part)
  return parts
}

function wrapTitle(title: string, available: number, fontSize: number) {
  const lines: string[] = []
  let line = ''
  for (const value of title.split(/\s+/)) {
    for (const token of splitToken(value, available, fontSize)) {
      const candidate = line ? `${line} ${token}` : token
      if (line && measureBpmnLaneTitle(candidate, fontSize) > available) {
        lines.push(line)
        line = token
      } else line = candidate
    }
  }
  if (line) lines.push(line)
  return lines
}

function ellipsize(text: string, available: number, fontSize: number) {
  const ellipsis = '…'
  let result = text
  while (result && measureBpmnLaneTitle(result + ellipsis, fontSize) > available) result = result.slice(0, -1).trimEnd()
  return `${result}${ellipsis}`
}

/** Fit a rotated lane title into at most three lines and return its rail width. */
export function bpmnLaneHeaderLayout(title: string, railLength: number): BpmnLaneHeaderLayout {
  const normalized = title.trim() || 'Lane'
  const available = Math.max(24, railLength - 24)
  for (let fontSize = BPMN_LANE_HEADER_DEFAULT_FONT_SIZE; fontSize >= BPMN_LANE_HEADER_MIN_LAYOUT_FONT_SIZE; fontSize -= 1) {
    const lines = wrapTitle(normalized, available, fontSize)
    if (lines.length <= BPMN_LANE_HEADER_MAX_LINES) {
      return {
        width: Math.min(BPMN_LANE_HEADER_MAX_WIDTH, Math.max(BPMN_LANE_HEADER_MIN_WIDTH, Math.ceil(24 + lines.length * fontSize * 1.25))),
        fontSize,
        lines,
        truncated: false,
      }
    }
  }
  const fontSize = BPMN_LANE_HEADER_MIN_LAYOUT_FONT_SIZE
  const lines = wrapTitle(normalized, available, fontSize)
  const retained = lines.slice(0, BPMN_LANE_HEADER_MAX_LINES)
  retained[BPMN_LANE_HEADER_MAX_LINES - 1] = ellipsize(
    lines.slice(BPMN_LANE_HEADER_MAX_LINES - 1).join(' '),
    available,
    fontSize,
  )
  return { width: BPMN_LANE_HEADER_MAX_WIDTH, fontSize, lines: retained, truncated: true }
}
