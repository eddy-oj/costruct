import { expect, test, type BrowserContext, type Page } from '@playwright/test'

async function loginAndOpen(context: BrowserContext): Promise<Page> {
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await expect(page.getByRole('heading', { name: 'Your projects' })).toBeVisible()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().getByRole('button', { name: 'Open project' }).click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  return page
}

async function boardSnapshot(page: Page, boardId: string, token: string) {
  const response = await page.request.get(`/api/v1/boards/${boardId}/snapshot`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  expect(response.ok(), await response.text()).toBe(true)
  return response.json() as Promise<{
    board: { revision: number }
    nodes: Array<{
      id: string
      x: number
      y: number
      parent_node_id: string | null
      payload: Record<string, unknown>
    }>
    edges: Array<{
      id: string
      label: string
      source_node_id: string | null
      target_node_id: string | null
      source: { x?: number, y?: number, port?: string, offset?: number }
      target: { x?: number, y?: number, port?: string, offset?: number }
      waypoints: Array<{ x: number, y: number }>
      style: Record<string, unknown>
    }>
    relationships: Array<{ kind: string, source: string | null, target: string | null }>
  }>
}

function longestSegmentMidpoint(route: Array<{ x: number, y: number }>) {
  let best = { x: route[0].x, y: route[0].y, length: -1 }
  for (let index = 1; index < route.length; index += 1) {
    const left = route[index - 1]
    const right = route[index]
    const length = Math.hypot(right.x - left.x, right.y - left.y)
    if (length > best.length) best = { x: (left.x + right.x) / 2, y: (left.y + right.y) / 2, length }
  }
  return best
}

test('a detached line has a centre handle that moves the whole edge', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async ({ projectId }) => {
    const refreshResponse = await fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'include' })
    const token = String((await refreshResponse.json()).access_token || '')
    const response = await fetch('/api/v1/boards', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ project_id: projectId, name: `Detached edge move E2E ${Date.now()}` }),
    })
    if (!response.ok) throw new Error(`${response.status}: ${await response.text()}`)
    const board = await response.json()
    return { boardId: board.id as string, projectId, token }
  }, { projectId: projectId! })

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()
    const canvas = page.locator('.canvas-surface canvas')
    const bounds = await canvas.boundingBox()
    expect(bounds).not.toBeNull()
    // Keep the gesture in the clear canvas area; newly created boards can include
    // a timeline overlay on the right-hand side which intentionally owns input.
    const start = { x: bounds!.x + bounds!.width * .1, y: bounds!.y + bounds!.height * .28 }
    const finish = { x: bounds!.x + bounds!.width * .32, y: start.y }

    await page.getByRole('button', { name: 'Line', exact: true }).click()
    await page.mouse.move(start.x, start.y)
    await page.mouse.down()
    await page.mouse.move(finish.x, finish.y, { steps: 8 })
    const route = JSON.parse(await canvas.getAttribute('data-connector-preview-route') || '[]') as Array<{ x: number, y: number }>
    expect(route.length).toBeGreaterThanOrEqual(2)
    const createResponsePromise = page.waitForResponse((response) => response.url().includes(`/boards/${fixture.boardId}/operations`) && response.request().method() === 'POST')
    await page.mouse.up()
    const createResponse = await createResponsePromise
    expect(createResponse.ok(), await createResponse.text()).toBe(true)
    const created = await createResponse.json() as { edges: Awaited<ReturnType<typeof boardSnapshot>>['edges'] }
    await expect(canvas).toHaveAttribute('data-scene-total-edge-count', '1')
    await expect(page.locator('.sync-status')).toContainText('saved')

    const before = created.edges[0]
    expect(before).toMatchObject({ source_node_id: null, target_node_id: null, waypoints: [] })
    const handle = longestSegmentMidpoint(route)
    await page.mouse.move(bounds!.x + handle.x, bounds!.y + handle.y)
    await page.mouse.down()
    await page.mouse.move(bounds!.x + handle.x + 64, bounds!.y + handle.y + 42, { steps: 8 })
    await expect.poll(() => canvas.getAttribute('data-connector-preview-active')).toBe('true')
    const moveResponsePromise = page.waitForResponse((response) => response.url().includes(`/boards/${fixture.boardId}/operations`) && response.request().method() === 'POST')
    await page.mouse.up()

    const moveResponse = await moveResponsePromise
    expect(moveResponse.ok(), await moveResponse.text()).toBe(true)
    const moved = await moveResponse.json() as { edges: Awaited<ReturnType<typeof boardSnapshot>>['edges'] }
    await expect(page.locator('.sync-status')).toContainText('saved')
    const after = moved.edges.find((edge) => edge.id === before.id)!
    const sourceDelta = { x: after.source.x! - before.source.x!, y: after.source.y! - before.source.y! }
    const targetDelta = { x: after.target.x! - before.target.x!, y: after.target.y! - before.target.y! }
    expect(sourceDelta.x).not.toBe(0)
    expect(sourceDelta.y).not.toBe(0)
    expect(targetDelta.x).toBeCloseTo(sourceDelta.x, 5)
    expect(targetDelta.y).toBeCloseTo(sourceDelta.y, 5)
    expect(after).toMatchObject({ source_node_id: null, target_node_id: null, waypoints: [] })
    expect(Math.hypot(after.target.x! - after.source.x!, after.target.y! - after.source.y!))
      .toBeCloseTo(Math.hypot(before.target.x! - before.source.x!, before.target.y! - before.source.y!), 5)
    await page.reload()
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    await expect(page.locator('.canvas-surface canvas')).toHaveAttribute('data-scene-total-edge-count', '1')
  } finally {
    await page.request.delete(`/api/v1/boards/${fixture.boardId}`, {
      headers: { Authorization: `Bearer ${fixture.token}` },
    }).catch(() => undefined)
    await context.close()
  }
})

test('connectors preview, snap, add and drag bendpoints; visual attachments follow their parent', async ({ browser }) => {
  test.setTimeout(60_000)
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async ({ projectId }) => {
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
    const board = await request('/boards', {
      method: 'POST',
      body: JSON.stringify({ project_id: projectId, name: `Connector and attachment E2E ${Date.now()}` }),
    })
    const ids = {
      source: crypto.randomUUID(),
      target: crypto.randomUUID(),
      parent: crypto.randomUUID(),
      note: crypto.randomUUID(),
    }
    const nodes = [
      { id: ids.source, type: 'rect', x: -320, y: -120, width: 160, height: 100, label: 'Source' },
      { id: ids.target, type: 'rect', x: 180, y: -120, width: 160, height: 100, label: 'Target' },
      { id: ids.parent, type: 'rect', x: -320, y: 210, width: 210, height: 140, label: 'Parent shape' },
      { id: ids.note, type: 'text', x: 190, y: 240, width: 130, height: 70, label: 'Attached note' },
    ].map((node, sortOrder) => ({
      entity: 'node', action: 'create', id: node.id, data: {
        node_type: node.type, x: node.x, y: node.y, width: node.width, height: node.height,
        style: { fill: '#172033', stroke: '#64748b', textColor: '#e2e8f0' },
        label: { text: node.label, fontSize: 14 }, layer_index: 0, lift: 0,
        parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: sortOrder,
      },
    }))
    await request(`/boards/${board.id}/operations`, {
      method: 'POST',
      body: JSON.stringify({
        clientRequestId: `connector-attachment-${crypto.randomUUID()}`,
        baseRevision: Number(board.revision) || 0,
        operations: nodes,
      }),
    })
    return { boardId: board.id as string, projectId, token, ids }
  }, { projectId: projectId! })

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()
    await page.getByRole('button', { name: 'Fit' }).click()
    const canvas = page.locator('.canvas-surface canvas')
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-node-count') || 0)).toBe(4)
    const bounds = await canvas.boundingBox()
    expect(bounds).not.toBeNull()
    const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number, y: number }>
    const source = centers[fixture.ids.source]
    const target = centers[fixture.ids.target]
    expect(source).toBeTruthy()
    expect(target).toBeTruthy()

    await page.getByRole('button', { name: 'Line', exact: true }).click()
    await page.mouse.move(bounds!.x + source.x, bounds!.y + source.y)
    await page.mouse.down()
    await page.mouse.move(bounds!.x + (source.x + target.x) / 2, bounds!.y + (source.y + target.y) / 2, { steps: 6 })
    await expect.poll(() => canvas.getAttribute('data-connector-preview-active')).toBe('true')
    await expect.poll(async () => Number(await canvas.getAttribute('data-connector-anchor-count') || 0)).toBe(12)
    await page.mouse.move(bounds!.x + target.x, bounds!.y + target.y, { steps: 6 })
    await expect.poll(async () => Number(await canvas.getAttribute('data-connector-anchor-count') || 0)).toBe(12)
    const previewRoute = JSON.parse(await canvas.getAttribute('data-connector-preview-route') || '[]') as Array<{ x: number, y: number }>
    expect(previewRoute.length).toBeGreaterThanOrEqual(2)
    expect(Math.hypot(previewRoute[0].x - source.x, previewRoute[0].y - source.y)).toBeGreaterThan(5)
    expect(Math.hypot(previewRoute.at(-1)!.x - target.x, previewRoute.at(-1)!.y - target.y)).toBeGreaterThan(5)
    await page.mouse.up()
    await expect.poll(() => canvas.getAttribute('data-connector-preview-active')).toBe('false')
    await expect.poll(async () => (await boardSnapshot(page, fixture.boardId, fixture.token)).edges.length).toBe(1)
    await expect(page.locator('.sync-status')).toContainText('saved')
    await expect(page.getByRole('status').filter({ hasText: 'Connection made' })).toContainText('Source → Target')

    let snapshot = await boardSnapshot(page, fixture.boardId, fixture.token)
    expect(snapshot.edges).toHaveLength(1)
    const edgeId = snapshot.edges[0].id
    expect(snapshot.edges[0]).toMatchObject({
      source_node_id: fixture.ids.source,
      target_node_id: fixture.ids.target,
      source: { port: 'right', offset: 0.5 },
      target: { offset: 0.5 },
    })
    expect(['top', 'right', 'bottom', 'left']).toContain(snapshot.edges[0].target.port)

    const bendpoint = longestSegmentMidpoint(previewRoute)
    await page.mouse.click(bounds!.x + bendpoint.x, bounds!.y + bendpoint.y, { button: 'right' })
    await page.locator('.canvas-context-menu').getByText('Add bendpoint', { exact: true }).click()
    await expect(page.locator('.sync-status')).toContainText('saved')
    await expect.poll(async () => (await boardSnapshot(page, fixture.boardId, fixture.token)).edges.find((edge) => edge.id === edgeId)?.waypoints.length || 0).toBe(1)
    const waypointBefore = (await boardSnapshot(page, fixture.boardId, fixture.token)).edges.find((edge) => edge.id === edgeId)!.waypoints[0]

    await page.mouse.move(bounds!.x + bendpoint.x, bounds!.y + bendpoint.y)
    await page.mouse.down()
    await page.mouse.move(bounds!.x + bendpoint.x + 42, bounds!.y + bendpoint.y + 34, { steps: 8 })
    await expect.poll(() => canvas.getAttribute('data-connector-preview-active')).toBe('true')
    await page.mouse.up()
    await expect.poll(async () => {
      const current = await boardSnapshot(page, fixture.boardId, fixture.token)
      return current.edges.find((edge) => edge.id === edgeId)?.waypoints[0] || waypointBefore
    }).not.toEqual(waypointBefore)
    await expect(page.locator('.sync-status')).toContainText('saved')
    snapshot = await boardSnapshot(page, fixture.boardId, fixture.token)
    const movedWaypoint = snapshot.edges.find((edge) => edge.id === edgeId)!.waypoints[0]
    expect(movedWaypoint).not.toEqual(waypointBefore)

    const centersBeforeAttachment = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number, y: number }>
    const note = centersBeforeAttachment[fixture.ids.note]
    const parent = centersBeforeAttachment[fixture.ids.parent]
    await page.mouse.move(bounds!.x + note.x, bounds!.y + note.y)
    await page.mouse.down()
    await page.mouse.move(bounds!.x + parent.x, bounds!.y + parent.y, { steps: 12 })
    await page.mouse.up()
    await page.getByRole('button', { name: 'Attach to parent', exact: true }).click()
    await expect.poll(async () => {
      const current = await boardSnapshot(page, fixture.boardId, fixture.token)
      return current.nodes.find((node) => node.id === fixture.ids.note)?.parent_node_id || null
    }).toBe(fixture.ids.parent)
    await expect(page.locator('.sync-status')).toContainText('saved')
    snapshot = await boardSnapshot(page, fixture.boardId, fixture.token)
    const attached = snapshot.nodes.find((node) => node.id === fixture.ids.note)!
    expect(attached.parent_node_id).toBe(fixture.ids.parent)
    expect(attached.payload.parentRelation).toBe('visual_attachment')
    expect(snapshot.relationships).toContainEqual(expect.objectContaining({
      kind: 'attachment', source: fixture.ids.parent, target: fixture.ids.note,
    }))

    const parentBefore = snapshot.nodes.find((node) => node.id === fixture.ids.parent)!
    let childBefore = snapshot.nodes.find((node) => node.id === fixture.ids.note)!
    const centersAfterAttachment = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number, y: number }>
    const attachedParentCenter = centersAfterAttachment[fixture.ids.parent]
    const attachedChildCenter = centersAfterAttachment[fixture.ids.note]
    await page.mouse.move(bounds!.x + attachedChildCenter.x, bounds!.y + attachedChildCenter.y)
    await page.mouse.down()
    await page.mouse.move(bounds!.x + attachedChildCenter.x + 18, bounds!.y + attachedChildCenter.y - 12, { steps: 8 })
    await page.mouse.up()
    await expect(page.getByRole('button', { name: 'Use as badge', exact: true })).toHaveCount(0)
    await expect.poll(async () => {
      const current = await boardSnapshot(page, fixture.boardId, fixture.token)
      return current.nodes.find((node) => node.id === fixture.ids.note)?.parent_node_id || null
    }).toBe(fixture.ids.parent)
    await expect.poll(async () => {
      const current = await boardSnapshot(page, fixture.boardId, fixture.token)
      const moved = current.nodes.find((node) => node.id === fixture.ids.note)!
      return moved.x !== childBefore.x || moved.y !== childBefore.y
    }).toBe(true)
    snapshot = await boardSnapshot(page, fixture.boardId, fixture.token)
    childBefore = snapshot.nodes.find((node) => node.id === fixture.ids.note)!

    const canvasScale = Math.abs(target.x - source.x) / 500
    const exposedParentX = attachedParentCenter.x - 85 * canvasScale
    await page.mouse.move(bounds!.x + exposedParentX, bounds!.y + attachedParentCenter.y)
    await page.mouse.down()
    await page.mouse.move(bounds!.x + exposedParentX + 70, bounds!.y + attachedParentCenter.y + 45, { steps: 10 })
    await page.mouse.up()
    await expect.poll(async () => {
      const current = await boardSnapshot(page, fixture.boardId, fixture.token)
      return current.nodes.find((node) => node.id === fixture.ids.parent)?.x || parentBefore.x
    }).not.toBe(parentBefore.x)
    await expect(page.locator('.sync-status')).toContainText('saved')
    snapshot = await boardSnapshot(page, fixture.boardId, fixture.token)
    const parentAfter = snapshot.nodes.find((node) => node.id === fixture.ids.parent)!
    const childAfter = snapshot.nodes.find((node) => node.id === fixture.ids.note)!
    expect(childAfter.x - childBefore.x).toBeCloseTo(parentAfter.x - parentBefore.x, 4)
    expect(childAfter.y - childBefore.y).toBeCloseTo(parentAfter.y - parentBefore.y, 4)
  } finally {
    await page.request.delete(`/api/v1/boards/${fixture.boardId}`, {
      headers: { Authorization: `Bearer ${fixture.token}` },
    }).catch(() => undefined)
    await context.close()
  }
})

test('organisation-chart reporting lines can be selected and edited above their container', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async ({ projectId }) => {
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
    const board = await request('/boards', {
      method: 'POST', body: JSON.stringify({ project_id: projectId, name: `Organisation edge E2E ${Date.now()}` }),
    })
    const ids = { chart: crypto.randomUUID(), manager: crypto.randomUUID(), report: crypto.randomUUID(), edge: crypto.randomUUID() }
    const role = (id: string, label: string, y: number, order: number) => ({
      entity: 'node', action: 'create', id, data: {
        node_type: 'icon', parent_node_id: ids.chart, x: 366, y, width: 168, height: 92,
        style: { fill: '#172033', stroke: '#64748b', textColor: '#f8fafc' }, label: { text: label },
        layer_index: 0, lift: 0, locked: false, hidden: false,
        payload: { orgChartRole: true, orgChartId: ids.chart, icon: '◆' }, sort_order: order,
      },
    })
    await request(`/boards/${board.id}/operations`, {
      method: 'POST', body: JSON.stringify({
        clientRequestId: `org-edge-${crypto.randomUUID()}`, baseRevision: Number(board.revision) || 0,
        operations: [
          { entity: 'node', action: 'create', id: ids.chart, data: {
            node_type: 'container', x: 0, y: 0, width: 900, height: 520,
            style: { fill: '#101c2d', fillOpacity: .18, stroke: '#67e8f9' }, label: { text: 'Leadership' },
            layer_index: 0, lift: 0, locked: false, hidden: false,
            payload: { orgChart: true, orgChartId: ids.chart }, sort_order: 0,
          } },
          role(ids.manager, 'Manager', 110, 1), role(ids.report, 'Direct report', 330, 2),
          { entity: 'edge', action: 'create', id: ids.edge, data: {
            source_node_id: ids.manager, target_node_id: ids.report,
            source: { port: 'bottom', offset: .5 }, target: { port: 'top', offset: .5 },
            waypoints: [], routing: 'smoothstep', style: { orgChartReporting: true, stroke: '#64748b' },
            label: '', directed: true, rewirable: true, sort_order: 3,
          } },
        ],
      }),
    })
    return { boardId: board.id as string, projectId, token, ids }
  }, { projectId: projectId! })

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()
    await page.getByRole('button', { name: 'Fit' }).click()
    const canvas = page.locator('.canvas-surface canvas')
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-edge-count') || 0)).toBe(1)
    const bounds = await canvas.boundingBox()
    const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number, y: number }>
    const manager = centers[fixture.ids.manager]
    const report = centers[fixture.ids.report]
    await page.mouse.click(bounds!.x + (manager.x + report.x) / 2, bounds!.y + (manager.y + report.y) / 2)
    await expect(page.getByText('Reporting line', { exact: true })).toBeVisible()
    await page.getByRole('button', { name: 'Edit connector label' }).click()
    await page.getByLabel('Edge label').fill('Reports to')
    await expect(page.locator('.sync-status')).toContainText('saved')
    await expect.poll(async () => (await boardSnapshot(page, fixture.boardId, fixture.token)).edges[0]?.label).toBe('Reports to')
    await page.mouse.click(bounds!.x + (manager.x + report.x) / 2, bounds!.y + (manager.y + report.y) / 2, { button: 'right' })
    const menu = page.locator('.canvas-context-menu')
    await expect(menu.getByText('Connector route', { exact: true })).toBeVisible()
    await expect(menu.getByText('Organisation chart', { exact: true })).toHaveCount(0)
    await page.keyboard.press('Escape')

    const screenScale = Math.abs(report.y - manager.y) / 220
    const sourceBottom = { x: manager.x, y: manager.y + 46 * screenScale }
    const sourceRight = { x: manager.x + 84 * screenScale, y: manager.y }
    await page.mouse.move(bounds!.x + sourceBottom.x, bounds!.y + sourceBottom.y + 10)
    await page.mouse.down()
    await page.mouse.move(bounds!.x + sourceRight.x, bounds!.y + sourceRight.y, { steps: 8 })
    await expect.poll(() => canvas.getAttribute('data-connector-preview-active')).toBe('true')
    await page.mouse.up()
    await expect.poll(async () => (await boardSnapshot(page, fixture.boardId, fixture.token)).edges[0].source).toMatchObject({ port: 'right', offset: 0.5 })

    await page.mouse.move(bounds!.x + sourceRight.x + 10, bounds!.y + sourceRight.y)
    await page.mouse.down()
    await page.mouse.move(bounds!.x + sourceBottom.x, bounds!.y + sourceBottom.y, { steps: 8 })
    await expect.poll(() => canvas.getAttribute('data-connector-preview-active')).toBe('true')
    await page.mouse.up()
    await expect.poll(async () => (await boardSnapshot(page, fixture.boardId, fixture.token)).edges[0].source).toMatchObject({ port: 'bottom', offset: 0.5 })
  } finally {
    await page.request.delete(`/api/v1/boards/${fixture.boardId}`, {
      headers: { Authorization: `Bearer ${fixture.token}` },
    }).catch(() => undefined)
    await context.close()
  }
})
