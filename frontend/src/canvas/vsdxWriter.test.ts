import { describe, expect, it } from 'vitest'
import { readFileSync, mkdtempSync, writeFileSync, rmSync } from 'node:fs'
import { execFileSync, spawnSync } from 'node:child_process'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { unzipSync, strFromU8 } from 'fflate'
import type { BoardDocument, BoardSnapshot, CanvasEdge } from '../types'
import { canvasDocumentVsdx, canvasVisioDrawing } from './exportDocument'
import { DEFAULT_CANVAS_EXPORT_SETTINGS } from './exportSettings'

const snapshot: BoardSnapshot = JSON.parse(readFileSync(resolve('../test-fixtures/visio/payroll.json'), 'utf8'))
const expectedGeometry = JSON.parse(readFileSync(resolve('../test-fixtures/visio/payroll-geometry.json'), 'utf8'))
const board: BoardDocument = { ...snapshot.board, camera: snapshot.board.camera as BoardDocument['camera'], nodes: Object.fromEntries(snapshot.nodes.map(n => [n.id, n])), edges: Object.fromEntries(snapshot.edges.map(e => [e.id, e])), order: [...snapshot.nodes, ...snapshot.edges].sort((a, b) => a.sort_order - b.sort_order).map(n => n.id) }
const input = { board, snapshot, camera: board.camera, selection: { nodes: new Set<string>(), edges: new Set<string>() }, settings: structuredClone(DEFAULT_CANVAS_EXPORT_SETTINGS), metadata: { boardName: board.name, projectName: 'Fixture', author: '', createdAt: new Date('2026-09-15T12:00:00Z') } }
const bytes = (blob: Blob) => new Promise<Uint8Array>((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer)); reader.onerror = reject; reader.readAsArrayBuffer(blob) })
const unpack = async (blob: Blob) => {
  const files = unzipSync(await bytes(blob))
  return Object.fromEntries(Object.entries(files).map(([name, value]) => [name, new DOMParser().parseFromString(strFromU8(value), 'application/xml')]))
}

describe('native Visio export', () => {
  it('preserves all payroll nodes, visual properties and routed connectors without mutating the board', () => {
    const before = JSON.stringify(input)
    const drawing = canvasVisioDrawing(input)
    const primaryNodes = drawing.nodes.slice(0, 48).map(node => node.id === 'node-48'
      ? { ...node, text: expectedGeometry.nodes.find((expected: { id: string }) => expected.id === node.id)!.text }
      : node)
    expect(primaryNodes).toEqual(expectedGeometry.nodes)
    expect(drawing.nodes).toEqual(expect.arrayContaining([
      expect.objectContaining({ id: 'node-48', text: '' }),
      expect.objectContaining({ id: 'export-document-node-label-node-48', text: 'Example 48\nExample 48 detail' }),
    ]))
    expect(drawing.edges).toEqual(expectedGeometry.edges)
    expect(drawing.edges.filter(e => e.dashed)).toHaveLength(25)
    expect(drawing.edges.some(e => e.points.length > 4)).toBe(true)
    expect(JSON.stringify(input)).toBe(before)
  })

  it('writes valid page relationships, cached geometry, native fonts and actual glue', async () => {
    const files = await unpack(canvasDocumentVsdx(input))
    for (const file of Object.values(files)) expect(file.querySelector('parsererror')).toBeNull()
    expect(files['visio/document.xml'].querySelector('Pages')).toBeNull()
    expect(files['visio/pages/pages.xml'].querySelector('Page > Rel')).not.toBeNull()
    expect(files['visio/pages/pages.xml'].querySelector('Page > PageSheet')).not.toBeNull()
    const page = files['visio/pages/page1.xml']
    expect(page.querySelector('PageSheet')).toBeNull()
    const shapes = [...page.querySelectorAll('Shape')]
    expect(new Set(shapes.map(s => s.getAttribute('ID'))).size).toBe(shapes.length)
    expect(page.querySelectorAll('Shape[Type="Group"]')).toHaveLength(40)
    expect(page.querySelectorAll('cp')).toHaveLength(0)
    expect([...page.querySelectorAll('Cell[N="Font"]')].every(c => ['Arial', 'Archivo'].includes(c.getAttribute('V')!))).toBe(true)
    for (const c of page.querySelectorAll('Section[N="Geometry"] Cell[N="X"], Section[N="Geometry"] Cell[N="Y"]')) expect(Number.isFinite(Number(c.getAttribute('V')))).toBe(true)
    const links = [...page.querySelectorAll('Connect')]
    expect(links).toHaveLength(84)
    for (const link of links) {
      const source = page.querySelector(`Shape[ID="${link.getAttribute('FromSheet')}"]`)!
      const target = page.querySelector(`Shape[ID="${link.getAttribute('ToSheet')}"]`)!
      const index = Number(link.getAttribute('ToCell')!.split('X')[1]) - 1
      expect(target.querySelector(`Section[N="Connection"] Row[IX="${index}"]`)).not.toBeNull()
      expect(source.querySelector(`Cell[N="${link.getAttribute('FromCell')}"]`)!.getAttribute('F')).toContain('PAR(PNT(Sheet.')
    }
  })

  it('supports shapes, hidden layers, selection, empty boards and themes', async () => {
    const copy = structuredClone(board)
    copy.nodes['node-01'].payload.nodeShape = 'circle'
    copy.nodes['node-02'].payload.nodeShape = 'diamond'
    copy.nodes['node-03'].hidden = true
    const settings = structuredClone(input.settings)
    settings.theme = 'dark'; settings.png.background = '#0e0d0c'
    const drawing = canvasVisioDrawing({ ...input, board: copy, settings })
    expect(drawing.background).toBe('#0e0d0c')
    expect(drawing.nodes.find(n => n.id === 'node-01')!.shape).toBe('circle')
    expect(drawing.nodes.find(n => n.id === 'node-02')!.shape).toBe('diamond')
    expect(drawing.nodes.some(n => n.id === 'node-03')).toBe(false)
    expect(canvasVisioDrawing({ ...input, board: copy, settings: { ...settings, includeHiddenLayers: true } }).nodes.some(n => n.id === 'node-03')).toBe(true)
    const selected = canvasVisioDrawing({ ...input, settings: { ...settings, scope: 'selection' }, selection: { nodes: new Set(['node-01']), edges: new Set() } })
    expect(selected.nodes.filter(n => !n.id.startsWith('export-document'))).toHaveLength(1)
    const files = await unpack(canvasDocumentVsdx({ ...input, board: { ...board, nodes: {}, edges: {}, order: [] } }))
    expect(files['visio/pages/pages.xml'].querySelector('Page > Rel')).not.toBeNull()
  })

  it.skipIf(spawnSync('libreoffice', ['--version']).status !== 0)('opens the payroll export in an independent reader (a blank page fails)', async () => {
    const directory = mkdtempSync(join(tmpdir(), 'visio-payroll-'))
    try {
      const file = join(directory, 'payroll.vsdx')
      writeFileSync(file, await bytes(canvasDocumentVsdx(input)))
      const output = execFileSync('python3', [resolve('../scripts/check-visio-import.py'), file, '--minimum-texts', '48'], { timeout: 55_000, encoding: 'utf8' })
      expect(output).toContain('rendered_texts')
    } finally { rmSync(directory, { recursive: true, force: true }) }
  }, 60_000)

  it('keeps the real endpoint of a connector when only one attached shape is in view', async () => {
    const source = { ...structuredClone(board.nodes['node-01']), x: 0, y: 0, width: 180, height: 90 }
    const target = { ...structuredClone(board.nodes['node-02']), x: 320, y: 180, width: 160, height: 80 }
    const edge: CanvasEdge = { ...structuredClone(Object.values(board.edges)[0]), source_node_id: source.id, target_node_id: target.id, source: { port: 'right', offset: .5 }, target: { port: 'left', offset: .5 }, waypoints: [] }
    const viewportInput = { ...input, board: { ...board, nodes: { [source.id]: source, [target.id]: target }, edges: { [edge.id]: edge }, order: [source.id, target.id, edge.id] }, camera: { ...board.camera, focusX: 90, focusY: 45, panX: 0, panY: 0, zoom: 1 }, viewport: { width: 320, height: 240 }, settings: { ...input.settings, scope: 'viewport' as const } }
    const drawing = canvasVisioDrawing(viewportInput)
    expect(drawing.nodes.filter(n => !n.id.startsWith('export-document')).map(n => n.id)).toEqual([source.id])
    expect(drawing.edges[0].points.at(-1)).toEqual({ x: 320, y: 220 })
    const files = await unpack(canvasDocumentVsdx(viewportInput))
    expect(files['visio/pages/page1.xml'].querySelectorAll('Connect')).toHaveLength(1)
  })
})
