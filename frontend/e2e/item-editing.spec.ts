import { expect, test } from '@playwright/test'

test('double-click edits preserve styling and update before a delayed network save', async ({ page }, testInfo) => {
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
          style: { fill: '#112233', stroke: '#445566', textColor: '#abcdef', textColorExplicit: true, fillOpacity: .35, strokeOpacity: .55, textOpacity: .7, cornerRadius: 22 },
          label: { text: item.name, anchor: 'center', fontSize: 29, fontFamily: 'Georgia', textAlign: 'right', verticalAlign: 'bottom', rotation: 0 },
          layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
          payload: { icon: '◆', nodeShape: 'rounded_rectangle', modelObjectReference: true, modelObjectType: 'item' },
          sort_order: 0,
        }}],
      }),
    })
    return { token, boardId: board.id as string, nodeId, itemId: item.id as string, itemName: item.name as string }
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

  await page.mouse.dblclick(bounds!.x + source.x, bounds!.y + source.y)
  const dialog = page.getByRole('dialog', { name: 'Edit item', exact: true })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('tab', { name: 'This canvas instance' })).toHaveAttribute('aria-selected', 'true')
  await expect(dialog.getByLabel('Canvas label (this placement)')).toHaveValue('')
  await expect(dialog.getByText('Georgia · 29 px')).toBeVisible()
  await expect(dialog.getByLabel('Custom corner radius in pixels')).toHaveValue('22')
  for (const [field, color, opacity] of [['Fill', '#112233', '35'], ['Border', '#445566', '55'], ['Text', '#abcdef', '70']]) {
    await dialog.getByRole('button', { name: `${field} color`, exact: true }).click()
    await expect(dialog.getByLabel(`${field} hex color`)).toHaveValue(color)
    await expect(dialog.getByLabel(`Selected node ${field.toLowerCase()} opacity`)).toHaveValue(opacity)
    if (field === 'Text') await page.screenshot({ path: testInfo.outputPath('text-controls.png') })
    await dialog.getByRole('button', { name: `Close ${field.toLowerCase()} color picker`, exact: true }).click()
  }
  await page.screenshot({ path: testInfo.outputPath('instance-editor.png') })
  await dialog.getByLabel('Canvas label (this placement)').fill('OUT\nUpdated label')
  let operationFinished = false
  let catalogueRequests = 0
  const countCatalogue = (request: import('@playwright/test').Request) => { if (request.url().includes(`/model-objects/${fixture.itemId}`)) catalogueRequests++ }
  page.on('request', countCatalogue)
  await page.route(`**/boards/${fixture.boardId}/operations`, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 2000))
    await route.continue()
  })
  page.on('response', (response) => { if (response.url().endsWith(`/boards/${fixture.boardId}/operations`)) operationFinished = true })
  await page.evaluate(() => {
    const modal = document.querySelector('.edit-item-dialog')!
    modal.addEventListener('submit', () => {
      const started = performance.now()
      const observer = new MutationObserver(() => {
        if (!modal.isConnected) {
          document.documentElement.dataset.itemSaveVisibleMs = String(performance.now() - started)
          observer.disconnect()
        }
      })
      observer.observe(document.body, { childList: true, subtree: true })
    }, { once: true, capture: true })
  })
  await dialog.getByRole('button', { name: 'Save changes', exact: true }).click()
  await expect(dialog).toBeHidden()
  const visibleMs = Number(await page.locator('html').getAttribute('data-item-save-visible-ms'))
  console.log(`Instance edit visible in ${visibleMs.toFixed(1)} ms with a 2000 ms network delay`)
  expect(visibleMs).toBeLessThan(100)
  expect(operationFinished).toBe(false)
  expect(catalogueRequests).toBe(0)
  await testInfo.attach('save timing', { body: `Modal closed after ${visibleMs.toFixed(1)} ms; board request delayed by 2000 ms.`, contentType: 'text/plain' })
  await page.screenshot({ path: testInfo.outputPath('updated-canvas.png') })
  await page.mouse.dblclick(bounds!.x + source.x, bounds!.y + source.y)
  await expect(dialog.getByLabel('Canvas label (this placement)')).toHaveValue('OUT\nUpdated label')
  await expect(dialog.getByText('Georgia · 29 px')).toBeVisible()
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect.poll(() => operationFinished).toBe(true)
  await page.unroute(`**/boards/${fixture.boardId}/operations`)
  page.off('request', countCatalogue)
  await expect.poll(async () => page.evaluate(async ({ boardId, token, nodeId }) => {
    const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
    return (await response.json()).nodes.find((node: { id: string }) => node.id === nodeId)
  }, fixture)).toMatchObject({ style: { fill: '#112233', stroke: '#445566', textColor: '#abcdef', fillOpacity: .35, strokeOpacity: .55, textOpacity: .7, cornerRadius: 22 }, label: { text: 'OUT\nUpdated label', fontSize: 29, fontFamily: 'Georgia', textAlign: 'right', verticalAlign: 'bottom' } })
  await page.reload()
  await expect(canvas).toBeVisible()
  const reopen = async () => {
    await expect.poll(async () => JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}')[fixture.nodeId] || null).not.toBeNull()
    const point = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}')[fixture.nodeId]
    const rect = (await canvas.boundingBox())!
    await page.mouse.dblclick(rect.x + point.x, rect.y + point.y)
    await expect(dialog).toBeVisible()
  }
  await reopen()
  await expect(dialog.getByLabel('Canvas label (this placement)')).toHaveValue('OUT\nUpdated label')
  await dialog.getByLabel('Canvas label (this placement)').fill('   ')
  await dialog.getByRole('button', { name: 'Save changes', exact: true }).click()
  await expect(page.locator('.sync-status')).toContainText('saved')
  await reopen()
  await expect(dialog.getByLabel('Canvas label (this placement)')).toHaveValue('')
  await dialog.getByRole('tab', { name: 'Project-wide' }).click()
  await dialog.getByLabel('Item name', { exact: true }).fill(`${fixture.itemName} renamed`)
  await dialog.getByRole('button', { name: 'Save changes', exact: true }).click()
  await expect(dialog).toBeHidden()
  await reopen()
  await expect(dialog.getByLabel('Canvas label (this placement)')).toHaveAttribute('placeholder', `${fixture.itemName} renamed`)
  await expect(dialog.getByText('Georgia · 29 px')).toBeVisible()
  await dialog.getByRole('tab', { name: 'Project-wide' }).click()
  await dialog.getByRole('button', { name: 'Fill color', exact: true }).click()
  await dialog.getByLabel('Fill hex color').fill('#ff0000')
  await dialog.getByRole('button', { name: 'Close fill color picker', exact: true }).click()
  await expect(dialog.getByRole('button', { name: 'Save changes', exact: true })).toBeDisabled()
  await dialog.getByLabel(/Preserve custom styling/).check()
  await page.screenshot({ path: testInfo.outputPath('project-editor.png') })
  await dialog.getByRole('button', { name: 'Save changes', exact: true }).click()
  await expect(dialog).toBeHidden()
  await reopen()
  await dialog.getByRole('button', { name: 'Fill color', exact: true }).click()
  await expect(dialog.getByLabel('Fill hex color')).toHaveValue('#112233')
})
