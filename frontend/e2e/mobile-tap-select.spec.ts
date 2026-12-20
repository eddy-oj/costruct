import { expect, test, type CDPSession, type Page } from '@playwright/test'

// With the select tool a finger pans until it lifts in place; only a still
// tap selects or presses what is under it.

test.beforeEach(async ({ page }) => {
  await page.goto('/e2e/fixtures/dbml-notes/')
  await expect(page.locator('body')).toHaveAttribute('data-ready', 'true')
  await page.evaluate(() => (window as any).dbmlFixture.store.actions.setTool('select'))
})

async function touchDrag(session: CDPSession, from: { x: number; y: number }, to: { x: number; y: number }) {
  await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [from] })
  await session.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: (from.x + to.x) / 2, y: (from.y + to.y) / 2 }] })
  await session.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [to] })
  await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
}

async function touchTap(session: CDPSession, point: { x: number; y: number }) {
  await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [point] })
  await session.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: point.x + 3, y: point.y + 2 }] })
  await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
}

const tableHeader = async (page: Page) => {
  const table = await page.evaluate(() => (window as any).dbmlFixture.rect('table'))
  return { x: table.x + 55, y: table.y + 16 }
}
const selected = (page: Page) => page.evaluate(() => [...(window as any).dbmlFixture.store.$selection.get().nodes])
const tablePosition = (page: Page) => page.evaluate(() => {
  const { x, y } = (window as any).dbmlFixture.store.doc.board.nodes.table
  return { x, y }
})
const camera = (page: Page) => page.evaluate(() => {
  const { focusX, focusY, panX, panY } = (window as any).dbmlFixture.store.$camera.get()
  return { focusX, focusY, panX, panY }
})

test('a finger dragged across an unselected table pans the board and leaves the table alone', async ({ page }) => {
  const session = await page.context().newCDPSession(page)
  const start = await tableHeader(page)
  const before = { camera: await camera(page), table: await tablePosition(page) }
  await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [start] })
  await expect.poll(() => page.evaluate(() => (window as any).dbmlFixture.manipulation())).toBe('pan')
  await session.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: start.x + 90, y: start.y + 60 }] })
  await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await expect.poll(() => camera(page)).not.toEqual(before.camera)
  expect(await tablePosition(page)).toEqual(before.table)
  expect(await selected(page)).toEqual([])
})

test('a still tap selects the table without moving the board', async ({ page }) => {
  const session = await page.context().newCDPSession(page)
  const before = { camera: await camera(page), table: await tablePosition(page) }
  await touchTap(session, await tableHeader(page))
  await expect.poll(() => selected(page)).toEqual(['table'])
  expect(await camera(page)).toEqual(before.camera)
  expect(await tablePosition(page)).toEqual(before.table)
})

test('a finger dragged on an already selected table moves it instead of panning', async ({ page }) => {
  const session = await page.context().newCDPSession(page)
  const start = await tableHeader(page)
  await touchTap(session, start)
  await expect.poll(() => selected(page)).toEqual(['table'])
  const before = { camera: await camera(page), table: await tablePosition(page) }
  await touchDrag(session, start, { x: start.x + 80, y: start.y + 40 })
  await expect.poll(() => tablePosition(page)).not.toEqual(before.table)
  expect(await camera(page)).toEqual(before.camera)
})

test('a pan that ends on a table control does not press it, but a tap does', async ({ page }) => {
  const session = await page.context().newCDPSession(page)
  const control = await page.evaluate(() => (window as any).dbmlFixture.control('table', 'Table docs'))
  await touchDrag(session, control, { x: control.x + 40, y: control.y + 30 })
  const moved = await page.evaluate(() => (window as any).dbmlFixture.control('table', 'Table docs'))
  // Pan back so the finger lifts on the control it started on.
  await touchDrag(session, moved, control)
  await page.evaluate(() => (window as any).dbmlFixture.settle())
  expect(await page.evaluate(() => (window as any).dbmlFixture.expanded())).toEqual([])
  const settled = await page.evaluate(() => (window as any).dbmlFixture.control('table', 'Table docs'))
  await touchTap(session, settled)
  await expect.poll(() => page.evaluate(() => (window as any).dbmlFixture.expanded())).toEqual(['table'])
})

test('a tap on empty board clears the selection', async ({ page }) => {
  const session = await page.context().newCDPSession(page)
  await touchTap(session, await tableHeader(page))
  await expect.poll(() => selected(page)).toEqual(['table'])
  await touchTap(session, { x: 20, y: 20 })
  await expect.poll(() => selected(page)).toEqual([])
})

test('two fingers still pinch without selecting what they land on', async ({ page }) => {
  const session = await page.context().newCDPSession(page)
  const start = await tableHeader(page)
  const before = await page.evaluate(() => (window as any).dbmlFixture.store.$camera.get().zoom)
  await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ ...start, id: 1 }, { x: start.x + 60, y: start.y, id: 2 }] })
  await session.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: start.x - 30, y: start.y, id: 1 }, { x: start.x + 90, y: start.y, id: 2 }] })
  await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await expect.poll(() => page.evaluate(() => (window as any).dbmlFixture.store.$camera.get().zoom)).toBeGreaterThan(before)
  expect(await selected(page)).toEqual([])
})
