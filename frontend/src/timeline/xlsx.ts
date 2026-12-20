import { strFromU8, strToU8, unzipSync, zipSync } from 'fflate'
import { assertSafeXmlMember, FILE_LIMITS, readSafeXlsxBytes } from '../fileSafety'
import type { Assignment, Task, TaskDeliverable, TimelineDependency, TimelineLane, TimelineTask } from '../types'
import { buildWbsRows } from './wbs'

export const TIMELINE_FIXED_COLUMNS = [
  { key: 'outline', label: 'Outline' },
  { key: 'activity', label: 'Activity' },
  { key: 'lane', label: 'Lane' },
  { key: 'start', label: 'Start' },
  { key: 'finish', label: 'Finish' },
  { key: 'status', label: 'Status' },
  { key: 'notes', label: 'Notes' },
  { key: 'progress', label: 'Progress' },
  { key: 'assignments', label: 'Assignments' },
  { key: 'dependencies', label: 'Dependencies' },
  { key: 'deliverables', label: 'Deliverables' },
] as const

export const TIMELINE_ASSIGNMENT_COLUMNS = [
  { key: 'responsible', label: 'Responsible' },
  { key: 'accountable', label: 'Accountable' },
  { key: 'consulted', label: 'Consulted' },
  { key: 'informed', label: 'Informed' },
] as const

export interface TimelineXlsxExportSettings {
  headerBackgroundColor: string
  headerTextColor: string
  assignmentLayout: 'combined' | 'separate'
}

export const DEFAULT_TIMELINE_XLSX_EXPORT_SETTINGS: TimelineXlsxExportSettings = {
  headerBackgroundColor: '#000000',
  headerTextColor: '#ffffff',
  assignmentLayout: 'combined',
}

export type TimelineColumnKey = typeof TIMELINE_FIXED_COLUMNS[number]['key']
export type TimelineAssignmentColumnKey = typeof TIMELINE_ASSIGNMENT_COLUMNS[number]['key']
export type TimelineImportTarget = TimelineColumnKey | `assignment:${TimelineAssignmentColumnKey}` | 'metadata' | 'ignore'
export type MissingDateStrategy = 'closest_parent' | 'timeline_fallback' | 'skip_row'

export interface TimelineWorkbookColumn {
  index: number
  header: string
  samples: string[]
  suggestedTarget: TimelineImportTarget
  confidence: number
}

export interface TimelineWorkbookInspection {
  columns: TimelineWorkbookColumn[]
  rows: string[][]
  deliverables?: TimelineDeliverableImportRow[] | null
  contract?: { schemaVersion: string; projectId: string; timelineId: string; exportedAt: string } | null
}

export interface TimelineImportRow {
  rowNumber: number
  outline: string
  activity: string
  lane: string
  start: string
  finish: string
  status: string
  notes: string | null
  progress: string
  assignments: string
  dependencies: string
  deliverables: string
  metadata: Record<string, string>
}

export type TimelineDeliverablesImportMode = 'merge' | 'replace'

export interface TimelineDeliverableImportRow {
  rowNumber: number
  activityId: string
  outline: string
  activity: string
  externalKey: string
  kind: TaskDeliverable['kind'] | string
  title: string
  status: TaskDeliverable['status'] | string
  resourceId: string
  repository: string
  sourceRevision: string
  repositoryPath: string
  sha256: string
  url: string
  notes: string
  sortOrder: string
}

export interface TimelineImportIssue {
  severity: 'error' | 'warning'
  category: string
  rowNumber: number | null
  message: string
}

export interface TimelineImportReport {
  dryRun: boolean
  canImport: boolean
  revision?: number
  summary: {
    totalRows: number
    acceptedRows: number
    skippedRows: number
    createdActivities: number
    updatedActivities: number
    createdLanes: number
    createdAssignments: number
    createdDependencies: number
    createdProjectUsers?: number
    createdDeliverables?: number
    updatedDeliverables?: number
    removedDeliverables?: number
    unchangedDeliverables?: number
  }
  issues: TimelineImportIssue[]
}

const escapeXml = (value: unknown) => String(value ?? '')
  .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;')

const columnName = (index: number) => {
  let value = index + 1
  let output = ''
  while (value) {
    value -= 1
    output = String.fromCharCode(65 + value % 26) + output
    value = Math.floor(value / 26)
  }
  return output
}

const columnIndex = (reference: string) => {
  const letters = reference.match(/^[A-Z]+/i)?.[0].toUpperCase() || 'A'
  return [...letters].reduce((value, letter) => value * 26 + letter.charCodeAt(0) - 64, 0) - 1
}

export function timelineMetadataKeys(schedules: TimelineTask[], tasks: Task[]): string[] {
  const scheduledTaskIds = new Set(schedules.map((item) => item.task_id))
  return [...new Set(tasks.filter((task) => scheduledTaskIds.has(task.id)).flatMap((task) => Object.keys(task.metadata_values || {})))]
    .filter((key) => !key.startsWith('_costruct_'))
}

export function exportTimelineXlsx(
  title: string,
  schedules: TimelineTask[],
  tasks: Task[],
  lanes: TimelineLane[],
  assignments: Assignment[],
  dependencies: TimelineDependency[] = [],
  settings: TimelineXlsxExportSettings = DEFAULT_TIMELINE_XLSX_EXPORT_SETTINGS,
  deliverables: TaskDeliverable[] = [],
) {
  const taskMap = new Map(tasks.map((task) => [task.id, task]))
  const laneMap = new Map(lanes.map((lane) => [lane.id, lane.label]))
  const rows = buildWbsRows(schedules, [...lanes].sort((a, b) => a.sort_order - b.sort_order).map((lane) => lane.id))
  const outlineByItem = new Map(rows.map((row) => [row.item.id, row.code]))
  const metadataKeys = timelineMetadataKeys(schedules, tasks)
  const fixedHeaders = TIMELINE_FIXED_COLUMNS.flatMap((column) => column.key === 'assignments' && settings.assignmentLayout === 'separate'
    ? TIMELINE_ASSIGNMENT_COLUMNS.map((assignmentColumn) => assignmentColumn.label)
    : [column.label])
  const headers = [...fixedHeaders, ...metadataKeys.map((key) => key.toLocaleLowerCase() === 'deliverables' ? 'Deliverables (legacy metadata)' : key)]
  const values = rows.map((row) => {
    const task = taskMap.get(row.item.task_id)
    const taskAssignments = assignments.filter((item) => item.task_id === row.item.task_id)
    const assigned = taskAssignments.map((item) => `${item.subject_label} (${item.responsibility})`).join(', ')
    const assignmentValues = settings.assignmentLayout === 'separate'
      ? TIMELINE_ASSIGNMENT_COLUMNS.map((column) => taskAssignments.filter((item) => item.responsibility === column.key).map((item) => item.subject_label).join(', '))
      : [assigned]
    const predecessors = dependencies.filter((item) => item.successor_id === row.item.id).map((item) => {
      const type = ({ finish_to_start: 'FS', start_to_start: 'SS', finish_to_finish: 'FF', start_to_finish: 'SF' } as const)[item.dependency_type]
      const lag = item.lag_days >= 0 ? `+${item.lag_days}` : String(item.lag_days)
      return `${outlineByItem.get(item.predecessor_id) || item.predecessor_id} ${type}${lag}d`
    }).join(', ')
    const taskDeliverables = deliverables.filter((item) => item.task_id === row.item.task_id).sort((a, b) => a.sort_order - b.sort_order || a.id.localeCompare(b.id))
    const deliverableSummary = taskDeliverables.length
      ? `${taskDeliverables.length} ${taskDeliverables.length === 1 ? 'deliverable' : 'deliverables'}: ${taskDeliverables.map((item) => item.title).join('; ')}`
      : ''
    return [
      row.code, task?.title, laneMap.get(row.item.lane_id), row.item.start_date, row.item.finish_date,
      task?.status, task?.description, task?.progress, ...assignmentValues, predecessors, deliverableSummary,
      ...metadataKeys.map((key) => task?.metadata_values?.[key]),
    ]
  })
  const cell = (value: unknown, row: number, column: number) => `<c r="${columnName(column)}${row}"${row === 1 ? ' s="1"' : ''} t="inlineStr"><is><t>${escapeXml(value)}</t></is></c>`
  const sheetRows = [headers, ...values].map((row, index) => `<row r="${index + 1}">${row.map((value, column) => cell(value, index + 1, column)).join('')}</row>`).join('')
  const lastColumn = columnName(headers.length - 1)
  const excelColor = (value: string, fallback: string) => `FF${(/^#[0-9a-f]{6}$/i.test(value) ? value : fallback).slice(1).toUpperCase()}`
  const headerBackgroundColor = excelColor(settings.headerBackgroundColor, DEFAULT_TIMELINE_XLSX_EXPORT_SETTINGS.headerBackgroundColor)
  const headerTextColor = excelColor(settings.headerTextColor, DEFAULT_TIMELINE_XLSX_EXPORT_SETTINGS.headerTextColor)
  const deliverableHeaders = ['Activity ID', 'Outline', 'Activity', 'Deliverable Key', 'Kind', 'Title', 'Status', 'Costruct Resource ID', 'Repository', 'Source Revision', 'Repository Path', 'SHA-256', 'URL', 'Notes', 'Sort Order']
  const scheduleByTask = new Map(rows.map((row) => [row.item.task_id, row]))
  const deliverableValues = deliverables
    .filter((item) => scheduleByTask.has(item.task_id))
    .sort((a, b) => scheduleByTask.get(a.task_id)!.code.localeCompare(scheduleByTask.get(b.task_id)!.code, undefined, { numeric: true }) || a.sort_order - b.sort_order || a.id.localeCompare(b.id))
    .map((item) => {
      const row = scheduleByTask.get(item.task_id)!
      const task = taskMap.get(item.task_id)
      const resourceId = item.project_document_id || item.board_id || item.bpmn_definition_id || item.project_version_id || ''
      return [item.task_id, row.code, task?.title || '', item.external_key, item.kind, item.title, item.status, resourceId, item.repository || '', item.source_revision || '', item.repository_path || '', item.sha256 || '', item.external_url || '', item.notes || '', item.sort_order]
    })
  const deliverableSheetRows = [deliverableHeaders, ...deliverableValues].map((row, index) => `<row r="${index + 1}">${row.map((value, column) => cell(value, index + 1, column)).join('')}</row>`).join('')
  const projectId = schedules.length ? taskMap.get(schedules[0].task_id)?.project_id || '' : tasks[0]?.project_id || ''
  const timelineId = schedules[0]?.timeline_id || ''
  const contractValues = [
    ['schema_version', 'costruct.timeline.xlsx.v2'],
    ['project_id', projectId],
    ['timeline_id', timelineId],
    ['exported_at', new Date().toISOString()],
  ]
  const contractRows = contractValues.map((row, index) => `<row r="${index + 1}">${row.map((value, column) => cell(value, index + 1, column)).join('')}</row>`).join('')
  const files: Record<string, Uint8Array> = {
    '[Content_Types].xml': strToU8(`<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/worksheets/sheet3.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>`),
    '_rels/.rels': strToU8(`<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>`),
    'xl/workbook.xml': strToU8(`<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Timeline" sheetId="1" r:id="rId1"/><sheet name="Deliverables" sheetId="2" r:id="rId2"/><sheet name="_Costruct" sheetId="3" state="hidden" r:id="rId3"/></sheets></workbook>`),
    'xl/_rels/workbook.xml.rels': strToU8(`<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/><Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet3.xml"/><Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>`),
    'xl/styles.xml': strToU8(`<?xml version="1.0" encoding="UTF-8"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><color rgb="${headerTextColor}"/><name val="Calibri"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="${headerBackgroundColor}"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>`),
    'xl/worksheets/sheet1.xml': strToU8(`<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><sheetData>${sheetRows}</sheetData><autoFilter ref="A1:${lastColumn}${values.length + 1}"/></worksheet>`),
    'xl/worksheets/sheet2.xml': strToU8(`<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><sheetData>${deliverableSheetRows}</sheetData><autoFilter ref="A1:O${deliverableValues.length + 1}"/></worksheet>`),
    'xl/worksheets/sheet3.xml': strToU8(`<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>${contractRows}</sheetData></worksheet>`),
  }
  const blob = new Blob([zipSync(files)], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = `${title.replace(/[^a-z0-9]+/gi, '-').replace(/^-|-$/g, '').toLowerCase() || 'timeline'}.xlsx`
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

const normalizedHeader = (value: string) => value.trim().toLowerCase().replace(/[^a-z0-9%]+/g, '')
const HEADER_ALIASES: Record<string, TimelineColumnKey> = {
  outline: 'outline', wbs: 'outline', wbsid: 'outline', id: 'outline',
  activity: 'activity', task: 'activity', activityname: 'activity', taskname: 'activity',
  lane: 'lane', swimlane: 'lane',
  start: 'start', startdate: 'start', targetstart: 'start',
  finish: 'finish', finishdate: 'finish', end: 'finish', enddate: 'finish', targetend: 'finish',
  workstream: 'lane', serviceareas: 'lane',
  status: 'status', progress: 'progress', '%': 'progress', percent: 'progress', percentage: 'progress',
  notes: 'notes', note: 'notes', comments: 'notes', comment: 'notes', blockedreason: 'notes', blockerreason: 'notes',
  assignments: 'assignments', assignment: 'assignments', assignees: 'assignments', assignee: 'assignments',
  dependencies: 'dependencies', dependency: 'dependencies', predecessors: 'dependencies', predecessor: 'dependencies',
  deliverables: 'deliverables', deliverable: 'deliverables',
}

const TARGET_ALIASES: Array<{ target: TimelineImportTarget; aliases: string[] }> = [
  { target: 'outline', aliases: ['outline', 'wbs', 'wbs id', 'id', 'outline number', 'task id'] },
  { target: 'activity', aliases: ['activity', 'task', 'activity name', 'task name', 'title', 'work item', 'description'] },
  { target: 'lane', aliases: ['lane', 'swimlane', 'workstream', 'service area', 'service areas', 'team'] },
  { target: 'start', aliases: ['start', 'start date', 'target start', 'planned start', 'begin', 'begin date'] },
  { target: 'finish', aliases: ['finish', 'finish date', 'target finish', 'target end', 'planned finish', 'end', 'end date', 'due date'] },
  { target: 'status', aliases: ['status', 'state', 'task status'] },
  { target: 'notes', aliases: ['notes', 'note', 'comments', 'comment', 'blocked reason', 'blocker reason'] },
  { target: 'progress', aliases: ['progress', 'percent', 'percentage', 'percent complete', 'completion', '% complete', '%'] },
  { target: 'assignments', aliases: ['assignments', 'assignment', 'assignees', 'assignee', 'owners', 'owner', 'resources'] },
  { target: 'assignment:responsible', aliases: ['responsible', 'raci responsible'] },
  { target: 'assignment:accountable', aliases: ['accountable', 'raci accountable'] },
  { target: 'assignment:consulted', aliases: ['consulted', 'raci consulted'] },
  { target: 'assignment:informed', aliases: ['informed', 'raci informed'] },
  { target: 'dependencies', aliases: ['dependencies', 'dependency', 'predecessors', 'predecessor', 'depends on'] },
  { target: 'deliverables', aliases: ['deliverables', 'deliverable', 'outputs'] },
]

const editSimilarity = (left: string, right: string) => {
  if (left === right) return 1
  if (!left || !right) return 0
  const previous = Array.from({ length: right.length + 1 }, (_, index) => index)
  for (let leftIndex = 1; leftIndex <= left.length; leftIndex += 1) {
    const current = [leftIndex]
    for (let rightIndex = 1; rightIndex <= right.length; rightIndex += 1) {
      current[rightIndex] = Math.min(
        current[rightIndex - 1] + 1,
        previous[rightIndex] + 1,
        previous[rightIndex - 1] + (left[leftIndex - 1] === right[rightIndex - 1] ? 0 : 1),
      )
    }
    previous.splice(0, previous.length, ...current)
  }
  return 1 - previous[right.length] / Math.max(left.length, right.length)
}

export function suggestTimelineImportTarget(header: string): { target: TimelineImportTarget; confidence: number } {
  const normalized = normalizedHeader(header)
  if (normalized.includes('deliverables') && normalized.includes('legacy')) return { target: 'metadata', confidence: 1 }
  const exact = HEADER_ALIASES[normalized]
  if (exact) return { target: exact, confidence: 1 }
  const exactRole = TIMELINE_ASSIGNMENT_COLUMNS.find((column) => normalizedHeader(column.label) === normalized)
  if (exactRole) return { target: `assignment:${exactRole.key}`, confidence: 1 }
  const roleCode = ({ r: 'responsible', a: 'accountable', c: 'consulted', i: 'informed' } as const)[normalized as 'r' | 'a' | 'c' | 'i']
  if (roleCode) return { target: `assignment:${roleCode}`, confidence: 1 }
  let best: { target: TimelineImportTarget; confidence: number } = { target: 'metadata', confidence: 0 }
  const words = header.toLowerCase().split(/[^a-z0-9%]+/).filter(Boolean)
  for (const candidate of TARGET_ALIASES) {
    for (const alias of candidate.aliases) {
      const normalizedAlias = normalizedHeader(alias)
      const aliasWords = alias.toLowerCase().split(/[^a-z0-9%]+/).filter(Boolean)
      const containsPhrase = normalized.includes(normalizedAlias) || normalizedAlias.includes(normalized)
      const tokenOverlap = aliasWords.filter((word) => words.includes(word)).length / Math.max(words.length, aliasWords.length, 1)
      const confidence = Math.max(editSimilarity(normalized, normalizedAlias), tokenOverlap * 0.9, containsPhrase ? 0.78 : 0)
      if (confidence > best.confidence) best = { target: candidate.target, confidence }
    }
  }
  return best.confidence >= 0.62 ? best : { target: 'metadata', confidence: Math.max(0.35, best.confidence) }
}

const excelDate = (serial: string) => {
  const value = Number(serial)
  if (!Number.isFinite(value) || value < 1) return serial
  const timestamp = Date.UTC(1899, 11, 30) + Math.floor(value) * 86_400_000
  return new Date(timestamp).toISOString().slice(0, 10)
}

export async function inspectTimelineXlsx(file: File): Promise<TimelineWorkbookInspection> {
  const bytes = await readSafeXlsxBytes(file)
  let entryCount = 0
  let uncompressedBytes = 0
  const entryNames = new Set<string>()
  const wantedEntries = new Set(['xl/worksheets/sheet1.xml', 'xl/worksheets/sheet2.xml', 'xl/worksheets/sheet3.xml', 'xl/sharedStrings.xml'])
  const archive = unzipSync(bytes, { filter: (entry) => {
    entryCount += 1
    if (entryCount > FILE_LIMITS.xlsxEntries) throw new Error(`Timeline workbooks cannot contain more than ${FILE_LIMITS.xlsxEntries} files.`)
    if (entryNames.has(entry.name)) throw new Error('Timeline workbooks cannot contain duplicate ZIP entries.')
    entryNames.add(entry.name)
    if (!Number.isSafeInteger(entry.originalSize) || entry.originalSize < 0 || entry.originalSize > FILE_LIMITS.xlsxMemberBytes) {
      throw new Error('A timeline workbook file exceeds the 20 MB extraction limit.')
    }
    uncompressedBytes += entry.originalSize
    if (uncompressedBytes > FILE_LIMITS.xlsxUncompressedBytes) throw new Error('Timeline workbooks cannot expand beyond 50 MB.')
    return wantedEntries.has(entry.name)
  } })
  const sheetBytes = archive['xl/worksheets/sheet1.xml']
  if (!sheetBytes) throw new Error('The workbook does not contain a readable first worksheet.')
  const parser = new DOMParser()
  const sharedBytes = archive['xl/sharedStrings.xml']
  const sharedXml = sharedBytes ? strFromU8(sharedBytes) : ''
  if (sharedXml) assertSafeXmlMember(sharedXml, 'Workbook shared strings')
  const sharedDocument = sharedXml ? parser.parseFromString(sharedXml, 'application/xml') : null
  if (sharedDocument?.querySelector('parsererror')) throw new Error('The workbook shared strings XML is invalid.')
  const shared = sharedDocument
    ? [...sharedDocument.getElementsByTagName('si')]
      .map((item) => [...item.getElementsByTagName('t')].map((text) => text.textContent || '').join(''))
    : []
  const worksheetValues = (member: Uint8Array, label: string) => {
    const sheetXml = strFromU8(member)
    assertSafeXmlMember(sheetXml, label)
    const document = parser.parseFromString(sheetXml, 'application/xml')
    if (document.querySelector('parsererror')) throw new Error(`${label} is invalid.`)
    const worksheetRows = [...document.getElementsByTagName('row')]
    if (worksheetRows.length > FILE_LIMITS.xlsxRows) throw new Error(`Timeline workbooks cannot contain more than ${FILE_LIMITS.xlsxRows.toLocaleString()} rows per sheet.`)
    return worksheetRows.map((row) => {
    const result: string[] = []
    for (const cell of [...row.getElementsByTagName('c')]) {
      const index = columnIndex(cell.getAttribute('r') || 'A1')
      if (index >= FILE_LIMITS.xlsxColumns) throw new Error(`Timeline workbooks cannot contain more than ${FILE_LIMITS.xlsxColumns} columns.`)
      const type = cell.getAttribute('t')
      const raw = type === 'inlineStr'
        ? [...cell.getElementsByTagName('t')].map((node) => node.textContent || '').join('')
        : cell.getElementsByTagName('v')[0]?.textContent || ''
      result[index] = type === 's' ? shared[Number(raw)] || '' : raw
    }
    return result
    })
  }
  const values = worksheetValues(sheetBytes, 'Workbook Timeline worksheet XML')
  const headers = values.shift() || []
  const columns = headers.map((rawHeader, index) => {
    const header = rawHeader.trim() || `Column ${columnName(index)}`
    const suggestion = suggestTimelineImportTarget(header)
    return {
      index,
      header,
      samples: [...new Set(values.map((row) => String(row[index] ?? '').trim()).filter(Boolean))].slice(0, 3),
      suggestedTarget: suggestion.target,
      confidence: suggestion.confidence,
    }
  })
  const deliverableBytes = archive['xl/worksheets/sheet2.xml']
  const contractBytes = archive['xl/worksheets/sheet3.xml']
  let deliverables: TimelineDeliverableImportRow[] | null = null
  let contract: TimelineWorkbookInspection['contract'] = null
  if (deliverableBytes) {
    if (!contractBytes) throw new Error('The Deliverables sheet requires a _Costruct machine-contract sheet.')
    const deliverableValues = worksheetValues(deliverableBytes, 'Workbook Deliverables worksheet XML')
    const deliverableHeaders = (deliverableValues.shift() || []).map(normalizedHeader)
    const requiredHeaders = ['activityid', 'outline', 'activity', 'deliverablekey', 'kind', 'title', 'status', 'costructresourceid', 'repository', 'sourcerevision', 'repositorypath', 'sha256', 'url', 'notes', 'sortorder']
    if (requiredHeaders.some((header) => !deliverableHeaders.includes(header))) throw new Error('The Deliverables sheet does not match the Costruct v2 contract.')
    const value = (row: string[], key: string) => String(row[deliverableHeaders.indexOf(key)] ?? '').trim()
    deliverables = deliverableValues.filter((row) => row.some((cell) => String(cell || '').trim())).map((row, index) => ({
      rowNumber: index + 2,
      activityId: value(row, 'activityid'), outline: value(row, 'outline'), activity: value(row, 'activity'),
      externalKey: value(row, 'deliverablekey'), kind: value(row, 'kind'), title: value(row, 'title'), status: value(row, 'status'),
      resourceId: value(row, 'costructresourceid'), repository: value(row, 'repository'), sourceRevision: value(row, 'sourcerevision'),
      repositoryPath: value(row, 'repositorypath'), sha256: value(row, 'sha256'), url: value(row, 'url'), notes: value(row, 'notes'), sortOrder: value(row, 'sortorder'),
    }))
    const contractValues = worksheetValues(contractBytes, 'Workbook _Costruct worksheet XML')
    const contractMap = Object.fromEntries(contractValues.map((row) => [String(row[0] || '').trim(), String(row[1] || '').trim()]))
    if (contractMap.schema_version !== 'costruct.timeline.xlsx.v2') throw new Error('Unsupported Costruct Timeline workbook schema version.')
    contract = { schemaVersion: contractMap.schema_version, projectId: contractMap.project_id || '', timelineId: contractMap.timeline_id || '', exportedAt: contractMap.exported_at || '' }
  } else if (contractBytes) {
    throw new Error('The _Costruct contract sheet is present but the Deliverables sheet is missing.')
  }
  return { columns, rows: values, deliverables, contract }
}

export function applyTimelineImportMapping(inspection: TimelineWorkbookInspection, mappings: Record<number, TimelineImportTarget>): TimelineImportRow[] {
  return inspection.rows.map((cells, rowIndex) => {
    const fixed = Object.fromEntries(TIMELINE_FIXED_COLUMNS.map((column) => [column.key, ''])) as Record<TimelineColumnKey, string>
    let notes: string | null = null
    const metadata: Record<string, string> = {}
    const splitAssignments: string[] = []
    inspection.columns.forEach(({ index, header }) => {
      const target = mappings[index] || 'ignore'
      if (target === 'ignore') return
      const raw = String(cells[index] ?? '').trim()
      if (target === 'metadata') {
        metadata[header] = raw
        return
      }
      if (target.startsWith('assignment:')) {
        const responsibility = target.slice('assignment:'.length)
        splitAssignments.push(...raw.split(/[,/;]+/).map((name) => name.trim()).filter(Boolean).map((name) => `${name} (${responsibility})`))
        return
      }
      if (target === 'notes') {
        notes = raw
        return
      }
      const key = target as TimelineColumnKey
      const resolved = (key === 'start' || key === 'finish') && /^\d+(?:\.\d+)?$/.test(raw) ? excelDate(raw) : raw
      if (resolved || !fixed[key]) fixed[key] = resolved
    })
    if (splitAssignments.length) fixed.assignments = [fixed.assignments, ...splitAssignments].filter(Boolean).join(', ')
    return {
      rowNumber: rowIndex + 2,
      ...fixed,
      notes,
      metadata,
    }
  }).filter((row) => Object.values(row).some((value) => typeof value === 'string' && value.trim()))
}

export async function parseTimelineXlsx(file: File): Promise<TimelineImportRow[]> {
  const inspection = await inspectTimelineXlsx(file)
  const mappings = Object.fromEntries(inspection.columns.map((column) => [column.index, column.suggestedTarget])) as Record<number, TimelineImportTarget>
  if (!Object.values(mappings).includes('activity')) throw new Error('Missing required column: Activity.')
  return applyTimelineImportMapping(inspection, mappings)
}
