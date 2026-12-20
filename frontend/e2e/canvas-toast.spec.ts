import { expect, test } from '@playwright/test'

async function openWorkspace(page: import('@playwright/test').Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('demo-password')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().getByRole('button', { name: 'Open project' }).click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
}

async function showEmptyCopyToast(page: import('@playwright/test').Page) {
  const canvas = page.locator('.canvas-surface canvas')
  await expect(canvas).toBeVisible()
  await canvas.click({ position: { x: 20, y: 20 } })
  await page.keyboard.press('Control+C')
  await expect(page.locator('.canvas-toast')).toContainText('Nothing copyable is selected')
}

test('canvas notifications are dismissible bottom-right toasts that automatically slide out', async ({ page }) => {
  await openWorkspace(page)
  await showEmptyCopyToast(page)

  const toast = page.locator('.canvas-toast')
  await page.waitForTimeout(300)
  const box = await toast.boundingBox()
  const viewport = page.viewportSize()
  expect(box).not.toBeNull()
  expect(viewport).not.toBeNull()
  expect(Math.abs(viewport!.width - box!.x - box!.width - 18)).toBeLessThanOrEqual(1)
  expect(Math.abs(viewport!.height - box!.y - box!.height - 18)).toBeLessThanOrEqual(1)
  await expect(toast).toHaveCSS('animation-name', 'canvas-toast-enter')

  await toast.getByRole('button', { name: 'Dismiss notification' }).click()
  expect(await toast.evaluate((element) => element.className)).toBe('canvas-toast is-closing')
  await expect(toast).toHaveCount(0)

  await showEmptyCopyToast(page)
  await expect(page.locator('.canvas-toast')).toHaveCount(0, { timeout: 5_000 })
})
