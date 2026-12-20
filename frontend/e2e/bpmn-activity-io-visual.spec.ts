import { expect, test, type BrowserContext, type Page } from '@playwright/test'

async function loginAndOpen(context: BrowserContext): Promise<Page> {
  const page = await context.newPage()
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await page.locator('.projects-home__project-card:not(.is-loading)').first().click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  return page
}

async function createIsolatedBoard(page: Page, projectId: string) {
  const board = await page.evaluate(async (projectId) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const response = await fetch('/api/v1/boards', {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_id: projectId, name: 'BPMN Activity IO visual evidence' }),
    })
    if (!response.ok) throw new Error(`Board creation failed: ${response.status}`)
    return response.json()
  }, projectId)
  await page.goto(`/projects/${projectId}/boards/${board.id}`)
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  return board
}

async function deleteIsolatedBoard(page: Page, boardId: string) {
  const result = await page.evaluate(async (boardId) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const response = await fetch(`/api/v1/boards/${boardId}`, {
      method: 'DELETE', headers: { Authorization: `Bearer ${token}` },
    })
    return { status: response.status, body: await response.json().catch(() => ({})) }
  }, boardId)
  expect(
    result.status === 204
    || (result.status === 422 && result.body?.detail?.code === 'normative_graph_patch_required'),
  ).toBe(true)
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

const activityIoXml = `<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" xmlns:di="http://www.omg.org/spec/DD/20100524/DI" id="Definitions_ActivityIO" targetNamespace="urn:costruct:e2e:activity-io">
  <bpmn:process id="Process_ActivityIO" name="Order review IO" isExecutable="false">
    <bpmn:dataObject id="DataObject_Request" name="Order request" />
    <bpmn:dataObjectReference id="DataReference_Request" name="Order request" dataObjectRef="DataObject_Request" />
    <bpmn:dataObject id="DataObject_Decision" name="Review decision" />
    <bpmn:dataObjectReference id="DataReference_Decision" name="Review decision" dataObjectRef="DataObject_Decision" />
    <bpmn:startEvent id="Start_Review" name="Request received" />
    <bpmn:task id="Task_Review" name="Review order">
      <bpmn:ioSpecification id="IO_Review">
        <bpmn:dataInput id="Input_Review" name="Review input" />
        <bpmn:dataOutput id="Output_Review" name="Review result" />
        <bpmn:inputSet id="InputSet_Review"><bpmn:dataInputRefs>Input_Review</bpmn:dataInputRefs></bpmn:inputSet>
        <bpmn:outputSet id="OutputSet_Review"><bpmn:dataOutputRefs>Output_Review</bpmn:dataOutputRefs></bpmn:outputSet>
      </bpmn:ioSpecification>
      <bpmn:dataInputAssociation id="Association_ReviewInput">
        <bpmn:sourceRef>DataReference_Request</bpmn:sourceRef>
        <bpmn:targetRef>Input_Review</bpmn:targetRef>
      </bpmn:dataInputAssociation>
      <bpmn:dataOutputAssociation id="Association_ReviewOutput">
        <bpmn:sourceRef>Output_Review</bpmn:sourceRef>
        <bpmn:targetRef>DataReference_Decision</bpmn:targetRef>
      </bpmn:dataOutputAssociation>
    </bpmn:task>
    <bpmn:endEvent id="End_Review" name="Review complete" />
    <bpmn:sequenceFlow id="Flow_StartReview" sourceRef="Start_Review" targetRef="Task_Review" />
    <bpmn:sequenceFlow id="Flow_ReviewEnd" sourceRef="Task_Review" targetRef="End_Review" />
  </bpmn:process>
  <bpmndi:BPMNDiagram id="Diagram_ActivityIO">
    <bpmndi:BPMNPlane id="Plane_ActivityIO" bpmnElement="Process_ActivityIO">
      <bpmndi:BPMNShape id="Shape_Start" bpmnElement="Start_Review"><dc:Bounds x="100" y="120" width="42" height="42" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Task" bpmnElement="Task_Review"><dc:Bounds x="480" y="100" width="170" height="90" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_End" bpmnElement="End_Review"><dc:Bounds x="990" y="120" width="42" height="42" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Request" bpmnElement="DataReference_Request"><dc:Bounds x="205" y="260" width="100" height="120" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Input" bpmnElement="Input_Review"><dc:Bounds x="385" y="275" width="120" height="90" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Output" bpmnElement="Output_Review"><dc:Bounds x="680" y="275" width="120" height="90" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Decision" bpmnElement="DataReference_Decision"><dc:Bounds x="880" y="260" width="100" height="120" /></bpmndi:BPMNShape>
      <bpmndi:BPMNEdge id="Edge_StartReview" bpmnElement="Flow_StartReview"><di:waypoint x="142" y="141" /><di:waypoint x="480" y="141" /></bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="Edge_ReviewEnd" bpmnElement="Flow_ReviewEnd"><di:waypoint x="650" y="141" /><di:waypoint x="990" y="141" /></bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="Edge_ReviewInput" bpmnElement="Association_ReviewInput"><di:waypoint x="305" y="320" /><di:waypoint x="385" y="320" /></bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="Edge_ReviewOutput" bpmnElement="Association_ReviewOutput"><di:waypoint x="800" y="320" /><di:waypoint x="880" y="320" /></bpmndi:BPMNEdge>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>`

test('renders shaped Activity DataInput/DataOutput and both directed Data Associations', async ({ browser }, testInfo) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const route = page.url().match(/\/projects\/([^/]+)\/boards\/([^/?#]+)/)
  const projectId = route?.[1]
  const originalBoardId = route?.[2]
  expect(projectId).toBeTruthy()
  expect(originalBoardId).toBeTruthy()
  const board = await createIsolatedBoard(page, projectId!)
  try {
    await page.getByRole('button', { name: 'Add element' }).click()
    const catalog = page.getByRole('dialog', { name: 'Add to canvas' })
    await catalog.getByRole('button', { name: /BPMN process map/ }).click()
    await catalog.getByRole('button', { name: 'Choose BPMN process map' }).click()
    await page.getByRole('dialog', { name: 'Configure BPMN process map' }).getByRole('button', { name: 'Import BPMN 2.0 file…' }).click()
    const modal = page.getByRole('dialog', { name: 'Import BPMN process' })
    await modal.getByLabel('BPMN file').setInputFiles({
      name: 'activity-io.bpmn', mimeType: 'application/bpmn+xml', buffer: Buffer.from(activityIoXml),
    })
    await expect(modal.getByText('Where should this process go?')).toBeVisible()
    await modal.getByRole('button', { name: 'Click to place' }).click()
    const canvas = page.locator('.canvas-surface canvas')
    const canvasBox = await canvas.boundingBox()
    expect(canvasBox).not.toBeNull()
    await page.mouse.click(canvasBox!.x + canvasBox!.width / 2, canvasBox!.y + canvasBox!.height / 2)
    await page.getByRole('dialog', { name: 'Import BPMN process' }).getByRole('button', { name: 'Done' }).click()
    await page.getByRole('button', { name: 'Fit' }).evaluate((element) => (element as HTMLButtonElement).click())

    const snapshot = await page.evaluate(async (boardId) => {
      const token = sessionStorage.getItem('costruct-token') || ''
      const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
      if (!response.ok) throw new Error(`Snapshot failed: ${response.status}`)
      return response.json()
    }, board.id)
    const nodesByKey = Object.fromEntries(snapshot.nodes.map((node: { id: string; payload: Record<string, unknown> }) => [node.payload.bpmn_semantic_key, node]))
    const edgesByKey = Object.fromEntries(snapshot.edges.map((edge: { style: Record<string, unknown> }) => [edge.style.bpmn_semantic_key, edge]))
    expect(nodesByKey.Input_Review).toMatchObject({ node_type: 'bpmnDataInput', label: { text: 'Review input' } })
    expect(nodesByKey.Output_Review).toMatchObject({ node_type: 'bpmnDataOutput', label: { text: 'Review result' } })
    expect(edgesByKey.Association_ReviewInput).toMatchObject({
      source_node_id: nodesByKey.DataReference_Request.id,
      target_node_id: nodesByKey.Input_Review.id,
      directed: true,
      style: { bpmnFlowKind: 'data_input', lineStyle: 'dotted' },
    })
    expect(edgesByKey.Association_ReviewOutput).toMatchObject({
      source_node_id: nodesByKey.Output_Review.id,
      target_node_id: nodesByKey.DataReference_Decision.id,
      directed: true,
      style: { bpmnFlowKind: 'data_output', lineStyle: 'dotted' },
    })

    await expect.poll(async () => JSON.parse(await canvas.getAttribute('data-bpmn-node-centers') || '{}'))
      .toMatchObject({
        [nodesByKey.Input_Review.id]: { visible: true },
        [nodesByKey.Output_Review.id]: { visible: true },
      })
    const inputCentre = JSON.parse(await canvas.getAttribute('data-bpmn-node-centers') || '{}')[nodesByKey.Input_Review.id]
    await page.mouse.click(canvasBox!.x + inputCentre.x, canvasBox!.y + inputCentre.y)
    await expect(page.getByRole('toolbar', { name: 'Selected node actions' })).toContainText('Review input')

    const evidencePath = testInfo.outputPath('activity-io-data-associations.png')
    await page.screenshot({ path: evidencePath, fullPage: true })
    await testInfo.attach('activity-io-data-associations', { path: evidencePath, contentType: 'image/png' })
  } finally {
    await deleteIsolatedBoard(page, board.id)
    await restoreBoardRecency(page, originalBoardId!)
    await context.close()
  }
})
