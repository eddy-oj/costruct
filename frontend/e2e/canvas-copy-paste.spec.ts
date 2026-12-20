import { expect, test } from '@playwright/test'

test('a completely new pasted item remains on the canvas after realtime reconciliation', async ({ page }) => {
  test.setTimeout(60_000)
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('demo-password')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().getByRole('button', { name: 'Open project' }).click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()

  const fixture = await page.evaluate(async (projectId) => {
    const refreshResponse = await fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'include' })
    const token = String((await refreshResponse.json()).access_token || '')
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
      method: 'POST', body: JSON.stringify({ project_id: projectId, name: `Paste fixture ${suffix}` }),
    })
    const item = await request(`/projects/${projectId}/model-objects`, {
      method: 'POST', body: JSON.stringify({
        name: `Paste source ${suffix}`, object_type: 'item', icon: '◆', node_shape: 'rounded_rectangle',
        fill_color: '#101c2d', border_color: '#67e8f9', text_color: '#e2e8f0',
      }),
    })
    const nodeId = crypto.randomUUID()
    await request(`/boards/${board.id}/operations`, {
      method: 'POST', body: JSON.stringify({
        clientRequestId: crypto.randomUUID(), baseRevision: board.revision,
        operations: [{ entity: 'node', action: 'create', id: nodeId, data: {
          model_object_id: item.id, node_type: 'icon', x: 80, y: 120, width: 150, height: 100,
          style: { fill: '#101c2d', stroke: '#67e8f9', textColor: '#e2e8f0' },
          label: { text: item.name, anchor: 'center', fontSize: 14, rotation: 0 },
          layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
          payload: { icon: '◆', nodeShape: 'rounded_rectangle', modelObjectReference: true, modelObjectType: 'item' },
          sort_order: 0,
        }}],
      }),
    })
    return { token, boardId: board.id as string, nodeId }
  }, projectId!)

  await page.goto(`/projects/${projectId}/boards/${fixture.boardId}`)
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  const canvas = page.locator('.canvas-surface canvas')
  const bounds = await canvas.boundingBox()
  expect(bounds).not.toBeNull()
  await expect.poll(async () => {
    const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
    return centers[fixture.nodeId] || null
  }).not.toBeNull()
  const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
  const source = centers[fixture.nodeId]

  await page.mouse.click(bounds!.x + source.x, bounds!.y + source.y, { button: 'right' })
  await page.locator('.canvas-context-menu button').filter({ hasText: /^Copy$/ }).click({ force: true })
  await page.mouse.click(bounds!.x + bounds!.width - 180, bounds!.y + bounds!.height / 2, { button: 'right' })
  await page.getByTestId('canvas-context-menu-paste').click()
  await page.locator('.canvas-paste-menu').getByRole('button', { name: /Completely new item/ }).click()

  await expect(page.locator('.sync-status')).toContainText('saved', { timeout: 15_000 })
  await page.waitForTimeout(800)
  await expect.poll(async () => page.evaluate(async ({ boardId, token }) => {
    const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
    const snapshot = await response.json() as { nodes: Array<{ model_object_id?: string | null }> }
    return {
      nodeCount: snapshot.nodes.length,
      modelObjectCount: new Set(snapshot.nodes.map((node) => node.model_object_id).filter(Boolean)).size,
    }
  }, fixture), { timeout: 15_000 }).toEqual({ nodeCount: 2, modelObjectCount: 2 })
})
