import { expect, test, type APIRequestContext, type Locator, type Page } from '@playwright/test'
import { mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'

const evidenceDir = resolve('..', 'artifacts', 'pmo-combined-timeline')

type ApiHeaders = { Authorization: string }

async function createFixture(request: APIRequestContext) {
  const login = await request.post('/api/v1/auth/login', {
    data: { email: 'demo@example.com', password: 'demo-password' },
  })
  expect(login.ok(), await login.text()).toBeTruthy()
  const { access_token: token } = await login.json() as { access_token: string }
  const headers: ApiHeaders = { Authorization: `Bearer ${token}` }
  const post = async <T,>(path: string, data: unknown): Promise<T> => {
    const response = await request.post(`/api/v1${path}`, { headers, data })
    expect(response.ok(), await response.text()).toBeTruthy()
    return response.json() as Promise<T>
  }
  const project = await post<{ id: string }>('/projects', { name: `PMO browser evidence ${Date.now()}` })
  const board = await post<{ id: string }>('/boards', { project_id: project.id, name: 'Programme office' })
  const definitions = [
    {
      name: 'Product & design', x: 0,
      tasks: ['Discovery & service design', 'Define product requirements', 'Validate proposition', 'Prototype experience', 'Accessibility sign-off', 'Design handoff milestone'],
    },
    {
      name: 'Technology delivery', x: 1_240,
      tasks: ['Architecture & platform foundations', 'Define integration contracts', 'Security readiness', 'Build and integrate', 'Release candidate', 'Technical go-live milestone'],
    },
    {
      name: 'Change & rollout', x: 2_480,
      tasks: ['Stakeholder readiness & training', 'Readiness assessment', 'Training design', 'Pilot and adoption', 'Rollout communications', 'Business readiness milestone'],
    },
  ]
  const placements: Array<{ timeline: { id: string }, node: { id: string }, tasks: Array<{ id: string }> }> = []
  for (const definition of definitions) {
    const placement = await post<{ timeline: { id: string }, node: { id: string }, tasks: Array<{ id: string }> }>(
      `/boards/${board.id}/timeline-placements`,
      {
        name: definition.name, x: definition.x, y: 0, width: 1_120, height: 680,
        range_start: '2026-10-01', range_end: '2026-11-15', include_demo_items: true,
      },
    )
    for (const [index, task] of placement.tasks.entries()) {
      const response = await request.patch(`/api/v1/tasks/${task.id}`, {
        headers, data: { title: definition.tasks[index] },
      })
      expect(response.ok(), await response.text()).toBeTruthy()
    }
    placements.push(placement)
  }
  return { token, headers, projectId: project.id, boardId: board.id, placements }
}

async function openExplorerTimelines(page: Page) {
  await page.getByRole('button', { name: 'Open project explorer' }).click()
  const explorer = page.locator('#workspace-navigation-drawer')
  const items = explorer.getByRole('button', { name: /^Items / })
  if (await items.getAttribute('aria-expanded') !== 'true') await items.click()
  const timelines = explorer.getByRole('button', { name: /^Timelines, / })
  if (await timelines.getAttribute('aria-expanded') !== 'true') await timelines.click()
  return explorer
}

async function chooseThreeSources(dialog: Locator) {
  for (const name of ['Product & design', 'Technology delivery', 'Change & rollout']) {
    const checkbox = dialog.getByRole('checkbox', { name })
    if (!await checkbox.isChecked()) await checkbox.check()
  }
}

test('creates and safely edits reliable three-source PMO timeline views from Explorer and canvas', async ({ page, request }) => {
  test.setTimeout(120_000)
  await mkdir(evidenceDir, { recursive: true })
  const fixture = await createFixture(request)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('demo-password')
  const browserLogin = page.waitForResponse((response) => response.request().method() === 'POST'
    && response.url().endsWith('/auth/login'))
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  const browserToken = (await browserLogin).json() as Promise<{ access_token?: string }>
  const { access_token: accessToken } = await browserToken
  if (accessToken) await page.evaluate((token) => sessionStorage.setItem('costruct-token', token), accessToken)
  await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
  if (await switchTo2D.isVisible()) await switchTo2D.click()
  await page.getByRole('button', { name: 'Fit', exact: true }).click()
  await page.waitForTimeout(500)
  await page.screenshot({ path: resolve(evidenceDir, '01-three-source-timelines-1440x900.png') })

  const explorer = await openExplorerTimelines(page)
  const rows = ['Product & design', 'Technology delivery', 'Change & rollout'].map((name) => (
    explorer.locator(`button[aria-label^="${name},"]`)
  ))
  await rows[0].click()
  await rows[1].click({ modifiers: ['Control'] })
  await rows[2].click({ modifiers: ['Control'] })
  await rows[2].click({ button: 'right' })
  const explorerMenu = page.getByRole('menu', { name: 'Change & rollout actions' })
  await expect(explorerMenu.getByRole('menuitem', { name: 'Create view…' })).toBeVisible()
  await page.screenshot({ path: resolve(evidenceDir, '02-explorer-multiselect-context-menu.png') })
  await explorerMenu.getByRole('menuitem', { name: 'Create view…' }).click()

  let dialog = page.getByRole('dialog', { name: 'Create PMO timeline view' })
  await expect(dialog).toContainText('3 selected')
  await dialog.getByLabel('View name').fill('PMO programme overview')
  await page.screenshot({ path: resolve(evidenceDir, '03-live-presentation-creation-modal.png') })
  const liveResponse = page.waitForResponse((response) => response.request().method() === 'POST'
    && response.url().endsWith(`/boards/${fixture.boardId}/combined-timeline-views`))
  await dialog.getByRole('button', { name: 'Create view' }).click()
  expect((await liveResponse).ok()).toBeTruthy()
  await expect(page.locator('.combined-timeline-header').filter({ hasText: 'PMO programme overview' })).toBeVisible()
  await page.locator('#workspace-navigation-drawer').getByRole('button', { name: 'Close project explorer' }).first().click()
  await page.getByRole('button', { name: 'Fit', exact: true }).click()
  await page.waitForTimeout(500)
  await page.screenshot({ path: resolve(evidenceDir, '04-live-view-normal-1440x900.png') })

  const liveHeader = page.locator('.combined-timeline-header').filter({ hasText: 'PMO programme overview' })
  await liveHeader.getByRole('button', { name: 'Maximise', exact: false }).click()
  await expect(page.locator('.canvas-stage')).toHaveClass(/canvas-stage--timeline-maximised/)
  await page.screenshot({ path: resolve(evidenceDir, '05-live-view-maximised-1440x900.png') })

  const hierarchyControl = liveHeader.locator('details.combined-timeline-setting').filter({ hasText: 'Hierarchy' })
  await hierarchyControl.locator('summary').click()
  await expect(hierarchyControl.getByRole('checkbox', { name: 'Set for everyone' })).not.toBeChecked()
  await hierarchyControl.getByLabel('Combined timeline hierarchy').selectOption('all')
  const hierarchyResponse = page.waitForResponse((response) => response.request().method() === 'PUT' && response.url().endsWith('/preferences'))
  await hierarchyControl.getByRole('button', { name: 'Apply' }).click()
  expect((await hierarchyResponse).ok()).toBeTruthy()

  const gridControl = liveHeader.locator('details.combined-timeline-setting').filter({ hasText: 'Grid' })
  await gridControl.locator('summary').click()
  await gridControl.getByLabel('Combined timeline grid').selectOption('fortnightly')
  await gridControl.getByRole('checkbox', { name: 'Set for everyone' }).check()
  const gridResponse = page.waitForResponse((response) => response.request().method() === 'PUT' && response.url().endsWith('/preferences'))
  await gridControl.getByRole('button', { name: 'Apply' }).click()
  expect((await gridResponse).ok()).toBeTruthy()

  await liveHeader.getByRole('button', { name: 'Combined timeline date range' }).click()
  dialog = page.getByRole('dialog', { name: 'Timeline date range' })
  await dialog.getByLabel('Start date').fill('2026-10-05')
  await dialog.getByLabel('Finish date').fill('2026-10-31')
  const rangeResponse = page.waitForResponse((response) => response.request().method() === 'PUT' && response.url().endsWith('/preferences'))
  await dialog.getByRole('button', { name: 'Apply for me' }).click()
  expect((await rangeResponse).ok()).toBeTruthy()

  const firstActivity = page.locator('.combined-timeline-row__label').first()
  await firstActivity.click()
  dialog = page.getByRole('dialog', { name: 'Edit PMO activity' })
  await dialog.getByLabel('Activity name').fill('Stakeholder readiness & training · PMO note')
  await dialog.getByRole('button', { name: 'Review where to apply' }).click()
  let scopeDialog = page.getByRole('dialog', { name: 'Where should this change apply?' })
  await expect(scopeDialog.getByRole('button', { name: 'PMO view only', exact: true })).toBeVisible()
  await page.screenshot({ path: resolve(evidenceDir, '06-edit-propagation-modal.png') })
  await scopeDialog.getByRole('button', { name: 'PMO view only', exact: true }).click()
  await expect(liveHeader).toContainText('1 local override')
  await expect(page.locator('.combined-timeline-row__label').filter({ hasText: 'PMO note' })).toBeVisible()
  await page.screenshot({ path: resolve(evidenceDir, '07-view-only-result.png') })

  const productActivity = page.locator('.combined-timeline-row__label').filter({ hasText: 'Discovery & service design' }).first()
  await productActivity.click()
  dialog = page.getByRole('dialog', { name: 'Edit PMO activity' })
  await dialog.getByLabel('Activity name').fill('Discovery & service design · approved')
  await dialog.getByRole('button', { name: 'Review where to apply' }).click()
  scopeDialog = page.getByRole('dialog', { name: 'Where should this change apply?' })
  await scopeDialog.getByRole('button', { name: 'PMO view and linked timeline', exact: true }).click()
  await expect(page.locator('.combined-timeline-row__label').filter({ hasText: 'Discovery & service design · approved' })).toBeVisible()
  await page.screenshot({ path: resolve(evidenceDir, '08-linked-edit-result.png') })

  await page.getByRole('button', { name: 'Close maximised timeline view' }).click()
  const productHeader = page.locator('.timeline-object-header').filter({ hasText: 'Product & design' }).first()
  await productHeader.click({ button: 'right' })
  const canvasMenu = page.getByRole('menu', { name: 'Timeline actions' })
  await expect(canvasMenu.getByRole('menuitem', { name: 'Fold in other timelines…' })).toBeVisible()
  await canvasMenu.getByRole('menuitem', { name: 'Fold in other timelines…' }).click()
  dialog = page.getByRole('dialog', { name: 'Fold in other timelines' })
  await chooseThreeSources(dialog)
  await dialog.getByLabel('View name').fill('PMO delivery baseline')
  await dialog.getByRole('radio', { name: /PMO working copy/ }).check()
  await page.screenshot({ path: resolve(evidenceDir, '09-working-copy-creation-modal.png') })
  const copyResponse = page.waitForResponse((response) => response.request().method() === 'POST'
    && response.url().endsWith(`/boards/${fixture.boardId}/combined-timeline-views`))
  await dialog.getByRole('button', { name: 'Create view' }).click()
  expect((await copyResponse).ok()).toBeTruthy()
  const copyHeader = page.locator('.combined-timeline-header').filter({ hasText: 'PMO delivery baseline' })
  await expect(copyHeader).toContainText('PMO working copy')
  await copyHeader.getByRole('button', { name: 'Maximise', exact: false }).click()
  await page.screenshot({ path: resolve(evidenceDir, '10-working-copy-maximised-1440x900.png') })
  await page.setViewportSize({ width: 1100, height: 700 })
  await expect(copyHeader.locator('.combined-timeline-header__actions')).toBeVisible()
  await page.screenshot({ path: resolve(evidenceDir, '11-working-copy-maximised-1100x700.png') })

  await page.getByRole('button', { name: 'Close maximised timeline view' }).click()
  const originalTitle = productHeader.locator('.timeline-container-header__name')
  await originalTitle.dblclick()
  const titleInput = page.getByLabel('Timeline title')
  await titleInput.fill('Product & design renamed')
  const renameResponse = page.waitForResponse((response) => response.request().method() === 'PATCH' && response.url().endsWith(`/timelines/${fixture.placements[0].timeline.id}`))
  await titleInput.press('Enter')
  expect((await renameResponse).ok()).toBeTruthy()
  await expect(page.locator('.timeline-object-header').filter({ hasText: 'Product & design renamed' }).first()).toBeVisible()
  await expect(page.locator('.combined-timeline-group__heading').filter({ hasText: 'Product & design renamed' }).first()).toBeAttached()
  const renamedExplorer = await openExplorerTimelines(page)
  await expect(renamedExplorer.locator('button[aria-label^="Product & design renamed,"]')).toBeVisible()

  const deleteBoard = await request.delete(`/api/v1/boards/${fixture.boardId}`, { headers: fixture.headers })
  expect(deleteBoard.ok(), await deleteBoard.text()).toBeTruthy()
})
