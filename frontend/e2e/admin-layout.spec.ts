import { expect, test } from '@playwright/test'
const routes = ['admin-overview', 'admin-access', 'admin-access/users', 'admin-data', 'admin-ai/providers', 'admin-ai/models', 'admin-ai/policy', 'admin-ai/specialists', 'admin-ai/usage', 'admin-operations', 'admin-operations/analytics', 'admin-operations/events', 'admin-service', 'admin-service/privacy', 'admin-service/billing']
for (const width of [320, 390, 768, 960, 1440]) {
  test(`admin sections stay within ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1000 })
    for (const route of routes) {
      await page.goto(`/e2e/fixtures/admin/index.html#${route}`)
      await expect(page.locator('main h1')).toBeVisible()
      await expect(page.getByRole('status').filter({ hasText: /^Loading/ })).toHaveCount(0)
      const layout = await page.locator('.admin-workspace__scroll').evaluate(element => ({ client: element.clientWidth, scroll: element.scrollWidth }))
      expect(layout.scroll, route).toBeLessThanOrEqual(layout.client + 1)
      const checks = await page.locator('input[type="checkbox"]').evaluateAll(elements => elements.filter(element => element.getClientRects().length).map(element => ({ width: element.getBoundingClientRect().width, height: element.getBoundingClientRect().height, labelHeight: element.closest('label')!.getBoundingClientRect().height })))
      for (const check of checks) { expect(check.width).toBe(18); expect(check.height).toBe(18); expect(check.labelHeight).toBeGreaterThanOrEqual(44) }
      for (const theme of ['light', 'dark']) {
        await page.getByRole('combobox', { name: 'Admin theme' }).selectOption(theme)
        await expect(page.locator('.admin-workspace')).toHaveAttribute('data-admin-theme', theme)
      }
    }
  })
}
test('phone navigation closes after selection and restores focus after Escape', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/e2e/fixtures/admin/index.html')
  const opener = page.getByRole('button', { name: '☰ Sections' })
  await opener.click()
  await expect(page.getByRole('dialog', { name: 'Administration navigation' })).toBeVisible()
  await page.getByRole('button', { name: 'Close sections' }).press('Escape')
  await expect(opener).toBeFocused()
  await opener.click()
  await page.getByRole('link', { name: 'Data', exact: true }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('main h1')).toHaveText('Data objects')
  await page.reload()
  await expect(page.locator('main h1')).toHaveText('Data objects')
  await page.goBack()
  await expect(page.locator('main h1')).toHaveText('Overview')
})
