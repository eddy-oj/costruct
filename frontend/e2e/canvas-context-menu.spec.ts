import { expect, test, type Page } from '@playwright/test'

async function ensureCanvasLoaded(page: Page) {
  const toolbar = page.getByRole('toolbar', { name: 'Canvas tools' })
  const reload = page.getByRole('button', { name: 'Reload application' })
  await expect(toolbar.or(reload)).toBeVisible({ timeout: 10_000 })
  if (await reload.isVisible()) await reload.click()
  await expect(toolbar).toBeVisible()
}

test('keeps an expanded DBML context menu inside the canvas viewport', async ({ page }) => {
  test.setTimeout(60_000)
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('demo-password')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().getByRole('button', { name: 'Open project' }).click()
  await ensureCanvasLoaded(page)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()

  const fixture = await page.evaluate(async (activeProjectId) => {
    const refreshResponse = await fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'include' })
    const token = String((await refreshResponse.json()).access_token || '')
    const response = await fetch('/api/v1/boards', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ project_id: activeProjectId, name: `Context menu fixture ${crypto.randomUUID().slice(0, 8)}` }),
    })
    if (!response.ok) throw new Error(`Could not create context-menu fixture: ${response.status}`)
    const board = await response.json() as { id: string }
    return { boardId: board.id, token }
  }, projectId!)

  await page.goto(`/projects/${projectId}/boards/${fixture.boardId}`)
  await ensureCanvasLoaded(page)
  await page.setViewportSize({ width: 1280, height: 700 })
  await page.getByRole('button', { name: 'Add element' }).click()
  await page.getByRole('dialog', { name: 'Add to canvas' }).getByTestId('add-database').click()
  await page.getByRole('dialog', { name: 'Add a database' }).getByRole('button', { name: /Design a new database/ }).click()
  const create = page.getByRole('dialog').filter({ has: page.getByTestId('create-database-name-input') })
  await create.getByTestId('create-database-name-input').fill('Context menu database')
  await create.getByTestId('create-database-submit').click()

  const canvas = page.locator('.canvas-surface canvas')
  const bounds = await canvas.boundingBox()
  expect(bounds).not.toBeNull()
  await page.mouse.click(bounds!.x + bounds!.width * 0.76, bounds!.y + bounds!.height * 0.68)
  await expect(page.getByTestId('dbml-editor-panel')).toBeVisible()
  await page.getByRole('button', { name: 'Close DBML editor' }).click()
  await expect(page.locator('.sync-status')).toContainText('saved')

  let tableId = ''
  await expect.poll(async () => {
    tableId = await page.evaluate(async ({ boardId, token }) => {
      const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
      const snapshot = await response.json() as { nodes: Array<{ id: string; node_type: string }> }
      return snapshot.nodes.find((node) => node.node_type === 'dbmlTable')?.id || ''
    }, fixture)
    return tableId
  }).not.toBe('')
  await expect.poll(async () => {
    const current = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
    return Boolean(current[tableId])
  }).toBe(true)
  const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
  const tableCenter = centers[tableId]
  expect(tableCenter).toBeTruthy()
  await page.mouse.click(bounds!.x + tableCenter.x, bounds!.y + tableCenter.y, { button: 'right' })

  const menu = page.locator('.canvas-context-menu')
  await menu.getByRole('button', { name: 'Layering' }).click()
  await expect(menu.getByRole('menu', { name: 'Layering' })).toBeVisible()
  await expect.poll(async () => {
    const [menuBounds, canvasBounds] = await Promise.all([menu.boundingBox(), canvas.boundingBox()])
    if (!menuBounds || !canvasBounds) return false
    return menuBounds.x >= canvasBounds.x + 6
      && menuBounds.y >= canvasBounds.y + 6
      && menuBounds.x + menuBounds.width <= canvasBounds.x + canvasBounds.width - 6
      && menuBounds.y + menuBounds.height <= canvasBounds.y + canvasBounds.height - 6
  }).toBe(true)
})
