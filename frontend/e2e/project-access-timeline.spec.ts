import { expect, test, type Page } from '@playwright/test'

async function signIn(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Your projects.' })).toBeVisible()
}

async function openDeliveryBoard(page: Page) {
  const card = page.locator('.projects-home__project-card:not(.is-loading)').first()
  await card.getByRole('button', { name: 'Open project' }).click()
  await expect(page).toHaveURL(/\/projects\/[^/]+\/boards\/[^/]+/)
  await page.getByRole('button', { name: /Current page: .*Choose a board/ }).click()
  await page.getByRole('menuitem', { name: /Delivery board/ }).click()
  await expect(page.locator('.timeline-object-header')).toBeVisible()
}

test('right-clicking a chart lane name offers edit and remove actions', async ({ page }) => {
  await signIn(page)
  await openDeliveryBoard(page)
  await page.getByRole('button', { name: 'Fit' }).click()
  const header = page.locator('.timeline-object-header').first()
  await expect(header).toBeVisible()
  const headerBox = await header.boundingBox()
  const headerWidth = await header.evaluate((element) => (element as HTMLElement).offsetWidth)
  expect(headerBox).not.toBeNull()
  const scale = headerBox!.width / headerWidth
  await page.mouse.click(headerBox!.x + 35 * scale, headerBox!.y + 103 * scale, { button: 'right' })
  const menu = page.locator('.canvas-context-menu')
  await expect(menu.getByRole('menuitem', { name: 'Edit lane label' })).toBeVisible()
  await expect(menu.getByRole('menuitem', { name: 'Remove lane' })).toBeVisible()
  await menu.getByRole('menuitem', { name: 'Remove lane' }).click()
  const confirmation = page.getByRole('dialog', { name: /Remove lane/ })
  await expect(confirmation).toContainText('underlying project')
  await confirmation.getByRole('button', { name: 'Keep lane' }).click()
  await expect(confirmation).toHaveCount(0)
  await page.getByRole('button', { name: 'Edit Lanes' }).click()
  const editor = page.getByRole('dialog', { name: 'Edit Lanes' })
  await expect(editor.getByRole('button', { name: /Edit lane label for/ }).first()).toBeVisible()
  await expect(editor.getByRole('button', { name: /Remove lane/ }).first()).toBeVisible()
  await expect(editor.getByLabel('New lane label')).toBeVisible()
  await editor.getByRole('button', { name: 'Done' }).click()
})

test('project cards separate content access from an inspectable member roster', async ({ page }) => {
  await signIn(page)
  const card = page.locator('.projects-home__project-card:not(.is-loading)').first()
  await expect(card.getByRole('button', { name: 'Open project' })).toBeVisible()
  await expect(card.getByRole('button', { name: /Members · \d+/ })).toBeVisible()
  await card.getByRole('button', { name: /Members · \d+/ }).click()
  const drawer = page.getByRole('dialog', { name: /Website launch/ })
  await expect(drawer).toBeVisible()
  await expect(drawer.getByLabel('Your access')).toContainText('Organisation role')
  await expect(drawer.getByLabel('Your access')).toContainText('Project role')
  await expect(drawer.getByText('Cannot be changed')).toBeVisible()
})

test('personal timeline scale and long date window persist without expanding the container', async ({ page }) => {
  await signIn(page)
  await openDeliveryBoard(page)
  const header = page.locator('.timeline-object-header')
  const grid = header.getByRole('combobox', { name: 'Timeline grid frequency' })
  const originalWidth = await header.evaluate((element) => (element as HTMLElement).offsetWidth)

  await Promise.all([
    page.waitForResponse((response) => response.url().includes('/preferences') && response.request().method() === 'PUT'),
    grid.selectOption('auto'),
  ])
  await page.reload()
  await expect(grid).toHaveValue('auto')

  await header.getByRole('button', { name: 'Timeline date range' }).click()
  const modal = page.getByRole('dialog', { name: 'Timeline date range' })
  await expect(modal.getByRole('radio', { name: /Only me/ })).toBeChecked()
  await modal.getByLabel('Start date').fill('2026-08-18')
  await modal.getByLabel('Finish date').fill('2029-07-14')
  await Promise.all([
    page.waitForResponse((response) => response.url().includes('/visible-range') && response.request().method() === 'PUT'),
    modal.getByRole('button', { name: 'Apply for me' }).click(),
  ])

  await expect(header.getByText('Grid · monthly')).toBeVisible()
  expect(await header.evaluate((element) => (element as HTMLElement).offsetWidth)).toBe(originalWidth)
  const scroll = page.locator('.timeline-chart-scroll')
  await expect(scroll).toBeVisible()
  expect(await scroll.evaluate((element) => element.scrollWidth > element.clientWidth)).toBe(true)

  await header.getByRole('button', { name: 'Timeline date range' }).click()
  await Promise.all([
    page.waitForResponse((response) => response.url().includes('/preferences') && response.request().method() === 'PUT'),
    page.getByRole('button', { name: 'Reset to shared range' }).click(),
  ])
})
