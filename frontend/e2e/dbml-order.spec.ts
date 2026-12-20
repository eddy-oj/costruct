import { expect, test } from '@playwright/test'

for (const mode of ['light', 'dark'] as const) for (const pitch of [Math.PI / 2, 1.05]) {
  test(`${mode} ${pitch === Math.PI / 2 ? 'flat' : 'tilted'}: source order and visible relationships`, async ({ page }, testInfo) => {
    await page.goto('/e2e/fixtures/dbml-notes/')
    await expect(page.locator('body')).toHaveAttribute('data-ready', 'true')
    await page.evaluate(async ({ mode, pitch }) => {
      const f = (window as any).dbmlFixture
      const canvasPath = '/src/dbml/canvas.ts', domainPath = '/src/dbml/domain.ts', themePath = '/src/theme/costructTheme.ts'
      const { buildDbmlCanvasGraph } = await import(canvasPath)
      const { parseDbml } = await import(domainPath)
      const { createAppTheme, DEFAULT_THEME_PRIMARY } = await import(themePath)
      const source = `Table z { id int [pk] }\nTable a { id int [pk] }\nTable m { id int [pk] }\nTable n { id int [pk] }\nTableGroup "Data definitions and rules" { z\n a }\nTableGroup "Source and target specifications" { m\n n }\nRef: a.id > m.id\nRef: z.id > a.id`
      const db = f.store.doc.board.nodes.database
      f.store.doc.board.nodes = { database: db }
      f.store.doc.board.order = ['database']
      db.style = { ...db.style, dbmlViewType: 'conceptual', fillOpacity: 1 }
      db.label.text = 'DBML source order and relationships'
      const graph = buildDbmlCanvasGraph({ board: f.store.doc.board, database: db, schema: await parseDbml(source), content: source, preservePositions: false })
      f.store.actions.replaceDbmlGraph(db.id, graph.databasePatch, graph.nodes, graph.edges)
      for (const node of Object.values(f.store.doc.board.nodes) as any[]) {
        if (node.node_type === 'dbmlTableGroup') node.style.fillOpacity = 1
      }
      f.store.actions.setSelection([])
      f.engine.setSnapshot(f.store.data.snapshot)
      f.engine.setTheme(createAppTheme(DEFAULT_THEME_PRIMARY, mode).canvas)
      f.store.actions.updateCamera({ ...f.store.$camera.get(), focusX: db.x + db.width / 2, focusY: db.y + db.height / 2, zoom: .67, pitch })
      f.engine.requestRender()
      await f.settle()
    }, { mode, pitch })
    const geometry = await page.evaluate(() => {
      const f = (window as any).dbmlFixture, engine = f.engine, board = f.store.doc.board
      const groups = (Object.values(board.nodes) as any[]).filter(n => n.node_type === 'dbmlTableGroup').sort((a, b) => a.x - b.x)
      const displays = engine.content.children
      const nodeIndex = (id: string) => displays.indexOf(displays.find((child: any) => child.label === `test-node:${id}`) || engine.liveNodeDisplays.get(id)?.parts[0])
      const edgeChecks = (Object.values(board.edges) as any[]).map(edge => {
        const display = engine.liveEdgeDisplays.get(edge.id)
        return { id: edge.id, index: displays.indexOf(display.graphic), tables: [nodeIndex(edge.source_node_id), nodeIndex(edge.target_node_id)], route: display.screenRoute }
      })
      return { names: groups.map(n => n.payload.dbmlGroupName), groups: groups.map(n => nodeIndex(n.id)), database: nodeIndex('database'), edges: edgeChecks }
    })
    expect(geometry.names).toEqual(['Data definitions and rules', 'Source and target specifications'])
    for (const edge of geometry.edges) {
      expect(edge.index).toBeGreaterThan(Math.max(geometry.database, ...geometry.groups))
      expect(edge.index).toBeLessThan(Math.min(...edge.tables))
    }
    await page.screenshot({ path: testInfo.outputPath('visible-relationships.png') })
    const route = geometry.edges[0].route as Array<{ x: number; y: number }>
    const segments = route.slice(1).map((point, index) => ({
      x: (point.x + route[index].x) / 2, y: (point.y + route[index].y) / 2,
      length: Math.hypot(point.x - route[index].x, point.y - route[index].y),
    })).sort((a, b) => b.length - a.length)
    await page.mouse.click(segments[0].x, segments[0].y)
    expect(await page.evaluate(() => [...(window as any).dbmlFixture.store.$selection.get().edges])).toContain(geometry.edges[0].id)
    // Selecting a connected table must keep the emphasized stroke beneath table cards too.
    await page.evaluate(async () => {
      const f = (window as any).dbmlFixture
      f.store.actions.setSelection([(Object.values(f.store.doc.board.edges) as any[])[0].source_node_id])
      await f.settle()
    })
    expect(await page.evaluate(() => {
      const f = (window as any).dbmlFixture
      return [...f.engine.liveEdgeDisplays.values()].every((display: any) => display.graphic.parent === f.engine.content)
    })).toBe(true)
    await page.evaluate(async () => {
      const f = (window as any).dbmlFixture
      const group = (Object.values(f.store.doc.board.nodes) as any[]).find(node => node.payload.dbmlGroupName === 'Data definitions and rules')
      f.engine.setCollapsedDbmlGroups(new Set([group.id]))
      await f.settle()
    })
    await expect(page.locator('canvas')).toHaveAttribute('data-scene-visible-edge-count', '1')
    await page.evaluate(async () => {
      const f = (window as any).dbmlFixture
      f.engine.setCollapsedDbmlGroups(new Set())
      await f.settle()
    })
    await expect(page.locator('canvas')).toHaveAttribute('data-scene-visible-edge-count', '2')
    await page.evaluate(async () => {
      const f = (window as any).dbmlFixture
      f.store.doc.board.nodes.database.payload.dbmlRelationshipsHidden = true
      f.engine.requestRender(); await f.settle()
    })
    await expect(page.locator('canvas')).toHaveAttribute('data-scene-visible-edge-count', '0')
  })
}
