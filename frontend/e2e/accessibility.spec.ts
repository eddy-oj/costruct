import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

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

test('public home and sign-in have no serious automated WCAG violations', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
  await expectNoSeriousAccessibilityViolations(page)

  await page.goto('/login')
  await expect(page.getByRole('button', { name: 'Sign in', exact: true })).toBeVisible()
  await expectNoSeriousAccessibilityViolations(page)
})

test('project index and 2D workspace have no serious automated WCAG violations', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Open Projects' })).toBeVisible()
  await expectNoSeriousAccessibilityViolations(page)
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await expect(page.getByRole('heading', { name: 'Your projects' })).toBeVisible()
  await expectNoSeriousAccessibilityViolations(page)

  await page.locator('.projects-home__project-card:not(.is-loading)').first().click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  const navigator = page.getByRole('region', { name: 'Canvas object navigator' })
  await expect(navigator).toBeAttached()
  const previousObject = navigator.getByRole('button', { name: 'Previous canvas object' })
  await previousObject.focus()
  await expect(navigator).toBeVisible()
  await expect(navigator.getByRole('button')).toHaveCount(3)
  await previousObject.press('ArrowRight')
  await expect(page.getByRole('toolbar', { name: 'Selected node actions' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Switch to 3D' })).toBeVisible()
  await expectNoSeriousAccessibilityViolations(page)

})

test('canvas tour traps focus and has no serious automated WCAG violations', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()

  await page.getByRole('button', { name: 'Project actions' }).click()
  await page.getByRole('menuitem', { name: 'Take canvas tour' }).click()
  const tour = page.getByTestId('canvas-tour')
  await expect(tour.getByRole('dialog', { name: 'Move, select and edit' })).toBeVisible()
  await expect(tour.getByRole('button', { name: 'Next', exact: true })).toBeFocused()
  await expectNoSeriousAccessibilityViolations(page)
  await tour.getByRole('button', { name: 'Close canvas tour' }).click()
  await expect(tour).toBeHidden()
})
