import type { BpmnOfflineImport } from '../api'

const BPMN_MODEL_NS = 'http://www.omg.org/spec/BPMN/20100524/MODEL'
const XSD_NS = 'http://www.w3.org/2001/XMLSchema'
const WSDL_NS = 'http://schemas.xmlsoap.org/wsdl/'
const MAX_IMPORT_DOCUMENTS = 16
const MAX_IMPORT_BYTES = 2_000_000

export interface BpmnImportCatalogSource {
  name: string
  relativePath?: string
  xml: string
}

interface ParsedSource extends BpmnImportCatalogSource {
  namespace: string
  root: Element
}

interface ImportDeclaration {
  namespace: string
  location: string
}

function parseXml(xml: string, label: string) {
  const document = new DOMParser().parseFromString(xml, 'application/xml')
  const parseError = document.getElementsByTagName('parsererror')[0]
  if (parseError) throw new Error(`${label} is not well-formed XML.`)
  return document.documentElement
}

function targetNamespace(root: Element, label: string) {
  const supported = (root.namespaceURI === BPMN_MODEL_NS && root.localName === 'definitions')
    || (root.namespaceURI === XSD_NS && root.localName === 'schema')
    || (root.namespaceURI === WSDL_NS && root.localName === 'definitions')
  if (!supported) throw new Error(`${label} must contain BPMN definitions, an XML Schema, or WSDL definitions.`)
  const namespace = root.getAttribute('targetNamespace') || ''
  if (!namespace) throw new Error(`${label} has no targetNamespace. No-namespace and chameleon schema imports are not yet supported.`)
  return namespace
}

function declarations(root: Element, ownerNamespace: string): ImportDeclaration[] {
  if (root.namespaceURI === BPMN_MODEL_NS && root.localName === 'definitions') {
    return Array.from(root.children)
      .filter((child) => child.namespaceURI === BPMN_MODEL_NS && child.localName === 'import')
      .map((child) => ({ namespace: child.getAttribute('namespace') || '', location: child.getAttribute('location') || '' }))
      .filter((item) => item.namespace && item.location)
  }
  if (root.namespaceURI === XSD_NS && root.localName === 'schema') {
    return Array.from(root.children)
      .filter((child) => child.namespaceURI === XSD_NS && ['import', 'include', 'redefine'].includes(child.localName))
      .map((child) => ({
        namespace: child.getAttribute('namespace') || ownerNamespace,
        location: child.getAttribute('schemaLocation') || '',
      }))
      .filter((item) => item.namespace && item.location)
  }
  return []
}

function normalizedPath(value: string) {
  return value.replace(/\\/g, '/').replace(/^\.\//, '')
}

function resolvedLocation(ownerLocation: string | null, requested: string) {
  const normalized = normalizedPath(requested)
  if (!ownerLocation || /^[a-z][a-z0-9+.-]*:/i.test(normalized) || normalized.startsWith('/')) return normalized
  if (/^[a-z][a-z0-9+.-]*:/i.test(ownerLocation)) return new URL(normalized, ownerLocation).toString()
  const values = `${ownerLocation.slice(0, Math.max(0, ownerLocation.lastIndexOf('/') + 1))}${normalized}`.split('/')
  const resolved: string[] = []
  for (const value of values) {
    if (!value || value === '.') continue
    if (value === '..') resolved.pop()
    else resolved.push(value)
  }
  return resolved.join('/')
}

function baseName(value: string) {
  const normalized = normalizedPath(value).split(/[?#]/, 1)[0]
  return normalized.slice(normalized.lastIndexOf('/') + 1)
}

/** Build the exact bounded, reachable offline catalog expected by the server. */
export function buildBpmnImportCatalog(rootXml: string, sources: BpmnImportCatalogSource[]): BpmnOfflineImport[] {
  if (sources.length > MAX_IMPORT_DOCUMENTS) throw new Error(`Attach no more than ${MAX_IMPORT_DOCUMENTS} dependency files.`)
  const byteCount = sources.reduce((total, source) => total + new TextEncoder().encode(source.xml).byteLength, 0)
  if (byteCount > MAX_IMPORT_BYTES) throw new Error('BPMN dependency files must be 2 MB or smaller in total.')

  const parsed: ParsedSource[] = sources.map((source) => {
    const root = parseXml(source.xml, source.name)
    return { ...source, root, namespace: targetNamespace(root, source.name) }
  })
  const root = parseXml(rootXml, 'The primary BPMN file')
  const rootNamespace = root.getAttribute('targetNamespace') || ''
  const queue = declarations(root, rootNamespace).map((item) => ({ ...item, ownerLocation: null as string | null }))
  const catalog: BpmnOfflineImport[] = []
  const catalogKeys = new Set<string>()
  const usedSources = new Set<number>()
  let catalogBytes = 0

  for (let cursor = 0; cursor < queue.length; cursor += 1) {
    const declaration = queue[cursor]
    const location = resolvedLocation(declaration.ownerLocation, declaration.location)
    const exact = parsed.map((source, index) => ({ source, index })).filter(({ source }) => {
      if (source.namespace !== declaration.namespace) return false
      const paths = [source.relativePath, source.name].filter((value): value is string => Boolean(value)).map(normalizedPath)
      return paths.includes(location) || paths.includes(normalizedPath(declaration.location))
    })
    const candidates = exact.length ? exact : parsed.map((source, index) => ({ source, index })).filter(({ source }) => (
      source.namespace === declaration.namespace && baseName(source.name) === baseName(declaration.location)
    ))
    if (candidates.length !== 1) {
      const reason = candidates.length ? 'matches more than one attached file' : 'has no matching attached file'
      throw new Error(`Import ${declaration.location} (${declaration.namespace}) ${reason}.`)
    }
    const { source, index } = candidates[0]
    const key = `${declaration.namespace}\0${location}`
    if (catalogKeys.has(key)) continue
    catalogKeys.add(key)
    usedSources.add(index)
    catalogBytes += new TextEncoder().encode(source.xml).byteLength
    if (catalogBytes > MAX_IMPORT_BYTES) throw new Error('The reachable BPMN dependency catalog exceeds 2 MB.')
    catalog.push({ namespace: declaration.namespace, location, xml: source.xml })
    if (catalog.length > MAX_IMPORT_DOCUMENTS) throw new Error(`The reachable import graph exceeds ${MAX_IMPORT_DOCUMENTS} documents.`)
    for (const child of declarations(source.root, source.namespace)) {
      queue.push({ ...child, ownerLocation: location })
    }
  }

  const unused = parsed.filter((_source, index) => !usedSources.has(index))
  if (unused.length) throw new Error(`These attached files are not reachable from the primary BPMN import: ${unused.map((item) => item.name).join(', ')}.`)
  return catalog
}
