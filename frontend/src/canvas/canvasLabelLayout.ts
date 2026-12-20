const DEFAULT_LINE_HEIGHT_RATIO = 1.2
const DEFAULT_MAX_LINES = 3

export interface CanvasLabelLayout {
  lines: string[]
  text: string
  lineHeight: number
  truncated: boolean
}

interface CanvasLabelLayoutOptions {
  maxLines?: number
  lineHeightRatio?: number
  measureText?: (text: string) => number
}

function characterWidth(character: string, fontSize: number) {
  if (character === ' ') return fontSize * .3
  if (/[ilI1.,'`:;|!]/.test(character)) return fontSize * .28
  if (/[MW@%&#]/.test(character)) return fontSize * .86
  if (/[A-Z0-9]/.test(character)) return fontSize * .61
  return fontSize * .53
}

export function measureCanvasLabel(text: string, fontSize: number) {
  return [...text].reduce((width, character) => width + characterWidth(character, fontSize), 0)
}

function splitToken(token: string, availableWidth: number, measureText: (text: string) => number) {
  const parts: string[] = []
  let part = ''
  for (const character of token) {
    if (part && measureText(part + character) > availableWidth) {
      parts.push(part)
      part = character
    } else part += character
  }
  if (part) parts.push(part)
  return parts
}

function wrapCanvasLabel(text: string, availableWidth: number, measureText: (text: string) => number) {
  const lines: string[] = []
  const paragraphs = String(text || '').replace(/\r\n?/g, '\n').split('\n')
  for (const paragraph of paragraphs) {
    const words = paragraph.trim().split(/\s+/).filter(Boolean)
    if (!words.length) {
      if (lines.length) lines.push('')
      continue
    }
    let line = ''
    for (const word of words) {
      const tokens = measureText(word) > availableWidth
        ? splitToken(word, availableWidth, measureText)
        : [word]
      for (const token of tokens) {
        const candidate = line ? `${line} ${token}` : token
        if (line && measureText(candidate) > availableWidth) {
          lines.push(line)
          line = token
        } else line = candidate
      }
    }
    if (line) lines.push(line)
  }
  return lines
}

function ellipsizeCanvasLabel(text: string, availableWidth: number, measureText: (text: string) => number) {
  const ellipsis = '…'
  let result = text.trimEnd()
  while (result && measureText(`${result}${ellipsis}`) > availableWidth) {
    result = result.slice(0, -1).trimEnd()
  }
  return `${result}${ellipsis}`
}

export function canvasLabelLayout(
  text: string,
  availableWidth: number,
  availableHeight: number,
  fontSize: number,
  options: CanvasLabelLayoutOptions = {},
): CanvasLabelLayout {
  const width = Math.max(fontSize, availableWidth)
  const lineHeight = Math.max(1, fontSize * (options.lineHeightRatio || DEFAULT_LINE_HEIGHT_RATIO))
  const heightCapacity = Math.max(1, Math.floor(Math.max(lineHeight, availableHeight) / lineHeight))
  const maximumLines = Math.max(1, Math.min(options.maxLines || DEFAULT_MAX_LINES, heightCapacity))
  const measureText = options.measureText || ((value: string) => measureCanvasLabel(value, fontSize))
  const wrapped = wrapCanvasLabel(String(text || '').trim(), width, measureText)
  const truncated = wrapped.length > maximumLines
  const lines = wrapped.slice(0, maximumLines)
  if (truncated && lines.length) lines[lines.length - 1] = ellipsizeCanvasLabel(lines[lines.length - 1], width, measureText)
  return { lines, text: lines.join('\n'), lineHeight, truncated }
}
