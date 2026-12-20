import { expect, test, type Page } from '@playwright/test'

async function signIn(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
}

test('editorial project index uses real work and keeps supporting views reachable', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await signIn(page)

  const projectsStation = page.getByRole('button', { name: 'Open Projects' })
  await expect(projectsStation).toBeVisible()
  await expect(page.locator('.projects-home')).toHaveAttribute('data-station', 'overview')
  await expect(page.getByRole('heading', { name: 'Your projects.' })).toBeVisible()
  await expect(page.locator('.projects-home__project-card:not(.is-loading)').first()).toContainText('Website launch')
  await expect(page.getByRole('progressbar', { name: 'Confirm scope progress' })).toHaveAttribute('aria-valuenow', '100')
  await expect(page.getByRole('progressbar', { name: 'Build experience progress' })).toHaveAttribute('aria-valuenow', '55')

  await projectsStation.click()
  await expect(page).not.toHaveURL(/#projects$/)
  await expect(page.getByRole('heading', { name: 'Recent work' })).toBeFocused()

  const milestones = page.getByRole('button', { name: 'Open Milestones' })
  await milestones.click()
  await expect(page).toHaveURL(/#milestones$/)
  await expect(page.getByRole('dialog', { name: 'Milestones' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Milestone calendar' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Milestones' })).toHaveCount(0)
  await expect(milestones).toBeFocused()
  await expect(page).not.toHaveURL(/#milestones$/)

  const approvals = page.getByRole('button', { name: 'Open My approvals' })
  await approvals.click()
  await expect(page).toHaveURL(/#approvals$/)
  await expect(page.getByRole('dialog', { name: 'My approvals' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'My approvals' })).toBeVisible()
  await page.keyboard.press('Escape')

  await page.getByRole('button', { name: 'Open menu' }).click()
  await expect(page.getByRole('menuitem', { name: 'Refresh projects' })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: 'Subscriptions & billing' })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: 'Organisation settings' })).toBeVisible()
})

test('mobile project index is contained and keeps full-size controls', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await signIn(page)

  await expect(page.getByRole('heading', { name: 'Your projects.' })).toBeVisible()
  const projectCard = page.locator('.projects-home__project-card:not(.is-loading)').first()
  await expect(projectCard).toBeVisible()
  const bounds = await projectCard.boundingBox()
  expect(bounds).not.toBeNull()
  expect(bounds!.x).toBeGreaterThanOrEqual(0)
  expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(390)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)

  for (const control of [
    page.getByRole('button', { name: 'Open Projects' }),
    page.getByRole('button', { name: 'Open Milestones' }),
    page.getByRole('button', { name: 'Open My approvals' }),
    page.getByRole('button', { name: 'New project' }),
    page.getByRole('button', { name: 'Open menu' }),
  ]) {
    const controlBounds = await control.boundingBox()
    expect(controlBounds).not.toBeNull()
    expect(controlBounds!.height).toBeGreaterThanOrEqual(44)
  }

  await page.getByRole('button', { name: 'Open menu' }).click()
  await expect(page.getByRole('menuitem', { name: 'Help & support' })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: 'Organisation settings' })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: 'Sign out' })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: 'Platform administration' })).toHaveCount(0)
})
