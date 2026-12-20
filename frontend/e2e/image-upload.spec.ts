import { expect, test } from '@playwright/test'

test('keeps a selected PNG and enables image placement', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('demo-password')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().getByRole('button', { name: 'Open project' }).click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()

  await page.getByRole('button', { name: 'Add element' }).click()
  const catalog = page.getByRole('dialog', { name: 'Add to canvas' })
  await catalog.getByRole('button', { name: /Image Place an image/ }).click()
  await catalog.getByRole('button', { name: 'Choose Image' }).click()

  const configuration = page.getByRole('dialog', { name: 'Configure Image' })
  const imageInput = configuration.getByLabel('Image file')
  await imageInput.setInputFiles({
    name: 'diagram.png',
    mimeType: 'image/png',
    buffer: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64'),
  })

  await expect(imageInput).toHaveValue(/diagram\.png$/)
  await expect(configuration.getByRole('button', { name: 'Continue to canvas' })).toBeEnabled()
})
