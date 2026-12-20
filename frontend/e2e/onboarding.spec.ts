import { expect, test } from '@playwright/test'

test('mobile canvas tour stays in view and touch places a drawing object', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Your projects' })).toBeVisible()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()

  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async ({ id }) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const response = await fetch('/api/v1/boards', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ project_id: id, name: 'Onboarding touch fixture' }),
    })
    if (!response.ok) throw new Error(`Could not create onboarding fixture: ${response.status}`)
    return { boardId: (await response.json()).id as string, token }
  }, { id: projectId! })

  try {
    await page.goto(`/projects/${projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    await page.getByRole('button', { name: 'Project actions' }).click()
    await page.getByRole('menuitem', { name: 'Take canvas tour' }).click()

    const tour = page.getByTestId('canvas-tour')
    await expect(tour).toHaveAttribute('data-step', 'canvas')
    await expect(tour).toContainText('Drag blank space with one finger to pan and pinch to zoom')
    const firstCard = await tour.locator('.canvas-tour__card').boundingBox()
    expect(firstCard).not.toBeNull()
    expect(firstCard!.x).toBeGreaterThanOrEqual(0)
    expect(firstCard!.y).toBeGreaterThanOrEqual(0)
    expect(firstCard!.x + firstCard!.width).toBeLessThanOrEqual(390)
    expect(firstCard!.y + firstCard!.height).toBeLessThanOrEqual(844)

    await tour.getByRole('button', { name: 'Next', exact: true }).click()
    await expect(tour).toHaveAttribute('data-step', 'tools')
    await expect(tour).toContainText('Tap a shape or text tool, then tap the canvas to place it')
    const toolSpotlight = await tour.getByTestId('canvas-tour-spotlight').boundingBox()
    expect(toolSpotlight).not.toBeNull()
    expect(toolSpotlight!.y + toolSpotlight!.height).toBeLessThanOrEqual(844)
    await tour.getByRole('button', { name: 'Close canvas tour' }).click()

    await page.getByRole('button', { name: 'Rectangle' }).click()
    const canvas = page.locator('.canvas-surface canvas')
    const canvasBox = await canvas.boundingBox()
    expect(canvasBox).not.toBeNull()
    await page.touchscreen.tap(canvasBox!.x + canvasBox!.width / 2, canvasBox!.y + canvasBox!.height / 2)
    const selection = page.getByRole('toolbar', { name: 'Selected node actions' })
    await expect(selection).toBeVisible()
    await expect(selection).toContainText('New activity')
    await selection.getByRole('button', { name: 'Delete' }).click()
    await expect(page.locator('.sync-status')).toContainText('saved')
  } finally {
    await page.evaluate(async ({ boardId, token }) => {
      await fetch(`/api/v1/boards/${boardId}`, { method: 'DELETE', headers: { Authorization: `Bearer ${token}` } })
    }, fixture)
    await context.close()
  }
})
