import { unzipSync, strFromU8 } from 'fflate'
import { describe, expect, it } from 'vitest'
import type { BoardDocument, BoardSnapshot } from '../types'
import { buildCanvasExportScene, canvasDocumentJson, canvasDocumentPdf, canvasDocumentSvg, canvasDocumentVsdx, canvasExportFilename, canvasVisioDrawing, formatCanvasExportDate } from './exportDocument'
import { DEFAULT_CANVAS_EXPORT_SETTINGS } from './exportSettings'

const board: BoardDocument = {
  id: 'board-1', name: 'Main board', revision: 1,
  camera: { focusX: 0, focusY: 0, zoom: 1, pitch: Math.PI / 2, distance: 1000, panX: 0, panY: 0, yaw: 0 },
  layers: [{ id: 'visible', name: 'Visible' }, { id: 'hidden', name: 'Hidden', hidden: true }],
  nodes: {
    visible: { id: 'visible', board_id: 'board-1', node_type: 'rect', x: 10, y: 20, width: 180, height: 90, style: { fill: '#ffffff' }, label: { text: 'Editable shape' }, layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 0, revision: 1 },
    hidden: { id: 'hidden', board_id: 'board-1', node_type: 'rect', x: 300, y: 20, width: 100, height: 80, style: {}, label: { text: 'Hidden shape' }, layer_index: 1, lift: 0, parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 1, revision: 1 },
  }, edges: {}, order: ['visible', 'hidden'],
}
const snapshot: BoardSnapshot = { board: { id: board.id, project_id: 'project-1', name: board.name, camera: board.camera, layers: board.layers, revision: 1 }, nodes: Object.values(board.nodes), edges: [], timelinePlacements: [], timelines: [], lanes: [], timelineTasks: [], timelineDependencies: [], tasks: [], assignments: [] }
const input = { board, snapshot, camera: board.camera, selection: { nodes: new Set<string>(), edges: new Set<string>() }, settings: structuredClone(DEFAULT_CANVAS_EXPORT_SETTINGS), metadata: { projectName: 'Example project', boardName: board.name, author: 'Ada', version: 'V7', createdAt: new Date('2026-08-26T12:30:00Z') } }
const blobBytes = (blob: Blob) => new Promise<Uint8Array>((resolve, reject) => {
  const reader = new FileReader()
  reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer))
  reader.onerror = () => reject(reader.error)
  reader.readAsArrayBuffer(blob)
})
const blobText = async (blob: Blob) => new TextDecoder().decode(await blobBytes(blob))

describe('canvas document export', () => {
  it('creates SVG without hidden layers and includes document metadata', () => {
    const result = canvasDocumentSvg(input)
    expect(result).toContain('Editable shape')
    expect(result).not.toContain('Hidden shape')
    expect(result).toContain('&quot;version&quot;:&quot;V7&quot;')
  })

  it('exports a title badge beside the card title', () => {
    const badged = structuredClone(input)
    badged.board.nodes.visible.label = { text: 'Design first', textAlign: 'left', subtitle: 'Details', titleBadge: { text: '7', shape: 'square', fill: '#1b2f52', textColor: '#92afff' } }
    badged.snapshot = { ...snapshot, nodes: Object.values(badged.board.nodes) }
    const svg = canvasDocumentSvg(badged)
    expect(svg).toContain('data-node-title-badge-for="visible"')
    expect(svg).toMatch(/<g data-node-title-badge-for="visible"><rect[^>]*fill="#1b2f52"[^>]*\/><text[^>]*fill="#92afff"[^>]*>7<\/text><\/g>/)
    const badgeX = Number(svg.match(/data-node-title-badge-for="visible"><rect x="([\d.]+)"/)?.[1])
    const titleX = Number(svg.match(/data-node-label-for="visible"[^>]*><tspan x="([\d.]+)"/)?.[1])
    expect(titleX).toBeGreaterThan(badgeX)
  })

  it('uses the full two-percent viewport when choosing current-view content', () => {
    const overviewBoard = structuredClone(board)
    overviewBoard.nodes.visible.x = 20_000
    const settings = structuredClone(DEFAULT_CANVAS_EXPORT_SETTINGS)
    settings.scope = 'viewport'
    const scene = buildCanvasExportScene({
      ...input,
      board: overviewBoard,
      snapshot: { ...snapshot, nodes: Object.values(overviewBoard.nodes) },
      camera: { ...board.camera, zoom: .02, distance: 60_000, focusX: 0, focusY: 0, panX: 0, panY: 0 },
      settings,
      viewport: { width: 1000, height: 600 },
    })
    expect(scene.nodes.map((node) => node.id)).toContain('visible')
  })

  it('applies the selected dark export theme to document backgrounds', async () => {
    const themed = structuredClone(input)
    themed.settings.theme = 'dark'
    themed.settings.png.background = '#0c0b0a'
    expect(canvasDocumentSvg(themed)).toContain('fill="#0c0b0a"')
    expect(await blobText(canvasDocumentPdf(themed))).toContain('0.047 0.043 0.039 rg')
  })

  it('uses the export theme for automatic BPMN lane headers', () => {
    const processBoard = structuredClone(board)
    processBoard.nodes.visible = {
      ...processBoard.nodes.visible,
      node_type: 'bpmnLane',
      width: 500,
      height: 120,
      style: { fill: '#09111f', headerFill: '#15130e', textColor: '#e9e3d6' },
    }
    const value = { ...input, board: processBoard, snapshot: { ...snapshot, nodes: Object.values(processBoard.nodes) } }

    const svg = canvasDocumentSvg(value)
    expect(svg).toContain('fill="#e8eef5" fill-opacity=".98"')
    expect(svg).toContain('<text fill="#172033"')
  })

  it('creates recognizable PDF and JSON documents', async () => {
    expect(await blobText(canvasDocumentPdf(input))).toMatch(/^%PDF-1\.7/)
    const archive = JSON.parse(await blobText(canvasDocumentJson(input)))
    expect(archive.format).toBe('costruct.canvas-export.v1')
    expect(Object.keys(archive.board.nodes)).toEqual(['visible'])
  })

  it('exports BPMN lane names as compact horizontal badges', async () => {
    const processBoard = structuredClone(board)
    processBoard.nodes.visible = {
      ...processBoard.nodes.visible,
      node_type: 'bpmnLane',
      width: 900,
      height: 150,
      label: { text: 'Client invoice review and approval specialist' },
      style: { fill: '#10182f', headerFill: '#24221d', textColor: '#f1ece0' },
    }
    const value = { ...input, board: processBoard, snapshot: { ...snapshot, nodes: Object.values(processBoard.nodes) } }

    const svg = canvasDocumentSvg(value)
    expect(svg).toContain('data-bpmn-lane-header-for="visible"')
    expect(svg).not.toContain('rotate(-90')
    expect((svg.match(/<tspan/g) || []).length).toBeLessThanOrEqual(3)
    expect(await blobText(canvasDocumentPdf(value))).toContain('Client invoice')
  })

  it('exports lane meaning and AI classification without relying on colour', async () => {
    const processBoard = structuredClone(board)
    processBoard.nodes.visible = {
      ...processBoard.nodes.visible,
      node_type: 'bpmnContainer',
      payload: {
        bpmn_process_view_binding: {
          schema_version: 1,
          view_kind: 'business_responsibility',
          lane_basis: 'business_responsibility',
        },
      },
    }
    processBoard.nodes.agent = {
      ...processBoard.nodes.visible,
      id: 'agent',
      node_type: 'bpmnTask',
      x: 220,
      label: { text: 'Extract invoice evidence' },
      payload: {
        bpmn_agent_activity_binding: {
          schema_version: 3,
          agent_classification: 'non-deterministic',
        },
      },
    }
    processBoard.order = ['visible', 'agent']
    const value = { ...input, board: processBoard, snapshot: { ...snapshot, nodes: Object.values(processBoard.nodes) } }

    const svg = canvasDocumentSvg(value)
    expect(svg).toContain('Non-deterministic AI')
    expect(svg).not.toContain('Design only')
    expect(svg).not.toContain('Accountable role')
    expect(svg).not.toContain('Lanes show business responsibility')
    const pdf = await blobText(canvasDocumentPdf(value))
    expect(pdf).toContain('Non-deterministic AI')
    expect(pdf).not.toContain('Design only')
    expect(pdf).not.toContain('Lanes show business responsibility')
  })

  it('preserves node font choices in SVG and PDF exports', async () => {
    const styled = structuredClone(board)
    styled.nodes.visible.label = { text: 'Editable shape', fontSize: 24, fontFamily: 'Georgia' }
    const styledInput = { ...input, board: styled, snapshot: { ...snapshot, nodes: Object.values(styled.nodes) } }

    expect(canvasDocumentSvg(styledInput)).toContain('font-family="Georgia" font-size="24"')
    const pdf = await blobText(canvasDocumentPdf(styledInput))
    expect(pdf).toContain('/BaseFont /Times-Roman')
    expect(pdf).toContain('/F2 24 Tf')
  })

  it('exports edge data as static by default without mutating the board', async () => {
    const connected = structuredClone(board)
    connected.edges.connection = { id: 'connection', board_id: board.id, source_node_id: 'visible', target_node_id: 'hidden', source: {}, target: {}, waypoints: [], routing: 'straight', style: { animated: true }, label: '', directed: true, rewirable: true, sort_order: 2, revision: 1 }
    connected.layers[1].hidden = false
    const archive = JSON.parse(await blobText(canvasDocumentJson({ ...input, board: connected })))
    expect(archive.board.edges.connection.style.animated).toBe(false)
    expect(connected.edges.connection.style.animated).toBe(true)
  })

  it('creates an OPC Visio package with editable shapes', async () => {
    const connected = structuredClone(board)
    connected.edges.connection = { id: 'connection', board_id: board.id, source_node_id: 'visible', target_node_id: 'hidden', source: {}, target: {}, waypoints: [], routing: 'straight', style: { stroke: '#112233' }, label: 'depends on', directed: true, rewirable: true, sort_order: 2, revision: 1 }
    connected.layers[1].hidden = false
    const files = unzipSync(await blobBytes(canvasDocumentVsdx({ ...input, board: connected })))
    expect(Object.keys(files)).toContain('visio/pages/page1.xml')
    expect(strFromU8(files['visio/pages/page1.xml'])).toContain('Editable shape')
    expect(strFromU8(files['visio/pages/page1.xml'])).toContain('Dynamic connector')
    expect(strFromU8(files['visio/pages/page1.xml'])).toContain('<Connects>')
  })

  it('anchors exported connectors to explicit node boundary ports', () => {
    const connected = structuredClone(board)
    connected.layers[1].hidden = false
    connected.edges.connection = {
      id: 'connection', board_id: board.id, source_node_id: 'visible', target_node_id: 'hidden',
      source: { port: 'right', offset: .5 }, target: { port: 'left', offset: .5 }, waypoints: [],
      routing: 'straight', style: { stroke: '#112233' }, label: '', directed: true,
      rewirable: true, sort_order: 2, revision: 1,
    }
    const svg = canvasDocumentSvg({ ...input, board: connected, snapshot: { ...snapshot, nodes: Object.values(connected.nodes) } })

    expect(svg).toContain('points="190,65 300,60"')
  })

  it('preserves routed edge styling, labels, arrow colours, and catalogue glyphs in SVG', () => {
    const connected = structuredClone(board)
    connected.layers[1].hidden = false
    connected.nodes.visible = {
      ...connected.nodes.visible,
      node_type: 'icon',
      payload: { canvasStockItem: true, nodeShape: 'rounded_rectangle', icon: '▤' },
      label: { text: 'Service' },
      style: { fill: '#7c3aed', textColor: '#ffffff' },
    }
    connected.edges.connection = {
      id: 'connection', board_id: board.id, source_node_id: 'visible', target_node_id: 'hidden',
      source: { port: 'right', offset: .5 }, target: { port: 'left', offset: .5 }, waypoints: [{ x: 250, y: 0 }],
      routing: 'curved', style: { stroke: '#ef4444', lineStyle: 'dashed', labelTextColor: '#f59e0b' }, label: 'handoff', directed: true,
      rewirable: true, sort_order: 2, revision: 1,
    }
    const svg = canvasDocumentSvg({ ...input, board: connected, snapshot: { ...snapshot, nodes: Object.values(connected.nodes) } })

    expect(svg).toContain('stroke="#ef4444"')
    expect(svg).toContain('stroke-dasharray="7 5"')
    expect(svg).toContain('<marker id="edge-arrow-0"')
    expect(svg).toContain('fill="#ef4444"')
    expect(svg).toContain('data-edge-label-for="connection"')
    expect(svg).toContain('fill="#f59e0b"')
    expect(svg).toContain('handoff')
    expect(svg).toContain('▤')
    expect((svg.match(/points="[^"]+"/)?.[0].match(/ /g) || []).length).toBeGreaterThan(8)
  })

  it('preserves internal alignment and standalone node-label positions in SVG', () => {
    const positioned = structuredClone(board)
    positioned.nodes.visible.label = { text: 'Bottom right', textAlign: 'right', verticalAlign: 'bottom' }
    positioned.nodes.hidden = {
      ...positioned.nodes.hidden,
      node_type: 'circle',
      label: { text: 'Below', anchor: 'bottom' },
      style: { fill: '#059669', textColor: '#ffffff' },
    }
    positioned.layers[1].hidden = false
    const svg = canvasDocumentSvg({ ...input, board: positioned, snapshot: { ...snapshot, nodes: Object.values(positioned.nodes) } })

    expect(svg).toContain('data-node-label-for="visible" x="181" y="101" text-anchor="end" dominant-baseline="auto"')
    expect(svg).toContain('data-node-label-for="hidden" transform="translate(350 124.6) rotate(0)"')
  })

  it('exports standalone node nameplates at their canvas positions in Visio', () => {
    const positioned = structuredClone(board)
    positioned.nodes.visible.label = { text: 'Below', anchor: 'bottom' }
    const drawing = canvasVisioDrawing({ ...input, board: positioned, snapshot: { ...snapshot, nodes: Object.values(positioned.nodes) } })
    const shape = drawing.nodes.find(node => node.id === 'visible')!
    const nameplate = drawing.nodes.find(node => node.id === 'export-document-node-label-visible')!

    expect(shape.text).toBe('')
    expect(nameplate).toMatchObject({ text: 'Below', x: 66.6, height: 29.2, bold: true })
    expect(nameplate.y).toBeCloseTo(71.8)
    expect(nameplate.width).toBeCloseTo(66.8)
  })

  it('exports edge labels as positioned Visio nameplates', () => {
    const connected = structuredClone(board)
    connected.layers[1].hidden = false
    connected.edges.connection = {
      id: 'connection', board_id: board.id, source_node_id: 'visible', target_node_id: 'hidden',
      source: { port: 'right', offset: .5 }, target: { port: 'left', offset: .5 }, waypoints: [], routing: 'straight',
      style: { stroke: '#f59e0b', labelTextColor: '#ffffff' }, label: 'handoff', directed: true, rewirable: true, sort_order: 2, revision: 1,
    }
    const drawing = canvasVisioDrawing({ ...input, board: connected, snapshot: { ...snapshot, nodes: Object.values(connected.nodes) } })
    const nameplate = drawing.nodes.find(node => node.id === 'export-document-edge-label-connection')!

    expect(nameplate).toMatchObject({ text: 'handoff', width: 61.74, height: 23, radius: 6, bold: true })
    expect(nameplate.y).toBeLessThan(60)
  })

  it('uses the responsive card radius in SVG, PDF, and Visio output', async () => {
    const rounded = structuredClone(board)
    rounded.nodes.visible.style.cornerRadius = 'pill'
    const roundedInput = { ...input, board: rounded, snapshot: { ...snapshot, nodes: Object.values(rounded.nodes) } }

    expect(canvasDocumentSvg(roundedInput)).toContain('rx="45"')
    expect(await blobText(canvasDocumentPdf(roundedInput))).toMatch(/ c\n/)
    const files = unzipSync(await blobBytes(canvasDocumentVsdx(roundedInput)))
    expect(strFromU8(files['visio/pages/page1.xml'])).toContain('<Cell N="Rounding" V="0.46875"/>')
  })

  it('preserves DBML rows and attached timeline table rows in static document formats', async () => {
    const detailed = structuredClone(board)
    detailed.nodes.visible = {
      ...detailed.nodes.visible,
      node_type: 'dbmlTable', width: 286, height: 120, label: { text: 'public.users' },
      payload: { dbmlColumns: [{ name: 'id', dataType: 'bigint', primaryKey: true }, { name: 'email', dataType: 'varchar', unique: true }] },
    }
    detailed.nodes.timeline = {
      ...detailed.nodes.visible, id: 'timeline', node_type: 'timeline', x: 10, y: 180, width: 640, height: 180,
      label: { text: 'Delivery plan' }, payload: { timelineId: 'timeline-1', displayMode: 'both' }, sort_order: 2,
    }
    detailed.order = ['visible', 'timeline', 'hidden']
    const detailedSnapshot: BoardSnapshot = {
      ...snapshot, nodes: Object.values(detailed.nodes),
      timelines: [{ id: 'timeline-1', project_id: 'project-1', name: 'Delivery plan', range_start: null, range_end: null, display_config: {}, revision: 1 }],
      tasks: [{ id: 'task-1', project_id: 'project-1', title: 'Release product', description: '', status: 'not_started', progress: 0, is_milestone: false, metadata_values: {} }],
      timelineTasks: [{ id: 'item-1', timeline_id: 'timeline-1', task_id: 'task-1', parent_id: null, sibling_order: 0, lane_id: 'lane-1', stack_index: 0, start_date: '2026-09-01', finish_date: '2026-09-05', revision: 1 }],
    }
    const detailedInput = { ...input, board: detailed, snapshot: detailedSnapshot }

    const svg = canvasDocumentSvg(detailedInput)
    expect(svg).toContain('◆ id')
    expect(svg).toContain('varchar')
    expect(svg).toContain('Release product')
    expect(svg).toContain('2026-09-01 – 2026-09-05')
    const pdf = await blobText(canvasDocumentPdf(detailedInput))
    expect(pdf).toContain('(PK id)')
    expect(pdf).toContain('Release product  2026-09-01 - 2026-09-05')
    const files = unzipSync(await blobBytes(canvasDocumentVsdx(detailedInput)))
    expect(strFromU8(files['visio/pages/page1.xml'])).toContain('Release product')
  })

  it('formats document dates and expands filename tokens', () => {
    expect(formatCanvasExportDate(new Date(2026, 7, 26, 9, 5), 'DD-MMM-YYYY')).toBe('26-Aug-2026')
    expect(canvasExportFilename(input.settings, input.metadata)).toBe('Example-project-Main-board-26-Aug-2026.png')
  })
})

it('draws database relationships above opaque groups and below tables in SVG, PDF and Visio', async () => {
  const connected = structuredClone(board)
  connected.nodes = {
    database: { ...board.nodes.visible, id: 'database', node_type: 'dbmlDatabase', label: { text: 'Database container' }, style: { fill: '#102030', fillOpacity: 1 } },
    group: { ...board.nodes.visible, id: 'group', node_type: 'dbmlTableGroup', parent_node_id: 'database', label: { text: 'Group container' }, style: { fill: '#405060', fillOpacity: 1 } },
    table: { ...board.nodes.visible, id: 'table', node_type: 'dbmlTable', parent_node_id: 'group', label: { text: 'Table card' } },
  }
  connected.edges.ref = { id: 'ref', board_id: board.id, source_node_id: 'table', target_node_id: 'table', source: {}, target: {}, waypoints: [], routing: 'straight', style: { dbmlRelationship: true, dbmlDatabaseId: 'database', stroke: '#abcdef' }, label: '', directed: true, rewirable: false, sort_order: 0, revision: 0 }
  connected.order = ['ref', 'table', 'database', 'group']
  const value = { ...input, board: connected, dbmlRelationshipsVisible: true }
  const svg = canvasDocumentSvg(value)
  expect(svg.indexOf('data-node-id="database"')).toBeLessThan(svg.indexOf('data-node-id="group"'))
  expect(svg.indexOf('data-node-id="group"')).toBeLessThan(svg.indexOf('data-edge-id="ref"'))
  expect(svg.indexOf('data-edge-id="ref"')).toBeLessThan(svg.indexOf('data-node-id="table"'))
  const pdf = await blobText(canvasDocumentPdf(value))
  expect(pdf.indexOf('(Group container)')).toBeLessThan(pdf.indexOf('0.671 0.804 0.937 RG'))
  expect(pdf.indexOf('0.671 0.804 0.937 RG')).toBeLessThan(pdf.indexOf('(Table card)'))
  const files = unzipSync(await blobBytes(canvasDocumentVsdx(value)))
  const visio = strFromU8(files['visio/pages/page1.xml'])
  expect(visio.indexOf('<Text>Group container')).toBeLessThan(visio.indexOf('NameU="Dynamic connector.1"'))
  expect(visio.indexOf('NameU="Dynamic connector.1"')).toBeLessThan(visio.indexOf('<Text>Table card'))
  value.dbmlRelationshipsVisible = false
  expect(canvasDocumentSvg(value)).not.toContain('data-edge-id="ref"')
})


it('ignores legacy hidden-layer and decorative text settings in all visual exports', async () => {
  const value = structuredClone(input)
  value.settings.includeHiddenLayers = true
  Object.assign(value.settings.document, { title: 'SYNTHETIC TITLE', author: 'SYNTHETIC AUTHOR', header: 'SYNTHETIC HEADER', footer: 'SYNTHETIC FOOTER', includeDate: true, includeTime: true, includeVersion: true })
  const svg = canvasDocumentSvg(value)
  const artwork = new DOMParser().parseFromString(svg, 'image/svg+xml').querySelectorAll('text')
  const svgText = Array.from(artwork).map(n => n.textContent).join(' ')
  const pdf = await blobText(canvasDocumentPdf(value))
  const visio = canvasVisioDrawing(value)
  for (const text of ['Hidden shape', 'SYNTHETIC TITLE', 'SYNTHETIC AUTHOR', 'SYNTHETIC HEADER', 'SYNTHETIC FOOTER']) {
    expect(svgText).not.toContain(text)
    expect(pdf).not.toContain(text)
    expect(visio.nodes.map(n => n.text).join(' ')).not.toContain(text)
  }
  expect(svgText).toContain('Editable shape')
})
