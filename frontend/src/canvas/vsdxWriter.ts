import { strToU8, zipSync } from 'fflate'

/** Pixel-based drawing contract. Keep in sync with the server writer and shared fixtures. */
export interface VisioNode {
  id: string; x: number; y: number; width: number; height: number
  angle?: number
  shape: 'rect' | 'circle' | 'diamond'; radius: number
  fill: string; fillOpacity: number; stroke: string; strokeOpacity: number; strokeWidth: number
  text: string; textColor: string; textOpacity: number; font: string; fontSize: number
  bold?: boolean; icon?: string; horizontalIcon?: boolean
  align: 'left' | 'center' | 'right'; verticalAlign: 'top' | 'middle' | 'bottom'
  textX?: number; textY?: number; textWidth?: number; textHeight?: number; textAngle?: number
}
export interface VisioEdge {
  id: string; source?: string | null; target?: string | null
  points: Array<{ x: number; y: number }>
  stroke: string; width: number; dashed: boolean; dotted?: boolean; directed: boolean
  text: string; textColor: string
}
export interface VisioDrawing {
  nodes: VisioNode[]; edges: VisioEdge[]; order: string[]
  bounds: { x: number; y: number; width: number; height: number }
  background: string | null; title: string; author: string
}

const NS = 'http://schemas.microsoft.com/office/visio/2012/main'
const REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
const xml = (v: unknown) => String(v ?? '').replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;')
const num = (n: number) => {
  if (!Number.isFinite(n)) throw new Error('Cannot export non-finite Visio geometry.')
  return String(Number(n.toFixed(9)))
}
const cell = (name: string, value: number | string, formula?: string) => `<Cell N="${name}" V="${typeof value === 'number' ? num(value) : xml(value)}"${formula ? ` F="${xml(formula)}"` : ''}/>`
const section = (name: string, body: string) => `<Section N="${name}">${body}</Section>`
const row = (index: number, body: string, type?: string) => `<Row IX="${index}"${type ? ` T="${type}"` : ''}>${body}</Row>`
const pointRow = (index: number, x: number, y: number, fx?: string, fy?: string) => row(index, cell('X', x, fx) + cell('Y', y, fy), index === 1 ? 'MoveTo' : 'LineTo')
const geometry = (body: string, noFill = false) => `<Section N="Geometry" IX="0">${cell('NoFill', noFill ? 1 : 0)}${cell('NoLine', 0)}${body}</Section>`

function nodeGeometry(node: VisioNode) {
  const w = node.width / 96; const h = node.height / 96
  if (node.shape === 'circle') return geometry(row(1, cell('X', w / 2, 'Width*0.5') + cell('Y', h / 2, 'Height*0.5') + cell('A', w, 'Width') + cell('B', h / 2, 'Height*0.5') + cell('C', w / 2, 'Width*0.5') + cell('D', h, 'Height'), 'Ellipse'))
  if (node.shape === 'rect' && node.radius > 0) {
    const r = Math.min(node.radius / 96, w / 2, h / 2)
    const corners = [[w - r, r, -Math.PI / 2], [w - r, h - r, 0], [r, h - r, Math.PI / 2], [r, r, Math.PI]]
    const points = corners.flatMap(([cx, cy, start]) => Array.from({ length: 6 }, (_, i) => ({ x: cx + r * Math.cos(start + i * Math.PI / 10), y: cy + r * Math.sin(start + i * Math.PI / 10) })))
    points.push(points[0])
    return geometry(points.map((p, i) => pointRow(i + 1, p.x, p.y, `Width*${num(p.x / w)}`, `Height*${num(p.y / h)}`)).join(''))
  }
  const points = node.shape === 'diamond' ? [[.5, 0], [1, .5], [.5, 1], [0, .5], [.5, 0]] : [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]
  return geometry(points.map(([x, y], i) => pointRow(i + 1, x * w, y * h, `Width*${x}`, `Height*${y}`)).join(''))
}

function textSections(node: VisioNode) {
  const character = (size: number, bold: boolean, font: string) => cell('Font', font) + cell('Size', size / 96) + cell('Color', node.textColor) + cell('Style', bold ? 1 : 0) + cell('ColorTrans', 1 - node.textOpacity)
  return section('Character', row(0, character(node.fontSize, Boolean(node.bold), node.font)))
    + section('Paragraph', row(0, cell('HorzAlign', ['left', 'center', 'right'].indexOf(node.align)) + cell('SpLine', -1) + cell('SpBefore', 0) + cell('SpAfter', 0)))
}

/** Write native shapes, cached geometry and glue. No masters or embedded page image required. */
export function writeVisioDrawing(drawing: VisioDrawing): Blob {
  const { bounds } = drawing
  const pageWidth = Math.max(1, bounds.width / 96); const pageHeight = Math.max(1, bounds.height / 96)
  const ids = new Map(drawing.nodes.map((node, index) => [node.id, index + 1]))
  const nodes = new Map(drawing.nodes.map(node => [node.id, node]))
  const fonts = [...new Set(['Arial', ...drawing.nodes.map(node => node.font)])]
  const connections = new Map<string, Array<{ x: number; y: number }>>()
  const connects: string[] = []
  const fragments = new Map<string, string>()
  const pagePoint = (p: { x: number; y: number }) => ({ x: (p.x - bounds.x) / 96, y: pageHeight - (p.y - bounds.y) / 96 })
  drawing.edges.forEach((edge, index) => {
    if (!edge.points.length) return
    const id = drawing.nodes.length + index + 1
    const start = pagePoint(edge.points[0]); const end = pagePoint(edge.points.at(-1)!)
    const dx = end.x - start.x; const dy = end.y - start.y
    const length = Math.hypot(dx, dy); const angle = length ? Math.atan2(dy, dx) : 0
    const endpoint = (which: 'Begin' | 'End', sourceId: string | null | undefined, p: { x: number; y: number }, world: { x: number; y: number }) => {
      const node = sourceId ? nodes.get(sourceId) : undefined
      let formula: string | undefined
      if (node) {
        const list = connections.get(node.id) || []
        const local = { x: (world.x - node.x) / node.width, y: 1 - (world.y - node.y) / node.height }
        let ix = list.findIndex(v => Math.abs(v.x - local.x) < 1e-8 && Math.abs(v.y - local.y) < 1e-8)
        if (ix < 0) { ix = list.length; list.push(local); connections.set(node.id, list) }
        formula = `PAR(PNT(Sheet.${ids.get(node.id)}!Connections.X${ix + 1},Sheet.${ids.get(node.id)}!Connections.Y${ix + 1}))`
        connects.push(`<Connect FromSheet="${id}" FromCell="${which}X" FromPart="${which === 'Begin' ? 9 : 12}" ToSheet="${ids.get(node.id)}" ToCell="Connections.X${ix + 1}" ToPart="${100 + ix}"/>`)
      }
      return cell(`${which}X`, p.x, formula) + cell(`${which}Y`, p.y, formula) + (node ? cell(which === 'Begin' ? 'BegTrigger' : 'EndTrigger', 0, `_XFTRIGGER(Sheet.${ids.get(node.id)}!EventXFMod)`) : '')
    }
    const local = edge.points.map(p => {
      const q = pagePoint(p); const x = q.x - start.x; const y = q.y - start.y
      return { x: x * Math.cos(angle) + y * Math.sin(angle), y: -x * Math.sin(angle) + y * Math.cos(angle) }
    })
    const shape = `<Shape ID="${id}" NameU="Dynamic connector.${index + 1}" Type="Shape">`
      + cell('ObjType', 2) + cell('PinX', (start.x + end.x) / 2, '(BeginX+EndX)*0.5') + cell('PinY', (start.y + end.y) / 2, '(BeginY+EndY)*0.5')
      + cell('Width', length, 'SQRT((EndX-BeginX)^2+(EndY-BeginY)^2)') + cell('Height', 0) + cell('LocPinX', length / 2, 'Width*0.5') + cell('LocPinY', 0) + cell('Angle', angle, 'ATAN2(EndY-BeginY,EndX-BeginX)')
      + endpoint('Begin', edge.source, start, edge.points[0]) + endpoint('End', edge.target, end, edge.points.at(-1)!)
      + cell('LineColor', edge.stroke) + cell('LineWeight', edge.width / 96) + cell('LinePattern', edge.dotted ? 3 : edge.dashed ? 2 : 1) + cell('EndArrow', edge.directed ? 4 : 0) + cell('EndArrowSize', 2) + cell('FillPattern', 0)
      + cell('TxtPinX', length / 2, 'Width*0.5') + cell('TxtPinY', 0) + cell('TxtWidth', Math.max(1, Math.min(3, length))) + cell('TxtHeight', .3) + cell('TxtLocPinX', Math.max(1, Math.min(3, length)) / 2, 'TxtWidth*0.5') + cell('TxtLocPinY', .15, 'TxtHeight*0.5') + cell('TxtAngle', -angle, '-Angle')
      + section('Character', row(0, cell('Font', 'Arial') + cell('Size', 12 / 96) + cell('Color', edge.textColor))) + section('Paragraph', row(0, cell('HorzAlign', 1)))
      + geometry(local.map((p, i) => pointRow(i + 1, p.x, p.y, length ? `Width*${num(p.x / length)}` : undefined)).join(''), true)
      + `<Text>${xml(nodes.has(`export-document-edge-label-${edge.id}`) ? '' : edge.text)}</Text></Shape>`
    fragments.set(edge.id, shape)
  })
  let childId = drawing.nodes.length + drawing.edges.length + 2
  drawing.nodes.forEach(node => {
    const p = pagePoint(node); const w = node.width / 96; const h = node.height / 96
    let tx = (node.textX ?? node.width / 2) / 96; let ty = (node.height - (node.textY ?? node.height / 2)) / 96
    let tw = (node.textWidth ?? node.width) / 96; let th = (node.textHeight ?? node.height) / 96
    let iconShape = ''
    if (node.icon) {
      // Separate native text shape avoids UTF-8 run-length differences between Visio readers.
      const rotation = -(node.textAngle || 0)
      const offset = node.horizontalIcon ? { x: -tw / 2 + 23 / 96, y: 0 } : { x: 0, y: th / 2 - 15 / 96 }
      const ix = tx + offset.x * Math.cos(rotation) - offset.y * Math.sin(rotation)
      const iy = ty + offset.x * Math.sin(rotation) + offset.y * Math.cos(rotation)
      iconShape = `<Shapes><Shape ID="${childId++}" NameU="Icon.${ids.get(node.id)}" Type="Shape">${cell('PinX', ix, `Sheet.${ids.get(node.id)}!Width*${num(ix / w)}`)}${cell('PinY', iy, `Sheet.${ids.get(node.id)}!Height*${num(iy / h)}`)}${cell('Width', 38 / 96)}${cell('Height', 38 / 96)}${cell('LocPinX', 19 / 96)}${cell('LocPinY', 19 / 96)}${cell('Angle', rotation)}${cell('FillPattern', 0)}${cell('LinePattern', 0)}${cell('VerticalAlign', 1)}${cell('LeftMargin', 0)}${cell('RightMargin', 0)}${cell('TopMargin', 0)}${cell('BottomMargin', 0)}${textSections({ ...node, font: 'Arial', fontSize: 30, bold: true, align: 'center' })}<Text>${xml(node.icon)}</Text></Shape></Shapes>`
      const shift = node.horizontalIcon ? { x: 22 / 96, y: 0 } : { x: 0, y: -17 / 96 }
      tx += shift.x * Math.cos(rotation) - shift.y * Math.sin(rotation)
      ty += shift.x * Math.sin(rotation) + shift.y * Math.cos(rotation)
      if (node.horizontalIcon) tw = Math.max(28 / 96, tw - 44 / 96)
      else th = Math.max(node.fontSize * 1.2 / 96, th - 34 / 96)
    }
    const connectionRows = (connections.get(node.id) || []).map((p, i) => row(i, cell('X', p.x * w, `Width*${num(p.x)}`) + cell('Y', p.y * h, `Height*${num(p.y)}`) + cell('DirX', 0) + cell('DirY', 0) + cell('Type', 0)))
    fragments.set(node.id, `<Shape ID="${ids.get(node.id)}" NameU="Shape.${ids.get(node.id)}" Type="${node.icon ? 'Group' : 'Shape'}">`
      + cell('PinX', p.x + w / 2) + cell('PinY', p.y - h / 2) + cell('Width', w) + cell('Height', h) + cell('LocPinX', w / 2, 'Width*0.5') + cell('LocPinY', h / 2, 'Height*0.5') + cell('Angle', -(node.angle || 0))
      + cell('FillForegnd', node.fill) + cell('FillPattern', node.fillOpacity > 0 ? 1 : 0) + cell('FillForegndTrans', 1 - node.fillOpacity)
      + cell('LineColor', node.stroke) + cell('LinePattern', node.strokeOpacity > 0 ? 1 : 0) + cell('LineColorTrans', 1 - node.strokeOpacity) + cell('LineWeight', node.strokeWidth / 96) + cell('Rounding', node.radius / 96)
      + cell('VerticalAlign', ['top', 'middle', 'bottom'].indexOf(node.verticalAlign)) + cell('LeftMargin', 8 / 96) + cell('RightMargin', 8 / 96) + cell('TopMargin', 4 / 96) + cell('BottomMargin', 4 / 96)
      + cell('TxtPinX', tx, `Width*${num(tx / w)}`) + cell('TxtPinY', ty, `Height*${num(ty / h)}`) + cell('TxtWidth', tw, `Width*${num(tw / w)}`) + cell('TxtHeight', th, `Height*${num(th / h)}`) + cell('TxtLocPinX', tw / 2, 'TxtWidth*0.5') + cell('TxtLocPinY', th / 2, 'TxtHeight*0.5') + cell('TxtAngle', -(node.textAngle || 0))
      + textSections(node) + (connectionRows.length ? section('Connection', connectionRows.join('')) : '') + nodeGeometry(node)
      + `<Text>${xml(node.text)}</Text>${iconShape}</Shape>`)
  })
  // The backdrop is behind every editable object and cannot intercept ordinary selection.
  const backgroundId = drawing.nodes.length + drawing.edges.length + 1
  const background = drawing.background ? `<Shape ID="${backgroundId}" NameU="Page background" Type="Shape">${cell('PinX', pageWidth / 2)}${cell('PinY', pageHeight / 2)}${cell('Width', pageWidth)}${cell('Height', pageHeight)}${cell('LocPinX', pageWidth / 2)}${cell('LocPinY', pageHeight / 2)}${cell('FillForegnd', drawing.background)}${cell('FillPattern', 1)}${cell('LinePattern', 0)}${cell('LockSelect', 1)}${geometry([[0, 0], [pageWidth, 0], [pageWidth, pageHeight], [0, pageHeight], [0, 0]].map(([x, y], i) => pointRow(i + 1, x, y)).join(''))}</Shape>` : ''
  const header = '<?xml version="1.0" encoding="UTF-8"?>'
  const rels = (body: string) => `${header}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">${body}</Relationships>`
  const relation = (type: string, target: string) => `<Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/${type}" Target="${target}"/>`
  const files: Record<string, string> = {
    '[Content_Types].xml': `${header}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/visio/document.xml" ContentType="application/vnd.ms-visio.drawing.main+xml"/><Override PartName="/visio/pages/pages.xml" ContentType="application/vnd.ms-visio.pages+xml"/><Override PartName="/visio/pages/page1.xml" ContentType="application/vnd.ms-visio.page+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>`,
    '_rels/.rels': rels(relation('document', 'visio/document.xml') + '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'),
    'docProps/core.xml': `${header}<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>${xml(drawing.title)}</dc:title><dc:creator>${xml(drawing.author)}</dc:creator></cp:coreProperties>`,
    'visio/document.xml': `${header}<VisioDocument xmlns="${NS}" xmlns:r="${REL}" xml:space="preserve"><DocumentSettings/><FaceNames>${fonts.map(font => `<FaceName NameU="${xml(font)}"/>`).join('')}</FaceNames></VisioDocument>`,
    'visio/_rels/document.xml.rels': rels(relation('pages', 'pages/pages.xml')),
    'visio/pages/pages.xml': `${header}<Pages xmlns="${NS}" xmlns:r="${REL}"><Page ID="0" Name="${xml(drawing.title || 'Page-1')}" NameU="Page-1"><PageSheet>${cell('PageWidth', pageWidth)}${cell('PageHeight', pageHeight)}${cell('PageScale', 1)}${cell('DrawingScale', 1)}</PageSheet><Rel r:id="rId1"/></Page></Pages>`,
    'visio/pages/_rels/pages.xml.rels': rels(relation('page', 'page1.xml')),
    'visio/pages/page1.xml': `${header}<PageContents xmlns="${NS}" xmlns:r="${REL}" xml:space="preserve"><Shapes>${background}${drawing.order.map(id => fragments.get(id) || '').join('')}</Shapes>${connects.length ? `<Connects>${connects.join('')}</Connects>` : ''}</PageContents>`,
  }
  return new Blob([zipSync(Object.fromEntries(Object.entries(files).map(([name, value]) => [name, [strToU8(value), { mtime: new Date(1980, 0, 1) }]])))], { type: 'application/vnd.ms-visio.drawing' })
}
