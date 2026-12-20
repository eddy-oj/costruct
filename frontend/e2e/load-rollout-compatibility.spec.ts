import { expect, test, type BrowserContext, type Page } from '@playwright/test'

async function loginAndOpenSeedProject(context: BrowserContext, email: string, password: string) {
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await expect(page.getByRole('heading', { name: 'Your projects' })).toBeVisible()
  const project = page.locator('.projects-home__project-card:not(.is-loading)').filter({ hasText: 'Website launch' })
  await project.getByRole('button', { name: 'Open project' }).click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  await expect.poll(async () => Number(await page.locator('html').getAttribute('data-costruct-page-ready-ms') || 0)).toBeGreaterThan(0)
  return page
}

test('paint-loaded boards preserve realtime edit propagation', async ({ browser }) => {
  const ownerContext = await browser.newContext()
  const collaboratorContext = await browser.newContext()
  const [owner, collaborator] = await Promise.all([
    loginAndOpenSeedProject(ownerContext, 'demo@example.com', 'demo-password'),
    loginAndOpenSeedProject(collaboratorContext, 'collaborator@example.com', 'collaborator-password'),
  ])
  const ownerInput = owner.getByLabel('Activity 1', { exact: true })
  const collaboratorInput = collaborator.getByLabel('Activity 1', { exact: true })
  const original = await ownerInput.inputValue()
  try {
    const value = `Paint rollout edit ${Date.now()}`
    await ownerInput.fill(value)
    await ownerInput.blur()
    await expect(collaboratorInput).toHaveValue(value, { timeout: 10_000 })
  } finally {
    await ownerInput.fill(original)
    await ownerInput.blur()
    await ownerContext.close()
    await collaboratorContext.close()
  }
})

test('paint-loaded item details remain editable from the context menu', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpenSeedProject(context, 'demo@example.com', 'demo-password')
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()

  const fixture = await page.evaluate(async (activeProjectId) => {
    const refresh = await fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'include' })
    const token = String((await refresh.json()).access_token || '')
    const request = async (path: string, init: RequestInit = {}) => {
      const response = await fetch(`/api/v1${path}`, {
        ...init,
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...init.headers },
      })
      const body = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(`${response.status}: ${JSON.stringify(body)}`)
      return body
    }
    const suffix = crypto.randomUUID().slice(0, 8)
    const board = await request('/boards', {
      method: 'POST', body: JSON.stringify({ project_id: activeProjectId, name: `Paint edit fixture ${suffix}` }),
    })
    const item = await request(`/projects/${activeProjectId}/model-objects`, {
      method: 'POST', body: JSON.stringify({
        name: `Paint edit item ${suffix}`, object_type: 'item', icon: '◆', node_shape: 'rounded_rectangle',
      }),
    })
    const nodeId = crypto.randomUUID()
    await request(`/boards/${board.id}/operations`, {
      method: 'POST', body: JSON.stringify({
        clientRequestId: crypto.randomUUID(), baseRevision: board.revision,
        operations: [{ entity: 'node', action: 'create', id: nodeId, data: {
          model_object_id: item.id, node_type: 'icon', x: 80, y: 120, width: 150, height: 100,
          style: {}, label: { text: item.name, anchor: 'center', fontSize: 16, fontFamily: 'Inter', textAlign: 'center', verticalAlign: 'middle', rotation: 0 },
          layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
          payload: { icon: '◆', nodeShape: 'rounded_rectangle', modelObjectReference: true, modelObjectType: 'item' },
          sort_order: 0,
        }}],
      }),
    })
    return { token, boardId: String(board.id), nodeId, itemName: String(item.name) }
  }, projectId!)

  await page.goto(`/projects/${projectId}/boards/${fixture.boardId}`)
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  const canvas = page.locator('.canvas-surface canvas')
  await expect.poll(async () => {
    const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, unknown>
    return Boolean(centers[fixture.nodeId])
  }).toBe(true)
  const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number, y: number }>
  const bounds = await canvas.boundingBox()
  expect(bounds).not.toBeNull()
  await page.mouse.click(bounds!.x + centers[fixture.nodeId].x, bounds!.y + centers[fixture.nodeId].y, { button: 'right' })
  const editorStartedAt = performance.now()
  await page.locator('.canvas-context-menu').getByRole('menuitem', { name: 'Edit item', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'Edit item', exact: true })
  await expect(dialog).toBeVisible()
  expect(performance.now() - editorStartedAt).toBeLessThan(500)
  await dialog.getByLabel('Canvas label (this placement)').fill('Hydrated edit')
  await dialog.getByRole('button', { name: 'Save changes', exact: true }).click()
  await expect(dialog).toBeHidden()
  await expect(page.locator('.sync-status')).toContainText('saved')
  await expect.poll(async () => page.evaluate(async ({ boardId, token, nodeId }) => {
    const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
    const snapshot = await response.json() as { nodes: Array<{ id: string, label: { text: string } }> }
    return snapshot.nodes.find((node) => node.id === nodeId)?.label.text || ''
  }, fixture)).toBe('Hydrated edit')
  await context.close()
})
