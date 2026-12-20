export const DBML_TAB_MARKER_PREFIX = '@costruct-dbml-tab'
export const IMPLICIT_DBML_TAB_ID = 'main'
export const IMPLICIT_DBML_TAB_NAME = 'Main'

const TAB_MARKER_RE = /^\s*\/\/\s*@costruct-dbml-tab\s+(\{.*\})\s*$/

export interface DbmlTab {
  id: string
  name: string
  content: string
  explicit: boolean
  markerLineNumber: number | null
  contentStartLine: number
  contentEndLine: number
  sourceStart: number
  sourceEnd: number
}

export interface DbmlTabSelection {
  startLineNumber: number
  startColumn: number
  endLineNumber: number
  endColumn: number
}

export interface DbmlSourceDiagnostic {
  startLineNumber: number
  startColumn?: number
  endLineNumber?: number
  endColumn?: number
  message: string
}

export interface ParsedDbmlTabs {
  tabs: DbmlTab[]
  hasExplicitTabs: boolean
}

export function createDbmlTabId() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  return `tab-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

export function parseDbmlTabs(rawDbml = ''): ParsedDbmlTabs {
  const text = String(rawDbml ?? '')
  const lines = text.split('\n')
  const lineOffsets: number[] = []
  let offset = 0
  lines.forEach((line) => {
    lineOffsets.push(offset)
    offset += line.length + 1
  })
  const markerRows: Array<{ id: string; name: string; lineIndex: number; lineNumber: number }> = []
  lines.forEach((line, index) => {
    const parsed = parseMarkerLine(line)
    if (parsed) markerRows.push({ ...parsed, lineIndex: index, lineNumber: index + 1 })
  })

  if (!markerRows.length) {
    return {
      tabs: [buildTab({
        id: IMPLICIT_DBML_TAB_ID,
        name: IMPLICIT_DBML_TAB_NAME,
        content: text,
        explicit: false,
        markerLineNumber: null,
        contentStartLine: 1,
        sourceStart: 0,
      })],
      hasExplicitTabs: false,
    }
  }

  const tabs: DbmlTab[] = []
  const firstMarker = markerRows[0]
  const preamble = lines.slice(0, firstMarker.lineIndex).join('\n')
  if (preamble.trim()) {
    tabs.push(buildTab({
      id: IMPLICIT_DBML_TAB_ID,
      name: IMPLICIT_DBML_TAB_NAME,
      content: preamble,
      explicit: false,
      markerLineNumber: null,
      contentStartLine: 1,
      sourceStart: 0,
    }))
  }

  markerRows.forEach((marker, index) => {
    const nextMarker = markerRows[index + 1]
    const contentLines = lines.slice(marker.lineIndex + 1, nextMarker ? nextMarker.lineIndex : lines.length)
    tabs.push(buildTab({
      id: marker.id,
      name: marker.name,
      content: contentLines.join('\n'),
      explicit: true,
      markerLineNumber: marker.lineNumber,
      contentStartLine: marker.lineNumber + 1,
      sourceStart: lineOffsets[marker.lineIndex] + lines[marker.lineIndex].length + 1,
    }))
  })

  return {
    tabs: tabs.length ? tabs : [buildTab({
      id: IMPLICIT_DBML_TAB_ID,
      name: IMPLICIT_DBML_TAB_NAME,
      content: '',
      explicit: false,
      markerLineNumber: null,
      contentStartLine: 1,
      sourceStart: 0,
    })],
    hasExplicitTabs: true,
  }
}

export function serializeDbmlTabs(tabs: readonly DbmlTab[]) {
  const normalized = normalizeDbmlTabs(tabs)
  if (normalized.length === 1 && !normalized[0].explicit) return normalized[0].content
  return normalized.map((tab) => `${buildMarkerLine(tab)}\n${tab.content}`).join('\n')
}

export function appendDbmlTab(tabs: readonly DbmlTab[], name: string, content = '', createId = createDbmlTabId) {
  const cleanName = cleanDbmlTabName(name)
  if (!cleanName || dbmlTabNameExists(tabs, cleanName)) return null
  return [...normalizeDbmlTabs(tabs).map((tab) => ({ ...tab, explicit: true })), tabShell(createId(), cleanName, content)]
}

export function updateDbmlTabContent(tabs: readonly DbmlTab[], tabId: string, content: string) {
  return normalizeDbmlTabs(tabs).map((tab) => tab.id === tabId ? { ...tab, content } : tab)
}

export function renameDbmlTab(tabs: readonly DbmlTab[], tabId: string, name: string) {
  const cleanName = cleanDbmlTabName(name)
  if (!cleanName || dbmlTabNameExists(tabs, cleanName, tabId)) return null
  return normalizeDbmlTabs(tabs).map((tab) => tab.id === tabId ? { ...tab, name: cleanName, explicit: true } : tab)
}

export function moveDbmlTab(tabs: readonly DbmlTab[], tabId: string, direction: -1 | 1) {
  const next = normalizeDbmlTabs(tabs).map((tab) => ({ ...tab, explicit: true }))
  const index = next.findIndex((tab) => tab.id === tabId)
  const target = index + direction
  if (index < 0 || target < 0 || target >= next.length) return next
  const [tab] = next.splice(index, 1)
  next.splice(target, 0, tab)
  return next
}

export function splitDbmlTabBySelection(
  tabs: readonly DbmlTab[],
  tabId: string,
  selection: DbmlTabSelection,
  name: string,
  createId = createDbmlTabId,
) {
  const normalized = normalizeDbmlTabs(tabs)
  const index = normalized.findIndex((tab) => tab.id === tabId)
  const cleanName = cleanDbmlTabName(name)
  if (index < 0 || !cleanName || dbmlTabNameExists(normalized, cleanName)) return null
  const active = normalized[index]
  const start = offsetFromPosition(active.content, selection.startLineNumber, selection.startColumn)
  const end = offsetFromPosition(active.content, selection.endLineNumber, selection.endColumn)
  if (end <= start) return null
  const selectedContent = active.content.slice(start, end)
  if (!selectedContent.trim()) return null
  const next = normalized.map((tab) => ({ ...tab, explicit: true }))
  next[index] = { ...active, explicit: true, content: `${active.content.slice(0, start)}${active.content.slice(end)}` }
  next.splice(index + 1, 0, tabShell(createId(), cleanName, selectedContent))
  return next
}

export function deleteDbmlTab(
  tabs: readonly DbmlTab[],
  tabId: string,
  options: { mode?: 'merge' | 'delete'; targetTabId?: string | null } = {},
) {
  const normalized = normalizeDbmlTabs(tabs)
  const index = normalized.findIndex((tab) => tab.id === tabId)
  if (index < 0) return normalized
  const deleted = normalized[index]
  const remaining = normalized.filter((tab) => tab.id !== tabId)
  if (!remaining.length) return [tabShell(IMPLICIT_DBML_TAB_ID, IMPLICIT_DBML_TAB_NAME, '', false)]
  if (options.mode === 'delete') return remaining.map((tab) => ({ ...tab, explicit: true }))
  const fallbackTarget = remaining[Math.max(0, Math.min(index - 1, remaining.length - 1))]
  const targetId = options.targetTabId || fallbackTarget.id
  return remaining.map((tab) => tab.id === targetId
    ? { ...tab, content: joinTabContent(tab.content, deleted.content), explicit: true }
    : { ...tab, explicit: true })
}

export function diagnosticsByDbmlTab(tabs: readonly DbmlTab[], diagnostics: readonly DbmlSourceDiagnostic[]) {
  const out = new Map<string, DbmlSourceDiagnostic[]>()
  const normalized = normalizeDbmlTabs(tabs)
  diagnostics.forEach((diagnostic) => {
    const tab = normalized.find((candidate) => diagnostic.startLineNumber >= candidate.contentStartLine && diagnostic.startLineNumber <= candidate.contentEndLine)
    if (!tab) return
    const local = {
      ...diagnostic,
      startLineNumber: Math.max(1, diagnostic.startLineNumber - tab.contentStartLine + 1),
      endLineNumber: Math.max(1, (diagnostic.endLineNumber || diagnostic.startLineNumber) - tab.contentStartLine + 1),
    }
    out.set(tab.id, [...(out.get(tab.id) || []), local])
  })
  return out
}

export function dbmlTabForSourceOffset(tabs: readonly DbmlTab[], sourceOffset: number) {
  return tabs.find((tab) => sourceOffset >= tab.sourceStart && sourceOffset <= tab.sourceEnd) || tabs[0]
}

export function dbmlTabNameExists(tabs: readonly Pick<DbmlTab, 'id' | 'name'>[], name: string, exceptId?: string) {
  const key = cleanDbmlTabName(name).toLocaleLowerCase()
  return tabs.some((tab) => tab.id !== exceptId && cleanDbmlTabName(tab.name).toLocaleLowerCase() === key)
}

export function normalizeDbmlTabs(tabs: readonly Partial<DbmlTab>[] = []) {
  const source = tabs.length ? tabs : [tabShell(IMPLICIT_DBML_TAB_ID, IMPLICIT_DBML_TAB_NAME, '', false)]
  const seen = new Set<string>()
  return source.map((tab, index): DbmlTab => {
    let id = String(tab.id || '').trim() || (index === 0 ? IMPLICIT_DBML_TAB_ID : createDbmlTabId())
    if (seen.has(id)) id = createDbmlTabId()
    seen.add(id)
    return {
      id,
      name: cleanDbmlTabName(tab.name) || `${IMPLICIT_DBML_TAB_NAME} ${index + 1}`,
      content: String(tab.content ?? ''),
      explicit: tab.explicit === true,
      markerLineNumber: tab.markerLineNumber ?? null,
      contentStartLine: tab.contentStartLine || 1,
      contentEndLine: tab.contentEndLine || countLines(String(tab.content ?? '')),
      sourceStart: tab.sourceStart || 0,
      sourceEnd: tab.sourceEnd || String(tab.content ?? '').length,
    }
  })
}

function parseMarkerLine(line: string) {
  const match = TAB_MARKER_RE.exec(line)
  if (!match) return null
  try {
    const data = JSON.parse(match[1]) as { id?: unknown; name?: unknown }
    const id = String(data.id || '').trim()
    const name = cleanDbmlTabName(data.name)
    return id && name ? { id, name } : null
  } catch {
    return null
  }
}

function buildMarkerLine(tab: Pick<DbmlTab, 'id' | 'name'>) {
  return `// ${DBML_TAB_MARKER_PREFIX} ${JSON.stringify({ id: tab.id || createDbmlTabId(), name: cleanDbmlTabName(tab.name) || IMPLICIT_DBML_TAB_NAME })}`
}

function buildTab(input: Omit<DbmlTab, 'contentEndLine' | 'sourceEnd'>): DbmlTab {
  return {
    ...input,
    contentEndLine: input.contentStartLine + countLines(input.content) - 1,
    sourceEnd: input.sourceStart + input.content.length,
  }
}

function tabShell(id: string, name: string, content: string, explicit = true): DbmlTab {
  return buildTab({ id, name, content, explicit, markerLineNumber: null, contentStartLine: 1, sourceStart: 0 })
}

function cleanDbmlTabName(name: unknown) {
  return String(name ?? '').replace(/\s+/g, ' ').trim().slice(0, 80)
}

function countLines(text: string) {
  return text.split('\n').length
}

function offsetFromPosition(text: string, lineNumber: number, column: number) {
  const lines = text.split('\n')
  const safeLine = Math.max(1, Math.min(Number(lineNumber) || 1, lines.length))
  const line = lines[safeLine - 1] || ''
  const safeColumn = Math.max(1, Math.min(Number(column) || 1, line.length + 1))
  let offset = 0
  for (let index = 0; index < safeLine - 1; index += 1) offset += lines[index].length + 1
  return offset + safeColumn - 1
}

function joinTabContent(left: string, right: string) {
  if (!right) return left
  if (!left) return right
  return `${left.replace(/\s*$/, '\n\n')}${right.replace(/^\s*/, '')}`
}
