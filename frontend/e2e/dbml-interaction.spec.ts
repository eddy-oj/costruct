import { expect, test } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  await page.goto('/e2e/fixtures/dbml-notes/')
  await expect(page.locator('body')).toHaveAttribute('data-ready', 'true')
  await page.evaluate(() => (window as any).dbmlFixture.interactionSetup())
})

for (const [view, pitch] of [['conceptual', Math.PI / 2], ['logical', 1.05]] as const) {
  test(`${view}: a table click selects connected relationships without moving the table`, async ({ page }) => {
    await page.evaluate(({ view, pitch }) => (window as any).dbmlFixture.view(view, pitch), { view, pitch })
    const before = await page.evaluate(() => {
      const f = (window as any).dbmlFixture
      return { board: f.board(), commits: f.dragCommits(), rect: f.rect('table') }
    })
    const point = { x: before.rect.x + 55, y: before.rect.y + 16 }
    await page.mouse.click(point.x, point.y)
    await page.evaluate(() => (window as any).dbmlFixture.settle())
    const after = await page.evaluate(() => {
      const f = (window as any).dbmlFixture
      return {
        board: f.board(), commits: f.dragCommits(), rect: f.rect('table'),
        selectedNodes: [...f.store.$selection.get().nodes], selectedEdges: [...f.store.$selection.get().edges],
        relationship: f.relationshipPaint(), visible: f.relationshipVisible(),
      }
    })
    expect(after.board).toBe(before.board)
    expect(after.commits).toBe(before.commits)
    // Selection thickens the card border by a pixel; its underlying geometry stays put.
    expect(Math.abs(after.rect.x - before.rect.x)).toBeLessThan(2)
    expect(Math.abs(after.rect.y - before.rect.y)).toBeLessThan(2)
    expect(after.selectedNodes).toEqual(['table'])
    expect(after.selectedEdges).toEqual([])
    expect(after.relationship).toMatchObject({ connected: true, selected: false, emphasized: true, width: 5 })
    expect(after.visible).toBe(true)
  })
}

test('small pointer jitter does not commit a move; a real drag still does', async ({ page }) => {
  const before = await page.evaluate(() => {
    const f = (window as any).dbmlFixture
    return { board: f.board(), commits: f.dragCommits(), rect: f.rect('other') }
  })
  const point = { x: before.rect.x + 55, y: before.rect.y + 16 }
  await page.mouse.move(point.x, point.y)
  await page.mouse.down()
  await page.mouse.move(point.x + 2, point.y + 1)
  await page.mouse.up()
  await page.evaluate(() => (window as any).dbmlFixture.settle())
  expect(await page.evaluate(() => (window as any).dbmlFixture.board())).toBe(before.board)
  expect(await page.evaluate(() => (window as any).dbmlFixture.dragCommits())).toBe(before.commits)

  await page.mouse.move(point.x, point.y)
  await page.mouse.down()
  await page.mouse.move(point.x + 45, point.y + 20, { steps: 5 })
  await page.mouse.up()
  await expect.poll(() => page.evaluate(() => (window as any).dbmlFixture.dragCommits())).toBe(before.commits + 1)
  expect(await page.evaluate(() => (window as any).dbmlFixture.board())).not.toBe(before.board)
})

for (const mode of ['light', 'dark'] as const) {
  test(`${mode}: relationships remain visible and highlight in flat and tilted views`, async ({ page }) => {
    await page.evaluate(mode => (window as any).dbmlFixture.theme(mode), mode)
    for (const pitch of [Math.PI / 2, 1.05]) {
      await page.evaluate(pitch => (window as any).dbmlFixture.view('conceptual', pitch), pitch)
      const normal = await page.evaluate(() => {
        const f = (window as any).dbmlFixture
        return { paint: f.relationshipPaint(), visible: f.relationshipVisible(), rect: f.rect('table') }
      })
      expect(normal.visible).toBe(true)
      expect(normal.paint).toMatchObject({ emphasized: false, width: 3 })
      await page.screenshot({ path: test.info().outputPath(`${mode}-${pitch === Math.PI / 2 ? 'flat' : 'tilted'}-unselected.png`) })
      const point = { x: normal.rect.x + 55, y: normal.rect.y + 16 }
      await page.mouse.click(point.x, point.y)
      await page.evaluate(() => (window as any).dbmlFixture.settle())
      const selected = await page.evaluate(() => (window as any).dbmlFixture.relationshipPaint())
      expect(selected).toMatchObject({ connected: true, width: 5 })
      expect(selected.color).not.toBe(normal.paint.color)
      await page.screenshot({ path: test.info().outputPath(`${mode}-${pitch === Math.PI / 2 ? 'flat' : 'tilted'}.png`) })
      await page.evaluate(() => { const f = (window as any).dbmlFixture; f.store.actions.clearSelection(); return f.settle() })
    }
  })
}
