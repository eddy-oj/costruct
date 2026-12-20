import type { BoardDocument, ID } from '../types'
import { api } from '../api'
import { bpmnProcessForNode, nodeDescendants } from './bpmn'
import { safeBpmnProcessName } from './bpmnExport'

const PAGE_WIDTH = 842
const PAGE_HEIGHT = 595
const ascii = (value: string) => new TextEncoder().encode(value.replace(/[^\x09\x0A\x0D\x20-\x7E]/g, '?'))

function joinBytes(parts: Uint8Array[]) {
  const result = new Uint8Array(parts.reduce((total, part) => total + part.byteLength, 0))
  let offset = 0
  for (const part of parts) { result.set(part, offset); offset += part.byteLength }
  return result
}

function pdfLiteral(value: string) {
  return value.normalize('NFKD').replace(/[^\x20-\x7E]/g, '?').replace(/([\\()])/g, '\\$1')
}

export function buildPdfFromJpeg(jpeg: Uint8Array, width: number, height: number, title: string) {
  const parts: Uint8Array[] = []
  const offsets = Array<number>(7).fill(0)
  let length = 0
  const push = (part: Uint8Array | string) => {
    const bytes = typeof part === 'string' ? ascii(part) : part
    parts.push(bytes); length += bytes.byteLength
  }
  const object = (id: number, body: string) => {
    offsets[id] = length
    push(`${id} 0 obj\n${body}\nendobj\n`)
  }

  push('%PDF-1.4\n%Costruct2\n')
  object(1, '<< /Type /Catalog /Pages 2 0 R >>')
  object(2, '<< /Type /Pages /Kids [3 0 R] /Count 1 >>')
  object(3, `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${PAGE_WIDTH} ${PAGE_HEIGHT}] /Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>`)
  offsets[4] = length
  push(`4 0 obj\n<< /Type /XObject /Subtype /Image /Width ${width} /Height ${height} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${jpeg.byteLength} >>\nstream\n`)
  push(jpeg)
  push('\nendstream\nendobj\n')
  const content = `q\n${PAGE_WIDTH} 0 0 ${PAGE_HEIGHT} 0 0 cm\n/Im0 Do\nQ\n`
  object(5, `<< /Length ${ascii(content).byteLength} >>\nstream\n${content}endstream`)
  object(6, `<< /Title (${pdfLiteral(title)}) /Creator (Costruct2) /Producer (Costruct2 BPMN PDF adapter) >>`)
  const xrefOffset = length
  push('xref\n0 7\n0000000000 65535 f \n')
  for (let id = 1; id <= 6; id += 1) push(`${String(offsets[id]).padStart(10, '0')} 00000 n \n`)
  push(`trailer\n<< /Size 7 /Root 1 0 R /Info 6 0 R >>\nstartxref\n${xrefOffset}\n%%EOF\n`)
  return joinBytes(parts)
}

/** All BPMN PDF entry points use the same server renderer. */
export async function buildBpmnPdf(board: BoardDocument, processId: ID) {
  const process = bpmnProcessForNode(board, board.nodes[processId])
  if (!process) throw new Error('BPMN process map not found.')
  const blob = await api.exportBoard(board.id, {
    expected_board_revision: board.revision, format: 'pdf', scope: 'selection',
    selection_node_ids: [process.id, ...nodeDescendants(board, process.id).map((node) => node.id)],
    theme: 'light', max_dimension_px: 10000, include_hidden_layers: false,
    resolution: 4, transparent_background: false, page_size: 'a4', orientation: 'landscape', pdf_layout: 'fit',
    document_title: process.label.text || 'BPMN process map',
  })
  return new Uint8Array(await blob.arrayBuffer())
}

export async function downloadBpmnPdf(board: BoardDocument, processId: ID) {
  const process = bpmnProcessForNode(board, board.nodes[processId])
  if (!process) throw new Error('BPMN process map not found.')
  const bytes = await buildBpmnPdf(board, process.id)
  const blob = new Blob([bytes as BlobPart], { type: 'application/pdf' })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob); link.download = `${safeBpmnProcessName(process)}.pdf`; link.click()
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}
