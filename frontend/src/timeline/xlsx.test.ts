import { strFromU8, strToU8, unzipSync, zipSync } from 'fflate'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { FILE_LIMITS } from '../fileSafety'
import type { Assignment, Task, TaskDeliverable, TimelineDependency, TimelineLane, TimelineTask } from '../types'
import { exportTimelineXlsx, inspectTimelineXlsx, parseTimelineXlsx, suggestTimelineImportTarget, timelineMetadataKeys } from './xlsx'

const lanes: TimelineLane[] = [{ id: 'lane', timeline_id: 'timeline', label: 'Delivery', sort_order: 0, collapsed: false, base_height: 56 }]
const schedules: TimelineTask[] = [
  { id: 'parent', timeline_id: 'timeline', task_id: 'task-a', parent_id: null, sibling_order: 0, lane_id: 'lane', stack_index: 0, start_date: '2026-08-01', finish_date: '2026-08-10', revision: 0 },
  { id: 'child', timeline_id: 'timeline', task_id: 'task-b', parent_id: 'parent', sibling_order: 0, lane_id: 'lane', stack_index: 1, start_date: '2026-08-02', finish_date: '2026-08-05', revision: 0 },
  { id: 'root-b', timeline_id: 'timeline', task_id: 'task-c', parent_id: null, sibling_order: 1, lane_id: 'lane', stack_index: 2, start_date: '2026-08-01', finish_date: '2026-08-03', revision: 0 },
]
const tasks: Task[] = [
  { id: 'task-a', project_id: 'project', title: 'Plan', description: 'Waiting for governance approval.', status: 'in_progress', progress: 40, is_milestone: false, metadata_values: { Phase: 'Discovery', _costruct_date_warnings: { start: true } } },
  { id: 'task-b', project_id: 'project', title: 'Build', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: { Phase: 'Delivery' } },
  { id: 'task-c', project_id: 'project', title: 'Approve', description: '', status: 'complete', progress: 100, is_milestone: false, metadata_values: { Phase: 'Governance' } },
  { id: 'elsewhere', project_id: 'project', title: 'Other timeline', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: { HiddenColumn: 'no' } },
]
const assignments: Assignment[] = [{ id: 'assignment', task_id: 'task-b', user_id: 'user', subject_key: 'user:user', subject_label: 'Alex', responsibility: 'accountable' }]
const dependencies: TimelineDependency[] = [
  { id: 'dependency', timeline_id: 'timeline', predecessor_id: 'parent', successor_id: 'child', dependency_type: 'finish_to_start', lag_days: 2 },
  { id: 'dependency-2', timeline_id: 'timeline', predecessor_id: 'root-b', successor_id: 'child', dependency_type: 'start_to_start', lag_days: -1 },
]
const deliverables: TaskDeliverable[] = [{
  id: 'deliverable', project_id: 'project', task_id: 'task-a', external_key: 'release-file',
  kind: 'repository_file', title: 'Signed release manifest', status: 'verified', sort_order: 0,
  project_document_id: null, board_id: null, bpmn_definition_id: null, project_version_id: null,
  repository: 'owner/repo', source_revision: 'a'.repeat(40), repository_path: 'evidence/release.json',
  sha256: 'b'.repeat(64), external_url: 'https://example.test/release', notes: 'Signed',
  created_by_id: 'user', updated_by_id: 'user', created_at: '', updated_at: '',
}]

afterEach(() => vi.restoreAllMocks())

describe('timeline XLSX contract', () => {
  it('round-trips the exact three-sheet v2 deliverables contract', async () => {
    let workbook: Blob | undefined
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn((blob: Blob) => {
      workbook = blob as Blob
      return 'blob:test'
    }) })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)

    exportTimelineXlsx('Plan', schedules, tasks, lanes, assignments, dependencies, undefined, deliverables)
    const workbookBytes = await new Promise<ArrayBuffer>((resolve, reject) => {
      const reader = new FileReader()
      reader.onerror = () => reject(reader.error)
      reader.onload = () => resolve(reader.result as ArrayBuffer)
      reader.readAsArrayBuffer(workbook!)
    })
    const bytes = new Uint8Array(workbookBytes)
    const archive = unzipSync(bytes)
    expect(Object.keys(archive).filter((name) => name.startsWith('xl/worksheets/sheet'))).toEqual([
      'xl/worksheets/sheet1.xml', 'xl/worksheets/sheet2.xml', 'xl/worksheets/sheet3.xml',
    ])
    const workbookXml = strFromU8(archive['xl/workbook.xml'])
    expect(workbookXml).toContain('<sheet name="Timeline"')
    expect(workbookXml).toContain('<sheet name="Deliverables"')
    expect(workbookXml).toContain('<sheet name="_Costruct" sheetId="3" state="hidden"')
    expect(strFromU8(archive['xl/worksheets/sheet2.xml'])).toContain('Signed release manifest')
    expect(strFromU8(archive['xl/worksheets/sheet3.xml'])).toContain('costruct.timeline.xlsx.v2')

    const file = { name: 'round-trip.xlsx', arrayBuffer: async () => bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) } as File
    const inspection = await inspectTimelineXlsx(file)
    expect(inspection.contract).toMatchObject({
      schemaVersion: 'costruct.timeline.xlsx.v2', projectId: 'project', timelineId: 'timeline',
    })
    expect(inspection.deliverables).toEqual([expect.objectContaining({
      activityId: 'task-a', externalKey: 'release-file', kind: 'repository_file',
      sourceRevision: 'a'.repeat(40), repositoryPath: 'evidence/release.json', sha256: 'b'.repeat(64),
    })])
    const importedRows = await parseTimelineXlsx(file)
    expect(importedRows.find((row) => row.outline === '1.1')).toMatchObject({ dependencies: '1 FS+2d, 2 SS-1d' })
  })

  it('fuzzy-matches common header variations while preserving unrelated metadata', () => {
    expect(suggestTimelineImportTarget('Task Descriptin')).toMatchObject({ target: 'activity' })
    expect(suggestTimelineImportTarget('Blocked reason')).toMatchObject({ target: 'notes' })
    expect(suggestTimelineImportTarget('Comments')).toMatchObject({ target: 'notes' })
    expect(suggestTimelineImportTarget('Planned Start Dt')).toMatchObject({ target: 'start' })
    expect(suggestTimelineImportTarget('Assignemnts')).toMatchObject({ target: 'assignments' })
    expect(suggestTimelineImportTarget('Applicable')).toMatchObject({ target: 'metadata' })
  })

  it('exports every visible fixed column, dependencies, and only this timeline metadata', async () => {
    let workbook: Blob | undefined
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn((blob: Blob) => {
      workbook = blob as Blob
      return 'blob:test'
    }) })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)

    exportTimelineXlsx('Plan', schedules, tasks, lanes, assignments, dependencies)
    expect(timelineMetadataKeys(schedules, tasks)).toEqual(['Phase'])
    const workbookBytes = await new Promise<ArrayBuffer>((resolve, reject) => {
      const reader = new FileReader()
      reader.onerror = () => reject(reader.error)
      reader.onload = () => resolve(reader.result as ArrayBuffer)
      reader.readAsArrayBuffer(workbook!)
    })
    const archive = unzipSync(new Uint8Array(workbookBytes))
    const sheet = strFromU8(archive['xl/worksheets/sheet1.xml'])
    const styles = strFromU8(archive['xl/styles.xml'])
    for (const header of ['Outline', 'Activity', 'Lane', 'Start', 'Finish', 'Status', 'Notes', 'Progress', 'Assignments', 'Dependencies', 'Phase']) {
      expect(sheet).toContain(`>${header}</t>`)
    }
    expect(sheet).not.toContain('HiddenColumn')
    expect(sheet).toContain('1 FS+2d, 2 SS-1d')
    expect(sheet).toContain('Alex (accountable)')
    expect(sheet).toContain('Waiting for governance approval.')
    expect(sheet).toContain('<c r="A1" s="1"')
    expect(styles).toContain('<color rgb="FFFFFFFF"/>')
    expect(styles).toContain('<fgColor rgb="FF000000"/>')
  })

  it('exports assignments into separate RACI columns when selected', async () => {
    let workbook: Blob | undefined
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn((blob: Blob) => {
      workbook = blob as Blob
      return 'blob:test'
    }) })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)

    exportTimelineXlsx('Plan', schedules, tasks, lanes, assignments, dependencies, {
      headerBackgroundColor: '#123456',
      headerTextColor: '#fedcba',
      assignmentLayout: 'separate',
    })
    const workbookBytes = await new Promise<ArrayBuffer>((resolve, reject) => {
      const reader = new FileReader()
      reader.onerror = () => reject(reader.error)
      reader.onload = () => resolve(reader.result as ArrayBuffer)
      reader.readAsArrayBuffer(workbook!)
    })
    const archive = unzipSync(new Uint8Array(workbookBytes))
    const sheet = strFromU8(archive['xl/worksheets/sheet1.xml'])
    const styles = strFromU8(archive['xl/styles.xml'])
    for (const header of ['Responsible', 'Accountable', 'Consulted', 'Informed']) expect(sheet).toContain(`>${header}</t>`)
    expect(sheet).not.toContain('>Assignments</t>')
    expect(sheet).toContain('>Alex</t>')
    expect(sheet).not.toContain('Alex (accountable)')
    expect(styles).toContain('<color rgb="FFFEDCBA"/>')
    expect(styles).toContain('<fgColor rgb="FF123456"/>')
  })

  it('accepts aliases, Excel date serials, and arbitrary metadata columns', async () => {
    const sheet = `<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>
      <row r="1"><c r="A1" t="inlineStr"><is><t>WBS</t></is></c><c r="B1" t="inlineStr"><is><t>Task</t></is></c><c r="C1" t="inlineStr"><is><t>Start Date</t></is></c><c r="D1" t="inlineStr"><is><t>End Date</t></is></c><c r="E1" t="inlineStr"><is><t>%</t></is></c><c r="F1" t="inlineStr"><is><t>Phase</t></is></c><c r="G1" t="inlineStr"><is><t>Comments</t></is></c></row>
      <row r="2"><c r="A2" t="inlineStr"><is><t>1</t></is></c><c r="B2" t="inlineStr"><is><t>Build</t></is></c><c r="C2"><v>46235</v></c><c r="D2" t="inlineStr"><is><t>2026-08-10</t></is></c><c r="E2"><v>75</v></c><c r="F2" t="inlineStr"><is><t>Delivery</t></is></c><c r="G2" t="inlineStr"><is><t>Waiting for supplier access.</t></is></c></row>
    </sheetData></worksheet>`
    const bytes = zipSync({ 'xl/worksheets/sheet1.xml': strToU8(sheet) })
    const file = { name: 'import.xlsx', arrayBuffer: async () => bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) } as File
    const rows = await parseTimelineXlsx(file)
    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({
      rowNumber: 2, outline: '1', activity: 'Build', start: '2026-08-01', finish: '2026-08-10', notes: 'Waiting for supplier access.', progress: '75', metadata: { Phase: 'Delivery' },
    })
  })

  it('preserves a combined assignments column during import', async () => {
    const sheet = `<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>
      <row r="1"><c r="A1" t="inlineStr"><is><t>Activity</t></is></c><c r="B1" t="inlineStr"><is><t>Assignments</t></is></c></row>
      <row r="2"><c r="A2" t="inlineStr"><is><t>Mobilise</t></is></c><c r="B2" t="inlineStr"><is><t>Alex (accountable), Sam (responsible)</t></is></c></row>
    </sheetData></worksheet>`
    const bytes = zipSync({ 'xl/worksheets/sheet1.xml': strToU8(sheet) })
    const file = { name: 'combined.xlsx', arrayBuffer: async () => bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) } as File
    const rows = await parseTimelineXlsx(file)
    expect(rows[0].assignments).toBe('Alex (accountable), Sam (responsible)')
    expect(rows[0].notes).toBeNull()
  })

  it('maps source workbook headers, roles, and blank dates', async () => {
    const sheet = `<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>
      <row r="1"><c r="A1" t="inlineStr"><is><t>ID</t></is></c><c r="B1" t="inlineStr"><is><t>Activity</t></is></c><c r="C1" t="inlineStr"><is><t>Accountable</t></is></c><c r="D1" t="inlineStr"><is><t>Responsible</t></is></c><c r="E1" t="inlineStr"><is><t>Consulted</t></is></c><c r="F1" t="inlineStr"><is><t>Informed</t></is></c><c r="G1" t="inlineStr"><is><t>Target Start</t></is></c><c r="H1" t="inlineStr"><is><t>Target End</t></is></c></row>
      <row r="2"><c r="A2" t="inlineStr"><is><t>1</t></is></c><c r="B2" t="inlineStr"><is><t>Mobilise</t></is></c><c r="C2" t="inlineStr"><is><t>Alex / Dee</t></is></c><c r="D2" t="inlineStr"><is><t>Sam</t></is></c><c r="E2" t="inlineStr"><is><t>Lee</t></is></c><c r="F2" t="inlineStr"><is><t>Jo</t></is></c></row>
    </sheetData></worksheet>`
    const bytes = zipSync({ 'xl/worksheets/sheet1.xml': strToU8(sheet) })
    const file = { name: 'mapped.xlsx', arrayBuffer: async () => bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) } as File
    const rows = await parseTimelineXlsx(file)
    expect(rows[0]).toMatchObject({
      outline: '1', activity: 'Mobilise', start: '', finish: '',
      assignments: 'Alex (accountable), Dee (accountable), Sam (responsible), Lee (consulted), Jo (informed)',
    })
  })

  it('rejects oversized extracted members before decompressing them', async () => {
    const bytes = zipSync({
      'xl/worksheets/sheet1.xml': new Uint8Array(FILE_LIMITS.xlsxMemberBytes + 1),
    }, { level: 9 })
    const file = { name: 'bomb.xlsx', arrayBuffer: async () => bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) } as File

    await expect(parseTimelineXlsx(file)).rejects.toThrow('20 MB extraction limit')
  })

  it('rejects worksheet XML declarations and columns beyond the import budget', async () => {
    const unsafeBytes = zipSync({
      'xl/worksheets/sheet1.xml': strToU8('<!DOCTYPE worksheet [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><worksheet/>'),
    })
    const unsafeFile = { name: 'unsafe.xlsx', arrayBuffer: async () => unsafeBytes.buffer.slice(unsafeBytes.byteOffset, unsafeBytes.byteOffset + unsafeBytes.byteLength) } as File
    await expect(parseTimelineXlsx(unsafeFile)).rejects.toThrow('DTD or entity')

    const wideSheet = '<worksheet><sheetData><row><c r="ZZ1" t="inlineStr"><is><t>Activity</t></is></c></row></sheetData></worksheet>'
    const wideBytes = zipSync({ 'xl/worksheets/sheet1.xml': strToU8(wideSheet) })
    const wideFile = { name: 'wide.xlsx', arrayBuffer: async () => wideBytes.buffer.slice(wideBytes.byteOffset, wideBytes.byteOffset + wideBytes.byteLength) } as File
    await expect(parseTimelineXlsx(wideFile)).rejects.toThrow(`${FILE_LIMITS.xlsxColumns} columns`)
  })
})
