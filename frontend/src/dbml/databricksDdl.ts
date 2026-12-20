const IDENTIFIER = '(?:`[^`]+`|"[^"]+"|[A-Za-z_][A-Za-z0-9_$]*)'
const CREATE_TABLE = new RegExp(`\\bCREATE\\s+(?:OR\\s+REPLACE\\s+)?TABLE\\s+(?:IF\\s+NOT\\s+EXISTS\\s+)?(${IDENTIFIER}(?:\\s*\\.\\s*${IDENTIFIER}){0,2})\\s*\\(`, 'gi')
const CONSTRAINT_START = /^(?:CONSTRAINT\b|PRIMARY\s+KEY\b|FOREIGN\s+KEY\b|UNIQUE\b|CHECK\b|PARTITIONED\s+BY\b)/i
const COLUMN_CLAUSE = /\s+(?=COMMENT\b|NOT\s+NULL\b|NULL\b|DEFAULT\b|GENERATED\b|PRIMARY\s+KEY\b|UNIQUE\b|CONSTRAINT\b)/i

function safeIdentifier(value: string) {
  const normalized = value.replace(/^([`"])(.*)\1$/, '$2').trim().replace(/[^A-Za-z0-9_]/g, '_').replace(/^([0-9])/, '_$1')
  return normalized || 'unnamed'
}

function dbmlString(value: string) {
  return value.replaceAll('\\', '\\\\').replaceAll("'", "\\'").replace(/[\r\n]+/g, ' ').trim()
}

function stripComments(source: string) {
  let result = ''
  let quote = ''
  for (let index = 0; index < source.length; index += 1) {
    const char = source[index]
    const next = source[index + 1]
    if (quote) {
      result += char
      if (char === quote && source[index + 1] === quote) { result += source[++index]; continue }
      if (char === quote && source[index - 1] !== '\\') quote = ''
      continue
    }
    if (char === "'" || char === '"' || char === '`') { quote = char; result += char; continue }
    if (char === '-' && next === '-') {
      while (index < source.length && source[index] !== '\n') index += 1
      result += '\n'
      continue
    }
    if (char === '/' && next === '*') {
      index += 2
      while (index < source.length && !(source[index] === '*' && source[index + 1] === '/')) index += 1
      index += 1
      result += ' '
      continue
    }
    result += char
  }
  return result
}

function closingParenthesis(source: string, openingIndex: number) {
  let depth = 0
  let quote = ''
  for (let index = openingIndex; index < source.length; index += 1) {
    const char = source[index]
    if (quote) {
      if (char === quote && source[index + 1] === quote) { index += 1; continue }
      if (char === quote && source[index - 1] !== '\\') quote = ''
      continue
    }
    if (char === "'" || char === '"' || char === '`') { quote = char; continue }
    if (char === '(') depth += 1
    else if (char === ')' && --depth === 0) return index
  }
  throw new Error('Databricks CREATE TABLE statement has an unclosed column list.')
}

function splitTopLevel(source: string) {
  const parts: string[] = []
  let start = 0
  let parentheses = 0
  let angles = 0
  let quote = ''
  for (let index = 0; index < source.length; index += 1) {
    const char = source[index]
    if (quote) {
      if (char === quote && source[index + 1] === quote) { index += 1; continue }
      if (char === quote && source[index - 1] !== '\\') quote = ''
      continue
    }
    if (char === "'" || char === '"' || char === '`') quote = char
    else if (char === '(') parentheses += 1
    else if (char === ')') parentheses = Math.max(0, parentheses - 1)
    else if (char === '<') angles += 1
    else if (char === '>') angles = Math.max(0, angles - 1)
    else if (char === ',' && parentheses === 0 && angles === 0) { parts.push(source.slice(start, index).trim()); start = index + 1 }
  }
  parts.push(source.slice(start).trim())
  return parts.filter(Boolean)
}

function firstToken(source: string) {
  const trimmed = source.trim()
  if (trimmed[0] === '`' || trimmed[0] === '"') {
    const close = trimmed.indexOf(trimmed[0], 1)
    if (close < 0) throw new Error('Databricks column identifier is not closed.')
    return { token: trimmed.slice(0, close + 1), rest: trimmed.slice(close + 1).trim() }
  }
  const match = trimmed.match(/^([^\s]+)\s+([\s\S]+)$/)
  if (!match) throw new Error(`Databricks column is missing a type: ${trimmed.slice(0, 80)}`)
  return { token: match[1], rest: match[2].trim() }
}

function columnType(source: string) {
  const clause = source.search(COLUMN_CLAUSE)
  const raw = (clause < 0 ? source : source.slice(0, clause)).trim()
  if (!raw) throw new Error('Databricks column is missing a type.')
  const normalized = raw.replace(/\s+/g, ' ').replace(/,\s+/g, ',').toLowerCase()
  if (/[<>]/.test(normalized) || /\s/.test(normalized)) return { dbml: 'json', original: raw }
  return { dbml: normalized, original: '' }
}

function columnNote(source: string, originalType: string) {
  const notes: string[] = []
  if (originalType) notes.push(`Databricks type: ${originalType}`)
  const comment = source.match(/\bCOMMENT\s+'((?:[^'\\]|\\.)*)'/i)?.[1]
  if (comment) notes.push(comment.replaceAll("\\'", "'"))
  if (/\bGENERATED\b/i.test(source)) notes.push('Generated column')
  return notes.join('; ')
}

function tableMetadata(source: string) {
  const notes: string[] = []
  const using = source.match(/\bUSING\s+([A-Za-z0-9_]+)/i)?.[1]
  if (using) notes.push(`Using ${using}`)
  const partitioned = source.match(/\bPARTITIONED\s+BY\s*\(([^)]*)\)/i)?.[1]
  if (partitioned) notes.push(`Partitioned by ${partitioned.replace(/\s+/g, ' ').trim()}`)
  if (/\bTBLPROPERTIES\s*\(/i.test(source)) notes.push('Table properties retained in source DDL')
  return notes.join('; ')
}

export function databricksDdlToDbml(input: string) {
  const source = stripComments(input)
  const tables: string[] = []
  CREATE_TABLE.lastIndex = 0
  for (let match = CREATE_TABLE.exec(source); match; match = CREATE_TABLE.exec(source)) {
    const opening = CREATE_TABLE.lastIndex - 1
    const closing = closingParenthesis(source, opening)
    const rawParts = match[1].split('.').map((part) => safeIdentifier(part.trim()))
    const table = rawParts.pop() || 'table'
    const schema = rawParts.length ? safeIdentifier(rawParts.join('_')) : 'default'
    const columns = splitTopLevel(source.slice(opening + 1, closing)).filter((entry) => !CONSTRAINT_START.test(entry)).map((entry) => {
      const { token, rest } = firstToken(entry)
      const type = columnType(rest)
      const note = columnNote(rest, type.original)
      const settings = [
        /\bPRIMARY\s+KEY\b/i.test(rest) ? 'pk' : '',
        /\bNOT\s+NULL\b/i.test(rest) ? 'not null' : '',
        /\bGENERATED\s+(?:ALWAYS\s+)?AS\s+IDENTITY\b/i.test(rest) ? 'increment' : '',
        note ? `note: '${dbmlString(note)}'` : '',
      ].filter(Boolean)
      return `  ${safeIdentifier(token)} ${type.dbml}${settings.length ? ` [${settings.join(', ')}]` : ''}`
    })
    if (!columns.length) throw new Error(`Databricks table ${match[1]} has no importable columns.`)
    const terminator = source.indexOf(';', closing)
    const metadata = tableMetadata(source.slice(closing + 1, terminator < 0 ? source.length : terminator))
    tables.push(`Table ${schema}.${table} {\n${columns.join('\n')}${metadata ? `\n\n  Note: '${dbmlString(metadata)}'` : ''}\n}`)
    CREATE_TABLE.lastIndex = closing + 1
  }
  if (!tables.length) throw new Error('No Databricks CREATE TABLE statements were found.')
  return `Project databricks_import {\n  database_type: 'Databricks'\n}\n\n${tables.join('\n\n')}\n`
}
