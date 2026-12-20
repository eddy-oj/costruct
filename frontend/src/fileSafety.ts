export const FILE_LIMITS = {
  imageBytes: 5 * 1024 * 1024,
  ddlBytes: 2 * 1024 * 1024,
  // Canonical BPMN is parsed and structurally bounded by the hardened server.
  // Keep this byte-for-byte aligned with MAX_NORMATIVE_SOURCE_BYTES instead
  // of imposing a smaller browser-only element-count limit.
  canonicalBpmnBytes: 2_000_000,
  // Draw.io remains a client-side visual-only compatibility path and keeps
  // its independent DOM parsing limits.
  drawioBytes: 10 * 1024 * 1024,
  drawioElements: 5_000,
  xlsxBytes: 10 * 1024 * 1024,
  xlsxEntries: 256,
  xlsxUncompressedBytes: 50 * 1024 * 1024,
  xlsxMemberBytes: 20 * 1024 * 1024,
  xlsxRows: 50_000,
  xlsxColumns: 512,
} as const

const extension = (file: Pick<File, 'name'>) => file.name.toLowerCase().match(/\.[^.]+$/)?.[0] || ''

function requireMetadata(
  file: Pick<File, 'name' | 'size' | 'type'>,
  label: string,
  extensions: readonly string[],
  mimeTypes: readonly string[],
  maxBytes: number,
) {
  if (!extensions.includes(extension(file))) throw new Error(`${label} must use ${extensions.join(' or ')}.`)
  if (file.type && !mimeTypes.includes(file.type.toLowerCase())) throw new Error(`${label} has an unsupported file type.`)
  if (file.size > maxBytes) throw new Error(`${label} must be ${Math.round(maxBytes / 1024 / 1024)} MB or smaller.`)
}

function containsUnsafeXmlDeclaration(value: string) {
  return /<!\s*(?:DOCTYPE|ENTITY)\b/i.test(value)
}

function countOpeningXmlTags(value: string, limit: number) {
  let count = 0
  for (let index = value.indexOf('<'); index >= 0; index = value.indexOf('<', index + 1)) {
    const next = value[index + 1] || ''
    if (/[A-Za-z_]/.test(next) && ++count > limit) return count
  }
  return count
}

export function assertSafeDdlText(value: string) {
  if (new Blob([value]).size > FILE_LIMITS.ddlBytes) throw new Error('DDL content must be 2 MB or smaller.')
  if (value.includes('\0')) throw new Error('DDL content must contain text, not binary data.')
}

export async function readSafeDdl(file: File): Promise<string> {
  requireMetadata(file, 'DDL files', ['.sql', '.ddl'], ['text/plain', 'application/sql', 'text/sql', 'text/x-sql'], FILE_LIMITS.ddlBytes)
  const text = await file.text()
  assertSafeDdlText(text)
  return text
}

export async function readSafeBpmnXml(file: File): Promise<string> {
  requireMetadata(file, 'BPMN files', ['.bpmn', '.xml'], ['application/xml', 'text/xml', 'application/bpmn+xml'], FILE_LIMITS.canonicalBpmnBytes)
  const text = decodeXmlBytes(await fileBytes(file))
  assertSafeBpmnXmlText(text)
  return normalizeXmlTransportEncoding(text)
}

export async function readSafeBpmnDependencyXml(file: File): Promise<string> {
  requireMetadata(
    file,
    'BPMN dependency files',
    ['.bpmn', '.xml', '.xsd', '.wsdl'],
    ['application/xml', 'text/xml', 'application/bpmn+xml', 'application/wsdl+xml'],
    FILE_LIMITS.canonicalBpmnBytes,
  )
  const text = decodeXmlBytes(await fileBytes(file))
  assertSafeBpmnXmlText(text)
  return normalizeXmlTransportEncoding(text)
}

export function assertSafeBpmnXmlText(text: string) {
  if (new Blob([text]).size > FILE_LIMITS.canonicalBpmnBytes) throw new Error('BPMN content must be 2 MB or smaller.')
  if (text.includes('\0')) throw new Error('BPMN files must contain XML text, not binary data.')
  if (containsUnsafeXmlDeclaration(text)) throw new Error('BPMN files cannot contain DTD or entity declarations.')
}

export async function readSafeDrawioXml(file: File): Promise<string> {
  requireMetadata(file, 'Draw.io files', ['.drawio'], ['application/xml', 'text/xml', 'application/vnd.jgraph.mxfile'], FILE_LIMITS.drawioBytes)
  const text = decodeXmlBytes(await fileBytes(file))
  assertSafeDrawioXmlText(text)
  return normalizeXmlTransportEncoding(text)
}

export function assertSafeDrawioXmlText(text: string) {
  if (new Blob([text]).size > FILE_LIMITS.drawioBytes) throw new Error('Draw.io content must be 10 MB or smaller.')
  if (text.includes('\0')) throw new Error('Draw.io files must contain XML text, not binary data.')
  if (containsUnsafeXmlDeclaration(text)) throw new Error('Draw.io files cannot contain DTD or entity declarations.')
  if (countOpeningXmlTags(text, FILE_LIMITS.drawioElements) > FILE_LIMITS.drawioElements) {
    throw new Error(`Draw.io files cannot contain more than ${FILE_LIMITS.drawioElements.toLocaleString()} XML elements.`)
  }
}

function decodeXmlBytes(bytes: Uint8Array): string {
  let encoding = 'utf-8'
  if (bytes[0] === 0xff && bytes[1] === 0xfe) encoding = 'utf-16le'
  else if (bytes[0] === 0xfe && bytes[1] === 0xff) encoding = 'utf-16be'
  else if (bytes[0] === 0x00 && bytes[1] === 0x3c && bytes[2] === 0x00 && bytes[3] === 0x3f) encoding = 'utf-16be'
  else if (bytes[0] === 0x3c && bytes[1] === 0x00 && bytes[2] === 0x3f && bytes[3] === 0x00) encoding = 'utf-16le'
  try {
    return new TextDecoder(encoding, { fatal: true }).decode(bytes)
  } catch {
    throw new Error('XML files must use valid UTF-8 or UTF-16 text encoding.')
  }
}

async function fileBytes(file: File): Promise<Uint8Array> {
  if (typeof file.arrayBuffer === 'function') {
    return new Uint8Array(await file.arrayBuffer())
  }
  // Some test/browser shims expose File.text() without Blob.arrayBuffer().
  // This fallback is UTF-8 only; real browser uploads use the byte-preserving
  // branch above, which is required for UTF-16 XML.
  return new TextEncoder().encode(await file.text())
}

function normalizeXmlTransportEncoding(text: string): string {
  // The API transports XML inside a UTF-8 JSON string. Preserve the XML
  // document itself while making an optional declaration truthful after a
  // UTF-16 browser upload has been decoded.
  return text.replace(
    /^(\uFEFF?\s*<\?xml\b[^>]*\bencoding\s*=\s*["'])[^"']+(["'][^>]*\?>)/i,
    '$1UTF-8$2',
  )
}

type ImageKind = 'png' | 'jpeg' | 'gif' | 'webp'

function imageKind(bytes: Uint8Array): ImageKind | null {
  const pngSignature = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]
  if (bytes.length >= pngSignature.length && pngSignature.every((value, index) => bytes[index] === value)) return 'png'
  if (bytes.length >= 3 && bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) return 'jpeg'
  const header = String.fromCharCode(...bytes.slice(0, 12))
  if (header.startsWith('GIF87a') || header.startsWith('GIF89a')) return 'gif'
  if (header.startsWith('RIFF') && header.slice(8, 12) === 'WEBP') return 'webp'
  return null
}

const IMAGE_METADATA: Record<ImageKind, { extensions: string[]; mime: string }> = {
  png: { extensions: ['.png'], mime: 'image/png' },
  jpeg: { extensions: ['.jpg', '.jpeg'], mime: 'image/jpeg' },
  gif: { extensions: ['.gif'], mime: 'image/gif' },
  webp: { extensions: ['.webp'], mime: 'image/webp' },
}

export async function readSafeImageDataUrl(file: File): Promise<string> {
  requireMetadata(
    file,
    'Images',
    Object.values(IMAGE_METADATA).flatMap((item) => item.extensions),
    Object.values(IMAGE_METADATA).map((item) => item.mime),
    FILE_LIMITS.imageBytes,
  )
  const bytes = new Uint8Array(await file.arrayBuffer())
  const kind = imageKind(bytes)
  const expected = kind && IMAGE_METADATA[kind]
  if (!expected || !expected.extensions.includes(extension(file)) || (file.type && file.type.toLowerCase() !== expected.mime)) {
    throw new Error('Image content must match its PNG, JPEG, GIF, or WebP file type.')
  }
  return await new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(new Error('The image could not be read.'))
    reader.onload = () => resolve(String(reader.result))
    reader.readAsDataURL(file)
  })
}

export async function readSafeXlsxBytes(file: File): Promise<Uint8Array> {
  requireMetadata(
    file,
    'Timeline workbooks',
    ['.xlsx'],
    ['application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'],
    FILE_LIMITS.xlsxBytes,
  )
  const bytes = new Uint8Array(await file.arrayBuffer())
  if (bytes.byteLength > FILE_LIMITS.xlsxBytes) throw new Error('Timeline workbooks must be 10 MB or smaller.')
  if (bytes.length < 4 || bytes[0] !== 0x50 || bytes[1] !== 0x4b || bytes[2] !== 0x03 || bytes[3] !== 0x04) {
    throw new Error('Timeline workbooks must be valid XLSX ZIP files.')
  }
  return bytes
}

export function assertSafeXmlMember(value: string, label: string) {
  if (containsUnsafeXmlDeclaration(value)) throw new Error(`${label} cannot contain DTD or entity declarations.`)
}
