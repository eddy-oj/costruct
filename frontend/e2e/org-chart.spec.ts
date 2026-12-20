import { expect, test, type BrowserContext, type Page } from '@playwright/test'

async function loginAndOpen(context: BrowserContext): Promise<Page> {
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  return page
}

test('creates and extends a reusable-role organisation chart', async ({ browser }) => {
  test.setTimeout(60_000)
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async ({ projectId }) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const headers = { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` }
    const beforeResponse = await fetch(`/api/v1/projects/${projectId}/model-objects`, { headers })
    const before = await beforeResponse.json() as Array<{ id: string }>
    const response = await fetch('/api/v1/boards', {
      method: 'POST', headers,
      body: JSON.stringify({ project_id: projectId, name: 'Organisation chart fixture' }),
    })
    if (!response.ok) throw new Error(`Could not create organisation chart fixture: ${response.status}`)
    const board = await response.json()
    return { boardId: board.id as string, token, beforeIds: before.map((item) => item.id) }
  }, { projectId: projectId! })

  try {
    await page.goto(`/projects/${projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const canvas = page.locator('.canvas-surface canvas')
    const canvasBox = await canvas.boundingBox()
    expect(canvasBox).not.toBeNull()

    await page.getByRole('button', { name: 'Add element' }).click()
    const catalog = page.getByRole('dialog', { name: 'Add to canvas' })
    await catalog.getByRole('button', { name: /Organisation chart/ }).click()
    await catalog.getByRole('button', { name: 'Choose Organisation chart' }).click()
    const configuration = page.getByRole('dialog', { name: 'Configure Organisation chart' })
    await configuration.getByLabel('Label').fill('Executive structure')
    await configuration.getByRole('button', { name: 'Continue to canvas' }).click()
    await page.mouse.click(canvasBox!.x + canvasBox!.width / 2, canvasBox!.y + canvasBox!.height / 2)

    const toolbar = page.getByRole('toolbar', { name: 'Selected node actions' })
    await expect(toolbar).toContainText('Executive structure')
    await expect(toolbar.getByRole('button', { name: 'Add role', exact: true })).toBeVisible()
    await expect(page.locator('.sync-status')).toContainText('saved')

    await toolbar.getByRole('button', { name: 'Add role', exact: true }).click()
    const topLevel = page.getByRole('dialog', { name: 'Add a top-level role' })
    await topLevel.getByLabel('Role name').fill('Risk Lead')
    await topLevel.getByRole('button', { name: 'Add role', exact: true }).click()
    await expect(page.locator('.sync-status')).toContainText('saved')
    await expect(toolbar).toContainText('Risk Lead')
    await expect(toolbar.getByRole('button', { name: 'Add direct report' })).toBeVisible()

    await toolbar.getByRole('button', { name: 'Add direct report' }).click()
    const directReport = page.getByRole('dialog', { name: /Add a role reporting to Risk Lead/ })
    await directReport.getByLabel('Role name').fill('Risk Analyst')
    await directReport.getByRole('button', { name: 'Add role', exact: true }).click()
    await expect(page.locator('.sync-status')).toContainText('saved')
    await expect(toolbar).toContainText('Risk Analyst')
    await toolbar.getByRole('button', { name: 'Auto layout chart' }).click()
    await expect(page.locator('.sync-status')).toContainText('saved')

    await page.getByRole('button', { name: 'Open project explorer' }).click()
    const explorer = page.getByRole('complementary', { name: 'Project explorer' })
    const items = explorer.locator('button.workspace-navigation-section').filter({ hasText: 'Items' })
    await expect(items).toHaveAttribute('aria-expanded', 'false')
    await items.click()
    await expect(explorer.getByText('Chief Executive', { exact: true })).toBeVisible()
    await expect(explorer.getByText('Operations Lead', { exact: true })).toBeVisible()
    await expect(explorer.getByText('Risk Analyst', { exact: true })).toBeVisible()
  } finally {
    await page.evaluate(async ({ projectId, boardId, token, beforeIds }) => {
      const headers = { Authorization: `Bearer ${token}` }
      await fetch(`/api/v1/boards/${boardId}`, { method: 'DELETE', headers })
      const response = await fetch(`/api/v1/projects/${projectId}/model-objects`, { headers })
      const objects = await response.json() as Array<{ id: string }>
      const existing = new Set(beforeIds)
      await Promise.all(objects.filter((item) => !existing.has(item.id)).map((item) => fetch(
        `/api/v1/projects/${projectId}/model-objects/${item.id}`,
        { method: 'DELETE', headers },
      )))
    }, { projectId: projectId!, ...fixture })
    await context.close()
  }
})
