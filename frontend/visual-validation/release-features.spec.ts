import { mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'
import { expect, test, type BrowserContext, type Page } from '@playwright/test'

const app = 'costruct'
const evidenceRoot = resolve('..', 'artifacts', 'release-44846c9-feature-validation')

async function evidence(page: Page, name: string) {
  await mkdir(evidenceRoot, { recursive: true })
  await page.screenshot({ path: resolve(evidenceRoot, `${app}-${name}.png`), animations: 'disabled' })
}

async function loginAndOpen(context: BrowserContext) {
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  const openProjects = page.getByRole('button', { name: 'Open Projects' })
  if (await openProjects.isVisible().catch(() => false)) await openProjects.click()
  await expect(page.getByRole('heading', { name: /Your projects/ })).toBeVisible()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().getByRole('button', { name: 'Open project' }).click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  return page
}

test('Explorer starts collapsed and its named section toggles the folder', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } })
  const page = await loginAndOpen(context)
  await page.getByRole('button', { name: 'Open project explorer' }).click()
  const explorer = page.getByRole('complementary', { name: 'Project explorer' })
  const boards = explorer.getByRole('button', { name: /Boards/ })
  for (const name of [/Boards/, /Items/, /Databases/, /Project users/]) {
    await expect(explorer.getByRole('button', { name })).toHaveAttribute('aria-expanded', 'false')
  }
  await evidence(page, '01-explorer-collapsed')
  await boards.click()
  await expect(boards).toHaveAttribute('aria-expanded', 'true')
  await expect(explorer.locator('.workspace-navigation-board-row').first()).toBeVisible()
  await evidence(page, '02-explorer-boards-expanded')
  await boards.click()
  await expect(boards).toHaveAttribute('aria-expanded', 'false')
  await context.close()
})

test('mobile header has no live-status dots and keeps Undo and Redo in the primary bar', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const boardId = await page.evaluate(async ({ projectId }) => {
    const refresh = await fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'include' })
    if (!refresh.ok) throw new Error(`Could not refresh visual-check session: ${refresh.status}`)
    const { access_token: token } = await refresh.json() as { access_token: string }
    const response = await fetch('/api/v1/boards', {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_id: projectId, name: 'Mobile history visual check' }),
    })
    if (!response.ok) throw new Error(`Could not create visual-check board: ${response.status}`)
    return (await response.json()).id as string
  }, { projectId: projectId! })
  await page.goto(`/projects/${projectId}/boards/${boardId}`)
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  await expect(page.locator('.project-presence')).toBeHidden()
  await expect(page.locator('.sync-status')).toBeHidden()
  const history = page.locator('.workspace-history')
  const undo = history.getByRole('button', { name: 'Undo' })
  const redo = history.getByRole('button', { name: 'Redo' })
  await expect(history).toBeVisible()
  await expect(undo).toBeVisible()
  await expect(redo).toBeVisible()

  const canvas = page.locator('.canvas-surface canvas')
  const box = await canvas.boundingBox()
  expect(box).not.toBeNull()
  await page.getByRole('button', { name: 'Rectangle' }).click()
  await page.touchscreen.tap(box!.x + box!.width / 2, box!.y + box!.height / 2)
  await expect(undo).toBeEnabled()

  const visibleHeaderControls = await page.locator('.workspace-header button:visible').evaluateAll((items) => items.map((item) => {
    const rect = item.getBoundingClientRect()
    return { label: item.getAttribute('aria-label') || item.textContent?.trim() || '', left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom }
  }))
  for (const item of visibleHeaderControls) {
    expect(item.left, `${item.label} begins outside the viewport`).toBeGreaterThanOrEqual(0)
    expect(item.right, `${item.label} ends outside the viewport`).toBeLessThanOrEqual(390.1)
  }
  await evidence(page, '03-mobile-history-no-green-dots')

  await undo.click()
  await expect(redo).toBeEnabled()
  await context.close()
})

test('mobile creation modal opens without focusing its text field', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
  const page = await loginAndOpen(context)
  await page.getByRole('button', { name: 'Add element' }).click()
  await page.getByTestId('create-item-card').click()
  const dialog = page.getByRole('dialog', { name: 'Create item' })
  const name = dialog.getByLabel('Item name')
  await expect(dialog).toBeVisible()
  await expect(name).not.toBeFocused()
  expect(await page.evaluate(() => document.activeElement?.tagName)).not.toBe('INPUT')
  await evidence(page, '04-mobile-create-modal-no-autofocus')
  await context.close()
})

test('mobile AI uses a full-screen bottom sheet, a visible close control, and consumes browser Back', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
  const page = await loginAndOpen(context)
  const workspaceUrl = page.url()
  await page.getByRole('button', { name: 'Open AI assistant' }).click()
  const panel = page.getByRole('complementary', { name: 'AI assistant' })
  await expect(panel).toBeVisible()
  await expect(panel).toHaveCSS('animation-name', 'ai-chat-sheet-in')
  await expect.poll(async () => Math.abs((await panel.boundingBox())?.y || 0)).toBeLessThan(1.1)
  const panelBox = await panel.boundingBox()
  expect(panelBox).not.toBeNull()
  expect(Math.abs(panelBox!.x)).toBeLessThan(1.1)
  expect(Math.abs(panelBox!.y)).toBeLessThan(1.1)
  expect(Math.abs(panelBox!.width - 390)).toBeLessThan(1.1)
  expect(Math.abs(panelBox!.height - 844)).toBeLessThan(1.1)
  await expect(panel.getByRole('button', { name: 'Close AI assistant' })).toBeVisible()
  if (app === 'costruct') {
    await expect(panel.getByRole('alert', { name: 'AI plan upgrade required' })).toBeVisible()
    await expect(panel.getByText('Ready when you are.')).toHaveCount(0)
  }
  await evidence(page, '05-mobile-ai-sheet')

  await panel.getByRole('button', { name: 'Close AI assistant' }).click()
  await expect(panel).toBeHidden()
  expect(page.url()).toBe(workspaceUrl)

  await page.getByRole('button', { name: 'Open AI assistant' }).click()
  await expect(panel).toBeVisible()
  await page.evaluate(() => window.history.back())
  await expect(panel).toBeHidden()
  expect(page.url()).toBe(workspaceUrl)
  await evidence(page, '05b-mobile-ai-closed-by-browser-back')
  await context.close()
})
