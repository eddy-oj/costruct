import { expect, test, type Page } from '@playwright/test'

async function signIn(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page).toHaveURL(/\/projects/)
}

test('a signed-in owner can open billing on the fully migrated database', async ({ page }) => {
  await signIn(page)

  const subscriptionControl = page.getByRole('button', { name: /Subscriptions and billing, current organisation/ })
  await expect(subscriptionControl).toBeVisible()
  await subscriptionControl.click()
  const subscriptions = page.getByRole('dialog', { name: 'Subscriptions' })
  await expect(subscriptions).toContainText('Demo workspace')
  await expect(subscriptions).toContainText(/Evaluation|Active|Trialing|Past Due|Managed plan/)
  await subscriptions.getByRole('button', { name: 'Done' }).click()

  await page.goto('/pricing?intent=ai-credits#credits')
  const creditHeading = page.getByRole('heading', { name: 'Buy only the AI credit you need.' })
  await expect(creditHeading).toBeVisible()
  await expect.poll(async () => creditHeading.evaluate((element) => Math.round(element.getBoundingClientRect().top))).toBeGreaterThan(70)
  await expect.poll(async () => creditHeading.evaluate((element) => Math.round(element.getBoundingClientRect().top))).toBeLessThan(240)

  await page.goto('/pricing?intent=ai-upgrade')
  const individual = page.locator('article').filter({ has: page.getByRole('heading', { name: 'Individual', exact: true }) })
  await expect(individual).toContainText('$6')
  await expect(individual).toContainText('per editor / month')
  await page.getByRole('button', { name: 'Self-hosted', exact: true }).click()
  const selfHostedTeam = page.locator('article').filter({ has: page.getByRole('heading', { name: 'Team', exact: true }) })
  await expect(selfHostedTeam).toContainText('$5')
  await expect(selfHostedTeam).toContainText('from 4 editors')
  await expect(selfHostedTeam).toContainText('Online checkout for self-hosted licences is not open yet.')
  await page.getByRole('button', { name: 'Costruct-hosted', exact: true }).click()

  await expect(page.getByRole('button', { name: 'Dashboard', exact: true })).toBeVisible()
  const credits = page.getByRole('region', { name: 'Buy only the AI credit you need.' })
  await expect(credits.getByRole('button', { name: /Create account/i })).toHaveCount(0)

  const starterPack = credits.locator('article').filter({ has: page.getByRole('heading', { name: 'Starter Pack' }) })
  await starterPack.getByRole('button', { name: /Choose a paid plan first|Buy \$5 credit|Stripe price unavailable/ }).click()
  const checkout = page.getByRole('dialog', { name: /Demo workspace/ })
  await expect(checkout.getByRole('region', { name: 'Current billing account' })).toContainText(/Evaluation|Individual|Team/)
  await expect(checkout.getByText('Billing could not be loaded')).toHaveCount(0)
  await expect(checkout.getByRole('region', { name: /Add AI credit/ })).toContainText('Starter Pack')
  const checkoutAction = checkout.getByRole('button', { name: /Continue to secure payment/ })
  await expect(checkoutAction).toBeVisible()
  await expect.poll(() => checkoutAction.evaluate((element) => getComputedStyle(element).color)).toBe('rgb(3, 22, 26)')
})
