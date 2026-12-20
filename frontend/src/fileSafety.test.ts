import { describe, expect, it } from 'vitest'
import { assertSafeDdlText, FILE_LIMITS, readSafeBpmnDependencyXml, readSafeBpmnXml, readSafeDdl, readSafeDrawioXml, readSafeImageDataUrl, readSafeXlsxBytes } from './fileSafety'

function textFile(name: string, type: string, contents: string): File {
  const file = new File([contents], name, { type })
  Object.defineProperty(file, 'text', { value: async () => contents })
  return file
}

describe('browser file safety', () => {
  it('accepts bounded text DDL and rejects binary or misleading DDL files', async () => {
    await expect(readSafeDdl(textFile('schema.sql', 'text/plain', 'CREATE TABLE users (id int);')))
      .resolves.toContain('CREATE TABLE')
    await expect(readSafeDdl(textFile('schema.txt', 'text/plain', 'CREATE TABLE users (id int);')))
      .rejects.toThrow('.sql or .ddl')
    await expect(readSafeDdl(textFile('schema.sql', 'application/octet-stream', 'CREATE TABLE users (id int);')))
      .rejects.toThrow('unsupported file type')
    await expect(readSafeDdl(textFile('schema.sql', 'text/plain', 'CREATE\0TABLE')))
      .rejects.toThrow('not binary data')
  })

  it('rejects oversized text before reading it', async () => {
    let read = false
    const file = {
      name: 'schema.sql', type: 'text/plain', size: FILE_LIMITS.ddlBytes + 1,
      text: async () => { read = true; return '' },
    } as File

    await expect(readSafeDdl(file)).rejects.toThrow('2 MB or smaller')
    expect(read).toBe(false)
    expect(() => assertSafeDdlText('x'.repeat(FILE_LIMITS.ddlBytes + 1))).toThrow('2 MB or smaller')
  })

  it('blocks DTD and entity declarations in BPMN XML', async () => {
    const file = textFile('process.bpmn', 'application/xml', '<!DOCTYPE definitions [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><definitions/>')
    await expect(readSafeBpmnXml(file)).rejects.toThrow('DTD or entity')
  })

  it('accepts bounded XSD dependencies through the canonical XML boundary', async () => {
    const xsd = '<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:types"/>'
    await expect(readSafeBpmnDependencyXml(textFile('types.xsd', 'application/xml', xsd))).resolves.toBe(xsd)
    await expect(readSafeBpmnXml(textFile('types.xsd', 'application/xml', xsd))).rejects.toThrow('.bpmn or .xml')
  })

  it('accepts bounded draw.io XML through the same hardened XML boundary', async () => {
    const file = textFile('process.drawio', 'application/vnd.jgraph.mxfile', '<mxfile><diagram><mxGraphModel><root/></mxGraphModel></diagram></mxfile>')
    await expect(readSafeDrawioXml(file)).resolves.toContain('mxGraphModel')
  })

  it('leaves canonical BPMN element-count validation to the bounded server path', async () => {
    const xml = `<definitions>${'<task/>'.repeat(FILE_LIMITS.drawioElements + 1)}</definitions>`
    await expect(readSafeBpmnXml(textFile('large.bpmn', 'application/xml', xml))).resolves.toBe(xml)
    await expect(readSafeDrawioXml(textFile('large.drawio', 'application/xml', xml))).rejects.toThrow('5,000 XML elements')
  })

  it('decodes UTF-16 BPMN and makes the JSON transport declaration truthful', async () => {
    const source = '<?xml version="1.0" encoding="UTF-16"?><definitions name="订单"/>'
    const encoded = new Uint8Array(2 + source.length * 2)
    encoded.set([0xff, 0xfe])
    for (let index = 0; index < source.length; index += 1) {
      const codeUnit = source.charCodeAt(index)
      encoded[2 + index * 2] = codeUnit & 0xff
      encoded[3 + index * 2] = codeUnit >> 8
    }
    const file = new File([encoded], 'unicode.bpmn', { type: 'application/bpmn+xml' })
    Object.defineProperty(file, 'arrayBuffer', {
      value: async () => encoded.buffer.slice(encoded.byteOffset, encoded.byteOffset + encoded.byteLength),
    })

    await expect(readSafeBpmnXml(file)).resolves.toBe(
      '<?xml version="1.0" encoding="UTF-8"?><definitions name="订单"/>',
    )
  })

  it('rejects canonical BPMN above the server byte boundary before reading it', async () => {
    let read = false
    const file = {
      name: 'large.bpmn', type: 'application/xml', size: FILE_LIMITS.canonicalBpmnBytes + 1,
      arrayBuffer: async () => { read = true; return new ArrayBuffer(0) },
    } as File

    await expect(readSafeBpmnXml(file)).rejects.toThrow('2 MB or smaller')
    expect(read).toBe(false)
  })

  it('requires image bytes, extension, and MIME to agree', async () => {
    const file = new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10])], 'fake.jpg', { type: 'image/jpeg' })
    Object.defineProperty(file, 'arrayBuffer', { value: async () => new Uint8Array([0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10]).buffer })

    await expect(readSafeImageDataUrl(file)).rejects.toThrow('must match')
  })

  it('requires XLSX metadata, size, and ZIP magic', async () => {
    const wrongExtension = {
      name: 'timeline.zip', type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', size: 4,
      arrayBuffer: async () => new Uint8Array([0x50, 0x4b, 0x03, 0x04]).buffer,
    } as File
    const wrongMagic = {
      name: 'timeline.xlsx', type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', size: 4,
      arrayBuffer: async () => new Uint8Array([1, 2, 3, 4]).buffer,
    } as File

    await expect(readSafeXlsxBytes(wrongExtension)).rejects.toThrow('.xlsx')
    await expect(readSafeXlsxBytes(wrongMagic)).rejects.toThrow('valid XLSX ZIP')
  })
})
