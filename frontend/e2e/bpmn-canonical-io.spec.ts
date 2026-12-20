import { createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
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

async function createIsolatedBoard(page: Page, projectId: string, name: string) {
  const board = await page.evaluate(async ({ projectId, name }) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const response = await fetch('/api/v1/boards', {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_id: projectId, name }),
    })
    if (!response.ok) throw new Error(`Board creation failed: ${response.status}`)
    return response.json()
  }, { projectId, name })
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

// Deliberately extension-free: nested lanes, a nested subprocess, native
// activity attributes, conversations, and hand-authored DI all originate in
// standard BPMN XML rather than a Costruct sidecar.
const losslessBpmnXml = `<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" xmlns:di="http://www.omg.org/spec/DD/20100524/DI" id="Defs_VisualAudit" targetNamespace="urn:costruct:e2e:canonical-io">
  <bpmn:collaboration id="Collaboration_Order">
    <bpmn:participant id="Participant_Buyer" name="Buyer" processRef="Process_Order" />
    <bpmn:participant id="Participant_Seller" name="Seller" />
    <bpmn:conversation id="Conversation_Order" name="Order discussion">
      <bpmn:participantRef>Participant_Buyer</bpmn:participantRef>
      <bpmn:participantRef>Participant_Seller</bpmn:participantRef>
    </bpmn:conversation>
    <bpmn:conversationLink id="ConversationLink_Buyer" sourceRef="Participant_Buyer" targetRef="Conversation_Order" />
    <bpmn:conversationLink id="ConversationLink_Seller" sourceRef="Participant_Seller" targetRef="Conversation_Order" />
  </bpmn:collaboration>
  <bpmn:process id="Process_Order" name="Lossless order approval" processType="Private" isClosed="false" isExecutable="false">
    <bpmn:laneSet id="LaneSet_Roles">
      <bpmn:lane id="Lane_Operations" name="Operations">
        <bpmn:childLaneSet id="LaneSet_Teams">
          <bpmn:lane id="Lane_Approvals" name="Approvals">
            <bpmn:flowNodeRef>Start_Order</bpmn:flowNodeRef>
            <bpmn:flowNodeRef>SubProcess_Review</bpmn:flowNodeRef>
            <bpmn:flowNodeRef>End_Order</bpmn:flowNodeRef>
          </bpmn:lane>
        </bpmn:childLaneSet>
      </bpmn:lane>
    </bpmn:laneSet>
    <bpmn:startEvent id="Start_Order" name="Order received" />
    <bpmn:subProcess id="SubProcess_Review" name="Review order" completionQuantity="2" isForCompensation="true" triggeredByEvent="false">
      <bpmn:startEvent id="Start_Review" name="Review starts" />
      <bpmn:userTask id="Task_Review" name="Review details" startQuantity="1" completionQuantity="3" />
      <bpmn:endEvent id="End_Review" name="Review complete" />
      <bpmn:sequenceFlow id="Flow_Review_Start" sourceRef="Start_Review" targetRef="Task_Review" />
      <bpmn:sequenceFlow id="Flow_Review_End" sourceRef="Task_Review" targetRef="End_Review" />
    </bpmn:subProcess>
    <bpmn:endEvent id="End_Order" name="Order approved" />
    <bpmn:sequenceFlow id="Flow_Order_Start" sourceRef="Start_Order" targetRef="SubProcess_Review" />
    <bpmn:sequenceFlow id="Flow_Order_End" sourceRef="SubProcess_Review" targetRef="End_Order" />
  </bpmn:process>
  <bpmndi:BPMNDiagram id="Diagram_Order">
    <bpmndi:BPMNPlane id="Plane_Order" bpmnElement="Collaboration_Order">
      <bpmndi:BPMNShape id="Shape_Buyer" bpmnElement="Participant_Buyer" isHorizontal="true"><dc:Bounds x="100.5" y="80.25" width="1000.75" height="320.5" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Seller" bpmnElement="Participant_Seller" isHorizontal="true"><dc:Bounds x="100.5" y="430.75" width="1000.75" height="180.5" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Operations" bpmnElement="Lane_Operations" isHorizontal="true"><dc:Bounds x="100.5" y="176.25" width="1000.75" height="208.5" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Approvals" bpmnElement="Lane_Approvals" isHorizontal="true"><dc:Bounds x="116.5" y="192.25" width="968.75" height="176.5" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Start_Order" bpmnElement="Start_Order"><dc:Bounds x="205.25" y="205.5" width="42.5" height="42.5" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_SubProcess" bpmnElement="SubProcess_Review" isExpanded="true"><dc:Bounds x="390.75" y="200.5" width="390.5" height="165.25" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Start_Review" bpmnElement="Start_Review"><dc:Bounds x="425.5" y="215.75" width="36.25" height="36.25" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Task_Review" bpmnElement="Task_Review"><dc:Bounds x="505.5" y="210.25" width="140.75" height="88.5" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_End_Review" bpmnElement="End_Review"><dc:Bounds x="700.25" y="215.75" width="36.25" height="36.25" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_End_Order" bpmnElement="End_Order"><dc:Bounds x="910.25" y="205.5" width="42.5" height="42.5" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Conversation" bpmnElement="Conversation_Order"><dc:Bounds x="1210.5" y="290.25" width="150.75" height="90.5" /></bpmndi:BPMNShape>
      <bpmndi:BPMNEdge id="Edge_Order_Start" bpmnElement="Flow_Order_Start"><di:waypoint x="247.75" y="226.75" /><di:waypoint x="390.75" y="226.75" /></bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="Edge_Order_End" bpmnElement="Flow_Order_End"><di:waypoint x="781.25" y="226.75" /><di:waypoint x="910.25" y="226.75" /></bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="Edge_Review_Start" bpmnElement="Flow_Review_Start"><di:waypoint x="461.75" y="233.875" /><di:waypoint x="505.5" y="233.875" /></bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="Edge_Review_End" bpmnElement="Flow_Review_End"><di:waypoint x="646.25" y="233.875" /><di:waypoint x="700.25" y="233.875" /></bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="Edge_Conversation_Buyer" bpmnElement="ConversationLink_Buyer"><di:waypoint x="1101.25" y="240.5" /><di:waypoint x="1285.875" y="240.5" /><di:waypoint x="1285.875" y="290.25" /></bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="Edge_Conversation_Seller" bpmnElement="ConversationLink_Seller"><di:waypoint x="1101.25" y="521" /><di:waypoint x="1285.875" y="521" /><di:waypoint x="1285.875" y="380.75" /></bpmndi:BPMNEdge>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>`

test('visible canonical BPMN import snapshots and exports the exact server XML without flattening semantics or DI', async ({ browser }, testInfo) => {
  const context = await browser.newContext()
  const page = await loginAndOpen(context)
  const route = page.url().match(/\/projects\/([^/]+)\/boards\/([^/?#]+)/)
  const projectId = route?.[1]
  const originalBoardId = route?.[2]
  expect(projectId).toBeTruthy()
  expect(originalBoardId).toBeTruthy()
  const isolatedBoard = await createIsolatedBoard(page, projectId!, 'Canonical BPMN import evidence')
  const canvas = page.locator('.canvas-surface canvas')
  const canvasBox = await canvas.boundingBox()
  expect(canvasBox).not.toBeNull()

  await page.getByRole('button', { name: 'Add element' }).click()
  const catalog = page.getByRole('dialog', { name: 'Add to canvas' })
  await catalog.getByRole('button', { name: /BPMN process map/ }).click()
  await catalog.getByRole('button', { name: 'Choose BPMN process map' }).click()
  await page.getByRole('dialog', { name: 'Configure BPMN process map' }).getByRole('button', { name: 'Import BPMN 2.0 file…' }).click()
  const modal = page.getByRole('dialog', { name: 'Import BPMN process' })

  const previewResponsePromise = page.waitForResponse((response) => response.url().includes('/bpmn/import/preview') && response.request().method() === 'POST')
  await modal.getByLabel('BPMN file').setInputFiles({ name: 'lossless-order.bpmn', mimeType: 'application/bpmn+xml', buffer: Buffer.from(losslessBpmnXml) })
  const previewResponse = await previewResponsePromise
  expect(previewResponse.ok()).toBe(true)
  const preview = await previewResponse.json()
  expect(preview.supported_for_commit).toBe(true)
  expect(preview.available_views).toHaveLength(1)
  expect(preview.selected_view).toMatchObject({
    process_xml_id: 'Process_Order', diagram_xml_id: 'Diagram_Order', collaboration_xml_id: 'Collaboration_Order',
  })
  expect(preview.selected_view.view_token).toMatch(/^bpmn-view-v1:[a-f0-9]{64}$/)
  await expect(modal.getByText('Where should this process go?')).toBeVisible()

  await modal.getByRole('button', { name: 'Click to place' }).click()
  const clickX = canvasBox!.x + canvasBox!.width * 0.55
  const clickY = canvasBox!.y + canvasBox!.height * 0.48
  const commitResponsePromise = page.waitForResponse((response) => response.url().includes('/bpmn/import/commit') && response.request().method() === 'POST')
  await page.mouse.click(clickX, clickY)
  const commitResponse = await commitResponsePromise
  const commitBody = await commitResponse.text()
  expect(commitResponse.ok(), commitBody).toBe(true)
  expect(commitResponse.request().postDataJSON()).toMatchObject({
    selection: { view_token: preview.selected_view.view_token },
  })
  const committed = JSON.parse(commitBody)
  expect(committed.selected_view).toMatchObject({ view_token: preview.selected_view.view_token })
  expect(committed.semantic_sha256).toMatch(/^[a-f0-9]{64}$/)
  expect(committed.diagram_sha256).toMatch(/^[a-f0-9]{64}$/)
  expect(committed.click_target.board_id).toBeTruthy()

  const completion = page.getByRole('dialog', { name: 'Import BPMN process' })
  await expect(completion.getByText('The canonical definition and its canvas view were saved together.')).toBeVisible()
  await completion.getByRole('button', { name: 'Done' }).click()

  const snapshot = await page.evaluate(async ({ boardId }) => {
    const token = sessionStorage.getItem('costruct-token') || ''
    const response = await fetch(`/api/v1/boards/${boardId}/snapshot`, { headers: { Authorization: `Bearer ${token}` } })
    if (!response.ok) throw new Error(`Snapshot failed: ${response.status}`)
    return response.json()
  }, { boardId: committed.board_id })
  const definition = snapshot.bpmnDefinitions.find((candidate: { id: string }) => candidate.id === committed.definition_id)
  expect(definition).toBeTruthy()
  const sellerPool = snapshot.nodes.find((candidate: { payload?: Record<string, unknown> }) => candidate.payload?.bpmn_semantic_key === 'Participant_Seller')
  const primaryLane = snapshot.nodes.find((candidate: { payload?: Record<string, unknown> }) => candidate.payload?.bpmn_semantic_key === 'Lane_Approvals')
  expect(sellerPool?.node_type).toBe('bpmnPool')
  expect(primaryLane?.node_type).toBe('bpmnLane')
  expect(sellerPool.y).toBeGreaterThanOrEqual(primaryLane.y + primaryLane.height)
  expect(definition.validationReport.semantic_sha256).toBe(committed.semantic_sha256)
  expect(definition.validationReport.di_validation.sha256).toBe(committed.diagram_sha256)
  expect(definition.canonicalXml).toContain('completionQuantity="2"')
  expect(definition.canonicalXml).toContain('completionQuantity="3"')
  expect(definition.canonicalXml).toContain('conversationLink')
  expect(definition.canonicalXml).toContain('childLaneSet')
  expect(definition.canonicalXml).toContain('subProcess')
  expect(definition.canonicalXml).toContain('BPMNShape')
  expect(definition.canonicalXml).toContain('id="Process_Order"')
  expect(definition.canonicalXml).toContain('name="Lossless order approval"')
  const sourceIds = [...losslessBpmnXml.matchAll(/\bid="([^"]+)"/g)].map((match) => match[1])
  const canonicalIds = new Set([...definition.canonicalXml.matchAll(/\bid="([^"]+)"/g)].map((match: RegExpMatchArray) => match[1]))
  expect(sourceIds.filter((id) => !canonicalIds.has(id))).toEqual([])
  const collaborationTag = definition.canonicalXml.match(/<bpmn:collaboration\b[^>]*>/)?.[0] || ''
  expect(collaborationTag).toContain('id="Collaboration_Order"')
  expect(collaborationTag).not.toContain('name=')
  expect(definition.canonicalXml).toMatch(/<bpmndi:BPMNDiagram\b[^>]*\bid="Diagram_Order"/)
  expect(definition.canonicalXml).toMatch(/<bpmndi:BPMNPlane\b[^>]*\bid="Plane_Order"[^>]*\bbpmnElement="Collaboration_Order"/)
  expect(definition.canonicalXml).toMatch(/<bpmn:subProcess\b[^>]*\btriggeredByEvent="false"/)

  const toolbar = page.getByRole('toolbar', { name: 'Selected node actions' })
  await expect(toolbar).toContainText('Buyer')
  const downloadPromise = page.waitForEvent('download')
  const exportResponsePromise = page.waitForResponse((response) => response.url().includes(`/bpmn/definitions/${committed.definition_id}/export`))
  await toolbar.getByRole('button', { name: 'Export', exact: true }).click()
  await toolbar.getByRole('menu', { name: 'Export' }).getByRole('menuitem', { name: 'BPMN' }).click()
  const [download, exportResponse] = await Promise.all([downloadPromise, exportResponsePromise])
  const downloadedBytes = await readFile(await download.path())
  const canonicalBytes = Buffer.from(definition.canonicalXml, 'utf8')
  expect(downloadedBytes.equals(canonicalBytes)).toBe(true)
  expect(createHash('sha256').update(downloadedBytes).digest('hex')).toBe(createHash('sha256').update(canonicalBytes).digest('hex'))
  const etag = exportResponse.headers()['etag'] || ''
  expect(etag).toContain(committed.semantic_sha256)
  expect(etag).toContain(committed.diagram_sha256)
  await page.getByRole('button', { name: 'Fit' }).evaluate((element) => (element as HTMLButtonElement).click())
  const evidencePath = testInfo.outputPath('canonical-bpmn-import.png')
  await page.screenshot({ path: evidencePath, fullPage: true })
  await testInfo.attach('canonical-bpmn-import', { path: evidencePath, contentType: 'image/png' })
  await deleteIsolatedBoard(page, isolatedBoard.id)
  await restoreBoardRecency(page, originalBoardId!)
  await context.close()
})
