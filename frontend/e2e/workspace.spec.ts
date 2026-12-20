import { expect, test, type BrowserContext, type Locator, type Page } from '@playwright/test'
import { readFile, writeFile } from 'node:fs/promises'
import { unzipSync, strFromU8 } from 'fflate'
import { CANVAS_SCENE_BUDGET } from '../src/canvas/engine/sceneBudget'

async function loginAndOpen(context: BrowserContext): Promise<Page> {
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  const loginResponse = page.waitForResponse((response) => response.request().method() === 'POST'
    && new URL(response.url()).pathname === '/api/v1/auth/login')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  const login = await (await loginResponse).json() as { access_token?: string }
  if (login.access_token) await page.evaluate((token) => sessionStorage.setItem('costruct-token', token), login.access_token)
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await expect(page.getByRole('heading', { name: 'Your projects' })).toBeVisible()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().getByRole('button', { name: 'Open project' }).click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  // Every workspace regression starts from the seeded timeline board. Other
  // suites intentionally create durable boards, so "most recently updated"
  // is not a stable cross-file test precondition.
  await openProjectBoardByName(page, 'Delivery board')
  const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
  if (await switchTo2D.isVisible()) await switchTo2D.click()
  return page
}

test('opens the model explorer from the compact action and a board context menu', async ({ browser }) => {
  const context = await browser.newContext()
  try {
    const page = await loginAndOpen(context)
    await page.getByRole('button', { name: 'Open project explorer' }).click()
    const explorer = page.getByRole('complementary', { name: 'Project explorer' })

    await expect(explorer.locator('.workspace-navigation-explore-model')).toHaveCount(0)
    await explorer.getByRole('button', { name: 'Explore model relationships' }).click()
    await expect(page.getByRole('dialog', { name: 'Explore model' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Filters' })).toHaveAttribute('aria-expanded', 'false')
    await page.getByRole('button', { name: 'Close model explorer' }).click()

    const boardsSection = explorer.getByRole('button', { name: /Boards/ })
    if (await boardsSection.getAttribute('aria-expanded') !== 'true') await boardsSection.click()
    const board = explorer.locator('.workspace-navigation-board-row').filter({ hasText: 'Delivery board' }).first()
    await board.click({ button: 'right' })
    await page.getByRole('menu', { name: 'Delivery board actions' }).getByRole('menuitem', { name: 'Explore board relationships' }).click()

    const dialog = page.getByRole('dialog', { name: 'Explore model' })
    await expect(dialog).toBeVisible()
    await expect(dialog.getByText(/Board scope:/)).toContainText('Delivery board')
    await expect(page).toHaveURL(/exploreBoard=/)
  } finally {
    await context.close()
  }
})

test('folder right-click Delete offers both choices for Boards and Items', async ({ browser }) => {
  const context = await browser.newContext()
  try {
    const page = await loginAndOpen(context)
    const suffix = Date.now()
    const boardName = `Delete board folder ${suffix}`
    const itemName = `Delete item folder ${suffix}`
    await page.getByRole('button', { name: 'Open project explorer' }).click()
    const explorer = page.getByRole('complementary', { name: 'Project explorer' })

    await explorer.getByRole('button', { name: /Boards/ }).click({ button: 'right' })
    await page.getByRole('menu', { name: 'Boards actions' }).getByRole('menuitem', { name: 'Add New Folder' }).click()
    await page.getByLabel('Folder name').fill(boardName)
    await page.getByRole('button', { name: 'Create folder' }).click()
    await explorer.getByTestId('board-folder').filter({ hasText: boardName }).click({ button: 'right' })
    await page.getByRole('menu', { name: `${boardName} actions` }).getByRole('menuitem', { name: 'Delete' }).click()
    const boardDialog = page.getByRole('dialog', { name: `Delete “${boardName}”?` })
    await expect(boardDialog.getByRole('button', { name: 'Delete folder only', exact: true })).toBeVisible()
    await expect(boardDialog.getByRole('button', { name: 'Delete folder and contents', exact: true })).toBeVisible()
    await boardDialog.getByRole('button', { name: 'Delete folder only', exact: true }).click()
    await expect(explorer.getByTestId('board-folder').filter({ hasText: boardName })).toHaveCount(0)

    await explorer.getByRole('button', { name: /Items/ }).click()
    await explorer.getByRole('button', { name: 'New item folder' }).click()
    await page.getByLabel('Folder name').fill(itemName)
    await page.getByRole('button', { name: 'Create folder' }).click()
    await explorer.getByRole('button', { name: new RegExp(`^${itemName},`) }).click({ button: 'right' })
    await page.getByRole('menu', { name: `${itemName} actions` }).getByRole('menuitem', { name: 'Delete' }).click()
    const itemDialog = page.getByRole('dialog', { name: `Delete “${itemName}”?` })
    await expect(itemDialog.getByRole('button', { name: 'Delete folder only', exact: true })).toBeVisible()
    await expect(itemDialog.getByRole('button', { name: 'Delete folder and contents', exact: true })).toBeVisible()
    await itemDialog.getByRole('button', { name: 'Delete folder and contents', exact: true }).click()
    await expect(explorer.getByRole('button', { name: new RegExp(`^${itemName},`) })).toHaveCount(0)
  } finally {
    await context.close()
  }
})

async function openProjectBoardByName(page: Page, name: string) {
  const route = page.url().match(/\/projects\/([^/]+)\/boards\//)
  expect(route).not.toBeNull()
  const board = await page.evaluate(async ({ projectId, name }) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const response = await fetch(`/api/v1/projects/${projectId}/boards`, {
      // Current authentication is an HttpOnly session cookie. Retain the
      // bearer fallback for older test environments, but never send an empty
      // Authorization header because it overrides the valid cookie session.
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    })
    if (!response.ok) throw new Error(`Board list failed: ${response.status}`)
    const boards = await response.json() as Array<{ id: string, name: string }>
    return boards.find((candidate) => candidate.name === name) || null
  }, { projectId: route![1], name })
  expect(board, `Expected project board ${name}`).not.toBeNull()
  await page.goto(`/projects/${route![1]}/boards/${board!.id}`)
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
}

async function restoreBoardRecency(page: Page, boardId: string) {
  const statuses = await page.evaluate(async (boardId) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const snapshotResponse = await fetch(`/api/v1/boards/${boardId}/snapshot`, {
      headers: { Authorization: `Bearer ${token}` },
    })
    if (!snapshotResponse.ok) return [snapshotResponse.status]
    const snapshot = await snapshotResponse.json()
    const patchName = async (name: string) => (await fetch(`/api/v1/boards/${boardId}`, {
      method: 'PATCH',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    })).status
    const originalName = String(snapshot.board.name)
    return [await patchName(`${originalName} (recency refresh)`), await patchName(originalName)]
  }, boardId)
  expect(statuses).toEqual([200, 200])
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  await page.goto(`/projects/${projectId}/boards/${boardId}`)
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
}

async function fittedTimelineGeometry(page: Page) {
  await page.getByRole('button', { name: 'Fit' }).click()
  await page.waitForTimeout(650)
  await expect(page.locator('.sync-status')).toContainText('saved')
  const table = page.locator('.timeline-object-table')
  const box = await table.boundingBox()
  expect(box).not.toBeNull()
  const unscaledWidth = await table.evaluate((element) => (element as HTMLElement).offsetWidth)
  const scale = box!.width / unscaledWidth
  const header = await page.locator('.timeline-object-header').boundingBox()
  expect(header).not.toBeNull()
  return { table, box: box!, scale, chartTop: header!.y }
}

async function nodeDragDiagnostics(canvas: Locator) {
  return canvas.evaluate((element) => {
    const parse = (value: string | undefined) => value ? JSON.parse(value) : null
    return {
      mode: element.dataset.nodeDragMode || 'none',
      nodeId: element.dataset.nodeDragNodeId || '',
      canonicalPosition: parse(element.dataset.nodeDragCanonicalPosition) as { x: number; y: number } | null,
      transientWorldBounds: parse(element.dataset.nodeDragTransientWorldBounds) as { x: number; y: number; width: number; height: number } | null,
      transientScreenBounds: parse(element.dataset.nodeDragTransientScreenBounds) as { x: number; y: number; width: number; height: number } | null,
      liveNodeCount: Number(element.dataset.nodeDragLiveNodeCount || 0),
      livePartCount: Number(element.dataset.nodeDragLivePartCount || 0),
      liveNodePositions: (parse(element.dataset.nodeDragLiveNodePositions) || []) as Array<{ id: string; x: number; y: number }>,
      liveNodeScreenBounds: (parse(element.dataset.nodeDragLiveNodeScreenBounds) || []) as Array<{
        id: string
        bounds: { x: number; y: number; width: number; height: number }
      }>,
      fallbackReason: element.dataset.nodeDragFallbackReason || 'none',
      liveBudget: (parse(element.dataset.nodeDragBudget) || {}) as { maximumNodes?: number; maximumDisplayParts?: number; maximumIncidentEdges?: number },
      selectionReacquired: element.dataset.nodeDragSelectionReacquired === 'true',
      incidentEdgeCount: Number(element.dataset.nodeDragIncidentEdgeCount || 0),
      incidentEdgeRoutes: (parse(element.dataset.nodeDragIncidentEdgeRoutes) || []) as Array<{
        id: string
        points: Array<{ x: number; y: number }>
        bounds: { x: number; y: number; width: number; height: number }
        dashed: boolean
        directed: boolean
        label: string
      }>,
      pausedParticleCount: Number(element.dataset.nodeDragPausedParticleCount || 0),
      particleSamples: (parse(element.dataset.nodeDragParticleSamples) || []) as Array<{
        id: string
        paused: boolean
        phase: number
        positions: Array<{ x: number; y: number }>
      }>,
      fullRenders: Number(element.dataset.fullRenderCount || 0),
      previewFrames: Number(element.dataset.dragPreviewFrameCount || 0),
      previewNodes: Number(element.dataset.dragPreviewNodeCount || 0),
      commits: Number(element.dataset.dragCommitCount || 0),
      presentedFrames: Number(element.dataset.presentedFrameCount || 0),
      animatedEdges: Number(element.dataset.animatedEdgeCount || 0),
      animatedParticles: Number(element.dataset.animatedParticleCount || 0),
    }
  })
}

async function deleteFixtureBoard(
  page: Page,
  context: BrowserContext,
  boardId: string,
  token: string,
  primaryFailure = false,
) {
  let cleanupError: unknown = null
  try {
    if (page.isClosed()) throw new Error('Fixture page was already closed')
    const result = await page.evaluate(async ({ id, accessToken }) => {
      const controller = new AbortController()
      const timeout = window.setTimeout(() => controller.abort(), 2_500)
      const response = await fetch(`/api/v1/boards/${id}`, {
        method: 'DELETE', headers: { Authorization: `Bearer ${accessToken}` }, signal: controller.signal,
      })
      window.clearTimeout(timeout)
      return { ok: response.ok, status: response.status }
    }, { id: boardId, accessToken: token })
    if (!result.ok) cleanupError = new Error(`Fixture board cleanup returned HTTP ${result.status}`)
  } catch (error) {
    cleanupError = error
  } finally {
    await Promise.race([
      context.close().catch(() => undefined),
      new Promise<undefined>((resolve) => setTimeout(resolve, 2_500)),
    ])
  }
  if (cleanupError && !primaryFailure) throw cleanupError
}

type BpmnFixtureNodeState = {
  x: number
  y: number
  width: number
  height: number
  sortOrder: number
  revision: number
  parentId: string | null
}

async function bpmnStickyLaneHeaders(canvas: Locator) {
  return canvas.evaluate((element) => JSON.parse(element.dataset.bpmnStickyLaneHeaders || '[]') as Array<{
    id: string
    label: string
    minX: number
    minY: number
    maxX: number
    maxY: number
  }>)
}

async function bpmnNodeCenters(canvas: Locator) {
  return canvas.evaluate((element) => JSON.parse(element.dataset.bpmnNodeCenters || '{}') as Record<
    string,
    { x: number; y: number; visible: boolean }
  >)
}

async function readBpmnFixtureSnapshot(page: Page, boardId: string, token: string, nodeIds: string[]) {
  return page.evaluate(async ({ fixtureBoardId, accessToken, ids }) => {
    const response = await fetch(`/api/v1/boards/${fixtureBoardId}/snapshot`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    })
    if (!response.ok) throw new Error(`Snapshot read failed: ${response.status}`)
    const snapshot = await response.json() as {
      board: { revision: number }
      nodes: Array<{
        id: string
        x: number
        y: number
        width: number
        height: number
        sort_order: number
        revision: number
        parent_node_id: string | null
      }>
    }
    return {
      boardRevision: snapshot.board.revision,
      nodes: Object.fromEntries(ids.map((id) => {
        const node = snapshot.nodes.find((candidate) => candidate.id === id)
        return [id, node ? {
          x: node.x,
          y: node.y,
          width: node.width,
          height: node.height,
          sortOrder: node.sort_order,
          revision: node.revision,
          parentId: node.parent_node_id,
        } : null]
      })) as Record<string, BpmnFixtureNodeState | null>,
    }
  }, { fixtureBoardId: boardId, accessToken: token, ids: nodeIds })
}

async function createBpmnStructuralFixture(page: Page, projectId: string, name: string) {
  return page.evaluate(async ({ fixtureProjectId, fixtureName }) => {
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
      method: 'POST', body: JSON.stringify({ project_id: fixtureProjectId, name: fixtureName }),
    })
    const ids = {
      process: crypto.randomUUID(),
      processLaneOne: crypto.randomUUID(), processLaneTwo: crypto.randomUUID(), processLaneThree: crypto.randomUUID(),
      processTaskOne: crypto.randomUUID(), processTaskTwo: crypto.randomUUID(), processTaskThree: crypto.randomUUID(),
      externalTask: crypto.randomUUID(),
      pool: crypto.randomUUID(),
      poolLaneOne: crypto.randomUUID(), poolLaneTwo: crypto.randomUUID(),
      poolTaskOne: crypto.randomUUID(), poolTaskTwo: crypto.randomUUID(),
      processInternalEdge: crypto.randomUUID(), processBoundaryEdge: crypto.randomUUID(), poolInternalEdge: crypto.randomUUID(),
    }
    const common = { layer_index: 0, locked: false, hidden: false }
    const structuralStyle = { fill: '#09111f', stroke: '#94a3b8', textColor: '#e9e3d6', headerFill: '#15130e' }
    const taskStyle = { fill: '#ffffff', stroke: '#2647ff', textColor: '#15130e', headerFill: '#15130e' }
    const structural = (
      id: string,
      node_type: 'bpmnContainer' | 'bpmnPool' | 'bpmnLane',
      label: string,
      x: number,
      y: number,
      width: number,
      height: number,
      parent_node_id: string | null,
      processId: string,
      sort_order: number,
    ) => ({
      id, node_type, x, y, width, height, lift: node_type === 'bpmnContainer' ? -3 : node_type === 'bpmnPool' ? -2 : -1,
      style: structuralStyle, label: { text: label, anchor: 'header', fontSize: node_type === 'bpmnLane' ? 18 : 16 },
      parent_node_id, payload: {
        bpmn_kind: node_type === 'bpmnContainer' ? 'container' : node_type === 'bpmnPool' ? 'pool' : 'lane',
        ...(processId ? { bpmn_process_container_id: processId } : {}),
      },
      sort_order, ...common,
    })
    const task = (
      id: string,
      label: string,
      x: number,
      y: number,
      parent_node_id: string | null,
      processId: string,
      laneId: string | null,
      sort_order: number,
    ) => ({
      id, node_type: 'bpmnTask', x, y, width: 140, height: 80, lift: 0,
      style: taskStyle, label: { text: label, anchor: 'inside', fontSize: 14 }, parent_node_id,
      payload: {
        bpmn_kind: 'task',
        ...(processId ? { bpmn_process_container_id: processId } : {}),
        ...(laneId ? { bpmn_lane_id: laneId } : {}),
      },
      sort_order, ...common,
    })
    const nodes = [
      structural(ids.process, 'bpmnContainer', 'Claims process', -520, -300, 720, 546, null, ids.process, 0),
      structural(ids.processLaneOne, 'bpmnLane', 'Intake lane', -504, -252, 688, 150, ids.process, ids.process, 1),
      structural(ids.processLaneTwo, 'bpmnLane', 'Review lane', -504, -86, 688, 150, ids.process, ids.process, 2),
      structural(ids.processLaneThree, 'bpmnLane', 'Approval lane', -504, 80, 688, 150, ids.process, ids.process, 3),
      task(ids.processTaskOne, 'Capture claim', -365, -217, ids.processLaneOne, ids.process, ids.processLaneOne, 4),
      task(ids.processTaskTwo, 'Review claim', -345, -51, ids.processLaneTwo, ids.process, ids.processLaneTwo, 5),
      task(ids.processTaskThree, 'Approve claim', -325, 115, ids.processLaneThree, ids.process, ids.processLaneThree, 6),
      task(ids.externalTask, 'External boundary target', 1_020, 110, null, ids.process, null, 7),
      structural(ids.pool, 'bpmnPool', 'Carrier pool', 260, -300, 650, 380, null, '', 8),
      structural(ids.poolLaneOne, 'bpmnLane', 'Carrier intake', 276, -252, 618, 150, ids.pool, '', 9),
      structural(ids.poolLaneTwo, 'bpmnLane', 'Carrier response', 276, -86, 618, 150, ids.pool, '', 10),
      task(ids.poolTaskOne, 'Receive request', 415, -217, ids.poolLaneOne, '', ids.poolLaneOne, 11),
      task(ids.poolTaskTwo, 'Return response', 435, -51, ids.poolLaneTwo, '', ids.poolLaneTwo, 12),
    ]
    const edges = [
      {
        id: ids.processInternalEdge, source: ids.processTaskOne, target: ids.processTaskTwo,
        sourcePort: 'bottom', targetPort: 'top', label: 'Internal process route', lineStyle: 'solid',
      },
      {
        id: ids.processBoundaryEdge, source: ids.processTaskThree, target: ids.externalTask,
        sourcePort: 'right', targetPort: 'left', label: 'Boundary process route', lineStyle: 'dashed',
      },
      {
        id: ids.poolInternalEdge, source: ids.poolTaskOne, target: ids.poolTaskTwo,
        sourcePort: 'bottom', targetPort: 'top', label: 'Internal pool route', lineStyle: 'solid',
      },
    ]
    const result = await request(`/boards/${board.id}/operations`, {
      method: 'POST', body: JSON.stringify({
        clientRequestId: `bpmn-structural-${crypto.randomUUID()}`,
        baseRevision: Number(board.revision) || 0,
        operations: [
          ...nodes.map(({ id, ...data }) => ({ entity: 'node', action: 'create', id, data })),
          ...edges.map((edge, index) => ({
            entity: 'edge', action: 'create', id: edge.id, data: {
              source_node_id: edge.source, target_node_id: edge.target,
              source: { port: edge.sourcePort }, target: { port: edge.targetPort }, waypoints: [],
              routing: 'smoothstep',
              style: {
                stroke: '#e9e3d6', width: 2, animated: false, lineStyle: edge.lineStyle,
                bpmnFlow: true,
                bpmnFlowKind: edge.id === ids.processBoundaryEdge ? 'message' : 'sequence',
              },
              label: edge.label, directed: true, rewirable: true, sort_order: nodes.length + index,
            },
          })),
        ],
      }),
    })
    return {
      boardId: board.id as string,
      projectId: fixtureProjectId,
      token,
      revision: Number(result.revision),
      ids,
      nodeCount: nodes.length,
      edgeCount: edges.length,
      canonical: Object.fromEntries(nodes.map((node) => [node.id, {
        x: node.x,
        y: node.y,
        width: node.width,
        height: node.height,
        sortOrder: node.sort_order,
        parentId: node.parent_node_id,
      }])),
    }
  }, { fixtureProjectId: projectId, fixtureName: name })
}

async function readBoardSnapshot(page: Page, boardId: string, token: string) {
  const response = await page.request.get(`/api/v1/boards/${boardId}/snapshot`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!response.ok()) throw new Error(`Board snapshot failed (${response.status()}): ${await response.text()}`)
  return response.json() as Promise<{
    board: { id: string, revision: number, name: string }
    nodes: Array<{
      id: string
      node_type: string
      parent_node_id: string | null
      x: number
      y: number
      width: number
      height: number
      style: Record<string, unknown>
      label: { text?: string }
      payload: Record<string, unknown>
    }>
    edges: Array<{
      id: string
      source_node_id: string
      target_node_id: string
      source: { port?: string, x?: number, y?: number }
      target: { port?: string, x?: number, y?: number }
      routing: string
      waypoints: Array<{ x: number, y: number }>
      style: Record<string, unknown>
    }>
    bpmnDefinitions: Array<{
      id: string
      processModelObjectId: string
      canonicalXml: string
      validationReport: Record<string, any>
      validatedVersionId: string | null
    }>
  }>
}

test('opening a semantic hierarchy board twice does not save it', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async (projectId) => {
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
    const suffix = crypto.randomUUID().slice(0, 8)
    const board = await request('/boards', {
      method: 'POST', body: JSON.stringify({ project_id: projectId, name: `Open twice fixture ${suffix}` }),
    })
    const modelObjects = await Promise.all(['Service group', 'Service one', 'Service two'].map((name) => (
      request(`/projects/${projectId}/model-objects`, {
        method: 'POST', body: JSON.stringify({
          name: `${name} ${suffix}`, object_type: 'item', icon: 'S', node_shape: 'rounded_rectangle',
          fill_color: '#132238', border_color: '#38bdf8', text_color: '#f8fafc',
        }),
      })
    )))
    const parentId = crypto.randomUUID()
    const node = (
      id: string,
      modelObject: { id: string; name: string; object_type: string },
      x: number,
      parentNodeId: string | null,
      nodeType: string,
      lift: number,
    ) => ({
      entity: 'node', action: 'create', id, data: {
        model_object_id: modelObject.id, node_type: nodeType, x, y: parentNodeId ? 140 : 60,
        width: parentNodeId ? 180 : 600, height: parentNodeId ? 100 : 260,
        style: { fill: '#132238', stroke: '#38bdf8', textColor: '#f8fafc' },
        label: { text: modelObject.name, anchor: 'center', fontSize: 14, rotation: 0 },
        layer_index: 0, lift, parent_node_id: parentNodeId, locked: false, hidden: false,
        payload: { modelObjectReference: true, modelObjectType: modelObject.object_type },
        sort_order: x,
      },
    })
    const operationResult = await request(`/boards/${board.id}/operations`, {
      method: 'POST', body: JSON.stringify({
        clientRequestId: crypto.randomUUID(), baseRevision: board.revision,
        operations: [
          node(parentId, modelObjects[0], 80, null, 'container', -1),
          node(crypto.randomUUID(), modelObjects[1], 120, parentId, 'rect', 0),
          node(crypto.randomUUID(), modelObjects[2], 340, parentId, 'rect', 0),
        ],
      }),
    })
    return {
      token,
      boardId: board.id as string,
      revision: Number(operationResult.revision),
      parentId,
      modelObjectIds: modelObjects.map((item) => item.id as string),
    }
  }, projectId!)

  let completed = false
  try {
    await page.goto(`/projects/${projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    await page.waitForTimeout(1_000)
    const firstOpen = await readBoardSnapshot(page, fixture.boardId, fixture.token)
    expect(firstOpen.board.revision).toBe(fixture.revision)
    expect(firstOpen.nodes.find((node) => node.id === fixture.parentId)?.payload.visualGroup).toBeUndefined()

    await openProjectBoardByName(page, 'Delivery board')
    await page.goto(`/projects/${projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    await page.waitForTimeout(1_000)
    const secondOpen = await readBoardSnapshot(page, fixture.boardId, fixture.token)
    expect(secondOpen.board.revision).toBe(fixture.revision)
    expect(secondOpen).toEqual(firstOpen)
    completed = true
  } finally {
    await page.evaluate(async ({ projectId, token, ids }) => {
      await Promise.all(ids.map((id) => fetch(`/api/v1/projects/${projectId}/model-objects/${id}`, {
        method: 'DELETE', headers: { Authorization: `Bearer ${token}` },
      })))
    }, { projectId: projectId!, token: fixture.token, ids: fixture.modelObjectIds }).catch(() => undefined)
    await deleteFixtureBoard(page, context, fixture.boardId, fixture.token, !completed)
  }
})

async function installMockAIProviderJourney(page: Page, projectId: string, boardId: string, token: string) {
  const pizzaRefundXml = await readFile(new URL('./fixtures/pizza-refund.bpmn', import.meta.url), 'utf8')
  const now = '2026-08-23T10:00:00Z'
  const conversationId = 'conversation-mock-provider-e2e'
  const runMutations = new Map<string, { nodeIds: string[], edgeIds: string[] }>()
  let pizzaRefundImport: Record<string, any> | null = null
  let messageSequence = 0
  let agentSequence = 0

  const conversation: Record<string, any> = {
    id: conversationId,
    project_id: projectId,
    created_by_id: 'user-e2e',
    active_board_id: boardId,
    title: 'Mock provider browser journey',
    mode: 'plan',
    provider: 'openai',
    model_name: 'gpt-5.6-terra',
    reasoning_effort: 'medium',
    goal: null,
    context: {},
    selected_skill_ids: [],
    message_count: 0,
    last_message_preview: '',
    has_active_run: false,
    messages_has_more: false,
    messages: [],
    uploads: [],
    created_at: now,
    updated_at: now,
  }

  const makeRun = (id: string, mode: 'plan' | 'agent', proposal: Record<string, any> | null = null) => ({
    id,
    project_id: projectId,
    created_by_id: 'user-e2e',
    conversation_id: conversationId,
    goal_id: null,
    base_version_id: `base-${id}`,
    title: mode === 'plan' ? 'Plan canvas architecture' : 'Apply canvas architecture',
    instructions: mode === 'plan' ? 'Plan only.' : 'Apply automatically.',
    status: 'completed',
    provider: 'mock',
    model_name: 'mock-provider',
    reasoning_effort: 'medium',
    worker_id: 'mock-browser-worker',
    attempt: 1,
    max_attempts: 1,
    credit_budget: 6,
    credits_consumed: 1,
    credits_reserved: 0,
    input_tokens: 40,
    output_tokens: 80,
    cached_input_tokens: 0,
    progress: 100,
    checkpoint: { chat_mode: mode, context: { ...conversation.context } },
    result: proposal ? { applied_version_id: proposal.result?.applied_version_id || `version-${id}` } : {},
    error: '',
    proposal_id: proposal?.id || null,
    proposal,
    lease_expires_at: null,
    started_at: now,
    finished_at: now,
    created_at: now,
    updated_at: now,
  })

  const addMessage = (value: Record<string, any>) => {
    messageSequence += 1
    conversation.messages.push({
      id: `mock-message-${messageSequence}`,
      clarification: null,
      plan: null,
      attachment_ids: [],
      agent_run_id: value.agent_run?.id || null,
      agent_run: null,
      created_at: now,
      status: 'complete',
      ...value,
    })
    conversation.message_count = conversation.messages.length
    conversation.last_message_preview = value.content || ''
  }

  const applyCanvasMutation = async (runId: string, suffix: string, labels?: [string, string, string]) => {
    const snapshot = await readBoardSnapshot(page, boardId, token)
    const nodeIds = [crypto.randomUUID(), crypto.randomUUID(), crypto.randomUUID()]
    const edgeIds = [crypto.randomUUID(), crypto.randomUUID()]
    const originX = 1_800 + agentSequence * 620
    const geometry = [
      { x: originX, y: 120, width: 180, height: 100, label: labels?.[0] || `${suffix} Web App` },
      { x: originX + 260, y: 300, width: 180, height: 100, label: labels?.[1] || `${suffix} Ordering API` },
      { x: originX + 520, y: 120, width: 180, height: 100, label: labels?.[2] || `${suffix} Orders Store` },
    ]
    const nodeOperations = geometry.map((item, index) => ({
      entity: 'node', action: 'create', id: nodeIds[index], data: {
        node_type: 'rect', x: item.x, y: item.y, width: item.width, height: item.height,
        style: { fill: '#142337', stroke: '#57d7ed', textColor: '#eef8ff' },
        label: { text: item.label, anchor: 'inside', fontSize: 14 }, layer_index: 0, lift: 0,
        parent_node_id: null, locked: false, hidden: false,
        payload: { specialistDomain: 'generic_canvas', mockProviderJourney: true, runId },
        sort_order: snapshot.nodes.length + index,
      },
    }))
    const edgeOperations = edgeIds.map((id, index) => {
      const source = geometry[index]
      const target = geometry[index + 1]
      const middleX = (source.x + source.width + target.x) / 2
      return {
        entity: 'edge', action: 'create', id, data: {
          source_node_id: nodeIds[index], target_node_id: nodeIds[index + 1],
          source: { port: 'right' }, target: { port: 'left' }, routing: 'smoothstep',
          waypoints: [
            { x: source.x + source.width, y: source.y + source.height / 2 },
            { x: middleX, y: source.y + source.height / 2 },
            { x: middleX, y: target.y + target.height / 2 },
            { x: target.x, y: target.y + target.height / 2 },
          ],
          style: { stroke: '#57d7ed', specialistDomain: 'generic_canvas', mockProviderJourney: true },
          label: index ? 'persists' : 'calls', directed: true, rewirable: true,
          sort_order: snapshot.edges.length + index,
        },
      }
    })
    const response = await page.request.post(`/api/v1/boards/${boardId}/operations`, {
      headers: { Authorization: `Bearer ${token}` },
      data: {
        clientRequestId: `mock-provider-create-${crypto.randomUUID()}`,
        baseRevision: snapshot.board.revision,
        operations: [...nodeOperations, ...edgeOperations],
      },
    })
    if (!response.ok()) throw new Error(`Mock Agent canvas apply failed (${response.status()}): ${await response.text()}`)
    runMutations.set(runId, { nodeIds, edgeIds })
    return { nodeIds, edgeIds, geometry }
  }

  const applyPizzaRefundBpmn = async () => {
    const snapshot = await readBoardSnapshot(page, boardId, token)
    const response = await page.request.post(`/api/v1/projects/${projectId}/bpmn/import/commit`, {
      headers: { Authorization: `Bearer ${token}` },
      data: {
        xml: pizzaRefundXml,
        destination: {
          kind: 'current_board',
          board_id: boardId,
          expected_board_revision: snapshot.board.revision,
        },
        target: { kind: 'new_process' },
      },
    })
    if (!response.ok()) throw new Error(`Pizza refund BPMN apply failed (${response.status()}): ${await response.text()}`)
    pizzaRefundImport = await response.json() as Record<string, any>
    return pizzaRefundImport
  }

  const undoCanvasMutation = async (runId: string) => {
    const mutation = runMutations.get(runId)
    if (!mutation) throw new Error(`No mock mutation is recorded for ${runId}`)
    const snapshot = await readBoardSnapshot(page, boardId, token)
    const response = await page.request.post(`/api/v1/boards/${boardId}/operations`, {
      headers: { Authorization: `Bearer ${token}` },
      data: {
        clientRequestId: `mock-provider-undo-${crypto.randomUUID()}`,
        baseRevision: snapshot.board.revision,
        operations: [
          ...mutation.edgeIds.map((id) => ({ entity: 'edge', action: 'delete', id, data: {} })),
          ...mutation.nodeIds.map((id) => ({ entity: 'node', action: 'delete', id, data: {} })),
        ],
      },
    })
    if (!response.ok()) throw new Error(`Mock Agent canvas undo failed (${response.status()}): ${await response.text()}`)
    const assistant = conversation.messages.find((message: Record<string, any>) => message.agent_run?.id === runId)
    if (assistant?.agent_run) assistant.agent_run.result = { ...assistant.agent_run.result, undone_at: now }
    runMutations.delete(runId)
    return assistant?.agent_run
  }

  await page.route(`**/api/v1/projects/${projectId}/ai/configuration`, (route) => route.fulfill({ json: {
    id: 'config-mock-provider', project_id: projectId, is_enabled: true, project_enabled: true, platform_enabled: true,
    default_mode: 'plan', allowed_modes: ['advisor', 'plan', 'agent', 'goal'], max_credit_budget: 6, project_max_credit_budget: 6,
    system_instructions: '', provider: 'openai', model_name: 'gpt-5.6-terra', allow_file_uploads: false,
    billing: { organization_id: 'organization-e2e', plan_key: 'pro', credits_remaining: 50, credit_balance_usd: 50, can_manage_billing: true },
    updated_at: now,
  } }))
  await page.route(`**/api/v1/projects/${projectId}/ai/models`, (route) => route.fulfill({ json: {
    available_models: [{
      selection_id: 'openai:gpt-5.6-terra', source: 'platform', provider: 'openai', provider_name: 'OpenAI',
      model_name: 'gpt-5.6-terra', name: 'GPT-5.6 Terra', short_name: 'GPT-5.6 Terra', is_default: true,
      supported_reasoning_efforts: ['low', 'medium', 'high'], default_reasoning_effort: 'medium', capability_source: 'mock-browser',
    }],
    default_model: { source: 'platform', provider: 'openai', model_name: 'gpt-5.6-terra', reasoning_effort: 'medium' },
    restriction: { restricted_to_platform_models: true },
  } }))
  await page.route(`**/api/v1/projects/${projectId}/ai/skills*`, (route) => route.fulfill({ json: [] }))
  await page.route(`**/api/v1/projects/${projectId}/documents*`, (route) => route.fulfill({ json: [] }))
  await page.route(`**/api/v1/projects/${projectId}/ai/conversations?*`, (route) => route.fulfill({ json: [conversation] }))
  await page.route(`**/api/v1/projects/${projectId}/ai/conversations/${conversationId}?*`, (route) => route.fulfill({ json: conversation }))
  await page.route(`**/api/v1/projects/${projectId}/ai/conversations/${conversationId}`, async (route) => {
    const patch = route.request().postDataJSON() as Record<string, unknown>
    Object.assign(conversation, patch, { updated_at: now })
    await route.fulfill({ json: conversation })
  })
  await page.route(`**/api/v1/projects/${projectId}/ai/conversations/${conversationId}/messages`, async (route) => {
    const request = route.request().postDataJSON() as { content: string }
    addMessage({ role: 'user', content: request.content })
    if (/^did it work\?$/i.test(request.content.trim())) {
      addMessage({
        role: 'assistant',
        content: 'Yes. The preceding change was applied successfully as version version-mock-plan-agent-run.',
        agent_run_id: null,
        agent_run: null,
      })
    } else if (conversation.mode === 'plan') {
      const run = makeRun('mock-plan-run', 'plan')
      addMessage({
        role: 'assistant',
        content: 'A structured implementation plan is ready.',
        plan: {
          title: 'Pizza ordering application architecture',
          objective: 'Create a readable three-part application architecture on the active board.',
          steps: [
            { title: 'Place application components', description: 'Place Web App, Ordering API and Orders Store without overlap.', acceptance_checks: ['Three labelled elements are visible.'] },
            { title: 'Connect the data flow', description: 'Connect the application to the API and data store with elbow routes.', acceptance_checks: ['Two directed connections are visible.'] },
          ],
          dependencies: ['The active canvas remains editable.'],
          risks: ['Existing content must not be moved.'],
          acceptance_criteria: ['The three elements and two connections are persisted.'],
        },
        agent_run_id: run.id,
        agent_run: run,
      })
    } else if (conversation.mode === 'agent') {
      agentSequence += 1
      const runId = request.content === 'Implement the accepted plan.' ? 'mock-plan-agent-run' : `mock-direct-agent-run-${agentSequence}`
      const isPizzaRefund = /pizza shop refund process/i.test(request.content)
      if (isPizzaRefund) {
        const imported = await applyPizzaRefundBpmn()
        const summary = 'Pizza shop refund process applied to the active board'
        const proposal = {
          id: `proposal-${runId}`, project_id: projectId, created_by: { id: 'user-e2e', display_name: 'Demo Planner' },
          agent_run_id: runId, goal_id: null, operation: 'create_bpmn_process_v2', domains: ['bpmn'],
          summary, status: 'applied', decision_comment: 'Applied automatically',
          payload: { operations: [{
            domain: 'bpmn', operation: 'create_bpmn_process_v2', summary,
            payload: { board_id: boardId, definition_id: imported.definition_id, process_id: imported.process_id },
          }] },
          operations: [], validation_reports: [{ valid: true }],
          result: { applied_version_id: imported.current_version_id },
          created_at: now, updated_at: now,
        }
        const run = makeRun(runId, 'agent', proposal)
        addMessage({
          role: 'assistant',
          content: '### Applied\n\n- Customer\n- Customer Service\n- Finance\n- Receive refund request\n- Verify refund eligibility\n- Process customer refund',
          agent_run_id: run.id,
          agent_run: run,
        })
        await route.fulfill({ json: conversation })
        return
      }
      const suffix = request.content === 'Implement the accepted plan.' ? 'Plan' : isPizzaRefund ? 'Pizza refund BPMN' : 'Agent'
      const mutation = await applyCanvasMutation(
        runId,
        suffix,
        isPizzaRefund ? ['Receive refund request', 'Verify refund eligibility', 'Process customer refund'] : undefined,
      )
      const proposal = {
        id: `proposal-${runId}`, project_id: projectId, created_by: { id: 'user-e2e', display_name: 'Demo Planner' },
        agent_run_id: runId, goal_id: null, operation: 'apply_generic_canvas_patch', domains: ['generic_canvas'],
        summary: isPizzaRefund ? 'Pizza shop refund process applied to the active board' : `${suffix} architecture applied to the active board`,
        status: 'applied', decision_comment: 'Applied automatically',
        payload: { operations: [{
          domain: 'generic_canvas', operation: 'apply_generic_canvas_patch',
          summary: isPizzaRefund ? 'Place and connect refund process steps' : 'Place and connect application components',
          payload: {
            board_id: boardId, nodes: mutation.geometry.map((item, index) => ({ key: mutation.nodeIds[index], node_type: 'rect', label: item.label })),
            edges: mutation.edgeIds.map((id, index) => ({ key: id, source_key: mutation.nodeIds[index], target_key: mutation.nodeIds[index + 1], label: index ? 'persists' : 'calls' })),
          },
        }] },
        operations: [], validation_reports: [{ valid: true }], result: { applied_version_id: `version-${runId}` },
        created_at: now, updated_at: now,
      }
      const run = makeRun(runId, 'agent', proposal)
      addMessage({
        role: 'assistant', content: `### Applied\n\n${mutation.geometry.map((item) => `- ${item.label}`).join('\n')}`,
        agent_run_id: run.id, agent_run: run,
      })
    }
    await route.fulfill({ json: conversation })
  })
  await page.route(`**/api/v1/projects/${projectId}/agent-runs/*/undo`, async (route) => {
    const runId = route.request().url().match(/agent-runs\/([^/]+)\/undo/)?.[1] || ''
    const run = await undoCanvasMutation(runId)
    await route.fulfill({ json: run })
  })
  await page.route(`**/api/v1/projects/${projectId}/ai/conversations/${conversationId}/goals`, async (route) => {
    const request = route.request().postDataJSON() as { objective: string, user_credit_cap?: number }
    conversation.goal = {
      id: 'mock-goal-e2e', project_id: projectId, conversation_id: conversationId, creator_id: 'user-e2e',
      status: 'active', objective: request.objective, provider: 'mock', model_name: 'mock-provider', reasoning_effort: conversation.reasoning_effort,
      user_credit_cap: request.user_credit_cap || null, effective_credit_cap: request.user_credit_cap || 6,
      credits_consumed: 1, credits_remaining: (request.user_credit_cap || 6) - 1,
      pre_goal_version_id: 'goal-before', last_project_version_id: 'goal-before', final_version_id: null,
      last_run_id: 'mock-goal-run', review_id: null, lead_review_id: null, lead_reviewer: null,
      step_count: 1, latest_evidence: [{ claim: 'Goal started through the mocked provider boundary.', project_state_ref: `board:${boardId}` }],
      pause_reason: '', can_pause: true, can_resume: false, can_cancel: true, can_undo: false, undo_requires_confirmation: false,
      completed_at: null, cancelled_at: null, undone_at: null, created_at: now, updated_at: now,
    }
    conversation.has_active_run = true
    await route.fulfill({ json: conversation.goal })
  })
  await page.route(`**/api/v1/projects/${projectId}/ai/goals/mock-goal-e2e/*`, async (route) => {
    const action = route.request().url().split('/').pop()
    if (action === 'pause') Object.assign(conversation.goal, { status: 'paused', pause_reason: 'Paused in browser acceptance.', can_pause: false, can_resume: true, can_cancel: true })
    if (action === 'resume') Object.assign(conversation.goal, { status: 'active', pause_reason: '', can_pause: true, can_resume: false, can_cancel: true })
    if (action === 'cancel') Object.assign(conversation.goal, { status: 'cancelled', pause_reason: '', can_pause: false, can_resume: false, can_cancel: false, cancelled_at: now })
    conversation.has_active_run = conversation.goal.status === 'active'
    await route.fulfill({ json: conversation.goal })
  })
  return { conversation, runMutations, getPizzaRefundImport: () => pizzaRefundImport }
}

async function assertStableAIOptionTooltips(page: Page, listbox: Locator, labels: string[]) {
  const panel = page.getByRole('complementary', { name: 'AI assistant' })
  const initialMenu = await listbox.boundingBox()
  const initialPanel = await panel.boundingBox()
  expect(initialMenu).not.toBeNull()
  expect(initialPanel).not.toBeNull()
  for (const label of [...labels, ...labels.slice().reverse()]) {
    await listbox.getByRole('option', { name: label, exact: true }).hover()
    const tooltip = page.getByRole('tooltip')
    await expect(tooltip).toBeVisible()
    await expect(tooltip).toContainText(label)
    await expect(listbox).toBeVisible()
    const menuBox = await listbox.boundingBox()
    const panelBox = await panel.boundingBox()
    expect(menuBox).not.toBeNull()
    expect(panelBox).not.toBeNull()
    expect(menuBox!.width).toBeCloseTo(initialMenu!.width, 1)
    expect(menuBox!.height).toBeCloseTo(initialMenu!.height, 1)
    expect(panelBox!.width).toBeCloseTo(initialPanel!.width, 1)
    expect(panelBox!.height).toBeCloseTo(initialPanel!.height, 1)
  }
}

test('duplicates a complete board from the Explorer context menu without duplicating project items', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const route = page.url().match(/\/projects\/([^/]+)\/boards\/([^/?#]+)/)
  expect(route).not.toBeNull()
  const [, projectId, originalBoardId] = route!

  await page.getByRole('button', { name: 'Open project explorer' }).click()
  const explorer = page.getByRole('complementary', { name: 'Project explorer' })
  const boardsSection = explorer.getByRole('button', { name: /Boards/ })
  if (await boardsSection.getAttribute('aria-expanded') !== 'true') await boardsSection.click()
  const originalRow = explorer.locator('.workspace-navigation-board-row').filter({ hasText: 'Delivery board' }).first()
  await originalRow.click({ button: 'right' })
  const menu = page.getByRole('menu', { name: 'Delivery board actions' })
  await expect(menu.getByRole('menuitem', { name: 'Duplicate' })).toBeVisible()
  await menu.getByRole('menuitem', { name: 'Duplicate' }).click()

  await expect(page).toHaveURL(new RegExp(`/projects/${projectId}/boards/(?!${originalBoardId})[^/]+$`))
  const duplicatedBoardId = page.url().match(/\/boards\/([^/?#]+)/)![1]
  await page.getByRole('button', { name: 'Open project explorer' }).click()
  const duplicatedBoardsSection = explorer.getByRole('button', { name: /Boards/ })
  if (await duplicatedBoardsSection.getAttribute('aria-expanded') !== 'true') await duplicatedBoardsSection.click()
  await expect(explorer.locator('.workspace-navigation-board-row').filter({ hasText: /^Delivery board \(\d+\)/ })).toBeVisible()

  const comparison = await page.evaluate(async ({ originalBoardId, duplicatedBoardId }) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const headers = { Authorization: `Bearer ${token}` }
    const [original, duplicate] = await Promise.all([
      fetch(`/api/v1/boards/${originalBoardId}/snapshot`, { headers }).then((response) => response.json()),
      fetch(`/api/v1/boards/${duplicatedBoardId}/snapshot`, { headers }).then((response) => response.json()),
    ])
    return {
      originalNodeCount: original.nodes.length,
      duplicateNodeCount: duplicate.nodes.length,
      originalEdgeCount: original.edges.length,
      duplicateEdgeCount: duplicate.edges.length,
      originalModelObjectIds: original.nodes.map((node: { model_object_id?: string | null }) => node.model_object_id).filter(Boolean).sort(),
      duplicateModelObjectIds: duplicate.nodes.map((node: { model_object_id?: string | null }) => node.model_object_id).filter(Boolean).sort(),
    }
  }, { originalBoardId, duplicatedBoardId })
  expect(comparison.duplicateNodeCount).toBe(comparison.originalNodeCount)
  expect(comparison.duplicateEdgeCount).toBe(comparison.originalEdgeCount)
  expect(comparison.duplicateModelObjectIds).toEqual(comparison.originalModelObjectIds)

  const deleted = await page.evaluate(async (boardId) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    return (await fetch(`/api/v1/boards/${boardId}`, { method: 'DELETE', headers: { Authorization: `Bearer ${token}` } })).status
  }, duplicatedBoardId)
  expect(deleted).toBe(204)
  await context.close()
})

test('canvas item context actions open the project-wide item editor for items and roles', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async (projectId) => {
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
    const suffix = crypto.randomUUID().slice(0, 8)
    const board = await request('/boards', {
      method: 'POST', body: JSON.stringify({ project_id: projectId, name: `Item context fixture ${suffix}` }),
    })
    const item = await request(`/projects/${projectId}/model-objects`, {
      method: 'POST', body: JSON.stringify({
        name: `System ${suffix}`, object_type: 'item', icon: '◆', node_shape: 'rounded_rectangle',
        fill_color: '#101c2d', border_color: '#67e8f9', text_color: '#e2e8f0',
      }),
    })
    const role = await request(`/projects/${projectId}/model-objects`, {
      method: 'POST', body: JSON.stringify({
        name: `Lead ${suffix}`, object_type: 'role', icon: 'LD', node_shape: 'rounded_rectangle',
        fill_color: '#172033', border_color: '#67e8f9', text_color: '#e2e8f0',
      }),
    })
    const itemNodeIds = [crypto.randomUUID(), crypto.randomUUID()]
    const roleNodeId = crypto.randomUUID()
    const node = (id: string, modelObject: { id: string; name: string; object_type: string; metadata_values: Record<string, string> }, x: number) => ({
      entity: 'node', action: 'create', id, data: {
        model_object_id: modelObject.id, node_type: 'icon', x, y: 120, width: 150, height: 100,
        style: {
          fill: modelObject.metadata_values.node_fill_color,
          stroke: modelObject.metadata_values.node_border_color,
          textColor: modelObject.metadata_values.node_text_color,
        },
        label: { text: modelObject.name, anchor: 'center', fontSize: 14, rotation: 0 },
        layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false,
        payload: {
          icon: modelObject.metadata_values.glyph,
          nodeShape: modelObject.metadata_values.node_shape,
          modelObjectReference: true,
          modelObjectType: modelObject.object_type,
        },
        sort_order: x,
      },
    })
    await request(`/boards/${board.id}/operations`, {
      method: 'POST', body: JSON.stringify({
        clientRequestId: crypto.randomUUID(), baseRevision: board.revision,
        operations: [node(itemNodeIds[0], item, 80), node(itemNodeIds[1], item, 330), node(roleNodeId, role, 580)],
      }),
    })
    return { token, boardId: board.id as string, itemId: item.id as string, roleId: role.id as string, itemNodeIds, roleNodeId }
  }, projectId!)

  try {
    await page.goto(`/projects/${projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const canvas = page.locator('.canvas-surface canvas')
    const bounds = await canvas.boundingBox()
    expect(bounds).not.toBeNull()
    await expect.poll(async () => {
      const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
      return fixture.itemNodeIds.every((id) => Boolean(centers[id])) && Boolean(centers[fixture.roleNodeId])
    }).toBe(true)

    const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
    const roleCenter = centers[fixture.roleNodeId]
    await page.mouse.click(bounds!.x + roleCenter.x, bounds!.y + roleCenter.y, { button: 'right' })
    let menu = page.locator('.canvas-context-menu')
    await expect(menu.getByRole('button', { name: 'Edit item' })).toBeVisible()
    await expect(menu.getByRole('button', { name: 'Edit label' })).toHaveCount(0)
    await menu.getByRole('button', { name: 'Edit item' }).click()
    await expect(page.getByRole('dialog', { name: 'Edit item' }).getByLabel('Item name')).toHaveValue(/Lead /)
    await page.getByRole('button', { name: 'Close edit item' }).click()

    const itemCenter = centers[fixture.itemNodeIds[0]]
    await page.mouse.click(bounds!.x + itemCenter.x, bounds!.y + itemCenter.y, { button: 'right' })
    menu = page.locator('.canvas-context-menu')
    await expect(menu.getByRole('button', { name: 'Edit item' })).toBeVisible()
    await expect(menu.getByRole('button', { name: 'Edit label' })).toHaveCount(0)
    await menu.getByRole('button', { name: 'Edit item' }).click()

    const dialog = page.getByRole('dialog', { name: 'Edit item' })
    await expect(dialog.getByLabel('Item name')).toHaveValue(/System /)
    await expect(dialog.getByLabel('Icon', { exact: true })).toHaveValue('◆')
    await dialog.getByLabel('Item name').fill('Shared platform')
    await dialog.getByLabel('Icon', { exact: true }).fill('★')
    await dialog.getByLabel('Node shape').selectOption('circle')
    await dialog.getByLabel('Node fill color').fill('#112233')
    await dialog.getByLabel('Node border color').fill('#445566')
    await dialog.getByLabel('Icon and label color').fill('#ddeeff')
    await dialog.getByRole('button', { name: 'Save changes' }).click()
    await expect(dialog).toHaveCount(0)

    await expect.poll(async () => page.evaluate(async ({ boardId, token, itemId, itemNodeIds }) => {
      const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
      const snapshot = await response.json() as { nodes: Array<{
        id: string; model_object_id?: string; label: { text?: string }; payload: Record<string, unknown>; style: Record<string, unknown>
      }> }
      const instances = snapshot.nodes.filter((candidate) => itemNodeIds.includes(candidate.id) && candidate.model_object_id === itemId)
      return instances.length === 2 && instances.every((candidate) => (
        candidate.label.text === 'Shared platform'
        && candidate.payload.icon === '★'
        && candidate.payload.nodeShape === 'circle'
        && candidate.style.fill === '#112233'
        && candidate.style.stroke === '#445566'
        && candidate.style.textColor === '#ddeeff'
      ))
    }, fixture)).toBe(true)

  } finally {
    await page.evaluate(async ({ projectId, token, ids }) => {
      await Promise.all(ids.map((id) => fetch(`/api/v1/projects/${projectId}/model-objects/${id}`, {
        method: 'DELETE', headers: { Authorization: `Bearer ${token}` },
      })))
    }, { projectId: projectId!, token: fixture.token, ids: [fixture.itemId, fixture.roleId] }).catch(() => undefined)
    await deleteFixtureBoard(page, context, fixture.boardId, fixture.token)
  }
})

test('places a stock item at the next canvas click and syncs it into Explorer Items', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const canvas = page.locator('.canvas-surface canvas')
  const canvasBox = await canvas.boundingBox()
  expect(canvasBox).not.toBeNull()

  await page.getByRole('button', { name: 'Add element' }).click()
  const catalog = page.getByRole('dialog', { name: 'Add to canvas' })
  await expect(catalog.getByTestId('stock-item-database')).toBeVisible()
  await catalog.getByTestId('stock-item-database').click()
  await expect(page.getByRole('status')).toContainText('Click on canvas to add Database')

  await page.mouse.click(canvasBox!.x + canvasBox!.width - 150, canvasBox!.y + 110)
  await expect(page.getByRole('status')).toHaveCount(0)
  const selection = page.getByRole('toolbar', { name: 'Selected node actions' })
  await expect(selection).toContainText('Database')
  await expect(page.locator('.sync-status')).toContainText('saved')
  await selection.getByRole('button', { name: 'Delete' }).click()
  await expect(page.locator('.sync-status')).toContainText('saved')

  await page.getByRole('button', { name: 'Open project explorer' }).click()
  const explorer = page.getByRole('complementary', { name: 'Project explorer' })
  await expect(explorer.getByRole('button', { name: /Boards/ })).toHaveAttribute('aria-expanded', 'false')
  await expect(explorer.getByRole('button', { name: /Items/ })).toHaveAttribute('aria-expanded', 'false')
  await expect(explorer.getByRole('button', { name: /Databases/ })).toHaveAttribute('aria-expanded', 'false')
  await expect(explorer.getByRole('button', { name: /Project users/ })).toHaveAttribute('aria-expanded', 'false')
  await explorer.getByRole('button', { name: /Items/ }).click()
  await expect(explorer.getByRole('button', { name: /Stock items/ })).toHaveCount(0)
  await expect(explorer.getByRole('button', { name: /Connections/ })).toHaveCount(0)
  await expect(explorer.getByText('Database', { exact: true }).last()).toBeVisible()

  const databaseResource = explorer.locator('.workspace-navigation-item-row button.placeable').filter({ hasText: 'Database' }).last()
  await databaseResource.click()
  await expect(databaseResource).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('status').filter({ hasText: 'Click on canvas to add Database' })).toHaveCount(0)
  await expect(explorer.getByRole('button', { name: 'Add Database to canvas' })).toBeVisible()

  await explorer.getByRole('button', { name: /Boards/ }).click()
  const currentBoardResource = explorer.locator('.workspace-navigation-board-row > button').first()
  await currentBoardResource.click({ modifiers: ['Control'] })
  await expect(currentBoardResource).toHaveAttribute('aria-pressed', 'true')
  await expect(databaseResource).toHaveAttribute('aria-pressed', 'true')
  await expect(explorer.locator('.workspace-navigation-row-add')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(databaseResource).toHaveAttribute('aria-pressed', 'false')

  await explorer.getByRole('button', { name: 'New item folder' }).click()
  await page.getByLabel('Folder name').fill('Delivery items')
  await page.getByRole('button', { name: 'Create folder' }).click()
  await expect(explorer.getByRole('button', { name: /^Delivery items, 0 items/ })).toBeVisible()
  const itemTransfer = await page.evaluateHandle(() => new DataTransfer())
  await databaseResource.dispatchEvent('dragstart', { dataTransfer: itemTransfer })
  await explorer.getByRole('button', { name: /^Delivery items, 0 items/ }).dispatchEvent('dragover', { dataTransfer: itemTransfer })
  await explorer.getByRole('button', { name: /^Delivery items, 0 items/ }).dispatchEvent('drop', { dataTransfer: itemTransfer })
  await databaseResource.dispatchEvent('dragend', { dataTransfer: itemTransfer })
  await expect(explorer.getByRole('button', { name: /^Delivery items, 1 item/ })).toBeVisible()

  await explorer.getByRole('button', { name: 'Rename Delivery items' }).click()
  await page.getByLabel('Folder name').fill('Delivery set')
  await page.getByRole('button', { name: 'Rename folder' }).click()
  await expect(explorer.getByRole('button', { name: /^Delivery set, 1 item/ })).toBeVisible()

  for (const folderName of ['Nested set', 'Archive']) {
    await explorer.getByRole('button', { name: 'New item folder' }).click()
    await page.getByLabel('Folder name').fill(folderName)
    await page.getByRole('button', { name: 'Create folder' }).click()
    await expect(explorer.getByRole('button', { name: new RegExp(`^${folderName}, 0 items`) })).toBeVisible()
  }

  const nestedTransfer = await page.evaluateHandle(() => new DataTransfer())
  await explorer.getByRole('button', { name: /^Nested set, 0 items/ }).dispatchEvent('dragstart', { dataTransfer: nestedTransfer })
  await explorer.getByRole('button', { name: /^Delivery set, 1 item/ }).dispatchEvent('dragover', { dataTransfer: nestedTransfer })
  await explorer.getByRole('button', { name: /^Delivery set, 1 item/ }).dispatchEvent('drop', { dataTransfer: nestedTransfer })
  const deliveryFolder = explorer.getByRole('button', { name: /^Delivery set, 1 item/ }).locator('xpath=ancestor::section[@data-testid="item-folder"][1]')
  await expect(deliveryFolder.getByRole('button', { name: /^Nested set, 0 items/ })).toBeVisible()

  const deliveryTransfer = await page.evaluateHandle(() => new DataTransfer())
  await explorer.getByRole('button', { name: /^Delivery set, 1 item/ }).dispatchEvent('dragstart', { dataTransfer: deliveryTransfer })
  await explorer.getByRole('button', { name: /^Archive, 0 items/ }).dispatchEvent('dragover', { dataTransfer: deliveryTransfer })
  await explorer.getByRole('button', { name: /^Archive, 0 items/ }).dispatchEvent('drop', { dataTransfer: deliveryTransfer })
  const archiveFolder = explorer.getByRole('button', { name: /^Archive, 1 item/ }).locator('xpath=ancestor::section[@data-testid="item-folder"][1]')
  const nestedDeliveryFolder = archiveFolder.getByRole('button', { name: /^Delivery set, 1 item/ }).locator('xpath=ancestor::section[@data-testid="item-folder"][1]')
  await expect(nestedDeliveryFolder.getByRole('button', { name: /^Nested set, 0 items/ })).toBeVisible()

  await archiveFolder.getByRole('button', { name: /^Archive, 1 item/ }).click({ button: 'right' })
  await page.getByRole('menu', { name: 'Archive actions' }).getByRole('menuitem', { name: 'Delete' }).click()
  const deleteArchiveDialog = page.getByRole('dialog', { name: 'Delete “Archive”?' })
  await expect(deleteArchiveDialog.getByRole('button', { name: 'Delete folder only', exact: true })).toBeVisible()
  await expect(deleteArchiveDialog.getByRole('button', { name: 'Delete folder and contents', exact: true })).toBeVisible()
  await deleteArchiveDialog.getByRole('button', { name: 'Delete folder only', exact: true }).click()
  await expect(explorer.getByRole('button', { name: /^Archive,/ })).toHaveCount(0)
  await expect(explorer.getByRole('button', { name: /^Delivery set, 1 item/ })).toBeVisible()
  await expect(explorer.getByRole('button', { name: /^Nested set, 0 items/ })).toBeVisible()

  const databaseItem = explorer.locator('.workspace-navigation-item-row button.placeable').filter({ hasText: 'Database' }).last()
  const dataTransfer = await page.evaluateHandle(() => new DataTransfer())
  await databaseItem.dispatchEvent('dragstart', { dataTransfer })
  await expect(page.locator('main.workspace')).toHaveClass(/workspace--explorer-dragging/)
  await expect(page.locator('.workspace-navigation-scrim')).toHaveCSS('backdrop-filter', 'none')
  await databaseItem.dispatchEvent('dragend', { dataTransfer })
  await expect(page.locator('main.workspace')).not.toHaveClass(/workspace--explorer-dragging/)

  await explorer.getByRole('button', { name: 'Delete Delivery set' }).click()
  await page.getByRole('dialog', { name: 'Delete “Delivery set”?' }).getByRole('button', { name: 'Delete folder and contents', exact: true }).click()
  await expect(explorer.getByRole('button', { name: /^Delivery set,/ })).toHaveCount(0)
  await expect(explorer.getByRole('button', { name: /^Nested set,/ })).toHaveCount(0)
  await expect(explorer.getByText('Database', { exact: true })).toHaveCount(0)
  await explorer.getByRole('button', { name: 'Close project explorer' }).click()

  await context.close()
})

test('uses Costruct editor branding and excludes legacy artwork', async ({ browser }, testInfo) => {
  test.setTimeout(60_000)
  const context = await browser.newContext()
  const page = await loginAndOpen(context)

  await expect(page.getByLabel('co:struct')).toBeVisible()
  await expect(page.getByRole('link', { name: 'Go to all projects' })).toHaveAttribute('href', '/projects')
  await expect(page.getByRole('button', { name: 'Open AI assistant' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Project actions' })).toHaveAttribute('data-tooltip', 'More project actions')
  await page.getByRole('button', { name: 'Project actions' }).click()
  const projectActions = page.getByRole('menu', { name: 'Project actions menu' })
  await expect(projectActions.getByRole('menuitem', { name: 'Versions & dossier' })).toBeVisible()
  await expect(projectActions.getByRole('menuitem', { name: 'My approvals' })).toBeVisible()
  await expect(projectActions.getByRole('menuitem', { name: 'AI workflows & MCP' })).toBeVisible()
  await expect(projectActions.getByRole('menuitem', { name: 'Support' })).toBeVisible()
  await projectActions.getByRole('menuitem', { name: 'My approvals' }).click()
  const governancePanel = page.getByRole('complementary', { name: 'Project version history' })
  await expect(governancePanel.getByRole('tab', { name: /My approvals/ })).toHaveAttribute('aria-selected', 'true')
  await governancePanel.getByRole('button', { name: 'Close version history' }).click()

  await page.getByRole('button', { name: 'Notifications' }).click()
  await expect(page.getByRole('menu', { name: 'Notifications menu' })).toContainText('Canvas saved')
  await page.getByRole('button', { name: 'Notifications' }).click()
  await page.getByRole('button', { name: 'Account menu' }).click()
  const accountMenu = page.getByRole('menu', { name: 'Account menu' })
  await expect(accountMenu).toContainText('Demo Planner')
  await expect(accountMenu.getByRole('menuitem', { name: 'All projects' })).toHaveAttribute('href', '/projects')
  await page.getByRole('button', { name: 'Account menu' }).click()

  const aiRouteIds = page.url().match(/\/projects\/([^/]+)\/boards\/([^/?#]+)/)
  expect(aiRouteIds).not.toBeNull()
  const [aiProjectId, aiBoardId] = [aiRouteIds![1], aiRouteIds![2]]
  const aiConversation = {
    id: 'conversation-e2e', project_id: aiProjectId, created_by_id: 'user-e2e', active_board_id: aiBoardId,
    title: 'Frontend control semantics', mode: 'plan', provider: 'openai', model_name: 'gpt-5.6-terra', reasoning_effort: 'medium',
    context: {}, selected_skill_ids: [], message_count: 0, last_message_preview: '', has_active_run: false,
    messages: [], uploads: [], created_at: '2026-08-23T10:00:00Z', updated_at: '2026-08-23T10:00:00Z',
  }
  await page.route(`**/api/v1/projects/${aiProjectId}/ai/configuration`, (route) => route.fulfill({ json: {
    id: 'config-e2e', project_id: aiProjectId, is_enabled: true, project_enabled: true, platform_enabled: true,
    default_mode: 'plan', allowed_modes: ['advisor', 'plan', 'agent', 'goal'], max_credit_budget: 6, project_max_credit_budget: 6,
    system_instructions: '', provider: 'openai', model_name: 'gpt-5.6-terra', allow_file_uploads: true,
    billing: { organization_id: 'organization-e2e', plan_key: 'pro', credit_limit: null, credits_consumed: 0, credits_reserved: 0, credits_remaining: 50, can_manage_billing: true },
    updated_at: '2026-08-23T10:00:00Z',
  } }))
  await page.route(`**/api/v1/projects/${aiProjectId}/ai/models`, (route) => route.fulfill({ json: {
    available_models: [
      { selection_id: 'openai:gpt-5.6-terra', source: 'platform', provider: 'openai', provider_name: 'OpenAI', model_name: 'gpt-5.6-terra', name: 'GPT-5.6 Terra', short_name: 'GPT-5.6 Terra', is_default: true, supported_reasoning_efforts: ['none', 'low', 'medium', 'high', 'xhigh', 'max'], default_reasoning_effort: 'medium', capability_source: 'e2e-fixture' },
      { selection_id: 'anthropic:claude-sonnet-4-5', source: 'platform', provider: 'anthropic', provider_name: 'Anthropic', model_name: 'claude-sonnet-4-5', name: 'Claude Sonnet 4.5', short_name: 'Claude Sonnet 4.5', is_default: false, supported_reasoning_efforts: ['low', 'high'], default_reasoning_effort: 'high', capability_source: 'e2e-fixture' },
    ],
    default_model: { source: 'platform', provider: 'openai', model_name: 'gpt-5.6-terra', reasoning_effort: 'medium' },
    restriction: { restricted_to_platform_models: true },
  } }))
  await page.route(`**/api/v1/projects/${aiProjectId}/ai/skills*`, (route) => route.fulfill({ json: [] }))
  await page.route(`**/api/v1/projects/${aiProjectId}/documents*`, (route) => route.fulfill({ json: [] }))
  await page.route(`**/api/v1/projects/${aiProjectId}/ai/conversations?*`, (route) => route.fulfill({ json: [aiConversation] }))
  await page.route(`**/api/v1/projects/${aiProjectId}/ai/conversations/${aiConversation.id}?*`, (route) => route.fulfill({ json: aiConversation }))

  await page.getByRole('button', { name: 'Open AI assistant' }).click()
  await expect(page.getByRole('complementary', { name: 'AI assistant' })).toBeVisible()
  await expect(page.getByText('Ready', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Project actions' }).click()
  const actionsAboveAi = page.getByRole('menu', { name: 'Project actions menu' })
  await expect(actionsAboveAi).toBeVisible()
  expect(await actionsAboveAi.evaluate((menu) => {
    const rect = menu.getBoundingClientRect()
    const topmost = document.elementFromPoint(rect.left + 20, rect.top + 20)
    return Boolean(topmost && menu.contains(topmost))
  })).toBe(true)
  await page.getByRole('button', { name: 'Project actions' }).click()
  const modeControl = page.getByRole('button', { name: 'AI chat mode' })
  const modelControl = page.getByRole('button', { name: 'AI model' })
  await expect(modeControl).toContainText('Plan')
  await expect(modeControl).toHaveAttribute('aria-haspopup', 'listbox')
  await expect(modeControl).toHaveAttribute('aria-expanded', 'false')
  await modeControl.click()
  const modeOptions = page.getByRole('listbox', { name: 'AI chat mode options' })
  await expect(modeOptions).toBeVisible()
  await expect(modeOptions.getByRole('option')).toHaveCount(4)
  await expect(modeOptions.getByRole('option', { name: 'Agent' })).toBeVisible()
  await assertStableAIOptionTooltips(page, modeOptions, ['Advisor', 'Plan', 'Agent', 'Goal'])
  await page.keyboard.press('Escape')
  await expect(modeOptions).toHaveCount(0)
  await expect(modelControl).toBeVisible()
  await expect(modelControl).toHaveAttribute('aria-haspopup', 'listbox')
  await expect(page.getByRole('listbox', { name: 'AI model options' })).toHaveCount(0)
  await modelControl.click()
  const modelOptions = page.getByRole('listbox', { name: 'AI model options' })
  await expect(modelOptions.getByRole('option')).toHaveCount(2)
  await expect(modelOptions.getByRole('option', { name: 'OpenAI · GPT-5.6 Terra' })).toHaveAttribute('aria-selected', 'true')
  await page.keyboard.press('Escape')
  const depthControl = page.getByRole('button', { name: 'Depth' })
  await depthControl.click()
  const depthOptions = page.getByRole('listbox', { name: 'Depth options' })
  await expect(depthOptions.getByRole('option')).toHaveCount(6)
  await expect(depthOptions.getByRole('option', { name: 'medium' })).toHaveAttribute('aria-selected', 'true')
  await assertStableAIOptionTooltips(page, depthOptions, ['none', 'medium', 'max'])
  await page.keyboard.press('Escape')
  const aiResize = page.getByRole('separator', { name: 'AI assistant' })
  await expect(aiResize).toHaveAttribute('aria-valuenow', '430')
  await aiResize.press('ArrowLeft')
  await expect(aiResize).toHaveAttribute('aria-valuenow', '446')
  await page.getByRole('button', { name: 'Pin AI assistant' }).click()
  await expect(page.locator('.workspace')).toHaveClass(/workspace--ai-pinned/)
  await expect.poll(() => page.locator('.workspace-content').evaluate((element) => getComputedStyle(element).marginRight)).not.toBe('0px')
  await page.getByRole('button', { name: 'Unpin AI assistant' }).click()
  await expect(page.locator('.workspace')).not.toHaveClass(/workspace--ai-pinned/)
  await page.getByRole('button', { name: 'Conversation history' }).click()
  await expect(page.getByLabel('AI conversation history').getByRole('button', { name: /^Archive / }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Conversation history' }).click()
  const composerControls = page.getByLabel('AI chat controls')
  const composer = page.getByLabel('Message Costruct AI')
  const controlPosition = await composerControls.evaluate((controls, textarea) => Boolean(
    controls.compareDocumentPosition(textarea as Node) & Node.DOCUMENT_POSITION_FOLLOWING
  ), await composer.elementHandle())
  expect(controlPosition).toBe(true)
  await expect(modelControl).toBeEnabled()
  const aiScreenshot = await page.screenshot({ path: testInfo.outputPath('editor-ai-chat.png'), fullPage: true })
  await testInfo.attach('editor-ai-chat', { body: aiScreenshot, contentType: 'image/png' })
  await page.getByRole('button', { name: 'Close AI assistant' }).click()

  await page.getByRole('button', { name: 'Add element' }).click()
  const catalog = page.getByRole('dialog', { name: 'Add to canvas' })
  await expect(catalog.getByRole('heading', { name: 'Custom shapes' })).toHaveCount(0)
  await expect(catalog.getByTestId('stock-item-database')).toBeVisible()

  await context.close()
})

test('mock provider drives Plan to Agent, automatic canvas apply and undo, and the Goal lifecycle in the browser', async ({ browser }, testInfo) => {
  test.setTimeout(60_000)
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const routeIds = page.url().match(/\/projects\/([^/]+)\/boards\/([^/?#]+)/)
  expect(routeIds).not.toBeNull()
  const [projectId, boardId] = [routeIds![1], routeIds![2]]
  const token = await page.evaluate(() => sessionStorage.getItem('costruct-token') || '')
  expect(token).not.toBe('')
  const baseline = await readBoardSnapshot(page, boardId, token)
  await installMockAIProviderJourney(page, projectId, boardId, token)

  await page.getByRole('button', { name: 'Open AI assistant' }).click()
  const panel = page.getByRole('complementary', { name: 'AI assistant' })
  await expect(panel).toBeVisible()
  await expect(page.getByRole('button', { name: 'AI chat mode' })).toContainText('Plan')
  await expect(page.getByRole('button', { name: 'AI model' })).toContainText('GPT-5.6 Terra')
  await expect(page.getByRole('button', { name: 'Depth' })).toContainText('medium')

  const composer = page.getByLabel('Message Costruct AI')
  await composer.fill('Plan a three-part pizza ordering application architecture and ask no questions.')
  await page.getByRole('button', { name: 'Send message' }).click()
  const plan = page.getByRole('region', { name: 'Implementation plan' })
  await expect(plan).toBeVisible()
  await expect(plan.locator('ol > li')).toHaveCount(2)
  await expect(plan).toContainText('Place application components')
  await expect(plan).toContainText('Connect the data flow')
  await expect(plan.getByRole('button', { name: /Implement plan/ })).toBeVisible()
  await expect(plan.getByRole('button', { name: 'Keep planning' })).toBeVisible()

  await plan.getByRole('button', { name: /Implement plan/ }).click()
  await expect(page.getByRole('button', { name: 'AI chat mode' })).toContainText('Agent')
  const implementedMessage = page.locator('.ai-chat-message--assistant').filter({
    has: page.getByRole('region', { name: 'Agent project change' }),
  }).last()
  const automaticChange = implementedMessage.getByRole('region', { name: 'Agent project change' })
  await expect(automaticChange).toContainText('Applied automatically')
  await expect(automaticChange).toContainText('Canvas · 1 change')
  await expect(automaticChange).not.toContainText(baseline.board.name)
  await expect(implementedMessage.getByRole('button', { name: 'Approve and apply' })).toHaveCount(0)
  await expect(implementedMessage.getByRole('button', { name: 'Reject' })).toHaveCount(0)
  await expect(implementedMessage.getByRole('button', { name: 'Undo' })).toBeVisible()

  await expect.poll(async () => (await readBoardSnapshot(page, boardId, token)).nodes.filter((node) => node.payload.mockProviderJourney === true).length).toBe(3)
  const applied = await readBoardSnapshot(page, boardId, token)
  const appliedNodes = applied.nodes.filter((node) => node.payload.mockProviderJourney === true)
  const appliedIds = new Set(appliedNodes.map((node) => node.id))
  const appliedEdges = applied.edges.filter((edge) => appliedIds.has(edge.source_node_id) || appliedIds.has(edge.target_node_id))
  expect(appliedNodes).toHaveLength(3)
  expect(appliedEdges).toHaveLength(2)
  for (let left = 0; left < appliedNodes.length; left += 1) {
    for (let right = left + 1; right < appliedNodes.length; right += 1) {
      const a = appliedNodes[left]
      const b = appliedNodes[right]
      const overlapX = Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x)
      const overlapY = Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y)
      expect(overlapX > 0 && overlapY > 0, `${a.label.text} overlaps ${b.label.text}`).toBe(false)
    }
  }
  for (const edge of appliedEdges) {
    expect(edge.routing).toBe('smoothstep')
    expect(edge.waypoints.length).toBeGreaterThanOrEqual(4)
    for (let index = 1; index < edge.waypoints.length; index += 1) {
      const previous = edge.waypoints[index - 1]
      const current = edge.waypoints[index]
      expect(previous.x === current.x || previous.y === current.y, `Edge ${edge.id} contains a diagonal segment`).toBe(true)
    }
  }
  const questionBefore = await readBoardSnapshot(page, boardId, token)
  await composer.fill('Did it work?')
  await page.getByRole('button', { name: 'Send message' }).click()
  const questionMessage = page.locator('.ai-chat-message--assistant').last()
  await expect(questionMessage).toContainText('Yes. The preceding change was applied successfully')
  await expect(questionMessage.getByRole('region', { name: 'Agent project change' })).toHaveCount(0)
  await expect(questionMessage).not.toContainText('Applied automatically')
  const questionAfter = await readBoardSnapshot(page, boardId, token)
  expect(questionAfter.board.revision).toBe(questionBefore.board.revision)
  expect(questionAfter.nodes).toEqual(questionBefore.nodes)
  expect(questionAfter.edges).toEqual(questionBefore.edges)
  await page.getByRole('button', { name: 'Fit' }).click()
  await expect.poll(async () => Number(await page.locator('.canvas-surface canvas').getAttribute('data-scene-visible-node-count') || 0)).toBeGreaterThanOrEqual(baseline.nodes.length + 3)
  const mockAgentScreenshotPath = testInfo.outputPath('mock-agent-applied.png')
  await page.screenshot({ path: mockAgentScreenshotPath, fullPage: true })
  await testInfo.attach('mock-agent-applied', { path: mockAgentScreenshotPath, contentType: 'image/png' })

  await implementedMessage.getByRole('button', { name: 'Undo' }).click()
  const undo = page.getByRole('alertdialog', { name: 'Undo Agent changes' })
  await expect(undo).toBeVisible()
  await undo.getByRole('button', { name: 'Undo all agent changes' }).click()
  await expect(automaticChange).toContainText('Agent changes undone')
  await expect.poll(async () => {
    const restored = await readBoardSnapshot(page, boardId, token)
    return {
      nodes: restored.nodes.map((node) => node.id).sort(),
      edges: restored.edges.map((edge) => edge.id).sort(),
    }
  }).toEqual({
    nodes: baseline.nodes.map((node) => node.id).sort(),
    edges: baseline.edges.map((edge) => edge.id).sort(),
  })

  await composer.fill('Create the same architecture automatically as an Agent best guess.')
  await page.getByRole('button', { name: 'Send message' }).click()
  const directAgentMessage = page.locator('.ai-chat-message--assistant').last()
  await expect(directAgentMessage.getByRole('region', { name: 'Agent project change' })).toContainText('Applied automatically')
  await expect(directAgentMessage.getByRole('button', { name: 'Approve and apply' })).toHaveCount(0)
  await expect(directAgentMessage.getByRole('button', { name: 'Reject' })).toHaveCount(0)
  await directAgentMessage.getByRole('button', { name: 'Details' }).click()
  const directDetails = page.getByRole('dialog', { name: 'Agent change details' })
  await expect(directDetails).toContainText('Web App')
  await expect(directDetails).toContainText('Ordering API')
  await expect(directDetails).toContainText('Orders Store')
  await directDetails.getByRole('button', { name: 'Done' }).click()
  await directAgentMessage.getByRole('button', { name: 'Undo' }).click()
  await page.getByRole('alertdialog', { name: 'Undo Agent changes' }).getByRole('button', { name: 'Undo all agent changes' }).click()
  await expect.poll(async () => (await readBoardSnapshot(page, boardId, token)).nodes.map((node) => node.id).sort()).toEqual(baseline.nodes.map((node) => node.id).sort())

  const modeControl = page.getByRole('button', { name: 'AI chat mode' })
  await modeControl.click()
  await page.getByRole('listbox', { name: 'AI chat mode options' }).getByRole('option', { name: 'Goal' }).click()
  const warning = page.getByRole('dialog', { name: 'Goal can use credits quickly' })
  await expect(warning).toBeVisible()
  await expect(warning).toContainText('multiple LLM requests')
  await warning.getByLabel('Optional Goal credit cap').fill('99')
  await expect(warning.getByRole('alert')).toContainText('Enter a whole number from 1 to 6')
  await expect(warning.getByRole('button', { name: 'I understand, use Goal' })).toBeDisabled()
  await warning.getByLabel('Optional Goal credit cap').fill('3')
  await warning.getByRole('button', { name: 'I understand, use Goal' }).click()
  await expect(modeControl).toContainText('Goal')

  await composer.fill('Keep the mocked acceptance goal active so its lifecycle controls can be tested.')
  await page.getByRole('button', { name: 'Send message' }).click()
  const goal = page.getByRole('region', { name: 'Goal progress' })
  await expect(goal).toContainText('Working toward goal')
  await expect(goal).toContainText('1 of 3 credits used')
  await goal.getByRole('button', { name: 'Pause' }).click()
  await expect(goal).toContainText('Paused')
  await expect(goal.getByRole('button', { name: 'Resume' })).toBeVisible()
  await goal.getByRole('button', { name: 'Resume' }).click()
  await expect(goal).toContainText('Working toward goal')
  await goal.getByRole('button', { name: 'Cancel Goal' }).click()
  await expect(goal).toContainText('Cancelled')
  await expect(goal.getByRole('button', { name: 'Pause' })).toHaveCount(0)

  await context.close()
})

test('ordinary Agent chat completes the pizza-refund screen journey without a failed specialist card', async ({ browser }, testInfo) => {
  test.setTimeout(60_000)
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const routeIds = page.url().match(/\/projects\/([^/]+)\/boards\/([^/?#]+)/)
  expect(routeIds).not.toBeNull()
  const projectId = routeIds![1]
  const originalBoardId = routeIds![2]
  const token = await page.evaluate(() => sessionStorage.getItem('costruct-token') || '')
  expect(token).not.toBe('')
  const boardResponse = await page.request.post('/api/v1/boards', {
    headers: { Authorization: `Bearer ${token}` },
    data: { project_id: projectId, name: `Pizza refund chat E2E ${Date.now()}` },
  })
  expect(boardResponse.status(), await boardResponse.text()).toBe(201)
  const board = await boardResponse.json() as { id: string }
  const boardId = board.id
  await page.goto(`/projects/${projectId}/boards/${boardId}`)
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  const journey = await installMockAIProviderJourney(page, projectId, boardId, token)

  await page.getByRole('button', { name: 'Open AI assistant' }).click()
  const panel = page.getByRole('complementary', { name: 'AI assistant' })
  await expect(panel).toBeVisible()
  const mode = page.getByRole('button', { name: 'AI chat mode' })
  await mode.click()
  await page.getByRole('listbox', { name: 'AI chat mode options' })
    .getByRole('option', { name: 'Agent', exact: true })
    .click()
  await expect(mode).toContainText('Agent')

  const prompt = 'can you create a bpmn diagram fro a pizza shop refund process. dont ask clarification questions just get it done'
  await page.getByLabel('Message Costruct AI').fill(prompt)
  await page.getByRole('button', { name: 'Send message' }).click()

  const userMessage = page.locator('.ai-chat-message--user').last()
  const assistant = page.locator('.ai-chat-message--assistant').last()
  await expect(userMessage).toContainText(prompt)
  await expect(assistant).toBeVisible()
  await expect(assistant.locator('footer')).toHaveCount(0)
  await expect(assistant).not.toContainText('The bpmn specialist did not complete')
  await expect(assistant.getByRole('button', { name: 'Try again' })).toHaveCount(0)
  const appliedChange = assistant.getByRole('region', { name: 'Agent project change' })
  await expect(appliedChange).toContainText('Applied automatically')
  await expect(assistant).toContainText('Pizza shop refund process applied to the active board')
  await expect(assistant).not.toContainText('Receive refund request')
  await appliedChange.getByRole('button', { name: 'Details' }).click()
  const changeDetails = page.getByRole('dialog', { name: 'Agent change details' })
  await expect(changeDetails).toContainText('Receive refund request')
  await expect(changeDetails).toContainText('Verify refund eligibility')
  await expect(changeDetails).toContainText('Process customer refund')
  await changeDetails.getByRole('button', { name: 'Done' }).click()

  await expect.poll(() => journey.getPizzaRefundImport()?.definition_id || '').not.toBe('')
  const imported = journey.getPizzaRefundImport()!
  const snapshot = await readBoardSnapshot(page, boardId, token)
  const nodeLabels = snapshot.nodes.map((node) => node.label.text || '')
  expect(snapshot.nodes.filter((node) => node.node_type === 'bpmnContainer')).toHaveLength(1)
  expect(snapshot.nodes.filter((node) => node.node_type === 'bpmnPool' && node.label.text === 'Customer')).toHaveLength(1)
  expect(snapshot.nodes.filter((node) => node.node_type === 'bpmnLane').map((node) => node.label.text).sort()).toEqual(['Customer Service', 'Finance'])
  expect(nodeLabels).toEqual(expect.arrayContaining([
    'Refund requested',
    'Receive refund request',
    'Verify refund eligibility',
    'Process customer refund',
    'Refund completed',
  ]))
  expect(snapshot.nodes.filter((node) => node.node_type === 'bpmnStartEvent')).toHaveLength(1)
  expect(snapshot.nodes.filter((node) => node.node_type === 'bpmnTask')).toHaveLength(3)
  expect(snapshot.nodes.filter((node) => node.node_type === 'bpmnEndEvent')).toHaveLength(1)
  expect(snapshot.edges).toHaveLength(4)
  for (const edge of snapshot.edges) {
    expect(edge.routing).toBe('smoothstep')
    expect(edge.style).toMatchObject({ bpmnFlow: true, bpmnFlowKind: 'sequence' })
    expect(edge.source).toMatchObject({ port: 'right', x: expect.any(Number), y: expect.any(Number) })
    expect(edge.target).toMatchObject({ port: 'left', x: expect.any(Number), y: expect.any(Number) })
    const route = [
      { x: edge.source.x!, y: edge.source.y! },
      ...edge.waypoints,
      { x: edge.target.x!, y: edge.target.y! },
    ]
    expect(route.slice(1).every((point, index) => {
      const previous = route[index]
      return point.x === previous.x || point.y === previous.y
    })).toBe(true)
  }
  const definition = snapshot.bpmnDefinitions.find((candidate) => candidate.id === imported.definition_id)
  expect(definition).toBeTruthy()
  expect(definition!.validatedVersionId).toBe(imported.current_version_id)
  expect(definition!.canonicalXml).toContain('id="Process_PizzaShop"')
  expect(definition!.canonicalXml).toContain('name="Pizza Shop Refund"')
  expect(definition!.validationReport).toMatchObject({
    pre_validation: { valid: true, error_count: 0 },
    post_validation: { valid: true, error_count: 0 },
    xml_validation: { valid: true, error_count: 0 },
    di_validation: { passed: true, shape_count: 11, edge_count: 4 },
    semantic_round_trip: { passed: true },
  })

  await page.getByRole('button', { name: 'Fit' }).click()
  const canvas = page.locator('.canvas-surface canvas')
  await expect.poll(async () => Number(await canvas.getAttribute('data-scene-visible-node-count') || 0)).toBeGreaterThanOrEqual(snapshot.nodes.length)

  const focusedPath = testInfo.outputPath('ordinary-agent-chat-success-focused.png')
  const fullPath = testInfo.outputPath('ordinary-agent-chat-success-full.png')
  await panel.screenshot({ path: focusedPath, animations: 'disabled' })
  await page.screenshot({ path: fullPath, fullPage: true, animations: 'disabled' })
  await testInfo.attach('ordinary-agent-chat-success-focused', { path: focusedPath, contentType: 'image/png' })
  await testInfo.attach('ordinary-agent-chat-success-full', { path: fullPath, contentType: 'image/png' })
  await restoreBoardRecency(page, originalBoardId)
  await context.close()
})

test('the project explorer exposes users to the timeline assignment picker', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)

  await page.getByRole('button', { name: 'Open project explorer' }).click()
  const explorer = page.getByRole('complementary', { name: 'Project explorer' })
  await expect(explorer.getByText('Explorer', { exact: true })).toBeVisible()
  const items = explorer.locator('button.workspace-navigation-section').filter({ hasText: 'Items' })
  await expect(items).toHaveAttribute('aria-expanded', 'false')
  await items.click()
  const timelinesFolder = explorer.getByRole('button', { name: /Timelines, \d+ items?/ })
  if (await timelinesFolder.getAttribute('aria-expanded') !== 'true') await timelinesFolder.click()
  await expect(timelinesFolder).toHaveAttribute('aria-expanded', 'true')
  await expect(explorer.getByText('Launch timeline', { exact: true })).toBeVisible()
  const launchTimeline = explorer.getByRole('button', { name: /^Launch timeline, \d+ activities$/ })
  if (await launchTimeline.getAttribute('aria-expanded') !== 'true') await launchTimeline.click()
  await expect(launchTimeline).toHaveAttribute('aria-expanded', 'true')
  const launchActivities = explorer.getByLabel('Launch timeline activities')
  await expect.poll(() => launchActivities.locator('.workspace-navigation-item-row').count()).toBeGreaterThan(0)
  await launchTimeline.click()
  await expect(launchActivities).toHaveCount(0)
  await launchTimeline.click()
  await timelinesFolder.click()
  await expect(explorer.getByText('Launch timeline', { exact: true })).not.toBeVisible()
  await timelinesFolder.click()
  await explorer.getByRole('button', { name: 'Invite project user' }).first().click()
  await expect(page.getByRole('dialog', { name: 'Invite project user' })).toBeVisible()
  await expect(page.getByLabel('Email address')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel' }).click()
  await explorer.getByRole('button', { name: /Project users/ }).click()
  await expect(explorer.getByLabel(/Demo Planner, owner/)).toBeVisible()
  await explorer.getByRole('button', { name: 'Close project explorer' }).click()

  await page.locator('.assignment-cell').first().click()
  await expect(page.getByRole('dialog', { name: 'Assign project user' })).toBeVisible()
  await expect(page.getByLabel('Assignee').getByRole('option', { name: /Demo Planner/ })).toBeAttached()
  await page.getByRole('button', { name: 'Cancel' }).click()
  await context.close()
})

test('drags a project user from Explorer onto the canvas', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const canvas = page.locator('.canvas-surface canvas')
  const canvasBox = await canvas.boundingBox()
  expect(canvasBox).not.toBeNull()

  await page.getByRole('button', { name: 'Open project explorer' }).click()
  const explorer = page.getByRole('complementary', { name: 'Project explorer' })
  await explorer.getByRole('button', { name: /Project users/ }).click()
  const user = explorer.getByLabel(/Demo Planner, owner/)
  await expect(user).toBeVisible()

  const dataTransfer = await page.evaluateHandle(() => new DataTransfer())
  await user.dispatchEvent('dragstart', { dataTransfer })
  await expect(page.locator('main.workspace')).toHaveClass(/workspace--explorer-dragging/)
  await expect(page.locator('.workspace-navigation-scrim')).toHaveCSS('backdrop-filter', 'none')
  await page.locator('main.workspace').dispatchEvent('drop', {
    dataTransfer,
    clientX: canvasBox!.x + canvasBox!.width - 110,
    clientY: canvasBox!.y + canvasBox!.height - 90,
  })
  await expect(page.locator('main.workspace')).not.toHaveClass(/workspace--explorer-dragging/)

  const selection = page.getByRole('toolbar', { name: 'Selected node actions' })
  await expect(selection).toContainText('Demo Planner')
  await expect(page.locator('.sync-status')).toContainText('saved')
  await selection.getByRole('button', { name: 'Delete' }).click()
  await expect(page.locator('.sync-status')).toContainText('saved')
  await context.close()
})

test('opens directly onto the canvas with an attached, non-maximised timeline table', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  await openProjectBoardByName(page, 'Delivery board')
  await expect(page).toHaveURL(/\/projects\/[^/]+\/boards\/[^/]+$/)
  await page.reload()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  const paletteBox = await page.getByRole('toolbar', { name: 'Canvas tools' }).boundingBox()
  expect(paletteBox).not.toBeNull()
  expect(paletteBox!.x).toBeLessThan(40)
  expect(paletteBox!.height).toBeGreaterThan(paletteBox!.width * 4)
  await expect(page.locator('.canvas-surface canvas')).toBeVisible()
  await expect(page.locator('.timeline-object-table').getByRole('table')).toBeVisible()
  const containerHeader = page.locator('.timeline-object-header')
  await expect(containerHeader.getByText('Launch timeline', { exact: true })).toBeVisible()
  await expect(containerHeader.getByLabel('Hierarchy filter')).toBeVisible()
  await expect(containerHeader.getByRole('button', { name: 'Timeline date range' })).toBeVisible()
  await expect(containerHeader.getByRole('combobox', { name: 'Timeline grid frequency' })).toHaveValue('daily')
  await expect(page.locator('.timeline-object-table').getByLabel('Hierarchy filter')).toHaveCount(0)
  await expect(page.getByRole('columnheader', { name: 'Activity' })).toBeVisible()
  const confirmOutlineX = await page.getByLabel('Lane for Confirm scope').evaluate((element) => element.closest('tr')!.querySelector('.outline-code')!.getBoundingClientRect().x)
  const launchOutlineX = await page.getByLabel('Lane for Launch').evaluate((element) => element.closest('tr')!.querySelector('.outline-code')!.getBoundingClientRect().x)
  expect(confirmOutlineX).toBeCloseTo(launchOutlineX, 1)
  await expect(page.getByRole('dialog', { name: /WBS editor/ })).toHaveCount(0)
  const tableBox = await page.locator('.timeline-object-table').boundingBox()
  expect(tableBox).not.toBeNull()
  await expect.poll(async () => page.locator('.timeline-object-table').evaluate((table) => table.getBoundingClientRect().left)).toBeGreaterThanOrEqual(0)
  const chartBox = await page.locator('.timeline-object-table').evaluate((table) => {
    const rect = table.getBoundingClientRect()
    return { left: rect.left, right: rect.right, width: rect.width }
  })
  const intrinsicChartWidth = await page.locator('.timeline-object-table').evaluate(
    (table) => (table as HTMLElement).offsetWidth,
  )
  expect(chartBox.left).toBeGreaterThanOrEqual(0)
  expect(chartBox.right).toBeLessThanOrEqual(await page.evaluate(() => window.innerWidth))
  expect(intrinsicChartWidth).toBeGreaterThan(300)
  expect(chartBox.width).toBeGreaterThan(240)
  const hierarchyBox = await page.getByLabel('Hierarchy filter').boundingBox()
  expect(hierarchyBox).not.toBeNull()
  expect(hierarchyBox!.width).toBeLessThan(220)
  await expect(page.getByRole('button', { name: 'Export XLSX' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Import XLSX' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Maximise' })).toBeVisible()
  await page.mouse.click(tableBox!.x + 24, tableBox!.y - 24)
  await expect(page.getByRole('toolbar', { name: 'Selected node actions' })).toBeVisible()
  await context.close()
})

test('3D mode keeps the fitted timeline inside the canvas viewport', async ({ browser }, testInfo) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  const switchTo3D = page.getByRole('button', { name: 'Switch to 3D' })
  const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
  const zoomToolbar = page.getByRole('toolbar', { name: 'Canvas zoom' })
  const zoomLabel = zoomToolbar.locator('span').first()
  const initialZoom = await zoomLabel.textContent()
  await page.getByRole('button', { name: 'Zoom in' }).click()
  const closerZoom = await zoomLabel.textContent()
  expect(closerZoom).not.toBe(initialZoom)
  await switchTo3D.click()
  await page.waitForTimeout(500)
  await expect(zoomLabel).toHaveText(closerZoom!)
  await switchTo2D.click()
  await page.waitForTimeout(500)
  await expect(zoomLabel).toHaveText(closerZoom!)
  await page.getByRole('button', { name: 'Zoom out' }).click()
  await expect(zoomLabel).toHaveText(initialZoom!)
  await switchTo3D.click()
  await expect(switchTo2D).toBeVisible()
  await page.getByRole('button', { name: 'Fit' }).click()
  await page.waitForTimeout(500)

  const renderedCanvas = page.locator('.canvas-surface canvas')
  await expect.poll(async () => Number(await renderedCanvas.getAttribute('data-projective-surface-count') || 0)).toBeGreaterThan(0)

  const bounds = await page.locator('.timeline-object-table').boundingBox()
  const canvas = await page.locator('.canvas-stage').boundingBox()
  expect(bounds).not.toBeNull()
  expect(canvas).not.toBeNull()
  expect(bounds!.x).toBeGreaterThanOrEqual(canvas!.x)
  expect(bounds!.y).toBeGreaterThanOrEqual(canvas!.y)
  expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(canvas!.x + canvas!.width)
  expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(canvas!.y + canvas!.height)
  const screenshot = await page.screenshot({ path: testInfo.outputPath('3d-projective-surface.png'), fullPage: true })
  await testInfo.attach('3d-projective-surface', { body: screenshot, contentType: 'image/png' })
  await switchTo2D.click()
  await expect(switchTo3D).toBeVisible()
  await expect(page.locator('.sync-status')).toContainText('saved')
  expect(pageErrors).toEqual([])
  await context.close()
})

test('3D generic containers enclose organisation-chart and visual-group members with exact interactions', async ({ browser }, testInfo) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async (projectId) => {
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
      method: 'POST', body: JSON.stringify({ project_id: projectId, name: 'Projected generic containers' }),
    })
    const ids = {
      org: crypto.randomUUID(), owner: crypto.randomUUID(), manager: crypto.randomUUID(), server: crypto.randomUUID(),
      group: crypto.randomUUID(), groupFirst: crypto.randomUUID(), groupSecond: crypto.randomUUID(),
    }
    const common = { layer_index: 0, locked: false, hidden: false }
    const nodes = [
      {
        id: ids.org, node_type: 'container', x: 0, y: 0, width: 760, height: 588,
        style: { fill: '#101c2d', fillOpacity: .18, stroke: '#67e8f9', textColor: '#e2e8f0' },
        label: { text: 'Pizza Shop Organisation Chart', anchor: 'header', fontSize: 18, textAlign: 'left' },
        lift: 0, parent_node_id: null, payload: { orgChart: true, orgChartId: ids.org }, sort_order: 0, ...common,
      },
      ...([
        [ids.owner, 'Owner', 120],
        [ids.manager, 'Shop Manager', 284],
        [ids.server, 'Server/Cashier', 448],
      ] as const).map(([id, label, y], index) => ({
        id, node_type: 'icon', x: 296, y, width: 168, height: 92,
        style: { fill: '#172033', stroke: '#94a3b8', textColor: '#e2e8f0' },
        label: { text: label, anchor: 'inside', fontSize: 14 }, lift: 0,
        parent_node_id: ids.org, payload: { orgChartRole: true, orgChartId: ids.org }, sort_order: index + 1, ...common,
      })),
      {
        id: ids.group, node_type: 'container', x: 900, y: 120, width: 360, height: 260,
        style: { fill: '#172033', fillOpacity: .2, stroke: '#8b5cf6', textColor: '#e2e8f0' },
        label: { text: 'Visual group', anchor: 'header', fontSize: 16, textAlign: 'left' },
        lift: -1, parent_node_id: null, payload: { visualGroup: true, visualGroupVersion: 1 }, sort_order: 4, ...common,
      },
      ...([
        [ids.groupFirst, 'Kitchen', 940],
        [ids.groupSecond, 'Counter', 1100],
      ] as const).map(([id, label, x], index) => ({
        id, node_type: 'rect', x, y: 210, width: 110, height: 76,
        style: { fill: '#25324a', stroke: '#94a3b8', textColor: '#e2e8f0' },
        label: { text: label, anchor: 'inside', fontSize: 14 }, lift: 0,
        parent_node_id: ids.group, payload: {}, sort_order: index + 5, ...common,
      })),
    ]
    await request(`/boards/${board.id}/operations`, {
      method: 'POST', body: JSON.stringify({
        clientRequestId: crypto.randomUUID(), baseRevision: board.revision,
        operations: nodes.map(({ id, ...data }) => ({ entity: 'node', action: 'create', id, data })),
      }),
    })
    return { boardId: board.id as string, token, ids }
  }, projectId!)

  let primaryFailure = false
  try {
    await page.goto(`/projects/${projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    await page.getByRole('button', { name: 'Switch to 3D' }).click()
    await expect(page.getByRole('button', { name: 'Switch to 2D' })).toBeVisible()
    await page.getByRole('button', { name: 'Fit' }).click()
    const canvas = page.locator('.canvas-surface canvas')
    await expect.poll(async () => Number(await canvas.getAttribute('data-projective-surface-count') || 0)).toBe(2)

    const projection = await canvas.evaluate((element) => ({
      corners: JSON.parse(element.dataset.projectedGenericContainerCorners || '{}') as Record<string, Array<{ x: number; y: number }>>,
      centers: JSON.parse(element.dataset.canvasNodeCenters || '{}') as Record<string, { x: number; y: number }>,
    }))
    expect(Object.keys(projection.corners).sort()).toEqual([fixture.ids.group, fixture.ids.org].sort())
    const pointInQuad = (point: { x: number; y: number }, corners: Array<{ x: number; y: number }>) => {
      const signs = corners.map((corner, index) => {
        const next = corners[(index + 1) % corners.length]
        return (next.x - corner.x) * (point.y - corner.y) - (next.y - corner.y) * (point.x - corner.x)
      })
      return signs.every((value) => value >= -1e-4) || signs.every((value) => value <= 1e-4)
    }
    for (const id of [fixture.ids.owner, fixture.ids.manager, fixture.ids.server]) {
      expect(pointInQuad(projection.centers[id], projection.corners[fixture.ids.org]), `${id} escaped its projected organisation chart`).toBe(true)
    }
    for (const id of [fixture.ids.groupFirst, fixture.ids.groupSecond]) {
      expect(pointInQuad(projection.centers[id], projection.corners[fixture.ids.group]), `${id} escaped its projected visual group`).toBe(true)
    }
    const orgBottom = Math.min(projection.corners[fixture.ids.org][2].y, projection.corners[fixture.ids.org][3].y)
    expect(orgBottom - projection.centers[fixture.ids.server].y).toBeGreaterThan(20)

    const canvasBounds = await canvas.boundingBox()
    expect(canvasBounds).not.toBeNull()
    const [topLeft, topRight, bottomRight, bottomLeft] = projection.corners[fixture.ids.org]
    const headerPoint = {
      x: ((topLeft.x + topRight.x) / 2) * .92 + ((bottomLeft.x + bottomRight.x) / 2) * .08,
      y: ((topLeft.y + topRight.y) / 2) * .92 + ((bottomLeft.y + bottomRight.y) / 2) * .08,
    }
    await page.mouse.click(canvasBounds!.x + headerPoint.x, canvasBounds!.y + headerPoint.y)
    await expect(page.getByRole('toolbar', { name: 'Selected node actions' })).toContainText('Auto layout chart')

    await expect.poll(async () => {
      const corners = JSON.parse(await canvas.getAttribute('data-projected-generic-container-corners') || '{}') as Record<string, Array<{ x: number; y: number }>>
      return corners[fixture.ids.org] || null
    }).not.toBeNull()
    const selectedCorners = JSON.parse(await canvas.getAttribute('data-projected-generic-container-corners') || '{}') as Record<string, Array<{ x: number; y: number }>>
    const selectedBottomRight = selectedCorners[fixture.ids.org][2]
    await page.mouse.move(canvasBounds!.x + selectedBottomRight.x, canvasBounds!.y + selectedBottomRight.y)
    await page.mouse.down()
    await page.mouse.move(canvasBounds!.x + selectedBottomRight.x + 38, canvasBounds!.y + selectedBottomRight.y + 28, { steps: 8 })
    await page.mouse.up()
    await expect(page.locator('.sync-status')).toContainText('saved')
    await expect.poll(async () => page.evaluate(async ({ boardId, token, nodeId }) => {
      const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
      const snapshot = await response.json() as { nodes: Array<{ id: string; width: number; height: number }> }
      const node = snapshot.nodes.find((candidate) => candidate.id === nodeId)
      return node ? { width: node.width, height: node.height } : null
    }, { boardId: fixture.boardId, token: fixture.token, nodeId: fixture.ids.org })).toMatchObject({
      width: expect.any(Number), height: expect.any(Number),
    })
    const resized = await page.evaluate(async ({ boardId, token, nodeId }) => {
      const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
      const snapshot = await response.json() as { nodes: Array<{ id: string; width: number; height: number }> }
      return snapshot.nodes.find((candidate) => candidate.id === nodeId)!
    }, { boardId: fixture.boardId, token: fixture.token, nodeId: fixture.ids.org })
    expect(resized.width).toBeGreaterThan(760)
    expect(resized.height).toBeGreaterThan(588)
    await testInfo.attach('projected-generic-containers.png', { body: await page.screenshot(), contentType: 'image/png' })
  } catch (error) {
    primaryFailure = true
    throw error
  } finally {
    await deleteFixtureBoard(page, context, fixture.boardId, fixture.token, primaryFailure)
  }
})

test('all model families remain readable through every camera preset', async ({ browser }, testInfo) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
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
      method: 'POST', body: JSON.stringify({ project_id: projectId, name: 'Mixed 3D acceptance fixture' }),
    })
    const processId = crypto.randomUUID()
    const laneOneId = crypto.randomUUID()
    const laneTwoId = crypto.randomUUID()
    const common = {
      layer_index: 0, locked: false, hidden: false,
    }
    const nodes = [
      {
        id: crypto.randomUUID(), node_type: 'rect', x: 50, y: 80, width: 190, height: 105,
        style: { fill: '#f4e7c5', stroke: '#2647ff', textColor: '#17130d' },
        label: { text: 'Decision brief', anchor: 'inside', fontSize: 16 }, lift: 32,
        parent_node_id: null, payload: {}, sort_order: 0, ...common,
      },
      {
        id: processId, node_type: 'bpmnContainer', x: 300, y: 50, width: 720, height: 410,
        style: { fill: '#09111f', stroke: '#2647ff', textColor: '#e9e3d6', headerFill: '#15130e' },
        label: { text: 'Customer approval', anchor: 'header', fontSize: 16 }, lift: -3,
        parent_node_id: null, payload: { bpmn_kind: 'container', bpmn_process_container_id: processId }, sort_order: 1, ...common,
      },
      {
        id: laneOneId, node_type: 'bpmnLane', x: 316, y: 98, width: 688, height: 150,
        style: { fill: '#09111f', stroke: '#94a3b8', textColor: '#e9e3d6', headerFill: '#15130e' },
        label: { text: 'Customer', anchor: 'header', fontSize: 18 }, lift: -1,
        parent_node_id: processId, payload: { bpmn_kind: 'lane', bpmn_process_container_id: processId }, sort_order: 2, ...common,
      },
      {
        id: laneTwoId, node_type: 'bpmnLane', x: 316, y: 256, width: 688, height: 150,
        style: { fill: '#09111f', stroke: '#94a3b8', textColor: '#e9e3d6', headerFill: '#15130e' },
        label: { text: 'Operations', anchor: 'header', fontSize: 18 }, lift: -1,
        parent_node_id: processId, payload: { bpmn_kind: 'lane', bpmn_process_container_id: processId }, sort_order: 3, ...common,
      },
      {
        id: crypto.randomUUID(), node_type: 'bpmnTask', x: 465, y: 130, width: 160, height: 90,
        style: { fill: '#ffffff', stroke: '#2647ff', textColor: '#15130e', headerFill: '#15130e' },
        label: { text: 'Review request', anchor: 'inside', fontSize: 16 }, lift: 0,
        parent_node_id: laneOneId, payload: { bpmn_kind: 'task', bpmn_process_container_id: processId, bpmn_lane_id: laneOneId }, sort_order: 4, ...common,
      },
      {
        id: crypto.randomUUID(), node_type: 'dbmlDatabase', x: 80, y: 560, width: 940, height: 330,
        style: { fill: '#111827', stroke: '#2647ff', textColor: '#eef4fb', headerFill: '#1f2937' },
        label: { text: 'Delivery data', anchor: 'header', fontSize: 16 }, lift: 18,
        parent_node_id: null, payload: { dbmlDialect: 'postgres', dbmlTableCount: 1, dbmlRelationshipCount: 0 }, sort_order: 5, ...common,
      },
      {
        id: crypto.randomUUID(), node_type: 'dbmlTable', x: 160, y: 640, width: 300, height: 180,
        style: { fill: '#191a1d', stroke: '#484b50', textColor: '#eef4fb', headerFill: '#202226' },
        label: { text: 'public.requests', anchor: 'header', fontSize: 13 }, lift: 22,
        parent_node_id: null, payload: {
          dbmlQualifiedName: 'public.requests', dbmlSchemaName: 'public', dbmlTableName: 'requests',
          dbmlColumns: [
            { name: 'id', dataType: 'uuid', primaryKey: true, notNull: true, unique: true, increment: false, defaultValue: '', note: '' },
            { name: 'status', dataType: 'varchar', primaryKey: false, notNull: true, unique: false, increment: false, defaultValue: '', note: '' },
          ], dbmlExampleRows: [],
        }, sort_order: 6, ...common,
      },
    ]
    const result = await request(`/boards/${board.id}/operations`, {
      method: 'POST', body: JSON.stringify({
        clientRequestId: `mixed-3d-${crypto.randomUUID()}`,
        baseRevision: Number(board.revision) || 0,
        operations: nodes.map(({ id, ...data }) => ({ entity: 'node', action: 'create', id, data })),
      }),
    })
    await request(`/boards/${board.id}/timeline-placements`, {
      method: 'POST', body: JSON.stringify({
        name: 'Delivery plan', x: 1_100, y: 80, width: 980, height: 520,
        range_start: '2026-08-17', range_end: '2026-09-17', include_demo_items: true,
      }),
    })
    return { boardId: board.id as string, projectId, token, revision: result.revision as number }
  }, { projectId: projectId! })

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()
    await page.getByRole('button', { name: 'Fit' }).click()
    await page.waitForTimeout(550)
    const canvas = page.locator('.canvas-surface canvas')
    const zoomLabel = page.getByRole('toolbar', { name: 'Canvas zoom' }).locator('span').first()
    const fittedZoom = await zoomLabel.textContent()
    await page.getByRole('button', { name: 'Camera angle' }).click()
    const controls = page.getByLabel('3D camera controls')

    for (const preset of ['Top', 'Front']) {
      await controls.getByRole('button', { name: preset, exact: true }).click()
      await page.waitForTimeout(420)
      await expect(zoomLabel).toHaveText(fittedZoom!)
      await expect.poll(async () => Number(await canvas.getAttribute('data-scene-visible-node-count') || 0)).toBeGreaterThanOrEqual(8)
      await expect(page.locator('.timeline-object-table')).toBeVisible()
      if (preset !== 'Top') {
        await expect.poll(async () => Number(await canvas.getAttribute('data-projected-generic-count') || 0)).toBeGreaterThan(0)
        await expect.poll(async () => Number(await canvas.getAttribute('data-projected-bpmn-count') || 0)).toBeGreaterThan(0)
        await expect.poll(async () => Number(await canvas.getAttribute('data-projected-dbml-count') || 0)).toBeGreaterThan(0)
        await expect.poll(async () => Number(await canvas.getAttribute('data-projected-timeline-count') || 0)).toBeGreaterThan(0)
      }
      await testInfo.attach(`mixed-model-${preset.toLowerCase()}`, { body: await page.screenshot(), contentType: 'image/png' })
    }
    expect(pageErrors).toEqual([])
  } finally {
    await page.evaluate(async ({ boardId, token }) => {
      await fetch(`/api/v1/boards/${boardId}`, { method: 'DELETE', headers: { Authorization: `Bearer ${token}` } })
    }, fixture)
    await context.close()
  }
})

test('static canvas renders on demand and pans without rebuilding the scene', async ({ browser }) => {
  const context = await browser.newContext()
  await context.addInitScript(() => {
    if (location.origin !== 'null') localStorage.setItem('costruct:flow-animation', JSON.stringify({
      speed: 'static', style: 'dots', dotSpacing: 100,
    }))
  })
  const page = await loginAndOpen(context)
  const canvas = page.locator('.canvas-surface canvas')
  await expect.poll(async () => Number(await canvas.getAttribute('data-presented-frame-count') || 0)).toBeGreaterThan(0)
  await page.waitForTimeout(500)
  const idleStart = Number(await canvas.getAttribute('data-presented-frame-count'))
  await page.waitForTimeout(250)
  expect(Number(await canvas.getAttribute('data-presented-frame-count'))).toBe(idleStart)

  const fullRenderStart = Number(await canvas.getAttribute('data-full-render-count'))
  const transformStart = Number(await canvas.getAttribute('data-camera-transform-count') || 0)
  await canvas.dispatchEvent('wheel', { deltaX: 18, deltaY: 12, bubbles: true, cancelable: true })
  await expect.poll(async () => Number(await canvas.getAttribute('data-presented-frame-count'))).toBeGreaterThan(idleStart)
  expect(Number(await canvas.getAttribute('data-full-render-count'))).toBe(fullRenderStart)
  expect(Number(await canvas.getAttribute('data-camera-transform-count') || 0)).toBeGreaterThan(transformStart)

  // Crossing the former 480 px boundary must keep using the retained scene
  // throughout the gesture rather than rebuilding in the input frame.
  for (let index = 0; index < 4; index += 1) {
    await canvas.dispatchEvent('wheel', { deltaX: 180, deltaY: 0, bubbles: true, cancelable: true })
  }
  await expect.poll(async () => Number(await canvas.getAttribute('data-camera-transform-count') || 0)).toBeGreaterThan(transformStart + 1)
  expect(Number(await canvas.getAttribute('data-full-render-count'))).toBe(fullRenderStart)

  // The wheel gesture commits its retained screen-pan into the persisted camera
  // after a 160 ms debounce. Cull maintenance may follow only after the 250 ms
  // input quiet period, so establish the idle baseline after both have settled.
  await page.waitForTimeout(350)
  const panEnd = Number(await canvas.getAttribute('data-presented-frame-count'))
  await page.waitForTimeout(250)
  expect(Number(await canvas.getAttribute('data-presented-frame-count'))).toBe(panEnd)
  await context.close()
})

test('2D zoom rebuilds the scene once input settles so raster content is sharp', async ({ browser }) => {
  const context = await browser.newContext()
  await context.addInitScript(() => {
    if (location.origin !== 'null') localStorage.setItem('costruct:flow-animation', JSON.stringify({
      speed: 'static', style: 'dots', dotSpacing: 100,
    }))
  })
  const page = await loginAndOpen(context)
  const switchTo2d = page.getByRole('button', { name: 'Switch to 2D' })
  if (await switchTo2d.isVisible()) await switchTo2d.click()
  await page.waitForTimeout(550)

  const canvas = page.locator('.canvas-surface canvas')
  const bounds = await canvas.boundingBox()
  expect(bounds).not.toBeNull()
  const zoomLabel = page.getByRole('toolbar', { name: 'Canvas zoom' }).locator('span').first()
  const zoomBefore = Number((await zoomLabel.textContent())?.replace('%', ''))
  const fullRenderStart = Number(await canvas.getAttribute('data-full-render-count') || 0)
  const transformStart = Number(await canvas.getAttribute('data-camera-transform-count') || 0)
  await page.mouse.move(bounds!.x + bounds!.width * .55, bounds!.y + bounds!.height * .45)
  for (let index = 0; index < 4; index += 1) await page.mouse.wheel(0, -100)

  await expect.poll(async () => Number((await zoomLabel.textContent())?.replace('%', ''))).toBeGreaterThan(zoomBefore)
  await expect.poll(async () => Number(await canvas.getAttribute('data-camera-transform-count') || 0)).toBeGreaterThan(transformStart)
  const fullRenderDuringGesture = Number(await canvas.getAttribute('data-full-render-count') || 0)
  expect(fullRenderDuringGesture).toBe(fullRenderStart)
  await expect.poll(async () => Number(await canvas.getAttribute('data-full-render-count') || 0), { timeout: 1_000 })
    .toBeGreaterThan(fullRenderDuringGesture)

  const fullRenderAfterSettle = Number(await canvas.getAttribute('data-full-render-count') || 0)
  await page.waitForTimeout(260)
  expect(Number(await canvas.getAttribute('data-full-render-count') || 0)).toBe(fullRenderAfterSettle)
  await context.close()
})

test('leaving and reopening a project does not show the restart screen', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)

  for (let attempt = 0; attempt < 2; attempt += 1) {
    await page.getByRole('link', { name: 'Back to all projects' }).click()
    const projectCard = page.locator('.projects-home__project-card:not(.is-loading)').first()
    await expect(projectCard).toBeVisible()
    await projectCard.getByRole('button', { name: 'Open project' }).click()
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Reload application' })).toHaveCount(0)
  }

  await context.close()
})

test('physical mouse wheel always zooms the canvas and a maximised timeline locks camera dragging', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const canvas = page.locator('.canvas-surface canvas')
  const stage = page.locator('.canvas-stage')
  const zoomLabel = page.getByRole('toolbar', { name: 'Canvas zoom' }).locator('span').first()
  await page.getByRole('button', { name: 'Fit' }).click()
  await page.waitForTimeout(550)

  const wheelAt = async (point: { x: number, y: number }) => {
    const before = Number((await zoomLabel.textContent())?.replace('%', ''))
    await page.mouse.move(point.x, point.y)
    // Playwright's mouse.wheel drives Chromium's real mouse input path and
    // supplies the same legacy wheel signature as a physical wheel detent.
    await page.mouse.wheel(0, 100)
    await expect.poll(async () => Number((await zoomLabel.textContent())?.replace('%', ''))).toBeLessThan(before)
    await page.mouse.wheel(0, -100)
    await expect.poll(async () => Number((await zoomLabel.textContent())?.replace('%', ''))).toBe(before)
  }

  const centreOf = async (target: Locator) => {
    const box = await target.boundingBox()
    expect(box).not.toBeNull()
    return { x: box!.x + box!.width / 2, y: box!.y + box!.height / 2 }
  }
  const rawCanvasPoint = await canvas.evaluate((element) => {
    const bounds = element.getBoundingClientRect()
    for (let y = bounds.bottom - 32; y > bounds.top + 32; y -= 40) {
      for (let x = bounds.right - 32; x > bounds.left + 32; x -= 40) {
        const target = document.elementFromPoint(x, y)
        // The WebGL element lives inside a shadow root, so document-level hit
        // testing retargets uncovered canvas space to the shadow host.
        if (target === element || target?.classList.contains('canvas-surface')) return { x, y }
      }
    }
    return null
  })
  expect(rawCanvasPoint, 'Expected uncovered WebGL canvas space').not.toBeNull()

  // Prove wheel ownership at the WebGL surface and at both timeline overlays.
  await wheelAt(rawCanvasPoint!)
  await wheelAt(await centreOf(page.locator('.timeline-object-header').first()))
  await wheelAt(await centreOf(page.locator('.timeline-object-table').first()))

  // A trackpad-shaped two-axis event must continue to pan instead of zooming.
  const beforeTrackpadZoom = await zoomLabel.textContent()
  const transformBeforeTrackpad = Number(await canvas.getAttribute('data-camera-transform-count') || 0)
  await canvas.dispatchEvent('wheel', { deltaX: 12, deltaY: 8, bubbles: true, cancelable: true })
  await expect.poll(async () => Number(await canvas.getAttribute('data-camera-transform-count') || 0)).toBeGreaterThan(transformBeforeTrackpad)
  await expect(zoomLabel).toHaveText(beforeTrackpadZoom!)

  await page.getByRole('button', { name: 'Maximise timeline and table', exact: true }).first().click()
  await expect(stage).toHaveClass(/canvas-stage--timeline-maximised/)
  await page.waitForTimeout(120)
  const lockedTransformCount = Number(await canvas.getAttribute('data-camera-transform-count') || 0)
  const lockedCentres = await canvas.getAttribute('data-timeline-task-centers')
  const box = await canvas.boundingBox()
  expect(box).not.toBeNull()

  const timelinePlacement = () => page.evaluate(async () => {
    const boardId = location.pathname.match(/\/boards\/([^/]+)/)?.[1]
    const token = sessionStorage.getItem('costruct-token') || ''
    const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, {
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    })
    if (!response.ok) throw new Error(`Snapshot failed: ${response.status}`)
    const snapshot = await response.json() as { nodes: Array<{ node_type: string, x: number, y: number, width: number, height: number }> }
    const node = snapshot.nodes.find((candidate) => candidate.node_type === 'timeline')
    return node ? { x: node.x, y: node.y, width: node.width, height: node.height } : null
  })
  const lockedPlacement = await timelinePlacement()

  // Select-tool dragging on chart whitespace used to move the underlying
  // timeline node even though the maximised HTML frame itself looked fixed.
  await page.mouse.move(box!.x + box!.width * .82, box!.y + box!.height * .42)
  await page.mouse.down()
  await page.mouse.move(box!.x + box!.width * .66, box!.y + box!.height * .30, { steps: 6 })
  await page.mouse.up()
  await page.waitForTimeout(120)
  expect(await timelinePlacement()).toEqual(lockedPlacement)
  expect(Number(await canvas.getAttribute('data-camera-transform-count') || 0)).toBe(lockedTransformCount)
  expect(await canvas.getAttribute('data-timeline-task-centers')).toBe(lockedCentres)

  await page.getByRole('button', { name: 'Close maximised timeline view' }).click()
  await page.getByRole('button', { name: 'Pan', exact: true }).click()
  await page.getByRole('button', { name: 'Maximise timeline and table', exact: true }).first().click()
  await expect(stage).toHaveClass(/canvas-stage--timeline-maximised/)
  await page.waitForTimeout(120)
  const panLockedTransformCount = Number(await canvas.getAttribute('data-camera-transform-count') || 0)
  const panLockedCentres = await canvas.getAttribute('data-timeline-task-centers')

  // Dispatch directly to the backing canvas so this assertion cannot pass only
  // because an HTML timeline overlay happened to intercept the pointer.
  await canvas.dispatchEvent('pointerdown', {
    button: 0, buttons: 1, pointerId: 41, pointerType: 'mouse',
    clientX: box!.x + 180, clientY: box!.y + 150,
  })
  await canvas.dispatchEvent('pointermove', {
    button: 0, buttons: 1, pointerId: 41, pointerType: 'mouse',
    clientX: box!.x + 300, clientY: box!.y + 230,
  })
  await canvas.dispatchEvent('pointerup', {
    button: 0, buttons: 0, pointerId: 41, pointerType: 'mouse',
    clientX: box!.x + 300, clientY: box!.y + 230,
  })
  await page.waitForTimeout(120)
  expect(Number(await canvas.getAttribute('data-camera-transform-count') || 0)).toBe(panLockedTransformCount)
  expect(await canvas.getAttribute('data-timeline-task-centers')).toBe(panLockedCentres)
  expect(await timelinePlacement()).toEqual(lockedPlacement)

  await page.getByRole('button', { name: 'Close maximised timeline view' }).click()
  await context.close()
})

test('3D pan resolves continuously and does not reproject after input settles', async ({ browser }, testInfo) => {
  test.setTimeout(60_000)
  const context = await browser.newContext()
  await context.addInitScript(() => {
    if (location.origin !== 'null') localStorage.setItem('costruct:flow-animation', JSON.stringify({
      speed: 'static', style: 'dots', dotSpacing: 100,
    }))
  })
  const page = await loginAndOpen(context)
  await page.getByRole('button', { name: 'Switch to 3D' }).click()
  await page.getByRole('button', { name: 'Fit' }).click()
  await page.waitForTimeout(500)

  const canvas = page.locator('.canvas-surface canvas')
  await expect(canvas).toBeVisible()
  const stage = page.locator('.canvas-stage')
  const before = await stage.screenshot()
  const readGeometry = () => Promise.all([
    canvas.getAttribute('data-timeline-task-centers'),
    canvas.getAttribute('data-timeline-lane-centers'),
    canvas.getAttribute('data-bpmn-node-centers'),
  ])
  const readSurfaceTransforms = () => page.locator('.timeline-object-frame, .timeline-table-resize-controls').evaluateAll((elements) =>
    elements.map((element) => ({
      className: element.className,
      transform: (element as HTMLElement).style.transform,
    })))
  const screenshotDifference = (left: Buffer, right: Buffer) => page.evaluate(async ({ leftSource, rightSource }) => {
    const decode = (source: string) => new Promise<HTMLImageElement>((resolve, reject) => {
      const image = new Image()
      image.onload = () => resolve(image)
      image.onerror = reject
      image.src = `data:image/png;base64,${source}`
    })
    const [leftImage, rightImage] = await Promise.all([decode(leftSource), decode(rightSource)])
    if (leftImage.width !== rightImage.width || leftImage.height !== rightImage.height) return { changedRatio: 1, rmse: 255 }
    const surface = document.createElement('canvas')
    surface.width = leftImage.width
    surface.height = leftImage.height
    const context = surface.getContext('2d', { willReadFrequently: true })!
    context.drawImage(leftImage, 0, 0)
    const leftPixels = context.getImageData(0, 0, surface.width, surface.height).data
    context.clearRect(0, 0, surface.width, surface.height)
    context.drawImage(rightImage, 0, 0)
    const rightPixels = context.getImageData(0, 0, surface.width, surface.height).data
    let changed = 0
    let squaredError = 0
    for (let index = 0; index < leftPixels.length; index += 4) {
      const difference = Math.max(
        Math.abs(leftPixels[index] - rightPixels[index]),
        Math.abs(leftPixels[index + 1] - rightPixels[index + 1]),
        Math.abs(leftPixels[index + 2] - rightPixels[index + 2]),
        Math.abs(leftPixels[index + 3] - rightPixels[index + 3]),
      )
      if (difference > 12) changed += 1
      squaredError += difference * difference
    }
    const pixels = leftPixels.length / 4
    return { changedRatio: changed / pixels, rmse: Math.sqrt(squaredError / pixels) }
  }, { leftSource: left.toString('base64'), rightSource: right.toString('base64') })

  const wheelPresentedStart = Number(await canvas.getAttribute('data-presented-frame-count') || 0)
  const wheelRenderStart = Number(await canvas.getAttribute('data-full-render-count') || 0)
  await canvas.dispatchEvent('wheel', { deltaX: 36, deltaY: 18, bubbles: true, cancelable: true })
  await expect.poll(async () => Number(await canvas.getAttribute('data-presented-frame-count') || 0))
    .toBeGreaterThan(wheelPresentedStart)
  expect(Number(await canvas.getAttribute('data-full-render-count') || 0)).toBeGreaterThan(wheelRenderStart)
  await page.waitForTimeout(40)
  const wheelDuring = await stage.screenshot()
  const wheelRenderDuring = Number(await canvas.getAttribute('data-full-render-count') || 0)
  expect(wheelDuring.equals(before)).toBe(false)
  const wheelGeometry = await readGeometry()
  const wheelSurfaces = await readSurfaceTransforms()
  expect(wheelGeometry.some((value) => Boolean(value && value !== '{}'))).toBe(true)

  await page.waitForTimeout(260)
  const wheelSettled = await stage.screenshot()
  expect(await readGeometry()).toEqual(wheelGeometry)
  expect(await readSurfaceTransforms()).toEqual(wheelSurfaces)
  expect(Number(await canvas.getAttribute('data-full-render-count') || 0)).toBe(wheelRenderDuring)
  const wheelDifference = await screenshotDifference(wheelDuring, wheelSettled)
  expect(wheelDifference.changedRatio).toBeLessThan(.005)
  expect(wheelDifference.rmse).toBeLessThan(5)

  const bounds = await stage.boundingBox()
  expect(bounds).not.toBeNull()
  const from = { x: bounds!.x + bounds!.width * .55, y: bounds!.y + bounds!.height * .48 }
  const to = { x: from.x + 84, y: from.y + 46 }
  const dragPresentedStart = Number(await canvas.getAttribute('data-presented-frame-count') || 0)
  const dragRenderStart = Number(await canvas.getAttribute('data-full-render-count') || 0)
  await page.mouse.move(from.x, from.y)
  await page.mouse.down({ button: 'middle' })
  await page.mouse.move(to.x, to.y)
  await expect.poll(async () => Number(await canvas.getAttribute('data-presented-frame-count') || 0))
    .toBeGreaterThan(dragPresentedStart)
  expect(Number(await canvas.getAttribute('data-full-render-count') || 0)).toBeGreaterThan(dragRenderStart)
  await page.waitForTimeout(40)
  const dragDuring = await stage.screenshot()
  const dragRenderDuring = Number(await canvas.getAttribute('data-full-render-count') || 0)
  const dragGeometry = await readGeometry()
  const dragSurfaces = await readSurfaceTransforms()
  await page.mouse.up({ button: 'middle' })

  await page.waitForTimeout(260)
  const dragSettled = await stage.screenshot()
  expect(await readGeometry()).toEqual(dragGeometry)
  expect(await readSurfaceTransforms()).toEqual(dragSurfaces)
  expect(Number(await canvas.getAttribute('data-full-render-count') || 0)).toBe(dragRenderDuring)
  const dragDifference = await screenshotDifference(dragDuring, dragSettled)
  expect(dragDifference.changedRatio).toBeLessThan(.005)
  expect(dragDifference.rmse).toBeLessThan(5)

  await testInfo.attach('3d-pan-before', { body: before, contentType: 'image/png' })
  await testInfo.attach('3d-wheel-pan-during', { body: wheelDuring, contentType: 'image/png' })
  await testInfo.attach('3d-wheel-pan-settled', { body: wheelSettled, contentType: 'image/png' })
  await testInfo.attach('3d-drag-pan-during', { body: dragDuring, contentType: 'image/png' })
  await testInfo.attach('3d-drag-pan-settled', { body: dragSettled, contentType: 'image/png' })
  await page.getByRole('button', { name: 'Switch to 2D' }).click()
  await page.getByRole('button', { name: 'Fit' }).click()
  await expect(page.locator('.sync-status')).toContainText('saved')
  await context.close()
})

test('live dragging pauses incident flow while unrelated animation continues', async ({ browser }, testInfo) => {
  const context = await browser.newContext()
  await context.addInitScript(() => {
    if (location.origin !== 'null') localStorage.setItem('costruct:flow-animation', JSON.stringify({
      speed: 'normal', style: 'dots', dotSpacing: 40,
    }))
  })
  const page = await loginAndOpen(context)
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
    const board = await request('/boards', { method: 'POST', body: JSON.stringify({ project_id: projectId, name: 'Animated live drag fixture' }) })
    const [dragNodeId, incidentTargetId, unrelatedSourceId, unrelatedTargetId] = Array.from({ length: 4 }, () => crypto.randomUUID())
    const nodes = [
      { id: dragNodeId, x: -260, y: -80, label: 'Drag target' },
      { id: incidentTargetId, x: 100, y: -80, label: 'Incident target' },
      { id: unrelatedSourceId, x: -260, y: 180, label: 'Unrelated source' },
      { id: unrelatedTargetId, x: 100, y: 180, label: 'Unrelated target' },
    ].map((node, index) => ({
      entity: 'node', action: 'create', id: node.id, data: {
        node_type: 'rect', x: node.x, y: node.y, width: 160, height: 90,
        style: { fill: '#172033', stroke: '#64748b', textColor: '#e2e8f0' },
        label: { text: node.label, fontSize: 14 }, layer_index: 0, lift: 0, parent_node_id: null,
        locked: false, hidden: false, payload: {}, sort_order: index,
      },
    }))
    const edges = [
      {
        id: crypto.randomUUID(), source: dragNodeId, target: incidentTargetId,
        label: 'Incident animated relationship', lineStyle: 'dashed', sortOrder: 4,
      },
      {
        id: crypto.randomUUID(), source: unrelatedSourceId, target: unrelatedTargetId,
        label: 'Unrelated animated relationship', lineStyle: 'solid', sortOrder: 5,
      },
    ].map((edge) => ({
      entity: 'edge', action: 'create', id: edge.id, data: {
        source_node_id: edge.source, target_node_id: edge.target, source: {}, target: {}, waypoints: [],
        routing: 'smoothstep', style: { stroke: '#6d87a3', width: 1.5, animated: true, lineStyle: edge.lineStyle },
        label: edge.label, directed: true, rewirable: true, sort_order: edge.sortOrder,
      },
    }))
    await request(`/boards/${board.id}/operations`, {
      method: 'POST',
      body: JSON.stringify({
        clientRequestId: `animated-live-drag-${crypto.randomUUID()}`,
        baseRevision: Number(board.revision) || 0,
        operations: [...nodes, ...edges],
      }),
    })
    return {
      boardId: board.id as string, projectId, token, dragNodeId,
      incidentEdgeId: edges[0].id, unrelatedEdgeId: edges[1].id,
      canonicalPosition: { x: -260, y: -80 },
    }
  }, { projectId: projectId! })

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()
    const canvas = page.locator('.canvas-surface canvas')
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-node-count') || 0)).toBe(4)
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-edge-count') || 0)).toBe(2)
    await page.getByRole('button', { name: 'Fit' }).click()
    await page.waitForTimeout(500)
    await expect.poll(async () => Number(await canvas.getAttribute('data-animated-edge-count') || 0)).toBe(2)
    const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
    const center = centers[fixture.dragNodeId]
    expect(center).toBeTruthy()
    const canvasBounds = await canvas.boundingBox()
    expect(canvasBounds).not.toBeNull()
    const dragX = canvasBounds!.x + center.x
    const dragY = canvasBounds!.y + center.y

    // Begin on an unselected node: selection and retained-part acquisition must
    // share this first gesture without rebuilding the scene under the pointer.
    const beforeDirectDrag = await nodeDragDiagnostics(canvas)
    await page.mouse.move(dragX, dragY)
    await page.mouse.down()
    await page.mouse.move(dragX + 3, dragY + 3)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('live-object')
    await page.waitForTimeout(60)
    const dragStart = await nodeDragDiagnostics(canvas)
    expect(dragStart.nodeId).toBe(fixture.dragNodeId)
    expect(dragStart.canonicalPosition).toEqual(fixture.canonicalPosition)
    expect(dragStart.fullRenders).toBe(beforeDirectDrag.fullRenders)
    expect(dragStart.commits).toBe(beforeDirectDrag.commits)
    expect(dragStart.selectionReacquired).toBe(true)
    expect(dragStart.transientScreenBounds).not.toBeNull()
    expect(dragStart.livePartCount).toBeGreaterThan(0)
    expect(dragStart.incidentEdgeCount).toBe(1)
    expect(dragStart.pausedParticleCount).toBeGreaterThan(0)
    expect(dragStart.animatedEdges).toBe(2)
    expect(dragStart.animatedParticles).toBeGreaterThan(dragStart.pausedParticleCount)
    const startRoute = dragStart.incidentEdgeRoutes.find((route) => route.id === fixture.incidentEdgeId)
    expect(startRoute).toMatchObject({ dashed: true, directed: true, label: 'Incident animated relationship' })
    expect(startRoute!.points.length).toBeGreaterThan(2)
    expect(startRoute!.bounds.width).toBeGreaterThan(0)
    expect(dragStart.particleSamples.find((sample) => sample.id === fixture.incidentEdgeId)?.paused).toBe(true)
    expect(dragStart.particleSamples.find((sample) => sample.id === fixture.unrelatedEdgeId)?.paused).toBe(false)

    await page.mouse.move(dragX + 63, dragY + 35, { steps: 12 })
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).transientScreenBounds?.x || 0)
      .toBeGreaterThan(dragStart.transientScreenBounds!.x + 35)
    const held = await nodeDragDiagnostics(canvas)
    expect(held.canonicalPosition).toEqual(dragStart.canonicalPosition)
    expect(held.fullRenders).toBe(dragStart.fullRenders)
    expect(held.commits).toBe(dragStart.commits)
    expect(held.pausedParticleCount).toBe(dragStart.pausedParticleCount)
    const heldRoute = held.incidentEdgeRoutes.find((route) => route.id === fixture.incidentEdgeId)
    expect(heldRoute).toBeTruthy()
    expect(heldRoute).toMatchObject({ dashed: true, directed: true, label: 'Incident animated relationship' })
    expect(heldRoute!.bounds).not.toEqual(startRoute!.bounds)
    const startNodeCenter = {
      x: dragStart.transientScreenBounds!.x + dragStart.transientScreenBounds!.width / 2,
      y: dragStart.transientScreenBounds!.y + dragStart.transientScreenBounds!.height / 2,
    }
    const heldNodeCenter = {
      x: held.transientScreenBounds!.x + held.transientScreenBounds!.width / 2,
      y: held.transientScreenBounds!.y + held.transientScreenBounds!.height / 2,
    }
    expect((heldRoute!.points[0].x - startRoute!.points[0].x) - (heldNodeCenter.x - startNodeCenter.x)).toBeCloseTo(0, 1)
    expect((heldRoute!.points[0].y - startRoute!.points[0].y) - (heldNodeCenter.y - startNodeCenter.y)).toBeCloseTo(0, 1)
    expect(heldRoute!.points.at(-1)!.x).toBeCloseTo(startRoute!.points.at(-1)!.x, 2)
    expect(heldRoute!.points.at(-1)!.y).toBeCloseTo(startRoute!.points.at(-1)!.y, 2)
    const incidentAtRest = held.particleSamples.find((sample) => sample.id === fixture.incidentEdgeId)
    const unrelatedAtRest = held.particleSamples.find((sample) => sample.id === fixture.unrelatedEdgeId)
    expect(incidentAtRest).toBeTruthy()
    expect(unrelatedAtRest).toBeTruthy()
    const presentedWhileHeld = held.presentedFrames
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).presentedFrames)
      .toBeGreaterThan(presentedWhileHeld + 2)
    const afterAnimation = await nodeDragDiagnostics(canvas)
    const incidentAfter = afterAnimation.particleSamples.find((sample) => sample.id === fixture.incidentEdgeId)
    const unrelatedAfter = afterAnimation.particleSamples.find((sample) => sample.id === fixture.unrelatedEdgeId)
    expect(incidentAfter?.phase).toBe(incidentAtRest!.phase)
    expect(incidentAfter?.positions).toEqual(incidentAtRest!.positions)
    expect(unrelatedAfter?.phase).not.toBe(unrelatedAtRest!.phase)
    expect(unrelatedAfter?.positions).not.toEqual(unrelatedAtRest!.positions)
    await testInfo.attach('animated-live-edge-drag.png', { body: await page.screenshot(), contentType: 'image/png' })

    await page.mouse.up()
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('none')
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).selectionReacquired).toBe(false)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).commits).toBe(dragStart.commits + 1)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).fullRenders).toBe(dragStart.fullRenders + 1)
    const released = await nodeDragDiagnostics(canvas)
    expect(released.incidentEdgeRoutes).toEqual([])
    expect(released.particleSamples).toEqual([])
    expect(released.pausedParticleCount).toBe(0)
    expect(released.animatedEdges).toBe(2)
    expect(released.animatedParticles).toBeGreaterThan(0)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).presentedFrames)
      .toBeGreaterThan(released.presentedFrames + 2)
  } finally {
    await deleteFixtureBoard(page, context, fixture.boardId, fixture.token)
  }
})

test('default layer opens focused and inactive background content cannot intercept drawing', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async (projectId) => {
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
      method: 'POST', body: JSON.stringify({ project_id: projectId, name: 'Focused layer fixture' }),
    })
    const groundId = crypto.randomUUID()
    const contentId = crypto.randomUUID()
    const configured = await request(`/boards/${board.id}`, {
      method: 'PATCH', body: JSON.stringify({
        layers: [
          { id: crypto.randomUUID(), name: 'Ground' },
          { id: crypto.randomUUID(), name: 'Content', isDefault: true },
        ],
      }),
    })
    await request(`/boards/${board.id}/operations`, {
      method: 'POST', body: JSON.stringify({
        clientRequestId: crypto.randomUUID(), baseRevision: configured.revision,
        operations: [
          { entity: 'node', action: 'create', id: groundId, data: {
            node_type: 'image', x: 40, y: 80, width: 300, height: 220,
            style: {}, label: { text: 'Background image' }, layer_index: 0, lift: 0,
            parent_node_id: null, locked: false, hidden: false,
            payload: { src: '/legacy-image-placeholder.svg' }, sort_order: 0,
          } },
          { entity: 'node', action: 'create', id: contentId, data: {
            node_type: 'rect', x: 540, y: 100, width: 180, height: 110,
            style: { fill: '#172033' }, label: { text: 'Active content' }, layer_index: 1, lift: 0,
            parent_node_id: null, locked: false, hidden: false, payload: {}, sort_order: 1,
          } },
        ],
      }),
    })
    return { boardId: board.id as string, token, groundId, contentId }
  }, projectId!)

  try {
    await page.goto(`/projects/${projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    await page.getByRole('button', { name: 'Layers' }).click()
    const contentRow = page.getByText('Content', { exact: true }).locator('..').locator('..')
    const groundRow = page.getByText('Ground', { exact: true }).locator('..').locator('..')
    await expect(contentRow).toHaveAttribute('aria-current', 'true')
    await expect(page.getByRole('button', { name: 'Content is the default layer', exact: true })).toHaveAttribute('aria-pressed', 'true')

    const canvas = page.locator('.canvas-surface canvas')
    const canvasBounds = await canvas.boundingBox()
    expect(canvasBounds).not.toBeNull()
    await expect.poll(async () => {
      const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
      return centers[fixture.groundId] || null
    }).not.toBeNull()
    const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
    const point = centers[fixture.groundId]
    expect(point).toBeTruthy()

    await page.mouse.click(canvasBounds!.x + point.x, canvasBounds!.y + point.y)
    await expect(contentRow).toHaveAttribute('aria-current', 'true')
    await expect(groundRow).not.toHaveAttribute('aria-current', 'true')

    await page.getByRole('button', { name: 'Rectangle' }).click()
    await page.mouse.click(canvasBounds!.x + point.x, canvasBounds!.y + point.y)
    await expect(page.locator('.sync-status')).toContainText('saved')
    await expect.poll(async () => page.evaluate(async ({ boardId, token, originalIds }) => {
      const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
      const snapshot = await response.json() as { nodes: Array<{ id: string; node_type: string; layer_index: number }> }
      return snapshot.nodes.some((node) => !originalIds.includes(node.id) && node.node_type === 'rect' && node.layer_index === 1)
    }, { boardId: fixture.boardId, token: fixture.token, originalIds: [fixture.groundId, fixture.contentId] })).toBe(true)
  } finally {
    await deleteFixtureBoard(page, context, fixture.boardId, fixture.token)
  }
})

test('small visual groups and multi-selections drag live until the fixed complexity budget is exceeded', async ({ browser }, testInfo) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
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
      method: 'POST', body: JSON.stringify({ project_id: projectId, name: 'Complexity-budgeted live drag fixture' }),
    })
    const ids = {
      simpleGroup: crypto.randomUUID(), simpleFirst: crypto.randomUUID(), simpleSecond: crypto.randomUUID(),
      simpleExternal: crypto.randomUUID(), simpleInternalEdge: crypto.randomUUID(), simpleExternalEdge: crypto.randomUUID(),
      multiFirst: crypto.randomUUID(), multiSecond: crypto.randomUUID(),
      atLimitGroup: crypto.randomUUID(), overLimitGroup: crypto.randomUUID(),
    }
    const common = { layer_index: 0, locked: false, hidden: false }
    const group = (id: string, label: string, x: number, y: number, width: number, height: number, sort_order: number) => ({
      id, node_type: 'container', x, y, width, height, lift: -1, parent_node_id: null,
      style: { fill: '#172033', stroke: '#64748b', textColor: '#e2e8f0' },
      label: { text: label, anchor: 'header', fontSize: 14, textAlign: 'left', verticalAlign: 'top' },
      payload: { visualGroup: true, visualGroupVersion: 1 }, sort_order, ...common,
    })
    const shape = (id: string, label: string, x: number, y: number, width: number, height: number, parent_node_id: string | null, sort_order: number) => ({
      id, node_type: 'rect', x, y, width, height, lift: 0, parent_node_id,
      style: { fill: '#1d3655', stroke: '#6d87a3', textColor: '#eef4fb' },
      label: { text: label, anchor: 'inside', fontSize: 13 }, payload: {}, sort_order, ...common,
    })
    const atLimitChildren = Array.from({ length: 99 }, (_, index) => shape(
      crypto.randomUUID(), `At-limit ${index + 1}`,
      8 + (index % 11) * 22, 190 + Math.floor(index / 11) * 7,
      16, 5, ids.atLimitGroup, 20 + index,
    ))
    const overLimitChildren = Array.from({ length: 100 }, (_, index) => shape(
      crypto.randomUUID(), `Over-limit ${index + 1}`,
      298 + (index % 11) * 22, 190 + Math.floor(index / 11) * 7,
      16, 5, ids.overLimitGroup, 200 + index,
    ))
    overLimitChildren[0].hidden = true
    overLimitChildren[1].layer_index = 1
    const nodes = [
      group(ids.simpleGroup, 'Simple visual group', -420, -220, 300, 260, 0),
      shape(ids.simpleFirst, 'Grouped activity one', -380, -40, 100, 70, ids.simpleGroup, 1),
      shape(ids.simpleSecond, 'Grouped activity two', -250, -40, 100, 70, ids.simpleGroup, 2),
      shape(ids.simpleExternal, 'External activity', -620, -40, 100, 70, null, 3),
      shape(ids.multiFirst, 'Multi one', -80, -190, 100, 70, null, 4),
      shape(ids.multiSecond, 'Multi two', 60, -190, 100, 70, null, 5),
      group(ids.atLimitGroup, 'At budget group', 0, 20, 260, 260, 6),
      group(ids.overLimitGroup, 'Over budget group', 290, 20, 260, 260, 7),
      ...atLimitChildren,
      ...overLimitChildren,
    ]
    const edges = [
      { id: ids.simpleInternalEdge, source: ids.simpleFirst, target: ids.simpleSecond, label: 'Internal group flow' },
      { id: ids.simpleExternalEdge, source: ids.simpleSecond, target: ids.simpleExternal, label: 'External group flow' },
    ]
    const configuredBoard = await request(`/boards/${board.id}`, {
      method: 'PATCH', body: JSON.stringify({
        layers: [
          { id: crypto.randomUUID(), name: 'Ground' },
          { id: crypto.randomUUID(), name: 'Hidden drag fixture', hidden: true },
        ],
      }),
    })
    await request(`/boards/${board.id}/operations`, {
      method: 'POST', body: JSON.stringify({
        clientRequestId: `live-group-${crypto.randomUUID()}`,
        baseRevision: Number(configuredBoard.revision) || 0,
        operations: [
          ...nodes.map(({ id, ...data }) => ({ entity: 'node', action: 'create', id, data })),
          ...edges.map((edge, index) => ({
            entity: 'edge', action: 'create', id: edge.id, data: {
              source_node_id: edge.source, target_node_id: edge.target, source: {}, target: {}, waypoints: [],
              routing: 'smoothstep', style: { stroke: '#6d87a3', width: 1.5, animated: false, lineStyle: 'solid' },
              label: edge.label, directed: true, rewirable: true, sort_order: nodes.length + index,
            },
          })),
        ],
      }),
    })
    return { boardId: board.id as string, projectId, token, ids, totalNodes: nodes.length, totalEdges: edges.length }
  }, { projectId: projectId! })

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const canvas = page.locator('.canvas-surface canvas')
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-node-count') || 0)).toBe(fixture.totalNodes)
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-edge-count') || 0)).toBe(fixture.totalEdges)
    const bounds = await canvas.boundingBox()
    expect(bounds).not.toBeNull()
    const centerFor = async (id: string) => {
      const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
      const center = centers[id]
      expect(center, `Missing projected center for ${id}`).toBeTruthy()
      return { x: bounds!.x + center.x, y: bounds!.y + center.y }
    }
    const persistedPositionsFor = (nodeIds: string[]) => page.evaluate(async ({ boardId, token, ids }) => {
      const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
      if (!response.ok) throw new Error(`Snapshot read failed: ${response.status}`)
      const snapshot = await response.json() as { nodes: Array<{ id: string; x: number; y: number }> }
      return Object.fromEntries(ids.map((id) => {
        const node = snapshot.nodes.find((candidate) => candidate.id === id)
        return [id, node ? { x: node.x, y: node.y } : null]
      }))
    }, { boardId: fixture.boardId, token: fixture.token, ids: nodeIds })
    const simpleNodeIds = [fixture.ids.simpleGroup, fixture.ids.simpleFirst, fixture.ids.simpleSecond]
    const simpleCanonical = {
      [fixture.ids.simpleGroup]: { x: -420, y: -220 },
      [fixture.ids.simpleFirst]: { x: -380, y: -40 },
      [fixture.ids.simpleSecond]: { x: -250, y: -40 },
    }
    const beginDrag = async (id: string) => {
      const point = await centerFor(id)
      await page.mouse.move(point.x, point.y)
      await page.mouse.down()
      await page.mouse.move(point.x + 3, point.y + 3)
      return point
    }
    const toolbar = page.getByRole('toolbar', { name: 'Selected node actions' })
    const disableToolbarHitTesting = async () => toolbar.evaluate((element) => { (element as HTMLElement).style.pointerEvents = 'none' })

    let point = await centerFor(fixture.ids.simpleGroup)
    await page.mouse.click(point.x, point.y)
    await expect(toolbar).toContainText('Simple visual group · 2 items')
    await disableToolbarHitTesting()
    point = await beginDrag(fixture.ids.simpleGroup)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('live-object')
    const groupStart = await nodeDragDiagnostics(canvas)
    expect(groupStart.liveNodeCount).toBe(3)
    expect(groupStart.livePartCount).toBeGreaterThanOrEqual(3)
    expect(groupStart.fallbackReason).toBe('none')
    expect(groupStart.previewNodes).toBe(0)
    expect(groupStart.canonicalPosition).toEqual({ x: -420, y: -220 })
    expect(new Set(groupStart.liveNodePositions.map((position) => position.id))).toEqual(new Set(simpleNodeIds))
    expect(new Set(groupStart.liveNodeScreenBounds.map((display) => display.id))).toEqual(new Set(simpleNodeIds))
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).incidentEdgeCount).toBe(2)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).incidentEdgeRoutes.length).toBe(2)
    const groupRoutesAtStart = (await nodeDragDiagnostics(canvas)).incidentEdgeRoutes
    expect(new Set(groupRoutesAtStart.map((route) => route.id))).toEqual(new Set([
      fixture.ids.simpleInternalEdge,
      fixture.ids.simpleExternalEdge,
    ]))
    await page.mouse.move(point.x + 55, point.y + 34, { steps: 12 })
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).transientScreenBounds?.x || 0)
      .toBeGreaterThan(groupStart.transientScreenBounds!.x + 30)
    await expect.poll(async () => JSON.stringify((await nodeDragDiagnostics(canvas)).incidentEdgeRoutes))
      .not.toBe(JSON.stringify(groupRoutesAtStart))
    const groupHeld = await nodeDragDiagnostics(canvas)
    expect(groupHeld.mode).toBe('live-object')
    expect(groupHeld.liveNodeCount).toBe(3)
    expect(groupHeld.fullRenders).toBe(groupStart.fullRenders)
    expect(groupHeld.commits).toBe(groupStart.commits)
    const startPositions = new Map(groupStart.liveNodePositions.map((position) => [position.id, position]))
    const heldPositions = new Map(groupHeld.liveNodePositions.map((position) => [position.id, position]))
    const startDisplayBounds = new Map(groupStart.liveNodeScreenBounds.map((display) => [display.id, display.bounds]))
    const heldDisplayBounds = new Map(groupHeld.liveNodeScreenBounds.map((display) => [display.id, display.bounds]))
    const rootDelta = {
      x: heldPositions.get(fixture.ids.simpleGroup)!.x - startPositions.get(fixture.ids.simpleGroup)!.x,
      y: heldPositions.get(fixture.ids.simpleGroup)!.y - startPositions.get(fixture.ids.simpleGroup)!.y,
    }
    expect(rootDelta.x).toBeGreaterThan(0)
    expect(rootDelta.y).toBeGreaterThan(0)
    for (const id of [fixture.ids.simpleFirst, fixture.ids.simpleSecond]) {
      expect(heldPositions.get(id)!.x - startPositions.get(id)!.x).toBeCloseTo(rootDelta.x, 5)
      expect(heldPositions.get(id)!.y - startPositions.get(id)!.y).toBeCloseTo(rootDelta.y, 5)
    }
    for (const id of simpleNodeIds) {
      const before = startDisplayBounds.get(id)!
      const after = heldDisplayBounds.get(id)!
      expect(Math.hypot(after.x - before.x, after.y - before.y)).toBeGreaterThan(20)
    }
    expect(groupHeld.incidentEdgeRoutes).not.toEqual(groupRoutesAtStart)
    await expect.poll(() => persistedPositionsFor(simpleNodeIds)).toEqual(simpleCanonical)
    await testInfo.attach('live-visual-group-drag.png', { body: await page.screenshot(), contentType: 'image/png' })
    const committedGroupPositions = Object.fromEntries(simpleNodeIds.map((id) => {
      const position = heldPositions.get(id)!
      return [id, { x: position.x, y: position.y }]
    }))
    await page.mouse.up()
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).commits).toBe(groupStart.commits + 1)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).fullRenders).toBe(groupStart.fullRenders + 1)
    await expect.poll(() => persistedPositionsFor(simpleNodeIds)).toEqual(committedGroupPositions)
    const undo = page.getByRole('button', { name: 'Undo' })
    await expect(undo).toBeEnabled()
    await undo.click()
    await expect.poll(() => persistedPositionsFor(simpleNodeIds)).toEqual(simpleCanonical)

    const first = await centerFor(fixture.ids.multiFirst)
    const second = await centerFor(fixture.ids.multiSecond)
    await page.mouse.click(first.x, first.y)
    await page.keyboard.down('Control')
    await page.mouse.click(second.x, second.y)
    await page.keyboard.up('Control')
    await expect(toolbar).toContainText('2 objects')
    await disableToolbarHitTesting()
    point = await beginDrag(fixture.ids.multiSecond)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('live-object')
    const multiStart = await nodeDragDiagnostics(canvas)
    expect(multiStart.liveNodeCount).toBe(2)
    expect(multiStart.fallbackReason).toBe('none')
    const multiStartBounds = new Map(multiStart.liveNodeScreenBounds.map((display) => [display.id, display.bounds]))
    expect(new Set(multiStartBounds.keys())).toEqual(new Set([fixture.ids.multiFirst, fixture.ids.multiSecond]))
    await page.mouse.move(point.x + 42, point.y + 26, { steps: 8 })
    await expect.poll(async () => {
      const display = (await nodeDragDiagnostics(canvas)).liveNodeScreenBounds
        .find((candidate) => candidate.id === fixture.ids.multiSecond)
      return display?.bounds.x || 0
    }).toBeGreaterThan(multiStartBounds.get(fixture.ids.multiSecond)!.x + 20)
    const multiHeld = await nodeDragDiagnostics(canvas)
    expect(multiHeld.fullRenders).toBe(multiStart.fullRenders)
    expect(multiHeld.commits).toBe(multiStart.commits)
    const multiHeldBounds = new Map(multiHeld.liveNodeScreenBounds.map((display) => [display.id, display.bounds]))
    for (const id of [fixture.ids.multiFirst, fixture.ids.multiSecond]) {
      const before = multiStartBounds.get(id)!
      const after = multiHeldBounds.get(id)!
      expect(Math.hypot(after.x - before.x, after.y - before.y)).toBeGreaterThan(20)
    }
    await page.mouse.up()
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).commits).toBe(multiStart.commits + 1)

    point = await centerFor(fixture.ids.atLimitGroup)
    await page.mouse.click(point.x, point.y)
    await expect(toolbar).toContainText('At budget group · 99 items')
    await disableToolbarHitTesting()
    point = await beginDrag(fixture.ids.atLimitGroup)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('live-object')
    const atLimitStart = await nodeDragDiagnostics(canvas)
    expect(atLimitStart.liveBudget.maximumNodes).toBe(100)
    expect(atLimitStart.liveNodeCount).toBe(100)
    expect(atLimitStart.fallbackReason).toBe('none')
    expect(atLimitStart.previewNodes).toBe(0)
    await page.mouse.move(point.x + 24, point.y + 18, { steps: 8 })
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).previewFrames).toBeGreaterThan(atLimitStart.previewFrames)
    const atLimitFrameMs = Number(await canvas.getAttribute('data-frame-present-ms') || 0)
    expect(atLimitFrameMs).toBeGreaterThan(0)
    expect(atLimitFrameMs).toBeLessThanOrEqual(CANVAS_SCENE_BUDGET.maximumFramePresentMs)
    expect((await nodeDragDiagnostics(canvas)).fullRenders).toBe(atLimitStart.fullRenders)
    await page.mouse.up()

    point = await centerFor(fixture.ids.overLimitGroup)
    await page.mouse.click(point.x, point.y)
    await expect(toolbar).toContainText('Over budget group · 100 items')
    await disableToolbarHitTesting()
    point = await beginDrag(fixture.ids.overLimitGroup)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('outline')
    const overLimit = await nodeDragDiagnostics(canvas)
    expect(overLimit.liveNodeCount).toBe(0)
    expect(overLimit.fallbackReason).toBe('node-budget')
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).previewNodes).toBe(99)
    await page.mouse.up()

    const switchTo3D = page.getByRole('button', { name: 'Switch to 3D' })
    await switchTo3D.click()
    await expect(page.getByRole('button', { name: 'Switch to 2D' })).toBeVisible()
    await page.waitForTimeout(550)

    point = await centerFor(fixture.ids.atLimitGroup)
    await page.mouse.click(point.x, point.y)
    await expect(toolbar).toContainText('At budget group · 99 items')
    await disableToolbarHitTesting()
    point = await beginDrag(fixture.ids.atLimitGroup)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('live-object')
    const projectedAtLimitStart = await nodeDragDiagnostics(canvas)
    expect(projectedAtLimitStart.liveNodeCount).toBe(100)
    await page.mouse.move(point.x + 22, point.y + 16, { steps: 8 })
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).previewFrames)
      .toBeGreaterThan(projectedAtLimitStart.previewFrames)
    const projectedAtLimitFrameMs = Number(await canvas.getAttribute('data-frame-present-ms') || 0)
    expect(projectedAtLimitFrameMs).toBeGreaterThan(0)
    expect(projectedAtLimitFrameMs).toBeLessThanOrEqual(CANVAS_SCENE_BUDGET.maximumFramePresentMs)
    expect((await nodeDragDiagnostics(canvas)).fullRenders).toBe(projectedAtLimitStart.fullRenders)
    await page.mouse.up()
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('none')

    point = await centerFor(fixture.ids.simpleGroup)
    await page.mouse.click(point.x, point.y)
    await expect(toolbar).toContainText('Simple visual group · 2 items')
    await disableToolbarHitTesting()
    point = await beginDrag(fixture.ids.simpleGroup)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('live-object')
    const projectedStart = await nodeDragDiagnostics(canvas)
    expect(projectedStart.liveNodeCount).toBe(3)
    await page.mouse.move(point.x + 38, point.y + 24, { steps: 8 })
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).transientWorldBounds?.x || 0)
      .toBeGreaterThan(projectedStart.transientWorldBounds!.x + 10)
    const projectedHeld = await nodeDragDiagnostics(canvas)
    const presentedBeforeCamera = projectedHeld.presentedFrames
    await page.mouse.wheel(0, -100)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).fullRenders).toBeGreaterThan(projectedHeld.fullRenders)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).presentedFrames).toBeGreaterThan(presentedBeforeCamera)
    const reprojected = await nodeDragDiagnostics(canvas)
    expect(reprojected.mode).toBe('live-object')
    expect(reprojected.liveNodeCount).toBe(3)
    expect(reprojected.fallbackReason).toBe('none')
    expect(reprojected.commits).toBe(projectedStart.commits)
    expect(reprojected.transientScreenBounds).not.toEqual(projectedHeld.transientScreenBounds)
    const beforeCancelFullRenders = reprojected.fullRenders
    await canvas.dispatchEvent('pointercancel', {
      pointerId: 1, pointerType: 'mouse', isPrimary: true, buttons: 0, bubbles: true,
      clientX: point.x + 38, clientY: point.y + 24,
    })
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('none')
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).fullRenders).toBeGreaterThan(beforeCancelFullRenders)
    const cancelled = await nodeDragDiagnostics(canvas)
    expect(cancelled.commits).toBe(projectedStart.commits)
    expect(cancelled.liveNodeCount).toBe(0)
    expect(cancelled.livePartCount).toBe(0)
    await expect.poll(() => persistedPositionsFor(simpleNodeIds)).toEqual(simpleCanonical)
    await page.mouse.up()
  } finally {
    await deleteFixtureBoard(page, context, fixture.boardId, fixture.token)
  }
})

test('3D hybrid dragging keeps projected leaf objects live and cancels canonically', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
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
      method: 'POST', body: JSON.stringify({ project_id: projectId, name: 'Projected hybrid drag fixture' }),
    })
    const genericId = crypto.randomUUID()
    const dbmlId = crypto.randomUUID()
    const bpmnId = crypto.randomUUID()
    const groupId = crypto.randomUUID()
    const common = { layer_index: 0, parent_node_id: null, locked: false, hidden: false }
    const nodes = [
      {
        id: genericId, node_type: 'rect', x: -460, y: -100, width: 170, height: 100, lift: 34,
        style: { fill: '#dbeafe', stroke: '#2563eb', textColor: '#172033' },
        label: { text: 'Projected generic token', anchor: 'inside', fontSize: 15 }, payload: {}, sort_order: 0, ...common,
      },
      {
        id: dbmlId, node_type: 'dbmlTable', x: -130, y: -100, width: 250, height: 190, lift: 22,
        style: { fill: '#191a1d', stroke: '#484b50', textColor: '#eef4fb', headerFill: '#202226' },
        label: { text: 'public.projected_table', anchor: 'header', fontSize: 13 },
        payload: {
          dbmlQualifiedName: 'public.projected_table', dbmlSchemaName: 'public', dbmlTableName: 'projected_table',
          dbmlColumns: [
            { name: 'id', dataType: 'uuid', primaryKey: true, notNull: true, unique: true, increment: false, defaultValue: '', note: '' },
            { name: 'status', dataType: 'varchar', primaryKey: false, notNull: true, unique: false, increment: false, defaultValue: '', note: '' },
          ], dbmlExampleRows: [],
        }, sort_order: 1, ...common,
      },
      {
        id: bpmnId, node_type: 'bpmnTask', x: 290, y: -100, width: 170, height: 100, lift: 12,
        style: { fill: '#ffffff', stroke: '#2647ff', textColor: '#15130e' },
        label: { text: 'Projected BPMN task', anchor: 'inside', fontSize: 15 },
        payload: { bpmn_kind: 'task', bpmn_task_type: 'task' }, sort_order: 2, ...common,
      },
      {
        id: groupId, node_type: 'dbmlTableGroup', x: -100, y: 230, width: 250, height: 150, lift: 6,
        style: { fill: '#172033', stroke: '#6366f1', textColor: '#eef4fb', headerFill: '#202226' },
        label: { text: 'Projected structural group', anchor: 'header', fontSize: 13 },
        payload: { dbmlTableNames: ['public.alpha', 'public.beta'] }, sort_order: 3, ...common,
      },
    ]
    const edges = [
      {
        id: crypto.randomUUID(), source: bpmnId, target: genericId, label: 'Projected BPMN flow',
        style: { stroke: '#7c8da3', width: 1.5, lineStyle: 'solid', animated: false },
      },
      {
        id: crypto.randomUUID(), source: dbmlId, target: genericId, label: 'Projected DBML relationship',
        style: { stroke: '#6d87a3', width: 1.5, lineStyle: 'dashed', animated: false, dbmlRelationship: true },
      },
    ]
    await request(`/boards/${board.id}/operations`, {
      method: 'POST', body: JSON.stringify({
        clientRequestId: `projected-hybrid-${crypto.randomUUID()}`,
        baseRevision: Number(board.revision) || 0,
        operations: [
          ...nodes.map(({ id, ...data }) => ({ entity: 'node', action: 'create', id, data })),
          ...edges.map((edge, index) => ({
            entity: 'edge', action: 'create', id: edge.id, data: {
              source_node_id: edge.source, target_node_id: edge.target, source: {}, target: {}, waypoints: [],
              routing: 'smoothstep', style: edge.style, label: edge.label, directed: true, rewirable: true,
              sort_order: nodes.length + index,
            },
          })),
        ],
      }),
    })
    return {
      boardId: board.id as string, projectId, token, genericId, dbmlId, bpmnId, groupId,
      bpmnEdgeId: edges[0].id, dbmlEdgeId: edges[1].id,
      genericCanonical: { x: -460, y: -100 },
    }
  }, { projectId: projectId! })

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const canvas = page.locator('.canvas-surface canvas')
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-node-count') || 0)).toBe(4)
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-edge-count') || 0)).toBe(2)
    const switchTo3D = page.getByRole('button', { name: 'Switch to 3D' })
    if (await switchTo3D.isVisible()) await switchTo3D.click()
    await expect(page.getByRole('button', { name: 'Switch to 2D' })).toBeVisible()
    await page.waitForTimeout(500)
    await page.getByRole('button', { name: 'Fit' }).click()
    await page.waitForTimeout(550)
    await expect.poll(async () => Number(await canvas.getAttribute('data-projected-generic-count') || 0)).toBeGreaterThan(0)
    await expect.poll(async () => Number(await canvas.getAttribute('data-projected-dbml-count') || 0)).toBeGreaterThan(0)
    await expect.poll(async () => Number(await canvas.getAttribute('data-projected-bpmn-count') || 0)).toBeGreaterThan(0)
    const canvasBounds = await canvas.boundingBox()
    expect(canvasBounds).not.toBeNull()
    const centerFor = async (id: string) => {
      const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
      const center = centers[id]
      expect(center).toBeTruthy()
      expect(center.x).toBeGreaterThan(20)
      expect(center.x).toBeLessThan(canvasBounds!.width - 20)
      expect(center.y).toBeGreaterThan(20)
      expect(center.y).toBeLessThan(canvasBounds!.height - 20)
      return { x: canvasBounds!.x + center.x, y: canvasBounds!.y + center.y }
    }
    const persistedPositionFor = (id: string) => page.evaluate(async ({ boardId, token, nodeId }) => {
      const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
      if (!response.ok) throw new Error(`Snapshot read failed: ${response.status}`)
      const snapshot = await response.json() as { nodes: Array<{ id: string; x: number; y: number }> }
      const node = snapshot.nodes.find((candidate) => candidate.id === nodeId)
      return node ? { x: node.x, y: node.y } : null
    }, { boardId: fixture.boardId, token: fixture.token, nodeId: id })
    const beginLiveDrag = async (id: string, label: string) => {
      let point = await centerFor(id)
      await page.mouse.click(point.x, point.y)
      const selectionToolbar = page.getByRole('toolbar', { name: 'Selected node actions' })
      await expect(selectionToolbar).toContainText(label)
      await selectionToolbar.evaluate((element) => { (element as HTMLElement).style.pointerEvents = 'none' })
      await page.waitForTimeout(100)
      point = await centerFor(id)
      await page.mouse.move(point.x, point.y)
      await page.mouse.down()
      await page.mouse.move(point.x + 3, point.y + 3)
      await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('live-object')
      await page.waitForTimeout(60)
      const start = await nodeDragDiagnostics(canvas)
      expect(start.nodeId).toBe(id)
      expect(start.transientScreenBounds).not.toBeNull()
      expect(start.transientWorldBounds).not.toBeNull()
      expect(start.livePartCount).toBeGreaterThan(0)
      return { point, start }
    }
    const screenCenter = (bounds: NonNullable<Awaited<ReturnType<typeof nodeDragDiagnostics>>['transientScreenBounds']>) => ({
      x: bounds.x + bounds.width / 2,
      y: bounds.y + bounds.height / 2,
    })

    for (const candidate of [
      {
        id: fixture.bpmnId, edgeId: fixture.bpmnEdgeId, label: 'Projected BPMN task',
        edgeLabel: 'Projected BPMN flow', dashed: false, canonical: { x: 290, y: -100 },
      },
      {
        id: fixture.dbmlId, edgeId: fixture.dbmlEdgeId, label: 'public.projected_table',
        edgeLabel: 'Projected DBML relationship', dashed: true, canonical: { x: -130, y: -100 },
      },
    ]) {
      const drag = await beginLiveDrag(candidate.id, candidate.label)
      expect(drag.start.canonicalPosition).toEqual(candidate.canonical)
      expect(drag.start.incidentEdgeCount).toBe(1)
      expect(drag.start.pausedParticleCount).toBe(0)
      const startRoute = drag.start.incidentEdgeRoutes.find((route) => route.id === candidate.edgeId)
      expect(startRoute).toBeTruthy()
      expect(startRoute).toMatchObject({ directed: true, dashed: candidate.dashed, label: candidate.edgeLabel })
      expect(startRoute!.bounds.width).toBeGreaterThan(0)
      expect(startRoute!.bounds.height).toBeGreaterThan(0)
      await page.mouse.move(drag.point.x + 44, drag.point.y + 28, { steps: 10 })
      const held = await nodeDragDiagnostics(canvas)
      const startCenter = screenCenter(drag.start.transientScreenBounds!)
      const heldCenter = screenCenter(held.transientScreenBounds!)
      expect(Math.hypot(heldCenter.x - startCenter.x, heldCenter.y - startCenter.y)).toBeGreaterThan(18)
      expect(held.mode).toBe('live-object')
      expect(held.canonicalPosition).toEqual(drag.start.canonicalPosition)
      expect(held.fullRenders).toBe(drag.start.fullRenders)
      expect(held.commits).toBe(drag.start.commits)
      const heldRoute = held.incidentEdgeRoutes.find((route) => route.id === candidate.edgeId)
      expect(heldRoute).toBeTruthy()
      expect(heldRoute).toMatchObject({ directed: true, dashed: candidate.dashed, label: candidate.edgeLabel })
      expect(heldRoute!.bounds).not.toEqual(startRoute!.bounds)
      expect(heldRoute!.points[0]).not.toEqual(startRoute!.points[0])
      expect(heldRoute!.points.at(-1)).toEqual(startRoute!.points.at(-1))
      await page.mouse.up()
      await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('none')
      await expect.poll(async () => (await nodeDragDiagnostics(canvas)).commits).toBe(drag.start.commits + 1)
      await expect.poll(async () => (await nodeDragDiagnostics(canvas)).fullRenders).toBe(drag.start.fullRenders + 1)
    }

    let groupPoint = await centerFor(fixture.groupId)
    await page.mouse.click(groupPoint.x, groupPoint.y)
    const groupToolbar = page.getByRole('toolbar', { name: 'Selected node actions' })
    await expect(groupToolbar).toContainText('Projected structural group')
    await groupToolbar.evaluate((element) => { (element as HTMLElement).style.pointerEvents = 'none' })
    await page.waitForTimeout(100)
    groupPoint = await centerFor(fixture.groupId)
    await page.mouse.move(groupPoint.x, groupPoint.y)
    await page.mouse.down()
    await page.mouse.move(groupPoint.x + 3, groupPoint.y + 3)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('outline')
    const outlineStart = await nodeDragDiagnostics(canvas)
    expect(outlineStart.nodeId).toBe(fixture.groupId)
    expect(outlineStart.canonicalPosition).toEqual({ x: -100, y: 230 })
    expect(outlineStart.transientScreenBounds).not.toBeNull()
    expect(outlineStart.livePartCount).toBe(0)
    expect(outlineStart.incidentEdgeCount).toBe(0)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).previewNodes).toBe(1)
    await page.mouse.move(groupPoint.x + 42, groupPoint.y + 26, { steps: 8 })
    const outlineHeld = await nodeDragDiagnostics(canvas)
    const outlineStartCenter = screenCenter(outlineStart.transientScreenBounds!)
    const outlineHeldCenter = screenCenter(outlineHeld.transientScreenBounds!)
    expect(Math.hypot(outlineHeldCenter.x - outlineStartCenter.x, outlineHeldCenter.y - outlineStartCenter.y)).toBeGreaterThan(16)
    expect(outlineHeld.canonicalPosition).toEqual(outlineStart.canonicalPosition)
    expect(outlineHeld.fullRenders).toBe(outlineStart.fullRenders)
    expect(outlineHeld.commits).toBe(outlineStart.commits)
    await page.mouse.up()
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('none')
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).commits).toBe(outlineStart.commits + 1)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).fullRenders).toBe(outlineStart.fullRenders + 1)

    // Finish with cancellation because a synthetic pointercancel intentionally
    // terminates the browser's current gesture instead of continuing it.
    const generic = await beginLiveDrag(fixture.genericId, 'Projected generic token')
    expect(generic.start.canonicalPosition).toEqual(fixture.genericCanonical)
    expect(generic.start.incidentEdgeCount).toBe(2)
    expect(generic.start.pausedParticleCount).toBe(0)
    await page.mouse.move(generic.point.x + 48, generic.point.y + 30, { steps: 10 })
    const genericHeld = await nodeDragDiagnostics(canvas)
    const genericStartCenter = screenCenter(generic.start.transientScreenBounds!)
    const genericHeldCenter = screenCenter(genericHeld.transientScreenBounds!)
    expect(Math.hypot(genericHeldCenter.x - genericStartCenter.x, genericHeldCenter.y - genericStartCenter.y)).toBeGreaterThan(20)
    expect(genericHeld.canonicalPosition).toEqual(generic.start.canonicalPosition)
    expect(genericHeld.fullRenders).toBe(generic.start.fullRenders)
    expect(genericHeld.commits).toBe(generic.start.commits)
    expect(genericHeld.incidentEdgeRoutes).toHaveLength(2)
    for (const edgeId of [fixture.bpmnEdgeId, fixture.dbmlEdgeId]) {
      const startRoute = generic.start.incidentEdgeRoutes.find((route) => route.id === edgeId)
      const heldRoute = genericHeld.incidentEdgeRoutes.find((route) => route.id === edgeId)
      expect(startRoute).toBeTruthy()
      expect(heldRoute).toBeTruthy()
      expect(heldRoute!.points[0]).toEqual(startRoute!.points[0])
      expect(heldRoute!.points.at(-1)).not.toEqual(startRoute!.points.at(-1))
    }

    const presentedBeforeCamera = genericHeld.presentedFrames
    await page.mouse.wheel(0, -100)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).presentedFrames).toBeGreaterThan(presentedBeforeCamera)
    const afterCamera = await nodeDragDiagnostics(canvas)
    expect(afterCamera.mode).toBe('live-object')
    expect(afterCamera.canonicalPosition).toEqual(generic.start.canonicalPosition)
    // Camera invalidation may rebuild the projected scene once; the held
    // object must be reacquired without mutating or committing canonical data.
    expect(afterCamera.fullRenders).toBe(generic.start.fullRenders + 1)
    expect(afterCamera.commits).toBe(generic.start.commits)
    expect(afterCamera.transientScreenBounds).not.toEqual(genericHeld.transientScreenBounds)
    for (const edge of [
      { id: fixture.bpmnEdgeId, dashed: false, label: 'Projected BPMN flow' },
      { id: fixture.dbmlEdgeId, dashed: true, label: 'Projected DBML relationship' },
    ]) {
      const heldRoute = genericHeld.incidentEdgeRoutes.find((route) => route.id === edge.id)
      const reprojectedRoute = afterCamera.incidentEdgeRoutes.find((route) => route.id === edge.id)
      expect(reprojectedRoute).toBeTruthy()
      expect(reprojectedRoute).toMatchObject({ directed: true, dashed: edge.dashed, label: edge.label })
      expect(reprojectedRoute!.bounds.width).toBeGreaterThan(0)
      expect(reprojectedRoute!.bounds.height).toBeGreaterThan(0)
      expect(reprojectedRoute!.points).not.toEqual(heldRoute!.points)
      expect(reprojectedRoute!.bounds).not.toEqual(heldRoute!.bounds)
    }

    await canvas.dispatchEvent('pointercancel', {
      pointerId: 1, pointerType: 'mouse', isPrimary: true, buttons: 0, bubbles: true,
      clientX: generic.point.x + 48, clientY: generic.point.y + 30,
    })
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('none')
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).fullRenders).toBe(afterCamera.fullRenders + 1)
    expect((await nodeDragDiagnostics(canvas)).commits).toBe(generic.start.commits)
    expect((await nodeDragDiagnostics(canvas)).incidentEdgeRoutes).toEqual([])
    expect((await nodeDragDiagnostics(canvas)).particleSamples).toEqual([])
    await page.waitForTimeout(300)
    await expect.poll(() => persistedPositionFor(fixture.genericId)).toEqual(fixture.genericCanonical)
    await page.mouse.up()
  } finally {
    await deleteFixtureBoard(page, context, fixture.boardId, fixture.token)
  }
})

test('live drags cancel safely on remote deletion and pinch takeover', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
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
      method: 'POST', body: JSON.stringify({ project_id: projectId, name: 'Drag invalidation fixture' }),
    })
    const deletedId = crypto.randomUUID()
    const pinchId = crypto.randomUUID()
    const result = await request(`/boards/${board.id}/operations`, {
      method: 'POST',
      body: JSON.stringify({
        clientRequestId: `drag-invalidation-${crypto.randomUUID()}`,
        baseRevision: Number(board.revision) || 0,
        operations: [
          { id: deletedId, label: 'Remotely deleted token', x: -210 },
          { id: pinchId, label: 'Pinch cancelled token', x: 120 },
        ].map((node, index) => ({
          entity: 'node', action: 'create', id: node.id, data: {
            node_type: 'rect', x: node.x, y: -40, width: 180, height: 100,
            style: { fill: '#dbeafe', stroke: '#2563eb', textColor: '#172033' },
            label: { text: node.label, anchor: 'inside', fontSize: 14 }, payload: {},
            layer_index: 0, lift: 0, parent_node_id: null, locked: false, hidden: false, sort_order: index,
          },
        })),
      }),
    })
    return {
      boardId: board.id as string, projectId, token, deletedId, pinchId,
      revision: Number(result.revision),
    }
  }, { projectId: projectId! })

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()
    const canvas = page.locator('.canvas-surface canvas')
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-node-count') || 0)).toBe(2)
    await page.getByRole('button', { name: 'Fit' }).click()
    await page.waitForTimeout(450)
    const canvasBounds = await canvas.boundingBox()
    expect(canvasBounds).not.toBeNull()
    const centerFor = async (id: string) => {
      const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
      const center = centers[id]
      expect(center).toBeTruthy()
      return { x: canvasBounds!.x + center.x, y: canvasBounds!.y + center.y }
    }
    const persistedPositionFor = (id: string) => page.evaluate(async ({ boardId, token, nodeId }) => {
      const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
      if (!response.ok) throw new Error(`Snapshot read failed: ${response.status}`)
      const snapshot = await response.json() as { nodes: Array<{ id: string; x: number; y: number }> }
      const node = snapshot.nodes.find((candidate) => candidate.id === nodeId)
      return node ? { x: node.x, y: node.y } : null
    }, { boardId: fixture.boardId, token: fixture.token, nodeId: id })
    const select = async (id: string, label: string) => {
      let point = await centerFor(id)
      await page.mouse.click(point.x, point.y)
      const toolbar = page.getByRole('toolbar', { name: 'Selected node actions' })
      await expect(toolbar).toContainText(label)
      await toolbar.evaluate((element) => { (element as HTMLElement).style.pointerEvents = 'none' })
      await page.waitForTimeout(80)
      point = await centerFor(id)
      return point
    }

    const deletedPoint = await select(fixture.deletedId, 'Remotely deleted token')
    await page.mouse.move(deletedPoint.x, deletedPoint.y)
    await page.mouse.down()
    await page.mouse.move(deletedPoint.x + 34, deletedPoint.y + 24, { steps: 8 })
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('live-object')
    const remoteStart = await nodeDragDiagnostics(canvas)
    expect(remoteStart.nodeId).toBe(fixture.deletedId)
    expect(remoteStart.canonicalPosition).toEqual({ x: -210, y: -40 })

    await page.evaluate(async ({ boardId, token, nodeId }) => {
      const snapshotResponse = await fetch(`/api/v1/boards/${boardId}/snapshot`, {
        headers: { Authorization: `Bearer ${token}` },
      })
      if (!snapshotResponse.ok) throw new Error(`Remote snapshot failed: ${snapshotResponse.status}`)
      const snapshot = await snapshotResponse.json()
      const response = await fetch(`/api/v1/boards/${boardId}/operations`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({
          clientRequestId: `remote-delete-${crypto.randomUUID()}`,
          baseRevision: Number(snapshot.board.revision),
          operations: [{ entity: 'node', action: 'delete', id: nodeId }],
        }),
      })
      if (!response.ok) throw new Error(`Remote delete failed: ${response.status}`)
    }, { boardId: fixture.boardId, token: fixture.token, nodeId: fixture.deletedId })
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-node-count') || 0), { timeout: 10_000 }).toBe(1)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('none')
    const remoteCancelled = await nodeDragDiagnostics(canvas)
    expect(remoteCancelled.commits).toBe(remoteStart.commits)
    expect(remoteCancelled.fullRenders).toBe(remoteStart.fullRenders + 1)
    expect(remoteCancelled.nodeId).toBe('')
    expect(remoteCancelled.transientScreenBounds).toBeNull()
    await expect.poll(() => persistedPositionFor(fixture.deletedId)).toBeNull()
    await page.mouse.up()

    const pinchPoint = await select(fixture.pinchId, 'Pinch cancelled token')
    const touch = (pointerId: number, isPrimary: boolean, x: number, y: number, buttons: number) => ({
      pointerId, pointerType: 'touch', isPrimary, button: 0, buttons, bubbles: true, clientX: x, clientY: y,
    })
    await canvas.dispatchEvent('pointerdown', touch(41, true, pinchPoint.x, pinchPoint.y, 1))
    await canvas.dispatchEvent('pointermove', touch(41, true, pinchPoint.x + 3, pinchPoint.y + 3, 1))
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('live-object')
    const pinchStart = await nodeDragDiagnostics(canvas)
    expect(pinchStart.nodeId).toBe(fixture.pinchId)
    expect(pinchStart.canonicalPosition).toEqual({ x: 120, y: -40 })
    expect(pinchStart.transientScreenBounds).not.toBeNull()
    await canvas.dispatchEvent('pointermove', touch(41, true, pinchPoint.x + 40, pinchPoint.y + 24, 1))
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).transientScreenBounds?.x || 0)
      .toBeGreaterThan(pinchStart.transientScreenBounds!.x + 20)
    const pinchHeld = await nodeDragDiagnostics(canvas)
    expect(pinchHeld.canonicalPosition).toEqual(pinchStart.canonicalPosition)
    expect(pinchHeld.fullRenders).toBe(pinchStart.fullRenders)
    expect(pinchHeld.commits).toBe(remoteCancelled.commits)

    // The second touch enters the pinch recogniser, which must synchronously
    // discard the retained object and restore the untouched canonical scene.
    await canvas.dispatchEvent('pointerdown', touch(42, false, pinchPoint.x + 100, pinchPoint.y + 70, 1))
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('none')
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).fullRenders).toBe(pinchHeld.fullRenders + 1)
    const pinchCancelled = await nodeDragDiagnostics(canvas)
    expect(pinchCancelled.commits).toBe(pinchHeld.commits)
    expect(pinchCancelled.nodeId).toBe('')
    expect(pinchCancelled.transientScreenBounds).toBeNull()
    await page.waitForTimeout(300)
    await expect.poll(() => persistedPositionFor(fixture.pinchId)).toEqual({ x: 120, y: -40 })
    await canvas.dispatchEvent('pointercancel', touch(42, false, pinchPoint.x + 100, pinchPoint.y + 70, 0))
  } finally {
    await deleteFixtureBoard(page, context, fixture.boardId, fixture.token)
  }
})

test('BPMN process and pool subtrees drag live with structural surfaces, sticky lanes, and routed edges', async ({ browser }, testInfo) => {
  test.setTimeout(75_000)
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await createBpmnStructuralFixture(page, projectId!, 'BPMN live structural subtree fixture')
  let completed = false

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()
    const canvas = page.locator('.canvas-surface canvas')
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-node-count') || 0)).toBe(fixture.nodeCount)
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-edge-count') || 0)).toBe(fixture.edgeCount)
    await page.getByRole('button', { name: 'Fit' }).click()
    await expect(page.locator('.sync-status')).toContainText('saved')

    const canvasBox = await canvas.boundingBox()
    expect(canvasBox).not.toBeNull()
    const nodeIds = [
      fixture.ids.process,
      fixture.ids.processLaneOne, fixture.ids.processLaneTwo, fixture.ids.processLaneThree,
      fixture.ids.processTaskOne, fixture.ids.processTaskTwo, fixture.ids.processTaskThree,
      fixture.ids.externalTask,
      fixture.ids.pool,
      fixture.ids.poolLaneOne, fixture.ids.poolLaneTwo,
      fixture.ids.poolTaskOne, fixture.ids.poolTaskTwo,
    ]
    const processNodeIds = [
      fixture.ids.process,
      fixture.ids.processLaneOne, fixture.ids.processLaneTwo, fixture.ids.processLaneThree,
      fixture.ids.processTaskOne, fixture.ids.processTaskTwo, fixture.ids.processTaskThree,
    ]
    const poolNodeIds = [
      fixture.ids.pool,
      fixture.ids.poolLaneOne, fixture.ids.poolLaneTwo,
      fixture.ids.poolTaskOne, fixture.ids.poolTaskTwo,
    ]
    const snapshot = () => readBpmnFixtureSnapshot(page, fixture.boardId, fixture.token, nodeIds)
    const geometryFor = (value: Awaited<ReturnType<typeof readBpmnFixtureSnapshot>>, ids: string[]) => Object.fromEntries(ids.map((id) => {
      const node = value.nodes[id]
      expect(node, `Missing API node ${id}`).not.toBeNull()
      return [id, {
        x: node!.x,
        y: node!.y,
        width: node!.width,
        height: node!.height,
        sortOrder: node!.sortOrder,
        parentId: node!.parentId,
      }]
    }))
    const positionsFor = (value: Awaited<ReturnType<typeof readBpmnFixtureSnapshot>>, ids: string[]) => Object.fromEntries(ids.map((id) => {
      const node = value.nodes[id]
      return [id, node ? { x: node.x, y: node.y } : null]
    }))
    const distance = (left: { x: number; y: number }, right: { x: number; y: number }) => Math.hypot(right.x - left.x, right.y - left.y)
    const headerPoint = async (containerId: string, firstLaneId: string) => {
      const [centers, headers] = await Promise.all([bpmnNodeCenters(canvas), bpmnStickyLaneHeaders(canvas)])
      const center = centers[containerId]
      const lane = headers.find((candidate) => candidate.id === firstLaneId)
      expect(center?.visible, `Missing visible BPMN container ${containerId}`).toBe(true)
      expect(lane, `Missing sticky lane ${firstLaneId}`).toBeTruthy()
      const scale = (lane!.maxY - lane!.minY) / 150
      return {
        x: canvasBox!.x + center.x,
        y: canvasBox!.y + lane!.minY - 28 * scale,
      }
    }
    const initial = await snapshot()
    const initialProcessGeometry = geometryFor(initial, processNodeIds)

    const processPoint = await headerPoint(fixture.ids.process, fixture.ids.processLaneOne)
    const beforeProcess = await nodeDragDiagnostics(canvas)
    await page.mouse.move(processPoint.x, processPoint.y)
    await page.mouse.down()
    await page.mouse.move(processPoint.x + 4, processPoint.y + 4)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('live-object')
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).incidentEdgeRoutes.length).toBe(2)
    const processStart = await nodeDragDiagnostics(canvas)
    const processStickyStart = new Map((await bpmnStickyLaneHeaders(canvas)).map((header) => [header.id, header]))
    expect(processStart.nodeId).toBe(fixture.ids.process)
    expect(processStart.canonicalPosition).toEqual({ x: -520, y: -300 })
    expect(processStart.liveNodeCount).toBe(processNodeIds.length)
    expect(processStart.livePartCount).toBeGreaterThan(processNodeIds.length)
    expect(processStart.fallbackReason).toBe('none')
    expect(processStart.previewNodes).toBe(0)
    expect(processStart.fullRenders).toBe(beforeProcess.fullRenders)
    expect(processStart.commits).toBe(beforeProcess.commits)
    expect(new Set(processStart.liveNodePositions.map((position) => position.id))).toEqual(new Set(processNodeIds))
    expect(new Set(processStart.liveNodeScreenBounds.map((display) => display.id))).toEqual(new Set(processNodeIds))
    expect(processStart.incidentEdgeCount).toBe(2)
    expect(processStart.incidentEdgeRoutes.find((route) => route.id === fixture.ids.processInternalEdge)).toMatchObject({
      dashed: false, directed: true, label: 'Internal process route',
    })
    expect(processStart.incidentEdgeRoutes.find((route) => route.id === fixture.ids.processBoundaryEdge)).toMatchObject({
      dashed: true, directed: true, label: 'Boundary process route',
    })

    await page.mouse.move(processPoint.x + 76, processPoint.y + 44, { steps: 24 })
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).transientScreenBounds?.x || 0)
      .toBeGreaterThan(processStart.transientScreenBounds!.x + 45)
    const processHeld = await nodeDragDiagnostics(canvas)
    const processStickyHeld = new Map((await bpmnStickyLaneHeaders(canvas)).map((header) => [header.id, header]))
    expect(processHeld.mode).toBe('live-object')
    expect(processHeld.fullRenders).toBe(processStart.fullRenders)
    expect(processHeld.commits).toBe(processStart.commits)
    expect(processHeld.canonicalPosition).toEqual(processStart.canonicalPosition)
    const startPositions = new Map(processStart.liveNodePositions.map((position) => [position.id, position]))
    const heldPositions = new Map(processHeld.liveNodePositions.map((position) => [position.id, position]))
    const rootDelta = {
      x: heldPositions.get(fixture.ids.process)!.x - startPositions.get(fixture.ids.process)!.x,
      y: heldPositions.get(fixture.ids.process)!.y - startPositions.get(fixture.ids.process)!.y,
    }
    expect(rootDelta.x).toBeGreaterThan(40)
    expect(rootDelta.y).toBeGreaterThan(20)
    for (const id of processNodeIds.slice(1)) {
      expect(heldPositions.get(id)!.x - startPositions.get(id)!.x).toBeCloseTo(rootDelta.x, 5)
      expect(heldPositions.get(id)!.y - startPositions.get(id)!.y).toBeCloseTo(rootDelta.y, 5)
    }
    const startBounds = new Map(processStart.liveNodeScreenBounds.map((display) => [display.id, display.bounds]))
    const heldBounds = new Map(processHeld.liveNodeScreenBounds.map((display) => [display.id, display.bounds]))
    for (const id of processNodeIds) {
      expect(distance(startBounds.get(id)!, heldBounds.get(id)!)).toBeGreaterThan(25)
    }
    for (const laneId of [fixture.ids.processLaneOne, fixture.ids.processLaneTwo, fixture.ids.processLaneThree]) {
      const before = processStickyStart.get(laneId)!
      const after = processStickyHeld.get(laneId)!
      expect(after.label).toBe(before.label)
      expect(Math.hypot(after.minX - before.minX, after.minY - before.minY)).toBeGreaterThan(20)
    }
    const processStartInternal = processStart.incidentEdgeRoutes.find((route) => route.id === fixture.ids.processInternalEdge)!
    const processHeldInternal = processHeld.incidentEdgeRoutes.find((route) => route.id === fixture.ids.processInternalEdge)!
    const processStartBoundary = processStart.incidentEdgeRoutes.find((route) => route.id === fixture.ids.processBoundaryEdge)!
    const processHeldBoundary = processHeld.incidentEdgeRoutes.find((route) => route.id === fixture.ids.processBoundaryEdge)!
    expect(distance(processStartInternal.points[0], processHeldInternal.points[0])).toBeGreaterThan(20)
    expect(distance(processStartInternal.points.at(-1)!, processHeldInternal.points.at(-1)!)).toBeGreaterThan(20)
    expect(distance(processStartBoundary.points[0], processHeldBoundary.points[0])).toBeGreaterThan(20)
    expect(distance(processStartBoundary.points.at(-1)!, processHeldBoundary.points.at(-1)!)).toBeLessThan(1)
    expect(processHeldInternal.bounds).not.toEqual(processStartInternal.bounds)
    expect(processHeldBoundary.bounds).not.toEqual(processStartBoundary.bounds)
    await expect.poll(snapshot).toEqual(initial)

    const committedProcessPositions = Object.fromEntries(processNodeIds.map((id) => {
      const position = heldPositions.get(id)!
      return [id, { x: position.x, y: position.y }]
    }))
    await page.mouse.up()
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('none')
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).commits).toBe(processStart.commits + 1)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).fullRenders).toBe(processStart.fullRenders + 1)
    await expect.poll(async () => positionsFor(await snapshot(), processNodeIds)).toEqual(committedProcessPositions)
    await expect.poll(async () => (await snapshot()).boardRevision).toBe(initial.boardRevision + 1)
    const releasedProcess = await nodeDragDiagnostics(canvas)
    expect(releasedProcess.liveNodeCount).toBe(0)
    expect(releasedProcess.incidentEdgeRoutes).toEqual([])
    expect(releasedProcess.transientScreenBounds).toBeNull()

    const undo = page.getByRole('button', { name: 'Undo' })
    await expect(undo).toBeEnabled()
    await undo.click()
    await expect.poll(async () => geometryFor(await snapshot(), processNodeIds)).toEqual(initialProcessGeometry)
    await expect(page.locator('.sync-status')).toContainText('saved')
    await page.getByRole('button', { name: 'Fit' }).evaluate((element) => (element as HTMLButtonElement).click())
    await page.waitForTimeout(450)

    const poolInitial = await snapshot()
    const poolPoint = await headerPoint(fixture.ids.pool, fixture.ids.poolLaneOne)
    const beforePool = await nodeDragDiagnostics(canvas)
    await page.mouse.move(poolPoint.x, poolPoint.y)
    await page.mouse.down()
    await page.mouse.move(poolPoint.x + 4, poolPoint.y + 4)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('live-object')
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).incidentEdgeRoutes.length).toBe(1)
    const poolStart = await nodeDragDiagnostics(canvas)
    expect(poolStart.nodeId).toBe(fixture.ids.pool)
    expect(poolStart.canonicalPosition).toEqual({ x: 260, y: -300 })
    expect(poolStart.liveNodeCount).toBe(poolNodeIds.length)
    expect(poolStart.fullRenders).toBe(beforePool.fullRenders)
    expect(poolStart.commits).toBe(beforePool.commits)
    expect(new Set(poolStart.liveNodeScreenBounds.map((display) => display.id))).toEqual(new Set(poolNodeIds))
    const poolRouteStart = poolStart.incidentEdgeRoutes.find((route) => route.id === fixture.ids.poolInternalEdge)
    expect(poolRouteStart).toMatchObject({ dashed: false, directed: true, label: 'Internal pool route' })
    await page.mouse.move(poolPoint.x + 62, poolPoint.y + 38, { steps: 20 })
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).transientScreenBounds?.x || 0)
      .toBeGreaterThan(poolStart.transientScreenBounds!.x + 35)
    const poolHeld = await nodeDragDiagnostics(canvas)
    expect(poolHeld.fullRenders).toBe(poolStart.fullRenders)
    expect(poolHeld.commits).toBe(poolStart.commits)
    expect(poolHeld.canonicalPosition).toEqual(poolStart.canonicalPosition)
    const poolStartBounds = new Map(poolStart.liveNodeScreenBounds.map((display) => [display.id, display.bounds]))
    const poolHeldBounds = new Map(poolHeld.liveNodeScreenBounds.map((display) => [display.id, display.bounds]))
    for (const id of poolNodeIds) expect(distance(poolStartBounds.get(id)!, poolHeldBounds.get(id)!)).toBeGreaterThan(20)
    await expect.poll(snapshot).toEqual(poolInitial)

    // Change projection while the mouse is still held. Using a DOM click keeps
    // the active pointer gesture intact while exercising the camera rebuild and
    // retained structural-display reacquisition path.
    await page.getByRole('button', { name: 'Switch to 3D' }).evaluate((element) => (element as HTMLButtonElement).click())
    await expect(page.getByRole('button', { name: 'Switch to 2D' })).toBeVisible()
    await expect.poll(async () => Number(await canvas.getAttribute('data-projected-bpmn-count') || 0)).toBeGreaterThan(0)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).fullRenders).toBeGreaterThan(poolHeld.fullRenders)
    await expect.poll(async () => JSON.stringify((await nodeDragDiagnostics(canvas)).transientScreenBounds))
      .not.toBe(JSON.stringify(poolHeld.transientScreenBounds))
    await page.waitForTimeout(250)
    const poolProjected = await nodeDragDiagnostics(canvas)
    expect(poolProjected.mode).toBe('live-object')
    expect(poolProjected.liveNodeCount).toBe(poolNodeIds.length)
    expect(poolProjected.canonicalPosition).toEqual(poolStart.canonicalPosition)
    expect(poolProjected.commits).toBe(poolStart.commits)
    expect(poolProjected.incidentEdgeRoutes.find((route) => route.id === fixture.ids.poolInternalEdge)?.points)
      .not.toEqual(poolHeld.incidentEdgeRoutes.find((route) => route.id === fixture.ids.poolInternalEdge)?.points)
    await expect.poll(async () => (await snapshot()).nodes).toEqual(poolInitial.nodes)
    await expect.poll(async () => (await snapshot()).boardRevision).toBe(poolInitial.boardRevision + 1)
    await testInfo.attach('bpmn-structural-live-reprojection', { body: await page.screenshot(), contentType: 'image/png' })

    await canvas.dispatchEvent('pointercancel', {
      pointerId: 1, pointerType: 'mouse', isPrimary: true, button: 0, buttons: 0, bubbles: true,
      clientX: poolPoint.x + 62, clientY: poolPoint.y + 38,
    })
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('none')
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).fullRenders).toBe(poolProjected.fullRenders + 1)
    const poolCancelled = await nodeDragDiagnostics(canvas)
    expect(poolCancelled.commits).toBe(poolStart.commits)
    expect(poolCancelled.nodeId).toBe('')
    expect(poolCancelled.liveNodeCount).toBe(0)
    expect(poolCancelled.liveNodeScreenBounds).toEqual([])
    expect(poolCancelled.incidentEdgeRoutes).toEqual([])
    expect(poolCancelled.transientScreenBounds).toBeNull()
    await expect.poll(async () => (await snapshot()).nodes).toEqual(poolInitial.nodes)
    await expect.poll(async () => (await snapshot()).boardRevision).toBe(poolInitial.boardRevision + 1)
    await page.mouse.up()
    completed = true
  } finally {
    await deleteFixtureBoard(page, context, fixture.boardId, fixture.token, !completed)
  }
})

test('BPMN lane handles preview complete sibling and content reflow before one atomic reorder', async ({ browser }, testInfo) => {
  test.setTimeout(75_000)
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await createBpmnStructuralFixture(page, projectId!, 'BPMN live lane reorder fixture')
  let completed = false

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()
    const canvas = page.locator('.canvas-surface canvas')
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-node-count') || 0)).toBe(fixture.nodeCount)
    await page.getByRole('button', { name: 'Fit' }).click()
    await expect(page.locator('.sync-status')).toContainText('saved')
    const canvasBox = await canvas.boundingBox()
    expect(canvasBox).not.toBeNull()

    const processNodeIds = [
      fixture.ids.process,
      fixture.ids.processLaneOne, fixture.ids.processLaneTwo, fixture.ids.processLaneThree,
      fixture.ids.processTaskOne, fixture.ids.processTaskTwo, fixture.ids.processTaskThree,
    ]
    const snapshot = () => readBpmnFixtureSnapshot(page, fixture.boardId, fixture.token, processNodeIds)
    const geometryFor = (value: Awaited<ReturnType<typeof readBpmnFixtureSnapshot>>) => Object.fromEntries(processNodeIds.map((id) => {
      const node = value.nodes[id]
      expect(node, `Missing API node ${id}`).not.toBeNull()
      return [id, {
        x: node!.x,
        y: node!.y,
        width: node!.width,
        height: node!.height,
        sortOrder: node!.sortOrder,
        parentId: node!.parentId,
      }]
    }))
    const screenCenter = (bounds: { x: number; y: number; width: number; height: number }) => ({
      x: bounds.x + bounds.width / 2,
      y: bounds.y + bounds.height / 2,
    })
    const distance = (left: { x: number; y: number }, right: { x: number; y: number }) => Math.hypot(right.x - left.x, right.y - left.y)
    const pointInside = (point: { x: number; y: number }, bounds: { x: number; y: number; width: number; height: number }) =>
      point.x >= bounds.x - 5 && point.x <= bounds.x + bounds.width + 5
      && point.y >= bounds.y - 5 && point.y <= bounds.y + bounds.height + 5

    // Exercise the present-only camera path before acquiring the sticky rail.
    // If a pan poisons retained header records, the handle gesture below cannot
    // enter the structural lane-reorder session.
    const headersBeforePan = new Map((await bpmnStickyLaneHeaders(canvas)).map((header) => [header.id, header]))
    const centersBeforePan = await bpmnNodeCenters(canvas)
    const diagnosticBeforePan = await nodeDragDiagnostics(canvas)
    const cameraTransformsBeforePan = Number(await canvas.getAttribute('data-camera-transform-count') || 0)
    const pannedCameraSave = page.waitForResponse((response) =>
      response.request().method() === 'PATCH'
      && new URL(response.url()).pathname === `/api/v1/boards/${fixture.boardId}`
      && response.ok())
    await canvas.dispatchEvent('wheel', { deltaX: 36, deltaY: 18, bubbles: true, cancelable: true })
    await expect.poll(async () => Number(await canvas.getAttribute('data-camera-transform-count') || 0))
      .toBeGreaterThan(cameraTransformsBeforePan)
    await expect.poll(async () => (await bpmnNodeCenters(canvas))[fixture.ids.processLaneOne]?.y)
      .not.toBe(centersBeforePan[fixture.ids.processLaneOne].y)
    expect((await nodeDragDiagnostics(canvas)).fullRenders).toBe(diagnosticBeforePan.fullRenders)
    const headersAfterPan = new Map((await bpmnStickyLaneHeaders(canvas)).map((header) => [header.id, header]))
    expect(new Set(headersAfterPan.keys())).toEqual(new Set(headersBeforePan.keys()))
    expect(headersAfterPan.get(fixture.ids.processLaneOne)!.minY)
      .not.toBe(headersBeforePan.get(fixture.ids.processLaneOne)!.minY)
    await pannedCameraSave
    await expect(page.locator('.sync-status')).toContainText('saved')

    const initial = await snapshot()
    const initialGeometry = geometryFor(initial)
    const canonicalCenters = await bpmnNodeCenters(canvas)
    const canonicalHeaders = new Map((await bpmnStickyLaneHeaders(canvas)).map((header) => [header.id, header]))
    const firstHeader = canonicalHeaders.get(fixture.ids.processLaneOne)!
    const secondHeader = canonicalHeaders.get(fixture.ids.processLaneTwo)!
    const thirdHeader = canonicalHeaders.get(fixture.ids.processLaneThree)!
    expect(firstHeader).toBeTruthy()
    expect(secondHeader).toBeTruthy()
    expect(thirdHeader).toBeTruthy()
    const laneTooltip = page.locator('.canvas-bpmn-lane-tooltip')
    await expect(laneTooltip).toBeHidden()
    await page.mouse.move(
      canvasBox!.x + (firstHeader.minX + firstHeader.maxX) / 2,
      canvasBox!.y + (firstHeader.minY + firstHeader.maxY) / 2,
    )
    await page.waitForTimeout(60)
    await expect(laneTooltip).toBeHidden()
    await expect(laneTooltip).toBeVisible()
    await expect(laneTooltip).toHaveText(firstHeader.label)
    await page.mouse.move(canvasBox!.x + canvasBox!.width - 5, canvasBox!.y + canvasBox!.height - 5)
    await expect(laneTooltip).toBeHidden()
    const handle = {
      x: canvasBox!.x + (firstHeader.minX + firstHeader.maxX) / 2,
      y: canvasBox!.y + firstHeader.minY + 14,
    }
    const beforeLaneDrag = await nodeDragDiagnostics(canvas)
    await page.mouse.move(handle.x, handle.y)
    await page.mouse.down()

    // First insert between lanes two and three, then continue to the final slot.
    await page.mouse.move(handle.x, canvasBox!.y + (secondHeader.minY + secondHeader.maxY) / 2 + 10, { steps: 14 })
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('live-object')
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).incidentEdgeRoutes.length).toBe(2)
    const middle = await nodeDragDiagnostics(canvas)
    expect(middle.nodeId).toBe(fixture.ids.processLaneOne)
    expect(middle.canonicalPosition).toEqual({ x: -504, y: -252 })
    expect(middle.liveNodeCount).toBe(processNodeIds.length)
    expect(middle.livePartCount).toBeGreaterThan(processNodeIds.length)
    expect(middle.fallbackReason).toBe('none')
    expect(middle.previewNodes).toBe(0)
    expect(middle.fullRenders).toBe(beforeLaneDrag.fullRenders)
    expect(middle.commits).toBe(beforeLaneDrag.commits)
    expect(new Set(middle.liveNodePositions.map((position) => position.id))).toEqual(new Set(processNodeIds))
    expect(new Set(middle.liveNodeScreenBounds.map((display) => display.id))).toEqual(new Set(processNodeIds))

    await page.mouse.move(handle.x, canvasBox!.y + (thirdHeader.minY + thirdHeader.maxY) / 2 + 12, { steps: 14 })
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).liveNodePositions
      .find((position) => position.id === fixture.ids.processLaneOne)?.y).toBe(80)
    const held = await nodeDragDiagnostics(canvas)
    expect(held.mode).toBe('live-object')
    expect(held.fullRenders).toBe(middle.fullRenders)
    expect(held.commits).toBe(middle.commits)
    expect(held.canonicalPosition).toEqual(middle.canonicalPosition)
    const heldPositions = new Map(held.liveNodePositions.map((position) => [position.id, position]))
    expect(heldPositions.get(fixture.ids.process)).toMatchObject({ x: -520, y: -300 })
    expect(heldPositions.get(fixture.ids.processLaneOne)).toMatchObject({ x: -504, y: 80 })
    expect(heldPositions.get(fixture.ids.processLaneTwo)).toMatchObject({ x: -504, y: -252 })
    expect(heldPositions.get(fixture.ids.processLaneThree)).toMatchObject({ x: -504, y: -86 })
    expect(heldPositions.get(fixture.ids.processTaskOne)).toMatchObject({ x: -365, y: 115 })
    expect(heldPositions.get(fixture.ids.processTaskTwo)).toMatchObject({ x: -345, y: -217 })
    expect(heldPositions.get(fixture.ids.processTaskThree)).toMatchObject({ x: -325, y: -51 })

    const heldBounds = new Map(held.liveNodeScreenBounds.map((display) => [display.id, display.bounds]))
    for (const id of [
      fixture.ids.processLaneOne, fixture.ids.processLaneTwo, fixture.ids.processLaneThree,
      fixture.ids.processTaskOne, fixture.ids.processTaskTwo, fixture.ids.processTaskThree,
    ]) {
      expect(distance(canonicalCenters[id], screenCenter(heldBounds.get(id)!))).toBeGreaterThan(45)
    }
    expect(heldBounds.has(fixture.ids.process)).toBe(true)

    const previewHeaders = new Map((await bpmnStickyLaneHeaders(canvas)).map((header) => [header.id, header]))
    expect(previewHeaders.get(fixture.ids.processLaneOne)!.label).toBe(firstHeader.label)
    expect(previewHeaders.get(fixture.ids.processLaneTwo)!.label).toBe(secondHeader.label)
    expect(previewHeaders.get(fixture.ids.processLaneThree)!.label).toBe(thirdHeader.label)
    expect(previewHeaders.get(fixture.ids.processLaneOne)!.minY).toBeCloseTo(thirdHeader.minY, 1)
    expect(previewHeaders.get(fixture.ids.processLaneTwo)!.minY).toBeCloseTo(firstHeader.minY, 1)
    expect(previewHeaders.get(fixture.ids.processLaneThree)!.minY).toBeCloseTo(secondHeader.minY, 1)

    const middleInternal = middle.incidentEdgeRoutes.find((route) => route.id === fixture.ids.processInternalEdge)!
    const heldInternal = held.incidentEdgeRoutes.find((route) => route.id === fixture.ids.processInternalEdge)!
    const middleBoundary = middle.incidentEdgeRoutes.find((route) => route.id === fixture.ids.processBoundaryEdge)!
    const heldBoundary = held.incidentEdgeRoutes.find((route) => route.id === fixture.ids.processBoundaryEdge)!
    expect(heldInternal).toMatchObject({ dashed: false, directed: true, label: 'Internal process route' })
    expect(heldBoundary).toMatchObject({ dashed: true, directed: true, label: 'Boundary process route' })
    expect(distance(middleInternal.points[0], heldInternal.points[0])).toBeGreaterThan(40)
    expect(distance(middleInternal.points.at(-1)!, heldInternal.points.at(-1)!)).toBeLessThan(1)
    expect(distance(middleBoundary.points[0], heldBoundary.points[0])).toBeGreaterThan(40)
    expect(distance(middleBoundary.points.at(-1)!, heldBoundary.points.at(-1)!)).toBeLessThan(1)
    expect(pointInside(heldInternal.points[0], heldBounds.get(fixture.ids.processTaskOne)!)).toBe(true)
    expect(pointInside(heldInternal.points.at(-1)!, heldBounds.get(fixture.ids.processTaskTwo)!)).toBe(true)
    expect(pointInside(heldBoundary.points[0], heldBounds.get(fixture.ids.processTaskThree)!)).toBe(true)
    await expect.poll(snapshot).toEqual(initial)
    await testInfo.attach('bpmn-complete-lane-reorder-preview', { body: await page.screenshot(), contentType: 'image/png' })

    const expectedGeometry = structuredClone(initialGeometry)
    for (const [id, position] of heldPositions) {
      if (!expectedGeometry[id]) continue
      expectedGeometry[id].x = position.x
      expectedGeometry[id].y = position.y
    }
    expectedGeometry[fixture.ids.processLaneOne].sortOrder = 3
    expectedGeometry[fixture.ids.processLaneTwo].sortOrder = 1
    expectedGeometry[fixture.ids.processLaneThree].sortOrder = 2
    await page.mouse.up()
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).mode).toBe('none')
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).commits).toBe(middle.commits + 1)
    await expect.poll(async () => (await nodeDragDiagnostics(canvas)).fullRenders).toBe(middle.fullRenders + 1)
    await expect.poll(async () => geometryFor(await snapshot())).toEqual(expectedGeometry)
    await expect.poll(async () => (await snapshot()).boardRevision).toBe(initial.boardRevision + 1)
    const released = await nodeDragDiagnostics(canvas)
    expect(released.liveNodeCount).toBe(0)
    expect(released.liveNodeScreenBounds).toEqual([])
    expect(released.incidentEdgeRoutes).toEqual([])

    const undo = page.getByRole('button', { name: 'Undo' })
    await expect(undo).toBeEnabled()
    await undo.click()
    await expect.poll(async () => geometryFor(await snapshot())).toEqual(initialGeometry)
    await expect(page.locator('.sync-status')).toContainText('saved')
    completed = true
  } finally {
    await deleteFixtureBoard(page, context, fixture.boardId, fixture.token, !completed)
  }
})

test('moving a content-heavy database saves small position updates without a Pixi warning', async ({ browser }) => {
  test.setTimeout(75_000)
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const fixture = await page.evaluate(async (projectId) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const headers = { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) }
    const request = async (path: string, body: unknown) => {
      const response = await fetch(`/api/v1${path}`, { method: 'POST', headers, body: JSON.stringify(body) })
      if (!response.ok) throw new Error(`${path}: ${response.status} ${await response.text()}`)
      return response.json()
    }
    const board = await request('/boards', { project_id: projectId, name: 'Database move payload fixture' })
    const databaseId = crypto.randomUUID()
    const tableIds = Array.from({ length: 120 }, () => crypto.randomUUID())
    const common = { layer_index: 0, locked: false, hidden: false }
    const operations = [
      { entity: 'node', action: 'create', id: databaseId, data: {
        node_type: 'dbmlDatabase', x: 0, y: 0, width: 1000, height: 700,
        style: {}, label: { text: 'Client Cell' }, lift: -2, parent_node_id: null,
        payload: { dbmlDialect: 'postgres', dbmlTableCount: tableIds.length, dbmlRelationshipCount: 0 },
        sort_order: 0, ...common,
      } },
      ...tableIds.map((id, index) => ({ entity: 'node', action: 'create', id, data: {
        node_type: 'dbmlTable', x: 35 + (index % 5) * 55, y: 90 + Math.floor(index / 5) * 8,
        width: 230, height: 140, style: {}, label: { text: `public.table_${index}` },
        lift: 0, parent_node_id: databaseId,
        payload: { dbmlDatabaseId: databaseId, dbmlColumns: [], dbmlNote: 'x'.repeat(10_000) },
        sort_order: index + 1, ...common,
      } })),
    ]
    await request(`/boards/${board.id}/operations`, {
      clientRequestId: crypto.randomUUID(), baseRevision: board.revision, operations,
    })
    return { boardId: board.id as string, databaseId, tableId: tableIds[0], token }
  }, projectId!)

  try {
    const pixiWarnings: string[] = []
    const saveRequests: Array<{ bytes: number; operations: Array<{ data?: Record<string, unknown> }> }> = []
    const saveStatuses: number[] = []
    page.on('console', (message) => {
      if (message.text().includes('Only Containers will be allowed to add children')) pixiWarnings.push(message.text())
    })
    page.on('request', (request) => {
      if (request.method() !== 'POST' || !request.url().endsWith(`/boards/${fixture.boardId}/operations`)) return
      saveRequests.push({
        bytes: request.postDataBuffer()?.byteLength || 0,
        operations: (request.postDataJSON() as { operations: Array<{ data?: Record<string, unknown> }> }).operations,
      })
    })
    page.on('response', (response) => {
      if (response.request().method() === 'POST' && response.url().endsWith(`/boards/${fixture.boardId}/operations`)) saveStatuses.push(response.status())
    })
    await page.goto(`/projects/${projectId}/boards/${fixture.boardId}`)
    const canvas = page.locator('.canvas-surface canvas')
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-node-count') || 0)).toBe(121)
    await page.getByRole('button', { name: 'Fit' }).click()
    const bounds = await canvas.boundingBox()
    expect(bounds).not.toBeNull()
    const centers = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
    const center = centers[fixture.databaseId]
    expect(center).toBeTruthy()
    const x = bounds!.x + center.x
    const y = bounds!.y + center.y
    await page.mouse.move(x, y)
    await page.mouse.down()
    await page.mouse.move(x + 70, y + 35, { steps: 10 })
    await page.mouse.up()
    await expect.poll(async () => saveStatuses.length).toBeGreaterThan(0)
    expect(saveStatuses).toEqual([200])
    expect(saveRequests).toHaveLength(1)
    expect(saveRequests[0].bytes).toBeLessThan(512 * 1024)
    expect(saveRequests[0].operations).toHaveLength(121)
    expect(saveRequests[0].operations.every((operation) => Object.keys(operation.data || {}).every((key) => key === 'x' || key === 'y'))).toBe(true)
    const saved = await readBoardSnapshot(page, fixture.boardId, fixture.token)
    const database = saved.nodes.find((node) => node.id === fixture.databaseId)
    const table = saved.nodes.find((node) => node.id === fixture.tableId)
    expect(database?.x).not.toBe(0)
    expect(table?.x).toBeCloseTo(35 + (database?.x || 0))
    await page.reload()
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-node-count') || 0)).toBe(121)
    const reloaded = await readBoardSnapshot(page, fixture.boardId, fixture.token)
    expect(reloaded.nodes.find((node) => node.id === fixture.databaseId)?.x).toBe(database?.x)
    expect(reloaded.nodes.find((node) => node.id === fixture.tableId)?.x).toBe(table?.x)
    const reloadedCenters = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
    const databaseCenter = reloadedCenters[fixture.databaseId]
    expect(databaseCenter).toBeTruthy()
    const reloadedBounds = await canvas.boundingBox()
    expect(reloadedBounds).not.toBeNull()
    await page.mouse.click(reloadedBounds!.x + databaseCenter.x, reloadedBounds!.y + databaseCenter.y)
    await page.getByRole('button', { name: /View type/ }).click()
    await page.getByRole('menuitemradio', { name: 'Conceptual data model' }).click()
    await expect.poll(async () => saveStatuses.length).toBe(2)
    expect(saveRequests[1].bytes).toBeLessThan(1024)
    expect(saveRequests[1].operations).toHaveLength(1)
    expect(Object.keys(saveRequests[1].operations[0].data || {})).toEqual(['style'])
    await expect.poll(async () => (await readBoardSnapshot(page, fixture.boardId, fixture.token)).nodes
      .find((node) => node.id === fixture.databaseId)?.style.dbmlViewType).toBe('conceptual')
    await page.reload()
    const persisted = await readBoardSnapshot(page, fixture.boardId, fixture.token)
    expect(persisted.nodes.find((node) => node.id === fixture.databaseId)?.style.dbmlViewType).toBe('conceptual')
    expect(pixiWarnings).toEqual([])
  } finally {
    await deleteFixtureBoard(page, context, fixture.boardId, fixture.token)
  }
})

test('large DBML-shaped boards stay idle, live-drag one table, and enforce detail budgets', async ({ browser }, testInfo) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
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
    const board = await request('/boards', { method: 'POST', body: JSON.stringify({ project_id: projectId, name: 'Large DBML performance fixture' }) })
    let revision = Number(board.revision) || 0
    const nodeIds = Array.from({ length: 2_500 }, () => crypto.randomUUID())
    const dragNodeIndex = 1_275
    const outlinePartnerIndex = dragNodeIndex - 1
    const dbmlColumns = Array.from({ length: 8 }, (_, column) => ({
      name: column === 0 ? 'id' : `field_${column}`,
      dataType: column === 0 ? 'uuid' : column % 3 === 0 ? 'timestamp' : 'varchar',
      primaryKey: column === 0, notNull: column < 4, unique: column === 0,
      increment: false, defaultValue: '', note: '',
    }))
    const nodes = nodeIds.map((id, index) => {
      const column = index % 50
      const row = Math.floor(index / 50)
      return {
        entity: 'node', action: 'create', id, data: {
          node_type: 'dbmlTable', x: (column - 25) * 340, y: (row - 25) * 260, width: 286, height: 224,
          style: { fill: '#191a1d', stroke: '#484b50', textColor: '#eef4fb', headerFill: '#202226' },
          label: { text: `public.table_${index}`, anchor: 'header', fontSize: 13 }, layer_index: index % 4, lift: index % 3, parent_node_id: null,
          locked: false, hidden: false, payload: {
            dbmlQualifiedName: `public.table_${index}`, dbmlSchemaName: 'public', dbmlTableName: `table_${index}`,
            dbmlColumns, dbmlExampleRows: [],
          }, sort_order: index === dragNodeIndex ? -2 : index === outlinePartnerIndex ? -1 : index,
        },
      }
    })
    const edges = Array.from({ length: 1_000 }, (_, index) => {
      const sourceIndex = index === 0 ? dragNodeIndex - 1 : index === 1 ? dragNodeIndex : index - 2
      const targetIndex = index === 0 ? dragNodeIndex : index === 1 ? outlinePartnerIndex : index - 1
      return {
        entity: 'edge', action: 'create', id: crypto.randomUUID(), data: {
          source_node_id: nodeIds[sourceIndex], target_node_id: nodeIds[targetIndex], source: {}, target: {},
          waypoints: [], routing: index % 2 ? 'straight' : 'smoothstep',
          style: { stroke: '#6d87a3', width: 1.5, dbmlRelationship: true, lineStyle: index === 0 ? 'dashed' : 'solid' },
          label: index < 2 ? `Target FK ${index + 1}` : index % 8 ? '' : `FK ${index}`,
          directed: index < 2 || index % 3 === 0, rewirable: true, sort_order: nodes.length + index,
        },
      }
    })
    const operations = [...nodes, ...edges]
    for (let offset = 0; offset < operations.length; offset += 1_000) {
      const result = await request(`/boards/${board.id}/operations`, {
        method: 'POST',
        body: JSON.stringify({
          clientRequestId: `large-scene-${offset}-${crypto.randomUUID()}`,
          baseRevision: revision,
          operations: operations.slice(offset, offset + 1_000),
        }),
      })
      revision = result.revision
    }
    return {
      boardId: board.id, projectId, token,
      dragNodeId: nodeIds[dragNodeIndex],
      dragCanonicalPosition: { x: 0, y: 0 },
      incidentEdgeCount: 2,
    }
  }, { projectId: projectId! })

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    const canvas = page.locator('.canvas-surface canvas')
    const evidence: Array<Record<string, string | number>> = []
    const captureEvidence = async (phase: string) => {
      evidence.push(await canvas.evaluate((element, currentPhase) => ({
        phase: currentPhase,
        renderer: element.dataset.rendererBackend || 'unknown',
        totalNodes: Number(element.dataset.sceneTotalNodeCount || 0),
        visibleNodes: Number(element.dataset.sceneVisibleNodeCount || 0),
        culledNodes: Number(element.dataset.sceneCulledNodeCount || 0),
        detailedNodes: Number(element.dataset.sceneDetailedNodeCount || 0),
        proxyNodes: Number(element.dataset.sceneProxyNodeCount || 0),
        proxyLabels: Number(element.dataset.sceneProxyLabelCount || 0),
        totalEdges: Number(element.dataset.sceneTotalEdgeCount || 0),
        visibleEdges: Number(element.dataset.sceneVisibleEdgeCount || 0),
        animatedEdges: Number(element.dataset.animatedEdgeCount || 0),
        animatedParticles: Number(element.dataset.animatedParticleCount || 0),
        sceneBuildMs: Number(element.dataset.sceneBuildMs || 0),
        framePresentMs: Number(element.dataset.framePresentMs || 0),
        maximumFramePresentMs: Number(element.dataset.maximumFramePresentMs || 0),
        lastFrameDrawCalls: Number(element.dataset.rendererLastFrameDrawCalls || 0),
        maximumFrameDrawCalls: Number(element.dataset.rendererMaximumFrameDrawCalls || 0),
        canvasBufferBytes: Number(element.dataset.canvasBufferBytes || 0),
        trackedImageTextureBytes: Number(element.dataset.trackedImageTextureBytes || 0),
      }), phase))
    }
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-node-count') || 0), { timeout: 15_000 }).toBe(2_500)
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-total-edge-count') || 0)).toBe(1_000)
    expect(await canvas.getAttribute('data-renderer-backend')).toBe('webgl')
    expect(await canvas.getAttribute('data-renderer-draw-call-instrumentation')).toBe('available')
    const sceneBudget = JSON.parse(await canvas.getAttribute('data-scene-budget') || '{}')
    expect(sceneBudget.maximumDrawCallsPerFrame).toBeGreaterThan(0)
    expect(sceneBudget.maximumFramePresentMs).toBeGreaterThan(0)
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-proxy-node-count') || 0)).toBeGreaterThan(750)
    expect(Number(await canvas.getAttribute('data-scene-detailed-node-count'))).toBeLessThanOrEqual(900)
    expect(Number(await canvas.getAttribute('data-scene-proxy-label-count'))).toBeLessThanOrEqual(sceneBudget.maximumProxyLabels)
    expect(Number(await canvas.getAttribute('data-scene-build-ms'))).toBeLessThan(1_200)
    expect(Number(await canvas.getAttribute('data-renderer-last-frame-draw-calls'))).toBeGreaterThan(0)
    expect(Number(await canvas.getAttribute('data-renderer-last-frame-draw-calls'))).toBeLessThanOrEqual(sceneBudget.maximumDrawCallsPerFrame)
    expect(Number(await canvas.getAttribute('data-animated-edge-count'))).toBe(0)
    expect(Number(await canvas.getAttribute('data-animated-particle-count'))).toBe(0)
    const idleFrameCount = Number(await canvas.getAttribute('data-presented-frame-count') || 0)
    await page.waitForTimeout(250)
    expect(Number(await canvas.getAttribute('data-presented-frame-count') || 0)).toBe(idleFrameCount)
    await captureEvidence('fit-overview')

    const canvasBounds = await canvas.boundingBox()
    expect(canvasBounds).not.toBeNull()
    const overviewCenters = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
    const overviewCenter = overviewCenters[fixture.dragNodeId]
    expect(overviewCenter).toBeTruthy()
    expect(overviewCenter.x).toBeGreaterThan(24)
    expect(overviewCenter.x).toBeLessThan(canvasBounds!.width - 24)
    expect(overviewCenter.y).toBeGreaterThan(24)
    expect(overviewCenter.y).toBeLessThan(canvasBounds!.height - 24)
    const overviewX = canvasBounds!.x + overviewCenter.x
    const overviewY = canvasBounds!.y + overviewCenter.y
    await page.mouse.click(overviewX, overviewY)
    const selectionToolbar = page.getByRole('toolbar', { name: 'Selected node actions' })
    await expect(selectionToolbar).toContainText('public.table_1275')
    await selectionToolbar.evaluate((element) => { (element as HTMLElement).style.pointerEvents = 'none' })
    await page.waitForTimeout(100)

    // A pointer-anchored discrete wheel keeps this exact deterministic table
    // under the cursor while magnifying the enormous fixture.
    await page.mouse.move(overviewX, overviewY)
    for (let step = 0; step < 10; step += 1) await page.mouse.wheel(0, -100)
    await page.waitForTimeout(250)
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-proxy-label-count') || 0)).toBeGreaterThan(0)
    expect(Number(await canvas.getAttribute('data-scene-proxy-label-count'))).toBeLessThanOrEqual(sceneBudget.maximumProxyLabels)
    await captureEvidence('proxy-label-zoom')
    for (let step = 10; step < 18; step += 1) await page.mouse.wheel(0, -100)
    await page.waitForTimeout(350)
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-culled-node-count') || 0)).toBeGreaterThan(2_000)
    expect(Number(await canvas.getAttribute('data-scene-visible-node-count'))).toBeLessThan(500)
    expect(Number(await canvas.getAttribute('data-scene-detailed-node-count'))).toBeLessThanOrEqual(900)
    expect(Number(await canvas.getAttribute('data-scene-proxy-label-count'))).toBeLessThanOrEqual(sceneBudget.maximumProxyLabels)
    expect(Number(await canvas.getAttribute('data-scene-build-ms'))).toBeLessThan(1_200)
    expect(Number(await canvas.getAttribute('data-renderer-last-frame-draw-calls'))).toBeLessThanOrEqual(sceneBudget.maximumDrawCallsPerFrame)
    await captureEvidence('zoomed-editing')

    const visibleCenters = JSON.parse(await canvas.getAttribute('data-canvas-node-centers') || '{}') as Record<string, { x: number; y: number }>
    const visibleCenter = visibleCenters[fixture.dragNodeId]
    expect(visibleCenter).toBeTruthy()
    expect(visibleCenter.x).toBeGreaterThan(24)
    expect(visibleCenter.x).toBeLessThan(canvasBounds!.width - 24)
    expect(visibleCenter.y).toBeGreaterThan(24)
    expect(visibleCenter.y).toBeLessThan(canvasBounds!.height - 24)
    const readNodeDrag = () => nodeDragDiagnostics(canvas)
    const dragX = canvasBounds!.x + visibleCenter.x
    const dragY = canvasBounds!.y + visibleCenter.y
    await page.mouse.move(dragX, dragY)
    await page.mouse.down()
    await page.mouse.move(dragX + 2, dragY + 2)
    await expect.poll(async () => (await readNodeDrag()).mode).toBe('live-object')
    await page.waitForTimeout(80)
    const dragStart = await readNodeDrag()
    expect(dragStart.nodeId).toBe(fixture.dragNodeId)
    expect(dragStart.canonicalPosition).toEqual(fixture.dragCanonicalPosition)
    expect(dragStart.transientWorldBounds).not.toBeNull()
    expect(dragStart.transientScreenBounds).not.toBeNull()
    expect(dragStart.livePartCount).toBeGreaterThan(0)
    expect(dragStart.incidentEdgeCount).toBe(fixture.incidentEdgeCount)
    expect(dragStart.pausedParticleCount).toBe(0)

    const dragSamples = []
    for (let step = 1; step <= 24; step += 1) {
      await page.mouse.move(dragX + 2 + 70 * step / 24, dragY + 2 + 46 * step / 24)
      if (step % 6 === 0) {
        await page.waitForTimeout(20)
        dragSamples.push(await readNodeDrag())
      }
    }
    await expect.poll(async () => (await readNodeDrag()).transientScreenBounds?.x || 0)
      .toBeGreaterThan(dragStart.transientScreenBounds!.x + 40)
    const dragDuring = await readNodeDrag()
    expect(dragDuring.transientScreenBounds!.y).toBeGreaterThan(dragStart.transientScreenBounds!.y + 20)
    expect(dragDuring.transientWorldBounds!.x).toBeGreaterThan(dragStart.transientWorldBounds!.x)
    expect(dragDuring.transientWorldBounds!.y).toBeGreaterThan(dragStart.transientWorldBounds!.y)
    expect(dragDuring.previewFrames).toBeGreaterThan(dragStart.previewFrames)
    for (const sample of dragSamples) {
      expect(sample.mode).toBe('live-object')
      expect(sample.nodeId).toBe(fixture.dragNodeId)
      expect(sample.canonicalPosition).toEqual(dragStart.canonicalPosition)
      expect(sample.fullRenders).toBe(dragStart.fullRenders)
      expect(sample.commits).toBe(dragStart.commits)
      expect(sample.incidentEdgeCount).toBe(fixture.incidentEdgeCount)
    }
    await testInfo.attach('dbml-live-static-edges.png', { body: await page.screenshot(), contentType: 'image/png' })
    await page.mouse.up()
    await expect.poll(async () => (await readNodeDrag()).mode).toBe('none')
    await expect.poll(async () => (await readNodeDrag()).commits).toBe(dragStart.commits + 1)
    await expect.poll(async () => (await readNodeDrag()).fullRenders).toBe(dragStart.fullRenders + 1)
    expect((await readNodeDrag()).transientScreenBounds).toBeNull()
    await captureEvidence('drag-committed')

    await page.getByRole('button', { name: 'Fit' }).click()
    await page.waitForTimeout(650)
    await expect.poll(async () => Number(await canvas.getAttribute('data-scene-proxy-node-count') || 0)).toBeGreaterThan(750)
    expect(Number(await canvas.getAttribute('data-scene-detailed-node-count'))).toBeLessThanOrEqual(900)
    expect(Number(await canvas.getAttribute('data-scene-proxy-label-count'))).toBeLessThanOrEqual(sceneBudget.maximumProxyLabels)
    expect(Number(await canvas.getAttribute('data-scene-build-ms'))).toBeLessThan(1_200)
    expect(Number(await canvas.getAttribute('data-renderer-maximum-frame-draw-calls'))).toBeLessThanOrEqual(sceneBudget.maximumDrawCallsPerFrame)
    expect(Number(await canvas.getAttribute('data-maximum-frame-present-ms'))).toBeLessThanOrEqual(sceneBudget.maximumFramePresentMs)
    await captureEvidence('refit-overview')
    const evidencePath = testInfo.outputPath('dbml-scene-performance.json')
    await writeFile(evidencePath, JSON.stringify({ sceneBudget, evidence }, null, 2))
    await testInfo.attach('dbml-scene-performance.json', {
      path: evidencePath,
      contentType: 'application/json',
    })
  } finally {
    await deleteFixtureBoard(page, context, fixture.boardId, fixture.token)
  }
})

test('committed task edits propagate to a second browser session', async ({ browser }) => {
  const firstContext = await browser.newContext()
  const secondContext = await browser.newContext()
  const [first, second] = await Promise.all([loginAndOpen(firstContext), loginAndOpen(secondContext)])
  const value = `Scope review ${Date.now()}`
  const firstInput = first.getByLabel('Activity 1', { exact: true })
  const original = await firstInput.inputValue()
  const zoomLabel = first.locator('.zoom-bar > span:not(.zoom-bar__divider)')
  const zoomBefore = await zoomLabel.textContent()
  try {
    await firstInput.fill(value)
    await firstInput.blur()
    await expect(second.getByLabel('Activity 1', { exact: true })).toHaveValue(value, { timeout: 10_000 })
    await expect(zoomLabel).toHaveText(zoomBefore || '')
  } finally {
    await firstInput.fill(original)
    await firstInput.blur()
    await expect(second.getByLabel('Activity 1', { exact: true })).toHaveValue(original, { timeout: 10_000 })
    await firstContext.close()
    await secondContext.close()
  }
})

test('a nested branch can be indented another level and outdented again', async ({ browser }) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const taskName = 'Build experience'
  const lane = page.getByLabel(`Lane for ${taskName}`)
  const taskRow = lane.locator('xpath=ancestor::tr')
  const code = taskRow.locator('.outline-code')
  const start = taskRow.locator(`input[aria-label="Start for ${taskName}"]`)
  const finish = taskRow.locator(`input[aria-label="Finish for ${taskName}"]`)
  const parentStart = page.locator('input[aria-label="Start for Confirm scope"]')
  const parentFinish = page.locator('input[aria-label="Finish for Confirm scope"]')
  const originalCode = (await code.textContent())!.trim()
  const originalDepth = originalCode.split('.').length
  const originalStart = await start.inputValue()
  const originalFinish = await finish.inputValue()
  const originalLane = await lane.inputValue()
  const originalParentStart = await parentStart.inputValue()
  const originalParentFinish = await parentFinish.inputValue()
  try {
    await taskRow.hover()
    const indent = taskRow.getByLabel(`Indent ${taskName} under previous sibling`)
    await expect(indent).toBeEnabled()
    await indent.click()
    await expect.poll(async () => ((await code.textContent()) || '').trim().split('.').length).toBe(originalDepth + 1)
    await taskRow.hover()
    const outdent = taskRow.getByLabel(`Outdent ${taskName} one level`)
    await expect(outdent).toBeEnabled()
    await outdent.click()
    await expect.poll(async () => ((await code.textContent()) || '').trim()).toBe(originalCode)
  } finally {
    const currentDepth = ((await code.textContent()) || '').trim().split('.').length
    if (currentDepth > originalDepth) {
      await taskRow.hover()
      await taskRow.getByLabel(`Outdent ${taskName} one level`).click()
      await expect.poll(async () => ((await code.textContent()) || '').trim()).toBe(originalCode)
    }
    if (await start.inputValue() !== originalStart) { await start.fill(originalStart); await start.blur() }
    if (await finish.inputValue() !== originalFinish) { await finish.fill(originalFinish); await finish.blur() }
    if (await lane.inputValue() !== originalLane) { await lane.selectOption(originalLane) }
    if (await parentStart.inputValue() !== originalParentStart) { await parentStart.fill(originalParentStart); await parentStart.blur() }
    if (await parentFinish.inputValue() !== originalParentFinish) { await parentFinish.fill(originalParentFinish); await parentFinish.blur() }
    await expect(page.locator('.sync-status')).toContainText('saved')
    await context.close()
  }
})

test('dragging an activity below its same-lane neighbour persists a compact reorder', async ({ browser }, testInfo) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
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
      method: 'POST', body: JSON.stringify({ project_id: projectId, name: 'Same-lane reorder fixture' }),
    })
    const placement = await request(`/boards/${board.id}/timeline-placements`, {
      method: 'POST', body: JSON.stringify({
        name: 'Reorder timeline', x: 80, y: 80, width: 1_000, height: 360,
        range_start: '2026-08-17', range_end: '2026-09-17', include_demo_items: false,
      }),
    })
    const createScheduledTask = async (title: string, stackIndex: number) => {
      const task = await request('/tasks', {
        method: 'POST', body: JSON.stringify({ project_id: projectId, title }),
      })
      return request(`/timelines/${placement.timeline.id}/tasks`, {
        method: 'POST', body: JSON.stringify({
          task_id: task.id, lane_id: placement.lanes[0].id, sibling_order: stackIndex,
          stack_index: stackIndex, start_date: '2026-08-20', finish_date: '2026-08-24',
        }),
      })
    }
    const confirm = await createScheduledTask('Confirm scope', 0)
    const build = await createScheduledTask('Build experience', 1)
    return { token, projectId, boardId: board.id, confirmId: confirm.id, buildId: build.id }
  }, { projectId: projectId! })

  try {
    await page.goto(`/projects/${fixture.projectId}/boards/${fixture.boardId}`)
    await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
    const switchTo2D = page.getByRole('button', { name: 'Switch to 2D' })
    if (await switchTo2D.isVisible()) await switchTo2D.click()
    await page.getByRole('button', { name: 'Fit' }).click()
    await page.waitForTimeout(500)

    const canvas = page.locator('.canvas-surface canvas')
    const canvasBox = await canvas.boundingBox()
    expect(canvasBox).not.toBeNull()
    const taskCenters = JSON.parse(await canvas.getAttribute('data-timeline-task-centers') || '{}') as Record<string, { x: number; y: number }>
    expect(taskCenters[fixture.confirmId]).toBeTruthy()
    expect(taskCenters[fixture.buildId]).toBeTruthy()
    const stackStep = Math.max(8, Math.abs(taskCenters[fixture.buildId].y - taskCenters[fixture.confirmId].y))
    const x = canvasBox!.x + taskCenters[fixture.confirmId].x
    await page.mouse.move(x, canvasBox!.y + taskCenters[fixture.confirmId].y)
    await page.mouse.down()
    await page.mouse.move(x, canvasBox!.y + taskCenters[fixture.buildId].y + stackStep, { steps: 12 })
    await testInfo.attach('same-lane-reorder-preview', { body: await page.screenshot(), contentType: 'image/png' })
    await page.mouse.up()
    await expect(page.locator('.sync-status')).toContainText('saved')

    const persistedIndexes = async () => page.evaluate(async ({ boardId, token, ids }) => {
      const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
      const snapshot = await response.json()
      return Object.fromEntries(snapshot.timelineTasks
        .filter((item: { id: string }) => ids.includes(item.id))
        .map((item: { id: string; stack_index: number }) => [item.id, item.stack_index])) as Record<string, number>
    }, { boardId: fixture.boardId, token: fixture.token, ids: [fixture.confirmId, fixture.buildId] })
    await expect.poll(persistedIndexes).toEqual({
      [fixture.confirmId]: 1,
      [fixture.buildId]: 0,
    })
  } finally {
    await page.evaluate(async ({ boardId, token }) => {
      await fetch(`/api/v1/boards/${boardId}`, { method: 'DELETE', headers: { Authorization: `Bearer ${token}` } })
    }, fixture)
    await context.close()
  }
})

test('a first pointer gesture moves tasks between lanes and moves the complete timeline container', async ({ browser }, testInfo) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const laneSelect = page.getByLabel('Lane for Confirm scope')
  const startInput = page.locator('input[aria-label="Start for Confirm scope"]')
  const finishInput = page.locator('input[aria-label="Finish for Confirm scope"]')
  const originalLane = await laneSelect.inputValue()
  const originalLaneLabel = await laneSelect.locator('option:checked').textContent()
  const originalStart = await startInput.inputValue()
  const originalFinish = await finishInput.inputValue()
  const destinationLaneLabel = originalLaneLabel === 'Planning' ? 'Delivery' : 'Planning'
  try {
    let geometry = await fittedTimelineGeometry(page)
    const timelineItemId = await laneSelect.evaluate((element) => (element.closest('tr') as HTMLElement).dataset.timelineItemId || '')
    const destinationLaneId = await laneSelect.locator('option', { hasText: destinationLaneLabel }).getAttribute('value')
    const canvas = page.locator('.canvas-surface canvas')
    const canvasBox = await canvas.boundingBox()
    const taskCenters = JSON.parse(await canvas.getAttribute('data-timeline-task-centers') || '{}') as Record<string, { x: number; y: number }>
    const laneCenters = JSON.parse(await canvas.getAttribute('data-timeline-lane-centers') || '{}') as Record<string, { x: number; y: number }>
    const taskX = canvasBox!.x + taskCenters[timelineItemId].x
    const sourceY = canvasBox!.y + taskCenters[timelineItemId].y
    const destinationY = canvasBox!.y + laneCenters[destinationLaneId!].y
    await page.mouse.move(taskX, sourceY)
    await page.mouse.down({ button: 'right' })
    await page.mouse.move(taskX + 80, sourceY + 48, { steps: 8 })
    await page.mouse.up({ button: 'right' })
    await expect(page.locator('.canvas-context-menu')).toBeVisible()
    await expect(laneSelect).toHaveValue(originalLane)
    await expect(startInput).toHaveValue(originalStart)
    await expect(finishInput).toHaveValue(originalFinish)
    await page.keyboard.press('Escape')
    await expect(page.locator('.canvas-context-menu')).toHaveCount(0)
    await page.mouse.move(taskX, sourceY)
    await page.mouse.down()
    await page.mouse.move(taskX, destinationY, { steps: 12 })
    await testInfo.attach('cross-lane-drag-preview', { body: await page.screenshot(), contentType: 'image/png' })
    await page.mouse.up()
    await expect(laneSelect.locator('option:checked')).toHaveText(destinationLaneLabel)
    await expect(startInput).toHaveValue(originalStart)
    await expect(finishInput).toHaveValue(originalFinish)
    await expect(page.getByRole('dialog', { name: 'Schedule was not changed' })).toHaveCount(0)
    await expect(page.locator('.sync-status')).toContainText('saved')

    await fittedTimelineGeometry(page)
    const originalLaneId = originalLane
    const movedTaskCenters = JSON.parse(await canvas.getAttribute('data-timeline-task-centers') || '{}') as Record<string, { x: number; y: number }>
    const movedLaneCenters = JSON.parse(await canvas.getAttribute('data-timeline-lane-centers') || '{}') as Record<string, { x: number; y: number }>
    await page.mouse.move(canvasBox!.x + movedTaskCenters[timelineItemId].x, canvasBox!.y + movedTaskCenters[timelineItemId].y)
    await page.mouse.down()
    await page.mouse.move(canvasBox!.x + movedTaskCenters[timelineItemId].x, canvasBox!.y + movedLaneCenters[originalLaneId].y, { steps: 12 })
    await page.mouse.up()
    await expect(laneSelect).toHaveValue(originalLane)
    await page.waitForTimeout(500)

    geometry = await fittedTimelineGeometry(page)
    const before = await geometry.table.boundingBox()
    const headerX = before!.x + 190 * geometry.scale
    const headerY = geometry.chartTop + 22 * geometry.scale
    await page.mouse.move(headerX, headerY)
    await page.mouse.down()
    await page.mouse.move(headerX + 64, headerY + 42, { steps: 10 })
    await page.mouse.up()
    const moved = await geometry.table.boundingBox()
    expect(moved!.x - before!.x).toBeCloseTo(64, 0)
    expect(moved!.y - before!.y).toBeCloseTo(42, 0)
    await expect(page.locator('.sync-status')).toContainText('saved')

    const movedHeaderX = headerX + 64
    const movedHeaderY = headerY + 42
    await page.mouse.move(movedHeaderX, movedHeaderY)
    await page.mouse.down()
    await page.mouse.move(headerX, headerY, { steps: 10 })
    await page.mouse.up()
    await expect(page.locator('.sync-status')).toContainText('saved')
    const restored = await geometry.table.boundingBox()
    expect(restored!.x).toBeCloseTo(before!.x, 0)
    expect(restored!.y).toBeCloseTo(before!.y, 0)
  } finally {
    if (await laneSelect.inputValue() !== originalLane) await laneSelect.selectOption(originalLane)
    if (await startInput.inputValue() !== originalStart) { await startInput.fill(originalStart); await startInput.blur() }
    if (await finishInput.inputValue() !== originalFinish) { await finishInput.fill(originalFinish); await finishInput.blur() }
    await context.close()
  }
})

test('exports the canvas and a structured timeline workbook', async ({ browser }) => {
  const context = await browser.newContext({ acceptDownloads: true })
  const page = await loginAndOpen(context)
  const showObject = page.getByRole('region', { name: 'Canvas object navigator' }).getByRole('button', { name: /^Show / })
  await showObject.focus()
  await showObject.press('Enter')
  await expect(page.getByRole('toolbar', { name: 'Selected node actions' })).toBeVisible()
  await page.getByRole('button', { name: 'Switch to 3D' }).click()
  await expect(page.getByRole('button', { name: 'Switch to 2D' })).toBeVisible()
  await page.waitForTimeout(500)
  const pngPromise = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Project actions' }).click()
  await page.getByRole('menu', { name: 'Project actions menu' }).getByRole('menuitem', { name: 'Export' }).click()
  const png = await pngPromise
  expect(png.suggestedFilename()).toMatch(/\.png$/)
  await expect(page.getByRole('button', { name: 'Switch to 2D' })).toBeVisible()
  await expect(page.getByRole('toolbar', { name: 'Selected node actions' })).toBeVisible()
  await page.getByRole('button', { name: 'Export XLSX' }).click()
  const exportDialog = page.getByRole('dialog', { name: /Export Launch timeline/ })
  await expect(exportDialog).toBeVisible()
  const xlsxPromise = page.waitForEvent('download')
  await exportDialog.getByRole('button', { name: 'Export XLSX' }).click()
  const xlsx = await xlsxPromise
  const archive = unzipSync(new Uint8Array(await readFile((await xlsx.path())!)))
  const sheet = strFromU8(archive['xl/worksheets/sheet1.xml'])
  expect(sheet).toContain('state="frozen"')
  expect(sheet).toContain('<autoFilter')
  expect(sheet).toContain('>Dependencies</t>')
  await page.getByLabel('Timeline XLSX file').setInputFiles({
    name: xlsx.suggestedFilename(),
    mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    buffer: await readFile((await xlsx.path())!),
  })
  const importWizard = page.locator('.timeline-import-wizard')
  await expect(importWizard).toBeVisible()
  await expect(importWizard).toContainText(/columns detected/)
  await page.getByRole('button', { name: 'Cancel' }).click()
  await page.getByRole('button', { name: 'Maximise' }).click()
  await expect(page.locator('.canvas-stage--timeline-maximised')).toBeVisible()
  await page.getByRole('button', { name: 'Close maximised timeline view' }).click()
  await context.close()
})
