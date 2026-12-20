export const BLOCKER_PREFIX = 'BLOCKED — '

const STRUCTURED_BLOCKER = /^\s*BLOCKED\s*[—–-]\s*([^\r\n]+)(?:\r?\n|$)/i

export function parseBlockerNotes(description: string) {
  const trimmed = description.trim()
  if (!trimmed) return { blocker: '', supportingNotes: '' }

  const structured = trimmed.match(STRUCTURED_BLOCKER)
  if (structured) {
    return {
      blocker: structured[1].trim(),
      supportingNotes: trimmed.slice(structured[0].length).trim(),
    }
  }

  const [firstLine, ...remainingLines] = trimmed.split(/\r?\n/)
  return { blocker: firstLine.trim(), supportingNotes: remainingLines.join('\n').trim() }
}

export function formatBlockerNotes(blocker: string, supportingNotes: string) {
  const firstLine = `${BLOCKER_PREFIX}${blocker.trim()}`
  const supporting = supportingNotes.trim()
  return supporting ? `${firstLine}\n\n${supporting}` : firstLine
}

export function blockerFirstLine(description: string) {
  const { blocker } = parseBlockerNotes(description)
  return blocker ? `${BLOCKER_PREFIX}${blocker}` : ''
}
