import { expect, test } from '@playwright/test'

test('finds and reveals current-board canvas and DBML content', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await expect(page.getByRole('heading', { name: 'Your projects' })).toBeVisible()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()

  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async ({ projectId }) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const request = async (path: string, init: RequestInit = {}) => {
      const response = await fetch(`/api/v1${path}`, {
        ...init,
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...init.headers },
      })
      const body = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(`${response.status}: ${JSON.stringify(body)}`)
      return body
    }
    const board = await request('/boards', {
      method: 'POST', body: JSON.stringify({ project_id: projectId, name: 'Canvas find fixture' }),
    })
    const databaseId = crypto.randomUUID()
    const tableId = crypto.randomUUID()
    const hiddenId = crypto.randomUUID()
    const common = { layer_index: 0, lift: 0, locked: false }
    await request(`/boards/${board.id}/operations`, {
      method: 'POST',
      body: JSON.stringify({
        clientRequestId: `canvas-find-${crypto.randomUUID()}`,
        baseRevision: Number(board.revision) || 0,
        operations: [
          {
            entity: 'node', action: 'create', id: databaseId, data: {
              node_type: 'dbmlDatabase', x: -420, y: -180, width: 820, height: 440,
              style: { fill: '#111827', stroke: '#2563eb', textColor: '#eef4fb' },
              label: { text: 'Search warehouse', anchor: 'header', fontSize: 16 },
              payload: { dbmlDialect: 'postgresql', dbmlTableCount: 1 }, parent_node_id: null,
              hidden: false, sort_order: 0, ...common,
            },
          },
          {
            entity: 'node', action: 'create', id: tableId, data: {
              node_type: 'dbmlTable', x: -310, y: -70, width: 320, height: 210,
              style: { fill: '#191a1d', stroke: '#484b50', textColor: '#eef4fb' },
              label: { text: 'public.search_customers', anchor: 'header', fontSize: 13 },
              payload: {
                dbmlDatabaseId: databaseId, dbmlQualifiedName: 'public.search_customers', dbmlTableName: 'search_customers',
                dbmlColumns: [{
                  name: 'customer_lookup_key', dataType: 'uuid', primaryKey: true, notNull: true,
                  unique: true, increment: false, defaultValue: '', note: '', checks: [], sourcePartialName: '',
                }],
              },
              parent_node_id: databaseId, hidden: false, sort_order: 1, ...common,
            },
          },
          {
            entity: 'node', action: 'create', id: hiddenId, data: {
              node_type: 'rect', x: 700, y: 500, width: 180, height: 100,
              style: {}, label: { text: 'hidden_find_sentinel', anchor: 'inside', fontSize: 14 }, payload: {},
              parent_node_id: null, hidden: true, sort_order: 2, ...common,
            },
          },
        ],
      }),
    })
    return { boardId: board.id as string, projectId, tableId, token }
  }, { projectId: projectId! })

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()

    await page.keyboard.press('Control+f')
    const find = page.getByRole('search', { name: 'Find on current board' })
    const query = find.getByRole('combobox', { name: 'Find on current board' })
    await expect(find).toBeVisible()
    await expect(query).toBeFocused()
    await query.fill('customer_lookup_key')
    const match = find.getByRole('option').filter({ hasText: 'customer_lookup_key' })
    await expect(match).toContainText('Column')
    await expect(match).toContainText('Search warehouse › public.search_customers')

    await query.press('Enter')
    await expect(page.getByRole('toolbar', { name: 'Selected node actions' })).toContainText('public.search_customers')
    const canvas = page.locator('.canvas-surface canvas')
    await expect.poll(async () => {
      const centres = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
      return Boolean(centres[fixture.tableId])
    }).toBe(true)

    await query.press('Escape')
    await expect(find).toBeHidden()
    await page.getByRole('button', { name: 'Find on current board' }).click()
    await expect(query).toHaveValue('customer_lookup_key')
    await query.fill('hidden_find_sentinel')
    await expect(find).toContainText('No matches on this board')
    await expect(find.getByRole('option')).toHaveCount(0)
  } finally {
    await page.evaluate(async ({ boardId, token }) => {
      await fetch(`/api/v1/boards/${boardId}`, { method: 'DELETE', headers: { Authorization: `Bearer ${token}` } })
    }, fixture)
    await context.close()
  }
})
