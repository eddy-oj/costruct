import { expect, test, type BrowserContext, type Page } from '@playwright/test'

async function loginAndOpen(context: BrowserContext, email: string, password: string): Promise<Page> {
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await expect(page.getByRole('heading', { name: 'Your projects' })).toBeVisible()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().getByRole('button', { name: 'Open project' }).click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
  if (await switchTo2D.isVisible()) await switchTo2D.click()
  return page
}

async function setCursorPreference(page: Page, projectEnabled: boolean | null, userEnabled: boolean) {
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const status = await page.evaluate(async ({ projectId, projectEnabled, userEnabled }) => {
    const refreshed = await fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'include' })
    if (!refreshed.ok) return refreshed.status
    const token = String((await refreshed.json()).access_token || '')
    const body: Record<string, unknown> = { user_collaboration: { share_cursor: userEnabled } }
    if (projectEnabled !== null) body.project_collaboration = { live_cursors_enabled: projectEnabled }
    return (await fetch(`/api/v1/projects/${projectId}/preferences`, {
      method: 'PUT',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })).status
  }, { projectId: projectId!, projectEnabled, userEnabled })
  expect(status).toBe(200)
}

test('two distinct users receive edits, presence, and opt-in pointers live', async ({ browser }) => {
  const ownerContext = await browser.newContext()
  const collaboratorContext = await browser.newContext()
  const [owner, collaborator] = await Promise.all([
    loginAndOpen(ownerContext, 'demo@example.com', 'demo-password'),
    loginAndOpen(collaboratorContext, 'collaborator@example.com', 'collaborator-password'),
  ])
  const ownerInput = owner.getByLabel('Activity 1', { exact: true })
  const original = await ownerInput.inputValue()
  try {
    await setCursorPreference(owner, true, true)
    await setCursorPreference(collaborator, null, true)
    await Promise.all([owner.reload(), collaborator.reload()])
    await Promise.all([
      expect(owner.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible(),
      expect(collaborator.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible(),
    ])

    await expect(owner.getByLabel('Realtime Collaborator, active')).toBeVisible({ timeout: 10_000 })
    await expect(collaborator.locator('.project-presence__person')).toHaveCount(2, { timeout: 10_000 })

    const stage = collaborator.locator('.canvas-stage')
    const bounds = await stage.boundingBox()
    expect(bounds).not.toBeNull()
    await collaborator.mouse.move(bounds!.x + bounds!.width * .55, bounds!.y + bounds!.height * .45)
    await expect(owner.locator('.live-project-cursor')).toContainText('Realtime Collaborator', { timeout: 10_000 })

    const value = `Distinct user edit ${Date.now()}`
    await ownerInput.fill(value)
    await ownerInput.blur()
    await expect(collaborator.getByLabel('Activity 1', { exact: true })).toHaveValue(value, { timeout: 10_000 })
  } finally {
    await ownerInput.fill(original)
    await ownerInput.blur()
    await setCursorPreference(owner, false, false).catch(() => undefined)
    await ownerContext.close()
    await collaboratorContext.close()
  }
})
