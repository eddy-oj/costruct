import { expect, test } from '@playwright/test'

test.use({ viewport: { width: 1200, height: 800 } })

test('multi-select mouse drag carries routed edge bendpoints with all selected objects', async ({ page }) => {
  await page.goto('/e2e/fixtures/edge-group-drag/')
  await expect(page.locator('body')).toHaveAttribute('data-ready', 'true')
  const canvas = page.locator('canvas')
  const bounds = await canvas.boundingBox()
  expect(bounds).not.toBeNull()
  const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
  const points = Object.values(centers)
  expect(points).toHaveLength(6)

  await page.mouse.move(bounds!.x + Math.min(...points.map((point) => point.x)) - 100, bounds!.y + Math.min(...points.map((point) => point.y)) - 90)
  await page.mouse.down()
  await page.mouse.move(bounds!.x + Math.max(...points.map((point) => point.x)) + 100, bounds!.y + Math.max(...points.map((point) => point.y)) + 90, { steps: 12 })
  await page.mouse.up()
  await expect.poll(() => page.evaluate(() => (window as any).edgeGroupDragFixture.selection())).toEqual({
    nodes: expect.arrayContaining(['node-0', 'node-1', 'node-2', 'node-3', 'node-4', 'node-5']),
    edges: expect.arrayContaining(['edge-0', 'edge-1', 'edge-2', 'edge-3', 'edge-4', 'edge-5', 'edge-6']),
  })

  const before = await page.evaluate(() => (window as any).edgeGroupDragFixture.snapshot())
  const grabbed = centers['node-0']
  const grabPoint = { x: bounds!.x + grabbed.x - 38, y: bounds!.y + grabbed.y - 28 }
  await page.mouse.move(grabPoint.x, grabPoint.y)
  await page.mouse.down()
  await page.mouse.move(grabPoint.x + 96, grabPoint.y + 64, { steps: 12 })
  await expect(canvas).toHaveAttribute('data-drag-preview-edge-count', '7')
  await page.mouse.up()

  const after = await page.evaluate(() => (window as any).edgeGroupDragFixture.snapshot())
  const dx = after.nodes['node-0'].x - before.nodes['node-0'].x
  const dy = after.nodes['node-0'].y - before.nodes['node-0'].y
  expect(Math.hypot(dx, dy)).toBeGreaterThan(50)
  for (const node of Object.values(after.nodes) as Array<{ id: string, x: number, y: number }>) {
    expect(node.x - before.nodes[node.id].x).toBeCloseTo(dx, 5)
    expect(node.y - before.nodes[node.id].y).toBeCloseTo(dy, 5)
  }
  for (const edge of Object.values(after.edges) as Array<{ id: string, waypoints: Array<{ x: number, y: number }> }>) {
    edge.waypoints.forEach((point, index) => {
      expect(point.x - before.edges[edge.id].waypoints[index].x).toBeCloseTo(dx, 5)
      expect(point.y - before.edges[edge.id].waypoints[index].y).toBeCloseTo(dy, 5)
    })
  }
})
