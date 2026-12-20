import { expect, test } from '@playwright/test'

test.use({ hasTouch: true })

test.beforeEach(async ({ page }) => {
  await page.goto('/e2e/fixtures/dbml-notes/')
  await expect(page.locator('body')).toHaveAttribute('data-ready', 'true')
  await page.evaluate(() => (window as any).dbmlFixture.store.actions.setTool('hand'))
})

test('the live canvas keeps overview zoom at two percent', async ({ page }) => {
  await page.evaluate(() => (window as any).dbmlFixture.store.actions.updateCamera({ zoom: 0 }))
  await expect.poll(() => page.evaluate(() => (window as any).dbmlFixture.store.$camera.get().zoom)).toBe(.02)
})

for (const id of ['table', 'database'] as const) test(`a touch starting on a DBML ${id} pans without selecting or moving it`, async ({ page }) => {
  const before = await page.evaluate((id) => {
    const { store, rect } = (window as any).dbmlFixture
    return { camera: store.$camera.get(), board: JSON.stringify(store.doc.board.nodes), table: rect(id) }
  }, id)
  const x = before.table.x + (id === 'database' ? 25 : 55)
  const y = before.table.y + (id === 'database' ? 50 : 16)
  const session = await page.context().newCDPSession(page)
  await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] })
  await expect.poll(() => page.evaluate(() => (window as any).dbmlFixture.manipulation())).toBe('pan')
  await session.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: x + 95, y: y + 60 }] })
  await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await expect.poll(() => page.evaluate(() => (window as any).dbmlFixture.store.$camera.get().focusX)).not.toBe(before.camera.focusX)
  const after = await page.evaluate(() => {
    const { store } = (window as any).dbmlFixture
    return { nodes: JSON.stringify(store.doc.board.nodes), selected: [...store.$selection.get().nodes] }
  })
  expect(after.nodes).toBe(before.board)
  expect(after.selected).toEqual([])
})

test('a double tap on a DBML table selects it while the hand tool stays active', async ({ page }) => {
  const table = await page.evaluate(() => (window as any).dbmlFixture.rect('table'))
  const x = table.x + 55
  const y = table.y + 16
  await page.touchscreen.tap(x, y)
  await page.touchscreen.tap(x, y)
  await expect.poll(() => page.evaluate(() => [...(window as any).dbmlFixture.store.$selection.get().nodes])).toEqual(['table'])
  expect(await page.evaluate(() => (window as any).dbmlFixture.store.$tool.get())).toBe('hand')
})

test('a mouse double click also selects a node in hand mode', async ({ page }) => {
  const table = await page.evaluate(() => (window as any).dbmlFixture.rect('table'))
  await page.mouse.dblclick(table.x + 55, table.y + 16)
  await expect.poll(() => page.evaluate(() => [...(window as any).dbmlFixture.store.$selection.get().nodes])).toEqual(['table'])
  expect(await page.evaluate(() => (window as any).dbmlFixture.store.$tool.get())).toBe('hand')
})

test('a DBML control does not activate from a single tap in pan mode', async ({ page }) => {
  const control = await page.evaluate(() => (window as any).dbmlFixture.control('table', 'Table docs'))
  await page.touchscreen.tap(control.x, control.y)
  expect(await page.evaluate(() => (window as any).dbmlFixture.expanded())).toEqual([])
  expect(await page.evaluate(() => [...(window as any).dbmlFixture.store.$selection.get().nodes])).toEqual([])
})
