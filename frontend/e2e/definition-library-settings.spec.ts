import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'
import { mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'

const evidenceDir = resolve('../../costruct-erp/evidence/increments/data-admin-workbench/catalogue-definition-sync')

async function expectNoSeriousAccessibilityViolations(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze()
  const violations = results.violations
    .filter((violation) => violation.impact === 'serious' || violation.impact === 'critical')
    .map((violation) => ({
      id: violation.id,
      impact: violation.impact,
      help: violation.help,
      targets: violation.nodes.map((node) => node.target),
    }))
  expect(violations, JSON.stringify(violations, null, 2)).toEqual([])
}

test('The definition library is a project-specific extension with explicit sync and safe disconnect controls', async ({ page }) => {
  test.setTimeout(90_000)
  await mkdir(evidenceDir, { recursive: true })
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/login')
  const authResponse = page.waitForResponse((response) => response.url().endsWith('/auth/login') && response.request().method() === 'POST')
  await page.getByLabel('Email', { exact: true }).fill('demo@example.com')
  await page.getByLabel('Password', { exact: true }).fill('demo-password')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  const { access_token: token } = await (await authResponse).json() as { access_token: string }
  const headers = { Authorization: `Bearer ${token}` }

  const projectResponse = await page.request.post('/api/v1/projects', {
    headers,
    data: { name: `Definition library acceptance ${Date.now()}`, description: '' },
  })
  expect(projectResponse.ok(), await projectResponse.text()).toBeTruthy()
  const project = await projectResponse.json() as { id: string }
  const boardResponse = await page.request.post('/api/v1/boards', {
    headers,
    data: { project_id: project.id, name: 'Definition library acceptance' },
  })
  expect(boardResponse.ok(), await boardResponse.text()).toBeTruthy()
  const board = await boardResponse.json() as { id: string }
  await page.goto(`/projects/${project.id}/boards/${board.id}`)
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()

  await page.getByRole('button', { name: 'Project actions' }).click()
  const actions = page.getByRole('menu', { name: 'Project actions menu' })
  await expect(actions.getByRole('menuitem', { name: 'Settings' })).toBeVisible()
  await page.screenshot({ path: resolve(evidenceDir, '01-editor-menu-settings-google-chrome.png') })
  await actions.getByRole('menuitem', { name: 'Settings' }).click()

  const settings = page.getByRole('dialog', { name: 'Settings' })
  await expect(settings).toBeVisible()
  const closeSettings = settings.getByRole('button', { name: 'Close settings' })
  await expect(closeSettings).toBeFocused()
  await page.keyboard.press('Shift+Tab')
  expect(await page.evaluate(() => Boolean(document.querySelector('[role="dialog"][aria-label="Settings"], [role="dialog"][aria-labelledby="project-settings-title"]')?.contains(document.activeElement)))).toBeTruthy()
  await page.keyboard.press('Tab')
  await expect(closeSettings).toBeFocused()
  await expect(settings.getByRole('button', { name: 'Appearance' })).toHaveAttribute('aria-current', 'page')
  await settings.getByRole('button', { name: 'Extensions' }).click()
  await expect(settings.getByText('Off', { exact: true })).toBeVisible()
  await expect(settings.getByText(/No definition-library items are shown/)).toBeVisible()
  await expect(settings.getByRole('button', { name: 'Set up a definition library' })).toBeVisible()
  await expectNoSeriousAccessibilityViolations(page)
  await page.screenshot({ path: resolve(evidenceDir, '02-extensions-off-google-chrome.png') })

  await settings.getByRole('button', { name: 'Set up a definition library' }).click()
  await expect(settings.getByRole('button', { name: 'Connect and synchronise source' })).toBeVisible()
  await expect(settings.getByRole('textbox', { name: /Definition feed URL/ })).toBeFocused()
  await page.screenshot({ path: resolve(evidenceDir, '03-library-setup-google-chrome.png') })
  await settings.getByRole('textbox', { name: /Definition feed URL/ }).fill('http://127.0.0.1:9/api/v1/integrations/costruct/definition-library')
  await settings.getByLabel('Trusted key ID').fill('acceptance-key')
  await settings.getByRole('textbox', { name: /Signing public key/ }).fill('AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA')
  await settings.getByRole('button', { name: 'Connect and synchronise source' }).click()

  await expect(settings.getByText('Needs verification')).toBeVisible()
  await expect(settings.getByText('Available after the first verified definition-library snapshot')).toBeVisible()
  const syncButton = settings.getByRole('button', { name: 'Synchronise Definition library' })
  await expect(syncButton).toBeVisible()
  const settingsSyncResponse = page.waitForResponse((response) => response.url().endsWith('/sync') && response.request().method() === 'POST')
  await syncButton.click()
  expect((await settingsSyncResponse).status()).toBeGreaterThanOrEqual(400)
  await expect(syncButton).toBeEnabled()
  await expect(settings.getByText('Definition library could not be verified')).toBeVisible()
  await expect(settings.getByText('The definition source could not be reached.')).toBeVisible()
  await expect(settings.getByText(/then synchronise it again/)).toBeVisible()
  await expect(settings.getByText('Last attempt')).toBeVisible()
  await page.screenshot({ path: resolve(evidenceDir, '04-connected-needs-verification-google-chrome.png') })

  await closeSettings.click()
  await expect(page.getByRole('button', { name: 'Project actions' })).toBeFocused()
  await page.getByRole('button', { name: 'Open project explorer' }).click()
  const explorer = page.getByRole('complementary', { name: 'Project explorer' })
  const sourceSyncTrigger = explorer.getByRole('button', { name: /Synchronise connected sources/ })
  await expect(sourceSyncTrigger).toBeVisible()
  await sourceSyncTrigger.click()
  const sourceSyncPanel = explorer.getByRole('dialog', { name: 'Connected sources' })
  await expect(sourceSyncPanel).toBeVisible()
  const explorerSyncResponse = page.waitForResponse((response) => response.url().endsWith('/sync') && response.request().method() === 'POST')
  await sourceSyncPanel.getByRole('button', { name: 'Synchronise Definition library' }).click()
  expect((await explorerSyncResponse).status()).toBeGreaterThanOrEqual(400)
  await page.screenshot({ path: resolve(evidenceDir, '05-model-explorer-library-sync-google-chrome.png') })

  await page.getByRole('button', { name: 'Project actions' }).click()
  await page.getByRole('menu', { name: 'Project actions menu' }).getByRole('menuitem', { name: 'Settings' }).click()
  await settings.getByRole('button', { name: 'Extensions' }).click()
  const disconnectButton = settings.getByRole('button', { name: 'Disconnect Definition library' })
  await disconnectButton.click()
  let confirmation = settings.getByRole('group', { name: 'Disconnect Definition library?' })
  await expect(confirmation).toContainText('Existing canvas nodes and their last verified snapshots will remain')
  await expect(confirmation.getByRole('button', { name: 'Keep connected' })).toBeFocused()
  await page.screenshot({ path: resolve(evidenceDir, '11-inline-disconnect-confirmation-google-chrome.png') })
  await page.keyboard.press('Escape')
  await expect(confirmation).toHaveCount(0)
  await expect(disconnectButton).toBeFocused()
  await disconnectButton.click()
  confirmation = settings.getByRole('group', { name: 'Disconnect Definition library?' })
  await expect(confirmation.getByRole('button', { name: 'Keep connected' })).toBeFocused()
  await confirmation.getByRole('button', { name: 'Disconnect Definition library' }).click()
  await expect(settings.getByRole('button', { name: 'Reconnect Definition library' })).toBeFocused()

  await page.setViewportSize({ width: 390, height: 844 })
  await expect(settings).toBeVisible()
  expect(await settings.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBeTruthy()
  await page.screenshot({ path: resolve(evidenceDir, '06-extensions-phone-google-chrome.png'), fullPage: true })

  await page.setViewportSize({ width: 640, height: 450 })
  const reconnectButton = settings.getByRole('button', { name: 'Reconnect Definition library' })
  await expect(reconnectButton).toBeVisible()
  expect(await settings.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBeTruthy()
  await expectNoSeriousAccessibilityViolations(page)
  await page.screenshot({ path: resolve(evidenceDir, '07-extensions-200-percent-equivalent-google-chrome.png') })
  await reconnectButton.scrollIntoViewIfNeeded()
  await expect(reconnectButton).toBeInViewport()
  await page.screenshot({ path: resolve(evidenceDir, '08-extensions-200-percent-action-google-chrome.png') })

  await page.setViewportSize({ width: 1280, height: 900 })
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Emulation.setPageScaleFactor', { pageScaleFactor: 2 })
  expect(await page.evaluate(() => window.visualViewport?.scale)).toBe(2)
  await settings.locator('main').evaluate((element) => { element.scrollTop = 0 })
  await page.screenshot({ path: resolve(evidenceDir, '09-extensions-page-scale-200-percent-google-chrome.png') })
  await reconnectButton.scrollIntoViewIfNeeded()
  await expect(reconnectButton).toBeInViewport()
  await page.screenshot({ path: resolve(evidenceDir, '10-extensions-page-scale-200-percent-action-google-chrome.png') })
  await cdp.send('Emulation.setPageScaleFactor', { pageScaleFactor: 1 })

  await closeSettings.click()
  await expect(page.getByRole('button', { name: 'Project actions' })).toBeFocused()
  await expect(explorer.getByRole('button', { name: /Synchronise connected sources/ })).toHaveCount(0)
})
