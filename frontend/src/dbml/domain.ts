import type { ExportFormat, ImportFormat } from '@dbml/core'

export const DBML_CORE_VERSION = '7.1.2'
export const DBML_GOVERNANCE_MARKER = '@costruct.io/dbml-governance/v1'

export const DBML_DATA_CATEGORIES = ['reference', 'master', 'configuration', 'transaction', 'evidence', 'derived', 'operational_metadata'] as const
export const DBML_SYSTEMS_OF_RECORD = ['external_standard', 'platform', 'provider', 'client_cell', 'external_system', 'mixed'] as const
export const DBML_CELL_PLACEMENTS = ['platform_only', 'provider_only', 'all_cells', 'client_cells_only', 'supervisory_only'] as const
export const DBML_SYNCHRONIZATION_SCOPES = ['none', 'signed_snapshot', 'external_party_projection', 'aggregated_or_masked', 'filtered_rows', 'filtered_rows_and_columns'] as const
export const DBML_SYNCHRONIZATION_METHODS = ['none', 'signed_api', 'transactional_outbox', 'database_table_replication', 'controlled_file_transfer'] as const
export const DBML_CELL_WRITE_POLICIES = ['read_only_projection', 'authoritative_local', 'namespaced_extension', 'derived_rebuildable'] as const
export const DBML_UPWARD_POLICIES = ['none', 'allowlisted_metadata_only', 'aggregated_metadata_only'] as const
export const DBML_CLASSIFICATIONS = ['public', 'internal', 'confidential', 'pii', 'payroll', 'financial-sensitive', 'clinical-regulated', 'scientific-restricted', 'secret'] as const

export interface DbmlTableGovernance {
  data_category: typeof DBML_DATA_CATEGORIES[number]
  system_of_record: typeof DBML_SYSTEMS_OF_RECORD[number]
  cell_placement: typeof DBML_CELL_PLACEMENTS[number]
  synchronization_to_others: typeof DBML_SYNCHRONIZATION_SCOPES[number]
  synchronization_method: typeof DBML_SYNCHRONIZATION_METHODS[number]
  cell_write_policy: typeof DBML_CELL_WRITE_POLICIES[number]
  local_extensions_allowed: boolean
  upward_policy: typeof DBML_UPWARD_POLICIES[number]
  classification: typeof DBML_CLASSIFICATIONS[number]
  retention_policy_key: string
  source_reference?: string | null
}

export const DBML_DIALECTS = [
  { value: 'postgres', label: 'PostgreSQL' },
  { value: 'mysql', label: 'MySQL' },
  { value: 'sqlite', label: 'SQLite' },
  { value: 'mssql', label: 'SQL Server' },
  { value: 'oracle', label: 'Oracle' },
  { value: 'snowflake', label: 'Snowflake' },
  { value: 'databricks', label: 'Databricks' },
  { value: 'generic', label: 'Generic' },
] as const

export const DBML_IMPORT_DIALECTS = DBML_DIALECTS.filter((dialect) => !['sqlite', 'generic'].includes(dialect.value))

export const DBML_EXPORT_DIALECTS = [
  { value: 'dbml', label: 'DBML', extension: 'dbml' },
  { value: 'postgres', label: 'PostgreSQL', extension: 'sql' },
  { value: 'mysql', label: 'MySQL', extension: 'sql' },
  { value: 'mssql', label: 'SQL Server', extension: 'sql' },
  { value: 'oracle', label: 'Oracle', extension: 'sql' },
  { value: 'snowflake', label: 'Snowflake', extension: 'sql' },
  { value: 'databricks', label: 'Databricks', extension: 'sql' },
] as const

export const starterDbml = (databaseName = 'application_db') => `Project ${safeDbmlIdentifier(databaseName)} {
  Note: 'Database design managed on this canvas'
}

Table users {
  id int [pk, increment]
  email varchar [unique, not null]
  name varchar
  created_at timestamp [not null]
}
`

export interface DbmlColumn {
  name: string
  dataType: string
  primaryKey: boolean
  notNull: boolean
  unique: boolean
  increment: boolean
  defaultValue: string
  note: string
  classificationOverride?: typeof DBML_CLASSIFICATIONS[number] | null
  retentionPolicyOverride?: string | null
  checks: DbmlCheck[]
  sourcePartialName: string
  sourceRange?: DbmlSourceRange
}

export interface DbmlSourceRange {
  start: number
  end: number
}

export interface DbmlCheck {
  name: string
  expression: string
  sourcePartialName: string
}

export interface DbmlIndexColumn {
  value: string
  type: string
}

export interface DbmlIndex {
  name: string
  type: string
  unique: boolean
  primaryKey: boolean
  note: string
  columns: DbmlIndexColumn[]
  sourcePartialName: string
}

export interface DbmlTable {
  schemaName: string
  name: string
  qualifiedName: string
  note: string
  headerColor: string
  governance?: DbmlTableGovernance | null
  effectiveClassification?: typeof DBML_CLASSIFICATIONS[number] | 'unclassified'
  columns: DbmlColumn[]
  indexes: DbmlIndex[]
  checks: DbmlCheck[]
  partialNames: string[]
  sourceRange?: DbmlSourceRange
}

export interface DbmlRelationship {
  key: string
  name: string
  fromTable: string
  fromColumn: string
  fromColumns: string[]
  toTable: string
  toColumn: string
  toColumns: string[]
  cardinality: 'one_to_one' | 'one_to_many' | 'many_to_many'
  onDelete: string
  onUpdate: string
  color: string
}

export interface DbmlEnumValue {
  name: string
  note: string
}

export interface DbmlEnum {
  schemaName: string
  name: string
  qualifiedName: string
  note: string
  values: DbmlEnumValue[]
}

export interface DbmlTablePartial {
  name: string
  note: string
  headerColor: string
  columns: DbmlColumn[]
  indexes: DbmlIndex[]
  checks: DbmlCheck[]
}

export interface DbmlTableGroup {
  schemaName: string
  name: string
  qualifiedName: string
  note: string
  color: string
  tableNames: string[]
  sourceRange?: DbmlSourceRange
}

export interface DbmlTableGroupInput {
  name: string
  color?: string
  note?: string
  tableNames?: string[]
}

export interface DbmlSchema {
  tables: DbmlTable[]
  relationships: DbmlRelationship[]
  enums: DbmlEnum[]
  tablePartials: DbmlTablePartial[]
  tableGroups: DbmlTableGroup[]
}

export interface DbmlExampleRow {
  id: string
  values: Record<string, string>
}

export interface DbmlVersion {
  id: string
  sequence: number
  label: string
  title: string
  description: string
  changeReason: string
  content?: string
  contentLoaded?: boolean
  createdAt: string
  createdBy: string
  tableCount: number
  examples?: Record<string, DbmlExampleRow[]>
  schemaSnapshot?: DbmlSchema
}

export interface DbmlTableChange {
  qualifiedName: string
  before?: DbmlTable
  after?: DbmlTable
  changedFields: string[]
}

export interface DbmlSchemaDiff {
  addedTables: DbmlTableChange[]
  removedTables: DbmlTableChange[]
  changedTables: DbmlTableChange[]
  addedRelationships: DbmlRelationship[]
  removedRelationships: DbmlRelationship[]
  changedDefinitions: string[]
}

export interface DbmlRenameSuggestion {
  fromTable: string
  toTable: string
  confidence: number
}

let parserRuntimePromise: Promise<typeof import('@dbml/parse')> | null = null
let conversionRuntimePromise: Promise<typeof import('@dbml/core')> | null = null

function installRuntimePolyfills() {
  const arrayPrototype = Array.prototype as unknown as { toReversed?: <T>(this: T[]) => T[] }
  if (typeof arrayPrototype.toReversed !== 'function') {
    Object.defineProperty(Array.prototype, 'toReversed', {
      value<T>(this: T[]) { return [...this].reverse() },
      configurable: true,
      writable: true,
    })
  }
}

async function loadParserRuntime() {
  installRuntimePolyfills()
  parserRuntimePromise ||= import('@dbml/parse')
  return parserRuntimePromise
}

async function loadConversionRuntime() {
  installRuntimePolyfills()
  conversionRuntimePromise ||= import('@dbml/core')
  return conversionRuntimePromise
}

const noteValue = (note: unknown) => {
  if (typeof note === 'string') return note
  if (note && typeof note === 'object' && typeof (note as { value?: unknown }).value === 'string') return (note as { value: string }).value
  return ''
}

const governanceValue = <T>(note: string, validate: (value: Record<string, unknown>) => T) => {
  const lines = note.replace(/\r\n?/g, '\n').split('\n')
  const markerLines = lines.filter((line) => line.trim().startsWith('@costruct.io/dbml-governance'))
  if (markerLines.length > 1) throw new Error('A DBML note contains duplicate Costruct governance markers.')
  if (!markerLines.length) return { note: note.trim(), metadata: null as T | null }
  const marker = markerLines[0].trim()
  if (!marker.startsWith(`${DBML_GOVERNANCE_MARKER} `)) throw new Error('A DBML note contains an unsupported or malformed Costruct governance marker.')
  let parsed: unknown
  try {
    parsed = JSON.parse(marker.slice(DBML_GOVERNANCE_MARKER.length + 1))
  } catch {
    throw new Error('A DBML note contains malformed Costruct governance JSON.')
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('Costruct governance metadata must be a JSON object.')
  const humanNote = lines.filter((line) => line !== markerLines[0]).join('\n').trim()
  return { note: humanNote, metadata: validate(parsed as Record<string, unknown>) }
}

const requiredChoice = <T extends readonly string[]>(value: unknown, choices: T, name: string): T[number] => {
  if (typeof value !== 'string' || !choices.includes(value)) throw new Error(`Costruct governance ${name} is missing or invalid.`)
  return value as T[number]
}

function tableGovernance(note: string) {
  return governanceValue(note, (value): DbmlTableGovernance => {
    const governance: DbmlTableGovernance = ({
    data_category: requiredChoice(value.data_category, DBML_DATA_CATEGORIES, 'data_category'),
    system_of_record: requiredChoice(value.system_of_record, DBML_SYSTEMS_OF_RECORD, 'system_of_record'),
    cell_placement: requiredChoice(value.cell_placement, DBML_CELL_PLACEMENTS, 'cell_placement'),
    synchronization_to_others: requiredChoice(value.synchronization_to_others, DBML_SYNCHRONIZATION_SCOPES, 'synchronization_to_others'),
    synchronization_method: requiredChoice(value.synchronization_method, DBML_SYNCHRONIZATION_METHODS, 'synchronization_method'),
    cell_write_policy: requiredChoice(value.cell_write_policy, DBML_CELL_WRITE_POLICIES, 'cell_write_policy'),
    local_extensions_allowed: typeof value.local_extensions_allowed === 'boolean' ? value.local_extensions_allowed : (() => { throw new Error('Costruct governance local_extensions_allowed is missing or invalid.') })(),
    upward_policy: requiredChoice(value.upward_policy, DBML_UPWARD_POLICIES, 'upward_policy'),
    classification: requiredChoice(value.classification, DBML_CLASSIFICATIONS, 'classification'),
    retention_policy_key: typeof value.retention_policy_key === 'string' && value.retention_policy_key.trim() ? value.retention_policy_key.trim() : (() => { throw new Error('Costruct governance retention_policy_key is missing or invalid.') })(),
      source_reference: value.source_reference == null ? null : String(value.source_reference),
    })
    const findings = validateDbmlTableGovernance(governance)
    if (findings.length) throw new Error(findings[0])
    return governance
  })
}

function columnGovernance(note: string) {
  return governanceValue(note, (value) => {
    const unexpected = Object.keys(value).filter((key) => !['classification_override', 'retention_policy_override'].includes(key))
    if (unexpected.length) throw new Error(`Unsupported column governance field: ${unexpected[0]}.`)
    return {
      classification_override: value.classification_override == null ? null : requiredChoice(value.classification_override, DBML_CLASSIFICATIONS, 'classification_override'),
      retention_policy_override: value.retention_policy_override == null ? null : String(value.retention_policy_override).trim() || null,
    }
  })
}

function effectiveClassification(governance: DbmlTableGovernance | null, columns: DbmlColumn[]) {
  const values = [governance?.classification, ...columns.map((column) => column.classificationOverride)].filter(Boolean) as Array<typeof DBML_CLASSIFICATIONS[number]>
  if (!values.length) return 'unclassified' as const
  return values.sort((left, right) => DBML_CLASSIFICATIONS.indexOf(right) - DBML_CLASSIFICATIONS.indexOf(left))[0]
}

export function validateDbmlTableGovernance(value: DbmlTableGovernance) {
  const findings: string[] = []
  if ((value.synchronization_to_others === 'none') !== (value.synchronization_method === 'none')) findings.push('Synchronization scope and method must either both be None or both describe a transfer.')
  if (value.cell_write_policy === 'namespaced_extension' && !value.local_extensions_allowed) findings.push('Namespaced extension requires local extensions to be allowed.')
  if (value.cell_placement === 'supervisory_only' && value.system_of_record === 'client_cell') findings.push('A Client Cell system of record cannot be supervisory only.')
  if (value.system_of_record === 'client_cell' && value.cell_placement !== 'client_cells_only') findings.push('A Client Cell system of record must be client cells only.')
  if (value.system_of_record === 'provider' && value.cell_placement === 'platform_only') findings.push('A provider system of record cannot be platform only.')
  if (value.system_of_record === 'client_cell' && value.cell_write_policy === 'read_only_projection') findings.push('A Client Cell system of record cannot be a read-only projection.')
  if (['transaction', 'evidence'].includes(value.data_category) && value.system_of_record === 'client_cell' && (value.cell_placement !== 'client_cells_only' || value.synchronization_to_others !== 'none')) findings.push('Client Cell transactions and evidence must stay in Client Cells.')
  if (!['public', 'internal'].includes(value.classification) && value.upward_policy !== 'none') findings.push('Sensitive data cannot be projected upward.')
  if (value.upward_policy !== 'none' && !['derived', 'operational_metadata'].includes(value.data_category)) findings.push('Upward flows are limited to derived or operational metadata.')
  if (value.synchronization_to_others === 'external_party_projection' && (value.data_category !== 'master' || value.cell_write_policy !== 'read_only_projection' || !['public', 'internal'].includes(value.classification))) findings.push('An external party projection must be read-only public or internal master data.')
  return findings
}

const typeName = (type: any) => {
  if (!type) return 'varchar'
  const prefix = type.schemaName ? `${type.schemaName}.` : ''
  const name = String(type.type_name || type.name || 'varchar')
  const args = String(type.args || '')
  return `${prefix}${name}${args && !name.endsWith(args) && !name.endsWith(`(${args})`) ? args : ''}`
}

const endpointTable = (endpoint: any, fallbackSchema: string) => {
  const tableName = endpoint?.tableName || endpoint?.table?.name || ''
  const schemaName = endpoint?.schemaName || endpoint?.table?.schemaName || fallbackSchema || 'public'
  return `${schemaName}.${tableName}`
}

const checkRows = (checks: any[] | undefined, sourcePartialName = ''): DbmlCheck[] => (checks || []).map((check) => ({
  name: String(check?.name || ''),
  expression: String(check?.expression || ''),
  sourcePartialName,
}))

const indexRows = (indexes: any[] | undefined, sourcePartialName = ''): DbmlIndex[] => (indexes || []).map((index) => ({
  name: String(index?.name || ''),
  type: String(index?.type || ''),
  unique: Boolean(index?.unique),
  primaryKey: Boolean(index?.pk),
  note: noteValue(index?.note),
  columns: (index?.columns || []).map((column: any) => ({
    value: String(column?.value || ''),
    type: String(column?.type || 'column'),
  })),
  sourcePartialName,
}))

export function normalizeSqlServerDdl(ddl: string) {
  let source = ddl.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n')
  // sqlcmd/SSMS accepts `GO [count]` as well as a trailing line comment. The
  // count repeats the preceding batch at execution time, but schema import is
  // declarative, so the parser copy needs only one copy of that batch.
  source = source.replace(/^\s*GO(?:\s+\d+)?\s*(?:--.*)?$/gim, '')
  source = source.replace(/^\s*(?:USE\s+[^;\n]+|SET\s+(?:ANSI_NULLS|QUOTED_IDENTIFIER|ANSI_PADDING|NOCOUNT)\s+(?:ON|OFF))\s*;?\s*$/gim, '')
  // SQL Server does not permit NCHAR(MAX), but old generated DDL commonly uses it
  // for long Unicode fields. NVARCHAR(MAX) preserves the intended semantics.
  source = source.replace(/\bNCHAR\s*\(\s*MAX\s*\)/gi, 'NVARCHAR(MAX)')
  // Ignore generator artefacts which contain no indexed/FK columns. They cannot
  // describe schema and cause the upstream converter to abandon the whole batch.
  source = source.replace(/\bCREATE\s+(?:UNIQUE\s+)?(?:CLUSTERED\s+|NONCLUSTERED\s+)?INDEX\b[\s\S]*?\bON\b\s+(?:\[[^\]]+\]|[\w.])+\s*\(\s*\)\s*(?:;|(?=\n\s*(?:CREATE|ALTER|$)))/gi, '')
  source = source.replace(/\bALTER\s+TABLE\b[\s\S]*?\bADD\s+(?:CONSTRAINT\s+(?:\[[^\]]+\]|\w+)\s+)?FOREIGN\s+KEY\s*\(\s*\)\s+REFERENCES\b[\s\S]*?(?:;|(?=\n\s*(?:CREATE|ALTER|$)))/gi, '')
  return source.replace(/\n{3,}/g, '\n\n').trim()
}

const columnRow = (field: any, sourcePartialName = ''): DbmlColumn => {
  const parsedNote = columnGovernance(noteValue(field?.note))
  return {
    name: field?.name || 'column',
    dataType: typeName(field?.type),
    primaryKey: Boolean(field?.pk),
    notNull: Boolean(field?.not_null),
    unique: Boolean(field?.unique),
    increment: Boolean(field?.increment),
    defaultValue: field?.dbdefault?.value == null ? '' : String(field.dbdefault.value),
    note: parsedNote.note,
    classificationOverride: parsedNote.metadata?.classification_override || null,
    retentionPolicyOverride: parsedNote.metadata?.retention_policy_override || null,
    checks: checkRows(field?.checks, sourcePartialName),
    sourcePartialName,
    sourceRange: sourceRange(field),
  }
}

const tokenOffset = (item: any) => Number(item?.token?.start?.offset ?? Number.MAX_SAFE_INTEGER)
const sourceRange = (item: any): DbmlSourceRange | undefined => Number.isFinite(item?.token?.start?.offset) && Number.isFinite(item?.token?.end?.offset)
  ? { start: Number(item.token.start.offset), end: Number(item.token.end.offset) }
  : undefined

function effectiveTableColumns(table: any, partialsByName: Map<string, DbmlTablePartial>) {
  const entries = [
    ...(table?.fields || []).map((field: any) => ({ offset: tokenOffset(field), columns: [columnRow(field)] })),
    ...(table?.partials || []).map((injection: any) => ({
      offset: tokenOffset(injection),
      columns: (partialsByName.get(String(injection?.name || ''))?.columns || []).map((column) => ({
        ...column,
        checks: column.checks.map((check) => ({ ...check })),
        sourcePartialName: String(injection?.name || column.sourcePartialName || ''),
      })),
    })),
  ]
  return entries.sort((left, right) => left.offset - right.offset).flatMap((entry) => entry.columns)
}

export function safeDbmlIdentifier(value: string) {
  const normalized = value.trim().replace(/[^A-Za-z0-9_]/g, '_').replace(/^([0-9])/, '_$1')
  return normalized || 'database'
}

const safeDbmlType = (value: string) => {
  const normalized = value.trim().replace(/[\r\n{}\[\];]/g, '')
  return normalized || 'varchar'
}

function removeSourceRange(content: string, range: DbmlSourceRange) {
  const lineStart = content.lastIndexOf('\n', Math.max(0, range.start - 1)) + 1
  const nextLine = content.indexOf('\n', range.end)
  const linePrefix = content.slice(lineStart, range.start)
  const start = linePrefix.trim() ? range.start : lineStart
  const end = nextLine >= 0 ? nextLine + 1 : range.end
  return `${content.slice(0, start)}${content.slice(end)}`
}

export function appendDbmlTable(content: string, name: string) {
  const tableName = safeDbmlIdentifier(name)
  const separator = content.trim() ? '\n\n' : ''
  return `${content.trimEnd()}${separator}Table ${tableName} {\n  id bigint [pk]\n}\n`
}

export function removeDbmlTable(content: string, table: DbmlTable) {
  if (!table.sourceRange) throw new Error(`Source location is unavailable for ${table.qualifiedName}.`)
  return removeSourceRange(content, table.sourceRange).replace(/\n{3,}/g, '\n\n')
}

export function appendDbmlColumn(content: string, table: DbmlTable, name: string, dataType = 'varchar') {
  if (!table.sourceRange) throw new Error(`Source location is unavailable for ${table.qualifiedName}.`)
  const closingBrace = content.lastIndexOf('}', table.sourceRange.end)
  if (closingBrace < table.sourceRange.start) throw new Error(`Could not find the closing brace for ${table.qualifiedName}.`)
  const prefix = content.slice(0, closingBrace).replace(/[ \t]+$/, '')
  const needsNewline = !prefix.endsWith('\n')
  return `${prefix}${needsNewline ? '\n' : ''}  ${safeDbmlIdentifier(name)} ${safeDbmlType(dataType)}\n${content.slice(closingBrace)}`
}

export function removeDbmlColumn(content: string, table: DbmlTable, column: DbmlColumn) {
  if (column.sourcePartialName) throw new Error(`Column ${column.name} is supplied by TablePartial ${column.sourcePartialName}; edit the partial in DBML source.`)
  if (!column.sourceRange) throw new Error(`Source location is unavailable for ${table.qualifiedName}.${column.name}.`)
  return removeSourceRange(content, column.sourceRange)
}

const escapedPattern = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

export function setDbmlTableGroup(content: string, schema: DbmlSchema, tableQualifiedName: string, targetGroupQualifiedName = '') {
  const table = schema.tables.find((candidate) => candidate.qualifiedName === tableQualifiedName)
  if (!table) throw new Error(`Table ${tableQualifiedName} was not found.`)
  const target = targetGroupQualifiedName ? schema.tableGroups.find((group) => group.qualifiedName === targetGroupQualifiedName) : undefined
  if (targetGroupQualifiedName && !target) throw new Error(`Table group ${targetGroupQualifiedName} was not found.`)
  const affected = schema.tableGroups.filter((group) => group.tableNames.includes(tableQualifiedName) || group.qualifiedName === targetGroupQualifiedName)
  if (affected.some((group) => !group.sourceRange)) throw new Error('Table group source locations are unavailable.')
  const names = [table.qualifiedName, table.name].map(escapedPattern)
  const membershipLine = new RegExp(`(^|\\n)[ \\t]*(?:${names.join('|')})[ \\t]*(?=\\n|$)`, 'g')
  let next = content
  for (const group of [...affected].sort((left, right) => right.sourceRange!.start - left.sourceRange!.start)) {
    const range = group.sourceRange!
    const block = next.slice(range.start, range.end)
    const opening = block.indexOf('{')
    const closing = block.lastIndexOf('}')
    if (opening < 0 || closing < opening) throw new Error(`Could not edit table group ${group.qualifiedName}.`)
    let body = block.slice(opening + 1, closing)
    if (body.trim() === table.qualifiedName || body.trim() === table.name) body = ''
    else body = body.replace(membershipLine, '$1')
    if (group.qualifiedName === targetGroupQualifiedName) {
      const entry = group.schemaName === table.schemaName ? table.name : table.qualifiedName
      body = `\n  ${entry}${body.startsWith('\n') || !body ? '' : '\n'}${body.replace(/^\n+/, '')}`
    }
    const replacement = `${block.slice(0, opening + 1)}${body}${body && !body.endsWith('\n') ? '\n' : ''}${block.slice(closing)}`
    next = `${next.slice(0, range.start)}${replacement}${next.slice(range.end)}`
  }
  return next
}

const cleanDbmlGroupName = (value: string) => value.replace(/\s+/g, ' ').trim().slice(0, 120)
const dbmlGroupIdentifier = (value: string) => {
  const clean = cleanDbmlGroupName(value)
  return /^[A-Za-z_][A-Za-z0-9_]*$/.test(clean) ? clean : `"${clean.replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"`
}
const cleanDbmlColor = (value: string | undefined) => {
  const clean = String(value || '').trim()
  return /^#[0-9a-f]{3}(?:[0-9a-f]{3})?$/i.test(clean) ? clean.toUpperCase() : ''
}
const dbmlNote = (value: string) => value.includes('\n')
  ? `Note: '''\n${value.replace(/'''/g, "\\'\\'\\'")}'''`
  : `Note: '${value.replace(/\\/g, '\\\\').replace(/'/g, "\\'")}'`

function portableGovernanceNote(note: string, governance: DbmlTableGovernance | null) {
  const marker = governance ? `${DBML_GOVERNANCE_MARKER} ${JSON.stringify(governance, Object.keys(governance).sort())}` : ''
  return [note.trim(), marker].filter(Boolean).join('\n\n')
}

export function setDbmlTableGovernance(content: string, table: DbmlTable, governance: DbmlTableGovernance | null) {
  if (!table.sourceRange) throw new Error(`Source location is unavailable for ${table.qualifiedName}.`)
  if (governance) {
    const findings = validateDbmlTableGovernance(governance)
    if (findings.length) throw new Error(findings[0])
  }
  const block = content.slice(table.sourceRange.start, table.sourceRange.end)
  const opening = block.indexOf('{')
  const closing = block.lastIndexOf('}')
  if (opening < 0 || closing < opening) throw new Error(`Could not edit ${table.qualifiedName}.`)
  const notePattern = /^\s*Note\s*:\s*(?:'''[\s\S]*?'''|'(?:\\.|[^'])*')\s*$/gim
  const withoutTableNote = block.slice(0, opening + 1)
    + block.slice(opening + 1, closing).replace(notePattern, '').replace(/\n{3,}/g, '\n\n').replace(/\s+$/, '')
    + block.slice(closing)
  const combined = portableGovernanceNote(table.note, governance)
  if (!combined) {
    return `${content.slice(0, table.sourceRange.start)}${withoutTableNote}${content.slice(table.sourceRange.end)}`
  }
  const nextClosing = withoutTableNote.lastIndexOf('}')
  const left = withoutTableNote.slice(0, nextClosing).replace(/[ \t]+$/, '').replace(/\s*$/, '')
  const replacement = `${left}\n  ${dbmlNote(combined).replace(/\n/g, '\n  ')}\n${withoutTableNote.slice(nextClosing)}`
  return `${content.slice(0, table.sourceRange.start)}${replacement}${content.slice(table.sourceRange.end)}`
}

function groupMemberName(schema: DbmlSchema, groupSchemaName: string, qualifiedName: string) {
  const table = schema.tables.find((candidate) => candidate.qualifiedName === qualifiedName)
  if (!table) throw new Error(`Table ${qualifiedName} was not found.`)
  return groupSchemaName === table.schemaName ? table.name : table.qualifiedName
}

function insertDbmlBlock(content: string, block: string, offset = content.length) {
  const safeOffset = Math.max(0, Math.min(content.length, offset))
  const left = content.slice(0, safeOffset).replace(/[ \t]+$/g, '')
  const right = content.slice(safeOffset).replace(/^[ \t]+/g, '')
  const before = left && !left.endsWith('\n\n') ? (left.endsWith('\n') ? '\n' : '\n\n') : ''
  const after = right && !right.startsWith('\n\n') ? (right.startsWith('\n') ? '\n' : '\n\n') : ''
  return `${left}${before}${block.trim()}\n${after}${right}`
}

export function createDbmlTableGroup(content: string, schema: DbmlSchema, input: DbmlTableGroupInput, insertionOffset = content.length) {
  const name = cleanDbmlGroupName(input.name)
  if (!name) throw new Error('Table group name is required.')
  if (schema.tableGroups.some((group) => group.name.toLocaleLowerCase() === name.toLocaleLowerCase())) throw new Error(`A table group named ${name} already exists.`)
  const color = cleanDbmlColor(input.color)
  const members = [...new Set(input.tableNames || [])]
  const alreadyGrouped = new Set(schema.tableGroups.flatMap((group) => group.tableNames))
  const memberLines = members.map((qualifiedName) => {
    if (alreadyGrouped.has(qualifiedName)) throw new Error(`${qualifiedName} already belongs to a table group.`)
    return `  ${groupMemberName(schema, 'public', qualifiedName)}`
  })
  const note = String(input.note || '').trim()
  const body = [...memberLines, ...(note ? dbmlNote(note).split('\n').map((line) => `  ${line}`) : [])]
  const block = `TableGroup ${dbmlGroupIdentifier(name)}${color ? ` [color: ${color}]` : ''} {\n${body.join('\n')}${body.length ? '\n' : ''}}`
  return insertDbmlBlock(content, block, insertionOffset)
}

function replaceGroupHeader(block: string, input: DbmlTableGroupInput) {
  let next = block
  if (input.name !== undefined) {
    const name = cleanDbmlGroupName(input.name)
    if (!name) throw new Error('Table group name is required.')
    next = next.replace(/(\bTableGroup\s+)(?:"(?:\\.|[^"])*"|[^\s\[{]+)/i, `$1${dbmlGroupIdentifier(name)}`)
  }
  if (input.color !== undefined) {
    const color = cleanDbmlColor(input.color)
    const opening = next.indexOf('{')
    const header = next.slice(0, opening)
    const body = next.slice(opening)
    let updatedHeader = header
    if (/\bcolor\s*:/i.test(header)) {
      updatedHeader = color
        ? header.replace(/\bcolor\s*:\s*#[0-9a-f]{3,6}/i, `color: ${color}`)
        : header.replace(/\s*,?\s*color\s*:\s*#[0-9a-f]{3,6}\s*,?/i, (match) => match.includes(',') ? ',' : '')
    } else if (color) {
      updatedHeader = /\[[^\]]*\]/.test(header)
        ? header.replace(/\[([^\]]*)\]/, (_match, settings: string) => `[${settings.trim()}${settings.trim() ? ', ' : ''}color: ${color}]`)
        : `${header.trimEnd()} [color: ${color}] `
    }
    updatedHeader = updatedHeader.replace(/\[\s*,?\s*\]/, '').replace(/,\s*,/g, ',')
    next = `${updatedHeader}${body}`
  }
  return next
}

function replaceGroupMembers(block: string, schema: DbmlSchema, group: DbmlTableGroup, tableNames: string[]) {
  const opening = block.indexOf('{')
  const closing = block.lastIndexOf('}')
  if (opening < 0 || closing < opening) throw new Error(`Could not edit table group ${group.qualifiedName}.`)
  const oldNames = new Set(group.tableNames.flatMap((qualifiedName) => {
    const table = schema.tables.find((candidate) => candidate.qualifiedName === qualifiedName)
    return table ? [table.name.toLocaleLowerCase(), table.qualifiedName.toLocaleLowerCase()] : [qualifiedName.toLocaleLowerCase()]
  }))
  const bodyLines = block.slice(opening + 1, closing).split('\n')
  const preserved = bodyLines.filter((line) => {
    const candidate = line.trim().replace(/\s+\/\/.*$/, '').toLocaleLowerCase()
    return !oldNames.has(candidate)
  })
  while (preserved.length && !preserved[0].trim()) preserved.shift()
  while (preserved.length && !preserved[preserved.length - 1].trim()) preserved.pop()
  const memberLines = [...new Set(tableNames)].map((qualifiedName) => `  ${groupMemberName(schema, group.schemaName, qualifiedName)}`)
  const nextBody = [...memberLines, ...preserved]
  return `${block.slice(0, opening + 1)}\n${nextBody.join('\n')}${nextBody.length ? '\n' : ''}${block.slice(closing)}`
}

function replaceGroupNote(block: string, note: string) {
  const opening = block.indexOf('{')
  const closing = block.lastIndexOf('}')
  if (opening < 0 || closing < opening) return block
  const before = block.slice(0, opening + 1)
  const after = block.slice(closing)
  let body = block.slice(opening + 1, closing)
  const notePattern = /\n[ \t]*Note\s*:\s*(?:'''[\s\S]*?'''|'(?:\\.|[^'])*')\s*(?=\n|$)/i
  const clean = note.trim()
  if (notePattern.test(body)) body = clean ? body.replace(notePattern, `\n  ${dbmlNote(clean).replace(/\n/g, '\n  ')}`) : body.replace(notePattern, '')
  else if (clean) body = `${body.replace(/\s*$/, '')}\n  ${dbmlNote(clean).replace(/\n/g, '\n  ')}\n`
  return `${before}${body}${after}`
}

export function updateDbmlTableGroup(content: string, schema: DbmlSchema, groupQualifiedName: string, input: Partial<DbmlTableGroupInput>) {
  const group = schema.tableGroups.find((candidate) => candidate.qualifiedName === groupQualifiedName)
  if (!group?.sourceRange) throw new Error(`Table group ${groupQualifiedName} was not found.`)
  if (input.tableNames) {
    const assignedElsewhere = new Map(schema.tableGroups
      .filter((candidate) => candidate.qualifiedName !== groupQualifiedName)
      .flatMap((candidate) => candidate.tableNames.map((tableName) => [tableName, candidate.name] as const)))
    const conflict = input.tableNames.find((tableName) => assignedElsewhere.has(tableName))
    if (conflict) throw new Error(`${conflict} already belongs to ${assignedElsewhere.get(conflict)}.`)
  }
  if (input.name) {
    const nextName = cleanDbmlGroupName(input.name)
    const duplicate = schema.tableGroups.find((candidate) => candidate.qualifiedName !== groupQualifiedName && candidate.name.toLocaleLowerCase() === nextName.toLocaleLowerCase())
    if (duplicate) throw new Error(`A table group named ${input.name} already exists.`)
  }
  let block = content.slice(group.sourceRange.start, group.sourceRange.end)
  block = replaceGroupHeader(block, { name: input.name ?? group.name, ...(input.color !== undefined ? { color: input.color } : {}) })
  if (input.tableNames) block = replaceGroupMembers(block, schema, group, input.tableNames)
  if (input.note !== undefined) block = replaceGroupNote(block, input.note)
  return `${content.slice(0, group.sourceRange.start)}${block}${content.slice(group.sourceRange.end)}`
}

export function dissolveDbmlTableGroup(content: string, group: DbmlTableGroup) {
  if (!group.sourceRange) throw new Error(`Table group ${group.qualifiedName} has no source location.`)
  return removeSourceRange(content, group.sourceRange).replace(/\n{3,}/g, '\n\n')
}

const stableJson = (value: unknown) => JSON.stringify(value, (key, candidate) => {
  if (key === 'sourceRange') return undefined
  if (!candidate || typeof candidate !== 'object' || Array.isArray(candidate)) return candidate
  return Object.fromEntries(Object.entries(candidate).sort(([left], [right]) => left.localeCompare(right)))
})

function changedTableFields(before: DbmlTable, after: DbmlTable) {
  const fields: string[] = []
  if (before.note !== after.note) fields.push('note')
  if (before.headerColor !== after.headerColor) fields.push('header color')
  if (stableJson(before.governance || null) !== stableJson(after.governance || null)) fields.push('table metadata')
  if (stableJson(before.columns) !== stableJson(after.columns)) fields.push('columns')
  if (stableJson(before.indexes) !== stableJson(after.indexes)) fields.push('indexes')
  if (stableJson(before.checks) !== stableJson(after.checks)) fields.push('checks')
  if (stableJson(before.partialNames) !== stableJson(after.partialNames)) fields.push('partials')
  return fields
}

export function diffDbmlSchemas(before: DbmlSchema, after: DbmlSchema): DbmlSchemaDiff {
  const beforeTables = new Map(before.tables.map((table) => [table.qualifiedName.toLowerCase(), table]))
  const afterTables = new Map(after.tables.map((table) => [table.qualifiedName.toLowerCase(), table]))
  const addedTables = [...afterTables].filter(([key]) => !beforeTables.has(key)).map(([, table]) => ({ qualifiedName: table.qualifiedName, after: table, changedFields: [] }))
  const removedTables = [...beforeTables].filter(([key]) => !afterTables.has(key)).map(([, table]) => ({ qualifiedName: table.qualifiedName, before: table, changedFields: [] }))
  const changedTables = [...afterTables].flatMap(([key, table]) => {
    const previous = beforeTables.get(key)
    if (!previous) return []
    const changedFields = changedTableFields(previous, table)
    return changedFields.length ? [{ qualifiedName: table.qualifiedName, before: previous, after: table, changedFields }] : []
  })
  const beforeRelationships = new Map(before.relationships.map((relationship) => [relationship.key, relationship]))
  const afterRelationships = new Map(after.relationships.map((relationship) => [relationship.key, relationship]))
  const addedRelationships = [...afterRelationships].filter(([key, relationship]) => !beforeRelationships.has(key) || stableJson(beforeRelationships.get(key)) !== stableJson(relationship)).map(([, relationship]) => relationship)
  const removedRelationships = [...beforeRelationships].filter(([key, relationship]) => !afterRelationships.has(key) || stableJson(afterRelationships.get(key)) !== stableJson(relationship)).map(([, relationship]) => relationship)
  const changedDefinitions = [
    ...(stableJson(before.enums) === stableJson(after.enums) ? [] : ['enums']),
    ...(stableJson(before.tablePartials) === stableJson(after.tablePartials) ? [] : ['table partials']),
    ...(stableJson(before.tableGroups) === stableJson(after.tableGroups) ? [] : ['table groups']),
  ]
  return { addedTables, removedTables, changedTables, addedRelationships, removedRelationships, changedDefinitions }
}

export function dbmlDiffChangeCount(diff: DbmlSchemaDiff) {
  return diff.addedTables.length + diff.removedTables.length + diff.changedTables.length
    + diff.addedRelationships.length + diff.removedRelationships.length + diff.changedDefinitions.length
}

export function suggestDbmlTableRenames(diff: DbmlSchemaDiff): DbmlRenameSuggestion[] {
  const candidates = diff.removedTables.flatMap((removed) => diff.addedTables.map((added) => {
    const beforeColumns = new Set((removed.before?.columns || []).map((column) => column.name.toLowerCase()))
    const afterColumns = new Set((added.after?.columns || []).map((column) => column.name.toLowerCase()))
    const intersection = [...beforeColumns].filter((name) => afterColumns.has(name)).length
    const union = new Set([...beforeColumns, ...afterColumns]).size
    const overlap = union ? intersection / union : 0
    const schemaMatch = removed.before?.schemaName.toLowerCase() === added.after?.schemaName.toLowerCase() ? .1 : 0
    return { fromTable: removed.qualifiedName, toTable: added.qualifiedName, confidence: Math.min(1, overlap * .9 + schemaMatch) }
  })).filter((candidate) => candidate.confidence >= .55).sort((left, right) => right.confidence - left.confidence)
  const usedFrom = new Set<string>()
  const usedTo = new Set<string>()
  return candidates.filter((candidate) => {
    if (usedFrom.has(candidate.fromTable) || usedTo.has(candidate.toTable)) return false
    usedFrom.add(candidate.fromTable); usedTo.add(candidate.toTable)
    return true
  })
}

export function normalizeDbmlError(error: unknown) {
  const candidate = error as { message?: string; diags?: Array<{ message?: string; location?: { start?: { line?: number; column?: number } } }> }
  if (Array.isArray(candidate?.diags) && candidate.diags.length) {
    return candidate.diags.map((diagnostic) => {
      const location = diagnostic.location?.start
      const prefix = location?.line ? `Line ${location.line}${location.column ? `, column ${location.column}` : ''}: ` : ''
      return `${prefix}${diagnostic.message || 'Invalid DBML syntax'}`
    }).join('\n')
  }
  return candidate?.message || String(error || 'Invalid DBML syntax')
}

export async function parseDbml(content: string): Promise<DbmlSchema> {
  const { Compiler } = await loadParserRuntime()
  const compiler = new Compiler()
  compiler.setSource(content || '')
  const errors = compiler.parse.errors()
  if (errors.length) {
    const parseError = new Error(errors[0].diagnostic || errors[0].message || 'Invalid DBML syntax') as Error & {
      diags?: Array<{ message: string; location?: { start: { line: number; column: number } } }>
    }
    parseError.diags = errors.map((error) => ({
      message: error.diagnostic || error.message || 'Invalid DBML syntax',
      location: error.nodeOrToken?.startPos ? {
        start: {
          line: error.nodeOrToken.startPos.line + 1,
          column: error.nodeOrToken.startPos.column + 1,
        },
      } : undefined,
    }))
    parseError.message = normalizeDbmlError(parseError)
    throw parseError
  }
  const ast = compiler.parse.rawDb()
  if (!ast) throw new Error('DBML could not be interpreted.')
  const tables: DbmlTable[] = []
  const relationships: DbmlRelationship[] = []
  const enums: DbmlEnum[] = (ast.enums || []).map((enumDef) => {
    const schemaName = enumDef.schemaName || 'public'
    return {
      schemaName,
      name: enumDef.name || 'enum',
      qualifiedName: `${schemaName}.${enumDef.name || 'enum'}`,
      note: noteValue((enumDef as any).note),
      values: (enumDef.values || []).map((value) => ({ name: value.name || '', note: noteValue(value.note) })),
    }
  })
  const tablePartials: DbmlTablePartial[] = (ast.tablePartials || []).map((partial) => ({
    name: partial.name || '',
    note: noteValue(partial.note),
    headerColor: String(partial.headerColor || ''),
    columns: (partial.fields || []).map((field) => columnRow(field, partial.name || '')),
    indexes: indexRows(partial.indexes, partial.name || ''),
    checks: checkRows(partial.checks, partial.name || ''),
  }))
  const partialsByName = new Map(tablePartials.map((partial) => [partial.name, partial]))
  for (const table of ast.tables || []) {
    const resolvedSchema = table.schemaName || 'public'
    const partialNames = (table.partials || []).map((partial) => String(partial?.name || '')).filter(Boolean)
    const indexes = [
      ...indexRows(table.indexes),
      ...partialNames.flatMap((partialName) => (partialsByName.get(partialName)?.indexes || []).map((index) => ({ ...index, sourcePartialName: partialName }))),
    ]
    const indexedPrimaryKeys = new Set(indexes.filter((index) => index.primaryKey).flatMap((index) => index.columns.filter((column) => column.type === 'column').map((column) => column.value)))
    const parsedTableNote = tableGovernance(noteValue(table.note))
    const columns = effectiveTableColumns(table, partialsByName).map((column) => indexedPrimaryKeys.has(column.name) ? { ...column, primaryKey: true, notNull: true } : column)
    if (!parsedTableNote.metadata && columns.some((column) => column.classificationOverride || column.retentionPolicyOverride)) {
      throw new Error(`Table ${resolvedSchema}.${table.name || 'table'} must define governance before column overrides can be used.`)
    }
    if (parsedTableNote.metadata?.upward_policy !== 'none' && parsedTableNote.metadata && !['public', 'internal'].includes(effectiveClassification(parsedTableNote.metadata, columns))) {
      throw new Error(`Table ${resolvedSchema}.${table.name || 'table'} has a sensitive column and cannot project upward.`)
    }
    tables.push({
      schemaName: resolvedSchema,
      name: table.name || 'table',
      qualifiedName: `${resolvedSchema}.${table.name || 'table'}`,
      note: parsedTableNote.note,
      headerColor: String(table.headerColor || ''),
      governance: parsedTableNote.metadata,
      effectiveClassification: effectiveClassification(parsedTableNote.metadata, columns),
      columns,
      indexes,
      checks: [
        ...checkRows(table.checks),
        ...partialNames.flatMap((partialName) => (partialsByName.get(partialName)?.checks || []).map((check) => ({ ...check, sourcePartialName: partialName }))),
      ],
      partialNames,
      sourceRange: sourceRange(table),
    })
  }
  for (const reference of ast.refs || []) {
    const endpoints = reference.endpoints || []
    if (endpoints.length !== 2) continue
    const [left, right] = endpoints
    const leftMany = left.relation === '*'
    const rightMany = right.relation === '*'
    const from = leftMany ? left : right
    const to = leftMany ? right : left
    const fromTable = endpointTable(from, 'public')
    const toTable = endpointTable(to, 'public')
    const fromColumns = (from.fieldNames || []).map(String)
    const toColumns = (to.fieldNames || []).map(String)
    const fromColumn = fromColumns[0] || ''
    const toColumn = toColumns[0] || ''
    const cardinality = leftMany && rightMany ? 'many_to_many' : !leftMany && !rightMany ? 'one_to_one' : 'one_to_many'
    relationships.push({
      key: `${fromTable}.(${fromColumns.join(',')})>${toTable}.(${toColumns.join(',')})`.toLowerCase(),
      name: reference.name || '',
      fromTable,
      fromColumn,
      fromColumns,
      toTable,
      toColumn,
      toColumns,
      cardinality,
      onDelete: String(reference.onDelete || ''),
      onUpdate: String(reference.onUpdate || ''),
      color: String(reference.color || ''),
    })
  }
  const tableGroups: DbmlTableGroup[] = (ast.tableGroups || []).map((group) => {
    const schemaName = group.schemaName || 'public'
    // The server exports a qualified group identity as one quoted DBML name.
    // Interpret that one prefix as the schema, so a readback can be saved again.
    const rawName = group.name || 'group'
    const name = rawName.startsWith(`${schemaName}.`) ? rawName.slice(schemaName.length + 1) : rawName
    return {
      schemaName,
      name,
      qualifiedName: `${schemaName}.${name}`,
      note: noteValue(group.note),
      color: String(group.color || ''),
      tableNames: (group.tables || []).map((table) => `${table.schemaName || schemaName}.${table.name || ''}`),
      sourceRange: sourceRange(group),
    }
  })
  return { tables, relationships, enums, tablePartials, tableGroups }
}

export async function validateDbml(content: string) {
  try {
    return { ok: true as const, schema: await parseDbml(content), error: '' }
  } catch (error) {
    return { ok: false as const, schema: null, error: normalizeDbmlError(error) }
  }
}

export async function importDdl(ddl: string, dialect: string) {
  if (!ddl.trim()) throw new Error('DDL is required.')
  if (!DBML_IMPORT_DIALECTS.some((candidate) => candidate.value === dialect)) throw new Error('Choose a supported source system.')
  try {
    if (dialect === 'databricks') {
      const { databricksDdlToDbml } = await import('./databricksDdl')
      const content = databricksDdlToDbml(ddl)
      await parseDbml(content)
      return content
    }
    const { importer } = await loadConversionRuntime()
    const source = dialect === 'mssql' ? normalizeSqlServerDdl(ddl) : ddl
    const content = String(importer.import(source, dialect as ImportFormat) || '').trim()
    if (!content) throw new Error('No DBML was produced from this DDL.')
    await parseDbml(content)
    return `${content}\n`
  } catch (error) {
    throw new Error(normalizeDbmlError(error))
  }
}

export async function exportDbml(content: string, dialect: string) {
  if (dialect === 'dbml') return content
  try {
    if (dialect === 'databricks') {
      const [{ dbmlSchemaToDatabricksDdl }, schema] = await Promise.all([import('./databricksExport'), parseDbml(content)])
      return dbmlSchemaToDatabricksDdl(schema)
    }
    const { exporter } = await loadConversionRuntime()
    return String(exporter.export(content, dialect as ExportFormat) || '')
  } catch (error) {
    throw new Error(normalizeDbmlError(error))
  }
}

export function dbmlVersionRows(value: unknown): DbmlVersion[] {
  if (!Array.isArray(value)) return []
  return value.filter((entry): entry is DbmlVersion => Boolean(
    entry && typeof entry === 'object' && typeof entry.id === 'string' && typeof entry.content === 'string' && typeof entry.sequence === 'number',
  )).sort((left, right) => right.sequence - left.sequence)
}

export function downloadText(filename: string, content: string, type = 'text/plain') {
  const url = URL.createObjectURL(new Blob([content], { type }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1_000)
}
